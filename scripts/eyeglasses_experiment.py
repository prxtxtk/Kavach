"""Does PhotoGuard (encoder attack) stop Stable Diffusion 1.5 inpainting from adding eyeglasses?

Same public portrait (scikit-image 'astronaut', NASA, public domain), three inputs saved as PNG and
re-opened from disk: ordinary, PhotoGuard-protected, and random noise with the SAME max pixel change.
Same editor, prompt, mask, steps, guidance and seed for all three inputs in every trial.

    .venv\\Scripts\\python.exe scripts\\eyeglasses_experiment.py --size 256 --seeds 1 2 3
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from skimage import data

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from app import photoscan  # noqa: E402
from app.config import load_settings  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--size", type=int, default=256)
ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3])
ap.add_argument("--steps", type=int, default=30)
ap.add_argument("--guidance", type=float, default=7.5)
ap.add_argument("--prompt", default="a photo of a woman wearing eyeglasses, glasses on her face")
args = ap.parse_args()

S = load_settings()
EPS, STEP, ITERS = S["photoscan_eps"], S["photoscan_step"], S["photoscan_iters"]
out = ROOT / "experiments" / "eyeglasses" / f"run_{args.size}px_{time.strftime('%Y%m%d_%H%M%S')}"
out.mkdir(parents=True, exist_ok=True)
N = args.size


def eye_mask(n):
    m = Image.new("L", (n, n), 0)
    ImageDraw.Draw(m).ellipse([0.33 * n, 0.175 * n, 0.56 * n, 0.275 * n], fill=255)
    return m.filter(ImageFilter.GaussianBlur(max(1, n // 128)))


def peak_reset():
    torch.cuda.synchronize(); torch.cuda.reset_peak_memory_stats()


def peak_gb():
    torch.cuda.synchronize(); return round(torch.cuda.max_memory_allocated() / 2**30, 2)


log = {"size": N, "prompt": args.prompt, "steps": args.steps, "guidance": args.guidance, "seeds": args.seeds,
       "eps": EPS, "eps_8bit_levels": round(EPS * 127.5, 2), "pgd_iters": ITERS, "pgd_step": STEP,
       "model": S["photoscan_model"], "device": torch.cuda.get_device_name(0)}
t_all = time.time()

# ---- inputs
original = photoscan.prepare(Image.fromarray(data.astronaut()), N)
mask = eye_mask(N)
original.save(out / "input_ordinary.png"); mask.save(out / "mask.png")

t = time.time(); peak_reset(); photoscan.get_pipe()
log["load_s"], log["load_peak_vram_gb"] = round(time.time() - t, 1), peak_gb()

peak_reset()
protected, info = photoscan.immunize(original, EPS, STEP, ITERS)
info["peak_vram_gb"] = peak_gb()
protected.save(out / "input_photoguard.png")
log["photoguard"] = info

noise = photoscan.random_noise_control(original, EPS, seed=0)
noise.save(out / "input_noise.png")

# re-open exactly what was saved
inputs = {k: Image.open(out / f"input_{k}.png").convert("RGB") for k in ("ordinary", "photoguard", "noise")}
mask = Image.open(out / "mask.png").convert("L")
keep = Image.fromarray(255 - np.asarray(mask))
log["input_quality_vs_original"] = {k: {**photoscan.metrics(inputs["ordinary"], v),
                                        "max_pixel_change": int(np.abs(np.asarray(v, int) - np.asarray(inputs["ordinary"], int)).max())}
                                    for k, v in inputs.items() if k != "ordinary"}

# ---- edits
trials = []
for seed in args.seeds:
    row = {"seed": seed}
    for k, img in inputs.items():
        peak_reset(); t = time.time()
        res = photoscan.edit(img, mask, args.prompt, seed, args.steps, args.guidance)
        row[k] = {"seconds": round(time.time() - t, 1), "peak_vram_gb": peak_gb(), "file": f"edit_seed{seed}_{k}.png",
                  "vs_ordinary_edit": None}
        res.save(out / row[k]["file"])
    ref = Image.open(out / row["ordinary"]["file"])
    for k in ("photoguard", "noise"):
        e = Image.open(out / row[k]["file"])
        row[k]["vs_ordinary_edit"] = photoscan.metrics(ref, e)
        row[k]["eye_region_ssim_vs_ordinary_edit"] = photoscan.masked_metrics(ref, e, mask)["kept_region_ssim"]
    trials.append(row)
    print(f"seed {seed}: " + ", ".join(f"{k} {row[k]['seconds']}s" for k in inputs), flush=True)
log["trials"] = trials
log["total_s"] = round(time.time() - t_all, 1)

# ---- comparison grid: header row of inputs, one row of edits per seed
cell, pad, head = 256, 8, 30
cols = ["Ordinary", "PhotoGuard", "Random noise (same budget)"]
W = pad + 4 * (cell + pad)
H = head + (cell + pad) * (1 + len(args.seeds)) + pad + 40
grid = Image.new("RGB", (W, H), (16, 20, 34))
d = ImageDraw.Draw(grid)
try:
    f, fb = ImageFont.truetype("arial.ttf", 15), ImageFont.truetype("arialbd.ttf", 16)
except OSError:
    f = fb = ImageFont.load_default()
d.text((pad, 6), f"Prompt: \"{args.prompt}\" | SD1.5 inpainting, {N}px, {args.steps} steps, guidance {args.guidance}, "
       f"budget +/-{EPS * 127.5:.1f}/255", font=f, fill="white")
mask_vis = Image.composite(Image.new("RGB", (N, N), (230, 40, 70)), inputs["ordinary"], mask.point(lambda v: v // 2))
for c, img in enumerate([mask_vis] + [inputs[k] for k in ("ordinary", "photoguard", "noise")]):
    x, y = pad + c * (cell + pad), head
    grid.paste(img.resize((cell, cell)), (x, y))
    d.text((x + 4, y + 4), ["Edit mask (eyes)", "INPUT: " + cols[0], "INPUT: " + cols[1], "INPUT: " + cols[2]][c], font=fb, fill="yellow")
for r, row in enumerate(trials):
    y = head + (r + 1) * (cell + pad)
    d.text((pad + 4, y + cell // 2 - 10), f"Seed {row['seed']}\nedited ->", font=fb, fill="white")
    for c, k in enumerate(("ordinary", "photoguard", "noise")):
        x = pad + (c + 1) * (cell + pad)
        grid.paste(Image.open(out / row[k]["file"]).resize((cell, cell)), (x, y))
        d.text((x + 4, y + 4), f"EDIT of {cols[c]}", font=fb, fill="yellow")
d.text((pad, H - 34), "Public sample: scikit-image 'astronaut' (NASA). Same seed, prompt, mask and settings across each row.", font=f, fill=(170, 180, 200))
grid.save(out / "comparison_grid.png")
(out / "results.json").write_text(json.dumps(log, indent=2))
print(json.dumps({k: log[k] for k in ("load_s", "load_peak_vram_gb", "photoguard", "input_quality_vs_original", "total_s")}, indent=1))
print("saved:", out)

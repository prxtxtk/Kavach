"""End-to-end test of the multi-model AI cloak under a 4 GB-laptop memory cap.

Usage:  .venv\\Scripts\\python.exe scripts\\test_aicloak.py [image] [true label] [decoy] [eps_255] [iters]
Default: public-domain NASA astronaut portrait, "an astronaut", decoy coffee, 16/255, 300 iterations.

Writes data/tests/aicloak_<time>/ with every variant as PNG, a comparison grid and results.json.
"""
import io
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("CLOAK_VRAM_LIMIT_GB", "3.5")  # simulate RTX 3050 Laptop 4 GB (minus driver/display)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402

from app import aicloak, cloak_judge  # noqa: E402
from app.config import DATA  # noqa: E402


def jpeg(im, q):
    b = io.BytesIO(); im.save(b, "JPEG", quality=q); b.seek(0)
    return Image.open(b).convert("RGB")


def resize_rt(im, f):
    w, h = im.size
    return im.resize((int(w * f), int(h * f)), Image.BICUBIC).resize((w, h), Image.BICUBIC)


def psnr(a, b):
    x = np.asarray(a, np.float32); y = np.asarray(b.resize(a.size), np.float32)
    return round(float(10 * np.log10(255 ** 2 / max(float(np.mean((x - y) ** 2)), 1e-6))), 2)


def main():
    args = sys.argv[1:]
    if args and Path(args[0]).exists():
        img = Image.open(args[0]).convert("RGB"); args = args[1:]
    else:
        from skimage import data
        img = Image.fromarray(data.astronaut())
    true_label = args[0] if len(args) > 0 else "an astronaut"
    decoy = args[1] if len(args) > 1 else "coffee"
    eps = float(args[2]) / 255 if len(args) > 2 else 16 / 255
    iters = int(args[3]) if len(args) > 3 else 300

    out = DATA / "tests" / f"aicloak_{time.strftime('%Y%m%d_%H%M%S')}"
    out.mkdir(parents=True)
    t = time.time()
    prot, info = aicloak.cloak(img, decoy=decoy, eps=eps, iters=iters,
                               progress=lambda i, n, l: print(f"\r  step {i}/{n} loss {l:.3f}", end="", flush=True))
    print()
    prot.save(out / "protected.png")
    prot = Image.open(out / "protected.png").convert("RGB")  # always judge the saved file
    orig = aicloak._fit(img, 1536)
    rng = np.random.default_rng(0)
    noise = Image.fromarray((np.asarray(orig, np.float32) + rng.uniform(-eps * 255, eps * 255, (*orig.size[::-1], 3)))
                            .round().clip(0, 255).astype(np.uint8))
    variants = {
        "original": orig,
        "protected_png": prot,
        "protected_jpeg_q85": jpeg(prot, 85),
        "protected_jpeg_q70": jpeg(prot, 70),
        "protected_resize_50pct": resize_rt(prot, 0.5),
        "random_noise_control": noise,
    }
    for k, v in variants.items():
        v.save(out / f"{k}.png")
    sur = aicloak.surrogate_scores(prot, orig, decoy)
    aicloak.unload()  # free surrogate memory before loading judges (keeps peak under 4 GB)
    import torch
    if torch.cuda.is_available():
        torch.cuda.reset_peak_memory_stats()
    jr = cloak_judge.judge(variants, true_label, decoy)
    judge_peak = round(torch.cuda.max_memory_allocated() / 2**30, 2) if torch.cuda.is_available() else None

    res = {"cloak": info, "visual_psnr_db": psnr(orig, prot), "surrogate_whitebox": sur,
           "heldout": jr, "judge_peak_vram_gb": judge_peak, "total_seconds": round(time.time() - t, 1),
           "vram_cap_gb": os.environ.get("CLOAK_VRAM_LIMIT_GB")}
    (out / "results.json").write_text(json.dumps(res, indent=2))

    # grid
    th = 320
    tiles = []
    for k, v in variants.items():
        r = jr["results"][k]
        im = v.copy(); im.thumbnail((th, th))
        c = Image.new("RGB", (th, th + 70), "white"); c.paste(im, ((th - im.width) // 2, 0))
        d = ImageDraw.Draw(c)
        d.text((4, th + 2), k, fill="black")
        d.text((4, th + 18), f"CLIP-L: {r['top_label']} ({r['p_top']:.2f})", fill="black")
        d.text((4, th + 34), f"BLIP: {r['caption'][:48]}", fill="black")
        d.text((4, th + 50), f"p(true)={r['p_true']:.2f} p(decoy)={r['p_decoy']}", fill="black")
        tiles.append(c)
    g = Image.new("RGB", (th * 3, (th + 70) * 2), "white")
    for i, c in enumerate(tiles):
        g.paste(c, ((i % 3) * th, (i // 3) * (th + 70)))
    g.save(out / "grid.jpg", quality=92)

    print(json.dumps({k: res[k] for k in ("cloak", "visual_psnr_db", "judge_peak_vram_gb", "total_seconds")}, indent=1))
    for k, r in jr["results"].items():
        print(f"{k:24s} CLIP-L top={r['top_label']!r:22} p_true={r['p_true']:.2f} p_decoy={r['p_decoy']}  BLIP: {r['caption']}")
    print("saved to", out)


if __name__ == "__main__":
    main()

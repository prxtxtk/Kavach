"""Feasibility + honest evaluation run for PhotoScan (no UI).

Test image: skimage.data.astronaut() - NASA portrait of Eileen Collins, public domain.
Usage:  .venv\\Scripts\\python scripts\\feasibility_photoscan.py [iters]
Writes results to data/tests/photoscan_<timestamp>/
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config, photoscan as ps  # noqa: E402
from PIL import Image  # noqa: E402

iters = int(sys.argv[1]) if len(sys.argv) > 1 else 200
step_arg = float(sys.argv[2]) if len(sys.argv) > 2 else None
from skimage import data  # noqa: E402

out = config.DATA / "tests" / time.strftime("photoscan_%Y%m%d_%H%M%S")
out.mkdir(parents=True, exist_ok=True)
s = config.load_settings()
size = s["photoscan_size"]
orig = ps.prepare(Image.fromarray(data.astronaut()), size)
orig.save(out / "original.png")
print("GPU:", ps.cuda_info())

t = time.time(); ps.get_pipe(); print("pipeline load s:", round(time.time() - t, 1), ps.cuda_info())
prot, info = ps.immunize(orig, s["photoscan_eps"], step_arg or s["photoscan_step"], iters,
                         progress=lambda i, n, l: print(f"  iter {i}/{n} loss {l:.2f}") if i % 50 == 1 else None)
print("immunize:", info)
prot.save(out / "protected.png")
protected_file = Image.open(out / "protected.png").convert("RGB")  # test the SAVED file
ps.random_noise_control(orig, s["photoscan_eps"]).save(out / "noise_control.png")

variants = {
    "original": Image.open(out / "original.png").convert("RGB"),
    "protected_png": protected_file,
    "protected_jpeg_q85": ps.jpeg(protected_file, 85),
    "protected_jpeg_q70": ps.jpeg(protected_file, 70),
    "protected_resize_0.5x": ps.resize_roundtrip(protected_file, 0.5),
    "random_noise_control": Image.open(out / "noise_control.png").convert("RGB"),
}
mask = ps.make_mask("background", size)
keep = Image.eval(mask, lambda v: 255 - v)
prompt, seed, steps, guidance = "a person standing in a police station, photo", 1234, 30, 7.5
res = {"model": s["photoscan_model"], "method": "PhotoGuard encoder attack (PGD, L-inf)", "protect": info,
       "image_size": [size, size], "edit": {"prompt": prompt, "seed": seed, "steps": steps, "guidance": guidance,
                                            "mask": "background (central oval kept)"}, "variants": {}}
edits = {}
for name, im in variants.items():
    t = time.time()
    e = ps.edit(im, mask, prompt, seed, steps, guidance)
    e.save(out / f"edit_{name}.png")
    edits[name] = e
    res["variants"][name] = {"input_vs_original": ps.metrics(variants["original"], im),
                             "edit_seconds": round(time.time() - t, 1)}
for name, e in edits.items():
    r = res["variants"][name]
    r["edit_vs_edit_of_original"] = ps.metrics(edits["original"], e)
    r["edit_kept_region_vs_input_person"] = ps.masked_metrics(variants["original"], e, keep)
    print(name, r)

grid = Image.new("RGB", (size * len(variants), size * 2), "white")
for i, name in enumerate(variants):
    grid.paste(variants[name], (i * size, 0)); grid.paste(edits[name], (i * size, size))
grid.save(out / "grid.jpg", quality=90)
(out / "results.json").write_text(json.dumps(res, indent=2))
print("saved", out)

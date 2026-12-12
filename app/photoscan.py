"""PhotoScan: adversarial "immunisation" of a photo against one specific AI editor.

Method: PhotoGuard *encoder attack* (Salman et al., 2023, MadryLab/photoguard, MIT licence).
We run projected gradient descent (PGD) on the image pixels so that Stable Diffusion's
VAE *encoder* maps the photo to a meaningless latent (pushed toward zero), while every pixel
stays within +/- eps of the original (L-infinity budget). An editor that relies on that
encoder (here: SD 1.5 inpainting) then tends to produce a distorted edit.

This is NOT encryption, NOT a guarantee, and has only been tested against the model below.
The exported file is an ordinary PNG/JPEG.
"""
from __future__ import annotations

import gc
import io
import threading
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .config import load_settings

_pipe = None
_pipe_lock = threading.Lock()
_pipe_error: str | None = None
_gpu_lock = threading.Lock()  # one heavy GPU job at a time


def cuda_info() -> dict:
    try:
        import torch
        if not torch.cuda.is_available():
            return {"cuda": False}
        free, total = torch.cuda.mem_get_info()
        return {"cuda": True, "name": torch.cuda.get_device_name(0),
                "vram_free_gb": round(free / 2**30, 2), "vram_total_gb": round(total / 2**30, 2)}
    except Exception as e:
        return {"cuda": False, "error": str(e)}


def get_pipe():
    global _pipe, _pipe_error
    with _pipe_lock:
        if _pipe is None:
            import torch
            from diffusers import StableDiffusionInpaintPipeline
            if not torch.cuda.is_available():
                _pipe_error = "CUDA GPU not available"
                raise RuntimeError(_pipe_error)
            try:
                _pipe = StableDiffusionInpaintPipeline.from_pretrained(
                    load_settings()["photoscan_model"], variant="fp16", torch_dtype=torch.float16,
                    safety_checker=None, requires_safety_checker=False, local_files_only=True,
                ).to("cuda")
                _pipe.set_progress_bar_config(disable=True)
                _pipe.enable_attention_slicing()
                _pipe_error = None
            except Exception as e:
                _pipe_error = f"{type(e).__name__}: {e}"
                raise
        return _pipe


def unload():
    global _pipe
    with _pipe_lock:
        _pipe = None
    gc.collect()
    try:
        import torch
        torch.cuda.empty_cache()
    except Exception:
        pass


def pipe_status() -> dict:
    return {"loaded": _pipe is not None, "error": _pipe_error, "model": load_settings()["photoscan_model"]}


# ------------------------------------------------------------------ image helpers
def prepare(img: Image.Image, size: int) -> Image.Image:
    """Centre-crop to square and resize to the model resolution (SD 1.5 = 512)."""
    img = img.convert("RGB")
    w, h = img.size
    s = min(w, h)
    img = img.crop(((w - s) // 2, (h - s) // 2, (w - s) // 2 + s, (h - s) // 2 + s))
    return img.resize((size, size), Image.LANCZOS)


def make_mask(kind: str, size: int) -> Image.Image:
    """White = region the editor is allowed to repaint."""
    m = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(m)
    if kind == "background":  # keep a central oval (typical selfie face/torso), repaint the rest
        d.rectangle([0, 0, size, size], fill=255)
        d.ellipse([size * 0.22, size * 0.08, size * 0.78, size * 1.05], fill=0)
    elif kind == "face":
        d.ellipse([size * 0.3, size * 0.15, size * 0.7, size * 0.6], fill=255)
    elif kind == "lower_half":
        d.rectangle([0, size // 2, size, size], fill=255)
    else:
        raise ValueError("unknown mask")
    return m.filter(ImageFilter.GaussianBlur(2))


def to_tensor(img: Image.Image):
    import torch
    a = np.asarray(img.convert("RGB"), dtype=np.float32) / 127.5 - 1.0
    return torch.from_numpy(a).permute(2, 0, 1).unsqueeze(0)


def to_pil(t) -> Image.Image:
    a = ((t.squeeze(0).permute(1, 2, 0).float().cpu().numpy() + 1) * 127.5).round().clip(0, 255).astype(np.uint8)
    return Image.fromarray(a)


# ------------------------------------------------------------------ protection
def immunize(img: Image.Image, eps: float, step: float, iters: int, progress=None) -> tuple[Image.Image, dict]:
    """PhotoGuard encoder attack (adapted from MadryLab/photoguard demo, MIT licence)."""
    import torch
    pipe = get_pipe()
    vae = pipe.vae
    with _gpu_lock:
        torch.manual_seed(0)
        t0 = time.time()
        X = to_tensor(img).to("cuda", torch.float16)
        X_adv = (X + (torch.rand_like(X) * 2 - 1) * eps).clamp(-1, 1)
        losses = []
        for i in range(iters):
            lr = step - (step - step / 100) / iters * i  # linearly decaying step, as in PhotoGuard
            X_adv.requires_grad_(True)
            loss = vae.encode(X_adv).latent_dist.mean.norm()
            grad, = torch.autograd.grad(loss, [X_adv])
            with torch.no_grad():
                X_adv = X_adv - grad.sign() * lr
                X_adv = torch.minimum(torch.maximum(X_adv, X - eps), X + eps).clamp(-1, 1)
            if i % 10 == 0 or i == iters - 1:
                losses.append(round(float(loss.detach()), 2))
                if progress:
                    progress(i + 1, iters, float(loss))
        out = to_pil(X_adv.detach())
        torch.cuda.synchronize()
        info = {"seconds": round(time.time() - t0, 1), "iters": iters, "eps": eps, "step": step,
                "eps_in_8bit_levels": round(eps * 127.5, 1), "loss_start": losses[0], "loss_end": losses[-1],
                "peak_vram_gb": round(torch.cuda.max_memory_allocated() / 2**30, 2)}
    return out, info


def random_noise_control(img: Image.Image, eps: float, seed: int = 0) -> Image.Image:
    """Control condition: uniform random noise with the SAME budget. Not a protection method."""
    rng = np.random.default_rng(seed)
    a = np.asarray(img, dtype=np.float32) + rng.uniform(-eps * 127.5, eps * 127.5, (*img.size[::-1], 3))
    return Image.fromarray(a.round().clip(0, 255).astype(np.uint8))


# ------------------------------------------------------------------ editing (the "attacker")
def edit(img: Image.Image, mask: Image.Image, prompt: str, seed: int, steps: int, guidance: float) -> Image.Image:
    import torch
    pipe = get_pipe()
    with _gpu_lock:
        g = torch.Generator("cuda").manual_seed(seed)
        out = pipe(prompt=prompt, image=img, mask_image=mask, num_inference_steps=steps,
                   guidance_scale=guidance, generator=g, height=img.size[1], width=img.size[0]).images[0]
    return out


# ------------------------------------------------------------------ transforms & metrics
def jpeg(img: Image.Image, q: int) -> Image.Image:
    b = io.BytesIO()
    img.save(b, "JPEG", quality=q)
    b.seek(0)
    return Image.open(b).convert("RGB")


def resize_roundtrip(img: Image.Image, factor: float) -> Image.Image:
    w, h = img.size
    small = img.resize((int(w * factor), int(h * factor)), Image.BICUBIC)
    return small.resize((w, h), Image.BICUBIC)


def metrics(a: Image.Image, b: Image.Image) -> dict:
    from skimage.metrics import peak_signal_noise_ratio, structural_similarity
    x = np.asarray(a.convert("RGB"))
    y = np.asarray(b.convert("RGB").resize(a.size))
    return {"psnr_db": round(float(peak_signal_noise_ratio(x, y, data_range=255)), 2),
            "ssim": round(float(structural_similarity(x, y, channel_axis=2, data_range=255)), 3)}


def masked_metrics(a: Image.Image, b: Image.Image, keep_mask: Image.Image) -> dict:
    """Similarity restricted to the region the editor was NOT asked to change (should stay the person)."""
    from skimage.metrics import structural_similarity
    x = np.asarray(a.convert("RGB")).astype(np.float32)
    y = np.asarray(b.convert("RGB").resize(a.size)).astype(np.float32)
    m = np.asarray(keep_mask.convert("L").resize(a.size)) > 127
    _, smap = structural_similarity(x, y, channel_axis=2, data_range=255, full=True)
    mse = float(np.mean((x[m] - y[m]) ** 2)) if m.any() else 0.0
    return {"kept_region_ssim": round(float(smap.mean(axis=2)[m].mean()), 3) if m.any() else None,
            "kept_region_psnr_db": round(10 * np.log10(255 ** 2 / max(mse, 1e-6)), 2)}

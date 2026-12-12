"""Multi-model AI cloak: make AI vision models (ChatGPT, Gemini, Claude, Grok, Llama/LLaVA ...)
misread a photo, while it still looks normal to people.

Why this exists
---------------
`photoscan.py` (PhotoGuard) attacks Stable Diffusion 1.5's VAE encoder only. Commercial assistants do
not use that encoder: they read the photo with their own vision transformer (CLIP/SigLIP-style) and
then regenerate. So PhotoGuard never reaches them.

What this does
--------------
A *targeted, transfer-based* perturbation in the style of M-Attack (Li et al. 2025, VILA-Lab/M-Attack,
MIT licence): we optimise small pixel changes so that an ENSEMBLE of open vision encoders sees the photo
as a chosen *decoy* image (for example a cup of coffee) instead of what it really shows. Commercial
vision encoders are trained in similar ways, so the change often transfers to them.

Robustness tricks (all cheap enough for a 4 GB laptop GPU):
  * random local crops of both the photo and the decoy (the key M-Attack idea),
  * random resize round-trips, blur and real JPEG compression in the loop (straight-through gradient),
    because uploads to ChatGPT/WhatsApp/Instagram are resized and recompressed,
  * the perturbation is computed at a working resolution and upsampled smoothly to the output size.

Honest limits
-------------
NOT encryption, NOT a guarantee. A future model with a different vision encoder, adversarial training
or stronger input cleaning can ignore it. Always re-test against the models you care about.

Memory: four ViT-B vision towers in fp16, batch 1, 224 px crops: ~1.2 GB peak on GPU. Runs on CPU too
(slow: several minutes).
"""
from __future__ import annotations

import gc
import io
import random
import threading
import time

import numpy as np
from PIL import Image

from .config import load_settings

# surrogate ensemble: (repo, kind). Different training data / patch sizes help transfer.
SURROGATES = [
    ("openai/clip-vit-base-patch16", "clip"),
    ("openai/clip-vit-base-patch32", "clip"),
    ("laion/CLIP-ViT-B-32-laion2B-s34B-b79K", "clip"),
    ("google/siglip-base-patch16-224", "siglip"),
]
NORM = {
    "clip": ((0.48145466, 0.4578275, 0.40821073), (0.26862954, 0.26130258, 0.27577711)),
    "siglip": ((0.5, 0.5, 0.5), (0.5, 0.5, 0.5)),
}

# Decoys: public-domain / CC0 images bundled with scikit-image.
DECOYS = {
    "coffee": ("a cup of coffee", "coffee"),
    "cat": ("a cat", "chelsea"),
    "rocket": ("a rocket launch", "rocket"),
}

OUT_MAX = 1536  # longest side of the exported cloaked image
_models: list | None = None
_lock = threading.Lock()
_status: dict = {"loaded": False, "error": None}


# ------------------------------------------------------------------ device / loading
def device_and_dtype():
    import torch
    if torch.cuda.is_available():
        import os
        lim = float(os.environ.get("CLOAK_VRAM_LIMIT_GB") or load_settings().get("cloak_vram_limit_gb", 0) or 0)
        if lim > 0:
            total = torch.cuda.get_device_properties(0).total_memory / 2**30
            torch.cuda.set_per_process_memory_fraction(min(1.0, lim / total))
        return "cuda", torch.float16
    return "cpu", torch.float32


class _Encoder:
    def __init__(self, repo: str, kind: str, dev: str, dtype):
        import torch
        from transformers import CLIPVisionModelWithProjection, SiglipVisionModel
        cls = CLIPVisionModelWithProjection if kind == "clip" else SiglipVisionModel
        self.model = cls.from_pretrained(repo, torch_dtype=dtype, local_files_only=True).to(dev).eval()
        self.model.requires_grad_(False)
        self.repo, self.kind, self.dev, self.dtype = repo, kind, dev, dtype
        m, s = NORM[kind]
        self.mean = torch.tensor(m, device=dev).view(1, 3, 1, 1)
        self.std = torch.tensor(s, device=dev).view(1, 3, 1, 1)
        self.size = 224

    def embed(self, x):
        """x: [B,3,224,224] float in [0,1] -> L2-normalised embedding."""
        x = ((x - self.mean) / self.std).to(self.dtype)
        out = self.model(pixel_values=x)
        e = out.image_embeds if self.kind == "clip" else out.pooler_output
        e = e.float()
        return e / e.norm(dim=-1, keepdim=True)


def get_models():
    global _models
    with _lock:
        if _models is None:
            dev, dtype = device_and_dtype()
            try:
                _models = [_Encoder(r, k, dev, dtype) for r, k in SURROGATES]
                _status.update(loaded=True, error=None, device=dev)
            except Exception as e:
                _status.update(loaded=False, error=f"{type(e).__name__}: {str(e)[:200]}")
                raise
        return _models


def unload():
    global _models
    with _lock:
        _models = None
        _status["loaded"] = False
    gc.collect()
    try:
        import torch
        torch.cuda.empty_cache()
    except Exception:
        pass


def status() -> dict:
    return {**_status, "surrogates": [r for r, _ in SURROGATES], "decoys": {k: v[0] for k, v in DECOYS.items()}}


# ------------------------------------------------------------------ tensor helpers
def to_t(img: Image.Image, dev: str):
    import torch
    a = np.asarray(img.convert("RGB"), dtype=np.float32) / 255.0
    return torch.from_numpy(a).permute(2, 0, 1).unsqueeze(0).to(dev)


def to_pil(t) -> Image.Image:
    a = (t.detach().squeeze(0).permute(1, 2, 0).float().cpu().numpy() * 255).round().clip(0, 255).astype(np.uint8)
    return Image.fromarray(a)


def decoy_image(name: str) -> Image.Image:
    from skimage import data
    return Image.fromarray(getattr(data, DECOYS[name][1])()).convert("RGB")


def _fit(img: Image.Image, long_side: int) -> Image.Image:
    w, h = img.size
    s = long_side / max(w, h)
    if s >= 1:
        return img.copy()
    return img.resize((max(1, round(w * s)), max(1, round(h * s))), Image.LANCZOS)


def _rand_crop(x, out: int, scale=(0.5, 1.0)):
    """Random square-ish crop covering `scale` of the shorter side, resized to out x out (differentiable)."""
    import torch.nn.functional as F
    _, _, h, w = x.shape
    s = random.uniform(*scale)
    ch = cw = max(8, int(min(h, w) * s))
    top = random.randint(0, h - ch)
    left = random.randint(0, w - cw)
    return F.interpolate(x[:, :, top:top + ch, left:left + cw], size=(out, out), mode="bilinear",
                         align_corners=False, antialias=True)


def _jpeg_ste(x, q: int):
    """Real JPEG in the forward pass, identity gradient in the backward pass (BPDA)."""
    b = io.BytesIO()
    to_pil(x).save(b, "JPEG", quality=q)
    b.seek(0)
    j = to_t(Image.open(b), str(x.device))
    return x + (j - x).detach()


def _eot(x):
    """Random transformations that uploads/apps typically apply."""
    import torch.nn.functional as F
    r = random.random()
    if r < 0.30:
        _, _, h, w = x.shape
        f = random.uniform(0.45, 0.9)
        small = F.interpolate(x, size=(max(8, int(h * f)), max(8, int(w * f))), mode="bilinear",
                              align_corners=False, antialias=True)
        x = F.interpolate(small, size=(h, w), mode="bilinear", align_corners=False)
    elif r < 0.55:
        x = _jpeg_ste(x.clamp(0, 1), random.randint(55, 90))
    elif r < 0.65:
        k = torch_gauss_kernel(random.uniform(0.4, 1.0), x.device)
        x = F.conv2d(F.pad(x, (2, 2, 2, 2), mode="reflect"), k, groups=3)
    return x


def torch_gauss_kernel(sigma: float, dev):
    import torch
    ax = torch.arange(-2, 3, device=dev, dtype=torch.float32)
    g = torch.exp(-(ax ** 2) / (2 * sigma ** 2))
    g = g / g.sum()
    k = (g[:, None] * g[None, :])
    return k.expand(3, 1, 5, 5).contiguous()


def texture_budget(x, eps: float, floor: float = 0.25):
    """Just-noticeable-difference style map: local contrast decides how much change a pixel can hide."""
    import torch.nn.functional as F
    g = x.mean(1, keepdim=True)
    mu = F.avg_pool2d(F.pad(g, (3, 3, 3, 3), mode="reflect"), 7, 1)
    var = F.avg_pool2d(F.pad(g * g, (3, 3, 3, 3), mode="reflect"), 7, 1) - mu * mu
    sd = var.clamp_min(0).sqrt()
    w = (sd / (sd.median() * 2 + 1e-6)).clamp(floor, 1.0)
    w = F.avg_pool2d(F.pad(w, (2, 2, 2, 2), mode="reflect"), 5, 1)  # soften edges of the map
    return w * eps


# ------------------------------------------------------------------ the cloak
def cloak(img: Image.Image, decoy: str = "coffee", eps: float = 16 / 255, iters: int = 300,
          alpha: float = 1 / 255, work_res: int = 512, out_max: int = 1536, repel: float = 0.3,
          perceptual: bool = True, views: int = 2, seed: int = 0, progress=None) -> tuple[Image.Image, dict]:
    """Return (protected image, info). eps/alpha are in [0,1] pixel units (16/255 ~ 6% per pixel)."""
    import torch
    import torch.nn.functional as F
    models = get_models()
    dev = models[0].dev
    random.seed(seed)
    torch.manual_seed(seed)
    t0 = time.time()
    if dev == "cuda":
        torch.cuda.reset_peak_memory_stats()

    full = _fit(img.convert("RGB"), out_max)
    work = _fit(full, work_res)
    x0 = to_t(work, dev)
    tgt = to_t(_fit(decoy_image(decoy), work_res), dev) if decoy in DECOYS else None

    with torch.no_grad():
        src_emb = [m.embed(F.interpolate(x0, size=(224, 224), mode="bilinear", antialias=True)) for m in models]

    # per-pixel budget: full eps in textured areas, ~1/4 eps on smooth skin/sky where changes show
    emap = texture_budget(x0, eps) if perceptual else torch.full_like(x0[:, :1], eps)
    delta = torch.zeros_like(x0, requires_grad=True)
    hist = []
    for i in range(iters):
        xa = (x0 + delta).clamp(0, 1)
        # several independently transformed random views per step -> steadier, more transferable gradient
        view = torch.cat([_rand_crop(_eot(xa), 224) for _ in range(views)])
        loss = 0.0
        for m, se in zip(models, src_emb):
            ea = m.embed(view)
            if tgt is not None:
                with torch.no_grad():
                    et = m.embed(torch.cat([_rand_crop(tgt, 224) for _ in range(views)]))
                loss = loss + (ea * et).sum(-1).mean()
            loss = loss - (repel if tgt is not None else 1.0) * (ea @ se.T).mean()
        loss = loss / len(models)
        g, = torch.autograd.grad(loss, [delta])
        with torch.no_grad():
            delta += alpha * g.sign() * (emap / eps)
            delta.copy_(torch.maximum(torch.minimum(delta, emap), -emap))
            delta.copy_((x0 + delta).clamp(0, 1) - x0)
        if i % 10 == 0 or i == iters - 1:
            hist.append(round(float(loss.detach()), 4))
            if progress:
                progress(i + 1, iters, float(loss.detach()))

    # upsample the perturbation smoothly to the output size, keep it within the budget
    with torch.no_grad():
        xf = to_t(full, dev)
        d = F.interpolate(delta.detach(), size=xf.shape[-2:], mode="bicubic", align_corners=False)
        em = F.interpolate(emap, size=xf.shape[-2:], mode="bilinear", align_corners=False)
        d = torch.maximum(torch.minimum(d, em), -em)
        out = to_pil((xf + d).clamp(0, 1))
    info = {"seconds": round(time.time() - t0, 1), "iters": iters, "eps_255": round(eps * 255, 1),
            "perceptual_mask": perceptual, "views_per_step": views, "mean_budget_255": round(float(emap.mean()) * 255, 1),
            "decoy": decoy if tgt is not None else None, "work_res": list(work.size), "out_size": list(out.size),
            "device": dev, "loss_start": hist[0], "loss_end": hist[-1],
            "surrogates": [m.repo for m in models]}
    if dev == "cuda":
        info["peak_vram_gb"] = round(torch.cuda.max_memory_allocated() / 2**30, 2)
    return out, info


def surrogate_scores(img: Image.Image, original: Image.Image, decoy: str | None) -> dict:
    """White-box check on the models used to build the cloak (NOT evidence of transfer)."""
    import torch
    import torch.nn.functional as F
    models = get_models()
    dev = models[0].dev
    with torch.no_grad():
        def emb(m, im):
            return m.embed(F.interpolate(to_t(_fit(im, 512), dev), size=(224, 224), mode="bilinear", antialias=True))
        out = {}
        for m in models:
            e = emb(m, img)
            r = {"sim_to_original": round(float((e * emb(m, original)).sum()), 3)}
            if decoy in DECOYS:
                r["sim_to_decoy"] = round(float((e * emb(m, decoy_image(decoy))).sum()), 3)
            out[m.repo.split("/")[-1]] = r
    return out


def default_params() -> dict:
    s = load_settings()
    return {"eps": s.get("cloak_eps_255", 16) / 255, "iters": s.get("cloak_iters", 300),
            "decoy": s.get("cloak_decoy", "coffee")}

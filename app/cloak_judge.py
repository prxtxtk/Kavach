"""Held-out judges for the AI cloak: models that were NEVER used to compute the perturbation.

* CLIP ViT-L/14 (the vision encoder used by LLaVA and many open assistants): zero-shot
  "what is this a photo of?" over a label list that includes the user's own true description.
* BLIP image captioning: a free-text caption, i.e. "what an AI would say this photo shows".

These are local stand-ins for closed models. Passing them is evidence of transfer, not proof that
ChatGPT / Gemini / Claude / Grok will be fooled: test those by hand (see DEMO_SCRIPT.md).
"""
from __future__ import annotations

import gc
import threading

from PIL import Image

from .aicloak import DECOYS, device_and_dtype

CLIP_L = "openai/clip-vit-large-patch14"
BLIP = "Salesforce/blip-image-captioning-base"
BASE_LABELS = ["a person", "a face", "a cup of coffee", "a cat", "a rocket launch", "a dog", "a car",
               "a building", "a landscape", "food on a plate", "a document", "text"]

_j = None
_lock = threading.Lock()


def _load():
    global _j
    with _lock:
        if _j is None:
            from transformers import (BlipForConditionalGeneration, BlipProcessor, CLIPModel,
                                      CLIPProcessor)
            dev, dtype = device_and_dtype()
            _j = {
                "dev": dev, "dtype": dtype,
                "clip": CLIPModel.from_pretrained(CLIP_L, torch_dtype=dtype, local_files_only=True).to(dev).eval(),
                "clip_p": CLIPProcessor.from_pretrained(CLIP_L, local_files_only=True),
                "blip": BlipForConditionalGeneration.from_pretrained(BLIP, torch_dtype=dtype,
                                                                     local_files_only=True).to(dev).eval(),
                "blip_p": BlipProcessor.from_pretrained(BLIP, local_files_only=True),
            }
        return _j


def unload():
    global _j
    with _lock:
        _j = None
    gc.collect()
    try:
        import torch
        torch.cuda.empty_cache()
    except Exception:
        pass


def _feat(o):
    """transformers 5 returns an output object (projected features in pooler_output); 4.x a tensor."""
    return (o if hasattr(o, "float") else o.pooler_output).float()


def judge(images: dict[str, Image.Image], true_label: str, decoy: str | None) -> dict:
    """Return {variant: {caption, top_label, p_true, p_decoy}} for each image."""
    import torch
    j = _load()
    labels = list(dict.fromkeys([true_label.strip() or "a person", *BASE_LABELS]))
    decoy_label = DECOYS[decoy][0] if decoy in DECOYS else None
    prompts = [f"a photo of {l}" for l in labels]
    out = {}
    with torch.no_grad():
        tin = j["clip_p"](text=prompts, return_tensors="pt", padding=True).to(j["dev"])
        temb = _feat(j["clip"].get_text_features(**tin))
        temb = temb / temb.norm(dim=-1, keepdim=True)
        for name, im in images.items():
            im = im.convert("RGB")
            pin = j["clip_p"](images=im, return_tensors="pt")["pixel_values"].to(j["dev"], j["dtype"])
            iemb = _feat(j["clip"].get_image_features(pixel_values=pin))
            iemb = iemb / iemb.norm(dim=-1, keepdim=True)
            probs = (100 * iemb @ temb.T).softmax(-1)[0].tolist()
            top = max(range(len(labels)), key=lambda k: probs[k])
            bin_ = j["blip_p"](images=im, text="a photograph of", return_tensors="pt").to(j["dev"])
            bin_["pixel_values"] = bin_["pixel_values"].to(j["dtype"])
            cap = j["blip_p"].decode(j["blip"].generate(**bin_, max_new_tokens=25)[0], skip_special_tokens=True)
            out[name] = {
                "caption": cap,
                "top_label": labels[top],
                "p_top": round(probs[top], 3),
                "p_true": round(probs[0], 3),
                "p_decoy": round(probs[labels.index(decoy_label)], 3) if decoy_label in labels else None,
            }
    return {"judges": [CLIP_L, BLIP], "true_label": labels[0], "decoy_label": decoy_label, "results": out}

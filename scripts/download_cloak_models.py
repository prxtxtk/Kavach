"""Download the small open vision models used by the multi-model AI cloak (app/aicloak.py).

Run once with internet (setup.ps1 calls this). Everything is stored under models/hf.
Runtime then loads them with local_files_only=True.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import config  # noqa: F401  (sets HF_HOME to models/hf)
from huggingface_hub import snapshot_download

PATTERNS = ["*.json", "*.txt", "*.model", "model.safetensors", "LICENSE*", "README.md"]

REPOS = [
    # surrogate ensemble (used to compute the cloak)
    "openai/clip-vit-base-patch16",
    "openai/clip-vit-base-patch32",
    "laion/CLIP-ViT-B-32-laion2B-s34B-b79K",
    "google/siglip-base-patch16-224",
    # held-out judges (never used to compute the cloak, only to test it)
    "openai/clip-vit-large-patch14",
    "Salesforce/blip-image-captioning-base",
]

if __name__ == "__main__":
    for r in REPOS:
        p = snapshot_download(r, allow_patterns=PATTERNS)
        if not (Path(p) / "model.safetensors").exists():
            # official repo ships only the .bin file; transformers loads it with weights_only=True
            p = snapshot_download(r, allow_patterns=PATTERNS + ["pytorch_model.bin"])
        files = [f.name for f in Path(p).iterdir()]
        print(f"OK {r}: {[f for f in files if f.endswith(('.safetensors', '.bin'))]}")

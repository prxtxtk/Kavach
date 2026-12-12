"""Central configuration. Everything is local; paths live under the project folder."""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
MODELS = ROOT / "models"
CERTS = ROOT / "certs"
STATIC = ROOT / "frontend"

for d in (DATA, MODELS, CERTS):
    d.mkdir(parents=True, exist_ok=True)

# Keep every model cache on this drive (C: is nearly full on the demo laptop).
os.environ.setdefault("HF_HOME", str(MODELS / "hf"))
os.environ.setdefault("TORCH_HOME", str(MODELS / "torch"))
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")

SETTINGS_FILE = DATA / "settings.json"

DEFAULT_SETTINGS = {
    # Speaker comparison (cosine similarity of ECAPA embeddings). EXPERIMENTAL, not calibrated.
    "voice_similar_threshold": 0.45,   # score >= this -> "Similar to enrolled voice"
    "voice_different_threshold": 0.25, # score <  this -> "Different from enrolled voice"
    "voice_min_speech_sec": 3.0,       # need at least this much detected speech
    "voice_window_speech_sec": 8.0,    # use at most the last N seconds of speech
    "voice_min_snr_db": 8.0,           # below this -> "Audio too noisy"
    "voice_analysis_every_sec": 3.0,   # how often a new result can be produced
    # DetectifAI cloud synthetic-voice check (opt-in per room; each check uses credits)
    "detectif_every_sec": 10.0,        # send one clip per this many seconds of received audio
    "detectif_window_sec": 12.0,       # clip length (last N seconds of the speaker's audio)
    "detectif_min_speech_sec": 4.0,    # skip (don't spend credits) if the clip has less speech
    # Live scam-phrase detection (local speech-to-text)
    "stt_language": "en",              # "en" (also transliterates Hinglish) or "auto"
    # PhotoScan
    "photoscan_model": "stable-diffusion-v1-5/stable-diffusion-inpainting",
    "photoscan_eps": 0.06,             # L-inf budget in [-1,1] pixel space (~8/255)
    "photoscan_step": 0.01,
    "photoscan_iters": 200,
    "photoscan_size": 512,
    "cloak_decoy": "coffee",
    "cloak_eps_255": 16,
    "cloak_iters": 300,
    "cloak_vram_limit_gb": 0.0,
}


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    if SETTINGS_FILE.exists():
        try:
            s.update(json.loads(SETTINGS_FILE.read_text()))
        except Exception:
            pass
    return s


def save_settings(updates: dict) -> dict:
    s = load_settings()
    for k, v in updates.items():
        if k in DEFAULT_SETTINGS:
            s[k] = type(DEFAULT_SETTINGS[k])(v)
    SETTINGS_FILE.write_text(json.dumps(s, indent=2))
    return s

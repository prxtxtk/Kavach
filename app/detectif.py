"""DetectifAI cloud check for AI-generated (synthetic / cloned) voices.

THIS IS THE ONE PART OF KAVACH THAT SENDS AUDIO OFF THE LAPTOP. It only runs when
  * the host has switched it on for the room, and
  * the speaker has ticked the consent box (whose text says clips may go to DetectifAI).
Clips are sent with store_audio=false, so DetectifAI discards the audio after the check
(per their docs, only the result is kept, for 30 days).

API key: set the DETECTIF_API_KEY environment variable, or put the key alone in a file
named `detectif.key` in the project folder. The key is never sent to the browser.
Docs: https://platform.detectif.ai/docs/deepfake-detection/
"""
from __future__ import annotations

import io
import os
import time
import uuid

import numpy as np

from .config import ROOT

URL = "https://platform.detectif.ai/v1/deepfake/detect"
KEY_FILE = ROOT / "detectif.key"
SR = 16000

# Friendly wording for DetectifAI error codes (see their docs, "Errors").
ERRORS = {
    "insufficient_speech": "Not enough speech in this clip (not charged)",
    "audio_too_short": "Clip too short (not charged)",
    "silent_audio": "Clip was silent (not charged)",
    "insufficient_credits": "DetectifAI credits used up",
    "invalid_api_key": "DetectifAI API key is invalid or revoked",
    "missing_api_key": "DetectifAI API key missing",
    "insufficient_scope": "API key lacks the deepfake:detect scope",
    "rate_limited": "DetectifAI rate limit - will try again on the next clip",
    "server_busy": "DetectifAI busy - will try again on the next clip",
}


def api_key() -> str | None:
    k = os.environ.get("DETECTIF_API_KEY", "").strip()
    if not k and KEY_FILE.exists():
        k = KEY_FILE.read_text(encoding="utf-8").strip()
    return k or None


def configured() -> bool:
    return api_key() is not None


def _wav_bytes(audio: np.ndarray) -> bytes:
    import soundfile as sf
    b = io.BytesIO()
    sf.write(b, np.clip(audio, -1, 1), SR, format="WAV", subtype="PCM_16")
    return b.getvalue()


def detect(audio: np.ndarray) -> dict:
    """Send one 16 kHz mono float32 clip. Returns a result row for the Kavach results table."""
    return detect_file(_wav_bytes(audio), "clip.wav", "audio/wav")


def detect_file(raw: bytes, filename: str, mime: str = "application/octet-stream") -> dict:
    """Send an audio file as-is (WAV, MP3, M4A, OGG/Opus, WebM, FLAC). DetectifAI decodes it."""
    import httpx
    key = api_key()
    if not key:
        return {"status": "DetectifAI: not configured", "reason": "Set DETECTIF_API_KEY or create detectif.key"}
    t0 = time.time()
    try:
        r = httpx.post(URL, headers={"Authorization": f"Bearer {key}", "Idempotency-Key": uuid.uuid4().hex},
                       files={"file": (filename, raw, mime)},
                       data={"store_audio": "false"}, timeout=60)
    except httpx.HTTPError as e:
        return {"status": "DetectifAI: unable to check", "reason": f"Network error: {type(e).__name__}"}
    ms = int((time.time() - t0) * 1000)
    try:
        body = r.json()
    except ValueError:
        body = {}
    if r.status_code != 200:
        err = body.get("error", {}) if isinstance(body, dict) else {}
        code = err.get("code", "")
        reason = ERRORS.get(code) or err.get("message") or f"HTTP {r.status_code}"
        return {"status": "DetectifAI: unable to check", "reason": reason, "api_ms": ms}
    res = body.get("result", {})
    verdict = res.get("verdict")
    status = ("AI-generated voice (DetectifAI)" if verdict == "fake"
              else "Real voice (DetectifAI)" if verdict == "real"
              else f"DetectifAI: {verdict or 'no verdict'}")
    out = {"status": status, "score": res.get("score"), "speech_used_sec": res.get("scored_seconds"),
           "api_ms": ms, "verdict": verdict, "duration_sec": res.get("duration_seconds"),
           "segments": [{"start": s.get("start"), "end": s.get("end"), "score": s.get("score"), "verdict": s.get("verdict")}
                        for s in (res.get("segments") or [])][:60],
           "reason": "Score = likelihood of AI-generated speech (0-1); decision uses DetectifAI's verdict"}
    credits = body.get("credits") or {}
    if credits.get("balance") is not None:
        out["credits_left"] = credits["balance"]
    return out

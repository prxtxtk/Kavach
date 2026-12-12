"""Kavach voice analysis: transparent energy VAD + SpeechBrain ECAPA speaker embeddings.

All audio here is 16 kHz mono float32 in [-1, 1].
The model runs on CPU (small, ~80 MB) so it never competes with PhotoScan for GPU memory.
"""
from __future__ import annotations

import json
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .config import DATA, MODELS, load_settings

SR = 16000
FRAME = 480  # 30 ms
CONTACTS_FILE = DATA / "contacts.json"
RECORDINGS = DATA / "recordings"

_model = None
_model_lock = threading.Lock()
_model_error: str | None = None


# ---------------------------------------------------------------- model
def get_model():
    global _model, _model_error
    with _model_lock:
        if _model is None:
            try:
                from speechbrain.inference.speaker import EncoderClassifier
                from speechbrain.utils.fetching import LocalStrategy
                _model = EncoderClassifier.from_hparams(
                    source="speechbrain/spkrec-ecapa-voxceleb",
                    savedir=str(MODELS / "spkrec-ecapa-voxceleb"),
                    run_opts={"device": "cpu"},
                    local_strategy=LocalStrategy.COPY,
                )
                _model_error = None
            except Exception as e:  # missing weights / no internet on first run
                _model_error = f"{type(e).__name__}: {e}"
                raise
        return _model


def model_status() -> dict:
    present = (MODELS / "spkrec-ecapa-voxceleb" / "embedding_model.ckpt").exists()
    return {"loaded": _model is not None, "weights_present": present, "error": _model_error}


def embed(audio: np.ndarray) -> np.ndarray:
    import torch
    m = get_model()
    with torch.no_grad():
        e = m.encode_batch(torch.from_numpy(audio.astype(np.float32)).unsqueeze(0))
    v = e.squeeze().cpu().numpy().astype(np.float32)
    return v / (np.linalg.norm(v) + 1e-9)


def cosine(a: np.ndarray, b: np.ndarray) -> float:
    return float(np.dot(a, b) / (np.linalg.norm(a) * np.linalg.norm(b) + 1e-9))


# ---------------------------------------------------------------- quality / VAD
def frame_db(audio: np.ndarray) -> np.ndarray:
    n = len(audio) // FRAME
    if n == 0:
        return np.zeros(0)
    fr = audio[: n * FRAME].reshape(n, FRAME)
    rms = np.sqrt(np.mean(fr ** 2, axis=1) + 1e-12)
    return 20 * np.log10(rms + 1e-9)


def analyse_quality(audio: np.ndarray) -> dict:
    """Energy-based voice activity detection. Simple and explainable:
    a 30 ms frame counts as speech if it is >= 10 dB above the estimated noise floor
    and above an absolute floor of -50 dBFS."""
    db = frame_db(audio)
    if len(db) == 0:
        return {"duration": 0, "speech_sec": 0, "snr_db": 0, "clipped_pct": 0, "speech_mask": np.zeros(0, bool)}
    noise = float(np.percentile(db, 10))
    loud = float(np.percentile(db, 95))
    mask = (db > noise + 10) & (db > -50)
    # smooth: hangover of 3 frames so word gaps are kept
    m2 = mask.copy()
    for k in range(1, 4):
        m2[k:] |= mask[:-k]
    speech_db = db[m2]
    snr = float(np.mean(speech_db) - noise) if speech_db.size else 0.0
    clipped = float(np.mean(np.abs(audio) > 0.99) * 100)
    return {"duration": round(len(audio) / SR, 2), "speech_sec": round(float(m2.sum() * FRAME / SR), 2),
            "snr_db": round(snr, 1), "noise_floor_db": round(noise, 1), "peak_db": round(loud, 1),
            "clipped_pct": round(clipped, 2), "speech_mask": m2}


def speech_only(audio: np.ndarray, mask: np.ndarray) -> np.ndarray:
    n = len(mask)
    fr = audio[: n * FRAME].reshape(n, FRAME)
    return fr[mask].reshape(-1)


def usable_verdict(q: dict, min_speech: float) -> tuple[bool, str]:
    s = load_settings()
    dyn_range = q.get("peak_db", -120) - q.get("noise_floor_db", -120)
    loud_background = q.get("noise_floor_db", -120) > -45 and dyn_range < s["voice_min_snr_db"]
    if q["speech_sec"] < min_speech and loud_background:
        return False, f"Audio too noisy (background {q['noise_floor_db']:.0f} dBFS, speech does not stand out)"
    if q["speech_sec"] < 0.3:
        return False, "Silence - no speech detected"
    if q["speech_sec"] < min_speech:
        return False, f"Insufficient audio ({q['speech_sec']:.1f}s speech, need {min_speech:.1f}s)"
    if q["clipped_pct"] > 2:
        return False, "Audio is clipping (too loud / distorted)"
    if q["snr_db"] < s["voice_min_snr_db"]:
        return False, f"Audio too noisy (speech only {q['snr_db']:.0f} dB above background)"
    return True, "Usable"


# ---------------------------------------------------------------- contacts (enrolments)
def _load_contacts() -> dict:
    if CONTACTS_FILE.exists():
        return json.loads(CONTACTS_FILE.read_text())
    return {}


def _save_contacts(c: dict):
    CONTACTS_FILE.write_text(json.dumps(c, indent=1))


def list_contacts() -> list[dict]:
    out = []
    for cid, c in _load_contacts().items():
        out.append({k: v for k, v in c.items() if k != "embedding"} | {"id": cid})
    return out


def get_contact_embedding(cid: str) -> np.ndarray | None:
    c = _load_contacts().get(cid)
    return np.array(c["embedding"], dtype=np.float32) if c else None


def delete_contact(cid: str) -> bool:
    c = _load_contacts()
    if cid not in c:
        return False
    del c[cid]
    _save_contacts(c)
    d = RECORDINGS / cid
    if d.exists():
        for f in d.iterdir():
            f.unlink()
        d.rmdir()
    return True


@dataclass
class EnrolSession:
    name: str
    save_recordings: bool
    utterances: list = field(default_factory=list)  # (audio, quality)
    created: float = field(default_factory=time.time)


ENROL_SESSIONS: dict[str, EnrolSession] = {}


def enrol_start(name: str, consent: bool, save_recordings: bool) -> str:
    if not consent:
        raise ValueError("Consent is required before recording.")
    if not name.strip():
        raise ValueError("Name is required.")
    sid = secrets.token_urlsafe(12)
    ENROL_SESSIONS[sid] = EnrolSession(name.strip()[:60], save_recordings)
    return sid


def enrol_add(sid: str, audio: np.ndarray) -> dict:
    sess = ENROL_SESSIONS[sid]
    q = analyse_quality(audio)
    ok, reason = usable_verdict(q, min_speech=1.5)
    q2 = {k: v for k, v in q.items() if k != "speech_mask"}
    if ok:
        sess.utterances.append((audio, q))
    return {"usable": ok, "reason": reason, "quality": q2, "usable_count": len(sess.utterances)}


def enrol_finish(sid: str) -> dict:
    sess = ENROL_SESSIONS.pop(sid)
    if len(sess.utterances) < 3:
        ENROL_SESSIONS[sid] = sess
        raise ValueError("Need at least 3 usable utterances.")
    embs = [embed(speech_only(a, q["speech_mask"])) for a, q in sess.utterances]
    mean = np.mean(embs, axis=0)
    mean /= np.linalg.norm(mean)
    # self-consistency: each utterance vs mean of the others (helps judge threshold choice)
    consistency = []
    for i, e in enumerate(embs):
        others = np.mean([x for j, x in enumerate(embs) if j != i], axis=0)
        consistency.append(round(cosine(e, others), 3))
    cid = secrets.token_hex(6)
    rec = {"name": sess.name, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
           "utterances": len(embs), "speech_sec": round(sum(q["speech_sec"] for _, q in sess.utterances), 1),
           "self_consistency": consistency, "stores": "192-number voice embedding" +
           (" + raw recordings (opted in)" if sess.save_recordings else " only (no recordings kept)"),
           "embedding": mean.tolist()}
    c = _load_contacts()
    c[cid] = rec
    _save_contacts(c)
    if sess.save_recordings:
        import soundfile as sf
        d = RECORDINGS / cid
        d.mkdir(parents=True, exist_ok=True)
        for i, (a, _) in enumerate(sess.utterances):
            sf.write(d / f"utt{i}.wav", a, SR)
    return {"id": cid} | {k: v for k, v in rec.items() if k != "embedding"}


# ---------------------------------------------------------------- comparison
def classify(score: float) -> str:
    s = load_settings()
    if score >= s["voice_similar_threshold"]:
        return "Similar to enrolled voice"
    if score < s["voice_different_threshold"]:
        return "Different from enrolled voice"
    return "Unable to assess (score in uncertain zone)"


def compare_audio(audio: np.ndarray, cid: str) -> dict:
    s = load_settings()
    ref = get_contact_embedding(cid)
    if ref is None:
        return {"status": "Unable to assess", "reason": "No enrolled reference selected"}
    q = analyse_quality(audio)
    ok, reason = usable_verdict(q, s["voice_min_speech_sec"])
    qd = {k: v for k, v in q.items() if k != "speech_mask"}
    if not ok:
        status = ("Insufficient audio" if ("Insufficient" in reason or "Silence" in reason)
                  else "Audio too noisy" if "noisy" in reason or "clipping" in reason else "Unable to assess")
        return {"status": status, "reason": reason, "quality": qd}
    sp = speech_only(audio, q["speech_mask"])
    sp = sp[-int(s["voice_window_speech_sec"] * SR):]
    t0 = time.time()
    score = cosine(embed(sp), ref)
    return {"status": classify(score), "score": round(score, 3), "quality": qd,
            "speech_used_sec": round(len(sp) / SR, 1), "model_ms": int((time.time() - t0) * 1000),
            "thresholds": {"similar": s["voice_similar_threshold"], "different": s["voice_different_threshold"]}}


# ---------------------------------------------------------------- live stream buffer
class LiveAnalyser:
    """Per-participant rolling buffer for near-real-time analysis of call audio chunks."""

    def __init__(self, label: str):
        self.label = label
        self.buf = np.zeros(0, np.float32)
        self.last_run = 0.0
        self.received_sec = 0.0

    def push(self, pcm16: bytes):
        a = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        self.received_sec += len(a) / SR
        self.buf = np.concatenate([self.buf, a])[-SR * 20:]  # keep max 20 s (short-lived buffer)

    def due(self) -> bool:
        return time.time() - self.last_run >= load_settings()["voice_analysis_every_sec"] and len(self.buf) >= SR * 2

    def run(self, cid: str | None) -> dict:
        self.last_run = time.time()
        if not cid:
            return {"status": "Unable to assess", "reason": "No reference contact selected for this participant"}
        return compare_audio(self.buf.copy(), cid)

    def clear(self):
        self.buf = np.zeros(0, np.float32)

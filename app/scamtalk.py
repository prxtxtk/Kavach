"""Live "what are they asking for?" detection.

The consented call audio already reaching the laptop is transcribed locally (faster-whisper,
'base' model, CPU int8; nothing leaves the laptop) and each new line is matched against scam
phrases. Rules are plain regexes so every flag can explain itself.
"""
from __future__ import annotations

import re
import threading
import time

import numpy as np

from .config import MODELS, load_settings

SR = 16000

# (key, severity, label shown on screen, why it matters, pattern)
RULES = [
    ("otp", "high", "Asking for an OTP / code",
     "No bank, company or official ever asks you to read out an OTP. Sharing it lets them take money.",
     r"\botp\b|one[- ]time password|verification code|the code (you|that) (got|received|have received)|\b[46][- ]digit code|ओटीपी"),
    ("pin", "high", "Asking for your PIN, password or card details",
     "Your UPI PIN, ATM PIN, CVV or password are only for you. Anyone asking is a scammer.",
     r"\b(upi|atm|card)\s*pin\b|\bpin number\b|\bcvv\b|card number|net ?banking password|\bpassword\b"),
    ("remote", "high", "Asking you to install a screen-sharing app",
     "Apps like AnyDesk or TeamViewer let them see and control your phone, including your bank app.",
     r"any\s?desk|team\s?viewer|rust\s?desk|quick ?support|screen ?shar|install (this|the|an|that) app|download (this|the) app|\bapk\b"),
    ("arrest", "high", "Police / CBI / 'digital arrest' threat",
     "Police and agencies never arrest anyone over a phone or video call or ask for money to settle a case.",
     r"digital arrest|arrest warrant|under arrest|\bcbi\b|crime branch|cyber cell|narcotics|money laundering|enforcement directorate|\bed officer|customs (department|officer)|your parcel|drugs (were|found)|गिरफ्तार"),
    ("transfer", "high", "Asking you to move or send money",
     "'Safe account', 'fine', 'refundable deposit' and 'processing fee' are classic ways to make you pay.",
     r"safe account|transfer (the |your |all )?(money|amount|funds)|send (the |me )?money|pay (a |the )?(fine|penalty|fee)|processing fee|security deposit|refundable|gift ?card|scan (the|this) qr"),
    ("secrecy", "medium", "Telling you to keep it secret or stay on the line",
     "Scammers isolate you so no one can warn you. A real official is fine with you hanging up and calling back.",
     r"(don'?t|do not) (tell|inform) (anyone|anybody|your family)|keep (this|it) (secret|confidential)|(don'?t|do not) (disconnect|cut the call|hang up)|stay on the (line|call)"),
    ("urgency", "medium", "Rushing you",
     "Pressure to act 'right now' is meant to stop you from thinking or checking.",
     r"\bimmediately\b|right now|within (\d+|one|two|ten|30) (minutes|hours)|\burgent\b|last chance|account (will be |is )?(blocked|suspended|frozen|closed)"),
    ("kyc", "medium", "KYC / SIM / bill threat",
     "Banks and telecom companies don't block accounts over the phone; they never need your OTP to update KYC.",
     r"\bkyc\b|aadhaar|pan card|sim (card )?(will be )?(blocked|deactivated)|electricity (will be )?(cut|disconnected)|bill (is )?(overdue|pending)"),
    ("family", "medium", "Sudden emergency from a 'family member'",
     "Voice cloning makes 'I had an accident / lost my phone, send money' calls sound real. Call them back on their known number.",
     r"\baccident\b|in (the )?hospital|i'?m in trouble|lost my phone|this is my new number|bail"),
]
COMPILED = [(k, s, l, w, re.compile(p, re.I)) for k, s, l, w, p in RULES]


def scan(text: str) -> list[dict]:
    out = []
    for key, sev, label, why, rx in COMPILED:
        m = rx.search(text)
        if m:
            out.append({"key": key, "severity": sev, "label": label, "why": why, "match": m.group(0)})
    return out


# ---------------------------------------------------------------- speech-to-text
_model = None
_model_err: str | None = None
_lock = threading.Lock()


_device = "cpu"
_dll_handle = None
# Vocabulary hint: helps Whisper spell the words the scam rules look for (measured: removes most errors).
PROMPT = "Phone call in India. OTP, UPI PIN, KYC, Aadhaar, CBI, AnyDesk, digital arrest, safe account."


def get_model():
    """Whisper 'small' on the GPU (fp16, ~1 GB VRAM), else 'base' on the CPU (int8)."""
    global _model, _model_err, _device
    if _model is None:
        import os
        import sys
        global _dll_handle
        torch_lib = os.path.join(sys.prefix, "Lib", "site-packages", "torch", "lib")
        if os.path.isdir(torch_lib):  # cuBLAS/cuDNN DLLs shipped with PyTorch, loaded lazily by CTranslate2
            _dll_handle = os.add_dll_directory(torch_lib)  # keep the handle: dropping it unregisters the folder
            os.environ["PATH"] = torch_lib + os.pathsep + os.environ.get("PATH", "")
        from faster_whisper import WhisperModel
        root = str(MODELS / "whisper")
        try:
            _model, _device = WhisperModel("small", device="cuda", compute_type="float16", download_root=root), "cuda"
        except Exception:  # noqa: BLE001  no GPU / CUDA libraries -> CPU fallback
            try:
                _model, _device = WhisperModel("base", device="cpu", compute_type="int8", download_root=root), "cpu"
            except Exception as e:  # noqa: BLE001
                _model_err = f"{type(e).__name__}: {e}"
                raise
    return _model


def unload():
    """Free the GPU for PhotoGuard (4 GB cards can't hold both). Reloads on the next call (~2 s)."""
    global _model
    with _lock:
        _model = None
    import gc
    gc.collect()
    try:
        import torch
        torch.cuda.empty_cache()
    except Exception:
        pass


def status() -> dict:
    try:
        import faster_whisper  # noqa: F401
        installed = True
    except ImportError:
        installed = False
    return {"installed": installed, "loaded": _model is not None, "device": _device if _model else None,
            "model": ("small" if _device == "cuda" else "base") if _model else None, "error": _model_err}


def transcribe(audio: np.ndarray, context: str = "") -> str:
    """Transcribe one phrase (16 kHz mono float32). One at a time across all calls."""
    global _model, _device
    lang = load_settings().get("stt_language", "en")
    kw = dict(language=None if lang == "auto" else lang, beam_size=5, vad_filter=True,
              condition_on_previous_text=False, initial_prompt=(PROMPT + " " + context[-200:]).strip())
    with _lock:
        try:
            segs, _ = get_model().transcribe(audio.astype(np.float32), **kw)
            return _clean(list(segs))  # segments are lazy: errors surface here
        except RuntimeError:
            if _device != "cuda":
                raise
            from faster_whisper import WhisperModel  # GPU libraries failed at run time -> CPU from now on
            _model, _device = WhisperModel("base", device="cpu", compute_type="int8",
                                           download_root=str(MODELS / "whisper")), "cpu"
            segs, _ = _model.transcribe(audio.astype(np.float32), **kw)
            return _clean(list(segs))


# Phrases Whisper invents from silence or background noise (well-known hallucinations).
_FILLER = {"thank you", "thanks", "thank you very much", "thanks for watching", "thank you for watching", "you",
           "bye", "bye bye", "okay", "ok", "please subscribe", "subscribe", "so", "hmm", "oh"}


def _clean(segs) -> str:
    """Drop segments Whisper itself marks as probably-not-speech, low confidence or repetitive,
    then remove repeated sentences and lines that are only filler."""
    keep = [s.text.strip() for s in segs
            if s.no_speech_prob < 0.6 and s.avg_logprob > -1.0 and s.compression_ratio < 2.4]
    out, seen = [], set()
    for sent in re.split(r"(?<=[.!?])\s+", " ".join(keep)):
        key = re.sub(r"[^a-z0-9 ]", "", sent.lower()).strip()
        if not key or key in seen:
            continue
        seen.add(key)
        out.append(sent.strip())
    if all(re.sub(r"[^a-z0-9 ]", "", s.lower()).strip() in _FILLER for s in out):
        return ""
    return " ".join(out)[:400]


def _frame_db(a: np.ndarray, frame: int = 480) -> np.ndarray:
    n = len(a) // frame
    if n == 0:
        return np.zeros(0)
    f = a[: n * frame].reshape(n, frame)
    return 10 * np.log10(np.mean(f ** 2, axis=1) + 1e-12)


class LiveTranscriber:
    """Collects the participant's audio and cuts it at natural pauses (not mid-word), so each
    phrase is transcribed whole. Previous text is passed as context."""

    MIN_SEC, MAX_SEC, PAUSE_FRAMES = 2.5, 12.0, 13  # 13 x 30 ms = ~0.4 s of quiet

    def __init__(self):
        self.pending = np.zeros(0, np.float32)
        self.busy = False
        self.context = ""

    def push(self, pcm16: bytes):
        a = np.frombuffer(pcm16, dtype=np.int16).astype(np.float32) / 32768.0
        self.pending = np.concatenate([self.pending, a])[-SR * 30:]

    def take_chunk(self) -> np.ndarray | None:
        p = self.pending
        if self.busy or len(p) < self.MIN_SEC * SR:
            return None
        db = _frame_db(p)
        quiet = db < max(float(np.percentile(db, 95)) - 25.0, -55.0)
        cut, run = None, 0
        for i in range(len(quiet)):  # latest pause after MIN_SEC
            run = run + 1 if quiet[i] else 0
            if run >= self.PAUSE_FRAMES and i * 480 >= self.MIN_SEC * SR:
                cut = (i - run // 2) * 480
        if cut is None:
            if len(p) < self.MAX_SEC * SR:
                return None  # still talking: wait for a pause
            cut = int(self.MAX_SEC * SR)
        chunk, self.pending = p[:cut], p[cut:]
        return chunk

    def clear(self):
        self.pending = np.zeros(0, np.float32)
        self.context = ""


def timed_transcribe(audio: np.ndarray, context: str = "") -> tuple[str, int]:
    t0 = time.time()
    return transcribe(audio, context), int((time.time() - t0) * 1000)

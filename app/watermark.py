"""Recipient-specific invisible watermark using Adobe TrustMark (MIT licence).

We embed only a RANDOM copy identifier, never personal information. The mapping
copy-id -> recipient is stored locally in data/watermarks.json.
"""
from __future__ import annotations

import json
import secrets
import threading
import time

from PIL import Image

from .config import DATA, MODELS

RECORDS = DATA / "watermarks.json"
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_tm = None
_lock = threading.Lock()
_error: str | None = None


def available() -> bool:
    try:
        import trustmark  # noqa: F401
        return True
    except Exception:
        return False


def get_tm():
    global _tm, _error
    with _lock:
        if _tm is None:
            try:
                from trustmark import TrustMark
                _tm = TrustMark(verbose=False, model_type="Q", encoding_type=TrustMark.Encoding.BCH_5,
                                loadRemover=False, device="cpu")
                _error = None
            except Exception as e:
                _error = f"{type(e).__name__}: {e}"
                raise
    return _tm


def status() -> dict:
    return {"installed": available(), "loaded": _tm is not None, "error": _error}


def _records() -> dict:
    return json.loads(RECORDS.read_text()) if RECORDS.exists() else {}


def list_records() -> dict:
    return _records()


def delete_record(cid: str):
    r = _records(); r.pop(cid, None); RECORDS.write_text(json.dumps(r, indent=1))


def new_copy_id() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(8))


def embed(im: Image.Image, recipient_label: str, job: str) -> tuple[Image.Image, str]:
    tm = get_tm()
    cid = new_copy_id()
    out = tm.encode(im.convert("RGB"), cid, MODE="text")
    r = _records()
    r[cid] = {"recipient": recipient_label[:60], "job": job, "created": time.strftime("%Y-%m-%d %H:%M:%S")}
    RECORDS.write_text(json.dumps(r, indent=1))
    return out, cid


def decode(im: Image.Image) -> dict:
    tm = get_tm()
    secret, present, schema = tm.decode(im.convert("RGB"), MODE="text")
    if not present:
        return {"decoded": False, "message": "No identifier could be decoded. This does not prove the image "
                                             "was manipulated - watermarks can be lost through edits, crops or compression."}
    rec = _records().get(secret)
    if rec:
        return {"decoded": True, "copy_id": secret, "record": rec,
                "message": f"This identifier matches a copy prepared for '{rec['recipient']}' on {rec['created']}. "
                           "It does not prove who redistributed the file."}
    return {"decoded": True, "copy_id": secret, "record": None,
            "message": "An identifier was decoded but it is not in this laptop's distribution records "
                       "(could be a different system, or a decoding error)."}

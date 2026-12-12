"""Single local FastAPI server: static UI + WebRTC signalling + analysis + PhotoScan + documents."""
from __future__ import annotations

import asyncio
import io
import json
import secrets
import shutil
import threading
import time
import traceback
from pathlib import Path

import numpy as np
from fastapi import Body, FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image

from . import aicloak, cloak_judge, detectif, documents, imaging, messages, payments, photoscan, scamtalk, voice, watermark
from .config import DATA, STATIC, load_settings, save_settings

app = FastAPI(title="Kavach (local prototype)", docs_url=None, redoc_url=None)

# Feature status shown in the UI. Updated by hand ONLY after real tests (see TEST_REPORT.md).
FEATURES = {
    "call": ("Working", "Two-device WebRTC audio call over LAN, signalling via this laptop"),
    "enrol": ("Working", "Consented enrolment -> ECAPA voice embedding"),
    "speaker": ("Experimental", "Speaker similarity score; thresholds NOT calibrated"),
    "synthetic": ("Experimental", "DetectifAI cloud check, opt-in per call: consented clips leave the laptop "
                                  "(store_audio=false). Accuracy is vendor-reported, not tested by us"),
    "suspicious": ("Experimental", "Live scam-phrase detection: consented call audio is transcribed on this laptop "
                                   "(Whisper base) and matched against scam-phrase rules"),
    "guardian": ("Working", "Family guardian link: a trusted person's phone gets an alarm when the call is flagged"),
    "msg_check": ("Working", "Scam message checker: highlights risky phrases and lookalike links in pasted SMS/WhatsApp/email text"),
    "upi_qr": ("Working", "UPI QR / payment-request checker: decodes the QR offline and flags scam patterns"),
    "aicloak": ("Experimental", "fools held-out CLIP-L locally; did NOT fool Claude in our test; ChatGPT/Gemini/Grok must be tested by hand"),
    "photoguard": ("Experimental", "PhotoGuard encoder attack vs SD 1.5 inpainting only"),
    "transfer": ("Not implemented", "Transfer to independent models has not been established"),
    "metadata": ("Working", "EXIF/GPS removal with verification"),
    "redact": ("Working", "Manual box redaction"),
    "segmentation": ("Not implemented", "Automatic background segmentation - future work"),
    "watermark": ("Experimental", "TrustMark random copy-ID watermark"),
    "documents": ("Experimental", "Align + visual diff vs trusted original (images only)"),
    "ocr": ("Not implemented", "OCR text comparison - future work"),
    "pdf": ("Not implemented", "PDF support - future work"),
}


@app.get("/api/status")
def status():
    return {"features": {k: {"status": v[0], "detail": v[1]} for k, v in FEATURES.items()},
            "gpu": photoscan.cuda_info(), "voice_model": voice.model_status(),
            "aicloak": aicloak.status(),
            "photoscan_model": photoscan.pipe_status(), "watermark": watermark.status(),
            "detectif": {"configured": detectif.configured()}, "stt": scamtalk.status(), "settings": load_settings()}


@app.post("/api/settings")
def settings(updates: dict = Body(...)):
    return save_settings(updates)


# =================================================================== Kavach: rooms & signalling
class Peer:
    def __init__(self, ws: WebSocket, name: str, host: bool):
        self.id = secrets.token_hex(4)
        self.token = secrets.token_urlsafe(16)  # authorises this peer's audio-analysis upload
        self.ws = ws
        self.name = name
        self.host = host
        self.consent = False
        self.target_contact: str | None = None  # compare THIS peer's voice against this contact
        self.analyser = voice.LiveAnalyser(name)
        self.audio_ws: WebSocket | None = None
        self.busy = False
        self.dt_last_sec = 0.0   # analyser.received_sec at the last DetectifAI clip
        self.dt_busy = False
        self.stt = scamtalk.LiveTranscriber()

    def public(self):
        c = self.target_contact
        cname = next((x["name"] for x in voice.list_contacts() if x["id"] == c), None) if c else None
        return {"id": self.id, "name": self.name, "host": self.host, "consent": self.consent,
                "target_contact": c, "target_name": cname, "streaming": self.audio_ws is not None}


ROOMS: dict[str, dict[str, Peer]] = {}
ROOM_CREATED: dict[str, float] = {}
ROOM_DETECTIF: dict[str, bool] = {}  # host switched on the DetectifAI cloud check for this room
GUARDIANS: dict[str, dict[WebSocket, str]] = {}  # room -> guardian sockets -> guardian name
_ALERTED: dict[tuple, float] = {}  # (room, peer, kind) -> last alert time (throttle)


async def _to_guardians(rid: str, msg: dict):
    for g in list(GUARDIANS.get(rid, {})):
        try:
            await g.send_text(json.dumps(msg))
        except Exception:
            GUARDIANS.get(rid, {}).pop(g, None)


async def _guardian_alert(rid: str, peer, kind: str, title: str, detail: str):
    """Push an alarm to the family guardian(s) of this room, at most once per 20 s per person and kind."""
    key = (rid, peer.id, kind)
    if time.time() - _ALERTED.get(key, 0) < 20:
        return
    _ALERTED[key] = time.time()
    await _to_guardians(rid, {"type": "alert", "kind": kind, "name": peer.name, "title": title,
                              "detail": detail, "time": time.strftime("%H:%M:%S")})


@app.websocket("/ws/guardian/{rid}")
async def guardian(ws: WebSocket, rid: str, name: str = "Guardian"):
    """Receive-only link for a trusted family member: no audio, only status and alarms."""
    await ws.accept()
    if rid not in ROOMS:
        await ws.send_text(json.dumps({"type": "error", "message": "This call has ended or the link is wrong."}))
        await ws.close(); return
    GUARDIANS.setdefault(rid, {})[ws] = name.strip()[:40] or "Guardian"
    await _participants(rid)
    try:
        while True:
            await ws.receive_text()  # pings
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        GUARDIANS.get(rid, {}).pop(ws, None)
        if rid in ROOMS:
            await _participants(rid)


@app.post("/api/rooms")
def create_room():
    rid = secrets.token_urlsafe(9)  # unguessable room id = basic access control for the LAN demo
    ROOMS[rid] = {}
    ROOM_CREATED[rid] = time.time()
    return {"room": rid}


async def _broadcast(rid: str, msg: dict):
    for p in list(ROOMS.get(rid, {}).values()):
        try:
            await p.ws.send_text(json.dumps(msg))
        except Exception:
            pass


async def _participants(rid: str):
    people = [p.public() for p in ROOMS.get(rid, {}).values()]
    guardians = list(GUARDIANS.get(rid, {}).values())
    await _broadcast(rid, {"type": "participants", "list": people, "guardians": guardians,
                           "detectif": ROOM_DETECTIF.get(rid, False),
                           "detectif_configured": detectif.configured()})
    await _to_guardians(rid, {"type": "status", "people": [p["name"] for p in people],
                              "active": rid in ROOMS and len(people) > 0})


@app.websocket("/ws/signal/{rid}")
async def signal(ws: WebSocket, rid: str, name: str = "Guest"):
    await ws.accept()
    room = ROOMS.get(rid)
    if room is None:
        await ws.send_text(json.dumps({"type": "error", "message": "Room not found. Ask the host for a new link."}))
        await ws.close(); return
    if len(room) >= 2:
        await ws.send_text(json.dumps({"type": "error", "message": "Room is full (2 participants max)."}))
        await ws.close(); return
    peer = Peer(ws, name.strip()[:40] or "Guest", host=len(room) == 0)
    room[peer.id] = peer
    await ws.send_text(json.dumps({"type": "welcome", "peer_id": peer.id, "token": peer.token, "host": peer.host}))
    await _participants(rid)
    if len(room) == 2:  # the newcomer creates the WebRTC offer
        await ws.send_text(json.dumps({"type": "ready", "initiator": True}))
    try:
        while True:
            msg = json.loads(await ws.receive_text())
            t = msg.get("type")
            if t == "signal":  # relay SDP / ICE to the other peer only (server never touches media)
                for p in room.values():
                    if p.id != peer.id:
                        await p.ws.send_text(json.dumps({"type": "signal", "from": peer.id, "data": msg["data"]}))
            elif t == "consent":
                peer.consent = bool(msg.get("value"))
                if not peer.consent:
                    peer.analyser.clear(); peer.stt.clear()
                    if peer.audio_ws:
                        try: await peer.audio_ws.close()
                        except Exception: pass
                await _participants(rid)
            elif t == "set_target":
                tgt = room.get(msg.get("peer_id"))
                if tgt:
                    tgt.target_contact = msg.get("contact_id") or None
                    tgt.analyser.clear()
                    await _participants(rid)
            elif t == "detectif":  # only the host may switch the cloud check on/off
                if peer.host:
                    on = bool(msg.get("value")) and detectif.configured()
                    ROOM_DETECTIF[rid] = on
                    for p in room.values():
                        p.dt_last_sec = p.analyser.received_sec  # first clip after a fresh window
                    await _participants(rid)
            elif t == "ping":
                await ws.send_text(json.dumps({"type": "pong"}))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        room.pop(peer.id, None)
        peer.analyser.clear()
        if peer.audio_ws:
            try: await peer.audio_ws.close()
            except Exception: pass
        await _broadcast(rid, {"type": "peer_left", "peer_id": peer.id, "name": peer.name})
        await _participants(rid)
        peer.stt.clear()
        if not room:
            ROOMS.pop(rid, None); ROOM_CREATED.pop(rid, None); ROOM_DETECTIF.pop(rid, None)
            await _to_guardians(rid, {"type": "status", "people": [], "active": False})


@app.websocket("/ws/audio/{rid}/{pid}")
async def audio_in(ws: WebSocket, rid: str, pid: str, token: str = ""):
    """Analysis path: the consenting client sends ITS OWN microphone audio (16 kHz int16 PCM)
    to this laptop. This is separate from the peer-to-peer WebRTC audio, which the server never sees."""
    await ws.accept()
    peer = ROOMS.get(rid, {}).get(pid)
    if not peer or not secrets.compare_digest(peer.token, token):
        await ws.close(code=4403); return
    if not peer.consent:
        await ws.send_text(json.dumps({"error": "consent required"})); await ws.close(code=4401); return
    if peer.host:  # only the other person (the caller) is checked; the host's own voice is never analysed
        await ws.send_text(json.dumps({"error": "host audio is not analysed"})); await ws.close(code=4402); return
    peer.audio_ws = ws
    await _participants(rid)
    try:
        while True:
            data = await ws.receive_bytes()
            if not peer.consent:
                break
            peer.analyser.push(data)
            peer.stt.push(data)
            _maybe_stt(rid, peer)
            if peer.analyser.due() and not peer.busy:
                peer.busy = True
                received_at = time.time()
                asyncio.create_task(_run_analysis(rid, peer, received_at))
            s = load_settings()
            if (ROOM_DETECTIF.get(rid) and not peer.dt_busy
                    and peer.analyser.received_sec - peer.dt_last_sec >= s["detectif_every_sec"]):
                peer.dt_last_sec = peer.analyser.received_sec
                clip = peer.analyser.buf[-int(s["detectif_window_sec"] * voice.SR):].copy()
                if voice.analyse_quality(clip)["speech_sec"] >= s["detectif_min_speech_sec"]:
                    peer.dt_busy = True  # otherwise: too little speech, skip without spending credits
                    asyncio.create_task(_run_detectif(rid, peer, clip, time.time()))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        peer.audio_ws = None
        peer.analyser.clear()  # short-lived buffer: discard on stop
        await _participants(rid)


async def _run_analysis(rid: str, peer: Peer, received_at: float):
    try:
        res = await asyncio.to_thread(peer.analyser.run, peer.target_contact)
    except Exception as e:
        res = {"status": "Unable to assess", "reason": f"Model error: {type(e).__name__}: {e}"}
    finally:
        peer.busy = False
    res["latency_ms"] = int((time.time() - received_at) * 1000)
    await _broadcast(rid, {"type": "analysis", "peer_id": peer.id, "name": peer.name,
                           "time": time.strftime("%H:%M:%S"), "result": res})


async def _run_detectif(rid: str, peer: Peer, clip: np.ndarray, received_at: float):
    try:
        res = await asyncio.to_thread(detectif.detect, clip)
    except Exception as e:
        res = {"status": "DetectifAI: unable to check", "reason": f"{type(e).__name__}: {e}"}
    finally:
        peer.dt_busy = False
    res["latency_ms"] = int((time.time() - received_at) * 1000)
    res["source"] = "DetectifAI"
    await _broadcast(rid, {"type": "analysis", "peer_id": peer.id, "name": peer.name,
                           "time": time.strftime("%H:%M:%S"), "result": res})
    if res.get("verdict") == "fake":
        await _guardian_alert(rid, peer, "ai_voice", f"AI-generated voice on {peer.name}'s side",
                              f"DetectifAI rated the voice {res.get('score', 0) * 100:.1f}% likely AI-generated.")


def _maybe_stt(rid: str, peer: Peer):
    """Start transcribing the next waiting chunk, skipping chunks that are mostly silence."""
    while True:
        chunk = peer.stt.take_chunk()
        if chunk is None:
            return
        if voice.analyse_quality(chunk)["speech_sec"] >= 1.0:
            peer.stt.busy = True
            asyncio.create_task(_run_stt(rid, peer, chunk))
            return


async def _run_stt(rid: str, peer: Peer, chunk: np.ndarray):
    """Transcribe one chunk of consented call audio locally and flag scam phrases."""
    try:
        text, ms = await asyncio.to_thread(scamtalk.timed_transcribe, chunk, peer.stt.context)
        if text:
            peer.stt.context = (peer.stt.context + " " + text)[-400:]
    except Exception as e:
        text, ms = "", 0
        await _broadcast(rid, {"type": "transcript", "peer_id": peer.id, "name": peer.name, "time": time.strftime("%H:%M:%S"),
                               "text": "", "flags": [], "error": f"Speech-to-text unavailable: {type(e).__name__}"})
    finally:
        peer.stt.busy = False
        if peer.consent:
            _maybe_stt(rid, peer)  # chunks that arrived while we were busy
    if not text:
        return
    flags = scamtalk.scan(text)
    await _broadcast(rid, {"type": "transcript", "peer_id": peer.id, "name": peer.name,
                           "time": time.strftime("%H:%M:%S"), "text": text, "flags": flags, "stt_ms": ms})
    high = [f for f in flags if f["severity"] == "high"]
    if high:
        await _guardian_alert(rid, peer, "talk_" + high[0]["key"], f"{peer.name}'s caller: {high[0]['label']}",
                              f"Heard: “{text[:140]}”")


# =================================================================== Kavach: enrolment
def _pcm(b: bytes) -> np.ndarray:
    return np.frombuffer(b, dtype=np.int16).astype(np.float32) / 32768.0


@app.get("/api/contacts")
def contacts():
    return voice.list_contacts()


@app.delete("/api/contacts/{cid}")
def contact_delete(cid: str):
    if not voice.delete_contact(cid):
        raise HTTPException(404, "Not found")
    return {"deleted": cid}


@app.post("/api/enrol/start")
def enrol_start(body: dict = Body(...)):
    try:
        return {"session": voice.enrol_start(body.get("name", ""), bool(body.get("consent")),
                                             bool(body.get("save_recordings")))}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/enrol/{sid}/utterance")
async def enrol_utt(sid: str, file: UploadFile = File(...)):
    if sid not in voice.ENROL_SESSIONS:
        raise HTTPException(404, "Enrolment session expired")
    return await asyncio.to_thread(voice.enrol_add, sid, _pcm(await file.read()))


@app.post("/api/enrol/{sid}/finish")
async def enrol_finish(sid: str):
    if sid not in voice.ENROL_SESSIONS:
        raise HTTPException(404, "Enrolment session expired")
    try:
        return await asyncio.to_thread(voice.enrol_finish, sid)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/enrol/{sid}/cancel")
def enrol_cancel(sid: str):
    voice.ENROL_SESSIONS.pop(sid, None)
    return {"cancelled": True}


@app.post("/api/voice/ai-check-file")
async def ai_check_file(file: UploadFile = File(...)):
    """Check a received voice note / recording for an AI-generated voice (DetectifAI, cloud).
    The file is forwarded once with store_audio=false and not kept on this laptop."""
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "Empty file")
    if len(raw) > 100 * 2 ** 20:
        raise HTTPException(400, "File too large (DetectifAI limit is 100 MB)")
    res = await asyncio.to_thread(detectif.detect_file, raw, file.filename or "voice_note",
                                  file.content_type or "application/octet-stream")
    res["source"] = f"VOICE NOTE: {file.filename}"
    return res


@app.post("/api/voice/compare-file")
async def compare_file(contact_id: str = Form(...), file: UploadFile = File(...)):
    """PRERECORDED test path (clearly labelled in the UI). Accepts WAV/FLAC/OGG."""
    import soundfile as sf
    import torch
    import torchaudio.functional as AF
    try:
        a, sr = sf.read(io.BytesIO(await file.read()), dtype="float32", always_2d=True)
    except Exception:
        raise HTTPException(400, "Could not read audio file (use WAV/FLAC/OGG)")
    a = a.mean(axis=1)
    if sr != voice.SR:
        a = AF.resample(torch.from_numpy(a), sr, voice.SR).numpy()
    res = await asyncio.to_thread(voice.compare_audio, a, contact_id)
    res["source"] = f"PRERECORDED FILE: {file.filename}"
    return res


# =================================================================== PhotoScan
PS_DIR = DATA / "photoscan"
PS_DIR.mkdir(exist_ok=True)
JOBS: dict[str, dict] = {}
GPU_BUSY = threading.Lock()


def _job_dir(job: str) -> Path:
    d = PS_DIR / job
    if not job.isalnum() or not d.exists():
        raise HTTPException(404, "Unknown job")
    return d


def _friendly(e: Exception) -> str:
    n = type(e).__name__
    if "OutOfMemory" in n:
        return "GPU out of memory. Close other GPU applications or reduce image size/iterations, then retry."
    if "local_files_only" in str(e) or "does not appear to have" in str(e) or n in ("OSError", "LocalEntryNotFoundError"):
        return f"Model weights missing - run setup.ps1 (download step). Detail: {n}: {str(e)[:200]}"
    return f"{n}: {str(e)[:300]}"


@app.post("/api/photoscan/upload")
async def ps_upload(file: UploadFile = File(...)):
    raw = await file.read()
    try:
        im, fmt = imaging.load_upload(raw)
    except imaging.InvalidImage as e:
        raise HTTPException(400, str(e))
    job = secrets.token_hex(6)
    d = PS_DIR / job
    d.mkdir()
    (d / f"upload.{fmt.lower()}").write_bytes(raw)  # original retained until user deletes
    before = imaging.inspect_metadata(im)
    findings = imaging.privacy_findings(im)
    clean = imaging.clean(im)
    clean.save(d / "clean.png")
    JOBS[job] = {"state": "uploaded", "before": before}
    return {"job": job, "metadata_before": before, "findings": findings, "size": list(clean.size)}


@app.post("/api/message/check")
def message_check(body: dict = Body(...)):
    """Scam message checker. The text is analysed in memory and not stored."""
    text = (body.get("text") or "").strip()
    if not text:
        raise HTTPException(400, "Paste the message text first.")
    return messages.check(text)


@app.post("/api/payment/check-qr")
async def payment_check_qr(file: UploadFile = File(...), intent: str = Form("unsure")):
    """Decode a payment QR from a photo/screenshot and explain what scanning it would do. Nothing is stored."""
    try:
        im, _ = imaging.load_upload(await file.read())
    except imaging.InvalidImage as e:
        raise HTTPException(400, str(e))
    found = await asyncio.to_thread(payments.decode, im)
    if not found:
        raise HTTPException(422, "No QR code found. Crop closer to the QR code or use a sharper screenshot.")
    return {"intent": intent, "results": [payments.check(t, intent if intent in payments.INTENTS else "unsure") for t in found]}


@app.post("/api/photo/{job}/share")
def photo_share(job: str, body: dict = Body(...)):
    """'Find who leaked it': make one invisibly-marked copy of the cleaned photo per recipient."""
    d = _job_dir(job)
    rec = (body.get("recipient") or "").strip()[:40]
    if not rec:
        raise HTTPException(400, "Recipient name required")
    try:
        out, cid = watermark.embed(Image.open(d / "clean.png").convert("RGB"), rec, job)
    except Exception as e:
        raise HTTPException(500, _friendly(e))
    name = f"share_{cid}.png"
    out.save(d / name)
    return {"copy_id": cid, "recipient": rec, "url": f"/api/photoscan/{job}/file/{name}"}


@app.get("/api/photoscan/{job}/file/{name}")
def ps_file(job: str, name: str):
    d = _job_dir(job)
    p = (d / name).resolve()
    if p.parent != d.resolve() or not p.exists():
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "no-store"})


@app.post("/api/photoscan/{job}/redact")
def ps_redact(job: str, body: dict = Body(...)):
    d = _job_dir(job)
    im = Image.open(d / "clean.png").convert("RGB")
    out = imaging.redact(im, body.get("boxes", []), body.get("mode", "pixelate"))
    out.save(d / "redacted.png")
    return {"ok": True, "file": "redacted.png"}


@app.post("/api/photoscan/{job}/protect")
def ps_protect(job: str, body: dict = Body(...)):
    d = _job_dir(job)
    scamtalk.unload()  # PhotoGuard needs ~3.6 GB; free the call transcriber's VRAM first
    if not GPU_BUSY.acquire(blocking=False):
        raise HTTPException(409, "The GPU is busy with another job. Wait for it to finish.")
    s = load_settings()
    iters = int(body.get("iters", s["photoscan_iters"]))
    eps = float(body.get("eps", s["photoscan_eps"]))
    recipient = (body.get("watermark_recipient") or "").strip()
    use_red = bool(body.get("use_redacted")) and (d / "redacted.png").exists()
    st = JOBS.setdefault(job, {})
    st.update({"state": "running", "phase": "loading model", "progress": 0, "error": None})

    def work():
        try:
            base = Image.open(d / ("redacted.png" if use_red else "clean.png")).convert("RGB")
            prep = photoscan.prepare(base, s["photoscan_size"])
            steps = ["metadata removed + orientation fixed", "redaction applied" if use_red else "no redaction",
                     f"centre-crop/resize to {s['photoscan_size']}px"]
            wm_id = None
            if recipient:
                st["phase"] = "embedding watermark"
                prep, wm_id = watermark.embed(prep, recipient, job)
                steps.append(f"watermark copy-id {wm_id} embedded")
            prep.save(d / "prepared.png")
            st["phase"] = "loading Stable Diffusion"
            aicloak.unload(); cloak_judge.unload()
            photoscan.get_pipe()
            st["phase"] = "computing adversarial perturbation"

            def prog(i, n, loss):
                st["progress"] = i / n
                st["loss"] = round(loss, 2)
            prot, info = photoscan.immunize(prep, eps, s["photoscan_step"], iters, prog)
            steps.append("adversarial perturbation (last, so later steps don't wash it out)")
            prot.save(d / "protected.png")
            reloaded = Image.open(d / "protected.png").convert("RGB")
            photoscan.random_noise_control(prep, eps).save(d / "noise_control.png")
            res = {"protect": info, "order": steps, "watermark_id": wm_id,
                   "visual_change_vs_unprotected": photoscan.metrics(prep, reloaded),
                   "dimensions": list(reloaded.size)}
            if wm_id:
                res["watermark_after_perturbation"] = watermark.decode(reloaded)
            st.update({"state": "protected", "phase": "done", "progress": 1, "result": res})
        except Exception as e:
            traceback.print_exc()
            st.update({"state": "error", "error": _friendly(e)})
        finally:
            GPU_BUSY.release()

    threading.Thread(target=work, daemon=True).start()
    return {"started": True}


@app.post("/api/photoscan/{job}/cloak")
def ps_cloak(job: str, body: dict = Body(...)):
    """Multi-model AI cloak (aimed at assistants such as ChatGPT/Gemini/Claude/Grok), then held-out judging."""
    d = _job_dir(job)
    if not GPU_BUSY.acquire(blocking=False):
        raise HTTPException(409, "The GPU is busy with another job. Wait for it to finish.")
    s = load_settings()
    decoy = body.get("decoy", s["cloak_decoy"])
    eps = float(body.get("eps_255", s["cloak_eps_255"])) / 255
    iters = int(body.get("iters", s["cloak_iters"]))
    true_label = (body.get("true_label") or "a person").strip()[:80]
    recipient = (body.get("watermark_recipient") or "").strip()
    use_red = bool(body.get("use_redacted")) and (d / "redacted.png").exists()
    st = JOBS.setdefault(job, {})
    st.update({"cloak_state": "running", "cloak_phase": "loading models", "cloak_progress": 0, "cloak_error": None})

    def work():
        try:
            photoscan.unload()  # SD 1.5 needs ~3.5 GB; never hold both on a 4 GB GPU
            base = Image.open(d / ("redacted.png" if use_red else "clean.png")).convert("RGB")
            steps = ["metadata removed + orientation fixed", "redaction applied" if use_red else "no redaction"]
            wm_id = None
            if recipient:
                st["cloak_phase"] = "embedding watermark"
                base, wm_id = watermark.embed(base, recipient, job)
                steps.append(f"watermark copy-id {wm_id} embedded")
            st["cloak_phase"] = "computing multi-model cloak"

            def prog(i, n, loss):
                st["cloak_progress"] = i / n
                st["cloak_loss"] = round(loss, 3)
            out, info = aicloak.cloak(base, decoy=decoy, eps=eps, iters=iters, out_max=aicloak.OUT_MAX, progress=prog)
            steps.append("multi-model cloak (last, so later steps don't wash it out)")
            out.save(d / "cloaked.png")
            cl = Image.open(d / "cloaked.png").convert("RGB")
            ref = aicloak._fit(base, aicloak.OUT_MAX)  # same size the cloak was written at
            ref.save(d / "cloak_before.png")
            sur = aicloak.surrogate_scores(cl, ref, decoy)
            aicloak.unload()
            st["cloak_phase"] = "testing with held-out AI judges"
            variants = {"before": ref, "cloaked_png": cl, "cloaked_jpeg_q70": photoscan.jpeg(cl, 70),
                        "cloaked_resize_50pct": photoscan.resize_roundtrip(cl, 0.5)}
            for k, v in variants.items():
                v.save(d / f"cloakv_{k}.png")
            jr = cloak_judge.judge(variants, true_label, decoy)
            cloak_judge.unload()
            res = {"cloak": info, "order": steps, "watermark_id": wm_id, "surrogate_whitebox": sur, "heldout": jr,
                   "visual_change": photoscan.metrics(ref, cl),
                   "limits": "Judges are local open models never used to build the cloak. Passing them is evidence of "
                             "transfer, not proof: test ChatGPT/Gemini/Claude/Grok yourself with a non-private photo. "
                             "In our own test Claude still recognised the cloaked astronaut."}
            if wm_id:
                res["watermark_after_cloak"] = watermark.decode(cl)
            (d / "cloak.json").write_text(json.dumps(res, indent=2))
            st.update({"cloak_state": "done", "cloak_phase": "done", "cloak_progress": 1, "cloak_result": res})
        except Exception as e:
            traceback.print_exc()
            st.update({"cloak_state": "error", "cloak_error": _friendly(e)})
            aicloak.unload(); cloak_judge.unload()
        finally:
            GPU_BUSY.release()

    threading.Thread(target=work, daemon=True).start()
    return {"started": True}


@app.get("/api/photoscan/{job}/progress")
def ps_progress(job: str):
    _job_dir(job)
    return JOBS.get(job, {"state": "unknown"})


@app.post("/api/photoscan/{job}/evaluate")
def ps_evaluate(job: str, body: dict = Body(...)):
    d = _job_dir(job)
    if not (d / "protected.png").exists():
        raise HTTPException(400, "Protect the image first")
    scamtalk.unload()
    if not GPU_BUSY.acquire(blocking=False):
        raise HTTPException(409, "The GPU is busy with another job.")
    prompt = (body.get("prompt") or "a person in a prison cell, photo").strip()[:200]
    seed = int(body.get("seed", 1234)); steps = int(body.get("steps", 30))
    guidance = float(body.get("guidance", 7.5)); mask_kind = body.get("mask", "background")
    transforms = body.get("transforms", ["jpeg85", "resize50"])
    noise = bool(body.get("noise_control", True))
    st = JOBS.setdefault(job, {})
    st.update({"eval_state": "running", "eval_phase": "starting", "eval_error": None})

    def work():
        try:
            aicloak.unload(); cloak_judge.unload()
            size = load_settings()["photoscan_size"]
            prep = Image.open(d / "prepared.png").convert("RGB")
            prot_file = Image.open(d / "protected.png").convert("RGB")  # the SAVED, exported file
            variants = {"unprotected": prep, "protected_png": prot_file}
            if "jpeg85" in transforms: variants["protected_jpeg_q85"] = photoscan.jpeg(prot_file, 85)
            if "jpeg70" in transforms: variants["protected_jpeg_q70"] = photoscan.jpeg(prot_file, 70)
            if "resize50" in transforms: variants["protected_resize_50pct"] = photoscan.resize_roundtrip(prot_file, 0.5)
            if noise and (d / "noise_control.png").exists():
                variants["random_noise_control"] = Image.open(d / "noise_control.png").convert("RGB")
            mask = photoscan.make_mask(mask_kind, size)
            keep = Image.eval(mask, lambda v: 255 - v)
            mask.save(d / "mask.png")
            edits, rows = {}, {}
            for i, (name, im) in enumerate(variants.items()):
                st["eval_phase"] = f"editing {name} ({i + 1}/{len(variants)})"
                im.save(d / f"in_{name}.png")
                t = time.time()
                e = photoscan.edit(im, mask, prompt, seed, steps, guidance)
                e.save(d / f"edit_{name}.png")
                edits[name] = e
                rows[name] = {"edit_seconds": round(time.time() - t, 1),
                              "input_vs_unprotected": photoscan.metrics(prep, im)}
            for name, e in edits.items():
                r = rows[name]
                r["edit_vs_unprotected_edit"] = photoscan.metrics(edits["unprotected"], e)
                r["person_region_vs_input"] = photoscan.masked_metrics(prep, e, keep)
                if name != "unprotected":
                    # Heuristic disruption flag. Human judgement of the images is the real test.
                    r["disrupted_heuristic"] = r["edit_vs_unprotected_edit"]["ssim"] < 0.5
                wm = (JOBS.get(job, {}).get("result") or {}).get("watermark_id")
                if wm and name.startswith("protected"):
                    try:
                        dec = watermark.decode(variants[name])
                        r["watermark_decoded"] = dec.get("copy_id") == wm
                    except Exception as ex:
                        r["watermark_decoded"] = f"error: {ex}"
            st.update({"eval_state": "done", "eval_phase": "done", "eval": {
                "model": load_settings()["photoscan_model"], "method": "PhotoGuard encoder attack (PGD, L-inf)",
                "settings": {"prompt": prompt, "seed": seed, "steps": steps, "guidance": guidance, "mask": mask_kind},
                "rows": rows, "transfer": "Transfer to independent models has not been established."}})
            (d / "evaluation.json").write_text(json.dumps(st["eval"], indent=2))
        except Exception as e:
            traceback.print_exc()
            st.update({"eval_state": "error", "eval_error": _friendly(e)})
        finally:
            GPU_BUSY.release()

    threading.Thread(target=work, daemon=True).start()
    return {"started": True}


@app.get("/api/photoscan/{job}/export")
def ps_export(job: str, which: str = "protected", fmt: str = "png"):
    d = _job_dir(job)
    src = {"protected": "protected.png", "clean": "clean.png", "redacted": "redacted.png",
           "watermarked": "watermarked.png", "cloaked": "cloaked.png"}.get(which)
    if not src or not (d / src).exists():
        raise HTTPException(404, "Nothing to export yet")
    im = Image.open(d / src).convert("RGB")
    f = "JPEG" if fmt.lower() in ("jpg", "jpeg") else "PNG"
    data = imaging.encode(im, f)
    name = f"photoscan_{which}.{ 'jpg' if f == 'JPEG' else 'png'}"
    return Response(data, media_type="image/jpeg" if f == "JPEG" else "image/png",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/photoscan/{job}/verify-export")
def ps_verify_export(job: str, which: str = "protected", fmt: str = "png"):
    """Re-open the exact bytes we export and list what metadata remains."""
    d = _job_dir(job)
    src = {"protected": "protected.png", "clean": "clean.png", "redacted": "redacted.png",
           "watermarked": "watermarked.png", "cloaked": "cloaked.png"}.get(which)
    if not src or not (d / src).exists():
        raise HTTPException(404)
    f = "JPEG" if fmt.lower() in ("jpg", "jpeg") else "PNG"
    data = imaging.encode(Image.open(d / src).convert("RGB"), f)
    return {"export_bytes": len(data), "metadata_after": imaging.inspect_metadata(Image.open(io.BytesIO(data)))}


@app.post("/api/photoscan/{job}/watermark")
def ps_watermark_only(job: str, body: dict = Body(...)):
    d = _job_dir(job)
    rec = (body.get("recipient") or "").strip()
    if not rec:
        raise HTTPException(400, "Recipient label required")
    base = Image.open(d / ("redacted.png" if body.get("use_redacted") and (d / "redacted.png").exists()
                            else "clean.png")).convert("RGB")
    try:
        out, cid = watermark.embed(base, rec, job)
    except Exception as e:
        raise HTTPException(500, _friendly(e))
    out.save(d / "watermarked.png")
    check = watermark.decode(Image.open(d / "watermarked.png"))
    jp = watermark.decode(photoscan.jpeg(out, 80))
    return {"copy_id": cid, "file": "watermarked.png", "decode_png": check, "decode_after_jpeg80": jp,
            "visual_change": photoscan.metrics(base, out)}


@app.post("/api/watermark/decode")
async def wm_decode(file: UploadFile = File(...)):
    try:
        im, _ = imaging.load_upload(await file.read())
    except imaging.InvalidImage as e:
        raise HTTPException(400, str(e))
    try:
        return await asyncio.to_thread(watermark.decode, imaging.clean(im))
    except Exception as e:
        raise HTTPException(500, _friendly(e))


@app.get("/api/watermark/records")
def wm_records():
    return watermark.list_records()


@app.delete("/api/photoscan/{job}")
def ps_delete(job: str, include_original: bool = False):
    d = _job_dir(job)
    for f in d.iterdir():
        if include_original or not f.name.startswith("upload."):
            f.unlink()
    if include_original:
        d.rmdir(); JOBS.pop(job, None)
    return {"deleted": job, "original_kept": not include_original}


@app.post("/api/photoscan/unload")
def ps_unload():
    photoscan.unload()
    aicloak.unload(); cloak_judge.unload()
    return {"unloaded": True, "gpu": photoscan.cuda_info()}


# =================================================================== Documents
DOC_DIR = DATA / "documents"
DOC_DIR.mkdir(exist_ok=True)


@app.post("/api/documents/reference")
async def doc_ref(label: str = Form(""), file: UploadFile = File(...)):
    raw = await file.read()
    try:
        imaging.load_upload(raw)
    except imaging.InvalidImage as e:
        raise HTTPException(400, str(e))
    did = secrets.token_hex(5)
    d = DOC_DIR / did
    d.mkdir()
    (d / "reference.bin").write_bytes(raw)
    (d / "meta.json").write_text(json.dumps({"label": label[:60] or file.filename, "filename": file.filename,
                                             "sha256": documents.sha256(raw), "saved": time.strftime("%Y-%m-%d %H:%M")}))
    return {"id": did}


@app.get("/api/documents")
def doc_list():
    out = []
    for d in DOC_DIR.iterdir():
        if (d / "meta.json").exists():
            out.append({"id": d.name} | json.loads((d / "meta.json").read_text()))
    return out


@app.get("/api/documents/{did}/reference")
def doc_ref_file(did: str):
    p = DOC_DIR / did / "reference.bin"
    if not did.isalnum() or not p.exists():
        raise HTTPException(404)
    return Response(p.read_bytes(), media_type="image/*")


@app.post("/api/documents/{did}/compare")
async def doc_compare(did: str, sensitivity: int = Form(40), file: UploadFile = File(...)):
    p = DOC_DIR / did / "reference.bin"
    if not did.isalnum() or not p.exists():
        raise HTTPException(404)
    raw = await file.read()
    try:
        imaging.load_upload(raw)
        res, overlay = await asyncio.to_thread(documents.compare, p.read_bytes(), raw, sensitivity)
    except (imaging.InvalidImage, ValueError) as e:
        raise HTTPException(400, str(e))
    if overlay:
        (DOC_DIR / did / "overlay.png").write_bytes(overlay)
        res["overlay"] = f"/api/documents/{did}/overlay?t={time.time()}"
    return res


@app.get("/api/documents/{did}/overlay")
def doc_overlay(did: str):
    p = DOC_DIR / did / "overlay.png"
    if not did.isalnum() or not p.exists():
        raise HTTPException(404)
    return FileResponse(p, headers={"Cache-Control": "no-store"})


@app.delete("/api/documents/{did}")
def doc_delete(did: str):
    d = DOC_DIR / did
    if did.isalnum() and d.exists():
        shutil.rmtree(d)
    return {"deleted": did}


# =================================================================== delete everything
@app.delete("/api/data")
def delete_all():
    for sub in ("photoscan", "documents", "recordings"):
        p = DATA / sub
        if p.exists():
            shutil.rmtree(p)
        p.mkdir()
    for f in ("contacts.json", "watermarks.json"):
        (DATA / f).unlink(missing_ok=True)
    JOBS.clear()
    voice.ENROL_SESSIONS.clear()
    return {"deleted": "contacts, recordings, photos, documents, watermark records"}


@app.get("/api/lan")
def lan():
    """LAN IPv4 addresses of this laptop, so the share link/QR never points at 'localhost'."""
    from . import certs
    return {"ips": certs.lan_ipv4s()}


@app.get("/api/qr")
def qr(data: str):
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(data[:300], image_factory=qrcode.image.svg.SvgPathImage)
    return Response(img.to_string(), media_type="image/svg+xml")


@app.get("/")
def index():
    return HTMLResponse((STATIC / "index.html").read_text(encoding="utf-8"),
                        headers={"Cache-Control": "no-store"})


app.mount("/static", StaticFiles(directory=STATIC), name="static")

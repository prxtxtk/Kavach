"""Offline voice-pipeline test (no browser). Uses SYNTHETIC Windows-TTS samples - clearly labelled.

Enrol 'david' from utterances 0-2, then compare:
  - david utt 3, 4  (same synthetic voice, unseen sentences)   -> expect Similar
  - zira  utt 3, 4  (different synthetic voice)                -> expect Different
  - 4 s of silence                                             -> expect Insufficient audio
  - 1 s of speech                                              -> expect Insufficient audio
  - david utt 3 + heavy noise                                  -> expect Audio too noisy
Also exercises the live LiveAnalyser path by streaming int16 chunks.
"""
import json
import sys
from pathlib import Path

import numpy as np
import soundfile as sf

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import voice  # noqa: E402
from app.config import DATA  # noqa: E402

S = DATA / "tests" / "voice_samples"
load = lambda n: sf.read(S / f"{n}.wav", dtype="float32")[0]
results = {"note": "SYNTHETIC Windows TTS voices used to exercise the pipeline; not real speakers."}

sid = voice.enrol_start("TEST david (synthetic TTS)", True, False)
for i in range(3):
    r = voice.enrol_add(sid, load(f"david_{i}"))
    print("enrol utt", i, r["usable"], r["reason"], r["quality"])
rec = voice.enrol_finish(sid)
cid = rec["id"]
results["enrolment"] = rec
print("enrolled", rec)

rng = np.random.default_rng(0)
cases = {
    "same_voice_utt3": load("david_3"),
    "same_voice_utt4": load("david_4"),
    "different_voice_utt3": load("zira_3"),
    "different_voice_utt4": load("zira_4"),
    "silence_4s": np.zeros(16000 * 4, np.float32),
    "too_short_1s": load("david_3")[:16000],
}
d3 = load("david_3")
cases["same_voice_heavy_noise"] = (d3 + rng.normal(0, 0.15, d3.shape)).astype(np.float32)
cases["same_voice_light_noise"] = (d3 + rng.normal(0, 0.005, d3.shape)).astype(np.float32)
for k, a in cases.items():
    r = voice.compare_audio(a, cid)
    results[k] = r
    print(f"{k:28s} -> {r['status']:45s} score={r.get('score')}  q={r.get('quality', {}).get('speech_sec')}s/{r.get('quality', {}).get('snr_db')}dB")

# live streaming path: feed 250 ms int16 chunks like the browser does
la = voice.LiveAnalyser("test")
stream = np.concatenate([load("zira_3"), load("zira_4")])
pcm = (stream * 32767).astype(np.int16).tobytes()
for i in range(0, len(pcm), 8000):
    la.push(pcm[i:i + 8000])
results["live_stream_zira"] = la.run(cid)
print("live stream (zira vs david ref):", results["live_stream_zira"]["status"], results["live_stream_zira"].get("score"))

voice.delete_contact(cid)
results["cleanup"] = "test contact deleted"
out = DATA / "tests" / "voice_test_results.json"
out.write_text(json.dumps(results, indent=1, default=str))
print("saved", out)

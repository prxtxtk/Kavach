# Kavach — Who's really on the other side?

A family scam shield that runs on one laptop. It answers four everyday questions with a clear, colour-coded verdict:

| Question | Where in the app | How |
|---|---|---|
| **Is this caller's voice real?** | Live call shield | Two-device call with live AI-voice detection (DetectifAI) and voice match against trusted contacts |
| **Is this voice note AI-generated?** | Live call shield → Check a voice note | Upload a WhatsApp/voice message, get a verdict |
| **Was this document changed?** | Document check | Compare a copy with your trusted original; changed areas are boxed |
| **Is this message a scam?** | Message check | Paste an SMS/WhatsApp/email; risky phrases and lookalike links are highlighted and explained |

Everything runs on the laptop, with one opt-in exception: the DetectifAI checks send audio to DetectifAI's cloud service (see [Privacy](#privacy-and-data)).

---

## Feature status

| Area | Feature | Status | Notes |
|---|---|---|---|
| Live call | Two-device LAN audio call (WebRTC) + room links / QR code | **Working** | Phone and laptop on the same Wi-Fi or hotspot. The QR code always uses the laptop's Wi-Fi address. |
| Live call | **Live call monitor** | **Working** | Per-caller verdict card, AI-likelihood meter and timeline, red warning banner, warning beeps and phone vibration when a caller is flagged. |
| Live call | AI-generated voice detection (DetectifAI) | **Experimental** | Opt-in per call by the host. Checks ~12 s of consented audio every 10 s. Accuracy figures are DetectifAI's own (about 94% accuracy, 8% false positives), not tested by us. |
| Live call | Voice match with a trusted contact | **Experimental** | SpeechBrain ECAPA-TDNN, on CPU. Thresholds not calibrated; a cloned voice can still match. |
| Voice note | AI-voice check for uploaded voice messages | **Experimental** | WAV, MP3, M4A, OGG/Opus, WebM, FLAC; 2 s to 5 min. Uses DetectifAI. |
| Trusted voices | Consented voice enrolment | **Working** | Stores a 192-number voice embedding only; raw audio is kept only if you opt in. |
| Message check | **Scam message checker** | **Working** | Offline, rule-based. Reuses the live-call scam rules (OTP requests, PIN, AnyDesk, police/"digital arrest", money transfer, secrecy, urgency, KYC/SIM/electricity threats) plus prize/lottery, easy-money job, guaranteed-return investment, "call our officer"/WhatsApp redirects and reward-point bait. Links: lookalike brand domains (e.g. `sbi-kyc-update.in`), shorteners, bare IPs, unusual endings, `.apk` downloads; official domains are marked as such. Genuine OTP SMS ("do not share") are not flagged. Text only (no screenshot OCR). |
| Payment check (hidden) | **UPI QR / payment-request checker** | **Working** (removed from the menu; code kept) | Decodes the QR offline (OpenCV). Flags: "receive money" QRs that actually pay, refund/KYC/prize bait in the note, helpline-style payee names and UPI IDs, pre-filled amounts, AutoPay mandates, uncommon handles, fake bank/KYC links. Rule-based, so every flag explains itself; it cannot see the payee's real identity. |
| Photo protect | **PhotoGuard against SD 1.5 inpainting** (tab restored) | **Experimental** | Upload → Protect (≈71 s, peak 3.55 GB VRAM at 512px) → preview → download PNG. Eyeglasses test, 3 seeds: the edit still happened but every protected edit came out blurred/washed-out; same-budget random noise had no visible effect. 256px trials were inconclusive. Details: `experiments/eyeglasses/RESULTS.md`. Only SD 1.5 inpainting tested. |
| Photo protect | **AI cloak** | **Experimental** | Makes AI misreading more likely on some photos. PhotoScan tests on 12 Dec 2026 changed CLIP-L/14 labels, with mixed BLIP captions. Claude still recognised the astronaut. ChatGPT, Gemini and Grok untested. No guarantee. See [manual checks](AI_CLOAK_TESTING.md). |
| Photo shield | **What does this photo give away?** | **Working** | Shows location (with map link), phone model, date/time, owner; one click removes them and verifies the exported file. |
| Photo shield | **Find who leaked it** | **Experimental** | One invisibly watermarked copy per person (Adobe TrustMark). Survived resize + JPEG in our tests. Shows whose copy it was, not who forwarded it. |
| Photo shield | Advanced: stop AI from editing your photo (PhotoGuard) | **Experimental** | Adversarial noise against Stable Diffusion 1.5 inpainting only. See [What PhotoGuard does](#what-photoguard-does). |
| Photo shield | Manual redaction (pixelate / blur / black box) | **Working** | Inside the Advanced section. |
| Document check | Compare with a trusted original | **Experimental** | Aligns the copy (works on rotated/resized photos), boxes changed areas, reports "Comparison unreliable" when alignment fails. Images only. |
| Live call | **"What are they asking for?" live scam-phrase detection** | **Experimental** | Consented call audio is transcribed on this laptop sentence by sentence, cut at the speaker's pauses (faster-whisper `small` on the GPU, ~0.3–0.6 s per sentence; falls back to `base` on CPU), with a vocabulary hint for OTP/UPI/KYC/CBI/AnyDesk. On our test recording, fixed 6 s cuts gave 3.5–10.5% word errors; pause-cutting with the hint gave 0%. It is then matched against rules: OTP, PIN/CVV/password, AnyDesk/screen-sharing, police/CBI/"digital arrest", "safe account"/fines/fees, secrecy, urgency, KYC/SIM/bill threats, sudden family emergencies. Flags and the transcript appear on each caller's card. Tested on a clean TTS voice; real phone audio and strong accents will be less accurate. English by default (`stt_language` setting). |
| Live call + Trusted voices | **"Is this really Mom, or a deepfake?" verdict** | **Experimental** | Combines voice match (enrolled contact) with DetectifAI: *Real Mom* (matches + real voice), *Deepfake of Mom* (matches + AI voice), *Not Mom*, *AI voice, not Mom*, or *Sounds like Mom: not checked for cloning* when DetectifAI is off. Shown on the live call card and in Trusted voices → "Is this really them, or a deepfake?" for recordings. |
| Live call | **Family guardian alert** | **Working** | The host shares a second link/QR. A trusted person opens it on their phone, taps **Start watching**, and gets an alarm (red screen, beeps, vibration) when DetectifAI flags an AI voice or a high-risk scam phrase is heard. The guardian never hears the call. |
| — | OCR text comparison, PDF support, automatic background segmentation | **Not implemented** | Future work. |

---

## Setup (Windows)

Tested on Windows 11, Python 3.11, NVIDIA RTX 3050 Laptop GPU (4 GB). The GPU is only needed for PhotoGuard; everything else runs on CPU.

### Option A: the setup script (needs `uv` and Python 3.12)

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
```

### Option B: what we actually used (Python 3.11 + pip)

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128
$env:PYTHONUTF8 = "1"   # needed: trustmark fails to build on Windows without it
.venv\Scripts\python.exe -m pip install diffusers transformers accelerate safetensors "fastapi[standard]" uvicorn numpy pillow opencv-python-headless scikit-image speechbrain soundfile cryptography python-multipart huggingface_hub qrcode trustmark
```

Then download the model weights (about 2.3 GB, stored inside this folder) by running steps 4/4 of `setup.ps1`, or the same commands by hand. On a slow connection this took about an hour.

| Model | Size | Stored in |
|---|---|---|
| Stable Diffusion 1.5 inpainting (fp16) | ~2.1 GB | `models/hf/` |
| SpeechBrain ECAPA-TDNN | ~80 MB | `models/spkrec-ecapa-voxceleb/` |
| Adobe TrustMark (Q) | ~65 MB | `.venv/Lib/site-packages/trustmark/models/` |
| faster-whisper `small` (GPU) and `base` (CPU fallback) | ~480 MB + ~145 MB | `models/whisper/` (needs `pip install faster-whisper`; GPU uses PyTorch's bundled CUDA libraries) |

### DetectifAI API key (for AI-voice detection)

1. Create a key with the `deepfake:detect` scope in the DetectifAI dashboard.
2. Either put the key alone in a file named **`detectif.key`** in this folder, or set `$env:DETECTIF_API_KEY` before starting.
3. **Never commit or share `detectif.key`.**

Without a key the app still works; the DetectifAI switch shows "not set up".

---

## Run

```powershell
$env:PYTHONUTF8 = "1"
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

- Laptop: `https://localhost:8443/` (click **Advanced → Proceed** past the certificate warning)
- Phone: scan the QR code shown after you create a room, or open `https://<laptop-ip>:8443/`
- Certificate help page: `http://<laptop-ip>:8080/`

If you switch networks (for example to a hotspot), restart the server so its certificate covers the new address:

```powershell
powershell -ExecutionPolicy Bypass -File .\start.ps1 -BindHost 192.168.137.1
```

**Memory:** once PhotoGuard has loaded Stable Diffusion, the server can use around 7–8 GB of RAM. Restart the server after a PhotoGuard demo if the laptop gets slow.

---

## Demo walkthrough (about 3 minutes)

1. **Live call shield.** Laptop: enter a name, **Create room**. Phone: scan the QR code, join, tick the consent box. Laptop: tick **DetectifAI check for AI-generated voices**.
   - Talk normally: the caller's card turns green, **Real voice**.
   - Play a text-to-speech or AI-cloned voice into the phone: within ~10–12 s the card turns red, **AI voice suspected**, a warning banner appears and the laptop beeps.
   - **Guardian:** before the call, open the *Family guardian* link (second QR) on a third phone and tap **Start watching**.
   - Play `test_samples/scam_call_digital_arrest.wav` (a TTS "CBI officer") into the phone: the transcript appears on the card with **"Police / CBI / digital arrest threat"** and **"Asking for an OTP"** highlighted, the card says **Scam talk detected** (or **AI voice + scam talk**), and the guardian's phone goes red and buzzes.
2. **Check a voice note.** Upload any audio file; a TTS clip came back *AI-generated, 99.97%* in our test.
3. **Document check.** Save `test_samples/1_original.png` as a trusted original, then compare `5_tampered_rescan.jpg`: the changed name and birth year are boxed even though the copy is rotated and resized.
4. **Message check.** Tap the example buttons: *KYC update*, *Part-time job* and *Electricity bill* come out red **"Likely scam"** with the phrases and the fake `sbi-kyc-update.in` link highlighted; *Bank OTP (genuine)* comes out green.
5. *(Hidden tab, optional)* **Payment check.** Choose "Receiving money, a refund, cashback or a prize", upload `test_samples/qr_scam_refund_screenshot.png` → red **"Likely scam: this QR takes your money"**, ₹4,999 to "Amazon Refund Desk", with each red flag explained and the 1930 helpline. Then `qr_shop_normal.png` with "Paying someone or a shop" → green **"Looks like a normal payment"**.

### Test files (`test_samples/`)

| File | What it is |
|---|---|
| `1_original.png` | Fictional "Demo City" ID card marked SAMPLE |
| `2_tampered_dob.png`, `3_tampered_photo.png` | Birth year changed; photo changed |
| `4_honest_rescan.jpg` | Untouched original, rotated/resized/recompressed (should show no change) |
| `5_tampered_rescan.jpg` | Name and year changed, then rotated/resized |
| `photo_with_location.jpg`, `can_with_location.jpg` | Photos with made-up location, phone and time data |
| `leaked_copy_example.jpg` | A resized, recompressed watermarked copy (its owner is only recorded on the laptop that made it) |

| `qr_scam_refund_screenshot.png` | Fictional WhatsApp-style "scan to receive your refund" scam with a UPI pay QR |
| `qr_shop_normal.png`, `qr_fake_kyc_link.png` | An ordinary shop QR; a QR that opens a fake KYC page |

Regenerate the QR samples with `.venv\Scripts\python.exe scripts\make_qr_samples.py`. Regenerate the ID samples with `.venv\Scripts\python.exe scripts\make_doc_samples.py`.

---

## What PhotoGuard does

AI editors first turn a photo into an internal description using an encoder. PhotoGuard adds small, carefully computed noise (each pixel moves by at most about 3%) so that Stable Diffusion 1.5's encoder "sees" a meaningless grey decoy instead of your photo. An AI edit of the protected photo then comes out distorted. On screen:

- **Encoder loss 685 → 300:** the AI's view moved most of the way to the decoy.
- **PSNR / SSIM:** how visible the noise is to people (SSIM around 0.65 means slight grain is visible).

It does **not** encrypt, hide or block sharing; it targets only Stable Diffusion 1.5 inpainting; other AI editors may not be fooled; heavy compression or screenshots can weaken it. Use the paired AI-edit test on the page to show the effect.

---

## Testing

```powershell
powershell -ExecutionPolicy Bypass -File scripts\make_tts_samples.ps1   # once: voice samples for the call test
$env:PYTHONUTF8 = "1"; .venv\Scripts\python.exe scripts\test_all.py      # server must be running
```

All 7 end-to-end tests pass: server and certificate helper, invalid-image rejection, metadata cleanup, redaction, watermark, document comparison, and live call analysis. The DetectifAI integration, voice-note check, privacy check and leak tracing were additionally tested against the live server.

---

## Privacy and data

- Stored data lives only in `data/`: voice embeddings (`contacts.json`), optional recordings, uploaded photos and copies (`photoscan/`), watermark records (`watermarks.json`), document references (`documents/`). **Status & data → Delete ALL** wipes it.
- Live call audio is held in memory for at most 20 seconds and dropped when consent is withdrawn or the call ends.
- The call transcript is made on the laptop (no cloud), shown to the call participants and any guardian, and never saved.
- **DetectifAI (opt-in):** when the host switches it on, consented callers' audio is sent to DetectifAI in ~12 s clips; uploaded voice notes are sent once. Both use `store_audio=false`, so per DetectifAI's docs the audio is discarded after checking and only the result is kept (30 days). Delete ALL cannot delete anything held by DetectifAI.
- The "show on map" link opens OpenStreetMap and needs internet; nothing else does at runtime.

---

## Project layout

```
app/
  server.py      FastAPI app: rooms, signalling, analysis, photo, document and DetectifAI endpoints
  detectif.py    DetectifAI client (reads detectif.key / DETECTIF_API_KEY)
  voice.py       enrolment, voice-match, live audio buffer
  imaging.py     upload checks, privacy findings, metadata removal, redaction
  photoscan.py   PhotoGuard attack and AI-edit evaluation (GPU)
  watermark.py   TrustMark copy IDs and leak lookup
  documents.py   alignment and visual diff
  certs.py       local CA + HTTPS certificate for LAN devices
frontend/        index.html, app.js, audio.js, style.css
scripts/         test_all.py, make_tts_samples.ps1, make_doc_samples.py
test_samples/    demo files listed above
run.py, start.ps1, setup.ps1
```

See also [ATTRIBUTION.md](ATTRIBUTION.md) (open-source models and licences) and [TEST_REPORT.md](TEST_REPORT.md). [DEMO_SCRIPT.md](DEMO_SCRIPT.md) predates the redesign; the walkthrough above is current.

# 3-Minute Demonstration Script & PPT Explanation

## Three Lines to Remember

> **Kavach:** We analyse voice inside our own two-device calling app for possible impersonation.
>
> **PhotoScan:** We experimentally test whether subtle image changes disrupt a selected AI editor.
>
> **Document checking:** We highlight changes compared with a trusted original.

---

## 3-Minute Live Demo Script

### Preparation (before judges arrive)
1. Connect the laptop and the second device (phone or second laptop) to the same Wi-Fi or laptop mobile hotspot.
2. Run `.\start.ps1` on the laptop. Verify `https://<laptop-ip>:8443/` opens on both devices (install `http://<laptop-ip>:8080/ca.crt` once on the second device, or accept the local certificate warning).
3. Pre-enrol **one** trusted contact (e.g. your teammate) during a real trusted interaction so the live call demo takes under 45 seconds.
4. Keep one sample portrait photo (with EXIF/GPS metadata) and one sample document image (plus an edited copy) ready in a folder.
5. Optionally pre-run one PhotoScan protection + paired evaluation job so you can show the live progress *and* immediately display a completed side-by-side result without waiting 60 seconds.

### Minute 0:00 – 0:30 · Problem & Architecture (30 s)
- **Say:** *"Families, older adults and students face two growing AI-enabled threats: voice impersonation scams and malicious photo/document manipulation. We built one local-only web app running on this laptop — no personal audio or photos leave this machine."*
- Point to the top tabs and the **Working / Experimental / Not implemented** badges: *"Every feature has an honest status badge, and we never fabricate scores."*

### Minute 0:30 – 1:30 · Kavach — Two-Device LAN Call & Voice Comparison (60 s)
1. Open **Kavach — Call & analyse** on the laptop, click **Create room**, and join from the second device using the QR code / room link.
2. Show the **Connection** panel:
   - Point out the three separate paths: **Signalling** (laptop server), **WebRTC audio** (peer-to-peer so both devices hear each other), and **Analysis upload** (off until consent is ticked).
3. Speak briefly so the judges hear real two-way audio between the two devices.
4. On the second device, tick the **consent checkbox** (*"my own microphone audio is sent to the host laptop"*). On the laptop, select the enrolled contact as the reference for that caller.
5. Speak for ~5 seconds. Point to the timestamped result row arriving after a few seconds:
   - Show the **model similarity score** (cosine, not a probability), **speech used**, **signal-to-noise ratio**, and **latency**.
   - Pause silently for 4 seconds to show it honestly reports **Insufficient audio** instead of forcing a guess.
6. Click **End call** and point out that microphone capture and analysis immediately stop.
7. **Say the limitation aloud:** *"Voice similarity alone does not prove identity — a cloned or replayed voice can still score high. Synthetic-voice detection and suspicious-request rules are clearly marked as future work."*

### Minute 1:30 – 2:30 · PhotoScan — Adversarial Protection & Honest Evaluation (60 s)
1. Open **PhotoScan — Protect & test** and upload the portrait photo.
   - Point to the **Metadata** readout (EXIF/GPS detected before export) and optionally draw a quick redaction box.
2. Explain **Protect**: *"This is not cryptographic encryption. It applies the PhotoGuard adversarial perturbation aimed at one specific model — Stable Diffusion 1.5 inpainting — while keeping the output an ordinary PNG or JPEG."*
3. Show the **paired evaluation grid** (same model, prompt, mask, and seed on the **saved** file):
   - Compare **Unprotected** vs **Protected (saved PNG)** vs **Random-noise control (same pixel budget)** vs **JPEG q85 / Resize 50%**.
   - **Be honest about failures:** *"On the saved PNG, the edit is visibly disrupted. After JPEG recompression or resizing, disruption weakens — and transfer to other AI models has not been established. Showing where it weakens is part of honest evaluation."*
4. Click **Verify protected export metadata** to prove EXIF/GPS are stripped in the exported bytes.
5. If time permits (10 s), show **Recipient watermark — check a copy** decoding a random 8-character copy ID and point out our cautious wording: *"matches a copy prepared for this recipient — does not prove who redistributed it."*

### Minute 2:30 – 3:00 · Document Comparison & Wrap-Up (30 s)
1. Open **Documents — Compare versions**.
2. Compare a saved trusted original against:
   - A JPEG-recompressed copy (*file bytes differ, but "No differences detected by this method"*), and
   - A tampered copy (*"Potential change found"* with red bounding box over the changed region).
3. **Close:** *"This does not prove government authenticity — it compares against your own trusted original. Everything runs locally on consumer hardware, with clear consent, deletion controls, and open-source attribution."*

---

## Short Explanation for Your PPT (Slide-Ready Bullets)

### Slide 1 — Problem & Vision
- **Problem:** Everyday people (families, older adults, students) are increasingly exposed to voice impersonation, non-consensual AI image edits, and altered documents.
- **Goal:** One accessible, **local-first** web application running on a consumer laptop — no cloud uploads of personal voice or photos.

### Slide 2 — Kavach (Voice)
- **What it does:** Two devices on the same Wi-Fi/hotspot join a WebRTC audio call hosted by the laptop. With explicit consent, short labelled audio chunks are analysed locally against a trusted, consented voice enrolment (SpeechBrain ECAPA-TDNN).
- **Honest boundaries:** Reports a similarity score (not a probability of genuineness); refuses to guess on silence or noisy audio; explicitly warns that voice clones or replays can still resemble the enrolled speaker.

### Slide 3 — PhotoScan (Images)
- **What it does:** Applies **adversarial perturbations** (PhotoGuard encoder attack) aimed at disrupting Stable Diffusion 1.5 inpainting while keeping the photo recognisable as an ordinary PNG/JPEG.
- **Supporting privacy tools:** EXIF/GPS metadata removal with post-export verification, manual box redaction, and optional TrustMark invisible copy-ID watermarking.
- **Honest evaluation:** Tests the **saved file** side-by-side against the unprotected original, a same-budget random-noise control, JPEG recompression, and resizing. Transfer to independent models is not established.

### Slide 4 — Document Checking & Local Privacy
- **Documents:** Aligns a later copy against a user's saved trusted original (ORB + homography), separating exact file-byte hashing (SHA-256) from visible content diffs, and reporting *"Comparison unreliable"* when alignment is poor.
- **Privacy by design:** Local processing, short-lived in-memory call buffers (max 20 s), opt-in recording storage, one-click deletion of all stored data, and full open-source attribution.

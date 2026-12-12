"""UPI QR / payment-request checker. Decodes a QR code from an image and explains, in plain
words, what scanning it would do. Rule-based and offline: every flag says why it matters.

Key fact used throughout: a UPI "pay" QR (upi://pay?...) always moves money FROM the person who
scans it and enters their PIN. Receiving money never needs a scan or a PIN.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, unquote, urlparse

import cv2
import numpy as np
from PIL import Image

# Common UPI handles (the part after @). Unknown handles are not proof of fraud, only worth a look.
KNOWN_HANDLES = {
    "ybl", "ibl", "axl", "okaxis", "oksbi", "okhdfcbank", "okicici", "paytm", "pthdfc", "ptsbi", "ptyes", "ptaxis",
    "upi", "apl", "yapl", "rapl", "fbl", "airtel", "jio", "freecharge", "kotak", "icici", "hdfcbank", "sbi", "axisbank",
    "axisb", "yesbank", "idfcbank", "indus", "federal", "pnb", "boi", "barodampay", "unionbank", "cnrb", "aubank",
    "waaxis", "wahdfcbank", "waicici", "wasbi", "superyes", "naviaxis", "abfspay", "slice", "jupiteraxis", "timecosmos",
}
BAIT_WORDS = r"refund|cash\s*back|cashback|prize|lottery|reward|winner|won|receive|kyc|verify|verification|claim|bonus|gift|unblock|electricity|bill\s*overdue|customs|parcel"
IMPERSONATION = r"bank|support|help\s*desk|helpdesk|customer\s*care|care|refund|govt|government|police|rbi|npci|income\s*tax|electricity|courier|amazon|flipkart|paytm\s*kyc"

INTENTS = {
    "pay": "Paying someone or a shop",
    "receive": "Receiving money, a refund, cashback or a prize",
    "verify": "Verifying KYC, an account or a parcel",
    "unsure": "Not sure",
}


def decode(im: Image.Image) -> list[str]:
    """Return every QR payload found (tries the image as-is, then enlarged and greyscale)."""
    arr = cv2.cvtColor(np.asarray(im.convert("RGB")), cv2.COLOR_RGB2BGR)
    det = cv2.QRCodeDetector()
    tries = [arr, cv2.cvtColor(arr, cv2.COLOR_BGR2GRAY)]
    if max(arr.shape[:2]) < 800:
        tries.append(cv2.resize(arr, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC))
    for a in tries:
        try:
            ok, texts, _, _ = det.detectAndDecodeMulti(a)
            found = [t for t in (texts if ok else []) if t]
        except cv2.error:
            found = []
        if not found:
            t, _, _ = det.detectAndDecode(a)
            found = [t] if t else []
        if found:
            return found
    return []


def _flag(level: str, title: str, why: str) -> dict:
    return {"level": level, "title": title, "why": why}


def check(payload: str, intent: str = "unsure") -> dict:
    p = payload.strip()
    if p.lower().startswith("upi://"):
        return _check_upi(p, intent)
    if re.match(r"https?://", p, re.I):
        host = urlparse(p).hostname or ""
        flags = [_flag("warn", "This QR opens a website, not a payment",
                       f"It goes to {host}. Banks never ask you to enter your PIN, OTP or card details on a link from a QR code.")]
        if re.search(r"kyc|refund|reward|verify|update|bank|sbi|hdfc|icici|upi|paytm|login|bit\.ly|tinyurl", p, re.I):
            flags.append(_flag("bad", "The link looks like a bank or KYC page",
                               "Fake 'KYC update' and 'refund' pages are used to steal logins and OTPs."))
        bad = len(flags) > 1
        return {"type": "link", "verdict": "bad" if bad else "warn",
                "headline": "Likely scam: fake bank / KYC link" if bad else "Opens a website", "summary": f"Link: {p[:200]}", "flags": flags, "raw": p[:500]}
    return {"type": "text", "verdict": "ok", "headline": "Not a payment QR",
            "summary": "This QR only contains text. It cannot take money by itself.", "flags": [], "raw": p[:500]}


def _check_upi(p: str, intent: str) -> dict:
    u = urlparse(p)
    q = {k.lower(): unquote(v[0]).strip() for k, v in parse_qs(u.query, keep_blank_values=True).items()}
    action = (u.netloc or u.path.strip("/")).lower()  # usually "pay"; "mandate" = autopay / recurring debit
    vpa, name, amt, note = q.get("pa", ""), q.get("pn", ""), q.get("am", ""), q.get("tn", "")
    handle = vpa.split("@", 1)[1].lower() if "@" in vpa else ""
    flags: list[dict] = []

    flags.append(_flag("warn", "Scanning this QR SENDS money from your account",
                       "A UPI QR always pays the person who made it. You never need to scan a QR or enter your PIN to receive money."))
    if action == "mandate" or "mn" in q or "validitystart" in q:
        flags.append(_flag("bad", "This sets up an AutoPay mandate",
                           "Approving it lets the payee take money from your account again later, not just once."))
    if intent == "receive":
        flags.append(_flag("bad", "You were told you'd RECEIVE money, but this QR TAKES money",
                           "This is the most common UPI scam. Refunds, cashback and prizes are never collected by scanning a QR."))
    if intent == "verify":
        flags.append(_flag("bad", "Payment QR used for 'verification'",
                           "KYC, account or parcel checks never require paying through a QR."))
    if note and re.search(BAIT_WORDS, note, re.I):
        flags.append(_flag("bad", f"The note says “{note[:60]}” but this QR takes money",
                           "Words like refund, cashback, prize or KYC on a payment QR are a classic trick to make you pay."))
    if name and re.search(IMPERSONATION, name, re.I):
        flags.append(_flag("bad", f"Payee name “{name[:40]}” sounds like a bank, company or official",
                           "Scammers name their UPI account like a helpline. Real refunds come back to your account automatically."))
    if vpa and re.search(IMPERSONATION, vpa.split("@")[0], re.I):
        flags.append(_flag("bad", f"UPI ID “{vpa}” pretends to be a helpline or bank",
                           "Anyone can create a UPI ID with words like 'refund' or 'support' in it."))
    if amt:
        try:
            a = float(amt)
            flags.append(_flag("bad" if a >= 2000 and intent != "pay" else "warn", f"The amount is already filled in: ₹{a:,.2f}",
                               "A pre-filled amount means you only have to enter your PIN to pay it. Check it before you do."))
        except ValueError:
            flags.append(_flag("warn", "The amount field is unusual", f"Amount reads “{amt[:20]}”."))
    if not vpa or "@" not in vpa:
        flags.append(_flag("bad", "No valid UPI ID in this QR", "A real payment QR names the account it pays."))
    elif handle not in KNOWN_HANDLES:
        flags.append(_flag("warn", f"Uncommon UPI handle “@{handle}”",
                           "Not necessarily fraud, but check the payee name shown in your UPI app before paying."))
    if not name:
        flags.append(_flag("warn", "No payee name in the QR", "Check the name your UPI app shows before you enter your PIN."))

    bad = any(f["level"] == "bad" for f in flags)
    normal = intent == "pay" and not bad and len(flags) == 1  # only the "this pays someone" reminder
    who = name or vpa or "an unknown account"
    amount_txt = f"₹{float(amt):,.0f}" if re.fullmatch(r"\d+(\.\d+)?", amt or "") else "money"
    return {
        "type": "upi", "verdict": "bad" if bad else "ok" if normal else "warn",
        "headline": ("Likely scam: this QR takes your money" if bad
                     else "Looks like a normal payment" if normal else "This QR makes YOU pay"),
        "summary": f"Scanning it and entering your PIN sends {amount_txt} to {who}" + (f" ({vpa})" if name and vpa else "") + ".",
        "fields": {"Pays to (UPI ID)": vpa or "missing", "Payee name": name or "not given",
                   "Amount": f"₹{amt}" if amt else "you type it", "Note": note or "none",
                   "Type": "AutoPay mandate" if action == "mandate" else "One-time payment"},
        "flags": flags, "raw": p[:500],
    }

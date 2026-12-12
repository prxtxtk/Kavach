"""Scam message checker: paste an SMS / WhatsApp / email text and get each risky phrase and link
highlighted with a plain explanation. Offline and rule-based; reuses the live-call scam rules."""
from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlparse

from . import scamtalk

# Message-only rules (key, severity, label, why, pattern)
EXTRA = [
    ("prize", "high", "Prize / lottery bait",
     "You can't win a lottery or lucky draw you never entered. 'Pay a fee to claim' is always a scam.",
     r"you (have )?won|\blottery\b|lucky draw|\bkbc\b|congratulations[^.]{0,40}(won|selected|winner)|claim (your )?(prize|reward)"),
    ("job", "high", "Easy-money job / task offer",
     "'Earn daily by liking videos or rating hotels' starts with small payouts, then asks you to deposit money for 'tasks'.",
     r"part[- ]?time job|work from home|earn (rs\.?|inr|₹)?\s?[\d,]+\s*(\+\s*)?(per |a |/)?(day|daily)|like (youtube )?videos|rate (hotels|products)|prepaid task|daily (income|salary)"),
    ("invest", "high", "Guaranteed-return investment",
     "No real investment guarantees fixed or doubled returns. These groups disappear with your deposit.",
     r"double (your )?money|guaranteed (returns|profit)|\d+\s?% (daily|weekly|monthly) (return|profit)|crypto (trading|profit)|trading tips|stock tips group"),
    ("contact", "medium", "Asks you to call or chat with an unknown number",
     "Scammers move you to a phone call or WhatsApp where they can pressure you. Contact the company through its official app or website instead.",
     r"call (this|the|our|us on|at)? ?(number|officer|helpline|executive)|contact (our )?(officer|executive|agent)|whatsapp (me|us|on)|\bwa\.me/|\bt\.me/"),
    ("reward", "medium", "Expiring reward points / cashback",
     "Fake 'points expiring today' messages lead to pages that steal card details.",
     r"reward points|points (will )?expire|redeem (now|your)|cashback (of|worth)"),
]
EXTRA_C = [(k, s, l, w, re.compile(p, re.I)) for k, s, l, w, p in EXTRA]
SAFE_OTP = re.compile(r"(do not|don'?t|never)\s+(share|disclose|tell)", re.I)
OTP_REQUEST = re.compile(r"(share|send|tell|forward|give|read|provide|reply with)[^.]{0,30}\b(otp|code|pin)\b|\b(otp|code)\b[^.]{0,20}(share|send|forward|reply)", re.I)

URL_RX = re.compile(r"\b((?:https?://|www\.)[^\s<>\"')]+|(?:[a-z0-9-]+\.)+(?:com|in|net|org|co|xyz|top|click|shop|online|site|live|info|icu|buzz|cc|me|ly|gl|at|io|link)(?:/[^\s<>\"')]*)?)", re.I)
SHORTENERS = {"bit.ly", "tinyurl.com", "cutt.ly", "rb.gy", "t.ly", "is.gd", "goo.gl", "shorturl.at", "tiny.cc", "ow.ly", "s.id"}
RISKY_TLDS = {"xyz", "top", "click", "shop", "online", "site", "live", "icu", "buzz", "cc", "info", "link"}
BRANDS = {"sbi", "hdfc", "icici", "axis", "kotak", "paytm", "phonepe", "gpay", "googlepay", "amazon", "flipkart", "airtel",
          "jio", "indiapost", "irctc", "uidai", "aadhaar", "incometax", "npci", "rbi", "yono", "bses", "tatapower", "fedex", "bluedart"}
OFFICIAL = {"sbi.co.in", "onlinesbi.sbi", "sbi.bank.in", "hdfcbank.com", "icicibank.com", "axisbank.com", "kotak.com", "paytm.com",
            "phonepe.com", "google.com", "amazon.in", "amazon.com", "flipkart.com", "airtel.in", "jio.com", "indiapost.gov.in",
            "irctc.co.in", "uidai.gov.in", "incometax.gov.in", "npci.org.in", "rbi.org.in", "bsesdelhi.com", "tatapower.com",
            "fedex.com", "bluedart.com"}


def _registered(host: str) -> str:
    parts = host.lower().strip(".").split(".")
    if len(parts) >= 3 and parts[-2] in ("co", "gov", "org", "net", "ac", "nic", "bank") and parts[-1] == "in":
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def check_link(url: str) -> dict:
    u = urlparse(url if re.match(r"https?://", url, re.I) else "http://" + url)
    host = (u.hostname or "").lower()
    reg, tld, flags = _registered(host), host.rsplit(".", 1)[-1], []
    try:
        ipaddress.ip_address(host)
        flags.append(("high", "Link is a bare IP address", "Real companies use their own domain name, not numbers."))
    except ValueError:
        pass
    if reg in SHORTENERS or host in SHORTENERS:
        flags.append(("medium", "Shortened link hides the real address", "You can't see where it goes until you tap it."))
    if host in ("wa.me", "t.me") or reg in ("wa.me", "t.me"):
        flags.append(("medium", "Opens a WhatsApp / Telegram chat", "Moves you to a private chat with a stranger."))
    brand = next((b for b in BRANDS if b in host.replace("-", "").replace(".", "")), None)
    if brand and reg not in OFFICIAL:
        flags.append(("high", f"Pretends to be {brand.upper()} but isn't its website",
                      f"“{host}” is not an official {brand.upper()} domain. Lookalike sites steal logins, cards and OTPs."))
    if tld in RISKY_TLDS:
        flags.append(("medium", f"Unusual web ending “.{tld}”", "Cheap domain endings like this are common in scam links."))
    if re.search(r"kyc|verify|update|refund|reward|redeem|login|secure|unblock|claim", host, re.I) and reg not in OFFICIAL:
        flags.append(("medium", "Scary or tempting words in the web address", "Words like KYC, verify, refund or reward in a domain are a phishing trick."))
    if re.search(r"\.apk\b", u.path or "", re.I):
        flags.append(("high", "Downloads an app file (.apk)", "Apps from links can read your SMS and OTPs. Only install apps from the Play Store."))
    level = "high" if any(f[0] == "high" for f in flags) else "medium" if flags else "none"
    return {"url": url, "host": host, "official": reg in OFFICIAL, "level": level,
            "flags": [{"severity": s, "label": l, "why": w} for s, l, w in flags]}


def check(text: str) -> dict:
    text = text[:5000]
    findings, spans = [], []

    def add(key, sev, label, why, matches):
        findings.append({"key": key, "severity": sev, "label": label, "why": why, "match": matches[0].group(0)})
        spans.extend({"start": m.start(), "end": m.end(), "severity": sev, "label": label} for m in matches)

    safe_otp = bool(SAFE_OTP.search(text))
    for key, sev, label, why, rx in [*scamtalk.COMPILED, *EXTRA_C]:
        ms = list(rx.finditer(text))
        if not ms:
            continue
        if key == "otp":  # genuine OTP SMS say "do not share"; only asking you to share it is a red flag
            if OTP_REQUEST.search(text) and not safe_otp:
                add(key, "high", "Asks you to share an OTP / code", why, ms)
            continue
        if key == "pin" and safe_otp and not OTP_REQUEST.search(text):
            continue
        add(key, sev, label, why, ms)

    links = [check_link(m.group(0).rstrip(".,;:!?")) for m in URL_RX.finditer(text)]
    for m, lk in zip(URL_RX.finditer(text), links):
        if lk["level"] != "none":
            spans.append({"start": m.start(), "end": m.start() + len(lk["url"]), "severity": lk["level"], "label": "Risky link"})

    high = sum(f["severity"] == "high" for f in findings) + sum(lk["level"] == "high" for lk in links)
    medium = sum(f["severity"] == "medium" for f in findings) + sum(lk["level"] == "medium" for lk in links)
    score = 3 * high + medium
    verdict = "bad" if high or score >= 3 else "warn" if score else "ok"
    headline = {"bad": "Likely scam", "warn": "Be careful", "ok": "No common scam signs found"}[verdict]
    notes = []
    if safe_otp:
        notes.append("Contains a “do not share” warning, which genuine OTP messages include.")
    if verdict == "ok":
        notes.append("This only checks for known scam patterns. If a message asks for money or details, verify through the official app or number.")
    return {"verdict": verdict, "headline": headline, "score": score, "findings": findings, "links": links,
            "spans": sorted(spans, key=lambda s: (s["start"], -s["end"])), "notes": notes}

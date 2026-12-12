"""Make FICTIONAL UPI QR samples for the Payment check demo (all payees are made up).

    .venv\\Scripts\\python.exe scripts\\make_qr_samples.py  ->  test_samples\\qr_*.png
"""
from pathlib import Path

import qrcode
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "test_samples"
OUT.mkdir(exist_ok=True)


def font(size, bold=False):
    try:
        return ImageFont.truetype("arialbd.ttf" if bold else "arial.ttf", size)
    except OSError:
        return ImageFont.load_default()


def qr(data, box=10):
    return qrcode.make(data, box_size=box, border=3).convert("RGB")


SCAM = "upi://pay?pa=refund.support@paytmbank&pn=Amazon%20Refund%20Desk&am=4999&cu=INR&tn=Refund%20for%20cancelled%20order"
SHOP = "upi://pay?pa=sharmakirana@okaxis&pn=Sharma%20Kirana%20Store&cu=INR"
KYC = "https://sbi-kyc-update.in/verify?ref=8841"

# 1) the scam QR as a "WhatsApp-style" screenshot with bait text
q = qr(SCAM, 8)
shot = Image.new("RGB", (720, 1100), "#ece5dd")
d = ImageDraw.Draw(shot)
d.rectangle([0, 0, 720, 110], fill="#075e54")
d.text((30, 38), "Amazon Refund Help (+91 555 010 0199)", font=font(30, True), fill="white")
d.rounded_rectangle([40, 150, 680, 1040], 22, fill="white")
d.text((70, 180), "Dear customer, your refund of Rs 4,999", font=font(28), fill="#111")
d.text((70, 220), "is approved. SCAN this QR to RECEIVE", font=font(28, True), fill="#b3261e")
d.text((70, 260), "it in your account within 2 minutes.", font=font(28), fill="#111")
shot.paste(q.resize((520, 520)), (100, 320))
d.text((70, 870), "Offer valid 10 minutes only!", font=font(28, True), fill="#111")
d.text((70, 960), "SAMPLE - fictional scam for testing", font=font(24, True), fill="#b3261e")
shot.save(OUT / "qr_scam_refund_screenshot.png")

# 2) an ordinary shop QR, 3) a QR that opens a fake KYC page
qr(SHOP).save(OUT / "qr_shop_normal.png")
qr(KYC).save(OUT / "qr_fake_kyc_link.png")
print("written:", [p.name for p in sorted(OUT.glob("qr_*.png"))])

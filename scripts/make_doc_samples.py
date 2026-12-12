"""Generate a FICTIONAL sample ID card plus tampered / honest copies for testing
Documents -> Compare versions. Every name and number here is made up, and the card
is printed with SAMPLE so it can't pass as a real document.

    .venv\\Scripts\\python.exe scripts\\make_doc_samples.py   ->  test_samples\\*.png / *.jpg
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageEnhance, ImageFont

OUT = Path(__file__).resolve().parent.parent / "test_samples"
OUT.mkdir(exist_ok=True)
W, H = 900, 560


def font(size, bold=False):
    for name in (("arialbd.ttf" if bold else "arial.ttf"), "DejaVuSans.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            pass
    return ImageFont.load_default()


def avatar(d, box, hair="#2b2b2b", shirt="#3d5a80"):
    x0, y0, x1, y1 = box
    d.rectangle(box, fill="#dfe7ef")
    cx, w = (x0 + x1) // 2, x1 - x0
    d.ellipse([cx - w * .22, y0 + 40, cx + w * .22, y0 + 40 + w * .5], fill="#c99a76")       # face
    d.chord([cx - w * .24, y0 + 30, cx + w * .24, y0 + 30 + w * .36], 180, 360, fill=hair)   # hair
    d.chord([x0 + 10, y1 - 90, x1 - 10, y1 + 90], 180, 360, fill=shirt)                       # shoulders


def card(name, dob, idno, hair="#2b2b2b", shirt="#3d5a80"):
    im = Image.new("RGB", (W, H), "#fbfaf6")
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, W, 90], fill="#1d4e89")
    d.text((30, 22), "DEMO CITY RESIDENT CARD", font=font(36, True), fill="white")
    d.rectangle([0, 90, W, 98], fill="#f2a541")
    avatar(d, (40, 130, 260, 400), hair, shirt)
    rows = [("Name", name), ("Date of birth", dob), ("Card no.", idno), ("Valid until", "31/12/2030")]
    y = 140
    for k, v in rows:
        d.text((300, y), k, font=font(22), fill="#5b6574")
        d.text((300, y + 26), v, font=font(34, True), fill="#111")
        y += 70
    d.rectangle([0, H - 70, W, H], fill="#e9eef5")
    d.text((30, H - 52), "SAMPLE - fictional test document, not valid for any purpose",
           font=font(24, True), fill="#b3261e")
    return im


def rescan(im, angle=1.8, scale=0.93):
    """Simulate a phone photo/re-scan: slight rotation, resize, lighting change."""
    im = im.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor="#808080")
    im = im.resize((int(im.width * scale), int(im.height * scale)), Image.LANCZOS)
    return ImageEnhance.Contrast(ImageEnhance.Brightness(im).enhance(1.06)).enhance(0.95)


orig = card("Asha Verma", "14/03/1998", "5550 1234 0042")
orig.save(OUT / "1_original.png")
card("Asha Verma", "14/03/1988", "5550 1234 0042").save(OUT / "2_tampered_dob.png")
card("Asha Verma", "14/03/1998", "5550 1234 0042", hair="#7a4b20", shirt="#8a1c1c").save(OUT / "3_tampered_photo.png")
rescan(orig).save(OUT / "4_honest_rescan.jpg", quality=80)
rescan(card("Ravi Verma", "14/03/1988", "5550 1234 0042")).save(OUT / "5_tampered_rescan.jpg", quality=80)
print("written to", OUT)
for p in sorted(OUT.iterdir()):
    print(" ", p.name)

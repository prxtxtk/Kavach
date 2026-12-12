"""Supporting privacy cleanup: metadata stripping, manual redaction, metadata inspection."""
from __future__ import annotations

import io

from PIL import ExifTags, Image, ImageFilter, ImageOps

MAX_PIXELS = 40_000_000
ALLOWED = {"JPEG", "PNG", "WEBP", "BMP", "TIFF", "MPO"}


class InvalidImage(ValueError):
    pass


def load_upload(data: bytes) -> tuple[Image.Image, str]:
    if len(data) > 30 * 1024 * 1024:
        raise InvalidImage("File larger than 30 MB")
    try:
        im = Image.open(io.BytesIO(data))
        im.verify()
        im = Image.open(io.BytesIO(data))
        fmt = im.format
        im.load()
    except Exception as e:
        raise InvalidImage(f"Not a readable image ({type(e).__name__})")
    if fmt not in ALLOWED:
        raise InvalidImage(f"Unsupported format {fmt}")
    if im.width < 128 or im.height < 128:
        raise InvalidImage(f"Image too small ({im.width}x{im.height}); need at least 128x128")
    if im.width * im.height > MAX_PIXELS:
        raise InvalidImage("Image too large")
    return im, fmt


def inspect_metadata(im: Image.Image) -> dict:
    out: dict = {"format": im.format, "size": list(im.size), "mode": im.mode, "info_keys": [], "exif": {}}
    out["info_keys"] = sorted(k for k in im.info.keys() if k not in ("dpi",))
    try:
        exif = im.getexif()
        for k, v in exif.items():
            name = ExifTags.TAGS.get(k, str(k))
            out["exif"][name] = str(v)[:60]
        gps = exif.get_ifd(0x8825)
        if gps:
            out["exif"]["GPSInfo"] = f"{len(gps)} GPS fields (location!)"
    except Exception:
        pass
    out["has_gps"] = "GPSInfo" in out["exif"]
    out["has_icc_profile"] = "icc_profile" in im.info
    return out


def _deg(v, ref) -> float | None:
    try:
        d, m, s = (float(x) for x in v)
        val = d + m / 60 + s / 3600
        return round(-val if str(ref).upper() in ("S", "W") else val, 5)
    except Exception:
        return None


def privacy_findings(im: Image.Image) -> list[dict]:
    """What a person could learn from this photo's hidden data, in plain words."""
    out: list[dict] = []
    try:
        exif = im.getexif()
    except Exception:
        return out
    try:
        gps = exif.get_ifd(0x8825)
        lat, lon = _deg(gps.get(2), gps.get(1)), _deg(gps.get(4), gps.get(3))
        if lat is not None and lon is not None:
            out.append({"kind": "location", "label": "Where it was taken", "value": f"{lat}, {lon}",
                        "map": f"https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=17/{lat}/{lon}"})
        elif gps:
            out.append({"kind": "location", "label": "Location data", "value": f"{len(gps)} GPS fields"})
    except Exception:
        pass
    sub = {}
    try:
        sub = exif.get_ifd(0x8769)
    except Exception:
        pass
    dev = " ".join(str(exif.get(t, "")).strip("\x00 ") for t in (271, 272)).strip()  # Make, Model
    if dev:
        out.append({"kind": "device", "label": "Phone / camera", "value": dev[:60]})
    when = str(sub.get(36867) or exif.get(306) or "").strip("\x00 ")  # DateTimeOriginal / DateTime
    if when:
        out.append({"kind": "time", "label": "Exact date and time", "value": when[:30]})
    for tag, label in ((315, "Owner name"), (33432, "Copyright"), (305, "Edited with")):
        v = str(exif.get(tag, "")).strip("\x00 ")
        if v:
            out.append({"kind": "other", "label": label, "value": v[:60]})
    return out


def clean(im: Image.Image) -> Image.Image:
    """Apply EXIF orientation to the pixels, then rebuild a fresh image with no metadata.
    sRGB conversion: if an ICC profile exists we convert to sRGB so colours don't shift when dropped."""
    im = ImageOps.exif_transpose(im)
    icc = im.info.get("icc_profile")
    im = im.convert("RGB")
    if icc:
        try:
            from PIL import ImageCms
            src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
            im = ImageCms.profileToProfile(im, src, ImageCms.createProfile("sRGB"), outputMode="RGB")
        except Exception:
            pass
    fresh = Image.new("RGB", im.size)
    fresh.paste(im)
    return fresh


def redact(im: Image.Image, boxes: list[list[float]], mode: str = "pixelate") -> Image.Image:
    """boxes are [x, y, w, h] in fractions of width/height (from the browser selection tool)."""
    im = im.copy()
    W, H = im.size
    for b in boxes:
        x0, y0 = int(b[0] * W), int(b[1] * H)
        x1, y1 = int((b[0] + b[2]) * W), int((b[1] + b[3]) * H)
        if x1 - x0 < 2 or y1 - y0 < 2:
            continue
        region = im.crop((x0, y0, x1, y1))
        if mode == "black":
            region = Image.new("RGB", region.size, (0, 0, 0))
        elif mode == "blur":
            region = region.filter(ImageFilter.GaussianBlur(max(region.size) / 6))
        else:
            small = region.resize((max(1, region.width // 16), max(1, region.height // 16)), Image.BILINEAR)
            region = small.resize(region.size, Image.NEAREST)
        im.paste(region, (x0, y0))
    return im


def encode(im: Image.Image, fmt: str = "PNG", quality: int = 95) -> bytes:
    b = io.BytesIO()
    if fmt == "JPEG":
        im.save(b, "JPEG", quality=quality)  # no exif= argument -> nothing written
    else:
        im.save(b, "PNG")
    return b.getvalue()

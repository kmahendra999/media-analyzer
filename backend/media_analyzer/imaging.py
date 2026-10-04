"""Still-image helpers: loading, thumbnails, EXIF, colours and a quality estimate."""
import base64
import io
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageOps

Image.MAX_IMAGE_PIXELS = 400_000_000


def load(path: str | Path) -> Image.Image:
    img = Image.open(path)
    img = ImageOps.exif_transpose(img)
    return img.convert("RGB")


def save_webp(img: Image.Image, dest: Path, max_side: int, quality: int = 82) -> None:
    im = img.copy()
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    im.save(dest, "WEBP", quality=quality)


def to_b64_jpeg(img: Image.Image, max_side: int = 896) -> str:
    im = img.copy()
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=88)
    return base64.b64encode(buf.getvalue()).decode()


def to_bgr(img: Image.Image, max_side: int = 1600) -> np.ndarray:
    im = img.copy()
    im.thumbnail((max_side, max_side), Image.LANCZOS)
    return cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR)


def _num(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def _gps_decimal(dms, ref) -> float | None:
    try:
        d, m, s = (float(x) for x in dms)
        val = d + m / 60 + s / 3600
        return -val if ref in ("S", "W") else val
    except (TypeError, ValueError, ZeroDivisionError):
        return None


def exif(path: str | Path) -> dict:
    """Camera settings a photographer would look for. Missing fields are omitted."""
    out: dict = {}
    try:
        with Image.open(path) as img:
            ex = img.getexif()
            if not ex:
                return out
            sub = ex.get_ifd(0x8769)
            gps = ex.get_ifd(0x8825)
    except Exception:
        return out

    camera = " ".join(str(v).strip() for v in (ex.get(271), ex.get(272)) if v).strip()
    if camera:
        # Makers often repeat themselves ("NIKON NIKON E2000").
        parts = camera.split()
        out["camera"] = " ".join(p for i, p in enumerate(parts) if i == 0 or p.lower() != parts[i - 1].lower())
    if sub.get(42036):
        out["lens"] = str(sub[42036]).strip()
    t = _num(sub.get(33434))
    if t:
        out["shutter"] = f"1/{round(1 / t)}" if t < 1 else f"{t:g}s"
    f = _num(sub.get(33437))
    if f:
        out["aperture"] = f"f/{f:g}"
    iso = sub.get(34855)
    if iso:
        out["iso"] = int(iso[0] if isinstance(iso, (tuple, list)) else iso)
    fl = _num(sub.get(37386))
    if fl:
        out["focal_length"] = f"{fl:g}mm"
    flash = sub.get(37385)
    if flash is not None:
        out["flash"] = "Fired" if int(flash) & 1 else "Off"
    wb = sub.get(41987)
    if wb is not None:
        out["white_balance"] = "Manual" if int(wb) == 1 else "Auto"
    taken = sub.get(36867) or ex.get(306)
    if taken:
        s = str(taken).strip()
        if len(s) >= 19 and s[4] == ":" and s[7] == ":":
            out["taken_at"] = f"{s[0:4]}-{s[5:7]}-{s[8:10]}T{s[11:19]}"
    if gps:
        lat = _gps_decimal(gps.get(2), gps.get(1))
        lon = _gps_decimal(gps.get(4), gps.get(3))
        if lat is not None and lon is not None:
            out["gps"] = {"lat": round(lat, 6), "lon": round(lon, 6)}
    return out


def dominant_colors(img: Image.Image, k: int = 5) -> list[dict]:
    small = np.asarray(img.resize((72, 72), Image.BILINEAR), dtype=np.float32).reshape(-1, 3)
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, labels, centers = cv2.kmeans(small, k, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.ravel(), minlength=k)
    out = []
    for i in np.argsort(-counts):
        if counts[i] == 0:
            continue
        r, g, b = (int(round(c)) for c in centers[i])
        out.append({"hex": f"#{r:02x}{g:02x}{b:02x}", "pct": round(100 * counts[i] / counts.sum())})
    return out


def mean_color(img: Image.Image) -> str:
    r, g, b = (int(v) for v in np.asarray(img.resize((16, 16))).reshape(-1, 3).mean(axis=0))
    return f"#{r:02x}{g:02x}{b:02x}"


def quality(img: Image.Image) -> dict:
    """Heuristic technical quality (0-100) from sharpness, exposure, contrast and resolution.

    This measures the file, not the picture: a deliberately dark or soft photo scores low.
    """
    im = img.copy()
    im.thumbnail((1024, 1024), Image.BILINEAR)
    gray = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2GRAY)
    lap = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    sharp = min(1.0, max(0.0, (math.log10(lap + 1) - 1.0) / 2.0))
    mean = float(gray.mean())
    clipped = float(((gray < 4) | (gray > 251)).mean())
    exposure = max(0.0, 1 - (abs(mean - 118) / 118) ** 1.5 - clipped)
    contrast = min(1.0, float(gray.std()) / 60)
    pixels = img.width * img.height
    resolution = min(1.0, pixels / 6_000_000)
    score = 100 * (0.45 * sharp + 0.25 * exposure + 0.15 * contrast + 0.15 * resolution)
    score *= 0.6 + 0.4 * min(1.0, pixels / 1_000_000)  # tiny images can't rate highly however crisp
    return {
        "score": round(score, 1),
        "sharpness": round(sharp, 2),
        "exposure": round(exposure, 2),
        "contrast": round(contrast, 2),
        "resolution": round(resolution, 2),
    }


def crop_face(img: Image.Image, face: dict, dest: Path, size: int = 160) -> None:
    """Square crop around a normalised face box, with a little margin."""
    cx = (face["x"] + face["w"] / 2) * img.width
    cy = (face["y"] + face["h"] / 2) * img.height
    half = max(face["w"] * img.width, face["h"] * img.height) * 0.75
    box = (int(cx - half), int(cy - half), int(cx + half), int(cy + half))
    img.crop(box).resize((size, size), Image.LANCZOS).save(dest, "WEBP", quality=85)


def waveform_thumb(peaks: list[float], dest: Path, size=(640, 360)) -> None:
    w, h = size
    img = Image.new("RGB", size, "#14181c")
    draw = ImageDraw.Draw(img)
    n = 96
    step = max(1, len(peaks) // n)
    bars = [max(peaks[i : i + step] or [0]) for i in range(0, len(peaks), step)][:n]
    bw = w / max(1, len(bars))
    for i, p in enumerate(bars):
        bh = max(3, p * h * 0.7)
        x = i * bw
        draw.rounded_rectangle([x + bw * 0.2, (h - bh) / 2, x + bw * 0.8, (h + bh) / 2], radius=2, fill="#3fb8a8")
    img.save(dest, "WEBP", quality=85)

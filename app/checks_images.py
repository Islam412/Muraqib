from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter, ImageStat


def _laplacian_variance(img: Image.Image) -> float:
    # simple blur score: variance of Laplacian
    gray = img.convert("L")
    lap = gray.filter(ImageFilter.Kernel((3, 3), [-1, -1, -1, -1, 8, -1, -1, -1, -1], scale=1))
    stat = ImageStat.Stat(lap)
    return float(stat.var[0])


def _white_bg_ratio(img: Image.Image) -> float:
    rgb = img.convert("RGB").resize((64, 64))
    px = list(rgb.getdata())
    white = sum(1 for r, g, b in px if r > 245 and g > 245 and b > 245)
    return white / max(1, len(px))


def check_image(path: Path) -> dict[str, Any]:
    res: dict[str, Any] = {
        "exists": path.exists(),
        "path": str(path),
        "issues": [],
    }
    if not path.exists():
        res["issues"].append(("IMG_MISSING", "high", "image", "Image file missing", "Provide an image file named by SKU"))
        return res
    size_kb = path.stat().st_size / 1024
    res["size_kb"] = round(size_kb, 1)
    try:
        with Image.open(path) as im:
            w, h = im.size
            fmt = (im.format or path.suffix.lstrip(".")).upper()
            res.update({"width": w, "height": h, "format": fmt, "aspect": round(w / h, 3) if h else None})
            blur = _laplacian_variance(im)
            white_ratio = _white_bg_ratio(im)
            res["blur_score"] = round(blur, 2)
            res["white_bg_ratio"] = round(white_ratio, 3)

            min_dim = min(w, h)
            # Pixel-based resolution rules (do NOT flag by raw KB; WEBP compresses heavily)
            if min_dim < 500:
                res["issues"].append(("IMG_LOW_RES", "high", "image", f"Low resolution ({w}x{h}, min side {min_dim}px)", "Replace with image >= 1000px on shortest side"))
            elif min_dim < 800:
                res["issues"].append(("IMG_LOW_RES", "medium", "image", f"Borderline resolution ({w}x{h}, min side {min_dim}px)", "Prefer image >= 1000px on shortest side"))

            # Only flag tiny file size when it is clearly inconsistent with pixel count/format.
            pixels = max(1, w * h)
            bpp = (path.stat().st_size * 8) / pixels  # bits per pixel
            fmt_u = fmt.upper()
            # thresholds are conservative to avoid WEBP false positives
            very_low_bpp = bpp < (0.05 if fmt_u in {"WEBP", "AVIF"} else 0.08 if fmt_u in {"JPG", "JPEG"} else 0.02)
            if very_low_bpp and min_dim >= 800:
                res["issues"].append(("IMG_LOW_RES", "low", "image", f"File may be over-compressed ({res['size_kb']} KB for {w}x{h} {fmt})", "Check visual quality; export higher quality if artifacts appear"))

            ar = (w / h) if h else 0
            if ar < 0.7 or ar > 1.4:
                sev = "medium" if (ar < 0.5 or ar > 1.8) else "low"
                res["issues"].append(("IMG_BAD_ASPECT", sev, "image", f"Unusual aspect ratio ({w}x{h}, ratio {ar:.2f})", "Use product image with aspect ratio closer to 1:1 or 4:5"))

            # blur score: only warn when clearly blurry
            if blur < 35:
                res["issues"].append(("IMG_BLURRY", "high", "image", f"Image appears blurry (sharpness score {res['blur_score']})", "Use sharper source image"))
            elif blur < 60 and min_dim < 800:
                res["issues"].append(("IMG_BLURRY", "medium", "image", f"Image may be soft/blurry (sharpness score {res['blur_score']})", "Use sharper source image"))

            if white_ratio < 0.05:
                res.setdefault("notes", []).append("busy_background")
    except Exception as e:
        res["issues"].append(("IMG_LOW_RES", "high", "image", f"Unreadable/corrupt image: {e}", "Re-export the image"))
    return res

from __future__ import annotations

from pathlib import Path
from typing import Any

from PIL import Image, ImageFilter, ImageStat


def _laplacian_variance(img: Image.Image) -> float:
    gray = img.convert("L")
    lap = gray.filter(ImageFilter.Kernel((3, 3), [-1, -1, -1, -1, 8, -1, -1, -1, -1], scale=1))
    return float(ImageStat.Stat(lap).var[0])


def _white_bg_ratio(img: Image.Image) -> float:
    rgb = img.convert("RGB").resize((64, 64))
    px = [rgb.getpixel((x, y)) for y in range(64) for x in range(64)]
    white = sum(1 for r, g, b in px if r > 245 and g > 245 and b > 245)
    return white / max(1, len(px))


def image_stats(path: Path) -> dict[str, Any]:
    """Local, format-aware stats. Never raises; returns exists=False on failure."""
    res: dict[str, Any] = {"exists": path.exists(), "path": str(path)}
    if not path.exists():
        return res
    res["size_kb"] = round(path.stat().st_size / 1024, 1)
    try:
        with Image.open(path) as im:
            w, h = im.size
            fmt = (im.format or path.suffix.lstrip(".")).upper()
            res.update(
                {
                    "width": w,
                    "height": h,
                    "format": fmt,
                    "aspect": round(w / h, 3) if h else None,
                    "blur_score": round(_laplacian_variance(im), 2),
                    "white_bg_ratio": round(_white_bg_ratio(im), 3),
                }
            )
    except Exception as e:
        res["corrupt"] = type(e).__name__
    return res


def check_image(path: Path, reference: dict[str, float] | None = None) -> dict[str, Any]:
    """Return stats + local issues as (type, severity, field, description, fix)."""
    res = image_stats(path)
    res["issues"] = []
    if not res.get("exists"):
        res["issues"].append(("IMG_MISSING", "high", "image", "Image file is missing", "Provide an image file named by SKU"))
        return res
    if res.get("corrupt"):
        res["issues"].append(("OTHER", "high", "image", "Image is unreadable/corrupt", "Re-export the image"))
        return res
    w, h = res.get("width") or 0, res.get("height") or 0
    if not w or not h:
        return res
    min_dim = min(w, h)

    ref = reference or {}
    ref_min = ref.get("min_dim_median")
    ref_kb = ref.get("size_kb_median")
    ref_aspect = ref.get("aspect_median")

    severe_low = min_dim < 500 or (ref_min and min_dim < ref_min * 0.5)
    mild_low = min_dim < 800 or (ref_min and min_dim < ref_min * 0.7)
    if severe_low:
        res["issues"].append(("LOW_RESOLUTION", "high", "image", f"Low resolution ({w}x{h}, shortest side {min_dim}px)", "Use an image with the shortest side >= 1000px"))
    elif mild_low:
        res["issues"].append(("LOW_RESOLUTION", "medium", "image", f"Borderline resolution ({w}x{h}, shortest side {min_dim}px)", "Prefer the shortest side >= 1000px"))

    ar = (w / h) if h else 0
    extreme = ar < 0.45 or ar > 2.2
    uncommon = ar < 0.55 or ar > 1.9
    deviates = bool(ref_aspect and abs(ar - ref_aspect) > max(0.55, ref_aspect * 0.7))
    if ar and (extreme or (uncommon and deviates)):
        sev = "medium" if extreme else "low"
        res["issues"].append(("ASPECT_OUTLIER", sev, "image", f"Unusual aspect ratio ({w}x{h}, {ar:.2f})", "Use a 1:1 or 4:5 product image"))

    kb = res.get("size_kb") or 0
    if kb > 5000 or (ref_kb and kb > ref_kb * 6 and kb > 1500):
        res["issues"].append(("FILE_TOO_LARGE", "low", "image", f"Large file ({kb} KB)", "Compress the image for faster storefront loading"))

    pixels = max(1, w * h)
    bpp = (path.stat().st_size * 8) / pixels
    fmt = (res.get("format") or "").upper()
    very_low_bpp = bpp < (0.05 if fmt in {"WEBP", "AVIF"} else 0.08 if fmt in {"JPG", "JPEG"} else 0.02)
    if very_low_bpp and min_dim >= 800:
        res["issues"].append(("LOW_RESOLUTION", "low", "image", f"Possibly over-compressed ({kb} KB for {w}x{h} {fmt})", "Check visual artifacts; re-export at higher quality"))

    blur = res.get("blur_score") or 0
    if blur < 35:
        res["issues"].append(("BLUR", "high", "image", f"Image appears blurry (sharpness {blur:.0f})", "Use a sharper source image"))
    elif blur < 60 and min_dim < 800:
        res["issues"].append(("BLUR", "medium", "image", f"Image may be soft/blurry (sharpness {blur:.0f})", "Use a sharper source image"))

    return res

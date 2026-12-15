"""Private images. Decode once, strip metadata, never cache a screenshot on disk."""
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

LIMIT = 2_000_000


def normalize(data, *, seed=False):
    if not 0 < len(data) <= LIMIT:
        raise ValueError("Image too large")
    allowed = ("WEBP",) if seed else ("JPEG", "PNG")
    try:
        with Image.open(BytesIO(data), formats=allowed) as photo:
            if (photo.width * photo.height > 16_000_000 or min(photo.size) < 20
                    or max(photo.size) > 10 * min(photo.size) or getattr(photo, "is_animated", False)):
                raise ValueError("Unsupported image")
            photo.load()
            if photo.format == "JPEG" and not set(photo.info).difference(
                    {"jfif", "jfif_version", "jfif_unit", "jfif_density", "progressive", "progress"}):
                return data
            # Keep fine text readable in screen captures and remove GPS/EXIF from documents.
            clean = ImageOps.exif_transpose(photo).convert("RGB")
            clean.info.clear()
            if photo.format == "PNG":
                buf = BytesIO()
                clean.save(buf, format="PNG")
                if buf.tell() <= LIMIT:
                    return buf.getvalue()
            for edge, quality in [(3200, 94), (2400, 90), (1920, 85), (1440, 80)]:
                clean.thumbnail((edge, edge))
                buf = BytesIO()
                clean.save(buf, format="JPEG", quality=quality)
                if buf.tell() <= LIMIT:
                    return buf.getvalue()
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
        raise ValueError("Unreadable image") from error
    raise ValueError("Cannot fit image")


def safe(meta):
    return (meta.get("kind") == "photo" and meta.get("safe") is True
            and bool(meta.get("summary", "").strip()))

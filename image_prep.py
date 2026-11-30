"""
image_prep.py

Convert a photo from the library into an email-friendly JPEG:
- downscaled so the long edge is at most MAX_EDGE_PX (never upscaled)
- EXIF orientation baked into the pixels, so it displays upright everywhere
- re-encoded as JPEG (HEIC and other formats don't render inline in most clients)
- ICC colour profile kept (iPhone photos are Display P3), all other metadata
  stripped (notably GPS coordinates)

Pillow (with the pillow-heif plugin) handles the common formats. Anything it
can't decode (e.g. some RAW files) falls back to macOS's built-in `sips`.

Source files live inside the Photos library and are NEVER written to: Pillow
opens them read-only and encodes into memory; the sips fallback always writes
to a throwaway temp directory via --out (without --out, sips edits in place).
"""

import io
import pathlib
import subprocess
import tempfile

import pillow_heif
from PIL import Image, ImageOps, UnidentifiedImageError

pillow_heif.register_heif_opener()

MAX_EDGE_PX = 2048
JPEG_QUALITY = 85


class ImagePrepError(Exception):
    """Raised when a photo cannot be converted to an email-friendly JPEG."""


def prepare_for_email(
    path: str, max_edge: int = MAX_EDGE_PX, quality: int = JPEG_QUALITY
) -> bytes:
    """Return JPEG bytes for the photo at `path`, resized for email."""
    try:
        return _prepare_with_pillow(path, max_edge, quality)
    except (UnidentifiedImageError, OSError):
        # OSError covers truncated/unsupported files that Pillow partially recognises.
        return _prepare_with_sips(path, max_edge, quality)


def _prepare_with_pillow(path: str, max_edge: int, quality: int) -> bytes:
    with Image.open(path) as src:
        icc_profile = src.info.get("icc_profile")
        img = ImageOps.exif_transpose(src)
        img.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
        if img.mode not in ("RGB", "L"):
            img = img.convert("RGB")
        buf = io.BytesIO()
        img.save(
            buf,
            format="JPEG",
            quality=quality,
            optimize=True,
            progressive=True,
            icc_profile=icc_profile,
        )
    return buf.getvalue()


def _prepare_with_sips(path: str, max_edge: int, quality: int) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        out = pathlib.Path(tmp) / "out.jpg"
        result = subprocess.run(
            [
                "/usr/bin/sips",
                "-s", "format", "jpeg",
                "-s", "formatOptions", str(quality),
                "-Z", str(max_edge),
                path,
                "--out", str(out),  # REQUIRED: omitting it modifies `path` in place
            ],
            capture_output=True,
            text=True,
        )
        if result.returncode != 0 or not out.exists():
            raise ImagePrepError(
                f"Could not convert {path} to JPEG: {result.stderr.strip() or 'sips failed'}"
            )
        return out.read_bytes()

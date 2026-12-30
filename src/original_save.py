"""
Writing an edited picture back into the file it came from.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from PySide6.QtGui import QImage, QPixmap

# Formats that can be written back without losing what makes them special:
# GIF would lose its animation, TIFF its pages, SVG its vectors.
WRITABLE_SUFFIXES: dict[str, str] = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".webp": "WEBP",
    ".bmp": "BMP",
}
_JPEG_QUALITY = 95
_EXIF_ORIENTATION = 0x0112


def can_write_original(path: str) -> bool:
    """
    Args:
        path: Image file path.

    Returns:
        bool: True when the file exists and can be saved in its own format.
    """

    return Path(path).suffix.lower() in WRITABLE_SUFFIXES and Path(path).is_file()


def write_original(pixmap: QPixmap, path: str) -> bool:
    """
    Replaces an image file with new pixels, keeping its format.

    The new content is written beside the file and moved over it only when it
    is complete, so a failure leaves the original as it was. A JPEG keeps its
    camera data; the stored rotation is reset because the pixels are upright.

    Args:
        pixmap: New picture.
        path: File to replace.

    Returns:
        bool: True when the file was replaced.
    """

    target = Path(os.path.realpath(path))
    written_format = WRITABLE_SUFFIXES.get(target.suffix.lower())
    if written_format is None:
        return False
    temporary = ""
    try:
        handle, temporary = tempfile.mkstemp(
            prefix=".snappix-", suffix=target.suffix, dir=target.parent
        )
        os.close(handle)
        if written_format == "JPEG":
            _write_jpeg(pixmap.toImage(), target, temporary)
        elif not pixmap.save(temporary, written_format):
            return False
        if target.exists():
            os.chmod(temporary, target.stat().st_mode & 0o7777)
        os.replace(temporary, target)
    except (OSError, ValueError):
        return False
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)
    return True


def _write_jpeg(image: QImage, original: Path, temporary: str) -> None:
    """
    Encodes a JPEG, taking camera data and color profile over from the original.

    Args:
        image: New picture.
        original: File being replaced; may not exist.
        temporary: File to write.

    Returns:
        None
    """

    from PIL import Image

    rgb = image.convertToFormat(QImage.Format.Format_RGB888)
    picture = Image.frombuffer(
        "RGB",
        (rgb.width(), rgb.height()),
        bytes(rgb.constBits()),
        "raw",
        "RGB",
        rgb.bytesPerLine(),
        1,
    )
    options: dict[str, object] = {"quality": _JPEG_QUALITY}
    if original.is_file():
        with Image.open(original) as previous:
            exif = previous.getexif()
            if len(exif):
                exif[_EXIF_ORIENTATION] = 1
                options["exif"] = exif.tobytes()
            if previous.info.get("icc_profile"):
                options["icc_profile"] = previous.info["icc_profile"]
    picture.save(temporary, "JPEG", **options)

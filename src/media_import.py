"""
Helpers for importing external image and video files into Snappix editors.
"""

from __future__ import annotations

import json
import subprocess
from src.py_compat import dataclass
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QImageReader, QColor, QImage, QPainter, QPixmap

from src.constants import MAX_VIDEO_DURATION_MS, VIDEO_PROJECT_FILE_EXTENSION
from src.video_recorder import has_ffmpeg

SUPPORTED_IMAGE_SUFFIXES = frozenset(
    {
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".bmp",
        ".webp",
        ".tif",
        ".tiff",
        ".svg",
        ".svgz",
    }
)
IMAGE_FILE_FILTER = (
    "Images (*.png *.jpg *.jpeg *.gif *.bmp *.webp *.tif *.tiff *.svg *.svgz);;All Files (*)"
)
VIDEO_FILE_FILTER = (
    "Video Files (*.mp4 *.mkv *.webm *.mov *.avi *.m4v);;"
    f"Snappix Video Project (*{VIDEO_PROJECT_FILE_EXTENSION});;All Files (*)"
)

#: Longest edge used when a tiny SVG would otherwise look soft in the editor/print.
_SVG_MIN_EDGE_PX = 1024
#: Cap so a huge viewBox cannot allocate gigabytes of pixmap.
_SVG_MAX_EDGE_PX = 8192
#: Fallback when an SVG has neither a usable default size nor a viewBox.
_SVG_FALLBACK_SIZE = QSize(1024, 1024)


@dataclass(frozen=True, slots=True)
class VideoFileProbe:
    """
    Describes one importable video file discovered via ffprobe.

    Attributes:
        width: Video width in pixels.
        height: Video height in pixels.
        duration_ms: Video duration in milliseconds.
    """

    width: int
    height: int
    duration_ms: int


def pixmap_has_alpha_channel(pixmap: QPixmap) -> bool:
    """
    Returns whether a pixmap contains any non-opaque pixels.

    Args:
        pixmap: Source pixmap.

    Returns:
        bool: True when alpha transparency is present.
    """

    if pixmap.isNull():
        return False
    image = pixmap.toImage().convertToFormat(QImage.Format.Format_ARGB32)
    if not image.hasAlphaChannel():
        return False
    for y in range(image.height()):
        for x in range(image.width()):
            if image.pixelColor(x, y).alpha() < 255:
                return True
    return False


def build_import_canvas_background(image: QPixmap) -> QPixmap:
    """
    Builds a document background for one imported image tab.

    PNGs with transparency use a transparent background; opaque images use white.

    Args:
        image: Imported image pixmap.

    Returns:
        QPixmap: Background pixmap sized to the imported image.
    """

    background = QPixmap(image.size())
    if pixmap_has_alpha_channel(image):
        background.fill(Qt.GlobalColor.transparent)
    else:
        background.fill(QColor(255, 255, 255, 255))
    return background


def svg_render_size(default_size: QSize, view_box_size: QSize) -> QSize:
    """
    Picks a raster size that keeps SVG sharp when scaled in the editor or print preview.

    Prefers the SVG's own size, falls back to the viewBox, then to a square. Tiny
    drawings are upscaled (vector re-render) so enlarge-to-page stays crisp;
    oversized ones are capped.

    Args:
        default_size: ``QSvgRenderer.defaultSize()``.
        view_box_size: Size taken from the SVG viewBox.

    Returns:
        QSize: Pixel size to render into.
    """

    if default_size.isValid() and default_size.width() > 0 and default_size.height() > 0:
        size = QSize(default_size.width(), default_size.height())
    elif view_box_size.isValid() and view_box_size.width() > 0 and view_box_size.height() > 0:
        size = QSize(view_box_size.width(), view_box_size.height())
    else:
        size = QSize(_SVG_FALLBACK_SIZE)

    longest = max(size.width(), size.height())
    if longest < _SVG_MIN_EDGE_PX:
        scale = _SVG_MIN_EDGE_PX / float(longest)
        size = QSize(max(1, int(round(size.width() * scale))), max(1, int(round(size.height() * scale))))
    longest = max(size.width(), size.height())
    if longest > _SVG_MAX_EDGE_PX:
        scale = _SVG_MAX_EDGE_PX / float(longest)
        size = QSize(max(1, int(round(size.width() * scale))), max(1, int(round(size.height() * scale))))
    return size


def _is_svg_suffix(suffix: str) -> bool:
    """
    Returns whether a file suffix is an SVG (plain or gzip-compressed).

    Args:
        suffix: Lower-case suffix including the dot.

    Returns:
        bool: True for ``.svg`` and ``.svgz``.
    """

    return suffix in {".svg", ".svgz"}


def load_svg_pixmap(path: str | Path) -> QPixmap | None:
    """
    Renders one SVG file into a pixmap via QtSvg, with image-plugin fallback.

    Args:
        path: Local ``.svg`` / ``.svgz`` path.

    Returns:
        QPixmap | None: Rasterized drawing, or None when the file is unusable.
    """

    resolved = Path(path)
    if not _is_svg_suffix(resolved.suffix.lower()) or not resolved.is_file():
        return None

    absolute = str(resolved.resolve())
    try:
        from PySide6.QtSvg import QSvgRenderer
    except ImportError:
        QSvgRenderer = None  # type: ignore[misc, assignment]

    if QSvgRenderer is not None:
        renderer = QSvgRenderer(absolute)
        if renderer.isValid():
            view_box = renderer.viewBoxF()
            size = svg_render_size(
                renderer.defaultSize(),
                QSize(max(1, int(round(view_box.width()))), max(1, int(round(view_box.height())))),
            )
            pixmap = QPixmap(size)
            if not pixmap.isNull():
                pixmap.fill(Qt.GlobalColor.transparent)
                painter = QPainter(pixmap)
                if painter.isActive():
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                    renderer.render(painter)
                    painter.end()
                    if not pixmap.isNull():
                        return pixmap
                else:
                    painter.end()

    # Qt's SVG image plugin (and svgz) as a second chance when QSvgRenderer fails.
    fallback = QPixmap(absolute)
    if fallback.isNull():
        return None
    size = svg_render_size(fallback.size(), fallback.size())
    if size == fallback.size():
        return fallback
    return fallback.scaled(
        size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def load_image_pixmap(path: str | Path) -> QPixmap | None:
    """
    Loads one supported image file into a pixmap.

    Args:
        path: Local image file path.

    Returns:
        QPixmap | None: Loaded pixmap or None.
    """

    resolved = Path(path)
    suffix = resolved.suffix.lower()
    if suffix not in SUPPORTED_IMAGE_SUFFIXES or not resolved.is_file():
        return None
    if _is_svg_suffix(suffix):
        return load_svg_pixmap(resolved)
    # Upright: a phone stores the photo as the sensor saw it, plus its rotation.
    reader = QImageReader(str(resolved.resolve()))
    reader.setAutoTransform(True)
    pixmap = QPixmap.fromImage(reader.read())
    if pixmap.isNull():
        return None
    return pixmap


def validate_video_duration(duration_ms: int) -> bool:
    """
    Returns whether one video duration is within the editor's allowed limit.

    Applies to every video entering the video editor: recordings, imported
    files, and opened projects.

    Args:
        duration_ms: Video duration in milliseconds.

    Returns:
        bool: True when the duration is positive and at most
        :data:`~src.constants.MAX_VIDEO_DURATION_MS`.
    """

    return 0 < duration_ms <= MAX_VIDEO_DURATION_MS


def video_too_long_message(duration_ms: int = 0) -> str:
    """
    Builds the shared "video is too long" warning text.

    Args:
        duration_ms: Rejected duration in milliseconds. Mentioned in the text
            when greater than zero.

    Returns:
        str: Human-readable warning for a QMessageBox.
    """

    max_minutes = MAX_VIDEO_DURATION_MS // 60_000
    message = f"The video editor supports videos up to {max_minutes} minutes."
    if duration_ms > 0:
        actual_minutes = duration_ms / 60_000
        message += f"\n\nThis video is {actual_minutes:.1f} minutes long."
    return message


def probe_video_file(path: str | Path) -> VideoFileProbe | None:
    """
    Reads width, height, and duration for one local video file via ffprobe.

    Args:
        path: Local video file path.

    Returns:
        VideoFileProbe | None: Probe result, or None when probing fails.
    """

    if not has_ffmpeg():
        return None

    resolved = Path(path)
    if not resolved.is_file():
        return None

    from src.ffmpeg_setup import resolve_ffprobe_path

    ffprobe = resolve_ffprobe_path()
    if ffprobe is None:
        return None

    command = [
        ffprobe,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height",
        "-show_entries",
        "format=duration",
        "-of",
        "json",
        str(resolved),
    ]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None

    try:
        payload = json.loads(result.stdout or "{}")
    except json.JSONDecodeError:
        return None

    streams = payload.get("streams") or []
    if not streams:
        return None
    stream = streams[0]
    width = int(stream.get("width") or 0)
    height = int(stream.get("height") or 0)
    if width <= 0 or height <= 0:
        return None

    duration_raw = (payload.get("format") or {}).get("duration")
    try:
        duration_ms = int(float(duration_raw) * 1000)
    except (TypeError, ValueError):
        duration_ms = 0

    return VideoFileProbe(width=width, height=height, duration_ms=max(0, duration_ms))

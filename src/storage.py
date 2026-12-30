"""
Project file storage for Snappix.
"""

from __future__ import annotations

import base64
import json
import threading
import weakref
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QByteArray, QBuffer, QIODevice
from PySide6.QtGui import QImage, QPixmap

from src.constants import APP_FILE_EXTENSION, PROJECT_FORMAT_NAME, PROJECT_FORMAT_VERSION
from src.models import AnnotationModel, ProjectModel


# Qt maps the PNG "quality" to the zlib level: 80 is a light compression, about
# three times faster than the default for a file that is only slightly larger.
_PNG_QUALITY = 80


def _encode_base64_png(image: QImage) -> str:
    """
    Encodes an image as Base64 PNG data. Safe to run on a worker thread.

    Args:
        image: Source image.

    Returns:
        str: Base64 encoded PNG bytes.
    """

    byte_array = QByteArray()
    buffer = QBuffer(byte_array)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG", _PNG_QUALITY)
    return bytes(byte_array.toBase64()).decode("utf-8")


class DeferredPng:
    """
    The Base64 PNG of one image, encoded in the background.

    Encoding a camera photo takes seconds, so opening it must not wait for the
    result. ``str()`` returns it, waiting only when it is not ready yet.
    """

    def __init__(self, image: QImage) -> None:
        """
        Starts encoding.

        Args:
            image: Source image.
        """

        self._future = _ENCODER.submit(_encode_base64_png, image)

    def done(self) -> bool:
        """
        Returns:
            bool: True when ``str()`` no longer has to wait.
        """

        return self._future.done()

    def __str__(self) -> str:
        return self._future.result()

    def __eq__(self, other: object) -> bool:
        if other is self:
            return True
        if isinstance(other, (DeferredPng, str)):
            return str(self) == str(other)
        return NotImplemented

    def __hash__(self) -> int:
        return hash(str(self))


_ENCODER = ThreadPoolExecutor(max_workers=2, thread_name_prefix="snappix-png")
# One encoding per pixmap, kept exactly as long as somebody (the undo history)
# holds on to it.
_ENCODED: weakref.WeakValueDictionary[int, DeferredPng] = weakref.WeakValueDictionary()
_ENCODED_LOCK = threading.Lock()


def encoded_png(pixmap: QPixmap) -> DeferredPng:
    """
    Returns the background encoding of a pixmap, starting it when needed.

    Must be called on the GUI thread, where the pixmap lives.

    Args:
        pixmap: Source pixmap.

    Returns:
        DeferredPng: Shared by every caller asking for the same pixels.
    """

    key = pixmap.cacheKey()
    with _ENCODED_LOCK:
        encoded = _ENCODED.get(key)
        if encoded is None:
            encoded = DeferredPng(pixmap.toImage())
            _ENCODED[key] = encoded
    return encoded


def pixmap_to_base64_png(pixmap: QPixmap) -> str:
    """
    Encodes a pixmap as Base64 PNG data.

    Args:
        pixmap: Source pixmap.

    Returns:
        str: Base64 encoded PNG bytes.
    """

    return str(encoded_png(pixmap))


def base64_png_to_pixmap(value: str) -> QPixmap:
    """
    Decodes Base64 PNG data to a pixmap.

    Args:
        value: Base64 encoded PNG bytes.

    Returns:
        QPixmap: Decoded pixmap.
    """

    raw = base64.b64decode(value.encode("utf-8"))
    image = QImage()
    image.loadFromData(raw, "PNG")
    return QPixmap.fromImage(image)


def build_project_model(
    screenshot: QPixmap,
    annotation_models: list[AnnotationModel],
) -> ProjectModel:
    """
    Creates a serializable project model from editor state.

    Args:
        screenshot: Screenshot pixmap used as document background.
        annotation_models: Annotation list to persist.

    Returns:
        ProjectModel: Assembled project model.
    """

    return ProjectModel(
        format_name=PROJECT_FORMAT_NAME,
        format_version=PROJECT_FORMAT_VERSION,
        canvas_width=screenshot.width(),
        canvas_height=screenshot.height(),
        screenshot_png_base64=pixmap_to_base64_png(screenshot),
        annotations=annotation_models,
        metadata={},
    )


def save_project(path: str | Path, model: ProjectModel) -> None:
    """
    Saves a project model to disk as ZIP container.

    Args:
        path: Output file path.
        model: Project model to persist.

    Returns:
        None
    """

    output_path = Path(path)
    if output_path.suffix.lower() != APP_FILE_EXTENSION:
        output_path = output_path.with_suffix(APP_FILE_EXTENSION)

    output_path.parent.mkdir(parents=True, exist_ok=True)

    # Deep-copy annotation payloads so extracting image assets does not mutate
    # live in-memory models (to_dict keeps payload by reference).
    manifest = model.to_dict()
    manifest["annotations"] = [
        {
            **annotation,
            "payload": dict(annotation.get("payload", {}))
            if isinstance(annotation.get("payload"), dict)
            else {},
        }
        if isinstance(annotation, dict)
        else annotation
        for annotation in list(manifest.get("annotations", []))
    ]
    screenshot_data = base64.b64decode(model.screenshot_png_base64.encode("utf-8"))
    manifest["screenshot_png_base64"] = ""
    manifest["screenshot_path"] = "assets/screenshot.png"

    assets: dict[str, bytes] = {"assets/screenshot.png": screenshot_data}
    for annotation in manifest.get("annotations", []):
        if not isinstance(annotation, dict):
            continue
        payload = annotation.get("payload", {})
        if not isinstance(payload, dict):
            continue
        image_base64 = payload.get("image_png_base64")
        if not image_base64:
            continue
        asset_name = f"assets/image-{uuid4().hex}.png"
        assets[asset_name] = base64.b64decode(str(image_base64).encode("utf-8"))
        payload["image_png_base64"] = ""
        payload["image_asset_path"] = asset_name

    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, indent=2))
        for asset_path, asset_bytes in assets.items():
            # PNG data is compressed already; deflating it again only costs time.
            archive.writestr(asset_path, asset_bytes, compress_type=zipfile.ZIP_STORED)


def load_project(path: str | Path) -> ProjectModel:
    """
    Loads a project model from JSON or ZIP file.

    Args:
        path: Project file path.

    Returns:
        ProjectModel: Parsed project model.
    """

    source_path = Path(path)
    if source_path.suffix.lower() == ".json" or source_path.suffix.lower() == ".lshot":
        data = json.loads(source_path.read_text(encoding="utf-8"))
        return ProjectModel.from_dict(data)

    with zipfile.ZipFile(source_path, "r") as archive:
        manifest = json.loads(archive.read("manifest.json").decode("utf-8"))
        screenshot_path = str(manifest.get("screenshot_path", "assets/screenshot.png"))
        screenshot_data = archive.read(screenshot_path)
        manifest["screenshot_png_base64"] = base64.b64encode(screenshot_data).decode("utf-8")

        for annotation in manifest.get("annotations", []):
            if not isinstance(annotation, dict):
                continue
            payload = annotation.get("payload", {})
            if not isinstance(payload, dict):
                continue
            image_asset_path = payload.get("image_asset_path")
            if not image_asset_path:
                continue
            image_data = archive.read(str(image_asset_path))
            payload["image_png_base64"] = base64.b64encode(image_data).decode("utf-8")
            payload.pop("image_asset_path", None)

    return ProjectModel.from_dict(manifest)


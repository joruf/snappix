"""
Regression tests for Ctrl+S writing into the original file, and photo rotation.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from PIL import Image
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QColor, QImage, QPixmap

    from src.editor_window import EditorWindow
    from src.media_import import load_image_pixmap
    from src.open_preview import OpenPreview, read_scaled_image
    from src.original_save import can_write_original, write_original
    from src.session_recovery import EditorSessionTab, load_editor_session, save_editor_session
    from tests.qt_test_utils import ensure_qapp

    PYSIDE6_AVAILABLE = True
except ModuleNotFoundError:
    PYSIDE6_AVAILABLE = False


def _photo(path: Path, width: int = 80, height: int = 40, orientation: int = 6) -> Path:
    """
    Writes a JPEG the way a phone does: unrotated, with a rotation note.

    Args:
        path: Target file.
        width: Stored width.
        height: Stored height.
        orientation: EXIF orientation value.

    Returns:
        Path: The file.
    """

    exif = Image.Exif()
    exif[0x0112] = orientation
    exif[0x0110] = "Test Camera"
    Image.new("RGB", (width, height), (200, 30, 30)).save(path, "JPEG", exif=exif.tobytes())
    return path


@unittest.skipUnless(PYSIDE6_AVAILABLE, "PySide6 and Pillow are required")
class TestPhotos(unittest.TestCase):
    """
    Verifies camera rotation and the preview decoding.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qapp()

    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.folder = Path(self._directory.name)

    def test_a_rotated_photo_loads_upright(self) -> None:
        """
        Ensures the stored rotation is applied.
        """

        pixmap = load_image_pixmap(_photo(self.folder / "a.jpg"))

        self.assertEqual((pixmap.width(), pixmap.height()), (40, 80))

    def test_the_preview_fits_the_upright_picture(self) -> None:
        """
        Ensures the bounds apply to the picture as shown, not as stored.
        """

        path = _photo(self.folder / "a.jpg", 800, 400)

        image = read_scaled_image(str(path), QSize(300, 200))

        self.assertEqual((image.width(), image.height()), (100, 200))

    def test_the_preview_page_shows_the_picture(self) -> None:
        """
        Ensures the stand-in carries the image and reaches the screen.
        """

        image = QImage(20, 10, QImage.Format.Format_RGB32)
        image.fill(QColor(0, 0, 0))
        preview = OpenPreview(["a.jpg"], image)
        self.addCleanup(preview.close)
        preview.show()

        preview.wait_until_painted()

        self.assertEqual(preview.picture.pixmap().width(), 20)

    def test_writing_a_photo_keeps_camera_data_and_stays_upright(self) -> None:
        """
        Ensures no metadata is lost and the rotation is not applied twice.
        """

        path = _photo(self.folder / "a.jpg")

        self.assertTrue(write_original(load_image_pixmap(path), str(path)))

        with Image.open(path) as saved:
            self.assertEqual(saved.size, (40, 80))
            self.assertEqual(saved.getexif()[0x0110], "Test Camera")
            self.assertEqual(saved.getexif()[0x0112], 1)

    def test_a_failed_write_leaves_the_original(self) -> None:
        """
        Ensures the file is only replaced by a complete one.
        """

        path = _photo(self.folder / "a.jpg")
        before = path.read_bytes()

        with patch("os.replace", side_effect=OSError("disk full")):
            self.assertFalse(write_original(load_image_pixmap(path), str(path)))

        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(sorted(self.folder.iterdir()), [path])

    def test_formats_that_would_lose_content_are_not_written(self) -> None:
        """
        Ensures GIF, TIFF and SVG originals are never overwritten.
        """

        for name in ("a.gif", "a.tif", "a.svg"):
            (self.folder / name).write_bytes(b"x")
            self.assertFalse(can_write_original(str(self.folder / name)))

    def test_save_writes_crop_and_size_into_the_opened_file(self) -> None:
        """
        Ensures Ctrl+S changes the original without asking.
        """

        path = self.folder / "shot.png"
        pixmap = QPixmap(60, 40)
        pixmap.fill(QColor(0, 0, 255))
        pixmap.save(str(path), "PNG")
        editor = EditorWindow(load_image_pixmap(path))
        self.addCleanup(editor.deleteLater)
        editor.set_opened_from(str(path))
        editor.canvas.set_screenshot(pixmap.copy(0, 0, 30, 20))

        with patch("src.editor_window.QFileDialog.getSaveFileName") as dialog:
            editor.save_document()

        dialog.assert_not_called()
        self.assertEqual(QImage(str(path)).size(), QSize(30, 20))

    def test_a_rotated_picture_is_saved_rotated_and_can_be_undone(self) -> None:
        """
        Ensures rotating, saving and undoing work together.
        """

        path = _photo(self.folder / "a.jpg", 80, 40, orientation=1)
        editor = EditorWindow(load_image_pixmap(path))
        self.addCleanup(editor.deleteLater)
        editor.set_opened_from(str(path))

        editor.canvas.rotate_document(clockwise=True)
        editor.save_document()

        with Image.open(path) as saved:
            self.assertEqual(saved.size, (40, 80))
        editor.undo()
        size = editor.canvas.screenshot().size()
        self.assertEqual((size.width(), size.height()), (80, 40))

    def test_the_original_survives_a_restart(self) -> None:
        """
        Ensures a restored tab still knows which file Save writes into.
        """

        recovery = self.folder / "tab.sfp"
        recovery.write_bytes(b"x")
        with patch(
            "src.session_recovery.session_manifest_path",
            return_value=self.folder / "session.json",
        ):
            save_editor_session(
                [EditorSessionTab(title="a", recovery_path=str(recovery), original_file="/p/a.jpg")]
            )
            restored = load_editor_session()

        self.assertEqual(restored[0].original_file, "/p/a.jpg")


if __name__ == "__main__":
    unittest.main()

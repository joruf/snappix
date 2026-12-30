"""
Regression tests for opening large pictures quickly.
"""

from __future__ import annotations

import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

try:
    from PySide6.QtGui import QColor, QPixmap
    from PySide6.QtNetwork import QLocalServer

    from src.instance_client import hand_over_files, instance_server_name
    from src.storage import (
        base64_png_to_pixmap,
        build_project_model,
        encoded_png,
        pixmap_to_base64_png,
        save_project,
    )
    from tests.qt_test_utils import ensure_qapp

    PYSIDE6_AVAILABLE = True
except ModuleNotFoundError:
    PYSIDE6_AVAILABLE = False


def _pixmap(width: int = 40, height: int = 30) -> QPixmap:
    """
    Args:
        width: Image width.
        height: Image height.

    Returns:
        QPixmap: Solid test image.
    """

    pixmap = QPixmap(width, height)
    pixmap.fill(QColor(10, 200, 30))
    return pixmap


@unittest.skipUnless(PYSIDE6_AVAILABLE, "PySide6 is required")
class TestDeferredEncoding(unittest.TestCase):
    """
    Verifies that opening a picture does not wait for its PNG encoding.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qapp()

    def test_same_pixels_are_encoded_once(self) -> None:
        """
        Ensures undo history and recovery share one encoding.
        """

        pixmap = _pixmap()
        first = encoded_png(pixmap)

        self.assertIs(encoded_png(pixmap), first)
        self.assertEqual(pixmap_to_base64_png(pixmap), str(first))
        self.assertEqual(base64_png_to_pixmap(str(first)).size(), pixmap.size())

    def test_changed_pixels_are_encoded_anew(self) -> None:
        """
        Ensures a different picture never reuses an old encoding.
        """

        pixmap = _pixmap()
        first = encoded_png(pixmap)
        changed = pixmap.copy()
        changed.fill(QColor(200, 0, 0))

        self.assertNotEqual(encoded_png(changed), first)

    def test_asking_for_the_encoding_does_not_block(self) -> None:
        """
        Ensures the caller gets a handle back while the work goes on.
        """

        def slow(_image) -> str:
            time.sleep(0.5)
            return "data"

        with patch("src.storage._encode_base64_png", slow):
            started = time.monotonic()
            encoded = encoded_png(_pixmap())
            self.assertLess(time.monotonic() - started, 0.3)
            self.assertFalse(encoded.done())
            self.assertEqual(str(encoded), "data")

    def test_project_stores_png_without_compressing_it_twice(self) -> None:
        """
        Ensures the image asset is stored as it is.
        """

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "tab.sfp"
            save_project(path, build_project_model(_pixmap(), []))
            with zipfile.ZipFile(path) as archive:
                info = archive.getinfo("assets/screenshot.png")

        self.assertEqual(info.compress_type, zipfile.ZIP_STORED)


@unittest.skipUnless(
    PYSIDE6_AVAILABLE and sys.platform.startswith("linux"),
    "the fast hand-over is Linux only",
)
class TestFastHandOver(unittest.TestCase):
    """
    Verifies passing a file to the running instance without Qt.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qapp()

    def setUp(self) -> None:
        self._directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._directory.cleanup)
        self.image = Path(self._directory.name) / "photo with space.png"
        _pixmap().save(str(self.image), "PNG")
        name = patch(
            "src.instance_client.instance_server_name",
            return_value=f"snappix-test-{id(self)}",
        )
        name.start()
        self.addCleanup(name.stop)
        self.server_name = f"snappix-test-{id(self)}"

    def test_running_instance_receives_the_path(self) -> None:
        """
        Ensures the socket QLocalServer listens on gets an "open" message.
        """

        QLocalServer.removeServer(self.server_name)
        server = QLocalServer()
        self.assertTrue(server.listen(self.server_name))
        self.addCleanup(server.close)

        self.assertTrue(hand_over_files([str(self.image)]))

        self.assertTrue(server.waitForNewConnection(2000))
        connection = server.nextPendingConnection()
        if not connection.bytesAvailable():
            self.assertTrue(connection.waitForReadyRead(2000))
        message = bytes(connection.readAll().data()).decode("utf-8")
        self.assertEqual(message, f"open\n{self.image}")

    def test_without_a_running_instance_the_normal_start_goes_on(self) -> None:
        """
        Ensures nobody listening is not treated as success.
        """

        self.assertFalse(hand_over_files([str(self.image)]))

    def test_commands_and_options_are_not_handed_over(self) -> None:
        """
        Ensures only plain file arguments take the shortcut.
        """

        self.assertFalse(hand_over_files([]))
        self.assertFalse(hand_over_files(["--autostart"]))
        self.assertFalse(hand_over_files(["open", str(self.image)]))

    def test_server_name_is_per_user(self) -> None:
        """
        Ensures two accounts do not share a socket.
        """

        with patch("getpass.getuser", return_value="someone"):
            self.assertIn("someone", instance_server_name())


if __name__ == "__main__":
    unittest.main()

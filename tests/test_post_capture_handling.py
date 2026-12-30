"""
Unit tests for AppController's post-capture action handling.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from src.config import POST_CAPTURE_CLIPBOARD, POST_CAPTURE_SAVE
from src.global_hotkeys import PRINT_KEY_ACTION
from src.post_capture_service import DEFAULT_FILENAME_TEMPLATE

try:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor, QGuiApplication, QPixmap
    from src.capture import CaptureMode
    from tests.qt_test_utils import ensure_qapp

    PYSIDE6_AVAILABLE = True
except ModuleNotFoundError:
    PYSIDE6_AVAILABLE = False


def _make_controller(*, post_capture_action: str, save_directory: Path | None = None):
    """
    Builds a bare AppController instance with only the attributes
    ``_handle_capture_result`` touches, bypassing the heavy real ``__init__``
    (tray icon, singleton lock, config bootstrap) per the project's existing
    ``object.__new__(AppController)`` test pattern.

    Args:
        post_capture_action: Configured post-capture action to simulate.
        save_directory: Directory returned by ``_capture_save_directory``.

    Returns:
        AppController: Bare controller instance ready for _handle_capture_result.
    """

    from run import AppController

    controller = object.__new__(AppController)
    controller.config = SimpleNamespace(
        post_capture_action=post_capture_action,
        capture_filename_template=DEFAULT_FILENAME_TEMPLATE,
    )
    controller.capture_panel = MagicMock()
    controller._QMessageBox = MagicMock()
    controller._tray_available = True
    controller.tray_icon = MagicMock()
    controller.tray_icon.isVisible.return_value = True
    controller.editor_tabs = MagicMock()
    controller.editor_tabs.count.return_value = 0
    controller._create_editor_tab = MagicMock()
    if save_directory is not None:
        controller._capture_save_directory = MagicMock(return_value=save_directory)
    return controller


@unittest.skipUnless(PYSIDE6_AVAILABLE, "PySide6 is required for post-capture handling tests")
class TestHandleCaptureResult(unittest.TestCase):
    """
    Verifies AppController._handle_capture_result branches on a null pixmap,
    clipboard, save, and default-to-editor post-capture actions.
    """

    @classmethod
    def setUpClass(cls) -> None:
        """
        Ensures a Qt application exists for QPixmap/clipboard operations.
        """

        cls._app = ensure_qapp()

    def test_null_pixmap_warns_and_shows_panel(self) -> None:
        """
        Ensures an empty capture warns the user and reopens the capture panel.
        """

        controller = _make_controller(post_capture_action=POST_CAPTURE_CLIPBOARD)
        controller._handle_capture_result(QPixmap())

        controller._QMessageBox.warning.assert_called_once()
        controller.capture_panel.show.assert_called_once()
        controller.tray_icon.showMessage.assert_not_called()

    def test_clipboard_action_copies_and_notifies(self) -> None:
        """
        Ensures the clipboard action copies the pixmap and shows a tray notification.
        """

        controller = _make_controller(post_capture_action=POST_CAPTURE_CLIPBOARD)
        pixmap = QPixmap(10, 10)
        pixmap.fill(QColor(0, 255, 0))

        controller._handle_capture_result(pixmap)

        controller.capture_panel.show.assert_called_once()
        controller.tray_icon.showMessage.assert_called_once()
        controller._create_editor_tab.assert_not_called()

    def test_save_action_success_writes_file_and_notifies(self) -> None:
        """
        Ensures the save action writes a PNG to the configured directory.
        """

        pixmap = QPixmap(10, 10)
        pixmap.fill(QColor(0, 0, 255))
        with tempfile.TemporaryDirectory() as tmp_dir:
            directory = Path(tmp_dir)
            controller = _make_controller(
                post_capture_action=POST_CAPTURE_SAVE,
                save_directory=directory,
            )

            controller._handle_capture_result(pixmap)

            saved_files = list(directory.glob("snappix_*.png"))
            self.assertEqual(len(saved_files), 1)
        controller.capture_panel.show.assert_called_once()
        controller.tray_icon.showMessage.assert_called_once()
        controller._QMessageBox.warning.assert_not_called()

    def test_save_action_failure_warns(self) -> None:
        """
        Ensures a failed save shows a warning instead of a tray notification.
        """

        pixmap = QPixmap(10, 10)
        pixmap.fill(QColor(0, 0, 0))
        # A directory that does not exist makes the pixmap.save() call fail.
        missing_directory = Path(tempfile.mkdtemp()) / "does-not-exist"
        controller = _make_controller(
            post_capture_action=POST_CAPTURE_SAVE,
            save_directory=missing_directory,
        )

        controller._handle_capture_result(pixmap)

        controller._QMessageBox.warning.assert_called_once()
        controller.tray_icon.showMessage.assert_not_called()

    def test_default_action_opens_editor_tab(self) -> None:
        """
        Ensures any other configured action falls back to opening an editor tab.
        """

        with tempfile.TemporaryDirectory() as directory:
            controller = _make_controller(
                post_capture_action="open_editor", save_directory=Path(directory)
            )
            pixmap = QPixmap(10, 10)
            pixmap.fill(QColor(255, 255, 0))

            controller._handle_capture_result(pixmap)

            controller._create_editor_tab.assert_called_once()
            controller.capture_panel.show.assert_called_once()
            # The capture is a file before its tab exists: the tab is handed it.
            handed = controller._create_editor_tab.call_args.kwargs["capture_file"]
            self.assertEqual(Path(handed).parent, Path(directory))
            self.assertTrue(Path(handed).is_file())


@unittest.skipUnless(PYSIDE6_AVAILABLE, "PySide6 is required for post-capture handling tests")
class TestCapturePanelToTray(unittest.TestCase):
    """
    Verifies closing the capture panel into the system tray.
    """

    def test_hiding_the_panel_shows_no_tray_message(self) -> None:
        """
        Ensures minimizing to the tray is silent.
        """

        controller = _make_controller(post_capture_action="editor")
        controller._is_quitting = False
        controller._save_editor_session = MagicMock()

        controller._on_capture_panel_close()

        controller.capture_panel.hide.assert_called_once()
        controller._save_editor_session.assert_called_once()
        controller.tray_icon.showMessage.assert_not_called()


@unittest.skipUnless(PYSIDE6_AVAILABLE, "PySide6 is required for post-capture handling tests")
class TestPrintKeyCapture(unittest.TestCase):
    """
    Verifies the Print key: select an area, copy it, disturb nothing else.
    """

    @classmethod
    def setUpClass(cls) -> None:
        """
        Ensures a Qt application exists for QPixmap/clipboard operations.
        """

        cls._app = ensure_qapp()

    def setUp(self) -> None:
        """
        Starts every test with an empty clipboard.
        """

        QGuiApplication.clipboard().clear()

    def _controller(self, *, panel_visible: bool = False):
        """
        Builds a controller whose setting says "open in editor".

        Args:
            panel_visible: Whether the capture panel is showing.

        Returns:
            AppController: Bare controller.
        """

        controller = _make_controller(post_capture_action="editor")
        controller.capture_panel.isVisible.return_value = panel_visible
        controller._capture_in_progress = False
        controller._recording_in_progress = False
        controller._minimize_editor_for_capture = MagicMock()
        controller._restore_editor_after_capture = MagicMock()
        controller._save_capture_pixmap = MagicMock()
        return controller

    def _press(self, controller, action: str = PRINT_KEY_ACTION, held=None):
        """
        Fires one global hotkey and returns the capture it started.

        Args:
            controller: Controller under test.
            action: Hotkey action identifier.
            held: Keyboard modifiers reported as held down.

        Returns:
            MagicMock: Patched ``execute_capture_request``.
        """

        held = Qt.KeyboardModifier.NoModifier if held is None else held
        with patch("src.capture.execute_capture_request") as execute, patch.object(
            QGuiApplication, "queryKeyboardModifiers", return_value=held
        ):
            controller._on_global_hotkey(action)
        return execute

    def _shot(self) -> QPixmap:
        """
        Returns:
            QPixmap: Small solid test image.
        """

        pixmap = QPixmap(12, 8)
        pixmap.fill(QColor(255, 0, 0))
        return pixmap

    def test_selects_an_area_at_once_and_only_copies_it(self) -> None:
        """
        Ensures no delay, no editor tab, no file and no window changes.
        """

        controller = self._controller()

        request = self._press(controller).call_args.kwargs
        request["on_capture"](self._shot())

        self.assertEqual(request["request"].mode, CaptureMode.REGION)
        self.assertEqual(request["request"].delay_seconds, 0)
        self.assertEqual(QGuiApplication.clipboard().pixmap().size().width(), 12)
        controller._create_editor_tab.assert_not_called()
        controller._save_capture_pixmap.assert_not_called()
        controller._minimize_editor_for_capture.assert_not_called()
        controller._restore_editor_after_capture.assert_not_called()
        controller.capture_panel.show.assert_not_called()
        controller.tray_icon.showMessage.assert_called_once()
        self.assertFalse(controller._capture_in_progress)

    def test_a_visible_panel_returns_without_taking_focus(self) -> None:
        """
        Ensures the panel comes back non-activating.
        """

        controller = self._controller(panel_visible=True)

        self._press(controller).call_args.kwargs["on_capture"](self._shot())

        controller.capture_panel.show.assert_called_once()
        controller.capture_panel.raise_.assert_not_called()
        controller.capture_panel.setAttribute.assert_any_call(
            Qt.WidgetAttribute.WA_ShowWithoutActivating, True
        )

    def test_cancel_keeps_the_clipboard(self) -> None:
        """
        Ensures Escape leaves the clipboard and a hidden panel alone.
        """

        controller = self._controller()
        QGuiApplication.clipboard().setText("before")

        self._press(controller).call_args.kwargs["on_cancel"]()

        self.assertEqual(QGuiApplication.clipboard().text(), "before")
        controller.capture_panel.show.assert_not_called()
        self.assertFalse(controller._capture_in_progress)

    def test_modified_print_keys_belong_to_the_desktop(self) -> None:
        """
        Ensures Ctrl/Shift/Alt/Super + Print start nothing.
        """

        for held in (
            Qt.KeyboardModifier.ControlModifier,
            Qt.KeyboardModifier.ShiftModifier,
            Qt.KeyboardModifier.AltModifier,
            Qt.KeyboardModifier.MetaModifier,
        ):
            with self.subTest(held=held):
                self._press(self._controller(), held=held).assert_not_called()

    def test_ignored_while_recording(self) -> None:
        """
        Ensures the Print key does nothing during a recording.
        """

        controller = self._controller()
        controller._recording_in_progress = True

        self._press(controller).assert_not_called()

    def test_other_area_hotkey_still_opens_the_editor(self) -> None:
        """
        Ensures the configured area hotkey keeps its post-capture action.
        """

        controller = self._controller()
        controller.capture_panel.delay_slider.value.return_value = 3
        controller._store_capture_file = MagicMock(return_value="")

        request = self._press(controller, "capture_region").call_args.kwargs
        request["on_capture"](self._shot())

        self.assertEqual(request["request"].delay_seconds, 3)
        controller._minimize_editor_for_capture.assert_called_once()
        controller._create_editor_tab.assert_called_once()


@unittest.skipUnless(PYSIDE6_AVAILABLE, "PySide6 is required for post-capture handling tests")
class TestInitialRecoveryWaitsForEncoding(unittest.TestCase):
    """
    Verifies that a new tab is shown before its picture is written to disk.
    """

    @classmethod
    def setUpClass(cls) -> None:
        cls._app = ensure_qapp()

    def test_snapshot_follows_once_the_encoding_is_done(self) -> None:
        """
        Ensures nothing is written while the image is still being encoded.
        """

        controller = _make_controller(post_capture_action="editor")
        controller._save_editor_session = MagicMock()
        editor = MagicMock()
        editor.recovery_encoding_pending.side_effect = [True, False]
        timers: list = []

        with patch("PySide6.QtCore.QTimer.singleShot", lambda _ms, run: timers.append(run)):
            controller._initialize_tab_recovery(editor)
            timers.pop(0)()
            editor.flush_initial_recovery_snapshot.assert_not_called()
            controller._save_editor_session.assert_not_called()
            timers.pop(0)()

        editor.flush_initial_recovery_snapshot.assert_called_once()
        controller._save_editor_session.assert_called_once()


if __name__ == "__main__":
    unittest.main()

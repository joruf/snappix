"""
Tests for moving unused windows into the system tray.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QSystemTrayIcon, QWidget

from src.config import HIDE_TO_TRAY_CHOICES, AppConfig, ConfigManager
from src.settings_dialog import SettingsDialog
from src.tray_autohide import TrayAutoHide
from tests.qt_test_utils import ensure_qapp


class TrayAutoHideTests(unittest.TestCase):
    """
    The window leaves the taskbar only after staying unused.
    """

    def setUp(self) -> None:
        self.app = ensure_qapp()
        self.busy = False
        self.hidden_calls = 0
        self.window = QWidget()
        self.addCleanup(self.window.close)
        self.autohide = TrayAutoHide(lambda: self.busy)
        self.autohide.watch(self.window, self._count_hidden)
        self.autohide.set_delay_minutes(5)
        self.window.show()
        self._focus(self.window)

    def _focus(self, window: QWidget) -> None:
        window.activateWindow()
        self.app.processEvents()

    def _switch_away(self) -> QWidget:
        other = QWidget()
        self.addCleanup(other.close)
        other.show()
        self._focus(other)
        return other

    def _count_hidden(self) -> None:
        self.hidden_calls += 1

    def _timer(self):
        return self.autohide._timers[self.window]

    def _expire(self) -> None:
        self._timer().stop()
        self._timer().timeout.emit()
        self.app.processEvents()

    def test_open_window_without_focus_is_hidden(self) -> None:
        self._switch_away()
        self.assertTrue(self._timer().isActive())
        self._expire()
        self.assertTrue(self.window.isHidden())
        self.assertEqual(self.hidden_calls, 1)

    def test_coming_back_to_the_window_cancels_the_wait(self) -> None:
        self._switch_away()
        self._focus(self.window)
        self.assertFalse(self._timer().isActive())

    def test_the_window_in_use_is_left_alone(self) -> None:
        self.assertFalse(self._timer().isActive())
        self._expire()
        self.assertTrue(self.window.isVisible())

    def test_minimizing_starts_the_chosen_time(self) -> None:
        self.window.showMinimized()
        self.app.processEvents()
        self.assertTrue(self._timer().isActive())
        self.assertEqual(self._timer().interval(), 5 * 60_000)

    def test_restoring_cancels_the_wait(self) -> None:
        self.window.showMinimized()
        self.app.processEvents()
        self.window.showNormal()
        self.app.processEvents()
        self.assertFalse(self._timer().isActive())

    def test_expiry_hides_and_the_next_show_is_not_minimized(self) -> None:
        self.window.showMinimized()
        self.app.processEvents()
        self._expire()
        self.assertTrue(self.window.isHidden())
        self.assertEqual(self.hidden_calls, 1)
        self.window.show()
        self.app.processEvents()
        self.assertFalse(self.window.isMinimized())

    def test_maximized_window_comes_back_maximized(self) -> None:
        self.window.showMaximized()
        self.app.processEvents()
        self.window.setWindowState(
            self.window.windowState() | Qt.WindowState.WindowMinimized
        )
        self.app.processEvents()
        self._expire()
        self.assertTrue(self.window.isHidden())
        self.assertTrue(self.window.windowState() & Qt.WindowState.WindowMaximized)

    def test_busy_application_waits_again(self) -> None:
        self.window.showMinimized()
        self.app.processEvents()
        self.busy = True
        self._expire()
        self.assertFalse(self.window.isHidden())
        self.assertTrue(self._timer().isActive())
        self.assertEqual(self.hidden_calls, 0)

    def test_never_keeps_the_window(self) -> None:
        self.window.showMinimized()
        self.app.processEvents()
        self.autohide.set_delay_minutes(0)
        self.assertFalse(self._timer().isActive())

    def test_switching_on_covers_an_already_minimized_window(self) -> None:
        self.autohide.set_delay_minutes(0)
        self.window.showMinimized()
        self.app.processEvents()
        self.autohide.set_delay_minutes(1)
        self.assertTrue(self._timer().isActive())
        self.assertEqual(self._timer().interval(), 60_000)


class TrayAutoHideSettingTests(unittest.TestCase):
    """
    The choice is offered in the settings and survives a restart.
    """

    def setUp(self) -> None:
        self.app = ensure_qapp()

    def _dialog(self, config: AppConfig, tray: bool = True) -> SettingsDialog:
        with mock.patch.object(
            QSystemTrayIcon, "isSystemTrayAvailable", return_value=tray
        ):
            dialog = SettingsDialog(config)
        self.addCleanup(dialog.close)
        return dialog

    def test_default_is_never(self) -> None:
        self.assertEqual(AppConfig().hide_to_tray_minutes, 0)

    def test_select_box_offers_every_choice(self) -> None:
        combo = self._dialog(AppConfig()).hide_to_tray_combo
        self.assertEqual(
            [combo.itemData(index) for index in range(combo.count())],
            list(HIDE_TO_TRAY_CHOICES),
        )

    def test_selection_reaches_the_configuration(self) -> None:
        dialog = self._dialog(AppConfig(hide_to_tray_minutes=10))
        self.assertEqual(dialog.hide_to_tray_combo.currentData(), 10)
        dialog.hide_to_tray_combo.setCurrentIndex(
            dialog.hide_to_tray_combo.findData(30)
        )
        self.assertEqual(dialog.build_config().hide_to_tray_minutes, 30)

    def test_disabled_without_a_system_tray(self) -> None:
        combo = self._dialog(AppConfig(), tray=False).hide_to_tray_combo
        self.assertFalse(combo.isEnabled())

    def test_saved_and_loaded_again(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            manager = ConfigManager(Path(folder) / "config.json")
            manager.save(AppConfig(hide_to_tray_minutes=60))
            self.assertEqual(manager.load().hide_to_tray_minutes, 60)

    def test_unknown_stored_value_means_never(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            manager = ConfigManager(Path(folder) / "config.json")
            manager.config_path.write_text('{"hide_to_tray_minutes": 7}', "utf-8")
            self.assertEqual(manager.load().hide_to_tray_minutes, 0)


class TrayAutoHideControllerTests(unittest.TestCase):
    """
    The application only hides windows when that is safe and reachable.
    """

    def setUp(self) -> None:
        self.app = ensure_qapp()

    def _controller(self, minutes: int = 5, tray: bool = True):
        from run import AppController

        controller = object.__new__(AppController)
        controller.config = AppConfig(hide_to_tray_minutes=minutes)
        controller._tray_available = tray
        controller._tray_autohide = mock.Mock()
        controller._capture_in_progress = False
        controller._recording_in_progress = False
        return controller

    def test_configured_delay_is_applied(self) -> None:
        controller = self._controller(minutes=10)
        controller._apply_tray_autohide()
        controller._tray_autohide.set_delay_minutes.assert_called_once_with(10)

    def test_without_a_tray_nothing_is_ever_hidden(self) -> None:
        controller = self._controller(tray=False)
        controller._apply_tray_autohide()
        controller._tray_autohide.set_delay_minutes.assert_called_once_with(0)

    def test_capture_and_recording_count_as_busy(self) -> None:
        controller = self._controller()
        self.assertFalse(controller._is_busy_for_autohide())
        controller._capture_in_progress = True
        self.assertTrue(controller._is_busy_for_autohide())
        controller._capture_in_progress = False
        controller._recording_in_progress = True
        self.assertTrue(controller._is_busy_for_autohide())


if __name__ == "__main__":
    unittest.main()

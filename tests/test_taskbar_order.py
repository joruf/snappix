"""
Regression: the Editor's taskbar icon (blue) stays left of Capture's (red).
"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

import run


class TaskbarOrderTests(unittest.TestCase):
    """
    Checks that an already open Capture panel queues behind a new Editor window.
    """

    def _requeue(self, *, linux: bool, capture_visible: bool) -> list[str]:
        """
        Runs the requeue step on a bare controller and records the calls.
        """

        controller = object.__new__(run.AppController)
        calls = MagicMock()
        controller.capture_panel = calls.capture
        controller.capture_panel.isVisible.return_value = capture_visible
        controller._apply_capture_taskbar_identity = calls.capture_identity
        controller._apply_editor_taskbar_identity = calls.editor_identity
        with patch("src.paths.is_linux", return_value=linux):
            controller._requeue_capture_after_editor()
        return [name for name, _args, _kwargs in calls.mock_calls if name != "capture.isVisible"]

    def test_visible_capture_is_remapped_and_editor_identity_wins(self) -> None:
        self.assertEqual(
            self._requeue(linux=True, capture_visible=True),
            ["capture.hide", "capture.show", "capture_identity", "editor_identity"],
        )

    def test_hidden_capture_stays_hidden(self) -> None:
        self.assertEqual(self._requeue(linux=True, capture_visible=False), [])

    def test_windows_is_left_alone(self) -> None:
        self.assertEqual(self._requeue(linux=False, capture_visible=True), [])


if __name__ == "__main__":
    unittest.main()

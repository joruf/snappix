"""
Unit tests for global hotkey conversion helpers.
"""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from src.config import AppConfig
from src.global_hotkeys import (
    PRINT_KEY_ACTION,
    PRINT_KEY_SPEC,
    PYNPUT_AVAILABLE,
    GlobalHotkeyManager,
    hotkey_spec_to_pynput,
)


class TestGlobalHotkeys(unittest.TestCase):
    """
    Verifies hotkey string conversion for pynput.
    """

    def test_hotkey_spec_to_pynput_converts_modifiers(self) -> None:
        """
        Ensures modifier combinations convert to pynput syntax.
        """

        self.assertEqual(
            hotkey_spec_to_pynput("ctrl+shift+a"),
            "<ctrl>+<shift>+a",
        )

    def test_hotkey_spec_to_pynput_supports_function_keys(self) -> None:
        """
        Ensures function keys convert to pynput syntax.
        """

        self.assertEqual(
            hotkey_spec_to_pynput("ctrl+f1"),
            "<ctrl>+<f1>",
        )

    def test_hotkey_spec_to_pynput_rejects_invalid_values(self) -> None:
        """
        Ensures invalid hotkey strings are rejected.
        """

        self.assertIsNone(hotkey_spec_to_pynput(""))
        self.assertIsNone(hotkey_spec_to_pynput("invalid hotkey"))


class TestPrintKey(unittest.TestCase):
    """
    Verifies the fixed Print key binding.
    """

    def _registered(self, config: AppConfig) -> tuple[dict, MagicMock]:
        """
        Applies a configuration against a fake pynput backend.

        Args:
            config: Application configuration.

        Returns:
            tuple[dict, MagicMock]: Registered mapping and the Qt bridge mock.
        """

        bridge = MagicMock()
        keyboard = MagicMock()
        with patch("src.global_hotkeys.keyboard", keyboard), patch(
            "src.global_hotkeys.PYNPUT_AVAILABLE", True
        ):
            self.assertTrue(GlobalHotkeyManager(bridge).apply_config(config))
        if not keyboard.GlobalHotKeys.called:
            return {}, bridge
        return keyboard.GlobalHotKeys.call_args.args[0], bridge

    def test_print_key_is_registered_for_clipboard_capture(self) -> None:
        """
        Ensures the Print key triggers the area-to-clipboard action.
        """

        mapping, bridge = self._registered(AppConfig())

        mapping[PRINT_KEY_SPEC]()

        bridge.triggered.emit.assert_called_once_with(PRINT_KEY_ACTION)

    def test_disabled_hotkeys_leave_the_print_key_alone(self) -> None:
        """
        Ensures the Print key follows the global hotkey switch.
        """

        mapping, _bridge = self._registered(AppConfig(hotkeys_enabled=False))

        self.assertEqual(mapping, {})

    @unittest.skipUnless(PYNPUT_AVAILABLE, "pynput needs a display")
    def test_pynput_understands_the_print_key(self) -> None:
        """
        Ensures the spec is valid pynput syntax; one bad entry drops all hotkeys.
        """

        from pynput import keyboard

        self.assertEqual(len(keyboard.HotKey.parse(PRINT_KEY_SPEC)), 1)


if __name__ == "__main__":
    unittest.main()

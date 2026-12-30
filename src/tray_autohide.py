"""
Moves unused windows into the system tray after a chosen time.

A window nobody works in, minimized or not, still takes an entry in the
taskbar. Hiding it frees that entry; the tray icon stays and is the way back.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtWidgets import QWidget

_MILLISECONDS_PER_MINUTE = 60_000


class TrayAutoHide(QObject):
    """
    Watches top-level windows and hides each one that stays unused too long.
    """

    def __init__(
        self,
        is_busy: Callable[[], bool],
        parent: QObject | None = None,
    ) -> None:
        """
        Initializes the watcher with the function switched off.

        Args:
            is_busy: Returns True while no window may disappear, for example
                during a capture, a recording or an open dialog.
            parent: Optional Qt parent.
        """

        super().__init__(parent)
        self._is_busy = is_busy
        self._delay_ms = 0
        self._timers: dict[QWidget, QTimer] = {}
        self._on_hidden: dict[QWidget, Callable[[], None]] = {}
        self._hidden_here: set[QWidget] = set()

    def watch(self, window: QWidget, on_hidden: Callable[[], None] | None = None) -> None:
        """
        Starts watching one top-level window.

        Args:
            window: Window to hide once it has been unused long enough.
            on_hidden: Called after the window was hidden.

        Returns:
            None
        """

        timer = QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(lambda: self._hide(window))
        self._timers[window] = timer
        if on_hidden is not None:
            self._on_hidden[window] = on_hidden
        window.installEventFilter(self)
        self._update(window)

    def set_delay_minutes(self, minutes: int) -> None:
        """
        Changes the waiting time; windows already unused start over.

        Args:
            minutes: Minutes a window may stay unused; 0 switches the
                function off.

        Returns:
            None
        """

        self._delay_ms = max(0, int(minutes)) * _MILLISECONDS_PER_MINUTE
        for window, timer in self._timers.items():
            timer.stop()
            self._update(window)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        """
        Follows focus, minimize, restore, show and hide of the watched windows.

        Args:
            watched: Window the event belongs to.
            event: Qt event.

        Returns:
            bool: Always False, the event is never consumed.
        """

        if watched in self._timers and event.type() in (
            QEvent.Type.ActivationChange,
            QEvent.Type.WindowStateChange,
            QEvent.Type.Show,
            QEvent.Type.Hide,
        ):
            if event.type() == QEvent.Type.Show and watched in self._hidden_here:
                self._clear_minimized(watched)
            self._update(watched)
        return False

    @staticmethod
    def _is_unused(window: QWidget) -> bool:
        """
        Tells whether a window is in the taskbar without being worked in.

        Args:
            window: Watched window.

        Returns:
            bool: True when shown, and minimized or without the focus.
        """

        if window.isHidden():
            return False
        return window.isMinimized() or not window.isActiveWindow()

    def _update(self, window: QWidget) -> None:
        """
        Runs the timer exactly while the window is unused.

        Args:
            window: Watched window.

        Returns:
            None
        """

        timer = self._timers[window]
        if not self._delay_ms or not self._is_unused(window):
            timer.stop()
        elif not timer.isActive():
            timer.start(self._delay_ms)

    def _hide(self, window: QWidget) -> None:
        """
        Hides a window whose waiting time is over.

        A minimized state stays until the window is shown again: clearing it
        now would make Qt on X11 map the window, back into the taskbar.

        Args:
            window: Watched window.

        Returns:
            None
        """

        if not self._is_unused(window):
            return
        if self._is_busy():
            self._timers[window].start(self._delay_ms)
            return
        window.hide()
        self._hidden_here.add(window)
        callback = self._on_hidden.get(window)
        if callback is not None:
            callback()

    def _clear_minimized(self, window: QWidget) -> None:
        """
        Makes a window that was hidden here come back normal or maximized.

        Whatever shows it again (tray, panel button, opened file) only calls
        ``show()``, which alone would bring back a minimized entry.

        Args:
            window: Window that is being shown again.

        Returns:
            None
        """

        self._hidden_here.discard(window)
        window.setWindowState(window.windowState() & ~Qt.WindowState.WindowMinimized)

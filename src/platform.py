"""
Platform and session detection helpers.
"""

from __future__ import annotations

import os
import subprocess
from shutil import which


def is_wayland_session() -> bool:
    """
    Detects whether the current desktop session uses Wayland.

    Returns:
        bool: True when running on Wayland.
    """

    session_type = os.environ.get("XDG_SESSION_TYPE", "").strip().lower()
    if session_type == "wayland":
        return True
    return os.environ.get("WAYLAND_DISPLAY", "").strip() != ""


def has_grim() -> bool:
    """
    Checks whether the grim screenshot tool is available.

    Returns:
        bool: True when grim exists.
    """

    return which("grim") is not None


def has_grim_and_slurp() -> bool:
    """
    Checks whether grim and slurp are available for Wayland region capture.

    Returns:
        bool: True when both tools exist.
    """

    return which("grim") is not None and which("slurp") is not None


def has_xdotool() -> bool:
    """
    Checks whether the xdotool X11 automation tool is available.

    Returns:
        bool: True when xdotool exists.
    """

    return which("xdotool") is not None


def has_xdotool_and_xwininfo() -> bool:
    """
    Checks whether xdotool and xwininfo are both available for window capture.

    Returns:
        bool: True when both tools exist.
    """

    return which("xdotool") is not None and which("xwininfo") is not None


def capture_desktop_png_bytes(geometry: str | None = None) -> bytes | None:
    """
    Captures the desktop or one region using grim.

    Args:
        geometry: Optional grim geometry such as ``640x480+10+20``.

    Returns:
        bytes | None: PNG bytes or None when capture fails.
    """

    if not has_grim():
        return None
    command = ["grim", "-"]
    if geometry:
        command = ["grim", "-g", geometry, "-"]
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            check=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if not result.stdout:
        return None
    return bytes(result.stdout)


def capture_region_with_grim_slurp() -> tuple[bytes, int, int] | None:
    """
    Captures one screen region using grim and slurp on Wayland.

    Returns:
        tuple[bytes, int, int] | None: PNG bytes with width and height, or None.
    """

    if not has_grim_and_slurp():
        return None
    try:
        selection = subprocess.run(
            ["slurp"],
            capture_output=True,
            text=True,
            check=True,
            timeout=120,
        ).stdout.strip()
        if not selection:
            return None
        image_bytes = subprocess.run(
            ["grim", "-g", selection, "-"],
            capture_output=True,
            check=True,
            timeout=30,
        ).stdout
        if not image_bytes:
            return None
        width, height = _parse_grim_selection_size(selection)
        return (image_bytes, width, height)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _parse_grim_selection_size(selection: str) -> tuple[int, int]:
    """
    Parses width and height from grim/slurp selection output.

    Args:
        selection: Slurp stdout such as ``640x480+10+20`` or ``0,0 640x480+10+20``.

    Returns:
        tuple[int, int]: Parsed width and height, or ``(0, 0)`` when unknown.
    """

    parts = [part for part in selection.split() if part]
    if not parts:
        return (0, 0)
    geometry = parts[-1] if len(parts) >= 2 else parts[0]
    size_token = geometry.split("+", maxsplit=1)[0]
    if "x" not in size_token:
        return (0, 0)
    width_text, height_text = size_token.split("x", maxsplit=1)
    try:
        return (int(width_text), int(height_text))
    except ValueError:
        return (0, 0)


def resolve_tesseract_path() -> str | None:
    """
    Resolves the tesseract executable for the current machine.

    Prefers ``PATH``, then Snappix's own per-user copy, then the usual Windows
    install locations. The private copy matters on Windows accounts without
    administrator rights: the machine-wide installers cannot run there, so a
    Tesseract inside the project runtime folder is the only one available.

    Returns:
        str | None: Path to tesseract, or None when nothing was found.
    """

    found = which("tesseract")
    if found:
        return found

    from pathlib import Path

    from src.paths import is_windows

    if not is_windows():
        return None

    from src.tesseract_setup import bundled_tesseract_exe

    candidates: list[Path] = [bundled_tesseract_exe(Path(__file__).resolve().parent.parent)]

    local_app = Path(os.environ.get("LOCALAPPDATA", ""))
    program_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
    program_files_x86 = Path(
        os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    )

    candidates.append(local_app / "Microsoft" / "WinGet" / "Links" / "tesseract.exe")
    winget_packages = local_app / "Microsoft" / "WinGet" / "Packages"
    if winget_packages.is_dir():
        for package_dir in winget_packages.glob("UB-Mannheim.TesseractOCR*"):
            candidates.extend(package_dir.glob("**/tesseract.exe"))

    for base in (program_files, program_files_x86, local_app / "Programs"):
        candidates.append(base / "Tesseract-OCR" / "tesseract.exe")

    for candidate in candidates:
        try:
            if candidate.is_file():
                return str(candidate)
        except OSError:
            continue
    return None


def has_tesseract() -> bool:
    """
    Checks whether the tesseract OCR binary is available.

    Returns:
        bool: True when tesseract exists.
    """

    return resolve_tesseract_path() is not None


def _resolve_x11_display_ptr(window_handle) -> tuple[object, bool]:
    """
    Resolves an X11 Display pointer for one native window handle.

    Args:
        window_handle: Qt window handle.

    Returns:
        tuple[object, bool]: Display pointer and whether it must be closed.
    """

    import ctypes
    import ctypes.util

    from PySide6.QtGui import QGuiApplication

    platform_native_getter = getattr(QGuiApplication, "platformNativeInterface", None)
    if callable(platform_native_getter):
        native = platform_native_getter()
        if native is not None:
            display_ptr = native.nativeResourceForWindow("display", window_handle)
            if display_ptr:
                return display_ptr, False

    library_name = ctypes.util.find_library("X11")
    if not library_name:
        return None, False

    x11 = ctypes.CDLL(library_name)
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    display_ptr = x11.XOpenDisplay(None)
    if not display_ptr:
        return None, False
    return display_ptr, True


def restore_x11_window_focus(window_id: str) -> bool:
    """
    Restores keyboard focus to one X11 window.

    Args:
        window_id: Target window id from xdotool.

    Returns:
        bool: True when focus restoration was attempted successfully.
    """

    if not has_xdotool():
        return False
    normalized = window_id.strip()
    if not normalized or normalized == "0":
        return False
    try:
        subprocess.run(
            ["xdotool", "windowactivate", normalized],
            check=True,
            timeout=1.0,
        )
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def raise_x11_window(window_id: str) -> bool:
    """
    Raises one X11 window above overlapping windows for clean capture.

    Args:
        window_id: Target window id from xdotool.

    Returns:
        bool: True when the raise request succeeded.
    """

    if not has_xdotool():
        return False
    normalized = window_id.strip()
    if not normalized or normalized == "0":
        return False
    try:
        subprocess.run(
            ["xdotool", "windowraise", normalized],
            check=True,
            timeout=1.0,
        )
        subprocess.run(
            ["xdotool", "windowactivate", "--sync", normalized],
            check=True,
            timeout=2.0,
        )
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def get_x11_focused_window_id() -> str:
    """
    Returns the currently focused X11 window id.

    Returns:
        str: Focused window id or empty string when unavailable.
    """

    if not has_xdotool():
        return ""
    try:
        result = subprocess.run(
            ["xdotool", "getwindowfocus"],
            capture_output=True,
            text=True,
            check=True,
            timeout=1.0,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def apply_x11_wm_class(widget, instance_name: str, class_name: str) -> bool:
    """
    Sets the X11 WM_CLASS property for one top-level window.

    Args:
        widget: Top-level widget with a native window handle.
        instance_name: WM_CLASS instance/resource name.
        class_name: WM_CLASS class/resource class.

    Returns:
        bool: True when WM_CLASS was applied.
    """

    import ctypes
    import ctypes.util

    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.platformName() not in {"xcb", "x11"}:
        return False

    try:
        window_handle = widget.windowHandle()
        if window_handle is None:
            return False

        win_id = int(window_handle.winId())
        if win_id <= 0:
            return False

        display_ptr, close_display = _resolve_x11_display_ptr(window_handle)
        if not display_ptr:
            return False

        library_name = ctypes.util.find_library("X11")
        if not library_name:
            return False

        class XClassHint(ctypes.Structure):
            _fields_ = [
                ("res_name", ctypes.c_char_p),
                ("res_class", ctypes.c_char_p),
            ]

        x11 = ctypes.CDLL(library_name)
        x11.XSetClassHint.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.POINTER(XClassHint),
        ]
        x11.XSetClassHint.restype = ctypes.c_int
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XFlush.restype = ctypes.c_int
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.restype = ctypes.c_int

        hint = XClassHint(
            instance_name.encode("utf-8"),
            class_name.encode("utf-8"),
        )
        applied = x11.XSetClassHint(display_ptr, win_id, ctypes.byref(hint)) != 0
        x11.XFlush(display_ptr)
        if close_display:
            x11.XCloseDisplay(display_ptr)
        return applied
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def apply_x11_application_id(widget, app_id: str) -> bool:
    """
    Sets ``_GTK_APPLICATION_ID`` on one X11 window.

    Qt writes the process-wide desktop file name into every window it maps, so the
    last name set wins for all windows. Panels (Cinnamon, GNOME) group windows and
    pick the icon by this property, which made the capture panel show the blue
    editor icon. Writing it per window keeps capture red and the editor blue.

    Args:
        widget: Top-level widget with a native window handle.
        app_id: Desktop entry base name without ``.desktop``.

    Returns:
        bool: True when the property was written.
    """

    import ctypes
    import ctypes.util

    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.platformName() not in {"xcb", "x11"}:
        return False

    try:
        window_handle = widget.windowHandle()
        if window_handle is None:
            return False
        win_id = int(window_handle.winId())
        if win_id <= 0:
            return False
        display_ptr, close_display = _resolve_x11_display_ptr(window_handle)
        if not display_ptr:
            return False
        library_name = ctypes.util.find_library("X11")
        if not library_name:
            return False

        x11 = ctypes.CDLL(library_name)
        x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        x11.XInternAtom.restype = ctypes.c_ulong
        x11.XChangeProperty.argtypes = [
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_ulong,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_char_p,
            ctypes.c_int,
        ]
        x11.XChangeProperty.restype = ctypes.c_int
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XFlush.restype = ctypes.c_int
        x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
        x11.XCloseDisplay.restype = ctypes.c_int

        prop = x11.XInternAtom(display_ptr, b"_GTK_APPLICATION_ID", 0)
        utf8 = x11.XInternAtom(display_ptr, b"UTF8_STRING", 0)
        data = app_id.encode("utf-8")
        # Format 8, mode 0 = PropModeReplace.
        x11.XChangeProperty(display_ptr, win_id, prop, utf8, 8, 0, data, len(data))
        x11.XFlush(display_ptr)
        if close_display:
            x11.XCloseDisplay(display_ptr)
        return True
    except (AttributeError, OSError, TypeError, ValueError):
        return False


def raise_qt_window(widget) -> bool:
    """
    Raises one Qt top-level window on X11 when possible.

    Args:
        widget: Top-level widget to raise.

    Returns:
        bool: True when a raise request was attempted successfully.
    """

    from PySide6.QtGui import QGuiApplication

    if QGuiApplication.platformName() not in {"xcb", "x11"}:
        return False

    try:
        window_handle = widget.windowHandle()
        if window_handle is None:
            widget.show()
            window_handle = widget.windowHandle()
        if window_handle is None:
            return False
        win_id = int(window_handle.winId())
        if win_id <= 0:
            return False
        return raise_x11_window(str(win_id))
    except (AttributeError, RuntimeError, TypeError, ValueError):
        return False


def apply_linux_window_identity(
    widget,
    *,
    desktop_file_name: str,
    wm_instance: str,
    wm_class: str,
) -> None:
    """
    Applies Linux taskbar identity hints for one top-level window.

    Args:
        widget: Top-level widget shown in the desktop taskbar.
        desktop_file_name: Desktop entry base name without ``.desktop``.
        wm_instance: X11 WM_CLASS instance/resource name.
        wm_class: X11 WM_CLASS class/resource class.

    Returns:
        None
    """

    from PySide6.QtGui import QGuiApplication

    try:
        QGuiApplication.setDesktopFileName(desktop_file_name)
        apply_x11_wm_class(widget, wm_instance, wm_class)
        apply_x11_application_id(widget, desktop_file_name)
    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
        return


def set_windows_app_user_model_id(app_id: str) -> bool:
    """
    Sets the process AppUserModelID so Windows uses Snappix icons, not python.exe.

    Must be called before the first top-level window is shown.

    Args:
        app_id: Stable application id, e.g. ``Snappix.Capture``.

    Returns:
        bool: True when the AppUserModelID was applied.
    """

    import sys

    if sys.platform != "win32" or not app_id.strip():
        return False
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id.strip())
        return True
    except (AttributeError, OSError):
        return False


def apply_windows_window_icon(widget, icon) -> None:
    """
    Re-applies a window icon after the native HWND exists (needed on Windows).

    Args:
        widget: Top-level widget.
        icon: ``QIcon`` to show in the title bar / taskbar.

    Returns:
        None
    """

    import sys

    if sys.platform != "win32" or icon is None:
        return
    try:
        widget.setWindowIcon(icon)
        # Force native window creation so the shell picks up the icon.
        _ = int(widget.winId())
        widget.setWindowIcon(icon)
    except (RuntimeError, TypeError, ValueError):
        return


def fit_top_level_window_to_available(widget, *, margin: int = 12) -> None:
    """
    Moves and shrinks a top-level window so its native frame stays on-screen.

    On Windows, ``frameGeometry`` is unreliable until after the first show; callers
    should invoke this again via ``QTimer.singleShot(0, ...)`` after ``show()``.
    When the frame is taller/wider than the work area, the position is pinned to
    the top-left of ``availableGeometry`` (never a negative upper bound that
    would push the title-bar buttons off-screen).

    Args:
        widget: Top-level window to fit.
        margin: Extra inset from the work-area edges in pixels.

    Returns:
        None
    """

    from PySide6.QtGui import QGuiApplication

    screen = widget.screen()
    if screen is None:
        screen = QGuiApplication.primaryScreen()
    if screen is None:
        return

    available = screen.availableGeometry()
    frame = widget.frameGeometry()
    client = widget.geometry()
    frame_w = max(frame.width(), client.width())
    frame_h = max(frame.height(), client.height())
    deco_w = max(0, frame_w - client.width())
    deco_h = max(0, frame_h - client.height())

    max_client_w = max(320, available.width() - deco_w - margin * 2)
    max_client_h = max(240, available.height() - deco_h - margin * 2)
    if client.width() > max_client_w or client.height() > max_client_h:
        widget.resize(min(client.width(), max_client_w), min(client.height(), max_client_h))
        frame = widget.frameGeometry()

    max_x = available.x() + max(0, available.width() - frame.width())
    max_y = available.y() + max(0, available.height() - frame.height())
    x = min(max(frame.x(), available.x()), max_x)
    y = min(max(frame.y(), available.y()), max_y)
    if x != frame.x() or y != frame.y() or not widget.isVisible():
        # Prefer centered placement the first time the window is shown.
        if not widget.isVisible():
            x = available.x() + max(0, (available.width() - frame.width()) // 2)
            y = available.y() + max(0, (available.height() - frame.height()) // 2)
            x = min(max(x, available.x()), max_x)
            y = min(max(y, available.y()), max_y)
        widget.move(x, y)


def clamp_window_size_to_available(
    preferred_width: int,
    preferred_height: int,
    available_width: int,
    available_height: int,
    *,
    margin: int = 24,
    min_width: int = 480,
    min_height: int = 360,
    default_width: int = 1240,
    default_height: int = 860,
) -> tuple[int, int]:
    """
    Clamps a preferred window size so it fits inside a monitor work area.

    Args:
        preferred_width: Desired window width in pixels.
        preferred_height: Desired window height in pixels.
        available_width: Monitor work-area width in pixels.
        available_height: Monitor work-area height in pixels.
        margin: Reserved pixels for decorations/taskbars.
        min_width: Lower bound used on tiny displays.
        min_height: Lower bound used on tiny displays.
        default_width: Fallback width when preferred width is unset.
        default_height: Fallback height when preferred height is unset.

    Returns:
        tuple[int, int]: Width and height that fit on the monitor.
    """

    max_width = max(min_width, available_width - margin)
    max_height = max(min_height, available_height - margin)
    width = preferred_width if preferred_width > 0 else default_width
    height = preferred_height if preferred_height > 0 else default_height
    if width < 900 or height < 600:
        width = max(width, min(default_width, int(available_width * 0.72)))
        height = max(height, min(default_height, int(available_height * 0.78)))
    return min(width, max_width), min(height, max_height)

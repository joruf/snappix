#!/usr/bin/env python3
"""
Snappix application entry point.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from collections.abc import Sequence
from typing import TYPE_CHECKING

from src.instance_client import hand_over_files, instance_server_name

# Before the heavy imports: a picture opened from the file manager while Snappix
# is running only has to be passed on.
if __name__ == "__main__" and hand_over_files(sys.argv[1:]):
    raise SystemExit(0)


def _prepare_linux_session_env() -> None:
    """
    Prepares Linux session environment before GUI libraries initialize.

    Returns:
        None
    """

    if sys.platform != "linux":
        return

    runtime_dir = os.environ.get("XDG_RUNTIME_DIR", "").strip()
    if not runtime_dir:
        return

    dconf_user = Path(runtime_dir) / "dconf" / "user"
    if dconf_user.exists() and not os.access(dconf_user, os.W_OK):
        os.environ.setdefault("GSETTINGS_BACKEND", "memory")


_prepare_linux_session_env()

from src.autostart import AutostartManager
from src.config import (
    POST_CAPTURE_CLIPBOARD,
    POST_CAPTURE_SAVE,
    AppConfig,
    ConfigManager,
    default_capture_save_directory,
    normalize_export_preset,
)
from src.constants import ABOUT_GITHUB, APP_FILE_EXTENSION, APP_NAME
from src.paths import user_data_dir
from src.theme import (
    THEME_DARK,
    THEME_LIGHT,
    THEME_SEPIA,
    THEME_SLATE,
    build_application_stylesheet,
    build_capture_accent_stylesheet,
    build_editor_accent_stylesheet,
    normalize_theme_name,
    set_current_theme,
)

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication
    from src.capture import CaptureRequest
    from src.editor_window import EditorWindow


_INSTANCE_LOCK_HANDLE = None
_INITIALIZED_FILE = None


def _project_root() -> Path:
    """
    Returns project root path.

    Under a PyInstaller-frozen build, this is the bundled resource directory
    (``sys._MEIPASS``) rather than the source checkout.

    Returns:
        Path: Project root.
    """

    frozen_root = getattr(sys, "_MEIPASS", None)
    if frozen_root:
        return Path(frozen_root)
    return Path(__file__).resolve().parent


_INITIALIZED_FILE = user_data_dir() / ".initialized"


def _is_frozen() -> bool:
    """
    Returns whether this is the single-file executable built by ``build-exe.py``.

    Read on every call rather than imported once, so tests can pretend.

    Returns:
        bool: True inside the executable.
    """

    from src import paths

    return paths.IS_FROZEN


def _capture_icon_path() -> Path:
    """
    Returns the red capture icon path.

    Returns:
        Path: Capture icon file path.
    """

    return _project_root() / "assets" / "snappix-red.svg"


def _editor_icon_path() -> Path:
    """
    Returns the blue editor icon path.

    Returns:
        Path: Editor icon file path.
    """

    return _project_root() / "assets" / "snappix.svg"


def _icon_path() -> Path:
    """
    Returns the primary application (capture) icon path for launchers.

    The executable unpacks its icon into a temporary directory that is deleted
    on exit, so desktop entries reference a copy in the user data directory.

    Returns:
        Path: Icon file path.
    """

    icon = _capture_icon_path()
    if not _is_frozen():
        return icon
    kept = user_data_dir() / icon.name
    try:
        kept.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(icon, kept)
    except OSError:
        pass
    return kept


def _build_icon_from_svg(path: Path):
    """
    Builds a multi-resolution ``QIcon`` from an SVG so Windows taskbar picks it up.

    Args:
        path: SVG icon file path.

    Returns:
        QIcon: Rasterized icon with common taskbar sizes.
    """

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QIcon, QPainter, QPixmap

    icon = QIcon()
    base = QIcon(str(path))
    sizes = (16, 20, 24, 32, 40, 48, 64, 128, 256)
    for size in sizes:
        pixmap = base.pixmap(size, size)
        if pixmap.isNull() or pixmap.width() < size:
            # Explicit SVG render fallback when theme/plugin sizing is empty.
            try:
                from PySide6.QtSvg import QSvgRenderer

                pixmap = QPixmap(size, size)
                pixmap.fill(Qt.GlobalColor.transparent)
                renderer = QSvgRenderer(str(path))
                painter = QPainter(pixmap)
                renderer.render(painter)
                painter.end()
            except (ImportError, RuntimeError):
                continue
        if not pixmap.isNull():
            icon.addPixmap(pixmap)
    if icon.availableSizes():
        return icon
    return base


def _build_capture_icon():
    """
    Builds the red capture taskbar icon.

    Returns:
        QIcon: Capture icon with theme fallback.
    """

    from PySide6.QtGui import QIcon

    raster = _build_icon_from_svg(_capture_icon_path())
    return QIcon.fromTheme("snappix", raster)


def _build_editor_icon():
    """
    Builds the blue editor taskbar icon.

    Returns:
        QIcon: Editor icon with theme fallback.
    """

    from PySide6.QtGui import QIcon

    raster = _build_icon_from_svg(_editor_icon_path())
    return QIcon.fromTheme("snappix-editor", raster)


def _refresh_icon_theme_cache(hicolor_dir: Path) -> None:
    """
    Refreshes the local hicolor icon cache when possible.

    Args:
        hicolor_dir: Hicolor icon theme directory.

    Returns:
        None
    """

    cache_tool = shutil.which("gtk-update-icon-cache")
    if cache_tool is None:
        return
    try:
        subprocess.run(
            [cache_tool, "-f", "-t", str(hicolor_dir)],
            check=False,
            capture_output=True,
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _install_application_icons() -> None:
    """
    Installs capture and editor icons into the local icon theme.

    Returns:
        None
    """

    icon_root = (
        Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps"
    )
    icon_root.mkdir(parents=True, exist_ok=True)
    shutil.copy2(_capture_icon_path(), icon_root / "snappix.svg")
    shutil.copy2(_editor_icon_path(), icon_root / "snappix-editor.svg")
    _refresh_icon_theme_cache(icon_root.parent.parent)
    from src.install_manifest import record_user_file

    record_user_file(icon_root / "snappix.svg")
    record_user_file(icon_root / "snappix-editor.svg")


def _resolve_venv_python(project_root: Path) -> Path:
    """
    Resolves preferred .venv Python interpreter.

    Args:
        project_root: Project root folder.

    Returns:
        Path: Python executable path.
    """

    from src.paths import venv_python_path

    return venv_python_path(project_root)


def _is_video_editor_widget(editor) -> bool:
    """
    Returns whether ``editor`` is a video editor tab without importing QtMultimedia.

    Importing ``VideoEditorWindow`` pulls ``PySide6.QtMultimedia``. Session save
    for image-only tabs must not depend on that module being present.

    Args:
        editor: Editor tab widget.

    Returns:
        bool: True when the widget is a ``VideoEditorWindow``.
    """

    return type(editor).__name__ == "VideoEditorWindow"


def _reexec_with_python(python_bin: Path, project_root: Path) -> None:
    """
    Replaces this process with ``python_bin`` running ``run.py``.

    On Windows ``os.execve`` is unreliable, so the child is started with
    ``subprocess`` and this process exits with the child's return code.

    Args:
        python_bin: Interpreter to run.
        project_root: Project root containing ``run.py``.

    Returns:
        None
    """

    env = dict(os.environ)
    env["SNAPPIX_REEXECUTED"] = "1"
    argv = [str(python_bin), str(project_root / "run.py"), *sys.argv[1:]]
    if sys.platform == "win32":
        raise SystemExit(subprocess.call(argv, env=env))
    os.execve(str(python_bin), argv, env)


def _reexec_into_venv_if_available(project_root: Path) -> None:
    """
    Re-executes current process with local .venv Python.

    Skips re-exec when the venv interpreter is below the supported Python
    version so bootstrap can recreate it with a newer host interpreter.

    Args:
        project_root: Project root folder.

    Returns:
        None
    """

    if os.environ.get("SNAPPIX_REEXECUTED") == "1" or _is_frozen():
        # The executable is its own interpreter: there is no venv to switch to.
        return

    venv_python = _resolve_venv_python(project_root)
    if not venv_python.exists():
        return
    try:
        if Path(sys.executable).resolve() == venv_python.resolve():
            return
    except OSError:
        pass

    from src.py_compat import is_supported_python

    probe = subprocess.run(
        [
            str(venv_python),
            "-c",
            "import sys; print(f'{sys.version_info[0]} {sys.version_info[1]}')",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    if probe.returncode == 0:
        parts = probe.stdout.strip().split()
        if len(parts) == 2:
            try:
                venv_version = (int(parts[0]), int(parts[1]))
            except ValueError:
                venv_version = None
            else:
                if not is_supported_python(venv_version):
                    return

    _reexec_with_python(venv_python, project_root)


def _ensure_qt_runtime() -> int:
    """
    Ensures PySide6 is installed, using GUI installer if needed.

    Returns:
        int: 0 when runtime exists, else non-zero.
    """

    try:
        import PySide6  # noqa: F401
    except ModuleNotFoundError:
        if _is_frozen():
            # Built in, so this is a broken build; the installer would start the
            # executable itself instead of a Python interpreter.
            print("Snappix: this executable is missing PySide6.", file=sys.stderr)
            return 1
        from src.install_progress_gui import run_installer_with_progress_gui

        install_code = run_installer_with_progress_gui()
        if install_code != 0:
            return install_code

        venv_python = _resolve_venv_python(_project_root())
        if not venv_python.exists():
            print("Snappix setup failed: .venv interpreter missing after installation.")
            return 1

        _reexec_with_python(venv_python, _project_root())

    return 0


def _autostart_exec_command() -> str:
    """
    Builds shell-safe autostart launch command.

    Returns:
        str: Command string for desktop entry or Startup batch file.
    """

    from src.paths import executable, is_windows, venv_python_path

    if _is_frozen():
        # The single-file executable starts itself; its unpacked files are gone
        # once it ends, so no script path and no working directory into them.
        return f'"{executable()}"'
    script_path = _project_root() / "run.py"
    if is_windows():
        python_exe = venv_python_path(_project_root())
        if not python_exe.exists():
            python_exe = Path(sys.executable)
        return f'"{python_exe}" "{script_path}"'
    return f'python3 "{script_path}"'


def _autostart_login_exec_command() -> str:
    """
    Builds the launch command used specifically by the boot/login autostart
    entry, so Snappix knows to stay tray-only on that particular launch.

    Returns:
        str: Command string for the OS autostart entry (desktop file or
            Startup batch file), including the ``--autostart`` flag.
    """

    return f"{_autostart_exec_command()} --autostart"


def _user_desktop_dir() -> Path:
    """
    Resolves the user's desktop folder with XDG and localization fallback.

    Returns:
        Path: Preferred desktop folder path.
    """

    user_dirs_file = Path.home() / ".config" / "user-dirs.dirs"
    if user_dirs_file.is_file():
        try:
            for raw_line in user_dirs_file.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#"):
                    continue
                if not line.startswith("XDG_DESKTOP_DIR="):
                    continue
                value = line.split("=", 1)[1].strip().strip('"')
                if value.startswith("$HOME/"):
                    return Path.home() / value[len("$HOME/"):]
                if value == "$HOME":
                    return Path.home()
                return Path(value).expanduser()
        except OSError:
            pass

    for folder_name in ("Desktop", "Schreibtisch"):
        candidate = Path.home() / folder_name
        if candidate.is_dir():
            return candidate
    return Path.home() / "Desktop"


def _desktop_shortcut_content() -> str:
    """
    Builds desktop shortcut content for direct app start.

    Returns:
        str: Desktop entry file content.
    """

    return (
        "[Desktop Entry]\n"
        "Version=1.0\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        "Comment=Screenshot and annotation tool\n"
        f"Exec={_autostart_exec_command()}\n"
        f"Icon={_icon_path()}\n"
        "Terminal=false\n"
        "Categories=Graphics;Utility;\n"
        "StartupWMClass=snappix\n"
        "StartupNotify=true\n"
    )


def _install_desktop_shortcut() -> bool:
    """
    Creates a launch shortcut on the user's desktop folder.

    Returns:
        bool: True on success, otherwise False.
    """

    try:
        desktop_dir = _user_desktop_dir()
        desktop_dir.mkdir(parents=True, exist_ok=True)
        shortcut_path = desktop_dir / "Snappix.desktop"
        shortcut_path.write_text(_desktop_shortcut_content(), encoding="utf-8")
        mode = shortcut_path.stat().st_mode
        shortcut_path.chmod(mode | 0o111)
        from src.install_manifest import record_user_file

        record_user_file(shortcut_path)
        return True
    except OSError:
        return False


def _mark_initialized() -> None:
    """
    Creates first-run marker file in the user data directory.

    Returns:
        None
    """

    try:
        _INITIALIZED_FILE.parent.mkdir(parents=True, exist_ok=True)
        _INITIALIZED_FILE.touch(exist_ok=True)
    except OSError:
        pass


def _maybe_prompt_desktop_shortcut() -> None:
    """
    Asks once on first start whether a desktop shortcut should be created.

    Returns:
        None
    """

    if _INITIALIZED_FILE.exists():
        return

    from PySide6.QtWidgets import QMessageBox

    answer = QMessageBox.question(
        None,
        "Desktop Shortcut",
        "Would you like to create a desktop shortcut for Snappix?",
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.Yes,
    )
    if answer == QMessageBox.StandardButton.Yes:
        if not _install_desktop_shortcut():
            QMessageBox.warning(
                None,
                "Desktop Shortcut",
                "Could not create the desktop shortcut.",
            )
    _mark_initialized()


def _ensure_desktop_launcher() -> None:
    """
    Ensures a user-local desktop launcher exists for taskbar integration.

    Returns:
        None
    """

    _install_application_icons()
    launcher_dir = Path.home() / ".local" / "share" / "applications"
    launcher_path = launcher_dir / "snappix.desktop"
    editor_launcher_path = launcher_dir / "snappix-editor.desktop"
    launcher_dir.mkdir(parents=True, exist_ok=True)
    from src.file_association import mime_type_entry

    # %F hands over the files a file manager opens it with, and MimeType makes
    # Snappix show up under "Open with" for images.
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME}\n"
        "Comment=Screenshot and annotation tool\n"
        f"Exec={_autostart_exec_command()} %F\n"
        "Icon=snappix\n"
        "Terminal=false\n"
        "Categories=Graphics;Utility;\n"
        f"MimeType={mime_type_entry()}\n"
        "StartupWMClass=snappix\n"
    )
    previous = launcher_path.read_text(encoding="utf-8") if launcher_path.is_file() else ""
    launcher_path.write_text(content, encoding="utf-8")
    if previous != content:
        _refresh_desktop_database(launcher_dir)
    editor_content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        f"Name={APP_NAME} Editor\n"
        "Comment=Screenshot editor window identity\n"
        f"Exec={_autostart_exec_command()}\n"
        "Icon=snappix-editor\n"
        "Terminal=false\n"
        "Categories=Graphics;Utility;\n"
        "StartupWMClass=snappix-editor\n"
        "NoDisplay=true\n"
    )
    editor_launcher_path.write_text(editor_content, encoding="utf-8")
    from src.install_manifest import record_user_file

    record_user_file(launcher_path)
    record_user_file(editor_launcher_path)


def _refresh_desktop_database(directory: Path) -> None:
    """
    Lets the desktop notice a changed launcher, so "Open with" lists it.

    Best effort: a desktop without the tool simply picks the launcher up later.

    Args:
        directory: Folder holding the launchers.

    Returns:
        None
    """

    try:
        subprocess.run(
            ["update-desktop-database", str(directory)],
            capture_output=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def _parse_instance_message(data: bytes) -> list[str]:
    """
    Reads what another launch sent to the running instance.

    Args:
        data: Message bytes: ``show``, or ``open`` followed by one path per line.

    Returns:
        list[str]: Files to open; empty for a plain request to show the window.
    """

    lines = data.decode("utf-8", errors="replace").splitlines()
    if not lines or lines[0].strip() != "open":
        return []
    return [line for line in lines[1:] if line.strip()]


def _signal_running_instance(files: Sequence[str] = ()) -> bool:
    """
    Asks an already running Snappix to show its window, or to open files.

    Args:
        files: Image files the second launch was asked to open.

    Returns:
        bool: True when the request was delivered.
    """

    try:
        from PySide6.QtCore import QCoreApplication
        from PySide6.QtNetwork import QLocalSocket
    except ModuleNotFoundError:
        return False

    # A socket needs an application object; the running instance has one, this
    # short-lived process has to make its own.
    temporary_app = None
    if QCoreApplication.instance() is None:
        temporary_app = QCoreApplication(sys.argv)
    try:
        socket = QLocalSocket()
        socket.connectToServer(instance_server_name())
        if not socket.waitForConnected(1500):
            return False
        message = "\n".join(["open", *files]) if files else "show"
        socket.write(message.encode("utf-8"))
        socket.flush()
        socket.waitForBytesWritten(1500)
        socket.disconnectFromServer()
        return True
    except Exception:
        return False
    finally:
        del temporary_app


def _start_instance_server(controller) -> object | None:
    """
    Listens for later launches so they can raise this window.

    Args:
        controller: Application controller to bring forward.

    Returns:
        object | None: The server, kept alive by the caller, or None.
    """

    try:
        from PySide6.QtNetwork import QLocalServer
    except ModuleNotFoundError:
        return None

    name = instance_server_name()
    # A crash leaves the socket file behind; without this the listen fails and
    # every later launch falls back to doing nothing visible.
    QLocalServer.removeServer(name)
    server = QLocalServer()
    if not server.listen(name):
        return None

    def _on_connection() -> None:
        """Brings the window forward, or opens files, when another launch asks."""
        connection = server.nextPendingConnection()
        if connection is None:
            controller._show_from_tray()
            return

        def _handle() -> None:
            files = _parse_instance_message(bytes(connection.readAll().data()))
            connection.disconnectFromServer()
            if files:
                controller.open_files(files)
            else:
                controller._show_from_tray()

        # The bytes may still be on their way when the connection is announced.
        if connection.bytesAvailable() > 0:
            _handle()
        else:
            connection.readyRead.connect(_handle)

    server.newConnection.connect(_on_connection)
    return server


def _acquire_single_instance_lock() -> bool:
    """
    Acquires a non-blocking process lock to enforce single instance.

    Returns:
        bool: True when lock was acquired, otherwise False.
    """

    global _INSTANCE_LOCK_HANDLE
    from src.paths import user_cache_dir

    lock_dir = user_cache_dir()
    lock_dir.mkdir(parents=True, exist_ok=True)
    lock_path = lock_dir / "snappix.lock"
    handle = lock_path.open("a+", encoding="utf-8")
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                handle.close()
                return False
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return False
    handle.seek(0)
    handle.truncate()
    handle.write(str(os.getpid()))
    handle.flush()
    _INSTANCE_LOCK_HANDLE = handle
    return True


class AppController:
    """
    Coordinates capture panel, editor windows, and app settings.
    """

    def __init__(
        self,
        app: QApplication,
        startup_project_path: str = "",
        autostart_launch: bool = False,
        startup_files: Sequence[str] = (),
    ) -> None:
        """
        Initializes controller state.

        Args:
            app: Qt application instance.
            startup_project_path: Optional project path to open at startup.
            autostart_launch: True when launched from the OS boot/login
                autostart entry -- the Capture panel and Editor stay closed
                and only the system tray icon is shown.
            startup_files: Image files to open, when Snappix was started as
                the program an image opens with.
        """

        from PySide6.QtCore import Qt, Signal
        from PySide6.QtGui import QAction, QActionGroup, QKeySequence, QShortcut
        from PySide6.QtWidgets import (
            QFileDialog,
            QHBoxLayout,
            QLabel,
            QMainWindow,
            QMenu,
            QMessageBox,
            QPushButton,
            QStackedWidget,
            QSystemTrayIcon,
            QTabBar,
            QTabWidget,
            QToolButton,
            QVBoxLayout,
            QWidget,
        )
        from src.capture import CapturePanel

        class EditorHostWindow(QMainWindow):
            close_requested = Signal()

            def __init__(self) -> None:
                super().__init__()
                self.setObjectName("editorHost")
                self._minimize_to_tray_on_close = True
                # Explicit chrome so minimize/maximize/close stay available on Linux WMs.
                self.setWindowFlags(
                    Qt.WindowType.Window
                    | Qt.WindowType.WindowTitleHint
                    | Qt.WindowType.WindowSystemMenuHint
                    | Qt.WindowType.WindowMinimizeButtonHint
                    | Qt.WindowType.WindowMaximizeButtonHint
                    | Qt.WindowType.WindowCloseButtonHint
                )

            def set_minimize_to_tray_on_close(self, enabled: bool) -> None:
                self._minimize_to_tray_on_close = enabled

            def showEvent(self, event) -> None:
                from src.platform import apply_linux_window_identity

                apply_linux_window_identity(
                    self,
                    desktop_file_name="snappix-editor",
                    wm_instance="snappix-editor",
                    wm_class="snappix-editor",
                )
                super().showEvent(event)

            def closeEvent(self, event) -> None:
                if self._minimize_to_tray_on_close:
                    self.close_requested.emit()
                    event.ignore()
                    return
                super().closeEvent(event)

        class TabBarWithTrailingButton(QTabBar):
            """Notifies an external callback whenever the tab layout changes."""

            def __init__(self, on_layout_changed) -> None:
                super().__init__()
                self._on_layout_changed = on_layout_changed

            def tabLayoutChange(self) -> None:
                super().tabLayoutChange()
                self._on_layout_changed()

            def resizeEvent(self, event) -> None:
                super().resizeEvent(event)
                self._on_layout_changed()

        from src.video_recorder import has_ffmpeg
        from src.platform import has_tesseract

        self._QMessageBox = QMessageBox
        self.app = app
        self._startup_project_path = startup_project_path.strip()
        self._startup_files = list(startup_files)
        self._autostart_launch = autostart_launch
        self._is_quitting = False
        self._tray_available = QSystemTrayIcon.isSystemTrayAvailable()
        self._capture_icon = _build_capture_icon()
        self._editor_icon = _build_editor_icon()
        self.capture_panel = CapturePanel()
        self.capture_panel.setWindowIcon(self._capture_icon)
        self.capture_panel.capture_requested.connect(self.start_capture)
        self.capture_panel.color_pick_requested.connect(self.start_color_pick)
        self.capture_panel.measure_box_requested.connect(self.start_measure_box)
        self.capture_panel.measure_box_settings_requested.connect(self.show_measure_box_settings)
        self.capture_panel.text_recognition_requested.connect(self.start_text_recognition)
        self.capture_panel.autostart_toggled.connect(self.toggle_autostart)
        self.capture_panel.close_requested.connect(self._on_capture_panel_close)
        self.capture_panel.editor_requested.connect(self.open_editor_from_capture)
        self.capture_panel.video_capture_requested.connect(self.start_video_capture)
        self.capture_panel.set_video_capture_available(has_ffmpeg())
        self.capture_panel.set_text_recognition_available(has_tesseract())
        self.editors: list[EditorWindow] = []
        self.video_editors: list = []

        from src.paths import default_autostart_path, user_config_dir
        from src.measurebox import MeasureBoxSession

        config_dir = user_config_dir()
        self.config_manager = ConfigManager(config_dir / "config.json")
        self.autostart_manager = AutostartManager(default_autostart_path())
        self.config: AppConfig = self.config_manager.load()
        self._measure_box_session = MeasureBoxSession(
            settings_path=config_dir / "measurebox.json",
            on_finished=self._on_measure_box_finished,
        )
        self.capture_panel.set_measure_box_hotkey(self.config.hotkey_measure_box)
        self._apply_capture_backend()
        self._apply_language()
        self._apply_workspace_directory()
        if self.autostart_manager.is_enabled():
            self.config.autostart_enabled = True
            try:
                # Refresh legacy/broken autostart entries to current Exec command.
                self.autostart_manager.enable(
                    _autostart_login_exec_command(),
                    APP_NAME,
                    str(_icon_path()),
                )
            except OSError:
                pass
        self.capture_panel.set_autostart_checked(self.config.autostart_enabled)

        from src.global_hotkeys import GlobalHotkeyManager, HotkeyBridge

        self._hotkey_bridge = HotkeyBridge()
        self._hotkey_bridge.triggered.connect(self._on_global_hotkey)
        self._hotkey_manager = GlobalHotkeyManager(self._hotkey_bridge)
        self._capture_in_progress = False

        from src.video_recorder import VideoRecorder

        self._video_recorder = VideoRecorder()
        self._video_recorder.state_changed.connect(self._on_recording_state_changed)
        self._video_recorder.failed.connect(self._on_recording_failed)
        self._video_recorder.finished.connect(self._on_recording_finished)
        self._recording_in_progress = False
        self._recording_rect = None
        self._recording_border_overlay = None
        self.editor_host = EditorHostWindow()
        self.editor_host.setWindowIcon(self._editor_icon)
        self.editor_host.setWindowTitle(f"{APP_NAME} Editor")
        self.editor_host.resize(1240, 860)
        self.editor_stack = QStackedWidget(self.editor_host)
        self.editor_tabs = QTabWidget(self.editor_stack)
        new_tab_corner_button = QToolButton(self.editor_tabs)
        new_tab_corner_button.setText("+")
        new_tab_corner_button.setToolTip("New empty tab (Ctrl+T).")
        new_tab_corner_button.setAutoRaise(True)
        new_tab_corner_button.setCursor(Qt.CursorShape.PointingHandCursor)
        new_tab_corner_button.clicked.connect(self.create_empty_editor_tab)
        new_tab_corner_button.show()

        def reposition_new_tab_corner_button() -> None:
            tab_bar = self.editor_tabs.tabBar()
            if tab_bar.count() > 0:
                last_rect = tab_bar.tabRect(tab_bar.count() - 1)
                anchor = tab_bar.mapTo(self.editor_tabs, last_rect.topRight())
                x = anchor.x() + 4
                y = anchor.y() + (last_rect.height() - new_tab_corner_button.height()) // 2
            else:
                anchor = tab_bar.mapTo(self.editor_tabs, tab_bar.rect().topLeft())
                x, y = anchor.x() + 4, anchor.y() + 4
            new_tab_corner_button.move(x, y)
            new_tab_corner_button.raise_()

        self.editor_tabs.setTabBar(TabBarWithTrailingButton(reposition_new_tab_corner_button))
        reposition_new_tab_corner_button()
        self.editor_tabs.setTabsClosable(True)
        self.editor_tabs.tabCloseRequested.connect(self._close_editor_tab_by_index)
        self.editor_empty_state = QWidget(self.editor_stack)
        empty_layout = QVBoxLayout(self.editor_empty_state)
        empty_layout.setContentsMargins(40, 40, 40, 40)
        empty_layout.setSpacing(14)
        empty_layout.addStretch(1)
        empty_title = QLabel("No open tabs")
        empty_title.setObjectName("editorEmptyTitle")
        empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_title)
        empty_text = QLabel(
            "Create a new canvas or open an existing Snappix project."
        )
        empty_text.setObjectName("editorEmptyText")
        empty_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(empty_text)
        empty_actions = QHBoxLayout()
        empty_actions.setSpacing(10)
        empty_actions.setAlignment(Qt.AlignmentFlag.AlignCenter)
        new_canvas_button = QPushButton("New Canvas")
        new_canvas_button.setToolTip("Create a blank canvas (Ctrl+N).")
        new_canvas_button.clicked.connect(
            lambda: self.create_new_canvas_tab(self.editor_host),
        )
        empty_actions.addWidget(new_canvas_button)
        new_tab_button = QPushButton("New Tab")
        new_tab_button.setToolTip("Open a new empty editor tab (Ctrl+T).")
        new_tab_button.clicked.connect(self.create_empty_editor_tab)
        empty_actions.addWidget(new_tab_button)
        open_project_button = QPushButton("Open Project")
        open_project_button.setToolTip("Open an existing project file (Ctrl+O).")
        open_project_button.clicked.connect(self._open_project_from_editor_host)
        empty_actions.addWidget(open_project_button)
        import_image_button = QPushButton("Import Image")
        import_image_button.setToolTip("Open an external image in a new editor tab.")
        import_image_button.clicked.connect(
            lambda: self.import_image_as_new_tab(self.editor_host),
        )
        empty_actions.addWidget(import_image_button)
        import_video_button = QPushButton("Import Video")
        import_video_button.setToolTip("Open an external video file in a new video editor tab.")
        import_video_button.clicked.connect(
            lambda: self.import_video_as_new_tab(self.editor_host),
        )
        empty_actions.addWidget(import_video_button)
        empty_layout.addLayout(empty_actions)
        empty_layout.addStretch(1)
        self.editor_stack.addWidget(self.editor_empty_state)
        self.editor_stack.addWidget(self.editor_tabs)
        self.editor_host.setCentralWidget(self.editor_stack)
        self._build_editor_host_menu()
        self._sync_editor_host_view()
        self._host_shortcuts: dict[str, object] = {}
        self._install_host_editor_shortcuts()
        self.editor_host.close_requested.connect(self._on_editor_host_close)
        self._QFileDialog = QFileDialog

        self.tray_icon = QSystemTrayIcon(self._capture_icon, self.capture_panel)
        if self._tray_available:
            self.tray_icon.setToolTip(APP_NAME)
            tray_menu = QMenu()
            show_action = QAction("Show Snappix", tray_menu)
            show_action.triggered.connect(self._show_from_tray)
            tray_menu.addAction(show_action)
            tray_menu.addSeparator()
            capture_region_action = QAction("Capture Area", tray_menu)
            capture_region_action.triggered.connect(self.capture_region_from_tray)
            tray_menu.addAction(capture_region_action)
            from src.paths import supports_window_capture

            if supports_window_capture():
                capture_window_action = QAction("Capture Window Under Cursor", tray_menu)
                capture_window_action.triggered.connect(self.capture_window_from_tray)
                tray_menu.addAction(capture_window_action)
            if has_ffmpeg():
                capture_video_action = QAction("Capture Video", tray_menu)
                capture_video_action.triggered.connect(self.start_video_capture)
                tray_menu.addAction(capture_video_action)
            self.recording_pause_action = QAction("Pause Recording", tray_menu)
            self.recording_pause_action.triggered.connect(self._toggle_recording_pause)
            self.recording_pause_action.setVisible(False)
            tray_menu.addAction(self.recording_pause_action)
            self.recording_stop_action = QAction("Stop Recording", tray_menu)
            self.recording_stop_action.triggered.connect(self.stop_video_recording)
            self.recording_stop_action.setVisible(False)
            tray_menu.addAction(self.recording_stop_action)
            tray_menu.addSeparator()
            self.autostart_tray_action = QAction("Start at boot", tray_menu)
            self.autostart_tray_action.setCheckable(True)
            self.autostart_tray_action.setChecked(self.config.autostart_enabled)
            self.autostart_tray_action.toggled.connect(self.toggle_autostart)
            tray_menu.addAction(self.autostart_tray_action)
            theme_menu = tray_menu.addMenu("Theme")
            self._theme_action_group = QActionGroup(tray_menu)
            self._theme_action_group.setExclusive(True)
            self.theme_dark_action = QAction("Dark", theme_menu)
            self.theme_dark_action.setCheckable(True)
            self.theme_dark_action.triggered.connect(
                lambda: self.set_theme(THEME_DARK)
            )
            self._theme_action_group.addAction(self.theme_dark_action)
            theme_menu.addAction(self.theme_dark_action)
            self.theme_light_action = QAction("Light", theme_menu)
            self.theme_light_action.setCheckable(True)
            self.theme_light_action.triggered.connect(
                lambda: self.set_theme(THEME_LIGHT)
            )
            self._theme_action_group.addAction(self.theme_light_action)
            theme_menu.addAction(self.theme_light_action)
            self.theme_slate_action = QAction("Slate", theme_menu)
            self.theme_slate_action.setCheckable(True)
            self.theme_slate_action.triggered.connect(
                lambda: self.set_theme(THEME_SLATE)
            )
            self._theme_action_group.addAction(self.theme_slate_action)
            theme_menu.addAction(self.theme_slate_action)
            self.theme_sepia_action = QAction("Sepia", theme_menu)
            self.theme_sepia_action.setCheckable(True)
            self.theme_sepia_action.triggered.connect(
                lambda: self.set_theme(THEME_SEPIA)
            )
            self._theme_action_group.addAction(self.theme_sepia_action)
            theme_menu.addAction(self.theme_sepia_action)
            tray_menu.addSeparator()
            settings_action = QAction("Settings...", tray_menu)
            settings_action.triggered.connect(self.show_settings_dialog)
            tray_menu.addAction(settings_action)
            tray_menu.addSeparator()
            update_action = QAction("Check for Updates...", tray_menu)
            update_action.triggered.connect(self.check_for_updates)
            tray_menu.addAction(update_action)
            about_action = QAction("About", tray_menu)
            about_action.triggered.connect(self.show_about_dialog)
            tray_menu.addAction(about_action)
            quit_action = QAction("Quit Snappix", tray_menu)
            quit_action.triggered.connect(self.quit_application)
            tray_menu.addAction(quit_action)
            self.tray_icon.setContextMenu(tray_menu)
            self.tray_icon.activated.connect(self._on_tray_activated)
            self.tray_icon.show()
        else:
            self._theme_action_group = None
            self.theme_dark_action = None
            self.theme_light_action = None
            self.theme_slate_action = None
            self.theme_sepia_action = None

        self.capture_panel.set_minimize_to_tray_on_close(True)
        self.editor_host.set_minimize_to_tray_on_close(True)
        self._setup_tray_autohide()

        self._apply_theme(self.config.theme, persist=False)
        self._apply_hotkeys()

    def _setup_tray_autohide(self) -> None:
        """
        Lets minimized windows move into the tray after the configured time.

        Returns:
            None
        """

        from src.tray_autohide import TrayAutoHide

        self._tray_autohide = TrayAutoHide(self._is_busy_for_autohide, self.app)
        self._tray_autohide.watch(self.capture_panel)
        self._tray_autohide.watch(self.editor_host, self._save_editor_session)
        self._apply_tray_autohide()

    def _apply_tray_autohide(self) -> None:
        """
        Applies the configured tray delay; without a tray nothing is hidden.

        Returns:
            None
        """

        self._tray_autohide.set_delay_minutes(
            self.config.hide_to_tray_minutes if self._tray_available else 0
        )

    def _is_busy_for_autohide(self) -> bool:
        """
        Tells whether windows have to stay where they are for now.

        Returns:
            bool: True during a capture, a recording or an open modal dialog.
        """

        from PySide6.QtWidgets import QApplication

        return bool(
            self._capture_in_progress
            or self._recording_in_progress
            or QApplication.activeModalWidget() is not None
        )

    def _apply_hotkeys(self) -> None:
        """
        Registers global hotkeys from the current configuration.

        Returns:
            None
        """

        if not self._hotkey_manager.apply_config(self.config):
            if self.config.hotkeys_enabled and self._hotkey_manager.last_error:
                self._QMessageBox.warning(
                    self.capture_panel,
                    "Global Hotkeys",
                    self._hotkey_manager.last_error,
                )

    def _on_global_hotkey(self, action: str) -> None:
        """
        Handles one global hotkey action.

        Args:
            action: Hotkey action identifier.

        Returns:
            None
        """

        from src.capture import CaptureMode, CaptureRequest

        if action == "capture_video":
            if not self._capture_in_progress and not self._recording_in_progress:
                self.start_video_capture()
            return
        if action == "recording_pause_resume":
            if self._recording_in_progress:
                self._toggle_recording_pause()
            return
        if action == "recording_stop":
            if self._recording_in_progress:
                self.stop_video_recording()
            return

        if self._capture_in_progress:
            return

        if action == "capture_region_clipboard":
            self._start_print_key_capture()
            return

        if action == "measure_box":
            self.start_measure_box()
            return

        mode_by_action = {
            "capture_region": CaptureMode.REGION,
            "capture_window": CaptureMode.WINDOW,
            "capture_fullscreen": CaptureMode.FULL_SCREEN,
            "capture_screen": CaptureMode.CURRENT_SCREEN,
            "capture_last_region": CaptureMode.LAST_REGION,
        }
        mode = mode_by_action.get(action)
        if mode is None:
            return

        request = CaptureRequest(
            mode=mode,
            delay_seconds=int(self.capture_panel.delay_slider.value()),
        )
        self.start_capture(request)

    def _start_print_key_capture(self) -> None:
        """
        Selects an area at once and copies it to the clipboard (Print key).

        The listener also reports Print while a modifier is held. Those
        combinations belong to the desktop, so they are ignored here.

        Returns:
            None
        """

        from PySide6.QtCore import Qt
        from PySide6.QtGui import QGuiApplication

        from src.capture import CaptureMode, CaptureRequest

        if self._recording_in_progress:
            return
        held = QGuiApplication.queryKeyboardModifiers()
        if held & (
            Qt.KeyboardModifier.ControlModifier
            | Qt.KeyboardModifier.ShiftModifier
            | Qt.KeyboardModifier.AltModifier
            | Qt.KeyboardModifier.MetaModifier
        ):
            return

        self.start_capture(
            CaptureRequest(mode=CaptureMode.REGION, delay_seconds=0),
            to_clipboard=True,
        )

    def start_video_capture(self) -> None:
        """
        Starts the video capture flow: region selection followed by recording.

        Returns:
            None
        """

        from src.capture import select_video_region

        if self._capture_in_progress or self._recording_in_progress:
            return

        self._hide_windows_for_capture()
        select_video_region(
            on_selected=self._begin_video_recording,
            on_cancel=self.capture_panel.show,
        )

    def _begin_video_recording(self, rect) -> None:
        """
        Starts ffmpeg recording for one selected screen region.

        Args:
            rect: Selected region in absolute virtual-desktop coordinates.

        Returns:
            None
        """

        recordings_dir = self._capture_save_directory() / "tmp"
        recordings_dir.mkdir(parents=True, exist_ok=True)
        output_path = recordings_dir / datetime.now().strftime("snappix-recording_%Y-%m-%d_%H-%M-%S.mp4")

        started = self._video_recorder.start(rect, output_path, record_microphone=True)
        if not started:
            self.capture_panel.show()
            return

        from src.capture import RecordingBorderOverlay

        self._recording_rect = self._video_recorder.clamped_rect
        self._recording_in_progress = True
        self._recording_border_overlay = RecordingBorderOverlay(self._recording_rect)
        self._recording_border_overlay.region_moved.connect(self._on_recording_region_moved)
        self._recording_border_overlay.show()
        if self._tray_available and self.tray_icon.isVisible():
            self.tray_icon.showMessage(
                APP_NAME,
                "Recording started",
                self.tray_icon.MessageIcon.Information,
                2200,
            )

    def _toggle_recording_pause(self) -> None:
        """
        Pauses or resumes the active recording.

        Returns:
            None
        """

        from src.video_recorder import RecordingState

        if self._video_recorder.state == RecordingState.PAUSED:
            self._video_recorder.resume()
        else:
            self._video_recorder.pause()

    def _on_recording_region_moved(self, rect) -> None:
        """
        Repositions the active ffmpeg capture region after a border drag.

        Args:
            rect: Requested capture rectangle in absolute screen coordinates.

        Returns:
            None
        """

        previous_rect = self._recording_rect
        if not self._video_recorder.relocate(rect):
            if self._recording_border_overlay is not None and previous_rect is not None:
                self._recording_border_overlay.set_capture_rect(previous_rect)
            return

        self._recording_rect = self._video_recorder.clamped_rect
        if self._recording_border_overlay is not None and self._recording_rect is not None:
            self._recording_border_overlay.set_capture_rect(self._recording_rect)

    def stop_video_recording(self) -> None:
        """
        Stops the active recording, finalizing the output video file.

        Returns:
            None
        """

        self._video_recorder.stop()

    def _on_recording_state_changed(self, state: str) -> None:
        """
        Updates tray recording controls when the recorder's state changes.

        Args:
            state: New recorder state (RecordingState constant).

        Returns:
            None
        """

        from src.video_recorder import RecordingState

        if self._recording_border_overlay is not None:
            self._recording_border_overlay.set_paused(state == RecordingState.PAUSED)

        if not self._tray_available:
            return

        is_active = state in (RecordingState.RECORDING, RecordingState.PAUSED)
        self.recording_pause_action.setVisible(is_active)
        self.recording_stop_action.setVisible(is_active)
        self.recording_pause_action.setText(
            "Resume Recording" if state == RecordingState.PAUSED else "Pause Recording"
        )

    def _close_recording_border_overlay(self) -> None:
        """
        Closes and clears the blinking recording-border overlay, if shown.

        Returns:
            None
        """

        if self._recording_border_overlay is None:
            return
        self._recording_border_overlay.close()
        self._recording_border_overlay = None

    def _on_recording_failed(self, message: str) -> None:
        """
        Shows an error dialog when the recorder could not start or run.

        Args:
            message: Human-readable failure description.

        Returns:
            None
        """

        self._recording_in_progress = False
        self._close_recording_border_overlay()
        self.capture_panel.show()
        self._QMessageBox.warning(self.capture_panel, "Video Recording", message)

    def _on_recording_finished(self, output_path: str) -> None:
        """
        Opens the video editor for one finished recording.

        Args:
            output_path: Path to the finalized MP4 recording.

        Returns:
            None
        """

        self._recording_in_progress = False
        self._close_recording_border_overlay()
        rect = self._recording_rect
        self._recording_rect = None

        if not self._recording_fits_editor_limit(output_path):
            return

        if self._tray_available and self.tray_icon.isVisible():
            self.tray_icon.showMessage(
                APP_NAME,
                "Recording saved, opening editor",
                self.tray_icon.MessageIcon.Information,
                2800,
            )

        width = rect.width() if rect is not None else 0
        height = rect.height() if rect is not None else 0
        capture_file = self._move_recording_to_capture_folder(output_path)
        self._create_video_editor_tab(
            capture_file or output_path,
            width,
            height,
            "Recording",
            capture_file=capture_file,
        )

    def _move_recording_to_capture_folder(self, output_path: str) -> str:
        """
        Moves a finished recording out of the scratch folder into the capture folder.

        Args:
            output_path: Path of the finalized recording.

        Returns:
            str: New path, or empty when the file could not be moved; the tab
            then plays it where it is, without a backing file.
        """

        try:
            source = Path(output_path)
            target = self._capture_save_directory() / source.name
            counter = 1
            while target.exists():
                target = target.with_name(f"{source.stem}-{counter}{source.suffix}")
                counter += 1
            shutil.move(str(source), str(target))
        except OSError as exc:
            print(f"Snappix: could not store the recording: {exc}", file=sys.stderr)
            return ""
        return str(target)

    def _recording_fits_editor_limit(self, output_path: str) -> bool:
        """
        Warns when a finished recording is too long for the video editor.

        The recording file itself is kept either way, so the dialog names its
        location instead of discarding the capture.

        Args:
            output_path: Path to the finalized MP4 recording.

        Returns:
            bool: True when the recording may be opened in the video editor.
        """

        from src.media_import import (
            probe_video_file,
            validate_video_duration,
            video_too_long_message,
        )

        probe = probe_video_file(output_path)
        if probe is None or probe.duration_ms <= 0:
            # Unprobeable recordings still open; the editor reads the duration
            # from the player once the media is loaded.
            return True
        if validate_video_duration(probe.duration_ms):
            return True

        self._QMessageBox.warning(
            self.capture_panel,
            "Video Recording",
            f"{video_too_long_message(probe.duration_ms)}\n\n"
            f"The recording was saved to:\n{output_path}",
        )
        return False

    def _create_video_editor_tab(
        self,
        video_path: str,
        width: int,
        height: int,
        title: str,
        *,
        recovery_path: str = "",
        source_path: str = "",
        persist_session: bool = True,
        capture_file: str = "",
    ):
        """
        Creates one video editor tab for a recorded video and focuses the editor host.

        Args:
            video_path: Path to the recorded video file.
            width: Video width in pixels.
            height: Video height in pixels.
            title: Tab title text.
            recovery_path: Optional existing recovery project path.
            source_path: Optional user project path for the tab.
            persist_session: When True, flush and persist the editor session.
            capture_file: File in the capture folder that backs the tab.

        Returns:
            VideoEditorWindow: Created video editor instance.
        """

        from src.session_recovery import create_video_tab_recovery_path

        try:
            from src.video_editor_window import VideoEditorWindow
        except ModuleNotFoundError as exc:
            raise RuntimeError(
                "Video editor requires PySide6 QtMultimedia "
                "(install PySide6_Addons). Re-run Snappix.bat / install_dependencies.py."
            ) from exc

        from PySide6.QtCore import Qt

        editor = VideoEditorWindow(video_path, width, height)
        editor.apply_editor_shortcuts(self.config.editor_shortcuts)
        editor.apply_tool_stroke_widths(
            self.config.tool_stroke_widths,
            emit_signal=False,
        )
        editor.apply_tool_stroke_styles(
            self.config.tool_stroke_styles,
            emit_signal=False,
        )
        editor.set_recovery_path(recovery_path or create_video_tab_recovery_path())
        self._bind_capture_file(editor, capture_file, "video")
        editor.prepare_recovery_assets()
        editor.import_image_tab_requested.connect(
            lambda: self.import_image_as_new_tab(editor),
        )
        editor.import_video_tab_requested.connect(
            lambda: self.import_video_as_new_tab(editor),
        )
        editor.theme_changed.connect(self.set_theme)
        editor.settings_requested.connect(self.show_settings_dialog)
        editor.setWindowIcon(self._editor_icon)
        editor.set_minimize_to_tray_on_close(False)
        # Embed as a plain widget so Windows does not paint a second title bar.
        editor.setWindowFlags(Qt.WindowType.Widget)
        editor.setParent(self.editor_tabs)
        tab_index = self.editor_tabs.addTab(editor, title)
        self._install_tab_close_buttons(editor)
        self.editor_tabs.setCurrentIndex(tab_index)
        self._sync_editor_host_view()
        editor.show()
        editor.destroyed.connect(lambda *_: self._on_video_editor_closed(editor))
        self.video_editors.append(editor)
        if source_path:
            editor._current_project_path = source_path
        self._show_editor_host()
        if persist_session:
            self._initialize_tab_recovery(editor)
        self._apply_resize_handle_settings(editor)
        return editor

    def _initialize_tab_recovery(self, editor, *, persist_session: bool = True) -> None:
        """
        Writes an immediate recovery snapshot for a new or restored editor tab.

        Args:
            editor: Editor tab widget.
            persist_session: When True, update the workspace session manifest.

        Returns:
            None
        """

        from PySide6.QtCore import QTimer

        def complete_initial_recovery() -> None:
            try:
                pending = getattr(editor, "recovery_encoding_pending", None)
                if pending is not None and pending():
                    # Writing now would freeze the window until the image is
                    # encoded; the snapshot follows as soon as that is done.
                    QTimer.singleShot(100, complete_initial_recovery)
                    return
                if hasattr(editor, "flush_initial_recovery_snapshot"):
                    editor.flush_initial_recovery_snapshot()
                else:
                    self._flush_editor_tab_recovery(editor)
            except RuntimeError:
                return
            if persist_session:
                self._save_editor_session()

        QTimer.singleShot(0, complete_initial_recovery)

        if _is_video_editor_widget(editor) and not getattr(editor, "_recovery_duration_hooked", False):
            editor._recovery_duration_hooked = True

            def on_duration_changed(_duration_ms: int) -> None:
                try:
                    self._flush_editor_tab_recovery(editor)
                    if persist_session:
                        self._save_editor_session()
                except RuntimeError:
                    return

            editor.canvas.duration_changed.connect(on_duration_changed)

        if _is_video_editor_widget(editor):
            QTimer.singleShot(1500, complete_initial_recovery)

    def _on_video_editor_closed(self, editor) -> None:
        """
        Removes a closed video editor tab from tracking.

        Args:
            editor: Closed video editor window.

        Returns:
            None
        """

        if self._is_quitting:
            return
        if editor in self.video_editors:
            self.video_editors.remove(editor)
        self._save_editor_session()
        try:
            tab_index = self.editor_tabs.indexOf(editor)
            if tab_index >= 0:
                self.editor_tabs.removeTab(tab_index)
            self._handle_empty_editor_tabs()
        except RuntimeError:
            return

    def show_settings_dialog(self) -> None:
        """
        Opens the application settings dialog.

        Returns:
            None
        """

        from src.settings_dialog import SettingsDialog

        dialog = SettingsDialog(
            self.config,
            self.capture_panel,
            self._measure_box_session.settings,
            default_viewer=self._default_viewer_service(),
        )
        if dialog.exec() != dialog.DialogCode.Accepted:
            return

        self.config = dialog.build_config()
        self.config_manager.save(self.config)
        self._measure_box_session.apply_settings(dialog.build_measure_box_settings())
        self.capture_panel.set_measure_box_hotkey(self.config.hotkey_measure_box)
        self._apply_capture_backend()
        self._apply_language()
        self._apply_workspace_directory()
        self._apply_hotkeys()
        self._apply_tray_autohide()
        self._install_host_editor_shortcuts()
        for editor in list(self.editors):
            editor.set_auto_crop_on_shrink(self.config.auto_crop_on_shrink)
            self._apply_resize_handle_settings(editor)
            editor.apply_editor_shortcuts(self.config.editor_shortcuts)
            editor.apply_tool_stroke_widths(
                self.config.tool_stroke_widths,
                emit_signal=False,
            )
            editor.apply_tool_brush_hardness(
                self.config.tool_brush_hardness,
                emit_signal=False,
            )
            editor.apply_tool_stroke_styles(
                self.config.tool_stroke_styles,
                emit_signal=False,
            )
        for editor in list(self.video_editors):
            self._apply_resize_handle_settings(editor)
            editor.apply_editor_shortcuts(self.config.editor_shortcuts)
            editor.apply_tool_stroke_widths(
                self.config.tool_stroke_widths,
                emit_signal=False,
            )
            editor.apply_tool_stroke_styles(
                self.config.tool_stroke_styles,
                emit_signal=False,
            )

    def _apply_resize_handle_settings(self, editor) -> None:
        """
        Applies configured selection-overlay handle settings to one editor tab.

        Args:
            editor: Image or video editor tab widget.

        Returns:
            None
        """

        if not hasattr(editor, "set_resize_handle_style"):
            return
        editor.set_resize_handle_style(
            size=self.config.resize_handle_size,
            position=self.config.resize_handle_position,
        )

    def _apply_language(self) -> None:
        """
        Activates the configured interface language.

        Windows already on screen keep their current texts; the translation runs
        when a window is shown, so newly opened windows and dialogs follow the
        setting immediately and a restart covers the rest.

        Returns:
            None
        """

        from src.i18n import set_language

        set_language(self.config.language)
        translation_filter = getattr(self, "_translation_filter", None)
        if translation_filter is not None:
            translation_filter.forget()

    def _apply_capture_backend(self) -> None:
        """
        Applies the configured screenshot grab source to the capture module.

        Returns:
            None
        """

        from src.capture import set_capture_backend_preference

        set_capture_backend_preference(self.config.capture_backend)

    def _apply_workspace_directory(self) -> None:
        """
        Applies the configured workspace directory for session recovery storage.

        Returns:
            None
        """

        from src.config import resolve_workspace_directory
        from src.session_recovery import set_workspace_root

        set_workspace_root(resolve_workspace_directory(self.config.workspace_directory))

    def _capture_save_directory(self) -> Path:
        """
        Resolves the directory used for automatic capture saves.

        Returns:
            Path: Existing or newly created save directory.
        """

        target = self._capture_directory_path()
        target.mkdir(parents=True, exist_ok=True)
        return target

    def _capture_directory_path(self) -> Path:
        """
        Returns the capture folder without creating it.

        Returns:
            Path: Configured or default capture folder, which may not exist yet.
        """

        configured = self.config.capture_save_directory.strip()
        if configured:
            return Path(configured).expanduser()
        return Path(default_capture_save_directory())

    def _save_capture_pixmap(self, pixmap) -> Path | None:
        """
        Saves one capture pixmap to the configured save folder.

        Args:
            pixmap: Captured screenshot pixmap.

        Returns:
            Path | None: Saved file path or None on failure.
        """

        from src.post_capture_service import save_capture_pixmap_to_directory

        return save_capture_pixmap_to_directory(
            pixmap,
            self._capture_save_directory(),
            self.config.capture_filename_template,
        )

    def _handle_capture_result(self, pixmap) -> None:
        """
        Applies the configured post-capture action to one screenshot.

        Args:
            pixmap: Captured screenshot pixmap.

        Returns:
            None
        """

        if pixmap.isNull():
            self._QMessageBox.warning(
                self.capture_panel,
                "Capture Error",
                "No screenshot could be captured.",
            )
            self.capture_panel.show()
            return

        action = self.config.post_capture_action
        if action == POST_CAPTURE_CLIPBOARD:
            self.capture_panel.show()
            self._copy_capture_to_clipboard(pixmap)
            return

        if action == POST_CAPTURE_SAVE:
            saved_path = self._save_capture_pixmap(pixmap)
            self.capture_panel.show()
            if saved_path is None:
                self._QMessageBox.warning(
                    self.capture_panel,
                    "Save Error",
                    "Could not save the screenshot.",
                )
                return
            if self._tray_available and self.tray_icon.isVisible():
                self.tray_icon.showMessage(
                    APP_NAME,
                    f"Screenshot saved to {saved_path}",
                    self.tray_icon.MessageIcon.Information,
                    2800,
                )
            return

        self._create_editor_tab(
            pixmap,
            f"Screenshot {self.editor_tabs.count() + 1}",
            capture_file=self._store_capture_file(pixmap),
        )
        self.capture_panel.show()

    def _copy_capture_to_clipboard(self, pixmap) -> None:
        """
        Puts one screenshot on the clipboard and says so in the tray.

        Args:
            pixmap: Captured screenshot pixmap.

        Returns:
            None
        """

        from PySide6.QtGui import QGuiApplication

        QGuiApplication.clipboard().setPixmap(pixmap)
        if self._tray_available and self.tray_icon.isVisible():
            self.tray_icon.showMessage(
                APP_NAME,
                "Screenshot copied to clipboard.",
                self.tray_icon.MessageIcon.Information,
                2200,
            )

    def _show_capture_panel_without_focus(self) -> None:
        """
        Shows the capture panel again while another application keeps the focus.

        Returns:
            None
        """

        from PySide6.QtCore import Qt

        attribute = Qt.WidgetAttribute.WA_ShowWithoutActivating
        self.capture_panel.setAttribute(attribute, True)
        self.capture_panel.show()
        self.capture_panel.setAttribute(attribute, False)

    def _store_capture_file(self, pixmap) -> str:
        """
        Writes a capture to the capture folder at once, before its tab opens.

        Args:
            pixmap: Captured screenshot pixmap.

        Returns:
            str: Path of the written file, empty when it could not be written;
            the tab then opens without a backing file instead of losing the shot.
        """

        try:
            saved_path = self._save_capture_pixmap(pixmap)
        except OSError as exc:
            print(f"Snappix: could not store the capture: {exc}", file=sys.stderr)
            return ""
        return str(saved_path) if saved_path is not None else ""

    def _sync_theme_tray_actions(self, theme_name: str) -> None:
        """
        Updates tray theme action checked states.

        Args:
            theme_name: Active theme identifier.

        Returns:
            None
        """

        if not self._tray_available:
            return
        if (
            self.theme_dark_action is None
            or self.theme_light_action is None
            or self.theme_slate_action is None
            or self.theme_sepia_action is None
        ):
            return
        normalized = normalize_theme_name(theme_name)
        for action in (
            self.theme_dark_action,
            self.theme_light_action,
            self.theme_slate_action,
            self.theme_sepia_action,
        ):
            action.blockSignals(True)
        self.theme_dark_action.setChecked(normalized == THEME_DARK)
        self.theme_light_action.setChecked(normalized == THEME_LIGHT)
        self.theme_slate_action.setChecked(normalized == THEME_SLATE)
        self.theme_sepia_action.setChecked(normalized == THEME_SEPIA)
        for action in (
            self.theme_dark_action,
            self.theme_light_action,
            self.theme_slate_action,
            self.theme_sepia_action,
        ):
            action.blockSignals(False)

    def _sync_editor_theme_actions(self, theme_name: str) -> None:
        """
        Updates theme menu actions on all open editor tabs.

        Args:
            theme_name: Active theme identifier.

        Returns:
            None
        """

        for editor in list(self.editors) + list(self.video_editors):
            try:
                editor.set_theme_selection(theme_name)
            except RuntimeError:
                continue

    def _apply_theme(self, theme_name: str, *, persist: bool = True) -> None:
        """
        Applies one UI theme across the application.

        Args:
            theme_name: Theme identifier to activate.
            persist: Whether to save the theme to user config.

        Returns:
            None
        """

        normalized = normalize_theme_name(theme_name)
        set_current_theme(normalized)
        self.app.setStyleSheet(build_application_stylesheet(normalized))
        self.editor_host.setStyleSheet(build_editor_accent_stylesheet(normalized))
        self.capture_panel.setStyleSheet(build_capture_accent_stylesheet(normalized))
        self.config.theme = normalized
        if persist:
            self.config_manager.save(self.config)
        self._sync_editor_theme_actions(normalized)
        self._sync_theme_tray_actions(normalized)
        self._sync_host_theme_actions(normalized)
        for editor in list(self.editors):
            try:
                editor.refresh_theme_styles()
            except RuntimeError:
                continue

    def set_theme(self, theme_name: str) -> None:
        """
        Switches the active UI theme and persists the choice.

        Args:
            theme_name: Theme identifier to activate.

        Returns:
            None
        """

        if normalize_theme_name(theme_name) == normalize_theme_name(self.config.theme):
            self._sync_theme_tray_actions(theme_name)
            self._sync_editor_theme_actions(theme_name)
            self._sync_host_theme_actions(theme_name)
            return
        self._apply_theme(theme_name, persist=True)

    def _on_editor_export_preset_changed(self, preset_key: str) -> None:
        """
        Persists the last selected export preset from any editor tab.

        Args:
            preset_key: Newly selected export preset key.

        Returns:
            None
        """

        normalized = normalize_export_preset(preset_key)
        if normalized == self.config.export_preset:
            return
        self.config.export_preset = normalized
        self.config_manager.save(self.config)

    def _on_editor_export_scale_changed(self, scale: float) -> None:
        """
        Persists the export scale preference from any editor tab.

        Args:
            scale: Newly selected export scale.

        Returns:
            None
        """

        from src.config import normalize_export_scale

        normalized = normalize_export_scale(scale)
        if abs(normalized - float(self.config.export_scale)) < 0.001:
            return
        self.config.export_scale = normalized
        self.config_manager.save(self.config)

    def _on_editor_export_keep_transparency_changed(self, keep: bool) -> None:
        """
        Persists the export transparency preference from any editor tab.

        Args:
            keep: True when transparency should be preserved.

        Returns:
            None
        """

        resolved = bool(keep)
        if resolved == bool(self.config.export_keep_transparency):
            return
        self.config.export_keep_transparency = resolved
        self.config_manager.save(self.config)

    def _on_editor_tool_stroke_widths_changed(self, widths: object) -> None:
        """
        Persists per-tool stroke/brush widths and syncs open editors.

        Args:
            widths: Mapping of tool id → width.

        Returns:
            None
        """

        from src.config import normalize_tool_stroke_widths

        normalized = normalize_tool_stroke_widths(
            widths if isinstance(widths, dict) else None
        )
        if normalized == normalize_tool_stroke_widths(self.config.tool_stroke_widths):
            return
        self.config.tool_stroke_widths = normalized
        self.config_manager.save(self.config)
        sender = self.sender()
        for editor in list(self.editors):
            if editor is sender:
                continue
            try:
                editor.apply_tool_stroke_widths(normalized, emit_signal=False)
            except RuntimeError:
                continue

    def _on_editor_tool_brush_hardness_changed(self, hardness: object) -> None:
        """
        Persists per-tool brush/eraser hardness and syncs open editors.

        Args:
            hardness: Mapping of tool id → hardness.

        Returns:
            None
        """

        from src.config import normalize_tool_brush_hardness

        normalized = normalize_tool_brush_hardness(
            hardness if isinstance(hardness, dict) else None
        )
        if normalized == normalize_tool_brush_hardness(self.config.tool_brush_hardness):
            return
        self.config.tool_brush_hardness = normalized
        self.config_manager.save(self.config)
        sender = self.sender()
        for editor in list(self.editors):
            if editor is sender:
                continue
            try:
                editor.apply_tool_brush_hardness(normalized, emit_signal=False)
            except RuntimeError:
                continue

    def _on_editor_tool_stroke_styles_changed(self, styles: object) -> None:
        """
        Persists per-tool stroke styles and syncs open editors.

        Args:
            styles: Mapping of tool id → stroke style name.

        Returns:
            None
        """

        from src.config import normalize_tool_stroke_styles

        normalized = normalize_tool_stroke_styles(
            styles if isinstance(styles, dict) else None
        )
        if normalized == normalize_tool_stroke_styles(self.config.tool_stroke_styles):
            return
        self.config.tool_stroke_styles = normalized
        self.config_manager.save(self.config)
        sender = self.sender()
        for editor in list(self.editors):
            if editor is sender:
                continue
            try:
                editor.apply_tool_stroke_styles(normalized, emit_signal=False)
            except RuntimeError:
                continue

    def _on_editor_batch_profiles_changed(
        self,
        profiles: object,
        selected_key: str,
    ) -> None:
        """
        Persists named batch export profiles and active selection.

        Args:
            profiles: Updated profile list payload.
            selected_key: Active profile key.

        Returns:
            None
        """

        if not isinstance(profiles, list):
            return
        self.config.batch_export_profiles = [
            dict(profile)
            for profile in profiles
            if isinstance(profile, dict)
        ]
        self.config.batch_export_profile_key = selected_key.strip().lower()
        self.config_manager.save(self.config)
        for editor in list(self.editors):
            try:
                editor.set_batch_export_profiles(
                    self.config.batch_export_profiles,
                    selected_key=self.config.batch_export_profile_key,
                    emit_signal=False,
                )
            except RuntimeError:
                continue

    def _on_editor_batch_export_directory_changed(self, directory_path: str) -> None:
        """
        Persists the last used batch export output directory.

        Args:
            directory_path: Selected output directory path.

        Returns:
            None
        """

        self.config.batch_export_last_directory = directory_path.strip()
        self.config_manager.save(self.config)

    def _apply_capture_taskbar_identity(self) -> None:
        """
        Applies red capture identity for the taskbar and app icon.

        Returns:
            None
        """

        from src.platform import apply_linux_window_identity, apply_windows_window_icon

        self.capture_panel.setWindowIcon(self._capture_icon)
        self.app.setWindowIcon(self._capture_icon)
        apply_windows_window_icon(self.capture_panel, self._capture_icon)
        if self._tray_available:
            self.tray_icon.setIcon(self._capture_icon)
        if self.capture_panel.isVisible():
            apply_linux_window_identity(
                self.capture_panel,
                desktop_file_name="snappix",
                wm_instance="snappix",
                wm_class="snappix",
            )

    def _apply_editor_taskbar_identity(self) -> None:
        """
        Applies blue editor identity for the taskbar and app icon.

        Returns:
            None
        """

        from src.platform import apply_linux_window_identity, apply_windows_window_icon

        self.editor_host.setWindowIcon(self._editor_icon)
        self.app.setWindowIcon(self._editor_icon)
        apply_windows_window_icon(self.editor_host, self._editor_icon)
        apply_linux_window_identity(
            self.editor_host,
            desktop_file_name="snappix-editor",
            wm_instance="snappix-editor",
            wm_class="snappix-editor",
        )

    def show(self) -> None:
        """
        Shows the capture panel.

        When launched from the boot/login autostart entry, the Capture panel
        and Editor stay closed -- only the system tray icon is shown, and no
        project or recovery snapshot is restored.

        Returns:
            None
        """

        self._apply_capture_taskbar_identity()
        if self._autostart_launch:
            return
        # Opened as an image viewer, the picture is what should appear, not the
        # capture panel.
        if not self._startup_files:
            self.capture_panel.show()
        if self._startup_project_path:
            self._open_project_in_editor(self._startup_project_path)
            return
        self._maybe_restore_recovery_snapshot()
        if self._startup_files:
            self.open_files(self._startup_files)

    def _create_editor_tab(
        self,
        screenshot,
        title: str,
        *,
        recovery_path: str = "",
        source_path: str = "",
        persist_session: bool = True,
        capture_file: str = "",
    ) -> "EditorWindow":
        """
        Creates one editor tab for a screenshot and focuses editor host.

        Args:
            screenshot: Screenshot pixmap for the new tab.
            title: Tab title text.
            recovery_path: Optional existing recovery project path.
            source_path: Optional source project path for the tab.
            persist_session: When True, flush and persist the editor session.
            capture_file: File in the capture folder that backs the tab.

        Returns:
            EditorWindow: Created editor instance.
        """

        from PySide6.QtCore import Qt
        from src.editor_window import EditorWindow
        from src.session_recovery import create_tab_recovery_path

        editor = EditorWindow(screenshot)
        editor.set_recovery_path(recovery_path or create_tab_recovery_path())
        self._bind_capture_file(editor, capture_file, "image")
        editor.set_theme_selection(self.config.theme)
        editor.set_export_preset(self.config.export_preset, emit_signal=False)
        editor.set_export_scale(self.config.export_scale)
        editor.set_export_keep_transparency(self.config.export_keep_transparency)
        editor.set_auto_crop_on_shrink(self.config.auto_crop_on_shrink)
        self._apply_resize_handle_settings(editor)
        editor.apply_editor_shortcuts(self.config.editor_shortcuts)
        editor.apply_tool_stroke_widths(
            self.config.tool_stroke_widths,
            emit_signal=False,
        )
        editor.apply_tool_brush_hardness(
            self.config.tool_brush_hardness,
            emit_signal=False,
        )
        editor.apply_tool_stroke_styles(
            self.config.tool_stroke_styles,
            emit_signal=False,
        )
        editor.set_batch_export_profiles(
            self.config.batch_export_profiles,
            selected_key=self.config.batch_export_profile_key,
            emit_signal=False,
        )
        editor.set_batch_export_last_directory(
            self.config.batch_export_last_directory,
            emit_signal=False,
        )
        editor.theme_changed.connect(self.set_theme)
        editor.export_preset_changed.connect(self._on_editor_export_preset_changed)
        editor.export_scale_changed.connect(self._on_editor_export_scale_changed)
        editor.export_keep_transparency_changed.connect(
            self._on_editor_export_keep_transparency_changed
        )
        editor.tool_stroke_widths_changed.connect(self._on_editor_tool_stroke_widths_changed)
        editor.tool_brush_hardness_changed.connect(self._on_editor_tool_brush_hardness_changed)
        editor.tool_stroke_styles_changed.connect(self._on_editor_tool_stroke_styles_changed)
        editor.batch_export_profiles_changed.connect(
            self._on_editor_batch_profiles_changed
        )
        editor.batch_export_last_directory_changed.connect(
            self._on_editor_batch_export_directory_changed
        )
        editor.settings_requested.connect(self.show_settings_dialog)
        editor.new_canvas_requested.connect(
            lambda: self.create_new_canvas_tab(editor),
        )
        editor.new_tab_requested.connect(self.create_empty_editor_tab)
        editor.import_image_tab_requested.connect(
            lambda: self.import_image_as_new_tab(editor),
        )
        editor.import_video_tab_requested.connect(
            lambda: self.import_video_as_new_tab(editor),
        )
        editor.setWindowIcon(self._editor_icon)
        editor.set_minimize_to_tray_on_close(False)
        # Embed as a plain widget so Windows does not paint a second title bar.
        editor.setWindowFlags(Qt.WindowType.Widget)
        editor.setParent(self.editor_tabs)
        tab_index = self.editor_tabs.addTab(editor, title)
        self._install_tab_close_buttons(editor)
        self.editor_tabs.setCurrentIndex(tab_index)
        self._sync_editor_host_view()
        editor.show()
        editor.destroyed.connect(lambda *_: self._on_editor_closed(editor))
        self.editors.append(editor)
        if source_path:
            editor._current_project_path = source_path
            editor._update_window_title()
        self._show_editor_host()
        if persist_session:
            self._initialize_tab_recovery(editor)
        return editor

    def _bind_capture_file(self, editor, capture_file: str, kind: str) -> None:
        """
        Ties a tab to its capture file and records the file in the folder index.

        Args:
            editor: Editor tab widget.
            capture_file: Capture file path; empty for a tab without one.
            kind: ``image`` or ``video``.

        Returns:
            None
        """

        if not capture_file:
            return
        from src.capture_files import register_capture

        editor.set_capture_file(capture_file)
        register_capture(capture_file, kind, editor.recovery_path())

    def _flush_editor_tab_recovery(self, editor) -> None:
        """
        Writes one editor tab state to its recovery project file.

        Args:
            editor: Editor tab widget.

        Returns:
            None
        """

        try:
            if _is_video_editor_widget(editor):
                editor.flush_recovery_snapshot(force=True)
            else:
                editor.flush_recovery_snapshot()
        except (RuntimeError, TypeError):
            return

    def _collect_editor_session_tabs(self) -> list:
        """
        Builds the current editor session tab list for recovery persistence.

        Returns:
            list: Serializable editor session tabs.
        """

        from src.session_recovery import EditorSessionTab, ensure_tab_recovery_path, tab_kind_from_recovery_path

        tabs: list[EditorSessionTab] = []
        for tab_index in range(self.editor_tabs.count()):
            editor = self.editor_tabs.widget(tab_index)
            if editor is None:
                continue
            try:
                self._flush_editor_tab_recovery(editor)
                title = self.editor_tabs.tabText(tab_index).strip() or f"Tab {tab_index + 1}"
                recovery_path = ensure_tab_recovery_path(editor.recovery_path())
                editor.set_recovery_path(recovery_path)
                source_path = getattr(editor, "_current_project_path", "")
                kind = (
                    "video"
                    if _is_video_editor_widget(editor)
                    or tab_kind_from_recovery_path(recovery_path) == "video"
                    else "image"
                )
            except (RuntimeError, AttributeError):
                continue
            if not recovery_path:
                continue
            recovery_file = Path(recovery_path)
            try:
                if not recovery_file.is_file() or recovery_file.stat().st_size <= 0:
                    continue
            except OSError:
                continue
            tabs.append(
                EditorSessionTab(
                    title=title,
                    recovery_path=recovery_path,
                    source_path=str(source_path or ""),
                    kind=kind or tab_kind_from_recovery_path(recovery_path),
                    capture_file=str(getattr(editor, "_capture_file", "") or ""),
                    original_file=str(getattr(editor, "_original_file", "") or ""),
                )
            )
        return tabs

    def _save_editor_session(self) -> None:
        """
        Persists all open editor tabs for startup recovery.

        Failures are logged and swallowed so window-close / hide paths still
        complete (e.g. optional video modules missing).

        Returns:
            None
        """

        try:
            from src.session_recovery import save_editor_session

            save_editor_session(self._collect_editor_session_tabs())
        except Exception as exc:
            print(f"Snappix: could not save editor session: {exc}", file=sys.stderr)

    def _maybe_restore_recovery_snapshot(self) -> None:
        """
        Restores auto-saved recovery data at startup when available.

        Returns:
            None
        """

        from src.editor_window import EditorWindow
        from src.session_recovery import (
            load_editor_session,
            load_legacy_recovery_tab,
        )
        from src.storage import base64_png_to_pixmap, load_project
        from src.video_storage import load_video_project

        session_tabs = []
        if EditorWindow.has_recovery_snapshot():
            session_tabs = load_editor_session()
            if not session_tabs:
                legacy_tab = load_legacy_recovery_tab()
                if legacy_tab is not None:
                    session_tabs = [legacy_tab]

        # Captures whose tab got lost come back too: the folder is searched
        # for files Snappix made that no restored tab is showing.
        lost_tabs, lost_files = self._lost_capture_tabs(session_tabs)
        session_tabs = [*session_tabs, *lost_tabs]
        if not session_tabs and not lost_files:
            return

        restored_count = 0
        recovery_errors: list[str] = []
        for tab_entry in session_tabs:
            if tab_entry.kind == "video":
                try:
                    from src.session_recovery import video_assets_dir

                    extract_root = video_assets_dir() / Path(tab_entry.recovery_path).stem
                    project_model, video_path = load_video_project(
                        tab_entry.recovery_path,
                        extract_root,
                    )
                except Exception as exc:
                    recovery_errors.append(f"{tab_entry.title}: {exc}")
                    continue

                editor = self._create_video_editor_tab(
                    str(video_path),
                    project_model.video_width,
                    project_model.video_height,
                    tab_entry.title,
                    recovery_path=tab_entry.recovery_path,
                    source_path=tab_entry.source_path,
                    persist_session=False,
                    capture_file=self._existing_capture_file(tab_entry.capture_file),
                )
                editor.load_video_project_model(project_model, tab_entry.source_path)
                editor.flush_initial_recovery_snapshot()
                restored_count += 1
                continue

            try:
                recovered_model = load_project(tab_entry.recovery_path)
            except Exception as exc:
                recovery_errors.append(f"{tab_entry.title}: {exc}")
                continue

            screenshot = base64_png_to_pixmap(recovered_model.screenshot_png_base64)
            editor = self._create_editor_tab(
                screenshot,
                tab_entry.title,
                recovery_path=tab_entry.recovery_path,
                source_path=tab_entry.source_path,
                persist_session=False,
                capture_file=self._existing_capture_file(tab_entry.capture_file),
            )
            editor.load_project_model(recovered_model, tab_entry.source_path)
            editor.set_original_file(tab_entry.original_file)
            editor.flush_initial_recovery_snapshot()
            restored_count += 1

        for lost_entry in lost_files:
            if self._open_capture_file_tab(lost_entry, recovery_errors):
                restored_count += 1

        self._report_recovery_errors(recovery_errors)

        if restored_count == 0:
            return

        self._show_editor_host()
        self._save_editor_session()

    @staticmethod
    def _existing_capture_file(capture_file: str) -> str:
        """
        Drops a capture file that has been removed from the folder meanwhile.

        Args:
            capture_file: Path stored with a tab.

        Returns:
            str: The path while the file exists, otherwise empty.
        """

        return capture_file if capture_file and os.path.isfile(capture_file) else ""

    def _lost_capture_tabs(self, session_tabs: list) -> tuple[list, list]:
        """
        Finds captures in the folder that no restored tab is going to show.

        Args:
            session_tabs: Tabs the saved session brings back.

        Returns:
            tuple[list, list]: Captures that still have a recovery project, as
            session tabs that keep their annotations, and the remaining ones,
            which can only be reopened from their file.
        """

        from src.capture_files import registered_captures
        from src.session_recovery import EditorSessionTab

        shown_files = {
            os.path.normpath(tab.capture_file) for tab in session_tabs if tab.capture_file
        }
        shown_recoveries = {os.path.normpath(tab.recovery_path) for tab in session_tabs}
        shown_files.update(
            os.path.normpath(str(getattr(editor, "_capture_file", "")))
            for editor in self.editors + self.video_editors
        )

        with_recovery: list = []
        file_only: list = []
        for entry in registered_captures(self._capture_directory_path()):
            if os.path.normpath(str(entry.path)) in shown_files:
                continue
            recovery = entry.recovery_path
            usable = (
                bool(recovery)
                and os.path.normpath(recovery) not in shown_recoveries
                and os.path.isfile(recovery)
                and os.path.getsize(recovery) > 0
            )
            if usable:
                with_recovery.append(
                    EditorSessionTab(
                        title=entry.path.name,
                        recovery_path=recovery,
                        kind=entry.kind,
                        capture_file=str(entry.path),
                    )
                )
            else:
                file_only.append(entry)
        return with_recovery, file_only

    def _open_capture_file_tab(self, entry, errors: list[str]) -> bool:
        """
        Opens a tab from a capture file alone, for when its recovery data is gone.

        Args:
            entry: Capture entry from the folder index.
            errors: Collects a message when the file cannot be opened.

        Returns:
            bool: True when a tab was created.
        """

        from src.capture_files import KIND_VIDEO

        path = str(entry.path)
        if entry.kind == KIND_VIDEO:
            from src.media_import import probe_video_file
            from src.video_recorder import has_ffmpeg

            probe = probe_video_file(path) if has_ffmpeg() else None
            if probe is None:
                errors.append(f"{entry.path.name}: the video could not be read")
                return False
            self._create_video_editor_tab(
                path,
                probe.width,
                probe.height,
                entry.path.name,
                persist_session=False,
                capture_file=path,
            )
            return True

        from PySide6.QtGui import QPixmap

        pixmap = QPixmap(path)
        if pixmap.isNull():
            errors.append(f"{entry.path.name}: the image could not be read")
            return False
        self._create_editor_tab(
            pixmap,
            entry.path.name,
            persist_session=False,
            capture_file=path,
        )
        return True

    def _report_recovery_errors(self, errors: list[str]) -> None:
        """
        Reports failed session-restore tabs once, after the UI is up.

        Never modal during startup: one blocking dialog per failed tab, raised
        before the capture panel is even mapped, leaves the app alive in its
        event loop with no visible window -- indistinguishable from a hang. A
        full disk fails every embedded video extraction at once, which is
        exactly when that used to happen.

        Args:
            errors: One message per tab that could not be restored.

        Returns:
            None
        """

        if not errors:
            return

        shown = "\n".join(errors[:5])
        if len(errors) > 5:
            shown += f"\n… and {len(errors) - 5} more"
        message = f"{len(errors)} tab(s) could not be restored:\n{shown}"

        from PySide6.QtCore import QTimer

        def _show_later() -> None:
            self._QMessageBox.warning(self.capture_panel, "Recovery", message)

        QTimer.singleShot(0, _show_later)

    def _open_project_in_editor(self, project_path: str) -> None:
        """
        Loads one project file into a new editor tab.

        Args:
            project_path: Project file path.

        Returns:
            None
        """

        from src.storage import base64_png_to_pixmap, load_project

        try:
            model = load_project(project_path)
        except Exception as exc:
            self._QMessageBox.warning(
                self.capture_panel,
                "Open Project",
                f"Could not open project:\n{exc}",
            )
            return
        screenshot = base64_png_to_pixmap(model.screenshot_png_base64)
        tab_title = Path(project_path).name
        editor = self._create_editor_tab(screenshot, tab_title)
        editor.load_project_model(model, project_path)

    def _default_viewer_service(self):
        """
        Builds the object the settings dialog uses to make Snappix the image viewer.

        Returns:
            DefaultViewerService: Service bound to how this copy is started.
        """

        from src.file_association import DefaultViewerService
        from src.paths import executable, is_linux, is_windows

        platform = "linux" if is_linux() else "windows" if is_windows() else "other"
        # Windows takes file-type icons from an .exe or .ico, never from an .svg.
        icon = f"{executable()},0" if _is_frozen() else ""
        return DefaultViewerService(_autostart_exec_command(), platform=platform, icon=icon)

    def open_files(self, paths: Sequence[str]) -> None:
        """
        Opens files handed over by the system: images, and Snappix projects.

        Args:
            paths: File paths, from a file manager or a second launch.

        Returns:
            None
        """

        opened = False
        for path in paths:
            suffix = Path(path).suffix.lower()
            if suffix == APP_FILE_EXTENSION:
                self._open_project_in_editor(path)
                opened = True
            elif self.open_image_file(path):
                opened = True
        if opened:
            self._show_editor_host()

    def open_image_file(self, file_path: str) -> bool:
        """
        Opens one image file in an editor tab at its original size.

        A file that is already open is brought forward instead of opened twice,
        which is what a viewer is expected to do.

        Args:
            file_path: Image file path.

        Returns:
            bool: True when a tab shows the image afterwards.
        """

        from src.media_import import load_image_pixmap

        resolved = str(Path(file_path).resolve())
        for index in range(self.editor_tabs.count()):
            tab = self.editor_tabs.widget(index)
            if str(getattr(tab, "_opened_from", "") or "") == resolved:
                self.editor_tabs.setCurrentIndex(index)
                return True

        preview = self._show_open_preview(file_path)
        preview_size = self.editor_host.size() if preview is not None else None
        try:
            return self._open_image_tab(file_path, resolved, load_image_pixmap(file_path))
        finally:
            if preview is not None:
                self.editor_stack.removeWidget(preview)
                preview.deleteLater()
                self._sync_editor_host_view()
                self._keep_editor_host_size(preview_size)
                # The window was already on screen when the editor arrived, so
                # the translation that runs on show has to be repeated.
                from src.i18n_widgets import translate_widget_tree

                translate_widget_tree(self.editor_host)

    def _keep_editor_host_size(self, size) -> None:
        """
        Gives the editor window back the size the preview had.

        While an editor is being laid out its toolbars briefly ask for more
        height than the screen has, and a window that is already visible
        follows without shrinking again.

        Args:
            size: Window size during the preview.

        Returns:
            None
        """

        from PySide6.QtCore import QTimer

        def restore(attempts: int = 20) -> None:
            # Not before the layout has settled: Qt refuses a size below the
            # minimum that is still in force.
            if attempts and self.editor_host.minimumSizeHint().height() > size.height():
                QTimer.singleShot(50, lambda: restore(attempts - 1))
                return
            if not self.editor_host.isMaximized() and not self.editor_host.isFullScreen():
                # The height demanded during the build stays on the window.
                self.editor_host.setMinimumHeight(0)
                self.editor_host.resize(size)
            self._ensure_editor_host_geometry()

        QTimer.singleShot(50, restore)

    def _show_open_preview(self, file_path: str):
        """
        Puts the picture on screen before the editor tab is built.

        Args:
            file_path: Image file about to be opened.

        Returns:
            OpenPreview | None: The stand-in page, or None for a file that
            cannot be previewed.
        """

        from PySide6.QtCore import QSize

        from src.media_import import SUPPORTED_IMAGE_SUFFIXES
        from src.open_preview import (
            CANVAS_LEFT_MARGIN,
            CANVAS_RIGHT_MARGIN,
            DEFAULT_TOOLBAR_HEIGHT,
            GERMAN_TOOLBAR_HEIGHT,
            OpenPreview,
            read_scaled_image,
        )

        path = Path(file_path)
        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_IMAGE_SUFFIXES or suffix in {".svg", ".svgz"} or not path.is_file():
            return None

        current = self.editor_tabs.currentWidget()
        canvas = getattr(current, "canvas", None)
        from src.i18n import has_translations

        toolbar_height = GERMAN_TOOLBAR_HEIGHT if has_translations() else DEFAULT_TOOLBAR_HEIGHT
        if canvas is not None and self.editor_host.isVisible():
            # Where the canvas sits now is where the picture will appear.
            above_menu = self.editor_tabs.tabBar().height() + current.menuBar().height()
            top = canvas.mapTo(self.editor_tabs, canvas.rect().topLeft()).y()
            toolbar_height = max(0, top - above_menu)

        first_tab = self.editor_tabs.count() == 0
        self._show_editor_host()
        screen = self.editor_host.screen()
        if first_tab and screen is not None and not self.editor_host.isMaximized():
            # The height the editor ends up with, so nothing moves later.
            height = screen.availableGeometry().height() - 48
            self.editor_host.resize(self.editor_host.width(), max(self.editor_host.height(), height))
            self._ensure_editor_host_geometry()
        area = self.editor_stack.size()
        beside = CANVAS_LEFT_MARGIN + CANVAS_RIGHT_MARGIN
        bounds = QSize(max(200, area.width() - beside), max(200, area.height() - toolbar_height - 90))
        image = read_scaled_image(str(path), bounds)
        if image.isNull():
            return None
        titles = [self.editor_tabs.tabText(index) for index in range(self.editor_tabs.count())]
        preview = OpenPreview([*titles, path.name], image, toolbar_height, self.editor_stack)
        self._host_menu_bar.setVisible(False)
        self.editor_stack.addWidget(preview)
        self.editor_stack.setCurrentWidget(preview)
        preview.wait_until_painted()
        return preview

    def _open_image_tab(self, file_path: str, resolved: str, pixmap) -> bool:
        """
        Builds the editor tab for a loaded image file.

        Args:
            file_path: Path as given.
            resolved: Absolute path.
            pixmap: Loaded picture, or None when loading failed.

        Returns:
            bool: True when a tab shows the image afterwards.
        """

        if pixmap is None:
            suffix = Path(file_path).suffix.lower()
            hint = (
                " The SVG may be invalid, or Snappix needs a restart after an update."
                if suffix in {".svg", ".svgz"}
                else ""
            )
            self._QMessageBox.warning(
                self.editor_host,
                "Open Image",
                f"Could not open {Path(file_path).name}.{hint}",
            )
            return False
        editor = self._create_editor_tab(pixmap, Path(file_path).name)
        editor.set_opened_from(resolved)
        editor.image_file_changed.connect(lambda path: self._on_tab_image_changed(editor, path))
        # The arrow keys that browse the folder go to whatever has the focus.
        editor.canvas.setFocus()
        return True

    def _on_tab_image_changed(self, editor, path: str) -> None:
        """
        Follows a tab that moved on to another image of its folder.

        Args:
            editor: The editor tab.
            path: The image it shows now.

        Returns:
            None
        """

        index = self.editor_tabs.indexOf(editor)
        if index >= 0:
            self.editor_tabs.setTabText(index, Path(path).name)

    def import_image_as_new_tab(self, parent=None, file_path: str = "") -> None:
        """
        Opens one external image in a new editor tab as a movable layer.

        Args:
            parent: Optional parent widget for the file dialog.
            file_path: Optional preselected image path.

        Returns:
            None
        """

        from src.media_import import (
            IMAGE_FILE_FILTER,
            build_import_canvas_background,
            load_image_pixmap,
        )

        if not file_path:
            file_path, _ = self._QFileDialog.getOpenFileName(
                parent or self.editor_host,
                "Import Image as New Tab",
                "",
                IMAGE_FILE_FILTER,
            )
        if not file_path:
            return

        pixmap = load_image_pixmap(file_path)
        if pixmap is None:
            self._QMessageBox.warning(
                parent or self.editor_host,
                "Import Image",
                "Could not import the selected image file.",
            )
            return

        background = build_import_canvas_background(pixmap)
        editor = self._create_editor_tab(background, Path(file_path).name)
        editor.canvas.insert_imported_image_at_origin(pixmap)

    def import_video_as_new_tab(self, parent=None, file_path: str = "") -> None:
        """
        Opens one external video file or Snappix video project in a new tab.

        Args:
            parent: Optional parent widget for the file dialog.
            file_path: Optional preselected video or project path.

        Returns:
            None
        """

        from src.constants import VIDEO_PROJECT_FILE_EXTENSION
        from src.media_import import (
            VIDEO_FILE_FILTER,
            probe_video_file,
            validate_video_duration,
            video_too_long_message,
        )
        from src.video_recorder import has_ffmpeg

        if not file_path:
            file_path, _ = self._QFileDialog.getOpenFileName(
                parent or self.editor_host,
                "Import Video",
                "",
                VIDEO_FILE_FILTER,
            )
        if not file_path:
            return

        if Path(file_path).suffix.lower() == VIDEO_PROJECT_FILE_EXTENSION:
            self._open_video_project_in_editor(file_path, parent=parent)
            return

        if not has_ffmpeg():
            self._QMessageBox.warning(
                parent or self.editor_host,
                "Import Video",
                "Video import requires ffmpeg. Please install ffmpeg to enable this feature.",
            )
            return

        probe = probe_video_file(file_path)
        if probe is None:
            self._QMessageBox.warning(
                parent or self.editor_host,
                "Import Video",
                "Could not read the selected video file.",
            )
            return

        if probe.duration_ms > 0 and not validate_video_duration(probe.duration_ms):
            self._QMessageBox.warning(
                parent or self.editor_host,
                "Import Video",
                video_too_long_message(probe.duration_ms),
            )
            return

        self._create_video_editor_tab(
            file_path,
            probe.width,
            probe.height,
            Path(file_path).name,
            source_path=file_path,
        )

    def _open_video_project_in_editor(
        self,
        project_path: str,
        *,
        parent=None,
    ) -> None:
        """
        Loads one Snappix video project into a new video editor tab.

        Args:
            project_path: Path to a ``.sfpv`` project file.
            parent: Optional parent widget for error dialogs.

        Returns:
            None
        """

        from src.media_import import validate_video_duration, video_too_long_message
        from src.session_recovery import video_assets_dir
        from src.video_storage import load_video_project

        try:
            extract_root = video_assets_dir() / Path(project_path).stem
            project_model, video_path = load_video_project(project_path, extract_root)
        except Exception as exc:
            self._QMessageBox.warning(
                parent or self.editor_host,
                "Import Video",
                f"Could not open video project:\n{exc}",
            )
            return

        if project_model.duration_ms > 0 and not validate_video_duration(
            project_model.duration_ms
        ):
            self._QMessageBox.warning(
                parent or self.editor_host,
                "Import Video",
                video_too_long_message(project_model.duration_ms),
            )
            return

        editor = self._create_video_editor_tab(
            str(video_path),
            project_model.video_width,
            project_model.video_height,
            Path(project_path).name,
            source_path=project_path,
        )
        editor.load_video_project_model(project_model, project_path)

    def start_capture(self, request: CaptureRequest, to_clipboard: bool = False) -> None:
        """
        Starts screenshot capture sequence.

        Args:
            request: Capture request payload.
            to_clipboard: Only copy the result, whatever the post-capture
                setting says, and leave the windows and the focus as they were.

        Returns:
            None
        """

        from src.capture import execute_capture_request

        if self._capture_in_progress:
            return

        self._capture_in_progress = True
        panel_was_visible = to_clipboard and self.capture_panel.isVisible()
        self._hide_windows_for_capture()
        if not to_clipboard:
            self._minimize_editor_for_capture()

        def on_capture_done(pixmap) -> None:
            self._capture_in_progress = False
            if to_clipboard and not pixmap.isNull():
                if panel_was_visible:
                    self._show_capture_panel_without_focus()
                self._copy_capture_to_clipboard(pixmap)
                return
            self._restore_editor_after_capture()
            self._handle_capture_result(pixmap)

        def on_capture_cancelled() -> None:
            self._capture_in_progress = False
            if to_clipboard:
                if panel_was_visible:
                    self._show_capture_panel_without_focus()
                return
            self._restore_editor_after_capture()
            self.capture_panel.show()
            self.capture_panel.raise_()

        execute_capture_request(
            request=request,
            on_capture=on_capture_done,
            on_cancel=on_capture_cancelled,
        )

    def _minimize_editor_for_capture(self) -> None:
        """
        Minimizes the editor while a screenshot is taken.

        An open editor otherwise covers part of what a quick capture is meant
        to photograph. An editor that is not showing, or already minimized, is
        left alone and stays that way afterwards.

        Returns:
            None
        """

        from PySide6.QtWidgets import QApplication

        host = self.editor_host
        self._editor_minimized_for_capture = False
        if not host.isVisible() or host.isMinimized():
            return
        host.showMinimized()
        self._editor_minimized_for_capture = True
        # Flush it through Qt before the compositor settle timer starts.
        QApplication.processEvents()

    def _restore_editor_after_capture(self) -> None:
        """
        Brings the editor back once the screenshot is done, so it can be looked at.

        Returns:
            None
        """

        if not getattr(self, "_editor_minimized_for_capture", False):
            return
        self._editor_minimized_for_capture = False
        self._show_editor_host()

    def _hide_windows_for_capture(self) -> None:
        """
        Hides Snappix chrome that must not appear in screenshots.

        Returns:
            None
        """

        from PySide6.QtWidgets import QApplication

        self.capture_panel.hide()
        # Flush the hide through Qt before the compositor settle timer starts.
        QApplication.processEvents()

    def start_color_pick(self) -> None:
        """
        Starts capture overlay mode for copying one screen color.

        Returns:
            None
        """

        from PySide6.QtGui import QGuiApplication
        from src.capture import execute_color_pick, schedule_capture_after_ui_settle

        self._hide_windows_for_capture()

        def on_color_picked(hex_color: str) -> None:
            QGuiApplication.clipboard().setText(hex_color)
            self.capture_panel.show()
            self.capture_panel.raise_()
            if self._tray_available and self.tray_icon.isVisible():
                self.tray_icon.showMessage(
                    APP_NAME,
                    f"Copied color {hex_color} to clipboard.",
                    self.tray_icon.MessageIcon.Information,
                    2200,
                )

        def on_color_pick_cancelled() -> None:
            self.capture_panel.show()
            self.capture_panel.raise_()

        schedule_capture_after_ui_settle(
            lambda: execute_color_pick(
                on_picked=on_color_picked,
                on_cancel=on_color_pick_cancelled,
            )
        )

    def start_measure_box(self) -> None:
        """
        Starts a one-shot MeasureBox overlay session from Capture.

        Draw a measurement rectangle that stays on screen; press Esc to exit.

        Returns:
            None
        """

        if self._measure_box_session.is_active():
            return

        self._hide_windows_for_capture()
        from src.capture import schedule_capture_after_ui_settle

        schedule_capture_after_ui_settle(self._measure_box_session.start)

    def show_measure_box_settings(self, global_pos) -> None:
        """
        Shows the MeasureBox settings context menu at a global position.

        Args:
            global_pos: Screen position for the menu (typically from right-click).

        Returns:
            None
        """

        menu = self._measure_box_session.build_settings_menu(self.capture_panel)
        menu.exec(global_pos)

    def _on_measure_box_finished(self) -> None:
        """
        Restores the Capture panel after MeasureBox ends.

        Returns:
            None
        """

        if self._is_quitting:
            return
        self.capture_panel.show()
        self.capture_panel.raise_()

    def start_text_recognition(self) -> None:
        """
        Starts capture overlay mode for recognizing text in a selected region.

        The selected region's screenshot is discarded once OCR has run over
        it; only the recognized text is copied to the clipboard.

        Returns:
            None
        """

        from PySide6.QtGui import QGuiApplication
        from src.capture import execute_text_recognition, schedule_capture_after_ui_settle
        from src.ocr import format_ocr_copied_status

        self._hide_windows_for_capture()

        def on_text_recognized(text: str) -> None:
            QGuiApplication.clipboard().setText(text)
            self.capture_panel.show()
            self.capture_panel.raise_()
            if self._tray_available and self.tray_icon.isVisible():
                self.tray_icon.showMessage(
                    APP_NAME,
                    format_ocr_copied_status(text),
                    self.tray_icon.MessageIcon.Information,
                    2200,
                )

        def on_no_text_found() -> None:
            self.capture_panel.show()
            self.capture_panel.raise_()
            if self._tray_available and self.tray_icon.isVisible():
                self.tray_icon.showMessage(
                    APP_NAME,
                    "OCR completed, but no text was found.",
                    self.tray_icon.MessageIcon.Information,
                    2200,
                )

        def on_text_recognition_cancelled() -> None:
            self.capture_panel.show()
            self.capture_panel.raise_()

        schedule_capture_after_ui_settle(
            lambda: execute_text_recognition(
                on_recognized=on_text_recognized,
                on_no_text=on_no_text_found,
                on_cancel=on_text_recognition_cancelled,
            )
        )

    def toggle_autostart(self, enabled: bool) -> None:
        """
        Enables or disables autostart.

        Args:
            enabled: Desired autostart state.

        Returns:
            None
        """

        try:
            if enabled:
                self.autostart_manager.enable(
                    _autostart_login_exec_command(),
                    APP_NAME,
                    str(_icon_path()),
                )
            else:
                self.autostart_manager.disable()
        except OSError as exc:
            self._QMessageBox.warning(
                self.capture_panel,
                "Autostart Error",
                f"Could not update autostart setting:\n{exc}",
            )
            self.capture_panel.set_autostart_checked(self.autostart_manager.is_enabled())
            return

        self.config.autostart_enabled = enabled
        self.config_manager.save(self.config)
        self.capture_panel.set_autostart_checked(enabled)
        if self._tray_available:
            self.autostart_tray_action.blockSignals(True)
            self.autostart_tray_action.setChecked(enabled)
            self.autostart_tray_action.blockSignals(False)

    def open_editor_from_capture(self) -> None:
        """
        Opens editor host from capture panel without changing capture tool state.

        Returns:
            None
        """

        self._show_editor_host()

    def _build_editor_host_menu(self) -> None:
        """
        Builds the menu bar of the editor host window.

        Every editor tab is a QMainWindow that draws its own menu bar inside the
        tab, so without any tab the editor had no menu at all and File, View, and
        Help entries were unreachable. This host menu covers exactly the actions
        that work without a document.

        Returns:
            None
        """

        from PySide6.QtGui import QAction, QActionGroup

        self._host_menu_actions: dict[str, tuple[object, str]] = {}
        # PySide hands the menu bar and its menus to Python ownership, so the
        # controller keeps references -- dropping them destroys the C++ objects
        # and leaves the window with menu titles that open nothing.
        self._host_menu_bar = self.editor_host.menuBar()
        self._host_menu_bar.clear()
        file_menu = self._host_menu_bar.addMenu("File")
        view_menu = self._host_menu_bar.addMenu("View")
        help_menu = self._host_menu_bar.addMenu("Help")
        self._host_menus: dict[str, object] = {
            "File": file_menu,
            "View": view_menu,
            "Help": help_menu,
        }

        self._add_host_menu_action(
            file_menu,
            "New Canvas...",
            "Create a blank canvas with a custom size.",
            lambda: self.create_new_canvas_tab(self.editor_host),
            action_id="new_canvas",
        )
        self._add_host_menu_action(
            file_menu,
            "New Tab",
            "Open a new empty editor tab.",
            self.create_empty_editor_tab,
            action_id="new_tab",
        )
        file_menu.addSeparator()
        self._add_host_menu_action(
            file_menu,
            "Open Project...",
            "Open an existing Snappix project.",
            self._open_project_from_editor_host,
            action_id="open_project",
        )
        self._add_host_menu_action(
            file_menu,
            "Import Image as New Tab...",
            "Open an external image in a new editor tab.",
            lambda: self.import_image_as_new_tab(self.editor_host),
        )
        self._add_host_menu_action(
            file_menu,
            "Import Video...",
            "Open an external video file in a new video editor tab.",
            lambda: self.import_video_as_new_tab(self.editor_host),
        )
        file_menu.addSeparator()
        self._add_host_menu_action(
            file_menu,
            "Capture Panel",
            "Bring the capture panel back to the front.",
            self._show_capture_panel_from_editor,
        )
        file_menu.addSeparator()
        self._add_host_menu_action(
            file_menu,
            "Close Editor Window",
            "Hide the editor window and keep Snappix running in the tray.",
            self.editor_host.close,
        )
        self._add_host_menu_action(
            file_menu,
            f"Quit {APP_NAME}",
            "Exit the application completely.",
            self.quit_application,
        )

        theme_menu = view_menu.addMenu("Theme")
        self._host_menus["Theme"] = theme_menu
        self._host_theme_action_group = QActionGroup(self.editor_host)
        self._host_theme_action_group.setExclusive(True)
        self._host_theme_actions: dict[str, QAction] = {}
        for theme_name, label, tooltip in (
            (THEME_DARK, "Dark", "Use the dark application theme."),
            (THEME_LIGHT, "Light", "Use the light application theme."),
            (THEME_SLATE, "Slate", "Use the cool slate application theme."),
            (THEME_SEPIA, "Sepia", "Use the warm sepia application theme."),
        ):
            action = QAction(label, self.editor_host)
            action.setCheckable(True)
            action.setToolTip(tooltip)
            action.triggered.connect(
                lambda _checked=False, name=theme_name: self.set_theme(name)
            )
            self._host_theme_action_group.addAction(action)
            theme_menu.addAction(action)
            self._host_theme_actions[theme_name] = action
        self._sync_host_theme_actions(self.config.theme)

        view_menu.addSeparator()
        self._add_host_menu_action(
            view_menu,
            "Settings...",
            "Configure hotkeys, shortcuts, and capture behavior.",
            self.show_settings_dialog,
        )

        self._add_host_menu_action(
            help_menu,
            "Check for Updates...",
            "Check GitHub for a newer version of Snappix.",
            self._check_for_updates_from_editor,
        )
        self._add_host_menu_action(
            help_menu,
            "About",
            "Show application information.",
            self._show_about_from_editor,
        )
        self._add_host_menu_action(
            help_menu,
            "Manual",
            "Show a short manual and the current keyboard shortcuts.",
            self._show_manual_from_editor,
        )

    def _add_host_menu_action(
        self,
        menu,
        label: str,
        tooltip: str,
        callback,
        action_id: str = "",
    ):
        """
        Adds one action to the editor host menu bar.

        Args:
            menu: Target menu.
            label: Menu entry text.
            tooltip: Status tip shown for the entry.
            callback: Zero-argument callable run on activation.
            action_id: Optional shortcut identifier for the key hint.

        Returns:
            QAction: Created menu action.
        """

        from PySide6.QtGui import QAction

        action = QAction(label, self.editor_host)
        action.setToolTip(tooltip)
        action.triggered.connect(lambda _checked=False: callback())
        menu.addAction(action)
        if action_id:
            self._host_menu_actions[action_id] = (action, label)
            action.setText(self._host_menu_label(label, action_id))
        return action

    def _host_menu_label(self, label: str, action_id: str) -> str:
        """
        Returns menu text with the configured shortcut as a right-aligned hint.

        The host key bindings live on QShortcut objects owned by the editor host
        (see ``_install_host_editor_shortcuts``). Giving the menu actions the same
        key sequences would make Qt report an ambiguous shortcut and fire neither,
        so the binding is rendered as the menu shortcut column via a tab character
        instead of being registered a second time.

        Args:
            label: Plain menu entry text.
            action_id: Shortcut identifier to resolve.

        Returns:
            str: Menu text, with a shortcut hint when one is configured.
        """

        from PySide6.QtGui import QKeySequence
        from src.shortcuts import sequences_for_action

        sequences = sequences_for_action(action_id, self.config.editor_shortcuts)
        if not sequences:
            return label
        hint = sequences[0].toString(QKeySequence.SequenceFormat.NativeText)
        if not hint:
            return label
        return f"{label}\t{hint}"

    def _refresh_host_menu_shortcut_hints(self) -> None:
        """
        Re-renders host menu shortcut hints after a shortcut change.

        Returns:
            None
        """

        for action_id, (action, label) in getattr(self, "_host_menu_actions", {}).items():
            try:
                action.setText(self._host_menu_label(label, action_id))
            except RuntimeError:
                continue

    def _sync_host_theme_actions(self, theme_name: str) -> None:
        """
        Updates checked states of the editor host theme menu actions.

        Args:
            theme_name: Active theme identifier.

        Returns:
            None
        """

        actions = getattr(self, "_host_theme_actions", None)
        if not actions:
            return
        normalized = normalize_theme_name(theme_name)
        for name, action in actions.items():
            try:
                action.blockSignals(True)
                action.setChecked(name == normalized)
                action.blockSignals(False)
            except RuntimeError:
                continue

    def _show_capture_panel_from_editor(self) -> None:
        """
        Brings the capture panel back in front of the editor host.

        Returns:
            None
        """

        from src.platform import raise_qt_window

        self.capture_panel.show()
        self._apply_capture_taskbar_identity()
        raise_qt_window(self.capture_panel)

    def _check_for_updates_from_editor(self) -> None:
        """
        Opens the update check parented to the editor host window.

        Returns:
            None
        """

        from src.update_dialog import check_for_updates

        check_for_updates(self.editor_host)

    def _show_about_from_editor(self) -> None:
        """
        Shows the About dialog parented to the editor host window.

        Returns:
            None
        """

        from src.help_dialogs import show_about_dialog

        show_about_dialog(self.editor_host)

    def _show_manual_from_editor(self) -> None:
        """
        Shows the manual and current shortcuts from the editor host window.

        Returns:
            None
        """

        from src.help_dialogs import HOST_MANUAL_INTRO, show_manual_dialog

        show_manual_dialog(
            self.editor_host,
            HOST_MANUAL_INTRO,
            self.config.editor_shortcuts,
        )

    def _install_host_editor_shortcuts(self) -> None:
        """
        Installs tab/host File shortcuts on the editor window (application-wide).

        Returns:
            None
        """

        from PySide6.QtCore import Qt
        from PySide6.QtGui import QKeySequence, QShortcut

        from src.shortcuts import sequences_for_action

        overrides = self.config.editor_shortcuts
        bindings = {
            "new_canvas": (
                lambda: self.create_new_canvas_tab(self.editor_host),
            ),
            "new_tab": (self.create_empty_editor_tab,),
            "open_project": (self._open_project_from_editor_host,),
            "close_tab": (self._close_current_editor_tab,),
        }
        if not hasattr(self, "_host_shortcuts"):
            self._host_shortcuts = {}

        for action_id, callbacks in bindings.items():
            sequences = sequences_for_action(action_id, overrides)
            shortcut = self._host_shortcuts.get(action_id)
            if shortcut is None:
                shortcut = QShortcut(self.editor_host)
                shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
                for callback in callbacks:
                    shortcut.activated.connect(callback)
                self._host_shortcuts[action_id] = shortcut
            if sequences:
                shortcut.setKeys(sequences)
                shortcut.setEnabled(True)
            else:
                shortcut.setKeys([])
                shortcut.setEnabled(False)

        self._refresh_host_menu_shortcut_hints()

    def create_new_canvas_tab(self, parent=None) -> None:
        """
        Prompts for canvas size and opens one blank editor tab.

        Args:
            parent: Optional parent widget for the size dialog.

        Returns:
            None
        """

        from PySide6.QtWidgets import QDialog

        from src.new_canvas_dialog import NewCanvasDialog

        dialog = NewCanvasDialog(parent or self.capture_panel)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        selected_size = dialog.selected_size()
        if selected_size is None:
            return

        width, height = selected_size
        pixmap = self._build_blank_canvas_pixmap(width, height)
        editor = self._create_editor_tab(pixmap, f"New Canvas {width}×{height}")
        editor.canvas.set_blank_document(True)

    def create_empty_editor_tab(self) -> None:
        """
        Opens one empty editor tab using the default canvas size.

        Returns:
            None
        """

        from src.canvas_size import DEFAULT_CANVAS_HEIGHT, DEFAULT_CANVAS_WIDTH

        pixmap = self._build_blank_canvas_pixmap(
            DEFAULT_CANVAS_WIDTH,
            DEFAULT_CANVAS_HEIGHT,
        )
        tab_number = self.editor_tabs.count() + 1
        editor = self._create_editor_tab(
            pixmap,
            f"Tab {tab_number}",
        )
        editor.canvas.set_blank_document(True)

    def _build_blank_canvas_pixmap(self, width: int, height: int):
        """
        Creates one blank white canvas pixmap.

        Args:
            width: Canvas width in pixels.
            height: Canvas height in pixels.

        Returns:
            QPixmap: Blank canvas pixmap.
        """

        from PySide6.QtGui import QColor, QPixmap

        pixmap = QPixmap(width, height)
        pixmap.fill(QColor(255, 255, 255, 255))
        return pixmap

    def _show_editor_host(self) -> None:
        """
        Shows and focuses the editor host.

        Returns:
            None
        """

        from PySide6.QtCore import QTimer, Qt
        from src.platform import raise_qt_window

        self._sync_editor_host_view()
        self._apply_editor_taskbar_identity()
        self._ensure_editor_host_geometry()
        editor_was_visible = self.editor_host.isVisible()
        self.editor_host.show()
        if not editor_was_visible:
            self._requeue_capture_after_editor()
        if self.editor_host.isMinimized():
            # show() alone leaves a minimized window minimized.
            self.editor_host.setWindowState(
                self.editor_host.windowState() & ~Qt.WindowState.WindowMinimized
            )
        self.editor_host.raise_()
        self.editor_host.activateWindow()
        raise_qt_window(self.editor_host)
        # Native frame metrics (title bar) exist only after show on Windows.
        QTimer.singleShot(0, self._ensure_editor_host_geometry)

    def _requeue_capture_after_editor(self) -> None:
        """
        Keeps the blue Editor icon left of the red Capture icon in the taskbar.

        Linux taskbars order unpinned programs by the moment their first window
        appears. A Capture panel that was open before the Editor would stay on
        the left, so it is unmapped and mapped again to queue behind it.

        Returns:
            None
        """

        from src.paths import is_linux

        if not is_linux() or not self.capture_panel.isVisible():
            return
        self.capture_panel.hide()
        self.capture_panel.show()
        self._apply_capture_taskbar_identity()
        # Capture identity also switched the application icon; switch it back.
        self._apply_editor_taskbar_identity()

    def capture_region_from_tray(self) -> None:
        """
        Starts region capture directly from tray menu.

        Returns:
            None
        """

        from src.capture import CaptureMode, CaptureRequest

        request = CaptureRequest(
            mode=CaptureMode.REGION,
            delay_seconds=int(self.capture_panel.delay_slider.value()),
        )
        self.start_capture(request)

    def capture_window_from_tray(self) -> None:
        """
        Starts window-under-cursor capture directly from tray menu.

        Returns:
            None
        """

        from src.capture import CaptureMode, CaptureRequest

        request = CaptureRequest(
            mode=CaptureMode.WINDOW,
            delay_seconds=int(self.capture_panel.delay_slider.value()),
        )
        self.start_capture(request)

    def _on_editor_closed(self, editor: EditorWindow) -> None:
        """
        Removes closed editor from tracking list.

        Args:
            editor: Closed editor window.

        Returns:
            None
        """

        if self._is_quitting:
            return
        if editor in self.editors:
            self.editors.remove(editor)
        self._save_editor_session()
        try:
            tab_index = self.editor_tabs.indexOf(editor)
            if tab_index >= 0:
                self.editor_tabs.removeTab(tab_index)
            self._handle_empty_editor_tabs()
        except RuntimeError:
            return

    def _ensure_editor_host_geometry(self) -> None:
        """
        Ensures the editor host fits on the monitor where it will appear.

        Clamps width/height to the available screen work area and keeps the
        native window frame (title bar + borders) inside that area so minimize,
        maximize, and close stay reachable.

        Returns:
            None
        """

        from PySide6.QtGui import QGuiApplication
        from src.platform import clamp_window_size_to_available, fit_top_level_window_to_available

        screen = self.editor_host.screen()
        if screen is None:
            screen = QGuiApplication.primaryScreen()
        if screen is None:
            self.editor_host.resize(
                min(1240, self.editor_host.width() or 1240),
                min(860, self.editor_host.height() or 860),
            )
            return

        available = screen.availableGeometry()
        preferred_width = self.editor_host.width() if self.editor_host.width() > 0 else 1240
        preferred_height = self.editor_host.height() if self.editor_host.height() > 0 else 860
        # Reserve room for the native title bar / borders that appear after show().
        width, height = clamp_window_size_to_available(
            preferred_width,
            preferred_height,
            available.width(),
            available.height(),
            margin=48,
        )
        self.editor_host.resize(width, height)
        fit_top_level_window_to_available(self.editor_host)
    def _install_tab_close_buttons(self, editor) -> None:
        """
        Gives a capture-backed tab its pair of close buttons.

        A tab with a capture file can be closed two ways -- keeping the image in
        the project folder, or deleting it -- so it gets an X and a trash can
        side by side in place of the single default X. Tabs without a capture
        file keep the default button: there is no file to decide about.

        Args:
            editor: Editor tab widget, already added to the tab widget.

        Returns:
            None
        """

        if not str(getattr(editor, "_capture_file", "") or ""):
            return
        from PySide6.QtWidgets import QStyle, QTabBar

        from src.tab_close_buttons import TabClosePair

        tab_bar = self.editor_tabs.tabBar()
        index = self.editor_tabs.indexOf(editor)
        if index < 0:
            return
        position = QTabBar.ButtonPosition(
            tab_bar.style().styleHint(QStyle.StyleHint.SH_TabBar_CloseButtonPosition)
        )
        pair = TabClosePair(tab_bar)
        pair.keep_requested.connect(lambda: self._close_tab_of(editor, delete_capture=False))
        pair.delete_requested.connect(lambda: self._close_tab_of(editor, delete_capture=True))
        tab_bar.setTabButton(index, position, pair)
        pair.set_selected(self.editor_tabs.currentIndex() == index)
        self._track_close_button_selection(position)

    def _track_close_button_selection(self, position) -> None:
        """
        Keeps the close buttons' colours right for the selected tab.

        Connected once; later tabs reuse the connection.

        Args:
            position: Tab-bar side the buttons sit on.

        Returns:
            None
        """

        if getattr(self, "_close_buttons_tracked", False):
            return
        self._close_buttons_tracked = True
        from src.tab_close_buttons import TabClosePair

        def refresh(current: int) -> None:
            tab_bar = self.editor_tabs.tabBar()
            for index in range(tab_bar.count()):
                pair = tab_bar.tabButton(index, position)
                if isinstance(pair, TabClosePair):
                    pair.set_selected(index == current)

        self.editor_tabs.currentChanged.connect(refresh)

    def _close_tab_of(self, editor, *, delete_capture: bool) -> None:
        """
        Closes the tab showing an editor, keeping or deleting its capture file.

        Args:
            editor: Editor tab widget.
            delete_capture: True to delete the image from the project folder too.

        Returns:
            None
        """

        index = self.editor_tabs.indexOf(editor)
        if index >= 0:
            self._close_editor_tab_by_index(index, delete_capture=delete_capture)

    def _close_editor_tab_by_index(self, index: int, *, delete_capture: bool = False) -> None:
        """
        Closes one editor tab and disposes its resources.

        Args:
            index: Target tab index.
            delete_capture: True to delete the tab's capture file as well.
                Otherwise the file stays but is no longer brought back as a tab.

        Returns:
            None
        """

        tab_widget = self.editor_tabs.widget(index)
        if tab_widget is None:
            return
        if not self._is_quitting:
            try:
                if (
                    hasattr(tab_widget, "confirm_close_if_needed")
                    and not tab_widget.confirm_close_if_needed()
                ):
                    return
            except RuntimeError:
                return
            try:
                recovery_path = tab_widget.recovery_path()
            except (RuntimeError, AttributeError):
                recovery_path = ""
            if recovery_path:
                from src.session_recovery import delete_tab_recovery_data

                delete_tab_recovery_data(recovery_path)
            self._release_capture_file(tab_widget, delete=delete_capture)
        self.editor_tabs.removeTab(index)
        if tab_widget in self.editors:
            self.editors.remove(tab_widget)
        if tab_widget in self.video_editors:
            self.video_editors.remove(tab_widget)
        tab_widget.deleteLater()
        if not self._is_quitting:
            from src.session_recovery import clear_editor_session

            if self.editor_tabs.count() == 0:
                clear_editor_session()
            else:
                self._save_editor_session()
        self._handle_empty_editor_tabs()

    @staticmethod
    def _release_capture_file(tab_widget, *, delete: bool) -> None:
        """
        Lets go of a closed tab's capture file.

        Args:
            tab_widget: The closed tab.
            delete: True to delete the file, False to keep it.

        Returns:
            None
        """

        from src.capture_files import delete_capture, unregister_capture

        try:
            capture_file = str(getattr(tab_widget, "_capture_file", "") or "")
        except RuntimeError:
            return
        if not capture_file:
            return
        if delete:
            # A playing video holds its file open, and Windows will not delete
            # a file that is still open.
            release = getattr(tab_widget, "shutdown_playback", None)
            if callable(release):
                try:
                    release()
                except RuntimeError:
                    pass
            delete_capture(capture_file)
        else:
            unregister_capture(capture_file)

    def _close_current_editor_tab(self) -> None:
        """
        Closes the currently selected editor tab when available.

        Returns:
            None
        """

        current_index = self.editor_tabs.currentIndex()
        if current_index < 0:
            return
        self._close_editor_tab_by_index(current_index)

    def _open_project_from_editor_host(self) -> None:
        """
        Opens a project file picker from the editor host empty state.

        Returns:
            None
        """

        file_path, _ = self._QFileDialog.getOpenFileName(
            self.editor_host,
            "Open Project",
            "",
            f"{APP_NAME} Project (*{APP_FILE_EXTENSION});;Legacy Project (*.lshot *.json)",
        )
        if not file_path:
            return
        self._open_project_in_editor(file_path)

    def _sync_editor_host_view(self) -> None:
        """
        Switches editor host central view between tabs and empty-state panel.

        Returns:
            None
        """

        has_tabs = self.editor_tabs.count() > 0
        # Each tab draws its own menu bar inside the tab, so the host menu bar is
        # only shown while no tab can provide one.
        self._host_menu_bar.setVisible(not has_tabs)
        if has_tabs:
            self.editor_stack.setCurrentWidget(self.editor_tabs)
            return
        self.editor_stack.setCurrentWidget(self.editor_empty_state)

    def _handle_empty_editor_tabs(self) -> None:
        """
        Closes the whole editor when its last tab is gone.

        Returns:
            None
        """

        self._sync_editor_host_view()
        if self.editor_tabs.count() != 0:
            return
        self.editor_host.hide()
        self.capture_panel.show()
        self.capture_panel.raise_()
        self._apply_capture_taskbar_identity()

    def _on_editor_host_close(self) -> None:
        """
        Hides only the editor host and keeps the capture panel available.

        Returns:
            None
        """

        if self._is_quitting:
            return
        try:
            self._save_editor_session()
        except Exception as exc:
            print(f"Snappix: editor close save failed: {exc}", file=sys.stderr)
        self.editor_host.hide()
        self.capture_panel.show()
        self.capture_panel.raise_()
        self.capture_panel.activateWindow()
        self._apply_capture_taskbar_identity()

    def _on_capture_panel_close(self) -> None:
        """
        Hides only the capture panel and leaves open editors untouched.

        Returns:
            None
        """

        if self._is_quitting:
            return
        try:
            self._save_editor_session()
        except Exception as exc:
            print(f"Snappix: capture close save failed: {exc}", file=sys.stderr)
        # Silent on purpose: the tray icon is the way back, and a balloon on every
        # minimize is noise.
        self.capture_panel.hide()

    def _show_from_tray(self) -> None:
        """
        Restores the capture panel from the system tray.

        Returns:
            None
        """

        self.capture_panel.show()
        self.capture_panel.raise_()
        self.capture_panel.activateWindow()
        self._apply_capture_taskbar_identity()

    def _on_tray_activated(self, reason) -> None:
        """
        Restores app on tray icon activation.

        Args:
            reason: Activation reason from Qt.

        Returns:
            None
        """

        from PySide6.QtWidgets import QSystemTrayIcon

        if reason in {
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        }:
            self._show_from_tray()

    def quit_application(self) -> None:
        """
        Completely exits Snappix.

        Returns:
            None
        """

        self._is_quitting = True
        self._release_video_playback()
        if hasattr(self, "_measure_box_session"):
            self._measure_box_session.stop()
        self._save_editor_session()
        self._hotkey_manager.stop()
        self.capture_panel.set_minimize_to_tray_on_close(False)
        self.editor_host.set_minimize_to_tray_on_close(False)
        while self.editor_tabs.count() > 0:
            self._close_editor_tab_by_index(0)
        self.editor_host.close()
        self.capture_panel.close()
        self.tray_icon.hide()
        self.app.quit()

    def _release_video_playback(self) -> None:
        """
        Releases the audio device held by every open video tab.

        Done before anything else in the quit path: a video tab keeps a
        PulseAudio stream open through QMediaPlayer, and letting the process
        die with that stream still open produced an audible click on exit.

        Returns:
            None
        """

        for index in range(self.editor_tabs.count()):
            tab = self.editor_tabs.widget(index)
            release = getattr(tab, "shutdown_playback", None)
            if callable(release):
                try:
                    release()
                except RuntimeError:
                    continue

    def check_for_updates(self) -> None:
        """
        Opens the update check, reachable without any editor tab open.

        Returns:
            None
        """

        from src.update_dialog import check_for_updates

        check_for_updates(self.capture_panel)

    def show_about_dialog(self) -> None:
        """
        Shows About dialog with project and maintainer information.

        Returns:
            None
        """

        from src.version import version_label as app_version_label

        self._QMessageBox.information(
            None,
            f"About {APP_NAME}",
            (
                f"{APP_NAME} {app_version_label()}\n"
                "Capture screenshots, annotate visuals, blur sensitive data, run OCR, and export fast.\n\n"
                "Joachim Ruf\n"
                "Loresoft\n"
                "https://www.loresoft.de\n"
                f"{ABOUT_GITHUB}\n"
            ),
        )


def main() -> int:
    """
    Launches the Snappix desktop application.

    Returns:
        int: Process exit code.
    """

    from src.crash_log import install as install_crash_log

    install_crash_log()
    runtime_code = _ensure_qt_runtime()
    if runtime_code != 0:
        return runtime_code
    autostart_launch = "--autostart" in sys.argv[1:]
    cli_commands = {"capture", "pick-color", "export", "batch-export", "open"}
    if len(sys.argv) > 1 and sys.argv[1] in cli_commands:
        from src.cli import run_cli

        def launch_gui_with_project(project_path: str) -> int:
            return _launch_gui(startup_project_path=project_path)

        return run_cli(sys.argv[1:], launch_gui_with_project)
    from src.file_association import files_from_arguments

    return _launch_gui(
        autostart_launch=autostart_launch,
        startup_files=files_from_arguments(sys.argv[1:]),
    )


def _preload_editor_modules() -> None:
    """
    Imports the editor shortly after start, while nobody is waiting for it.

    Returns:
        None
    """

    from PySide6.QtCore import QTimer

    def load() -> None:
        import src.editor_window  # noqa: F401
        import src.media_import  # noqa: F401

    QTimer.singleShot(500, load)


def _launch_gui(
    startup_project_path: str = "",
    autostart_launch: bool = False,
    startup_files: Sequence[str] = (),
) -> int:
    """
    Starts the Qt GUI application.

    Args:
        startup_project_path: Optional project path to open at startup.
        autostart_launch: True when launched via ``--autostart`` from the OS
            boot/login autostart entry -- the Capture panel and Editor stay
            closed and only the system tray icon is shown.
        startup_files: Image files to open, when launched as a viewer.

    Returns:
        int: Process exit code.
    """

    if not _acquire_single_instance_lock():
        # Exiting quietly here is what made a second click look like a failure
        # to start: the message lands in a terminal nobody is watching, and the
        # window that is already open may sit on another screen or in the tray.
        if _signal_running_instance(startup_files):
            print("Snappix is already running; brought it to the front.")
        else:
            print("Snappix is already running.")
        return 0
    from src.paths import is_linux, is_windows
    from src.platform import set_windows_app_user_model_id

    if is_windows():
        # Before QApplication: otherwise the taskbar keeps the python.exe icon.
        set_windows_app_user_model_id("Snappix.Capture")
    if is_linux():
        _ensure_desktop_launcher()

    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    if is_linux():
        QGuiApplication.setDesktopFileName("snappix")
    from src.crash_log import install_qt_message_handler

    # After QApplication exists: Qt's "C++ object already deleted" warning
    # is usually the last thing printed before this class of crash.
    install_qt_message_handler()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    from src.drag_export import cleanup_session_export_dir
    from src.i18n_widgets import install_translation_filter

    # Installed before any window exists: the filter translates each window when
    # it is first shown, which also covers dialogs created later on demand.
    translation_filter = install_translation_filter(app)
    capture_icon = _build_capture_icon()
    app.setWindowIcon(capture_icon)
    if is_linux() and not autostart_launch:
        _maybe_prompt_desktop_shortcut()
    controller = AppController(
        app,
        startup_project_path=startup_project_path,
        autostart_launch=autostart_launch,
        startup_files=startup_files,
    )
    controller._translation_filter = translation_filter
    # Kept on the controller so it lives as long as the application does.
    controller._instance_server = _start_instance_server(controller)
    app.aboutToQuit.connect(controller._save_editor_session)
    app.aboutToQuit.connect(cleanup_session_export_dir)
    controller.show()
    _preload_editor_modules()
    return app.exec()


def _bootstrap_then_reexec(project_root: Path) -> None:
    """
    Runs dependency bootstrap then re-executes into the managed ``.venv``.

    Used when the host Python is too old (or incomplete) but network bootstrap
    can still provision CPython 3.12 via uv.

    Args:
        project_root: Project root folder.

    Returns:
        None
    """

    try:
        from src.install_progress_gui import run_installer_with_progress_gui

        install_code = run_installer_with_progress_gui()
    except Exception:
        import install_dependencies as installer

        install_code = installer.bootstrap(project_root)

    if install_code != 0:
        print("Snappix setup failed while provisioning the managed runtime.", file=sys.stderr)
        raise SystemExit(install_code)

    venv_python = _resolve_venv_python(project_root)
    if not venv_python.exists():
        print("Snappix setup failed: .venv interpreter missing after installation.", file=sys.stderr)
        raise SystemExit(1)

    _reexec_with_python(venv_python, project_root)


def _ensure_supported_runtime(project_root: Path) -> None:
    """
    Ensures the process is running on a supported Python (via ``.venv`` if needed).

    Host interpreters below 3.11 are allowed only long enough to bootstrap the
    managed runtime; afterward the process re-execs into ``.venv``.

    Args:
        project_root: Project root folder.

    Returns:
        None
    """

    from src.py_compat import is_supported_python

    if is_supported_python() or _is_frozen():
        return
    _bootstrap_then_reexec(project_root)


def _require_supported_python() -> None:
    """
    Exits with a clear message when the active interpreter is below Python 3.11.

    Returns:
        None
    """

    from src.py_compat import is_supported_python, unsupported_python_message

    if is_supported_python():
        return
    message = unsupported_python_message()
    print(message, file=sys.stderr)
    try:
        import tkinter
        from tkinter import messagebox

        root = tkinter.Tk()
        root.withdraw()
        messagebox.showerror("Snappix", message)
        root.destroy()
    except Exception:
        pass
    raise SystemExit(1)


def _print_version() -> int:
    """
    Prints the full version label for ``--version``.

    Needs nothing but the standard library, so it answers before any GUI toolkit
    is loaded -- ``build-exe.py`` checks a fresh, headless build with it.

    Returns:
        int: Exit code 0.
    """

    from src.version import version_label

    print(f"{APP_NAME} {version_label()}")
    return 0


def _point_launchers_at_executable() -> None:
    """
    Rewrites the existing desktop shortcut and autostart entry for this file.

    Called once after an executable update, so neither keeps starting the
    previous file, which is deleted right after.

    Returns:
        None
    """

    from src.paths import default_autostart_path, is_linux

    if is_linux() and (_user_desktop_dir() / "Snappix.desktop").exists():
        _install_desktop_shortcut()
    manager = AutostartManager(default_autostart_path())
    if manager.is_enabled():
        manager.enable(_autostart_login_exec_command(), APP_NAME, str(_icon_path()))


def _start_frozen() -> int | None:
    """
    Prepares a start of the single-file executable.

    There is no venv to create and nothing to re-exec into. Child processes get
    the system's libraries instead of the unpacked ones, and a finished update
    is completed. ``--install-ffmpeg`` and ``--install-ocr`` do what
    ``install.bat`` does for a checkout: install the tool for this Windows
    account, into the user data directory.

    Returns:
        int | None: Exit code when the run ends here, else None to start the app.
    """

    from src import paths, updater

    paths.use_system_environment_for_children()
    updater.finish_executable_update(_point_launchers_at_executable)
    if "--install-ffmpeg" in sys.argv[1:]:
        from install_dependencies import install_ffmpeg_for_current_user

        return install_ffmpeg_for_current_user(_project_root())
    if "--install-ocr" in sys.argv[1:]:
        from install_dependencies import install_ocr_for_current_user

        return install_ocr_for_current_user(_project_root())
    return None


if __name__ == "__main__":
    if "--version" in sys.argv[1:]:
        raise SystemExit(_print_version())
    if _is_frozen():
        _frozen_code = _start_frozen()
        raise SystemExit(main() if _frozen_code is None else _frozen_code)
    _project = _project_root()
    _reexec_into_venv_if_available(_project)
    _ensure_supported_runtime(_project)
    _require_supported_python()
    raise SystemExit(main())


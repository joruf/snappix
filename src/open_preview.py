"""
The picture shown at once while its editor tab is still being built.

Building the editor takes a few hundred milliseconds. This page stands in for
it: tabs, menu titles, an empty toolbar area, the picture fitted into the
canvas area and a busy indicator in the status line.
"""

from __future__ import annotations

from collections.abc import Sequence

from PySide6.QtCore import QEventLoop, QSize, Qt
from PySide6.QtGui import QImage, QImageIOHandler, QImageReader, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QMenuBar,
    QProgressBar,
    QSizePolicy,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from src.i18n import translate
from src.theme import get_theme_colors

# Height of the toolbar area when no editor exists yet to take it from.
DEFAULT_TOOLBAR_HEIGHT = 214
# German labels are longer, so the toolbar wraps into one more row.
GERMAN_TOOLBAR_HEIGHT = 268
# Space beside the canvas (element list), so the picture does not move later.
CANVAS_LEFT_MARGIN = 4
CANVAS_RIGHT_MARGIN = 194


def read_scaled_image(path: str, bounds: QSize) -> QImage:
    """
    Decodes a picture no larger than the given area, upright.

    Decoding a JPEG at reduced size is several times faster than in full.

    Args:
        path: Image file path.
        bounds: Largest size to return; smaller pictures are not enlarged.

    Returns:
        QImage: Decoded image, null when the file cannot be read.
    """

    reader = QImageReader(path)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isValid():
        # The scaled size applies before the camera rotation does.
        turned = reader.transformation() & QImageIOHandler.Transformation.TransformationRotate90
        limit = bounds.transposed() if turned.value else bounds
        if size.width() > limit.width() or size.height() > limit.height():
            reader.setScaledSize(size.scaled(limit, Qt.AspectRatioMode.KeepAspectRatio))
    return reader.read()


class OpenPreview(QWidget):
    """
    Stand-in page for an editor tab that is about to be built.
    """

    def __init__(
        self,
        titles: Sequence[str],
        image: QImage,
        toolbar_height: int = DEFAULT_TOOLBAR_HEIGHT,
        parent: QWidget | None = None,
    ) -> None:
        """
        Builds the page.

        Args:
            titles: Tab titles; the last one is the file being opened.
            image: Scaled picture.
            toolbar_height: Space to keep free for the toolbars.
            parent: Parent widget.
        """

        super().__init__(parent)
        self.painted = False

        tabs = QTabBar(self)
        tabs.setExpanding(False)
        for title in titles:
            tabs.addTab(title)
        tabs.setCurrentIndex(tabs.count() - 1)

        menu = QMenuBar(self)
        menu.setNativeMenuBar(False)
        for title in ("File", "Edit", "View", "Help"):
            menu.addMenu(translate(title))

        picture = QLabel(self)
        picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Ignored: the picture must not decide how large the window is.
        picture.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        picture.setPixmap(QPixmap.fromImage(image))
        # The theme boxes labels; this one is the canvas, in the canvas colour.
        picture.setStyleSheet(
            f"background: {get_theme_colors().editor_workspace}; border: none; border-radius: 0; padding: 0;"
        )
        self.picture = picture

        status = QHBoxLayout()
        status.setContentsMargins(8, 4, 8, 6)
        self.status_label = QLabel(translate("Loading editor…"), self)
        self.status_label.setStyleSheet("background: transparent; border: none; padding: 0;")
        status.addWidget(self.status_label)
        status.addStretch(1)
        progress = QProgressBar(self)
        progress.setRange(0, 0)
        progress.setTextVisible(False)
        progress.setFixedSize(220, 8)
        status.addWidget(progress)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(tabs)
        layout.addWidget(menu)
        layout.addSpacing(toolbar_height)
        canvas_row = QHBoxLayout()
        canvas_row.setContentsMargins(CANVAS_LEFT_MARGIN, 0, CANVAS_RIGHT_MARGIN, 0)
        canvas_row.addWidget(picture)
        layout.addLayout(canvas_row, 1)
        layout.addLayout(status)

    def paintEvent(self, event) -> None:
        """
        Remembers that the page reached the screen.

        Args:
            event: Paint event.

        Returns:
            None
        """

        super().paintEvent(event)
        self.painted = True

    def wait_until_painted(self, timeout_ms: int = 150) -> None:
        """
        Processes events until the page is on screen, so it shows during the build.

        Input and incoming connections stay queued: nothing may start a second
        open in the middle of this one.

        Args:
            timeout_ms: Give up after this long.

        Returns:
            None
        """

        from PySide6.QtCore import QElapsedTimer

        flags = (
            QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents
            | QEventLoop.ProcessEventsFlag.ExcludeSocketNotifiers
        )
        timer = QElapsedTimer()
        timer.start()
        while not self.painted and timer.elapsed() < timeout_ms:
            QApplication.processEvents(flags, 10)
        QApplication.processEvents(flags)

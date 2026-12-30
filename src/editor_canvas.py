"""
Editable screenshot canvas for Snappix.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

import requests
from PySide6.QtCore import (
    QElapsedTimer,
    QPoint,
    QPointF,
    QRect,
    QRectF,
    QSizeF,
    Qt,
    QTimer,
    Signal,
    QLineF,
    QUrl,
)
from PySide6.QtGui import (
    QAction,
    QBrush,
    QColor,
    QContextMenuEvent,
    QCursor,
    QFont,
    QGuiApplication,
    QImage,
    QKeySequence,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPainterPathStroker,
    QPen,
    QPixmap,
    QTransform,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QGraphicsEllipseItem,
    QGraphicsItem,
    QGraphicsLineItem,
    QGraphicsPathItem,
    QGraphicsPixmapItem,
    QGraphicsRectItem,
    QGraphicsScene,
    QGraphicsTextItem,
    QGraphicsView,
    QLabel,
    QMenu,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from src.annotation_items import (
    ArrowItem,
    DoubleArrowItem,
    ITEM_ROLE_ID,
    ITEM_ROLE_LOCKED,
    ITEM_ROLE_TRANSFORM,
    ITEM_ROLE_TYPE,
    STROKE_STYLE_DASH,
    STROKE_STYLE_DASH_DOT,
    STROKE_STYLE_DOT,
    STROKE_STYLE_SOLID,
    StrokeLineItem,
    StyleState,
    add_annotation_to_scene,
    annotation_from_item,
    apply_item_transform,
    refresh_item_transform,
    color_to_list,
    configure_graphics_item,
    create_pen,
    create_stroke_pen,
    pen_stroke_width,
    merge_transform_into_payload,
    normalize_stroke_style,
    transform_payload_from_item,
)
from src.annotation_items import _stroke_style_from_pen as stroke_style_from_pen
from src.annotation_shapes import (
    StepBadgeItem,
    StyledTextItem,
    TEXT_STYLE_BOX,
    TEXT_STYLE_BUBBLE,
    TEXT_STYLE_PLAIN,
    apply_text_item_font,
)
from src.annotation_style_apply import apply_style_to_annotation_item
from src.freehand import FREEHAND_MIN_POINT_DISTANCE, should_append_point
from src.crash_log import breadcrumb
from src.shape_items import (
    PATH_SHAPE_KINDS,
    SHAPE_LINE_TYPES,
    SHAPE_POLY_TYPES,
    SHAPE_RADIUS_TYPES,
    SHAPE_RECT_TYPES,
    STAMP_MARK_TYPES,
    PathShapeItem,
    PolyPathItem,
    SpotlightItem,
)
from src.brush_paint import paint_soft_brush_segment
from src.crop_item import CropSelectionItem
from src.geometry_utils import union_rect
from src.image_effects import pixelate_qimage_region
from src.media_import import SUPPORTED_IMAGE_SUFFIXES as _CLIPBOARD_IMAGE_SUFFIXES
from src.models import AnnotationModel
from src.ocr import extract_text_from_png_bytes, format_ocr_copied_status
from src.pixel_selection import (
    build_selection_overlay_pixmap,
    build_wand_mask_image,
    document_point_to_image,
    ellipse_selection_path,
    mask_has_selection,
    paint_mask_on_image,
    paint_path_on_image,
    path_from_mask_bounds,
    polygon_selection_path,
    rasterize_path_to_mask,
    rect_selection_path,
    region_from_mask,
    unite_masks,
)
from src.platform import has_tesseract
from src.resize_overlay import ResizeOverlayMixin, rect_or_line_geometry_rect
from src.scroll_capture import pixmap_to_png_bytes
from src.storage import base64_png_to_pixmap, pixmap_to_base64_png
from src.theme import (
    THEME_LIGHT,
    THEME_SEPIA,
    current_theme_name,
    get_editor_accent_colors,
    get_theme_colors,
    normalize_theme_name,
)
from src.zoomable_canvas import ZoomableCanvasMixin

_WORKSPACE_MARGIN_MIN = 96.0
_WORKSPACE_MARGIN_RATIO = 0.15
_DOCUMENT_SHADOW_OFFSET = 4.0
_DOCUMENT_MATTE_COLOR = "#ffffff"
_CANVAS_CLIPBOARD_MIME = "application/x-snappix-canvas"
_ANNOTATIONS_CLIPBOARD_MIME = "application/x-snappix-annotations"


class Tool:
    """
    Defines all available editor tools.
    """

    SELECT = "select"
    RECT = "rect"
    ELLIPSE = "ellipse"
    TRIANGLE = "triangle"
    ROUND_RECT = "round_rect"
    STAR = "star"
    HIGHLIGHT = "highlight"
    SPOTLIGHT = "spotlight"
    CROSS = "cross"
    CHECKMARK = "checkmark"
    LINE = "line"
    ARROW = "arrow"
    DOUBLE_ARROW = "double_arrow"
    POLYLINE = "polyline"
    FREEHAND = "freehand"
    POLYGON = "polygon"
    BENT_ARROW = "bent_arrow"
    CALLOUT = "callout"
    TEXT = "text"
    CROP = "crop"
    FILL_BG = "fill_bg"
    BLUR = "blur"
    STEP = "step"
    OCR = "ocr"
    SELECT_RECT = "select_rect"
    SELECT_ELLIPSE = "select_ellipse"
    SELECT_PATH = "select_path"
    MAGIC_WAND = "magic_wand"
    BRUSH = "brush"
    ERASER = "eraser"
    BUCKET = "bucket"
    EYEDROPPER = "eyedropper"


# Drag-to-create tools that share rectangle or line preview interaction.
DRAG_RECT_TOOLS = frozenset(
    {
        Tool.RECT,
        Tool.ELLIPSE,
        Tool.TRIANGLE,
        Tool.STAR,
        Tool.SPOTLIGHT,
        Tool.CROSS,
        Tool.CHECKMARK,
    }
)
DRAG_LINE_TOOLS = frozenset({Tool.LINE, Tool.ARROW, Tool.DOUBLE_ARROW})
POLY_DRAW_TOOLS = frozenset({Tool.POLYLINE, Tool.POLYGON, Tool.BENT_ARROW})

# How strongly the area outside the crop frame is dimmed. Strong enough that the
# kept area reads as the picture and the rest as discarded, light enough that
# what is being cut away stays recognizable.
CROP_SHADE_ALPHA = 165

# What the background is called in the element list. It is not a scene item like
# the others, but it has to be listed and choosable all the same.
BACKGROUND_ELEMENT_NAME = "Background"
BACKGROUND_ELEMENT_ID = "__background__"

# Shown when the chosen element has no pixels of its own. Refusing beats quietly
# painting somewhere else, which is the confusion the target is meant to end.
UNPAINTABLE_TARGET_MESSAGE = (
    "This element has no pixels of its own. Select the background or a picture, "
    "then try again."
)
DRAG_SHAPE_TOOLS = DRAG_RECT_TOOLS | DRAG_LINE_TOOLS


ERASE_MODE_TRANSPARENT = "transparent"
ERASE_MODE_FILL = "fill"


class EditorCanvas(ZoomableCanvasMixin, ResizeOverlayMixin, QGraphicsView):
    """
    Interactive graphics canvas for screenshot annotations.
    """

    content_changed = Signal()
    zoom_changed = Signal(float)
    selection_style_changed = Signal(dict)
    crop_selection_changed = Signal(bool)
    crop_applied = Signal()
    status_message = Signal(str)
    tool_lock_escape_requested = Signal()
    navigate_requested = Signal(int)

    def __init__(self) -> None:
        """
        Initializes the canvas view and graphics scene.
        """

        super().__init__()
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing
            | QPainter.RenderHint.SmoothPixmapTransform
            | QPainter.RenderHint.TextAntialiasing
        )
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.setAlignment(
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter
        )
        self.setFrameShape(QGraphicsView.Shape.NoFrame)

        self._document_rect = QRectF()
        self._base_content_origin = QPointF(0.0, 0.0)
        self._base_content_size = QSizeF(0.0, 0.0)
        self._fitting_document = False
        self._auto_crop_on_shrink = True
        from src.config import DEFAULT_RESIZE_HANDLE_POSITION, DEFAULT_RESIZE_HANDLE_SIZE

        self._resize_handle_size = float(DEFAULT_RESIZE_HANDLE_SIZE)
        self._resize_handle_position = DEFAULT_RESIZE_HANDLE_POSITION
        self._copy_feedback_item: QGraphicsRectItem | None = None
        self._copy_feedback_timer = QTimer(self)
        self._copy_feedback_timer.setInterval(40)
        self._copy_feedback_timer.timeout.connect(self._on_copy_feedback_tick)
        self._copy_feedback_dash_offset = 0.0
        self._copy_feedback_ticks = 0
        self._workspace_item = QGraphicsRectItem()
        self._workspace_item.setZValue(-2000)
        self._workspace_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        self._workspace_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self._document_shadow_item = QGraphicsRectItem()
        self._document_shadow_item.setZValue(-1002)
        self._document_shadow_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        self._document_shadow_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self._document_matte_item = QGraphicsRectItem()
        self._document_matte_item.setZValue(-1001)
        self._document_matte_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        self._document_matte_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self._scene.addItem(self._workspace_item)
        self._scene.addItem(self._document_shadow_item)
        self._scene.addItem(self._document_matte_item)
        self.refresh_workspace_theme()

        self._tool = Tool.SELECT
        from src.draw_style_defaults import create_default_style_state

        self._style = create_default_style_state()
        self._rect_corner_radius = 0.0
        self._paste_cascade_key: tuple[int, int, int] | None = None
        self._paste_cascade_count = 0
        # Off by default: the halo is a deliberate choice for busy backgrounds,
        # not something every annotation should carry.
        self._annotation_halo = False
        self._zoom_factor = 1.0
        self.enable_pinch_zoom()
        self._initial_view_pending = False
        self._last_action_label = "Edit"
        self._start_scene_pos = QPointF()
        self._preview_item: QGraphicsItem | None = None
        self._crop_item: CropSelectionItem | None = None
        self._crop_aspect_ratio: float | None = None
        self._brush_target_item = None
        self._brush_document_to_target: QTransform | None = None
        self._crop_shade_item: QGraphicsPathItem | None = None
        self._resize_overlay_item: CropSelectionItem | None = None
        self._resize_overlay_target: QGraphicsItem | None = None
        self._updating_resize_overlay = False
        self._grid_visible = False
        self._snap_enabled = False
        self._grid_size = 16
        self._blur_block_size = 16
        self._next_step_number = 1
        self._step_counter_overridden = False
        self._alignment_threshold = 8.0
        self._alignment_guides: list[QLineF] = []
        self._alignment_labels: list[tuple[str, QPointF]] = []
        self._blank_document = False
        self._pixel_selection_path = QPainterPath()
        self._pixel_selection_mask: QImage | None = None
        self._pixel_selection_item: QGraphicsPixmapItem | None = None
        self._pixel_selection_outline: QGraphicsPathItem | None = None
        self._path_selection_points: list[QPointF] = []
        self._poly_draw_points: list[QPointF] = []
        self._poly_preview_item: PolyPathItem | None = None
        self._path_preview_item: QGraphicsPathItem | None = None
        self._path_selection_add = False
        self._erase_mode = ERASE_MODE_TRANSPARENT
        self._wand_tolerance = 32
        self._wand_contiguous = True
        self._brush_painting = False
        self._brush_last_pos: QPointF | None = None
        self._brush_stroke_dirty = False
        self._brush_hardness = 80.0
        self._brush_erase_mode = False
        self._brush_paint_image: QImage | None = None
        self._brush_clip_region = None
        self._brush_image_origin = QPointF(0.0, 0.0)
        self._brush_image_ratio = 1.0
        self._brush_pixmap_sync_timer = QElapsedTimer()
        self._eyedropper_target = "stroke"
        self._last_ocr_copied_text = ""

        self._background_item = QGraphicsPixmapItem()
        self._background_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        self._background_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self._background_item.setZValue(-1000)
        self._scene.addItem(self._background_item)

        self._scene.selectionChanged.connect(self._on_selection_changed)

    def set_blank_document(self, enabled: bool) -> None:
        """
        Marks the document as an empty canvas awaiting its first pasted image.

        Args:
            enabled: True when the canvas is blank and should resize on first paste.

        Returns:
            None
        """

        self._blank_document = bool(enabled)

    def is_blank_document(self) -> bool:
        """
        Returns whether the canvas should adopt pasted image dimensions.

        Returns:
            bool: True for an unused blank canvas tab.
        """

        return self._blank_document

    def document_rect(self) -> QRectF:
        """
        Returns the drawable document bounds in scene coordinates.

        Returns:
            QRectF: Document rectangle (0, 0, width, height).
        """

        return QRectF(self._document_rect)

    def refresh_workspace_theme(self, theme_name: str | None = None) -> None:
        """
        Updates pasteboard and document frame colors for the active theme.

        Args:
            theme_name: Optional theme identifier; uses current theme when omitted.

        Returns:
            None
        """

        colors = get_theme_colors(theme_name)
        resolved_theme = normalize_theme_name(theme_name or current_theme_name())
        workspace_color = QColor(colors.editor_workspace)
        border_color = QColor(colors.editor_document_border)
        shadow_alpha = 65 if resolved_theme in {THEME_LIGHT, THEME_SEPIA} else 85
        shadow_color = QColor(0, 0, 0, shadow_alpha)

        self.setBackgroundBrush(QBrush(workspace_color))
        self._workspace_item.setBrush(workspace_color)
        self._workspace_item.setPen(QPen(Qt.PenStyle.NoPen))
        self._document_matte_item.setBrush(self._checkerboard_brush())
        self._document_matte_item.setPen(QPen(border_color, 1.0))
        self._document_shadow_item.setBrush(shadow_color)
        self._document_shadow_item.setPen(QPen(Qt.PenStyle.NoPen))
        self.viewport().update()

    def _checkerboard_brush(self) -> QBrush:
        """
        Builds a subtle checkerboard brush for transparent document areas.

        Returns:
            QBrush: Tiled checkerboard brush.
        """

        tile = QPixmap(16, 16)
        tile.fill(QColor("#ffffff"))
        painter = QPainter(tile)
        painter.fillRect(0, 0, 8, 8, QColor("#d0d0d0"))
        painter.fillRect(8, 8, 8, 8, QColor("#d0d0d0"))
        painter.end()
        return QBrush(tile)

    def _workspace_chrome_items(self) -> frozenset[QGraphicsItem]:
        """
        Returns scene items that form the editor pasteboard chrome.

        Returns:
            frozenset[QGraphicsItem]: Non-annotation workspace items.
        """

        return frozenset(
            {
                self._workspace_item,
                self._document_shadow_item,
                self._document_matte_item,
                self._background_item,
            }
        )

    def _non_annotation_scene_items(self) -> frozenset[QGraphicsItem]:
        """
        Returns scene items that must not be treated as user annotations.

        Returns:
            frozenset[QGraphicsItem]: Chrome and transient editor items.
        """

        blocked = set(self._workspace_chrome_items())
        if self._crop_item is not None:
            blocked.add(self._crop_item)
        if self._crop_shade_item is not None:
            blocked.add(self._crop_shade_item)
        if self._resize_overlay_item is not None:
            blocked.add(self._resize_overlay_item)
        if self._copy_feedback_item is not None:
            blocked.add(self._copy_feedback_item)
        if self._pixel_selection_item is not None:
            blocked.add(self._pixel_selection_item)
        if self._pixel_selection_outline is not None:
            blocked.add(self._pixel_selection_outline)
        if self._path_preview_item is not None:
            blocked.add(self._path_preview_item)
        return frozenset(blocked)

    def _compute_workspace_margin(self, width: float, height: float) -> float:
        """
        Computes pasteboard padding around the document.

        Args:
            width: Document width in pixels.
            height: Document height in pixels.

        Returns:
            float: Workspace margin in scene units.
        """

        if width < 1.0 or height < 1.0:
            return _WORKSPACE_MARGIN_MIN
        return max(_WORKSPACE_MARGIN_MIN, min(width, height) * _WORKSPACE_MARGIN_RATIO)

    def _update_workspace_layout(self) -> None:
        """
        Expands the scene pasteboard and positions document chrome items.

        Returns:
            None
        """

        document_rect = self.document_rect()
        if document_rect.width() < 1.0 or document_rect.height() < 1.0:
            self._workspace_item.setVisible(False)
            self._document_shadow_item.setVisible(False)
            self._document_matte_item.setVisible(False)
            self._scene.setSceneRect(QRectF())
            return

        margin = self._compute_workspace_margin(document_rect.width(), document_rect.height())
        workspace_rect = document_rect.adjusted(-margin, -margin, margin, margin)
        self._scene.setSceneRect(workspace_rect)
        self._workspace_item.setRect(workspace_rect)
        self._workspace_item.setVisible(True)
        shadow_rect = document_rect.translated(
            _DOCUMENT_SHADOW_OFFSET,
            _DOCUMENT_SHADOW_OFFSET,
        )
        self._document_shadow_item.setRect(shadow_rect)
        self._document_shadow_item.setVisible(True)
        self._document_matte_item.setRect(document_rect)
        self._document_matte_item.setVisible(True)

    #: True for a tab showing an image file: larger than the view means fitted.
    fit_large_images = False
    _fitted_scale: float | None = None

    def screenshot(self) -> QPixmap:
        """
        Returns the current screenshot pixmap.

        Returns:
            QPixmap: Screenshot pixmap.
        """

        return self._background_item.pixmap()

    def set_screenshot(self, pixmap: QPixmap) -> None:
        """
        Sets the screenshot pixmap used as canvas background.

        Args:
            pixmap: New screenshot image.

        Returns:
            None
        """

        self._background_item.setPixmap(pixmap)
        self._background_item.setPos(0, 0)
        self._document_rect = QRectF(pixmap.rect())
        self._reset_base_content_to_document()
        self._update_workspace_layout()
        self._initial_view_pending = True
        QTimer.singleShot(0, self._apply_initial_screenshot_view)
        if not self._selected_annotation_items():
            self._refresh_selection_info()

    def _set_screenshot_without_view_reset(
        self,
        pixmap: QPixmap,
        *,
        reset_base_content: bool = False,
    ) -> None:
        """
        Replaces screenshot pixels without changing current zoom view state.

        Args:
            pixmap: New screenshot image.
            reset_base_content: True to reset intrinsic screenshot bounds to full image.

        Returns:
            None
        """

        self._background_item.setPixmap(pixmap)
        self._background_item.setPos(0, 0)
        self._document_rect = QRectF(pixmap.rect())
        if reset_base_content:
            self._reset_base_content_to_document()
        self._update_workspace_layout()

    def _reset_base_content_to_document(self) -> None:
        """
        Resets intrinsic screenshot bounds to the current document rectangle.

        Returns:
            None
        """

        self._base_content_origin = QPointF(self._document_rect.topLeft())
        self._base_content_size = QSizeF(self._document_rect.size())

    def _base_content_rect(self) -> QRectF:
        """
        Returns the intrinsic screenshot rectangle in scene coordinates.

        Returns:
            QRectF: Base screenshot bounds used for auto-crop shrink.
        """

        if self._base_content_size.width() <= 0.0 or self._base_content_size.height() <= 0.0:
            return QRectF(self.document_rect())
        return QRectF(self._base_content_origin, self._base_content_size)

    def base_content_payload(self) -> dict[str, float]:
        """
        Serializes intrinsic screenshot bounds for history snapshots.

        Returns:
            dict[str, float]: Origin and size of the base screenshot area.
        """

        rect = self._base_content_rect()
        return {
            "x": float(rect.x()),
            "y": float(rect.y()),
            "width": float(rect.width()),
            "height": float(rect.height()),
        }

    def restore_base_content_payload(self, payload: dict[str, Any] | None) -> None:
        """
        Restores intrinsic screenshot bounds from a history snapshot.

        Args:
            payload: Serialized base-content rectangle, or None to reset.

        Returns:
            None
        """

        if not isinstance(payload, dict):
            self._reset_base_content_to_document()
            return
        width = float(payload.get("width", 0.0) or 0.0)
        height = float(payload.get("height", 0.0) or 0.0)
        if width <= 0.0 or height <= 0.0:
            self._reset_base_content_to_document()
            return
        self._base_content_origin = QPointF(
            float(payload.get("x", 0.0) or 0.0),
            float(payload.get("y", 0.0) or 0.0),
        )
        self._base_content_size = QSizeF(width, height)

    def resizeEvent(self, event) -> None:
        """
        Applies pending initial screenshot scaling after viewport resize.

        Args:
            event: Qt resize event.

        Returns:
            None
        """

        super().resizeEvent(event)
        if self._initial_view_pending:
            self._apply_initial_screenshot_view()
        elif self._fitted_scale is not None:
            # Follow the window while nobody has zoomed by hand.
            if abs(self.transform().m11() - self._fitted_scale) < 1e-9:
                self._fit_whole_image()
            else:
                self._fitted_scale = None

    def _fit_whole_image(self) -> None:
        """
        Shows the whole picture, scaled down when needed but never enlarged.

        Returns:
            None
        """

        rect = QRectF(self.screenshot().rect())
        viewport = self.viewport().size()
        self.resetTransform()
        if rect.width() > viewport.width() or rect.height() > viewport.height():
            self.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)
        self._fitted_scale = self.transform().m11()
        self._zoom_factor = self._fitted_scale
        self.zoom_changed.emit(self._zoom_factor)

    def _apply_initial_screenshot_view(self) -> None:
        """
        Shows a screenshot at its original size, from its top-left corner.

        A screenshot taken to be looked at pixel for pixel must not come up
        scaled down; a large one scrolls instead. Fitting stays one click away
        in the zoom controls.

        Returns:
            None
        """

        from shiboken6 import isValid

        # Deferred via QTimer.singleShot(0); skip if the canvas was closed first.
        if not isValid(self):
            return

        screenshot = self.screenshot()
        if screenshot.isNull():
            self._initial_view_pending = False
            self._zoom_factor = 1.0
            self.zoom_changed.emit(self._zoom_factor)
            return

        viewport = self.viewport()
        if viewport is None or not isValid(viewport):
            return
        viewport_width = viewport.width()
        viewport_height = viewport.height()
        if viewport_width <= 1 or viewport_height <= 1:
            return

        self.resetTransform()
        screenshot_rect = QRectF(screenshot.rect())
        too_large = (
            screenshot_rect.width() > viewport_width
            or screenshot_rect.height() > viewport_height
        )
        if self.fit_large_images:
            # A picture opened from a file is looked at as a whole.
            self._fit_whole_image()
            self._initial_view_pending = False
            return
        if too_large:
            self.ensureVisible(
                screenshot_rect.left(),
                screenshot_rect.top(),
                1,
                1,
            )
        self._zoom_factor = 1.0
        self._initial_view_pending = False
        self.zoom_changed.emit(self._zoom_factor)

    def style_state(self) -> StyleState:
        """
        Returns the active draw style used for new annotations.

        Returns:
            StyleState: Current style state.
        """

        return self._style

    def set_tool(self, tool: str) -> None:
        """
        Activates a drawing tool.

        Args:
            tool: Tool identifier.

        Returns:
            None
        """

        if self._tool == Tool.CROP and tool != Tool.CROP:
            self.cancel_crop()
        if self._tool in POLY_DRAW_TOOLS and tool not in POLY_DRAW_TOOLS:
            self._cancel_poly_draw()
        if self._brush_painting:
            self._finish_brush_stroke(commit=self._brush_stroke_dirty)
        self._tool = tool
        QApplication.restoreOverrideCursor()
        self._apply_tool_cursor(tool)
        self._alignment_guides.clear()
        self._alignment_labels.clear()
        self.viewport().update()
        if tool == Tool.SELECT:
            self.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        else:
            self.setDragMode(QGraphicsView.DragMode.NoDrag)
        # Rubber-band poly/path previews need hover moves between clicks.
        self.setMouseTracking(tool in POLY_DRAW_TOOLS or tool == Tool.SELECT_PATH)
        if tool == Tool.CROP and not self.has_pending_crop():
            self._create_default_crop_selection()

    def consume_last_action_label(self) -> str:
        """
        Returns and resets the last recorded canvas action label.

        Returns:
            str: Action label used for history entries.
        """

        label = self._last_action_label.strip() or "Edit"
        self._last_action_label = "Edit"
        return label

    def _emit_content_changed(self, action_label: str) -> None:
        """
        Emits content change signal with a descriptive action label.

        Args:
            action_label: Human readable action description.

        Returns:
            None
        """

        resolved_label = action_label.strip() or "Edit"
        breadcrumb(resolved_label)
        # Auto-fitting the document is a side effect. Keep the original draw/edit
        # label so one-shot tools can return to Select after a single use.
        if not self._fitting_document and self._fit_document_to_content():
            if resolved_label in {"Edit", "Resize canvas to fit content"}:
                resolved_label = "Resize canvas to fit content"
        self._last_action_label = resolved_label
        self.content_changed.emit()
        self._refresh_selection_info()

    def _selected_annotation_items(self) -> list[QGraphicsItem]:
        """
        Returns currently selected drawable annotation items.

        Returns:
            list[QGraphicsItem]: Selected annotation items.
        """

        return [
            item
            for item in self._scene.selectedItems()
            if item not in self._non_annotation_scene_items()
            and str(item.data(ITEM_ROLE_TYPE) or "")
        ]

    def _build_selection_payload(self, item: QGraphicsItem) -> dict[str, Any]:
        """
        Builds a detail payload for one selected annotation item.

        Args:
            item: Selected annotation graphics item.

        Returns:
            dict[str, Any]: Selection details for toolbar and status display.
        """

        annotation_type = str(item.data(ITEM_ROLE_TYPE) or "")
        rect = self._item_scene_rect(item)
        payload: dict[str, Any] = {
            "type": annotation_type,
            "layer_id": str(item.data(ITEM_ROLE_ID) or ""),
            "locked": bool(item.data(ITEM_ROLE_LOCKED) or False),
            "visible": bool(item.isVisible()),
            "x": round(rect.x(), 1),
            "y": round(rect.y(), 1),
            "width": round(rect.width(), 1),
            "height": round(rect.height(), 1),
            "z_index": round(item.zValue(), 1),
        }

        # Vertex-based shapes report every corner so the footer can list them.
        if hasattr(item, "points"):
            try:
                payload["points"] = [
                    (point.x() + item.pos().x(), point.y() + item.pos().y())
                    for point in item.points()
                ]
            except (AttributeError, TypeError):
                pass

        if annotation_type in SHAPE_RECT_TYPES:
            payload["stroke_rgba"] = color_to_list(item.pen().color())
            payload["fill_rgba"] = color_to_list(item.brush().color())
            payload["stroke_width"] = pen_stroke_width(item.pen())
            payload["stroke_style"] = stroke_style_from_pen(item.pen())
            if annotation_type in SHAPE_RADIUS_TYPES and isinstance(item, PathShapeItem):
                payload["corner_radius"] = item.corner_radius()
        elif annotation_type in SHAPE_LINE_TYPES:
            payload["stroke_rgba"] = color_to_list(item.pen().color())
            payload["stroke_width"] = pen_stroke_width(item.pen())
            payload["stroke_style"] = stroke_style_from_pen(item.pen())
        elif annotation_type in SHAPE_POLY_TYPES:
            payload["stroke_rgba"] = color_to_list(item.pen().color())
            payload["fill_rgba"] = color_to_list(item.brush().color())
            payload["stroke_width"] = pen_stroke_width(item.pen())
            payload["stroke_style"] = stroke_style_from_pen(item.pen())
            if getattr(item, "is_freehand", None) is not None and item.is_freehand():
                payload["smoothing"] = item.smoothing()
        elif annotation_type == "text":
            if isinstance(item, StyledTextItem):
                payload["text_rgba"] = color_to_list(item._text_color)
                payload["fill_rgba"] = color_to_list(item._fill_color)
                payload["stroke_rgba"] = color_to_list(item._stroke_color)
                payload["stroke_width"] = item._stroke_width
                payload["text_style"] = item.text_style()
                payload["text_preview"] = item.text().replace("\n", " ").strip()
                payload["font_size"] = item._font.pointSize()
                payload["font_family"] = item._font.family()
                payload["font_bold"] = item._font.bold()
                payload["font_italic"] = item._font.italic()
                payload["font_underline"] = item._font.underline()
                payload["letter_spacing"] = item.letter_spacing()
                payload["line_spacing_factor"] = item.line_spacing_factor()
                payload["box_padding"] = item.box_padding()
                payload["corner_radius"] = item.corner_radius()
            else:
                payload["stroke_rgba"] = color_to_list(item.defaultTextColor())
                payload["text_rgba"] = color_to_list(item.defaultTextColor())
                payload["text_preview"] = item.toPlainText().replace("\n", " ").strip()
                payload["font_size"] = item.font().pointSize()
                payload["font_family"] = item.font().family()
                payload["font_bold"] = item.font().bold()
                payload["font_italic"] = item.font().italic()
                payload["font_underline"] = item.font().underline()
                payload["letter_spacing"] = float(item.font().letterSpacing())
                payload["text_style"] = TEXT_STYLE_PLAIN
        elif annotation_type == "image":
            payload["stroke_width"] = 0.0
        elif annotation_type == "step" and isinstance(item, StepBadgeItem):
            payload["step_number"] = item.step_number()
            payload["stroke_rgba"] = color_to_list(item.pen().color())
            payload["fill_rgba"] = color_to_list(item.brush().color())
            payload["stroke_width"] = item.pen().widthF()

        return merge_transform_into_payload(item, payload)

    def _build_document_payload(self) -> dict[str, Any]:
        """
        Builds a detail payload for the active document/image area.

        Returns:
            dict[str, Any]: Document details for the status footer.
        """

        rect = self.document_rect()
        screenshot = self.screenshot()
        payload: dict[str, Any] = {
            "type": "document",
            "x": round(rect.x(), 1),
            "y": round(rect.y(), 1),
            "width": round(max(0.0, rect.width()), 1),
            "height": round(max(0.0, rect.height()), 1),
            "zoom": round(float(self._zoom_factor) * 100.0),
            "annotation_count": len(self._annotation_items()),
            "blank": bool(self._blank_document),
        }
        if not screenshot.isNull():
            payload["pixel_width"] = int(screenshot.width())
            payload["pixel_height"] = int(screenshot.height())
            payload["dpr"] = float(screenshot.devicePixelRatio())
        return payload

    def _refresh_selection_info(self) -> None:
        """
        Re-emits selection details, or document details when nothing is selected.

        Returns:
            None
        """

        selected = self._selected_annotation_items()
        if not selected:
            self.selection_style_changed.emit(self._build_document_payload())
            return
        payload = self._build_selection_payload(selected[0])
        if len(selected) > 1:
            payload["count"] = len(selected)
        self.selection_style_changed.emit(payload)

    def _apply_tool_cursor(self, tool: str) -> None:
        """
        Applies the expected mouse cursor for the active tool.

        Args:
            tool: Active tool identifier.

        Returns:
            None
        """

        if tool == Tool.SELECT:
            self.viewport().setCursor(Qt.CursorShape.ArrowCursor)
            return
        if tool == Tool.TEXT:
            self.viewport().setCursor(Qt.CursorShape.IBeamCursor)
            return
        if tool == Tool.BUCKET:
            self.viewport().setCursor(self._build_bucket_cursor())
            return
        if tool in {Tool.BRUSH, Tool.ERASER}:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)
            return
        if tool == Tool.EYEDROPPER:
            self.viewport().setCursor(Qt.CursorShape.CrossCursor)
            return
        self.viewport().setCursor(Qt.CursorShape.CrossCursor)

    def _build_bucket_cursor(self) -> QCursor:
        """
        Builds a paint-bucket style cursor for the Fill tool.

        Returns:
            QCursor: Custom bucket cursor hotspot near the spout.
        """

        size = 24
        pixmap = QPixmap(size, size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        body = QColor("#4aa3ff")
        outline = QColor("#1b2a3a")
        painter.setPen(QPen(outline, 1.4))
        painter.setBrush(body)
        painter.drawRoundedRect(7, 9, 11, 9, 1.5, 1.5)
        painter.drawLine(10, 9, 14, 4)
        painter.setBrush(QColor(74, 163, 255, 160))
        painter.drawEllipse(15, 16, 5, 5)
        painter.end()
        return QCursor(pixmap, 8, 4)

    def selected_freehand_items(self) -> list:
        """
        Returns the freehand strokes in the current selection.

        Returns:
            list: Selected freehand items, empty when none are selected.
        """

        return [
            item
            for item in self._scene.selectedItems()
            if getattr(item, "is_freehand", None) is not None and item.is_freehand()
        ]

    def selected_freehand_smoothing(self) -> float | None:
        """
        Returns the smoothing amount shared by the selected strokes.

        Returns:
            float | None: Amount, or None when nothing freehand is selected.
        """

        items = self.selected_freehand_items()
        if not items:
            return None
        return items[0].smoothing()

    def set_freehand_smoothing(self, amount: float) -> bool:
        """
        Applies a smoothing amount to every selected freehand stroke.

        The recorded points are untouched, so this is a display change that can
        be repeated in either direction without losing detail.

        Args:
            amount: Smoothing amount between 0 and 1.

        Returns:
            bool: True when at least one stroke changed.
        """

        changed = False
        for item in self.selected_freehand_items():
            before = item.smoothing()
            item.set_smoothing(amount)
            changed = changed or item.smoothing() != before
        return changed

    def set_style(
        self,
        stroke_color: QColor | None = None,
        fill_color: QColor | None = None,
        text_color: QColor | None = None,
        stroke_width: float | None = None,
        font_size: int | None = None,
        font_family: str | None = None,
        font_bold: bool | None = None,
        font_italic: bool | None = None,
        font_underline: bool | None = None,
        letter_spacing: float | None = None,
        line_spacing_factor: float | None = None,
        box_padding: float | None = None,
        corner_radius: float | None = None,
        stroke_style: str | None = None,
        text_style: str | None = None,
        *,
        emit_history: bool = True,
        apply_to_selection: bool = True,
        update_active_style: bool = True,
    ) -> None:
        """
        Updates active style options and selected item style.

        Args:
            stroke_color: Optional new stroke color.
            fill_color: Optional new fill color.
            text_color: Optional new text color.
            stroke_width: Optional new stroke width.
            font_size: Optional new font size.
            font_family: Optional new font family.
            font_bold: Optional bold state for text.
            font_italic: Optional italic state for text.
            font_underline: Optional underline state for text.
            letter_spacing: Optional letter spacing in pixels.
            line_spacing_factor: Optional line-spacing multiplier.
            box_padding: Optional text container padding in pixels.
            corner_radius: Optional text container corner radius in pixels.
            emit_history: When False, skips the content-changed history signal.
            apply_to_selection: When False, only updates the active style used for
                newly drawn items (used when restoring per-tool widths).
            update_active_style: When False, leaves the active draw style unchanged
                and only updates selected annotations (per-element edits).

        Returns:
            None
        """

        if update_active_style:
            if stroke_color is not None:
                self._style.stroke_color = stroke_color
            if fill_color is not None:
                self._style.fill_color = fill_color
            if stroke_width is not None:
                self._style.stroke_width = stroke_width
            if font_size is not None:
                self._style.font_size = font_size
            if text_color is not None:
                self._style.text_color = text_color
            if font_family is not None and font_family.strip():
                self._style.font_family = font_family.strip()
            if font_bold is not None:
                self._style.font_bold = bool(font_bold)
            if font_italic is not None:
                self._style.font_italic = bool(font_italic)
            if font_underline is not None:
                self._style.font_underline = bool(font_underline)
            if letter_spacing is not None:
                self._style.letter_spacing = float(letter_spacing)
            if line_spacing_factor is not None:
                self._style.line_spacing_factor = max(0.7, float(line_spacing_factor))
            if box_padding is not None:
                self._style.box_padding = max(0.0, float(box_padding))
            if corner_radius is not None:
                self._style.corner_radius = max(0.0, float(corner_radius))
            if stroke_style is not None:
                self._style.stroke_style = normalize_stroke_style(stroke_style)
            if text_style is not None:
                self._style.text_style = text_style

        changed = False
        if not apply_to_selection:
            return
        for item in self._scene.selectedItems():
            if apply_style_to_annotation_item(
                item,
                stroke_color=stroke_color,
                fill_color=fill_color,
                text_color=text_color,
                stroke_width=stroke_width,
                font_size=font_size,
                font_family=font_family,
                font_bold=font_bold,
                font_italic=font_italic,
                font_underline=font_underline,
                letter_spacing=letter_spacing,
                line_spacing_factor=line_spacing_factor,
                box_padding=box_padding,
                corner_radius=corner_radius,
                stroke_style=stroke_style,
                text_style=text_style,
            ):
                changed = True
                continue

            annotation_type = str(item.data(ITEM_ROLE_TYPE) or "")
            if bool(item.data(ITEM_ROLE_LOCKED) or False):
                continue
            if annotation_type == "text" and isinstance(item, QGraphicsTextItem):
                text_item = item
                if text_color is not None:
                    text_item.setDefaultTextColor(text_color)
                elif stroke_color is not None:
                    text_item.setDefaultTextColor(stroke_color)
                if (
                    font_size is not None
                    or font_family is not None
                    or font_bold is not None
                    or font_italic is not None
                    or font_underline is not None
                    or letter_spacing is not None
                ):
                    self._apply_font_to_graphics_text_item(
                        text_item,
                        font_size=font_size,
                        font_family=font_family,
                        font_bold=font_bold,
                        font_italic=font_italic,
                        font_underline=font_underline,
                        letter_spacing=letter_spacing,
                    )
                if text_style is not None and text_style in {
                    TEXT_STYLE_BOX,
                    TEXT_STYLE_BUBBLE,
                    TEXT_STYLE_PLAIN,
                }:
                    # Promote legacy plain items to StyledTextItem so container
                    # style and live font edits share one update path.
                    self._replace_graphics_text_with_styled(
                        text_item,
                        text_style=text_style,
                    )
                changed = True
        if changed:
            self._refresh_selection_info()
            self._sync_resize_overlay_with_target()
        if changed and emit_history:
            self._emit_content_changed("Update selected style")

    def rect_corner_radius(self) -> float:
        """
        Returns the corner radius used for new rectangle annotations.

        Returns:
            float: Corner radius in pixels.
        """

        return self._rect_corner_radius

    def annotation_halo(self) -> bool:
        """
        Returns whether newly drawn annotations get a contrast halo.

        Returns:
            bool: Current tool default.
        """

        return bool(self._annotation_halo)

    def set_annotation_halo(
        self,
        enabled: bool,
        *,
        apply_to_selection: bool = True,
        update_default: bool = True,
    ) -> None:
        """
        Turns the contrast halo on or off for new draws and/or a selection.

        Args:
            enabled: True to draw a halo behind the annotation.
            apply_to_selection: When True, updates the current selection.
            update_default: When True, newly drawn annotations use this setting.

        Returns:
            None
        """

        if update_default:
            self._annotation_halo = bool(enabled)
        if not apply_to_selection:
            return
        changed = False
        for item in self._selected_annotation_items():
            if bool(item.data(ITEM_ROLE_LOCKED) or False):
                continue
            setter = getattr(item, "set_halo_enabled", None)
            if callable(setter):
                setter(bool(enabled))
                changed = True
        if changed:
            self._emit_content_changed("Change annotation halo")

    def set_rect_corner_radius(
        self,
        radius: float,
        *,
        apply_to_selection: bool = True,
        update_default: bool = True,
        emit_history: bool = True,
    ) -> None:
        """
        Updates the rectangle corner radius for new draws and/or a selection.

        Args:
            radius: Corner radius in pixels (0 = sharp corners).
            apply_to_selection: When True, updates selected rectangle items.
            update_default: When False, leaves the tool's default radius
                unchanged and only updates the selection (per-element edits
                from the Style toolbar, as opposed to the tool menu's default).
            emit_history: When True, records a history entry after selection edits.

        Returns:
            None
        """

        if update_default:
            self._rect_corner_radius = max(0.0, float(radius))
        if not apply_to_selection:
            return
        radius = max(0.0, float(radius))
        changed = False
        for item in self._selected_annotation_items():
            if bool(item.data(ITEM_ROLE_LOCKED) or False):
                continue
            if str(item.data(ITEM_ROLE_TYPE) or "") not in SHAPE_RADIUS_TYPES:
                continue
            if isinstance(item, PathShapeItem):
                item.set_corner_radius(radius)
                changed = True
        if changed and emit_history:
            self._emit_content_changed("Change rectangle radius")

    def set_grid_visible(self, visible: bool) -> None:
        """
        Enables or disables the optional canvas grid overlay.

        Args:
            visible: True to display the grid.

        Returns:
            None
        """

        self._grid_visible = bool(visible)
        self.viewport().update()

    def set_snap_enabled(self, enabled: bool) -> None:
        """
        Enables or disables snapping for placement and movement.

        Args:
            enabled: True to enable snapping.

        Returns:
            None
        """

        self._snap_enabled = bool(enabled)
        self._alignment_guides.clear()
        self._alignment_labels.clear()
        self.viewport().update()

    def set_grid_size(self, size: int) -> None:
        """
        Updates the grid spacing in scene pixels.

        Args:
            size: Grid step size.

        Returns:
            None
        """

        self._grid_size = max(4, min(128, int(size)))
        self.viewport().update()

    def grid_visible(self) -> bool:
        """
        Returns current grid visibility state.

        Returns:
            bool: True when grid is visible.
        """

        return self._grid_visible

    def snap_enabled(self) -> bool:
        """
        Returns current snapping state.

        Returns:
            bool: True when snapping is enabled.
        """

        return self._snap_enabled

    def grid_size(self) -> int:
        """
        Returns the current snapping grid size.

        Returns:
            int: Grid step in pixels.
        """

        return self._grid_size

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: D401
        self._breadcrumb_press(event)
        return self._handle_mouse_press(event)

    def _breadcrumb_press(self, event: QMouseEvent) -> None:
        """
        Records what was under the cursor when a drag started.

        A crash during a drag never reaches the action label that would normally
        describe it, so the press is recorded on its own.

        Args:
            event: The press event.

        Returns:
            None
        """

        try:
            item = self.itemAt(event.position().toPoint())
            kind = str(item.data(ITEM_ROLE_TYPE) or "") if item is not None else ""
            breadcrumb(f"press tool={self._tool} on={kind or 'canvas'}")
        except Exception:
            # Diagnostics must never break the interaction they observe.
            pass

    def _handle_mouse_press(self, event: QMouseEvent) -> None:
        """
        Handles drawing start and text insertion actions.

        Args:
            event: Mouse press event.

        Returns:
            None
        """

        if event.button() != Qt.MouseButton.LeftButton:
            super().mousePressEvent(event)
            return

        if self._tool in {
            Tool.SELECT_RECT,
            Tool.SELECT_ELLIPSE,
            Tool.SELECT_PATH,
            Tool.MAGIC_WAND,
            Tool.BRUSH,
            Tool.ERASER,
            Tool.BUCKET,
            Tool.EYEDROPPER,
        }:
            pass
        elif self._try_toggle_item_selection(event):
            return

        scene_pos = self.mapToScene(event.position().toPoint())
        scene_pos = self._snap_point_to_grid(scene_pos)
        self._start_scene_pos = scene_pos

        if self._tool == Tool.TEXT:
            text = self._prompt_text_input()
            if text:
                scene_pos = self._snap_point_to_grid(scene_pos)
                item = self._create_text_item(text, scene_pos)
                self._select_annotation_item(item)
                self._emit_content_changed("Insert text")
            return

        if self._tool == Tool.STEP:
            step_number = self._next_available_step_number()
            badge = StepBadgeItem(step_number)
            badge.setPen(create_stroke_pen(QColor(self._style.stroke_color), max(1.0, float(self._style.stroke_width) or 2.0)))
            badge.setBrush(QBrush(QColor(self._style.fill_color)))
            badge.setPos(scene_pos.x() - badge.rect().width() / 2.0, scene_pos.y() - badge.rect().height() / 2.0)
            self._scene.addItem(badge)
            self._next_step_number = step_number + 1
            self._step_counter_overridden = False
            self._emit_content_changed("Insert step")
            return

        if self._tool == Tool.CALLOUT:
            text = self._prompt_text_input()
            if text:
                previous_style = self._style.text_style
                self._style.text_style = TEXT_STYLE_BUBBLE
                item = self._create_text_item(text, scene_pos)
                self._style.text_style = previous_style
                self._select_annotation_item(item)
                self._emit_content_changed("Insert callout")
            return

        if self._tool in POLY_DRAW_TOOLS:
            self._clear_resize_overlay()
            self._append_poly_draw_point(scene_pos)
            return

        if self._tool in DRAG_SHAPE_TOOLS:
            self._clear_resize_overlay()
            self._preview_item = self._create_preview_item(scene_pos)
            if self._preview_item is not None:
                self._scene.addItem(self._preview_item)
            return
        if self._tool in {Tool.SELECT_RECT, Tool.SELECT_ELLIPSE}:
            self._clear_resize_overlay()
            self._preview_item = self._create_preview_item(scene_pos)
            if self._preview_item is not None:
                self._scene.addItem(self._preview_item)
            return
        if self._tool == Tool.SELECT_PATH:
            self._clear_resize_overlay()
            add_mode = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._path_selection_add = add_mode
            if not self._path_selection_points:
                self._path_selection_points = [scene_pos]
            else:
                self._path_selection_points.append(scene_pos)
            self._update_path_preview()
            return
        if self._tool == Tool.MAGIC_WAND:
            self._clear_resize_overlay()
            add_mode = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._apply_wand_at(scene_pos, add=add_mode)
            return
        if self._tool == Tool.BUCKET:
            self._clear_resize_overlay()
            self.fill_pixel_selection()
            return
        if self._tool == Tool.EYEDROPPER:
            self._clear_resize_overlay()
            self._sample_color_at(scene_pos)
            return
        if self._tool == Tool.FREEHAND:
            self._clear_resize_overlay()
            self._begin_freehand_stroke(scene_pos)
            event.accept()
            return
        if self._tool in {Tool.BRUSH, Tool.ERASER}:
            self._clear_resize_overlay()
            self._brush_painting = True
            self._brush_last_pos = scene_pos
            self._brush_stroke_dirty = False
            self._brush_erase_mode = self._tool == Tool.ERASER
            self._begin_brush_stroke()
            self._paint_brush_segment(scene_pos, scene_pos)
            # Grab the viewport only — release is guaranteed in _finish_brush_stroke.
            self.viewport().grabMouse()
            event.accept()
            return
        if self._tool == Tool.FILL_BG:
            self._clear_resize_overlay()
            self._preview_item = self._create_preview_item(scene_pos)
            if self._preview_item is not None:
                self._scene.addItem(self._preview_item)
            return
        if self._tool == Tool.BLUR:
            self._clear_resize_overlay()
            self._preview_item = self._create_preview_item(scene_pos)
            if self._preview_item is not None:
                self._scene.addItem(self._preview_item)
            return
        if self._tool == Tool.OCR:
            self._clear_resize_overlay()
            self._preview_item = self._create_preview_item(scene_pos)
            if self._preview_item is not None:
                self._scene.addItem(self._preview_item)
            return
        if self._tool == Tool.CROP:
            self._clear_resize_overlay()
            if self.has_pending_crop():
                super().mousePressEvent(event)
                return
            self._preview_item = self._create_preview_item(scene_pos)
            if self._preview_item is not None:
                self._scene.addItem(self._preview_item)
            return

        super().mousePressEvent(event)

    def _try_toggle_item_selection(self, event: QMouseEvent) -> bool:
        """
        Toggles annotation multi-selection with Ctrl+click or Shift+click.

        Args:
            event: Mouse press event.

        Returns:
            bool: True when selection was handled.
        """

        if event.button() != Qt.MouseButton.LeftButton:
            return False
        modifiers = event.modifiers()
        if not (
            modifiers & Qt.KeyboardModifier.ControlModifier
            or modifiers & Qt.KeyboardModifier.ShiftModifier
        ):
            return False

        hit_item = self._annotation_item_at_view_pos(event.position().toPoint())
        if hit_item is None:
            return False
        if not (hit_item.flags() & QGraphicsItem.GraphicsItemFlag.ItemIsSelectable):
            return False

        hit_item.setSelected(not hit_item.isSelected())
        if hit_item.isSelected():
            self._scene.setFocusItem(hit_item)
        self.viewport().update()
        event.accept()
        return True

    def _prompt_text_input(self, initial_text: str = "") -> str:
        """
        Opens a multi-line text input dialog for text annotations.

        Args:
            initial_text: Optional text to prefill when editing an existing item.

        Returns:
            str: Entered text, empty when cancelled.
        """

        dialog = QDialog(self)
        dialog.setWindowTitle("Insert Text" if not initial_text else "Edit Text")
        dialog.setModal(True)
        dialog.resize(420, 240)

        root_layout = QVBoxLayout(dialog)
        label = QLabel("Text:")
        root_layout.addWidget(label)
        text_edit = QTextEdit(dialog)
        text_edit.setPlaceholderText("Enter one or multiple lines.")
        if initial_text:
            text_edit.setPlainText(initial_text)
            text_edit.selectAll()
        root_layout.addWidget(text_edit)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=dialog,
        )
        root_layout.addWidget(buttons)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return ""
        return text_edit.toPlainText().strip()

    def _create_text_item(self, text: str, scene_pos: QPointF) -> StyledTextItem:
        """
        Creates one styled text annotation using the active draw style.

        Args:
            text: Visible text content.
            scene_pos: Insertion position in scene coordinates.

        Returns:
            StyledTextItem: Created and scene-attached text item.
        """

        font = QFont()
        font.setPointSize(max(1, int(self._style.font_size)))
        font.setFamily(self._style.font_family)
        font.setBold(self._style.font_bold)
        font.setItalic(self._style.font_italic)
        font.setUnderline(self._style.font_underline)
        item = StyledTextItem(
            text=text,
            text_style=self._style.text_style,
            font=font,
            text_color=QColor(self._style.text_color),
            fill_color=QColor(self._style.fill_color),
            stroke_color=QColor(self._style.stroke_color),
            stroke_width=self._style.stroke_width,
            letter_spacing=self._style.letter_spacing,
            line_spacing_factor=self._style.line_spacing_factor,
            box_padding=self._style.box_padding,
            corner_radius=self._style.corner_radius,
        )
        item.setPos(scene_pos)
        self._scene.addItem(item)
        return item

    def _select_annotation_item(self, item: QGraphicsItem) -> None:
        """
        Selects one annotation and refreshes selection-dependent UI state.

        Args:
            item: Annotation to select.

        Returns:
            None
        """

        self._scene.clearSelection()
        item.setSelected(True)
        self._refresh_selection_info()
        self._sync_resize_overlay_with_target()

    def _apply_font_to_graphics_text_item(
        self,
        text_item: QGraphicsTextItem,
        *,
        font_size: int | None = None,
        font_family: str | None = None,
        font_bold: bool | None = None,
        font_italic: bool | None = None,
        font_underline: bool | None = None,
        letter_spacing: float | None = None,
    ) -> None:
        """
        Applies font options to a legacy ``QGraphicsTextItem``.

        Args:
            text_item: Target text item.
            font_size: Optional point size.
            font_family: Optional family name.
            font_bold: Optional bold flag.
            font_italic: Optional italic flag.
            font_underline: Optional underline flag.
            letter_spacing: Optional absolute letter spacing.

        Returns:
            None
        """

        font = QFont(text_item.font())
        if font_size is not None:
            font.setPointSize(max(1, int(font_size)))
        if font_family is not None and font_family.strip():
            font.setFamily(font_family.strip())
        if font_bold is not None:
            font.setBold(bool(font_bold))
        if font_italic is not None:
            font.setItalic(bool(font_italic))
        if font_underline is not None:
            font.setUnderline(bool(font_underline))
        if letter_spacing is not None:
            font.setLetterSpacing(
                QFont.SpacingType.AbsoluteSpacing,
                float(letter_spacing),
            )
        text_item.setFont(font)
        text_item.document().setDefaultFont(font)

    def _replace_graphics_text_with_styled(
        self,
        text_item: QGraphicsTextItem,
        *,
        text_style: str,
    ) -> StyledTextItem | None:
        """
        Replaces a legacy editable text item with a styled text item.

        Args:
            text_item: Existing ``QGraphicsTextItem``.
            text_style: Target container style.

        Returns:
            StyledTextItem | None: Replacement item, or None on failure.
        """

        if text_item.scene() is not self._scene:
            return None
        font = QFont(text_item.font())
        replacement = StyledTextItem(
            text=text_item.toPlainText(),
            text_style=text_style,
            font=font,
            text_color=QColor(text_item.defaultTextColor()),
            fill_color=QColor(self._style.fill_color),
            stroke_color=QColor(self._style.stroke_color),
            stroke_width=self._style.stroke_width,
            letter_spacing=float(font.letterSpacing()),
            line_spacing_factor=self._style.line_spacing_factor,
            box_padding=self._style.box_padding,
            corner_radius=self._style.corner_radius,
        )
        replacement.setPos(text_item.pos())
        replacement.setZValue(text_item.zValue())
        replacement.setTransform(text_item.transform())
        locked = bool(text_item.data(ITEM_ROLE_LOCKED) or False)
        layer_id = text_item.data(ITEM_ROLE_ID)
        was_selected = text_item.isSelected()
        self._scene.removeItem(text_item)
        self._scene.addItem(replacement)
        if layer_id is not None:
            replacement.setData(ITEM_ROLE_ID, layer_id)
        if locked:
            replacement.setData(ITEM_ROLE_LOCKED, True)
            replacement.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        if was_selected:
            replacement.setSelected(True)
        return replacement

    def _snap_point_to_grid(self, point: QPointF) -> QPointF:
        """
        Snaps one point to grid intersections when snapping is enabled.

        Args:
            point: Scene-space point.

        Returns:
            QPointF: Snapped or unchanged point.
        """

        if not self._snap_enabled:
            return point
        grid_size = float(max(1, self._grid_size))
        snapped_x = round(point.x() / grid_size) * grid_size
        snapped_y = round(point.y() / grid_size) * grid_size
        return QPointF(snapped_x, snapped_y)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        """
        Updates the preview item while drawing.

        Args:
            event: Mouse move event.

        Returns:
            None
        """

        if self._preview_item is not None:
            current = self.mapToScene(event.position().toPoint())
            self._update_preview_item(self._start_scene_pos, current)
            return
        if self._tool == Tool.SELECT_PATH and self._path_selection_points:
            current = self.mapToScene(event.position().toPoint())
            self._update_path_preview(current)
            return
        if self._tool == Tool.FREEHAND and self._poly_draw_points:
            if not (event.buttons() & Qt.MouseButton.LeftButton):
                # Button state lost without a clean release -- commit safely.
                self._finalize_poly_draw()
                event.accept()
                return
            self._extend_freehand_stroke(self.mapToScene(event.position().toPoint()))
            event.accept()
            return
        if self._tool in POLY_DRAW_TOOLS and self._poly_draw_points:
            current = self.mapToScene(event.position().toPoint())
            self._update_poly_preview(current)
            event.accept()
            return
        if self._tool in {Tool.BRUSH, Tool.ERASER} and self._brush_painting and self._brush_last_pos is not None:
            if not (event.buttons() & Qt.MouseButton.LeftButton):
                # Button state lost without a clean release — finish safely.
                self._finish_brush_stroke(commit=self._brush_stroke_dirty)
                event.accept()
                return
            current = self.mapToScene(event.position().toPoint())
            self._paint_brush_segment(self._brush_last_pos, current)
            self._brush_last_pos = current
            event.accept()
            return
        if (
            self._tool == Tool.SELECT
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            self._preview_alignment_guides_for_selection()
        else:
            if self._alignment_labels:
                self._alignment_labels.clear()
                self.viewport().update()
        self._sync_resize_overlay_with_target()
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        """
        Finalizes the current draw action and stores history state.

        Args:
            event: Mouse release event.

        Returns:
            None
        """

        if event.button() == Qt.MouseButton.LeftButton and self._preview_item is not None:
            if self._tool == Tool.CROP:
                crop_rect = self._preview_item.boundingRect().translated(self._preview_item.pos())
                self._scene.removeItem(self._preview_item)
                self._preview_item = None
                if crop_rect.width() > 2 and crop_rect.height() > 2:
                    self._crop_item = CropSelectionItem(crop_rect)
                    self._crop_item.set_crop_presentation(True)
                    self._crop_item.set_always_show_handles(True)
                    self._crop_item.set_aspect_ratio_lock_enabled(True)
                    self._crop_item.on_geometry_changed = self._update_crop_shade
                    self._scene.addItem(self._crop_item)
                    self._crop_item.setSelected(True)
                    self._ensure_crop_shade_item()
                    self._update_crop_shade()
                    self.crop_selection_changed.emit(True)
                return
            if self._tool in {Tool.SELECT_RECT, Tool.SELECT_ELLIPSE}:
                select_rect = self._preview_item.boundingRect().translated(self._preview_item.pos())
                self._scene.removeItem(self._preview_item)
                self._preview_item = None
                add_mode = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                if self._tool == Tool.SELECT_ELLIPSE:
                    path = ellipse_selection_path(select_rect)
                else:
                    path = rect_selection_path(select_rect)
                self.set_pixel_selection_path(path, add=add_mode)
                return
            if self._tool == Tool.FILL_BG:
                fill_rect = self._preview_item.boundingRect().translated(self._preview_item.pos())
                self._scene.removeItem(self._preview_item)
                self._preview_item = None
                self._apply_background_fill(fill_rect)
                return
            if self._tool == Tool.BLUR:
                blur_rect = self._preview_item.boundingRect().translated(self._preview_item.pos())
                self._scene.removeItem(self._preview_item)
                self._preview_item = None
                self._apply_region_blur(blur_rect)
                return
            if self._tool == Tool.OCR:
                ocr_rect = self._preview_item.boundingRect().translated(self._preview_item.pos())
                self._scene.removeItem(self._preview_item)
                self._preview_item = None
                self._run_ocr_on_region(ocr_rect)
                return

            configure_graphics_item(self._preview_item, self._tool)
            self._preview_item = None
            draw_names = {
                Tool.RECT: "Draw rectangle",
                Tool.ELLIPSE: "Draw ellipse",
                Tool.TRIANGLE: "Draw triangle",
                Tool.STAR: "Draw star",
                Tool.SPOTLIGHT: "Draw spotlight",
                Tool.CROSS: "Draw cross",
                Tool.CHECKMARK: "Draw checkmark",
                Tool.LINE: "Draw line",
                Tool.ARROW: "Draw arrow",
                Tool.DOUBLE_ARROW: "Draw double arrow",
            }
            self._emit_content_changed(draw_names.get(self._tool, "Draw annotation"))
            return
        if event.button() == Qt.MouseButton.LeftButton and self._tool == Tool.FREEHAND:
            self._finalize_poly_draw()
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._tool in {Tool.BRUSH, Tool.ERASER}:
            self._finish_brush_stroke(commit=self._brush_painting and self._brush_stroke_dirty)
            event.accept()
            return
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and self._tool == Tool.SELECT:
            self._snap_selected_items_with_alignment()
            if self._fit_document_to_content():
                self._emit_content_changed("Resize canvas to fit content")
                return
            if self._selected_annotation_items():
                self._emit_content_changed("Move selection")
                return
        self._sync_resize_overlay_with_target()
        self._refresh_selection_info()

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        """
        Closes an in-progress lasso path selection on double-click.

        Args:
            event: Mouse double-click event.

        Returns:
            None
        """

        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._tool in POLY_DRAW_TOOLS
            and len(self._poly_draw_points) >= 2
        ):
            self._finalize_poly_draw()
            event.accept()
            return
        if (
            event.button() == Qt.MouseButton.LeftButton
            and self._tool == Tool.SELECT_PATH
            and len(self._path_selection_points) >= 3
        ):
            # Double-click also generates a press that already appended the last point.
            self._close_path_selection(add=self._path_selection_add)
            event.accept()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            hit_item = self._annotation_item_at_view_pos(event.position().toPoint())
            if isinstance(hit_item, StyledTextItem) and not bool(
                hit_item.data(ITEM_ROLE_LOCKED) or False
            ):
                new_text = self._prompt_text_input(hit_item.text())
                if new_text and new_text != hit_item.text():
                    hit_item.set_text(new_text)
                    self._select_annotation_item(hit_item)
                    self._emit_content_changed("Edit text")
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def event(self, event) -> bool:
        """
        Routes pinch gestures to the zoom before normal handling.

        Args:
            event: Incoming event.

        Returns:
            bool: True when the event was consumed.
        """

        if self.handle_zoom_event(event):
            return True
        return super().event(event)

    def wheelEvent(self, event) -> None:
        """
        Zooms with the mouse wheel; Alt+wheel and touchpad scrolling still scroll.

        Args:
            event: Wheel event.

        Returns:
            None
        """

        if self.zoom_for_wheel(event):
            return
        super().wheelEvent(event)

    def _annotation_item_at_view_pos(self, view_pos: QPoint) -> QGraphicsItem | None:
        """
        Returns the annotation under a view position for context menu actions.

        Args:
            view_pos: View coordinate to inspect.

        Returns:
            QGraphicsItem | None: Drawable annotation item or None.
        """

        hit_item = self.itemAt(view_pos)
        if hit_item is None:
            return None
        if hit_item is self._resize_overlay_item and self._resize_overlay_target is not None:
            return self._resize_overlay_target
        if hit_item in self._non_annotation_scene_items():
            return None
        if not str(hit_item.data(ITEM_ROLE_TYPE) or ""):
            return None
        return hit_item

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        """
        Shows context menu with paste and annotation actions.

        Args:
            event: Context menu event.

        Returns:
            None
        """

        menu = QMenu(self)
        paste_action = QAction("Paste", self)
        paste_action.setShortcut(QKeySequence.StandardKey.Paste)
        paste_action.triggered.connect(lambda: self.paste_from_clipboard(event.pos()))
        menu.addAction(paste_action)

        annotation_item = self._annotation_item_at_view_pos(event.pos())
        if annotation_item is not None:
            if not annotation_item.isSelected():
                self._scene.clearSelection()
                annotation_item.setSelected(True)
            menu.addSeparator()
            bring_to_front_action = QAction("Bring to Front", self)
            bring_to_front_action.triggered.connect(self.bring_selected_to_front)
            menu.addAction(bring_to_front_action)
            send_to_back_action = QAction("Send to Back", self)
            send_to_back_action.triggered.connect(self.send_selected_to_back)
            menu.addAction(send_to_back_action)
            menu.addSeparator()
            grow_action = QAction("Increase Element Size", self)
            grow_action.triggered.connect(lambda: self.resize_selected_items(1.1))
            menu.addAction(grow_action)
            shrink_action = QAction("Decrease Element Size", self)
            shrink_action.triggered.connect(lambda: self.resize_selected_items(0.9))
            menu.addAction(shrink_action)

        if self.has_pending_crop():
            apply_crop_action = QAction("Apply Crop", self)
            apply_crop_action.triggered.connect(self.apply_pending_crop)
            menu.addAction(apply_crop_action)
            cancel_crop_action = QAction("Cancel Crop", self)
            cancel_crop_action.triggered.connect(self.cancel_crop)
            menu.addAction(cancel_crop_action)
        menu.exec(event.globalPos())

    def has_stroke_width_selection(self) -> bool:
        """
        Returns whether the selection contains items with editable stroke width.

        Returns:
            bool: True when at least one selected annotation uses stroke width.
        """

        for item in self._selected_annotation_items():
            annotation_type = str(item.data(ITEM_ROLE_TYPE) or "")
            if annotation_type in (SHAPE_RECT_TYPES | SHAPE_LINE_TYPES):
                return True
            if annotation_type == "text" and isinstance(item, StyledTextItem):
                return True
        return False

    def has_stroke_style_selection(self) -> bool:
        """
        Returns whether the selection contains items with editable stroke style.

        Returns:
            bool: True when at least one selected annotation uses stroke style.
        """

        for item in self._selected_annotation_items():
            annotation_type = str(item.data(ITEM_ROLE_TYPE) or "")
            if annotation_type in (SHAPE_RECT_TYPES | SHAPE_LINE_TYPES):
                return True
        return False

    def has_text_selection(self) -> bool:
        """
        Returns whether the selection contains editable text annotations.

        Returns:
            bool: True when at least one selected text annotation exists.
        """

        for item in self._selected_annotation_items():
            if str(item.data(ITEM_ROLE_TYPE) or "") == "text":
                return True
        return False

    def reset_zoom(self) -> None:
        """
        Resets zoom to default fit level.

        Returns:
            None
        """

        self.resetTransform()
        self.fitInView(self.document_rect(), Qt.AspectRatioMode.KeepAspectRatio)
        self._zoom_factor = 1.0
        self.zoom_changed.emit(self._zoom_factor)
        self._on_zoom_applied()

    def _on_zoom_applied(self) -> None:
        """
        Refreshes the selection-info panel after a zoom change with no selection.

        Returns:
            None
        """

        if not self._selected_annotation_items():
            self._refresh_selection_info()

    def _create_preview_item(self, start: QPointF) -> QGraphicsItem:
        """
        Creates the in-progress item for the active tool, halo default applied.

        Args:
            start: Scene position where the drag began.

        Returns:
            QGraphicsItem: Item to show while dragging.
        """

        item = self._build_preview_item(start)
        setter = getattr(item, "set_halo_enabled", None)
        if callable(setter):
            # Preview overlays (crop, blur, marquee) are plain Qt items without
            # the mixin, so they fall through this check untouched.
            setter(self._annotation_halo)
        return item

    def _build_preview_item(self, start: QPointF) -> QGraphicsItem:
        """
        Creates a temporary preview item for the active draw tool.

        Args:
            start: Start point in scene coordinates.

        Returns:
            QGraphicsItem: Preview item instance.
        """

        pen = create_pen(self._style)
        if self._tool == Tool.RECT:
            item = PathShapeItem(
                "rect",
                QRectF(start, start),
                corner_radius=self._rect_corner_radius,
            )
            item.setPen(pen)
            item.setBrush(self._style.fill_color)
            return item
        if self._tool == Tool.ELLIPSE:
            item = QGraphicsEllipseItem(QRectF(start, start))
            item.setPen(pen)
            item.setBrush(self._style.fill_color)
            return item
        if self._tool in PATH_SHAPE_KINDS and self._tool != Tool.RECT:
            fill = self._style.fill_color
            stroke_pen = pen
            if self._tool in STAMP_MARK_TYPES:
                fill = QColor(self._style.stroke_color)
                stroke_pen = create_stroke_pen(QColor(self._style.stroke_color), 0.0)
            item = PathShapeItem(self._tool, QRectF(start, start))
            item.setPen(stroke_pen)
            item.setBrush(fill)
            return item
        if self._tool == Tool.SPOTLIGHT:
            item = SpotlightItem(QRectF(start, start), focus_mode="ellipse")
            item.setPen(pen)
            return item
        if self._tool == Tool.LINE:
            item = StrokeLineItem(start.x(), start.y(), start.x(), start.y())
            item.setPen(pen)
            return item
        if self._tool == Tool.ARROW:
            item = ArrowItem(start.x(), start.y(), start.x(), start.y())
            item.setPen(pen)
            return item
        if self._tool == Tool.DOUBLE_ARROW:
            item = DoubleArrowItem(start.x(), start.y(), start.x(), start.y())
            item.setPen(pen)
            return item
        if self._tool == Tool.CROP:
            crop_pen = QPen(QColor(52, 152, 219, 220), 2.0, Qt.PenStyle.DashLine)
            item = QGraphicsRectItem(QRectF(start, start))
            item.setPen(crop_pen)
            item.setBrush(QColor(52, 152, 219, 50))
            return item
        if self._tool == Tool.FILL_BG:
            fill_pen = QPen(QColor(255, 255, 255, 180), 1.5, Qt.PenStyle.DashLine)
            item = QGraphicsRectItem(QRectF(start, start))
            item.setPen(fill_pen)
            item.setBrush(QColor(self._style.fill_color.red(), self._style.fill_color.green(), self._style.fill_color.blue(), 90))
            return item
        if self._tool == Tool.BLUR:
            blur_pen = QPen(QColor(155, 89, 182, 220), 1.5, Qt.PenStyle.DashLine)
            item = QGraphicsRectItem(QRectF(start, start))
            item.setPen(blur_pen)
            item.setBrush(QColor(155, 89, 182, 70))
            return item
        if self._tool == Tool.OCR:
            ocr_pen = QPen(QColor(46, 204, 113, 220), 1.5, Qt.PenStyle.DashLine)
            item = QGraphicsRectItem(QRectF(start, start))
            item.setPen(ocr_pen)
            item.setBrush(QColor(46, 204, 113, 70))
            return item
        if self._tool == Tool.SELECT_RECT:
            select_pen = QPen(QColor(255, 255, 255, 220), 1.5, Qt.PenStyle.DashLine)
            item = QGraphicsRectItem(QRectF(start, start))
            item.setPen(select_pen)
            item.setBrush(QColor(52, 152, 219, 50))
            return item
        if self._tool == Tool.SELECT_ELLIPSE:
            select_pen = QPen(QColor(255, 255, 255, 220), 1.5, Qt.PenStyle.DashLine)
            item = QGraphicsEllipseItem(QRectF(start, start))
            item.setPen(select_pen)
            item.setBrush(QColor(52, 152, 219, 50))
            return item
        return QGraphicsRectItem(QRectF(start, start))

    def _update_preview_item(self, start: QPointF, current: QPointF) -> None:
        """
        Updates preview geometry between start and current points.

        Args:
            start: Start point.
            current: Current mouse position.

        Returns:
            None
        """

        if self._preview_item is None:
            return
        snapped_current = self._snap_point_to_grid(current)
        rect = QRectF(start, snapped_current).normalized()
        if isinstance(
            self._preview_item,
            (QGraphicsRectItem, QGraphicsEllipseItem, PathShapeItem, SpotlightItem),
        ):
            self._preview_item.setRect(rect)
            return
        if isinstance(self._preview_item, QGraphicsLineItem):
            self._preview_item.setLine(
                start.x(),
                start.y(),
                snapped_current.x(),
                snapped_current.y(),
            )

    def _apply_crop(self, crop_rect: QRectF) -> None:
        """
        Crops the current screenshot and annotations to the chosen rectangle.

        Args:
            crop_rect: Selected crop rectangle in scene coordinates.

        Returns:
            None
        """

        crop_rect = crop_rect.normalized()
        if crop_rect.width() < 2 or crop_rect.height() < 2:
            return

        source_screenshot = self.screenshot()
        if source_screenshot.isNull():
            return
        annotation_models = self.collect_annotations()
        transformed_annotations = self._transform_annotations_for_crop(
            annotation_models,
            crop_rect,
        )

        crop_rect_int = crop_rect.toAlignedRect()
        expanded = QImage(crop_rect_int.size(), QImage.Format.Format_ARGB32)
        if source_screenshot.hasAlphaChannel():
            # The fill sits *under* the picture, so any opaque colour would show
            # through every see-through area -- turning a background cleared
            # with the wand back into solid white. A picture that carries
            # transparency has to keep it, including in any margin the crop adds.
            expanded.fill(Qt.GlobalColor.transparent)
        else:
            expanded.fill(self._background_base_color())
        painter = QPainter(expanded)
        source_offset_x = -crop_rect_int.x()
        source_offset_y = -crop_rect_int.y()
        painter.drawPixmap(source_offset_x, source_offset_y, source_screenshot)
        painter.end()
        cropped = QPixmap.fromImage(expanded)
        self.cancel_crop()
        self.clear_annotations()
        self.set_screenshot(cropped)
        self.load_annotations(transformed_annotations)
        self._emit_content_changed("Apply crop")

    def _transform_annotations_for_crop(
        self,
        annotations: list[AnnotationModel],
        crop_rect: QRectF,
    ) -> list[AnnotationModel]:
        """
        Translates annotations into the cropped coordinate system.

        Args:
            annotations: Existing annotation models.
            crop_rect: Crop rectangle in old scene coordinates.

        Returns:
            list[AnnotationModel]: Cropped/translated annotations.
        """

        transformed: list[AnnotationModel] = []
        for annotation in annotations:
            annotation_rect = self._annotation_bounds(annotation)
            if not annotation_rect.intersects(crop_rect):
                continue
            transformed.append(
                AnnotationModel(
                    annotation_type=annotation.annotation_type,
                    x=annotation.x - crop_rect.x(),
                    y=annotation.y - crop_rect.y(),
                    width=annotation.width,
                    height=annotation.height,
                    stroke_rgba=list(annotation.stroke_rgba),
                    fill_rgba=list(annotation.fill_rgba),
                    stroke_width=annotation.stroke_width,
                    text=annotation.text,
                    font_size=annotation.font_size,
                    font_family=annotation.font_family,
                    font_bold=bool(annotation.font_bold),
                    font_italic=bool(annotation.font_italic),
                    font_underline=bool(annotation.font_underline),
                    payload=dict(annotation.payload),
                )
            )
        return transformed

    def _annotation_bounds(self, annotation: AnnotationModel) -> QRectF:
        """
        Computes scene-space bounds for one serialized annotation.

        Args:
            annotation: Annotation model.

        Returns:
            QRectF: Annotation geometry bounds.
        """

        if annotation.annotation_type in SHAPE_LINE_TYPES:
            return QRectF(
                QPointF(annotation.x, annotation.y),
                QPointF(annotation.x + annotation.width, annotation.y + annotation.height),
            ).normalized()
        return QRectF(
            annotation.x,
            annotation.y,
            annotation.width,
            annotation.height,
        ).normalized()

    def set_crop_aspect_ratio(self, ratio: float | None) -> None:
        """
        Constrains the crop frame to one width-to-height ratio.

        Applies to the frame on screen and to every frame created afterwards,
        so the choice survives switching tools and back.

        Args:
            ratio: Width divided by height, or None for a free frame.

        Returns:
            None
        """

        self._crop_aspect_ratio = None if ratio is None else float(ratio)
        if self._crop_item is not None:
            self._crop_item.set_fixed_aspect_ratio(self._crop_aspect_ratio)
            self._clamp_crop_to_document()
            self._update_crop_shade()

    def crop_aspect_ratio(self) -> float | None:
        """
        Returns the ratio the crop frame is constrained to.

        Returns:
            float | None: Ratio, or None when the frame is free.
        """

        return self._crop_aspect_ratio

    def _clamp_crop_to_document(self) -> None:
        """
        Keeps the crop frame inside the picture.

        A ratio change can push the frame over an edge; cropping outside the
        document would add empty pixels instead of removing any.

        Returns:
            None
        """

        if self._crop_item is None:
            return
        document = QRectF(self.document_rect())
        frame = self._crop_item.scene_rect().normalized()
        width = min(frame.width(), document.width())
        height = min(frame.height(), document.height())
        ratio = self._crop_item.fixed_aspect_ratio()
        if ratio is not None:
            # Shrink along whichever side hit the edge, keeping the ratio.
            if width / ratio > height:
                width = height * ratio
            else:
                height = width / ratio
        x = min(max(frame.x(), document.x()), document.right() - width)
        y = min(max(frame.y(), document.y()), document.bottom() - height)
        self._crop_item.setPos(QPointF(x, y))
        self._crop_item.setRect(QRectF(0.0, 0.0, width, height))

    def pixel_target_item(self):
        """
        Returns the element pixel operations currently apply to.

        With a background and a second picture in one tab, "delete" is
        ambiguous unless the target is named. The selection is that answer: an
        element that carries its own pixels takes the operation, and with
        nothing selected it goes to the background, exactly as before.

        Returns:
            QGraphicsPixmapItem | None: The element, or None for the background.
        """

        return self.selected_cuttable_item()

    def _target_label_suffix(self) -> str:
        """
        Returns the target's name in brackets, empty for the background.

        Naming the background in every history entry would only add noise; the
        name matters exactly when the action went somewhere else than usual.

        Returns:
            str: For example ``" (Image)"``, or an empty string.
        """

        item = self.pixel_target_item()
        return "" if item is None else f" ({self.pixel_target_name()})"

    def pixel_target_name(self) -> str:
        """
        Returns a readable name for the current target.

        Returns:
            str: Element name, or ``Background``.
        """

        item = self.pixel_target_item()
        if item is None:
            return BACKGROUND_ELEMENT_NAME
        return str(item.data(ITEM_ROLE_TYPE) or "Element").title()

    def has_unpaintable_selection(self) -> bool:
        """
        Reports whether the selection names something without pixels.

        A shape or an arrow has no pixels to erase, fill, or blur. Quietly
        falling back to the background would reintroduce exactly the ambiguity
        the target is meant to remove, so callers refuse and say why.

        Returns:
            bool: True when something is selected but none of it is paintable.
        """

        selected = [
            item
            for item in self._scene.selectedItems()
            if item is not self._crop_item and item is not self._background_item
        ]
        return bool(selected) and self.selected_cuttable_item() is None

    def _target_pixmap(self) -> QPixmap:
        """
        Returns the pixels the current target is made of.

        Returns:
            QPixmap: Target pixmap; the background when nothing is selected.
        """

        item = self.pixel_target_item()
        return self.screenshot() if item is None else item.pixmap()

    def _set_target_pixmap(self, pixmap: QPixmap) -> None:
        """
        Writes pixels back to the current target.

        Args:
            pixmap: New pixels.

        Returns:
            None
        """

        item = self.pixel_target_item()
        if item is None:
            self._background_item.setPixmap(pixmap)
            return
        item.setPixmap(pixmap)

    def _document_to_target(self) -> QTransform:
        """
        Returns the transform from document coordinates into the target.

        Masks, rectangles, and brush positions are all expressed in document
        terms; an element may sit anywhere and be scaled, so they have to be
        carried into its own pixel space first.

        Returns:
            QTransform: Identity for the background.
        """

        item = self.pixel_target_item()
        if item is None:
            return QTransform()
        inverted, invertible = item.sceneTransform().inverted()
        return inverted if invertible else QTransform()

    def _target_selection_mask(self) -> QImage | None:
        """
        Returns the active selection as a mask in the target's pixel space.

        Returns:
            QImage | None: Mask sized like the target, or None when empty.
        """

        document = self.document_rect()
        document_mask = self._active_selection_mask(
            int(round(document.width())),
            int(round(document.height())),
        )
        if document_mask is None:
            return None

        item = self.pixel_target_item()
        if item is None:
            return document_mask

        target = item.pixmap()
        if target.isNull():
            return None
        mask = QImage(target.size(), QImage.Format.Format_ARGB32)
        mask.fill(QColor(0, 0, 0, 255))
        painter = QPainter(mask)
        painter.setTransform(self._document_to_target())
        painter.drawImage(0, 0, document_mask)
        painter.end()
        return mask

    def selected_cuttable_item(self):
        """
        Returns the one selected element that pixels can be cut out of.

        Only elements that carry their own pixels qualify -- an imported image,
        for instance. A shape has no pixels to remove; changing its outline is a
        different operation.

        Returns:
            QGraphicsPixmapItem | None: The element, or None when the selection
            does not name exactly one suitable element.
        """

        from PySide6.QtWidgets import QGraphicsPixmapItem

        candidates = [
            item
            for item in self._scene.selectedItems()
            if isinstance(item, QGraphicsPixmapItem)
            and item is not self._background_item
        ]
        return candidates[0] if len(candidates) == 1 else None

    def can_cut_from_selected_item(self) -> bool:
        """
        Reports whether cutting out of the selected element is possible.

        Returns:
            bool: True when one suitable element and a selection both exist.
        """

        return self.has_pixel_selection() and self.selected_cuttable_item() is not None

    def cut_selection_from_selected_item(self) -> bool:
        """
        Removes the selected region from the selected element only.

        The picture underneath and every other element stay untouched, which is
        the difference to erasing the selection: that one always works on the
        background.

        Returns:
            bool: True when pixels were removed.
        """

        item = self.selected_cuttable_item()
        if item is None or not self.has_pixel_selection():
            return False

        document = self.document_rect()
        mask = self._active_selection_mask(
            int(round(document.width())),
            int(round(document.height())),
        )
        if mask is None:
            return False

        source = item.pixmap()
        if source.isNull():
            return False
        image = source.toImage().convertToFormat(QImage.Format.Format_ARGB32)

        scene_to_item, invertible = item.sceneTransform().inverted()
        if not invertible:
            return False

        painter = QPainter(image)
        # Paint in scene coordinates so the mask, which describes the document,
        # lines up with an element that may sit anywhere and be scaled.
        painter.setTransform(scene_to_item)
        painter.setClipRegion(region_from_mask(mask))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
        painter.fillRect(document, Qt.GlobalColor.transparent)
        painter.end()

        item.setPixmap(QPixmap.fromImage(image))
        self.clear_pixel_selection()
        self._last_action_label = "Cut out of element"
        self._emit_content_changed("Cut out of element")
        return True

    def clear_annotation_selection(self) -> bool:
        """
        Deselects every selected annotation.

        Returns:
            bool: True when something was deselected.
        """

        if not self._scene.selectedItems():
            return False
        self._scene.clearSelection()
        self._clear_resize_overlay()
        return True

    def has_pending_crop(self) -> bool:
        """
        Indicates whether an editable crop selection is active.

        Returns:
            bool: True when a crop selection exists.
        """

        return self._crop_item is not None and self._crop_item.scene() is self._scene

    def apply_pending_crop(self) -> None:
        """
        Applies current crop selection and removes the crop frame.

        Returns:
            None
        """

        if not self.has_pending_crop():
            return
        crop_rect = self._crop_item.scene_rect()
        self._apply_crop(crop_rect)
        self.crop_applied.emit()

    def cancel_crop(self) -> None:
        """
        Removes active crop selection without changing the image.

        Returns:
            None
        """

        if self._crop_item is not None and self._crop_item.scene() is self._scene:
            self._scene.removeItem(self._crop_item)
        self._crop_item = None
        self._remove_crop_shade_item()
        self._clear_resize_overlay()
        self.crop_selection_changed.emit(False)

    def clear_annotations(self) -> None:
        """
        Removes all annotation items from the scene.

        Returns:
            None
        """

        for item in self._scene.items():
            if item in self._workspace_chrome_items():
                continue
            self._scene.removeItem(item)
        self._crop_item = None
        self._crop_shade_item = None
        self._resize_overlay_item = None
        self._resize_overlay_target = None
        self._pixel_selection_item = None
        self._pixel_selection_outline = None
        self._path_preview_item = None
        self._pixel_selection_path = QPainterPath()
        self._pixel_selection_mask = None
        self._path_selection_points.clear()
        self._cancel_poly_draw()
        self.clear_copy_feedback()
        self.crop_selection_changed.emit(False)

    def has_pixel_selection(self) -> bool:
        """
        Returns whether a pixel selection mask is active.

        Returns:
            bool: True when a non-empty selection exists.
        """

        if self._pixel_selection_mask is not None:
            return mask_has_selection(self._pixel_selection_mask)
        return not self._pixel_selection_path.isEmpty()

    def clear_pixel_selection(self) -> None:
        """
        Clears the active pixel selection mask and overlay.

        Returns:
            None
        """

        self._pixel_selection_path = QPainterPath()
        self._pixel_selection_mask = None
        self._path_selection_points.clear()
        self._remove_path_preview_item()
        self._remove_pixel_selection_overlay()
        self.viewport().update()

    def pixel_selection_path(self) -> QPainterPath:
        """
        Returns a copy of the active pixel selection path.

        Returns:
            QPainterPath: Current selection path.
        """

        return QPainterPath(self._pixel_selection_path)

    def set_erase_mode(self, mode: str) -> None:
        """
        Sets whether Delete erases to transparent or fill color.

        Args:
            mode: ``transparent`` or ``fill``.

        Returns:
            None
        """

        if mode == ERASE_MODE_FILL:
            self._erase_mode = ERASE_MODE_FILL
        else:
            self._erase_mode = ERASE_MODE_TRANSPARENT

    def erase_mode(self) -> str:
        """
        Returns the active erase mode.

        Returns:
            str: Erase mode identifier.
        """

        return self._erase_mode

    def set_wand_tolerance(self, tolerance: int) -> None:
        """
        Sets magic wand color tolerance.

        Args:
            tolerance: Allowed channel delta (0-255).

        Returns:
            None
        """

        self._wand_tolerance = max(0, min(255, int(tolerance)))

    def wand_tolerance(self) -> int:
        """
        Returns the magic wand tolerance.

        Returns:
            int: Tolerance value.
        """

        return self._wand_tolerance

    def set_brush_hardness(self, hardness: float) -> None:
        """
        Sets soft brush / eraser hardness.

        Args:
            hardness: Hardness percentage from 0 (soft) to 100 (hard).

        Returns:
            None
        """

        self._brush_hardness = max(0.0, min(100.0, float(hardness)))

    def brush_hardness(self) -> float:
        """
        Returns the current brush hardness percentage.

        Returns:
            float: Hardness in [0, 100].
        """

        return self._brush_hardness

    def set_eyedropper_target(self, target: str) -> None:
        """
        Sets whether the color picker writes stroke or fill color.

        Args:
            target: ``stroke`` or ``fill``.

        Returns:
            None
        """

        resolved = str(target).strip().lower()
        self._eyedropper_target = "fill" if resolved == "fill" else "stroke"

    def eyedropper_target(self) -> str:
        """
        Returns the color picker target (stroke or fill).

        Returns:
            str: ``stroke`` or ``fill``.
        """

        return self._eyedropper_target

    def _sample_color_at(self, scene_pos: QPointF) -> None:
        """
        Samples a document pixel color into the active style target.

        Args:
            scene_pos: Click position in scene coordinates.

        Returns:
            None
        """

        screenshot = self.screenshot()
        if screenshot.isNull():
            return
        origin = self.document_rect().topLeft()
        ratio = max(1.0, float(screenshot.devicePixelRatio()))
        image = screenshot.toImage()
        image_x = int((scene_pos.x() - origin.x()) * ratio)
        image_y = int((scene_pos.y() - origin.y()) * ratio)
        if image_x < 0 or image_y < 0 or image_x >= image.width() or image_y >= image.height():
            self.status_message.emit("Color Picker: click inside the document.")
            return
        sampled = QColor(image.pixelColor(image_x, image_y))
        if self._eyedropper_target == "fill":
            self._style.fill_color = sampled
            for item in self._selected_annotation_items():
                if bool(item.data(ITEM_ROLE_LOCKED) or False):
                    continue
                annotation_type = str(item.data(ITEM_ROLE_TYPE) or "")
                if annotation_type in STAMP_MARK_TYPES:
                    item.setBrush(sampled)
                    item.setPen(create_stroke_pen(sampled, 0.0))
                elif annotation_type in SHAPE_RECT_TYPES:
                    item.setBrush(sampled)
                elif annotation_type == "step" and isinstance(item, StepBadgeItem):
                    item.setBrush(sampled)
                elif annotation_type == "text" and isinstance(item, StyledTextItem):
                    item.set_colors(fill_color=sampled)
            self.selection_style_changed.emit({"fill_rgba": color_to_list(sampled)})
            self._emit_content_changed("Change fill color")
            return
        self._style.stroke_color = sampled
        for item in self._selected_annotation_items():
            if bool(item.data(ITEM_ROLE_LOCKED) or False):
                continue
            annotation_type = str(item.data(ITEM_ROLE_TYPE) or "")
            if annotation_type in STAMP_MARK_TYPES:
                item.setBrush(sampled)
                item.setPen(create_stroke_pen(sampled, 0.0))
            elif annotation_type in (SHAPE_RECT_TYPES | SHAPE_LINE_TYPES):
                pen = item.pen()
                pen.setColor(sampled)
                item.setPen(pen)
            elif annotation_type == "step" and isinstance(item, StepBadgeItem):
                pen = item.pen()
                pen.setColor(sampled)
                item.setPen(pen)
            elif annotation_type == "text" and isinstance(item, StyledTextItem):
                item.set_colors(stroke_color=sampled)
            elif annotation_type == "text":
                item.setDefaultTextColor(sampled)
        self.selection_style_changed.emit({"stroke_rgba": color_to_list(sampled)})
        self._emit_content_changed("Change border color")

    def set_wand_contiguous(self, contiguous: bool) -> None:
        """
        Sets whether wand selection is contiguous flood-fill.

        Args:
            contiguous: True for connected pixels only.

        Returns:
            None
        """

        self._wand_contiguous = bool(contiguous)

    def wand_contiguous(self) -> bool:
        """
        Returns whether wand uses contiguous matching.

        Returns:
            bool: Contiguous mode flag.
        """

        return self._wand_contiguous

    def set_pixel_selection_path(self, path: QPainterPath, *, add: bool = False) -> None:
        """
        Replaces or unions the pixel selection path.

        Args:
            path: New selection path in document coordinates.
            add: True to union with the existing selection.

        Returns:
            None
        """

        if path.isEmpty():
            if not add:
                self.clear_pixel_selection()
            return
        document = self.document_rect()
        width = max(1, int(document.width()))
        height = max(1, int(document.height()))
        local_path = QPainterPath(path)
        origin = document.topLeft()
        if origin.x() != 0.0 or origin.y() != 0.0:
            local_path.translate(-origin.x(), -origin.y())
        mask = rasterize_path_to_mask(local_path, width, height)
        self.set_pixel_selection_mask(mask, add=add)

    def set_pixel_selection_mask(self, mask: QImage, *, add: bool = False) -> None:
        """
        Replaces or unions the pixel selection mask.

        Args:
            mask: Selection mask in document pixel coordinates.
            add: True to union with the existing selection.

        Returns:
            None
        """

        if mask.isNull() or not mask_has_selection(mask):
            if not add:
                self.clear_pixel_selection()
            return
        if add and self._pixel_selection_mask is not None and mask_has_selection(self._pixel_selection_mask):
            combined = unite_masks(self._pixel_selection_mask, mask)
        else:
            combined = mask.copy()
        self._pixel_selection_mask = combined
        self._pixel_selection_path = path_from_mask_bounds(combined)
        origin = self.document_rect().topLeft()
        if origin.x() != 0.0 or origin.y() != 0.0:
            self._pixel_selection_path.translate(origin)
        self._update_pixel_selection_overlay()

    def scale_document(self, target_width: int, target_height: int) -> bool:
        """
        Resizes the whole document: background pixels and every annotation.

        Annotations are scaled through their serialized models rather than by
        transforming scene items, so geometry, stroke widths, font sizes, and the
        multi-point payloads all stay consistent with the new pixel size.

        Args:
            target_width: New document width in pixels.
            target_height: New document height in pixels.

        Returns:
            bool: True when the document was resized.
        """

        from src.document_scale import clamp_document_size, scale_annotations

        screenshot = self.screenshot()
        if screenshot.isNull():
            return False
        width = clamp_document_size(target_width)
        height = clamp_document_size(target_height)
        if width == screenshot.width() and height == screenshot.height():
            return False

        scale_x = width / max(1, screenshot.width())
        scale_y = height / max(1, screenshot.height())
        annotations = scale_annotations(self.collect_annotations(), scale_x, scale_y)
        scaled = screenshot.scaled(
            width,
            height,
            Qt.AspectRatioMode.IgnoreAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        self.clear_pixel_selection()
        self._set_screenshot_without_view_reset(scaled, reset_base_content=True)
        self.load_annotations(annotations)
        self._blank_document = False
        # The user asked for an exact pixel size, so the auto-fit is suppressed
        # here: an annotation whose halo reaches past the edge would otherwise
        # grow the document again and the result would not be the size requested.
        self._fitting_document = True
        try:
            self._emit_content_changed("Resize image")
        finally:
            self._fitting_document = False
        return True

    def rotate_document(self, *, clockwise: bool) -> bool:
        """
        Turns the whole picture by 90 degrees, annotations included.

        Every item turns with the picture and keeps its place on it. Point
        based shapes store their points in scene coordinates, so those points
        are turned directly; all other items turn around their own center.

        Args:
            clockwise: True to rotate right, False to rotate left.

        Returns:
            bool: True when the picture was rotated.
        """

        screenshot = self.screenshot()
        if screenshot.isNull():
            return False
        self.cancel_crop()
        self.clear_pixel_selection()
        width = float(screenshot.width())
        height = float(screenshot.height())

        def turned(point: QPointF) -> QPointF:
            """Maps one point of the old picture onto the rotated one."""
            if clockwise:
                return QPointF(height - point.y(), point.x())
            return QPointF(point.y(), width - point.x())

        angle = 90.0 if clockwise else -90.0
        chrome = (*self._workspace_chrome_items(), self._resize_overlay_item)
        models: list[AnnotationModel] = []
        for item in self._scene.items():
            if item in chrome or annotation_from_item(item) is None:
                continue
            if isinstance(item, PolyPathItem):
                model = annotation_from_item(item)
                points = [turned(QPointF(x, y)) for x, y in model.payload["points"]]
                model.payload["points"] = [[point.x(), point.y()] for point in points]
                left = min(point.x() for point in points)
                top = min(point.y() for point in points)
                model.x, model.y = left, top
                model.width = max(point.x() for point in points) - left
                model.height = max(point.y() for point in points) - top
            else:
                target = turned(item.mapToScene(item.boundingRect().center()))
                stored = item.data(ITEM_ROLE_TRANSFORM)
                transform = dict(stored) if isinstance(stored, dict) else {}
                apply_item_transform(
                    item,
                    rotation=(float(transform.get("rotation", 0.0)) + angle) % 360.0,
                    mirror_h=bool(transform.get("mirror_h", False)),
                    mirror_v=bool(transform.get("mirror_v", False)),
                    skew_x=float(transform.get("skew_x", 0.0)),
                    skew_y=float(transform.get("skew_y", 0.0)),
                    base_scale_x=float(transform.get("base_scale_x", 1.0)),
                    base_scale_y=float(transform.get("base_scale_y", 1.0)),
                )
                offset = target - item.mapToScene(item.boundingRect().center())
                item.setPos(item.pos() + offset)
                model = annotation_from_item(item)
            models.append(model)
        models.reverse()

        rotated = screenshot.transformed(QTransform().rotate(angle))
        self.clear_annotations()
        self._set_screenshot_without_view_reset(rotated, reset_base_content=True)
        self.load_annotations(models)
        self._blank_document = False
        if self._fitted_scale is not None:
            self._fit_whole_image()
        # Nothing may grow the page: the picture keeps exactly its pixel size.
        self._fitting_document = True
        try:
            self._emit_content_changed("Rotate image")
        finally:
            self._fitting_document = False
        return True

    def flatten_annotations(self) -> None:
        """
        Burns all annotations into the screenshot and clears editable items.

        Returns:
            None
        """

        composited = self.export_composited_pixmap()
        if composited.isNull():
            return
        self._set_screenshot_without_view_reset(composited, reset_base_content=True)
        self.clear_annotations()
        self.clear_pixel_selection()
        self._blank_document = False
        self._emit_content_changed("Flatten annotations")

    def erase_pixel_selection(self) -> bool:
        """
        Erases the screenshot inside the active pixel selection.

        Returns:
            bool: True when pixels were modified.
        """

        if not self.has_pixel_selection():
            return False
        if self.has_unpaintable_selection():
            self.status_message.emit(UNPAINTABLE_TARGET_MESSAGE)
            return False
        target = self._target_pixmap()
        if target.isNull():
            return False
        image = target.toImage()
        mask = self._target_selection_mask()
        if mask is None:
            return False
        if self._erase_mode == ERASE_MODE_FILL:
            image = paint_mask_on_image(image, mask, QColor(self._style.fill_color))
        else:
            image = paint_mask_on_image(
                image,
                mask,
                QColor(0, 0, 0, 0),
                erase_transparent=True,
            )
        self._set_target_pixmap(QPixmap.fromImage(image))
        self._emit_content_changed(f"Erase selection{self._target_label_suffix()}")
        return True

    def fill_pixel_selection(self) -> bool:
        """
        Fills the active pixel selection with the current fill color.

        Returns:
            bool: True when pixels were modified.
        """

        if not self.has_pixel_selection():
            self.status_message.emit("Select an area first, then use Fill.")
            return False
        if self.has_unpaintable_selection():
            self.status_message.emit(UNPAINTABLE_TARGET_MESSAGE)
            return False
        target = self._target_pixmap()
        if target.isNull():
            return False
        image = target.toImage().convertToFormat(QImage.Format.Format_ARGB32)
        mask = self._target_selection_mask()
        if mask is None or not mask_has_selection(mask):
            self.status_message.emit("Select an area first, then use Fill.")
            return False
        fill = QColor(self._style.fill_color)
        image = paint_mask_on_image(image, mask, fill)
        self._set_target_pixmap(QPixmap.fromImage(image))
        self._emit_content_changed(f"Fill selection{self._target_label_suffix()}")
        message = (
            f"Filled selection with Fill color "
            f"(RGBA {fill.red()},{fill.green()},{fill.blue()},{fill.alpha()})."
        )
        if fill.alpha() < 80:
            message += " Raise Fill opacity in the toolbar if it looks too faint."
        self.status_message.emit(message)
        return True

    def _active_selection_mask(self, width: int, height: int) -> QImage | None:
        """
        Returns the current selection as an image-space mask.

        Args:
            width: Expected mask width.
            height: Expected mask height.

        Returns:
            QImage | None: Selection mask, or None when empty.
        """

        if self._pixel_selection_mask is not None and mask_has_selection(self._pixel_selection_mask):
            mask = self._pixel_selection_mask
            if mask.width() == width and mask.height() == height:
                return mask
            scaled = QImage(width, height, QImage.Format.Format_ARGB32)
            scaled.fill(Qt.GlobalColor.transparent)
            painter = QPainter(scaled)
            painter.drawImage(0, 0, mask)
            painter.end()
            return scaled
        if self._pixel_selection_path.isEmpty():
            return None
        local_path = QPainterPath(self._pixel_selection_path)
        origin = self.document_rect().topLeft()
        if origin.x() != 0.0 or origin.y() != 0.0:
            local_path.translate(-origin.x(), -origin.y())
        return rasterize_path_to_mask(local_path, width, height)

    def _begin_brush_stroke(self) -> None:
        """
        Prepares a reusable paint buffer for one brush/eraser stroke.

        Full screenshot copies are expensive on large captures. Doing the
        pixmap→image conversion once per stroke keeps the UI responsive.

        Returns:
            None
        """

        if self.has_unpaintable_selection():
            self.status_message.emit(UNPAINTABLE_TARGET_MESSAGE)
            self._brush_paint_image = None
            self._brush_clip_region = None
            return

        # Pinned for the whole stroke: letting the target change mid-stroke
        # would write the second half into a different picture.
        self._brush_target_item = self.pixel_target_item()
        target = self._target_pixmap()
        if target.isNull():
            self._brush_paint_image = None
            self._brush_clip_region = None
            return

        self._brush_paint_image = target.toImage().convertToFormat(
            QImage.Format.Format_ARGB32
        )
        self._brush_image_origin = QPointF(self.document_rect().topLeft())
        self._brush_image_ratio = max(1.0, float(target.devicePixelRatio()))
        self._brush_document_to_target = self._brush_stroke_transform()
        self._brush_clip_region = None
        if self.has_pixel_selection() and self._brush_paint_image is not None:
            mask = self._target_selection_mask()
            if mask is not None and mask_has_selection(mask):
                self._brush_clip_region = region_from_mask(mask)
        self._brush_pixmap_sync_timer.restart()

    def _finish_brush_stroke(self, *, commit: bool) -> None:
        """
        Ends an active brush stroke, syncs pixels, and releases the mouse grab.

        Args:
            commit: True to push one undo history entry for the stroke.

        Returns:
            None
        """

        was_painting = self._brush_painting
        erase_mode = self._brush_erase_mode
        if self._brush_paint_image is not None:
            self._sync_brush_pixmap(force=True)
        self._brush_paint_image = None
        self._brush_clip_region = None
        self._brush_painting = False
        self._brush_last_pos = None
        self._brush_stroke_dirty = False
        grabber = QWidget.mouseGrabber()
        if grabber is self.viewport() or grabber is self:
            grabber.releaseMouse()
        if was_painting and commit:
            label = "Eraser stroke" if erase_mode else "Brush stroke"
            self._emit_content_changed(label)

    def _brush_stroke_transform(self) -> QTransform:
        """
        Returns the document-to-target mapping used for one brush stroke.

        Returns:
            QTransform: Mapping that also accounts for a high-resolution
            background, where image pixels and document units differ.
        """

        if self.pixel_target_item() is not None:
            return self._document_to_target()
        origin = QPointF(self.document_rect().topLeft())
        transform = QTransform()
        transform.scale(self._brush_image_ratio, self._brush_image_ratio)
        transform.translate(-origin.x(), -origin.y())
        return transform

    def _sync_brush_pixmap(self, *, force: bool = False) -> None:
        """
        Pushes the in-memory brush buffer to the scene pixmap.

        Args:
            force: True to sync immediately; otherwise throttles to ~30 FPS.

        Returns:
            None
        """

        if self._brush_paint_image is None or self._brush_paint_image.isNull():
            return
        if not force and self._brush_pixmap_sync_timer.isValid():
            if self._brush_pixmap_sync_timer.elapsed() < 33:
                return
        painted = QPixmap.fromImage(self._brush_paint_image)
        painted.setDevicePixelRatio(self._brush_image_ratio)
        target = getattr(self, "_brush_target_item", None)
        if target is None:
            self._background_item.setPixmap(painted)
        else:
            target.setPixmap(painted)
        self._brush_pixmap_sync_timer.restart()

    def _paint_brush_segment(self, start: QPointF, end: QPointF) -> None:
        """
        Paints one freehand brush or eraser segment onto the screenshot.

        Uses the Border color (including alpha) and Width as brush size. Softness
        comes from brush hardness. When a pixel selection is active, painting is
        clipped to that selection. Painting reuses one image buffer for the whole
        stroke so large screenshots do not freeze the desktop.

        Args:
            start: Segment start in document coordinates.
            end: Segment end in document coordinates.

        Returns:
            None
        """

        if self._brush_paint_image is None or self._brush_paint_image.isNull():
            self._begin_brush_stroke()
        image = self._brush_paint_image
        if image is None or image.isNull():
            return

        origin = self._brush_image_origin
        ratio = self._brush_image_ratio

        transform = getattr(self, "_brush_document_to_target", None)

        def to_image_point(point: QPointF) -> QPointF:
            """Carries one document position into the target's pixel space."""
            if transform is not None:
                return transform.map(point)
            return QPointF(
                (point.x() - origin.x()) * ratio,
                (point.y() - origin.y()) * ratio,
            )

        start_px = to_image_point(start)
        end_px = to_image_point(end)
        brush_width = max(1.0, float(self._style.stroke_width) * ratio)
        radius = brush_width / 2.0
        color = QColor(self._style.stroke_color)

        paint_soft_brush_segment(
            image,
            start_px,
            end_px,
            radius=radius,
            color=color,
            hardness=self._brush_hardness,
            erase=self._brush_erase_mode,
            clip_region=self._brush_clip_region,
        )

        force_preview = (
            not self._brush_painting
            or not self._brush_stroke_dirty
            or not self._brush_pixmap_sync_timer.isValid()
        )
        self._brush_stroke_dirty = True
        # Interactive strokes throttle live previews; final sync is forced on finish.
        self._sync_brush_pixmap(force=force_preview)
        if not self._brush_painting:
            # One-shot paints (e.g. tests / programmatic calls) must not keep the buffer.
            self._brush_paint_image = None
            self._brush_clip_region = None

    def _apply_wand_at(self, scene_pos: QPointF, *, add: bool) -> None:
        """
        Builds a magic-wand selection from a document click.

        Args:
            scene_pos: Click position in scene coordinates.
            add: True to add to the existing selection.

        Returns:
            None
        """

        screenshot = self.screenshot()
        if screenshot.isNull():
            return
        origin = self.document_rect().topLeft()
        ratio = max(1.0, float(screenshot.devicePixelRatio()))
        image = screenshot.toImage()
        image_x = int((scene_pos.x() - origin.x()) * ratio)
        image_y = int((scene_pos.y() - origin.y()) * ratio)
        mask = build_wand_mask_image(
            image,
            image_x,
            image_y,
            self._wand_tolerance,
            contiguous=self._wand_contiguous,
        )
        if not mask_has_selection(mask):
            self.status_message.emit("Magic Wand found no matching pixels.")
            return
        # Keep mask in document/logical pixel space for overlay and painting.
        if abs(ratio - 1.0) > 0.001:
            logical_size = screenshot.size()
            mask = mask.scaled(
                logical_size,
                Qt.AspectRatioMode.IgnoreAspectRatio,
                Qt.TransformationMode.FastTransformation,
            )
        count_text = mask.text("selection_count")
        self.set_pixel_selection_mask(mask, add=add)
        if count_text.isdigit():
            self.status_message.emit(f"Magic Wand selected {count_text} pixels.")
        else:
            self.status_message.emit("Magic Wand selection ready.")

    def _ensure_pixel_selection_overlay(self) -> None:
        """
        Creates dimmed outside-mask and marching-ants outline items.

        Returns:
            None
        """

        if self._pixel_selection_item is None:
            self._pixel_selection_item = QGraphicsPixmapItem()
            self._pixel_selection_item.setZValue(880)
            self._pixel_selection_item.setFlag(
                QGraphicsItem.GraphicsItemFlag.ItemIsSelectable,
                False,
            )
            self._pixel_selection_item.setFlag(
                QGraphicsItem.GraphicsItemFlag.ItemIsMovable,
                False,
            )
            self._scene.addItem(self._pixel_selection_item)
        if self._pixel_selection_outline is None:
            self._pixel_selection_outline = QGraphicsPathItem()
            self._pixel_selection_outline.setZValue(881)
            ants = QPen(QColor(255, 255, 255, 230), 1.2, Qt.PenStyle.DashLine)
            ants.setCosmetic(True)
            ants.setDashPattern([4.0, 3.0])
            self._pixel_selection_outline.setPen(ants)
            self._pixel_selection_outline.setBrush(Qt.BrushStyle.NoBrush)
            self._pixel_selection_outline.setFlag(
                QGraphicsItem.GraphicsItemFlag.ItemIsSelectable,
                False,
            )
            self._pixel_selection_outline.setFlag(
                QGraphicsItem.GraphicsItemFlag.ItemIsMovable,
                False,
            )
            self._scene.addItem(self._pixel_selection_outline)

    def _remove_pixel_selection_overlay(self) -> None:
        """
        Removes pixel selection overlay items from the scene.

        Returns:
            None
        """

        if self._pixel_selection_item is not None:
            if self._pixel_selection_item.scene() is self._scene:
                self._scene.removeItem(self._pixel_selection_item)
            self._pixel_selection_item = None
        if self._pixel_selection_outline is not None:
            if self._pixel_selection_outline.scene() is self._scene:
                self._scene.removeItem(self._pixel_selection_outline)
            self._pixel_selection_outline = None

    def _update_pixel_selection_overlay(self) -> None:
        """
        Refreshes the dimmed outside mask for the active selection.

        Returns:
            None
        """

        if not self.has_pixel_selection():
            self._remove_pixel_selection_overlay()
            return
        document = self.document_rect()
        mask = self._active_selection_mask(int(document.width()), int(document.height()))
        if mask is None or not mask_has_selection(mask):
            self._remove_pixel_selection_overlay()
            return
        self._ensure_pixel_selection_overlay()
        assert self._pixel_selection_item is not None
        assert self._pixel_selection_outline is not None
        overlay = build_selection_overlay_pixmap(mask)
        self._pixel_selection_item.setPixmap(overlay)
        self._pixel_selection_item.setPos(document.topLeft())
        self._pixel_selection_outline.setPath(self._pixel_selection_path)

    def _remove_path_preview_item(self) -> None:
        """
        Removes the in-progress lasso preview item.

        Returns:
            None
        """

        if self._path_preview_item is None:
            return
        self._scene.removeItem(self._path_preview_item)
        self._path_preview_item = None

    def _update_path_preview(self, cursor: QPointF | None = None) -> None:
        """
        Updates the lasso rubber-band preview.

        Args:
            cursor: Optional live cursor point.

        Returns:
            None
        """

        if not self._path_selection_points:
            self._remove_path_preview_item()
            return
        path = QPainterPath()
        path.moveTo(self._path_selection_points[0])
        for point in self._path_selection_points[1:]:
            path.lineTo(point)
        if cursor is not None:
            path.lineTo(cursor)
        if self._path_preview_item is None:
            self._path_preview_item = QGraphicsPathItem()
            self._path_preview_item.setZValue(882)
            pen = QPen(QColor(52, 152, 219, 230), 1.5, Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            self._path_preview_item.setPen(pen)
            self._path_preview_item.setBrush(QColor(52, 152, 219, 40))
            self._path_preview_item.setFlag(
                QGraphicsItem.GraphicsItemFlag.ItemIsSelectable,
                False,
            )
            self._scene.addItem(self._path_preview_item)
        self._path_preview_item.setPath(path)

    def _close_path_selection(self, *, add: bool) -> None:
        """
        Finalizes the lasso polygon into a pixel selection.

        Args:
            add: True to union with the existing selection.

        Returns:
            None
        """

        path = polygon_selection_path(self._path_selection_points)
        self._path_selection_points.clear()
        self._remove_path_preview_item()
        if path.isEmpty():
            return
        self.set_pixel_selection_path(path, add=add)

    def _begin_freehand_stroke(self, scene_pos: QPointF) -> None:
        """
        Starts recording a freehand stroke at the press position.

        Reuses the multi-point preview machinery of the poly tools; only the
        trigger differs -- a drag instead of one click per vertex.

        Args:
            scene_pos: Press position in scene coordinates.

        Returns:
            None
        """

        self._poly_draw_points = [QPointF(scene_pos)]
        self._poly_preview_item = PolyPathItem(Tool.FREEHAND, self._poly_draw_points)
        self._poly_preview_item.setPen(create_pen(self._style))
        self._poly_preview_item.setBrush(QColor(0, 0, 0, 0))
        self._poly_preview_item.setFlag(
            QGraphicsItem.GraphicsItemFlag.ItemIsSelectable,
            False,
        )
        self._scene.addItem(self._poly_preview_item)

    def _extend_freehand_stroke(self, scene_pos: QPointF) -> None:
        """
        Appends one sampled position to the stroke being drawn.

        Positions closer than one step to their predecessor are dropped: a drag
        reports far more positions than a stroke needs, and recording all of
        them bloats the annotation without adding shape.

        Args:
            scene_pos: Sampled position in scene coordinates.

        Returns:
            None
        """

        if not self._poly_draw_points:
            return
        recorded = [(point.x(), point.y()) for point in self._poly_draw_points]
        if not should_append_point(
            recorded,
            (scene_pos.x(), scene_pos.y()),
            min_distance=FREEHAND_MIN_POINT_DISTANCE,
        ):
            return
        self._poly_draw_points.append(QPointF(scene_pos))
        if self._poly_preview_item is not None:
            self._poly_preview_item.set_points(self._poly_draw_points)

    def _append_poly_draw_point(self, scene_pos: QPointF) -> None:
        """
        Adds one vertex while drawing a polyline, polygon, or bent arrow.

        Args:
            scene_pos: Vertex in scene coordinates.

        Returns:
            None
        """

        if not self._poly_draw_points:
            self._poly_draw_points = [scene_pos]
            pen = create_pen(self._style)
            self._poly_preview_item = PolyPathItem(self._tool, self._poly_draw_points)
            self._poly_preview_item.setPen(pen)
            if self._tool == Tool.POLYGON:
                self._poly_preview_item.setBrush(self._style.fill_color)
            else:
                self._poly_preview_item.setBrush(QColor(0, 0, 0, 0))
            self._poly_preview_item.setFlag(
                QGraphicsItem.GraphicsItemFlag.ItemIsSelectable,
                False,
            )
            self._poly_preview_item.setFlag(
                QGraphicsItem.GraphicsItemFlag.ItemIsMovable,
                False,
            )
            self._scene.addItem(self._poly_preview_item)
            self.status_message.emit(
                "Click to add points · Double-click or Enter to finish · Esc to cancel"
            )
            return
        self._poly_draw_points.append(scene_pos)
        if self._poly_preview_item is not None:
            self._poly_preview_item.set_points(self._poly_draw_points)

    def _update_poly_preview(self, cursor_scene_pos: QPointF) -> None:
        """
        Shows a rubber-band segment from the last committed vertex to the cursor.

        Args:
            cursor_scene_pos: Current cursor position in scene coordinates.

        Returns:
            None
        """

        if not self._poly_draw_points or self._poly_preview_item is None:
            return
        preview_points = list(self._poly_draw_points) + [cursor_scene_pos]
        self._poly_preview_item.set_points(preview_points)

    def _cancel_poly_draw(self) -> None:
        """
        Aborts an in-progress multi-point shape without committing.

        Returns:
            None
        """

        if self._poly_preview_item is not None and self._poly_preview_item.scene() is self._scene:
            self._scene.removeItem(self._poly_preview_item)
        self._poly_preview_item = None
        self._poly_draw_points = []

    def _finalize_poly_draw(self) -> None:
        """
        Commits the in-progress multi-point annotation to the scene.

        Returns:
            None
        """

        points = list(self._poly_draw_points)
        kind = self._tool
        min_points = 3 if kind == Tool.POLYGON else 2
        if self._poly_preview_item is not None and self._poly_preview_item.scene() is self._scene:
            self._scene.removeItem(self._poly_preview_item)
        self._poly_preview_item = None
        self._poly_draw_points = []
        if len(points) < min_points:
            return
        # Drop a duplicated closing vertex often introduced by double-click.
        if len(points) >= 2 and (points[-1] - points[-2]).manhattanLength() < 0.5:
            points = points[:-1]
        if len(points) < min_points:
            return
        item = PolyPathItem(kind, points)
        item.setPen(create_pen(self._style))
        if kind == Tool.POLYGON:
            item.setBrush(self._style.fill_color)
        else:
            item.setBrush(QColor(0, 0, 0, 0))
        configure_graphics_item(item, kind)
        self._scene.addItem(item)
        self._select_annotation_item(item)
        draw_names = {
            Tool.POLYLINE: "Draw polyline",
            Tool.FREEHAND: "Draw freehand",
            Tool.POLYGON: "Draw polygon",
            Tool.BENT_ARROW: "Draw bent arrow",
        }
        self._emit_content_changed(draw_names.get(kind, "Draw annotation"))

    def collect_annotations(self) -> list[AnnotationModel]:
        """
        Serializes all current annotation items.

        Returns:
            list[AnnotationModel]: Serialized annotations.
        """

        models: list[AnnotationModel] = []
        for item in self._scene.items():
            if item in self._workspace_chrome_items():
                continue
            if item is self._crop_item:
                continue
            if item is self._crop_shade_item:
                continue
            if item is self._resize_overlay_item:
                continue
            annotation = annotation_from_item(item)
            if annotation is not None:
                models.append(annotation)
        models.reverse()
        return models

    def collect_selected_annotations(self) -> list[AnnotationModel]:
        """
        Serializes currently selected annotation items.

        Returns:
            list[AnnotationModel]: Selected annotations in scene order.
        """

        models: list[AnnotationModel] = []
        for item in self._selected_annotation_items():
            annotation = annotation_from_item(item)
            if annotation is not None:
                models.append(annotation)
        return models

    def has_selected_annotations(self) -> bool:
        """
        Indicates whether at least one annotation is selected.

        Returns:
            bool: True when a drawable selection exists.
        """

        return bool(self._selected_annotation_items())

    def selected_annotations_bounds(self) -> QRectF:
        """
        Returns the union bounds of currently selected annotations.

        Returns:
            QRectF: Scene-space bounding rectangle, empty when nothing selected.
        """

        return union_rect(self._item_scene_rect(item) for item in self._selected_annotation_items())

    def render_selection_image(self):
        """
        Renders the current selection onto a transparent, tightly cropped image.

        Returns:
            QImage | None: Picture of the selected objects, or None when nothing
            is selected or the selection has no drawable bounds.
        """

        from src.annotation_render import render_items_to_image

        return render_items_to_image(self._selected_annotation_items())

    def load_annotations(self, models: list[AnnotationModel]) -> None:
        """
        Clears and rebuilds annotation items from models.

        Args:
            models: Annotation list.

        Returns:
            None
        """

        self.clear_annotations()
        for model in models:
            add_annotation_to_scene(self._scene, model)

    def export_composited_pixmap(
        self,
        scale: float = 1.0,
        background: QColor | None = None,
    ) -> QPixmap:
        """
        Renders screenshot and all annotations into a single pixmap.

        Args:
            scale: Output scale factor (1.0 = @1x, 2.0 = @2x, 3.0 = @3x).
            background: Optional opaque matte color. When set, transparent pixels
                are filled with this color (useful for JPEG). When None, alpha is
                preserved.

        Returns:
            QPixmap: Composited output.
        """

        rect = self.document_rect().toRect()
        resize_overlay_was_visible = False
        if self._resize_overlay_item is not None:
            resize_overlay_was_visible = self._resize_overlay_item.isVisible()
            self._resize_overlay_item.setVisible(False)
        copy_feedback_was_visible = False
        if self._copy_feedback_item is not None:
            copy_feedback_was_visible = self._copy_feedback_item.isVisible()
            self._copy_feedback_item.setVisible(False)
        pixel_shade_was_visible = False
        pixel_outline_was_visible = False
        if self._pixel_selection_item is not None:
            pixel_shade_was_visible = self._pixel_selection_item.isVisible()
            self._pixel_selection_item.setVisible(False)
        if self._pixel_selection_outline is not None:
            pixel_outline_was_visible = self._pixel_selection_outline.isVisible()
            self._pixel_selection_outline.setVisible(False)
        path_preview_was_visible = False
        if self._path_preview_item is not None:
            path_preview_was_visible = self._path_preview_item.isVisible()
            self._path_preview_item.setVisible(False)
        matte_was_visible = self._document_matte_item.isVisible()
        shadow_was_visible = self._document_shadow_item.isVisible()
        workspace_was_visible = self._workspace_item.isVisible()
        self._document_matte_item.setVisible(False)
        self._document_shadow_item.setVisible(False)
        self._workspace_item.setVisible(False)

        resolved_scale = max(0.25, min(8.0, float(scale)))
        out_size = QRect(0, 0, max(1, int(round(rect.width() * resolved_scale))), max(1, int(round(rect.height() * resolved_scale))))
        image = QImage(out_size.size(), QImage.Format.Format_ARGB32)
        image.fill(Qt.GlobalColor.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        self._scene.render(painter, QRectF(image.rect()), QRectF(rect))
        painter.end()
        if background is not None and background.isValid():
            matted = QImage(image.size(), QImage.Format.Format_ARGB32)
            matted.fill(background)
            matte_painter = QPainter(matted)
            matte_painter.drawImage(0, 0, image)
            matte_painter.end()
            image = matted
        if self._resize_overlay_item is not None:
            self._resize_overlay_item.setVisible(resize_overlay_was_visible)
        if self._copy_feedback_item is not None:
            self._copy_feedback_item.setVisible(copy_feedback_was_visible)
        if self._pixel_selection_item is not None:
            self._pixel_selection_item.setVisible(pixel_shade_was_visible)
        if self._pixel_selection_outline is not None:
            self._pixel_selection_outline.setVisible(pixel_outline_was_visible)
        if self._path_preview_item is not None:
            self._path_preview_item.setVisible(path_preview_was_visible)
        self._document_matte_item.setVisible(matte_was_visible)
        self._document_shadow_item.setVisible(shadow_was_visible)
        self._workspace_item.setVisible(workspace_was_visible)
        return QPixmap.fromImage(image)

    def flash_copy_feedback(self, target_rect: QRectF | None = None) -> None:
        """
        Shows a temporary dashed frame around the copied region.

        Args:
            target_rect: Optional scene rectangle to highlight. Uses the full
                document frame when omitted.

        Returns:
            None
        """

        document_rect = target_rect if target_rect is not None else self.document_rect()
        if document_rect.isNull() or document_rect.width() < 1.0 or document_rect.height() < 1.0:
            return

        self.clear_copy_feedback()
        accent_hex, _ = get_editor_accent_colors()
        accent = QColor(accent_hex)
        frame_rect = document_rect.adjusted(-3.0, -3.0, 3.0, 3.0)
        item = QGraphicsRectItem(frame_rect)
        pen = QPen(accent, 2.5, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        pen.setDashPattern([7.0, 5.0])
        item.setPen(pen)
        fill = QColor(accent)
        fill.setAlpha(40)
        item.setBrush(QBrush(fill))
        item.setZValue(12000)
        item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self._scene.addItem(item)
        self._copy_feedback_item = item
        self._copy_feedback_dash_offset = 0.0
        self._copy_feedback_ticks = 0
        self._copy_feedback_timer.start()

    def clear_copy_feedback(self) -> None:
        """
        Removes the temporary copy-feedback frame from the scene.

        Returns:
            None
        """

        self._copy_feedback_timer.stop()
        if self._copy_feedback_item is not None and self._copy_feedback_item.scene() is self._scene:
            self._scene.removeItem(self._copy_feedback_item)
        self._copy_feedback_item = None
        self._copy_feedback_dash_offset = 0.0
        self._copy_feedback_ticks = 0

    def _on_copy_feedback_tick(self) -> None:
        """
        Animates the copy-feedback frame and removes it after a short delay.

        Returns:
            None
        """

        if self._copy_feedback_item is None:
            self._copy_feedback_timer.stop()
            return

        self._copy_feedback_ticks += 1
        self._copy_feedback_dash_offset += 1.8
        pen = self._copy_feedback_item.pen()
        pen.setDashOffset(self._copy_feedback_dash_offset)
        self._copy_feedback_item.setPen(pen)

        # Fade the fill after the first half of the animation.
        if self._copy_feedback_ticks >= 18:
            brush = self._copy_feedback_item.brush()
            color = brush.color()
            color.setAlpha(max(0, color.alpha() - 4))
            brush.setColor(color)
            self._copy_feedback_item.setBrush(brush)

        # ~1.4s at 40ms interval.
        if self._copy_feedback_ticks >= 35:
            self.clear_copy_feedback()

    # Each consecutive paste of the same content steps down-right by this much,
    # so repeated Ctrl+V produces a visible stack instead of one copy hiding
    # every earlier one.
    PASTE_CASCADE_STEP = 16.0

    def select_entire_document(self) -> bool:
        """
        Marks the whole document as the pixel selection.

        Returns:
            bool: True when a selection was set.
        """

        rect = self.document_rect()
        if rect.isEmpty():
            return False
        path = QPainterPath()
        path.addRect(rect)
        self.set_pixel_selection_path(path)
        return True

    def copy_pixel_selection_pixmap(self) -> QPixmap:
        """
        Renders the active pixel selection as a standalone image.

        Everything outside the selection path stays transparent, so a lasso or
        magic-wand cutout keeps its shape rather than becoming its bounding box.

        Returns:
            QPixmap: The cut-out, or a null pixmap when nothing is selected.
        """

        if not self.has_pixel_selection():
            return QPixmap()
        path = self.pixel_selection_path()
        bounds = path.boundingRect().toAlignedRect()
        document = self.document_rect().toRect()
        bounds = bounds.intersected(document)
        if bounds.isEmpty():
            return QPixmap()

        source = self.export_composited_pixmap(scale=1.0)
        cut = QPixmap(bounds.size())
        cut.fill(Qt.GlobalColor.transparent)
        painter = QPainter(cut)
        painter.setRenderHint(QPainter.Antialiasing, True)
        painter.translate(-bounds.x(), -bounds.y())
        painter.setClipPath(path)
        painter.drawPixmap(document.topLeft(), source)
        painter.end()
        return cut

    def paste_cascade_offset(self, pixmap: QPixmap) -> QPointF:
        """
        Returns the offset for the next paste of one image.

        Pasting the same clipboard content repeatedly must not drop every copy
        on the same spot, where only the last one is visible.

        Args:
            pixmap: Image about to be pasted.

        Returns:
            QPointF: Offset to apply to the insertion point.
        """

        key = (pixmap.cacheKey(), pixmap.width(), pixmap.height())
        if key != self._paste_cascade_key:
            self._paste_cascade_key = key
            self._paste_cascade_count = 0
        else:
            self._paste_cascade_count += 1
        step = self.PASTE_CASCADE_STEP * self._paste_cascade_count
        return QPointF(step, step)

    def paste_from_clipboard(self, view_pos: QPoint | None = None) -> None:
        """
        Pastes Snappix payloads, text, image, image file, or image URL.

        Args:
            view_pos: Optional view coordinate for insertion.

        Returns:
            None
        """

        clipboard = QGuiApplication.clipboard()
        mime = clipboard.mimeData()
        if self._try_paste_snappix_clipboard(mime):
            return

        scene_pos = (
            self.mapToScene(view_pos) if view_pos is not None else self.mapToScene(self.viewport().rect().center())
        )

        pixmap = self._pixmap_from_clipboard(mime)
        if pixmap is not None and not pixmap.isNull():
            self._paste_image_pixmap(pixmap, scene_pos)
            return

        if mime.hasText():
            text = mime.text().strip()
            if text.lower().startswith(("http://", "https://")) and self._try_paste_image_url(text, scene_pos):
                return
            path_pixmap = self._pixmap_from_local_path_text(text)
            if path_pixmap is not None and not path_pixmap.isNull():
                self._paste_image_pixmap(path_pixmap, scene_pos)
                return
            if text:
                text_item = self._create_text_item(text, scene_pos)
                self._select_annotation_item(text_item)
                self._emit_content_changed("Paste text")

    def _try_paste_snappix_clipboard(self, mime) -> bool:
        """
        Pastes Snappix annotation or drawing-area clipboard payloads.

        Args:
            mime: Clipboard MIME data.

        Returns:
            bool: True when a Snappix payload was pasted.
        """

        if mime is None:
            return False

        if mime.hasFormat(_ANNOTATIONS_CLIPBOARD_MIME):
            raw_data = bytes(mime.data(_ANNOTATIONS_CLIPBOARD_MIME))
            try:
                payload = json.loads(raw_data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return False
            annotations_data = payload.get("annotations")
            if isinstance(annotations_data, list):
                annotations = [
                    AnnotationModel.from_dict(item)
                    for item in annotations_data
                    if isinstance(item, dict)
                ]
                if annotations and self.merge_annotations_payload(annotations):
                    return True

        if mime.hasFormat(_CANVAS_CLIPBOARD_MIME):
            raw_data = bytes(mime.data(_CANVAS_CLIPBOARD_MIME))
            try:
                payload = json.loads(raw_data.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                return False
            annotations_data = payload.get("annotations")
            if not isinstance(annotations_data, list):
                return False
            annotations = [
                AnnotationModel.from_dict(item)
                for item in annotations_data
                if isinstance(item, dict)
            ]
            if str(payload.get("kind") or "") == "annotations":
                return bool(annotations) and self.merge_annotations_payload(annotations)

            screenshot_data = payload.get("screenshot_png_base64")
            if not isinstance(screenshot_data, str) or not screenshot_data:
                return False
            source_screenshot = base64_png_to_pixmap(screenshot_data)
            if source_screenshot.isNull():
                return False
            return self.merge_canvas_payload(source_screenshot, annotations)

        return False

    def keyPressEvent(self, event) -> None:
        """
        Handles canvas-local keys that are not covered by menu actions.

        Args:
            event: Key event.

        Returns:
            None
        """

        if event.modifiers() in {
            Qt.KeyboardModifier.NoModifier,
            Qt.KeyboardModifier.ShiftModifier,
        } and event.key() in {
            Qt.Key.Key_Left,
            Qt.Key.Key_Right,
            Qt.Key.Key_Up,
            Qt.Key.Key_Down,
        }:
            step = 10.0 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1.0
            dx = 0.0
            dy = 0.0
            if event.key() == Qt.Key.Key_Left:
                dx = -step
            elif event.key() == Qt.Key.Key_Right:
                dx = step
            elif event.key() == Qt.Key.Key_Up:
                dy = -step
            elif event.key() == Qt.Key.Key_Down:
                dy = step
            if self.nudge_selected_items(dx, dy):
                return
            # With nothing selected to move, Left and Right page through the
            # images of the folder; the editor decides whether this tab has one.
            if (
                event.modifiers() == Qt.KeyboardModifier.NoModifier
                and event.key() in {Qt.Key.Key_Left, Qt.Key.Key_Right}
                and not self._selected_annotation_items()
            ):
                self.navigate_requested.emit(-1 if event.key() == Qt.Key.Key_Left else 1)
                event.accept()
                return
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and self._tool in POLY_DRAW_TOOLS:
            if len(self._poly_draw_points) >= (3 if self._tool == Tool.POLYGON else 2):
                self._finalize_poly_draw()
                return
        if event.key() in {Qt.Key.Key_Return, Qt.Key.Key_Enter} and self.has_pending_crop():
            self.apply_pending_crop()
            return
        if event.key() == Qt.Key.Key_Escape:
            if self._brush_painting:
                self._finish_brush_stroke(commit=self._brush_stroke_dirty)
                return
            if self._poly_draw_points:
                self._cancel_poly_draw()
                return
            if self.has_pending_crop():
                self.cancel_crop()
                return
            if self._path_selection_points:
                self._path_selection_points.clear()
                self._remove_path_preview_item()
                return
            if self.has_pixel_selection():
                self.clear_pixel_selection()
                return
            if self._scene.selectedItems():
                # Only once nothing is in progress: Escape first backs out of
                # what is being drawn, then drops the selection, and only with
                # neither of those does it release a locked tool.
                self.clear_annotation_selection()
                return
            self.tool_lock_escape_requested.emit()
            return
        if event.key() == Qt.Key.Key_Delete:
            if self.has_pending_crop() and self._crop_item is not None and self._crop_item.isSelected():
                self.cancel_crop()
                return
            if self.has_pixel_selection():
                self.erase_pixel_selection()
                return
            removed = False
            for item in list(self._scene.selectedItems()):
                if item in self._workspace_chrome_items():
                    continue
                if item is self._crop_item:
                    self.cancel_crop()
                    removed = True
                    continue
                if bool(item.data(ITEM_ROLE_LOCKED) or False):
                    continue
                self._scene.removeItem(item)
                removed = True
            if removed:
                self._emit_content_changed("Delete selection")
            return
        super().keyPressEvent(event)

    def resize_selected_items(self, scale_factor: float) -> bool:
        """
        Resizes currently selected annotations by a scale factor.

        Args:
            scale_factor: Multiplicative resize factor.

        Returns:
            bool: True when at least one item was resized.
        """

        if scale_factor <= 0:
            return False
        changed = False
        for item in self._scene.selectedItems():
            if item in self._non_annotation_scene_items():
                continue
            if bool(item.data(ITEM_ROLE_LOCKED) or False):
                continue
            if self._resize_item_geometry(item, scale_factor):
                changed = True
        if changed:
            self._sync_resize_overlay_with_target()
            self._emit_content_changed("Resize selection")
        return changed

    def _resize_item_geometry(self, item: QGraphicsItem, scale_factor: float) -> bool:
        """
        Applies geometry-based resize to one annotation item.

        Args:
            item: Selected annotation item.
            scale_factor: Multiplicative resize factor.

        Returns:
            bool: True when the item geometry changed.
        """

        annotation_type = str(item.data(ITEM_ROLE_TYPE) or "")
        min_size = 2.0

        if annotation_type in SHAPE_RECT_TYPES:
            shape_item = item
            rect = shape_item.rect()
            center = rect.center()
            new_width = max(min_size, rect.width() * scale_factor)
            new_height = max(min_size, rect.height() * scale_factor)
            shape_item.setRect(
                QRectF(
                    center.x() - (new_width / 2.0),
                    center.y() - (new_height / 2.0),
                    new_width,
                    new_height,
                )
            )
            return True

        if annotation_type in SHAPE_LINE_TYPES:
            line_item = item
            line = line_item.line()
            center = QPointF(
                (line.p1().x() + line.p2().x()) / 2.0,
                (line.p1().y() + line.p2().y()) / 2.0,
            )
            p1 = QPointF(
                center.x() + (line.p1().x() - center.x()) * scale_factor,
                center.y() + (line.p1().y() - center.y()) * scale_factor,
            )
            p2 = QPointF(
                center.x() + (line.p2().x() - center.x()) * scale_factor,
                center.y() + (line.p2().y() - center.y()) * scale_factor,
            )
            line_item.setLine(p1.x(), p1.y(), p2.x(), p2.y())
            return True

        if annotation_type == "text":
            font = QFont(item.font())
            point_size = font.pointSize()
            if point_size <= 0:
                point_size = 16
            font.setPointSize(max(1, int(round(point_size * scale_factor))))
            resized = apply_text_item_font(item, font)
            refresh_item_transform(item)
            return resized

        if annotation_type == "image":
            image_item = item
            pixmap = image_item.pixmap()
            if pixmap.width() <= 0:
                return False
            image_item.setScale(max(0.05, image_item.scale() * scale_factor))
            return True

        return False

    def set_auto_crop_on_shrink(self, enabled: bool) -> None:
        """
        Enables or disables automatic crop when content becomes smaller.

        Expanding the canvas for overflow always remains active.

        Args:
            enabled: True to crop unused margins automatically.

        Returns:
            None
        """

        self._auto_crop_on_shrink = bool(enabled)

    def auto_crop_on_shrink(self) -> bool:
        """
        Returns whether unused canvas margins are cropped automatically.

        Returns:
            bool: True when shrink auto-crop is enabled.
        """

        return bool(self._auto_crop_on_shrink)

    def _content_bounds_rect(self) -> QRectF:
        """
        Computes the tight scene bounds around screenshot base and annotations.

        Returns:
            QRectF: Normalized content bounds used for auto-crop.
        """

        bounds = QRectF(self._base_content_rect())
        for item in self._annotation_items():
            item_bounds = self._item_scene_rect(item).normalized()
            if item_bounds.width() <= 0.0 or item_bounds.height() <= 0.0:
                continue
            if bounds.width() <= 0.0 or bounds.height() <= 0.0:
                bounds = QRectF(item_bounds)
            else:
                bounds = bounds.united(item_bounds)
        return bounds.normalized()

    def _fit_document_to_content(self) -> bool:
        """
        Crops the document so its frame tightly wraps screenshot and drawings.

        Expanding for overflow is always applied. Shrinking unused margins is
        applied only when auto-crop-on-shrink is enabled.

        Returns:
            bool: True when the document geometry changed.
        """

        if self._fitting_document or self.has_pending_crop():
            return False

        content_bounds = self._content_bounds_rect()
        if content_bounds.width() < 1.0 or content_bounds.height() < 1.0:
            return False

        crop_rect = QRect(content_bounds.toAlignedRect())
        if crop_rect.width() < 1:
            crop_rect.setWidth(1)
        if crop_rect.height() < 1:
            crop_rect.setHeight(1)

        current_rect = self.document_rect().toAlignedRect()
        if (
            crop_rect.x() == 0
            and crop_rect.y() == 0
            and crop_rect.width() == current_rect.width()
            and crop_rect.height() == current_rect.height()
        ):
            return False

        document_bounds = QRect(0, 0, current_rect.width(), current_rect.height())
        needs_expand = not document_bounds.contains(crop_rect)
        if not needs_expand and not self._auto_crop_on_shrink:
            return False

        screenshot = self.screenshot()
        if screenshot.isNull():
            return False

        self._fitting_document = True
        try:
            fitted = QImage(crop_rect.size(), QImage.Format.Format_ARGB32)
            fitted.fill(self._background_base_color())
            painter = QPainter(fitted)
            painter.drawPixmap(-crop_rect.x(), -crop_rect.y(), screenshot)
            painter.end()

            shift = QPointF(float(-crop_rect.x()), float(-crop_rect.y()))
            self._set_screenshot_without_view_reset(
                QPixmap.fromImage(fitted),
                reset_base_content=False,
            )
            self._base_content_origin = QPointF(
                self._base_content_origin.x() + shift.x(),
                self._base_content_origin.y() + shift.y(),
            )

            if shift.x() != 0.0 or shift.y() != 0.0:
                for item in self._annotation_items():
                    item.setPos(item.pos() + shift)
                if self._crop_item is not None and self._crop_item.scene() is self._scene:
                    self._crop_item.setPos(self._crop_item.pos() + shift)
                    self._update_crop_shade()
                if (
                    self._resize_overlay_item is not None
                    and self._resize_overlay_item.scene() is self._scene
                ):
                    self._resize_overlay_item.setPos(self._resize_overlay_item.pos() + shift)

            self._sync_resize_overlay_with_target()
            self.viewport().update()
            return True
        finally:
            self._fitting_document = False

    def _background_base_color(self) -> QColor:
        """
        Derives a base background color from the screenshot.

        Returns:
            QColor: Sampled background color.
        """

        screenshot = self.screenshot()
        if screenshot.isNull():
            return QColor(255, 255, 255, 255)
        image = screenshot.toImage()
        if image.isNull():
            return QColor(255, 255, 255, 255)
        return image.pixelColor(0, 0)

    def _apply_background_fill(self, rect: QRectF) -> None:
        """
        Applies selected fill color to a rectangular screenshot area.

        Args:
            rect: Target area in scene coordinates.

        Returns:
            None
        """

        clipped = rect.intersected(self.document_rect()).normalized()
        if clipped.width() < 1 or clipped.height() < 1:
            return
        if self.has_unpaintable_selection():
            self.status_message.emit(UNPAINTABLE_TARGET_MESSAGE)
            return
        target = self._target_pixmap()
        if target.isNull():
            return
        image = target.toImage()
        painter = QPainter(image)
        # Painted in document coordinates so the rectangle lands where it was
        # drawn, whatever the target's own position and scale are.
        painter.setTransform(self._document_to_target())
        painter.fillRect(clipped, self._style.fill_color)
        painter.end()
        self._set_target_pixmap(QPixmap.fromImage(image))
        self._emit_content_changed(f"Fill background{self._target_label_suffix()}")

    def set_blur_block_size(self, block_size: int) -> None:
        """
        Sets the pixel block size used by the blur tool.

        Args:
            block_size: Pixelation block size in pixels.

        Returns:
            None
        """

        self._blur_block_size = max(4, min(int(block_size), 64))

    def blur_block_size(self) -> int:
        """
        Returns the active blur block size.

        Returns:
            int: Blur block size in pixels.
        """

        return self._blur_block_size

    def _apply_region_blur(self, rect: QRectF) -> None:
        """
        Pixelates a rectangular screenshot area for redaction.

        Args:
            rect: Target area in scene coordinates.

        Returns:
            None
        """

        clipped = rect.intersected(self.document_rect()).normalized()
        if clipped.width() < 1 or clipped.height() < 1:
            return
        if self.has_unpaintable_selection():
            self.status_message.emit(UNPAINTABLE_TARGET_MESSAGE)
            return
        target = self._target_pixmap()
        if target.isNull():
            return
        image = target.toImage()
        # Pixelation reads and writes a rectangle of the target image, so the
        # region has to be carried into the target's own pixel space first.
        region = self._document_to_target().mapRect(clipped).toAlignedRect()
        region = region.intersected(image.rect())
        if region.width() < 1 or region.height() < 1:
            return
        blurred = pixelate_qimage_region(image, region, self._blur_block_size)
        self._set_target_pixmap(QPixmap.fromImage(blurred))
        self._emit_content_changed(f"Blur region{self._target_label_suffix()}")

    def duplicate_selected_items(self) -> bool:
        """
        Duplicates the current selection with a small offset.

        Returns:
            bool: True when at least one item was duplicated.
        """

        selected_items = [
            item
            for item in self._scene.selectedItems()
            if item not in self._non_annotation_scene_items()
        ]
        if not selected_items:
            return False

        created_items: list[QGraphicsItem] = []
        for item in selected_items:
            model = annotation_from_item(item)
            if model is None:
                continue
            model.x += 16.0
            model.y += 16.0
            max_z = max(
                (existing.zValue() for existing in self._annotation_items()),
                default=0.0,
            )
            created = add_annotation_to_scene(self._scene, model)
            if created is None:
                continue
            created.setZValue(max_z + 1.0)
            created_items.append(created)
        if not created_items:
            return False
        self._scene.clearSelection()
        for created in created_items:
            created.setSelected(True)
        self._emit_content_changed("Duplicate selection")
        return True

    def bring_selected_forward(self) -> None:
        """
        Moves selected items one step toward the front.

        Returns:
            None
        """

        self._change_selected_z_order(1.0)

    def send_selected_backward(self) -> None:
        """
        Moves selected items one step toward the back.

        Returns:
            None
        """

        self._change_selected_z_order(-1.0)

    def bring_selected_to_front(self) -> None:
        """
        Moves selected items to the topmost z-order.

        Returns:
            None
        """

        selected = self._scene.selectedItems()
        if not selected:
            return
        max_z = max((item.zValue() for item in self._annotation_items()), default=0.0)
        for index, item in enumerate(selected):
            if bool(item.data(ITEM_ROLE_LOCKED) or False):
                continue
            item.setZValue(max_z + 1.0 + index)
        self._emit_content_changed("Bring to front")

    def send_selected_to_back(self) -> None:
        """
        Moves selected items to the lowest z-order.

        Returns:
            None
        """

        selected = self._scene.selectedItems()
        if not selected:
            return
        min_z = min((item.zValue() for item in self._annotation_items()), default=0.0)
        for index, item in enumerate(selected):
            if bool(item.data(ITEM_ROLE_LOCKED) or False):
                continue
            item.setZValue(min_z - 1.0 - index)
        self._emit_content_changed("Send to back")

    def reset_step_counter(self, value: int = 1) -> None:
        """
        Sets the next step badge number.

        Args:
            value: Next step number.

        Returns:
            None
        """

        self._next_step_number = max(1, int(value))
        self._step_counter_overridden = True

    def _next_available_step_number(self) -> int:
        """
        Resolves the next step number while reusing deleted gaps.

        Returns:
            int: Next available step number.
        """

        used_numbers = self._used_step_numbers()
        if (
            self._step_counter_overridden
            and self._next_step_number > 0
            and self._next_step_number not in used_numbers
        ):
            return self._next_step_number
        candidate = 1
        while candidate in used_numbers:
            candidate += 1
        return candidate

    def _used_step_numbers(self) -> set[int]:
        """
        Collects all currently used step numbers from the scene.

        Returns:
            set[int]: Positive step numbers already present on canvas.
        """

        numbers: set[int] = set()
        for item in self._annotation_items():
            if not isinstance(item, StepBadgeItem):
                continue
            number = item.step_number()
            if number > 0:
                numbers.add(number)
        return numbers

    def _change_selected_z_order(self, delta: float) -> None:
        """
        Applies a z-order delta to selected annotation items.

        Args:
            delta: Z-order delta.

        Returns:
            None
        """

        selected = self._scene.selectedItems()
        if not selected:
            return
        changed = False
        for item in selected:
            if bool(item.data(ITEM_ROLE_LOCKED) or False):
                continue
            item.setZValue(item.zValue() + delta)
            changed = True
        if changed:
            self._emit_content_changed("Change layer order")

    def _run_ocr_on_region(self, rect: QRectF) -> None:
        """
        Runs OCR on one screenshot region and copies text to clipboard.

        Args:
            rect: Target region in scene coordinates.

        Returns:
            None
        """

        if not has_tesseract():
            self._emit_content_changed("OCR unavailable: install tesseract-ocr")
            self.status_message.emit("OCR unavailable. Please install tesseract-ocr.")
            return
        clipped = rect.intersected(self.document_rect()).normalized()
        if clipped.width() < 2 or clipped.height() < 2:
            return
        composited = self.export_composited_pixmap()
        if composited.isNull():
            return
        cropped = composited.copy(clipped.toAlignedRect())
        if cropped.isNull():
            return
        text = extract_text_from_png_bytes(pixmap_to_png_bytes(cropped))
        if not text:
            self._last_ocr_copied_text = ""
            self._emit_content_changed("OCR found no text")
            self.status_message.emit("OCR completed, but no text was found.")
            return
        QGuiApplication.clipboard().setText(text)
        self._last_ocr_copied_text = text
        self._emit_content_changed("Copy OCR text")
        # Emit after content_changed so tool-switch / document-footer updates
        # cannot overwrite the recognized-text status.
        self.status_message.emit(format_ocr_copied_status(text))

    def last_ocr_copied_text(self) -> str:
        """
        Returns the text from the most recent successful OCR copy.

        Returns:
            str: Last copied OCR text, or an empty string.
        """

        return self._last_ocr_copied_text

    def _try_paste_image_url(self, url: str, scene_pos: QPointF) -> bool:
        """
        Downloads an image from URL and inserts it on success.

        Args:
            url: Clipboard URL.
            scene_pos: Insert position.

        Returns:
            bool: True when pasted as image.
        """

        try:
            response = requests.get(url, timeout=5)
            response.raise_for_status()
        except Exception:
            return False

        image = QImage()
        if not image.loadFromData(response.content):
            return False
        self._insert_image_pixmap(QPixmap.fromImage(image), scene_pos)
        return True

    def import_image_file(self, file_path: str, view_pos: QPoint | None = None) -> bool:
        """
        Imports one local image file into the document as a movable annotation.

        Args:
            file_path: Absolute or relative path to an image file.
            view_pos: Optional view coordinate for insertion.

        Returns:
            bool: True when the image was imported successfully.
        """

        pixmap = self._load_image_pixmap(Path(file_path))
        if pixmap is None or pixmap.isNull():
            return False
        scene_pos = (
            self.mapToScene(view_pos) if view_pos is not None else self.mapToScene(self.viewport().rect().center())
        )
        self._paste_image_pixmap(pixmap, scene_pos)
        return True

    def insert_imported_image_at_origin(self, pixmap: QPixmap) -> None:
        """
        Places one imported image on the document background at the top-left corner.

        Args:
            pixmap: Image to insert as a movable annotation layer.

        Returns:
            None
        """

        self._insert_image_pixmap(pixmap, QPointF(0.0, 0.0), snap=False)

    def _paste_image_pixmap(self, pixmap: QPixmap, scene_pos: QPointF) -> None:
        """
        Inserts one image and applies blank-canvas sizing rules when needed.

        Args:
            pixmap: Image to insert.
            scene_pos: Target position in scene coordinates.

        Returns:
            None
        """

        scene_pos = scene_pos + self.paste_cascade_offset(pixmap)
        snap_position = True
        if self._blank_document and not self.collect_annotations():
            blank = QPixmap(pixmap.size())
            blank.fill(QColor(255, 255, 255, 255))
            self.set_screenshot(blank)
            self._blank_document = False
            scene_pos = QPointF(0.0, 0.0)
            snap_position = False
        self._insert_image_pixmap(pixmap, scene_pos, snap=snap_position)

    def _pixmap_from_local_path_text(self, text: str) -> QPixmap | None:
        """
        Loads an image when clipboard text contains one local file path.

        Args:
            text: Clipboard text payload.

        Returns:
            QPixmap | None: Loaded image or None.
        """

        for path in self._image_paths_from_text(text):
            pixmap = self._load_image_pixmap(path)
            if pixmap is not None:
                return pixmap
        return None

    def _load_image_pixmap(self, path: Path) -> QPixmap | None:
        """
        Loads one supported image file into a pixmap.

        Args:
            path: Local image file path.

        Returns:
            QPixmap | None: Loaded pixmap or None.
        """

        from src.media_import import load_image_pixmap

        return load_image_pixmap(path)

    def _normalize_local_image_path(self, value: str) -> Path | None:
        """
        Normalizes clipboard path or URI text to one local image path.

        Args:
            value: Raw clipboard path or URI line.

        Returns:
            Path | None: Existing local image path or None.
        """

        candidate = value.strip().strip('"').strip("'")
        if not candidate or candidate.lower() in {"copy", "cut"}:
            return None
        if candidate.startswith("file://"):
            candidate = QUrl(candidate).toLocalFile().strip()
        if not candidate:
            return None
        path = Path(candidate)
        if path.suffix.lower() not in _CLIPBOARD_IMAGE_SUFFIXES or not path.is_file():
            return None
        return path

    def _image_paths_from_text(self, text: str) -> list[Path]:
        """
        Extracts local image file paths from plain clipboard text.

        Args:
            text: Clipboard text payload.

        Returns:
            list[Path]: Supported local image paths.
        """

        paths: list[Path] = []
        seen: set[str] = set()
        for line in text.splitlines():
            normalized = self._normalize_local_image_path(line)
            if normalized is None:
                continue
            key = str(normalized.resolve())
            if key in seen:
                continue
            seen.add(key)
            paths.append(normalized)
        if not paths:
            normalized = self._normalize_local_image_path(text)
            if normalized is not None:
                paths.append(normalized)
        return paths

    def _image_paths_from_mime(self, mime) -> list[Path]:
        """
        Extracts local image file paths from clipboard MIME payloads.

        Args:
            mime: Clipboard MIME payload.

        Returns:
            list[Path]: Supported local image paths.
        """

        paths: list[Path] = []
        seen: set[str] = set()

        def append_path(raw_value: str) -> None:
            normalized = self._normalize_local_image_path(raw_value)
            if normalized is None:
                return
            key = str(normalized.resolve())
            if key in seen:
                return
            seen.add(key)
            paths.append(normalized)

        if mime.hasUrls():
            for url in mime.urls():
                if url.isLocalFile():
                    append_path(url.toLocalFile())

        for format_name in (
            "text/uri-list",
            "x-special/gnome-copied-files",
            "x-special/mate-copied-files",
        ):
            if not mime.hasFormat(format_name):
                continue
            raw = bytes(mime.data(format_name)).decode("utf-8", errors="ignore")
            for line in raw.splitlines():
                append_path(line)

        if mime.hasText():
            for path in self._image_paths_from_text(mime.text()):
                key = str(path.resolve())
                if key in seen:
                    continue
                seen.add(key)
                paths.append(path)

        return paths

    def _pixmap_from_clipboard(self, mime) -> QPixmap | None:
        """
        Resolves one image pixmap from clipboard MIME data.

        Args:
            mime: Clipboard MIME payload.

        Returns:
            QPixmap | None: Image pixmap when clipboard contains image data.
        """

        if mime.hasImage():
            # QMimeData carries imageData(); image() exists on QClipboard, not
            # here. Calling it raised AttributeError and killed every image
            # paste before it reached the file-path fallback below.
            image = mime.imageData()
            pixmap = QPixmap()
            if isinstance(image, QPixmap):
                pixmap = image
            elif isinstance(image, QImage):
                pixmap = QPixmap.fromImage(image)
            elif image is not None:
                pixmap = QPixmap.fromImage(QImage(image))
            if not pixmap.isNull():
                return pixmap

        for path in self._image_paths_from_mime(mime):
            pixmap = self._load_image_pixmap(path)
            if pixmap is not None:
                return pixmap

        return None

    def _insert_image_pixmap(self, pixmap: QPixmap, scene_pos: QPointF, *, snap: bool = True) -> None:
        """
        Inserts a pasted image as movable annotation.

        Args:
            pixmap: Pasted pixmap.
            scene_pos: Item position.
            snap: True to align the insertion point to the active grid.

        Returns:
            None
        """

        position = self._snap_point_to_grid(scene_pos) if snap else scene_pos
        item = QGraphicsPixmapItem(pixmap)
        item.setPos(position)
        configure_graphics_item(item, "image")
        item.setData(2001, pixmap_to_base64_png(pixmap))
        self._scene.addItem(item)
        self._scene.clearSelection()
        item.setSelected(True)
        self._sync_resize_overlay_with_target(item)
        self._emit_content_changed("Paste image")

    def merge_canvas_payload(
        self,
        source_screenshot: QPixmap,
        source_annotations: list[AnnotationModel],
    ) -> bool:
        """
        Merges a copied tab canvas into the current tab as editable items.

        Args:
            source_screenshot: Screenshot image from the copied source tab.
            source_annotations: Source tab annotations in source coordinates.

        Returns:
            bool: True when payload was merged successfully.
        """

        if source_screenshot.isNull():
            return False

        center_scene = self.mapToScene(self.viewport().rect().center())
        target_top_left = QPointF(
            center_scene.x() - (source_screenshot.width() / 2.0),
            center_scene.y() - (source_screenshot.height() / 2.0),
        )
        target_top_left = self._snap_point_to_grid(target_top_left)

        max_z = max(
            (item.zValue() for item in self._annotation_items()),
            default=0.0,
        )
        created_items: list[QGraphicsItem] = []

        screenshot_model = AnnotationModel(
            annotation_type="image",
            x=target_top_left.x(),
            y=target_top_left.y(),
            width=float(source_screenshot.width()),
            height=float(source_screenshot.height()),
            stroke_rgba=[0, 0, 0, 0],
            fill_rgba=[0, 0, 0, 0],
            stroke_width=0.0,
            payload={
                "image_png_base64": pixmap_to_base64_png(source_screenshot),
                "z_index": max_z + 1.0,
            },
        )
        screenshot_item = add_annotation_to_scene(self._scene, screenshot_model)
        if screenshot_item is not None:
            created_items.append(screenshot_item)

        for index, annotation in enumerate(source_annotations, start=2):
            merged_annotation = AnnotationModel(
                annotation_type=annotation.annotation_type,
                x=float(annotation.x + target_top_left.x()),
                y=float(annotation.y + target_top_left.y()),
                width=float(annotation.width),
                height=float(annotation.height),
                stroke_rgba=list(annotation.stroke_rgba),
                fill_rgba=list(annotation.fill_rgba),
                stroke_width=float(annotation.stroke_width),
                text=str(annotation.text),
                font_size=int(annotation.font_size),
                font_family=str(annotation.font_family),
                font_bold=bool(annotation.font_bold),
                font_italic=bool(annotation.font_italic),
                font_underline=bool(annotation.font_underline),
                payload=copy.deepcopy(annotation.payload),
            )
            merged_annotation.payload["z_index"] = max_z + float(index)
            merged_item = add_annotation_to_scene(self._scene, merged_annotation)
            if merged_item is not None:
                created_items.append(merged_item)

        if not created_items:
            return False

        self._scene.clearSelection()
        for item in created_items:
            item.setSelected(True)
        self._sync_resize_overlay_with_target()
        self._emit_content_changed("Paste drawing area")
        return True

    def merge_annotations_payload(self, source_annotations: list[AnnotationModel]) -> bool:
        """
        Pastes selected annotations into the current tab near the viewport center.

        Args:
            source_annotations: Annotations copied from another tab or selection.

        Returns:
            bool: True when at least one annotation was pasted.
        """

        if not source_annotations:
            return False

        source_bounds = union_rect(
            QRectF(
                float(annotation.x),
                float(annotation.y),
                max(1.0, float(annotation.width)),
                max(1.0, float(annotation.height)),
            )
            for annotation in source_annotations
        )

        center_scene = self.mapToScene(self.viewport().rect().center())
        desired_top_left = QPointF(
            center_scene.x() - (source_bounds.width() / 2.0),
            center_scene.y() - (source_bounds.height() / 2.0),
        )
        snapped_top_left = self._snap_point_to_grid(desired_top_left)
        offset = snapped_top_left - source_bounds.topLeft()

        max_z = max(
            (item.zValue() for item in self._annotation_items()),
            default=0.0,
        )
        created_items: list[QGraphicsItem] = []
        for index, annotation in enumerate(source_annotations, start=1):
            merged_annotation = AnnotationModel(
                annotation_type=annotation.annotation_type,
                x=float(annotation.x + offset.x()),
                y=float(annotation.y + offset.y()),
                width=float(annotation.width),
                height=float(annotation.height),
                stroke_rgba=list(annotation.stroke_rgba),
                fill_rgba=list(annotation.fill_rgba),
                stroke_width=float(annotation.stroke_width),
                text=str(annotation.text),
                font_size=int(annotation.font_size),
                font_family=str(annotation.font_family),
                font_bold=bool(annotation.font_bold),
                font_italic=bool(annotation.font_italic),
                font_underline=bool(annotation.font_underline),
                payload=copy.deepcopy(annotation.payload),
            )
            merged_annotation.payload["z_index"] = max_z + float(index)
            merged_item = add_annotation_to_scene(self._scene, merged_annotation)
            if merged_item is not None:
                created_items.append(merged_item)

        if not created_items:
            return False

        self._scene.clearSelection()
        for item in created_items:
            item.setSelected(True)
        self._sync_resize_overlay_with_target()
        self.viewport().update()
        self._emit_content_changed("Paste selection")
        return True

    def _on_selection_changed(self) -> None:
        """
        Emits style details of the first selected item.

        Returns:
            None
        """

        selected = self._scene.selectedItems()
        if not selected:
            self._clear_resize_overlay()
            self._alignment_guides.clear()
            self._alignment_labels.clear()
            self._refresh_selection_info()
            self.viewport().update()
            return
        item = selected[0]
        if item in {self._crop_item, self._crop_shade_item, self._resize_overlay_item}:
            self._clear_resize_overlay()
            self._alignment_guides.clear()
            self._alignment_labels.clear()
            self._refresh_selection_info()
            self.viewport().update()
            return
        if len(selected) == 1 and self._can_resize_item(item):
            self._sync_resize_overlay_with_target(item)
        else:
            self._clear_resize_overlay()
        self._refresh_selection_info()
        self.viewport().update()

    def _can_resize_item(self, item: QGraphicsItem) -> bool:
        """
        Checks whether an annotation type supports interactive resize.

        Args:
            item: Scene item to evaluate.

        Returns:
            bool: True if resize handles should be shown.
        """

        if bool(item.data(ITEM_ROLE_LOCKED) or False):
            return False
        annotation_type = str(item.data(ITEM_ROLE_TYPE) or "")
        return annotation_type in (SHAPE_RECT_TYPES | SHAPE_LINE_TYPES | {"text", "image"})

    def _target_geometry_rect(self, item: QGraphicsItem) -> QRectF:
        """
        Returns geometry bounds for one annotation without pen inflation artifacts.

        Args:
            item: Scene item.

        Returns:
            QRectF: Geometry rectangle in scene coordinates.
        """

        shared_rect = rect_or_line_geometry_rect(item)
        if shared_rect is not None:
            return shared_rect
        annotation_type = str(item.data(ITEM_ROLE_TYPE) or "")
        if annotation_type == "image" and isinstance(item, QGraphicsPixmapItem):
            pixmap = item.pixmap()
            ratio = max(1.0, float(pixmap.devicePixelRatio()))
            local = QRectF(
                0.0,
                0.0,
                float(pixmap.width()) / ratio,
                float(pixmap.height()) / ratio,
            )
            return item.mapRectToScene(local).normalized()
        return item.sceneBoundingRect().normalized()

    def _resize_overlay_is_movable(self, target: QGraphicsItem) -> bool:
        """
        Allows the resize-overlay box itself to be dragged to move the annotation.

        Args:
            target: Annotation the overlay is attached to.

        Returns:
            bool: Always True for the image editor.
        """

        return True

    def _resize_overlay_interior_interactive(self, target: QGraphicsItem) -> bool:
        """
        Keeps the overlay interior passive for lines so their own hit-testing works.

        Args:
            target: Annotation the overlay is attached to.

        Returns:
            bool: False for line-family annotations, True otherwise.
        """

        annotation_type = str(target.data(ITEM_ROLE_TYPE) or "")
        return annotation_type not in SHAPE_LINE_TYPES

    def _on_resize_overlay_cleared(self) -> None:
        """
        Clears alignment guides shown while the resize overlay was active.

        Returns:
            None
        """

        self._alignment_guides.clear()
        self._alignment_labels.clear()

    def _apply_resize_overlay_to_target(self) -> None:
        """
        Applies resize-handle geometry changes back to selected target item.

        Returns:
            None
        """

        if self._updating_resize_overlay:
            return
        if self._resize_overlay_item is None or self._resize_overlay_target is None:
            return
        target = self._resize_overlay_target
        if target.scene() is not self._scene:
            self._clear_resize_overlay()
            return
        if bool(target.data(ITEM_ROLE_LOCKED) or False):
            self._sync_resize_overlay_with_target(target)
            return

        from src.crop_item import FRAME_MODE_LINE

        if self._resize_overlay_item.frame_mode() == FRAME_MODE_LINE:
            line = self._resize_overlay_item.scene_line()
            if line.length() < 2.0:
                return
            target.setPos(0.0, 0.0)
            target.setLine(line.x1(), line.y1(), line.x2(), line.y2())
            new_rect = QRectF(line.p1(), line.p2()).normalized()
            _, _, guides, labels = self._compute_alignment_shift(target, new_rect)
            self._alignment_guides = guides
            self._alignment_labels = labels
            self.viewport().update()
            self._emit_content_changed("Resize selection")
            return

        old_rect = self._target_geometry_rect(target)
        new_rect = self._resize_overlay_item.scene_rect().normalized()
        if new_rect.width() < 2 or new_rect.height() < 2:
            return

        if not self._resize_target_to_rect(target, old_rect, new_rect):
            return
        _, _, guides, labels = self._compute_alignment_shift(target, new_rect)
        self._alignment_guides = guides
        self._alignment_labels = labels
        self.viewport().update()
        self._emit_content_changed("Resize selection")

    def _resize_target_to_rect(
        self,
        target: QGraphicsItem,
        old_rect: QRectF,
        new_rect: QRectF,
    ) -> bool:
        """
        Resizes one target annotation to a new scene-space rectangle.

        Args:
            target: Target annotation item.
            old_rect: Previous scene-space item rectangle.
            new_rect: New scene-space item rectangle from overlay.

        Returns:
            bool: True when resize was applied.
        """

        annotation_type = str(target.data(ITEM_ROLE_TYPE) or "")

        if annotation_type in SHAPE_RECT_TYPES:
            target.setPos(new_rect.topLeft())
            target.setRect(QRectF(0.0, 0.0, new_rect.width(), new_rect.height()))
            refresh_item_transform(target)
            return True

        if annotation_type in SHAPE_LINE_TYPES:
            line = target.line()
            p1_scene = target.mapToScene(line.p1())
            p2_scene = target.mapToScene(line.p2())
            old_width = max(0.0001, old_rect.width())
            old_height = max(0.0001, old_rect.height())
            old_width_is_degenerate = old_rect.width() < 0.0002
            old_height_is_degenerate = old_rect.height() < 0.0002

            def map_point(point: QPointF) -> QPointF:
                if old_width_is_degenerate:
                    ratio_x = 0.5
                else:
                    ratio_x = (point.x() - old_rect.x()) / old_width
                if old_height_is_degenerate:
                    ratio_y = 0.5
                else:
                    ratio_y = (point.y() - old_rect.y()) / old_height
                return QPointF(
                    new_rect.x() + (new_rect.width() * ratio_x),
                    new_rect.y() + (new_rect.height() * ratio_y),
                )

            mapped_p1 = map_point(p1_scene)
            mapped_p2 = map_point(p2_scene)
            # The end points are scene points now; keeping the old rotation or
            # mirror would apply it a second time.
            apply_item_transform(target)
            target.setPos(0.0, 0.0)
            target.setLine(
                mapped_p1.x(),
                mapped_p1.y(),
                mapped_p2.x(),
                mapped_p2.y(),
            )
            return True

        if annotation_type == "text":
            font = QFont(target.font())
            point_size = font.pointSize()
            if point_size <= 0:
                point_size = 16
            scale_x = new_rect.width() / max(0.0001, old_rect.width())
            scale_y = new_rect.height() / max(0.0001, old_rect.height())
            scale = max(0.1, (scale_x + scale_y) / 2.0)
            font.setPointSize(max(1, int(round(point_size * scale))))
            if not apply_text_item_font(target, font):
                return False
            refresh_item_transform(target)
            target.setPos(new_rect.topLeft())
            return True

        if annotation_type == "image":
            pixmap = target.pixmap()
            if pixmap.width() <= 0 or pixmap.height() <= 0:
                return False
            ratio = max(1.0, float(pixmap.devicePixelRatio()))
            logical_width = float(pixmap.width()) / ratio
            logical_height = float(pixmap.height()) / ratio
            if logical_width <= 0.0 or logical_height <= 0.0:
                return False
            current = transform_payload_from_item(target)
            # Size against the axis-aligned target box; re-center after transform so
            # rotation/mirror/skew stay applied without wiping the image scale.
            scale_x = new_rect.width() / logical_width
            scale_y = new_rect.height() / logical_height
            target.setPos(new_rect.topLeft())
            apply_item_transform(
                target,
                rotation=float(current["rotation"]),
                mirror_h=bool(current["mirror_h"]),
                mirror_v=bool(current["mirror_v"]),
                skew_x=float(current["skew_x"]),
                skew_y=float(current["skew_y"]),
                base_scale_x=scale_x,
                base_scale_y=scale_y,
            )
            bounds = target.sceneBoundingRect()
            target.setPos(target.pos() + (new_rect.center() - bounds.center()))
            return True

        return False

    def _annotation_items(self) -> list[QGraphicsItem]:
        """
        Returns all scene items that represent persisted annotations.

        Returns:
            list[QGraphicsItem]: Annotation graphics items.
        """

        items: list[QGraphicsItem] = []
        for item in self._scene.items():
            if item in self._non_annotation_scene_items():
                continue
            if not str(item.data(ITEM_ROLE_TYPE) or ""):
                continue
            items.append(item)
        return items

    def list_element_payloads(self) -> list[dict[str, Any]]:
        """
        Returns every element in the document, topmost first.

        The background is included as the last entry. It is not a scene item
        like the others, but with a picture in the foreground "which one does
        this apply to?" has no answer unless the background can be named and
        chosen just as explicitly.

        Returns:
            list[dict[str, Any]]: One payload per element, background last.
        """

        payloads = list(self.list_layer_payloads())
        for payload in payloads:
            payload["paintable"] = str(payload.get("type") or "") == "image"
        payloads.append(
            {
                "id": BACKGROUND_ELEMENT_ID,
                "name": BACKGROUND_ELEMENT_NAME,
                "selected": self.pixel_target_item() is None
                and not self.has_unpaintable_selection(),
                "paintable": True,
                "type": "background",
                "visible": True,
                "locked": False,
            }
        )
        return payloads

    def select_element_by_id(self, element_id: str) -> bool:
        """
        Makes one element the selection, and with it the target.

        Args:
            element_id: Element id, or the background id.

        Returns:
            bool: True when the selection changed to that element.
        """

        if element_id == BACKGROUND_ELEMENT_ID:
            self._scene.clearSelection()
            self._clear_resize_overlay()
            return True
        for item in self._annotation_items():
            if str(item.data(ITEM_ROLE_ID) or "") == element_id:
                self._scene.clearSelection()
                item.setSelected(True)
                return True
        return False

    def list_layer_payloads(self) -> list[dict[str, Any]]:
        """
        Returns ordered layer metadata for the layer panel.

        Returns:
            list[dict[str, Any]]: Top-to-bottom layer payloads.
        """

        payloads: list[dict[str, Any]] = []
        items = sorted(
            self._annotation_items(),
            key=lambda entry: entry.zValue(),
            reverse=True,
        )
        for index, item in enumerate(items, start=1):
            annotation_type = str(item.data(ITEM_ROLE_TYPE) or "")
            layer_id = str(item.data(ITEM_ROLE_ID) or "")
            if not layer_id:
                continue
            rect = self._item_scene_rect(item)
            label = annotation_type.title() if annotation_type else "Layer"
            if annotation_type == "text" and isinstance(item, QGraphicsTextItem):
                preview = item.toPlainText().strip()
                if preview:
                    label = f'Text: {preview[:18]}'
            elif annotation_type == "step" and isinstance(item, StepBadgeItem):
                label = f"Step {item.step_number()}"
            payloads.append(
                {
                    "id": layer_id,
                    "name": f"{index}. {label}",
                    "type": annotation_type,
                    "visible": bool(item.isVisible()),
                    "locked": bool(item.data(ITEM_ROLE_LOCKED) or False),
                    "selected": bool(item.isSelected()),
                    "x": float(rect.x()),
                    "y": float(rect.y()),
                    "width": float(rect.width()),
                    "height": float(rect.height()),
                    "z_index": float(item.zValue()),
                }
            )
        return payloads

    def select_layer_by_id(self, layer_id: str) -> bool:
        """
        Selects one annotation layer by its internal id.

        Args:
            layer_id: Stable layer identifier.

        Returns:
            bool: True when one layer was selected.
        """

        item = self._annotation_item_by_layer_id(layer_id)
        if item is None:
            return False
        if not item.isVisible():
            return False
        self._scene.clearSelection()
        item.setSelected(True)
        self._scene.setFocusItem(item)
        self._sync_resize_overlay_with_target(item)
        self._refresh_selection_info()
        return True

    def set_layer_visible(self, layer_id: str, visible: bool) -> bool:
        """
        Sets visibility for one layer.

        Args:
            layer_id: Target layer identifier.
            visible: True to show, False to hide.

        Returns:
            bool: True when the layer state changed.
        """

        item = self._annotation_item_by_layer_id(layer_id)
        if item is None:
            return False
        next_state = bool(visible)
        if item.isVisible() == next_state:
            return False
        item.setVisible(next_state)
        if not next_state and item.isSelected():
            self._scene.clearSelection()
        self._emit_content_changed("Toggle layer visibility")
        return True

    def set_layer_locked(self, layer_id: str, locked: bool) -> bool:
        """
        Locks or unlocks one layer for direct manipulation.

        Args:
            layer_id: Target layer identifier.
            locked: True to lock interactions.

        Returns:
            bool: True when the lock state changed.
        """

        item = self._annotation_item_by_layer_id(layer_id)
        if item is None:
            return False
        next_locked = bool(locked)
        current_locked = bool(item.data(ITEM_ROLE_LOCKED) or False)
        if current_locked == next_locked:
            return False
        item.setData(ITEM_ROLE_LOCKED, next_locked)
        item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, not next_locked)
        item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, True)
        self._emit_content_changed("Toggle layer lock")
        return True

    def nudge_selected_items(self, dx: float, dy: float) -> bool:
        """
        Moves selected layers by a precise delta.

        Args:
            dx: Horizontal delta in scene units.
            dy: Vertical delta in scene units.

        Returns:
            bool: True when any selected layer moved.
        """

        if abs(dx) < 0.001 and abs(dy) < 0.001:
            return False
        changed = False
        selected = self._selected_annotation_items()
        for item in selected:
            if bool(item.data(ITEM_ROLE_LOCKED) or False):
                continue
            item.setPos(item.pos() + QPointF(dx, dy))
            changed = True
        if not changed:
            return False
        self._sync_resize_overlay_with_target()
        self._emit_content_changed("Move selection")
        return True

    def align_selected(self, mode: str) -> bool:
        """
        Aligns selected annotation items.

        With two or more unlocked items, aligns relative to their common bounds.
        With a single unlocked item, aligns to the document rectangle.

        Args:
            mode: One of left, center_h, right, top, middle_v, bottom.

        Returns:
            bool: True when any item moved.
        """

        selected = [
            item
            for item in self._selected_annotation_items()
            if not bool(item.data(ITEM_ROLE_LOCKED) or False)
        ]
        if not selected:
            return False
        rects = [(item, self._item_scene_rect(item).normalized()) for item in selected]
        if len(selected) >= 2:
            union = QRectF(rects[0][1])
            for _, item_rect in rects[1:]:
                union = union.united(item_rect)
        else:
            union = self.document_rect().normalized()
            if union.width() < 1.0 or union.height() < 1.0:
                return False
        resolved = str(mode).strip().lower()
        changed = False
        for item, item_rect in rects:
            dx = 0.0
            dy = 0.0
            if resolved == "left":
                dx = union.left() - item_rect.left()
            elif resolved == "center_h":
                dx = union.center().x() - item_rect.center().x()
            elif resolved == "right":
                dx = union.right() - item_rect.right()
            elif resolved == "top":
                dy = union.top() - item_rect.top()
            elif resolved == "middle_v":
                dy = union.center().y() - item_rect.center().y()
            elif resolved == "bottom":
                dy = union.bottom() - item_rect.bottom()
            else:
                return False
            if abs(dx) < 0.001 and abs(dy) < 0.001:
                continue
            item.setPos(item.pos() + QPointF(dx, dy))
            changed = True
        if not changed:
            return False
        self._sync_resize_overlay_with_target()
        self._emit_content_changed("Align selection")
        return True

    def distribute_selected(self, axis: str) -> bool:
        """
        Distributes selected annotation items evenly along one axis.

        Args:
            axis: ``horizontal`` or ``vertical``.

        Returns:
            bool: True when spacing changed.
        """

        selected = [
            item
            for item in self._selected_annotation_items()
            if not bool(item.data(ITEM_ROLE_LOCKED) or False)
        ]
        if len(selected) < 3:
            return False
        resolved = str(axis).strip().lower()
        entries = [(item, self._item_scene_rect(item).normalized()) for item in selected]
        if resolved == "horizontal":
            entries.sort(key=lambda pair: pair[1].center().x())
            first = entries[0][1]
            last = entries[-1][1]
            span = last.center().x() - first.center().x()
            if abs(span) < 0.001:
                return False
            step = span / (len(entries) - 1)
            changed = False
            for index, (item, item_rect) in enumerate(entries):
                target_x = first.center().x() + step * index
                dx = target_x - item_rect.center().x()
                if abs(dx) < 0.001:
                    continue
                item.setPos(item.pos() + QPointF(dx, 0.0))
                changed = True
        elif resolved == "vertical":
            entries.sort(key=lambda pair: pair[1].center().y())
            first = entries[0][1]
            last = entries[-1][1]
            span = last.center().y() - first.center().y()
            if abs(span) < 0.001:
                return False
            step = span / (len(entries) - 1)
            changed = False
            for index, (item, item_rect) in enumerate(entries):
                target_y = first.center().y() + step * index
                dy = target_y - item_rect.center().y()
                if abs(dy) < 0.001:
                    continue
                item.setPos(item.pos() + QPointF(0.0, dy))
                changed = True
        else:
            return False
        if not changed:
            return False
        self._sync_resize_overlay_with_target()
        self._emit_content_changed("Distribute selection")
        return True

    def transform_selected(
        self,
        *,
        rotate_delta: float = 0.0,
        rotation: float | None = None,
        mirror_h: bool | None = None,
        mirror_v: bool | None = None,
        skew_x: float | None = None,
        skew_y: float | None = None,
    ) -> bool:
        """
        Applies geometric transforms to selected annotation items.

        Args:
            rotate_delta: Relative rotation delta in degrees.
            rotation: Absolute rotation when provided.
            mirror_h: Absolute horizontal mirror when provided; True toggles when
                used via flip helpers.
            mirror_v: Absolute vertical mirror when provided.
            skew_x: Absolute horizontal skew in degrees when provided.
            skew_y: Absolute vertical skew in degrees when provided.

        Returns:
            bool: True when any item transformed.
        """

        selected = [
            item
            for item in self._selected_annotation_items()
            if not bool(item.data(ITEM_ROLE_LOCKED) or False)
        ]
        if not selected:
            return False
        changed = False
        for item in selected:
            current = transform_payload_from_item(item)
            stored = item.data(ITEM_ROLE_TRANSFORM)
            base_scale_x = 1.0
            base_scale_y = 1.0
            if isinstance(stored, dict):
                base_scale_x = float(stored.get("base_scale_x", 1.0) or 1.0)
                base_scale_y = float(stored.get("base_scale_y", 1.0) or 1.0)
            next_rotation = float(current["rotation"])
            if rotation is not None:
                next_rotation = float(rotation)
            next_rotation += float(rotate_delta)
            next_mirror_h = bool(current["mirror_h"])
            if mirror_h is not None:
                next_mirror_h = bool(mirror_h)
            next_mirror_v = bool(current["mirror_v"])
            if mirror_v is not None:
                next_mirror_v = bool(mirror_v)
            next_skew_x = float(current["skew_x"])
            if skew_x is not None:
                next_skew_x = float(skew_x)
            next_skew_y = float(current["skew_y"])
            if skew_y is not None:
                next_skew_y = float(skew_y)
            apply_item_transform(
                item,
                rotation=next_rotation,
                mirror_h=next_mirror_h,
                mirror_v=next_mirror_v,
                skew_x=next_skew_x,
                skew_y=next_skew_y,
                base_scale_x=base_scale_x,
                base_scale_y=base_scale_y,
            )
            changed = True
        if not changed:
            return False
        self._sync_resize_overlay_with_target()
        self._emit_content_changed("Transform selection")
        return True

    def flip_selected(self, *, horizontal: bool = False, vertical: bool = False) -> bool:
        """
        Toggles mirror flags on the current selection.

        Args:
            horizontal: Toggle horizontal mirror when True.
            vertical: Toggle vertical mirror when True.

        Returns:
            bool: True when any item changed.
        """

        selected = [
            item
            for item in self._selected_annotation_items()
            if not bool(item.data(ITEM_ROLE_LOCKED) or False)
        ]
        if not selected or (not horizontal and not vertical):
            return False
        changed = False
        for item in selected:
            current = transform_payload_from_item(item)
            stored = item.data(ITEM_ROLE_TRANSFORM)
            base_scale_x = 1.0
            base_scale_y = 1.0
            if isinstance(stored, dict):
                base_scale_x = float(stored.get("base_scale_x", 1.0) or 1.0)
                base_scale_y = float(stored.get("base_scale_y", 1.0) or 1.0)
            next_mirror_h = (not bool(current["mirror_h"])) if horizontal else bool(current["mirror_h"])
            next_mirror_v = (not bool(current["mirror_v"])) if vertical else bool(current["mirror_v"])
            apply_item_transform(
                item,
                rotation=float(current["rotation"]),
                mirror_h=next_mirror_h,
                mirror_v=next_mirror_v,
                skew_x=float(current["skew_x"]),
                skew_y=float(current["skew_y"]),
                base_scale_x=base_scale_x,
                base_scale_y=base_scale_y,
            )
            changed = True
        if not changed:
            return False
        self._sync_resize_overlay_with_target()
        self._emit_content_changed("Transform selection")
        return True

    def set_selected_geometry(self, x: float, y: float, width: float, height: float) -> bool:
        """
        Applies an explicit geometry box to the primary selected layer.

        Args:
            x: Target X position.
            y: Target Y position.
            width: Target width.
            height: Target height.

        Returns:
            bool: True when geometry was applied.
        """

        selected = self._selected_annotation_items()
        if not selected:
            return False
        target = selected[0]
        if bool(target.data(ITEM_ROLE_LOCKED) or False):
            return False
        old_rect = self._target_geometry_rect(target).normalized()
        new_rect = QRectF(float(x), float(y), max(2.0, float(width)), max(2.0, float(height))).normalized()
        if not self._resize_target_to_rect(target, old_rect, new_rect):
            return False
        self._sync_resize_overlay_with_target(target)
        self._emit_content_changed("Set selection geometry")
        return True

    def _annotation_item_by_layer_id(self, layer_id: str) -> QGraphicsItem | None:
        """
        Resolves one annotation item by its layer id.

        Args:
            layer_id: Internal layer identifier.

        Returns:
            QGraphicsItem | None: Matching annotation item.
        """

        target_id = layer_id.strip()
        if not target_id:
            return None
        for item in self._annotation_items():
            if str(item.data(ITEM_ROLE_ID) or "") == target_id:
                return item
        return None

    def _snap_selected_items_with_alignment(self) -> None:
        """
        Snaps selected annotations to grid and nearby item alignment.

        Returns:
            None
        """

        if not self._snap_enabled:
            self._alignment_guides.clear()
            self._alignment_labels.clear()
            self.viewport().update()
            return

        selected = [
            item
            for item in self._scene.selectedItems()
            if item not in self._non_annotation_scene_items()
        ]
        if not selected:
            self._alignment_guides.clear()
            self._alignment_labels.clear()
            self.viewport().update()
            return

        anchor = selected[0]
        anchor_rect = self._item_scene_rect(anchor)

        grid_anchor = self._snap_point_to_grid(anchor_rect.topLeft())
        grid_dx = grid_anchor.x() - anchor_rect.x()
        grid_dy = grid_anchor.y() - anchor_rect.y()

        align_dx, align_dy, guides, labels = self._compute_alignment_shift(anchor, anchor_rect)
        shift_x = align_dx if align_dx is not None else grid_dx
        shift_y = align_dy if align_dy is not None else grid_dy
        if abs(shift_x) < 0.001 and abs(shift_y) < 0.001:
            self._alignment_guides = guides
            self._alignment_labels = labels
            self.viewport().update()
            return

        for item in selected:
            item.setPos(item.pos() + QPointF(shift_x, shift_y))
        self._sync_resize_overlay_with_target()
        self._alignment_guides = guides
        self._alignment_labels = labels
        self.viewport().update()
        self._emit_content_changed("Snap selection")

    def _preview_alignment_guides_for_selection(self) -> None:
        """
        Updates smart guides and distance labels while dragging selection.

        Returns:
            None
        """

        if not self._snap_enabled:
            if self._alignment_guides or self._alignment_labels:
                self._alignment_guides.clear()
                self._alignment_labels.clear()
                self.viewport().update()
            return

        selected = self._selected_annotation_items()
        if not selected:
            if self._alignment_guides or self._alignment_labels:
                self._alignment_guides.clear()
                self._alignment_labels.clear()
                self.viewport().update()
            return
        anchor = selected[0]
        anchor_rect = self._item_scene_rect(anchor)
        _, _, guides, labels = self._compute_alignment_shift(anchor, anchor_rect)
        self._alignment_guides = guides
        self._alignment_labels = labels
        self.viewport().update()

    def _compute_alignment_shift(
        self,
        anchor: QGraphicsItem,
        anchor_rect: QRectF,
    ) -> tuple[float | None, float | None, list[QLineF], list[tuple[str, QPointF]]]:
        """
        Calculates magnetic alignment offsets against nearby annotations.

        Args:
            anchor: Currently moved anchor item.
            anchor_rect: Anchor geometry in scene coordinates.

        Returns:
            tuple[float | None, float | None, list[QLineF], list[tuple[str, QPointF]]]:
                Best X/Y offset, guide lines, and distance labels.
        """

        candidates = [item for item in self._annotation_items() if item is not anchor]
        if not candidates:
            return None, None, [], []

        x_points = [
            anchor_rect.left(),
            anchor_rect.center().x(),
            anchor_rect.right(),
        ]
        y_points = [
            anchor_rect.top(),
            anchor_rect.center().y(),
            anchor_rect.bottom(),
        ]

        best_dx: float | None = None
        best_dy: float | None = None
        guides: list[QLineF] = []
        labels: list[tuple[str, QPointF]] = []

        for candidate in candidates:
            rect = self._item_scene_rect(candidate)
            compare_x = [rect.left(), rect.center().x(), rect.right()]
            compare_y = [rect.top(), rect.center().y(), rect.bottom()]

            for source_x in x_points:
                for target_x in compare_x:
                    delta = target_x - source_x
                    if abs(delta) > self._alignment_threshold:
                        continue
                    if best_dx is None or abs(delta) < abs(best_dx):
                        best_dx = delta
                        guides = [line for line in guides if line.p1().x() != line.p2().x()]
                        labels = [
                            entry
                            for entry in labels
                            if not entry[0].startswith("dx")
                        ]
                        guides.append(QLineF(target_x, rect.top(), target_x, rect.bottom()))
                        labels.append(
                            (
                                f"dx {abs(delta):.1f}px",
                                QPointF(target_x + 6.0, rect.center().y()),
                            )
                        )

            for source_y in y_points:
                for target_y in compare_y:
                    delta = target_y - source_y
                    if abs(delta) > self._alignment_threshold:
                        continue
                    if best_dy is None or abs(delta) < abs(best_dy):
                        best_dy = delta
                        guides = [line for line in guides if line.p1().y() != line.p2().y()]
                        labels = [
                            entry
                            for entry in labels
                            if not entry[0].startswith("dy")
                        ]
                        guides.append(QLineF(rect.left(), target_y, rect.right(), target_y))
                        labels.append(
                            (
                                f"dy {abs(delta):.1f}px",
                                QPointF(rect.center().x(), target_y - 6.0),
                            )
                        )

        return best_dx, best_dy, guides, labels

    def drawForeground(self, painter: QPainter, rect: QRectF) -> None:
        """
        Draws optional grid and alignment guides on top of scene items.

        Args:
            painter: Qt painter.
            rect: Visible scene rectangle.

        Returns:
            None
        """

        super().drawForeground(painter, rect)
        document_rect = self.document_rect()
        if document_rect.width() < 1.0 or document_rect.height() < 1.0:
            return
        if self._grid_visible:
            grid_pen = QPen(QColor(255, 255, 255, 30), 0)
            painter.setPen(grid_pen)
            size = max(4, self._grid_size)
            grid_rect = document_rect.intersected(rect)
            start_x = int(grid_rect.left() // size) * size
            end_x = int(grid_rect.right()) + size
            start_y = int(grid_rect.top() // size) * size
            end_y = int(grid_rect.bottom()) + size
            x = start_x
            while x <= end_x:
                painter.drawLine(
                    QPointF(float(x), grid_rect.top()),
                    QPointF(float(x), grid_rect.bottom()),
                )
                x += size
            y = start_y
            while y <= end_y:
                painter.drawLine(
                    QPointF(grid_rect.left(), float(y)),
                    QPointF(grid_rect.right(), float(y)),
                )
                y += size

        if self._alignment_guides:
            guide_pen = QPen(QColor(78, 205, 196, 200), 1.2, Qt.PenStyle.DashLine)
            painter.setPen(guide_pen)
            for line in self._alignment_guides:
                painter.drawLine(line)
        if self._alignment_labels:
            painter.setPen(QPen(QColor(78, 205, 196, 230), 1.0))
            label_font = painter.font()
            label_font.setPointSize(max(8, label_font.pointSize() or 8))
            painter.setFont(label_font)
            for text, position in self._alignment_labels:
                painter.drawText(position, text)

        selected_items = self._selected_annotation_items()
        if selected_items:
            accent_hex, _ = get_editor_accent_colors()
            accent = QColor(accent_hex)
            selection_pen = QPen(accent, 2.0, Qt.PenStyle.DashLine)
            selection_pen.setCosmetic(True)
            selection_pen.setDashPattern([6.0, 4.0])
            painter.setPen(selection_pen)
            fill = QColor(accent)
            fill.setAlpha(36)
            painter.setBrush(fill)
            for item in selected_items:
                if (
                    len(selected_items) == 1
                    and self._resize_overlay_target is item
                ):
                    continue
                frame = self._item_scene_rect(item).adjusted(-2.0, -2.0, 2.0, 2.0)
                painter.drawRect(frame)

    def _ensure_crop_shade_item(self) -> None:
        """
        Creates a semi-transparent crop outside mask if missing.

        Returns:
            None
        """

        if self._crop_shade_item is not None:
            return
        self._crop_shade_item = QGraphicsPathItem()
        self._crop_shade_item.setZValue(900)
        self._crop_shade_item.setPen(QPen(Qt.PenStyle.NoPen))
        self._crop_shade_item.setBrush(QColor(0, 0, 0, CROP_SHADE_ALPHA))
        self._crop_shade_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable, False)
        self._crop_shade_item.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable, False)
        self._scene.addItem(self._crop_shade_item)
        if self._crop_item is not None:
            self._crop_item.setZValue(901)

    def _remove_crop_shade_item(self) -> None:
        """
        Removes the crop outside mask item.

        Returns:
            None
        """

        if self._crop_shade_item is None:
            return
        self._scene.removeItem(self._crop_shade_item)
        self._crop_shade_item = None

    def _update_crop_shade(self) -> None:
        """
        Updates the crop outside mask path to current crop rect.

        Returns:
            None
        """

        if self._crop_item is None or self._crop_shade_item is None:
            return
        outer = QRectF(self.document_rect())
        inner = self._crop_item.scene_rect().normalized()
        path = QPainterPath()
        path.setFillRule(Qt.FillRule.OddEvenFill)
        path.addRect(outer)
        path.addRect(inner)
        self._crop_shade_item.setPath(path)

    def _create_default_crop_selection(self) -> None:
        """
        Creates default crop selection immediately after crop tool activation.

        Returns:
            None
        """

        rect = QRectF(self.document_rect())
        self._crop_item = CropSelectionItem(rect)
        self._crop_item.set_crop_presentation(True)
        self._crop_item.set_always_show_handles(True)
        self._crop_item.set_aspect_ratio_lock_enabled(True)
        if self._crop_aspect_ratio is not None:
            self._crop_item.set_fixed_aspect_ratio(self._crop_aspect_ratio)
        self._crop_item.on_geometry_changed = self._update_crop_shade
        self._scene.addItem(self._crop_item)
        self._crop_item.setSelected(True)
        self._ensure_crop_shade_item()
        self._update_crop_shade()
        self.crop_selection_changed.emit(True)


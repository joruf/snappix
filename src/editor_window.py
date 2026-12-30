"""
Main screenshot editing window for Snappix.
"""

from __future__ import annotations

import tempfile
import os
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import (
    QByteArray,
    QBuffer,
    QEvent,
    QIODevice,
    QPointF,
    QRectF,
    QSize,
    Qt,
    Signal,
    QMimeData,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QBrush,
    QColor,
    QFontDatabase,
    QGuiApplication,
    QIcon,
    QPainter,
    QPageLayout,
    QPageSize,
    QPen,
    QPolygonF,
    QPdfWriter,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QColorDialog,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QDoubleSpinBox,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMenu,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from src.constants import (
    APP_FILE_EXTENSION,
    APP_NAME,
)
from src.drag_export import ImageDragButton, attach_image_file
from src.help_dialogs import (
    EDITOR_MANUAL_INTRO,
    show_about_dialog,
    show_manual_dialog,
)
from src.flow_layout import FlowLayoutWidget
from src.config import (
    EXPORT_PRESET_DOCS,
    EXPORT_PRESET_LIGHTWEIGHT,
    EXPORT_PRESET_PRINT,
    EXPORT_PRESET_WEB,
    BRUSH_WIDTH_TOOLS,
    HARDNESS_AWARE_TOOLS,
    STYLE_AWARE_TOOLS,
    WIDTH_AWARE_TOOLS,
    normalize_brush_hardness,
    normalize_export_preset,
    normalize_named_stroke_style,
    normalize_stroke_width,
    normalize_tool_brush_hardness,
    normalize_tool_stroke_styles,
    normalize_tool_stroke_widths,
)
from src.annotation_items import (
    MAX_CORNER_RADIUS_DEGREES,
    clamp_corner_radius_degrees,
    ITEM_ROLE_LOCKED,
    STROKE_STYLE_DASH,
    STROKE_STYLE_DASH_DOT,
    STROKE_STYLE_DOT,
    STROKE_STYLE_SOLID,
)
from src.annotation_shapes import TEXT_STYLE_BOX, TEXT_STYLE_BUBBLE, TEXT_STYLE_PLAIN
from src.clipboard_json import get_json_clipboard_data, set_json_clipboard_data
from src.history_mixin import EditorHistoryMixin
from src.shortcut_registry_mixin import ShortcutRegistryMixin
from src.freehand import clamp_smoothing
from src.editor_canvas import (
    ERASE_MODE_FILL,
    ERASE_MODE_TRANSPARENT,
    EditorCanvas,
    Tool,
)
from src.models import AnnotationModel, ProjectModel
from src.original_save import can_write_original, write_original
from src.storage import (
    base64_png_to_pixmap,
    build_project_model,
    load_project,
    encoded_png,
    pixmap_to_base64_png,
    save_project,
)
from src.tool_categories import SHARED_SHAPE_TOOL_CATEGORIES, build_tool_category_strip
from src.selection_info import format_pixel_pair, format_vertex_list
from src.tool_icons import apply_zoom_step_button_style, build_tool_icon, build_zoom_reset_icon
from src.presentation_frame import (
    BACKGROUND_SOLID,
    BACKGROUND_TRANSPARENT,
    PresentationFrame,
    apply_presentation_frame,
)
from src.theme import (
    THEME_DARK,
    THEME_LIGHT,
    THEME_SEPIA,
    THEME_SLATE,
    color_preview_button_stylesheet,
    get_editor_accent_colors,
    get_theme_colors,
    normalize_theme_name,
    palette_button_stylesheet,
)
from src.ocr import format_ocr_copied_status
from src.tool_reference import format_tool_tooltip
from src.tool_reference_dialog import ToolReferenceDialog


_SELECTION_TYPE_LABELS: dict[str, str] = {
    "rect": "Rectangle",
    "ellipse": "Ellipse",
    "triangle": "Triangle",
    "round_rect": "Rounded Rectangle",
    "star": "Star",
    "highlight": "Highlight",
    "spotlight": "Spotlight",
    "cross": "Cross",
    "checkmark": "Checkmark",
    "line": "Line",
    "arrow": "Arrow",
    "double_arrow": "Double Arrow",
    "polyline": "Polyline",
    "freehand": "Freehand",
    "polygon": "Polygon",
    "bent_arrow": "Bent Arrow",
    "callout": "Callout",
    "text": "Text",
    "image": "Image",
    "step": "Step",
    "document": "Document",
}

_STROKE_STYLE_LABELS: dict[str, str] = {
    STROKE_STYLE_SOLID: "Solid",
    STROKE_STYLE_DASH: "Dashed",
    STROKE_STYLE_DOT: "Dotted",
    STROKE_STYLE_DASH_DOT: "Dash-dot",
}

_TOOL_CATEGORY_TOOLTIPS: dict[str, str] = {
    "Select": "Selection tools: pick annotations or pixel regions on the canvas.",
    "Paint": "Paint tools: brush, eraser, fill, and screen color picker.",
    "Shapes": "Shape tools: rectangles, ellipses, triangles, stars, and polygons.",
    "Lines": "Line tools: freehand strokes, straight lines, polylines, and arrows.",
    "Marks": "Mark tools: cross, checkmark, spotlight, and numbered steps.",
    "Text": "Text tools: plain text and callout bubbles.",
    "Image": "Image tools: background fill, blur, OCR, crop, and rotate.",
    "Help": "Open the tools reference for every drawing tool.",
    "History": "Undo and redo edits, and jump to earlier history states.",
    "Zoom": "Zoom the canvas view in, out, or fit to the document.",
}

_CANVAS_CLIPBOARD_MIME = "application/x-snappix-canvas"
_ANNOTATIONS_CLIPBOARD_MIME = "application/x-snappix-annotations"

# Style-tab color targets available for annotation types / drawing tools.
_COLOR_TARGETS_STROKE_FILL = frozenset({"stroke", "fill"})
_COLOR_TARGETS_STROKE = frozenset({"stroke"})
_COLOR_TARGETS_FILL = frozenset({"fill"})
_COLOR_TARGETS_TEXT = frozenset({"text", "stroke", "fill"})
_COLOR_TARGETS_BY_SELECTION: dict[str, frozenset[str]] = {
    "rect": _COLOR_TARGETS_STROKE_FILL,
    "ellipse": _COLOR_TARGETS_STROKE_FILL,
    "triangle": _COLOR_TARGETS_STROKE_FILL,
    "round_rect": _COLOR_TARGETS_STROKE_FILL,
    "star": _COLOR_TARGETS_STROKE_FILL,
    "highlight": _COLOR_TARGETS_STROKE_FILL,
    "polygon": _COLOR_TARGETS_STROKE_FILL,
    "spotlight": _COLOR_TARGETS_STROKE_FILL,
    "cross": _COLOR_TARGETS_STROKE_FILL,
    "checkmark": _COLOR_TARGETS_STROKE_FILL,
    "step": _COLOR_TARGETS_STROKE_FILL,
    "line": _COLOR_TARGETS_STROKE,
    "arrow": _COLOR_TARGETS_STROKE,
    "double_arrow": _COLOR_TARGETS_STROKE,
    "polyline": _COLOR_TARGETS_STROKE,
    "freehand": _COLOR_TARGETS_STROKE,
    "bent_arrow": _COLOR_TARGETS_STROKE,
    "text": _COLOR_TARGETS_TEXT,
    "callout": _COLOR_TARGETS_TEXT,
}
_COLOR_TARGETS_BY_TOOL: dict[str, frozenset[str]] = {
    Tool.RECT: _COLOR_TARGETS_STROKE_FILL,
    Tool.ELLIPSE: _COLOR_TARGETS_STROKE_FILL,
    Tool.TRIANGLE: _COLOR_TARGETS_STROKE_FILL,
    Tool.STAR: _COLOR_TARGETS_STROKE_FILL,
    Tool.POLYGON: _COLOR_TARGETS_STROKE_FILL,
    Tool.SPOTLIGHT: _COLOR_TARGETS_STROKE_FILL,
    Tool.CROSS: _COLOR_TARGETS_STROKE_FILL,
    Tool.CHECKMARK: _COLOR_TARGETS_STROKE_FILL,
    Tool.STEP: _COLOR_TARGETS_STROKE_FILL,
    Tool.LINE: _COLOR_TARGETS_STROKE,
    Tool.POLYLINE: _COLOR_TARGETS_STROKE,
    Tool.ARROW: _COLOR_TARGETS_STROKE,
    Tool.DOUBLE_ARROW: _COLOR_TARGETS_STROKE,
    Tool.BENT_ARROW: _COLOR_TARGETS_STROKE,
    Tool.BRUSH: _COLOR_TARGETS_STROKE,
    Tool.BUCKET: _COLOR_TARGETS_FILL,
    Tool.FILL_BG: _COLOR_TARGETS_FILL,
    Tool.EYEDROPPER: _COLOR_TARGETS_STROKE_FILL,
    Tool.TEXT: _COLOR_TARGETS_TEXT,
    Tool.CALLOUT: _COLOR_TARGETS_TEXT,
}

# Style-tab shape controls (thickness/style/radius) apply to a single-object
# selection only -- never to the active tool -- since the per-tool popups
# remain the place to set defaults for newly drawn objects. Text/callout are
# intentionally excluded: their border thickness stays in the Text tool menu
# alongside its other text-specific settings (font, spacing, padding, ...).
_SHAPE_THICKNESS_SELECTION_TYPES = frozenset(
    {
        "rect",
        "ellipse",
        "triangle",
        "round_rect",
        "star",
        "highlight",
        "spotlight",
        "cross",
        "checkmark",
        "line",
        "arrow",
        "double_arrow",
        "polyline",
        "polygon",
        "bent_arrow",
        "freehand",
    }
)
_SHAPE_STYLE_SELECTION_TYPES = frozenset(STYLE_AWARE_TOOLS)
_SHAPE_RADIUS_SELECTION_TYPES = frozenset({"rect", "triangle"})

# Sentinel meaning "whatever the picture's own ratio is", resolved when chosen.
# What Ctrl+S offers, in order. The first entry is what the dialog opens on:
# an image is what people almost always want out of a screenshot tool, while
# the project format is for coming back to edit the annotations later.
SAVE_FORMATS: tuple[tuple[str, str, str], ...] = (
    ("PNG Image (*.png)", ".png", "png"),
    ("JPEG Image (*.jpg *.jpeg)", ".jpg", "jpg"),
    ("WebP Image (*.webp)", ".webp", "webp"),
    ("BMP Image (*.bmp)", ".bmp", "bmp"),
    ("PDF Document (*.pdf)", ".pdf", "pdf"),
    ("SVG Image (*.svg)", ".svg", "svg"),
)

# Width of the element list beside the canvas.
ELEMENT_PANEL_WIDTH = 190

CROP_RATIO_ORIGINAL = -1.0

# Ratio presets for the crop frame, in the order they are offered.
CROP_RATIO_PRESETS: tuple[tuple[str, float | None], ...] = (
    ("Free", None),
    ("Original", CROP_RATIO_ORIGINAL),
    ("1:1", 1.0),
    ("4:3", 4.0 / 3.0),
    ("3:2", 3.0 / 2.0),
    ("16:9", 16.0 / 9.0),
    ("9:16", 9.0 / 16.0),
)
# Tools that edit existing content: Style colors follow the selection, not the tool.
_COLOR_SELECTION_CONTEXT_TOOLS = frozenset(
    {
        Tool.SELECT,
        Tool.SELECT_RECT,
        Tool.SELECT_ELLIPSE,
        Tool.SELECT_PATH,
        Tool.MAGIC_WAND,
        Tool.CROP,
        Tool.OCR,
        Tool.BLUR,
        Tool.ERASER,
    }
)


def _format_rgba_color(rgba: list[Any]) -> str:
    """
    Formats an RGBA list for compact status bar display.

    Args:
        rgba: Color components [r, g, b, a].

    Returns:
        str: Hex or rgba() color string.
    """

    if len(rgba) != 4:
        return ""
    red, green, blue, alpha = (int(value) for value in rgba)
    if alpha >= 255:
        return f"#{red:02X}{green:02X}{blue:02X}"
    return f"rgba({red},{green},{blue},{alpha})"


def format_selection_info(payload: dict[str, Any]) -> str:
    """
    Formats selected annotation or document details for the editor status bar.

    Args:
        payload: Selection detail payload from the canvas.

    Returns:
        str: Human-readable selection summary.
    """

    annotation_type = str(payload.get("type") or "").strip()
    if not annotation_type:
        return ""

    if annotation_type == "document":
        return _format_document_info(payload)

    parts: list[str] = []
    type_label = _SELECTION_TYPE_LABELS.get(annotation_type, annotation_type.title())
    selected_count = payload.get("count")
    if isinstance(selected_count, int) and selected_count > 1:
        parts.append(f"{type_label} (+{selected_count - 1} more)")
    else:
        parts.append(type_label)

    width = payload.get("width")
    height = payload.get("height")
    if isinstance(width, (int, float)) and isinstance(height, (int, float)):
        parts.append(f"size(x/y):{format_pixel_pair(width, height)}")

    x_pos = payload.get("x")
    y_pos = payload.get("y")
    if isinstance(x_pos, (int, float)) and isinstance(y_pos, (int, float)):
        parts.append(f"pos(x/y):{format_pixel_pair(x_pos, y_pos)}")

    vertices = format_vertex_list(payload.get("points"))
    if vertices:
        parts.append(vertices)

    step_number = payload.get("step_number")
    if isinstance(step_number, int):
        parts.append(f"Step {step_number}")

    text_preview = payload.get("text_preview")
    if isinstance(text_preview, str) and text_preview.strip():
        preview = text_preview.strip()
        if len(preview) > 28:
            preview = f"{preview[:25]}..."
        parts.append(f'"{preview}"')

    text_style = payload.get("text_style")
    if isinstance(text_style, str) and text_style.strip():
        parts.append(text_style.replace("_", " ").title())

    stroke_rgba = payload.get("stroke_rgba")
    if isinstance(stroke_rgba, list):
        stroke_color = _format_rgba_color(stroke_rgba)
        if stroke_color:
            parts.append(f"Stroke {stroke_color}")

    fill_rgba = payload.get("fill_rgba")
    if isinstance(fill_rgba, list):
        fill_color = _format_rgba_color(fill_rgba)
        if fill_color:
            parts.append(f"Fill {fill_color}")

    text_rgba = payload.get("text_rgba")
    if isinstance(text_rgba, list):
        text_color = _format_rgba_color(text_rgba)
        if text_color:
            parts.append(f"Text {text_color}")

    stroke_width = payload.get("stroke_width")
    if isinstance(stroke_width, (int, float)) and stroke_width >= 0:
        width_value = int(stroke_width) if float(stroke_width).is_integer() else round(float(stroke_width), 1)
        if float(width_value) <= 0:
            parts.append("No border")
        else:
            parts.append(f"{width_value}px")

    stroke_style = payload.get("stroke_style")
    if isinstance(stroke_style, str) and stroke_style.strip():
        style_label = _STROKE_STYLE_LABELS.get(stroke_style, stroke_style.replace("_", " ").title())
        parts.append(style_label)

    font_size = payload.get("font_size")
    font_family = payload.get("font_family")
    if isinstance(font_size, int):
        if isinstance(font_family, str) and font_family.strip():
            parts.append(f"{font_family.strip()} {font_size}pt")
        else:
            parts.append(f"{font_size}pt")

    font_traits: list[str] = []
    if payload.get("font_bold") is True:
        font_traits.append("Bold")
    if payload.get("font_italic") is True:
        font_traits.append("Italic")
    if payload.get("font_underline") is True:
        font_traits.append("Underline")
    if font_traits:
        parts.append(", ".join(font_traits))

    z_index = payload.get("z_index")
    if isinstance(z_index, (int, float)):
        parts.append(f"Layer {z_index:g}")

    return "  ·  ".join(parts)


def _format_document_info(payload: dict[str, Any]) -> str:
    """
    Formats document/canvas details for the editor status bar.

    Args:
        payload: Document detail payload from the canvas.

    Returns:
        str: Human-readable document summary.
    """

    parts: list[str] = ["Document"]
    width = payload.get("width")
    height = payload.get("height")
    if isinstance(width, (int, float)) and isinstance(height, (int, float)):
        parts.append(f"{width:g}×{height:g} px")

    pixel_width = payload.get("pixel_width")
    pixel_height = payload.get("pixel_height")
    dpr = payload.get("dpr")
    if (
        isinstance(pixel_width, int)
        and isinstance(pixel_height, int)
        and isinstance(dpr, (int, float))
        and float(dpr) > 1.01
        and isinstance(width, (int, float))
        and isinstance(height, (int, float))
        and (abs(pixel_width - width) > 0.5 or abs(pixel_height - height) > 0.5)
    ):
        parts.append(f"Raster {pixel_width}×{pixel_height}")

    zoom = payload.get("zoom")
    if isinstance(zoom, (int, float)):
        parts.append(f"Zoom {int(round(float(zoom)))}%")

    annotation_count = payload.get("annotation_count")
    if isinstance(annotation_count, int):
        if annotation_count == 1:
            parts.append("1 annotation")
        else:
            parts.append(f"{annotation_count} annotations")

    if payload.get("blank") is True:
        parts.append("Blank canvas")

    return "  ·  ".join(parts)


class EditorWindow(EditorHistoryMixin, ShortcutRegistryMixin, QMainWindow):
    """
    Hosts the Snappix screenshot editor UI.
    """

    close_requested = Signal()
    image_file_changed = Signal(str)
    theme_changed = Signal(str)
    batch_export_profiles_changed = Signal(object, str)
    batch_export_last_directory_changed = Signal(str)
    settings_requested = Signal()
    new_canvas_requested = Signal()
    new_tab_requested = Signal()
    import_image_tab_requested = Signal()
    import_video_tab_requested = Signal()
    export_preset_changed = Signal(str)
    export_scale_changed = Signal(float)
    export_keep_transparency_changed = Signal(bool)
    tool_stroke_widths_changed = Signal(object)
    tool_brush_hardness_changed = Signal(object)
    tool_stroke_styles_changed = Signal(object)

    def __init__(self, screenshot: QPixmap) -> None:
        """
        Initializes the editor with a screenshot image.

        Args:
            screenshot: Captured screenshot pixmap.
        """

        super().__init__()
        self.setWindowTitle(f"{APP_NAME} Editor")
        self.resize(1400, 900)
        self._current_project_path = ""
        # Where and in which format this document was last written.
        self._save_target: tuple[str, str] | None = None
        self._recovery_path = ""
        self._pinned_windows: list = []
        self._minimize_to_tray_on_close = True
        self._jpeg_quality = 90
        self._pdf_dpi = 300
        self._export_presets: dict[str, tuple[str, int, int]] = {
            EXPORT_PRESET_WEB: ("Web", 82, 150),
            EXPORT_PRESET_DOCS: ("Docs", 90, 300),
            EXPORT_PRESET_PRINT: ("Print", 96, 600),
            EXPORT_PRESET_LIGHTWEIGHT: ("Lightweight", 72, 120),
        }
        self._batch_export_profiles: list[dict[str, Any]] = [
            {
                "key": "web_fast",
                "label": "Web Fast",
                "formats": ["png", "jpg"],
                "jpg_quality": 82,
                "pdf_dpi": 150,
            },
            {
                "key": "docs_hq",
                "label": "Docs HQ",
                "formats": ["png", "jpg", "pdf"],
                "jpg_quality": 90,
                "pdf_dpi": 300,
            },
            {
                "key": "print_master",
                "label": "Print Master",
                "formats": ["png", "jpg", "pdf"],
                "jpg_quality": 96,
                "pdf_dpi": 600,
            },
        ]
        self._batch_export_profile_key = "docs_hq"
        self._batch_export_last_directory = ""

        self._record_history = True
        self._history: list[dict[str, Any]] = []
        self._history_labels: list[str] = []
        self._history_index = -1
        self._pending_history_label: str | None = None
        self._syncing_history_list = False
        self._syncing_layer_panel = False
        self._syncing_element_panel = False
        self._palette_buttons: list[QPushButton] = []
        self._color_target_widgets: dict[str, list[QWidget]] = {
            "stroke": [],
            "fill": [],
            "text": [],
        }
        self._color_group_gaps: dict[str, QWidget] = {}
        self._active_tool = Tool.SELECT
        self._locked_tool: str | None = None
        self._one_shot_tool: str | None = None
        self._tool_button_order: list[str] = []
        self._tool_button_labels: dict[str, str] = {}
        self._tool_button_to_key: dict[QToolButton, str] = {}
        self._current_stroke_color = QColor(231, 76, 60, 255)
        self._current_fill_color = QColor(231, 76, 60, 80)
        self._current_text_color = QColor(44, 62, 80, 255)
        self._eyedropper_color_target = "stroke"
        self._export_scale = 1.0
        self._export_keep_transparency = True
        self._presentation_frame = PresentationFrame()
        self._text_bold_enabled = False
        self._text_italic_enabled = False
        self._text_underline_enabled = False
        self._text_letter_spacing = 0.0
        self._text_line_spacing = 1.2
        self._text_box_padding = 10.0
        self._text_corner_radius = 6.0
        self._rect_corner_radius = 0.0
        self._shortcut_actions: dict[str, QAction] = {}
        self._editor_shortcut_overrides: dict[str, str] = {}
        self._tool_stroke_widths: dict[str, int] = normalize_tool_stroke_widths(None)
        self._tool_brush_hardness: dict[str, int] = normalize_tool_brush_hardness(None)
        self._tool_stroke_styles: dict[str, str] = normalize_tool_stroke_styles(None)
        self._tool_width_sliders: dict[str, QSlider] = {}
        self._tool_width_labels: dict[str, QLabel] = {}
        self._tool_hardness_sliders: dict[str, QSlider] = {}
        self._tool_hardness_labels: dict[str, QLabel] = {}
        self._tool_style_combos: dict[str, QComboBox] = {}
        self._tool_radius_spins: dict[str, QDoubleSpinBox] = {}

        container = QWidget(self)
        self.setCentralWidget(container)
        root = QVBoxLayout(container)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.canvas = EditorCanvas()
        self.canvas.set_screenshot(screenshot)
        self.canvas.content_changed.connect(self._on_canvas_changed)
        self.canvas.zoom_changed.connect(self._on_zoom_changed)
        self.canvas.navigate_requested.connect(self.navigate_folder_image)
        self.canvas.selection_style_changed.connect(self._on_selection_style_changed)
        self.canvas.selection_style_changed.connect(
            lambda _payload: self._refresh_element_panel()
        )
        self.canvas.crop_selection_changed.connect(self._on_crop_state_changed)
        self.canvas.crop_applied.connect(self._on_crop_applied)
        self.canvas.status_message.connect(self._on_canvas_status_message)
        self.canvas.tool_lock_escape_requested.connect(self._on_tool_lock_escape_requested)

        self._toolbar_widget = self._build_toolbar()
        root.addWidget(self._toolbar_widget, 0)

        # Canvas and element list side by side: with a picture in the foreground
        # over a background, "which one does this apply to?" has to be visible
        # at all times, not hidden behind a drop-down.
        canvas_row = QWidget(container)
        canvas_layout = QHBoxLayout(canvas_row)
        canvas_layout.setContentsMargins(0, 0, 0, 0)
        canvas_layout.setSpacing(0)
        canvas_layout.addWidget(self.canvas, 1)
        canvas_layout.addWidget(self._build_element_panel(canvas_row), 0)
        root.addWidget(canvas_row, 1)

        self._selection_info_label = QLabel("")
        self._selection_info_label.setObjectName("editorSelectionInfo")
        self._selection_info_label.setMinimumWidth(360)
        self.statusBar().addPermanentWidget(self._selection_info_label)
        self.statusBar().showMessage("Ready")
        self._build_menu()
        self.set_export_preset(EXPORT_PRESET_DOCS, emit_signal=False)
        self.set_batch_export_profiles(
            self._batch_export_profiles,
            selected_key=self._batch_export_profile_key,
            emit_signal=False,
        )
        self._push_history_state()
        self._refresh_layer_panel()
        self._refresh_element_panel()
        self._autosave_flushing = False
        self._recovery_dirty = False
        self._capture_file = ""
        # The image file this tab was opened from, for saving back into it.
        self._original_file = ""
        self._opened_from = ""
        self._autosave_timer = self.startTimer(30_000)

    def _build_element_panel(self, parent: QWidget) -> QWidget:
        """
        Builds the list of every element in the document.

        Returns:
            QWidget: Panel holding the list.
        """

        panel = QWidget(parent)
        panel.setObjectName("editorElementPanel")
        panel.setFixedWidth(ELEMENT_PANEL_WIDTH)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        caption = QLabel("Elements", panel)
        caption.setToolTip(
            "Everything in this document, topmost first. The marked entry is "
            "what Delete, Fill, Brush, and Blur apply to."
        )
        layout.addWidget(caption)

        self.element_list = QListWidget(panel)
        self.element_list.setToolTip(
            "Pick what the next action applies to. The background is the last "
            "entry; with nothing else marked it is the target, as before."
        )
        self.element_list.currentItemChanged.connect(self._on_element_list_changed)
        layout.addWidget(self.element_list, 1)

        self.element_target_label = QLabel("", panel)
        self.element_target_label.setObjectName("editorElementTarget")
        self.element_target_label.setWordWrap(True)
        layout.addWidget(self.element_target_label)
        return panel

    def _on_element_list_changed(self, current, _previous) -> None:
        """
        Makes the chosen entry the selection, and with it the target.

        Args:
            current: Newly current list row.
            _previous: Previously current row.

        Returns:
            None
        """

        if self._syncing_element_panel or current is None:
            return
        element_id = str(current.data(Qt.ItemDataRole.UserRole) or "")
        if element_id:
            self.canvas.select_element_by_id(element_id)
        self._refresh_element_panel()

    def _refresh_element_panel(self) -> None:
        """
        Rebuilds the element list and marks the current target.

        Returns:
            None
        """

        if not hasattr(self, "element_list"):
            return

        payloads = self.canvas.list_element_payloads()
        # Cleared in a finally: a stuck flag makes every later click look like
        # an echo of this refresh, and the list stops working.
        self._syncing_element_panel = True
        try:
            self.element_list.clear()
            for payload in payloads:
                entry = QListWidgetItem(str(payload.get("name") or "Element"))
                entry.setData(Qt.ItemDataRole.UserRole, str(payload.get("id") or ""))
                if not payload.get("paintable"):
                    entry.setToolTip(
                        "This element has no pixels of its own, so Delete, "
                        "Fill, Brush, and Blur do not apply to it."
                    )
                self.element_list.addItem(entry)
                if payload.get("selected"):
                    self.element_list.setCurrentItem(entry)
        finally:
            self._syncing_element_panel = False

        if self.canvas.has_unpaintable_selection():
            self.element_target_label.setText(
                "Selected element has no pixels of its own."
            )
            return
        self.element_target_label.setText(
            f"Delete, Fill, Brush and Blur go to: {self.canvas.pixel_target_name()}"
        )

    def _build_toolbar(self) -> QWidget:
        """
        Creates the compact tool strip and tabbed property panels.

        Returns:
            QWidget: Toolbar container widget.
        """

        bar = QWidget(self)
        bar.setObjectName("editorToolbar")
        bar.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        root_layout = QVBoxLayout(bar)
        root_layout.setContentsMargins(4, 1, 4, 1)
        root_layout.setSpacing(1)

        from src.draw_style_defaults import STYLE_PALETTE_COLORS

        palette_colors = STYLE_PALETTE_COLORS

        strip = FlowLayoutWidget(
            bar,
            horizontal_spacing=6,
            vertical_spacing=4,
            margin=2,
        )
        strip.setObjectName("editorToolStrip")
        strip_widgets: list[QWidget] = []

        self._tool_buttons: dict[str, QToolButton] = {}
        tool_categories: list[tuple[str, list[tuple[str, str]]]] = [
            (
                "Select",
                [
                    (Tool.SELECT, "Select"),
                    (Tool.SELECT_RECT, "Sel Rect"),
                    (Tool.SELECT_ELLIPSE, "Sel Ellipse"),
                    (Tool.SELECT_PATH, "Lasso"),
                    (Tool.MAGIC_WAND, "Magic Wand"),
                ],
            ),
            (
                "Paint",
                [
                    (Tool.BRUSH, "Brush"),
                    (Tool.ERASER, "Eraser"),
                    (Tool.BUCKET, "Fill"),
                    (Tool.EYEDROPPER, "Color Picker"),
                ],
            ),
            *SHARED_SHAPE_TOOL_CATEGORIES,
            (
                "Image",
                [
                    (Tool.FILL_BG, "Bg Fill"),
                    (Tool.BLUR, "Blur"),
                    (Tool.OCR, "OCR"),
                    (Tool.CROP, "Crop"),
                ],
            ),
        ]

        def _record_tool_button_label(tool_key: str, label: str) -> None:
            """Tracks one tool button's display label for later tooltip lookups."""
            self._tool_button_labels[tool_key] = label

        strip_widgets.extend(
            build_tool_category_strip(
                strip,
                tool_categories,
                on_tool_clicked=self._on_tool_button_clicked,
                tool_buttons=self._tool_buttons,
                tool_button_order=self._tool_button_order,
                tool_button_to_key=self._tool_button_to_key,
                category_tooltip_for=lambda title: _TOOL_CATEGORY_TOOLTIPS.get(title, title),
                event_filter_target=self,
                configure_button=lambda button: self._configure_compact_toolbar_height(button, 34),
                on_button_created=_record_tool_button_label,
            )
        )

        self._tool_buttons[Tool.SELECT].setChecked(True)
        self._setup_pixel_tool_option_menus()
        self._setup_stroke_width_tool_menus()
        self._setup_text_tool_option_menu()

        help_box = QGroupBox("Help", strip)
        help_box.setObjectName("toolCategoryBox")
        help_box.setToolTip(_TOOL_CATEGORY_TOOLTIPS["Help"])
        help_box.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        help_layout = QHBoxLayout(help_box)
        help_layout.setContentsMargins(4, 10, 4, 4)
        help_layout.setSpacing(4)
        self.tools_help_button = QToolButton()
        self.tools_help_button.setText("?")
        self.tools_help_button.setToolTip("Open the tools reference table.")
        self.tools_help_button.setFixedSize(38, 34)
        self._configure_compact_toolbar_height(self.tools_help_button, 34)
        self.tools_help_button.clicked.connect(self.show_tools_reference)
        help_layout.addWidget(self.tools_help_button)
        strip_widgets.append(help_box)

        history_box = QGroupBox("History", strip)
        history_box.setObjectName("toolCategoryBox")
        history_box.setToolTip(_TOOL_CATEGORY_TOOLTIPS["History"])
        history_box.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        history_layout = QHBoxLayout(history_box)
        history_layout.setContentsMargins(4, 10, 4, 4)
        history_layout.setSpacing(4)
        self.history_undo_button = QPushButton("Undo")
        self.history_undo_button.clicked.connect(self.undo)
        self._configure_compact_toolbar_height(self.history_undo_button)
        history_layout.addWidget(self.history_undo_button)
        self.history_redo_button = QPushButton("Redo")
        self.history_redo_button.clicked.connect(self.redo)
        self._configure_compact_toolbar_height(self.history_redo_button)
        history_layout.addWidget(self.history_redo_button)
        self.history_list_combo = QComboBox()
        self.history_list_combo.setMinimumWidth(160)
        self.history_list_combo.setMaxVisibleItems(16)
        self.history_list_combo.currentIndexChanged.connect(self._on_history_entry_selected)
        self._configure_compact_toolbar_height(self.history_list_combo)
        history_layout.addWidget(self.history_list_combo)
        self.history_status_label = QLabel("1/1")
        self._configure_compact_toolbar_height(self.history_status_label, 22)
        history_layout.addWidget(self.history_status_label)
        strip_widgets.append(history_box)

        zoom_box = QGroupBox("Zoom", strip)
        zoom_box.setObjectName("toolCategoryBox")
        zoom_box.setToolTip(_TOOL_CATEGORY_TOOLTIPS["Zoom"])
        zoom_box.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        zoom_layout = QHBoxLayout(zoom_box)
        zoom_layout.setContentsMargins(4, 10, 4, 4)
        zoom_layout.setSpacing(4)
        self.zoom_out_button = QPushButton("-")
        self.zoom_out_button.clicked.connect(self.canvas.zoom_out)
        self._configure_compact_action_button(self.zoom_out_button)
        self._configure_compact_toolbar_height(self.zoom_out_button)
        apply_zoom_step_button_style(self.zoom_out_button)
        zoom_layout.addWidget(self.zoom_out_button)

        self.zoom_label = QLabel("100%")
        self.zoom_label.setMinimumWidth(42)
        self.zoom_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._configure_compact_toolbar_height(self.zoom_label, 22)
        zoom_layout.addWidget(self.zoom_label)

        self.zoom_slider = QSlider(Qt.Orientation.Horizontal)
        self.zoom_slider.setRange(10, 400)
        self.zoom_slider.setValue(100)
        self.zoom_slider.setFixedWidth(100)
        self.zoom_slider.setToolTip("Zoom: left smaller, right larger")
        self.zoom_slider.valueChanged.connect(self._zoom_slider_changed)
        self._configure_compact_toolbar_height(self.zoom_slider, 22)
        zoom_layout.addWidget(self.zoom_slider)

        self.zoom_in_button = QPushButton("+")
        self.zoom_in_button.clicked.connect(self.canvas.zoom_in)
        self._configure_compact_action_button(self.zoom_in_button)
        self._configure_compact_toolbar_height(self.zoom_in_button)
        apply_zoom_step_button_style(self.zoom_in_button)
        zoom_layout.addWidget(self.zoom_in_button)

        self.zoom_reset_button = QPushButton("")
        self.zoom_reset_button.setIcon(build_zoom_reset_icon(QColor(get_theme_colors().text)))
        self.zoom_reset_button.clicked.connect(self.canvas.reset_zoom)
        self._configure_compact_action_button(self.zoom_reset_button)
        self._configure_compact_toolbar_height(self.zoom_reset_button)
        self.zoom_reset_button.setFixedWidth(30)
        zoom_layout.addWidget(self.zoom_reset_button)
        strip_widgets.append(zoom_box)

        strip.set_flow_widgets(strip_widgets)
        root_layout.addWidget(strip)

        self._property_tabs = QTabWidget(bar)
        self._property_tabs.setObjectName("editorPropertyTabs")
        self._property_tabs.setDocumentMode(True)
        self._property_tabs.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Maximum,
        )
        self._fitting_property_tabs = False
        self._PROPERTY_TAB_STYLE = 0
        self._PROPERTY_TAB_ARRANGE = 1
        self._PROPERTY_TAB_EXPORT = 2

        style_tab = FlowLayoutWidget(
            self._property_tabs,
            horizontal_spacing=3,
            vertical_spacing=2,
            margin=2,
        )
        style_widgets: list[QWidget] = []
        stroke_widgets: list[QWidget] = []
        fill_widgets: list[QWidget] = []
        text_widgets: list[QWidget] = []

        self.stroke_button = QPushButton("Border")
        self.stroke_button.setFixedWidth(64)
        self.stroke_button.clicked.connect(self._choose_stroke_color)
        self._configure_compact_toolbar_height(self.stroke_button)
        stroke_widgets.append(self.stroke_button)
        stroke_widgets.append(self._create_palette_row(palette_colors, "stroke"))
        self.stroke_alpha_slider = QSlider(Qt.Orientation.Horizontal)
        self.stroke_alpha_slider.setRange(0, 100)
        self.stroke_alpha_slider.setValue(100)
        self.stroke_alpha_slider.setFixedWidth(56)
        self.stroke_alpha_slider.setToolTip("Border opacity")
        self.stroke_alpha_slider.valueChanged.connect(self._stroke_alpha_changed)
        self.stroke_alpha_slider.sliderReleased.connect(self._stroke_alpha_committed)
        self._configure_compact_toolbar_height(self.stroke_alpha_slider, 22)
        stroke_widgets.append(self.stroke_alpha_slider)
        self.stroke_alpha_label = QLabel("100%")
        self._configure_compact_toolbar_height(self.stroke_alpha_label, 22)
        stroke_widgets.append(self.stroke_alpha_label)
        style_widgets.extend(stroke_widgets)

        fill_gap = self._create_toolbar_gap(6)
        self._color_group_gaps["fill"] = fill_gap
        style_widgets.append(fill_gap)
        self.fill_button = QPushButton("Fill")
        self.fill_button.setFixedWidth(52)
        self.fill_button.clicked.connect(self._choose_fill_color)
        self._configure_compact_toolbar_height(self.fill_button)
        fill_widgets.append(self.fill_button)
        fill_widgets.append(self._create_palette_row(palette_colors, "fill"))
        self.fill_alpha_slider = QSlider(Qt.Orientation.Horizontal)
        self.fill_alpha_slider.setRange(0, 100)
        self.fill_alpha_slider.setValue(31)
        self.fill_alpha_slider.setFixedWidth(56)
        self.fill_alpha_slider.setToolTip("Fill opacity")
        self.fill_alpha_slider.valueChanged.connect(self._fill_alpha_changed)
        self._configure_compact_toolbar_height(self.fill_alpha_slider, 22)
        fill_widgets.append(self.fill_alpha_slider)
        self.fill_alpha_label = QLabel("31%")
        self._configure_compact_toolbar_height(self.fill_alpha_label, 22)
        fill_widgets.append(self.fill_alpha_label)
        style_widgets.extend(fill_widgets)

        text_gap = self._create_toolbar_gap(6)
        self._color_group_gaps["text"] = text_gap
        style_widgets.append(text_gap)
        self.text_color_button = QPushButton("Text")
        self.text_color_button.setFixedWidth(52)
        self.text_color_button.clicked.connect(self._choose_text_color)
        self._configure_compact_toolbar_height(self.text_color_button)
        text_widgets.append(self.text_color_button)
        text_widgets.append(self._create_palette_row(palette_colors, "text"))
        self.text_alpha_slider = QSlider(Qt.Orientation.Horizontal)
        self.text_alpha_slider.setRange(0, 100)
        self.text_alpha_slider.setValue(100)
        self.text_alpha_slider.setFixedWidth(56)
        self.text_alpha_slider.setToolTip("Text opacity")
        self.text_alpha_slider.valueChanged.connect(self._text_alpha_changed)
        self._configure_compact_toolbar_height(self.text_alpha_slider, 22)
        text_widgets.append(self.text_alpha_slider)
        self.text_alpha_label = QLabel("100%")
        self._configure_compact_toolbar_height(self.text_alpha_label, 22)
        text_widgets.append(self.text_alpha_label)
        style_widgets.extend(text_widgets)

        shape_gap = self._create_toolbar_gap(6)
        self._color_group_gaps["shape"] = shape_gap
        style_widgets.append(shape_gap)
        shape_widgets: list[QWidget] = []

        thickness_caption = self._create_toolbar_label("Thickness")
        shape_widgets.append(thickness_caption)
        self.style_thickness_slider = QSlider(Qt.Orientation.Horizontal)
        self.style_thickness_slider.setRange(0, 64)
        self.style_thickness_slider.setFixedWidth(72)
        self.style_thickness_slider.setToolTip("Stroke thickness of the selected object.")
        self.style_thickness_slider.valueChanged.connect(self._style_thickness_changed)
        self._configure_compact_toolbar_height(self.style_thickness_slider, 22)
        shape_widgets.append(self.style_thickness_slider)
        self.style_thickness_label = QLabel("0")
        self.style_thickness_label.setMinimumWidth(20)
        self._configure_compact_toolbar_height(self.style_thickness_label, 22)
        shape_widgets.append(self.style_thickness_label)

        style_caption = self._create_toolbar_label("Style")
        shape_widgets.append(style_caption)
        self.style_stroke_style_combo = QComboBox()
        self.style_stroke_style_combo.addItem("Solid", STROKE_STYLE_SOLID)
        self.style_stroke_style_combo.addItem("Dash", STROKE_STYLE_DASH)
        self.style_stroke_style_combo.addItem("Dot", STROKE_STYLE_DOT)
        self.style_stroke_style_combo.addItem("Dash dot", STROKE_STYLE_DASH_DOT)
        self.style_stroke_style_combo.setToolTip("Line/border style of the selected object.")
        self.style_stroke_style_combo.currentIndexChanged.connect(self._style_stroke_style_changed)
        self._configure_compact_combo(self.style_stroke_style_combo, 90)
        self._configure_compact_toolbar_height(self.style_stroke_style_combo)
        shape_widgets.append(self.style_stroke_style_combo)

        radius_caption = self._create_toolbar_label("Radius")
        shape_widgets.append(radius_caption)
        self.style_radius_slider = QSlider(Qt.Orientation.Horizontal)
        self.style_radius_slider.setRange(0, MAX_CORNER_RADIUS_DEGREES)
        self.style_radius_slider.setFixedWidth(72)
        self.style_radius_slider.setToolTip("Corner radius of the selected rectangle or triangle, 0-90°.")
        self.style_radius_slider.valueChanged.connect(self._style_corner_radius_changed)
        self._configure_compact_toolbar_height(self.style_radius_slider, 22)
        shape_widgets.append(self.style_radius_slider)
        self.style_radius_label = QLabel("0°")
        self.style_radius_label.setMinimumWidth(32)
        self._configure_compact_toolbar_height(self.style_radius_label, 22)
        shape_widgets.append(self.style_radius_label)

        smoothing_caption = self._create_toolbar_label("Smoothing")
        shape_widgets.append(smoothing_caption)
        self.style_smoothing_slider = QSlider(Qt.Orientation.Horizontal)
        self.style_smoothing_slider.setRange(0, 100)
        self.style_smoothing_slider.setFixedWidth(72)
        self.style_smoothing_slider.setToolTip(
            "Rounds the corners of the selected freehand stroke. The recorded "
            "stroke is kept, so this can be moved back and forth freely."
        )
        self.style_smoothing_slider.valueChanged.connect(self._style_smoothing_preview)
        self.style_smoothing_slider.sliderReleased.connect(self._style_smoothing_committed)
        self._configure_compact_toolbar_height(self.style_smoothing_slider, 22)
        shape_widgets.append(self.style_smoothing_slider)
        self.style_smoothing_label = QLabel("0")
        self.style_smoothing_label.setMinimumWidth(20)
        self._configure_compact_toolbar_height(self.style_smoothing_label, 22)
        shape_widgets.append(self.style_smoothing_label)

        self.style_halo_check = QCheckBox("Halo")
        self.style_halo_check.setChecked(self.canvas.annotation_halo())
        self.style_halo_check.setToolTip(
            "Draw a contrasting outline behind the selected annotation so it stays "
            "readable on any background."
        )
        self.style_halo_check.toggled.connect(self._style_halo_toggled)
        self._configure_compact_toolbar_height(self.style_halo_check, 22)
        shape_widgets.append(self.style_halo_check)

        style_widgets.extend(shape_widgets)
        self._shape_group_widgets = {
            "thickness": [thickness_caption, self.style_thickness_slider, self.style_thickness_label],
            "style": [style_caption, self.style_stroke_style_combo],
            "radius": [radius_caption, self.style_radius_slider, self.style_radius_label],
            "smoothing": [
                smoothing_caption,
                self.style_smoothing_slider,
                self.style_smoothing_label,
            ],
        }

        self._color_target_widgets = {
            "stroke": stroke_widgets,
            "fill": fill_widgets,
            "text": text_widgets,
        }
        style_tab.set_flow_widgets(style_widgets)
        self._property_tabs.addTab(style_tab, "Edit")

        arrange_tab = FlowLayoutWidget(
            self._property_tabs,
            horizontal_spacing=3,
            vertical_spacing=2,
            margin=2,
        )
        arrange_widgets: list[QWidget] = []
        self.snap_to_grid_button = QToolButton()
        self.snap_to_grid_button.setText("Snap")
        self.snap_to_grid_button.setCheckable(True)
        self.snap_to_grid_button.clicked.connect(self._snap_toggled)
        self._configure_compact_toolbar_height(self.snap_to_grid_button)
        arrange_widgets.append(self.snap_to_grid_button)
        self.grid_visible_button = QToolButton()
        self.grid_visible_button.setText("Grid")
        self.grid_visible_button.setCheckable(True)
        self.grid_visible_button.clicked.connect(self._grid_toggled)
        self._configure_compact_toolbar_height(self.grid_visible_button)
        arrange_widgets.append(self.grid_visible_button)
        arrange_widgets.append(self._create_toolbar_label("Size"))
        self.grid_size_combo = QComboBox()
        self.grid_size_combo.addItems(["8", "12", "16", "20", "24", "32", "40", "48"])
        self.grid_size_combo.setCurrentText("16")
        self.grid_size_combo.currentTextChanged.connect(self._grid_size_changed)
        self._configure_compact_combo(self.grid_size_combo, 52)
        self._configure_compact_toolbar_height(self.grid_size_combo)
        arrange_widgets.append(self.grid_size_combo)
        arrange_widgets.append(self._create_toolbar_gap(6))
        arrange_widgets.append(self._create_toolbar_label("Layer"))
        self.layer_combo = QComboBox()
        self.layer_combo.setMinimumWidth(150)
        self.layer_combo.currentIndexChanged.connect(self._on_layer_combo_changed)
        self._configure_compact_toolbar_height(self.layer_combo)
        arrange_widgets.append(self.layer_combo)
        self.layer_visible_check = QCheckBox("Visible")
        self.layer_visible_check.toggled.connect(self._toggle_selected_layer_visibility)
        self._configure_compact_toolbar_height(self.layer_visible_check, 22)
        arrange_widgets.append(self.layer_visible_check)
        self.layer_lock_check = QCheckBox("Lock")
        self.layer_lock_check.toggled.connect(self._toggle_selected_layer_lock)
        self._configure_compact_toolbar_height(self.layer_lock_check, 22)
        arrange_widgets.append(self.layer_lock_check)
        self.layer_up_button = QPushButton("Up")
        self.layer_up_button.clicked.connect(self._move_selected_layer_up)
        self._configure_compact_toolbar_height(self.layer_up_button)
        arrange_widgets.append(self.layer_up_button)
        self.layer_down_button = QPushButton("Down")
        self.layer_down_button.clicked.connect(self._move_selected_layer_down)
        self._configure_compact_toolbar_height(self.layer_down_button)
        arrange_widgets.append(self.layer_down_button)
        arrange_widgets.append(self._create_toolbar_gap(6))
        arrange_widgets.append(self._create_toolbar_label("X"))
        self.geometry_x_spin = QSpinBox()
        self.geometry_x_spin.setRange(-10000, 100000)
        self._configure_compact_combo(self.geometry_x_spin, 64)
        arrange_widgets.append(self.geometry_x_spin)
        arrange_widgets.append(self._create_toolbar_label("Y"))
        self.geometry_y_spin = QSpinBox()
        self.geometry_y_spin.setRange(-10000, 100000)
        self._configure_compact_combo(self.geometry_y_spin, 64)
        arrange_widgets.append(self.geometry_y_spin)
        arrange_widgets.append(self._create_toolbar_label("W"))
        self.geometry_w_spin = QSpinBox()
        self.geometry_w_spin.setRange(2, 100000)
        self._configure_compact_combo(self.geometry_w_spin, 64)
        arrange_widgets.append(self.geometry_w_spin)
        arrange_widgets.append(self._create_toolbar_label("H"))
        self.geometry_h_spin = QSpinBox()
        self.geometry_h_spin.setRange(2, 100000)
        self._configure_compact_combo(self.geometry_h_spin, 64)
        arrange_widgets.append(self.geometry_h_spin)
        self.geometry_apply_button = QPushButton("Apply")
        self.geometry_apply_button.clicked.connect(self._apply_selected_geometry)
        self._configure_compact_toolbar_height(self.geometry_apply_button)
        arrange_widgets.append(self.geometry_apply_button)
        arrange_widgets.append(self._create_toolbar_gap(6))
        arrange_widgets.append(self._create_toolbar_label("Align"))
        self._align_buttons: list[QPushButton] = []
        for mode, label in (
            ("left", "L"),
            ("center_h", "C"),
            ("right", "R"),
            ("top", "T"),
            ("middle_v", "M"),
            ("bottom", "B"),
        ):
            button = QPushButton(label)
            button.setFixedWidth(28)
            button.setToolTip(
                f"Align selection {mode.replace('_', ' ')} "
                "(one item → document; 2+ items → each other)"
            )
            button.clicked.connect(
                lambda _checked=False, align_mode=mode: self._align_selection(align_mode)
            )
            self._configure_compact_toolbar_height(button)
            arrange_widgets.append(button)
            self._align_buttons.append(button)
        arrange_widgets.append(self._create_toolbar_label("Dist"))
        self.distribute_h_button = QPushButton("H")
        self.distribute_h_button.setFixedWidth(28)
        self.distribute_h_button.setToolTip("Distribute selection horizontally (3+ items)")
        self.distribute_h_button.clicked.connect(
            lambda: self._distribute_selection("horizontal")
        )
        self._configure_compact_toolbar_height(self.distribute_h_button)
        arrange_widgets.append(self.distribute_h_button)
        self.distribute_v_button = QPushButton("V")
        self.distribute_v_button.setFixedWidth(28)
        self.distribute_v_button.setToolTip("Distribute selection vertically (3+ items)")
        self.distribute_v_button.clicked.connect(
            lambda: self._distribute_selection("vertical")
        )
        self._configure_compact_toolbar_height(self.distribute_v_button)
        arrange_widgets.append(self.distribute_v_button)
        arrange_widgets.append(self._create_toolbar_gap(6))
        arrange_widgets.append(self._create_toolbar_label("Rotate"))
        self.rotate_ccw_button = QPushButton("-15°")
        self.rotate_ccw_button.clicked.connect(lambda: self._rotate_selection(-15.0))
        self._configure_compact_toolbar_height(self.rotate_ccw_button)
        arrange_widgets.append(self.rotate_ccw_button)
        self.rotate_cw_button = QPushButton("+15°")
        self.rotate_cw_button.clicked.connect(lambda: self._rotate_selection(15.0))
        self._configure_compact_toolbar_height(self.rotate_cw_button)
        arrange_widgets.append(self.rotate_cw_button)
        self.rotation_spin = QDoubleSpinBox()
        self.rotation_spin.setRange(-360.0, 360.0)
        self.rotation_spin.setDecimals(1)
        self.rotation_spin.setSuffix("°")
        self.rotation_spin.setFixedWidth(78)
        self._configure_compact_toolbar_height(self.rotation_spin)
        arrange_widgets.append(self.rotation_spin)
        self.rotation_apply_button = QPushButton("Set°")
        self.rotation_apply_button.clicked.connect(self._apply_rotation_spin)
        self._configure_compact_toolbar_height(self.rotation_apply_button)
        arrange_widgets.append(self.rotation_apply_button)
        self.flip_h_button = QPushButton("Flip H")
        self.flip_h_button.clicked.connect(lambda: self._flip_selection(horizontal=True))
        self._configure_compact_toolbar_height(self.flip_h_button)
        arrange_widgets.append(self.flip_h_button)
        self.flip_v_button = QPushButton("Flip V")
        self.flip_v_button.clicked.connect(lambda: self._flip_selection(vertical=True))
        self._configure_compact_toolbar_height(self.flip_v_button)
        arrange_widgets.append(self.flip_v_button)
        arrange_widgets.append(self._create_toolbar_label("Skew"))
        self.skew_x_spin = QDoubleSpinBox()
        self.skew_x_spin.setRange(-60.0, 60.0)
        self.skew_x_spin.setDecimals(1)
        self.skew_x_spin.setPrefix("X ")
        self.skew_x_spin.setSuffix("°")
        self.skew_x_spin.setFixedWidth(82)
        self._configure_compact_toolbar_height(self.skew_x_spin)
        arrange_widgets.append(self.skew_x_spin)
        self.skew_y_spin = QDoubleSpinBox()
        self.skew_y_spin.setRange(-60.0, 60.0)
        self.skew_y_spin.setDecimals(1)
        self.skew_y_spin.setPrefix("Y ")
        self.skew_y_spin.setSuffix("°")
        self.skew_y_spin.setFixedWidth(82)
        self._configure_compact_toolbar_height(self.skew_y_spin)
        arrange_widgets.append(self.skew_y_spin)
        self.skew_apply_button = QPushButton("Skew")
        self.skew_apply_button.clicked.connect(self._apply_skew_spins)
        self._configure_compact_toolbar_height(self.skew_apply_button)
        arrange_widgets.append(self.skew_apply_button)
        arrange_tab.set_flow_widgets(arrange_widgets)
        self._property_tabs.addTab(arrange_tab, "Arrange")

        export_tab = FlowLayoutWidget(
            self._property_tabs,
            horizontal_spacing=3,
            vertical_spacing=2,
            margin=2,
        )
        export_widgets: list[QWidget] = []
        export_widgets.append(self._create_toolbar_label("Preset"))
        self.export_preset_combo = QComboBox()
        self.export_preset_combo.blockSignals(True)
        for preset_key, preset_values in self._export_presets.items():
            self.export_preset_combo.addItem(preset_values[0], preset_key)
        self.export_preset_combo.blockSignals(False)
        self.export_preset_combo.currentIndexChanged.connect(self._on_export_preset_index_changed)
        self._configure_compact_combo(self.export_preset_combo, 110)
        export_widgets.append(self.export_preset_combo)
        export_widgets.append(self._create_toolbar_label("Scale"))
        self.export_scale_combo = QComboBox()
        self.export_scale_combo.addItem("@1x", 1.0)
        self.export_scale_combo.addItem("@2x", 2.0)
        self.export_scale_combo.addItem("@3x", 3.0)
        self.export_scale_combo.setCurrentIndex(0)
        self.export_scale_combo.currentIndexChanged.connect(self._on_export_scale_changed)
        self._configure_compact_combo(self.export_scale_combo, 64)
        export_widgets.append(self.export_scale_combo)
        self.export_keep_transparency_check = QCheckBox("Keep transparency")
        self.export_keep_transparency_check.setChecked(True)
        self.export_keep_transparency_check.setToolTip(
            "When unchecked, transparent pixels are filled with white (needed for JPEG)."
        )
        self.export_keep_transparency_check.toggled.connect(
            self._on_export_keep_transparency_toggled
        )
        self._configure_compact_toolbar_height(self.export_keep_transparency_check, 22)
        export_widgets.append(self.export_keep_transparency_check)
        self.presentation_frame_check = QCheckBox("Presentation")
        self.presentation_frame_check.setChecked(self._presentation_frame.enabled)
        self.presentation_frame_check.toggled.connect(self._on_presentation_frame_toggled)
        self._configure_compact_toolbar_height(self.presentation_frame_check, 22)
        export_widgets.append(self.presentation_frame_check)
        self.presentation_frame_button = QPushButton("Presentation...")
        self.presentation_frame_button.clicked.connect(self.edit_presentation_frame)
        self._configure_compact_toolbar_height(self.presentation_frame_button)
        export_widgets.append(self.presentation_frame_button)
        export_widgets.append(self._create_toolbar_label("Batch"))
        self.batch_profile_combo = QComboBox()
        self.batch_profile_combo.currentIndexChanged.connect(
            self._on_batch_profile_index_changed
        )
        self._configure_compact_combo(self.batch_profile_combo, 130)
        export_widgets.append(self.batch_profile_combo)
        self.manage_batch_profiles_button = QPushButton("Manage")
        self.manage_batch_profiles_button.clicked.connect(self.manage_batch_profiles)
        self._configure_compact_toolbar_height(self.manage_batch_profiles_button)
        export_widgets.append(self.manage_batch_profiles_button)
        self.export_batch_button = QPushButton("Batch Export")
        self.export_batch_button.clicked.connect(self.export_batch_with_dialog)
        self._configure_compact_toolbar_height(self.export_batch_button)
        export_widgets.append(self.export_batch_button)

        self.drag_out_button = ImageDragButton(self._drag_out_payload)
        self.drag_out_button.setText("Drag Out")
        self.drag_out_button.setToolTip(
            "Drag this into another application to drop the image as a PNG file."
        )
        self._configure_compact_toolbar_height(self.drag_out_button)
        export_widgets.append(self.drag_out_button)
        export_tab.set_flow_widgets(export_widgets)
        self._property_tabs.addTab(export_tab, "Export")
        self._property_tabs.installEventFilter(self)
        self._fit_property_tabs_height()

        root_layout.addWidget(self._property_tabs)
        self._update_color_button_preview(self.stroke_button, QColor("#e74c3c"))
        self._update_color_button_preview(self.fill_button, QColor(231, 76, 60, 80))
        self._update_color_button_preview(self.text_color_button, QColor("#2c3e50"))
        self._apply_toolbar_tooltips()
        self._update_style_color_visibility()
        bar.setToolTip(
            "Editor toolbar: drawing tools, history, zoom, and property tabs."
        )
        return bar

    def _resolve_style_color_targets(
        self,
        *,
        tool: str | None = None,
        selection_type: str | None = None,
    ) -> frozenset[str]:
        """
        Resolves which Style color groups apply to the current context.

        Selection wins while an annotation is selected in Select mode; otherwise
        the active drawing tool decides. Empty means hide all color controls.

        Args:
            tool: Optional tool override; defaults to the active tool.
            selection_type: Optional selection type override.

        Returns:
            frozenset[str]: Target keys among ``stroke``, ``fill``, and ``text``.
        """

        resolved_tool = str(tool or self._active_tool)
        resolved_type = str(selection_type or "").strip().lower()
        if resolved_type == "document":
            return frozenset()
        use_selection_context = (
            resolved_tool in _COLOR_SELECTION_CONTEXT_TOOLS
            or resolved_tool not in _COLOR_TARGETS_BY_TOOL
        )
        if use_selection_context:
            if not resolved_type:
                payload = self._primary_selection_payload()
                if payload is not None:
                    resolved_type = str(payload.get("type") or "").strip().lower()
            if resolved_type and resolved_type != "document":
                return _COLOR_TARGETS_BY_SELECTION.get(resolved_type, frozenset())
            return frozenset()
        return _COLOR_TARGETS_BY_TOOL.get(resolved_tool, frozenset())

    def _resolve_style_shape_targets(self, selection_type: str | None) -> frozenset[str]:
        """
        Resolves which Style shape controls (thickness/style/radius) apply.

        Unlike colors, shape controls only ever follow a single-object
        selection -- never the active tool -- since per-tool popups remain
        the place to set defaults for new draws.

        Args:
            selection_type: Selected annotation type, if any.

        Returns:
            frozenset[str]: Target keys among ``thickness``, ``style``, and ``radius``.
        """

        resolved = str(selection_type or "").strip().lower()
        if not resolved or resolved == "document":
            return frozenset()
        targets = set()
        if resolved in _SHAPE_THICKNESS_SELECTION_TYPES:
            targets.add("thickness")
        if resolved in _SHAPE_STYLE_SELECTION_TYPES:
            targets.add("style")
        if resolved == "freehand":
            targets.add("smoothing")
        if resolved in _SHAPE_RADIUS_SELECTION_TYPES:
            targets.add("radius")
        return frozenset(targets)

    def _update_style_color_visibility(
        self,
        *,
        tool: str | None = None,
        selection_type: str | None = None,
    ) -> None:
        """
        Shows only the Style color/shape groups relevant to tool or selection.

        Args:
            tool: Optional tool override.
            selection_type: Optional selection type override.

        Returns:
            None
        """

        if not hasattr(self, "_property_tabs"):
            return
        targets = self._resolve_style_color_targets(
            tool=tool,
            selection_type=selection_type,
        )
        for target_name, widgets in self._color_target_widgets.items():
            visible = target_name in targets
            for widget in widgets:
                widget.setVisible(visible)

        shape_targets = self._resolve_style_shape_targets(selection_type)
        for target_name, widgets in self._shape_group_widgets.items():
            visible = target_name in shape_targets
            for widget in widgets:
                widget.setVisible(visible)

        ordered = [name for name in ("stroke", "fill", "text") if name in targets]
        for gap_name, gap in self._color_group_gaps.items():
            if gap_name == "shape":
                continue
            # Show the leading gap only when a previous group is also visible.
            if gap_name not in targets:
                gap.setVisible(False)
                continue
            index = ordered.index(gap_name) if gap_name in ordered else -1
            gap.setVisible(index > 0)
        shape_gap = self._color_group_gaps.get("shape")
        if shape_gap is not None:
            shape_gap.setVisible(bool(shape_targets) and bool(targets))

        style_visible = bool(targets) or bool(shape_targets)
        self._property_tabs.setTabVisible(self._PROPERTY_TAB_STYLE, style_visible)
        if style_visible:
            self._fit_property_tabs_height()
        elif self._property_tabs.currentIndex() == self._PROPERTY_TAB_STYLE:
            self._property_tabs.setCurrentIndex(self._PROPERTY_TAB_ARRANGE)
            self._fit_property_tabs_height()
        else:
            self._fit_property_tabs_height()

    def _create_toolbar_gap(self, width: int = 6) -> QWidget:
        """
        Creates a fixed-width spacer used between groups in flow toolbars.

        Args:
            width: Spacer width in pixels.

        Returns:
            QWidget: Invisible fixed-width gap widget.
        """

        gap = QWidget()
        gap.setFixedWidth(max(1, int(width)))
        gap.setFixedHeight(1)
        return gap

    def _fit_property_tabs_height(self) -> None:
        """
        Constrains property tabs to the height required by tab bar and content.

        Returns:
            None
        """

        if not hasattr(self, "_property_tabs"):
            return
        if self._fitting_property_tabs:
            return
        self._fitting_property_tabs = True
        try:
            tab_bar_height = max(18, self._property_tabs.tabBar().sizeHint().height())
            available_width = max(1, self._property_tabs.contentsRect().width())
            content_height = 24
            for index in range(self._property_tabs.count()):
                page = self._property_tabs.widget(index)
                if page is None:
                    continue
                if page.hasHeightForWidth():
                    content_height = max(
                        content_height,
                        page.heightForWidth(available_width),
                    )
                else:
                    content_height = max(content_height, page.sizeHint().height())
            # Border and pane chrome around the active page.
            target_height = tab_bar_height + content_height + 2
            if self._property_tabs.height() != target_height:
                self._property_tabs.setFixedHeight(target_height)
        finally:
            self._fitting_property_tabs = False

    def _focus_property_tab_for_context(
        self,
        tool: str | None = None,
        selection_type: str | None = None,
    ) -> None:
        """
        Switches the property tab based on active tool or selection.

        Args:
            tool: Active tool identifier.
            selection_type: Selected annotation type when available.

        Returns:
            None
        """

        if not hasattr(self, "_property_tabs"):
            return
        self._update_style_color_visibility(tool=tool, selection_type=selection_type)
        targets = self._resolve_style_color_targets(
            tool=tool,
            selection_type=selection_type,
        )
        if targets:
            self._property_tabs.setCurrentIndex(self._PROPERTY_TAB_STYLE)

    def _build_tool_icon(self, tool: str, *, locked: bool = False) -> QIcon:
        """
        Builds a vector icon for one toolbar drawing tool.

        Args:
            tool: Tool identifier.
            locked: True to overlay a lock badge on the icon.

        Returns:
            QIcon: Rendered icon.
        """

        return build_tool_icon(tool, locked=locked)

    def _configure_compact_toolbar_height(self, widget: QWidget, height: int = 24) -> None:
        """
        Applies a fixed compact height to one toolbar control.

        Args:
            widget: Target widget.
            height: Fixed height in pixels.

        Returns:
            None
        """

        widget.setFixedHeight(height)
        widget.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        if isinstance(widget, QComboBox):
            widget.setMaxVisibleItems(16)

    def _create_toolbar_label(self, text: str) -> QLabel:
        """
        Creates a compact label sized to the toolbar control row height.

        Args:
            text: Visible label caption.

        Returns:
            QLabel: Compact toolbar label.
        """

        label = QLabel(text)
        label.setObjectName("toolbarFieldLabel")
        label.setAlignment(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft)
        self._configure_compact_toolbar_height(label, 22)
        return label

    def _configure_compact_combo(self, combo: QWidget, width: int) -> None:
        """
        Applies a fixed compact width to one toolbar combo or spin box.

        Args:
            combo: Target combo or spin box.
            width: Fixed width in pixels.

        Returns:
            None
        """

        combo.setFixedWidth(width)
        combo.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._configure_compact_toolbar_height(combo)

    def _configure_compact_icon_button(self, button: QToolButton) -> None:
        """
        Applies compact dimensions to one icon-style toolbar button.

        Args:
            button: Target tool button.

        Returns:
            None
        """

        button.setFixedSize(24, 24)
        button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def _configure_menu_tool_button(self, button: QToolButton) -> None:
        """
        Configures a tool strip button that shows a dropdown menu arrow.

        Marks the button for stylesheet icon padding so the glyph sits in the
        left content area instead of being centered over the menu strip.

        Args:
            button: Tool button that already has a menu attached.

        Returns:
            None
        """

        button.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        button.setFixedSize(50, 34)
        button.setProperty("menuTool", True)
        style = button.style()
        if style is not None:
            style.unpolish(button)
            style.polish(button)
        button.update()

    def _configure_compact_action_button(self, button: QPushButton) -> None:
        """
        Applies minimum necessary width to one compact action button.

        Args:
            button: Target push button.

        Returns:
            None
        """

        button.setFixedWidth(max(24, button.sizeHint().width()))
        self._configure_compact_toolbar_height(button)

    def _create_palette_row(self, colors: list[QColor], target: str) -> QWidget:
        """
        Builds one compact horizontal row of palette swatches.

        Args:
            colors: Palette colors to show.
            target: Style target key (stroke, fill, text).

        Returns:
            QWidget: Row widget with 2px horizontal spacing between swatches.
        """

        row = QWidget()
        row.setObjectName("paletteSwatchRow")
        row.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Maximum)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        for color in colors:
            layout.addWidget(self._create_palette_button(color, target))
        return row

    def _create_palette_button(self, color: QColor, target: str) -> QPushButton:
        """
        Builds one compact palette button for direct color assignment.

        Args:
            color: Palette color to apply.
            target: Style target key (stroke, fill, text).

        Returns:
            QPushButton: Palette button.
        """

        button = QPushButton("")
        button.setObjectName("paletteSwatch")
        button.setFixedSize(18, 18)
        button.setToolTip(f"Apply {color.name()} to {target}")
        button.setProperty("paletteColor", color.name(QColor.NameFormat.HexArgb))
        button.setStyleSheet(palette_button_stylesheet(color))
        button.clicked.connect(
            lambda _checked=False, t=target, c=QColor(color): self._apply_palette_color(
                target=t,
                color=c,
            )
        )
        self._palette_buttons.append(button)
        return button

    def _tool_tooltip_text(self, tool: str) -> str:
        """
        Returns the English tooltip for one drawing tool button.

        Args:
            tool: Tool identifier.

        Returns:
            str: Descriptive tooltip text.
        """

        return format_tool_tooltip(tool)

    def _apply_toolbar_tooltips(self) -> None:
        """
        Adds English tooltip text to all toolbar and property-panel controls.

        Returns:
            None
        """

        for tool_key, button in self._tool_buttons.items():
            button.setToolTip(self._tool_tooltip_text(tool_key))

        self.canvas.setToolTip(
            "Canvas workspace: the document and annotations live here."
        )
        self._property_tabs.setToolTip(
            "Property tabs: Style, Arrange, and Export controls for the selection."
        )
        self._property_tabs.setTabToolTip(
            self._PROPERTY_TAB_STYLE,
            "Style: border, fill, and text colors for the active tool or selection.",
        )
        self._property_tabs.setTabToolTip(
            self._PROPERTY_TAB_ARRANGE,
            "Arrange: grid, layers, geometry, align, distribute, rotate, flip, and skew.",
        )
        self._property_tabs.setTabToolTip(
            self._PROPERTY_TAB_EXPORT,
            "Export: quality presets, scale, transparency, and batch export profiles.",
        )

        self.text_style_combo.setToolTip("Select plain text, text box, or speech bubble.")
        self.stroke_button.setToolTip("Open border color picker.")
        self.fill_button.setToolTip("Open background color picker.")
        self.text_color_button.setToolTip("Open text color picker.")
        self.stroke_alpha_slider.setToolTip("Set border opacity.")
        self.fill_alpha_slider.setToolTip("Set background opacity.")
        self.text_alpha_slider.setToolTip("Set text opacity.")
        self.font_family_combo.setToolTip("Select text font family.")
        self.font_size_combo.setToolTip("Select text font size.")
        self.text_bold_button.setToolTip("Toggle bold text style.")
        self.text_italic_button.setToolTip("Toggle italic text style.")
        self.text_underline_button.setToolTip("Toggle underline text style.")
        self.text_letter_spacing_spin.setToolTip("Adjust text letter spacing.")
        self.text_line_spacing_spin.setToolTip("Adjust multiline line spacing.")
        self.text_padding_spin.setToolTip("Adjust text box inner padding.")
        self.text_radius_spin.setToolTip("Adjust text box corner radius.")
        self.snap_to_grid_button.setToolTip("Snap drawing and movement to grid.")
        self.grid_visible_button.setToolTip("Show or hide the alignment grid.")
        self.grid_size_combo.setToolTip("Choose grid spacing in pixels.")
        self.zoom_slider.setToolTip("Adjust zoom level. Shortcut: Mouse Wheel.")
        self.zoom_in_button.setToolTip("Zoom in. Shortcut: + or Mouse Wheel.")
        self.zoom_out_button.setToolTip("Zoom out. Shortcut: - or Mouse Wheel.")
        self.zoom_reset_button.setToolTip("Reset zoom to fit.")
        self.zoom_label.setToolTip("Current zoom percentage.")
        self.history_undo_button.setToolTip("Undo the last change.")
        self.history_redo_button.setToolTip("Redo the last undone change.")
        self.history_list_combo.setToolTip("History entries with action names.")
        self.history_status_label.setToolTip("Current history position.")
        self.layer_combo.setToolTip("Select one layer to inspect or edit.")
        self.layer_visible_check.setToolTip("Toggle visibility for selected layer.")
        self.layer_lock_check.setToolTip("Lock selected layer against edits.")
        self.layer_up_button.setToolTip("Move selected layer one step toward the front.")
        self.layer_down_button.setToolTip("Move selected layer one step toward the back.")
        self.geometry_x_spin.setToolTip("Set selected layer X position.")
        self.geometry_y_spin.setToolTip("Set selected layer Y position.")
        self.geometry_w_spin.setToolTip("Set selected layer width.")
        self.geometry_h_spin.setToolTip("Set selected layer height.")
        self.geometry_apply_button.setToolTip("Apply X/Y/W/H values to selected layer.")
        self.rotate_ccw_button.setToolTip("Rotate selection 15 degrees counter-clockwise.")
        self.rotate_cw_button.setToolTip("Rotate selection 15 degrees clockwise.")
        self.rotation_spin.setToolTip("Absolute rotation angle for the selection.")
        self.rotation_apply_button.setToolTip("Apply the absolute rotation angle.")
        self.flip_h_button.setToolTip("Flip selection horizontally.")
        self.flip_v_button.setToolTip("Flip selection vertically.")
        self.skew_x_spin.setToolTip("Horizontal skew angle in degrees.")
        self.skew_y_spin.setToolTip("Vertical skew angle in degrees.")
        self.skew_apply_button.setToolTip("Apply skew angles to the selection.")
        self.distribute_h_button.setToolTip(
            "Distribute selection horizontally (requires 3+ unlocked items)."
        )
        self.distribute_v_button.setToolTip(
            "Distribute selection vertically (requires 3+ unlocked items)."
        )
        self.export_preset_combo.setToolTip("Select export quality preset.")
        self.export_scale_combo.setToolTip("Export resolution scale (@1x, @2x, or @3x).")
        self.export_keep_transparency_check.setToolTip(
            "When unchecked, transparent pixels are filled with white (needed for JPEG)."
        )
        self.batch_profile_combo.setToolTip("Select named batch export profile.")
        self.manage_batch_profiles_button.setToolTip(
            "Rename, duplicate, delete, and reorder batch profiles."
        )
        self.export_batch_button.setToolTip("Export current tab to multiple formats.")
        self.presentation_frame_check.setToolTip(
            "Frame exports with padding, rounded corners, a shadow, and a backdrop."
        )
        self.presentation_frame_button.setToolTip(
            "Open the presentation frame settings with a live preview."
        )
        self.tools_help_button.setToolTip("Open the tools reference table.")
    def _build_menu(self) -> None:
        """
        Builds the application menu bar and registers shortcut actions.

        Returns:
            None
        """

        menu = self.menuBar()
        file_menu = menu.addMenu("File")
        edit_menu = menu.addMenu("Edit")
        view_menu = menu.addMenu("View")
        help_menu = menu.addMenu("Help")

        new_canvas_action = QAction("New Canvas...", self)
        new_canvas_action.setToolTip("Create a blank canvas with a custom size.")
        new_canvas_action.triggered.connect(self.new_canvas_requested.emit)
        file_menu.addAction(new_canvas_action)
        self._register_shortcut_action("new_canvas", new_canvas_action)

        new_tab_action = QAction("New Tab", self)
        new_tab_action.setToolTip("Open a new empty editor tab.")
        new_tab_action.triggered.connect(self.new_tab_requested.emit)
        file_menu.addAction(new_tab_action)
        self._register_shortcut_action("new_tab", new_tab_action)

        file_menu.addSeparator()

        open_action = QAction("Open Project...", self)
        open_action.setToolTip("Open an existing Snappix project.")
        open_action.triggered.connect(self.open_project)
        file_menu.addAction(open_action)
        self._register_shortcut_action("open_project", open_action)

        # Import belongs with the other file operations; the Edit menu keeps the
        # same action so the place people already know still works.
        self._import_image_action = QAction("Import Image...", self)
        self._import_image_action.setToolTip(
            "Insert an image file into the current document."
        )
        self._import_image_action.triggered.connect(self.import_image)
        file_menu.addAction(self._import_image_action)

        import_image_tab_action = QAction("Import Image as New Tab...", self)
        import_image_tab_action.setToolTip(
            "Open an external image in a new editor tab with a movable layer."
        )
        import_image_tab_action.triggered.connect(self.import_image_tab_requested.emit)
        file_menu.addAction(import_image_tab_action)

        import_video_tab_action = QAction("Import Video...", self)
        import_video_tab_action.setToolTip(
            "Open an external video file or Snappix video project in a new tab."
        )
        import_video_tab_action.triggered.connect(self.import_video_tab_requested.emit)
        file_menu.addAction(import_video_tab_action)

        file_menu.addSeparator()

        save_action = QAction("Save", self)
        save_action.setToolTip(
            "Save into the image file this came from. A new document asks for "
            "a name and offers PNG first."
        )
        save_action.triggered.connect(self.save_document)
        file_menu.addAction(save_action)
        self._register_shortcut_action("save_project", save_action)

        save_as_action = QAction("Save As...", self)
        save_as_action.setToolTip("Save under a new name and pick the format.")
        save_as_action.triggered.connect(self.save_document_as)
        file_menu.addAction(save_as_action)
        self._register_shortcut_action("save_project_as", save_as_action)

        save_project_action = QAction("Save Project", self)
        save_project_action.setToolTip(
            "Save as an editable project file, keeping every annotation "
            "separate so it can be changed later."
        )
        save_project_action.triggered.connect(self.save_project)
        file_menu.addAction(save_project_action)

        save_project_as_action = QAction("Save Project As...", self)
        save_project_as_action.setToolTip("Save the project under a new file name.")
        save_project_as_action.triggered.connect(self.save_project_as)
        file_menu.addAction(save_project_as_action)

        # All export entries live in one submenu so the File menu stays short.
        self.export_menu = file_menu.addMenu("Export")
        self.export_menu.setToolTip("Export the current tab to an image, PDF, SVG, or several at once.")

        export_action = QAction("Export...", self)
        export_action.setToolTip("Open export dialog for image or PDF.")
        export_action.triggered.connect(self.export_with_dialog)
        self.export_menu.addAction(export_action)
        self._register_shortcut_action("export", export_action)

        export_png = QAction("Export as PNG...", self)
        export_png.setToolTip("Export the composited image as PNG.")
        export_png.triggered.connect(lambda: self.export_image("PNG"))
        self.export_menu.addAction(export_png)

        export_jpg = QAction("Export as JPEG...", self)
        export_jpg.setToolTip("Export the composited image as JPEG.")
        export_jpg.triggered.connect(lambda: self.export_image("JPG"))
        self.export_menu.addAction(export_jpg)

        export_pdf = QAction("Export as PDF...", self)
        export_pdf.setToolTip("Export the composited image as PDF.")
        export_pdf.triggered.connect(self.export_pdf)
        self.export_menu.addAction(export_pdf)

        export_svg = QAction("Export as SVG...", self)
        export_svg.setToolTip(
            "Export the composited image as a standard SVG (raster embedded)."
        )
        export_svg.triggered.connect(self.export_svg)
        self.export_menu.addAction(export_svg)

        self.export_menu.addSeparator()

        export_batch = QAction("Batch Export...", self)
        export_batch.setToolTip("Export current tab to multiple formats at once.")
        export_batch.triggered.connect(self.export_batch_with_dialog)
        self.export_menu.addAction(export_batch)

        file_menu.addSeparator()

        print_action = QAction("Print...", self)
        print_action.setToolTip("Print the composited image.")
        print_action.triggered.connect(self.print_image)
        file_menu.addAction(print_action)
        self._register_shortcut_action("print", print_action)

        file_menu.addSeparator()

        close_action = QAction("Close", self)
        close_action.setToolTip("Close this editor tab.")
        close_action.triggered.connect(self.close)
        file_menu.addAction(close_action)
        self._register_shortcut_action("close_tab", close_action)

        self.undo_action = QAction("Undo", self)
        self.undo_action.setToolTip("Undo the last change.")
        self.undo_action.triggered.connect(self.undo)
        edit_menu.addAction(self.undo_action)
        self._register_shortcut_action("undo", self.undo_action)

        self.redo_action = QAction("Redo", self)
        self.redo_action.setToolTip("Redo the last undone change.")
        self.redo_action.triggered.connect(self.redo)
        edit_menu.addAction(self.redo_action)
        self._register_shortcut_action("redo", self.redo_action)

        duplicate_action = QAction("Duplicate", self)
        duplicate_action.setToolTip("Duplicate the current selection.")
        duplicate_action.triggered.connect(self._duplicate_selection)
        edit_menu.addAction(duplicate_action)
        self._register_shortcut_action("duplicate", duplicate_action)

        edit_menu.addSeparator()

        pin_action = QAction("Pin to Screen", self)
        pin_action.setToolTip(
            "Keep this image floating above all windows as a reference."
        )
        pin_action.triggered.connect(self.pin_to_screen)
        view_menu.addAction(pin_action)

        image_size_action = QAction("Image Size...", self)
        image_size_action.setToolTip(
            "Resize the whole document; annotations scale with the image."
        )
        image_size_action.triggered.connect(self.change_image_size)
        edit_menu.addAction(image_size_action)

        image_box = self._tool_buttons[Tool.CROP].parentWidget()
        for key, label, tooltip, clockwise in (
            ("rotate_left", "Rotate Left", "Rotate Left: turns the whole picture 90° counter-clockwise (Ctrl+L)", False),
            ("rotate_right", "Rotate Right", "Rotate Right: turns the whole picture 90° clockwise (Ctrl+R)", True),
        ):
            rotate_action = QAction(build_tool_icon(key), label, self)
            rotate_action.setToolTip(tooltip)
            rotate_action.triggered.connect(
                lambda _checked=False, right=clockwise: self.canvas.rotate_document(clockwise=right)
            )
            edit_menu.addAction(rotate_action)
            self._register_shortcut_action(key, rotate_action)
            button = QToolButton(image_box)
            button.setDefaultAction(rotate_action)
            button.setIconSize(self._tool_buttons[Tool.CROP].iconSize())
            button.setFixedSize(38, 34)
            image_box.layout().addWidget(button)

        flatten_action = QAction("Flatten Annotations", self)
        flatten_action.setToolTip(
            "Burn all annotations into the screenshot as one fixed image."
        )
        flatten_action.triggered.connect(self.canvas.flatten_annotations)
        edit_menu.addAction(flatten_action)
        self._register_shortcut_action("flatten", flatten_action)

        edit_menu.addSeparator()

        bring_forward_action = QAction("Bring Forward", self)
        bring_forward_action.setToolTip("Move selection one layer up.")
        bring_forward_action.triggered.connect(self.canvas.bring_selected_forward)
        edit_menu.addAction(bring_forward_action)

        send_backward_action = QAction("Send Backward", self)
        send_backward_action.setToolTip("Move selection one layer down.")
        send_backward_action.triggered.connect(self.canvas.send_selected_backward)
        edit_menu.addAction(send_backward_action)

        bring_to_front_action = QAction("Bring to Front", self)
        bring_to_front_action.setToolTip("Move selection to the top layer.")
        bring_to_front_action.triggered.connect(self.canvas.bring_selected_to_front)
        edit_menu.addAction(bring_to_front_action)

        send_to_back_action = QAction("Send to Back", self)
        send_to_back_action.setToolTip("Move selection to the bottom layer.")
        send_to_back_action.triggered.connect(self.canvas.send_selected_to_back)
        edit_menu.addAction(send_to_back_action)

        edit_menu.addSeparator()

        edit_menu.addAction(self._import_image_action)

        cut_from_item_action = QAction("Cut Out of Element", self)
        cut_from_item_action.setToolTip(
            "Remove the marked region from the selected element only, leaving "
            "the picture underneath untouched. Select an element, mark a region "
            "with Marquee, Lasso, or Magic Wand, then use this."
        )
        cut_from_item_action.triggered.connect(self.cut_out_of_selected_element)
        edit_menu.addAction(cut_from_item_action)

        select_all_action = QAction("Select All", self)
        select_all_action.setToolTip("Mark the whole drawing area, ready to copy.")
        select_all_action.triggered.connect(self.select_entire_drawing_area)
        edit_menu.addAction(select_all_action)
        self._register_shortcut_action("select_all", select_all_action)

        copy_image_action = QAction("Copy", self)
        copy_image_action.setToolTip(
            "Copy selected annotations, or the full drawing area when nothing is selected."
        )
        copy_image_action.triggered.connect(self.copy_current_image_to_clipboard)
        edit_menu.addAction(copy_image_action)
        self._register_shortcut_action("copy", copy_image_action)

        paste_action = QAction("Paste", self)
        paste_action.setToolTip("Paste text, image, or Snappix clipboard payloads.")
        paste_action.triggered.connect(self.paste_from_clipboard)
        edit_menu.addAction(paste_action)
        self._register_shortcut_action("paste", paste_action)

        copy_canvas_area_action = QAction("Copy Drawing Area", self)
        copy_canvas_area_action.setToolTip("Copy this tab drawing area for another tab.")
        copy_canvas_area_action.triggered.connect(self.copy_drawing_area_to_clipboard)
        edit_menu.addAction(copy_canvas_area_action)
        self._register_shortcut_action("copy_drawing_area", copy_canvas_area_action)

        paste_canvas_area_action = QAction("Paste Drawing Area", self)
        paste_canvas_area_action.setToolTip("Paste copied drawing area into this tab.")
        paste_canvas_area_action.triggered.connect(self.paste_drawing_area_from_clipboard)
        edit_menu.addAction(paste_canvas_area_action)
        self._register_shortcut_action("paste_drawing_area", paste_canvas_area_action)

        theme_menu = view_menu.addMenu("Theme")
        self._theme_action_group = QActionGroup(self)
        self._theme_action_group.setExclusive(True)
        self.theme_dark_action = QAction("Dark", self)
        self.theme_dark_action.setCheckable(True)
        self.theme_dark_action.setToolTip("Use the dark application theme.")
        self.theme_dark_action.triggered.connect(
            lambda: self.theme_changed.emit(THEME_DARK)
        )
        self._theme_action_group.addAction(self.theme_dark_action)
        theme_menu.addAction(self.theme_dark_action)
        self.theme_light_action = QAction("Light", self)
        self.theme_light_action.setCheckable(True)
        self.theme_light_action.setToolTip("Use the light application theme.")
        self.theme_light_action.triggered.connect(
            lambda: self.theme_changed.emit(THEME_LIGHT)
        )
        self._theme_action_group.addAction(self.theme_light_action)
        theme_menu.addAction(self.theme_light_action)
        self.theme_slate_action = QAction("Slate", self)
        self.theme_slate_action.setCheckable(True)
        self.theme_slate_action.setToolTip("Use the cool slate application theme.")
        self.theme_slate_action.triggered.connect(
            lambda: self.theme_changed.emit(THEME_SLATE)
        )
        self._theme_action_group.addAction(self.theme_slate_action)
        theme_menu.addAction(self.theme_slate_action)
        self.theme_sepia_action = QAction("Sepia", self)
        self.theme_sepia_action.setCheckable(True)
        self.theme_sepia_action.setToolTip("Use the warm sepia application theme.")
        self.theme_sepia_action.triggered.connect(
            lambda: self.theme_changed.emit(THEME_SEPIA)
        )
        self._theme_action_group.addAction(self.theme_sepia_action)
        theme_menu.addAction(self.theme_sepia_action)

        view_menu.addSeparator()
        zoom_in_action = QAction("Zoom In", self)
        zoom_in_action.setToolTip("Zoom in on the canvas.")
        zoom_in_action.triggered.connect(self.canvas.zoom_in)
        view_menu.addAction(zoom_in_action)
        self._register_shortcut_action("zoom_in", zoom_in_action)

        zoom_out_action = QAction("Zoom Out", self)
        zoom_out_action.setToolTip("Zoom out on the canvas.")
        zoom_out_action.triggered.connect(self.canvas.zoom_out)
        view_menu.addAction(zoom_out_action)
        self._register_shortcut_action("zoom_out", zoom_out_action)

        zoom_reset_action = QAction("Reset Zoom", self)
        zoom_reset_action.setToolTip("Reset zoom to fit the document.")
        zoom_reset_action.triggered.connect(self.canvas.reset_zoom)
        view_menu.addAction(zoom_reset_action)
        self._register_shortcut_action("zoom_reset", zoom_reset_action)

        scale_up_action = QAction("Scale Selection Up", self)
        scale_up_action.setToolTip("Scale the current selection larger.")
        scale_up_action.triggered.connect(lambda: self.canvas.resize_selected_items(1.1))
        view_menu.addAction(scale_up_action)
        self._register_shortcut_action("scale_selection_up", scale_up_action)

        scale_down_action = QAction("Scale Selection Down", self)
        scale_down_action.setToolTip("Scale the current selection smaller.")
        scale_down_action.triggered.connect(lambda: self.canvas.resize_selected_items(0.9))
        view_menu.addAction(scale_down_action)
        self._register_shortcut_action("scale_selection_down", scale_down_action)

        settings_action = QAction("Settings...", self)
        settings_action.setToolTip("Configure hotkeys, shortcuts, and capture behavior.")
        settings_action.triggered.connect(self.settings_requested.emit)
        view_menu.addAction(settings_action)

        update_action = QAction("Check for Updates...", self)
        update_action.setToolTip("Check GitHub for a newer version of Snappix.")
        update_action.triggered.connect(self._check_for_updates)
        help_menu.addAction(update_action)

        about_action = QAction("About", self)
        about_action.setToolTip("Show application information.")
        about_action.triggered.connect(self.show_about)
        help_menu.addAction(about_action)

        manual_action = QAction("Manual", self)
        manual_action.setToolTip("Show a short manual and the current keyboard shortcuts.")
        manual_action.triggered.connect(self.show_manual)
        help_menu.addAction(manual_action)

        for action_id, tool_key in [
            ("tool_select_rect", Tool.SELECT_RECT),
            ("tool_select_ellipse", Tool.SELECT_ELLIPSE),
            ("tool_select_path", Tool.SELECT_PATH),
            ("tool_magic_wand", Tool.MAGIC_WAND),
            ("tool_brush", Tool.BRUSH),
            ("tool_eraser", Tool.ERASER),
            ("tool_bucket", Tool.BUCKET),
            ("tool_eyedropper", Tool.EYEDROPPER),
        ]:
            tool_action = QAction(self)
            tool_action.triggered.connect(
                lambda _checked=False, selected=tool_key: self._on_tool_button_clicked(selected)
            )
            self.addAction(tool_action)
            self._register_shortcut_action(action_id, tool_action)

        self.apply_editor_shortcuts({})
        self._update_undo_redo_actions()

    def _setup_pixel_tool_option_menus(self) -> None:
        """
        Attaches popup menus for Contiguous and Delete erase mode to pixel tools.

        Returns:
            None
        """

        self.wand_contiguous_action = QAction("Contiguous", self)
        self.wand_contiguous_action.setCheckable(True)
        self.wand_contiguous_action.setChecked(self.canvas.wand_contiguous())
        self.wand_contiguous_action.setToolTip(
            "When checked, Magic Wand selects only connected matching pixels. "
            "When unchecked, all matching colors are selected."
        )
        self.wand_contiguous_action.toggled.connect(self._wand_contiguous_changed)

        self.erase_transparent_action = QAction("Erase: Transparent", self)
        self.erase_transparent_action.setCheckable(True)
        self.erase_transparent_action.setToolTip(
            "Delete clears the pixel selection to transparent."
        )
        self.erase_fill_action = QAction("Erase: Fill color", self)
        self.erase_fill_action.setCheckable(True)
        self.erase_fill_action.setToolTip(
            "Delete fills the pixel selection with the current Fill color."
        )
        erase_group = QActionGroup(self)
        erase_group.setExclusive(True)
        erase_group.addAction(self.erase_transparent_action)
        erase_group.addAction(self.erase_fill_action)
        if self.canvas.erase_mode() == ERASE_MODE_FILL:
            self.erase_fill_action.setChecked(True)
        else:
            self.erase_transparent_action.setChecked(True)
        self.erase_transparent_action.triggered.connect(self._erase_mode_action_changed)
        self.erase_fill_action.triggered.connect(self._erase_mode_action_changed)

        selection_tools = (
            Tool.SELECT_RECT,
            Tool.SELECT_ELLIPSE,
            Tool.SELECT_PATH,
        )
        erase_menu = QMenu(self)
        erase_menu.addAction(self.erase_transparent_action)
        erase_menu.addAction(self.erase_fill_action)
        for tool_key in selection_tools:
            button = self._tool_buttons[tool_key]
            button.setMenu(erase_menu)
            self._configure_menu_tool_button(button)

        wand_menu = QMenu(self)
        tolerance_action = QWidgetAction(wand_menu)
        tolerance_row = QWidget(wand_menu)
        tolerance_layout = QHBoxLayout(tolerance_row)
        tolerance_layout.setContentsMargins(10, 8, 10, 8)
        tolerance_layout.setSpacing(8)
        tolerance_title = QLabel("Tolerance", tolerance_row)
        tolerance_title.setToolTip(
            "Magic Wand color tolerance (0–255). Higher values select a wider color range."
        )
        tolerance_layout.addWidget(tolerance_title)
        self.wand_tolerance_slider = QSlider(Qt.Orientation.Horizontal, tolerance_row)
        self.wand_tolerance_slider.setRange(0, 255)
        self.wand_tolerance_slider.setValue(self.canvas.wand_tolerance())
        self.wand_tolerance_slider.setMinimumWidth(120)
        self.wand_tolerance_slider.setToolTip(
            "Magic Wand color tolerance (0–255). Higher values select a wider color range."
        )
        self.wand_tolerance_slider.valueChanged.connect(self._wand_tolerance_changed)
        tolerance_layout.addWidget(self.wand_tolerance_slider, 1)
        self.wand_tolerance_label = QLabel(str(self.canvas.wand_tolerance()), tolerance_row)
        self.wand_tolerance_label.setMinimumWidth(28)
        self.wand_tolerance_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tolerance_layout.addWidget(self.wand_tolerance_label)
        tolerance_action.setDefaultWidget(tolerance_row)
        wand_menu.addAction(tolerance_action)
        wand_menu.addSeparator()
        wand_menu.addAction(self.wand_contiguous_action)
        wand_menu.addSeparator()
        wand_menu.addAction(self.erase_transparent_action)
        wand_menu.addAction(self.erase_fill_action)
        wand_button = self._tool_buttons[Tool.MAGIC_WAND]
        wand_button.setMenu(wand_menu)
        self._configure_menu_tool_button(wand_button)

        eyedropper_menu = QMenu(self)
        self.eyedropper_stroke_action = QAction("Sample → Border", self)
        self.eyedropper_stroke_action.setCheckable(True)
        self.eyedropper_stroke_action.setChecked(True)
        self.eyedropper_fill_action = QAction("Sample → Fill", self)
        self.eyedropper_fill_action.setCheckable(True)
        eyedropper_group = QActionGroup(self)
        eyedropper_group.setExclusive(True)
        eyedropper_group.addAction(self.eyedropper_stroke_action)
        eyedropper_group.addAction(self.eyedropper_fill_action)
        self.eyedropper_stroke_action.triggered.connect(
            lambda: self._set_eyedropper_target("stroke")
        )
        self.eyedropper_fill_action.triggered.connect(
            lambda: self._set_eyedropper_target("fill")
        )
        eyedropper_menu.addAction(self.eyedropper_stroke_action)
        eyedropper_menu.addAction(self.eyedropper_fill_action)
        eyedropper_button = self._tool_buttons[Tool.EYEDROPPER]
        eyedropper_button.setMenu(eyedropper_menu)
        self._configure_menu_tool_button(eyedropper_button)

        self._setup_blur_tool_option_menu()
        self._setup_crop_tool_option_menu()

    def _setup_stroke_width_tool_menus(self) -> None:
        """
        Attaches Width / Harden / Style popup menus to drawing tools.

        Returns:
            None
        """

        width_tools = (
            Tool.BRUSH,
            Tool.ERASER,
            Tool.RECT,
            Tool.ELLIPSE,
            Tool.TRIANGLE,
            Tool.STAR,
            Tool.POLYGON,
            Tool.LINE,
            Tool.POLYLINE,
            Tool.ARROW,
            Tool.DOUBLE_ARROW,
            Tool.BENT_ARROW,
            Tool.SPOTLIGHT,
        )
        for tool_key in width_tools:
            button = self._tool_buttons.get(tool_key)
            if button is None:
                continue
            menu = QMenu(self)
            panel_action = QWidgetAction(menu)
            panel = QWidget(menu)
            root = QVBoxLayout(panel)
            root.setContentsMargins(10, 8, 10, 8)
            root.setSpacing(6)

            width_row = QHBoxLayout()
            width_row.setSpacing(8)
            width_title = QLabel("Thickness", panel)
            width_title.setMinimumWidth(44)
            width_title.setToolTip(
                "Default stroke thickness for new draws with this tool "
                "(0 = no border for shapes). Edit a selected object's own "
                "thickness from the Style panel instead."
            )
            width_row.addWidget(width_title)
            slider = QSlider(Qt.Orientation.Horizontal, panel)
            minimum = 1 if tool_key in BRUSH_WIDTH_TOOLS else 0
            slider.setRange(minimum, 64)
            slider.setValue(self._tool_stroke_widths.get(tool_key, 6))
            slider.setMinimumWidth(120)
            slider.setProperty("widthTool", tool_key)
            slider.valueChanged.connect(self._tool_menu_width_changed)
            width_row.addWidget(slider, 1)
            value_label = QLabel(str(slider.value()), panel)
            value_label.setMinimumWidth(28)
            value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            slider.valueChanged.connect(
                lambda value, label=value_label: label.setText(str(int(value)))
            )
            width_row.addWidget(value_label)
            root.addLayout(width_row)
            self._tool_width_sliders[tool_key] = slider
            self._tool_width_labels[tool_key] = value_label

            if tool_key in HARDNESS_AWARE_TOOLS:
                hard_row = QHBoxLayout()
                hard_row.setSpacing(8)
                hard_title = QLabel("Hard", panel)
                hard_title.setMinimumWidth(44)
                hard_title.setToolTip(
                    "Brush / eraser edge hardness for this tool "
                    "(0 = soft edge, 100 = hard edge)."
                )
                hard_row.addWidget(hard_title)
                hard_slider = QSlider(Qt.Orientation.Horizontal, panel)
                hard_slider.setRange(0, 100)
                hard_slider.setValue(self._tool_brush_hardness.get(tool_key, 80))
                hard_slider.setMinimumWidth(120)
                hard_slider.setProperty("hardnessTool", tool_key)
                hard_slider.valueChanged.connect(self._tool_menu_hardness_changed)
                hard_row.addWidget(hard_slider, 1)
                hard_label = QLabel(f"{hard_slider.value()}%", panel)
                hard_label.setMinimumWidth(36)
                hard_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
                hard_slider.valueChanged.connect(
                    lambda value, label=hard_label: label.setText(f"{int(value)}%")
                )
                hard_row.addWidget(hard_label)
                root.addLayout(hard_row)
                self._tool_hardness_sliders[tool_key] = hard_slider
                self._tool_hardness_labels[tool_key] = hard_label

            if tool_key in STYLE_AWARE_TOOLS:
                style_row = QHBoxLayout()
                style_row.setSpacing(8)
                style_title = QLabel("Style", panel)
                style_title.setMinimumWidth(44)
                style_title.setToolTip(
                    "Default line/border style for new draws with this tool. "
                    "Edit a selected object's own style from the Style panel instead."
                )
                style_row.addWidget(style_title)
                style_combo = QComboBox(panel)
                style_combo.addItem("Solid", STROKE_STYLE_SOLID)
                style_combo.addItem("Dash", STROKE_STYLE_DASH)
                style_combo.addItem("Dot", STROKE_STYLE_DOT)
                style_combo.addItem("Dash dot", STROKE_STYLE_DASH_DOT)
                current_style = self._tool_stroke_styles.get(tool_key, STROKE_STYLE_SOLID)
                style_index = style_combo.findData(current_style)
                if style_index >= 0:
                    style_combo.setCurrentIndex(style_index)
                style_combo.setProperty("styleTool", tool_key)
                style_combo.setMinimumWidth(120)
                style_combo.currentIndexChanged.connect(self._tool_menu_style_changed)
                style_row.addWidget(style_combo, 1)
                root.addLayout(style_row)
                self._tool_style_combos[tool_key] = style_combo

            if tool_key == Tool.RECT:
                radius_row = QHBoxLayout()
                radius_row.setSpacing(8)
                radius_title = QLabel("Radius", panel)
                radius_title.setMinimumWidth(44)
                radius_title.setToolTip(
                    "Default corner radius for new rectangles (0 = sharp corners). "
                    "Edit a selected rectangle's own radius from the Style panel instead."
                )
                radius_row.addWidget(radius_title)
                radius_spin = QDoubleSpinBox(panel)
                radius_spin.setDecimals(1)
                radius_spin.setSingleStep(1.0)
                radius_spin.setRange(0.0, 200.0)
                radius_spin.setValue(float(self._rect_corner_radius))
                radius_spin.setMinimumWidth(120)
                radius_spin.setProperty("radiusTool", tool_key)
                radius_spin.valueChanged.connect(self._tool_menu_radius_changed)
                radius_row.addWidget(radius_spin, 1)
                root.addLayout(radius_row)
                self._tool_radius_spins[tool_key] = radius_spin

            panel_action.setDefaultWidget(panel)
            menu.addAction(panel_action)
            menu.aboutToShow.connect(
                lambda _checked=False, key=tool_key: self._prepare_stroke_tool_menu(key)
            )
            button.setMenu(menu)
            self._configure_menu_tool_button(button)

    def _tool_menu_width_changed(self, value: int) -> None:
        """
        Applies a width change from a tool popup slider.

        Args:
            value: New width.

        Returns:
            None
        """

        sender = self.sender()
        tool = ""
        if isinstance(sender, QSlider):
            tool = str(sender.property("widthTool") or "")
        self._apply_tool_stroke_width(
            value,
            tool=tool or None,
            persist=True,
        )

    def _tool_menu_hardness_changed(self, value: int) -> None:
        """
        Applies a hardness change from a Brush/Eraser popup slider.

        Args:
            value: New hardness percentage.

        Returns:
            None
        """

        sender = self.sender()
        tool = ""
        if isinstance(sender, QSlider):
            tool = str(sender.property("hardnessTool") or "")
        self._apply_tool_brush_hardness(
            value,
            tool=tool or None,
            persist=True,
        )

    def _tool_menu_style_changed(self, _index: int) -> None:
        """
        Applies a stroke-style change from a shape-tool popup combo.

        Args:
            _index: Selected combo index.

        Returns:
            None
        """

        sender = self.sender()
        tool = ""
        style = ""
        if isinstance(sender, QComboBox):
            tool = str(sender.property("styleTool") or "")
            data = sender.currentData()
            if isinstance(data, str):
                style = data
        if not style:
            return
        self._apply_tool_stroke_style(
            style,
            tool=tool or None,
            persist=True,
        )

    def _tool_menu_radius_changed(self, value: float) -> None:
        """
        Updates the Rectangle tool's default corner radius for new draws.

        Edit a selected rectangle's own radius from the Style panel instead.

        Args:
            value: New corner radius in pixels.

        Returns:
            None
        """

        sender = self.sender()
        tool = ""
        if isinstance(sender, QDoubleSpinBox):
            tool = str(sender.property("radiusTool") or "")
        if tool and tool != Tool.RECT:
            return
        resolved = max(0.0, float(value))
        self._rect_corner_radius = resolved
        self.canvas.set_rect_corner_radius(
            resolved,
            apply_to_selection=False,
            emit_history=False,
        )

    def _prepare_stroke_tool_menu(self, tool_key: str) -> None:
        """
        Refreshes one stroke-tool popup to its tool defaults.

        Shape/line tool popups always show the tool default now; a selected
        object's own thickness/style/radius is edited from the Style panel.

        Args:
            tool_key: Tool identifier for the opening menu.

        Returns:
            None
        """

        self._restore_stroke_tool_menu_widgets(tool_key=tool_key)

    def _prepare_text_tool_menu(self) -> None:
        """
        Refreshes the Text tool popup from selection or text defaults.

        Returns:
            None
        """

        payload = self._primary_selection_payload()
        if payload is not None and str(payload.get("type") or "") == "text":
            self._sync_text_tool_menu_widgets(payload)
            return
        self._restore_text_tool_menu_widgets()

    def _primary_selection_payload(self) -> dict[str, Any] | None:
        """
        Returns the primary selected annotation payload, if any.

        Returns:
            dict[str, Any] | None: Selection details or None.
        """

        selected = self.canvas._selected_annotation_items()  # pylint: disable=protected-access
        if not selected:
            return None
        return self.canvas._build_selection_payload(selected[0])  # pylint: disable=protected-access

    def _set_width_slider_value(self, tool_key: str, width: int) -> None:
        """
        Updates one tool Width slider without emitting change handlers.

        Args:
            tool_key: Tool identifier.
            width: Width to display.

        Returns:
            None
        """

        slider = self._tool_width_sliders.get(tool_key)
        if tool_key == Tool.TEXT:
            slider = getattr(self, "text_width_menu_slider", None)
        if slider is None:
            return
        minimum = 1 if tool_key in BRUSH_WIDTH_TOOLS else 0
        resolved = normalize_stroke_width(width, minimum=minimum)
        if slider.value() == resolved:
            return
        slider.blockSignals(True)
        slider.setValue(resolved)
        slider.blockSignals(False)
        label = self._tool_width_labels.get(tool_key)
        if tool_key == Tool.TEXT:
            label = getattr(self, "text_width_menu_label", None)
        if label is not None:
            label.setText(str(resolved))

    def _set_style_combo_value(self, tool_key: str, stroke_style: str) -> None:
        """
        Updates one tool Style combo without emitting change handlers.

        Args:
            tool_key: Tool identifier.
            stroke_style: Named stroke style.

        Returns:
            None
        """

        combo = self._tool_style_combos.get(tool_key)
        if combo is None:
            return
        resolved = normalize_named_stroke_style(stroke_style)
        index = combo.findData(resolved)
        if index < 0 or combo.currentIndex() == index:
            return
        combo.blockSignals(True)
        combo.setCurrentIndex(index)
        combo.blockSignals(False)

    def _set_hardness_slider_value(self, tool_key: str, hardness: int) -> None:
        """
        Updates one Hard slider without emitting change handlers.

        Args:
            tool_key: Tool identifier.
            hardness: Hardness percentage.

        Returns:
            None
        """

        slider = self._tool_hardness_sliders.get(tool_key)
        if slider is None:
            return
        resolved = normalize_brush_hardness(hardness)
        if slider.value() == resolved:
            return
        slider.blockSignals(True)
        slider.setValue(resolved)
        slider.blockSignals(False)
        label = self._tool_hardness_labels.get(tool_key)
        if label is not None:
            label.setText(f"{resolved}%")

    def _sync_style_shape_controls(self, payload: dict[str, Any]) -> None:
        """
        Shows one selected object's thickness/style/radius in the Style panel.

        Args:
            payload: Selection payload.

        Returns:
            None
        """

        selection_type = str(payload.get("type") or "").strip().lower()

        stroke_width = payload.get("stroke_width")
        if isinstance(stroke_width, (int, float)) and selection_type in _SHAPE_THICKNESS_SELECTION_TYPES:
            resolved = normalize_stroke_width(int(round(float(stroke_width))), minimum=0)
            self.style_thickness_slider.blockSignals(True)
            self.style_thickness_slider.setValue(resolved)
            self.style_thickness_slider.blockSignals(False)
            self.style_thickness_label.setText(str(resolved))

        stroke_style = payload.get("stroke_style")
        if isinstance(stroke_style, str) and selection_type in _SHAPE_STYLE_SELECTION_TYPES:
            index = self.style_stroke_style_combo.findData(normalize_named_stroke_style(stroke_style))
            if index >= 0:
                self.style_stroke_style_combo.blockSignals(True)
                self.style_stroke_style_combo.setCurrentIndex(index)
                self.style_stroke_style_combo.blockSignals(False)

        corner_radius = payload.get("corner_radius")
        if isinstance(corner_radius, (int, float)) and selection_type in _SHAPE_RADIUS_SELECTION_TYPES:
            self.style_radius_slider.blockSignals(True)
            self.style_radius_slider.setValue(clamp_corner_radius_degrees(corner_radius))
            self.style_radius_slider.blockSignals(False)
            self.style_radius_label.setText(f"{self.style_radius_slider.value()}°")

        smoothing = payload.get("smoothing")
        if isinstance(smoothing, (int, float)) and selection_type == "freehand":
            percent = int(round(clamp_smoothing(float(smoothing)) * 100))
            self.style_smoothing_slider.blockSignals(True)
            self.style_smoothing_slider.setValue(percent)
            self.style_smoothing_slider.blockSignals(False)
            self.style_smoothing_label.setText(str(percent))

        halo = payload.get("halo")
        if isinstance(halo, bool) and hasattr(self, "style_halo_check"):
            self.style_halo_check.blockSignals(True)
            self.style_halo_check.setChecked(halo)
            self.style_halo_check.blockSignals(False)

    def _restore_style_shape_controls(self) -> None:
        """
        Resets the Style panel's thickness/style/radius controls to neutral
        placeholder values while they are hidden (no single-object selection).

        Returns:
            None
        """

        if not hasattr(self, "style_thickness_slider"):
            return
        self.style_thickness_slider.blockSignals(True)
        self.style_thickness_slider.setValue(0)
        self.style_thickness_slider.blockSignals(False)
        self.style_thickness_label.setText("0")
        self.style_stroke_style_combo.blockSignals(True)
        self.style_stroke_style_combo.setCurrentIndex(0)
        self.style_stroke_style_combo.blockSignals(False)
        self.style_radius_slider.blockSignals(True)
        self.style_radius_slider.setValue(0)
        self.style_radius_slider.blockSignals(False)
        self.style_radius_label.setText("0°")
        if hasattr(self, "style_smoothing_slider"):
            self.style_smoothing_slider.blockSignals(True)
            self.style_smoothing_slider.setValue(0)
            self.style_smoothing_slider.blockSignals(False)
            self.style_smoothing_label.setText("0")
        if hasattr(self, "style_halo_check"):
            # Not a neutral placeholder like the others: with nothing selected
            # this checkbox states what the next annotation will look like.
            self.style_halo_check.blockSignals(True)
            self.style_halo_check.setChecked(self.canvas.annotation_halo())
            self.style_halo_check.blockSignals(False)

    def _style_thickness_changed(self, value: int) -> None:
        """
        Applies a thickness change from the Style panel to the current selection.

        Args:
            value: New stroke thickness in pixels.

        Returns:
            None
        """

        resolved = normalize_stroke_width(value, minimum=0)
        self.style_thickness_label.setText(str(resolved))
        self.canvas.set_style(
            stroke_width=float(resolved),
            emit_history=False,
            apply_to_selection=True,
            update_active_style=False,
        )
        self._set_next_history_label("Change border thickness")
        self._push_history_state()

    def _style_stroke_style_changed(self, _index: int) -> None:
        """
        Applies a stroke-style change from the Style panel to the current selection.

        Returns:
            None
        """

        resolved = normalize_named_stroke_style(
            str(self.style_stroke_style_combo.currentData() or STROKE_STYLE_SOLID)
        )
        self.canvas.set_style(
            stroke_style=resolved,
            emit_history=False,
            apply_to_selection=True,
            update_active_style=False,
        )
        self._set_next_history_label("Change line style")
        self._push_history_state()

    def _style_smoothing_preview(self, value: int) -> None:
        """
        Shows the smoothing result live while the slider is being dragged.

        No history entry here on purpose: unlike the thickness slider, this one
        is meant to be swept back and forth to find the right amount, and one
        undo step per slider pixel would bury the rest of the history.

        Args:
            value: Slider position from 0 to 100.

        Returns:
            None
        """

        self.style_smoothing_label.setText(str(int(value)))
        self.canvas.set_freehand_smoothing(float(value) / 100.0)

    def _style_smoothing_committed(self) -> None:
        """
        Writes one history entry once the slider is released.

        Returns:
            None
        """

        self._set_next_history_label("Change smoothing")
        self._push_history_state()

    def _style_halo_toggled(self, checked: bool) -> None:
        """
        Applies a contrast-halo change to the selection and to new draws.

        Unlike the radius, this also moves the tool default: the checkbox is
        just as often used with nothing selected, to decide how the next
        annotation should look.

        Args:
            checked: True when the halo should be drawn.

        Returns:
            None
        """

        self.canvas.set_annotation_halo(
            bool(checked),
            apply_to_selection=True,
            update_default=True,
        )
        self._set_next_history_label("Change annotation halo")
        self._push_history_state()

    def _style_corner_radius_changed(self, value: int) -> None:
        """
        Applies a corner-radius change from the Edit panel to the selected rectangle.

        Args:
            value: New corner radius in degrees (0-90).

        Returns:
            None
        """

        self.style_radius_label.setText(f"{int(value)}°")
        self.canvas.set_rect_corner_radius(
            float(clamp_corner_radius_degrees(value)),
            apply_to_selection=True,
            update_default=False,
            emit_history=False,
        )
        self._set_next_history_label("Change rectangle radius")
        self._push_history_state()

    def _restore_stroke_tool_menu_widgets(self, *, tool_key: str | None = None) -> None:
        """
        Restores stroke-tool popup widgets to persisted tool defaults.

        Args:
            tool_key: Optional single tool menu to restore; all when omitted.

        Returns:
            None
        """

        targets = (
            [tool_key]
            if tool_key
            else list(
                dict.fromkeys(
                    list(self._tool_width_sliders.keys())
                    + list(self._tool_hardness_sliders.keys())
                    + list(self._tool_style_combos.keys())
                    + list(self._tool_radius_spins.keys())
                )
            )
        )
        for key in targets:
            if key is None:
                continue
            if key in WIDTH_AWARE_TOOLS and key in self._tool_width_sliders:
                self._set_width_slider_value(
                    key,
                    self._tool_stroke_widths.get(key, 6),
                )
            if key in HARDNESS_AWARE_TOOLS:
                self._set_hardness_slider_value(
                    key,
                    self._tool_brush_hardness.get(key, 80),
                )
            if key in STYLE_AWARE_TOOLS:
                self._set_style_combo_value(
                    key,
                    self._tool_stroke_styles.get(key, STROKE_STYLE_SOLID),
                )
            if key == Tool.RECT and key in self._tool_radius_spins:
                self._set_radius_spin_value(key, float(self._rect_corner_radius))

    def _set_radius_spin_value(self, tool_key: str, radius: float) -> None:
        """
        Updates one tool Radius spin without emitting change handlers.

        Args:
            tool_key: Tool identifier.
            radius: Corner radius to display.

        Returns:
            None
        """

        spin = self._tool_radius_spins.get(tool_key)
        if spin is None:
            return
        resolved = max(0.0, float(radius))
        if abs(spin.value() - resolved) < 0.001:
            return
        spin.blockSignals(True)
        spin.setValue(resolved)
        spin.blockSignals(False)

    def _sync_text_tool_menu_widgets(self, payload: dict[str, Any]) -> None:
        """
        Shows selected text properties in the Text tool popup.

        Does not overwrite stored Text-tool defaults used for new annotations.

        Args:
            payload: Text selection payload.

        Returns:
            None
        """

        font_family = payload.get("font_family")
        if isinstance(font_family, str) and font_family.strip():
            self.font_family_combo.blockSignals(True)
            self.font_family_combo.setCurrentText(font_family.strip())
            self.font_family_combo.blockSignals(False)
        font_size = payload.get("font_size")
        if isinstance(font_size, int):
            self._set_font_size_combo_value(font_size)
        for attr, button_name in (
            ("font_bold", "text_bold_button"),
            ("font_italic", "text_italic_button"),
            ("font_underline", "text_underline_button"),
        ):
            value = payload.get(attr)
            button = getattr(self, button_name, None)
            if isinstance(value, bool) and button is not None:
                button.blockSignals(True)
                button.setChecked(value)
                button.blockSignals(False)
        letter_spacing = payload.get("letter_spacing")
        if isinstance(letter_spacing, (int, float)):
            self.text_letter_spacing_spin.blockSignals(True)
            self.text_letter_spacing_spin.setValue(float(letter_spacing))
            self.text_letter_spacing_spin.blockSignals(False)
        line_spacing_factor = payload.get("line_spacing_factor")
        if isinstance(line_spacing_factor, (int, float)):
            self.text_line_spacing_spin.blockSignals(True)
            self.text_line_spacing_spin.setValue(float(line_spacing_factor))
            self.text_line_spacing_spin.blockSignals(False)
        box_padding = payload.get("box_padding")
        if isinstance(box_padding, (int, float)):
            self.text_padding_spin.blockSignals(True)
            self.text_padding_spin.setValue(float(box_padding))
            self.text_padding_spin.blockSignals(False)
        corner_radius = payload.get("corner_radius")
        if isinstance(corner_radius, (int, float)):
            self.text_radius_spin.blockSignals(True)
            self.text_radius_spin.setValue(float(corner_radius))
            self.text_radius_spin.blockSignals(False)
        text_style = str(payload.get("text_style") or TEXT_STYLE_PLAIN)
        style_index = self.text_style_combo.findData(text_style)
        if style_index >= 0:
            self.text_style_combo.blockSignals(True)
            self.text_style_combo.setCurrentIndex(style_index)
            self.text_style_combo.blockSignals(False)
        supports_container = text_style in {TEXT_STYLE_BOX, TEXT_STYLE_BUBBLE}
        self.text_letter_spacing_spin.setEnabled(True)
        self.text_line_spacing_spin.setEnabled(supports_container)
        self.text_padding_spin.setEnabled(supports_container)
        self.text_radius_spin.setEnabled(supports_container)
        stroke_width = payload.get("stroke_width")
        if isinstance(stroke_width, (int, float)):
            self._set_width_slider_value(Tool.TEXT, int(round(float(stroke_width))))

    def _restore_text_tool_menu_widgets(self) -> None:
        """
        Restores Text tool popup widgets to defaults for new text annotations.

        Returns:
            None
        """

        style = self.canvas._style  # pylint: disable=protected-access
        family = style.font_family.strip() if style.font_family else ""
        if family:
            self.font_family_combo.blockSignals(True)
            self.font_family_combo.setCurrentText(family)
            self.font_family_combo.blockSignals(False)
        self._set_font_size_combo_value(int(style.font_size))
        self.text_bold_button.blockSignals(True)
        self.text_bold_button.setChecked(self._text_bold_enabled)
        self.text_bold_button.blockSignals(False)
        self.text_italic_button.blockSignals(True)
        self.text_italic_button.setChecked(self._text_italic_enabled)
        self.text_italic_button.blockSignals(False)
        self.text_underline_button.blockSignals(True)
        self.text_underline_button.setChecked(self._text_underline_enabled)
        self.text_underline_button.blockSignals(False)
        self.text_letter_spacing_spin.blockSignals(True)
        self.text_letter_spacing_spin.setValue(float(self._text_letter_spacing))
        self.text_letter_spacing_spin.blockSignals(False)
        self.text_line_spacing_spin.blockSignals(True)
        self.text_line_spacing_spin.setValue(float(self._text_line_spacing))
        self.text_line_spacing_spin.blockSignals(False)
        self.text_padding_spin.blockSignals(True)
        self.text_padding_spin.setValue(float(self._text_box_padding))
        self.text_padding_spin.blockSignals(False)
        self.text_radius_spin.blockSignals(True)
        self.text_radius_spin.setValue(float(self._text_corner_radius))
        self.text_radius_spin.blockSignals(False)
        style_index = self.text_style_combo.findData(style.text_style)
        if style_index >= 0:
            self.text_style_combo.blockSignals(True)
            self.text_style_combo.setCurrentIndex(style_index)
            self.text_style_combo.blockSignals(False)
        supports_container = style.text_style in {TEXT_STYLE_BOX, TEXT_STYLE_BUBBLE}
        self.text_letter_spacing_spin.setEnabled(True)
        self.text_line_spacing_spin.setEnabled(supports_container)
        self.text_padding_spin.setEnabled(supports_container)
        self.text_radius_spin.setEnabled(supports_container)
        self._set_width_slider_value(
            Tool.TEXT,
            self._tool_stroke_widths.get(Tool.TEXT, 2),
        )

    def _apply_text_menu_style(self, history_label: str, **style_kwargs: Any) -> None:
        """
        Applies Text-menu properties to selection or Text-tool defaults.

        Args:
            history_label: History entry label.
            **style_kwargs: Style fields forwarded to ``canvas.set_style``.

        Returns:
            None
        """

        if self.canvas.has_text_selection():
            self.canvas.set_style(
                **style_kwargs,
                emit_history=False,
                apply_to_selection=True,
                update_active_style=False,
            )
            self._set_next_history_label(history_label)
            self._push_history_state()
            return
        self.canvas.set_style(
            **style_kwargs,
            emit_history=False,
            apply_to_selection=False,
            update_active_style=True,
        )

    def _setup_text_tool_option_menu(self) -> None:
        """
        Attaches typography and text-container options to the Text tool popup.

        Returns:
            None
        """

        button = self._tool_buttons.get(Tool.TEXT)
        if button is None:
            return

        menu = QMenu(self)
        panel_action = QWidgetAction(menu)
        panel = QWidget(menu)
        root = QVBoxLayout(panel)
        root.setContentsMargins(10, 8, 10, 8)
        root.setSpacing(6)

        def add_row(label_text: str, widget: QWidget) -> None:
            """Appends one labeled form row to the panel."""
            row = QHBoxLayout()
            row.setSpacing(8)
            label = QLabel(label_text, panel)
            label.setMinimumWidth(52)
            row.addWidget(label)
            row.addWidget(widget, 1)
            root.addLayout(row)

        self.font_family_combo = QComboBox(panel)
        self.font_family_combo.addItems(sorted(QFontDatabase.families()))
        self.font_family_combo.currentTextChanged.connect(self._font_family_changed)
        self.font_family_combo.setMinimumWidth(180)
        add_row("Font", self.font_family_combo)

        self.font_size_combo = QComboBox(panel)
        self.font_size_combo.addItems(
            [
                "8",
                "9",
                "10",
                "11",
                "12",
                "14",
                "16",
                "18",
                "20",
                "24",
                "28",
                "32",
                "40",
                "48",
                "56",
                "64",
                "72",
                "96",
                "120",
            ]
        )
        self.font_size_combo.setCurrentText("16")
        self.font_size_combo.currentTextChanged.connect(self._font_size_changed)
        self.font_size_combo.setMinimumWidth(72)
        add_row("Size", self.font_size_combo)

        self.text_style_combo = QComboBox(panel)
        self.text_style_combo.addItem("Plain", TEXT_STYLE_PLAIN)
        self.text_style_combo.addItem("Box", TEXT_STYLE_BOX)
        self.text_style_combo.addItem("Bubble", TEXT_STYLE_BUBBLE)
        self.text_style_combo.currentIndexChanged.connect(self._text_style_changed)
        add_row("Style", self.text_style_combo)

        style_row = QHBoxLayout()
        style_row.setSpacing(6)
        style_row.addWidget(QLabel("Format", panel))
        self.text_bold_button = QToolButton(panel)
        self.text_bold_button.setText("B")
        self.text_bold_button.setCheckable(True)
        self.text_bold_button.clicked.connect(self._text_bold_toggled)
        self._configure_compact_icon_button(self.text_bold_button)
        style_row.addWidget(self.text_bold_button)
        self.text_italic_button = QToolButton(panel)
        self.text_italic_button.setText("I")
        self.text_italic_button.setCheckable(True)
        self.text_italic_button.clicked.connect(self._text_italic_toggled)
        self._configure_compact_icon_button(self.text_italic_button)
        style_row.addWidget(self.text_italic_button)
        self.text_underline_button = QToolButton(panel)
        self.text_underline_button.setText("U")
        self.text_underline_button.setCheckable(True)
        self.text_underline_button.clicked.connect(self._text_underline_toggled)
        self._configure_compact_icon_button(self.text_underline_button)
        style_row.addWidget(self.text_underline_button)
        style_row.addStretch(1)
        root.addLayout(style_row)

        self.text_letter_spacing_spin = QDoubleSpinBox(panel)
        self.text_letter_spacing_spin.setDecimals(1)
        self.text_letter_spacing_spin.setSingleStep(0.2)
        self.text_letter_spacing_spin.setRange(-4.0, 20.0)
        self.text_letter_spacing_spin.setValue(self._text_letter_spacing)
        self.text_letter_spacing_spin.valueChanged.connect(self._text_letter_spacing_changed)
        self.text_letter_spacing_spin.setEnabled(False)
        add_row("Letter", self.text_letter_spacing_spin)

        self.text_line_spacing_spin = QDoubleSpinBox(panel)
        self.text_line_spacing_spin.setDecimals(2)
        self.text_line_spacing_spin.setSingleStep(0.05)
        self.text_line_spacing_spin.setRange(0.7, 3.0)
        self.text_line_spacing_spin.setValue(self._text_line_spacing)
        self.text_line_spacing_spin.valueChanged.connect(self._text_line_spacing_changed)
        self.text_line_spacing_spin.setEnabled(False)
        add_row("Line", self.text_line_spacing_spin)

        self.text_padding_spin = QDoubleSpinBox(panel)
        self.text_padding_spin.setDecimals(1)
        self.text_padding_spin.setSingleStep(1.0)
        self.text_padding_spin.setRange(0.0, 80.0)
        self.text_padding_spin.setValue(self._text_box_padding)
        self.text_padding_spin.valueChanged.connect(self._text_padding_changed)
        self.text_padding_spin.setEnabled(False)
        add_row("Pad", self.text_padding_spin)

        self.text_radius_spin = QDoubleSpinBox(panel)
        self.text_radius_spin.setDecimals(1)
        self.text_radius_spin.setSingleStep(1.0)
        self.text_radius_spin.setRange(0.0, 80.0)
        self.text_radius_spin.setValue(self._text_corner_radius)
        self.text_radius_spin.valueChanged.connect(self._text_radius_changed)
        self.text_radius_spin.setEnabled(False)
        add_row("Radius", self.text_radius_spin)

        width_row = QHBoxLayout()
        width_row.setSpacing(8)
        width_title = QLabel("Thickness", panel)
        width_title.setMinimumWidth(52)
        width_title.setToolTip(
            "Border thickness for boxed/bubble text (0 = no border). "
            "Selected text keeps its own thickness unless Thickness is changed while selected."
        )
        width_row.addWidget(width_title)
        self.text_width_menu_slider = QSlider(Qt.Orientation.Horizontal, panel)
        self.text_width_menu_slider.setRange(0, 64)
        self.text_width_menu_slider.setValue(self._tool_stroke_widths.get(Tool.TEXT, 6))
        self.text_width_menu_slider.setMinimumWidth(120)
        self.text_width_menu_slider.setProperty("widthTool", Tool.TEXT)
        self.text_width_menu_slider.valueChanged.connect(self._tool_menu_width_changed)
        width_row.addWidget(self.text_width_menu_slider, 1)
        self.text_width_menu_label = QLabel(
            str(self.text_width_menu_slider.value()),
            panel,
        )
        self.text_width_menu_label.setMinimumWidth(28)
        self.text_width_menu_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.text_width_menu_slider.valueChanged.connect(
            lambda value: self.text_width_menu_label.setText(str(int(value)))
        )
        width_row.addWidget(self.text_width_menu_label)
        root.addLayout(width_row)

        panel_action.setDefaultWidget(panel)
        menu.addAction(panel_action)
        menu.aboutToShow.connect(self._prepare_text_tool_menu)
        button.setMenu(menu)
        self._configure_menu_tool_button(button)

    def _setup_blur_tool_option_menu(self) -> None:
        """
        Attaches a Blur toolbar popup with the pixel-block size slider.

        Returns:
            None
        """

        blur_menu = QMenu(self)
        blur_action = QWidgetAction(blur_menu)
        row = QWidget(blur_menu)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(10, 8, 10, 8)
        row_layout.setSpacing(8)
        title = QLabel("Pixel block", row)
        title.setToolTip(
            "Blur pixel block size for redaction (larger = stronger pixelation)."
        )
        row_layout.addWidget(title)
        self.blur_block_menu_slider = QSlider(Qt.Orientation.Horizontal, row)
        self.blur_block_menu_slider.setRange(4, 64)
        self.blur_block_menu_slider.setValue(self.canvas.blur_block_size())
        self.blur_block_menu_slider.setMinimumWidth(120)
        self.blur_block_menu_slider.setToolTip(
            "Blur pixel block size for redaction (larger = stronger pixelation)."
        )
        self.blur_block_menu_slider.valueChanged.connect(self._blur_block_size_changed)
        row_layout.addWidget(self.blur_block_menu_slider, 1)
        self.blur_block_menu_label = QLabel(str(self.canvas.blur_block_size()), row)
        self.blur_block_menu_label.setMinimumWidth(24)
        self.blur_block_menu_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row_layout.addWidget(self.blur_block_menu_label)
        blur_action.setDefaultWidget(row)
        blur_menu.addAction(blur_action)

        blur_button = self._tool_buttons[Tool.BLUR]
        blur_button.setMenu(blur_menu)
        self._configure_menu_tool_button(blur_button)

    def _setup_crop_tool_option_menu(self) -> None:
        """
        Attaches the crop ratio presets to the Crop tool button.

        A fixed ratio is the common case when a crop has to match a target --
        a thumbnail, a slide, a print size -- and holding a modifier through the
        whole drag is both awkward and easy to lose halfway.

        Returns:
            None
        """

        crop_menu = QMenu(self)
        self._crop_ratio_group = QActionGroup(self)
        self._crop_ratio_group.setExclusive(True)

        for label, ratio in CROP_RATIO_PRESETS:
            action = QAction(label, crop_menu)
            action.setCheckable(True)
            action.setChecked(ratio is None)
            action.setData(ratio)
            action.setToolTip(
                "Let the frame take any shape."
                if ratio is None
                else f"Hold the frame at {label}."
            )
            action.triggered.connect(
                lambda _checked=False, value=ratio: self._crop_ratio_chosen(value)
            )
            self._crop_ratio_group.addAction(action)
            crop_menu.addAction(action)

        crop_button = self._tool_buttons.get(Tool.CROP)
        if crop_button is None:
            return
        crop_button.setMenu(crop_menu)
        self._configure_menu_tool_button(crop_button)

    def _crop_ratio_chosen(self, ratio: float | None) -> None:
        """
        Applies one ratio preset to the crop frame.

        Args:
            ratio: Width divided by height, or None for a free frame.

        Returns:
            None
        """

        if ratio is None:
            self.canvas.set_crop_aspect_ratio(None)
            self.statusBar().showMessage("Crop ratio: free", 3000)
            return

        resolved = ratio
        if ratio == CROP_RATIO_ORIGINAL:
            document = self.canvas.document_rect()
            if document.height() <= 0:
                return
            resolved = document.width() / document.height()
        self.canvas.set_crop_aspect_ratio(resolved)
        self.statusBar().showMessage(f"Crop ratio: {resolved:.3f}", 3000)

    def _popup_pixel_tool_options(self, tool: str) -> None:
        """
        Opens the option menu for one pixel-selection toolbar tool.

        Args:
            tool: Tool identifier.

        Returns:
            None
        """

        button = self._tool_buttons.get(tool)
        if button is None:
            return
        menu = button.menu()
        if menu is None:
            return
        menu.exec(button.mapToGlobal(button.rect().bottomLeft()))

    def _set_tool(self, tool: str) -> None:
        """
        Sets active tool and updates button selection state.

        Tool default widths are restored into the active draw style used for
        newly drawn items. Selected annotation widths stay unchanged.

        Args:
            tool: Tool identifier.

        Returns:
            None
        """

        from src.draw_style_defaults import apply_tool_default_colors

        self._active_tool = tool
        for key, button in self._tool_buttons.items():
            button.setChecked(key == tool)
        self.canvas.set_tool(tool)
        style = self.canvas.style_state()
        if apply_tool_default_colors(tool, style):
            self._current_stroke_color = QColor(style.stroke_color)
            self._current_fill_color = QColor(style.fill_color)
            self._update_color_button_preview(self.stroke_button, style.stroke_color)
            self._update_color_button_preview(self.fill_button, style.fill_color)
            self._set_alpha_slider_value(
                self.stroke_alpha_slider,
                self.stroke_alpha_label,
                style.stroke_color,
            )
            self._set_alpha_slider_value(
                self.fill_alpha_slider,
                self.fill_alpha_label,
                style.fill_color,
            )
        if tool in WIDTH_AWARE_TOOLS:
            minimum = 1 if tool in BRUSH_WIDTH_TOOLS else 0
            resolved = normalize_stroke_width(
                self._tool_stroke_widths.get(tool, 6),
                minimum=minimum,
            )
            self.canvas.set_style(
                stroke_width=float(resolved),
                emit_history=False,
                apply_to_selection=False,
                update_active_style=True,
            )
        if tool in HARDNESS_AWARE_TOOLS:
            self.canvas.set_brush_hardness(
                float(self._tool_brush_hardness.get(tool, 80))
            )
        if tool in STYLE_AWARE_TOOLS:
            self.canvas.set_style(
                stroke_style=self._tool_stroke_styles.get(tool, STROKE_STYLE_SOLID),
                emit_history=False,
                apply_to_selection=False,
                update_active_style=True,
            )
        self._focus_property_tab_for_context(tool=tool)
        self.statusBar().showMessage(f"Tool: {tool}")

    def apply_tool_stroke_widths(
        self,
        widths: dict[str, int] | None,
        *,
        emit_signal: bool = False,
    ) -> None:
        """
        Restores persisted per-tool stroke widths.

        Args:
            widths: Tool id → width mapping.
            emit_signal: When True, notifies the host to persist again.

        Returns:
            None
        """

        self._tool_stroke_widths = normalize_tool_stroke_widths(widths)
        for tool_key, slider in self._tool_width_sliders.items():
            resolved = self._tool_stroke_widths.get(tool_key, 6)
            if slider.value() != resolved:
                slider.blockSignals(True)
                slider.setValue(resolved)
                slider.blockSignals(False)
        if hasattr(self, "text_width_menu_slider"):
            text_width = self._tool_stroke_widths.get(Tool.TEXT, 2)
            if self.text_width_menu_slider.value() != text_width:
                self.text_width_menu_slider.blockSignals(True)
                self.text_width_menu_slider.setValue(text_width)
                self.text_width_menu_slider.blockSignals(False)
        if self._active_tool in WIDTH_AWARE_TOOLS:
            self._apply_tool_stroke_width(
                self._tool_stroke_widths[self._active_tool],
                tool=self._active_tool,
                persist=False,
            )
        if emit_signal:
            self.tool_stroke_widths_changed.emit(dict(self._tool_stroke_widths))

    def apply_tool_brush_hardness(
        self,
        hardness: dict[str, int] | None,
        *,
        emit_signal: bool = False,
    ) -> None:
        """
        Restores persisted per-tool brush/eraser hardness.

        Args:
            hardness: Tool id → hardness mapping.
            emit_signal: When True, notifies the host to persist again.

        Returns:
            None
        """

        self._tool_brush_hardness = normalize_tool_brush_hardness(hardness)
        for tool_key, slider in self._tool_hardness_sliders.items():
            resolved = self._tool_brush_hardness.get(tool_key, 80)
            if slider.value() != resolved:
                slider.blockSignals(True)
                slider.setValue(resolved)
                slider.blockSignals(False)
        if self._active_tool in HARDNESS_AWARE_TOOLS:
            self._apply_tool_brush_hardness(
                self._tool_brush_hardness[self._active_tool],
                tool=self._active_tool,
                persist=False,
            )
        if emit_signal:
            self.tool_brush_hardness_changed.emit(dict(self._tool_brush_hardness))

    def apply_tool_stroke_styles(
        self,
        styles: dict[str, str] | None,
        *,
        emit_signal: bool = False,
    ) -> None:
        """
        Restores persisted per-tool stroke styles.

        Args:
            styles: Tool id → stroke style mapping.
            emit_signal: When True, notifies the host to persist again.

        Returns:
            None
        """

        self._tool_stroke_styles = normalize_tool_stroke_styles(styles)
        for tool_key, combo in self._tool_style_combos.items():
            resolved = self._tool_stroke_styles.get(tool_key, STROKE_STYLE_SOLID)
            index = combo.findData(resolved)
            if index >= 0 and combo.currentIndex() != index:
                combo.blockSignals(True)
                combo.setCurrentIndex(index)
                combo.blockSignals(False)
        if self._active_tool in STYLE_AWARE_TOOLS:
            self._apply_tool_stroke_style(
                self._tool_stroke_styles[self._active_tool],
                tool=self._active_tool,
                persist=False,
            )
        if emit_signal:
            self.tool_stroke_styles_changed.emit(dict(self._tool_stroke_styles))

    def _apply_tool_stroke_width(
        self,
        width: int,
        *,
        tool: str | None = None,
        persist: bool = True,
    ) -> None:
        """
        Updates stroke width for a tool default, or a selected text object.

        Shape/line tool menus always edit the tool default now (edit a
        selected shape's own thickness from the Style panel instead); the
        Text tool menu still edits a selected text object directly, since its
        border-thickness control has not moved to the Style panel.

        Args:
            width: Stroke width in pixels.
            tool: Tool to store the width for; defaults to the active tool.
            persist: Whether to emit the persistence signal.

        Returns:
            None
        """

        target_tool = tool if tool in WIDTH_AWARE_TOOLS else self._active_tool
        minimum = 1 if target_tool in BRUSH_WIDTH_TOOLS else 0
        resolved = normalize_stroke_width(width, minimum=minimum)

        if target_tool == Tool.TEXT and self.canvas.has_stroke_width_selection():
            self.canvas.set_style(
                stroke_width=float(resolved),
                emit_history=False,
                apply_to_selection=True,
                update_active_style=False,
            )
            self._set_next_history_label("Change border thickness")
            self._push_history_state()
            return

        if target_tool in WIDTH_AWARE_TOOLS:
            self._tool_stroke_widths[target_tool] = resolved
            slider = self._tool_width_sliders.get(target_tool)
            if slider is not None and slider.value() != resolved:
                slider.blockSignals(True)
                slider.setValue(resolved)
                slider.blockSignals(False)
        if target_tool == self._active_tool or tool is None:
            self.canvas.set_style(
                stroke_width=float(resolved),
                emit_history=False,
                apply_to_selection=False,
                update_active_style=True,
            )
        if persist:
            self.tool_stroke_widths_changed.emit(dict(self._tool_stroke_widths))

    def _apply_tool_brush_hardness(
        self,
        hardness: int,
        *,
        tool: str | None = None,
        persist: bool = True,
    ) -> None:
        """
        Updates brush/eraser hardness for one tool default.

        Args:
            hardness: Hardness percentage from 0 to 100.
            tool: Tool to store the hardness for; defaults to the active tool.
            persist: Whether to emit the persistence signal.

        Returns:
            None
        """

        target_tool = tool if tool in HARDNESS_AWARE_TOOLS else self._active_tool
        resolved = normalize_brush_hardness(hardness)
        if target_tool in HARDNESS_AWARE_TOOLS:
            self._tool_brush_hardness[target_tool] = resolved
            slider = self._tool_hardness_sliders.get(target_tool)
            if slider is not None and slider.value() != resolved:
                slider.blockSignals(True)
                slider.setValue(resolved)
                slider.blockSignals(False)
        if target_tool == self._active_tool or tool is None:
            if target_tool in HARDNESS_AWARE_TOOLS:
                self.canvas.set_brush_hardness(float(resolved))
        if persist:
            self.tool_brush_hardness_changed.emit(dict(self._tool_brush_hardness))

    def _apply_tool_stroke_style(
        self,
        stroke_style: str,
        *,
        tool: str | None = None,
        persist: bool = True,
    ) -> None:
        """
        Updates the tool's default stroke style for new draws.

        Edit a selected shape/line's own style from the Style panel instead.

        Args:
            stroke_style: Named stroke style.
            tool: Tool to store the style for; defaults to the active tool.
            persist: Whether to emit the persistence signal.

        Returns:
            None
        """

        target_tool = tool if tool in STYLE_AWARE_TOOLS else self._active_tool
        resolved = normalize_named_stroke_style(stroke_style)

        if target_tool in STYLE_AWARE_TOOLS:
            self._tool_stroke_styles[target_tool] = resolved
            combo = self._tool_style_combos.get(target_tool)
            if combo is not None:
                index = combo.findData(resolved)
                if index >= 0 and combo.currentIndex() != index:
                    combo.blockSignals(True)
                    combo.setCurrentIndex(index)
                    combo.blockSignals(False)
        if target_tool == self._active_tool or tool is None:
            self.canvas.set_style(
                stroke_style=resolved,
                emit_history=False,
                apply_to_selection=False,
                update_active_style=True,
            )
        if persist:
            self.tool_stroke_styles_changed.emit(dict(self._tool_stroke_styles))

    def eventFilter(self, watched, event) -> bool:
        """
        Handles double-click locking for drawing tool buttons and property-tab reflow.

        Args:
            watched: Watched QObject.
            event: Incoming Qt event.

        Returns:
            bool: True when handled.
        """

        if watched is getattr(self, "_property_tabs", None) and event.type() == QEvent.Type.Resize:
            self._fit_property_tabs_height()
        if isinstance(watched, QToolButton):
            tool_key = self._tool_button_to_key.get(watched)
            if tool_key is not None and event.type() == QEvent.Type.MouseButtonDblClick:
                self._toggle_tool_lock(tool_key)
                return True
        return super().eventFilter(watched, event)

    def _is_lockable_tool(self, tool: str) -> bool:
        """
        Indicates whether a tool supports drawing lock mode.

        Args:
            tool: Tool identifier.

        Returns:
            bool: True when tool can be locked.
        """

        return tool in {
            Tool.RECT,
            Tool.ELLIPSE,
            Tool.TRIANGLE,
            Tool.STAR,
            Tool.POLYGON,
            Tool.LINE,
            Tool.FREEHAND,
            Tool.POLYLINE,
            Tool.ARROW,
            Tool.DOUBLE_ARROW,
            Tool.BENT_ARROW,
            Tool.SPOTLIGHT,
            Tool.CROSS,
            Tool.CHECKMARK,
            Tool.TEXT,
            Tool.CALLOUT,
            Tool.FILL_BG,
            Tool.BLUR,
            Tool.STEP,
            Tool.OCR,
            Tool.BRUSH,
            Tool.ERASER,
            Tool.BUCKET,
            Tool.EYEDROPPER,
        }

    def _on_tool_button_clicked(self, tool: str) -> None:
        """
        Handles normal single-click behavior for tool buttons.

        Args:
            tool: Clicked tool identifier.

        Returns:
            None
        """

        if self._locked_tool is not None and tool == self._locked_tool:
            self._clear_tool_lock()
            self._set_tool(Tool.SELECT)
            self._one_shot_tool = None
            return

        if tool == Tool.SELECT:
            self._clear_tool_lock()
            self._one_shot_tool = None
            self._set_tool(Tool.SELECT)
            return

        if self._locked_tool is not None and tool != self._locked_tool:
            self._clear_tool_lock()

        already_active = self._active_tool == tool
        if (
            tool == Tool.CROP
            and already_active
            and self.canvas.has_pending_crop()
        ):
            self.canvas.apply_pending_crop()
            return

        self._set_tool(tool)
        self._one_shot_tool = tool if self._is_lockable_tool(tool) else None
        # Re-clicking an active option tool opens its popup immediately.
        if already_active and tool in {
            Tool.SELECT_RECT,
            Tool.SELECT_ELLIPSE,
            Tool.SELECT_PATH,
            Tool.MAGIC_WAND,
            Tool.BLUR,
            Tool.BRUSH,
            Tool.ERASER,
            Tool.RECT,
            Tool.ELLIPSE,
            Tool.LINE,
            Tool.ARROW,
            Tool.TEXT,
        }:
            self._popup_pixel_tool_options(tool)

    def _toggle_tool_lock(self, tool: str) -> None:
        """
        Enables or disables persistent lock mode for one drawing tool.

        Args:
            tool: Tool identifier.

        Returns:
            None
        """

        if not self._is_lockable_tool(tool):
            self._one_shot_tool = None
            self._set_tool(tool)
            return

        if self._locked_tool == tool:
            self._clear_tool_lock()
            self._set_tool(Tool.SELECT)
            self._one_shot_tool = None
            return

        self._locked_tool = tool
        self._one_shot_tool = None
        self._update_tool_lock_visuals()
        self._set_tool(tool)

    def _clear_tool_lock(self) -> None:
        """
        Disables any active tool lock and updates button visuals.

        Returns:
            None
        """

        self._locked_tool = None
        self._update_tool_lock_visuals()

    def _on_tool_lock_escape_requested(self) -> None:
        """
        Unlocks a locked draw tool and returns to Select when Escape is
        pressed on the canvas with no other cancellable state active.

        Returns:
            None
        """

        if self._locked_tool is None:
            return
        self._clear_tool_lock()
        self._set_tool(Tool.SELECT)

    def _update_tool_lock_visuals(self) -> None:
        """
        Updates tool button icons to show a lock badge when locked.

        Locked tools keep a normal button background (no solid accent fill) so
        the tool glyph stays recognizable; the lock badge is the lock cue.

        Returns:
            None
        """

        for tool_key in self._tool_button_order:
            button = self._tool_buttons[tool_key]
            locked = tool_key == self._locked_tool
            button.setIcon(self._build_tool_icon(tool_key, locked=locked))
            button.setProperty("toolLocked", locked)
            style = button.style()
            if style is not None:
                style.unpolish(button)
                style.polish(button)
            button.update()
            base_tip = self._tool_tooltip_text(tool_key)
            if locked:
                button.setToolTip(f"{base_tip} Currently locked – double-click to unlock.")
            else:
                button.setToolTip(base_tip)

    def _default_history_label(self) -> str:
        """
        Falls back to the canvas's own last-action label when nothing is pending.

        Returns:
            str: Chosen history label.
        """

        return self.canvas.consume_last_action_label()

    def _choose_stroke_color(self) -> None:
        """
        Opens alpha-enabled color picker for stroke color.

        Returns:
            None
        """

        color = QColorDialog.getColor(
            options=QColorDialog.ColorDialogOption.ShowAlphaChannel,
            parent=self,
            title="Select Stroke Color",
        )
        if color.isValid():
            self._set_next_history_label("Change border color")
            self._set_target_color("stroke", color, apply_to_canvas=False)
            self._push_history_state()

    def _choose_fill_color(self) -> None:
        """
        Opens alpha-enabled color picker for fill color.

        Returns:
            None
        """

        color = QColorDialog.getColor(
            options=QColorDialog.ColorDialogOption.ShowAlphaChannel,
            parent=self,
            title="Select Fill Color",
        )
        if color.isValid():
            self._set_next_history_label("Change background color")
            self._set_target_color("fill", color, apply_to_canvas=False)
            self._push_history_state()

    def _choose_text_color(self) -> None:
        """
        Opens alpha-enabled color picker for text color.

        Returns:
            None
        """

        color = QColorDialog.getColor(
            options=QColorDialog.ColorDialogOption.ShowAlphaChannel,
            parent=self,
            title="Select Text Color",
        )
        if color.isValid():
            self._set_next_history_label("Change text color")
            self._set_target_color("text", color, apply_to_canvas=False)
            self._push_history_state()

    def _apply_palette_color(self, target: str, color: QColor) -> None:
        """
        Applies one predefined palette color to a style target.

        Args:
            target: Style target key (stroke, fill, text).
            color: Selected palette color.

        Returns:
            None
        """

        current = self._color_for_target(target)
        updated = QColor(color)
        updated.setAlpha(current.alpha())
        if target == "stroke":
            self._set_next_history_label("Apply border palette color")
        elif target == "fill":
            self._set_next_history_label("Apply background palette color")
        else:
            self._set_next_history_label("Apply text palette color")
        self._set_target_color(target, updated)
        self._push_history_state()

    def _set_target_color(
        self,
        target: str,
        color: QColor,
        apply_to_canvas: bool = True,
        *,
        emit_history: bool = True,
    ) -> None:
        """
        Applies one target color to canvas and toolbar state.

        Args:
            target: Style target key (stroke, fill, text).
            color: New target color.
            apply_to_canvas: True to apply style changes to selected canvas items.
            emit_history: When False, skips canvas history emission for live previews.

        Returns:
            None
        """

        if target == "stroke":
            self._eyedropper_color_target = "stroke"
            self.canvas.set_eyedropper_target("stroke")
            self._current_stroke_color = QColor(color)
            if apply_to_canvas:
                self.canvas.set_style(stroke_color=color, emit_history=emit_history)
            self._update_color_button_preview(self.stroke_button, color)
            self._set_alpha_slider_value(self.stroke_alpha_slider, self.stroke_alpha_label, color)
            return
        if target == "fill":
            self._eyedropper_color_target = "fill"
            self.canvas.set_eyedropper_target("fill")
            self._current_fill_color = QColor(color)
            if apply_to_canvas:
                self.canvas.set_style(fill_color=color, emit_history=emit_history)
            self._update_color_button_preview(self.fill_button, color)
            self._set_alpha_slider_value(self.fill_alpha_slider, self.fill_alpha_label, color)
            return
        self._current_text_color = QColor(color)
        if apply_to_canvas:
            self.canvas.set_style(text_color=color, emit_history=emit_history)
        self._update_color_button_preview(self.text_color_button, color)
        self._set_alpha_slider_value(self.text_alpha_slider, self.text_alpha_label, color)

    def _color_for_target(self, target: str) -> QColor:
        """
        Returns current toolbar color for one style target.

        Args:
            target: Style target key.

        Returns:
            QColor: Current target color.
        """

        if target == "stroke":
            return QColor(self._current_stroke_color)
        if target == "fill":
            return QColor(self._current_fill_color)
        return QColor(self._current_text_color)

    def _update_color_button_preview(self, button: QPushButton, color: QColor) -> None:
        """
        Sets the button background to preview the active color.

        Args:
            button: Button to style.
            color: Displayed color.

        Returns:
            None
        """

        button.setStyleSheet(color_preview_button_stylesheet(color))

    def set_theme_selection(self, theme_name: str) -> None:
        """
        Updates theme menu actions without emitting change signal.

        Args:
            theme_name: Theme identifier to select.

        Returns:
            None
        """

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

    def refresh_theme_styles(self) -> None:
        """
        Refreshes widget styles that depend on the active theme.

        Returns:
            None
        """

        for button in self._palette_buttons:
            color_value = button.property("paletteColor")
            if isinstance(color_value, str) and color_value:
                button.setStyleSheet(palette_button_stylesheet(QColor(color_value)))
        self._update_color_button_preview(self.stroke_button, self._current_stroke_color)
        self._update_color_button_preview(self.fill_button, self._current_fill_color)
        self._update_color_button_preview(self.text_color_button, self._current_text_color)
        self.canvas.refresh_workspace_theme()

    def _blur_block_size_changed(self, value: int) -> None:
        """
        Updates blur block size for the blur tool.

        Args:
            value: Pixel block size.

        Returns:
            None
        """

        resolved = max(4, min(64, int(value)))
        self.canvas.set_blur_block_size(resolved)
        if self.blur_block_menu_slider.value() != resolved:
            self.blur_block_menu_slider.blockSignals(True)
            self.blur_block_menu_slider.setValue(resolved)
            self.blur_block_menu_slider.blockSignals(False)
        self.blur_block_menu_label.setText(str(resolved))

    def _wand_tolerance_changed(self, value: int) -> None:
        """
        Updates magic wand color tolerance.

        Args:
            value: Channel tolerance (0-255).

        Returns:
            None
        """

        resolved = max(0, min(255, int(value)))
        self.canvas.set_wand_tolerance(resolved)
        if self.wand_tolerance_slider.value() != resolved:
            self.wand_tolerance_slider.blockSignals(True)
            self.wand_tolerance_slider.setValue(resolved)
            self.wand_tolerance_slider.blockSignals(False)
        self.wand_tolerance_label.setText(str(resolved))

    def _wand_contiguous_changed(self, checked: bool) -> None:
        """
        Updates magic wand contiguous matching mode.

        Args:
            checked: True for connected pixels only.

        Returns:
            None
        """

        self.canvas.set_wand_contiguous(checked)
        if self.wand_contiguous_action.isChecked() != checked:
            self.wand_contiguous_action.blockSignals(True)
            self.wand_contiguous_action.setChecked(checked)
            self.wand_contiguous_action.blockSignals(False)

    def _erase_mode_action_changed(self) -> None:
        """
        Applies Delete-key erase mode from the toolbar popup actions.

        Returns:
            None
        """

        if self.erase_fill_action.isChecked():
            self.canvas.set_erase_mode(ERASE_MODE_FILL)
        else:
            self.canvas.set_erase_mode(ERASE_MODE_TRANSPARENT)

    def _text_style_changed(self, _index: int) -> None:
        """
        Updates the active text container style.

        Args:
            _index: Selected combo box index.

        Returns:
            None
        """

        text_style = self.text_style_combo.currentData()
        if not isinstance(text_style, str):
            return
        self._apply_text_menu_style("Change text style", text_style=text_style)

    def _duplicate_selection(self) -> None:
        """
        Duplicates the current canvas selection.

        Returns:
            None
        """

        if self.canvas.duplicate_selected_items():
            self._push_history_state()

    def _stroke_alpha_changed(self, value: int) -> None:
        """
        Updates stroke opacity from toolbar slider.

        Args:
            value: Opacity percentage.

        Returns:
            None
        """

        self._apply_target_alpha("stroke", value, emit_history=False)
        if not self.stroke_alpha_slider.isSliderDown():
            self._set_next_history_label("Change border opacity")
            self._push_history_state()

    def _stroke_alpha_committed(self) -> None:
        """
        Records border opacity history after a slider drag completes.

        Returns:
            None
        """

        self._set_next_history_label("Change border opacity")
        self._push_history_state()

    def _fill_alpha_changed(self, value: int) -> None:
        """
        Updates background opacity from toolbar slider.

        Args:
            value: Opacity percentage.

        Returns:
            None
        """

        self._set_next_history_label("Change background opacity")
        self._apply_target_alpha("fill", value)
        self._push_history_state()

    def _text_alpha_changed(self, value: int) -> None:
        """
        Updates text opacity from toolbar slider.

        Args:
            value: Opacity percentage.

        Returns:
            None
        """

        self._set_next_history_label("Change text opacity")
        self._apply_target_alpha("text", value)
        self._push_history_state()

    def _apply_target_alpha(
        self,
        target: str,
        value: int,
        *,
        emit_history: bool = True,
    ) -> None:
        """
        Applies alpha percentage to current target color.

        Args:
            target: Style target key.
            value: Opacity percentage from 0 to 100.
            emit_history: When False, skips canvas history emission.

        Returns:
            None
        """

        alpha_value = max(0, min(255, round((value / 100.0) * 255)))
        color = self._color_for_target(target)
        color.setAlpha(alpha_value)
        self._set_target_color(target, color, emit_history=emit_history)

    def _set_alpha_slider_value(self, slider: QSlider, label: QLabel, color: QColor) -> None:
        """
        Synchronizes one opacity slider and label from color alpha.

        Args:
            slider: Slider control for opacity.
            label: Label showing opacity percent.
            color: Source color with alpha channel.

        Returns:
            None
        """

        percent = max(0, min(100, round((color.alpha() / 255.0) * 100)))
        slider.blockSignals(True)
        slider.setValue(percent)
        slider.blockSignals(False)
        label.setText(f"{percent}%")

    def _set_font_size_combo_value(self, value: int) -> None:
        """
        Synchronizes font-size select box with one numeric value.

        Args:
            value: Font size in points.

        Returns:
            None
        """

        text_value = str(value)
        if self.font_size_combo.findText(text_value) < 0:
            self.font_size_combo.addItem(text_value)
        self.font_size_combo.blockSignals(True)
        self.font_size_combo.setCurrentText(text_value)
        self.font_size_combo.blockSignals(False)

    def _font_size_changed(self, value: str) -> None:
        """
        Updates selected text font size or the Text-tool default.

        Args:
            value: New font size in points as text.

        Returns:
            None
        """

        if not value.isdigit():
            return
        size = int(value)
        if not self.canvas.has_text_selection():
            # Keep combo/default in sync for newly inserted text.
            pass
        self._apply_text_menu_style("Change font size", font_size=size)

    def _font_family_changed(self, value: str) -> None:
        """
        Updates selected text font family or the Text-tool default.

        Args:
            value: New font family name.

        Returns:
            None
        """

        self._apply_text_menu_style("Change font family", font_family=value)

    def _text_bold_toggled(self, checked: bool) -> None:
        """
        Updates selected text bold style or the Text-tool default.

        Args:
            checked: True when bold is enabled.

        Returns:
            None
        """

        if not self.canvas.has_text_selection():
            self._text_bold_enabled = bool(checked)
        self._apply_text_menu_style("Toggle bold text", font_bold=bool(checked))

    def _text_italic_toggled(self, checked: bool) -> None:
        """
        Updates selected text italic style or the Text-tool default.

        Args:
            checked: True when italic is enabled.

        Returns:
            None
        """

        if not self.canvas.has_text_selection():
            self._text_italic_enabled = bool(checked)
        self._apply_text_menu_style("Toggle italic text", font_italic=bool(checked))

    def _text_underline_toggled(self, checked: bool) -> None:
        """
        Updates selected text underline style or the Text-tool default.

        Args:
            checked: True when underline is enabled.

        Returns:
            None
        """

        if not self.canvas.has_text_selection():
            self._text_underline_enabled = bool(checked)
        self._apply_text_menu_style(
            "Toggle underline text",
            font_underline=bool(checked),
        )

    def _text_letter_spacing_changed(self, value: float) -> None:
        """
        Updates selected text letter spacing or the Text-tool default.

        Args:
            value: Letter spacing in pixels.

        Returns:
            None
        """

        if not self.canvas.has_text_selection():
            self._text_letter_spacing = float(value)
        self._apply_text_menu_style(
            "Change letter spacing",
            letter_spacing=float(value),
        )

    def _text_line_spacing_changed(self, value: float) -> None:
        """
        Updates selected text line spacing or the Text-tool default.

        Args:
            value: Line spacing multiplier.

        Returns:
            None
        """

        if not self.canvas.has_text_selection():
            self._text_line_spacing = float(value)
        self._apply_text_menu_style(
            "Change line spacing",
            line_spacing_factor=float(value),
        )

    def _text_padding_changed(self, value: float) -> None:
        """
        Updates selected text box padding or the Text-tool default.

        Args:
            value: Inner box padding in pixels.

        Returns:
            None
        """

        if not self.canvas.has_text_selection():
            self._text_box_padding = float(value)
        self._apply_text_menu_style(
            "Change text box padding",
            box_padding=float(value),
        )

    def _text_radius_changed(self, value: float) -> None:
        """
        Updates selected text box corner radius or the Text-tool default.

        Args:
            value: Corner radius in pixels.

        Returns:
            None
        """

        if not self.canvas.has_text_selection():
            self._text_corner_radius = float(value)
        self._apply_text_menu_style(
            "Change text box radius",
            corner_radius=float(value),
        )

    def _snap_toggled(self, checked: bool) -> None:
        """
        Enables or disables snap-to-grid behavior on the canvas.

        Args:
            checked: True when snapping is enabled.

        Returns:
            None
        """

        self.canvas.set_snap_enabled(bool(checked))
        self.statusBar().showMessage("Snap enabled" if checked else "Snap disabled")

    def _grid_toggled(self, checked: bool) -> None:
        """
        Enables or disables the visible alignment grid overlay.

        Args:
            checked: True to show the grid.

        Returns:
            None
        """

        self.canvas.set_grid_visible(bool(checked))
        self.statusBar().showMessage("Grid visible" if checked else "Grid hidden")

    def _grid_size_changed(self, value: str) -> None:
        """
        Updates the canvas grid spacing.

        Args:
            value: Selected grid size text.

        Returns:
            None
        """

        if not value.isdigit():
            return
        self.canvas.set_grid_size(int(value))

    def _on_zoom_changed(self, zoom_factor: float) -> None:
        """
        Refreshes zoom status text.

        Args:
            zoom_factor: Current zoom factor.

        Returns:
            None
        """

        zoom_percent = int(zoom_factor * 100)
        self.zoom_label.setText(f"{zoom_percent}%")
        self.zoom_slider.blockSignals(True)
        self.zoom_slider.setValue(max(10, min(400, zoom_percent)))
        self.zoom_slider.blockSignals(False)

    def _zoom_slider_changed(self, value: int) -> None:
        """
        Applies absolute zoom from slider percentage value.

        Args:
            value: Slider zoom percentage.

        Returns:
            None
        """

        self.canvas.set_zoom_factor(float(value) / 100.0)

    def _on_canvas_changed(self) -> None:
        """
        Captures history state when canvas content changes.

        Returns:
            None
        """

        action_label = self.canvas.consume_last_action_label()
        self._set_next_history_label(action_label)
        self._push_history_state()
        self._refresh_layer_panel()
        self._apply_one_shot_tool_completion(action_label)
        self._show_canvas_action_notification(action_label)
        self.mark_recovery_dirty()

    def _on_canvas_status_message(self, message: str) -> None:
        """
        Shows a canvas status message in the footer status bar.

        OCR results are also written to the permanent selection-info label so
        the recognized text remains visible after tool switches.

        Args:
            message: Status text from the canvas.

        Returns:
            None
        """

        timeout_ms = 8000 if message.startswith("OCR") else 4500
        self.statusBar().showMessage(message, timeout_ms)
        if message.startswith("OCR"):
            self._selection_info_label.setText(message)

    def _show_canvas_action_notification(self, action_label: str) -> None:
        """
        Shows user-facing notifications for important canvas actions.

        Args:
            action_label: Last canvas action label.

        Returns:
            None
        """

        message_by_action = {
            "Copy OCR text": format_ocr_copied_status(self.canvas.last_ocr_copied_text()),
            "OCR found no text": "OCR completed, but no text was found.",
            "OCR unavailable: install tesseract-ocr": "OCR unavailable. Please install tesseract-ocr.",
        }
        message = message_by_action.get(action_label)
        if message is None:
            return
        self._on_canvas_status_message(message)

    def _apply_one_shot_tool_completion(self, action_label: str) -> None:
        """
        Switches back to select after one-shot drawing completion.

        Args:
            action_label: Last canvas action label.

        Returns:
            None
        """

        if self._one_shot_tool is None:
            return
        if self._locked_tool is not None:
            return
        expected_action_by_tool = {
            Tool.RECT: "Draw rectangle",
            Tool.ELLIPSE: "Draw ellipse",
            Tool.TRIANGLE: "Draw triangle",
            Tool.STAR: "Draw star",
            Tool.POLYGON: "Draw polygon",
            Tool.LINE: "Draw line",
            Tool.POLYLINE: "Draw polyline",
            Tool.ARROW: "Draw arrow",
            Tool.DOUBLE_ARROW: "Draw double arrow",
            Tool.BENT_ARROW: "Draw bent arrow",
            Tool.FREEHAND: "Draw freehand",
            Tool.SPOTLIGHT: "Draw spotlight",
            Tool.CROSS: "Draw cross",
            Tool.CHECKMARK: "Draw checkmark",
            Tool.TEXT: "Insert text",
            Tool.CALLOUT: "Insert callout",
            Tool.FILL_BG: "Fill background",
            Tool.BLUR: "Blur region",
            Tool.STEP: "Insert step",
            Tool.OCR: "Copy OCR text",
            Tool.BRUSH: "Brush stroke",
            Tool.ERASER: "Eraser stroke",
            Tool.BUCKET: "Fill selection",
            Tool.EYEDROPPER: {
                "Change border color",
                "Change fill color",
            },
        }
        expected = expected_action_by_tool.get(self._one_shot_tool)
        if expected is None:
            return
        if isinstance(expected, set):
            if action_label not in expected:
                return
        elif action_label != expected:
            return
        self._one_shot_tool = None
        self._set_tool(Tool.SELECT)

    def _on_selection_style_changed(self, payload: dict[str, Any]) -> None:
        """
        Synchronizes toolbar controls to selected object style.

        The Style panel (colors + thickness/style/radius) tracks a single
        selected object and hides entirely for an empty or multi-object
        selection, since different objects in a multi-selection can have
        different settings. Geometry/layer/transform/arrange controls still
        track any non-empty selection, single or multiple, as before.

        Args:
            payload: Selected style payload.

        Returns:
            None
        """

        selection_type = str(payload.get("type", "") or "").strip().lower()
        selected_count = payload.get("count")
        is_multi_select = isinstance(selected_count, int) and selected_count > 1

        if selection_type == "document" or not selection_type:
            self._restore_stroke_tool_menu_widgets()
            self._restore_text_tool_menu_widgets()
            self._restore_style_shape_controls()
            self._update_style_color_visibility(selection_type="document")
            self._update_arrange_action_enabled_state()
            self._selection_info_label.setText(format_selection_info(payload))
            return

        if is_multi_select:
            self._restore_stroke_tool_menu_widgets()
            self._restore_text_tool_menu_widgets()
            self._restore_style_shape_controls()
            self._update_style_color_visibility(selection_type="document")
        else:
            self._focus_property_tab_for_context(selection_type=selection_type)

            stroke_rgba = payload.get("stroke_rgba")
            if isinstance(stroke_rgba, list) and len(stroke_rgba) == 4:
                color = QColor(
                    int(stroke_rgba[0]),
                    int(stroke_rgba[1]),
                    int(stroke_rgba[2]),
                    int(stroke_rgba[3]),
                )
                self._set_target_color("stroke", color, apply_to_canvas=False)

            fill_rgba = payload.get("fill_rgba")
            if isinstance(fill_rgba, list) and len(fill_rgba) == 4:
                color = QColor(
                    int(fill_rgba[0]),
                    int(fill_rgba[1]),
                    int(fill_rgba[2]),
                    int(fill_rgba[3]),
                )
                self._set_target_color("fill", color, apply_to_canvas=False)

            text_rgba = payload.get("text_rgba")
            if isinstance(text_rgba, list) and len(text_rgba) == 4:
                color = QColor(
                    int(text_rgba[0]),
                    int(text_rgba[1]),
                    int(text_rgba[2]),
                    int(text_rgba[3]),
                )
                self._set_target_color("text", color, apply_to_canvas=False)

            shape_targets = (
                _SHAPE_THICKNESS_SELECTION_TYPES
                | _SHAPE_STYLE_SELECTION_TYPES
                | _SHAPE_RADIUS_SELECTION_TYPES
            )
            if selection_type in shape_targets:
                self._sync_style_shape_controls(payload)
            else:
                self._restore_style_shape_controls()

            if selection_type == "text":
                self._sync_text_tool_menu_widgets(payload)
            else:
                self._restore_text_tool_menu_widgets()
            self._restore_stroke_tool_menu_widgets()

        self._update_geometry_controls_from_payload(payload)
        self._sync_layer_controls_from_payload(payload)
        self._sync_transform_controls_from_payload(payload)
        self._update_arrange_action_enabled_state(payload)
        self._selection_info_label.setText(format_selection_info(payload))

    def _refresh_layer_panel(self) -> None:
        """
        Rebuilds layer list and keeps the selected entry in sync.

        Returns:
            None
        """

        layer_payloads = self.canvas.list_layer_payloads()
        selected_id = ""
        for payload in layer_payloads:
            if bool(payload.get("selected")):
                selected_id = str(payload.get("id") or "")
                break

        # Cleared in a finally: a stuck flag makes every later combo change look
        # like an echo of this refresh, and the layer controls stop working.
        self._syncing_layer_panel = True
        try:
            self.layer_combo.clear()
            for payload in layer_payloads:
                label = str(payload.get("name") or "Layer")
                layer_id = str(payload.get("id") or "")
                self.layer_combo.addItem(label, layer_id)
            if selected_id:
                selected_index = self.layer_combo.findData(selected_id)
                if selected_index >= 0:
                    self.layer_combo.setCurrentIndex(selected_index)
        finally:
            self._syncing_layer_panel = False
        self._syncing_element_panel = False
        self._set_layer_controls_enabled(bool(layer_payloads))

    def _set_layer_controls_enabled(self, enabled: bool) -> None:
        """
        Enables or disables layer and geometry controls.

        Args:
            enabled: True to enable controls.

        Returns:
            None
        """

        self.layer_combo.setEnabled(enabled)
        self.layer_visible_check.setEnabled(enabled)
        self.layer_lock_check.setEnabled(enabled)
        self.layer_up_button.setEnabled(enabled)
        self.layer_down_button.setEnabled(enabled)
        self.geometry_x_spin.setEnabled(enabled)
        self.geometry_y_spin.setEnabled(enabled)
        self.geometry_w_spin.setEnabled(enabled)
        self.geometry_h_spin.setEnabled(enabled)
        self.geometry_apply_button.setEnabled(enabled)

    def _selected_layer_id(self) -> str:
        """
        Returns currently selected layer id from the layer combo.

        Returns:
            str: Selected layer id or empty string.
        """

        data = self.layer_combo.currentData()
        if not isinstance(data, str):
            return ""
        return data.strip()

    def _on_layer_combo_changed(self, _index: int) -> None:
        """
        Selects a layer on canvas when layer combo selection changes.

        Args:
            _index: Current combo index.

        Returns:
            None
        """

        if self._syncing_layer_panel:
            return
        layer_id = self._selected_layer_id()
        if not layer_id:
            return
        self.canvas.select_layer_by_id(layer_id)

    def _toggle_selected_layer_visibility(self, checked: bool) -> None:
        """
        Toggles visibility for the currently selected layer.

        Args:
            checked: True when layer should stay visible.

        Returns:
            None
        """

        if self._syncing_layer_panel:
            return
        layer_id = self._selected_layer_id()
        if not layer_id:
            return
        if self.canvas.set_layer_visible(layer_id, bool(checked)):
            self._set_next_history_label("Toggle layer visibility")
            self._push_history_state()
        self._refresh_layer_panel()

    def _toggle_selected_layer_lock(self, checked: bool) -> None:
        """
        Toggles lock state for the currently selected layer.

        Args:
            checked: True when layer should be locked.

        Returns:
            None
        """

        if self._syncing_layer_panel:
            return
        layer_id = self._selected_layer_id()
        if not layer_id:
            return
        if self.canvas.set_layer_locked(layer_id, bool(checked)):
            self._set_next_history_label("Toggle layer lock")
            self._push_history_state()
        self._refresh_layer_panel()

    def _move_selected_layer_up(self) -> None:
        """
        Moves current selected layer one step forward.

        Returns:
            None
        """

        selected_count, unlocked_count = self._arrange_selection_count()
        if unlocked_count < 1:
            message = (
                "Select an unlocked layer to reorder."
                if selected_count < 1
                else "Unlock the selected layer to reorder."
            )
            self.statusBar().showMessage(message, 3500)
            return
        self._set_next_history_label("Move layer up")
        self.canvas.bring_selected_forward()
        self._refresh_layer_panel()

    def _move_selected_layer_down(self) -> None:
        """
        Moves current selected layer one step backward.

        Returns:
            None
        """

        selected_count, unlocked_count = self._arrange_selection_count()
        if unlocked_count < 1:
            message = (
                "Select an unlocked layer to reorder."
                if selected_count < 1
                else "Unlock the selected layer to reorder."
            )
            self.statusBar().showMessage(message, 3500)
            return
        self._set_next_history_label("Move layer down")
        self.canvas.send_selected_backward()
        self._refresh_layer_panel()

    def _update_geometry_controls_from_payload(self, payload: dict[str, Any]) -> None:
        """
        Synchronizes X/Y/W/H controls from current selection payload.

        Args:
            payload: Selection payload from canvas.

        Returns:
            None
        """

        x_value = payload.get("x")
        y_value = payload.get("y")
        width_value = payload.get("width")
        height_value = payload.get("height")
        if not (
            isinstance(x_value, (int, float))
            and isinstance(y_value, (int, float))
            and isinstance(width_value, (int, float))
            and isinstance(height_value, (int, float))
        ):
            return
        self.geometry_x_spin.blockSignals(True)
        self.geometry_y_spin.blockSignals(True)
        self.geometry_w_spin.blockSignals(True)
        self.geometry_h_spin.blockSignals(True)
        self.geometry_x_spin.setValue(int(round(x_value)))
        self.geometry_y_spin.setValue(int(round(y_value)))
        self.geometry_w_spin.setValue(max(2, int(round(width_value))))
        self.geometry_h_spin.setValue(max(2, int(round(height_value))))
        self.geometry_x_spin.blockSignals(False)
        self.geometry_y_spin.blockSignals(False)
        self.geometry_w_spin.blockSignals(False)
        self.geometry_h_spin.blockSignals(False)

    def _sync_layer_controls_from_payload(self, payload: dict[str, Any]) -> None:
        """
        Synchronizes layer controls from current selection payload.

        Args:
            payload: Selection payload from canvas.

        Returns:
            None
        """

        layer_id = payload.get("layer_id")
        if isinstance(layer_id, str) and layer_id:
            if self.layer_combo.findData(layer_id) >= 0:
                self._syncing_layer_panel = True
                try:
                    self.layer_combo.setCurrentIndex(self.layer_combo.findData(layer_id))
                finally:
                    self._syncing_layer_panel = False
        self._syncing_element_panel = False
        self.layer_visible_check.blockSignals(True)
        self.layer_lock_check.blockSignals(True)
        self.layer_visible_check.setChecked(bool(payload.get("visible", True)))
        self.layer_lock_check.setChecked(bool(payload.get("locked", False)))
        self.layer_visible_check.blockSignals(False)
        self.layer_lock_check.blockSignals(False)

    def _sync_transform_controls_from_payload(self, payload: dict[str, Any]) -> None:
        """
        Synchronizes rotation/skew spin boxes from the current selection.

        Args:
            payload: Selection payload from canvas.

        Returns:
            None
        """

        rotation = payload.get("rotation", 0.0)
        skew_x = payload.get("skew_x", 0.0)
        skew_y = payload.get("skew_y", 0.0)
        if not isinstance(rotation, (int, float)):
            rotation = 0.0
        if not isinstance(skew_x, (int, float)):
            skew_x = 0.0
        if not isinstance(skew_y, (int, float)):
            skew_y = 0.0
        self.rotation_spin.blockSignals(True)
        self.skew_x_spin.blockSignals(True)
        self.skew_y_spin.blockSignals(True)
        self.rotation_spin.setValue(float(rotation))
        self.skew_x_spin.setValue(float(skew_x))
        self.skew_y_spin.setValue(float(skew_y))
        self.rotation_spin.blockSignals(False)
        self.skew_x_spin.blockSignals(False)
        self.skew_y_spin.blockSignals(False)

    def _update_arrange_action_enabled_state(self, payload: dict[str, Any] | None = None) -> None:
        """
        Enables Arrange actions based on the current canvas selection.

        Args:
            payload: Optional selection payload (unused; kept for call-site symmetry).

        Returns:
            None
        """

        del payload
        _selected_count, unlocked_count = self._arrange_selection_count()
        has_unlocked = unlocked_count >= 1
        can_distribute = unlocked_count >= 3
        for button in getattr(self, "_align_buttons", []):
            button.setEnabled(has_unlocked)
        if hasattr(self, "distribute_h_button"):
            self.distribute_h_button.setEnabled(can_distribute)
            self.distribute_v_button.setEnabled(can_distribute)
            self.rotate_ccw_button.setEnabled(has_unlocked)
            self.rotate_cw_button.setEnabled(has_unlocked)
            self.rotation_spin.setEnabled(has_unlocked)
            self.rotation_apply_button.setEnabled(has_unlocked)
            self.flip_h_button.setEnabled(has_unlocked)
            self.flip_v_button.setEnabled(has_unlocked)
            self.skew_x_spin.setEnabled(has_unlocked)
            self.skew_y_spin.setEnabled(has_unlocked)
            self.skew_apply_button.setEnabled(has_unlocked)

    def _arrange_selection_count(self) -> tuple[int, int]:
        """
        Returns total and unlocked selected annotation counts.

        Returns:
            tuple[int, int]: ``(selected_count, unlocked_count)``.
        """

        selected = self.canvas._selected_annotation_items()  # pylint: disable=protected-access
        unlocked = [
            item for item in selected if not bool(item.data(ITEM_ROLE_LOCKED) or False)
        ]
        return len(selected), len(unlocked)

    def _apply_selected_geometry(self) -> None:
        """
        Applies inspector X/Y/W/H values to current selected layer.

        Returns:
            None
        """

        selected_count, unlocked_count = self._arrange_selection_count()
        if selected_count < 1:
            self.statusBar().showMessage("Select a layer before applying geometry.", 3500)
            return
        if unlocked_count < 1:
            self.statusBar().showMessage("Unlock the selected layer to edit geometry.", 3500)
            return
        if self.canvas.set_selected_geometry(
            x=float(self.geometry_x_spin.value()),
            y=float(self.geometry_y_spin.value()),
            width=float(self.geometry_w_spin.value()),
            height=float(self.geometry_h_spin.value()),
        ):
            self._set_next_history_label("Set selection geometry")
            self._push_history_state()
            self._refresh_layer_panel()
        else:
            self.statusBar().showMessage(
                "Could not apply geometry to this selection.",
                3500,
            )

    def _align_selection(self, mode: str) -> None:
        """
        Aligns the current selection to peers or the document.

        Args:
            mode: Align mode identifier.

        Returns:
            None
        """

        selected_count, unlocked_count = self._arrange_selection_count()
        if unlocked_count < 1:
            message = (
                "Select an unlocked layer to align."
                if selected_count < 1
                else "Unlock the selected layer to align."
            )
            self.statusBar().showMessage(message, 3500)
            return
        if self.canvas.align_selected(mode):
            self._push_history_state()
            self._refresh_layer_panel()
        else:
            self.statusBar().showMessage("Selection is already aligned.", 2500)

    def _distribute_selection(self, axis: str) -> None:
        """
        Distributes the current multi-selection.

        Args:
            axis: ``horizontal`` or ``vertical``.

        Returns:
            None
        """

        _selected_count, unlocked_count = self._arrange_selection_count()
        if unlocked_count < 3:
            self.statusBar().showMessage(
                "Select at least 3 unlocked layers to distribute.",
                3500,
            )
            return
        if self.canvas.distribute_selected(axis):
            self._push_history_state()
            self._refresh_layer_panel()
        else:
            self.statusBar().showMessage("Could not distribute this selection.", 3500)

    def _rotate_selection(self, degrees: float) -> None:
        """
        Rotates the selection by a relative angle.

        Args:
            degrees: Rotation delta in degrees.

        Returns:
            None
        """

        selected_count, unlocked_count = self._arrange_selection_count()
        if unlocked_count < 1:
            message = (
                "Select an unlocked layer to rotate."
                if selected_count < 1
                else "Unlock the selected layer to rotate."
            )
            self.statusBar().showMessage(message, 3500)
            return
        if self.canvas.transform_selected(rotate_delta=float(degrees)):
            self._push_history_state()
            self._refresh_layer_panel()
        else:
            self.statusBar().showMessage("Could not rotate this selection.", 3500)

    def _apply_rotation_spin(self) -> None:
        """
        Applies absolute rotation from the Arrange spin box.

        Returns:
            None
        """

        selected_count, unlocked_count = self._arrange_selection_count()
        if unlocked_count < 1:
            message = (
                "Select an unlocked layer to rotate."
                if selected_count < 1
                else "Unlock the selected layer to rotate."
            )
            self.statusBar().showMessage(message, 3500)
            return
        if self.canvas.transform_selected(rotation=float(self.rotation_spin.value())):
            self._push_history_state()
            self._refresh_layer_panel()
        else:
            self.statusBar().showMessage("Could not apply rotation.", 3500)

    def _flip_selection(self, *, horizontal: bool = False, vertical: bool = False) -> None:
        """
        Mirrors the current selection.

        Args:
            horizontal: Flip horizontally when True.
            vertical: Flip vertically when True.

        Returns:
            None
        """

        selected_count, unlocked_count = self._arrange_selection_count()
        if unlocked_count < 1:
            message = (
                "Select an unlocked layer to flip."
                if selected_count < 1
                else "Unlock the selected layer to flip."
            )
            self.statusBar().showMessage(message, 3500)
            return
        if self.canvas.flip_selected(horizontal=horizontal, vertical=vertical):
            self._push_history_state()
            self._refresh_layer_panel()
        else:
            self.statusBar().showMessage("Could not flip this selection.", 3500)

    def _apply_skew_spins(self) -> None:
        """
        Applies skew angles from the Arrange spin boxes.

        Returns:
            None
        """

        selected_count, unlocked_count = self._arrange_selection_count()
        if unlocked_count < 1:
            message = (
                "Select an unlocked layer to skew."
                if selected_count < 1
                else "Unlock the selected layer to skew."
            )
            self.statusBar().showMessage(message, 3500)
            return
        if self.canvas.transform_selected(
            skew_x=float(self.skew_x_spin.value()),
            skew_y=float(self.skew_y_spin.value()),
        ):
            self._push_history_state()
            self._refresh_layer_panel()
        else:
            self.statusBar().showMessage("Could not apply skew.", 3500)

    def _set_eyedropper_target(self, target: str) -> None:
        """
        Sets whether the color picker writes border or fill color.

        Args:
            target: ``stroke`` or ``fill``.

        Returns:
            None
        """

        resolved = "fill" if str(target).strip().lower() == "fill" else "stroke"
        self._eyedropper_color_target = resolved
        self.canvas.set_eyedropper_target(resolved)
        if resolved == "fill":
            self.eyedropper_fill_action.setChecked(True)
        else:
            self.eyedropper_stroke_action.setChecked(True)

    def _on_export_scale_changed(self, _index: int) -> None:
        """
        Updates the preferred export scale factor.

        Args:
            _index: Combo index (unused).

        Returns:
            None
        """

        scale = self.export_scale_combo.currentData()
        self._export_scale = float(scale) if isinstance(scale, (int, float)) else 1.0
        self.export_scale_changed.emit(float(self._export_scale))

    def _on_export_keep_transparency_toggled(self, checked: bool) -> None:
        """
        Updates whether exports preserve alpha.

        Args:
            checked: True to keep transparency.

        Returns:
            None
        """

        self._export_keep_transparency = bool(checked)
        self.export_keep_transparency_changed.emit(bool(checked))

    def export_scale(self) -> float:
        """
        Returns the active export scale factor.

        Returns:
            float: Scale multiplier.
        """

        return float(self._export_scale)

    def set_export_scale(self, scale: float) -> None:
        """
        Applies an export scale preference to the Export tab.

        Args:
            scale: Desired scale (1, 2, or 3).

        Returns:
            None
        """

        resolved = float(scale)
        if abs(resolved - 3.0) < 0.001:
            resolved = 3.0
        elif abs(resolved - 2.0) < 0.001:
            resolved = 2.0
        else:
            resolved = 1.0
        self._export_scale = resolved
        if hasattr(self, "export_scale_combo"):
            index = self.export_scale_combo.findData(resolved)
            if index >= 0:
                self.export_scale_combo.blockSignals(True)
                self.export_scale_combo.setCurrentIndex(index)
                self.export_scale_combo.blockSignals(False)

    def export_keep_transparency(self) -> bool:
        """
        Returns whether exports preserve transparency.

        Returns:
            bool: Transparency preference.
        """

        return bool(self._export_keep_transparency)

    def set_export_keep_transparency(self, keep: bool) -> None:
        """
        Applies the export transparency preference.

        Args:
            keep: True to preserve alpha.

        Returns:
            None
        """

        self._export_keep_transparency = bool(keep)
        if hasattr(self, "export_keep_transparency_check"):
            self.export_keep_transparency_check.blockSignals(True)
            self.export_keep_transparency_check.setChecked(bool(keep))
            self.export_keep_transparency_check.blockSignals(False)

    def _export_output_pixmap(self, *, for_jpeg: bool = False) -> QPixmap:
        """
        Builds a composited export pixmap using Export-tab preferences.

        Args:
            for_jpeg: True when the target format cannot store alpha.

        Returns:
            QPixmap: Scaled composited image.
        """

        keep_alpha = bool(self._export_keep_transparency) and not for_jpeg
        background = None if keep_alpha else QColor(255, 255, 255, 255)
        pixmap = self.canvas.export_composited_pixmap(
            scale=float(self._export_scale),
            background=background,
        )
        frame = self._presentation_frame
        if for_jpeg and frame.background_mode == BACKGROUND_TRANSPARENT:
            # JPEG cannot store alpha, so a transparent backdrop would be
            # flattened to black by the encoder. Fall back to the matte the rest
            # of the export path already uses for this case.
            frame = replace(frame, background_mode=BACKGROUND_SOLID, background_color="#FFFFFF")
        return apply_presentation_frame(pixmap, frame, scale=float(self._export_scale))

    def _on_presentation_frame_toggled(self, checked: bool) -> None:
        """
        Turns the export presentation frame on or off.

        Args:
            checked: True when exports should be framed.

        Returns:
            None
        """

        self._presentation_frame = replace(self._presentation_frame, enabled=bool(checked))

    def edit_presentation_frame(self) -> None:
        """
        Opens the presentation frame dialog and applies the chosen settings.

        Returns:
            None
        """

        from src.presentation_frame_dialog import PresentationFrameDialog

        dialog = PresentationFrameDialog(
            self._presentation_frame,
            source=self.canvas.export_composited_pixmap(scale=1.0),
            parent=self,
        )
        if dialog.exec() != QDialog.Accepted:
            return
        self._presentation_frame = dialog.selected_frame()
        self.presentation_frame_check.blockSignals(True)
        self.presentation_frame_check.setChecked(self._presentation_frame.enabled)
        self.presentation_frame_check.blockSignals(False)

    def presentation_frame(self) -> PresentationFrame:
        """
        Returns the frame currently applied to exports.

        Returns:
            PresentationFrame: Active frame settings.
        """

        return self._presentation_frame

    def set_presentation_frame(self, frame: PresentationFrame) -> None:
        """
        Applies one frame to this window and syncs the Export tab checkbox.

        Args:
            frame: Frame settings to apply.

        Returns:
            None
        """

        self._presentation_frame = frame
        if hasattr(self, "presentation_frame_check"):
            self.presentation_frame_check.blockSignals(True)
            self.presentation_frame_check.setChecked(frame.enabled)
            self.presentation_frame_check.blockSignals(False)

    def cut_out_of_selected_element(self) -> None:
        """
        Cuts the marked region out of the selected element.

        Returns:
            None
        """

        if not self.canvas.has_pixel_selection():
            self.statusBar().showMessage(
                "Mark a region first — use Marquee, Lasso, or Magic Wand.",
                5000,
            )
            return
        if self.canvas.selected_cuttable_item() is None:
            self.statusBar().showMessage(
                "Select one element that carries its own pixels, such as an "
                "imported image.",
                5000,
            )
            return
        if self.canvas.cut_selection_from_selected_item():
            self._set_next_history_label("Cut out of element")
            self._push_history_state()
            self.statusBar().showMessage("Cut out of the selected element", 4000)

    def _on_crop_state_changed(self, is_active: bool) -> None:
        """
        Shows guidance when a crop selection becomes available.

        Args:
            is_active: True when crop selection exists.

        Returns:
            None
        """

        if is_active:
            self.statusBar().showMessage(
                "Crop ready — press Enter or click Crop again to apply.",
                5000,
            )

    def _on_crop_applied(self) -> None:
        """
        Switches back to select tool after crop apply.

        Returns:
            None
        """

        self._one_shot_tool = None
        self._clear_tool_lock()
        self._set_tool(Tool.SELECT)

    def _serialize_state(self) -> dict[str, Any]:
        """
        Serializes complete editor state for undo history.

        Returns:
            dict[str, Any]: Snapshot payload.
        """

        return {
            "screenshot_png_base64": encoded_png(self.canvas.screenshot()),
            "annotations": [item.to_dict() for item in self.canvas.collect_annotations()],
            "base_content": self.canvas.base_content_payload(),
        }

    def _restore_state(self, snapshot: dict[str, Any]) -> None:
        """
        Restores editor state from a history snapshot.

        Args:
            snapshot: Stored snapshot payload.

        Returns:
            None
        """

        screenshot = base64_png_to_pixmap(str(snapshot["screenshot_png_base64"]))
        annotations = [
            AnnotationModel.from_dict(item)
            for item in list(snapshot.get("annotations", []))
            if isinstance(item, dict)
        ]

        self._record_history = False
        self.canvas.set_screenshot(screenshot)
        self.canvas.load_annotations(annotations)
        self.canvas.restore_base_content_payload(snapshot.get("base_content"))
        self._record_history = True
        self._refresh_layer_panel()

    def _update_undo_redo_actions(self) -> None:
        """
        Enables or disables undo and redo actions.

        Returns:
            None
        """

        can_undo = self._history_index > 0
        can_redo = self._history_index < len(self._history) - 1
        self.undo_action.setEnabled(can_undo)
        self.redo_action.setEnabled(can_redo)
        self.history_undo_button.setEnabled(can_undo)
        self.history_redo_button.setEnabled(can_redo)
        self.history_list_combo.setEnabled(bool(self._history))
        total_states = max(1, len(self._history))
        current_state = max(1, self._history_index + 1)
        self.history_status_label.setText(f"{current_state}/{total_states}")
        self._refresh_history_list()

    def _refresh_history_list(self) -> None:
        """
        Synchronizes visible history list entries and current position.

        Returns:
            None
        """

        # Cleared in a finally: a stuck flag swallows every later history pick,
        # so clicking an undo entry would stop restoring that state.
        self._syncing_history_list = True
        try:
            self.history_list_combo.clear()
            for index, label in enumerate(self._history_labels, start=1):
                self.history_list_combo.addItem(f"{index}: {label}")
            if self._history_index >= 0:
                self.history_list_combo.setCurrentIndex(self._history_index)
        finally:
            self._syncing_history_list = False

    def import_image(self) -> None:
        """
        Prompts for one image file and inserts it into the canvas.

        Returns:
            None
        """

        from src.media_import import IMAGE_FILE_FILTER

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Import Image",
            "",
            IMAGE_FILE_FILTER,
        )
        if not file_path:
            return
        if not self.canvas.import_image_file(file_path):
            QMessageBox.warning(
                self,
                APP_NAME,
                "Could not import the selected image file.",
            )
            return
        self.statusBar().showMessage("Image imported")

    def _save_format_filters(self) -> str:
        """
        Returns the dialog filter string, image formats first.

        Returns:
            str: Filters joined for ``QFileDialog``.
        """

        filters = [entry[0] for entry in SAVE_FORMATS]
        filters.append(f"{APP_NAME} Project (*{APP_FILE_EXTENSION})")
        return ";;".join(filters)

    def _resolve_save_format(self, file_path: str, selected_filter: str) -> tuple[str, str]:
        """
        Decides which format a chosen path and filter mean.

        A typed extension wins over the drop-down: someone who writes
        ``shot.jpg`` means JPEG even when the filter still says PNG.

        Args:
            file_path: Path from the dialog.
            selected_filter: Filter the dialog reported.

        Returns:
            tuple[str, str]: Completed path and format key.
        """

        lowered = file_path.lower()
        if lowered.endswith(APP_FILE_EXTENSION):
            return file_path, "project"
        for _label, extension, key in SAVE_FORMATS:
            if lowered.endswith(extension) or (key == "jpg" and lowered.endswith(".jpeg")):
                return file_path, key

        if APP_FILE_EXTENSION in selected_filter:
            return f"{file_path}{APP_FILE_EXTENSION}", "project"
        for label, extension, key in SAVE_FORMATS:
            if label == selected_filter:
                return f"{file_path}{extension}", key
        # No filter matched: fall back to the format the dialog opens on.
        return f"{file_path}{SAVE_FORMATS[0][1]}", SAVE_FORMATS[0][2]

    def _write_document(self, file_path: str, format_key: str, *, ask: bool) -> bool:
        """
        Writes the document in one format.

        Args:
            file_path: Target path.
            format_key: Format key from ``SAVE_FORMATS`` or ``project``.
            ask: True to prompt for JPEG quality and PDF resolution; a repeat
                save reuses the previous answers instead of asking again.

        Returns:
            bool: True when the file was written.
        """

        if format_key == "project":
            model = build_project_model(
                screenshot=self.canvas.screenshot(),
                annotation_models=self.canvas.collect_annotations(),
            )
            save_project(file_path, model)
            self._current_project_path = file_path
            self._update_window_title()
            return True

        if format_key == "svg":
            if self._write_svg_to_path(file_path):
                return True
            QMessageBox.warning(self, APP_NAME, "SVG export failed.")
            return False

        if format_key == "pdf":
            dpi = self._pdf_dpi
            if ask:
                chosen = self._ask_pdf_dpi(self._pdf_dpi)
                if chosen is None:
                    return False
                self._pdf_dpi = chosen
                dpi = chosen
            self._write_pdf_to_path(file_path, dpi)
            return True

        if format_key == "jpg":
            quality = self._jpeg_quality
            if ask:
                chosen = self._ask_jpeg_quality(self._jpeg_quality)
                if chosen is None:
                    return False
                self._jpeg_quality = chosen
                quality = chosen
            return bool(
                self._export_output_pixmap(for_jpeg=True).save(file_path, "JPG", quality)
            )

        written_format = {"png": "PNG", "webp": "WEBP", "bmp": "BMP"}.get(
            format_key, "PNG"
        )
        return bool(
            self._export_output_pixmap(for_jpeg=False).save(file_path, written_format)
        )

    def save_document(self) -> None:
        """
        Saves to the file this document was last written to, else to the image
        it came from, with annotations and crop.

        Without either, falls back to asking -- which opens on an image format,
        since that is what a screenshot is usually wanted as.

        Returns:
            None
        """

        if not self._save_target and can_write_original(self.original_file()):
            self._save_into_original(self.original_file())
            return
        if not self._save_target:
            self.save_document_as()
            return
        file_path, format_key = self._save_target
        if self._write_document(file_path, format_key, ask=False):
            self.statusBar().showMessage(f"Saved {Path(file_path).name}", 4000)

    def _save_into_original(self, file_path: str) -> None:
        """
        Writes the picture as it is shown back into its own file.

        The export preferences (scale, frame) do not apply: they describe
        copies, not the picture itself.

        Args:
            file_path: Image file to replace.

        Returns:
            None
        """

        if self.canvas.has_pending_crop():
            self.canvas.apply_pending_crop()
        opaque = Path(file_path).suffix.lower() in {".jpg", ".jpeg"}
        pixmap = self.canvas.export_composited_pixmap(
            scale=1.0,
            background=QColor(255, 255, 255, 255) if opaque else None,
        )
        if not write_original(pixmap, file_path):
            QMessageBox.warning(self, APP_NAME, "Could not save the file.")
            return
        self.statusBar().showMessage(f"Saved {Path(file_path).name}", 4000)

    def _suggested_save_path(self) -> str:
        """
        Proposes a time-stamped name for a document that was never saved.

        The folder is the one the last project was saved in, else the capture
        folder when it exists, else the user's home.

        Returns:
            str: Full path in the image format the dialog opens on.
        """

        from src.config import default_capture_save_directory
        from src.post_capture_service import suggest_save_path

        directory = Path.home()
        if self._current_project_path:
            directory = Path(self._current_project_path).parent
        elif Path(default_capture_save_directory()).is_dir():
            directory = Path(default_capture_save_directory())
        return str(suggest_save_path(directory, SAVE_FORMATS[0][1]))

    def save_document_as(self) -> None:
        """
        Asks where and in which format to save.

        Returns:
            None
        """

        proposed = "" if self._save_target else self._suggested_save_path()
        suggested = self._save_target[0] if self._save_target else proposed
        file_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Save",
            suggested,
            self._save_format_filters(),
        )
        if not file_path:
            return
        if proposed and file_path == proposed:
            # The name was not touched, so its extension is only our guess: let the
            # format picked in the dialog decide instead of the proposed ".png".
            file_path = str(Path(file_path).with_suffix(""))

        file_path, format_key = self._resolve_save_format(file_path, selected_filter)
        if not self._write_document(file_path, format_key, ask=True):
            return
        self._save_target = (file_path, format_key)
        self.statusBar().showMessage(f"Saved {Path(file_path).name}", 4000)

    def save_project_as(self) -> None:
        """
        Saves current screenshot project to a Snappix file.

        Returns:
            None
        """

        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Save Project",
            "",
            f"{APP_NAME} Project (*{APP_FILE_EXTENSION})",
        )
        if not file_path:
            return
        if not file_path.lower().endswith(APP_FILE_EXTENSION):
            file_path = f"{file_path}{APP_FILE_EXTENSION}"
        model = build_project_model(
            screenshot=self.canvas.screenshot(),
            annotation_models=self.canvas.collect_annotations(),
        )
        save_project(file_path, model)
        self._current_project_path = file_path
        self._save_target = (file_path, "project")
        self.statusBar().showMessage("Project saved")
        self._update_window_title()

    def save_project(self) -> None:
        """
        Saves project to current path or opens Save As.

        Returns:
            None
        """

        if not self._current_project_path:
            self.save_project_as()
            return
        model = build_project_model(
            screenshot=self.canvas.screenshot(),
            annotation_models=self.canvas.collect_annotations(),
        )
        save_project(self._current_project_path, model)
        self._save_target = (self._current_project_path, "project")
        self.statusBar().showMessage("Project saved")

    def open_project(self) -> None:
        """
        Loads a Snappix project from disk.

        Returns:
            None
        """

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Project",
            "",
            f"{APP_NAME} Project (*{APP_FILE_EXTENSION});;Legacy Project (*.lshot *.json)",
        )
        if not file_path:
            return
        model = load_project(file_path)
        self._record_history = False
        self.canvas.set_screenshot(base64_png_to_pixmap(model.screenshot_png_base64))
        self.canvas.load_annotations(model.annotations)
        self._record_history = True
        self._history.clear()
        self._history_labels.clear()
        self._history_index = -1
        self._push_history_state()
        self._refresh_layer_panel()
        self._current_project_path = file_path
        self._update_window_title()
        self.statusBar().showMessage("Project loaded")

    def set_capture_file(self, path: str) -> None:
        """
        Binds this tab to the file in the capture folder that backs it.

        Args:
            path: Capture file path, or empty for a tab without one.

        Returns:
            None
        """

        self._capture_file = path.strip()

    def capture_file(self) -> str:
        """
        Returns the capture file backing this tab.

        Returns:
            str: Capture file path, empty when the tab has none.
        """

        return self._capture_file

    def set_opened_from(self, path: str) -> None:
        """
        Marks the tab as showing an image file, so Left/Right can browse its folder.

        Args:
            path: Image file path, or empty for a tab that is not a viewer tab.

        Returns:
            None
        """

        self._opened_from = path.strip()
        self._original_file = self._opened_from
        self.canvas.fit_large_images = bool(self._opened_from)

    def set_original_file(self, path: str) -> None:
        """
        Remembers the image file Save writes into, after a restart.

        Args:
            path: Image file path.

        Returns:
            None
        """

        self._original_file = path.strip()

    def original_file(self) -> str:
        """
        Returns the image file this document came from.

        Returns:
            str: The opened file, else the capture file, else empty.
        """

        return self._original_file or self._capture_file

    def opened_from(self) -> str:
        """
        Returns the image file this tab is showing, if it was opened from one.

        Returns:
            str: Image file path, empty when the tab was not opened from a file.
        """

        return self._opened_from

    def navigate_folder_image(self, step: int) -> bool:
        """
        Shows the next or previous image of the folder in this tab.

        Only a tab opened from an image file does this, and only while it holds
        nothing the next image would throw away: drawn annotations or edits stop
        it, with a hint, rather than being lost to a stray arrow key. An image
        that cannot be read is skipped.

        Args:
            step: ``1`` for the next image, ``-1`` for the previous one.

        Returns:
            bool: True when another image is showing afterwards.
        """

        if not self._opened_from:
            return False
        if self.has_drawn_annotations() or self._history_index > 0:
            self.statusBar().showMessage(
                "Close or save your changes before switching to another image.", 4000
            )
            return False

        from src.image_folder import neighbours
        from src.media_import import load_image_pixmap

        candidates = neighbours(self._opened_from, step)
        if not candidates:
            self.statusBar().showMessage("There is no other image in this folder.", 3000)
            return False
        for candidate in candidates:
            pixmap = load_image_pixmap(candidate)
            if pixmap is None:
                continue
            self._show_folder_image(pixmap, str(candidate))
            return True
        self.statusBar().showMessage("No other image in this folder could be opened.", 4000)
        return False

    def _show_folder_image(self, pixmap: QPixmap, path: str) -> None:
        """
        Replaces the document with another image file.

        Args:
            pixmap: The new image.
            path: Its file path.

        Returns:
            None
        """

        self._record_history = False
        self.canvas.set_screenshot(pixmap)
        self.canvas.load_annotations([])
        self._record_history = True
        self._history.clear()
        self._history_labels.clear()
        self._history_index = -1
        self._set_next_history_label("Open image")
        self._push_history_state()
        self._refresh_layer_panel()
        self._refresh_element_panel()
        self._opened_from = path
        self._original_file = path
        # A "Save As" target belongs to the picture that was just left.
        self._save_target = None
        self.mark_recovery_dirty()
        self.statusBar().showMessage(Path(path).name, 3000)
        self.image_file_changed.emit(path)

    def set_recovery_path(self, path: str) -> None:
        """
        Sets the auto-save target path for this editor tab.

        Args:
            path: Recovery project file path.

        Returns:
            None
        """

        self._recovery_path = path.strip()

    def recovery_path(self) -> str:
        """
        Returns the auto-save target path for this editor tab.

        Returns:
            str: Recovery project file path.
        """

        return self._recovery_path

    @classmethod
    def recovery_snapshot_path(cls) -> str:
        """
        Returns the shared auto-recovery project file path.

        Returns:
            str: Recovery snapshot path.
        """

        return f"{tempfile.gettempdir()}/snappix-autosave{APP_FILE_EXTENSION}"

    @classmethod
    def has_recovery_snapshot(cls) -> bool:
        """
        Indicates whether a recoverable editor session exists.

        Returns:
            bool: True when recovery data exists.
        """

        from src.session_recovery import has_recovery_data

        return has_recovery_data()

    @classmethod
    def discard_recovery_snapshot(cls) -> None:
        """
        Removes current editor recovery data if it exists.

        Returns:
            None
        """

        from src.session_recovery import clear_editor_session

        clear_editor_session()

    def load_project_model(
        self,
        project_model: ProjectModel,
        source_path: str = "",
    ) -> None:
        """
        Loads one already parsed project model into the editor.

        Args:
            project_model: Parsed project model to load.
            source_path: Optional source file path for title display.

        Returns:
            None
        """

        self._record_history = False
        self.canvas.set_screenshot(base64_png_to_pixmap(project_model.screenshot_png_base64))
        self.canvas.load_annotations(project_model.annotations)
        self._record_history = True
        self._history.clear()
        self._history_labels.clear()
        self._history_index = -1
        self._set_next_history_label("Recovered project" if not source_path else "Open project")
        self._push_history_state()
        self._refresh_layer_panel()
        self._current_project_path = source_path
        self._update_window_title()

    def load_recovery_snapshot(self) -> bool:
        """
        Loads the auto-recovery snapshot into the current editor tab.

        Returns:
            bool: True when recovery data was loaded.
        """

        if not self.has_recovery_snapshot():
            return False
        recovery_path = self.recovery_path() or self.recovery_snapshot_path()
        if not os.path.isfile(recovery_path):
            return False
        try:
            project_model = load_project(recovery_path)
        except OSError:
            return False
        self.load_project_model(project_model, "")
        self.statusBar().showMessage("Recovered auto-saved project")
        return True

    def export_image(self, fmt: str) -> None:
        """
        Exports composited image to PNG/JPG formats.

        Args:
            fmt: Target format (PNG/JPG).

        Returns:
            None
        """

        ext = fmt.lower()
        file_path, _ = QFileDialog.getSaveFileName(
            self,
            f"Export as {fmt}",
            "",
            f"{fmt} Files (*.{ext});;All Files (*)",
        )
        if not file_path:
            return
        if fmt == "PNG" and not file_path.lower().endswith(".png"):
            file_path = f"{file_path}.png"
        if fmt == "JPG" and not file_path.lower().endswith((".jpg", ".jpeg")):
            file_path = f"{file_path}.jpg"
        pixmap = self._export_output_pixmap(for_jpeg=(fmt == "JPG"))
        if fmt == "JPG":
            quality = self._ask_jpeg_quality(self._jpeg_quality)
            if quality is None:
                return
            self._jpeg_quality = quality
            pixmap.save(file_path, fmt, quality)
        else:
            pixmap.save(file_path, fmt)
        self.statusBar().showMessage(f"Exported {fmt}")

    def export_with_dialog(self) -> None:
        """
        Opens one unified export dialog for PNG, JPG, PDF, and SVG.

        Returns:
            None
        """

        file_path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Export",
            "",
            "PNG Files (*.png);;JPEG Files (*.jpg *.jpeg);;PDF Files (*.pdf);;SVG Files (*.svg)",
        )
        if not file_path:
            return

        if "PNG" in selected_filter:
            if not file_path.lower().endswith(".png"):
                file_path = f"{file_path}.png"
            self._export_output_pixmap(for_jpeg=False).save(file_path, "PNG")
            self.statusBar().showMessage("Exported PNG")
            return

        if "JPEG" in selected_filter:
            if not file_path.lower().endswith((".jpg", ".jpeg")):
                file_path = f"{file_path}.jpg"
            quality = self._ask_jpeg_quality(self._jpeg_quality)
            if quality is None:
                return
            self._jpeg_quality = quality
            self._export_output_pixmap(for_jpeg=True).save(file_path, "JPG", quality)
            self.statusBar().showMessage("Exported JPG")
            return

        if "SVG" in selected_filter or file_path.lower().endswith(".svg"):
            if not file_path.lower().endswith(".svg"):
                file_path = f"{file_path}.svg"
            if self._write_svg_to_path(file_path):
                self.statusBar().showMessage("Exported SVG")
            else:
                QMessageBox.warning(self, APP_NAME, "SVG export failed.")
            return

        if not file_path.lower().endswith(".pdf"):
            file_path = f"{file_path}.pdf"
        dpi = self._ask_pdf_dpi(self._pdf_dpi)
        if dpi is None:
            return
        self._pdf_dpi = dpi
        self._write_pdf_to_path(file_path, dpi)
        self.statusBar().showMessage("Exported PDF")

    def export_pdf(self) -> None:
        """
        Exports composited screenshot as a PDF page.

        Returns:
            None
        """

        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export as PDF",
            "",
            "PDF Files (*.pdf);;All Files (*)",
        )
        if not file_path:
            return
        if not file_path.lower().endswith(".pdf"):
            file_path = f"{file_path}.pdf"
        dpi = self._ask_pdf_dpi(self._pdf_dpi)
        if dpi is None:
            return
        self._pdf_dpi = dpi
        self._write_pdf_to_path(file_path, dpi)
        self.statusBar().showMessage("Exported PDF")

    def export_svg(self) -> None:
        """
        Exports the composited screenshot as a standard SVG file.

        Returns:
            None
        """

        file_path, _ = QFileDialog.getSaveFileName(
            self,
            "Export as SVG",
            "",
            "SVG Files (*.svg);;All Files (*)",
        )
        if not file_path:
            return
        if not file_path.lower().endswith(".svg"):
            file_path = f"{file_path}.svg"
        if self._write_svg_to_path(file_path):
            self.statusBar().showMessage("Exported SVG")
            return
        QMessageBox.warning(self, APP_NAME, "SVG export failed.")

    def _write_pdf_to_path(self, file_path: str, dpi: int) -> None:
        """
        Writes current composited image as PDF to target path.

        Args:
            file_path: PDF output path.
            dpi: Export resolution in dots per inch.

        Returns:
            None
        """

        writer = QPdfWriter(file_path)
        writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
        writer.setPageOrientation(QPageLayout.Orientation.Landscape)
        writer.setResolution(max(72, min(1200, int(dpi))))
        writer.setColorModel(QPdfWriter.ColorModel.RGB)

        pixmap = self._export_output_pixmap(for_jpeg=False)
        painter = QPainter(writer)
        page_rect = writer.pageLayout().paintRectPixels(writer.resolution())
        scaled = pixmap.scaled(
            page_rect.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        x_offset = int((page_rect.width() - scaled.width()) / 2)
        y_offset = int((page_rect.height() - scaled.height()) / 2)
        painter.drawPixmap(x_offset, y_offset, scaled)
        painter.end()

    def _write_svg_to_path(self, file_path: str) -> bool:
        """
        Writes the current composited image as a standard SVG file.

        Args:
            file_path: SVG output path.

        Returns:
            bool: True when the SVG file was written.
        """

        from src.image_export import write_pixmap_as_svg

        pixmap = self._export_output_pixmap(for_jpeg=False)
        return write_pixmap_as_svg(pixmap, file_path)

    def _ask_jpeg_quality(self, default: int) -> int | None:
        """
        Opens quality input dialog for JPEG exports.

        Args:
            default: Default quality value from previous export.

        Returns:
            int | None: Selected quality or None when cancelled.
        """

        quality, accepted = QInputDialog.getInt(
            self,
            "JPEG Quality",
            "Choose JPEG quality (1-100):",
            max(1, min(100, int(default))),
            1,
            100,
            1,
        )
        if not accepted:
            return None
        return quality

    def _ask_pdf_dpi(self, default: int) -> int | None:
        """
        Opens resolution input dialog for PDF exports.

        Args:
            default: Default DPI value from previous export.

        Returns:
            int | None: Selected DPI or None when cancelled.
        """

        dpi, accepted = QInputDialog.getInt(
            self,
            "PDF DPI",
            "Choose PDF DPI (72-1200):",
            max(72, min(1200, int(default))),
            72,
            1200,
            1,
        )
        if not accepted:
            return None
        return dpi

    def _on_export_preset_index_changed(self, _index: int) -> None:
        """
        Handles export preset combo-box selection changes.

        Args:
            _index: Current combo index.

        Returns:
            None
        """

        preset_key = self.export_preset()
        if not preset_key:
            return
        self._apply_export_preset_values(preset_key)
        self.export_preset_changed.emit(preset_key)

    def _apply_export_preset_values(self, preset_key: str) -> None:
        """
        Applies quality defaults from one export preset.

        Args:
            preset_key: Export preset key.

        Returns:
            None
        """

        values = self._export_presets.get(normalize_export_preset(preset_key))
        if values is None:
            return
        label, jpeg_quality, pdf_dpi = values
        self._jpeg_quality = jpeg_quality
        self._pdf_dpi = pdf_dpi
        self.statusBar().showMessage(
            f"Preset '{label}' applied: JPG {self._jpeg_quality}, PDF {self._pdf_dpi} DPI",
            2500,
        )

    def set_export_preset(self, preset_key: str, *, emit_signal: bool = False) -> None:
        """
        Selects the export preset in the toolbar.

        Args:
            preset_key: Export preset key to select.
            emit_signal: True to emit the changed signal.

        Returns:
            None
        """

        normalized = normalize_export_preset(preset_key)
        index = self.export_preset_combo.findData(normalized)
        if index < 0:
            return
        self.export_preset_combo.blockSignals(True)
        self.export_preset_combo.setCurrentIndex(index)
        self.export_preset_combo.blockSignals(False)
        self._apply_export_preset_values(normalized)
        if emit_signal:
            self.export_preset_changed.emit(normalized)

    def set_auto_crop_on_shrink(self, enabled: bool) -> None:
        """
        Enables or disables automatic canvas crop when content shrinks.

        Args:
            enabled: True to crop unused margins automatically.

        Returns:
            None
        """

        self.canvas.set_auto_crop_on_shrink(enabled)

    def set_resize_handle_style(self, *, size: float, position: str) -> None:
        """
        Applies resize-overlay handle settings to the editor canvas.

        Args:
            size: Handle edge length in pixels.
            position: One of ``center``, ``inside``, or ``outside``.

        Returns:
            None
        """

        self.canvas.set_resize_handle_style(size=size, position=position)

    def export_preset(self) -> str:
        """
        Returns the currently selected export preset key.

        Returns:
            str: Export preset key.
        """

        data = self.export_preset_combo.currentData()
        if not isinstance(data, str):
            return EXPORT_PRESET_DOCS
        return normalize_export_preset(data)

    def _normalize_batch_profile_key(self, value: str) -> str:
        """
        Normalizes one batch profile key string.

        Args:
            value: Raw key or label text.

        Returns:
            str: Normalized key value.
        """

        normalized = "".join(
            character.lower()
            if character.isalnum() or character == "_"
            else "_"
            for character in value.strip()
        ).strip("_")
        return normalized or "profile"

    def _sanitize_batch_export_profiles(
        self,
        profiles: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        """
        Sanitizes batch export profile entries for runtime use.

        Args:
            profiles: Raw profile list.

        Returns:
            list[dict[str, Any]]: Validated profile list.
        """

        sanitized: list[dict[str, Any]] = []
        seen_keys: set[str] = set()
        for index, profile in enumerate(profiles):
            if not isinstance(profile, dict):
                continue
            key = self._normalize_batch_profile_key(str(profile.get("key", "")))
            if key in seen_keys:
                continue
            label = str(profile.get("label", "")).strip() or f"Profile {index + 1}"
            formats = [
                str(value).strip().lower()
                for value in list(profile.get("formats", []))
                if str(value).strip().lower() in {"png", "jpg", "pdf", "svg"}
            ]
            if not formats:
                formats = ["png"]
            sanitized.append(
                {
                    "key": key,
                    "label": label,
                    "formats": formats,
                    "jpg_quality": max(1, min(100, int(profile.get("jpg_quality", 90)))),
                    "pdf_dpi": max(72, min(1200, int(profile.get("pdf_dpi", 300)))),
                }
            )
            seen_keys.add(key)
        if sanitized:
            return sanitized
        return [
            {
                "key": "docs_hq",
                "label": "Docs HQ",
                "formats": ["png", "jpg", "pdf"],
                "jpg_quality": 90,
                "pdf_dpi": 300,
            }
        ]

    def set_batch_export_profiles(
        self,
        profiles: list[dict[str, Any]],
        *,
        selected_key: str = "",
        emit_signal: bool = False,
    ) -> None:
        """
        Sets available batch export profiles and refreshes profile selector.

        Args:
            profiles: Profile definitions.
            selected_key: Preferred selected profile key.
            emit_signal: True to emit profile-changed signal.

        Returns:
            None
        """

        self._batch_export_profiles = self._sanitize_batch_export_profiles(profiles)
        preferred_key = self._normalize_batch_profile_key(selected_key)
        available_keys = {profile["key"] for profile in self._batch_export_profiles}
        if preferred_key not in available_keys:
            preferred_key = self._batch_export_profiles[0]["key"]
        self._batch_export_profile_key = preferred_key
        self.batch_profile_combo.blockSignals(True)
        self.batch_profile_combo.clear()
        for profile in self._batch_export_profiles:
            self.batch_profile_combo.addItem(profile["label"], profile["key"])
        selected_index = self.batch_profile_combo.findData(self._batch_export_profile_key)
        if selected_index >= 0:
            self.batch_profile_combo.setCurrentIndex(selected_index)
        self.batch_profile_combo.blockSignals(False)
        if emit_signal:
            self.batch_export_profiles_changed.emit(
                [dict(profile) for profile in self._batch_export_profiles],
                self._batch_export_profile_key,
            )

    def batch_export_profiles(self) -> list[dict[str, Any]]:
        """
        Returns the current batch export profile list.

        Returns:
            list[dict[str, Any]]: Batch profile definitions.
        """

        return [dict(profile) for profile in self._batch_export_profiles]

    def set_batch_export_last_directory(
        self,
        path: str,
        *,
        emit_signal: bool = False,
    ) -> None:
        """
        Sets the remembered batch export output directory.

        Args:
            path: Directory path.
            emit_signal: True to emit directory-changed signal.

        Returns:
            None
        """

        self._batch_export_last_directory = path.strip()
        if emit_signal:
            self.batch_export_last_directory_changed.emit(self._batch_export_last_directory)

    def batch_export_last_directory(self) -> str:
        """
        Returns the remembered batch export output directory.

        Returns:
            str: Last used directory path.
        """

        return self._batch_export_last_directory

    def _selected_batch_profile_definition(self) -> dict[str, Any]:
        """
        Returns the active batch profile definition.

        Returns:
            dict[str, Any]: Selected batch profile.
        """

        if not self._batch_export_profiles:
            return {
                "key": "docs_hq",
                "label": "Docs HQ",
                "formats": ["png", "jpg", "pdf"],
                "jpg_quality": 90,
                "pdf_dpi": 300,
            }
        for profile in self._batch_export_profiles:
            if profile["key"] == self._batch_export_profile_key:
                return profile
        return self._batch_export_profiles[0]

    def _on_batch_profile_index_changed(self, _index: int) -> None:
        """
        Updates active batch profile from selector changes.

        Args:
            _index: Current profile combo index.

        Returns:
            None
        """

        data = self.batch_profile_combo.currentData()
        if not isinstance(data, str):
            return
        self._batch_export_profile_key = self._normalize_batch_profile_key(data)
        self.batch_export_profiles_changed.emit(
            [dict(profile) for profile in self._batch_export_profiles],
            self._batch_export_profile_key,
        )

    def manage_batch_profiles(self) -> None:
        """
        Opens profile management dialog for renaming and deleting profiles.

        Returns:
            None
        """

        profiles_working = [dict(profile) for profile in self._batch_export_profiles]

        dialog = QDialog(self)
        dialog.setWindowTitle("Manage Batch Export Profiles")
        dialog.setModal(True)
        dialog.resize(420, 300)
        root_layout = QVBoxLayout(dialog)
        root_layout.addWidget(QLabel("Saved profiles:"))

        list_widget = QListWidget(dialog)
        list_widget.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        list_widget.setDefaultDropAction(Qt.DropAction.MoveAction)
        list_widget.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        for profile in profiles_working:
            item = QListWidgetItem(f"{profile['label']} ({profile['key']})")
            item.setData(Qt.ItemDataRole.UserRole, profile["key"])
            list_widget.addItem(item)
        selected_index = 0
        for index, profile in enumerate(profiles_working):
            if profile["key"] == self._batch_export_profile_key:
                selected_index = index
                break
        if list_widget.count() > 0:
            list_widget.setCurrentRow(selected_index)
        root_layout.addWidget(list_widget)

        actions_row = QHBoxLayout()
        rename_button = QPushButton("Rename", dialog)
        duplicate_button = QPushButton("Duplicate", dialog)
        delete_button = QPushButton("Delete", dialog)
        actions_row.addWidget(rename_button)
        actions_row.addWidget(duplicate_button)
        actions_row.addWidget(delete_button)
        actions_row.addStretch(1)
        root_layout.addLayout(actions_row)

        def profile_order_from_list() -> list[str]:
            """Reads the current profile key order from the list widget."""
            order: list[str] = []
            for row in range(list_widget.count()):
                item = list_widget.item(row)
                if item is None:
                    continue
                key = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(key, str) and key.strip():
                    order.append(key.strip())
            return order

        def sync_profiles_from_list() -> None:
            """Reorders working profiles to match the list widget, keeping any not shown."""
            nonlocal profiles_working
            key_order = profile_order_from_list()
            by_key = {
                str(profile["key"]): dict(profile)
                for profile in profiles_working
            }
            reordered: list[dict[str, Any]] = []
            for key in key_order:
                profile = by_key.get(key)
                if profile is not None:
                    reordered.append(profile)
            # Keep any profiles that were not represented in the widget.
            represented = {str(profile["key"]) for profile in reordered}
            for profile in profiles_working:
                key = str(profile["key"])
                if key in represented:
                    continue
                reordered.append(dict(profile))
            profiles_working = reordered

        def index_for_key(profile_key: str) -> int:
            """Finds the working-profile list index for one profile key."""
            for idx, profile in enumerate(profiles_working):
                if str(profile["key"]) == profile_key:
                    return idx
            return -1

        def selected_profile_key() -> str:
            """Returns the profile key of the currently selected list row, if any."""
            item = list_widget.currentItem()
            if item is None:
                return ""
            key = item.data(Qt.ItemDataRole.UserRole)
            if not isinstance(key, str):
                return ""
            return key.strip()

        def selected_profile_index() -> int:
            """Resolves the selected profile's working-list index, syncing order first."""
            key = selected_profile_key()
            if not key:
                return -1
            sync_profiles_from_list()
            return index_for_key(key)

        def refresh_list_labels() -> None:
            """Rewrites each list row's display text from the working profile labels."""
            label_by_key = {
                str(profile["key"]): str(profile["label"])
                for profile in profiles_working
            }
            for row in range(list_widget.count()):
                item = list_widget.item(row)
                if item is None:
                    continue
                key = item.data(Qt.ItemDataRole.UserRole)
                if not isinstance(key, str):
                    continue
                label = label_by_key.get(key.strip(), key.strip())
                item.setText(f"{label} ({key.strip()})")

        def unique_profile_key(base_value: str) -> str:
            """Generates a profile key from base_value, appending a suffix on collision."""
            seed = self._normalize_batch_profile_key(base_value)
            existing = {
                str(profile["key"])
                for profile in profiles_working
            }
            if seed not in existing:
                return seed
            counter = 2
            while f"{seed}_{counter}" in existing:
                counter += 1
            return f"{seed}_{counter}"

        def rename_selected_profile() -> None:
            """Prompts for and applies a new label for the selected profile."""
            index = selected_profile_index()
            if index < 0:
                return
            current_profile = profiles_working[index]
            next_label, accepted = QInputDialog.getText(
                dialog,
                "Rename Profile",
                "Profile name:",
                QLineEdit.EchoMode.Normal,
                str(current_profile["label"]),
            )
            if not accepted:
                return
            cleaned_label = next_label.strip()
            if not cleaned_label:
                return
            current_profile["label"] = cleaned_label
            refresh_list_labels()

        def duplicate_selected_profile() -> None:
            """Prompts for a name and appends a copy of the selected profile."""
            index = selected_profile_index()
            if index < 0:
                return
            source_profile = dict(profiles_working[index])
            suggested_name = f"{source_profile['label']} Copy"
            profile_name, accepted = QInputDialog.getText(
                dialog,
                "Duplicate Profile",
                "New profile name:",
                QLineEdit.EchoMode.Normal,
                suggested_name,
            )
            if not accepted:
                return
            cleaned_name = profile_name.strip() or suggested_name
            new_key = unique_profile_key(cleaned_name)
            duplicated = {
                "key": new_key,
                "label": cleaned_name,
                "formats": list(source_profile.get("formats", ["png"])),
                "jpg_quality": int(source_profile.get("jpg_quality", 90)),
                "pdf_dpi": int(source_profile.get("pdf_dpi", 300)),
            }
            profiles_working.append(duplicated)
            item = QListWidgetItem(f"{duplicated['label']} ({duplicated['key']})")
            item.setData(Qt.ItemDataRole.UserRole, duplicated["key"])
            list_widget.addItem(item)
            list_widget.setCurrentRow(list_widget.count() - 1)

        def delete_selected_profile() -> None:
            """Confirms and removes the selected profile, unless it is the last one."""
            index = selected_profile_index()
            if index < 0:
                return
            if len(profiles_working) <= 1:
                QMessageBox.warning(
                    dialog,
                    APP_NAME,
                    "At least one profile must remain.",
                )
                return
            profile = profiles_working[index]
            answer = QMessageBox.question(
                dialog,
                "Delete Profile",
                f"Delete profile '{profile['label']}'?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            profiles_working.pop(index)
            row = list_widget.currentRow()
            if row >= 0:
                list_widget.takeItem(row)
            if list_widget.count() > 0:
                list_widget.setCurrentRow(max(0, min(row, list_widget.count() - 1)))

        rename_button.clicked.connect(rename_selected_profile)
        duplicate_button.clicked.connect(duplicate_selected_profile)
        delete_button.clicked.connect(delete_selected_profile)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=dialog,
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        root_layout.addWidget(buttons)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        sync_profiles_from_list()
        selected_row = list_widget.currentRow()
        selected_key = self._batch_export_profile_key
        if 0 <= selected_row < list_widget.count():
            item = list_widget.item(selected_row)
            if item is not None:
                key = item.data(Qt.ItemDataRole.UserRole)
                if isinstance(key, str) and key.strip():
                    selected_key = key.strip()
        self.set_batch_export_profiles(
            profiles_working,
            selected_key=selected_key,
            emit_signal=True,
        )

    def export_batch_with_dialog(self) -> None:
        """
        Opens a dialog to export the current tab in multiple formats.

        Returns:
            None
        """

        start_dir = self._batch_export_last_directory
        if not start_dir and self._current_project_path:
            start_dir = str(Path(self._current_project_path).resolve().parent)
        directory_path = QFileDialog.getExistingDirectory(
            self,
            "Select Batch Export Folder",
            start_dir,
        )
        if not directory_path:
            return
        self.set_batch_export_last_directory(directory_path, emit_signal=True)

        default_base = "snappix-export"
        if self._current_project_path:
            default_base = Path(self._current_project_path).stem

        base_name, accepted = QInputDialog.getText(
            self,
            "Batch Export",
            "Base file name:",
            QLineEdit.EchoMode.Normal,
            default_base,
        )
        if not accepted:
            return

        export_options = self._ask_batch_export_options(
            current_profile=self._selected_batch_profile_definition(),
            profiles=self.batch_export_profiles(),
        )
        if export_options is None:
            return
        include_png = bool(export_options["include_png"])
        include_jpg = bool(export_options["include_jpg"])
        include_pdf = bool(export_options["include_pdf"])
        include_svg = bool(export_options["include_svg"])
        self._jpeg_quality = int(export_options["jpg_quality"])
        self._pdf_dpi = int(export_options["pdf_dpi"])
        selected_profile_key = str(export_options["selected_profile_key"])
        custom_profile_name = str(export_options["save_profile_name"]).strip()
        self._batch_export_profile_key = self._normalize_batch_profile_key(selected_profile_key)
        if custom_profile_name:
            custom_key = self._normalize_batch_profile_key(custom_profile_name)
            updated_profile = {
                "key": custom_key,
                "label": custom_profile_name,
                "formats": [
                    fmt
                    for fmt, enabled in (
                        ("png", include_png),
                        ("jpg", include_jpg),
                        ("pdf", include_pdf),
                        ("svg", include_svg),
                    )
                    if enabled
                ],
                "jpg_quality": self._jpeg_quality,
                "pdf_dpi": self._pdf_dpi,
            }
            merged = [profile for profile in self._batch_export_profiles if profile["key"] != custom_key]
            merged.append(updated_profile)
            self.set_batch_export_profiles(
                merged,
                selected_key=custom_key,
                emit_signal=True,
            )
        else:
            self.set_batch_export_profiles(
                self._batch_export_profiles,
                selected_key=self._batch_export_profile_key,
                emit_signal=True,
            )

        normalized_base = base_name.strip() or default_base
        target_root = Path(directory_path)
        pixmap_png = self._export_output_pixmap(for_jpeg=False)
        pixmap_jpg = self._export_output_pixmap(for_jpeg=True)
        if pixmap_png.isNull():
            QMessageBox.warning(self, APP_NAME, "Could not render image for batch export.")
            return

        queue: list[tuple[str, Path]] = []
        if include_png:
            queue.append(("png", target_root / f"{normalized_base}.png"))
        if include_jpg:
            queue.append(("jpg", target_root / f"{normalized_base}.jpg"))
        if include_pdf:
            queue.append(("pdf", target_root / f"{normalized_base}.pdf"))
        if include_svg:
            queue.append(("svg", target_root / f"{normalized_base}.svg"))

        progress = QProgressDialog(
            "Starting batch export...",
            "Cancel",
            0,
            len(queue),
            self,
        )
        progress.setWindowTitle("Batch Export")
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.setValue(0)

        saved_targets: list[str] = []
        for index, (fmt, target) in enumerate(queue, start=1):
            progress.setLabelText(f"Exporting {fmt.upper()} ({index}/{len(queue)})...")
            QApplication.processEvents()
            if progress.wasCanceled():
                break
            if fmt == "png":
                if pixmap_png.save(str(target), "PNG"):
                    saved_targets.append(str(target))
            elif fmt == "jpg":
                if pixmap_jpg.save(str(target), "JPG", max(1, min(100, self._jpeg_quality))):
                    saved_targets.append(str(target))
            elif fmt == "svg":
                if self._write_svg_to_path(str(target)):
                    saved_targets.append(str(target))
            else:
                self._write_pdf_to_path(str(target), max(72, min(1200, self._pdf_dpi)))
                if target.is_file():
                    saved_targets.append(str(target))
            progress.setValue(index)
            QApplication.processEvents()

        progress.close()

        if not saved_targets:
            if progress.wasCanceled():
                self.statusBar().showMessage("Batch export cancelled.", 2500)
            else:
                QMessageBox.warning(self, APP_NAME, "Batch export failed.")
            return
        self.statusBar().showMessage(
            f"Batch export complete ({len(saved_targets)} files)",
            3500,
        )

    def _ask_batch_export_options(
        self,
        current_profile: dict[str, Any],
        profiles: list[dict[str, Any]],
    ) -> dict[str, Any] | None:
        """
        Prompts for target formats and profile settings used by batch export.

        Args:
            current_profile: Currently selected profile definition.
            profiles: Available saved profiles.

        Returns:
            dict[str, Any] | None: Selected batch export settings.
        """

        dialog = QDialog(self)
        dialog.setWindowTitle("Batch Export Formats")
        dialog.setModal(True)
        layout = QVBoxLayout(dialog)
        profile_combo = QComboBox()
        for profile in profiles:
            profile_combo.addItem(str(profile["label"]), str(profile["key"]))
        selected_index = profile_combo.findData(str(current_profile["key"]))
        if selected_index >= 0:
            profile_combo.setCurrentIndex(selected_index)
        layout.addWidget(QLabel("Profile"))
        layout.addWidget(profile_combo)

        layout.addWidget(QLabel("Choose formats to export:"))
        png_check = QCheckBox("PNG")
        png_check.setChecked("png" in list(current_profile.get("formats", [])))
        jpg_check = QCheckBox("JPEG")
        jpg_check.setChecked("jpg" in list(current_profile.get("formats", [])))
        pdf_check = QCheckBox("PDF")
        pdf_check.setChecked("pdf" in list(current_profile.get("formats", [])))
        svg_check = QCheckBox("SVG")
        svg_check.setChecked("svg" in list(current_profile.get("formats", [])))
        layout.addWidget(png_check)
        layout.addWidget(jpg_check)
        layout.addWidget(pdf_check)
        layout.addWidget(svg_check)

        quality_row = QHBoxLayout()
        quality_row.setSpacing(6)
        quality_row.addWidget(QLabel("JPG"))
        jpg_quality_spin = QSpinBox()
        jpg_quality_spin.setRange(1, 100)
        jpg_quality_spin.setValue(int(current_profile.get("jpg_quality", self._jpeg_quality)))
        quality_row.addWidget(jpg_quality_spin)
        quality_row.addWidget(QLabel("PDF DPI"))
        pdf_dpi_spin = QSpinBox()
        pdf_dpi_spin.setRange(72, 1200)
        pdf_dpi_spin.setValue(int(current_profile.get("pdf_dpi", self._pdf_dpi)))
        quality_row.addWidget(pdf_dpi_spin)
        quality_row.addStretch(1)
        layout.addLayout(quality_row)

        save_profile_name_edit = QLineEdit()
        save_profile_name_edit.setPlaceholderText("Optional: save current options as profile name")
        layout.addWidget(save_profile_name_edit)

        profile_map = {
            str(profile["key"]): dict(profile)
            for profile in profiles
        }

        def on_profile_changed() -> None:
            """Syncs the format checkboxes to the newly selected profile."""
            selected_key = str(profile_combo.currentData() or "")
            selected_profile = profile_map.get(selected_key)
            if selected_profile is None:
                return
            selected_formats = list(selected_profile.get("formats", []))
            png_check.setChecked("png" in selected_formats)
            jpg_check.setChecked("jpg" in selected_formats)
            pdf_check.setChecked("pdf" in selected_formats)
            svg_check.setChecked("svg" in selected_formats)
            jpg_quality_spin.setValue(int(selected_profile.get("jpg_quality", 90)))
            pdf_dpi_spin.setValue(int(selected_profile.get("pdf_dpi", 300)))

        profile_combo.currentIndexChanged.connect(lambda _index: on_profile_changed())

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=dialog,
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        include_png = bool(png_check.isChecked())
        include_jpg = bool(jpg_check.isChecked())
        include_pdf = bool(pdf_check.isChecked())
        include_svg = bool(svg_check.isChecked())
        if not any((include_png, include_jpg, include_pdf, include_svg)):
            QMessageBox.warning(self, APP_NAME, "Select at least one format.")
            return None
        selected_profile_key = str(profile_combo.currentData() or current_profile["key"])
        return {
            "include_png": include_png,
            "include_jpg": include_jpg,
            "include_pdf": include_pdf,
            "include_svg": include_svg,
            "jpg_quality": int(jpg_quality_spin.value()),
            "pdf_dpi": int(pdf_dpi_spin.value()),
            "selected_profile_key": self._normalize_batch_profile_key(selected_profile_key),
            "save_profile_name": save_profile_name_edit.text(),
        }

    def print_image(self) -> None:
        """
        Opens the print preview with the composited image on a sheet of paper.

        Returns:
            None
        """

        from src.print_preview_dialog import PrintPreviewDialog

        pixmap = self._export_output_pixmap(for_jpeg=False)
        PrintPreviewDialog(pixmap, self).exec()

    def copy_current_image_to_clipboard(self) -> None:
        """
        Copies selected annotations or the full drawing area to the clipboard.

        Returns:
            None
        """

        if self.canvas.has_selected_annotations():
            self.copy_selected_annotations_to_clipboard()
            return

        # A pixel selection is the most specific intent the user can express:
        # they marked a region and asked for it, not for the whole tab.
        if self.canvas.has_pixel_selection():
            if self.copy_pixel_selection_to_clipboard():
                return

        mime_data = self._build_canvas_clipboard_mime_data()
        QGuiApplication.clipboard().setMimeData(mime_data)
        self._show_drawing_area_copied_feedback()

    def select_entire_drawing_area(self) -> None:
        """
        Marks the whole drawing area as a pixel selection.

        With Copy now honouring a marked region, this is what restores "copy the
        whole tab": select all, copy, paste -- the same three keys everywhere
        else uses.

        Returns:
            None
        """

        if self.canvas.select_entire_document():
            rect = self.canvas.document_rect().toRect()
            self.statusBar().showMessage(
                f"Selected the whole drawing area {rect.width()}x{rect.height()}px", 4000
            )

    def copy_pixel_selection_to_clipboard(self) -> bool:
        """
        Copies the marked region as a plain image.

        Put on the clipboard as an image rather than a Snappix payload, so the
        cutout pastes into other tabs, into a new tab, and into other
        applications alike.

        Returns:
            bool: True when a cutout was copied.
        """

        cutout = self.canvas.copy_pixel_selection_pixmap()
        if cutout.isNull():
            return False
        bounds = self.canvas.pixel_selection_path().boundingRect()
        QGuiApplication.clipboard().setPixmap(cutout)
        self.canvas.flash_copy_feedback(bounds)
        self.statusBar().showMessage(
            f"Copied selection {cutout.width()}x{cutout.height()}px", 4000
        )
        return True

    def copy_selected_annotations_to_clipboard(self) -> bool:
        """
        Copies currently selected annotations for cross-tab paste.

        Returns:
            bool: True when a selection payload was copied.
        """

        annotations = self.canvas.collect_selected_annotations()
        if not annotations:
            return False

        payload = {
            "kind": "annotations",
            "annotations": [annotation.to_dict() for annotation in annotations],
        }
        mime_data = QMimeData()
        set_json_clipboard_data(mime_data, _ANNOTATIONS_CLIPBOARD_MIME, payload)
        # Keep canvas MIME compatibility for older paste paths when useful.
        set_json_clipboard_data(
            mime_data,
            _CANVAS_CLIPBOARD_MIME,
            {
                "kind": "annotations",
                "screenshot_png_base64": "",
                "annotations": payload["annotations"],
            },
        )
        # Also publish a plain picture so the copied object can be pasted into
        # any other application. Snappix's own paste reads the JSON formats
        # first, so in-app fidelity is unaffected.
        selection_image = self.canvas.render_selection_image()
        if selection_image is not None and not selection_image.isNull():
            mime_data.setImageData(selection_image)
            attach_image_file(
                mime_data,
                QPixmap.fromImage(selection_image),
                f"{self._clipboard_file_name()}-selection",
            )
        QGuiApplication.clipboard().setMimeData(mime_data)

        bounds = self.canvas.selected_annotations_bounds()
        self.canvas.flash_copy_feedback(bounds)
        count = len(annotations)
        label = "annotation" if count == 1 else "annotations"
        self.statusBar().showMessage(f"Copied {count} {label}", 3500)
        return True

    def copy_drawing_area_to_clipboard(self) -> None:
        """
        Copies the full editable drawing area to clipboard for cross-tab paste.

        Returns:
            None
        """

        mime_data = self._build_canvas_clipboard_mime_data()
        QGuiApplication.clipboard().setMimeData(mime_data)
        self._show_drawing_area_copied_feedback()

    def _show_drawing_area_copied_feedback(self) -> None:
        """
        Shows canvas and status-bar feedback after copying the drawing area.

        Returns:
            None
        """

        self.canvas.flash_copy_feedback()
        document = self.canvas.document_rect()
        width = max(1, int(round(document.width())))
        height = max(1, int(round(document.height())))
        annotation_count = len(self.canvas.collect_annotations())
        annotation_label = "annotation" if annotation_count == 1 else "annotations"
        self.statusBar().showMessage(
            f"Drawing area copied ({width}×{height}, {annotation_count} {annotation_label})",
            3500,
        )

    def _build_canvas_clipboard_mime_data(self) -> QMimeData:
        """
        Builds clipboard payload containing Snappix canvas and image data.

        Returns:
            QMimeData: Clipboard object with custom and image formats.
        """

        payload = {
            "kind": "canvas",
            "screenshot_png_base64": pixmap_to_base64_png(self.canvas.screenshot()),
            "annotations": [
                annotation.to_dict()
                for annotation in self.canvas.collect_annotations()
            ],
        }
        composited = self.canvas.export_composited_pixmap()
        image_bytes = QByteArray()
        buffer = QBuffer(image_bytes)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        composited.save(buffer, "PNG")
        buffer.close()

        mime_data = QMimeData()
        set_json_clipboard_data(mime_data, _CANVAS_CLIPBOARD_MIME, payload)
        mime_data.setData("image/png", bytes(image_bytes))
        mime_data.setImageData(composited.toImage())
        # A file reference as well, so the result can be pasted into a file
        # manager or attached to a mail -- both read text/uri-list, not image data.
        attach_image_file(mime_data, composited, self._clipboard_file_name())
        return mime_data

    def _drag_out_payload(self) -> tuple[QPixmap, str]:
        """
        Returns the image and file name for a drag-out operation.

        Returns:
            tuple[QPixmap, str]: Composited image and preferred file name.
        """

        return self.canvas.export_composited_pixmap(), self._clipboard_file_name()

    def _clipboard_file_name(self) -> str:
        """
        Returns the file name used when handing the image out as a file.

        Returns:
            str: File name without directory.
        """

        if self._current_project_path:
            return Path(self._current_project_path).stem
        title = self.windowTitle().split(" - ")[0].strip()
        return title or "snappix"

    def paste_selected_annotations_from_clipboard(self) -> bool:
        """
        Pastes copied annotation selection into this tab.

        Returns:
            bool: True when a selection payload was pasted.
        """

        clipboard = QGuiApplication.clipboard()
        mime_data = clipboard.mimeData()
        if mime_data is None:
            return False

        annotations_data: list[Any] | None = None
        if mime_data.hasFormat(_ANNOTATIONS_CLIPBOARD_MIME):
            payload = get_json_clipboard_data(mime_data, _ANNOTATIONS_CLIPBOARD_MIME)
            if payload is None:
                return False
            candidate = payload.get("annotations")
            if isinstance(candidate, list):
                annotations_data = candidate
        elif mime_data.hasFormat(_CANVAS_CLIPBOARD_MIME):
            payload = get_json_clipboard_data(mime_data, _CANVAS_CLIPBOARD_MIME)
            if payload is None:
                return False
            if str(payload.get("kind") or "") != "annotations":
                return False
            candidate = payload.get("annotations")
            if isinstance(candidate, list):
                annotations_data = candidate

        if not isinstance(annotations_data, list):
            return False

        annotations = [
            AnnotationModel.from_dict(item)
            for item in annotations_data
            if isinstance(item, dict)
        ]
        if not annotations:
            return False
        if not self.canvas.merge_annotations_payload(annotations):
            return False
        self._refresh_layer_panel()
        count = len(annotations)
        label = "annotation" if count == 1 else "annotations"
        self.statusBar().showMessage(f"Pasted {count} {label}", 2500)
        return True

    def paste_drawing_area_from_clipboard(self) -> bool:
        """
        Pastes a copied drawing area from another tab into this tab.

        Returns:
            bool: True when a drawing area payload was pasted.
        """

        clipboard = QGuiApplication.clipboard()
        mime_data = clipboard.mimeData()
        payload = get_json_clipboard_data(mime_data, _CANVAS_CLIPBOARD_MIME)
        if payload is None:
            return False
        if str(payload.get("kind") or "canvas") == "annotations":
            return False
        screenshot_data = payload.get("screenshot_png_base64")
        annotations_data = payload.get("annotations")
        if not isinstance(screenshot_data, str) or not isinstance(annotations_data, list):
            return False
        if not screenshot_data:
            return False
        annotations = [
            AnnotationModel.from_dict(item)
            for item in annotations_data
            if isinstance(item, dict)
        ]
        source_screenshot = base64_png_to_pixmap(screenshot_data)
        if source_screenshot.isNull():
            return False
        if not self.canvas.merge_canvas_payload(source_screenshot, annotations):
            return False
        self._refresh_layer_panel()
        self.statusBar().showMessage(
            f"Drawing area pasted ({len(annotations)} annotations)",
            2500,
        )
        return True

    def paste_from_clipboard(self) -> None:
        """
        Pastes clipboard content, preferring Snappix selection then drawing area.

        Returns:
            None
        """

        if self.paste_selected_annotations_from_clipboard():
            return
        if self.paste_drawing_area_from_clipboard():
            return
        self.canvas.paste_from_clipboard()

    def _check_for_updates(self) -> None:
        """
        Opens the update check from the Help menu.

        Returns:
            None
        """

        from src.update_dialog import check_for_updates

        check_for_updates(self)

    def pin_to_screen(self) -> "object | None":
        """
        Opens the current image in a floating always-on-top window.

        Returns:
            PinWindow | None: Created window, or None when there is no image.
        """

        from src.pin_window import PinWindow

        pixmap = self.canvas.export_composited_pixmap()
        if pixmap.isNull():
            return None
        window = PinWindow(pixmap)
        # Held by the editor tab: a frameless tool window with no parent is
        # otherwise garbage-collected the moment this method returns.
        self._pinned_windows.append(window)
        window.closed.connect(lambda: self._forget_pinned_window(window))
        window.show()
        window.raise_()
        window.activateWindow()
        self.statusBar().showMessage("Pinned to screen - Esc closes it", 4000)
        return window

    def _forget_pinned_window(self, window) -> None:
        """
        Drops a closed pin window from the keep-alive list.

        Args:
            window: Window that was closed.

        Returns:
            None
        """

        if window in self._pinned_windows:
            self._pinned_windows.remove(window)

    def change_image_size(self) -> None:
        """
        Asks for a new document size and applies it to image and annotations.

        Returns:
            None
        """

        from src.image_size_dialog import ImageSizeDialog

        screenshot = self.canvas.screenshot()
        if screenshot.isNull():
            return
        dialog = ImageSizeDialog(screenshot.width(), screenshot.height(), self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        width, height = dialog.selected_size()
        if self.canvas.scale_document(width, height):
            self.statusBar().showMessage(f"Image resized to {width} x {height} px")

    def show_about(self) -> None:
        """
        Displays About dialog information with clickable website links.

        Returns:
            None
        """

        show_about_dialog(self)

    def show_manual(self) -> None:
        """
        Displays a short manual and the currently configured shortcuts.

        Returns:
            None
        """

        show_manual_dialog(
            self,
            EDITOR_MANUAL_INTRO,
            self._editor_shortcut_overrides,
        )

    def show_tools_reference(self) -> None:
        """
        Displays the tools reference table with icons and explanations.

        Returns:
            None
        """

        dialog = ToolReferenceDialog(self, self._build_tool_icon)
        dialog.exec()

    def _update_window_title(self) -> None:
        """
        Updates title with current project file name.

        Returns:
            None
        """

        if not self._current_project_path:
            self.setWindowTitle(f"{APP_NAME} Editor")
            return
        self.setWindowTitle(f"{APP_NAME} Editor - {self._current_project_path}")

    def timerEvent(self, event) -> None:
        """
        Runs periodic auto-save every 30 seconds.

        Args:
            event: Timer event from Qt.

        Returns:
            None
        """

        if event.timerId() != self._autosave_timer:
            super().timerEvent(event)
            return

        if not self._recovery_dirty:
            return
        self.flush_recovery_snapshot()
        self._recovery_dirty = False

    def mark_recovery_dirty(self) -> None:
        """
        Marks the tab as having unsaved recovery changes for periodic auto-save.

        Returns:
            None
        """

        self._recovery_dirty = True

    def flush_initial_recovery_snapshot(self) -> None:
        """
        Writes the first recovery snapshot immediately after tab creation.

        Returns:
            None
        """

        self.flush_recovery_snapshot()
        self._recovery_dirty = False

    def recovery_encoding_pending(self) -> bool:
        """
        Reports whether a recovery snapshot would have to wait for the image.

        Returns:
            bool: True while the screenshot is still being encoded.
        """

        return not encoded_png(self.canvas.screenshot()).done()

    def flush_recovery_snapshot(self) -> None:
        """
        Persists the current tab state to its recovery project file.

        Returns:
            None
        """

        if not self._recovery_path:
            return
        if getattr(self, "_autosave_flushing", False):
            return

        from shiboken6 import isValid

        if not isValid(self):
            return
        canvas = getattr(self, "canvas", None)
        if canvas is None or not isValid(canvas):
            return

        from src.session_recovery import ensure_tab_recovery_path

        self._autosave_flushing = True
        try:
            self._recovery_path = ensure_tab_recovery_path(self._recovery_path)

            model = build_project_model(
                screenshot=self.canvas.screenshot(),
                annotation_models=self.canvas.collect_annotations(),
            )
            try:
                save_project(self._recovery_path, model)
            except OSError:
                return

            if self._current_project_path and self._current_project_path != self._recovery_path:
                try:
                    save_project(self._current_project_path, model)
                except OSError:
                    return
        except RuntimeError:
            # Shiboken raises when underlying Qt objects were already deleted.
            return
        finally:
            self._autosave_flushing = False

    def set_minimize_to_tray_on_close(self, enabled: bool) -> None:
        """
        Enables or disables close-to-tray behavior.

        Args:
            enabled: True to hide on close, False to close normally.

        Returns:
            None
        """

        self._minimize_to_tray_on_close = enabled

    def has_drawn_annotations(self) -> bool:
        """
        Indicates whether this tab currently contains annotations.

        Returns:
            bool: True when at least one annotation exists.
        """

        return len(self.canvas.collect_annotations()) > 0

    def confirm_close_if_needed(self) -> bool:
        """
        Requests close confirmation when this tab has drawn annotations.

        Returns:
            bool: True when tab may be closed.
        """

        if not self.has_drawn_annotations():
            return True
        from src.close_tab_dialog import confirm_close_tab

        return confirm_close_tab(self, "This tab contains annotations. Close it anyway?")

    def closeEvent(self, event) -> None:
        """
        Handles close button behavior for tray minimization.

        Args:
            event: Qt close event.

        Returns:
            None
        """

        if self._minimize_to_tray_on_close:
            self.close_requested.emit()
            event.ignore()
            return
        if not self.confirm_close_if_needed():
            event.ignore()
            return
        autosave_timer = getattr(self, "_autosave_timer", 0)
        if autosave_timer:
            self.killTimer(autosave_timer)
            self._autosave_timer = 0
        super().closeEvent(event)


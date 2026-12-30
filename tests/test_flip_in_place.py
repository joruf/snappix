"""
Regression guards: flipping and skewing keep a shape where it is.
"""

from __future__ import annotations

import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QApplication

from src.annotation_items import ITEM_ROLE_TYPE
from src.editor_canvas import EditorCanvas
from src.models import AnnotationModel
from src.storage import pixmap_to_base64_png

_app = QApplication.instance() or QApplication(sys.argv)


def _model(kind: str, **payload) -> AnnotationModel:
    """Builds one annotation well inside a 300 x 200 picture."""
    return AnnotationModel(
        annotation_type=kind,
        x=100.0,
        y=60.0,
        width=60.0,
        height=30.0,
        stroke_rgba=[255, 0, 0, 255],
        fill_rgba=[0, 0, 0, 0],
        stroke_width=2.0,
        text="Hello" if kind == "text" else "",
        payload=payload,
    )


def _image_payload() -> dict[str, str]:
    """Returns the payload of a small inserted picture."""
    pixmap = QPixmap(8, 4)
    pixmap.fill(QColor("blue"))
    return {"image_png_base64": pixmap_to_base64_png(pixmap)}


class FlipInPlaceTests(unittest.TestCase):
    """Mirroring never moves a shape, neither live nor after reloading."""

    KINDS = ("rect", "ellipse", "triangle", "line", "arrow", "text", "step", "image")

    def setUp(self) -> None:
        """Creates an empty picture."""
        self.canvas = EditorCanvas()
        self.addCleanup(self.canvas.deleteLater)
        picture = QPixmap(300, 200)
        picture.fill(QColor("white"))
        self.canvas.set_screenshot(picture)

    def _load(self, kind: str, **payload):
        """Loads one annotation the way a saved document would, then returns it."""
        if kind == "image":
            payload = {**_image_payload(), **payload}
        self.canvas.clear_annotations()
        self.canvas.load_annotations([_model(kind, **payload)])
        self._reload()
        return self._item(kind)

    def _reload(self) -> None:
        """Serializes and rebuilds, as undo, restart and project files do."""
        models = self.canvas.collect_annotations()
        self.canvas.clear_annotations()
        self.canvas.load_annotations(models)

    def _item(self, kind: str):
        """Returns the first item of one kind."""
        for item in self.canvas.scene().items():
            if item.data(ITEM_ROLE_TYPE) == kind:
                return item
        self.fail(f"no {kind} item")

    def _area(self, kind: str) -> QRectF:
        """Returns the scene area of one item."""
        return self._item(kind).sceneBoundingRect()

    def _assert_same(self, actual: QRectF, expected: QRectF, label: str) -> None:
        """Compares two areas with pixel tolerance."""
        for got, wanted in zip(actual.getRect(), expected.getRect()):
            self.assertAlmostEqual(got, wanted, delta=1.5, msg=f"{label}: {actual} != {expected}")

    def test_live_flip_and_reload_keep_the_place(self) -> None:
        """Flip H and Flip V leave every kind of shape where it was."""
        for kind in self.KINDS:
            for direction in ("horizontal", "vertical"):
                with self.subTest(kind=kind, direction=direction):
                    item = self._load(kind)
                    before = self._area(kind)
                    item.setSelected(True)
                    self.assertTrue(self.canvas.flip_selected(**{direction: True}))
                    self._assert_same(self._area(kind), before, "live")
                    self._reload()
                    self._assert_same(self._area(kind), before, "reloaded")

    def test_stored_mirror_and_skew_load_in_place(self) -> None:
        """Documents with mirrored or skewed shapes open where they were drawn."""
        for payload in ({"mirror_h": True}, {"mirror_v": True}):
            with self.subTest(payload=payload):
                self._load("rect")
                plain = self._area("rect")
                self._load("rect", **payload)
                self._assert_same(self._area("rect"), plain, "mirrored")
        self._load("rect")
        center = self._area("rect").center()
        self._load("rect", skew_x=20.0)
        self.assertAlmostEqual(self._area("rect").center().x(), center.x(), delta=1.0)

    def test_resizing_a_flipped_rect_lands_on_the_new_area(self) -> None:
        """Dragging the handles of a flipped shape does not make it jump."""
        item = self._load("rect", mirror_h=True)
        old = item.mapRectToScene(item.rect())
        new = QRectF(40.0, 30.0, 120.0, 80.0)

        self.canvas._resize_target_to_rect(item, old, new)

        self._assert_same(item.mapRectToScene(item.rect()), new, "resized")

    def test_resizing_a_flipped_line_applies_the_flip_once(self) -> None:
        """The dragged end points are taken as they are on screen."""
        item = self._load("arrow", mirror_h=True)
        start = item.mapToScene(item.line().p1())
        area = QRectF(100.0, 60.0, 60.0, 30.0)

        self.canvas._resize_target_to_rect(item, area, area)

        self.assertEqual(item.mapToScene(item.line().p1()), start)

    def test_transformed_point_shapes_survive_a_reload(self) -> None:
        """Polylines are not rotated or mirrored a second time."""
        points = [[100, 60], [160, 70], [170, 100]]
        for change in ({"rotate_delta": 30.0}, {"mirror_h": True}):
            with self.subTest(change=change):
                item = self._load("polyline", points=points)
                item.setSelected(True)
                self.assertTrue(self.canvas.transform_selected(**change))
                item = self._item("polyline")
                before = [item.mapToScene(point) for point in item.points()]
                self._reload()
                item = self._item("polyline")
                after = [item.mapToScene(point) for point in item.points()]
                for got, wanted in zip(after, before):
                    self.assertLess((got - wanted).manhattanLength(), 0.5)

    def test_old_files_with_rotation_keys_on_points_load_unchanged(self) -> None:
        """Earlier files stored turned points plus the angle; the points count."""
        self.canvas.load_annotations([_model("polyline", points=[[100, 60], [160, 70]], rotation=30.0)])
        item = self._item("polyline")

        self.assertEqual(
            [item.mapToScene(point) for point in item.points()],
            [QPointF(100, 60), QPointF(160, 70)],
        )


if __name__ == "__main__":
    unittest.main()

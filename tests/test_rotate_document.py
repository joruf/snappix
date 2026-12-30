"""
Regression guards for rotating the whole picture.
"""

from __future__ import annotations

import os
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import QApplication

from src.annotation_items import ITEM_ROLE_TYPE
from src.editor_canvas import EditorCanvas
from src.models import AnnotationModel

_app = QApplication.instance() or QApplication(sys.argv)


def _annotation(kind: str, **payload) -> AnnotationModel:
    """Builds one annotation inside a 200 x 100 picture."""
    return AnnotationModel(
        annotation_type=kind,
        x=20.0,
        y=10.0,
        width=60.0,
        height=30.0,
        stroke_rgba=[255, 0, 0, 255],
        fill_rgba=[0, 0, 0, 0],
        stroke_width=2.0,
        payload=payload,
    )


class RotateDocumentTests(unittest.TestCase):
    """Rotation turns pixels and drawings together."""

    def setUp(self) -> None:
        """Creates a 200 x 100 picture with a marker in the top left corner."""
        image = QImage(200, 100, QImage.Format.Format_ARGB32)
        image.fill(QColor("white"))
        for x in range(10):
            for y in range(10):
                image.setPixelColor(x, y, QColor("black"))
        self.canvas = EditorCanvas()
        self.addCleanup(self.canvas.deleteLater)
        self.canvas.set_screenshot(QPixmap.fromImage(image))

    def _scene_rect(self, kind: str) -> QRectF:
        """Returns the scene area of the first item of one kind, without pen or halo."""
        for item in self.canvas.scene().items():
            if item.data(ITEM_ROLE_TYPE) == kind:
                inner = item.rect() if hasattr(item, "rect") else item.boundingRect()
                return item.mapRectToScene(inner)
        self.fail(f"no {kind} item")

    def _assert_rect(self, rect: QRectF, x: float, y: float, width: float, height: float) -> None:
        """Compares two rectangles with pixel tolerance."""
        for actual, expected in zip(
            (rect.x(), rect.y(), rect.width(), rect.height()), (x, y, width, height)
        ):
            self.assertAlmostEqual(actual, expected, delta=0.6)

    def test_right_turns_pixels_clockwise(self) -> None:
        """The top left corner ends up top right."""
        self.assertTrue(self.canvas.rotate_document(clockwise=True))
        image = self.canvas.screenshot().toImage()
        self.assertEqual((image.width(), image.height()), (100, 200))
        self.assertEqual(image.pixelColor(95, 4), QColor("black"))

    def test_left_turns_pixels_counter_clockwise(self) -> None:
        """The top left corner ends up bottom left."""
        self.canvas.rotate_document(clockwise=False)
        image = self.canvas.screenshot().toImage()
        self.assertEqual(image.pixelColor(4, 195), QColor("black"))

    def test_shapes_follow_the_picture_and_survive_a_reload(self) -> None:
        """A rectangle keeps its place on the picture, also after serializing."""
        self.canvas.load_annotations([_annotation("rect")])
        self.canvas.rotate_document(clockwise=True)
        self._assert_rect(self._scene_rect("rect"), 60.0, 20.0, 30.0, 60.0)
        models = self.canvas.collect_annotations()
        self.canvas.clear_annotations()
        self.canvas.load_annotations(models)
        self._assert_rect(self._scene_rect("rect"), 60.0, 20.0, 30.0, 60.0)

    def test_point_shapes_are_not_turned_twice(self) -> None:
        """Polyline points are stored turned, without an extra rotation."""
        self.canvas.load_annotations([_annotation("polyline", points=[[20, 10], [80, 40]])])
        self.canvas.rotate_document(clockwise=True)
        model = self.canvas.collect_annotations()[0]
        self.assertNotIn("rotation", model.payload)
        points = [QPointF(*point) for point in model.payload["points"]]
        self.assertEqual(points, [QPointF(90, 20), QPointF(60, 80)])

    def test_four_turns_restore_everything(self) -> None:
        """A full circle leaves picture and drawings where they were."""
        self.canvas.load_annotations([_annotation("rect"), _annotation("arrow")])
        before = self.canvas.screenshot().toImage()
        for _turn in range(4):
            self.canvas.rotate_document(clockwise=True)
        self.assertEqual(self.canvas.screenshot().toImage(), before)
        self._assert_rect(self._scene_rect("rect"), 20.0, 10.0, 60.0, 30.0)
        arrow = [m for m in self.canvas.collect_annotations() if m.annotation_type == "arrow"][0]
        self.assertAlmostEqual(arrow.x, 20.0, delta=0.6)
        self.assertNotIn("rotation", arrow.payload)


if __name__ == "__main__":
    unittest.main()

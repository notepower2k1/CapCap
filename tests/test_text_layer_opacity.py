"""Verify group alpha for glyphs/backgrounds and the shared preview renderer."""
import os
from pathlib import Path
import sys
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtWidgets import QApplication
from app.layers.text_renderer import layout_text_layer, paint_text_layer, render_text_layer


class TextLayerOpacityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or QApplication([])

    @staticmethod
    def alphas(image):
        rgba = image.convertToFormat(QImage.Format_RGBA8888)
        return bytes(rgba.bits())[3::4]

    def test_layer_opacity_multiplies_completed_text_and_background_once(self):
        item = dict(text="MM", font_size=48, font_color="#FFFFFF", background_color="#123456", background_opacity=.8)
        original = render_text_layer(item, 320, 180)
        original_alpha = self.alphas(original.image)
        for opacity in (0., .25, .5, 1.):
            with self.subTest(opacity=opacity):
                result = render_text_layer(dict(item, opacity=opacity), 320, 180)
                self.assertEqual(result.rect, original.rect)
                alpha = self.alphas(result.image)
                self.assertTrue(all(abs(value - round(before * opacity)) <= 1 for value, before in zip(alpha, original_alpha)))

    def test_direct_preview_and_exported_image_match_and_restore_painter_opacity(self):
        item = dict(text="Text", font_size=32, font_color="#FFFFFF", background_color="#123456", background_opacity=.6, opacity=.4)
        rendered = render_text_layer(item, 320, 180)
        preview = QImage(320, 180, QImage.Format_ARGB32_Premultiplied)
        preview.fill(Qt.black)
        painter = QPainter(preview)
        paint_text_layer(painter, item, layout_text_layer(item, 320, 180))
        self.assertEqual(painter.opacity(), 1.)
        painter.end()
        export = QImage(320, 180, QImage.Format_ARGB32_Premultiplied)
        export.fill(Qt.black)
        painter = QPainter(export)
        painter.drawImage(rendered.rect.topLeft(), rendered.image)
        painter.end()
        self.assertEqual(preview, export)

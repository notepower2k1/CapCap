"""Tests for creating timed Text Layers from the OCR Translator dialog."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit, QMessageBox, QPushButton, QWidget

from app.layers.base import LayerType
from app.layers.timeline import Timeline
from ui.i18n import t
from ui.main_window import VideoTranslatorGUI


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


class _DummyTimelineWidget:
    def __init__(self, duration: float = 20.0):
        self._timeline = Timeline(duration=duration)
        self._selected_layer_id = ""
        self._track_heights: dict[str, int] = {}
        self.redraw_track = MagicMock()
        self._redraw = MagicMock()


class _DummyOverlay:
    def __init__(self, rect=(0.2, 0.2, 0.6, 0.25)):
        self._rect = tuple(rect)
        self.hide = MagicMock()
        self.sync_to_view = MagicMock()
        self.set_capturing = MagicMock()

    def normalized_rect(self):
        return self._rect


def _make_host(*, duration: float = 20.0, rect=(0.2, 0.2, 0.6, 0.25), capture_pos: float = 0.0):
    host = QWidget()
    host.timeline = _DummyTimelineWidget(duration=duration)
    host._ocr_translator_active = True
    host._ocr_translator_rect = rect
    host._ocr_translator_capture_pos = capture_pos
    host._ocr_translator_capture_worker = None
    host._ocr_translator_translation_worker = None
    host._timed_layer_preview_signature = "sig"
    host.ocr_translator_overlay = _DummyOverlay(rect)
    host.ocr_translator_btn = QPushButton(host)
    host.ocr_translator_btn.setCheckable(True)
    host.ocr_translator_btn.setChecked(True)
    host.log = MagicMock()
    host.persist_current_timeline_project_data = MagicMock()
    host.schedule_timed_layer_preview_refresh = MagicMock()
    host.refresh_ui_state = MagicMock()
    host._show_text_inspector_for_track = MagicMock()
    host._refresh_text_layer_preview = MagicMock()

    host.add_timed_text_layers = MethodType(VideoTranslatorGUI.add_timed_text_layers, host)
    host.create_text_layer_from_ocr_translator = MethodType(
        VideoTranslatorGUI.create_text_layer_from_ocr_translator, host
    )
    host._build_ocr_translator_dialog = MethodType(VideoTranslatorGUI._build_ocr_translator_dialog, host)
    host.capture_ocr_translator_region = MethodType(VideoTranslatorGUI.capture_ocr_translator_region, host)
    host.toggle_ocr_translator = MethodType(VideoTranslatorGUI.toggle_ocr_translator, host)
    host.ocr_translator_btn.toggled.connect(host.toggle_ocr_translator)
    return host


def _text_layers(host):
    for track in host.timeline._timeline.tracks:
        if track.name == "T1 Text" and track.type == LayerType.TEXT:
            return track, list(track.layers)
    return None, []


class TestOcrTranslatorTextLayer:
    def test_add_timed_text_layers_clamps_xy_defaults_and_select_last(self, qapp):
        host = _make_host()
        try:
            created = host.add_timed_text_layers(
                [
                    {"text": "Default pos", "start": 1.0, "end": 3.0},
                    {"text": "Clamped low", "start": 4.0, "end": 6.0, "x": -0.5, "y": 0.01, "name": "Custom Name"},
                    {"text": "Clamped high", "start": 7.0, "end": 9.0, "x": 1.4, "y": 2.0},
                ],
                select_last=True,
            )
            assert created == 3
            track, layers = _text_layers(host)
            assert track is not None
            assert len(layers) == 3

            assert layers[0].name == "Screen 1"
            assert layers[0].transform.x == pytest.approx(0.5)
            assert layers[0].transform.y == pytest.approx(0.20)

            assert layers[1].name == "Custom Name"
            assert layers[1].transform.x == pytest.approx(0.05)
            assert layers[1].transform.y == pytest.approx(0.05)

            assert layers[2].name == "Screen 3"
            assert layers[2].transform.x == pytest.approx(0.95)
            assert layers[2].transform.y == pytest.approx(0.95)

            assert host.timeline._selected_layer_id == layers[2].id
            host._show_text_inspector_for_track.assert_called_once_with(track, layers[2])
            host._refresh_text_layer_preview.assert_called_once_with(layers[2].id)
        finally:
            host.close()
            host.deleteLater()
            qapp.processEvents()

    def test_add_timed_text_layers_backward_compatible_without_select_last(self, qapp):
        host = _make_host()
        try:
            created = host.add_timed_text_layers([{"text": "Legacy cue", "start": 0.5, "end": 2.5}])
            assert created == 1
            _, layers = _text_layers(host)
            assert len(layers) == 1
            assert layers[0].transform.x == pytest.approx(0.5)
            assert layers[0].transform.y == pytest.approx(0.20)
            assert host.timeline._selected_layer_id == ""
            host._show_text_inspector_for_track.assert_not_called()
            host._refresh_text_layer_preview.assert_not_called()
        finally:
            host.close()
            host.deleteLater()
            qapp.processEvents()

    def test_create_text_layer_from_ocr_translator_uses_capture_pos_duration_clamp_and_rect_center(self, qapp):
        host = _make_host(duration=10.0, rect=(0.10, 0.60, 0.40, 0.20), capture_pos=4.25)
        try:
            created = host.create_text_layer_from_ocr_translator("  Translated text  ", duration_s=3.0)
            assert created == 1
            track, layers = _text_layers(host)
            assert track is not None
            assert len(layers) == 1
            layer = layers[0]
            assert layer.text == "Translated text"
            assert layer.start == pytest.approx(4.25)
            assert layer.end == pytest.approx(7.25)
            assert layer.transform.x == pytest.approx(0.30)
            assert layer.transform.y == pytest.approx(0.70)
            assert host.timeline._selected_layer_id == layer.id

            # Near end of timeline: start and end clamp within tl.duration=10.0
            host._ocr_translator_capture_pos = 9.8
            host._ocr_translator_rect = (0.90, 0.90, 0.20, 0.20)  # center (1.0, 1.0) -> clamped to 0.95
            created2 = host.create_text_layer_from_ocr_translator("Tail cue", duration_s=3.0)
            assert created2 == 1
            _, layers = _text_layers(host)
            assert len(layers) == 2
            tail = layers[1]
            assert tail.start == pytest.approx(9.5)
            assert tail.end == pytest.approx(10.0)
            assert tail.transform.x == pytest.approx(0.95)
            assert tail.transform.y == pytest.approx(0.95)
        finally:
            host.close()
            host.deleteLater()
            qapp.processEvents()

    def test_capture_ocr_translator_region_records_capture_pos(self, qapp, tmp_path):
        video_file = tmp_path / "demo.mp4"
        video_file.write_bytes(b"video")
        host = _make_host(rect=(0.15, 0.25, 0.5, 0.2))
        host.video_path_edit = QLineEdit(str(video_file), host)
        host.media_player = SimpleNamespace(position=lambda: 6750)
        host._on_ocr_translator_capture_finished = MagicMock()

        fake_worker = MagicMock()
        try:
            with patch("ui.main_window.OcrTranslatorCaptureWorker", return_value=fake_worker) as worker_cls:
                host.capture_ocr_translator_region()
            assert host._ocr_translator_capture_pos == pytest.approx(6.75)
            worker_cls.assert_called_once_with(str(video_file), 6.75, (0.15, 0.25, 0.5, 0.2))
            fake_worker.start.assert_called_once()
        finally:
            host.close()
            host.deleteLater()
            qapp.processEvents()

    def test_dialog_create_button_prefers_translated_text_and_deactivates_overlay(self, qapp):
        host = _make_host(duration=25.0, rect=(0.2, 0.3, 0.4, 0.2), capture_pos=2.5)
        dialogs = []
        try:
            dialog = host._build_ocr_translator_dialog("Original OCR")
            dialogs.append(dialog)
            assert dialog.create_text_layer_btn.text() == t("Create Text Layer")
            assert dialog.translated_edit.isReadOnly() is False
            assert dialog.create_text_layer_btn.isEnabled() is True

            dialog.translated_edit.setPlainText("Translated OCR")
            dialog.create_text_layer_btn.click()

            assert dialog.result() == QDialog.Accepted
            assert host.ocr_translator_btn.isChecked() is False
            assert host._ocr_translator_active is False
            host.ocr_translator_overlay.hide.assert_called()

            _, layers = _text_layers(host)
            assert len(layers) == 1
            assert layers[0].text == "Translated OCR"
            assert layers[0].start == pytest.approx(2.5)
            assert layers[0].end == pytest.approx(5.5)
            assert layers[0].transform.x == pytest.approx(0.4)
            assert layers[0].transform.y == pytest.approx(0.4)
        finally:
            for dlg in dialogs:
                dlg.close()
                dlg.deleteLater()
            host.close()
            host.deleteLater()
            qapp.processEvents()

    def test_dialog_create_button_falls_back_to_original_when_translation_empty(self, qapp):
        host = _make_host(duration=20.0, rect=(0.0, 0.0, 0.4, 0.4), capture_pos=1.0)
        dialogs = []
        try:
            dialog = host._build_ocr_translator_dialog("Original Only")
            dialogs.append(dialog)
            assert dialog.translated_edit.toPlainText() == ""
            assert dialog.create_text_layer_btn.isEnabled() is True

            dialog.create_text_layer_btn.click()
            assert dialog.result() == QDialog.Accepted

            _, layers = _text_layers(host)
            assert len(layers) == 1
            assert layers[0].text == "Original Only"
            assert layers[0].transform.x == pytest.approx(0.2)
            assert layers[0].transform.y == pytest.approx(0.2)
        finally:
            for dlg in dialogs:
                dlg.close()
                dlg.deleteLater()
            host.close()
            host.deleteLater()
            qapp.processEvents()

    def test_duplicate_prevention_and_dialog_feedback(self, qapp):
        host = _make_host(duration=20.0, rect=(0.2, 0.2, 0.6, 0.25), capture_pos=5.0)
        dialogs = []
        try:
            assert host.create_text_layer_from_ocr_translator("Same text") == 1
            assert host.create_text_layer_from_ocr_translator("Same text") == 0
            _, layers = _text_layers(host)
            assert len(layers) == 1

            dialog = host._build_ocr_translator_dialog("Same text")
            dialogs.append(dialog)
            with patch.object(QMessageBox, "information") as info_mock:
                dialog.create_text_layer_btn.click()
                info_mock.assert_called_once()
            assert dialog.result() != QDialog.Accepted
            _, layers = _text_layers(host)
            assert len(layers) == 1
        finally:
            for dlg in dialogs:
                dlg.close()
                dlg.deleteLater()
            host.close()
            host.deleteLater()
            qapp.processEvents()

    def test_dialog_close_preserves_overlay_when_still_active_and_disables_without_timeline(self, qapp):
        host = _make_host(duration=20.0)
        dialogs = []
        try:
            dialog = host._build_ocr_translator_dialog("Captured line")
            dialogs.append(dialog)
            dialog.close_btn.click()
            qapp.processEvents()
            assert dialog.result() == QDialog.Accepted
            assert host._ocr_translator_active is True
            host.ocr_translator_overlay.sync_to_view.assert_called_once()

            host.timeline._timeline = None
            dialog_no_tl = host._build_ocr_translator_dialog("Captured line")
            dialogs.append(dialog_no_tl)
            assert dialog_no_tl.create_text_layer_btn.isEnabled() is False
        finally:
            for dlg in dialogs:
                dlg.close()
                dlg.deleteLater()
            host.close()
            host.deleteLater()
            qapp.processEvents()

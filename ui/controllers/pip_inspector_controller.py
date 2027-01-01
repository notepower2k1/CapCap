"""Inspector for first-class Video Overlay (PiP) layers on the P1 PiP track."""
from __future__ import annotations

import os

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from app.layers.transform import Transform
from app.services.media_sources import probe_media_source
from i18n import t


PIP_TRACK_NAME = "P1 PiP"
PIP_PRESETS = {
    "Top-Right": (0.65, 0.05, 0.30, 0.30),
    "Bottom-Right": (0.65, 0.65, 0.30, 0.30),
    "Bottom-Center": (0.30, 0.72, 0.40, 0.24),
    "Full Screen": (0.0, 0.0, 1.0, 1.0),
}
DEFAULT_CHROMA_KEY = {
    "enabled": False,
    "mode": "green",
    "color": "#00ff00",
    "similarity": 0.18,
    "blend": 0.08,
}


def _to_float(value, default: float) -> float:
    try:
        if value is None:
            return float(default)
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))


class PipInspectorController:
    def __init__(self, gui):
        self.gui = gui
        self.layer_id = ""
        self.scroll = None
        self.card = None
        self._syncing = False
        self._custom_chroma_color = "#00ff00"
        self._chroma_color = "#00ff00"
        self.preset_buttons: dict[str, QPushButton] = {}

    # ------------------------------------------------------------------
    # Target helpers
    # ------------------------------------------------------------------
    def target(self):
        timeline = getattr(self.gui, "timeline", None)
        model = getattr(timeline, "_timeline", None)
        if model is None or not self.layer_id:
            return None, None
        for track in getattr(model, "tracks", []) or []:
            if str(getattr(track, "name", "")) != PIP_TRACK_NAME:
                continue
            for layer in getattr(track, "layers", []) or []:
                if str(getattr(layer, "id", "")) == str(self.layer_id):
                    return track, layer
        return None, None

    def _is_playing(self) -> bool:
        fn = getattr(self.gui, "_preview_is_playing", None)
        if not callable(fn):
            return False
        try:
            return bool(fn())
        except Exception:
            return False

    def _is_editable(self) -> bool:
        track, layer = self.target()
        if track is None or layer is None:
            return False
        return not (
            bool(getattr(track, "locked", False))
            or bool(getattr(layer, "locked", False))
            or self._is_playing()
        )

    # ------------------------------------------------------------------
    # Inspector construction
    # ------------------------------------------------------------------
    def build_inspector(self):
        if self.scroll is not None:
            return
        self.card = QFrame()
        self.card.setObjectName("statusCard")
        reference = getattr(self.gui, "logo_inspector_card", None)
        if reference is not None:
            try:
                self.card.setMinimumWidth(reference.minimumWidth())
                self.card.setMaximumWidth(reference.maximumWidth())
            except Exception:
                pass
        else:
            self.card.setMinimumWidth(320)
            self.card.setMaximumWidth(560)
        try:
            self.gui.pip_inspector_card = self.card
        except Exception:
            pass

        layout = QVBoxLayout(self.card)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)

        header = QLabel(t("Video Overlay (PiP)"))
        header.setObjectName("sectionTitle")
        self.header_label = header
        layout.addWidget(header)

        self.inner_scroll = QScrollArea()
        self.inner_scroll.setObjectName("pipInspectorFormScroll")
        self.inner_scroll.setWidgetResizable(True)
        self.inner_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.inner_scroll.setFrameShape(QFrame.NoFrame)
        self.form_content = QWidget()
        form_layout = QVBoxLayout(self.form_content)
        form_layout.setContentsMargins(0, 0, 4, 0)
        form_layout.setSpacing(6)
        self.inner_scroll.setWidget(self.form_content)
        layout.addWidget(self.inner_scroll, 1)
        self.form_scroll = self.inner_scroll

        file_row = QHBoxLayout()
        file_row.setSpacing(6)
        self.file_label = QLabel("")
        self.file_label.setObjectName("helperLabel")
        self.file_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.file_label.setMinimumWidth(0)
        self.file_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        file_row.addWidget(self.file_label, 1)
        self.replace_btn = QPushButton(t("Replace Video…"))
        self.replace_btn.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
        file_row.addWidget(self.replace_btn)
        form_layout.addLayout(file_row)

        # Timing (compact 2-column grid: labels above spinboxes)
        timing_grid = QGridLayout()
        timing_grid.setContentsMargins(0, 0, 0, 0)
        timing_grid.setHorizontalSpacing(6)
        timing_grid.setVerticalSpacing(4)
        timing_grid.setColumnStretch(0, 1)
        timing_grid.setColumnStretch(1, 1)
        start_label = QLabel(t("Start (s)"))
        start_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        timing_grid.addWidget(start_label, 0, 0)
        end_label = QLabel(t("End (s)"))
        end_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        timing_grid.addWidget(end_label, 0, 1)
        self.start_spin = QDoubleSpinBox()
        self.start_spin.setRange(0.0, 36000.0)
        self.start_spin.setSingleStep(0.1)
        self.start_spin.setDecimals(2)
        self.start_spin.setMinimumWidth(0)
        self.start_spin.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        timing_grid.addWidget(self.start_spin, 1, 0)
        self.end_spin = QDoubleSpinBox()
        self.end_spin.setRange(0.0, 36000.0)
        self.end_spin.setSingleStep(0.1)
        self.end_spin.setDecimals(2)
        self.end_spin.setMinimumWidth(0)
        self.end_spin.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        timing_grid.addWidget(self.end_spin, 1, 1)
        form_layout.addLayout(timing_grid)

        # Presets (2x2 compact grid)
        preset_label = QLabel(t("Presets"))
        preset_label.setObjectName("sectionTitle")
        form_layout.addWidget(preset_label)
        self.preset_grid = QGridLayout()
        self.preset_grid.setContentsMargins(0, 0, 0, 0)
        self.preset_grid.setHorizontalSpacing(6)
        self.preset_grid.setVerticalSpacing(6)
        self.preset_grid.setColumnStretch(0, 1)
        self.preset_grid.setColumnStretch(1, 1)
        for index, name in enumerate(PIP_PRESETS):
            button = QPushButton(t(name))
            button.setMinimumHeight(28)
            button.setMinimumWidth(0)
            button.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            button.clicked.connect(
                lambda _checked=False, key=name: self.apply_preset(key)
            )
            self.preset_grid.addWidget(button, index // 2, index % 2)
            self.preset_buttons[name] = button
        form_layout.addLayout(self.preset_grid)

        # Position & size (%)
        transform_grid = QGridLayout()
        transform_grid.setContentsMargins(0, 0, 0, 0)
        transform_grid.setHorizontalSpacing(6)
        transform_grid.setVerticalSpacing(4)
        transform_grid.setColumnStretch(0, 1)
        transform_grid.setColumnStretch(1, 1)
        self.x_spin = self._make_percent_spin(-50.0, 100.0)
        self.y_spin = self._make_percent_spin(-50.0, 100.0)
        self.w_spin = self._make_percent_spin(5.0, 100.0)
        self.h_spin = self._make_percent_spin(5.0, 100.0)
        for row, first, second in (
            (0, t("Position X (%)"), t("Position Y (%)")),
            (2, t("Width (%)"), t("Height (%)")),
        ):
            for col, text in ((0, first), (1, second)):
                label = QLabel(text)
                label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                transform_grid.addWidget(label, row, col)
        transform_grid.addWidget(self.x_spin, 1, 0)
        transform_grid.addWidget(self.y_spin, 1, 1)
        transform_grid.addWidget(self.w_spin, 3, 0)
        transform_grid.addWidget(self.h_spin, 3, 1)
        form_layout.addLayout(transform_grid)

        # Opacity
        opacity_header = QHBoxLayout()
        opacity_label = QLabel(t("Opacity (%)"))
        opacity_label.setObjectName("sectionTitle")
        opacity_header.addWidget(opacity_label)
        opacity_header.addStretch(1)
        self.opacity_value_label = QLabel("100%")
        self.opacity_value_label.setMinimumWidth(42)
        self.opacity_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        opacity_header.addWidget(self.opacity_value_label)
        form_layout.addLayout(opacity_header)
        self.opacity_slider = QSlider(Qt.Horizontal)
        self.opacity_slider.setRange(0, 100)
        self.opacity_slider.setValue(100)
        form_layout.addWidget(self.opacity_slider)

        # Chroma key (collapsible)
        chroma_label = t("Chroma Key")
        self.chroma_toggle_btn = QPushButton(f"▶ {chroma_label}")
        self.chroma_toggle_btn.setObjectName("inspectorSectionToggle")
        self.chroma_toggle_btn.setCheckable(True)
        self.chroma_toggle_btn.setChecked(False)
        self.chroma_toggle_btn.setToolTip(chroma_label)
        self.chroma_toggle_btn.setMinimumWidth(0)
        self.chroma_toggle_btn.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        form_layout.addWidget(self.chroma_toggle_btn)
        self.chroma_section = QWidget()
        chroma_layout = QVBoxLayout(self.chroma_section)
        chroma_layout.setContentsMargins(0, 0, 0, 0)
        chroma_layout.setSpacing(6)
        self.chroma_enabled_cb = QCheckBox(t("Chroma Key (Remove Background)"))
        self.chroma_enabled_cb.setMinimumWidth(0)
        self.chroma_enabled_cb.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        chroma_layout.addWidget(self.chroma_enabled_cb)

        self.chroma_mode_combo = QComboBox()
        self.chroma_mode_combo.addItem(t("Green Screen"), "green")
        self.chroma_mode_combo.addItem(t("Black Screen"), "black")
        self.chroma_mode_combo.addItem(t("Custom Color"), "custom")
        self.chroma_mode_combo.setMinimumWidth(0)
        self.chroma_mode_combo.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        chroma_layout.addWidget(self.chroma_mode_combo)

        color_row = QHBoxLayout()
        color_row.setSpacing(6)
        self.chroma_color_label = QLabel(t("Key Color"))
        color_row.addWidget(self.chroma_color_label)
        self.chroma_color_btn = QPushButton("#00ff00")
        self.chroma_color_btn.setFixedWidth(110)
        color_row.addWidget(self.chroma_color_btn)
        color_row.addStretch(1)
        chroma_layout.addLayout(color_row)

        similarity_header = QHBoxLayout()
        similarity_header.addWidget(QLabel(t("Similarity")))
        similarity_header.addStretch(1)
        self.chroma_similarity_value_label = QLabel("18%")
        self.chroma_similarity_value_label.setMinimumWidth(42)
        self.chroma_similarity_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        similarity_header.addWidget(self.chroma_similarity_value_label)
        chroma_layout.addLayout(similarity_header)
        self.chroma_similarity_slider = QSlider(Qt.Horizontal)
        self.chroma_similarity_slider.setRange(1, 50)
        self.chroma_similarity_slider.setValue(18)
        chroma_layout.addWidget(self.chroma_similarity_slider)

        blend_header = QHBoxLayout()
        blend_header.addWidget(QLabel(t("Smoothness")))
        blend_header.addStretch(1)
        self.chroma_blend_value_label = QLabel("8%")
        self.chroma_blend_value_label.setMinimumWidth(42)
        self.chroma_blend_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        blend_header.addWidget(self.chroma_blend_value_label)
        chroma_layout.addLayout(blend_header)
        self.chroma_blend_slider = QSlider(Qt.Horizontal)
        self.chroma_blend_slider.setRange(0, 30)
        self.chroma_blend_slider.setValue(8)
        chroma_layout.addWidget(self.chroma_blend_slider)
        self.chroma_section.setVisible(False)
        self.chroma_content = self.chroma_section
        form_layout.addWidget(self.chroma_section)

        # Audio (collapsible)
        audio_label = t("PiP Audio")
        self.audio_toggle_btn = QPushButton(f"▶ {audio_label}")
        self.audio_toggle_btn.setObjectName("inspectorSectionToggle")
        self.audio_toggle_btn.setCheckable(True)
        self.audio_toggle_btn.setChecked(False)
        self.audio_toggle_btn.setToolTip(audio_label)
        self.audio_toggle_btn.setMinimumWidth(0)
        self.audio_toggle_btn.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        form_layout.addWidget(self.audio_toggle_btn)
        self.audio_section = QWidget()
        audio_layout = QVBoxLayout(self.audio_section)
        audio_layout.setContentsMargins(0, 0, 0, 0)
        audio_layout.setSpacing(6)
        volume_header = QHBoxLayout()
        volume_header.addWidget(QLabel(t("Volume")))
        volume_header.addStretch(1)
        self.volume_value_label = QLabel("100%")
        self.volume_value_label.setMinimumWidth(42)
        self.volume_value_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        volume_header.addWidget(self.volume_value_label)
        audio_layout.addLayout(volume_header)
        self.volume_slider = QSlider(Qt.Horizontal)
        self.volume_slider.setRange(0, 200)
        self.volume_slider.setValue(100)
        audio_layout.addWidget(self.volume_slider)
        self.mute_cb = QCheckBox(t("Mute PiP Audio"))
        self.mute_cb.setMinimumWidth(0)
        self.mute_cb.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        audio_layout.addWidget(self.mute_cb)
        self.audio_section.setVisible(False)
        self.audio_content = self.audio_section
        form_layout.addWidget(self.audio_section)

        self.delete_btn = QPushButton(t("Delete Video Overlay"))
        self.delete_btn.setMinimumWidth(0)
        self.delete_btn.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        form_layout.addWidget(self.delete_btn)
        form_layout.addStretch(1)

        self.scroll = QScrollArea()
        self.scroll.setObjectName("inspectorCardScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidget(self.card)

        stack = getattr(self.gui, "inspector_stack", None)
        if stack is not None and hasattr(stack, "addWidget"):
            stack.addWidget(self.scroll)

        self.chroma_toggle_btn.toggled.connect(
            lambda checked: self._set_toggle_expanded(
                self.chroma_toggle_btn, self.chroma_section, t("Chroma Key"), checked
            )
        )
        self.audio_toggle_btn.toggled.connect(
            lambda checked: self._set_toggle_expanded(
                self.audio_toggle_btn, self.audio_section, t("PiP Audio"), checked
            )
        )
        self.start_spin.valueChanged.connect(self._on_timing_changed)
        self.end_spin.valueChanged.connect(self._on_timing_changed)
        for spin in (self.x_spin, self.y_spin, self.w_spin, self.h_spin):
            spin.valueChanged.connect(self._on_transform_changed)
        self.opacity_slider.valueChanged.connect(self._on_opacity_changed)
        self.chroma_enabled_cb.toggled.connect(self._on_chroma_changed)
        self.chroma_mode_combo.currentIndexChanged.connect(self._on_chroma_changed)
        self.chroma_similarity_slider.valueChanged.connect(self._on_chroma_changed)
        self.chroma_blend_slider.valueChanged.connect(self._on_chroma_changed)
        self.chroma_color_btn.clicked.connect(self._choose_chroma_color)
        self.volume_slider.valueChanged.connect(self._on_audio_changed)
        self.mute_cb.toggled.connect(self._on_audio_changed)
        self.replace_btn.clicked.connect(self._replace_video)
        self.delete_btn.clicked.connect(lambda _checked=False: self.delete_layer())
        self._refresh_chroma_controls()

    def _set_toggle_expanded(self, button, section, label, expanded: bool) -> None:
        expanded = bool(expanded)
        if button.isChecked() != expanded:
            blocked = button.blockSignals(True)
            try:
                button.setChecked(expanded)
            finally:
                button.blockSignals(blocked)
        section.setVisible(expanded)
        arrow = "▼" if expanded else "▶"
        button.setText(f"{arrow} {label}")

    def sync_from_layer(self, layer=None) -> None:
        """Auto-expand Chroma Key when the layer uses a chroma mode."""
        if layer is None:
            _track, layer = self.target()
        if layer is None:
            return
        filters = getattr(layer, "filters", None)
        if not isinstance(filters, dict):
            filters = {}
        raw_ck = filters.get("chroma_key")
        if not isinstance(raw_ck, dict):
            metadata = getattr(layer, "metadata", None)
            raw_ck = metadata.get("chroma_key") if isinstance(metadata, dict) else None
        if not isinstance(raw_ck, dict):
            raw_ck = {}
        raw_mode = str(raw_ck.get("mode") or "").strip().lower()
        enabled = bool(raw_ck.get("enabled", False))
        active = enabled or raw_mode not in {"", "off", "none", "disabled"}
        if hasattr(self, "chroma_toggle_btn") and hasattr(self, "chroma_section"):
            self._set_toggle_expanded(
                self.chroma_toggle_btn,
                self.chroma_section,
                t("Chroma Key"),
                active,
            )

    @staticmethod
    def _make_percent_spin(minimum: float, maximum: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(minimum, maximum)
        spin.setSingleStep(1.0)
        spin.setDecimals(0)
        spin.setMinimumWidth(0)
        spin.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        return spin

    # ------------------------------------------------------------------
    # Population / display state
    # ------------------------------------------------------------------
    def show(self, layer):
        if layer is None:
            return
        self.layer_id = str(getattr(layer, "id", "") or "")
        self.build_inspector()
        track, current = self.target()
        if current is None:
            current = layer

        transform = getattr(current, "transform", None)
        if transform is None:
            transform = Transform()
        x = _to_float(getattr(transform, "x", 0.0), 0.0)
        y = _to_float(getattr(transform, "y", 0.0), 0.0)
        scale_x = _to_float(getattr(transform, "scale_x", 0.30), 0.30)
        scale_y = _to_float(getattr(transform, "scale_y", 0.30), 0.30)
        opacity = _clamp(_to_float(getattr(current, "opacity", 1.0), 1.0), 0.0, 1.0)
        volume = _clamp(_to_float(getattr(current, "volume", 1.0), 1.0), 0.0, 2.0)
        muted = bool(getattr(current, "muted", False))

        filters = getattr(current, "filters", None)
        if not isinstance(filters, dict):
            filters = {}
        raw_ck = filters.get("chroma_key")
        if not isinstance(raw_ck, dict):
            metadata = getattr(current, "metadata", None)
            raw_ck = metadata.get("chroma_key") if isinstance(metadata, dict) else None
        if not isinstance(raw_ck, dict):
            raw_ck = {}
        chroma_enabled = bool(raw_ck.get("enabled", DEFAULT_CHROMA_KEY["enabled"]))
        chroma_mode = str(raw_ck.get("mode") or DEFAULT_CHROMA_KEY["mode"]).strip().lower()
        if chroma_mode not in {"green", "black", "custom"}:
            chroma_mode = "green"
        default_color = "#000000" if chroma_mode == "black" else "#00ff00"
        chroma_color = str(raw_ck.get("color") or default_color).strip() or default_color
        similarity = _clamp(
            _to_float(raw_ck.get("similarity", DEFAULT_CHROMA_KEY["similarity"]), 0.18),
            0.01,
            0.50,
        )
        blend = _clamp(
            _to_float(raw_ck.get("blend", DEFAULT_CHROMA_KEY["blend"]), 0.08),
            0.0,
            0.30,
        )
        self._chroma_color = chroma_color
        if chroma_mode == "custom":
            self._custom_chroma_color = chroma_color

        widgets = (
            self.start_spin,
            self.end_spin,
            self.x_spin,
            self.y_spin,
            self.w_spin,
            self.h_spin,
            self.opacity_slider,
            self.chroma_enabled_cb,
            self.chroma_mode_combo,
            self.chroma_similarity_slider,
            self.chroma_blend_slider,
            self.volume_slider,
            self.mute_cb,
        )
        blocked = [widget.blockSignals(True) for widget in widgets]
        try:
            self.start_spin.setValue(_to_float(getattr(current, "start", 0.0), 0.0))
            self.end_spin.setValue(_to_float(getattr(current, "end", 0.0), 0.0))
            self.x_spin.setValue(round(x * 100.0))
            self.y_spin.setValue(round(y * 100.0))
            self.w_spin.setValue(round(scale_x * 100.0))
            self.h_spin.setValue(round(scale_y * 100.0))
            self.opacity_slider.setValue(int(round(opacity * 100.0)))
            self.chroma_enabled_cb.setChecked(chroma_enabled)
            mode_index = self.chroma_mode_combo.findData(chroma_mode)
            self.chroma_mode_combo.setCurrentIndex(mode_index if mode_index >= 0 else 0)
            self.chroma_similarity_slider.setValue(int(round(similarity * 100.0)))
            self.chroma_blend_slider.setValue(int(round(blend * 100.0)))
            self.volume_slider.setValue(int(round(volume * 100.0)))
            self.mute_cb.setChecked(muted)
        finally:
            for widget, previous in zip(widgets, blocked):
                widget.blockSignals(previous)

        self.opacity_value_label.setText(
            f"{int(round(_clamp(opacity, 0.0, 1.0) * 100.0))}%"
        )
        self.chroma_similarity_value_label.setText(
            f"{self.chroma_similarity_slider.value()}%"
        )
        self.chroma_blend_value_label.setText(
            f"{self.chroma_blend_slider.value()}%"
        )
        self.volume_value_label.setText(f"{self.volume_slider.value()}%")
        self._set_file_label(str(getattr(current, "source", "") or ""))
        self._refresh_chroma_controls()
        self.sync_from_layer(current)
        self._refresh_enabled(track, current)

        stack = getattr(self.gui, "inspector_stack", None)
        if stack is not None and hasattr(stack, "setCurrentWidget"):
            stack.setCurrentWidget(self.scroll)
        collapse = getattr(self.gui, "set_inspector_collapsed", None)
        if callable(collapse):
            try:
                collapse(False)
            except Exception:
                pass
        sync_width = getattr(self.gui, "_sync_subtitle_inspector_shell_width", None)
        if callable(sync_width):
            try:
                sync_width()
            except Exception:
                pass

    def _set_file_label(self, path: str) -> None:
        path = str(path or "")
        basename = os.path.basename(path) or path
        metrics = self.file_label.fontMetrics()
        available = max(120, int(self.file_label.width() or 0))
        elided = metrics.elidedText(basename, Qt.ElideMiddle, available)
        self.file_label.setText(elided or basename)
        self.file_label.setToolTip(path)

    def _refresh_enabled(self, track=None, layer=None) -> None:
        if self.scroll is None:
            return
        if track is None or layer is None:
            track, layer = self.target()
        editable = bool(
            track is not None
            and layer is not None
            and not getattr(track, "locked", False)
            and not getattr(layer, "locked", False)
            and not self._is_playing()
        )
        for widget in (
            self.start_spin,
            self.end_spin,
            self.x_spin,
            self.y_spin,
            self.w_spin,
            self.h_spin,
            self.opacity_slider,
            self.chroma_enabled_cb,
            self.chroma_mode_combo,
            self.chroma_similarity_slider,
            self.chroma_blend_slider,
            self.volume_slider,
            self.mute_cb,
            self.replace_btn,
            self.delete_btn,
            *self.preset_buttons.values(),
        ):
            widget.setEnabled(editable)
        self._refresh_chroma_controls()

    def _refresh_chroma_controls(self) -> None:
        if not hasattr(self, "chroma_color_btn"):
            return
        mode = self.chroma_mode_combo.currentData() or "green"
        custom = mode == "custom"
        self.chroma_color_btn.setText(self._chroma_color or "#00ff00")
        self.chroma_color_btn.setVisible(custom)
        if hasattr(self, "chroma_color_label"):
            self.chroma_color_label.setVisible(custom)
        self.chroma_color_btn.setEnabled(custom and self._is_editable())

    # ------------------------------------------------------------------
    # Live edit handlers
    # ------------------------------------------------------------------
    def _apply_live_edit(self, *, audio: bool = False) -> None:
        timeline = getattr(self.gui, "timeline", None)
        redraw = getattr(timeline, "_redraw", None)
        if callable(redraw):
            try:
                redraw()
            except Exception:
                pass
        update_preview = getattr(self.gui, "_update_live_pip_preview", None)
        if callable(update_preview):
            try:
                update_preview()
            except Exception:
                pass
        if audio:
            apply_audio = getattr(self.gui, "_apply_preview_audio_track_selection", None)
            if callable(apply_audio):
                try:
                    apply_audio()
                except Exception:
                    pass
        persist = getattr(self.gui, "persist_current_timeline_project_data", None)
        if callable(persist):
            try:
                persist(include_segments=False)
            except TypeError:
                try:
                    persist()
                except Exception:
                    pass
            except Exception:
                pass

    def _on_transform_changed(self, *_args) -> None:
        if self._syncing:
            return
        _track, layer = self.target()
        if layer is None:
            return
        transform = getattr(layer, "transform", None)
        if transform is None:
            transform = Transform()
            layer.transform = transform
        transform.x = float(self.x_spin.value()) / 100.0
        transform.y = float(self.y_spin.value()) / 100.0
        transform.scale_x = max(0.01, float(self.w_spin.value()) / 100.0)
        transform.scale_y = max(0.01, float(self.h_spin.value()) / 100.0)
        self._apply_live_edit(audio=False)

    def apply_preset(self, preset) -> None:
        if self.scroll is None:
            self.build_inspector()
        values = None
        if isinstance(preset, str):
            if preset in PIP_PRESETS:
                values = PIP_PRESETS[preset]
            else:
                for name, candidate in PIP_PRESETS.items():
                    if t(name) == preset:
                        values = candidate
                        break
        elif isinstance(preset, (tuple, list)) and len(preset) == 4:
            values = tuple(float(v) for v in preset)
        if values is None:
            return
        x, y, w, h = values
        spins = (
            (self.x_spin, x * 100.0),
            (self.y_spin, y * 100.0),
            (self.w_spin, w * 100.0),
            (self.h_spin, h * 100.0),
        )
        blocked = [spin.blockSignals(True) for spin, _value in spins]
        try:
            for spin, value in spins:
                spin.setValue(round(value))
        finally:
            for (spin, _value), previous in zip(spins, blocked):
                spin.blockSignals(previous)
        self._on_transform_changed()

    def _on_timing_changed(self, *_args) -> None:
        if self._syncing:
            return
        _track, layer = self.target()
        if layer is None:
            return
        start = float(self.start_spin.value())
        end = float(self.end_spin.value())
        if end <= start:
            return
        layer.start = start
        layer.end = end
        self._apply_live_edit(audio=True)

    def _on_opacity_changed(self, value=None) -> None:
        if self._syncing:
            return
        _track, layer = self.target()
        if layer is None:
            return
        try:
            percent = int(value) if value is not None else int(self.opacity_slider.value())
        except (TypeError, ValueError):
            percent = int(self.opacity_slider.value())
        percent = max(0, min(100, percent))
        if percent != self.opacity_slider.value():
            blocked = self.opacity_slider.blockSignals(True)
            self.opacity_slider.setValue(percent)
            self.opacity_slider.blockSignals(blocked)
        layer.opacity = max(0.0, min(1.0, percent / 100.0))
        self.opacity_value_label.setText(f"{percent}%")
        self._apply_live_edit(audio=False)

    def _on_chroma_changed(self, *_args) -> None:
        if self._syncing:
            return
        _track, layer = self.target()
        if layer is None:
            return
        mode = str(self.chroma_mode_combo.currentData() or "green").strip().lower()
        if mode not in {"green", "black", "custom"}:
            mode = "green"
        if mode == "green":
            self._chroma_color = "#00ff00"
        elif mode == "black":
            self._chroma_color = "#000000"
        else:
            self._chroma_color = self._custom_chroma_color or "#00ff00"
        similarity = round(self.chroma_similarity_slider.value() / 100.0, 3)
        blend = round(self.chroma_blend_slider.value() / 100.0, 3)
        chroma_key = {
            "enabled": bool(self.chroma_enabled_cb.isChecked()),
            "mode": mode,
            "color": self._chroma_color or "#00ff00",
            "similarity": similarity,
            "blend": blend,
        }
        filters = getattr(layer, "filters", None)
        if not isinstance(filters, dict):
            filters = {}
            layer.filters = filters
        filters["chroma_key"] = chroma_key
        self.chroma_similarity_value_label.setText(
            f"{self.chroma_similarity_slider.value()}%"
        )
        self.chroma_blend_value_label.setText(
            f"{self.chroma_blend_slider.value()}%"
        )
        self._refresh_chroma_controls()
        self._apply_live_edit(audio=False)

    def _choose_chroma_color(self, *_args) -> None:
        _track, layer = self.target()
        if layer is None or not self._is_editable():
            return
        color = QColorDialog.getColor(
            QColor(self._custom_chroma_color or "#00ff00"),
            self.gui,
            t("Key Color"),
        )
        if not color.isValid():
            return
        name = color.name()
        self._custom_chroma_color = name
        self._chroma_color = name
        blocked = self.chroma_mode_combo.blockSignals(True)
        try:
            index = self.chroma_mode_combo.findData("custom")
            if index >= 0:
                self.chroma_mode_combo.setCurrentIndex(index)
        finally:
            self.chroma_mode_combo.blockSignals(blocked)
        self._on_chroma_changed()

    def _on_audio_changed(self, *_args) -> None:
        if self._syncing:
            return
        _track, layer = self.target()
        if layer is None:
            return
        volume_percent = max(0, min(200, int(self.volume_slider.value())))
        layer.volume = max(0.0, min(2.0, volume_percent / 100.0))
        layer.muted = bool(self.mute_cb.isChecked())
        self.volume_value_label.setText(f"{volume_percent}%")
        self._apply_live_edit(audio=True)

    def _replace_video(self, *_args) -> None:
        _track, layer = self.target()
        if layer is None or not self._is_editable():
            return
        start_dir = os.path.dirname(str(getattr(layer, "source", "") or ""))
        path, _selected = QFileDialog.getOpenFileName(
            self.gui,
            t("Replace Video…"),
            start_dir,
            t("Video Files (*.mp4 *.mkv *.avi *.mov *.webm)"),
        )
        if not path:
            return
        # The layer may have moved while the modal dialog was open.
        _track, layer = self.target()
        if layer is None:
            return
        info = {}
        try:
            info = probe_media_source(path) or {}
        except Exception:
            info = {}
        if not isinstance(info, dict):
            info = {}
        old_source = str(getattr(layer, "source", "") or "")
        layer.source = str(path)
        layer.name = os.path.basename(str(path))
        metadata = getattr(layer, "metadata", None)
        if not isinstance(metadata, dict):
            metadata = {}
            layer.metadata = metadata
        metadata["source_path"] = str(path)
        metadata["has_audio"] = bool(info.get("has_audio"))
        for attr in ("_pip_raw_images", "_pip_last_pixmaps"):
            cache = getattr(self.gui, attr, None)
            if isinstance(cache, dict):
                cache.clear()
        probe_cache = getattr(self.gui, "_pip_audio_probe_cache", None)
        if isinstance(probe_cache, dict):
            for key in (old_source, str(path)):
                probe_cache.pop(key, None)
        self._set_file_label(str(path))
        self._apply_live_edit(audio=True)

    # ------------------------------------------------------------------
    # Preview drag synchronization
    # ------------------------------------------------------------------
    def sync_from_preview_drag(
        self,
        layer_id: str,
        x: float,
        y: float,
        scale_x: float,
        scale_y: float,
    ) -> None:
        target_id = str(layer_id or self.layer_id or "")
        timeline = getattr(self.gui, "timeline", None)
        model = getattr(timeline, "_timeline", None)
        if model is None or not target_id:
            return
        layer = None
        for track in getattr(model, "tracks", []) or []:
            if str(getattr(track, "name", "")) != PIP_TRACK_NAME:
                continue
            for candidate in getattr(track, "layers", []) or []:
                if str(getattr(candidate, "id", "")) == target_id:
                    layer = candidate
                    break
            if layer is not None:
                break
        if layer is None:
            return
        transform = getattr(layer, "transform", None)
        if transform is None:
            transform = Transform()
            layer.transform = transform
        transform.x = _to_float(x, 0.0)
        transform.y = _to_float(y, 0.0)
        transform.scale_x = max(0.01, _to_float(scale_x, 0.30))
        transform.scale_y = max(0.01, _to_float(scale_y, 0.30))
        if self.scroll is None:
            return
        self._syncing = True
        try:
            values = (
                (self.x_spin, round(transform.x * 100.0)),
                (self.y_spin, round(transform.y * 100.0)),
                (self.w_spin, round(transform.scale_x * 100.0)),
                (self.h_spin, round(transform.scale_y * 100.0)),
            )
            blocked = [spin.blockSignals(True) for spin, _value in values]
            try:
                for spin, value in values:
                    spin.setValue(value)
            finally:
                for (spin, _value), previous in zip(values, blocked):
                    spin.blockSignals(previous)
        finally:
            self._syncing = False

    # ------------------------------------------------------------------
    # Delete
    # ------------------------------------------------------------------
    def delete_layer(self, layer_id: str | None = None) -> bool:
        target_id = str(layer_id if layer_id is not None else self.layer_id or "")
        timeline = getattr(self.gui, "timeline", None)
        model = getattr(timeline, "_timeline", None)
        if model is None or not target_id:
            return False
        removed = None
        removed_track = None
        for track in list(getattr(model, "tracks", []) or []):
            if str(getattr(track, "name", "")) != PIP_TRACK_NAME:
                continue
            layers = getattr(track, "layers", None)
            if not layers:
                continue
            for layer in list(layers):
                if str(getattr(layer, "id", "")) == target_id:
                    removed = layer
                    removed_track = track
                    layers.remove(layer)
                    break
            if removed is not None:
                break
        if removed is None:
            return False
        if removed_track is not None and not getattr(removed_track, "layers", None):
            tracks = getattr(model, "tracks", None)
            if tracks is not None:
                try:
                    tracks.remove(removed_track)
                except ValueError:
                    pass
            heights = getattr(timeline, "_track_heights", None)
            if isinstance(heights, dict):
                heights.pop(getattr(removed_track, "id", None), None)

        if self.layer_id == target_id:
            self.layer_id = ""
        if str(getattr(timeline, "_selected_layer_id", "") or "") == target_id:
            clear_selection = getattr(timeline, "select_layer", None)
            if callable(clear_selection):
                try:
                    clear_selection("")
                except Exception:
                    pass
            else:
                try:
                    timeline._selected_layer_id = ""
                except Exception:
                    pass
        selected_ids = getattr(timeline, "_selected_layer_ids", None)
        if isinstance(selected_ids, set):
            selected_ids.discard(target_id)

        remaining_pips = any(
            str(getattr(track, "name", "")) == PIP_TRACK_NAME
            and bool(getattr(track, "layers", None))
            for track in getattr(model, "tracks", []) or []
        )
        if not remaining_pips:
            reset = getattr(self.gui, "_reset_live_pip_preview", None)
            if callable(reset):
                try:
                    reset()
                except Exception:
                    pass
            else:
                clear_pip = getattr(
                    getattr(self.gui, "video_view", None), "clear_pip", None
                )
                if callable(clear_pip):
                    try:
                        clear_pip()
                    except Exception:
                        pass
        else:
            update_preview = getattr(self.gui, "_update_live_pip_preview", None)
            if callable(update_preview):
                try:
                    update_preview()
                except Exception:
                    pass

        redraw = getattr(timeline, "_redraw", None)
        if callable(redraw):
            try:
                redraw()
            except Exception:
                pass
        apply_audio = getattr(self.gui, "_apply_preview_audio_track_selection", None)
        if callable(apply_audio):
            try:
                apply_audio()
            except Exception:
                pass
        show_default = getattr(self.gui, "_show_default_inspector", None)
        if callable(show_default):
            try:
                show_default()
            except Exception:
                pass
        persist = getattr(self.gui, "persist_current_timeline_project_data", None)
        if callable(persist):
            try:
                persist(include_segments=False)
            except TypeError:
                try:
                    persist()
                except Exception:
                    pass
            except Exception:
                pass
        return True


def controller(gui):
    value = getattr(gui, "_pip_inspector_controller", None)
    if value is None:
        value = PipInspectorController(gui)
        gui._pip_inspector_controller = value
    return value

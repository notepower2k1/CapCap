import time

from PySide6.QtCore import QAbstractListModel, QModelIndex, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QAbstractItemView, QListView, QSizePolicy, QStyle, QStyledItemDelegate

from ui.views.editor.timeline_palette import speaker_timeline_hue

ROLE_ROW = Qt.UserRole + 1
ROLE_IS_ACTIVE = Qt.UserRole + 2
ROLE_IS_SELECTED = Qt.UserRole + 3


def _format_cue_time(seconds: float) -> str:
    try:
        val = float(seconds or 0.0)
    except (TypeError, ValueError):
        val = 0.0
    if not (val >= 0.0):
        val = 0.0
    tenths = int(round(val * 10.0))
    hrs = tenths // 36000
    rem = tenths % 36000
    mins = rem // 600
    rem_s = rem % 600
    secs = rem_s // 10
    d = rem_s % 10
    if hrs > 0:
        return f"{hrs}:{mins:02d}:{secs:02d}.{d}"
    return f"{mins:02d}:{secs:02d}.{d}"


class SubtitleListModel(QAbstractListModel):
    """Virtualized list model backing the CapCut-style subtitle cue list."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list[dict] = []
        self._all_rows: list[dict] = []
        self._index_to_row: dict[int, int] = {}
        self._active_index: int = -1
        self._selected_index: int = -1
        self._rows_signature = None
        self._filter_query: str = ""
        self._filter_mode: str = "all"

    def rowCount(self, parent=QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        r = index.row()
        if not (0 <= r < len(self._rows)):
            return None
        row = self._rows[r]
        seg_idx = int(row.get("segment_index", r))
        if role == ROLE_ROW:
            return row
        if role == ROLE_IS_ACTIVE:
            return seg_idx == self._active_index
        if role == ROLE_IS_SELECTED:
            return seg_idx == self._selected_index
        if role == Qt.DisplayRole:
            return str(row.get("translated") or row.get("original") or "")
        return None

    @staticmethod
    def _row_sig(row: dict):
        return (
            int(row.get("segment_index", -1)),
            round(float(row.get("start", 0.0) or 0.0), 3),
            round(float(row.get("end", 0.0) or 0.0), 3),
            str(row.get("original", "") or ""),
            str(row.get("translated", "") or ""),
            str(row.get("speaker", "") or ""),
            round(float(row.get("extended_duration", 0.0) or 0.0), 3),
            str(row.get("warp_type", "") or ""),
            bool(row.get("_tts_dirty", False)),
        )

    def _matches_filter(self, row: dict) -> bool:
        mode = self._filter_mode
        if mode == "needs_tts":
            if not bool(row.get("_tts_dirty", False)):
                return False
        elif mode == "extended":
            if not (float(row.get("extended_duration", 0.0) or 0.0) > 0.0):
                return False
        query = self._filter_query
        if query:
            try:
                seg_label = f"#{int(row.get('segment_index', 0)) + 1}"
            except (TypeError, ValueError):
                seg_label = "#1"
            haystacks = (
                str(row.get("translated", "") or ""),
                str(row.get("original", "") or ""),
                str(row.get("speaker", "") or ""),
                seg_label,
            )
            if not any(query in text.casefold() for text in haystacks):
                return False
        return True

    def _rebuild_visible_rows(self) -> None:
        if not self._filter_query and self._filter_mode == "all":
            self._rows = self._all_rows
        else:
            self._rows = [row for row in self._all_rows if self._matches_filter(row)]
        self._index_to_row = {
            int(r.get("segment_index", i)): i for i, r in enumerate(self._rows)
        }

    def set_rows(self, rows: list[dict]) -> bool:
        clean_rows = [dict(r) for r in (rows or [])]
        sig = tuple(self._row_sig(r) for r in clean_rows)
        if sig == self._rows_signature:
            return False
        self.beginResetModel()
        self._all_rows = clean_rows
        self._rebuild_visible_rows()
        self._rows_signature = sig
        self.endResetModel()
        return True

    def set_filter(self, query: str = "", mode: str = "all") -> bool:
        q = str(query or "").strip().casefold()
        m = str(mode or "all").strip().lower()
        if (q, m) == (self._filter_query, self._filter_mode):
            return False
        self._filter_query = q
        self._filter_mode = m
        self.beginResetModel()
        self._rebuild_visible_rows()
        self.endResetModel()
        return True

    def update_row(self, segment_index: int, row: dict) -> bool:
        seg = int(segment_index)
        all_idx = None
        for i, existing in enumerate(self._all_rows):
            if int(existing.get("segment_index", i)) == seg:
                all_idx = i
                break
        if all_idx is None:
            return False
        updated = dict(row)
        if "segment_index" not in updated:
            updated["segment_index"] = seg
        prev_visible_idx = self._index_to_row.get(seg)
        self._all_rows[all_idx] = updated
        self._rows_signature = tuple(self._row_sig(r) for r in self._all_rows)
        now_matches = self._matches_filter(updated)
        if (prev_visible_idx is not None) != now_matches:
            self.beginResetModel()
            self._rebuild_visible_rows()
            self.endResetModel()
            return True
        if not now_matches:
            return True
        r_idx = self._index_to_row.get(seg)
        if r_idx is None:
            return True
        self._rows[r_idx] = updated
        idx = self.index(r_idx, 0)
        self.dataChanged.emit(idx, idx, [Qt.DisplayRole, ROLE_ROW])
        return True

    def set_active_index(self, segment_index: int) -> int:
        try:
            parsed = int(segment_index)
        except (TypeError, ValueError):
            parsed = -1
        target = parsed if parsed >= 0 else -1
        if target == self._active_index:
            return self._index_to_row.get(target, -1)
        prev = self._active_index
        self._active_index = target
        for seg in (prev, target):
            r_idx = self._index_to_row.get(seg)
            if r_idx is not None:
                idx = self.index(r_idx, 0)
                self.dataChanged.emit(idx, idx, [ROLE_IS_ACTIVE])
        return self._index_to_row.get(target, -1)

    def set_selected_index(self, segment_index: int) -> int:
        try:
            parsed = int(segment_index)
        except (TypeError, ValueError):
            parsed = -1
        target = parsed if parsed >= 0 else -1
        if target == self._selected_index:
            return self._index_to_row.get(target, -1)
        prev = self._selected_index
        self._selected_index = target
        for seg in (prev, target):
            r_idx = self._index_to_row.get(seg)
            if r_idx is not None:
                idx = self.index(r_idx, 0)
                self.dataChanged.emit(idx, idx, [ROLE_IS_SELECTED])
        return self._index_to_row.get(target, -1)

    def row_for_segment_index(self, segment_index: int) -> int:
        return self._index_to_row.get(int(segment_index), -1)

    def segment_index_for_row(self, row: int) -> int:
        if 0 <= row < len(self._rows):
            return int(self._rows[row].get("segment_index", row))
        return -1

    def total_count(self) -> int:
        return len(self._all_rows)

    def clear(self) -> None:
        had_rows = bool(self._rows)
        if had_rows:
            self.beginResetModel()
        self._active_index = -1
        self._selected_index = -1
        self._all_rows = []
        self._rows = []
        self._index_to_row = {}
        self._rows_signature = ()
        if had_rows:
            self.endResetModel()


class SubtitleListDelegate(QStyledItemDelegate):
    """Paints each subtitle cue as a crisp dark CapCut-style card."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._compact = False
        self._row_height = 76

    def set_compact(self, compact: bool) -> None:
        self._compact = bool(compact)
        self._row_height = 58 if self._compact else 76

    def sizeHint(self, option, index) -> QSize:
        return QSize(max(120, option.rect.width()), self._row_height)

    def paint(self, painter: QPainter, option, index) -> None:
        row = index.data(ROLE_ROW) or {}
        is_active = bool(index.data(ROLE_IS_ACTIVE))
        is_selected = bool(index.data(ROLE_IS_SELECTED))
        hovered = bool(option.state & QStyle.State_MouseOver)

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)

        rect = QRectF(option.rect).adjusted(3, 4, -3, -4)
        if is_active:
            bg_color = QColor("#133246")
            border_color = QColor("#4ecdc4")
        elif is_selected:
            bg_color = QColor("#182b42")
            border_color = QColor("#4ecdc4")
        elif hovered:
            bg_color = QColor("#152438")
            border_color = QColor("#2e4a69")
        else:
            bg_color = QColor("#0f1a2b")
            border_color = QColor("#1c3048")

        painter.setPen(QPen(border_color, 1.0))
        painter.setBrush(bg_color)
        painter.drawRoundedRect(rect, 8.0, 8.0)

        if is_active:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor("#4ecdc4"))
            accent_rect = QRectF(rect.left() + 1.5, rect.top() + 5.0, 3.0, max(6.0, rect.height() - 10.0))
            painter.drawRoundedRect(accent_rect, 1.5, 1.5)

        left_pad = 11.0
        right_pad = 9.0
        top_y = rect.top() + (6.0 if self._compact else 7.0)
        header_h = 16.0 if self._compact else 17.0

        seg_idx = int(row.get("segment_index", index.row()))
        pill_text = f"#{seg_idx + 1}"

        meta_font = QFont(option.font)
        meta_font.setPointSizeF(8.5)
        meta_font.setBold(True)
        meta_fm = QFontMetrics(meta_font)
        pill_w = max(24.0, float(meta_fm.horizontalAdvance(pill_text)) + 10.0)
        pill_rect = QRectF(rect.left() + left_pad, top_y, pill_w, header_h)

        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#4ecdc4") if is_active else QColor("#1a3048"))
        painter.drawRoundedRect(pill_rect, 4.0, 4.0)

        painter.setFont(meta_font)
        painter.setPen(QColor("#0a101e") if is_active else QColor("#8ad7ff"))
        painter.drawText(pill_rect, Qt.AlignCenter, pill_text)

        # Draw right-side compact badges right-to-left
        right_cursor = rect.right() - right_pad
        badges: list[tuple[str, QColor, QColor]] = []
        if bool(row.get("_tts_dirty", False)):
            badges.append(("⚡ TTS", QColor("#3a2a12"), QColor("#fbbf24")))

        ext_dur = float(row.get("extended_duration", 0.0) or 0.0)
        if ext_dur > 0.0:
            warp_type = str(row.get("warp_type", "") or "").lower()
            warp_label = "Freeze" if "freeze" in warp_type else "Slow"
            badges.append((warp_label, QColor("#1b2f47"), QColor("#7dd3fc")))

        speaker = str(row.get("speaker", "") or "").strip()
        if speaker:
            sp_color = QColor.fromHsv(speaker_timeline_hue(speaker), 155, 205)
            sp_bg = QColor(sp_color.red(), sp_color.green(), sp_color.blue(), 48)
            sp_fg = sp_color.lighter(115)
            badges.append((speaker, sp_bg, sp_fg))

        badge_font = QFont(option.font)
        badge_font.setPointSizeF(8.0)
        badge_font.setBold(False)
        badge_fm = QFontMetrics(badge_font)
        painter.setFont(badge_font)

        for label, b_bg, b_fg in badges:
            avail_w = right_cursor - (pill_rect.right() + 70.0)
            if avail_w < 28.0:
                break
            elided_badge = badge_fm.elidedText(label, Qt.ElideRight, int(min(96.0, avail_w - 10.0)))
            bw = float(badge_fm.horizontalAdvance(elided_badge)) + 10.0
            b_rect = QRectF(right_cursor - bw, top_y, bw, header_h)
            painter.setPen(Qt.NoPen)
            painter.setBrush(b_bg)
            painter.drawRoundedRect(b_rect, 4.0, 4.0)
            painter.setPen(b_fg)
            painter.drawText(b_rect, Qt.AlignCenter, elided_badge)
            right_cursor = b_rect.left() - 4.0

        # Timestamp between index pill and right badges
        time_font = QFont(option.font)
        time_font.setPointSizeF(8.5)
        time_font.setBold(False)
        time_fm = QFontMetrics(time_font)
        painter.setFont(time_font)
        painter.setPen(QColor("#7fa6cb"))

        start_s = _format_cue_time(row.get("start", 0.0))
        end_s = _format_cue_time(row.get("end", 0.0))
        time_str = f"{start_s} \u2192 {end_s}"
        time_left = pill_rect.right() + 7.0
        time_w = max(0.0, right_cursor - time_left)
        if time_w > 12.0:
            time_rect = QRectF(time_left, top_y, time_w, header_h)
            elided_time = time_fm.elidedText(time_str, Qt.ElideRight, int(time_w))
            painter.drawText(time_rect, Qt.AlignVCenter | Qt.AlignLeft, elided_time)

        # Primary and optional secondary text lines
        translated = str(row.get("translated", "") or "").replace("\n", " ").strip()
        original = str(row.get("original", "") or "").replace("\n", " ").strip()
        primary = translated or original

        text_left = rect.left() + left_pad
        text_w = max(10.0, rect.right() - right_pad - text_left)
        primary_top = top_y + header_h + 5.0

        primary_font = QFont(option.font)
        primary_font.setPointSizeF(10.0 if not self._compact else 9.5)
        primary_font.setBold(is_active or is_selected)
        primary_fm = QFontMetrics(primary_font)
        painter.setFont(primary_font)
        painter.setPen(QColor("#f4f9ff"))

        show_secondary = (
            not self._compact
            and bool(translated)
            and bool(original)
            and translated != original
        )
        if show_secondary:
            primary_h = 17.0
            primary_rect = QRectF(text_left, primary_top, text_w, primary_h)
            elided_primary = primary_fm.elidedText(translated, Qt.ElideRight, int(text_w))
            painter.drawText(primary_rect, Qt.AlignVCenter | Qt.AlignLeft, elided_primary)

            sec_top = primary_top + primary_h + 4.0
            sec_h = max(13.0, rect.bottom() - sec_top - 4.0)
            sec_font = QFont(option.font)
            sec_font.setPointSizeF(8.8)
            sec_font.setBold(False)
            sec_fm = QFontMetrics(sec_font)
            painter.setFont(sec_font)
            painter.setPen(QColor("#8aa4c2"))
            sec_rect = QRectF(text_left, sec_top, text_w, sec_h)
            elided_sec = sec_fm.elidedText(original, Qt.ElideRight, int(text_w))
            painter.drawText(sec_rect, Qt.AlignVCenter | Qt.AlignLeft, elided_sec)
        else:
            primary_h = max(18.0, rect.bottom() - primary_top - 5.0)
            primary_rect = QRectF(text_left, primary_top, text_w, primary_h)
            elided_primary = primary_fm.elidedText(primary, Qt.ElideRight, int(text_w))
            painter.drawText(primary_rect, Qt.AlignVCenter | Qt.AlignLeft, elided_primary)

        painter.restore()


class SubtitleListView(QListView):
    """Virtualized CapCut-style scroll list for subtitle cues."""

    segmentClicked = Signal(int)
    segmentDoubleClicked = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = SubtitleListModel(self)
        self._delegate = SubtitleListDelegate(self)
        self.setModel(self._model)
        self.setItemDelegate(self._delegate)

        self.setUniformItemSizes(True)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.NoFocus)

        self._user_scroll_until = 0.0
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setMinimumHeight(140)
        self.setMaximumHeight(16777215)
        self.setStyleSheet(
            """
            QListView {
                background-color: #0b1422;
                border: 1px solid #1b2f48;
                border-radius: 8px;
                padding: 5px 4px;
                outline: none;
            }
            QListView::item {
                background: transparent;
                border: none;
                padding: 0px;
            }
            QListView::item:hover,
            QListView::item:selected {
                background: transparent;
                border: none;
            }
            QScrollBar:vertical {
                background: transparent;
                width: 7px;
                margin: 3px 1px 3px 1px;
            }
            QScrollBar::handle:vertical {
                background: #2b4564;
                border-radius: 3px;
                min-height: 24px;
            }
            QScrollBar::handle:vertical:hover {
                background: #3d628d;
            }
            QScrollBar::add-line:vertical,
            QScrollBar::sub-line:vertical,
            QScrollBar::add-page:vertical,
            QScrollBar::sub-page:vertical {
                background: none;
                height: 0px;
            }
            """
        )

        self.clicked.connect(self._on_index_clicked)
        self.doubleClicked.connect(self._on_index_double_clicked)
        sb = self.verticalScrollBar()
        if sb is not None:
            sb.sliderPressed.connect(self._mark_user_scroll)

    def _mark_user_scroll(self) -> None:
        self._user_scroll_until = time.monotonic() + 2.0

    def wheelEvent(self, event) -> None:
        self._mark_user_scroll()
        super().wheelEvent(event)

    def _on_index_clicked(self, index: QModelIndex) -> None:
        if not index.isValid():
            return
        seg_idx = self._model.segment_index_for_row(index.row())
        if seg_idx >= 0:
            self.segmentClicked.emit(seg_idx)

    def _on_index_double_clicked(self, index: QModelIndex) -> None:
        if not index.isValid():
            return
        seg_idx = self._model.segment_index_for_row(index.row())
        if seg_idx >= 0:
            self.segmentDoubleClicked.emit(seg_idx)

    def set_compact(self, compact: bool) -> None:
        self._delegate.set_compact(compact)
        self.setMinimumHeight(110 if compact else 140)
        self.setMaximumHeight(16777215)
        self.doItemsLayout()

    def set_rows(self, rows: list[dict]) -> bool:
        return self._model.set_rows(rows)

    def set_filter(self, query: str = "", mode: str = "all") -> bool:
        return self._model.set_filter(query, mode)

    def visible_count(self) -> int:
        return self._model.rowCount()

    def total_count(self) -> int:
        return self._model.total_count()

    def update_row(self, segment_index: int, row: dict) -> bool:
        return self._model.update_row(segment_index, row)

    def set_active_index(self, segment_index: int, *, auto_scroll: bool = True) -> None:
        m_row = self._model.set_active_index(segment_index)
        if auto_scroll and m_row >= 0:
            self._ensure_model_row_visible(m_row, respect_user_scroll=True)

    def set_selected_index(self, segment_index: int, *, ensure_visible: bool = False) -> None:
        m_row = self._model.set_selected_index(segment_index)
        if ensure_visible and m_row >= 0:
            self._ensure_model_row_visible(m_row, respect_user_scroll=False)

    def clear(self) -> None:
        self._model.clear()

    def row_count(self) -> int:
        return self._model.rowCount()

    def model_obj(self) -> SubtitleListModel:
        return self._model

    def _ensure_model_row_visible(self, model_row: int, *, respect_user_scroll: bool) -> None:
        if not (0 <= model_row < self._model.rowCount()):
            return
        if respect_user_scroll and time.monotonic() < self._user_scroll_until:
            return
        idx = self._model.index(model_row, 0)
        v_rect = self.visualRect(idx)
        vp_rect = self.viewport().rect()
        if v_rect.isValid() and not vp_rect.contains(v_rect):
            self.scrollTo(idx, QAbstractItemView.EnsureVisible)

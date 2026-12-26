import os

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from runtime_paths import workspace_root as default_workspace_root
from services import ResourceDownloadService
from ui.help import bind_help, create_help_button

try:
    from i18n import t
except ImportError:
    from ui.i18n import t


_STATUS_STYLES = {
    "installed": ("✓", "Installed", "#7bf5c1", "#144532", "#3ddc97"),
    "partial":   ("◐", "Partial", "#ffd278", "#4a3714", "#f5b942"),
    "missing":   ("⬇", "Not downloaded", "#ff9999", "#4f1c25", "#ff6b6b"),
}

_CARD_STATUS_STYLES = {
    "installed": "QFrame#resourceCard { background-color: #102620; border: 1px solid #266048; border-left: 4px solid #3ddc97; border-radius: 10px; }",
    "partial":   "QFrame#resourceCard { background-color: #241f13; border: 1px solid #7d5f23; border-left: 4px solid #f5b942; border-radius: 10px; }",
    "missing":   "QFrame#resourceCard { background-color: #26161d; border: 1px solid #823844; border-left: 4px solid #ff6b6b; border-radius: 10px; }",
}


def _status_pill_widget(status_key: str, parent: QWidget, label_override: str = "") -> QLabel:
    status = str(status_key or "").strip().lower()
    if status not in _STATUS_STYLES:
        status = "missing"
    icon, default_label, fg, bg, border = _STATUS_STYLES[status]
    raw_override = str(label_override or "").strip()
    if not raw_override:
        label = t(default_label)
    elif status == "installed" and raw_override.lower() in {"ready", "installed"}:
        label = t("Installed")
    elif status == "missing" and raw_override.lower() in {"missing", "not downloaded"}:
        label = t("Not downloaded")
    else:
        label = t(raw_override)
    pill = QLabel(f"{icon} {label}", parent)
    pill.setAlignment(Qt.AlignCenter)
    pill.setStyleSheet(
        f"color: {fg}; background-color: {bg}; border: 1.5px solid {border};"
        f" border-radius: 11px; padding: 3px 12px; font-weight: 700; font-size: 12px;"
    )
    pill.setFixedHeight(26)
    return pill


def _apply_card_status_style(card: QFrame, status_key: str) -> None:
    status = str(status_key or "").strip().lower()
    if status not in _CARD_STATUS_STYLES:
        status = "missing"
    card.setProperty("resourceStatus", status)
    card.setStyleSheet(_CARD_STATUS_STYLES[status])


def _open_url(url: str) -> bool:
    target = str(url or "").strip()
    if not target:
        return False
    if "huggingface.co" in target and "/tree/" in target:
        path_part = target.split("/tree/", 1)[1]
        ext = os.path.splitext(path_part)[1].lower()
        if ext in (".zip", ".tar", ".bz2", ".gz", ".7z", ".onnx", ".bin", ".txt", ".json"):
            target = target.replace("/tree/", "/blob/", 1)
    return QDesktopServices.openUrl(QUrl(target))


def _open_folder_dialog(gui_parent, path: str) -> None:
    target = str(path or "").strip()
    if not target:
        return
    from PySide6.QtWidgets import QMessageBox
    try:
        os.makedirs(target, exist_ok=True)
        os.startfile(os.path.abspath(target))
    except Exception as exc:
        QMessageBox.critical(gui_parent, t("Error"), f"{t('Could not open folder:')}\n{exc}")


def open_resource_manager(workspace_root: str = None, parent=None,
                          on_finished=None, initial_tab: str | None = None):
    if workspace_root is None:
        workspace_root = default_workspace_root()

    service = ResourceDownloadService(workspace_root)

    dialog = QDialog(parent)
    bind_help(dialog, "resource_manager.dialog")
    if hasattr(parent, "light_window_icon") and parent.light_window_icon and not parent.light_window_icon.isNull():
        dialog.setWindowIcon(parent.light_window_icon)
    dialog.setWindowTitle(t("Manage Resources"))
    dialog.setModal(True)
    dialog.resize(820, 580)
    dialog.setStyleSheet("""
        QDialog { background-color: #0f1724; }
        QLabel { color: #d7e3f4; background-color: transparent; }
        QLabel#resourceTitle { color: #f8fbff; font-size: 16px; font-weight: 700; }
        QLabel#resourceHint { color: #9fb3ca; font-size: 12px; }
        QWidget#resourceContent { background-color: transparent; }
        QScrollArea { border: none; background-color: #0f1724; }
        QTabWidget::pane { border: none; }
        QTabBar::tab {
            background: #17263a; color: #9fb3ca; padding: 8px 18px;
            border-top-left-radius: 7px; border-top-right-radius: 7px; margin-right: 4px;
        }
        QTabBar::tab:selected { background: #223b58; color: #8ad7ff; }
        QFrame#resourceCard { background-color: #132033; border: 1px solid #2f4868; border-radius: 12px; }
        QPushButton {
            background-color: #22344d; color: #f8fbff; border: 1px solid #34506f;
            border-radius: 8px; padding: 6px 14px; font-weight: 600; min-width: 90px;
        }
        QPushButton:hover { background-color: #29405d; }
        QPushButton:disabled { color: #8ea3bb; background-color: #182636; border-color: #29405d; }
        QPushButton#primaryBtn {
            background-color: #1a3a5c; color: #8ad7ff; border: 1px solid #4ecdc4;
            font-weight: 700;
        }
        QPushButton#primaryBtn:hover { background-color: #224a6e; }
        QFrame#resourceSummaryBar {
            background-color: #132033; border: 1px solid #28415e; border-radius: 10px;
        }
        QLabel#summaryInstalledPill {
            background-color: #143225; color: #9bf0c0; border: 1px solid #2e6e50;
            border-radius: 999px; padding: 3px 10px; font-size: 12px; font-weight: 700;
        }
        QLabel#summaryMissingPill {
            background-color: #352319; color: #ffd08a; border: 1px solid #7a4d2b;
            border-radius: 999px; padding: 3px 10px; font-size: 12px; font-weight: 700;
        }
        QPushButton#filterPillBtn {
            background-color: #17263a; color: #9fb3ca; border: 1px solid #2d4766;
            border-radius: 8px; padding: 4px 12px; font-size: 12px; font-weight: 600; min-width: 0px;
        }
        QPushButton#filterPillBtn:hover { background-color: #20344d; color: #d7e3f4; }
        QPushButton#filterPillBtn:checked {
            background-color: #1a3a5c; color: #8ad7ff; border: 1px solid #4ecdc4; font-weight: 700;
        }
        QFrame#resourceNotesCard {
            background-color: #101d2e; border: 1px solid #26415e; border-radius: 10px;
        }
    """)

    layout = QVBoxLayout(dialog)
    layout.setContentsMargins(18, 18, 18, 18)
    layout.setSpacing(12)

    title_row = QHBoxLayout()
    title = QLabel(t("Manage Resources"), dialog)
    title.setObjectName("resourceTitle")
    title_row.addWidget(title, 1)
    title_row.addWidget(create_help_button(dialog, "resource_manager.dialog"))
    layout.addLayout(title_row)

    hint = QLabel(
        t(
            "Each resource shows its target folder and download link. "
            "Use 'Download' for supported resources or download the file yourself "
            "and drop it into the target folder. Use 'Refresh' to re-check status."
        ),
        dialog,
    )
    hint.setObjectName("resourceHint")
    hint.setWordWrap(True)
    layout.addWidget(hint)

    summary_bar = QFrame(dialog)
    summary_bar.setObjectName("resourceSummaryBar")
    summary_layout = QHBoxLayout(summary_bar)
    summary_layout.setContentsMargins(12, 8, 12, 8)
    summary_layout.setSpacing(8)

    installed_pill = QLabel(t("Installed: {count}", count=0), summary_bar)
    installed_pill.setObjectName("summaryInstalledPill")
    summary_layout.addWidget(installed_pill)

    missing_pill = QLabel(t("Not downloaded: {count}", count=0), summary_bar)
    missing_pill.setObjectName("summaryMissingPill")
    summary_layout.addWidget(missing_pill)

    summary_layout.addStretch(1)

    filter_group = QButtonGroup(dialog)
    filter_group.setExclusive(True)
    btn_all = QPushButton(t("All"), summary_bar)
    btn_installed = QPushButton(t("Installed"), summary_bar)
    btn_missing = QPushButton(t("Not downloaded"), summary_bar)
    for filter_btn in (btn_all, btn_installed, btn_missing):
        filter_btn.setObjectName("filterPillBtn")
        filter_btn.setCheckable(True)
        filter_group.addButton(filter_btn)
        summary_layout.addWidget(filter_btn)
    btn_all.setChecked(True)
    layout.addWidget(summary_bar)

    dialog._summary_installed_label = installed_pill
    dialog._summary_missing_label = missing_pill
    dialog._filter_buttons = {
        "all": btn_all,
        "installed": btn_installed,
        "missing": btn_missing,
    }
    dialog._filter_mode = "all"

    notes_card = QFrame(dialog)
    notes_card.setObjectName("resourceNotesCard")
    notes_layout = QVBoxLayout(notes_card)
    notes_layout.setContentsMargins(12, 8, 12, 8)
    notes_layout.setSpacing(4)

    cpu_note_label = QLabel(
        t("Ready on CPU: SenseVoice, RapidOCR, and Default Vietnamese Voice are bundled — you can start right away."),
        notes_card,
    )
    cpu_note_label.setWordWrap(True)
    cpu_note_label.setStyleSheet("color: #cfe6ff; font-size: 12px;")
    notes_layout.addWidget(cpu_note_label)

    gpu_note_label = QLabel(
        t("NVIDIA GPU note: to enable GPU mode for faster Whisper, OmniVoice & Local AI, download the GPU Acceleration Pack (CUDA 12.8, ~1.6 GB) below."),
        notes_card,
    )
    gpu_note_label.setWordWrap(True)
    gpu_note_label.setStyleSheet("color: #ffd08a; font-size: 12px; font-weight: 600;")
    notes_layout.addWidget(gpu_note_label)
    dialog._gpu_note_label = gpu_note_label

    optional_note_label = QLabel(
        t("Optional models: Whisper, VieNeu-TTS, OmniVoice, and Speaker Diarization only need to be downloaded when you use them."),
        notes_card,
    )
    optional_note_label.setWordWrap(True)
    optional_note_label.setStyleSheet("color: #9fb3ca; font-size: 11px;")
    notes_layout.addWidget(optional_note_label)
    layout.addWidget(notes_card)

    tabs = QTabWidget(dialog)
    tabs.setObjectName("resourceTabs")
    layout.addWidget(tabs, 1)
    scroll = QScrollArea(tabs)
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(QFrame.NoFrame)
    tabs.addTab(scroll, t("Resources"))

    content = QWidget(dialog)
    content.setObjectName("resourceContent")
    content_layout = QVBoxLayout(content)
    content_layout.setContentsMargins(0, 0, 0, 0)
    content_layout.setSpacing(10)
    scroll.setWidget(content)

    omni_scroll = QScrollArea(tabs)
    omni_scroll.setWidgetResizable(True)
    omni_scroll.setFrameShape(QFrame.NoFrame)
    omni_content = QWidget()
    omni_content.setObjectName("resourceContent")
    omni_layout = QVBoxLayout(omni_content)
    omni_layout.setContentsMargins(0, 0, 0, 0)
    omni_layout.setSpacing(10)
    omni_scroll.setWidget(omni_content)
    tabs.addTab(omni_scroll, "OmniVoice")

    local_ai_scroll = QScrollArea(tabs)
    local_ai_scroll.setWidgetResizable(True)
    local_ai_scroll.setFrameShape(QFrame.NoFrame)
    local_ai_content = QWidget()
    local_ai_content.setObjectName("resourceContent")
    local_ai_layout = QVBoxLayout(local_ai_content)
    local_ai_layout.setContentsMargins(0, 0, 0, 0)
    local_ai_layout.setSpacing(10)
    local_ai_scroll.setWidget(local_ai_content)
    tabs.addTab(local_ai_scroll, t("Local AI Translation"))

    dialog._resource_rows = {}
    dialog._resource_sections = []
    empty_labels = {"main": None, "omni": None, "local_ai": None}
    filter_state = {"was_filtered": False}
    download_worker = [None]
    active_resource_id = [""]
    download_state = {"running": False}

    def _show_status_pill(row, status_key: str, status_label: str = ""):
        new_pill = _status_pill_widget(status_key, dialog, status_label)
        row["header_row"].replaceWidget(row["status_pill"], new_pill)
        row["status_pill"].deleteLater()
        row["status_pill"] = new_pill
        row["status_pill"].show()

    def _set_download_button(row, *, active: bool = False, message: str = ""):
        button = row.get("download_btn") if row else None
        if button is None:
            return
        if active:
            button.setEnabled(False)
            button.setText(str(message or t("Downloading...")))
        else:
            button.setEnabled(bool(row.get("download_supported", False)))
            is_installed = row.get("item", {}).get("status") == "installed"
            if is_installed:
                button.setText(t("Re-download"))
                button.setObjectName("")
            else:
                button.setText(t(str(row.get("download_label", "Download"))))
                button.setObjectName("primaryBtn")
            button.style().unpolish(button)
            button.style().polish(button)

    def _on_download_progress(percent: int, message: str):
        resource_id = active_resource_id[0]
        row = dialog._resource_rows.get(resource_id)
        if row is None:
            return
        try:
            value = int(percent)
        except (TypeError, ValueError):
            value = -1
        if message:
            _set_download_button(row, active=True, message=message)
        elif value >= 0:
            _set_download_button(row, active=True, message=f"{t('Downloading...')} {max(0, min(100, value))}%")
        else:
            _set_download_button(row, active=True, message=t("Downloading..."))

    def _on_download_finished(resource_id: str, error: str):
        download_worker[0] = None
        download_state["running"] = False
        active_resource_id[0] = ""
        row = dialog._resource_rows.get(resource_id)
        if row is not None:
            _set_download_button(row, active=False)
        if error:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(
                dialog,
                t("Resource Download Failed"),
                t("Could not download {resource_id}.\n\n{error}", resource_id=resource_id, error=error),
            )
            return
        _refresh()
        if on_finished:
            try:
                on_finished()
            except Exception:
                pass

    def _start_download(resource_id: str):
        rid = str(resource_id or "").strip()
        if not rid:
            return
        if download_state["running"]:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(
                dialog,
                t("Download in Progress"),
                t("Another resource is already downloading. Please wait for it to finish."),
            )
            return
        row = dialog._resource_rows.get(rid)
        if row is None or not row.get("download_supported", False):
            return
        try:
            from worker_adapters.processing_workers import ResourceDownloadWorker
        except Exception as exc:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(dialog, t("Resource Download"), f"{t('Download worker is unavailable:')}\n\n{exc}")
            return

        download_state["running"] = True
        active_resource_id[0] = rid
        _set_download_button(row, active=True)
        worker = ResourceDownloadWorker(workspace_root, rid)
        worker.progress.connect(_on_download_progress)
        worker.finished.connect(_on_download_finished)
        download_worker[0] = worker
        worker.start()

    def _add_card(item, target_layout, *, tab: str = "main"):
        card = QFrame(dialog)
        card.setObjectName("resourceCard")
        _apply_card_status_style(card, item.get("status", "missing"))
        outer = QVBoxLayout(card)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(6)

        header_row = QHBoxLayout()
        header_row.setSpacing(8)
        name_label = QLabel(t(str(item.get("name", item.get("id", "Resource")))), dialog)
        name_label.setStyleSheet("color: #f8fbff; font-weight: 700; font-size: 14px; background-color: transparent;")
        header_row.addWidget(name_label, 1)

        required_for = str(item.get("required_for", "") or "").strip()
        if required_for:
            required_label = QLabel(t("Required for {required_for}", required_for=t(required_for)), dialog)
            required_label.setStyleSheet(
                "color: #ffd28a; font-size: 10px; font-weight: 700; "
                "background-color: #4a3520; border: 1px solid #8b6734; "
                "border-radius: 6px; padding: 2px 6px;"
            )
            header_row.addWidget(required_label, 0, Qt.AlignVCenter)

        status_pill = _status_pill_widget(
            item.get("status", "missing"),
            dialog,
            item.get("status_label", ""),
        )
        header_row.addWidget(status_pill, 0, Qt.AlignVCenter | Qt.AlignRight)

        outer.addLayout(header_row)

        description = str(item.get("description", "")).strip()
        if description:
            desc_label = QLabel(t(description), dialog)
            desc_label.setWordWrap(True)
            desc_label.setStyleSheet("color: #c0d0e3; font-size: 12px; background-color: transparent;")
            outer.addWidget(desc_label)

        target_dir = str(item.get("target_dir", "")).strip()
        if target_dir:
            path_row = QHBoxLayout()
            path_row.setSpacing(6)
            path_label = QLabel(t("Target folder:"), dialog)
            path_label.setStyleSheet("color: #8ea3bb; font-size: 11px; background-color: transparent;")
            path_value = QLabel(target_dir, dialog)
            path_value.setStyleSheet("color: #d7e3f4; font-size: 11px; font-family: monospace; background-color: transparent;")
            path_value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            path_value.setWordWrap(True)
            path_row.addWidget(path_label, 0)
            path_row.addWidget(path_value, 1)
            outer.addLayout(path_row)

        expected = str(item.get("expected_filename", "")).strip()
        if expected:
            file_row = QHBoxLayout()
            file_row.setSpacing(6)
            file_caption = QLabel(t("Expected file:"), dialog)
            file_caption.setStyleSheet("color: #8ea3bb; font-size: 11px; background-color: transparent;")
            file_value = QLabel(expected, dialog)
            file_value.setStyleSheet("color: #d7e3f4; font-size: 11px; font-family: monospace; background-color: transparent;")
            file_value.setTextInteractionFlags(Qt.TextSelectableByMouse)
            file_value.setWordWrap(True)
            file_row.addWidget(file_caption, 0)
            file_row.addWidget(file_value, 1)
            outer.addLayout(file_row)

        button_row = QHBoxLayout()
        button_row.setSpacing(8)
        button_row.addStretch(1)

        resource_id = str(item.get("id", "") or "").strip()
        download_supported = bool(
            item.get("auto_download_supported", False)
            and service.supports_auto_download(resource_id)
        )
        resource_download_btn = None
        if resource_id.startswith("translate:index-translate-2b-"):
            download_label = "Download Model"
        elif resource_id.startswith("translate:llama-runtime-"):
            download_label = "Download Runtime"
        else:
            download_label = {
                "whisper:base": "Download Whisper",
                "whisper:small": "Download Whisper",
                "whisper:medium": "Download Whisper",
                "whisper:turbo": "Download Whisper",
                "whisper:large-v3": "Download Whisper",
                "cuda:whisper": "Download GPU Pack",
                "sensevoice:model": "Download SenseVoice",
                "ocr:engine": "Download Rapid OCR",
                "diarization:model": "Download Speaker Model",
                "voice:pack": "Download Voices",
                "voice:pack-en": "Download Voices",
                "voice:vieneu": "Download VieNeu Models",
            }.get(resource_id, "Download")

        # 1. One-click download button (primary when missing, subtle when already installed)
        is_installed = item.get("status") == "installed"
        if download_supported:
            btn_text = t("Re-download") if is_installed else t(download_label)
            resource_download_btn = QPushButton(btn_text, dialog)
            if not is_installed:
                resource_download_btn.setObjectName("primaryBtn")
            resource_download_btn.setToolTip(t("Download this resource into the target folder"))
            resource_download_btn.clicked.connect(
                lambda _checked=False, rid=item["id"]: _start_download(rid)
            )
            button_row.addWidget(resource_download_btn)

        # 2. Secondary Open Download Page button
        download_url = str(item.get("open_url", "") or item.get("download_url", "")).strip()
        download_btn = QPushButton(t("Open Download Page"), dialog)
        if not download_supported:
            download_btn.setObjectName("primaryBtn")
        download_btn.setEnabled(bool(download_url))
        if download_url:
            download_btn.setToolTip(download_url)
        download_btn.clicked.connect(
            lambda _checked=False, url=download_url: _open_url(url)
        )
        button_row.addWidget(download_btn)

        # 3. Open Storage Folder button
        open_folder_btn = QPushButton(t("Open Storage Folder"), dialog)
        open_folder_btn.setEnabled(bool(target_dir))
        open_folder_btn.clicked.connect(
            lambda _checked=False, p=target_dir: _open_folder_dialog(dialog, p)
        )
        button_row.addWidget(open_folder_btn)

        outer.addLayout(button_row)

        target_layout.addWidget(card)
        dialog._resource_rows[item["id"]] = {
            "item": item,
            "card": card,
            "tab": tab,
            "name_label": name_label,
            "status_pill": status_pill,
            "header_row": header_row,
            "download_btn": resource_download_btn,
            "download_supported": download_supported,
            "download_label": download_label,
        }

    def _format_section_title(section_entry, expanded: bool) -> str:
        arrow = "▼ " if expanded else "▶ "
        base = t(section_entry["title_key"])
        total = int(section_entry.get("total_count", 0) or 0)
        installed = int(section_entry.get("installed_count", 0) or 0)
        if total <= 0:
            return arrow + base
        if installed == total:
            return f"{arrow}{base}  ({installed}/{total} {t('Installed')})"
        missing_count = total - installed
        return f"{arrow}{base}  ({installed}/{total} {t('Installed')} · {missing_count} {t('Not downloaded')})"

    def _make_section(title_text, expanded):
        wrapper = QFrame()
        wrapper.setObjectName("statusCard")
        wrapper.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        wrapper_layout = QVBoxLayout(wrapper)
        wrapper_layout.setContentsMargins(8, 2, 8, 2)
        wrapper_layout.setSpacing(0)

        btn = QToolButton()
        btn.setCheckable(True)
        btn.setChecked(expanded)
        btn.setToolButtonStyle(Qt.ToolButtonTextOnly)
        btn.setStyleSheet("QToolButton { text-align: left; font-weight: 700; color: #8ad7ff; border: none; padding: 2px 4px; margin: 0; }")

        inner = QWidget()
        inner.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        inner_layout = QVBoxLayout(inner)
        inner_layout.setContentsMargins(0, 0, 0, 4)
        inner_layout.setSpacing(2)
        inner.setVisible(expanded)
        if not expanded:
            inner.setMaximumHeight(0)

        section_entry = {
            "wrapper": wrapper,
            "btn": btn,
            "inner": inner,
            "resource_ids": [],
            "default_expanded": bool(expanded),
            "title_key": title_text,
            "installed_count": 0,
            "total_count": 0,
        }
        btn.setText(_format_section_title(section_entry, expanded))
        btn.toggled.connect(lambda c, s=section_entry: (
            s["btn"].setText(_format_section_title(s, c)),
            s["inner"].setVisible(c),
            s["inner"].setMaximumHeight(16777215 if c else 0),
        ))
        wrapper_layout.addWidget(btn)
        wrapper_layout.addWidget(inner)
        dialog._resource_sections.append(section_entry)
        return wrapper, inner_layout, section_entry

    def _apply_filter(mode: str | None = None):
        if mode is not None:
            active_mode = mode if mode in dialog._filter_buttons else "all"
            dialog._filter_mode = active_mode
        else:
            active_mode = dialog._filter_mode if dialog._filter_mode in dialog._filter_buttons else "all"
            dialog._filter_mode = active_mode

        target_btn = dialog._filter_buttons.get(active_mode)
        if target_btn is not None and not target_btn.isChecked():
            target_btn.setChecked(True)

        visible_by_id = {}
        tab_any_visible = {"main": False, "omni": False, "local_ai": False}
        for resource_id, row in dialog._resource_rows.items():
            status = str(row.get("item", {}).get("status", "missing")).strip().lower()
            visible = (
                active_mode == "all"
                or (active_mode == "installed" and status == "installed")
                or (active_mode == "missing" and status != "installed")
            )
            visible_by_id[resource_id] = visible
            card = row.get("card")
            if card is not None:
                card.setVisible(visible)
            if visible:
                tab_key = row.get("tab", "main")
                tab_any_visible[tab_key] = True

        for section in dialog._resource_sections:
            visible_count = sum(1 for rid in section.get("resource_ids", []) if visible_by_id.get(rid, False))
            if visible_count == 0:
                section["wrapper"].setVisible(False)
            else:
                section["wrapper"].setVisible(True)
                if active_mode != "all":
                    section["btn"].setChecked(True)
                elif filter_state["was_filtered"]:
                    section["btn"].setChecked(section["default_expanded"])

        filter_state["was_filtered"] = (active_mode != "all")

        for tab_key, empty_label in empty_labels.items():
            if empty_label is not None:
                empty_label.setVisible(not tab_any_visible.get(tab_key, False))

    dialog._apply_filter = _apply_filter
    for _mode, _filter_btn in dialog._filter_buttons.items():
        _filter_btn.clicked.connect(lambda _checked=False, m=_mode: _apply_filter(m))

    def _update_summary_and_notes(all_resources):
        items = list(all_resources or [])
        installed_count = sum(
            1 for item in items
            if str(item.get("status", "missing")).strip().lower() == "installed"
        )
        missing_count = len(items) - installed_count
        installed_pill.setText(t("Installed: {count}", count=installed_count))
        missing_pill.setText(t("Not downloaded: {count}", count=missing_count))

        status_by_id = {
            str(item.get("id", "")).strip(): str(item.get("status", "missing")).strip().lower()
            for item in items
            if item.get("id")
        }
        for rid, row in dialog._resource_rows.items():
            status_by_id[rid] = str(
                row.get("item", {}).get("status", status_by_id.get(rid, "missing"))
            ).strip().lower()
        for section_entry in dialog._resource_sections:
            rids = section_entry.get("resource_ids", [])
            section_entry["total_count"] = len(rids)
            section_entry["installed_count"] = sum(
                1 for rid in rids if status_by_id.get(rid, "missing") == "installed"
            )
            section_entry["btn"].setText(
                _format_section_title(section_entry, section_entry["btn"].isChecked())
            )

        cuda_item = next(
            (item for item in items if str(item.get("id", "")).strip() == "cuda:whisper"),
            None,
        )
        cuda_installed = (
            cuda_item is not None
            and str(cuda_item.get("status", "missing")).strip().lower() == "installed"
        )
        if cuda_installed:
            gpu_note_label.setStyleSheet("color: #9bf0c0; font-size: 12px; font-weight: 600;")
            gpu_note_label.setText(
                t("GPU mode ready: GPU Acceleration Pack (CUDA 12.8) is installed for NVIDIA GPU acceleration (Whisper, OmniVoice & Local AI).")
            )
        else:
            gpu_note_label.setStyleSheet("color: #ffd08a; font-size: 12px; font-weight: 600;")
            gpu_note_label.setText(
                t("NVIDIA GPU note: to enable GPU mode for faster Whisper, OmniVoice & Local AI, download the GPU Acceleration Pack (CUDA 12.8, ~1.6 GB) below.")
            )
        _apply_filter()

    def _refresh():
        latest_list = list(service.list_resources())
        resources = {item["id"]: item for item in latest_list}
        for resource_id, row in dialog._resource_rows.items():
            item = resources.get(resource_id, row.get("item", {}))
            row["item"] = item
            status = str(item.get("status", "missing")).strip().lower()
            if row.get("card") is not None:
                _apply_card_status_style(row["card"], status)
            _show_status_pill(row, status, str(item.get("status_label", "") or ""))
            row["download_supported"] = bool(
                service.supports_auto_download(resource_id)
                and item.get("auto_download_supported", False)
            )
            is_active = bool(download_state["running"] and resource_id == active_resource_id[0])
            _set_download_button(row, active=is_active)
        merged_resources = [resources.get(rid, row.get("item", {})) for rid, row in dialog._resource_rows.items()]
        for item in latest_list:
            if item.get("id") not in dialog._resource_rows:
                merged_resources.append(item)
        _update_summary_and_notes(merged_resources)

    def _populate():
        for target in (content_layout, omni_layout, local_ai_layout):
            for i in reversed(range(target.count())):
                it = target.takeAt(i)
                widget = it.widget() if it is not None else None
                if widget is not None:
                    widget.deleteLater()
        dialog._resource_rows = {}
        dialog._resource_sections = []

        all_resources = service.list_resources()
        omni_items = [r for r in all_resources if str(r.get("id", "")).startswith("voice:omnivoice")]
        local_ai_items = [r for r in all_resources if str(r.get("id", "")).startswith("translate:")]
        resources = [r for r in all_resources if not str(r.get("id", "")).startswith(("voice:omnivoice", "translate:"))]
        omni_title = QLabel(t("OmniVoice: what to download"))
        omni_title.setObjectName("resourceTitle")
        omni_layout.addWidget(omni_title)
        for text in (
            "For NVIDIA GPU: download the OmniVoice model and CUDA runtime. Existing GPU Acceleration Pack libraries are reused. CPU and Vulkan runtimes are alternatives; you do not need all three.",
            "GPU VRAM: 6 GB or more recommended (tested on RTX 2060 6 GB). The minimum has not been verified. Longer text and reference audio can require more memory. CPU mode does not require GPU VRAM.",
        ):
            note = QLabel(t(text))
            note.setObjectName("resourceHint")
            note.setWordWrap(True)
            omni_layout.addWidget(note)
        for item in omni_items:
            _add_card(item, omni_layout, tab="omni")
        omni_empty_label = QLabel(t("No resources match this filter."), omni_content)
        omni_empty_label.setObjectName("resourceHint")
        omni_empty_label.setWordWrap(True)
        omni_empty_label.hide()
        omni_layout.addWidget(omni_empty_label)
        empty_labels["omni"] = omni_empty_label
        omni_layout.addStretch()

        local_ai_title = QLabel(t("Local AI Translation (Index-Translate-2B): what to download"))
        local_ai_title.setObjectName("resourceTitle")
        local_ai_layout.addWidget(local_ai_title)
        for text in (
            "Choose 1 model quality (Balanced Q6_K recommended for most GPUs; Light Q4_K_M for low RAM/VRAM; High Quality Q8_0 for best accuracy) and 1 llama.cpp runtime matching your hardware.",
            "For NVIDIA GPU: download CUDA runtime (existing GPU Acceleration Pack libraries are reused). Use Vulkan for AMD/Intel GPU or CPU runtime for machines without a GPU.",
        ):
            note = QLabel(t(text))
            note.setObjectName("resourceHint")
            note.setWordWrap(True)
            local_ai_layout.addWidget(note)
        for item in local_ai_items:
            _add_card(item, local_ai_layout, tab="local_ai")
        local_ai_empty_label = QLabel(t("No resources match this filter."), local_ai_content)
        local_ai_empty_label.setObjectName("resourceHint")
        local_ai_empty_label.setWordWrap(True)
        local_ai_empty_label.hide()
        local_ai_layout.addWidget(local_ai_empty_label)
        empty_labels["local_ai"] = local_ai_empty_label
        local_ai_layout.addStretch()
        cpu_items = [r for r in resources if r.get("kind") in {"sensevoice", "whisper_cpu", "ocr"}]
        gpu_kinds = {"ai", "whisper", "cuda"}
        gpu_items = [r for r in resources if r.get("kind") in gpu_kinds]
        speaker_items = [r for r in resources if r.get("kind") == "diarization"]
        voice_items = [r for r in resources if r.get("kind") == "voice"]

        if cpu_items:
            cpu_card, cpu_layout, cpu_section = _make_section("CPU Resource", expanded=True)
            for item in cpu_items:
                _add_card(item, cpu_layout, tab="main")
                cpu_section["resource_ids"].append(item["id"])
            content_layout.addWidget(cpu_card)

        if gpu_items:
            # GPU resources remain relevant in CPU Mode: users need a clear
            # place to find the GPU Acceleration Pack before switching modes.
            # Previously this header was conditionally removed based on the
            # process environment, which made "GPU Resource" appear to vanish
            # after launcher/device-state refreshes.
            # Keep GPU resources expanded by default so the GPU Acceleration
            # Pack is immediately discoverable, even when the launcher starts
            # in CPU mode.  Users can still collapse the section manually.
            gpu_card, gpu_layout, gpu_section = _make_section("GPU Resource", expanded=True)
            for item in gpu_items:
                _add_card(item, gpu_layout, tab="main")
                gpu_section["resource_ids"].append(item["id"])
            content_layout.addWidget(gpu_card)

        if speaker_items:
            speaker_card, speaker_layout, speaker_section = _make_section("Speaker Detection Resources", expanded=False)
            for item in speaker_items:
                _add_card(item, speaker_layout, tab="main")
                speaker_section["resource_ids"].append(item["id"])
            content_layout.addWidget(speaker_card)

        for item in voice_items:
            _add_card(item, content_layout, tab="main")

        content_empty_label = QLabel(t("No resources match this filter."), content)
        content_empty_label.setObjectName("resourceHint")
        content_empty_label.setWordWrap(True)
        content_empty_label.hide()
        content_layout.addWidget(content_empty_label)
        empty_labels["main"] = content_empty_label
        content_layout.addStretch()

        _update_summary_and_notes(all_resources)

    _populate()

    _target_tab = str(initial_tab or "").strip().lower()
    if _target_tab == "local_ai":
        tabs.setCurrentIndex(2)
    elif _target_tab == "omni":
        tabs.setCurrentIndex(1)

    footer_row = QHBoxLayout()
    footer_row.setSpacing(8)
    footer_hint = QLabel(
        t("Tip: target folders are created automatically when you open them."),
        dialog,
    )
    footer_hint.setObjectName("resourceHint")
    footer_hint.setWordWrap(True)
    footer_row.addWidget(footer_hint, 1)

    refresh_btn = QPushButton(t("Refresh"), dialog)
    refresh_btn.clicked.connect(_refresh)
    footer_row.addWidget(refresh_btn)

    close_btn = QPushButton(t("Close"), dialog)
    close_btn.clicked.connect(dialog.accept)
    footer_row.addWidget(close_btn)

    layout.addLayout(footer_row)

    def _on_dialog_closed():
        worker = download_worker[0]
        if worker is not None and worker.isRunning():
            # ResourceDownloadWorker performs blocking network/file work, so
            # let it finish briefly before the dialog is destroyed.  This
            # prevents QThread warnings when a user closes Manage Resources
            # during a download.
            worker.quit()
            worker.wait(3000)
            if worker.isRunning():
                worker.terminate()
                worker.wait(1000)
            download_worker[0] = None
            download_state["running"] = False
        if on_finished:
            try:
                on_finished()
            except Exception:
                pass

    dialog.accepted.connect(_on_dialog_closed)
    dialog.rejected.connect(_on_dialog_closed)
    dialog.exec()

"""Non-modal CapCap AI assistant panel for verified, active Supporters.

Only the user's question, the last three exchanges of the current conversation,
and locally searched help IDs are sent to the assistant. No project data, media,
or automatic actions are sent or performed.
"""

from __future__ import annotations

import html as html_lib
import re
import threading
import weakref

from PySide6.QtCore import QPoint, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QTextDocument
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QToolButton,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

try:
    from ui.i18n import get_language
except ImportError:  # pragma: no cover - alternate import layout
    from i18n import get_language

try:
    from ui.help import catalog as help_catalog
    from ui.help import locate_help_target, open_help
except ImportError:  # pragma: no cover - alternate import layout
    from help import catalog as help_catalog
    from help import locate_help_target, open_help

try:
    from services.supporter_client import SupporterError
except ImportError:  # pragma: no cover - allows UI import before services are wired

    class SupporterError(Exception):
        def __init__(self, code="", message=""):
            self.code = code
            super().__init__(message or code)


MAX_QUESTION_CHARS = 500
CHAR_WARN_AT = int(MAX_QUESTION_CHARS * 0.9)
MAX_TURNS_PER_CONVERSATION = 30
HISTORY_CONTEXT_TURNS = 3
SEARCH_HELP_LIMIT = 5

EXAMPLE_QUESTIONS = (
    ("How do I export a video?", "Làm sao để xuất video?"),
    ("How do I add blur to a region?", "Làm sao để làm mờ một vùng?"),
    ("How do I transcribe subtitles?", "Làm sao để nhận dạng phụ đề?"),
    ("How do I edit characters and voices?", "Làm sao để chỉnh sửa nhân vật và giọng đọc?"),
)


def assistant_text(en, vi):
    """Return localized assistant copy for the current UI language."""
    return vi if get_language() == "vi" else en


def privacy_disclosure_text():
    """Full disclosure kept in an accessible compact info control."""
    return assistant_text(
        "Before you send: your question and up to 3 previous exchanges in this chat are sent "
        "to an external AI service through CapCap. Chats are saved locally on this device. "
        "Do not include project data or personal information.",
        "Trước khi gửi: câu hỏi của bạn và tối đa 3 lượt trao đổi trước đó trong cuộc trò chuyện này "
        "sẽ được gửi tới dịch vụ AI bên ngoài thông qua CapCap. Cuộc trò chuyện được lưu cục bộ "
        "trên máy này. Không nhập dữ liệu dự án hoặc thông tin cá nhân.",
    )


_HEADING_RE = re.compile(r"^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$")
_UNORDERED_RE = re.compile(r"^\s{0,3}[-*+]\s+(.*)$")
_ORDERED_RE = re.compile(r"^\s{0,3}\d+[.)]\s+(.*)$")
_QUOTE_RE = re.compile(r"^\s{0,3}>\s?(.*)$")


def _escape_markdown_text(value):
    return html_lib.escape(str(value or ""), quote=True)


def _render_inline_markdown(text, depth=0):
    """Render only whitelisted inline Markdown; everything else stays escaped text."""
    out = []
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        if ch == "`":
            end = text.find("`", i + 1)
            if end > i + 1:
                code = _escape_markdown_text(text[i + 1:end])
                out.append(
                    '<code style="font-family:Consolas,monospace; color:#a5e8ff; '
                    f'background-color:#17324a;">{code}</code>'
                )
                i = end + 1
                continue
            out.append("`")
            i += 1
            continue
        if ch == "*" and i + 1 < length and text[i + 1] == "*":
            if depth < 4:
                end = text.find("**", i + 2)
                if end > i + 2:
                    inner = _render_inline_markdown(text[i + 2:end], depth + 1)
                    out.append(f"<b>{inner}</b>")
                    i = end + 2
                    continue
            out.append("**")
            i += 2
            continue
        if ch == "*":
            if depth < 4:
                end = text.find("*", i + 1)
                if end > i + 1 and not text[i + 1].isspace() and not text[end - 1].isspace():
                    inner = _render_inline_markdown(text[i + 1:end], depth + 1)
                    out.append(f"<i>{inner}</i>")
                    i = end + 1
                    continue
            out.append("*")
            i += 1
            continue
        end = i + 1
        while end < length and text[end] not in "*`":
            end += 1
        out.append(_escape_markdown_text(text[i:end]))
        i = end
    return "".join(out)


def safe_markdown_html(source):
    """Convert a small Markdown subset to Qt-safe rich text.

    Only whitelisted tags are emitted and all input text is HTML-escaped.
    Raw HTML, images, links and scripts are never interpreted or executed.
    """
    value = str(source or "").replace("\r\n", "\n").replace("\r", "\n")
    if not value.strip():
        return ""
    lines = value.split("\n")
    blocks = []
    paragraph = []
    list_type = None
    list_items = []

    def flush_paragraph():
        nonlocal paragraph
        if paragraph:
            body = "<br>".join(_render_inline_markdown(line) for line in paragraph)
            blocks.append(f"<p>{body}</p>")
            paragraph = []

    def flush_list():
        nonlocal list_type, list_items
        if list_type and list_items:
            items = "".join(f"<li>{_render_inline_markdown(item)}</li>" for item in list_items)
            blocks.append(f"<{list_type}>{items}</{list_type}>")
            list_type = None
            list_items = []

    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush_paragraph()
            flush_list()
            index += 1
            code_lines = []
            while index < len(lines) and not lines[index].strip().startswith("```"):
                code_lines.append(lines[index])
                index += 1
            if index < len(lines):
                index += 1
            blocks.append("<pre>" + _escape_markdown_text("\n".join(code_lines)) + "</pre>")
            continue
        if not stripped:
            flush_paragraph()
            flush_list()
            index += 1
            continue
        quote = _QUOTE_RE.match(line)
        if quote:
            flush_paragraph()
            flush_list()
            quote_lines = []
            while index < len(lines):
                quoted = _QUOTE_RE.match(lines[index])
                if not quoted:
                    break
                quote_lines.append(quoted.group(1))
                index += 1
            body = "<br>".join(_render_inline_markdown(item) for item in quote_lines)
            blocks.append(
                f'<blockquote style="color:#bfdcf0; margin-left:14px;">{body}</blockquote>'
            )
            continue
        heading = _HEADING_RE.match(line)
        if heading:
            flush_paragraph()
            flush_list()
            level = len(heading.group(1))
            body = _render_inline_markdown(heading.group(2))
            blocks.append(f'<h{level} style="color:#f1f8ff;">{body}</h{level}>')
            index += 1
            continue
        unordered = _UNORDERED_RE.match(line)
        ordered = _ORDERED_RE.match(line)
        if unordered or ordered:
            flush_paragraph()
            wanted = "ul" if unordered else "ol"
            if list_type != wanted:
                flush_list()
                list_type = wanted
            list_items.append((unordered or ordered).group(1))
            index += 1
            continue
        if list_type and (line.startswith("  ") or line.startswith("\t")):
            if list_items:
                list_items[-1] += " " + stripped
            index += 1
            continue
        flush_list()
        paragraph.append(stripped)
        index += 1
    flush_paragraph()
    flush_list()
    return "".join(blocks)


def _rich_text_plain(html_text):
    document = QTextDocument()
    document.setHtml(html_text)
    return document.toPlainText()


def can_use_assistant(status):
    """The assistant is available only for verified, active Supporters with an ID."""
    if not isinstance(status, dict):
        return False
    owner_id = status.get("id")
    if not isinstance(owner_id, str) or not owner_id.strip():
        return False
    return status.get("verified") is True and status.get("active") is True


def assistant_owner_id(status):
    if not can_use_assistant(status):
        return ""
    return status["id"].strip()


def is_known_help_id(help_id):
    """Return True when *help_id* exists locally as an entry, scenario, or locate target."""
    hid = str(help_id or "").strip()
    if not hid:
        return False
    if help_catalog.get_entry(hid) is not None:
        return True
    get_scenario = getattr(help_catalog, "get_scenario", None)
    if callable(get_scenario) and get_scenario(hid) is not None:
        return True
    for entry in getattr(help_catalog, "HELP_CATALOG", {}).values():
        if hid in getattr(entry, "locate_ids", ()) or hid in getattr(entry, "related_ids", ()):
            return True
    for scenario in getattr(help_catalog, "HELP_SCENARIOS", {}).values():
        if hid in getattr(scenario, "locate_ids", ()) or hid in getattr(scenario, "related_scenario_ids", ()):
            return True
    return False


def validated_help_ids(help_ids):
    """Keep only unique IDs that exist in the current local help catalog."""
    result = []
    if not isinstance(help_ids, (list, tuple)):
        return result
    for item in help_ids:
        if not isinstance(item, str):
            continue
        hid = item.strip()
        if not hid or hid in result:
            continue
        if not is_known_help_id(hid):
            continue
        result.append(hid)
    return result


def _normalize_help_ids(help_ids):
    result = []
    if not isinstance(help_ids, (list, tuple)):
        return result
    for item in help_ids:
        if not isinstance(item, str):
            continue
        hid = item.strip()
        if hid and hid not in result:
            result.append(hid)
    return result


def _coerce_quota(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError):
        return None
    return max(0, number)


def _default_search(question, lang, limit=SEARCH_HELP_LIMIT):
    from ui.help.assistant_search import search_help_ids

    return search_help_ids(question, lang, limit=limit)


def _default_history_factory(owner_id):
    from services.assistant_history import ChatHistory

    return ChatHistory(owner_id)


def _default_client_factory(controller):
    from services.assistant_client import AssistantClient

    return AssistantClient(getattr(controller, "client", None))


def _error_pair(code):
    if code == "ASSISTANT_VERSION":
        return (
            "Help for this version of CapCap is unavailable online. Open the local guide with F1.",
            "Chưa có tài liệu trực tuyến cho phiên bản CapCap này. Nhấn F1 để xem hướng dẫn trên máy.",
        )
    if code == "ASSISTANT_LIMIT":
        return (
            "You have reached the assistant usage limit. Please wait a moment and try again.",
            "Bạn đã đạt giới hạn sử dụng trợ lý. Vui lòng đợi một lúc và thử lại.",
        )
    if code == "ASSISTANT_DISABLED":
        return (
            "The CapCap Assistant is temporarily unavailable.",
            "Trợ lý CapCap tạm thời không khả dụng.",
        )
    if code == "ASSISTANT_BUSY":
        return (
            "The CapCap Assistant is busy right now. Please try again in a moment.",
            "Trợ lý CapCap đang bận. Vui lòng thử lại sau ít phút.",
        )
    if code == "NETWORK":
        return (
            "Cannot connect to the CapCap Assistant. Check your internet connection and try again.",
            "Không kết nối được với Trợ lý CapCap. Kiểm tra kết nối mạng và thử lại.",
        )
    if code in ("SUPPORTER_REQUIRED", "INVALID_DEVICE_SESSION", "DEVICE_MISMATCH", "DEVICE_INACTIVE"):
        return (
            "Your Supporter activation could not be verified. Refresh your Supporter key and try again.",
            "Không xác minh được kích hoạt Supporter. Hãy làm mới key Supporter rồi thử lại.",
        )
    if code == "CANCELED":
        return (
            "Request canceled.",
            "Đã hủy yêu cầu.",
        )
    if code == "EMPTY_RESPONSE":
        return (
            "No answer was returned. Please try again.",
            "Không nhận được câu trả lời. Vui lòng thử lại.",
        )
    return (
        "The CapCap Assistant is temporarily unavailable. Please try again later.",
        "Trợ lý CapCap tạm thời không khả dụng. Vui lòng thử lại sau.",
    )


def _qt_button_text(value):
    return str(value or "").replace("&", "&&")


STYLE = """
QDialog#assistantDialog {
    background: #08111e;
    color: #dce7f3;
    border: 2px solid #3f6a8e;
    border-radius: 18px;
    padding: 0px;
}
QFrame#assistantHeader {
    background: #0d1a2b;
    border: 1px solid #2b4968;
    border-radius: 12px;
    padding: 2px;
}
QLabel#assistantTitle { color: #f4f9ff; font-size: 18px; font-weight: 800; }
QLabel#assistantBadge { color: #6ee7d6; background: #102b36; border: 1px solid #2e6a72;
    border-radius: 8px; padding: 2px 9px; font-size: 11px; font-weight: 700; }
QToolButton#assistantCloseBtn { background: #172c42; color: #cfe5f8; border: 1px solid #355a7a;
    border-radius: 9px; font-size: 16px; font-weight: 700; padding: 0; }
QToolButton#assistantCloseBtn:hover { background: #274a69; border-color: #4ecdc4; color: #ffffff; }
QFrame#assistantSidebar {
    background: #0c1828;
    border: 1px solid #2f5170;
    border-radius: 14px;
}
QFrame#assistantChatPanel {
    background: #0d1929;
    border: 1px solid #2f5170;
    border-radius: 14px;
}
QLabel#assistantSidebarTitle { color: #8fd9ff; font-size: 12px; font-weight: 700; }
QListWidget#assistantHistoryList { background: transparent; border: 0; outline: 0; color: #dce7f3;
    padding: 3px; }
QListWidget#assistantHistoryList::item { padding: 9px 8px; margin: 2px 0px; border-radius: 8px;
    border: 1px solid transparent; }
QListWidget#assistantHistoryList::item:hover { background: #152c43; border-color: #294a69; }
QListWidget#assistantHistoryList::item:selected { background: #1d3a55; border-color: #3f7898;
    color: #ffffff; }
QPushButton { background: #1a2f47; color: #d7e9fa; border: 1px solid #365a7b;
    border-radius: 8px; padding: 7px 12px; }
QPushButton:hover { background: #24425f; border-color: #4ecdc4; color: #ffffff; }
QPushButton:disabled { color: #65788e; background: #122033; border-color: #22364c; }
QPushButton#assistantPrimaryBtn { background: #4ecdc4; color: #07141e; font-weight: 800;
    border: 1px solid #6ee7d6; border-radius: 10px; padding: 8px 16px; }
QPushButton#assistantPrimaryBtn:hover { background: #6ee7d6; }
QPushButton#assistantPrimaryBtn:disabled { background: #17383c; color: #5f7c80; border-color: #24484d; }
QPushButton#assistantChip { background: #13283d; color: #a8dcf7; border: 1px solid #2f5272;
    border-radius: 10px; padding: 7px 12px; text-align: left; }
QPushButton#assistantChip:hover { background: #1d3d59; border-color: #4ecdc4; color: #ffffff; }
QPushButton#assistantHelpLink { background: #163650; color: #9fe2ff; border: 1px solid #326282;
    border-radius: 8px; padding: 5px 10px; font-size: 11px; text-align: left; }
QPushButton#assistantHelpLink:hover { background: #1d4966; border-color: #4ecdc4; color: #ffffff; }
QFrame#assistantExamples {
    background: #0b1625;
    border: 1px solid #243f5b;
    border-radius: 12px;
}
QFrame#assistantComposer {
    background: #0b1625;
    border: 1px solid #2c4a68;
    border-radius: 14px;
}
QFrame#assistantBubbleUser { background: #183a54; border: 1px solid #326b91; border-radius: 14px; }
QFrame#assistantBubbleAssistant { background: #112238; border: 1px solid #345a79; border-radius: 14px; }
QLabel#assistantRoleLabel { color: #88d8ef; font-size: 10px; font-weight: 800; background: transparent; border: 0; }
QLabel#assistantBubbleText { color: #e9f3fd; font-size: 13px; background: transparent; border: 0; }
QLabel#assistantQuotaLabel { color: #9fe2ff; font-size: 11px; font-weight: 600; }
QLabel#assistantChatTitle { color: #d8ecff; font-size: 13px; font-weight: 700; }
QLabel#assistantExamplesCaption { color: #8fa9c2; font-size: 12px; font-weight: 600; }
QLabel#assistantNotice { color: #ffc0c8; background: #2b1821; border: 1px solid #63323f;
    border-radius: 9px; padding: 7px 10px; font-size: 12px; }
QPlainTextEdit#assistantInput { background: #08121f; color: #e9f3fd; border: 1px solid #355a7a;
    border-radius: 10px; padding: 9px; }
QPlainTextEdit#assistantInput:focus { border: 1px solid #4ecdc4; background: #0a1625; }
QLabel#assistantCharCount { color: #8fa9c2; font-size: 11px; }
QToolButton#assistantInfoBtn {
    background: #13283d;
    color: #9fe2ff;
    border: 1px solid #355a7a;
    border-radius: 13px;
    font-size: 12px;
    font-weight: 800;
    padding: 0;
}
QToolButton#assistantInfoBtn:hover { background: #1f4260; border-color: #4ecdc4; color: #ffffff; }
QScrollArea#assistantScroll { background: transparent; border: 0; }
QWidget#assistantMessages { background: transparent; }
QScrollBar:vertical { background: #0b1625; width: 10px; margin: 2px; border-radius: 4px; }
QScrollBar::handle:vertical { background: #355d7d; min-height: 28px; border-radius: 4px; }
QScrollBar::handle:vertical:hover { background: #4ecdc4; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0px; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }
QSplitter#assistantSplitter::handle:horizontal {
    background: #08111e;
    width: 18px;
    margin: 22px 2px;
    border-radius: 7px;
}
QSplitter#assistantSplitter::handle:horizontal:hover { background: #19324b; }
"""

class _ChatInput(QPlainTextEdit):
    """Plain-text composer: Enter sends, Shift+Enter inserts a newline."""

    submitRequested = Signal()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not bool(event.modifiers() & Qt.ShiftModifier):
                self.submitRequested.emit()
                event.accept()
                return
        super().keyPressEvent(event)


class _ChipButton(QPushButton):
    """Example chip that wraps its label to the available width without clipping."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._full_text = ""
        self.setMinimumWidth(80)

    def set_content(self, label):
        self._full_text = str(label or "")
        self.setAccessibleName(self._full_text)
        self._rewrap()

    def _rewrap(self):
        if not self._full_text:
            return
        available = max(60, self.width() - 26)
        metrics = self.fontMetrics()
        lines = []
        line = ""
        for word in self._full_text.split():
            candidate = f"{line} {word}".strip()
            if line and metrics.horizontalAdvance(candidate) > available:
                lines.append(line)
                line = word
            else:
                line = candidate
        if line:
            lines.append(line)
        wrapped = "\n".join(lines)
        if super().text() != wrapped:
            self.setText(wrapped)
            self.updateGeometry()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rewrap()

    def text(self):
        return self._full_text or super().text()


class MessageBubble(QFrame):
    """A chat bubble with safe rich-text Markdown for assistant answers."""

    def __init__(self, role, text="", parent=None):
        super().__init__(parent)
        self.role = role
        self.help_buttons = []
        self._plain_text = ""
        self._has_text = False
        self.setObjectName("assistantBubbleUser" if role == "user" else "assistantBubbleAssistant")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.setMaximumWidth(620)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 12)
        layout.setSpacing(5)
        self.role_label = QLabel(self)
        self.role_label.setObjectName("assistantRoleLabel")
        layout.addWidget(self.role_label)
        self.body_label = QLabel(self)
        self.body_label.setObjectName("assistantBubbleText")
        self.body_label.setTextFormat(Qt.PlainText)
        self.body_label.setWordWrap(True)
        self.body_label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.body_label.setTextInteractionFlags(Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard)
        layout.addWidget(self.body_label)
        self.actions_widget = QWidget(self)
        self.actions_layout = QVBoxLayout(self.actions_widget)
        self.actions_layout.setContentsMargins(0, 3, 0, 0)
        self.actions_layout.setSpacing(6)
        self.actions_layout.setAlignment(Qt.AlignLeft)
        layout.addWidget(self.actions_widget)
        self.actions_widget.hide()
        self.set_text(text)

    def set_text(self, value, streaming=False):
        text = str(value or "")
        if self._has_text and text == self._plain_text:
            return
        was_selected = self.role != "user" and self.body_label.hasSelectedText()
        selected_text = self.body_label.selectedText() if was_selected else ""
        selection_start = self.body_label.selectionStart() if was_selected else 0
        self._plain_text = text
        self._has_text = True
        if self.role == "user":
            self.body_label.setTextFormat(Qt.PlainText)
            self.body_label.setText(text)
            return
        rich = safe_markdown_html(text)
        self.body_label.setTextFormat(Qt.RichText)
        self.body_label.setText(rich)
        if was_selected and selected_text:
            try:
                displayed = _rich_text_plain(rich)
                start = displayed.find(selected_text, max(0, min(selection_start, len(displayed))))
                if start < 0:
                    start = displayed.find(selected_text)
                if start >= 0:
                    self.body_label.setSelection(start, len(selected_text))
            except Exception:
                pass

    def text(self):
        """Return the original plain text (safe for copying/history storage)."""
        return self._plain_text

    def rich_text(self):
        if self.role == "user":
            return ""
        return self.body_label.text()

    def fit_user_width(self, available_width):
        """Size a right-aligned question bubble to its content, capped at ~78% width."""
        if self.role != "user":
            return
        available = max(120, int(available_width) - 4)
        cap = max(120, int(available * 0.78))
        metrics = self.body_label.fontMetrics()
        lines = self._plain_text.splitlines() or [""]
        natural = max((metrics.horizontalAdvance(line) for line in lines), default=0)
        margins = self.layout().contentsMargins()
        chrome = margins.left() + margins.right() + 8
        minimum = 56
        target = min(cap, max(minimum, natural + chrome))
        self.setMaximumWidth(cap)
        self.setFixedWidth(target)

    def set_actions(self, help_ids, on_click, label_fn, tooltip):
        while self.actions_layout.count():
            item = self.actions_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self.help_buttons = []
        if not help_ids:
            self.actions_widget.hide()
            return
        for hid in help_ids:
            button = QPushButton(_qt_button_text(label_fn(hid)), self.actions_widget)
            button.setObjectName("assistantHelpLink")
            button.setProperty("help_id", hid)
            button.setCursor(Qt.PointingHandCursor)
            button.setToolTip(f"{label_fn(hid)}\n{tooltip}")
            button.setAccessibleName(label_fn(hid))
            button.clicked.connect(lambda _checked=False, h=hid: on_click(h))
            self.actions_layout.addWidget(button)
            self.help_buttons.append((button, hid))
        self.actions_widget.show()


class _MessageRow(QWidget):
    """One message row; keeps user bubbles sized to content and responsive width."""

    def __init__(self, role, parent=None):
        super().__init__(parent)
        self.role = role
        self.bubble = None

    def set_bubble(self, bubble):
        self.bubble = bubble
        self._sync_width()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._sync_width()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_width()

    def _sync_width(self):
        if self.role == "user" and self.bubble is not None:
            self.bubble.fit_user_width(self.width())


class AssistantDialog(QDialog):
    """Non-modal resizable chat panel backed by local history and a worker thread."""

    _deltaReady = Signal(int, str)
    _resultReady = Signal(int, object)

    def __init__(
        self,
        controller=None,
        parent=None,
        *,
        anchor_window=None,
        status=None,
        client=None,
        client_factory=None,
        history=None,
        history_factory=None,
        search_fn=None,
        locate_fn=None,
        open_help_fn=None,
    ):
        super().__init__(parent)
        # Keep the styled in-panel close button as the single visible close
        # affordance instead of rendering a competing native titlebar button.
        self.setWindowFlag(Qt.WindowCloseButtonHint, False)
        self.controller = controller
        self._anchor_window = (
            anchor_window
            if anchor_window is not None
            else (parent.window() if parent is not None else None)
        )
        self._provided_history = history is not None
        self.history = history
        self._history_factory = history_factory
        self._client = client
        self._client_factory = client_factory
        self._client_is_default = client is None and client_factory is None
        self._search_fn = search_fn
        self._locate_fn = locate_fn
        self._open_help_fn = open_help_fn

        self._status = {}
        self._owner_id = ""
        self._chat_id = None
        self._turns = []
        self._message_rows = []
        self._busy = False
        self._active_token = None
        self._token_counter = 0
        self._stream_text = ""
        self._stream_bubble = None
        self._stream_row = None
        self._pending_user_row = None
        self._pending_question = ""
        self._remaining_today = None
        self._daily_limit = None
        self._loading_history = False
        self._notice_pair = None
        self._chat_title = ""

        self.setObjectName("assistantDialog")
        self.setModal(False)
        self.setWindowModality(Qt.NonModal)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setSizeGripEnabled(True)
        self.setMinimumSize(760, 520)
        self.resize(920, 660)
        self.setStyleSheet(STYLE)
        self._deltaReady.connect(self._on_delta)
        self._resultReady.connect(self._on_result)
        self._stream_render_timer = QTimer(self)
        self._stream_render_timer.setSingleShot(True)
        self._stream_render_timer.setInterval(30)
        self._stream_render_timer.timeout.connect(self._flush_stream_render)
        self._build_ui()
        self.retranslate()

        if controller is not None:
            changed = getattr(controller, "changed", None)
            if changed is not None:
                try:
                    changed.connect(self._on_controller_changed)
                except Exception:
                    pass
        initial_status = status if status is not None else getattr(controller, "status", {})
        self.apply_status(initial_status)

    @Slot(dict)
    def _on_controller_changed(self, status):
        self.apply_status(status)

    def apply_status(self, status):
        self._apply_status(status)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        path = QPainterPath()
        path.addRoundedRect(self.rect().adjusted(1, 1, -1, -1), 17, 17)
        painter.setPen(QPen(QColor("#4d80a8"), 2))
        painter.setBrush(Qt.NoBrush)
        painter.drawPath(path)
        painter.end()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        header = QFrame(self)
        header.setObjectName("assistantHeader")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(12, 7, 10, 7)
        header_layout.setSpacing(8)
        self.title_label = QLabel(header)
        self.title_label.setObjectName("assistantTitle")
        header_layout.addWidget(self.title_label)
        self.badge_label = QLabel("Supporter", header)
        self.badge_label.setObjectName("assistantBadge")
        header_layout.addWidget(self.badge_label)
        header_layout.addStretch(1)
        self.close_button = QToolButton(header)
        self.close_button.setObjectName("assistantCloseBtn")
        self.close_button.setText("×")
        self.close_button.setFixedSize(32, 32)
        self.close_button.setCursor(Qt.PointingHandCursor)
        self.close_button.clicked.connect(self.close)
        header_layout.addWidget(self.close_button)
        root.addWidget(header)

        self.splitter = QSplitter(Qt.Horizontal, self)
        self.splitter.setObjectName("assistantSplitter")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(18)
        root.addWidget(self.splitter, 1)

        self.sidebar = QFrame(self.splitter)
        self.sidebar.setObjectName("assistantSidebar")
        self.sidebar.setMinimumWidth(170)
        self.sidebar.setMaximumWidth(300)
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setContentsMargins(12, 12, 12, 12)
        sidebar_layout.setSpacing(10)
        self.sidebar_title = QLabel(self.sidebar)
        self.sidebar_title.setObjectName("assistantSidebarTitle")
        sidebar_layout.addWidget(self.sidebar_title)
        self.new_chat_button = QPushButton(self.sidebar)
        self.new_chat_button.setObjectName("assistantNewChatBtn")
        self.new_chat_button.clicked.connect(self._on_new_chat_clicked)
        sidebar_layout.addWidget(self.new_chat_button)
        self.history_list = QListWidget(self.sidebar)
        self.history_list.setObjectName("assistantHistoryList")
        self.history_list.setSelectionMode(QListWidget.SingleSelection)
        self.history_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.history_list.currentItemChanged.connect(self._on_conversation_selected)
        sidebar_layout.addWidget(self.history_list, 1)
        history_actions = QHBoxLayout()
        history_actions.setSpacing(6)
        self.delete_chat_button = QPushButton(self.sidebar)
        self.delete_chat_button.setObjectName("assistantDeleteChatBtn")
        self.delete_chat_button.clicked.connect(self._on_delete_chat_clicked)
        self.clear_history_button = QPushButton(self.sidebar)
        self.clear_history_button.setObjectName("assistantClearHistoryBtn")
        self.clear_history_button.clicked.connect(self._on_clear_history_clicked)
        history_actions.addWidget(self.delete_chat_button)
        history_actions.addWidget(self.clear_history_button)
        sidebar_layout.addLayout(history_actions)
        self.splitter.addWidget(self.sidebar)

        self.chat_panel = QFrame(self.splitter)
        self.chat_panel.setObjectName("assistantChatPanel")
        chat = self.chat_panel
        chat_layout = QVBoxLayout(chat)
        chat_layout.setContentsMargins(14, 12, 14, 14)
        chat_layout.setSpacing(10)
        chat_header = QHBoxLayout()
        chat_header.setSpacing(8)
        self.chat_title_label = QLabel(chat)
        self.chat_title_label.setObjectName("assistantChatTitle")
        self.chat_title_label.setTextFormat(Qt.PlainText)
        self.chat_title_label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        chat_header.addWidget(self.chat_title_label, 1)
        self.quota_label = QLabel(chat)
        self.quota_label.setObjectName("assistantQuotaLabel")
        self.quota_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        chat_header.addWidget(self.quota_label)
        self.privacy_button = QToolButton(chat)
        self.privacy_button.setObjectName("assistantInfoBtn")
        self.privacy_button.setText("i")
        self.privacy_button.setFixedSize(26, 26)
        self.privacy_button.setCursor(Qt.PointingHandCursor)
        self.privacy_button.setFocusPolicy(Qt.TabFocus)
        self.privacy_button.clicked.connect(self._show_privacy_info)
        chat_header.addWidget(self.privacy_button)
        chat_layout.addLayout(chat_header)

        self.scroll_area = QScrollArea(chat)
        self.scroll_area.setObjectName("assistantScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.messages_widget = QWidget()
        self.messages_widget.setObjectName("assistantMessages")
        self.messages_layout = QVBoxLayout(self.messages_widget)
        self.messages_layout.setContentsMargins(2, 4, 2, 4)
        self.messages_layout.setSpacing(12)
        self.messages_layout.addStretch(1)
        self.scroll_area.setWidget(self.messages_widget)
        chat_layout.addWidget(self.scroll_area, 1)

        self.chips_widget = QFrame(chat)
        self.chips_widget.setObjectName("assistantExamples")
        chips_layout = QVBoxLayout(self.chips_widget)
        chips_layout.setContentsMargins(10, 8, 10, 10)
        chips_layout.setSpacing(6)
        self.chips_caption = QLabel(self.chips_widget)
        self.chips_caption.setObjectName("assistantExamplesCaption")
        self.chips_caption.setWordWrap(True)
        chips_layout.addWidget(self.chips_caption)
        chips_grid = QGridLayout()
        chips_grid.setHorizontalSpacing(8)
        chips_grid.setVerticalSpacing(6)
        chips_grid.setColumnStretch(0, 1)
        self.chip_buttons = []
        for index, pair in enumerate(EXAMPLE_QUESTIONS):
            chip = _ChipButton(self.chips_widget)
            chip.setObjectName("assistantChip")
            chip.setProperty("example_index", index)
            chip.setCursor(Qt.PointingHandCursor)
            chip.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            chip.clicked.connect(lambda _checked=False, p=pair: self._on_chip_clicked(p))
            chips_grid.addWidget(chip, index, 0)
            self.chip_buttons.append((chip, pair))
        chips_layout.addLayout(chips_grid)
        chat_layout.addWidget(self.chips_widget)

        self.notice_label = QLabel(chat)
        self.notice_label.setObjectName("assistantNotice")
        self.notice_label.setTextFormat(Qt.PlainText)
        self.notice_label.setWordWrap(True)
        self.notice_label.hide()
        chat_layout.addWidget(self.notice_label)

        self.composer_frame = QFrame(chat)
        self.composer_frame.setObjectName("assistantComposer")
        composer = QHBoxLayout(self.composer_frame)
        composer.setContentsMargins(10, 8, 10, 8)
        composer.setSpacing(10)
        self.input = _ChatInput(self.composer_frame)
        self.input.setObjectName("assistantInput")
        self.input.setMinimumHeight(66)
        self.input.setMaximumHeight(96)
        self.input.setTabChangesFocus(True)
        self.input.textChanged.connect(self._on_input_changed)
        self.input.submitRequested.connect(self.send_question)
        composer.addWidget(self.input, 1)
        send_column = QVBoxLayout()
        send_column.setSpacing(4)
        send_column.setAlignment(Qt.AlignTop)
        self.send_button = QPushButton(self.composer_frame)
        self.send_button.setObjectName("assistantPrimaryBtn")
        self.send_button.setMinimumHeight(40)
        self.send_button.setMinimumWidth(96)
        self.send_button.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.send_button.clicked.connect(self.send_question)
        send_column.addWidget(self.send_button, 0, Qt.AlignRight)
        self.char_count_label = QLabel("0/500", self.composer_frame)
        self.char_count_label.setObjectName("assistantCharCount")
        self.char_count_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        send_column.addWidget(self.char_count_label)
        composer.addLayout(send_column)
        chat_layout.addWidget(self.composer_frame)
        self.splitter.addWidget(chat)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([220, 650])

    def retranslate(self):
        lang = get_language()
        self.setWindowTitle(assistant_text("CapCap Assistant", "Trợ lý CapCap"))
        self.title_label.setText(assistant_text("CapCap Assistant", "Trợ lý CapCap"))
        self.badge_label.setText("Supporter")
        self.close_button.setToolTip(assistant_text("Close", "Đóng"))
        self.close_button.setAccessibleName(self.close_button.toolTip())
        self.sidebar_title.setText(assistant_text("History", "Lịch sử"))
        self.new_chat_button.setText(assistant_text("New chat", "Cuộc trò chuyện mới"))
        self.delete_chat_button.setText(assistant_text("Delete", "Xóa"))
        self.clear_history_button.setText(assistant_text("Clear all", "Xóa tất cả"))
        self.chips_caption.setText(assistant_text("Examples", "Ví dụ"))
        for chip, (en, vi) in self.chip_buttons:
            label = vi if lang == "vi" else en
            chip.set_content(label)
        self.input.setPlaceholderText(
            assistant_text("Ask about CapCap…", "Hỏi về CapCap…")
        )
        self.input.setAccessibleName(assistant_text("Question", "Câu hỏi"))
        self.input.setToolTip(
            assistant_text(
                "Enter to send, Shift+Enter for a new line",
                "Enter để gửi, Shift+Enter để xuống dòng",
            )
        )
        self.input.setAccessibleDescription(
            assistant_text(
                "Type your question about using CapCap. Press Enter to send or Shift+Enter for a new line.",
                "Nhập câu hỏi về cách dùng CapCap. Nhấn Enter để gửi hoặc Shift+Enter để xuống dòng.",
            )
        )
        self.send_button.setText(assistant_text("Send", "Gửi"))
        disclosure = privacy_disclosure_text()
        self.privacy_button.setToolTip(disclosure)
        self.privacy_button.setAccessibleName(
            assistant_text("Privacy and data use", "Quyền riêng tư và sử dụng dữ liệu")
        )
        self.privacy_button.setAccessibleDescription(disclosure)
        self._update_chat_title()
        self._update_quota_label()
        self._update_char_count()
        self._update_notice()
        tooltip = assistant_text(
            "Locate this control or open its help page.",
            "Tìm điều khiển này hoặc mở trang hướng dẫn.",
        )
        for bubble in self.messages_widget.findChildren(MessageBubble):
            role_en, role_vi = ("You", "Bạn") if bubble.role == "user" else ("Assistant", "Trợ lý")
            bubble.role_label.setText(assistant_text(role_en, role_vi))
            for button, hid in bubble.help_buttons:
                label = self._help_button_label(hid)
                button.setText(_qt_button_text(label))
                button.setAccessibleName(label)
                button.setToolTip(f"{label}\n{tooltip}")
        self._update_send_state()

    def _show_privacy_info(self, _checked=False):
        QToolTip.showText(
            self.privacy_button.mapToGlobal(QPoint(0, self.privacy_button.height() + 4)),
            self.privacy_button.toolTip(),
            self.privacy_button,
        )

    def _help_button_label(self, hid):
        lang = get_language()
        if hid == "character_editor.dialog":
            return assistant_text("Review & edit characters", "Duyệt & chỉnh sửa nhân vật")
        if hid == "editor.tab_characters":
            return assistant_text("Open Context", "Mở tab Ngữ cảnh")
        if hid == "editor.tab_voice":
            return assistant_text("Open Voice", "Mở tab Giọng đọc")
        prefix = assistant_text("Help: ", "Hướng dẫn: ")
        entry = help_catalog.get_entry(hid)
        if entry is not None:
            copy = help_catalog.localized_copy(entry, lang)
            return prefix + str(copy.title)
        get_scenario = getattr(help_catalog, "get_scenario", None)
        scenario = get_scenario(hid) if callable(get_scenario) else None
        if scenario is not None:
            localized_scenario = getattr(help_catalog, "localized_scenario", None)
            if callable(localized_scenario):
                copy = localized_scenario(scenario, lang)
                return prefix + str(copy.title)
        return hid

    def _set_notice(self, pair):
        self._notice_pair = pair
        self._update_notice()

    def _clear_notice(self):
        self._notice_pair = None
        self._update_notice()

    def _update_notice(self):
        if self._notice_pair is None:
            self.notice_label.clear()
            self.notice_label.hide()
            return
        en, vi = self._notice_pair
        self.notice_label.setText(assistant_text(en, vi))
        self.notice_label.show()

    def _update_quota_label(self):
        remaining = "—" if self._remaining_today is None else str(self._remaining_today)
        if self._daily_limit is None:
            text = assistant_text(
                f"Remaining today: {remaining}",
                f"Còn lại hôm nay: {remaining}",
            )
        else:
            text = assistant_text(
                f"Remaining today: {remaining}/{self._daily_limit}",
                f"Còn lại hôm nay: {remaining}/{self._daily_limit}",
            )
        self.quota_label.setText(text)

    def _update_char_count(self):
        text = self.input.toPlainText() if hasattr(self, "input") else ""
        count = len(text)
        if hasattr(self, "char_count_label"):
            self.char_count_label.setText(f"{count}/{MAX_QUESTION_CHARS}")
            if count >= CHAR_WARN_AT:
                self.char_count_label.setStyleSheet("color: #ffb454; font-size: 11px; font-weight: 700;")
            else:
                self.char_count_label.setStyleSheet("color: #8fa5bd; font-size: 11px;")

    def _update_chat_title(self):
        if self._chat_title:
            self.chat_title_label.setText(self._chat_title)
        else:
            self.chat_title_label.setText(
                assistant_text("New conversation", "Cuộc trò chuyện mới")
            )
        self.chat_title_label.setToolTip(self.chat_title_label.text())

    def _update_send_state(self):
        if not hasattr(self, "send_button"):
            return
        allowed = can_use_assistant(self._status)
        raw = self.input.toPlainText()
        has_question = bool(raw.strip())
        limit_reached = len(self._turns) >= MAX_TURNS_PER_CONVERSATION
        self.send_button.setEnabled(
            bool(allowed and has_question and len(raw) <= MAX_QUESTION_CHARS and not self._busy and not limit_reached)
        )
        self.send_button.setToolTip(
            assistant_text(
                "This conversation has reached 30 turns. Start a new chat to continue.",
                "Cuộc trò chuyện này đã đạt 30 lượt. Hãy tạo cuộc trò chuyện mới để tiếp tục.",
            )
            if limit_reached
            else assistant_text("Send question", "Gửi câu hỏi")
        )
        self.input.setEnabled(bool(allowed and not self._busy))
        self.new_chat_button.setEnabled(not self._busy)
        self.history_list.setEnabled(not self._busy)
        self.delete_chat_button.setEnabled(
            bool(not self._busy and self.history_list.currentItem() is not None)
        )
        self.clear_history_button.setEnabled(
            bool(not self._busy and self.history_list.count() > 0)
        )

    def show(self):
        if not can_use_assistant(self._status):
            self.hide()
            return
        self.retranslate()
        super().show()
        self.raise_()
        self.activateWindow()

    def focus_input(self):
        try:
            self.input.setFocus(Qt.OtherFocusReason)
        except RuntimeError:
            pass

    def _on_input_changed(self):
        raw = self.input.toPlainText()
        if len(raw) > MAX_QUESTION_CHARS:
            cursor_pos = min(self.input.textCursor().position(), MAX_QUESTION_CHARS)
            trimmed = raw[:MAX_QUESTION_CHARS]
            self.input.blockSignals(True)
            self.input.setPlainText(trimmed)
            cursor = self.input.textCursor()
            cursor.setPosition(min(cursor_pos, len(trimmed)))
            self.input.setTextCursor(cursor)
            self.input.blockSignals(False)
        self._update_char_count()
        self._update_send_state()

    def _on_chip_clicked(self, pair):
        if self._busy:
            return
        en, vi = pair
        question = vi if get_language() == "vi" else en
        self.input.setPlainText(question)
        cursor = self.input.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        self.input.setTextCursor(cursor)
        self._update_char_count()
        self._update_send_state()
        self.focus_input()

    def _update_empty_state(self):
        has_messages = bool(self._message_rows)
        if hasattr(self, "chips_widget"):
            self.chips_widget.setVisible(not has_messages)

    def _clear_messages(self):
        for row in list(self._message_rows):
            try:
                row.setParent(None)
                row.deleteLater()
            except RuntimeError:
                pass
        self._message_rows = []
        self._stop_stream_render_timer()
        self._stream_bubble = None
        self._stream_row = None
        self._pending_user_row = None
        self._stream_text = ""
        self._update_empty_state()

    def _append_bubble(self, role, text="", help_ids=None):
        row = _MessageRow(role, self.messages_widget)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 0, 0, 0)
        row_layout.setSpacing(0)
        bubble = MessageBubble(role, text, row)
        row.set_bubble(bubble)
        role_en, role_vi = ("You", "Bạn") if role == "user" else ("Assistant", "Trợ lý")
        bubble.role_label.setText(assistant_text(role_en, role_vi))
        if role == "user":
            bubble.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Minimum)
            row_layout.addStretch(1)
            row_layout.addWidget(bubble)
        else:
            row_layout.addWidget(bubble, 1)
        self.messages_layout.insertWidget(self.messages_layout.count() - 1, row)
        self._message_rows.append(row)
        if help_ids is not None:
            self._populate_actions(bubble, help_ids)
        self._update_empty_state()
        return row, bubble

    def _populate_actions(self, bubble, help_ids):
        valid_ids = validated_help_ids(help_ids)
        bubble.set_actions(
            valid_ids,
            self._handle_help_action,
            self._help_button_label,
            assistant_text(
                "Locate this control or open its help page.",
                "Tìm điều khiển này hoặc mở trang hướng dẫn.",
            ),
        )

    def _remove_pending_row(self, row):
        if row is None:
            return
        try:
            if row in self._message_rows:
                self._message_rows.remove(row)
            row.setParent(None)
            row.deleteLater()
        except RuntimeError:
            pass

    def _remove_stream_bubble(self):
        self._stop_stream_render_timer()
        row = self._stream_row
        self._stream_row = None
        self._stream_bubble = None
        self._stream_text = ""
        self._remove_pending_row(row)
        self._update_empty_state()

    def _remove_pending_user_bubble(self):
        row = self._pending_user_row
        self._pending_user_row = None
        self._remove_pending_row(row)
        self._update_empty_state()

    def _cancel_pending_request(self, restore_question=True):
        if not self._busy and self._active_token is None:
            return
        question = self._pending_question
        self._remove_stream_bubble()
        self._remove_pending_user_bubble()
        self._invalidate_request()
        if restore_question and question:
            self.input.blockSignals(True)
            self.input.setPlainText(question)
            self.input.blockSignals(False)
            cursor = self.input.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self.input.setTextCursor(cursor)
        self._update_char_count()
        self._update_send_state()

    def closeEvent(self, event):
        self._cancel_pending_request()
        super().closeEvent(event)

    def hideEvent(self, event):
        self._cancel_pending_request()
        super().hideEvent(event)

    def _scroll_to_bottom(self):
        try:
            bar = self.scroll_area.verticalScrollBar()
            bar.setValue(bar.maximum())
        except RuntimeError:
            pass

    def _is_scroll_near_bottom(self, threshold=32):
        try:
            bar = self.scroll_area.verticalScrollBar()
            return bar.maximum() - bar.value() <= threshold
        except RuntimeError:
            return True

    def _restore_scroll_value(self, value):
        try:
            bar = self.scroll_area.verticalScrollBar()
            bar.setValue(min(value, bar.maximum()))
        except RuntimeError:
            pass

    def _stop_stream_render_timer(self):
        timer = getattr(self, "_stream_render_timer", None)
        if timer is not None:
            try:
                timer.stop()
            except RuntimeError:
                pass

    def _flush_stream_render(self):
        if not self._busy:
            return
        bubble = self._stream_bubble
        if bubble is None:
            return
        try:
            bubble.set_text(self._stream_text, streaming=True)
        except RuntimeError:
            pass

    def _handle_help_action(self, help_id):
        hid = str(help_id or "").strip()
        if not is_known_help_id(hid):
            return
        anchor = self._anchor_window
        if hid == "character_editor.dialog" and anchor is not None:
            try:
                gui = anchor if anchor.isWindow() else anchor.window()
            except RuntimeError:
                gui = None
            controller = getattr(gui, "character_controller", None) if gui is not None else None
            opener = getattr(controller, "open_editor", None)
            if callable(opener):
                try:
                    opener()
                    return
                except Exception:
                    pass
        locate_fn = self._locate_fn or locate_help_target
        open_help_fn = self._open_help_fn or open_help
        located = False
        try:
            if anchor is not None:
                try:
                    located = bool(locate_fn(hid, anchor_window=anchor))
                except TypeError:
                    located = bool(locate_fn(hid))
            else:
                located = bool(locate_fn(hid))
        except Exception:
            located = False
        if located:
            return
        try:
            if anchor is not None:
                try:
                    open_help_fn(hid, context_widget=anchor)
                except TypeError:
                    open_help_fn(hid)
            else:
                open_help_fn(hid)
        except Exception:
            pass

    def _on_new_chat_clicked(self):
        if self._busy:
            return
        self._start_new_chat()
        self.focus_input()

    def _start_new_chat(self):
        self._chat_id = None
        self._turns = []
        self._chat_title = ""
        self._clear_messages()
        self._loading_history = True
        try:
            self.history_list.clearSelection()
            self.history_list.setCurrentItem(None)
        except RuntimeError:
            pass
        self._loading_history = False
        self._clear_notice()
        self._update_chat_title()
        self._update_send_state()

    def _prepare_history(self):
        if self._provided_history:
            return
        if not self._owner_id:
            self.history = None
            return
        try:
            factory = self._history_factory or _default_history_factory
            self.history = factory(self._owner_id)
        except Exception:
            self.history = None

    def _refresh_conversations(self, select_id=None):
        self._loading_history = True
        try:
            self.history_list.clear()
            rows = []
            if self.history is not None:
                try:
                    rows = self.history.conversations() or []
                except Exception:
                    rows = []
                    self._set_notice(
                        (
                            "Could not load chat history.",
                            "Không tải được lịch sử trò chuyện.",
                        )
                    )
            for item in rows:
                if not isinstance(item, dict):
                    continue
                cid = item.get("id")
                if cid is None:
                    continue
                title = str(item.get("title") or "").strip()
                if not title:
                    title = assistant_text("Untitled chat", "Cuộc trò chuyện chưa đặt tên")
                entry = QListWidgetItem(title)
                entry.setData(Qt.UserRole, cid)
                entry.setToolTip(title)
                self.history_list.addItem(entry)
                if select_id is not None and str(cid) == str(select_id):
                    self.history_list.setCurrentItem(entry)
        finally:
            self._loading_history = False
        self._update_send_state()

    def _normalize_turns(self, turns):
        normalized = []
        if not isinstance(turns, (list, tuple)):
            return normalized
        for turn in turns:
            if not isinstance(turn, dict):
                continue
            help_ids = _normalize_help_ids(turn.get("help_ids"))
            normalized.append(
                {
                    "question": str(turn.get("question") or ""),
                    "answer": str(turn.get("answer") or ""),
                    "help_ids": help_ids,
                }
            )
        return normalized

    def _render_turns(self, turns):
        self._clear_messages()
        self._turns = self._normalize_turns(turns)
        for turn in self._turns:
            self._append_bubble("user", turn["question"])
            self._append_bubble("assistant", turn["answer"], turn["help_ids"])
        self._update_empty_state()
        self._update_send_state()
        try:
            self.scroll_area.verticalScrollBar().setValue(0)
        except RuntimeError:
            pass

    def _on_conversation_selected(self, current, _previous=None):
        if self._loading_history or self._busy:
            return
        if current is None:
            self._update_send_state()
            return
        cid = current.data(Qt.UserRole)
        if cid is None or str(cid) == str(self._chat_id):
            self._update_send_state()
            return
        turns = []
        if self.history is not None:
            try:
                turns = self.history.turns(cid) or []
            except Exception:
                self._set_notice(
                    (
                        "Could not load this conversation.",
                        "Không tải được cuộc trò chuyện này.",
                    )
                )
                turns = []
        self._chat_id = cid
        self._chat_title = current.text()
        self._clear_notice()
        self._render_turns(turns)
        self._update_chat_title()
        self.focus_input()

    def _on_delete_chat_clicked(self):
        if self._busy:
            return
        item = self.history_list.currentItem()
        if item is None or self.history is None:
            return
        cid = item.data(Qt.UserRole)
        if cid is None:
            return
        try:
            self.history.delete(cid)
        except Exception:
            self._set_notice(
                (
                    "Could not delete this conversation.",
                    "Không xóa được cuộc trò chuyện này.",
                )
            )
            return
        was_current = self._chat_id is not None and str(cid) == str(self._chat_id)
        if was_current:
            self._start_new_chat()
            self._refresh_conversations(select_id=None)
        else:
            self._refresh_conversations(select_id=self._chat_id)
            self._update_chat_title()

    def _on_clear_history_clicked(self):
        if self._busy or self.history is None:
            return
        try:
            self.history.clear()
        except Exception:
            self._set_notice(
                (
                    "Could not clear chat history.",
                    "Không xóa được lịch sử trò chuyện.",
                )
            )
            return
        self._start_new_chat()
        self._refresh_conversations(select_id=None)
        self.focus_input()

    def _search_help_ids(self, question, lang):
        try:
            if self._search_fn is not None:
                raw = self._search_fn(question, lang, limit=SEARCH_HELP_LIMIT)
            else:
                raw = _default_search(question, lang, limit=SEARCH_HELP_LIMIT)
        except TypeError:
            try:
                fn = self._search_fn or _default_search
                raw = fn(question, lang)
            except Exception:
                return []
        except Exception:
            return []
        if not isinstance(raw, (list, tuple)):
            return []
        result = []
        for item in raw:
            if not isinstance(item, str):
                continue
            hid = item.strip()
            if hid and hid not in result:
                result.append(hid)
        return result[:SEARCH_HELP_LIMIT]

    def _get_client(self):
        if self._client is not None:
            return self._client
        try:
            factory = self._client_factory or _default_client_factory
            self._client = factory(self.controller)
        except Exception:
            return None
        return self._client

    def send_question(self):
        if self._busy:
            return
        if not can_use_assistant(self._status):
            self._set_notice(
                (
                    "CapCap Assistant is a Supporter benefit. Activate or verify a Supporter key to use it.",
                    "Trợ lý CapCap là quyền lợi dành cho Supporter. Hãy kích hoạt hoặc xác minh key Supporter để sử dụng.",
                )
            )
            return
        raw = self.input.toPlainText()
        question = raw.strip()
        if not question:
            return
        if len(raw) > MAX_QUESTION_CHARS:
            self._set_notice(
                (
                    "Questions are limited to 500 characters.",
                    "Câu hỏi tối đa 500 ký tự.",
                )
            )
            return
        if len(self._turns) >= MAX_TURNS_PER_CONVERSATION:
            self._set_notice(
                (
                    "This conversation has reached 30 turns. Start a new chat to continue.",
                    "Cuộc trò chuyện này đã đạt 30 lượt. Hãy tạo cuộc trò chuyện mới để tiếp tục.",
                )
            )
            return
        client = self._get_client()
        if client is None:
            self._set_notice(
                (
                    "The CapCap Assistant is temporarily unavailable. Please try again later.",
                    "Trợ lý CapCap tạm thời không khả dụng. Vui lòng thử lại sau.",
                )
            )
            return

        self._clear_notice()
        lang = "vi" if get_language() == "vi" else "en"
        candidate_help_ids = self._search_help_ids(question, lang)
        history_payload = [
            {"question": str(turn.get("question") or ""), "answer": str(turn.get("answer") or "")}
            for turn in self._turns[-HISTORY_CONTEXT_TURNS:]
        ]
        self._token_counter += 1
        token = self._token_counter
        self._active_token = token
        self._busy = True
        self._stream_text = ""
        self._pending_question = question

        self.input.clear()
        user_row, _user_bubble = self._append_bubble("user", question)
        self._pending_user_row = user_row
        thinking = assistant_text("Thinking…", "Đang suy nghĩ…")
        row, bubble = self._append_bubble("assistant", thinking)
        self._stream_row = row
        self._stream_bubble = bubble
        self._update_send_state()
        self._update_char_count()
        QTimer.singleShot(0, self, self._scroll_to_bottom)

        owner_id = self._owner_id
        ask_client = client

        def on_delta(chunk):
            if not isinstance(chunk, str):
                chunk = "" if chunk is None else str(chunk)
            self._emit_delta(token, chunk)

        def work():
            try:
                result = ask_client.ask(
                    question,
                    lang,
                    candidate_help_ids,
                    history_payload,
                    on_delta,
                )
                if not isinstance(result, dict):
                    self._emit_result(token, ("error", "SERVICE_UNAVAILABLE"))
                else:
                    self._emit_result(token, ("ok", result))
            except SupporterError as exc:
                code = getattr(exc, "code", None)
                if not isinstance(code, str) or not code:
                    code = "SERVICE_UNAVAILABLE"
                self._emit_result(token, ("error", code))
            except Exception as exc:
                code = getattr(exc, "code", None)
                if not isinstance(code, str) or not code:
                    code = "NETWORK" if isinstance(exc, (OSError, TimeoutError)) else "SERVICE_UNAVAILABLE"
                self._emit_result(token, ("error", code))

        threading.Thread(
            target=work,
            name="CapCap-Assistant",
            daemon=True,
        ).start()

    def _emit_delta(self, token, chunk):
        try:
            self._deltaReady.emit(token, chunk)
        except Exception:
            pass

    def _emit_result(self, token, payload):
        try:
            self._resultReady.emit(token, payload)
        except Exception:
            pass

    @Slot(int, str)
    def _on_delta(self, token, chunk):
        if self._active_token is None or token != self._active_token or not self._busy:
            return
        if not isinstance(chunk, str) or not chunk:
            return
        current = self._stream_text
        if len(current) >= 3 and chunk == current:
            return
        if len(current) >= 3 and chunk.startswith(current) and len(chunk) > len(current):
            self._stream_text = chunk
        else:
            self._stream_text = current + chunk
        following = self._is_scroll_near_bottom()
        bubble = self._stream_bubble
        if bubble is not None:
            if len(self._stream_text) <= 4000:
                self._stop_stream_render_timer()
                try:
                    bubble.set_text(self._stream_text, streaming=True)
                except RuntimeError:
                    return
            elif not self._stream_render_timer.isActive():
                # Coalesce very large streams to keep the UI responsive.
                self._stream_render_timer.start()
        if following:
            QTimer.singleShot(0, self, self._scroll_to_bottom)

    @Slot(int, object)
    def _on_result(self, token, payload):
        if self._active_token is None or token != self._active_token:
            return
        self._active_token = None
        self._stop_stream_render_timer()
        if not isinstance(payload, tuple) or len(payload) != 2:
            payload = ("error", "SERVICE_UNAVAILABLE")
        kind, data = payload
        question = self._pending_question
        self._pending_question = ""
        self._busy = False
        if kind != "ok" or not isinstance(data, dict):
            self._fail_request(question, str(data or "SERVICE_UNAVAILABLE"))
            return
        answer = data.get("answer", "")
        if not isinstance(answer, str):
            answer = "" if answer is None else str(answer)
        answer = answer.strip()
        if not answer:
            self._fail_request(question, "EMPTY_RESPONSE")
            return

        self._update_quota_from_reply(data)
        help_ids = _normalize_help_ids(data.get("help_ids"))
        bubble = self._stream_bubble
        was_near_bottom = self._is_scroll_near_bottom()
        scroll_value = self.scroll_area.verticalScrollBar().value()
        if bubble is not None:
            try:
                bubble.set_text(answer)
                self._populate_actions(bubble, help_ids)
                bubble.role_label.setText(assistant_text("Assistant", "Trợ lý"))
            except RuntimeError:
                pass
        self._stream_bubble = None
        self._stream_row = None
        self._stream_text = ""
        self._pending_user_row = None

        chat_id = self._chat_id
        returned_id = chat_id
        if self.history is not None:
            try:
                saved = self.history.append(chat_id, question, answer, list(help_ids))
                if saved is not None and str(saved) != "":
                    returned_id = saved
            except Exception:
                self._set_notice(
                    (
                        "This answer could not be saved to local chat history.",
                        "Không lưu được câu trả lời vào lịch sử cục bộ.",
                    )
                )
        self._chat_id = returned_id if returned_id is not None else chat_id
        self._turns.append(
            {"question": question, "answer": answer, "help_ids": list(help_ids)}
        )
        self._refresh_conversations(select_id=self._chat_id)
        current_item = self.history_list.currentItem()
        self._chat_title = current_item.text() if current_item is not None else ""
        self._update_chat_title()
        self._update_send_state()
        self._update_char_count()
        if was_near_bottom:
            QTimer.singleShot(0, self, self._scroll_to_bottom)
        else:
            QTimer.singleShot(0, self, lambda: self._restore_scroll_value(scroll_value))

    def _fail_request(self, question, code):
        self._remove_stream_bubble()
        self._remove_pending_user_bubble()
        if question:
            self.input.blockSignals(True)
            self.input.setPlainText(question)
            self.input.blockSignals(False)
            cursor = self.input.textCursor()
            cursor.movePosition(cursor.MoveOperation.End)
            self.input.setTextCursor(cursor)
        # ASSISTANT_LIMIT may be a per-minute or monthly limit, not the daily
        # balance; keep the last known quota until the server reports a new one.
        self._set_notice(_error_pair(code))
        self._update_char_count()
        self._update_send_state()
        self.focus_input()

    def _update_quota_from_reply(self, reply):
        remaining = _coerce_quota(reply.get("remaining_today"))
        if remaining is not None:
            self._remaining_today = remaining
        daily_limit = _coerce_quota(reply.get("daily_limit"))
        if daily_limit is not None:
            self._daily_limit = daily_limit
        self._update_quota_label()

    def _cancel_active_client(self):
        client = self._client
        if client is None:
            return
        cancel = getattr(client, "cancel", None)
        if callable(cancel):
            try:
                cancel()
            except Exception:
                pass

    def _invalidate_request(self):
        self._cancel_active_client()
        self._stop_stream_render_timer()
        self._token_counter += 1
        self._active_token = None
        self._busy = False
        self._stream_text = ""
        self._stream_bubble = None
        self._stream_row = None
        self._pending_question = ""

    def _reset_quota(self):
        self._remaining_today = None
        self._daily_limit = None
        self._update_quota_label()

    def _reset_conversation_state(self):
        self._chat_id = None
        self._turns = []
        self._chat_title = ""
        self._clear_messages()
        self._loading_history = True
        try:
            self.history_list.clearSelection()
            self.history_list.setCurrentItem(None)
        except RuntimeError:
            pass
        self._loading_history = False
        self._clear_notice()
        self._update_chat_title()
        self._update_send_state()

    def _apply_status(self, status):
        self._status = dict(status or {})
        allowed = can_use_assistant(self._status)
        owner = assistant_owner_id(self._status) if allowed else ""
        previous_owner = self._owner_id
        if not allowed:
            had_state = bool(previous_owner) or self._busy or bool(self._turns) or self._chat_id is not None
            if had_state:
                self._invalidate_request()
            self._owner_id = ""
            if not self._provided_history:
                self.history = None
            if self._client_is_default:
                self._client = None
            if had_state:
                self._reset_conversation_state()
            self._reset_quota()
            try:
                self.hide()
            except RuntimeError:
                pass
            self._update_send_state()
            return
        if owner != previous_owner:
            self._invalidate_request()
            self._reset_conversation_state()
            self._owner_id = owner
            self._reset_quota()
            if self._client_is_default:
                self._client = None
            self._prepare_history()
            self._refresh_conversations(select_id=None)
            self._update_chat_title()
            if previous_owner:
                try:
                    self.hide()
                except RuntimeError:
                    pass
        elif self.history is None and not self._provided_history:
            self._prepare_history()
            if self.history is not None:
                self._refresh_conversations(select_id=self._chat_id)
                current_item = self.history_list.currentItem()
                self._chat_title = current_item.text() if current_item is not None else ""
                self._update_chat_title()
        self._update_send_state()

class AssistantButton(QToolButton):
    """Header icon button that toggles the non-modal assistant chat panel."""

    def __init__(self, controller, anchor_window=None, parent=None):
        super().__init__(parent)
        self.controller = controller
        self._anchor_ref = weakref.ref(anchor_window) if anchor_window is not None else None
        self._dialog = None
        self.setObjectName("assistantBtn")
        self.setFixedSize(40, 40)
        self.setAutoRaise(True)
        self.setStyleSheet("""
            QToolButton#assistantBtn {
                background: #16283b;
                border: 1px solid #30475f;
                border-radius: 10px;
                padding: 0;
            }
            QToolButton#assistantBtn:hover { background: #233e57; }
        """)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.clicked.connect(self._on_clicked)
        changed = getattr(controller, "changed", None)
        if changed is not None:
            try:
                changed.connect(self.render)
            except Exception:
                pass
        self.render(getattr(controller, "status", {}))

    @Slot(dict)
    def render(self, status):
        allowed = can_use_assistant(status)
        # Always visible and clickable; ineligible clicks open the Supporter
        # benefit/activation gate instead of creating a chat or history.
        self.setVisible(True)
        self.setEnabled(True)
        if allowed:
            label = assistant_text(
                "CapCap Assistant (Supporter)",
                "Trợ lý CapCap (Supporter)",
            )
        else:
            label = assistant_text(
                "CapCap Assistant — Supporter required",
                "Trợ lý CapCap — dành cho Supporter",
            )
        self.setToolTip(label)
        self.setAccessibleName(label)
        dialog = self._live_dialog()
        if dialog is not None:
            dialog.apply_status(status)
        self.update()

    def _live_dialog(self):
        dialog = self._dialog
        if dialog is None:
            return None
        try:
            dialog.objectName()
        except RuntimeError:
            self._dialog = None
            return None
        return dialog

    def _anchor_window(self):
        anchor = self._anchor_ref() if self._anchor_ref is not None else None
        if anchor is not None:
            try:
                return anchor if anchor.isWindow() else anchor.window()
            except RuntimeError:
                return None
        try:
            return self.window()
        except RuntimeError:
            return None

    def _ensure_dialog(self):
        dialog = self._live_dialog()
        if dialog is not None:
            return dialog
        anchor = self._anchor_window()
        try:
            dialog = AssistantDialog(self.controller, parent=anchor, anchor_window=anchor)
        except Exception:
            dialog = AssistantDialog(self.controller, parent=None, anchor_window=None)
        self._dialog = dialog
        return dialog

    def open_panel(self):
        status = getattr(self.controller, "status", {}) or {}
        if not isinstance(status, dict):
            status = {}
        self.render(status)
        if not can_use_assistant(status):
            from ui.views.supporter_dialog import show_supporter_dialog

            return show_supporter_dialog(
                self.controller,
                parent=self._anchor_window(),
                assistant=True,
            )
        dialog = self._ensure_dialog()
        dialog.apply_status(status)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
        dialog.focus_input()
        return dialog

    def toggle_panel(self):
        dialog = self._live_dialog()
        if dialog is not None and dialog.isVisible():
            dialog.hide()
            return
        self.open_panel()

    def _on_clicked(self, _checked=False):
        self.toggle_panel()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.translate(8, 8)
        pen = QPen(QColor("#b8d4e9"), 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        path = QPainterPath()
        path.addRoundedRect(3, 3, 18, 13, 4, 4)
        painter.drawPath(path)
        painter.drawLine(7, 16, 6, 20)
        painter.drawLine(6, 20, 11, 16)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#8ad7ff"))
        for x in (8, 12, 16):
            painter.drawEllipse(QPoint(x, 9), 1, 1)
        painter.end()







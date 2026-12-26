"""Offscreen tests for the Supporter AI assistant chat panel (EN/VI)."""

from __future__ import annotations

import os
from pathlib import Path
import sys
import threading
import time
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui", ROOT / "tests"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QWidget,
)

from services.supporter_client import SupporterError
from ui.i18n import current_language, set_language
from ui.views import assistant_dialog as assistant_ui
from ui.views import supporter_dialog as supporter_ui
from ui.views.assistant_dialog import (
    AssistantButton,
    AssistantDialog,
    MessageBubble,
    assistant_owner_id,
    assistant_text,
    can_use_assistant,
    privacy_disclosure_text,
    safe_markdown_html,
)
from ui.views.supporter_dialog import SupporterDialog, benefits_text
from qt_language_settings import isolate_language_settings


def setUpModule():
    isolate_language_settings()


_UNSET = object()


def make_status(owner_id="supporter-key-1", *, verified=True, active=True):
    status = {"verified": verified, "active": active}
    if owner_id is not None:
        status["id"] = owner_id
    return status


def wait_until(app, predicate, timeout=4.0):
    deadline = time.monotonic() + timeout
    while not predicate() and time.monotonic() < deadline:
        app.processEvents()
        QTest.qWait(5)
    app.processEvents()
    return bool(predicate())


class FakeController(QObject):
    changed = Signal(dict)

    def __init__(self, status=None):
        super().__init__()
        self.status = dict(status or {})
        self.client = object()
        self.run_calls = []

    def run(self, action, *args):
        self.run_calls.append((action, args))


class FakeHistory:
    def __init__(self, owner_id="", conversations=None, turns=None):
        self.owner_id = owner_id
        self._conversations = [dict(item) for item in (conversations or [])]
        self._turns = {}
        for cid, rows in (turns or {}).items():
            self._turns[str(cid)] = [dict(row) for row in rows]
        self.append_calls = []
        self.deleted = []
        self.clear_calls = 0
        self._next_id = 1

    def seed(self, chat_id, title, rows):
        if not any(str(c.get("id")) == str(chat_id) for c in self._conversations):
            self._conversations.append({"id": chat_id, "title": title})
        self._turns[str(chat_id)] = [dict(row) for row in rows]

    def conversations(self):
        return [dict(item) for item in self._conversations]

    def turns(self, chat_id):
        return [
            dict(row, help_ids=list(row.get("help_ids") or []))
            for row in self._turns.get(str(chat_id), [])
        ]

    def append(self, chat_id, question, answer, help_ids):
        cid = chat_id
        if cid is None or not any(str(c.get("id")) == str(cid) for c in self._conversations):
            cid = f"chat-{self._next_id}"
            self._next_id += 1
            self._conversations.append({"id": cid, "title": question[:40]})
        self._turns.setdefault(str(cid), []).append(
            {"question": question, "answer": answer, "help_ids": list(help_ids)}
        )
        self.append_calls.append(
            {
                "chat_id": chat_id,
                "question": question,
                "answer": answer,
                "help_ids": list(help_ids),
            }
        )
        return cid

    def delete(self, chat_id):
        self.deleted.append(chat_id)
        self._conversations = [
            c for c in self._conversations if str(c.get("id")) != str(chat_id)
        ]
        self._turns.pop(str(chat_id), None)

    def clear(self):
        self.clear_calls += 1
        self._conversations = []
        self._turns = {}


class FakeClient:
    def __init__(
        self,
        answer="Assistant answer",
        chunks=(),
        remaining_today=4,
        daily_limit=5,
        help_ids=(),
        script=None,
    ):
        self.answer = answer
        self.chunks = list(chunks)
        self.remaining_today = remaining_today
        self.daily_limit = daily_limit
        self.help_ids = list(help_ids)
        self.script = script
        self.calls = []
        self.started = threading.Event()

    def ask(self, question, lang, help_ids, history, on_delta):
        record = {
            "question": question,
            "lang": lang,
            "help_ids": list(help_ids),
            "history": [dict(item) for item in history],
            "thread": threading.get_ident(),
            "daemon": threading.current_thread().daemon,
        }
        self.calls.append(record)
        self.started.set()
        if self.script is not None:
            return self.script(record, on_delta)
        for chunk in self.chunks:
            on_delta(chunk)
        return {
            "remaining_today": self.remaining_today,
            "daily_limit": self.daily_limit,
            "help_ids": list(self.help_ids),
            "answer": self.answer,
        }


class AssistantTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app._capcap_test_mode = True

    def setUp(self):
        self._original_language = current_language()
        set_language("en")
        self._widgets = []
        self._controllers = []
        self._dialogs = []

    def tearDown(self):
        active_gate = supporter_ui._live_active_dialog()
        if active_gate is not None and active_gate not in self._widgets:
            self._widgets.append(active_gate)
        supporter_ui._ACTIVE_SUPPORTER_DIALOG = None
        for dialog in reversed(self._dialogs):
            try:
                dialog.close()
                dialog.deleteLater()
            except RuntimeError:
                pass
        for controller in reversed(self._controllers):
            try:
                controller.deleteLater()
            except RuntimeError:
                pass
        for widget in reversed(self._widgets):
            try:
                widget.close()
                widget.deleteLater()
            except RuntimeError:
                pass
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.app.processEvents()
        set_language(self._original_language)

    def track_widget(self, widget):
        self._widgets.append(widget)
        return widget

    def track_controller(self, controller):
        self._controllers.append(controller)
        return controller

    def track_dialog(self, dialog):
        self._dialogs.append(dialog)
        return dialog

    def make_dialog(
        self,
        *,
        status=None,
        history=_UNSET,
        client=_UNSET,
        controller=None,
        **kwargs,
    ):
        initial_status = make_status() if status is None else status
        if controller is None:
            controller = self.track_controller(FakeController(initial_status))
        if history is _UNSET:
            history = FakeHistory(getattr(controller, "status", {}).get("id", ""))
        if client is _UNSET:
            client = FakeClient()
        dialog = AssistantDialog(
            controller,
            history=history,
            client=client,
            status=getattr(controller, "status", initial_status),
            **kwargs,
        )
        self.track_dialog(dialog)
        return dialog, controller

    def send(self, dialog, question="How do I export a video?"):
        dialog.input.setPlainText(question)
        dialog.send_question()

    def bubbles(self, dialog):
        return dialog.findChildren(MessageBubble)

    def bubble_texts(self, dialog):
        return [bubble.text() for bubble in self.bubbles(dialog)]


class EligibilityAndCopyTests(AssistantTestCase):
    def test_can_use_assistant_requires_verified_active_and_id(self):
        self.assertTrue(can_use_assistant(make_status("  supporter-1  ")))
        self.assertEqual(assistant_owner_id(make_status("  supporter-1  ")), "supporter-1")
        for status in (
            None,
            {},
            {"verified": False, "active": True, "id": "k"},
            {"verified": True, "active": False, "id": "k"},
            {"verified": True, "active": True},
            {"verified": True, "active": True, "id": ""},
            {"verified": True, "active": True, "id": "   "},
            {"verified": True, "active": True, "id": None},
            {"verified": True, "active": True, "id": 123},
            {"verified": True, "active": True, "id": ["k"]},
            {"verified": True, "active": True, "id": {"id": "k"}},
            {"verified": 1, "active": 1, "id": "k"},
            {"verified": "yes", "active": True, "id": "k"},
        ):
            with self.subTest(status=status):
                self.assertFalse(can_use_assistant(status))
                self.assertEqual(assistant_owner_id(status), "")

    def test_malformed_status_shows_gate_without_creating_chat_history_or_ai(self):
        controller = self.track_controller(FakeController({"verified": True, "active": True, "id": 42}))
        button = AssistantButton(controller)
        self.track_widget(button)
        self.assertFalse(button.isHidden())
        self.assertTrue(button.isEnabled())
        with patch.object(assistant_ui, "_default_history_factory") as history_factory, \
                patch.object(assistant_ui, "_default_client_factory") as client_factory:
            gate = button.open_panel()
            self.assertIsInstance(gate, SupporterDialog)
            self.track_widget(gate)
            self.assertTrue(gate.isVisible())
            self.assertFalse(gate.isModal())
            self.assertFalse(gate.isHidden())
            self.assertTrue(gate.assistant)
            self.assertIn("Supporter benefit", gate.assistant_gate_title.text())
            self.assertIsNone(button._live_dialog())
            history_factory.assert_not_called()
            client_factory.assert_not_called()
            gate.close()
        dialog, _controller = self.make_dialog(
            status={"verified": True, "active": True, "id": ["unsupported"]}
        )
        dialog.show()
        self.assertFalse(dialog.isVisible())
        self.assertTrue(dialog.isHidden())

    def test_dialog_is_non_modal_resizable_and_gated(self):
        dialog, controller = self.make_dialog(status=make_status())
        self.assertFalse(dialog.isModal())
        self.assertNotEqual(dialog.windowModality(), Qt.ApplicationModal)
        self.assertTrue(dialog.isSizeGripEnabled())
        self.assertGreaterEqual(dialog.minimumWidth(), 600)
        self.assertGreaterEqual(dialog.minimumHeight(), 400)
        dialog.show()
        self.assertTrue(dialog.isVisible())
        dialog.close()
        dialog.show()
        self.assertTrue(dialog.isVisible())

        for bad in (
            {"verified": False, "active": True, "id": "k"},
            {"verified": True, "active": False, "id": "k"},
            {"verified": True, "active": True, "id": ""},
        ):
            with self.subTest(bad=bad):
                dialog2, controller2 = self.make_dialog(status=bad)
                dialog2.show()
                self.assertFalse(dialog2.isVisible())
                self.assertTrue(dialog2.isHidden())
                self.assertFalse(dialog2.send_button.isEnabled())
                dialog2.send_question()
                self.assertIn("Supporter", dialog2.notice_label.text())
                dialog2.show()
                self.assertFalse(dialog2.isVisible())
                dialog2.deleteLater()

        # When the key becomes invalid while open, the panel hides safely.
        controller.status = {"verified": False, "active": False, "id": "k"}
        controller.changed.emit(controller.status)
        self.app.processEvents()
        self.assertFalse(dialog.isVisible())
        self.assertTrue(dialog.isHidden())

    def test_english_copy_and_disclaimer(self):
        set_language("en")
        dialog, _controller = self.make_dialog(status=make_status())
        self.assertEqual(dialog.windowTitle(), "CapCap Assistant")
        self.assertEqual(dialog.title_label.text(), "CapCap Assistant")
        self.assertEqual(dialog.sidebar_title.text(), "History")
        self.assertEqual(dialog.new_chat_button.text(), "New chat")
        self.assertEqual(dialog.delete_chat_button.text(), "Delete")
        self.assertEqual(dialog.clear_history_button.text(), "Clear all")
        self.assertEqual(dialog.send_button.text(), "Send")
        self.assertEqual(dialog.chip_buttons[0][0].text(), "How do I export a video?")
        self.assertEqual(dialog.chips_caption.text(), "Examples")
        privacy = privacy_disclosure_text()
        self.assertEqual(dialog.privacy_button.toolTip(), privacy)
        self.assertEqual(dialog.privacy_button.accessibleDescription(), privacy)
        self.assertEqual(dialog.privacy_button.accessibleName(), "Privacy and data use")
        self.assertFalse(dialog.privacy_button.isHidden())
        self.assertIs(dialog.privacy_button.parentWidget(), dialog.chat_panel)
        self.assertIn("Before you send", privacy)
        self.assertIn("up to 3 previous exchanges", privacy)
        self.assertIn("external AI service", privacy)
        self.assertIn("through CapCap", privacy)
        self.assertIn("saved locally", privacy)
        self.assertIn("device", privacy)
        self.assertIn("Do not include project data", privacy)
        # The verbose disclosure is not persistent body text.
        self.assertFalse(hasattr(dialog, "privacy_label"))
        for label in dialog.findChildren(QLabel):
            self.assertNotIn("Before you send", label.text())
            self.assertNotIn("Do not include project data", label.text())
        self.assertIn("Remaining today", dialog.quota_label.text())
        self.assertEqual(dialog.char_count_label.text(), "0/500")
        placeholder = dialog.input.placeholderText()
        self.assertLessEqual(len(placeholder), 30)
        self.assertEqual(dialog.input.toolTip(), "Enter to send, Shift+Enter for a new line")
        self.assertIn("Shift+Enter", dialog.input.accessibleDescription())
        self.assertIn("Enter to send", dialog.input.accessibleDescription())

    def test_vietnamese_copy_and_disclaimer(self):
        set_language("vi")
        dialog, _controller = self.make_dialog(status=make_status())
        self.assertEqual(dialog.windowTitle(), "Trợ lý CapCap")
        self.assertEqual(dialog.title_label.text(), "Trợ lý CapCap")
        self.assertEqual(dialog.sidebar_title.text(), "Lịch sử")
        self.assertEqual(dialog.new_chat_button.text(), "Cuộc trò chuyện mới")
        self.assertEqual(dialog.delete_chat_button.text(), "Xóa")
        self.assertEqual(dialog.clear_history_button.text(), "Xóa tất cả")
        self.assertEqual(dialog.send_button.text(), "Gửi")
        self.assertEqual(dialog.chip_buttons[0][0].text(), "Làm sao để xuất video?")
        self.assertEqual(dialog.chips_caption.text(), "Ví dụ")
        privacy = privacy_disclosure_text()
        self.assertEqual(dialog.privacy_button.toolTip(), privacy)
        self.assertEqual(dialog.privacy_button.accessibleDescription(), privacy)
        self.assertEqual(dialog.privacy_button.accessibleName(), "Quyền riêng tư và sử dụng dữ liệu")
        self.assertIn("Trước khi gửi", privacy)
        self.assertIn("tối đa 3 lượt", privacy)
        self.assertIn("AI bên ngoài", privacy)
        self.assertIn("CapCap", privacy)
        self.assertIn("lưu cục bộ", privacy)
        self.assertIn("Không nhập dữ liệu dự án", privacy)
        self.assertFalse(hasattr(dialog, "privacy_label"))
        for label in dialog.findChildren(QLabel):
            self.assertNotIn("Trước khi gửi", label.text())
        self.assertIn("Còn lại hôm nay", dialog.quota_label.text())
        placeholder = dialog.input.placeholderText()
        self.assertLessEqual(len(placeholder), 30)
        self.assertEqual(dialog.input.toolTip(), "Enter để gửi, Shift+Enter để xuống dòng")
        self.assertIn("Shift+Enter", dialog.input.accessibleDescription())
        self.assertIn("Enter để gửi", dialog.input.accessibleDescription())
        dialog.show()
        set_language("en")
        dialog.show()
        self.assertEqual(dialog.title_label.text(), "CapCap Assistant")

    def test_example_chips_prefill_without_sending(self):
        client = FakeClient()
        dialog, _controller = self.make_dialog(client=client)
        set_language("en")
        dialog.chip_buttons[1][0].click()
        self.assertEqual(dialog.input.toPlainText(), "How do I add blur to a region?")
        self.assertEqual(client.calls, [])
        self.assertTrue(dialog.send_button.isEnabled())
        set_language("vi")
        dialog.retranslate()
        dialog.chip_buttons[0][0].click()
        self.assertEqual(dialog.input.toPlainText(), "Làm sao để xuất video?")
        self.assertEqual(client.calls, [])


class ComposerAndStreamingTests(AssistantTestCase):
    def test_character_counter_warns_at_ninety_percent_and_caps_at_500(self):
        dialog, _controller = self.make_dialog()
        normal_style = dialog.char_count_label.styleSheet()
        dialog.input.setPlainText("a" * 449)
        self.assertEqual(dialog.char_count_label.text(), "449/500")
        self.assertEqual(dialog.char_count_label.styleSheet(), normal_style)

        dialog.input.setPlainText("a" * 450)
        self.assertEqual(dialog.char_count_label.text(), "450/500")
        warning_style = dialog.char_count_label.styleSheet()
        self.assertNotEqual(warning_style, normal_style)
        self.assertIn("color", warning_style)

        dialog.input.setPlainText("b" * 450)
        self.assertEqual(dialog.char_count_label.styleSheet(), warning_style)

        dialog.input.setPlainText("c" * 700)
        self.assertEqual(len(dialog.input.toPlainText()), 500)
        self.assertEqual(dialog.char_count_label.text(), "500/500")
        self.assertEqual(dialog.char_count_label.styleSheet(), warning_style)

    def test_enter_sends_and_shift_enter_inserts_newline(self):
        client = FakeClient(answer="Done")
        dialog, _controller = self.make_dialog(client=client)
        dialog.show()
        dialog.input.setPlainText("First line")
        cursor = dialog.input.textCursor()
        cursor.movePosition(cursor.MoveOperation.End)
        dialog.input.setTextCursor(cursor)
        QTest.keyClick(dialog.input, Qt.Key_Return, Qt.ShiftModifier)
        self.app.processEvents()
        self.assertEqual(client.calls, [])
        self.assertIn("\n", dialog.input.toPlainText())

        dialog.input.setPlainText("How do I export?")
        dialog.input.setFocus()
        QTest.keyClick(dialog.input, Qt.Key_Return)
        self.assertTrue(wait_until(self.app, lambda: bool(client.calls) and not dialog._busy))
        self.assertEqual(client.calls[0]["question"], "How do I export?")
        self.assertEqual(self.bubble_texts(dialog), ["How do I export?", "Done"])

    def test_streaming_deltas_work_off_gui_thread_and_update_ui(self):
        import threading

        release = threading.Event()
        first_chunk_seen = threading.Event()

        def script(record, on_delta):
            on_delta("Hello ")
            on_delta("from ")
            first_chunk_seen.set()
            release.wait(4.0)
            on_delta("worker")
            return {
                "remaining_today": 4,
                "daily_limit": 5,
                "help_ids": ["editor.export"],
                "answer": "Hello from worker",
            }

        client = FakeClient(script=script)
        dialog, _controller = self.make_dialog(client=client)
        dialog.show()
        main_thread = threading.get_ident()
        self.send(dialog, "Stream please")

        self.assertTrue(first_chunk_seen.wait(4.0))
        self.assertTrue(
            wait_until(self.app, lambda: "Hello from " in dialog._stream_text),
            dialog._stream_text,
        )
        # The GUI event loop is still responsive while the worker blocks.
        self.assertTrue(dialog._busy)
        self.assertEqual(self.bubbles(dialog)[-1].text(), "Hello from ")
        release.set()
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(client.calls[0]["thread"], client.calls[0]["thread"])
        self.assertNotEqual(client.calls[0]["thread"], main_thread)
        self.assertTrue(client.calls[0]["daemon"])
        self.assertEqual(self.bubbles(dialog)[-1].text(), "Hello from worker")
        self.assertEqual(self.bubble_texts(dialog), ["Stream please", "Hello from worker"])
        self.assertEqual(dialog.quota_label.text(), "Remaining today: 4/5")
        self.assertEqual(dialog.send_button.isEnabled(), False)
        self.assertEqual(len(dialog.history.append_calls), 1)
        self.assertEqual(dialog.history.append_calls[0]["answer"], "Hello from worker")

    def test_cumulative_snapshot_callbacks_are_supported(self):
        def script(_record, on_delta):
            on_delta("Hel")
            on_delta("Hello")
            on_delta("Hello world")
            return {
                "remaining_today": 2,
                "daily_limit": 5,
                "help_ids": [],
                "answer": "Hello world",
            }

        client = FakeClient(script=script)
        dialog, _controller = self.make_dialog(client=client)
        self.send(dialog, "Snapshots")
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(self.bubbles(dialog)[-1].text(), "Hello world")

    def test_duplicate_send_is_blocked_while_busy(self):
        import threading

        release = threading.Event()
        started = threading.Event()

        def script(_record, _on_delta):
            started.set()
            release.wait(4.0)
            return {
                "remaining_today": 3,
                "daily_limit": 5,
                "help_ids": [],
                "answer": "One answer",
            }

        client = FakeClient(script=script)
        dialog, _controller = self.make_dialog(client=client)
        dialog.input.setPlainText("First question")
        dialog.send_question()
        self.assertTrue(started.wait(4.0))
        self.assertTrue(dialog._busy)
        self.assertFalse(dialog.send_button.isEnabled())
        self.assertFalse(dialog.input.isEnabled())
        dialog.input.setPlainText("Second question")
        dialog.send_question()
        dialog.send_button.click()
        self.assertEqual(len(client.calls), 1)
        release.set()
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(len(dialog.history.append_calls), 1)


class ErrorAndQuotaTests(AssistantTestCase):
    def test_network_error_restores_question_and_does_not_save_history(self):
        set_language("en")

        def script(_record, _on_delta):
            raise SupporterError("NETWORK")

        history = FakeHistory("supporter-key-1")
        dialog, _controller = self.make_dialog(history=history, client=FakeClient(script=script))
        dialog.show()
        self.send(dialog, "Offline question")
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(history.append_calls, [])
        self.assertEqual(dialog.input.toPlainText(), "Offline question")
        self.assertEqual(self.bubbles(dialog), [])
        self.assertFalse(dialog.notice_label.isHidden())
        self.assertIn("internet connection", dialog.notice_label.text())
        self.assertFalse(dialog.chips_widget.isHidden())
        self.assertEqual(dialog._turns, [])
        self.assertTrue(dialog.send_button.isEnabled())

    def test_limit_error_keeps_quota_and_allows_retry_after_rollover(self):
        set_language("vi")
        calls = []

        def script(record, _on_delta):
            calls.append(record)
            if len(calls) == 1:
                return {
                    "remaining_today": 2,
                    "daily_limit": 5,
                    "help_ids": [],
                    "answer": "Trả lời đầu tiên",
                }
            if len(calls) == 2:
                raise SupporterError("ASSISTANT_LIMIT")
            return {
                "remaining_today": 5,
                "daily_limit": 5,
                "help_ids": [],
                "answer": "Sau khi giới hạn hồi phục",
            }

        history = FakeHistory("supporter-key-1")
        dialog, _controller = self.make_dialog(
            history=history, client=FakeClient(script=script)
        )
        self.send(dialog, "Câu hỏi 1")
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(dialog.quota_label.text(), "Còn lại hôm nay: 2/5")
        self.assertEqual(len(history.append_calls), 1)

        self.send(dialog, "Câu hỏi 2")
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertIn("giới hạn", dialog.notice_label.text())
        # ASSISTANT_LIMIT can be per-minute/monthly; it must not zero the daily quota.
        self.assertEqual(dialog.quota_label.text(), "Còn lại hôm nay: 2/5")
        self.assertEqual(dialog.input.toPlainText(), "Câu hỏi 2")
        self.assertEqual(len(history.append_calls), 1)
        self.assertEqual(self.bubble_texts(dialog), ["Câu hỏi 1", "Trả lời đầu tiên"])
        self.assertTrue(dialog.send_button.isEnabled())

        # Retrying after the rollover succeeds without restarting the panel.
        dialog.send_question()
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(len(calls), 3)
        self.assertEqual(dialog.quota_label.text(), "Còn lại hôm nay: 5/5")
        self.assertEqual(len(history.append_calls), 2)
        self.assertEqual(
            self.bubble_texts(dialog)[-1], "Sau khi giới hạn hồi phục"
        )

    def test_error_codes_are_localized_en_and_vi(self):
        cases_en = {
            "ASSISTANT_DISABLED": "temporarily unavailable",
            "ASSISTANT_BUSY": "busy",
            "SERVICE_UNAVAILABLE": "temporarily unavailable",
        }
        set_language("en")
        for code, phrase in cases_en.items():
            with self.subTest(lang="en", code=code):
                def script(_record, _on_delta, c=code):
                    raise SupporterError(c)

                dialog, _controller = self.make_dialog(client=FakeClient(script=script))
                self.send(dialog, "Question")
                self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
                self.assertIn(phrase, dialog.notice_label.text())
                self.assertEqual(dialog.input.toPlainText(), "Question")

        set_language("vi")
        for code, phrase in {
            "ASSISTANT_DISABLED": "tạm thời không khả dụng",
            "ASSISTANT_BUSY": "đang bận",
            "NETWORK": "kết nối mạng",
        }.items():
            with self.subTest(lang="vi", code=code):
                def script(_record, _on_delta, c=code):
                    raise SupporterError(c)

                dialog, _controller = self.make_dialog(client=FakeClient(script=script))
                self.send(dialog, "Câu hỏi")
                self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
                self.assertIn(phrase, dialog.notice_label.text())
                self.assertEqual(dialog.input.toPlainText(), "Câu hỏi")

    def test_empty_answer_is_treated_as_error(self):
        set_language("en")
        client = FakeClient(answer="   ", remaining_today=1, daily_limit=5)
        history = FakeHistory("supporter-key-1")
        dialog, _controller = self.make_dialog(history=history, client=client)
        self.send(dialog, "Empty answer question")
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertIn("No answer", dialog.notice_label.text())
        self.assertEqual(dialog.input.toPlainText(), "Empty answer question")
        self.assertEqual(self.bubbles(dialog), [])
        self.assertEqual(history.append_calls, [])

    def test_quota_display_updates_after_success_in_both_languages(self):
        client = FakeClient(answer="Answer", remaining_today=4, daily_limit=5)
        dialog, _controller = self.make_dialog(client=client)
        self.assertIn("—", dialog.quota_label.text())
        self.send(dialog, "Quota question")
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(dialog.quota_label.text(), "Remaining today: 4/5")
        set_language("vi")
        dialog.retranslate()
        self.assertEqual(dialog.quota_label.text(), "Còn lại hôm nay: 4/5")


class HistoryTests(AssistantTestCase):
    def seeded_history(self):
        return FakeHistory(
            "supporter-key-1",
            conversations=[
                {"id": "c1", "title": "Export help"},
                {"id": "c2", "title": "Blur help"},
            ],
            turns={
                "c1": [
                    {
                        "question": "How do I export?",
                        "answer": "Use Export.",
                        "help_ids": ["editor.export"],
                    }
                ],
                "c2": [
                    {
                        "question": "How do I blur?",
                        "answer": "Use blur.",
                        "help_ids": [],
                    }
                ],
            },
        )

    def test_history_list_selection_new_save_delete_and_clear(self):
        set_language("en")
        history = self.seeded_history()
        client = FakeClient(answer="Saved answer")
        dialog, _controller = self.make_dialog(history=history, client=client)
        dialog.show()
        self.assertEqual(dialog.history_list.count(), 2)
        self.assertEqual(dialog.history_list.item(0).text(), "Export help")
        self.assertEqual(dialog.history_list.item(1).text(), "Blur help")
        self.assertTrue(dialog.chips_widget.isVisible())
        self.assertNotEqual(dialog._chat_id, "c1")

        dialog.history_list.setCurrentRow(0)
        self.app.processEvents()
        self.assertFalse(dialog.chips_widget.isVisible())
        self.assertEqual(dialog._chat_id, "c1")
        self.assertEqual(dialog.chat_title_label.text(), "Export help")
        self.assertEqual(
            self.bubble_texts(dialog),
            ["How do I export?", "Use Export."],
        )
        self.assertEqual(len(dialog._turns), 1)
        self.assertTrue(dialog.delete_chat_button.isEnabled())
        self.assertTrue(dialog.clear_history_button.isEnabled())

        dialog.new_chat_button.click()
        self.assertEqual(dialog._chat_id, None)
        self.assertEqual(self.bubbles(dialog), [])
        self.assertIsNone(dialog.history_list.currentItem())
        self.assertEqual(dialog.chat_title_label.text(), "New conversation")
        self.assertFalse(dialog.chips_widget.isHidden())

        self.send(dialog, "Fresh question")
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(len(history.append_calls), 1)
        self.assertEqual(history.append_calls[0]["chat_id"], None)
        self.assertEqual(history.append_calls[0]["question"], "Fresh question")
        self.assertEqual(dialog._chat_id, "chat-1")
        self.assertEqual(dialog.history_list.count(), 3)
        self.assertIsNotNone(dialog.history_list.currentItem())
        self.assertEqual(dialog.history_list.currentItem().data(Qt.UserRole), "chat-1")
        self.assertEqual(dialog.chat_title_label.text(), dialog.history_list.currentItem().text())

        # A follow-up in the same conversation reuses the chat id.
        self.send(dialog, "Follow-up")
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(history.append_calls[1]["chat_id"], "chat-1")
        self.assertEqual(len(dialog._turns), 2)

        dialog.delete_chat_button.click()
        self.app.processEvents()
        self.assertEqual(history.deleted, ["chat-1"])
        self.assertEqual(dialog.history_list.count(), 2)
        self.assertEqual(dialog._chat_id, None)
        self.assertEqual(self.bubbles(dialog), [])

        dialog.history_list.setCurrentRow(0)
        self.app.processEvents()
        self.assertTrue(dialog._chat_id)
        dialog.clear_history_button.click()
        self.app.processEvents()
        self.assertEqual(history.clear_calls, 1)
        self.assertEqual(dialog.history_list.count(), 0)
        self.assertEqual(self.bubbles(dialog), [])
        self.assertEqual(dialog._chat_id, None)

    def test_help_actions_are_validated_and_use_locate_with_open_help_fallback(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        set_language("en")
        help_ids = [
            "editor.export",
            "not.a.real.help.id",
            "scenario.stt_inaccurate_ocr",
            "character_editor.dialog",
            "editor.export",
            "",
            None,
        ]
        history = FakeHistory(
            "supporter-key-1",
            conversations=[{"id": "c1", "title": "Mixed"}],
            turns={
                "c1": [
                    {
                        "question": "Show me actions",
                        "answer": "Try these.",
                        "help_ids": help_ids,
                    }
                ]
            },
        )
        anchor = QWidget()
        self.track_widget(anchor)
        anchor.character_controller = SimpleNamespace(open_editor=MagicMock())
        locate_calls = []
        open_help_calls = []

        def locate_fn(hid, anchor_window=None):
            locate_calls.append((hid, anchor_window))
            return hid == "editor.export"

        def open_help_fn(hid, context_widget=None):
            open_help_calls.append((hid, context_widget))

        dialog, _controller = self.make_dialog(
            history=history,
            anchor_window=anchor,
            locate_fn=locate_fn,
            open_help_fn=open_help_fn,
        )
        dialog.show()
        dialog.history_list.setCurrentRow(0)
        self.app.processEvents()
        assistant_bubble = self.bubbles(dialog)[-1]
        buttons = assistant_bubble.help_buttons
        self.assertEqual(
            [hid for _button, hid in buttons],
            ["editor.export", "scenario.stt_inaccurate_ocr", "character_editor.dialog"],
        )
        # No action runs automatically when history is displayed.
        self.assertEqual(locate_calls, [])
        self.assertEqual(open_help_calls, [])
        anchor.character_controller.open_editor.assert_not_called()
        for button, _hid in buttons:
            self.assertTrue(button.toolTip())

        # Locatable entry: locate succeeds, no Help dialog fallback.
        buttons[0][0].click()
        self.assertEqual(locate_calls[-1][0], "editor.export")
        self.assertIs(locate_calls[-1][1], anchor)
        self.assertEqual(open_help_calls, [])

        # Scenario: locate returns False, so open_help is used as fallback.
        buttons[1][0].click()
        self.assertEqual(locate_calls[-1][0], "scenario.stt_inaccurate_ocr")
        self.assertEqual(open_help_calls, [("scenario.stt_inaccurate_ocr", anchor)])

        # Character editor ID uses the existing safe handler instead of opening Help.
        buttons[2][0].click()
        anchor.character_controller.open_editor.assert_called_once_with()
        self.assertEqual(len(locate_calls), 2)
        self.assertEqual(len(open_help_calls), 1)

    def test_returned_help_ids_are_validated_and_labels_are_localized(self):
        set_language("en")
        client = FakeClient(
            answer="Use Export.",
            help_ids=[
                "editor.export",
                "scenario.stt_inaccurate_ocr",
                "bogus.id",
                "editor.export",
            ],
        )
        dialog, _controller = self.make_dialog(client=client)
        self.send(dialog, "How do I export?")
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        assistant_bubble = self.bubbles(dialog)[-1]
        self.assertEqual(
            [hid for _button, hid in assistant_bubble.help_buttons],
            ["editor.export", "scenario.stt_inaccurate_ocr"],
        )
        labels_en = [button.text() for button, _hid in assistant_bubble.help_buttons]
        self.assertTrue(labels_en[0].startswith("Help: "))
        self.assertTrue(labels_en[1].startswith("Help: "))
        self.assertIn("Export", labels_en[0])

        set_language("vi")
        dialog.retranslate()
        labels_vi = [button.text() for button, _hid in assistant_bubble.help_buttons]
        self.assertTrue(labels_vi[0].startswith("Hướng dẫn: "))
        self.assertNotEqual(labels_en[0], labels_vi[0])

    def test_thirty_turn_limit_blocks_sending_until_new_chat(self):
        set_language("en")
        turns = [
            {"question": f"Question {i}", "answer": f"Answer {i}", "help_ids": []}
            for i in range(30)
        ]
        history = FakeHistory(
            "supporter-key-1",
            conversations=[{"id": "full", "title": "Full chat"}],
            turns={"full": turns},
        )
        client = FakeClient()
        dialog, _controller = self.make_dialog(history=history, client=client)
        dialog.show()
        dialog.history_list.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(len(dialog._turns), 30)
        self.assertIn("30", dialog.send_button.toolTip())
        dialog.input.setPlainText("One more?")
        self.assertFalse(dialog.send_button.isEnabled())
        dialog.send_question()
        self.assertEqual(client.calls, [])
        self.assertIn("30", dialog.notice_label.text())
        self.assertIn("new chat", dialog.notice_label.text().lower())

        dialog.new_chat_button.click()
        dialog.input.setPlainText("Fresh conversation")
        self.assertTrue(dialog.send_button.isEnabled())
        dialog.send_question()
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(len(client.calls), 1)

    def test_twenty_ninth_turn_succeeds_then_blocks_at_thirty(self):
        turns = [
            {"question": f"Q{i}", "answer": f"A{i}", "help_ids": []}
            for i in range(29)
        ]
        history = FakeHistory(
            "supporter-key-1",
            conversations=[{"id": "almost", "title": "Almost full"}],
            turns={"almost": turns},
        )
        client = FakeClient(answer="Last answer")
        dialog, _controller = self.make_dialog(history=history, client=client)
        dialog.show()
        dialog.history_list.setCurrentRow(0)
        self.app.processEvents()
        dialog.input.setPlainText("Thirtieth question")
        self.assertTrue(dialog.send_button.isEnabled())
        dialog.send_question()
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(len(dialog._turns), 30)
        self.assertEqual(len(client.calls), 1)
        dialog.input.setPlainText("Thirty first question")
        self.assertFalse(dialog.send_button.isEnabled())


class SafetyAndPrivacyTests(AssistantTestCase):
    def test_owner_key_change_invalidates_inflight_request(self):
        import threading

        release = threading.Event()
        started = threading.Event()

        def script(_record, _on_delta):
            started.set()
            release.wait(4.0)
            return {
                "remaining_today": 4,
                "daily_limit": 5,
                "help_ids": ["editor.export"],
                "answer": "Stale answer for old owner",
            }

        history = FakeHistory("supporter-key-1")
        client = FakeClient(script=script)
        dialog, controller = self.make_dialog(history=history, client=client)
        dialog.show()
        self.send(dialog, "Old owner question")
        self.assertTrue(started.wait(4.0))
        self.assertTrue(dialog._busy)

        controller.status = make_status("supporter-key-2")
        controller.changed.emit(controller.status)
        self.app.processEvents()
        self.assertFalse(dialog.isVisible())
        self.assertFalse(dialog._busy)
        self.assertEqual(dialog._owner_id, "supporter-key-2")
        self.assertEqual(dialog._chat_id, None)
        self.assertEqual(dialog._turns, [])
        self.assertEqual(self.bubbles(dialog), [])

        release.set()
        time.sleep(0.15)
        for _ in range(4):
            self.app.processEvents()
            QTest.qWait(10)
        self.assertEqual(history.append_calls, [])
        self.assertEqual(self.bubbles(dialog), [])
        self.assertEqual(dialog.quota_label.text(), "Remaining today: —")

    def test_key_becoming_ineligible_cancels_inflight_safely(self):
        import threading

        release = threading.Event()
        started = threading.Event()

        def script(_record, _on_delta):
            started.set()
            release.wait(4.0)
            return {
                "remaining_today": 4,
                "daily_limit": 5,
                "help_ids": [],
                "answer": "Should never appear",
            }

        history = FakeHistory("supporter-key-1")
        dialog, controller = self.make_dialog(history=history, client=FakeClient(script=script))
        dialog.show()
        self.send(dialog, "Question before revoke")
        self.assertTrue(started.wait(4.0))
        controller.status = {"verified": False, "active": False, "id": "supporter-key-1"}
        controller.changed.emit(controller.status)
        self.app.processEvents()
        self.assertFalse(dialog.isVisible())
        self.assertFalse(dialog._busy)
        self.assertEqual(dialog._owner_id, "")
        release.set()
        time.sleep(0.1)
        self.app.processEvents()
        self.assertEqual(history.append_calls, [])
        self.assertEqual(self.bubbles(dialog), [])

    def test_close_while_busy_restores_question_and_ignores_late_result(self):
        import threading

        release = threading.Event()
        started = threading.Event()

        def script(_record, _on_delta):
            started.set()
            release.wait(4.0)
            return {
                "remaining_today": 4,
                "daily_limit": 5,
                "help_ids": [],
                "answer": "Late answer",
            }

        history = FakeHistory("supporter-key-1")
        dialog, _controller = self.make_dialog(history=history, client=FakeClient(script=script))
        dialog.show()
        self.send(dialog, "Question while closing")
        self.assertTrue(started.wait(4.0))
        dialog.close()
        self.app.processEvents()
        self.assertFalse(dialog.isVisible())
        self.assertFalse(dialog._busy)
        self.assertEqual(dialog.input.toPlainText(), "Question while closing")
        self.assertEqual(self.bubbles(dialog), [])
        self.assertTrue(dialog.input.isEnabled())
        release.set()
        time.sleep(0.1)
        for _ in range(3):
            self.app.processEvents()
            QTest.qWait(10)
        self.assertEqual(history.append_calls, [])
        self.assertEqual(self.bubbles(dialog), [])
        self.assertEqual(dialog.quota_label.text(), "Remaining today: —")

        # The panel can be reopened and used again after closing.
        dialog.history.append_calls.clear()
        dialog.input.setPlainText("Reopened question")
        dialog.show()
        self.assertTrue(dialog.isVisible())
        self.send(dialog, "Second question after reopen")
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(len(history.append_calls), 1)
        self.assertEqual(self.bubbles(dialog)[-1].text(), "Late answer")

    def test_only_question_language_help_ids_and_last_three_turns_are_sent(self):
        set_language("en")
        history = FakeHistory(
            "supporter-key-1",
            conversations=[{"id": "c1", "title": "Context"}],
            turns={
                "c1": [
                    {
                        "question": "Q1",
                        "answer": "A1",
                        "help_ids": ["editor.export"],
                    },
                    {"question": "Q2", "answer": "A2", "help_ids": []},
                    {"question": "Q3", "answer": "A3", "help_ids": []},
                    {"question": "Q4", "answer": "A4", "help_ids": []},
                    {"question": "Q5", "answer": "A5", "help_ids": []},
                ]
            },
        )
        client = FakeClient(answer="Contextual answer")
        search_calls = []

        def search_fn(question, lang, limit=5):
            search_calls.append((question, lang, limit))
            return ["editor.export", "scenario.stt_inaccurate_ocr"]

        anchor = QWidget()
        self.track_widget(anchor)
        anchor.video_path = "C:/private/project.mov"
        anchor.project_data = {"secret": "do-not-send"}
        dialog, _controller = self.make_dialog(
            history=history,
            client=client,
            anchor_window=anchor,
            search_fn=search_fn,
        )
        dialog.show()
        dialog.history_list.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(search_calls, [])

        dialog.input.setPlainText("How do I export?")
        dialog.send_question()
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(len(client.calls), 1)
        record = client.calls[0]
        self.assertEqual(record["question"], "How do I export?")
        self.assertEqual(record["lang"], "en")
        self.assertEqual(record["help_ids"], ["editor.export", "scenario.stt_inaccurate_ocr"])
        self.assertEqual(
            [item["question"] for item in record["history"]],
            ["Q3", "Q4", "Q5"],
        )
        self.assertEqual(
            [item["answer"] for item in record["history"]],
            ["A3", "A4", "A5"],
        )
        for item in record["history"]:
            self.assertEqual(set(item.keys()), {"question", "answer"})
        self.assertEqual(search_calls, [("How do I export?", "en", 5)])
        # No project path or project data is serialized into the request record.
        flattened = repr(record)
        self.assertNotIn("project.mov", flattened)
        self.assertNotIn("do-not-send", flattened)

    def test_default_search_is_lazy_and_failures_fall_back_to_empty_help_ids(self):
        client = FakeClient(answer="Answer")
        dialog, _controller = self.make_dialog(client=client, search_fn=None)
        with patch(
            "ui.help.assistant_search.search_help_ids",
            return_value=["editor.export"],
        ) as mocked:
            self.send(dialog, "Question one")
            self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertEqual(mocked.call_count, 1)
        self.assertEqual(mocked.call_args.args[0], "Question one")
        self.assertIn(mocked.call_args.args[1], ("en", "vi"))
        self.assertEqual(mocked.call_args.kwargs, {"limit": 5})
        self.assertEqual(client.calls[0]["help_ids"], ["editor.export"])

        client2 = FakeClient(answer="Answer two")
        dialog2, _controller = self.make_dialog(client=client2, search_fn=None)
        with patch(
            "ui.help.assistant_search.search_help_ids",
            side_effect=RuntimeError("search failed"),
        ):
            self.send(dialog2, "Question two")
            self.assertTrue(wait_until(self.app, lambda: not dialog2._busy))
        self.assertEqual(client2.calls[0]["help_ids"], [])
        self.assertEqual(self.bubbles(dialog2)[-1].text(), "Answer two")

    def test_help_click_without_anchor_uses_locate_then_open_help_defaults(self):
        history = FakeHistory(
            "supporter-key-1",
            conversations=[{"id": "c1", "title": "Help"}],
            turns={
                "c1": [
                    {"question": "Q", "answer": "A", "help_ids": ["editor.export"]}
                ]
            },
        )
        locate_calls = []
        open_calls = []

        def locate_fn(hid, anchor_window=None):
            locate_calls.append((hid, anchor_window))
            return False

        def open_help_fn(hid, context_widget=None):
            open_calls.append((hid, context_widget))

        dialog, _controller = self.make_dialog(
            history=history,
            anchor_window=None,
            locate_fn=locate_fn,
            open_help_fn=open_help_fn,
        )
        dialog.show()
        dialog.history_list.setCurrentRow(0)
        self.app.processEvents()
        self.bubbles(dialog)[-1].help_buttons[0][0].click()
        self.assertEqual(locate_calls, [("editor.export", None)])
        self.assertEqual(open_calls, [("editor.export", None)])


class HeaderAndStorageTests(AssistantTestCase):
    def test_assistant_button_is_gated_and_toggles_panel(self):
        history = FakeHistory("supporter-key-1")
        client = FakeClient()
        controller = self.track_controller(FakeController(make_status("supporter-key-1")))
        button = AssistantButton(controller)
        self.track_widget(button)
        self.assertEqual(button.size().width(), 40)
        self.assertEqual(button.size().height(), 40)
        self.assertEqual(button.objectName(), "assistantBtn")
        self.assertFalse(button.isHidden())
        self.assertIn("Supporter", button.toolTip())

        with patch.object(assistant_ui, "_default_history_factory", return_value=history), \
                patch.object(assistant_ui, "_default_client_factory", return_value=client):
            dialog = button.open_panel()
            self.assertIsNotNone(dialog)
            self.assertTrue(dialog.isVisible())
            self.assertIs(button._live_dialog(), dialog)
            self.assertTrue(dialog._provided_history is False)
            self.assertIs(dialog.history, history)
            button.toggle_panel()
            self.assertFalse(dialog.isVisible())
            button.toggle_panel()
            self.assertTrue(dialog.isVisible())
            button.toggle_panel()
            self.assertFalse(dialog.isVisible())

        controller.status = {"verified": False, "active": True, "id": "supporter-key-1"}
        controller.changed.emit(controller.status)
        self.app.processEvents()
        self.assertFalse(button.isHidden())
        self.assertTrue(button.isEnabled())
        self.assertFalse(dialog.isVisible())
        gate = button.open_panel()
        self.assertIsInstance(gate, SupporterDialog)
        self.track_widget(gate)
        self.assertTrue(gate.isVisible())
        self.assertFalse(gate.isModal())
        self.assertEqual(len(history.append_calls), 0)
        gate.close()

        controller.status = {"verified": True, "active": False, "id": "supporter-key-1"}
        controller.changed.emit(controller.status)
        self.app.processEvents()
        self.assertFalse(button.isHidden())
        self.assertTrue(button.isEnabled())

        controller.status = {"verified": True, "active": True, "id": ""}
        controller.changed.emit(controller.status)
        self.app.processEvents()
        self.assertFalse(button.isHidden())
        if button._live_dialog() is not None:
            self.assertFalse(button._live_dialog().isVisible())
            button._live_dialog().close()

    def test_vietnamese_button_tooltip(self):
        set_language("vi")
        controller = self.track_controller(FakeController(make_status()))
        controller.status = {"verified": False, "active": False}
        button = AssistantButton(controller)
        self.track_widget(button)
        self.assertIn("Supporter", button.toolTip())
        self.assertIn("dành cho Supporter", button.toolTip())
        self.assertFalse(button.isHidden())
        self.assertTrue(button.isEnabled())

    def test_header_bar_and_more_menu_integrate_assistant(self):
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        from ui.views.main_window import _build_header_bar

        controller = self.track_controller(FakeController(make_status("supporter-key-1")))
        gui = MagicMock()
        gui.logo_path = ""
        gui.isWindow.return_value = False
        gui.window.return_value = None
        gui.run_all_btn = QPushButton("Run All")
        gui.export_btn = QPushButton("Export")
        gui.preview_5s_btn = QPushButton("Preview 5s")
        gui.toggle_controls_panel = MagicMock()
        gui.clean_current_project = MagicMock()
        gui.exit_to_launcher = MagicMock()
        gui.open_model_settings_dialog = MagicMock()
        gui.open_feedback_dialog = MagicMock()
        gui.toggle_workspace_layout_mode = MagicMock()
        gui.start_editor_onboarding = MagicMock()

        history = FakeHistory("supporter-key-1")
        with patch(
            "ui.controllers.supporter_controller.application_supporter_controller",
            return_value=controller,
        ), patch(
            "ui.views.notification_center.notification_items",
            return_value=[],
        ), patch.object(
            assistant_ui, "_default_history_factory", return_value=history
        ), patch.object(
            assistant_ui, "_default_client_factory", return_value=FakeClient()
        ):
            header = _build_header_bar(gui)
            self.track_widget(header)
            self.assertIsNotNone(gui.assistant_btn)
            self.assertIsInstance(gui.assistant_btn, AssistantButton)
            layout = gui.header_layout
            index_assistant = layout.indexOf(gui.assistant_btn)
            index_bell = layout.indexOf(gui.notification_bell)
            self.assertGreaterEqual(index_assistant, 0)
            self.assertGreaterEqual(index_bell, 0)
            self.assertEqual(index_assistant, index_bell - 1)
            self.assertFalse(gui.assistant_btn.isHidden())
            self.assertTrue(gui.assistant_action.isVisible())
            self.assertTrue(gui.assistant_action.isEnabled())
            self.assertIn("Ask CapCap Assistant", gui.assistant_action.text())
            menu_actions = gui.more_actions_btn.menu().actions()
            self.assertIn(gui.assistant_action, menu_actions)
            # Placed in the Help section of the More menu, next to Help Guide.
            self.assertLess(
                menu_actions.index(gui.assistant_action),
                menu_actions.index(gui.help_guide_action),
            )

            gui.assistant_action.trigger()
            self.app.processEvents()
            panel = gui.assistant_btn._live_dialog()
            self.assertIsNotNone(panel)
            self.assertTrue(panel.isVisible())
            panel.close()

            controller.status = {"verified": False, "active": False, "id": "supporter-key-1"}
            controller.changed.emit(controller.status)
            self.app.processEvents()
            self.assertFalse(gui.assistant_btn.isHidden())
            self.assertTrue(gui.assistant_btn.isEnabled())
            self.assertTrue(gui.assistant_action.isVisible())
            self.assertTrue(gui.assistant_action.isEnabled())
            self.assertIn("Supporter key required", gui.assistant_action.toolTip())

            gui.assistant_action.trigger()
            self.app.processEvents()
            gate = supporter_ui._live_active_dialog()
            self.assertIsInstance(gate, SupporterDialog)
            self.track_widget(gate)
            self.assertTrue(gate.isVisible())
            gate.close()

            controller.status = make_status("supporter-key-1")
            controller.changed.emit(controller.status)
            self.app.processEvents()
            self.assertFalse(gui.assistant_btn.isHidden())
            self.assertTrue(gui.assistant_btn.isEnabled())
            self.assertTrue(gui.assistant_action.isVisible())
            self.assertTrue(gui.assistant_action.isEnabled())

    def test_header_and_menu_stay_enabled_for_unkeyed_user_both_locales(self):
        from unittest.mock import MagicMock

        from ui.views.main_window import _build_header_bar

        cases = (
            (
                "en",
                "Ask CapCap Assistant",
                "CapCap Assistant is a Supporter benefit.",
                "Review the Supporter benefits below",
                "Become a Supporter",
                "/account/",
            ),
            (
                "vi",
                "Hỏi trợ lý CapCap",
                "Trợ lý CapCap là quyền lợi dành cho Supporter.",
                "Xem các quyền lợi Supporter bên dưới",
                "Trở thành Supporter",
                "/vi/account/",
            ),
        )
        for lang, action_text, gate_title, gate_invite, website_text, account_path in cases:
            with self.subTest(lang=lang):
                set_language(lang)
                supporter_ui._ACTIVE_SUPPORTER_DIALOG = None
                controller = self.track_controller(FakeController({"configured": False}))
                gui = MagicMock()
                gui.logo_path = ""
                gui.isWindow.return_value = False
                gui.window.return_value = None
                gui.run_all_btn = QPushButton("Run All")
                gui.export_btn = QPushButton("Export")
                gui.preview_5s_btn = QPushButton("Preview 5s")
                gui.toggle_controls_panel = MagicMock()
                gui.clean_current_project = MagicMock()
                gui.exit_to_launcher = MagicMock()
                gui.open_model_settings_dialog = MagicMock()
                gui.open_feedback_dialog = MagicMock()
                gui.toggle_workspace_layout_mode = MagicMock()
                gui.start_editor_onboarding = MagicMock()
                opened_urls = []
                with patch(
                    "ui.controllers.supporter_controller.application_supporter_controller",
                    return_value=controller,
                ), patch(
                    "ui.views.notification_center.notification_items",
                    return_value=[],
                ), patch.object(
                    assistant_ui, "_default_history_factory"
                ) as history_factory, patch.object(
                    assistant_ui, "_default_client_factory"
                ) as client_factory, patch.object(
                    supporter_ui.QDesktopServices,
                    "openUrl",
                    side_effect=lambda url: opened_urls.append(url.toString()),
                ):
                    header = _build_header_bar(gui)
                    self.track_widget(header)
                    self.assertEqual(gui.assistant_action.text(), action_text)
                    self.assertFalse(gui.assistant_btn.isHidden())
                    self.assertTrue(gui.assistant_btn.isEnabled())
                    self.assertTrue(gui.assistant_action.isVisible())
                    self.assertTrue(gui.assistant_action.isEnabled())

                    gui.assistant_action.trigger()
                    self.app.processEvents()
                    gate = supporter_ui._live_active_dialog()
                    self.assertIsInstance(gate, SupporterDialog)
                    self.track_widget(gate)
                    self.assertTrue(gate.isVisible())
                    self.assertFalse(gate.isModal())
                    self.assertTrue(gate.assistant)
                    self.assertEqual(gate.assistant_gate_title.text(), gate_title)
                    self.assertIn(gate_invite, gate.assistant_gate_help.text())
                    self.assertEqual(gate.website_button.text(), website_text)
                    self.assertFalse(gate.key_input.isHidden())
                    self.assertFalse(gate.activate_button.isHidden())
                    benefits = gate.benefits_label
                    self.assertFalse(benefits.isHidden())
                    self.assertIn("Assistant" if lang == "en" else "Trợ lý CapCap", benefits.text())
                    self.assertIn("Early Access", benefits.text())
                    self.assertIn("voting" if lang == "en" else "Bình chọn", benefits.text())
                    self.assertIn("Notifications" if lang == "en" else "Thông báo", benefits.text())
                    self.assertNotIn("private messages" if lang == "en" else "tin nhắn riêng", benefits.text())
                    self.assertFalse(gate.scroll_area.widget().isAncestorOf(gate.footer_widget))
                    footer_margins = gate.footer_widget.layout().contentsMargins()
                    self.assertGreaterEqual(footer_margins.left(), 12)
                    self.assertGreaterEqual(footer_margins.right(), 12)
                    self.assertGreaterEqual(footer_margins.bottom(), 8)
                    scroll_bar = gate.scroll_area.verticalScrollBar()
                    scroll_bar.setValue(scroll_bar.maximum())
                    self.app.processEvents()
                    self.assertTrue(gate.footer_widget.isVisible())
                    self.assertTrue(gate.website_button.isVisible())
                    self.assertLessEqual(gate.footer_widget.geometry().bottom(), gate.height())

                    # Repeating the click reuses one visible modeless gate.
                    gate2 = gate
                    gui.assistant_action.trigger()
                    self.app.processEvents()
                    self.assertIs(supporter_ui._live_active_dialog(), gate2)
                    visible_gates = [
                        widget for widget in QApplication.topLevelWidgets()
                        if isinstance(widget, SupporterDialog) and widget.isVisible()
                    ]
                    self.assertEqual(len(visible_gates), 1)
                    self.assertIsNone(gui.assistant_btn._live_dialog())
                    history_factory.assert_not_called()
                    client_factory.assert_not_called()

                    # Closing clears a typed key; reopening starts scrolled to top.
                    gate.key_input.setText("CCSP-PASSWORD-ONLY-FOR-TEST")
                    gate.resize(600, 480)
                    self.app.processEvents()
                    bar = gate.scroll_area.verticalScrollBar()
                    bar.setValue(bar.maximum())
                    gate.close()
                    self.app.processEvents()
                    self.assertEqual(gate.key_input.text(), "")
                    self.assertFalse(gate.isVisible())
                    gui.assistant_action.trigger()
                    self.app.processEvents()
                    self.assertIs(supporter_ui._live_active_dialog(), gate)
                    self.assertEqual(gate.key_input.text(), "")
                    self.assertEqual(gate.scroll_area.verticalScrollBar().value(), 0)
                    self.assertTrue(gate.footer_widget.isVisible())

                    gate.website_button.click()
                    self.app.processEvents()
                    self.assertEqual(len(opened_urls), 1)
                    self.assertTrue(opened_urls[0].endswith(account_path), opened_urls[0])
                    gate.close()
                    self.app.processEvents()

    def test_real_sqlite_history_round_trip_with_lazy_default_factory(self):
        import tempfile

        from services.assistant_history import ChatHistory

        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "assistant-history.sqlite3"
            store = ChatHistory("supporter-key-1", path=path)
            client = FakeClient(answer="Persisted answer", help_ids=["editor.export"])
            with patch.object(assistant_ui, "_default_history_factory", return_value=store):
                dialog, _controller = self.make_dialog(history=None, client=client)
                self.assertIs(dialog.history, store)
                self.assertEqual(dialog.history_list.count(), 0)
                self.send(dialog, "Persisted question")
                self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
                self.assertEqual(dialog.history_list.count(), 1)
                conversations = store.conversations()
                self.assertEqual(len(conversations), 1)
                self.assertEqual(conversations[0]["title"], "Persisted question")
                turns = store.turns(conversations[0]["id"])
                self.assertEqual(len(turns), 1)
                self.assertEqual(turns[0]["answer"], "Persisted answer")
                self.assertEqual(turns[0]["help_ids"], ["editor.export"])
                stored_chat_id = conversations[0]["id"]

            # Reopening the panel loads the persisted conversation.
            with patch.object(assistant_ui, "_default_history_factory", return_value=store):
                dialog2, _controller2 = self.make_dialog(history=None, client=FakeClient())
                self.assertEqual(dialog2.history_list.count(), 1)
                self.assertEqual(dialog2.history_list.item(0).text(), "Persisted question")
                dialog2.show()
                dialog2.history_list.setCurrentRow(0)
                self.app.processEvents()
                self.assertEqual(dialog2._chat_id, stored_chat_id)
                self.assertEqual(
                    self.bubble_texts(dialog2),
                    ["Persisted question", "Persisted answer"],
                )
                self.assertEqual(
                    [hid for _b, hid in self.bubbles(dialog2)[-1].help_buttons],
                    ["editor.export"],
                )

    def test_real_sqlite_history_with_streamed_client_context_and_delete(self):
        import tempfile

        from services.assistant_history import ChatHistory

        with tempfile.TemporaryDirectory() as tmp_dir:
            path = Path(tmp_dir) / "streamed-history.sqlite3"
            store = ChatHistory("supporter-key-1", path=path)

            def script(record, on_delta):
                on_delta("Po")
                on_delta("ng")
                return {
                    "remaining_today": max(0, 5 - len(client.calls)),
                    "daily_limit": 5,
                    "help_ids": ["editor.export"],
                    "answer": "Pong",
                }

            client = FakeClient(script=script)
            with patch.object(assistant_ui, "_default_history_factory", return_value=store):
                dialog, _controller = self.make_dialog(history=None, client=client)
                self.send(dialog, "First streamed question")
                self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
                self.assertEqual(
                    self.bubble_texts(dialog),
                    ["First streamed question", "Pong"],
                )
                self.assertEqual(dialog.quota_label.text(), "Remaining today: 4/5")
                conversations = store.conversations()
                self.assertEqual(len(conversations), 1)
                chat_id = conversations[0]["id"]
                self.assertEqual(dialog._chat_id, chat_id)

                self.send(dialog, "Second streamed question")
                self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
                self.assertEqual(len(client.calls), 2)
                self.assertEqual(
                    client.calls[1]["history"],
                    [{"question": "First streamed question", "answer": "Pong"}],
                )
                self.assertEqual(
                    self.bubble_texts(dialog),
                    [
                        "First streamed question",
                        "Pong",
                        "Second streamed question",
                        "Pong",
                    ],
                )
                turns = store.turns(chat_id)
                self.assertEqual(len(turns), 2)
                self.assertEqual(turns[1]["question"], "Second streamed question")
                self.assertEqual(turns[1]["help_ids"], ["editor.export"])
                self.assertEqual(
                    [hid for _b, hid in self.bubbles(dialog)[-1].help_buttons],
                    ["editor.export"],
                )

                dialog.delete_chat_button.click()
                self.app.processEvents()
                self.assertEqual(store.conversations(), [])
                self.assertEqual(dialog.history_list.count(), 0)
                self.assertEqual(dialog._chat_id, None)

    def test_hidden_panel_key_change_uses_new_owner_history_on_reopen(self):
        from unittest.mock import MagicMock

        histories = {}
        owners = []

        def history_factory(owner_id):
            owners.append(owner_id)
            history = FakeHistory(
                owner_id,
                conversations=[{"id": f"{owner_id}-chat", "title": f"Chat {owner_id}"}],
                turns={
                    f"{owner_id}-chat": [
                        {
                            "question": f"Question for {owner_id}",
                            "answer": f"Answer for {owner_id}",
                            "help_ids": [],
                        }
                    ]
                },
            )
            histories[owner_id] = history
            return history

        client = FakeClient()
        controller = self.track_controller(FakeController(make_status("key-1")))
        dialog = AssistantDialog(
            controller,
            history=None,
            history_factory=history_factory,
            client=client,
            status=controller.status,
        )
        self.track_dialog(dialog)
        dialog.show()
        self.assertEqual(owners, ["key-1"])
        self.assertEqual(dialog.history_list.item(0).text(), "Chat key-1")
        dialog.history_list.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(dialog._chat_id, "key-1-chat")
        dialog.hide()
        self.assertFalse(dialog.isVisible())

        # Key changes while the panel is hidden: no stale UI, no old history reuse.
        controller.status = make_status("key-2")
        controller.changed.emit(controller.status)
        self.app.processEvents()
        self.assertFalse(dialog.isVisible())
        self.assertEqual(owners, ["key-1", "key-2"])
        self.assertIs(dialog.history, histories["key-2"])
        self.assertEqual(dialog._owner_id, "key-2")
        self.assertEqual(dialog._chat_id, None)
        self.assertEqual(self.bubbles(dialog), [])
        self.assertEqual(dialog.history_list.count(), 1)
        self.assertEqual(dialog.history_list.item(0).text(), "Chat key-2")
        self.assertIsNone(dialog.history_list.currentItem())

        dialog.show()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(self.bubbles(dialog), [])
        dialog.history_list.setCurrentRow(0)
        self.app.processEvents()
        self.assertEqual(dialog._chat_id, "key-2-chat")
        self.assertEqual(
            self.bubble_texts(dialog),
            ["Question for key-2", "Answer for key-2"],
        )

        # Revoking while hidden resets state; reopening is blocked.
        dialog.hide()
        controller.status = {"verified": False, "active": False, "id": "key-2"}
        controller.changed.emit(controller.status)
        self.app.processEvents()
        self.assertEqual(dialog._owner_id, "")
        self.assertEqual(dialog.history, None)
        dialog.show()
        self.assertFalse(dialog.isVisible())
        self.assertTrue(dialog.isHidden())
        self.assertEqual(histories["key-2"].deleted, [])


class SupporterGateTests(AssistantTestCase):
    def make_gate(self, status, *, assistant=True):
        controller = self.track_controller(FakeController(dict(status)))
        controller.client = types.SimpleNamespace(endpoint="https://capcap-3al.pages.dev")
        dialog = SupporterDialog(controller, assistant=assistant)
        self.track_widget(dialog)
        return dialog, controller

    def test_benefits_are_in_supporter_dialog_in_both_languages(self):
        required = {
            "en": ("Supporter benefits", "CapCap Assistant", "Early Access", "Priority support", "Feature voting", "Notifications"),
            "vi": ("Quyền lợi Supporter", "Trợ lý CapCap", "Early Access", "Hỗ trợ ưu tiên", "Bình chọn tính năng", "Thông báo"),
        }
        for lang, needles in required.items():
            with self.subTest(lang=lang):
                set_language(lang)
                text_value = benefits_text()
                for needle in needles:
                    self.assertIn(needle, text_value)
                if lang == "en":
                    self.assertIn("quickly find features in the app", text_value)
                    self.assertIn("release updates and announcements", text_value)
                    self.assertNotIn("private messages", text_value)
                else:
                    self.assertIn("tìm nhanh tính năng trong ứng dụng khi dịch vụ được bật", text_value)
                    self.assertIn("thông báo phát hành và thông báo chung", text_value)
                    self.assertNotIn("tin nhắn riêng", text_value)
                dialog, _controller = self.make_gate({"configured": False}, assistant=False)
                self.assertTrue(dialog.assistant_gate_title.isHidden())
                self.assertTrue(dialog.assistant_gate_help.isHidden())
                self.assertFalse(dialog.benefits_label.isHidden())
                self.assertEqual(dialog.benefits_label.text(), text_value)
                self.assertEqual(
                    dialog.website_button.text(),
                    "Become a Supporter" if lang == "en" else "Trở thành Supporter",
                )
                dialog.close()

    def test_assistant_gate_required_copy_and_key_input_both_languages(self):
        cases = {
            "en": (
                "CapCap Assistant is a Supporter benefit.",
                "Review the Supporter benefits below",
                "Become a Supporter",
            ),
            "vi": (
                "Trợ lý CapCap là quyền lợi dành cho Supporter.",
                "Xem các quyền lợi Supporter bên dưới",
                "Trở thành Supporter",
            ),
        }
        for lang, (title, invite, website) in cases.items():
            with self.subTest(lang=lang):
                set_language(lang)
                dialog, _controller = self.make_gate({"configured": False})
                dialog.show()
                self.app.processEvents()
                self.assertTrue(dialog.assistant)
                self.assertTrue(dialog.assistant_gate_title.isVisible())
                self.assertEqual(dialog.assistant_gate_title.text(), title)
                self.assertIn(invite, dialog.assistant_gate_help.text())
                self.assertEqual(dialog.website_button.text(), website)
                self.assertFalse(dialog.key_input.isHidden())
                self.assertEqual(dialog.key_input.objectName(), "supporterKeyInput")
                self.assertFalse(dialog.benefits_label.isHidden())
                self.assertTrue(dialog.activate_button.isEnabled())
                self.assertFalse(dialog.scroll_area.widget().isAncestorOf(dialog.footer_widget))
                self.assertTrue(dialog.footer_widget.isVisible())
                self.assertTrue(dialog.website_button.isVisible())
                self.assertLessEqual(dialog.footer_widget.geometry().bottom(), dialog.height())
                dialog.close()

    def test_configured_offline_and_busy_keys_show_verify_refresh_guidance_without_sales_pitch(self):
        cases = (
            (
                "en",
                {"configured": True, "verified": False, "active": True, "status": "active"},
                "Your saved Supporter key is not verified online",
                "Refresh",
                "Supporter account",
            ),
            (
                "vi",
                {"configured": True, "verified": False, "active": True, "status": "active"},
                "Key Supporter đã lưu nhưng chưa được xác minh trực tuyến",
                "Làm mới",
                "Tài khoản Supporter",
            ),
        )
        for lang, status, expected_title, refresh_word, account_label in cases:
            with self.subTest(lang=lang):
                set_language(lang)
                dialog, _controller = self.make_gate(status)
                self.assertEqual(dialog.assistant_gate_title.text(), expected_title)
                self.assertIn(refresh_word, dialog.assistant_gate_help.text())
                self.assertNotIn(
                    "quyền lợi dành cho Supporter" if lang == "vi" else "Supporter benefit",
                    dialog.assistant_gate_title.text(),
                )
                self.assertNotIn(
                    "quyền lợi dành cho Supporter" if lang == "vi" else "Supporter benefit",
                    dialog.assistant_gate_help.text(),
                )
                self.assertTrue(dialog.benefits_label.isHidden())
                self.assertEqual(dialog.website_button.text(), account_label)
                self.assertTrue(dialog.refresh_button.isEnabled())
                self.assertFalse(dialog.key_input.isHidden())
                dialog.close()

        for lang, busy_title in (
            ("en", "Checking your Supporter key…"),
            ("vi", "Đang kiểm tra key Supporter…"),
        ):
            with self.subTest(lang=lang, busy=True):
                set_language(lang)
                dialog, _controller = self.make_gate(
                    {"configured": True, "verified": False, "active": True, "status": "active", "busy": True}
                )
                self.assertEqual(dialog.assistant_gate_title.text(), busy_title)
                self.assertTrue(dialog.benefits_label.isHidden())
                self.assertFalse(dialog.refresh_button.isEnabled())
                self.assertFalse(dialog.activate_button.isEnabled())
                self.assertFalse(dialog.key_input.isEnabled())
                dialog.close()

        for lang, inactive_title, refresh_word in (
            ("en", "Your saved Supporter key is not active", "Refresh"),
            ("vi", "Key Supporter đã lưu không còn hiệu lực", "Làm mới"),
        ):
            with self.subTest(lang=lang, inactive=True):
                set_language(lang)
                dialog, _controller = self.make_gate(
                    {"configured": True, "verified": False, "active": False, "status": "expired"}
                )
                self.assertEqual(dialog.assistant_gate_title.text(), inactive_title)
                self.assertIn(refresh_word, dialog.assistant_gate_help.text())
                self.assertTrue(dialog.benefits_label.isHidden())
                dialog.close()

    def test_gate_updates_after_verification_and_revocation(self):
        set_language("en")
        dialog, controller = self.make_gate(
            {"configured": True, "verified": False, "active": True, "status": "active"}
        )
        self.assertIn("not verified online", dialog.assistant_gate_title.text())

        verified = make_status("owner-1") | {"configured": True}
        controller.status = verified
        controller.changed.emit(verified)
        self.app.processEvents()
        self.assertEqual(dialog.assistant_gate_title.text(), "CapCap Assistant is ready")
        self.assertTrue(dialog.benefits_label.isHidden())
        self.assertEqual(dialog.website_button.text(), "Supporter account")

        revoked = {
            "configured": True,
            "verified": False,
            "active": False,
            "status": "revoked",
            "id": "owner-1",
        }
        controller.status = revoked
        controller.changed.emit(revoked)
        self.app.processEvents()
        self.assertEqual(dialog.assistant_gate_title.text(), "Your saved Supporter key is not active")
        self.assertIn("Refresh", dialog.assistant_gate_help.text())
        self.assertTrue(dialog.benefits_label.isHidden())

    def test_supporter_dialog_fits_available_screen_with_scrollable_content(self):
        dialog, _controller = self.make_gate({"configured": False})
        dialog.show()
        self.app.processEvents()
        screen = dialog.screen()
        available = screen.availableGeometry()
        self.assertLessEqual(dialog.height(), available.height())
        self.assertLessEqual(dialog.width(), available.width())
        self.assertTrue(dialog.scroll_area.widgetResizable())
        self.assertTrue(dialog.footer_widget.isVisible())
        self.assertLessEqual(dialog.footer_widget.geometry().bottom(), dialog.height())
        dialog.hide()
        dialog.resize(600, 2000)
        dialog.show()
        self.app.processEvents()
        self.assertLessEqual(dialog.height(), available.height())
        self.assertLessEqual(dialog.width(), available.width())
        self.assertGreaterEqual(dialog.minimumWidth(), 420)
        self.assertGreaterEqual(dialog.minimumHeight(), 360)


class VisualLayoutAndMarkdownTests(AssistantTestCase):
    def test_safe_markdown_renderer_formats_supported_subset_and_escapes_unsafe_content(self):
        source = (
            "# Title\n\n"
            "## Steps\n\n"
            "Hello **bold** and *emphasis* with `inline <code>`.\n\n"
            "- first **item**\n"
            "- second item\n\n"
            "1. one\n"
            "2. two\n\n"
            "Final paragraph.\n\n"
            "> Mẹo: kiểm tra **trước** khi xuất.\n\n"
            "<script>alert('x')</script>\n"
            "<img src=\"https://evil.invalid/pixel.png\">\n"
            "<a href=\"https://evil.invalid\">raw link</a>\n"
            "[md link](https://evil.invalid/link)\n"
            "![md image](https://evil.invalid/image.png)"
        )
        rendered = safe_markdown_html(source)
        self.assertIn("<h1", rendered)
        self.assertIn(">Title</h1>", rendered)
        self.assertIn("<h2", rendered)
        self.assertIn(">Steps</h2>", rendered)
        self.assertIn("<b>bold</b>", rendered)
        self.assertIn("<i>emphasis</i>", rendered)
        self.assertIn("<code style=", rendered)
        self.assertIn(">inline &lt;code&gt;</code>", rendered)
        self.assertIn("<ul><li>first <b>item</b></li><li>second item</li></ul>", rendered)
        self.assertIn("<ol><li>one</li><li>two</li></ol>", rendered)
        self.assertIn("<p>Final paragraph.</p>", rendered)
        self.assertIn("<blockquote style=", rendered)
        self.assertIn(">Mẹo: kiểm tra <b>trước</b> khi xuất.</blockquote>", rendered)
        self.assertNotIn("&gt; Mẹo", rendered)
        self.assertNotIn("> Mẹo", rendered)
        self.assertIn("&lt;script&gt;alert(&#x27;x&#x27;)&lt;/script&gt;", rendered)
        self.assertIn("&lt;img src=&quot;https://evil.invalid/pixel.png&quot;&gt;", rendered)
        self.assertIn("[md link](https://evil.invalid/link)", rendered)
        self.assertIn("![md image](https://evil.invalid/image.png)", rendered)
        lowered = rendered.lower()
        for forbidden in ("<script", "<img", "<a", "</a>", 'href="', 'src="', "javascript:"):
            self.assertNotIn(forbidden, lowered)

    def test_message_bubble_renders_safe_markdown_for_assistant_and_plain_user_text(self):
        assistant_bubble = self.track_widget(
            MessageBubble(
                "assistant",
                "# Heading\n\n**Bold** and *em* and `code`.\n\n- A\n- B",
            )
        )
        plain_source = assistant_bubble.text()
        self.assertEqual(plain_source, "# Heading\n\n**Bold** and *em* and `code`.\n\n- A\n- B")
        self.assertEqual(assistant_bubble.body_label.textFormat(), Qt.RichText)
        rich = assistant_bubble.rich_text()
        self.assertIn("<h1", rich)
        self.assertIn("<b>Bold</b>", rich)
        self.assertIn("<i>em</i>", rich)
        self.assertIn("<code style=", rich)
        self.assertIn(">code</code>", rich)
        self.assertIn("<li>A</li>", rich)
        self.assertTrue(bool(assistant_bubble.body_label.textInteractionFlags() & Qt.TextSelectableByMouse))

        user_text = "**not bold** <b>raw</b>\n- not a list"
        user_bubble = self.track_widget(MessageBubble("user", user_text))
        self.assertEqual(user_bubble.body_label.textFormat(), Qt.PlainText)
        self.assertEqual(user_bubble.body_label.text(), user_text)
        self.assertEqual(user_bubble.text(), user_text)

        # Selection inside the rich-text answer survives a streaming re-render.
        assistant_bubble.set_text("Hello **world** test")
        assistant_bubble.body_label.setSelection(6, 5)
        self.assertEqual(assistant_bubble.body_label.selectedText(), "world")
        assistant_bubble.set_text("Hello **world** test more")
        self.assertTrue(assistant_bubble.body_label.hasSelectedText())
        self.assertEqual(assistant_bubble.body_label.selectedText(), "world")
        self.assertEqual(assistant_bubble.text(), "Hello **world** test more")

    def test_streaming_markdown_updates_live_and_reopened_history_renders_markdown(self):
        release = threading.Event()
        first_chunk_seen = threading.Event()
        answer = "**Bold** start\n\n- item `x`"

        def script(_record, on_delta):
            on_delta("**Bold** start")
            first_chunk_seen.set()
            release.wait(4.0)
            on_delta("\n\n- item `x`")
            return {
                "remaining_today": 4,
                "daily_limit": 5,
                "help_ids": ["editor.export"],
                "answer": answer,
            }

        history = FakeHistory("supporter-key-1")
        dialog, _controller = self.make_dialog(history=history, client=FakeClient(script=script))
        dialog.show()
        self.send(dialog, "**Plain question** <b>raw</b>")
        self.assertTrue(first_chunk_seen.wait(4.0))
        self.assertTrue(
            wait_until(
                self.app,
                lambda: dialog._stream_bubble is not None
                and "<b>Bold</b>" in dialog._stream_bubble.rich_text(),
            )
        )
        stream_bubble = dialog._stream_bubble
        self.assertEqual(stream_bubble.text(), "**Bold** start")
        self.assertEqual(stream_bubble.body_label.textFormat(), Qt.RichText)
        self.assertIn("<b>Bold</b>", stream_bubble.rich_text())
        release.set()
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))

        user_bubble, assistant_bubble = self.bubbles(dialog)
        self.assertEqual(user_bubble.text(), "**Plain question** <b>raw</b>")
        self.assertEqual(user_bubble.body_label.textFormat(), Qt.PlainText)
        self.assertEqual(assistant_bubble.text(), answer)
        self.assertEqual(history.append_calls[0]["question"], "**Plain question** <b>raw</b>")
        self.assertEqual(history.append_calls[0]["answer"], answer)
        rich = assistant_bubble.rich_text()
        self.assertEqual(assistant_bubble.body_label.textFormat(), Qt.RichText)
        self.assertIn("<b>Bold</b>", rich)
        self.assertIn("<li>item <code", rich)
        self.assertIn(">x</code></li>", rich)

        # A persisted/reopened conversation renders the same safe Markdown.
        reopened_history = FakeHistory(
            "supporter-key-1",
            conversations=[{"id": "c1", "title": "Markdown history"}],
            turns={
                "c1": [
                    {
                        "question": "**Plain question** <b>raw</b>",
                        "answer": answer + "\n\n<script>alert(1)</script> [link](https://evil.invalid)",
                        "help_ids": ["editor.export"],
                    }
                ]
            },
        )
        dialog2, _controller2 = self.make_dialog(history=reopened_history, client=FakeClient())
        dialog2.show()
        dialog2.history_list.setCurrentRow(0)
        self.app.processEvents()
        reopened_user, reopened_assistant = self.bubbles(dialog2)
        self.assertEqual(reopened_user.body_label.textFormat(), Qt.PlainText)
        self.assertEqual(reopened_user.text(), "**Plain question** <b>raw</b>")
        self.assertEqual(reopened_assistant.body_label.textFormat(), Qt.RichText)
        self.assertEqual(
            reopened_assistant.text(),
            answer + "\n\n<script>alert(1)</script> [link](https://evil.invalid)",
        )
        reopened_rich = reopened_assistant.rich_text()
        self.assertIn("<b>Bold</b>", reopened_rich)
        self.assertIn("&lt;script&gt;", reopened_rich)
        self.assertNotIn("<script", reopened_rich.lower())
        self.assertNotIn("<a ", reopened_rich.lower())
        self.assertEqual(
            reopened_history.turns("c1")[0]["answer"],
            answer + "\n\n<script>alert(1)</script> [link](https://evil.invalid)",
        )

    def test_visual_theme_borders_splitter_gap_and_small_width_no_clipping(self):
        set_language("vi")
        dialog, _controller = self.make_dialog(client=FakeClient())
        style = dialog.styleSheet()
        self.assertIn("QDialog#assistantDialog", style)
        self.assertIn("border: 2px solid #3f6a8e", style)
        self.assertIn("border-radius: 18px", style)
        self.assertIn("QFrame#assistantSidebar", style)
        self.assertIn("QFrame#assistantChatPanel", style)
        self.assertIn("border: 1px solid #2f5170", style)
        self.assertIn("QSplitter#assistantSplitter::handle:horizontal", style)
        self.assertEqual(dialog.splitter.objectName(), "assistantSplitter")
        self.assertEqual(dialog.splitter.handleWidth(), 18)
        self.assertEqual(dialog.sidebar.objectName(), "assistantSidebar")
        self.assertEqual(dialog.chat_panel.objectName(), "assistantChatPanel")
        self.assertIs(dialog.chat_panel.parentWidget(), dialog.splitter)
        self.assertGreaterEqual(dialog.sidebar.layout().contentsMargins().left(), 10)
        self.assertGreaterEqual(dialog.chat_panel.layout().contentsMargins().left(), 12)
        self.assertGreaterEqual(dialog.composer_frame.layout().contentsMargins().left(), 8)
        self.assertIs(dialog.input.parentWidget(), dialog.composer_frame)
        self.assertEqual(
            dialog.send_button.sizePolicy().horizontalPolicy(),
            QSizePolicy.Fixed,
        )
        self.assertEqual(len(dialog.chip_buttons), 4)
        # Examples are one column, so long localized labels fit at minimum width.
        chip_x_positions = {chip.geometry().x() for chip, _pair in dialog.chip_buttons}
        self.assertLessEqual(len(chip_x_positions), 1)

        dialog.resize(dialog.minimumSize())
        dialog.show()
        self.app.processEvents()
        QTest.qWait(10)
        self.app.processEvents()
        left_geo = dialog.sidebar.geometry()
        right_geo = dialog.chat_panel.geometry()
        self.assertGreaterEqual(right_geo.left() - (left_geo.left() + left_geo.width()), 12)
        self.assertGreater(dialog.splitter.sizes()[1], 300)
        chat_width = dialog.chat_panel.width()
        for chip, _pair in dialog.chip_buttons:
            self.assertTrue(chip.isVisible())
            self.assertGreaterEqual(chip.width(), chip.sizeHint().width())
            self.assertLessEqual(chip.geometry().right(), chat_width)
        self.assertGreaterEqual(dialog.send_button.width(), dialog.send_button.sizeHint().width())
        self.assertGreaterEqual(dialog.send_button.height(), dialog.send_button.sizeHint().height())
        self.assertTrue(dialog.privacy_button.isVisible())
        self.assertEqual(dialog.privacy_button.size().width(), 26)
        self.assertGreater(dialog.input.width(), 120)
        self.assertGreater(dialog.chat_title_label.width(), 0)
        self.assertGreater(dialog.quota_label.width(), 0)

    def test_user_bubble_uses_content_width_capped_near_eighty_percent_and_stays_right_aligned(self):
        set_language("vi")
        long_question = "Làm sao để xuất video có phụ đề và kiểm tra trước khi xuất?"
        history = FakeHistory(
            "supporter-key-1",
            conversations=[{"id": "c1", "title": "Hỏi đáp"}],
            turns={
                "c1": [
                    {"question": long_question, "answer": "**Ngắn gọn**", "help_ids": []},
                    {"question": "Cảm ơn", "answer": "Không có gì.", "help_ids": []},
                ]
            },
        )
        dialog, _controller = self.make_dialog(history=history, client=FakeClient())
        dialog.show()
        dialog.history_list.setCurrentRow(0)
        self.app.processEvents()
        QTest.qWait(20)
        self.app.processEvents()
        user_bubbles = [bubble for bubble in self.bubbles(dialog) if bubble.role == "user"]
        self.assertEqual(len(user_bubbles), 2)
        long_bubble, small_bubble = user_bubbles
        long_row = long_bubble.parentWidget()
        available = max(120, long_row.width() - 4)
        cap = max(120, int(available * 0.78))
        self.assertGreater(long_bubble.width(), int(available * 0.45))
        self.assertLessEqual(long_bubble.width(), cap + 2)
        self.assertLess(small_bubble.width(), int(long_bubble.width() * 0.5))
        self.assertLessEqual(small_bubble.width(), cap)
        # Bubble hugs the right edge of its row and its label fits inside.
        for bubble in (long_bubble, small_bubble):
            row = bubble.parentWidget()
            self.assertGreaterEqual(bubble.geometry().left(), 0)
            self.assertLessEqual(row.width() - bubble.geometry().right() - 1, 4)
            self.assertLessEqual(bubble.body_label.geometry().right(), bubble.width())
        # Long question stays compact vertically rather than wrapping into 4 lines.
        line_height = long_bubble.body_label.fontMetrics().lineSpacing()
        self.assertLessEqual(long_bubble.body_label.height(), line_height * 3 + 6)
        # Width adapts when the chat column narrows.
        dialog.resize(dialog.minimumSize())
        self.app.processEvents()
        QTest.qWait(20)
        self.app.processEvents()
        new_row = long_bubble.parentWidget()
        new_available = max(120, new_row.width() - 4)
        self.assertLessEqual(long_bubble.width(), max(120, int(new_available * 0.78)) + 2)
        old_width = long_bubble.width()
        long_bubble.fit_user_width(260)
        self.assertLessEqual(long_bubble.maximumWidth(), int(max(136, 260 - 4) * 0.78) + 2)
        self.app.processEvents()
        self.assertLess(long_bubble.width(), old_width)
        self.assertLessEqual(long_bubble.width(), int(max(136, 260 - 4) * 0.78) + 2)

    def test_streaming_preserves_scroll_position_when_user_scrolled_up(self):
        import threading

        allow_chunk = threading.Event()
        chunk_sent = threading.Event()
        release = threading.Event()
        long_answer = "\n\n".join(f"**Step {i}**: " + "details " * 20 for i in range(12))

        def script(_record, on_delta):
            allow_chunk.wait(4.0)
            on_delta(long_answer)
            chunk_sent.set()
            release.wait(4.0)
            return {
                "remaining_today": 3,
                "daily_limit": 5,
                "help_ids": [],
                "answer": long_answer,
            }

        turns = [
            {"question": f"Old question {i}", "answer": long_answer, "help_ids": []}
            for i in range(4)
        ]
        history = FakeHistory(
            "supporter-key-1",
            conversations=[{"id": "c1", "title": "Long chat"}],
            turns={"c1": turns},
        )
        dialog, _controller = self.make_dialog(history=history, client=FakeClient(script=script))
        dialog.show()
        dialog.history_list.setCurrentRow(0)
        self.app.processEvents()
        QTest.qWait(20)
        self.app.processEvents()
        bar = dialog.scroll_area.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.send(dialog, "New question")
        self.app.processEvents()
        bar.setValue(0)
        allow_chunk.set()
        self.assertTrue(chunk_sent.wait(4.0))
        self.assertTrue(
            wait_until(
                self.app,
                lambda: dialog._stream_bubble is not None
                and len(dialog._stream_bubble.text()) > 100,
            )
        )
        self.assertEqual(bar.value(), 0)
        release.set()
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.app.processEvents()
        self.assertEqual(bar.value(), 0)

    def test_device_inactive_shows_supporter_verification_error(self):
        set_language("en")

        def script(_record, _on_delta):
            raise SupporterError("DEVICE_INACTIVE")

        dialog, _controller = self.make_dialog(client=FakeClient(script=script))
        self.send(dialog, "Question")
        self.assertTrue(wait_until(self.app, lambda: not dialog._busy))
        self.assertIn("Supporter activation could not be verified", dialog.notice_label.text())

        set_language("vi")
        dialog.retranslate()
        self.assertIn("Không xác minh được kích hoạt Supporter", dialog.notice_label.text())

    def test_short_repeated_deltas_are_preserved_with_cumulative_snapshots(self):
        def script(_record, on_delta):
            on_delta(".")
            on_delta(".")
            return {
                "remaining_today": 3,
                "daily_limit": 5,
                "help_ids": [],
                "answer": "..",
            }

        dialog, _controller = self.make_dialog(client=FakeClient(script=script))
        self.send(dialog, "Dots")
        self.assertTrue(wait_until(self.app, lambda: dialog._stream_text == ".." or not dialog._busy))
        # Direct _on_delta checks for exact streaming accumulation semantics.
        dialog._busy = True
        dialog._active_token = 999
        dialog._stream_text = ""
        dialog._stream_bubble = None
        dialog._on_delta(999, ".")
        dialog._on_delta(999, ".")
        self.assertEqual(dialog._stream_text, "..")
        dialog._stream_text = ""
        dialog._on_delta(999, "A")
        dialog._on_delta(999, "AI")
        self.assertEqual(dialog._stream_text, "AAI")
        dialog._stream_text = ""
        dialog._on_delta(999, "Hel")
        dialog._on_delta(999, "Hello")
        dialog._on_delta(999, "Hello world")
        self.assertEqual(dialog._stream_text, "Hello world")
        dialog._busy = False
        dialog._active_token = None

    def test_client_cancel_is_called_on_close_and_hide_while_busy(self):
        import threading

        for action in ("close", "hide"):
            with self.subTest(action=action):
                started = threading.Event()
                release = threading.Event()
                cancel_calls = []

                class CancelableClient(FakeClient):
                    def cancel(self):
                        cancel_calls.append(True)
                        release.set()

                def script(_record, _on_delta):
                    started.set()
                    release.wait(4.0)
                    raise SupporterError("CANCELED")

                client = CancelableClient(script=script)
                dialog, _controller = self.make_dialog(client=client)
                dialog.show()
                self.send(dialog, "Cancel me")
                self.assertTrue(started.wait(4.0))
                self.assertTrue(dialog._busy)
                if action == "close":
                    dialog.close()
                else:
                    dialog.hide()
                self.app.processEvents()
                self.assertTrue(cancel_calls)
                self.assertFalse(dialog._busy)

    def test_retranslate_preserves_help_button_title_in_tooltip(self):
        history = FakeHistory(
            "supporter-key-1",
            conversations=[{"id": "c1", "title": "Export help"}],
            turns={
                "c1": [
                    {
                        "question": "How do I export?",
                        "answer": "Click Export.",
                        "help_ids": ["editor.tab_voice"],
                    }
                ]
            },
        )
        dialog, _controller = self.make_dialog(history=history, client=FakeClient())
        dialog.history_list.setCurrentRow(0)
        self.app.processEvents()
        set_language("vi")
        dialog.retranslate()
        bubbles = [b for b in self.bubbles(dialog) if b.role == "assistant"]
        self.assertTrue(bubbles)
        buttons = bubbles[0].help_buttons
        self.assertTrue(buttons)
        button, hid = buttons[0]
        label = dialog._help_button_label(hid)
        self.assertEqual(
            button.toolTip(),
            f"{label}\nTìm điều khiển này hoặc mở trang hướng dẫn.",
        )


if __name__ == "__main__":
    unittest.main()

import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "ui"), str(ROOT / "app"), str(ROOT)]

from services.assistant_history import ChatHistory


class AssistantHistoryTests(unittest.TestCase):
    def test_append_list_read_persist_and_turn_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.sqlite"
            history = ChatHistory("owner-a", path)
            chat_id = history.append(None, "How to export?", "Open Export.", ["help.export", "help.run"])
            self.assertIsInstance(chat_id, str)
            self.assertTrue(chat_id)
            self.assertEqual(history.conversations(), [{"id": chat_id, "title": "How to export?"}])
            self.assertEqual(history.turns(chat_id), [{
                "question": "How to export?",
                "answer": "Open Export.",
                "help_ids": ["help.export", "help.run"],
            }])
            history.append(chat_id, "Where?", "Bottom right.", [])
            self.assertEqual([turn["question"] for turn in history.turns(chat_id)],
                             ["How to export?", "Where?"])
            reopened = ChatHistory("owner-a", path)
            self.assertEqual(reopened.conversations(), [{"id": chat_id, "title": "How to export?"}])
            self.assertEqual(len(reopened.turns(chat_id)), 2)

    def test_help_ids_are_copied_and_not_shared_with_caller_or_reader(self):
        with tempfile.TemporaryDirectory() as folder:
            history = ChatHistory("owner", Path(folder) / "history.sqlite")
            ids = ["help.one"]
            chat_id = history.append(None, "Question", "Answer", ids)
            ids.append("help.two")
            first = history.turns(chat_id)
            first[0]["help_ids"].append("help.three")
            self.assertEqual(history.turns(chat_id)[0]["help_ids"], ["help.one"])

    def test_thirty_turn_cap_keeps_the_latest_turns_in_order(self):
        with tempfile.TemporaryDirectory() as folder:
            history = ChatHistory("owner", Path(folder) / "history.sqlite")
            chat_id = history.append(None, "q0", "a0", [])
            for index in range(1, 35):
                history.append(chat_id, f"q{index}", f"a{index}", [])
            turns = history.turns(chat_id)
            self.assertEqual(len(turns), 30)
            self.assertEqual([turn["question"] for turn in turns],
                             [f"q{index}" for index in range(5, 35)])
            self.assertEqual(turns[-1]["answer"], "a34")

    def test_multiple_conversations_delete_and_recent_order(self):
        with tempfile.TemporaryDirectory() as folder:
            history = ChatHistory("owner", Path(folder) / "history.sqlite")
            first = history.append(None, "First question\nsecond line", "A1", [])
            second = history.append(None, "Second question", "A2", [])
            self.assertEqual([item["id"] for item in history.conversations()], [second, first])
            self.assertEqual(history.conversations()[1]["title"], "First question second line")
            history.append(first, "Follow up", "A3", [])
            self.assertEqual([item["id"] for item in history.conversations()], [first, second])
            history.delete(first)
            self.assertEqual([item["id"] for item in history.conversations()], [second])
            self.assertEqual(history.turns(first), [])
            self.assertEqual(len(history.turns(second)), 1)
            history.delete("missing-chat")
            self.assertEqual(len(history.conversations()), 1)

    def test_clear_is_per_owner_and_owners_are_isolated_in_same_database(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.sqlite"
            owner_a = ChatHistory("owner-a", path)
            owner_b = ChatHistory("owner-b", path)
            a_chat = owner_a.append(None, "A question", "A answer", ["a"])
            b_chat = owner_b.append(None, "B question", "B answer", ["b"])
            self.assertEqual([item["id"] for item in owner_a.conversations()], [a_chat])
            self.assertEqual([item["id"] for item in owner_b.conversations()], [b_chat])
            self.assertEqual(owner_a.turns(b_chat), [])
            owner_a.delete(b_chat)
            self.assertEqual(len(owner_b.turns(b_chat)), 1)
            owner_a.clear()
            self.assertEqual(owner_a.conversations(), [])
            self.assertEqual(owner_a.turns(a_chat), [])
            self.assertEqual(len(owner_b.turns(b_chat)), 1)
            raw = path.read_bytes()
            self.assertNotIn(b"owner-a", raw)
            self.assertNotIn(b"owner-b", raw)

    def test_default_location_uses_private_local_app_folder_override(self):
        with tempfile.TemporaryDirectory() as folder:
            with patch.dict(os.environ, {"CAPCAP_ASSISTANT_DIR": folder}):
                history = ChatHistory("owner")
                chat_id = history.append(None, "Hello", "Hi", [])
                self.assertEqual(history.turns(chat_id)[0]["answer"], "Hi")
                self.assertTrue((Path(folder) / "history.sqlite3").exists())
                # Folder override also works directly.
                other = ChatHistory("owner-2", folder=folder)
                self.assertIsInstance(other.append(None, "Q", "A", []), str)

    def test_invalid_inputs_and_empty_answers_are_rejected_without_saving(self):
        with tempfile.TemporaryDirectory() as folder:
            history = ChatHistory("owner", Path(folder) / "history.sqlite")
            with self.assertRaises(ValueError):
                ChatHistory("")
            with self.assertRaises(TypeError):
                history.append(None, "q", "a", "not-a-list")
            with self.assertRaises(TypeError):
                history.append(None, 1, "a", [])
            with self.assertRaises(ValueError):
                history.append("", "q", "a", [])
            with self.assertRaises(ValueError):
                history.append(None, "question", "", [])
            with self.assertRaises(ValueError):
                history.append(None, "question", "   ", [])
            with self.assertRaises(ValueError):
                history.append(None, "   ", "answer", [])
            self.assertEqual(history.conversations(), [])
            self.assertEqual(history.turns(None), [])

    def test_chmod_only_applies_to_newly_created_store_folder(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "new-store"
            with patch("services.assistant_history.os.chmod") as chmod:
                ChatHistory("owner", target / "history.sqlite3")
                chmod.assert_called_once_with(target, 0o700)
                chmod.reset_mock()
                ChatHistory("owner", target / "history.sqlite3")
                chmod.assert_not_called()

    def test_schema_initialization_happens_only_during_store_init(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.sqlite"
            history = ChatHistory("owner", path)
            history.append(None, "question", "answer", [])
            db = sqlite3.connect(path)
            try:
                db.execute("DROP TABLE turns")
                db.commit()
            finally:
                db.close()
            with self.assertRaises(sqlite3.OperationalError):
                history.turns("any")


if __name__ == "__main__":
    unittest.main()

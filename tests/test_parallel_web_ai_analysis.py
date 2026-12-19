"""Tests for parallel multi-batch Web AI analysis workflows."""

import json
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

# Local .env files may opt into parallel browser workers; pin the documented
# default here so legacy sequential-default tests remain deterministic.
os.environ["CAPCAP_BROWSER_AI_WORKERS"] = "1"

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app", ROOT / "ui"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from app.translation.ai_subtitle_qa import run_ai_subtitle_qa
from app.translation.parallel_runner import run_indexed_batches
from app.translation.providers.browser_bridge_provider import (
    BrowserBridgePolisherProvider,
    BrowserBridgeServer,
)
from app.translation.subtitle_shortening import generate_subtitle_shortening
from app.translation.video_summary import generate_video_summary, transcript_snapshot


def _qa_source(count):
    return dict(
        cues=[
            dict(
                id=f"cue:{i}",
                index=i,
                start=float(i),
                end=float(i) + 0.5,
                speaker="SPEAKER_00",
                original=f"原文 {i}",
                translated=f"Bản dịch {i}",
            )
            for i in range(count)
        ],
        context="",
        target_language="vi",
        check_translation=True,
        check_transcript=True,
    )


def _shortening_source(count):
    return dict(
        context="Speaker 1 addresses speaker 2 as chi.",
        cues=[
            dict(
                id=f"primary:{i}",
                role="primary",
                start=float(i * 2),
                end=float(i * 2 + 1),
                text="This is a longer sentence.",
                speaker="speaker_1",
                language="en",
                target_characters=15,
                neighbors=[dict(text="Nearby dialogue", speaker="speaker_2")],
            )
            for i in range(count)
        ],
    )


def _summary_reply(ids, summary="Tóm tắt"):
    return json.dumps(
        {
            "summary": summary,
            "points": [{"text": "Một ý chính", "cues": list(ids)}],
            "people": [],
        },
        ensure_ascii=False,
    )


class ParallelRunnerTests(unittest.TestCase):
    def test_parallel_runner_preserves_order_and_serializes_callbacks(self):
        lock = threading.Lock()
        active_callbacks = 0
        peak_callbacks = 0
        overlap = threading.Event()
        active_workers = 0
        peak_workers = 0
        done_indices = []

        def worker(index, item, stop_check):
            nonlocal active_workers, peak_workers
            self.assertFalse(stop_check())
            with lock:
                active_workers += 1
                peak_workers = max(peak_workers, active_workers)
                if active_workers >= 2:
                    overlap.set()
            overlap.wait(timeout=2)
            time.sleep(0.005 * (5 - index))
            with lock:
                active_workers -= 1
            return item * 10

        def on_done(index, result):
            nonlocal active_callbacks, peak_callbacks
            with lock:
                active_callbacks += 1
                peak_callbacks = max(peak_callbacks, active_callbacks)
            time.sleep(0.005)
            done_indices.append((index, result))
            with lock:
                active_callbacks -= 1

        results = run_indexed_batches(
            [1, 2, 3, 4],
            worker,
            max_workers=3,
            is_canceled=lambda: False,
            on_item_done=on_done,
        )

        self.assertEqual(results, [10, 20, 30, 40])
        self.assertGreaterEqual(peak_workers, 2)
        self.assertEqual(sorted(done_indices), [(0, 10), (1, 20), (2, 30), (3, 40)])
        self.assertLessEqual(peak_callbacks, 1)

    def test_parallel_runner_empty_items_and_failure_cleanup(self):
        self.assertEqual(run_indexed_batches([], lambda *_: None), [])

        errors = []
        with self.assertRaisesRegex(RuntimeError, "boom"):
            run_indexed_batches(
                [0, 1, 2],
                lambda _index, _item, _stop: (_ for _ in ()).throw(RuntimeError("boom")),
                max_workers=3,
                is_canceled=lambda: False,
                on_error=lambda: errors.append("canceled"),
            )
        self.assertEqual(errors, ["canceled"])


class ParallelWebAiAnalysisTests(unittest.TestCase):
    def test_ai_qa_runs_batches_concurrently_and_merges_findings_in_order(self):
        source = _qa_source(65)
        lock = threading.Lock()
        active = 0
        peak = 0
        overlap = threading.Event()
        progress = []
        callbacks = []

        def generate_text(**kwargs):
            nonlocal active, peak
            payload = json.loads(kwargs["user_msg"])
            batch = payload["cues"]
            first_id = batch[0]["id"]
            index = batch[0]["index"]
            with lock:
                active += 1
                peak = max(peak, active)
                if active >= 2:
                    overlap.set()
            try:
                overlap.wait(timeout=2)
                time.sleep(0.003 * (65 - index))
                return json.dumps(
                    {
                        "findings": [
                            dict(
                                id=first_id,
                                issue_type="mistranslation",
                                severity="high" if index == 30 else "medium",
                                reason=f"Issue for {first_id}",
                                suggested_text="",
                            )
                        ]
                    },
                    ensure_ascii=False,
                )
            finally:
                with lock:
                    active -= 1

        generate_text.max_workers = 3
        generate_text.cancel_pending = lambda: None

        result = run_ai_subtitle_qa(
            source,
            generate_text,
            progress=lambda *args: progress.append(args),
            is_canceled=lambda: False,
            batch_callback=lambda findings, processed: callbacks.append(
                ([finding["id"] for finding in findings], list(processed))
            ),
        )

        self.assertGreaterEqual(peak, 2)
        self.assertTrue(overlap.is_set())
        self.assertEqual([finding["id"] for finding in result], ["cue:0", "cue:30", "cue:60"])
        self.assertEqual(result[1]["severity"], "high")
        self.assertEqual(progress[0], ("ai_qa", 0, 65))
        self.assertEqual(progress[-1], ("ai_qa", 65, 65))
        self.assertEqual(sorted(done for _, done, _ in progress), [done for _, done, _ in progress])
        self.assertEqual(len(callbacks), 3)
        self.assertEqual(
            sorted(callbacks[-1][1], key=lambda value: int(value.split(":")[1])),
            [f"cue:{i}" for i in range(65)],
        )
        for finding_ids, _processed in callbacks:
            self.assertEqual(finding_ids, sorted(finding_ids, key=lambda value: int(value.split(":")[1])))

    def test_ai_qa_failure_and_cancellation_call_cancel_pending_cleanly(self):
        source = _qa_source(65)
        canceled = []

        def failing(**kwargs):
            raise RuntimeError("browser crashed")

        failing.max_workers = 3
        failing.cancel_pending = lambda: canceled.append(True)
        with self.assertRaisesRegex(RuntimeError, "browser crashed"):
            run_ai_subtitle_qa(
                source,
                failing,
                progress=lambda *_: None,
                is_canceled=lambda: False,
            )
        self.assertEqual(canceled, [True])

        calls = []
        canceled_again = []

        def never_called(**kwargs):
            calls.append(kwargs)
            return '{"findings": []}'

        never_called.max_workers = 3
        never_called.cancel_pending = lambda: canceled_again.append(True)
        with self.assertRaises(InterruptedError):
            run_ai_subtitle_qa(
                source,
                never_called,
                progress=lambda *_: None,
                is_canceled=lambda: True,
            )
        self.assertEqual(calls, [])
        self.assertEqual(canceled_again, [True])

    def test_subtitle_shortening_runs_batches_concurrently(self):
        source = _shortening_source(45)
        lock = threading.Lock()
        active = 0
        peak = 0
        overlap = threading.Event()
        progress = []
        callbacks = []

        def generate_text(**kwargs):
            nonlocal active, peak
            payload = json.loads(kwargs["user_msg"])
            batch = payload["cues"]
            first_index = int(batch[0]["id"].split(":")[1])
            with lock:
                active += 1
                peak = max(peak, active)
                if active >= 2:
                    overlap.set()
            try:
                overlap.wait(timeout=2)
                time.sleep(0.003 * (45 - first_index))
                return json.dumps(
                    {
                        "rewrites": [
                            {"id": cue["id"], "text": f"S{cue['id'].split(':')[1]}"}
                            for cue in batch
                        ]
                    },
                    ensure_ascii=False,
                )
            finally:
                with lock:
                    active -= 1

        generate_text.max_workers = 3
        generate_text.cancel_pending = lambda: None

        result = generate_subtitle_shortening(
            source,
            generate_text,
            progress=lambda *args: progress.append(args),
            is_canceled=lambda: False,
            batch_callback=lambda current: callbacks.append(dict(current)),
        )

        self.assertGreaterEqual(peak, 2)
        self.assertTrue(overlap.is_set())
        self.assertEqual(
            result,
            {f"primary:{i}": f"S{i}" for i in range(45)},
        )
        self.assertEqual(progress[0], ("shorten", 0, 45))
        self.assertEqual(progress[-1], ("shorten", 45, 45))
        self.assertEqual(sorted(done for _, done, _ in progress), [done for _, done, _ in progress])
        self.assertEqual(len(callbacks), 3)
        self.assertEqual(callbacks[-1], result)

    def test_video_summary_runs_chunks_and_merges_concurrently_in_order(self):
        segments = [
            {"start": float(i), "end": float(i) + 0.8, "text": "a" * 1500}
            for i in range(45)
        ]
        rows, _ = transcript_snapshot(segments)
        lock = threading.Lock()
        active_map = 0
        peak_map = 0
        active_merge = 0
        peak_merge = 0
        map_overlap = threading.Event()
        merge_overlap = threading.Event()
        merge_calls = []
        progress = []

        def generate_text(**kwargs):
            nonlocal active_map, peak_map, active_merge, peak_merge
            instruction, _, data = kwargs["user_msg"].partition("\n")
            payload = json.loads(data)
            if instruction.startswith("Tóm tắt"):
                first_id = payload[0]["id"]
                with lock:
                    active_map += 1
                    peak_map = max(peak_map, active_map)
                    if active_map >= 2:
                        map_overlap.set()
                try:
                    map_overlap.wait(timeout=2)
                    time.sleep(0.002 * (46 - first_id))
                    return _summary_reply([first_id])
                finally:
                    with lock:
                        active_map -= 1

            cited = tuple(part["points"][0]["cues"][0] for part in payload)
            first_merge_round = all(part["summary"] != "Đã gộp" for part in payload)
            with lock:
                merge_calls.append(cited)
                if first_merge_round:
                    active_merge += 1
                    peak_merge = max(peak_merge, active_merge)
                    if active_merge >= 2:
                        merge_overlap.set()
            if first_merge_round:
                try:
                    merge_overlap.wait(timeout=2)
                    time.sleep(0.02 if len(payload) == 5 else 0.005)
                finally:
                    with lock:
                        active_merge -= 1
            allowed_ids = {
                cue
                for part in payload
                for item in part["points"] + part["people"]
                for cue in item["cues"]
            }
            return _summary_reply([min(allowed_ids)], summary="Đã gộp")

        generate_text.max_workers = 3
        generate_text.cancel_pending = lambda: None

        result = generate_video_summary(
            rows,
            generate_text,
            progress=lambda *args: progress.append(args),
            is_canceled=lambda: False,
        )

        self.assertGreaterEqual(peak_map, 2)
        self.assertTrue(map_overlap.is_set())
        self.assertGreaterEqual(peak_merge, 2)
        self.assertTrue(merge_overlap.is_set())
        self.assertEqual(
            set(merge_calls),
            {(1, 8, 15, 22, 29), (36, 43), (1, 36)},
        )
        self.assertEqual(len(merge_calls), 3)
        self.assertNotIn("cues", result["points"][0])
        self.assertEqual(result["points"][0]["times_ms"], [0])
        self.assertEqual(progress[0], ("transcript", 0, 10))
        self.assertEqual(progress[-1], ("merge", 10, 10))
        self.assertEqual({total for _, _, total in progress}, {10})
        self.assertEqual(sorted(done for _, done, _ in progress), [done for _, done, _ in progress])


class BrowserVideoAnalysisWorkersTests(unittest.TestCase):
    def setUp(self):
        self.server = BrowserBridgeServer(port=0)
        self.server.update_heartbeat(["gemini"])
        self.addCleanup(self.server.server_close)

    def wait_translate_task(self, deadline):
        while time.monotonic() < deadline:
            task = self.server.pop_pending_task()
            if task and task.get("type") == "translate":
                return task
            if task is not None:
                self.fail(f"Unexpected task type: {task.get('type')}")
            time.sleep(0.005)
        self.fail("Timed out waiting for translate task")

    def test_browser_worker_count_parsing(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        for raw, expected in (
            ("1", 1), ("2", 2), ("3", 3), ("4", 4), ("5", 4),
            ("0", 1), ("-1", 1), ("garbage", 1), (" 2 ", 2),
        ):
            with self.subTest(raw=raw), patch.dict(os.environ, {"CAPCAP_BROWSER_AI_WORKERS": raw}):
                self.assertEqual(provider._browser_worker_count(), expected)

    def test_parallel_analysis_uses_worker_sessions_reuses_chat_and_cleans_up(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        provider.MIN_GENERATE_TIMEOUT_SECONDS = 3.0
        provider.CONNECT_WAIT_SECONDS = 2.0
        seen_tasks = []
        errors = []

        def extension():
            try:
                deadline = time.monotonic() + 5
                initial = [self.wait_translate_task(deadline) for _ in range(3)]
                seen_tasks.extend(initial)
                self.server.record_task_result(initial[0]["id"], True, text=initial[0]["prompt"])
                next_task = self.wait_translate_task(deadline)
                seen_tasks.append(next_task)
                self.server.record_task_result(next_task["id"], True, text=next_task["prompt"])
                for task in initial[1:]:
                    self.server.record_task_result(task["id"], True, text=task["prompt"])
                while len(seen_tasks) < 5:
                    task = self.wait_translate_task(deadline)
                    seen_tasks.append(task)
                    self.server.record_task_result(task["id"], True, text=task["prompt"])
            except Exception as exc:
                errors.append(exc)

        items = [f"Part {i}" for i in range(5)]

        def generate(source, request, *, progress, is_canceled):
            def worker(_index, item, stop_check):
                if stop_check():
                    raise InterruptedError()
                return request(system_msg="System", user_msg=item, timeout=1)

            return run_indexed_batches(
                source,
                worker,
                max_workers=request.max_workers,
                is_canceled=is_canceled,
            )

        thread = threading.Thread(target=extension, daemon=True)
        thread.start()
        with patch.dict(os.environ, {"CAPCAP_BROWSER_AI_WORKERS": "3"}):
            result = provider.run_video_analysis(
                generate,
                items,
                progress=lambda *_: None,
                is_canceled=lambda: False,
                json_reply_key="summary",
                reuse_conversation=True,
            )
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        if errors:
            raise errors[0]

        self.assertEqual(result, [f"System\n\n{item}" for item in items])
        self.assertEqual(len(seen_tasks), 5)
        initial_tasks = seen_tasks[:3]
        initial_sessions = {task["session_id"] for task in initial_tasks}
        self.assertEqual(len(initial_sessions), 3)
        self.assertEqual(len({task["prompt_scope"] for task in initial_tasks}), 1)
        for task in initial_tasks:
            self.assertTrue(task["session_id"].startswith("worker-"))
            self.assertTrue(task["isolated"])
            self.assertTrue(task["keep_open"])
            self.assertTrue(task["new_chat"])
            self.assertEqual(task["operation"], "summary")
            self.assertEqual(task["json_reply_key"], "summary")
            self.assertTrue(task["reuse_chat"])
            self.assertEqual(task["shared_prompt"], "System")
            self.assertTrue(task["batch_prompt"].startswith("Part "))

        self.assertEqual(seen_tasks[3]["session_id"], initial_tasks[0]["session_id"])
        for task in seen_tasks[3:]:
            self.assertIn(task["session_id"], initial_sessions)
            self.assertFalse(task["new_chat"])
            self.assertTrue(task["reuse_chat"])
            self.assertTrue(task["isolated"])
            self.assertTrue(task["keep_open"])

        pending = []
        while True:
            task = self.server.pop_pending_task()
            if task is None:
                break
            pending.append(task)
        self.assertEqual(len(pending), 3)
        self.assertTrue(all(task["type"] == "cleanup_session" for task in pending))
        self.assertEqual({task["session_id"] for task in pending}, initial_sessions)
        self.assertTrue(all(task["close_owned"] for task in pending))
        self.assertTrue(all(task["account_index"] == provider.account_index for task in pending))
        self.assertTrue(all(task["model"] == provider.browser_model for task in pending))
        self.assertNotIn(provider._session_id, {task["session_id"] for task in pending})
        self.assertEqual(provider._worker_sessions, {})

    def test_single_worker_preserves_self_session_behavior(self):
        provider = BrowserBridgePolisherProvider(bridge_server=self.server)
        provider.MIN_GENERATE_TIMEOUT_SECONDS = 3.0
        provider.CONNECT_WAIT_SECONDS = 2.0
        tasks = []
        errors = []

        def extension():
            try:
                deadline = time.monotonic() + 5
                for _ in range(2):
                    task = self.wait_translate_task(deadline)
                    tasks.append(task)
                    self.server.record_task_result(task["id"], True, text=task["prompt"])
            except Exception as exc:
                errors.append(exc)

        captured = {}

        def generate(source, request, *, progress, is_canceled):
            captured["max_workers"] = request.max_workers
            captured["cancel_pending"] = callable(getattr(request, "cancel_pending", None))
            return [
                request(system_msg="System", user_msg=f"Part {i}", timeout=1)
                for i in range(source["count"])
            ]

        thread = threading.Thread(target=extension, daemon=True)
        thread.start()
        with patch.dict(os.environ, {"CAPCAP_BROWSER_AI_WORKERS": "1"}):
            result = provider.run_video_analysis(
                generate,
                {"count": 2},
                progress=lambda *_: None,
                is_canceled=lambda: False,
                json_reply_key="summary",
                reuse_conversation=True,
            )
        thread.join(timeout=5)
        self.assertFalse(thread.is_alive())
        if errors:
            raise errors[0]

        self.assertEqual(result, ["System\n\nPart 0", "System\n\nPart 1"])
        self.assertEqual(captured, {"max_workers": 1, "cancel_pending": True})
        self.assertEqual(len(tasks), 2)
        for task in tasks:
            self.assertEqual(task["session_id"], provider._session_id)
            self.assertTrue(task["isolated"])
            self.assertTrue(task["keep_open"])
            self.assertTrue(task["reuse_chat"])
            self.assertEqual(task["operation"], "summary")
        self.assertEqual([task["new_chat"] for task in tasks], [True, False])

        pending = []
        while True:
            task = self.server.pop_pending_task()
            if task is None:
                break
            pending.append(task)
        self.assertEqual(len(pending), 1)
        cleanup = pending[0]
        self.assertEqual(cleanup["type"], "cleanup_session")
        self.assertEqual(cleanup["session_id"], provider._session_id)
        self.assertTrue(cleanup["close_owned"])
        self.assertEqual(provider._worker_sessions, {})


if __name__ == "__main__":
    unittest.main()

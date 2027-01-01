"""Unit tests for Local AI (Index-Translate-2B) translation provider and orchestrator wiring."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from app.services import processing_queue
from app.translation.batch_cache import TranslationBatchCache, translation_settings
from app.translation.errors import TranslationConfigError, TranslationProviderError, TranslationValidationError
from app.translation.models import TranslationResult
from app.translation.orchestrator import TranslationOrchestrator
from app.translation.srt_utils import clone_with_texts
from app.translation.providers import local_ai
from app.translation.providers.local_ai import (
    LocalAIRuntime,
    LocalAITranslationProvider,
    _build_inst_trans_prompt,
    _extract_speaker_labels,
)


def _ready_status(ws: Path, backend: str = "cuda") -> dict:
    return {
        "ready": True,
        "model_variant": "q6_k",
        "model_path": str(ws / "Index-Translate-2B.Q6_K.gguf"),
        "installed_variants": ["q6_k"],
        "backend": backend,
        "runtime_path": str(ws / "llama-server.exe"),
        "cuda_dir": str(ws / "cuda12") if backend == "cuda" else "",
        "missing_model": False,
        "missing_runtime": False,
        "recommended_runtime_id": "translate:llama-runtime-cuda",
        "summary": f"Ready: Index-Translate-2B (q6_k) via {backend}",
    }


def _completion_response(content: str) -> dict:
    return {"choices": [{"message": {"content": content}}]}


class LocalAIPromptAndPayloadTest(unittest.TestCase):
    def test_build_inst_trans_prompt_includes_required_sections_and_sanitizes(self):
        custom_prompt = (
            'IMPORTANT: Output ONLY the translation. Do NOT think, explain, or comment. '
            'No greetings, no analysis, no markdown, no prefix like "Assistant:" or "Translation:". '
            'Return EXACTLY numbered lines, one per input item. Nothing else.\n'
            "Format: N. translated text\n"
            "Never merge, omit, reorder, or split cue numbers.\n"
            "Keep historical tone {{context_guidance}} {{style_clause}}."
        )
        prompt = _build_inst_trans_prompt(
            source_texts=["你好", "再见"],
            source_speakers=["SPEAKER_01", "SPEAKER_02"],
            src_lang="zh-Hans",
            target_lang="vi",
            style_instruction="Natural Vietnamese dialogue {{style_clause}}",
            custom_system_prompt=custom_prompt,
            context_guidance="SPEAKER_01 calls SPEAKER_02 sư huynh.",
        )
        self.assertIn("1. 【硬性要求】", prompt)
        self.assertIn("2. 【注意】", prompt)
        self.assertIn("【源文】", prompt)
        self.assertIn("SPEAKER_01 calls SPEAKER_02 sư huynh.", prompt)
        self.assertIn("Natural Vietnamese dialogue", prompt)
        self.assertIn("Keep historical tone", prompt)
        self.assertNotIn("{{context_guidance}}", prompt)
        self.assertNotIn("{{style_clause}}", prompt)
        self.assertNotIn("Format: N. translated text", prompt)
        self.assertNotIn("Never merge, omit, reorder, or split cue numbers.", prompt)
        self.assertNotIn("Do NOT think, explain, or comment.", prompt)
        self.assertIn("1. [SPEAKER_01] 你好", prompt)
        self.assertIn("2. [SPEAKER_02] 再见", prompt)
        self.assertIn(
            "- Lines include a leading [...] speaker tag for speaker identity and pronouns only. "
            "Use it for accurate pronouns and tone, and do NOT echo any [...] speaker tag in the output.",
            prompt,
        )

    def test_build_inst_trans_prompt_maps_structured_character_guidance(self):
        guidance = (
            "[SPEAKER_00] Tiểu Mỹ — Nữ. Bạn gái.\n"
            "[SPEAKER_00] → [SPEAKER_01] Minh: self=em, address=anh.\n"
            "[SPEAKER_01] Minh — Nam. Bạn trai.\n"
            "[SPEAKER_01] → [SPEAKER_00] Tiểu Mỹ: self=anh, address=em."
        )
        prompt = _build_inst_trans_prompt(
            source_texts=["你怎么迟到了？", "对不起，堵车了。"],
            source_speakers=["SPEAKER_00", "SPEAKER_01"],
            src_lang="zh-Hans",
            target_lang="vi",
            context_guidance=guidance,
        )
        self.assertIn("1. [Tiểu Mỹ, Nữ, em/anh] 你怎么迟到了？", prompt)
        self.assertIn("2. [Minh, Nam, anh/em] 对不起，堵车了。", prompt)
        self.assertIn("do NOT echo any [...] speaker tag in the output.", prompt)

    def test_extract_speaker_labels_omits_conflicting_pronouns(self):
        guidance = (
            "[SPEAKER_00] Tiểu Mỹ — Nữ. Bạn gái.\n"
            "[SPEAKER_00] → [SPEAKER_01] Minh: self=em, address=anh.\n"
            "[SPEAKER_00] → [SPEAKER_02] Ông Ba: self=tôi, address=ông."
        )
        labels = _extract_speaker_labels(guidance)
        self.assertEqual(labels, {"SPEAKER_00": "Tiểu Mỹ, Nữ"})

    def test_extract_speaker_labels_omits_multislash_pronoun_lists(self):
        guidance = (
            "[SPEAKER_00] Thẩm An Di — nữ. Tiểu thư.\n"
            "[SPEAKER_00] → [SPEAKER_01] Lục điện hạ: self=tiểu nữ / thần nữ / dân nữ / nô tỳ / ta, address=điện hạ / ngài.\n"
            "[SPEAKER_01] Lục điện hạ — nam. Hoàng tử.\n"
            "[SPEAKER_01] → [SPEAKER_00] Thẩm An Di: self=bổn điện hạ / ta, address=cô nương / ngươi.\n"
            "- SPEAKER_02 is female: self=thần thiếp / nô tỳ / ta, address=bệ hạ / người."
        )
        labels = _extract_speaker_labels(guidance)
        self.assertEqual(
            labels,
            {
                "SPEAKER_00": "Thẩm An Di, nữ",
                "SPEAKER_01": "Lục điện hạ, nam",
                "SPEAKER_02": "Female",
            },
        )
        for value in labels.values():
            self.assertNotIn("/", value)
            self.assertNotIn("tiểu nữ", value)
            self.assertNotIn("bổn điện", value)

    def test_extract_speaker_labels_freeform_couple_guidance(self):
        guidance = (
            "SPEAKER_00 is the girlfriend (female): refers to herself as 'em' and addresses SPEAKER_01 as 'anh'.\n"
            "- SPEAKER_01 is the boyfriend (male): refers to himself as \"anh\" and addresses SPEAKER_00 as \"em\"."
        )
        labels = _extract_speaker_labels(guidance)
        self.assertEqual(
            labels,
            {
                "SPEAKER_00": "Female, em/anh",
                "SPEAKER_01": "Male, anh/em",
            },
        )
        self.assertNotIn("Male", labels["SPEAKER_00"])

    def test_build_inst_trans_prompt_keeps_raw_speaker_without_metadata(self):
        for guidance in ("", "__SKIP__", "Casual modern dialogue with natural tone."):
            prompt = _build_inst_trans_prompt(
                source_texts=["你好"],
                source_speakers=["SPEAKER_00"],
                src_lang="zh-Hans",
                target_lang="vi",
                context_guidance=guidance,
            )
            self.assertIn("1. [SPEAKER_00] 你好", prompt)

    def test_build_inst_trans_prompt_omits_skip_context_and_speaker_lines(self):
        prompt = _build_inst_trans_prompt(
            source_texts=["Hello"],
            source_speakers=None,
            src_lang="en",
            target_lang="vi",
            context_guidance="__SKIP__",
        )
        self.assertNotIn("__SKIP__", prompt)
        self.assertNotIn("[SPEAKER_XX]", prompt)
        self.assertIn("1. Hello", prompt)

    def test_polish_batch_payload_uses_single_user_message_and_cache_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            provider = LocalAITranslationProvider(workspace=ws)
            captured = []

            def fake_chat(*, url, payload, timeout, is_canceled=None):
                captured.append(payload)
                return _completion_response("1. Xin chào\n2. Tạm biệt")

            with (
                patch.object(local_ai.resources, "local_ai_status", return_value=_ready_status(ws)),
                patch.object(provider, "effective_slots", return_value=2),
                patch.object(local_ai._runtime, "ensure_server", return_value="http://127.0.0.1:9999"),
                patch.object(local_ai._runtime, "chat_completion", side_effect=fake_chat),
            ):
                lines, warnings, prov_id = provider.polish_batch(
                    source_texts=["你好", "再见"],
                    src_lang="zh-Hans",
                    target_lang="vi",
                )

            self.assertEqual(lines, ["Xin chào", "Tạm biệt"])
            self.assertEqual(warnings, [])
            self.assertEqual(prov_id, "local_ai")
            self.assertEqual(len(captured), 1)
            payload = captured[0]
            self.assertIs(payload["cache_prompt"], True)
            self.assertEqual(len(payload["messages"]), 1)
            self.assertEqual(payload["messages"][0]["role"], "user")
            self.assertNotIn("system", [m["role"] for m in payload["messages"]])
            self.assertIn("【源文】", payload["messages"][0]["content"])


class LocalAIResponseParsingAndRetryTest(unittest.TestCase):
    def test_parse_response_strips_multiline_think_and_echoed_speaker_tags(self):
        raw = (
            "<think>\nLet me analyze line 1...\nStill thinking.\n</think>\n"
            "1. [SPEAKER_01]: Xin chào mọi người\n"
            "2. [SPEAKER_02] [cười] Đi thôi"
        )
        lines = LocalAITranslationProvider._parse_response(
            raw,
            expected_count=2,
            source_speakers=["SPEAKER_01", "SPEAKER_02"],
        )
        self.assertEqual(lines, ["Xin chào mọi người", "[cười] Đi thôi"])

    def test_parse_response_strips_echoed_mapped_semantic_speaker_tags(self):
        raw = (
            "1. [Tiểu Mỹ, Nữ, em/anh] Sao anh đến muộn?\n"
            "2. [Minh, Nam, anh/em]: Xin lỗi, kẹt xe quá."
        )
        lines = LocalAITranslationProvider._parse_response(
            raw,
            expected_count=2,
            source_speakers=["SPEAKER_00", "SPEAKER_01"],
        )
        self.assertEqual(lines, ["Sao anh đến muộn?", "Xin lỗi, kẹt xe quá."])

    def test_parse_response_keeps_bracketed_dialogue_when_no_speakers_sent(self):
        raw = "<think>ok</think>\n1. [tiếng cười] Hay lắm\n2. [nhạc nền] Kết thúc"
        lines = LocalAITranslationProvider._parse_response(
            raw,
            expected_count=2,
            source_speakers=None,
        )
        self.assertEqual(lines, ["[tiếng cười] Hay lắm", "[nhạc nền] Kết thúc"])

    def test_parse_response_strips_hallucinated_tag_on_untagged_cue_when_batch_has_speakers(self):
        raw = (
            "1. [Thẩm An Di, nữ] Em biết rồi\n"
            "2. [Cố tổng] Đừng đi mà\n"
            "3. [SFX] Cửa đóng sầm"
        )
        lines = LocalAITranslationProvider._parse_response(
            raw,
            expected_count=3,
            source_speakers=["SPEAKER_00", "", ""],
            source_texts=["我知道了", "别走", "[SFX] 砰的一声"],
        )
        self.assertEqual(lines, ["Em biết rồi", "Đừng đi mà", "[SFX] Cửa đóng sầm"])

    def test_parse_response_single_cue_unnumbered_or_mismatched_fallback(self):
        for raw in (
            "EMVY",
            "[Thẩm An Di, nữ] EMVY",
            "1) [Thẩm An Di, nữ] EMVY",
            "1. [Thẩm An Di, nữ] EMVY",
            "<think>ok</think>\n[Thẩm An Di, nữ]: EMVY",
        ):
            lines = LocalAITranslationProvider._parse_response(
                raw,
                expected_count=1,
                source_speakers=["SPEAKER_00"],
                source_texts=["EMVY"],
            )
            self.assertEqual(lines, ["EMVY"])

        sfx_lines = LocalAITranslationProvider._parse_response(
            "[SFX] Bùm",
            expected_count=1,
            source_speakers=["SPEAKER_00"],
            source_texts=["[SFX] Boom"],
        )
        self.assertEqual(sfx_lines, ["[SFX] Bùm"])

        with self.assertRaises(TranslationValidationError):
            LocalAITranslationProvider._parse_response(
                "<think>empty</think>\n   ",
                expected_count=1,
                source_speakers=["SPEAKER_00"],
                source_texts=["EMVY"],
            )

    def test_polish_batch_bisects_failed_4_cue_batch_and_merges(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            provider = LocalAITranslationProvider(workspace=ws)
            seen_prompts: list[str] = []
            responses = [
                # 4-cue attempt 1 & attempt 2 fail validation (only 2 lines returned)
                _completion_response("1. Sai 1\n2. Sai 2"),
                _completion_response("1. Sai 1\n2. Sai 2"),
                # Left half (2 cues) succeeds
                _completion_response("1. Một\n2. Hai"),
                # Right half (2 cues) succeeds
                _completion_response("1. Ba\n2. Bốn"),
            ]

            def fake_chat(*, url, payload, timeout, is_canceled=None):
                seen_prompts.append(payload["messages"][0]["content"])
                return responses.pop(0)

            with (
                patch.object(local_ai.resources, "local_ai_status", return_value=_ready_status(ws)),
                patch.object(provider, "effective_slots", return_value=1),
                patch.object(local_ai._runtime, "ensure_server", return_value="http://127.0.0.1:9999"),
                patch.object(local_ai._runtime, "chat_completion", side_effect=fake_chat),
            ):
                lines, warnings, prov_id = provider.polish_batch(
                    source_texts=["一", "二", "三", "四"],
                    source_speakers=["S0", "S1", "S2", "S3"],
                    src_lang="zh-Hans",
                    target_lang="vi",
                )

            self.assertEqual(lines, ["Một", "Hai", "Ba", "Bốn"])
            self.assertEqual(warnings, [])
            self.assertEqual(prov_id, "local_ai")
            self.assertEqual(len(seen_prompts), 4)
            # Verify speaker slices were passed to each half
            self.assertIn("[S0] 一", seen_prompts[2])
            self.assertIn("[S1] 二", seen_prompts[2])
            self.assertNotIn("[S2]", seen_prompts[2])
            self.assertIn("[S2] 三", seen_prompts[3])
            self.assertIn("[S3] 四", seen_prompts[3])
            self.assertNotIn("[S0]", seen_prompts[3])

    def test_count_mismatch_retries_once_at_temp_zero_then_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            provider = LocalAITranslationProvider(workspace=ws)
            payloads = []
            responses = [
                _completion_response("1. Chỉ một dòng"),
                _completion_response("1. Dòng một\n2. Dòng hai"),
            ]

            def fake_chat(*, url, payload, timeout, is_canceled=None):
                payloads.append(payload)
                return responses.pop(0)

            with (
                patch.object(local_ai.resources, "local_ai_status", return_value=_ready_status(ws)),
                patch.object(provider, "effective_slots", return_value=1),
                patch.object(local_ai._runtime, "ensure_server", return_value="http://127.0.0.1:9999"),
                patch.object(local_ai._runtime, "chat_completion", side_effect=fake_chat),
            ):
                lines, _, _ = provider.polish_batch(
                    source_texts=["一", "二"],
                    src_lang="zh-Hans",
                    target_lang="vi",
                )

            self.assertEqual(lines, ["Dòng một", "Dòng hai"])
            self.assertEqual(len(payloads), 2)
            self.assertEqual(payloads[0]["temperature"], 0.1)
            self.assertEqual(payloads[1]["temperature"], 0.0)
            self.assertIn("wrong line count", payloads[1]["messages"][0]["content"])

    def test_single_cue_validation_failure_keeps_original_with_warning(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            provider = LocalAITranslationProvider(workspace=ws)
            payloads = []

            def fake_chat(*, url, payload, timeout, is_canceled=None):
                payloads.append(payload)
                return _completion_response("<think>empty</think>\n   ")

            with (
                patch.object(local_ai.resources, "local_ai_status", return_value=_ready_status(ws)),
                patch.object(provider, "effective_slots", return_value=1),
                patch.object(local_ai._runtime, "ensure_server", return_value="http://127.0.0.1:9999"),
                patch.object(local_ai._runtime, "chat_completion", side_effect=fake_chat),
            ):
                lines, warnings, prov_id = provider.polish_batch(
                    source_texts=["一"],
                    src_lang="zh-Hans",
                    target_lang="vi",
                    start_offset=4,
                )

            self.assertEqual(lines, ["一"])
            self.assertEqual(prov_id, "local_ai")
            self.assertEqual(len(warnings), 1)
            self.assertIn("cue 5", warnings[0])
            self.assertIn("kept original text", warnings[0])
            self.assertEqual(len(payloads), 2)
            self.assertEqual(payloads[1]["temperature"], 0.0)

        with self.assertRaises(TranslationValidationError):
            LocalAITranslationProvider._parse_response(
                "<think>empty</think>\n   ",
                expected_count=1,
                source_speakers=None,
            )

    def test_polish_batch_rejects_rewrite_when_translated_texts_provided(self):
        provider = LocalAITranslationProvider()
        with self.assertRaises(TranslationProviderError):
            provider.polish_batch(
                source_texts=["你好"],
                translated_texts=["Xin chào"],
                src_lang="zh-Hans",
                target_lang="vi",
            )


class LocalAIRuntimeArgsTest(unittest.TestCase):
    def _launch_mocked(self, *, backend: str, slots: int, with_cuda_dir: bool):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            binary = ws / "bin" / "llama-server.exe"
            binary.parent.mkdir(parents=True, exist_ok=True)
            binary.write_bytes(b"MZ")
            model = ws / "model.gguf"
            model.write_bytes(b"GGUF")
            cuda_dir = ws / "cuda12" if with_cuda_dir else None
            if cuda_dir is not None:
                cuda_dir.mkdir(parents=True, exist_ok=True)

            runtime = LocalAIRuntime()
            fake_proc = MagicMock()
            fake_proc.poll.return_value = None
            fake_proc.pid = 12345

            fake_resp = MagicMock()
            fake_resp.status_code = 200
            fake_session = MagicMock()
            fake_session.get.return_value = fake_resp

            fake_sock = MagicMock()
            fake_sock.__enter__.return_value = fake_sock
            fake_sock.getsockname.return_value = ("127.0.0.1", 54321)

            with (
                patch.object(local_ai, "join_root", return_value=str(ws / "logs")),
                patch.object(local_ai.socket, "socket", return_value=fake_sock),
                patch.object(local_ai.requests, "Session", return_value=fake_session),
                patch.object(local_ai.subprocess, "Popen", return_value=fake_proc) as mock_popen,
            ):
                url = runtime.ensure_server(
                    binary=binary,
                    model=model,
                    backend=backend,
                    cuda_dir=cuda_dir,
                    slots=slots,
                )
                runtime.close()

            args = mock_popen.call_args[0][0]
            env = mock_popen.call_args[1]["env"]
            return url, args, env, binary, cuda_dir

    def test_gpu_cuda_and_vulkan_args_and_path(self):
        for backend, slots, expected_ctx in (("cuda", 2, 8192), ("vulkan", 1, 4096), ("cuda", 4, 16384)):
            url, args, env, binary, cuda_dir = self._launch_mocked(
                backend=backend, slots=slots, with_cuda_dir=(backend == "cuda")
            )
            self.assertEqual(url, "http://127.0.0.1:54321")
            self.assertNotIn("--cache-reuse", args)
            self.assertEqual(args[args.index("-fa") + 1], "on")
            self.assertEqual(args[args.index("-ngl") + 1], "99")
            self.assertEqual(args[args.index("-np") + 1], str(slots))
            self.assertEqual(args[args.index("-c") + 1], str(expected_ctx))
            path_entries = env["PATH"].split(os.pathsep)
            self.assertEqual(path_entries[0], str(binary.parent))
            if cuda_dir is not None:
                self.assertEqual(path_entries[1], str(cuda_dir))

    def test_cpu_args(self):
        url, args, env, binary, _ = self._launch_mocked(backend="cpu", slots=1, with_cuda_dir=False)
        self.assertEqual(url, "http://127.0.0.1:54321")
        self.assertNotIn("--cache-reuse", args)
        self.assertEqual(args[args.index("-fa") + 1], "auto")
        self.assertEqual(args[args.index("-ngl") + 1], "0")
        self.assertEqual(args[args.index("-np") + 1], "1")
        self.assertEqual(args[args.index("-c") + 1], "4096")
        self.assertEqual(env["PATH"].split(os.pathsep)[0], str(binary.parent))


class LocalAISlotsAndBatchSizeTest(unittest.TestCase):
    def test_effective_slots_explicit_and_auto(self):
        provider = LocalAITranslationProvider()
        for val in ("1", "2", "4"):
            with patch.dict(os.environ, {"CAPCAP_LOCAL_AI_SLOTS": val}):
                self.assertEqual(provider.effective_slots(backend="cuda"), int(val))
                self.assertEqual(provider.effective_slots(backend="cpu"), int(val))

        with patch.dict(os.environ, {"CAPCAP_LOCAL_AI_SLOTS": "auto"}):
            self.assertEqual(provider.effective_slots(backend="cpu"), 1)
            with patch.object(local_ai, "_query_nvidia_vram_mb", return_value=4096):
                self.assertEqual(provider.effective_slots(backend="cuda"), 1)
            with patch.object(local_ai, "_query_nvidia_vram_mb", return_value=6144):
                self.assertEqual(provider.effective_slots(backend="cuda"), 2)
            with patch.object(local_ai, "_query_nvidia_vram_mb", return_value=12288):
                self.assertEqual(provider.effective_slots(backend="cuda"), 4)
            with patch.object(local_ai, "_query_nvidia_vram_mb", return_value=None):
                self.assertEqual(provider.effective_slots(backend="cuda"), 2)

    def test_configured_batch_size_defaults_and_clamps(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CAPCAP_LOCAL_AI_BATCH_SIZE", None)
            self.assertEqual(LocalAITranslationProvider.configured_batch_size(), 20)
        with patch.dict(os.environ, {"CAPCAP_LOCAL_AI_BATCH_SIZE": "invalid"}):
            self.assertEqual(LocalAITranslationProvider.configured_batch_size(), 20)
        with patch.dict(os.environ, {"CAPCAP_LOCAL_AI_BATCH_SIZE": "1"}):
            self.assertEqual(LocalAITranslationProvider.configured_batch_size(), 5)
        with patch.dict(os.environ, {"CAPCAP_LOCAL_AI_BATCH_SIZE": "100"}):
            self.assertEqual(LocalAITranslationProvider.configured_batch_size(), 40)
        with patch.dict(os.environ, {"CAPCAP_LOCAL_AI_BATCH_SIZE": "15"}):
            self.assertEqual(LocalAITranslationProvider.configured_batch_size(), 15)


class LocalAIOrchestratorAndCacheTest(unittest.TestCase):
    def test_orchestrator_routes_local_ai_and_skips_pass1_context(self):
        orch = TranslationOrchestrator()
        provider_type, polisher = orch._resolve_ai_provider("local_ai")
        self.assertEqual(provider_type, "local_ai")
        self.assertIsInstance(polisher, LocalAITranslationProvider)

        segments = [{"start": i, "end": i + 1, "text": f"句{i}"} for i in range(6)]
        mock_provider = MagicMock(spec=LocalAITranslationProvider)
        mock_provider.provider_id = "local_ai"
        mock_provider.display_name = "Local AI (Index-Translate-2B)"
        mock_provider.model_name = "Index-Translate-2B (Q6_K)"
        mock_provider.supports_context_updates = False
        mock_provider.is_configured.return_value = True
        mock_provider.effective_slots.return_value = 2
        mock_provider.polish_batch.side_effect = lambda **kw: (
            [f"vi:{t}" for t in kw["source_texts"]],
            [],
            "local_ai",
        )

        with (
            patch.dict(
                os.environ,
                {"CAPCAP_AUTO_TRANSLATION_CONTEXT": "1", "CAPCAP_LOCAL_AI_BATCH_SIZE": "5"},
            ),
            patch.object(orch, "_resolve_ai_provider", return_value=("local_ai", mock_provider)),
            patch("app.translation.orchestrator.learn_dialogue_context") as mock_learn,
            patch.object(orch, "_run_ai_batch_requests", wraps=orch._run_ai_batch_requests) as mock_parallel,
        ):
            result = orch.translate_segments(
                segments=segments,
                src_lang="zh-Hans",
                target_lang="vi",
                override_provider="local_ai",
            )

        self.assertTrue(result.success)
        self.assertEqual(result.stage, "ai_direct")
        self.assertEqual([s["text"] for s in result.segments], [f"vi:句{i}" for i in range(6)])
        mock_learn.assert_not_called()
        mock_parallel.assert_called_once()
        self.assertEqual(mock_parallel.call_args.kwargs["max_workers"], 2)

    def test_orchestrator_batches_by_configured_size_and_3500_char_budget(self):
        with patch.dict(os.environ, {"CAPCAP_LOCAL_AI_BATCH_SIZE": "6"}):
            batches, full_ctx = TranslationOrchestrator._build_ai_batches(
                source_texts=[f"line {i}" for i in range(13)],
                translated_texts=None,
                provider_type="local_ai",
            )
            self.assertFalse(full_ctx)
            self.assertEqual([len(b[0]) for b in batches], [6, 6, 1])

            # 3500 char budget splits even before batch size of 20
            long_texts = ["a" * 1800, "b" * 1800, "c" * 100]
            char_batches, full_ctx2 = TranslationOrchestrator._build_ai_batches(
                source_texts=long_texts,
                translated_texts=None,
                provider_type="local_ai",
            )
            self.assertFalse(full_ctx2)
            self.assertEqual([len(b[0]) for b in char_batches], [1, 2])

    def test_orchestrator_rejects_unsupported_operations_for_local_ai(self):
        orch = TranslationOrchestrator()
        segs = [{"start": 0, "end": 1, "text": "你好"}]
        translated = [{"start": 0, "end": 1, "text": "Xin chào"}]

        with patch.dict(os.environ, {"OPENAI_PROVIDER": "local_ai"}):
            rewrite_res = orch.rewrite_segments(segs, translated)
        self.assertFalse(rewrite_res.success)
        self.assertIn("Local AI", rewrite_res.errors[0])

        with self.assertRaises(TranslationConfigError):
            orch.summarize_video(
                "transcript",
                override_provider="local_ai",
                progress=lambda *a: None,
                is_canceled=lambda: False,
            )

        with self.assertRaises(TranslationConfigError):
            orch.extract_dialogue_context(segs, override_provider="local_ai")

    def test_orchestrator_does_not_fallback_to_google_when_missing_or_error(self):
        orch = TranslationOrchestrator()
        segs = [{"start": 0, "end": 1, "text": "你好"}]

        # Missing resources (is_configured == False)
        unconfigured = MagicMock(spec=LocalAITranslationProvider)
        unconfigured.is_configured.return_value = False
        with (
            patch.object(orch, "_resolve_ai_provider", return_value=("local_ai", unconfigured)),
            patch.object(orch.google_web, "translate_batch") as mock_google,
            patch("app.services.local_translate_resources.local_ai_status", return_value={"summary": "Missing model"}),
        ):
            res = orch.translate_segments(segments=segs, override_provider="local_ai")
        self.assertFalse(res.success)
        self.assertEqual(res.primary_provider, "local_ai")
        mock_google.assert_not_called()

        # Provider runtime error
        failing = MagicMock(spec=LocalAITranslationProvider)
        failing.provider_id = "local_ai"
        failing.model_name = "Index-Translate-2B (Q6_K)"
        failing.supports_context_updates = False
        failing.is_configured.return_value = True
        failing.effective_slots.return_value = 1
        failing.polish_batch.side_effect = TranslationProviderError("llama-server crashed")
        with (
            patch.object(orch, "_resolve_ai_provider", return_value=("local_ai", failing)),
            patch.object(orch.google_web, "translate_batch") as mock_google,
        ):
            res_err = orch.translate_segments(segments=segs, override_provider="local_ai")
        self.assertFalse(res_err.success)
        self.assertEqual(res_err.primary_provider, "local_ai")
        self.assertIn("llama-server crashed", res_err.errors[0])
        mock_google.assert_not_called()

    def test_batch_cache_settings_and_plan_signature_include_local_ai_keys(self):
        with patch.dict(
            os.environ,
            {
                "CAPCAP_LOCAL_AI_MODEL_VARIANT": "q8_0",
                "CAPCAP_LOCAL_AI_DEVICE": "gpu",
                "CAPCAP_LOCAL_AI_BATCH_SIZE": "16",
            },
        ):
            env = translation_settings()["environment"]
            self.assertEqual(env["CAPCAP_LOCAL_AI_MODEL_VARIANT"], "q8_0")
            self.assertEqual(env["CAPCAP_LOCAL_AI_DEVICE"], "gpu")
            sig_16 = TranslationBatchCache._plan_signature(16)

        with patch.dict(os.environ, {"CAPCAP_LOCAL_AI_BATCH_SIZE": "32"}):
            sig_32 = TranslationBatchCache._plan_signature(16)

        self.assertNotEqual(sig_16, sig_32)

    def test_processing_queue_env_keys_include_all_local_ai_keys(self):
        for key in (
            "CAPCAP_LOCAL_AI_MODEL_VARIANT",
            "CAPCAP_LOCAL_AI_DEVICE",
            "CAPCAP_LOCAL_AI_BATCH_SIZE",
            "CAPCAP_LOCAL_AI_SLOTS",
        ):
            self.assertIn(key, processing_queue.ENV_KEYS)

    def test_finish_session_unloads_local_ai(self):
        provider = LocalAITranslationProvider()
        with patch.object(local_ai, "unload_local_ai") as mock_unload:
            provider.finish_session()
        mock_unload.assert_called_once_with()

    def test_orchestrator_unloads_local_ai_once_after_multibatch_success(self):
        orch = TranslationOrchestrator()
        provider = LocalAITranslationProvider()
        segments = [{"start": i, "end": i + 1, "text": f"句{i}"} for i in range(12)]
        unload_counts_during_batches = []

        with (
            patch.dict(os.environ, {"CAPCAP_LOCAL_AI_BATCH_SIZE": "5"}),
            patch.object(orch, "_resolve_ai_provider", return_value=("local_ai", provider)),
            patch.object(provider, "is_configured", return_value=True),
            patch.object(provider, "effective_slots", return_value=1),
            patch.object(provider, "finish_session", wraps=provider.finish_session) as mock_finish,
            patch.object(local_ai, "unload_local_ai") as mock_unload,
        ):
            def fake_polish(**kw):
                unload_counts_during_batches.append(mock_unload.call_count)
                return [f"vi:{t}" for t in kw["source_texts"]], [], "local_ai"

            with patch.object(provider, "polish_batch", side_effect=fake_polish):
                result = orch.translate_segments(
                    segments=segments,
                    src_lang="zh-Hans",
                    target_lang="vi",
                    override_provider="local_ai",
                )

        self.assertTrue(result.success)
        self.assertEqual(unload_counts_during_batches, [0, 0, 0])
        mock_finish.assert_called_once_with()
        mock_unload.assert_called_once_with()

    def test_orchestrator_unloads_local_ai_on_batch_failure(self):
        orch = TranslationOrchestrator()
        provider = LocalAITranslationProvider()
        segments = [{"start": i, "end": i + 1, "text": f"句{i}"} for i in range(7)]
        unload_counts_during_batches = []

        with (
            patch.dict(os.environ, {"CAPCAP_LOCAL_AI_BATCH_SIZE": "5"}),
            patch.object(orch, "_resolve_ai_provider", return_value=("local_ai", provider)),
            patch.object(provider, "is_configured", return_value=True),
            patch.object(provider, "effective_slots", return_value=1),
            patch.object(provider, "finish_session", wraps=provider.finish_session) as mock_finish,
            patch.object(local_ai, "unload_local_ai") as mock_unload,
        ):
            def fake_polish(**kw):
                unload_counts_during_batches.append(mock_unload.call_count)
                if len(unload_counts_during_batches) == 2:
                    raise TranslationProviderError("llama-server crashed")
                return [f"vi:{t}" for t in kw["source_texts"]], [], "local_ai"

            with patch.object(provider, "polish_batch", side_effect=fake_polish):
                result = orch.translate_segments(
                    segments=segments,
                    src_lang="zh-Hans",
                    target_lang="vi",
                    override_provider="local_ai",
                )

        self.assertFalse(result.success)
        self.assertEqual(result.primary_provider, "local_ai")
        self.assertIn("llama-server crashed", result.errors[0])
        self.assertEqual(unload_counts_during_batches, [0, 0])
        mock_finish.assert_called_once_with()
        mock_unload.assert_called_once_with()


def test_build_inst_trans_prompt_autoloads_and_sanitizes_active_preset(monkeypatch):
    monkeypatch.setenv("CAPCAP_TRANSLATION_PRESET_ID", "zh_short_drama")
    prompt = _build_inst_trans_prompt(
        source_texts=["你等着"],
        source_speakers=["SPEAKER_00"],
        src_lang="zh-Hans",
        target_lang="vi",
        custom_system_prompt="",
    )
    assert "### Short Drama & Fast-Paced Rules:" in prompt
    assert "Mandatory Expressive Address Forms" in prompt
    assert "Format: N. translated text" not in prompt
    assert "Never merge, omit, reorder, or split cue numbers." not in prompt
    assert "Do NOT think, explain, or comment." not in prompt
    assert "{{context_guidance}}" not in prompt
    assert "{{style_clause}}" not in prompt


def test_build_inst_trans_prompt_custom_system_prompt_overrides_preset(monkeypatch):
    monkeypatch.setenv("CAPCAP_TRANSLATION_PRESET_ID", "zh_short_drama")
    prompt = _build_inst_trans_prompt(
        source_texts=["你好"],
        source_speakers=None,
        src_lang="zh-Hans",
        target_lang="vi",
        custom_system_prompt="Custom concise documentary tone.",
    )
    assert "Custom concise documentary tone." in prompt
    assert "### Short Drama & Fast-Paced Rules:" not in prompt
    assert "Mandatory Expressive Address Forms" not in prompt


def test_build_inst_trans_prompt_orders_style_and_context_after_preset(monkeypatch):
    monkeypatch.setenv("CAPCAP_TRANSLATION_PRESET_ID", "zh_short_drama")
    style = "Use crisp casual phrasing."
    context = "[SPEAKER_00] Lan — Nữ. Tự xưng 'tôi', gọi SPEAKER_01 là 'anh'."
    prompt = _build_inst_trans_prompt(
        source_texts=["别闹了"],
        source_speakers=["SPEAKER_00"],
        src_lang="zh-Hans",
        target_lang="vi",
        style_instruction=style,
        custom_system_prompt="",
        context_guidance=context,
    )
    preset_idx = prompt.index("### Short Drama & Fast-Paced Rules:")
    style_idx = prompt.index(style)
    context_idx = prompt.index(context)
    assert preset_idx < style_idx < context_idx


class TranslationFallbackPolicyTest(unittest.TestCase):
    def _make_segments(self):
        return [
            {"start": 0, "end": 1, "text": "src 0"},
            {"start": 1, "end": 2, "text": "src 1"},
            {"start": 2, "end": 3, "text": "src 2"},
            {"start": 3, "end": 4, "text": "src 3"},
        ]

    def _make_two_batch_provider(self, provider_type: str):
        provider = MagicMock(spec=LocalAITranslationProvider) if provider_type == "local_ai" else MagicMock()
        provider.provider_id = provider_type
        provider.display_name = provider_type
        provider.model_name = "mock-model"
        provider.supports_context_updates = False
        provider.is_configured.return_value = True
        provider.effective_slots.return_value = 1
        call_count = {"n": 0}

        def fake_polish(**kw):
            call_count["n"] += 1
            if call_count["n"] == 1:
                return [f"ai:{t}" for t in kw["source_texts"]], [], provider_type
            raise TranslationProviderError("server crashed")

        provider.polish_batch.side_effect = fake_polish
        return provider

    def _fake_fallback_result(self, provider_name: str):
        def _run(*, segments, source_texts, warnings, **_kw):
            segs = clone_with_texts(
                segments,
                [f"{provider_name}:{t}" for t in source_texts],
                provider=provider_name,
                polished=False,
            )
            return TranslationResult(
                success=True,
                segments=segs,
                warnings=warnings,
                stage="translation",
                primary_provider=provider_name,
                used_fallback=True,
            )
        return _run

    def _run_two_batch_failure(self, provider_type: str, fallback_policy: str):
        orch = TranslationOrchestrator()
        segs = self._make_segments()
        provider = self._make_two_batch_provider(provider_type)
        batches = [
            (["src 0", "src 1"], None, 2048, None),
            (["src 2", "src 3"], None, 2048, None),
        ]
        env = {
            "CAPCAP_TRANSLATION_FALLBACK": fallback_policy,
            "CAPCAP_AUTO_TRANSLATION_CONTEXT": "0",
            "CAPCAP_TRANSLATION_PARALLEL_BATCHES": "0",
        }
        with (
            patch.dict(os.environ, env, clear=False),
            patch.object(orch, "_resolve_ai_provider", return_value=(provider_type, provider)),
            patch.object(orch, "_build_ai_batches", return_value=(batches, False)),
            patch.object(
                orch,
                "_run_google_translate",
                side_effect=self._fake_fallback_result("google-web"),
            ) as mock_google,
            patch.object(
                orch,
                "_run_bing_translate",
                side_effect=self._fake_fallback_result("bing-web"),
            ) as mock_bing,
        ):
            result = orch.translate_segments(
                segments=segs,
                src_lang="zh-Hans",
                target_lang="vi",
                override_provider=provider_type,
            )
        return result, mock_google, mock_bing

    def test_resolve_fallback_policy_defaults_when_env_unset(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CAPCAP_TRANSLATION_FALLBACK", None)
            self.assertEqual(TranslationOrchestrator._resolve_fallback_policy("local_ai"), "stop")
            self.assertEqual(TranslationOrchestrator._resolve_fallback_policy("openai"), "google")
            self.assertEqual(TranslationOrchestrator._resolve_fallback_policy("ollama"), "google")
            self.assertEqual(TranslationOrchestrator._resolve_fallback_policy("supporter_ai"), "stop")

    def test_resolve_fallback_policy_explicit_env(self):
        for policy in ("google", "bing", "keep_original", "stop"):
            with self.subTest(policy=policy):
                with patch.dict(os.environ, {"CAPCAP_TRANSLATION_FALLBACK": policy}, clear=False):
                    self.assertEqual(TranslationOrchestrator._resolve_fallback_policy("local_ai"), policy)
                    self.assertEqual(TranslationOrchestrator._resolve_fallback_policy("openai"), policy)
                    self.assertEqual(TranslationOrchestrator._resolve_fallback_policy("supporter_ai"), "stop")

    def test_translate_segments_fallback_google_keeps_batch_1(self):
        for provider_type in ("local_ai", "openai"):
            with self.subTest(provider_type=provider_type):
                result, mock_google, mock_bing = self._run_two_batch_failure(provider_type, "google")
                self.assertTrue(result.success)
                self.assertTrue(result.used_fallback)
                self.assertEqual(
                    [s["text"] for s in result.segments],
                    ["ai:src 0", "ai:src 1", "google-web:src 2", "google-web:src 3"],
                )
                mock_google.assert_called_once()
                self.assertEqual(mock_google.call_args.kwargs["source_texts"], ["src 2", "src 3"])
                mock_bing.assert_not_called()

    def test_translate_segments_fallback_bing_keeps_batch_1(self):
        result, mock_google, mock_bing = self._run_two_batch_failure("local_ai", "bing")
        self.assertTrue(result.success)
        self.assertTrue(result.used_fallback)
        self.assertEqual(
            [s["text"] for s in result.segments],
            ["ai:src 0", "ai:src 1", "bing-web:src 2", "bing-web:src 3"],
        )
        mock_bing.assert_called_once()
        self.assertEqual(mock_bing.call_args.kwargs["source_texts"], ["src 2", "src 3"])
        mock_google.assert_not_called()

    def test_translate_segments_fallback_keep_original_keeps_batch_1_without_web_calls(self):
        result, mock_google, mock_bing = self._run_two_batch_failure("local_ai", "keep_original")
        self.assertTrue(result.success)
        self.assertTrue(result.used_fallback)
        self.assertEqual(
            [s["text"] for s in result.segments],
            ["ai:src 0", "ai:src 1", "src 2", "src 3"],
        )
        self.assertEqual(result.segments[2]["provider"], "original")
        self.assertFalse(result.segments[2]["polished"])
        self.assertEqual(result.segments[3]["provider"], "original")
        self.assertFalse(result.segments[3]["polished"])
        mock_google.assert_not_called()
        mock_bing.assert_not_called()

    def test_translate_segments_fallback_stop_returns_error(self):
        for provider_type in ("local_ai", "openai"):
            with self.subTest(provider_type=provider_type):
                result, mock_google, mock_bing = self._run_two_batch_failure(provider_type, "stop")
                self.assertFalse(result.success)
                self.assertTrue(result.errors)
                self.assertTrue(result.errors[0].strip())
                mock_google.assert_not_called()
                mock_bing.assert_not_called()

    def test_unconfigured_local_ai_always_stops_even_with_google_fallback(self):
        orch = TranslationOrchestrator()
        segs = [{"start": 0, "end": 1, "text": "你好"}]
        unconfigured = MagicMock(spec=LocalAITranslationProvider)
        unconfigured.is_configured.return_value = False
        with (
            patch.dict(os.environ, {"CAPCAP_TRANSLATION_FALLBACK": "google"}, clear=False),
            patch.object(orch, "_resolve_ai_provider", return_value=("local_ai", unconfigured)),
            patch.object(orch, "_run_google_translate") as mock_google,
            patch.object(orch, "_run_bing_translate") as mock_bing,
            patch("services.local_translate_resources.local_ai_status", return_value={"summary": "Missing model"}),
            patch("app.services.local_translate_resources.local_ai_status", return_value={"summary": "Missing model"}),
        ):
            result = orch.translate_segments(segments=segs, override_provider="local_ai")
        self.assertFalse(result.success)
        self.assertEqual(result.primary_provider, "local_ai")
        self.assertIn("Missing model", result.errors[0])
        mock_google.assert_not_called()
        mock_bing.assert_not_called()

    def test_processing_queue_env_keys_contains_translation_fallback(self):
        self.assertIn("CAPCAP_TRANSLATION_FALLBACK", processing_queue.ENV_KEYS)


if __name__ == "__main__":
    unittest.main()

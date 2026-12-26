"""Unit tests for pinned Local AI translation resources (no network or real binaries)."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
for directory in (ROOT, ROOT / "app"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))

from services import local_translate_resources as resources
from services.resource_download_service import ResourceDownloadService


def _write_file(path: Path, data: bytes) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _write_pe(path: Path, extra: bytes = b"\x00" * 16) -> Path:
    return _write_file(path, b"MZ" + extra)


def _write_receipt(runtime_dir: Path, version: str = resources.RUNTIME_VERSION, backend: str = "cpu") -> Path:
    runtime_dir.mkdir(parents=True, exist_ok=True)
    receipt_path = runtime_dir / "capcap-runtime.json"
    receipt_path.write_text(json.dumps({"version": version, "backend": backend}), encoding="utf-8")
    return receipt_path


def _write_shared_cuda(ws: Path, folder_name: str = "cuda12_fw", dlls: tuple[str, ...] = resources.CUDA_LIBRARIES) -> Path:
    cuda_dir = ws / "bin" / folder_name
    for dll in dlls:
        _write_file(cuda_dir / dll, b"MZcuda")
    return cuda_dir


def _install_runtime(
    ws: Path,
    resource_id: str,
    *,
    version: str = resources.RUNTIME_VERSION,
    include_receipt: bool = True,
    pe_bytes: bytes = b"MZruntime",
    backend_dll: bool = True,
    local_cuda_dlls: bool = False,
    legacy: bool = False,
) -> Path:
    if legacy:
        server = resources._legacy_cuda_server(ws)
    else:
        server = resources._target(ws, resource_id)
    _write_file(server, pe_bytes)
    if include_receipt:
        backend = "cuda" if legacy else resources._backend(resource_id)
        _write_receipt(server.parent, version=version, backend=backend)
    else:
        receipt_path = server.parent / "capcap-runtime.json"
        if receipt_path.exists():
            receipt_path.unlink()
    if backend_dll:
        if resource_id == resources.CUDA_ID or legacy:
            _write_file(server.parent / "ggml-cuda.dll", b"MZggmlcuda")
        elif resource_id == resources.VULKAN_ID:
            _write_file(server.parent / "ggml-vulkan.dll", b"MZggmlvk")
    if local_cuda_dlls:
        for dll in resources.CUDA_LIBRARIES:
            _write_file(server.parent / dll, b"MZdll")
    return server


def _make_fake_stat_for_sizes(size_map: dict[Path, int]):
    real_stat = Path.stat
    resolved_map = {os.path.normcase(os.path.abspath(os.fspath(p))): sz for p, sz in size_map.items()}

    def fake_stat(self: Path, *args, **kwargs):
        st = real_stat(self, *args, **kwargs)
        key = os.path.normcase(os.path.abspath(os.fspath(self)))
        if key in resolved_map:
            return os.stat_result(
                (st.st_mode, st.st_ino, st.st_dev, st.st_nlink, st.st_uid, st.st_gid,
                 resolved_map[key], st.st_atime, st.st_mtime, st.st_ctime)
            )
        return st

    return fake_stat


def _write_zip(zip_path: Path, members: dict[str, bytes]) -> Path:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return zip_path


def _make_download_service(ws: Path, fake_download) -> ResourceDownloadService:
    svc = ResourceDownloadService(str(ws))
    svc._download_file = MagicMock(side_effect=fake_download)
    return svc


class LocalTranslateResourcesEntriesTest(unittest.TestCase):
    def test_entries_returns_all_six_items_with_expected_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            items = resources.entries(ws)
            self.assertEqual(len(items), 6)
            by_id = {item["id"]: item for item in items}
            self.assertEqual(set(by_id.keys()), set(resources.IDS))

            for item in items:
                self.assertEqual(item["kind"], "local_translate")
                self.assertEqual(item["status"], "missing")
                self.assertTrue(item["auto_download_supported"])
                self.assertTrue(item["download_url"].startswith("https://"))

            # Verify the 3 GGUF models
            for variant, spec in resources.MODELS.items():
                entry = by_id[spec["id"]]
                self.assertEqual(entry["expected_filename"], spec["filename"])
                self.assertEqual(entry["download_url"], resources.MODEL_REPO_BASE + spec["filename"])
                self.assertEqual(Path(entry["target_dir"]), ws / "models" / "index_translate")
                self.assertGreater(spec["size"], 1_000_000_000)

            self.assertEqual(resources.MODELS["q6_k"]["size"], 1606323712)
            self.assertEqual(resources.MODELS["q8_0"]["size"], 2076674560)
            self.assertEqual(resources.MODELS["q4_k_m"]["size"], 1312164352)

            # Verify the 3 runtimes
            for rid, rspec in resources._RUNTIMES.items():
                entry = by_id[rid]
                self.assertEqual(entry["expected_filename"], "llama-server.exe")
                self.assertEqual(entry["download_url"], resources.RUNTIME_RELEASE_BASE + rspec["zip"])
                self.assertEqual(Path(entry["target_dir"]), ws / "bin" / "llama_cpp" / rspec["backend"])


class LocalTranslateResourcesInstalledTest(unittest.TestCase):
    def test_model_installed_checks_gguf_magic_and_exact_size(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            spec = resources.MODELS["q6_k"]
            target = resources._target(ws, spec["id"])
            self.assertFalse(resources.installed(ws, spec["id"]))

            # Wrong magic with exact size -> False
            _write_file(target, b"BAD!" + b"\x00" * 16)
            with patch.object(Path, "stat", _make_fake_stat_for_sizes({target: spec["size"]})):
                self.assertFalse(resources.installed(ws, spec["id"]))

            # Correct magic with wrong size -> False
            _write_file(target, b"GGUF" + b"\x00" * 16)
            with patch.object(Path, "stat", _make_fake_stat_for_sizes({target: spec["size"] - 1})):
                self.assertFalse(resources.installed(ws, spec["id"]))

            # Correct magic with exact size -> True
            with patch.object(Path, "stat", _make_fake_stat_for_sizes({target: spec["size"]})):
                self.assertTrue(resources.installed(ws, spec["id"]))

    def test_runtime_installed_checks_pe_header_and_receipt_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            # Missing binary
            self.assertFalse(resources.installed(ws, resources.CPU_ID))

            # Wrong header
            _install_runtime(ws, resources.CPU_ID, pe_bytes=b"XXnotpe")
            self.assertFalse(resources.installed(ws, resources.CPU_ID))

            # Missing receipt
            _install_runtime(ws, resources.CPU_ID, include_receipt=False)
            self.assertFalse(resources.installed(ws, resources.CPU_ID))

            # Wrong receipt version
            _install_runtime(ws, resources.CPU_ID, version="b00001")
            self.assertFalse(resources.installed(ws, resources.CPU_ID))

            # Valid PE + matching receipt
            _install_runtime(ws, resources.CPU_ID, version=resources.RUNTIME_VERSION)
            self.assertTrue(resources.installed(ws, resources.CPU_ID))

    def test_cuda_installed_checks_ggml_cuda_and_shared_cuda12_fw(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            # Missing ggml-cuda.dll even with shared cuda12_fw
            _write_shared_cuda(ws)
            _install_runtime(ws, resources.CUDA_ID, backend_dll=False)
            self.assertFalse(resources.installed(ws, resources.CUDA_ID))

            # With ggml-cuda.dll + complete shared cuda12_fw -> True
            _install_runtime(ws, resources.CUDA_ID, backend_dll=True)
            self.assertTrue(resources.installed(ws, resources.CUDA_ID))

            # Incomplete shared cuda12_fw and no local DLLs -> False
            (ws / "bin" / "cuda12_fw" / "cublas64_12.dll").unlink()
            self.assertFalse(resources.installed(ws, resources.CUDA_ID))

            # Local DLLs in runtime dir make CUDA valid without shared cuda12_fw
            _install_runtime(ws, resources.CUDA_ID, backend_dll=True, local_cuda_dlls=True)
            self.assertTrue(resources.installed(ws, resources.CUDA_ID))

    def test_vulkan_installed_checks_ggml_vulkan_dll(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _install_runtime(ws, resources.VULKAN_ID, backend_dll=False)
            self.assertFalse(resources.installed(ws, resources.VULKAN_ID))

            _install_runtime(ws, resources.VULKAN_ID, backend_dll=True)
            self.assertTrue(resources.installed(ws, resources.VULKAN_ID))

    def test_legacy_cuda_server_fallback_without_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _write_shared_cuda(ws)
            _install_runtime(ws, resources.CUDA_ID, include_receipt=False, legacy=True)
            self.assertTrue(resources.installed(ws, resources.CUDA_ID))

            # Missing ggml-cuda.dll invalidates legacy fallback too
            legacy_server = resources._legacy_cuda_server(ws)
            (legacy_server.parent / "ggml-cuda.dll").unlink()
            self.assertFalse(resources.installed(ws, resources.CUDA_ID))

    def test_unknown_resource_id_is_not_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(resources.installed(Path(tmp), "translate:unknown"))


class LocalTranslateResourcesDownloadTest(unittest.TestCase):
    def test_unsupported_resource_raises_value_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc = _make_download_service(Path(tmp), lambda *a, **k: None)
            with self.assertRaises(ValueError):
                resources.download(svc, "translate:nonexistent")

    def test_gguf_sha256_mismatch_raises_and_preserves_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            payload = b"GGUF" + b"test-model-bytes"
            bad_payload = b"GGUF" + b"corrupted!-bytes"
            target = resources._target(ws, resources.MODEL_Q4_ID)
            _write_file(target, b"OLD-TARGET")

            patched_models = {
                **resources.MODELS,
                "q4_k_m": {
                    **resources.MODELS["q4_k_m"],
                    "size": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                },
            }
            patched_by_id = {spec["id"]: spec for spec in patched_models.values()}

            def fake_dl(url, dest, progress_cb=None, label=""):
                Path(dest).write_bytes(bad_payload)

            svc = _make_download_service(ws, fake_dl)
            with (
                patch.object(resources, "MODELS", patched_models),
                patch.object(resources, "_MODEL_BY_ID", patched_by_id),
                patch.object(resources, "_unload_local_ai"),
            ):
                with self.assertRaisesRegex(RuntimeError, "checksum mismatch"):
                    resources.download(svc, resources.MODEL_Q4_ID)

            self.assertEqual(target.read_bytes(), b"OLD-TARGET")

    def test_gguf_valid_download_replaces_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            payload = b"GGUF" + b"valid-model-data"
            target = resources._target(ws, resources.MODEL_Q4_ID)

            patched_models = {
                **resources.MODELS,
                "q4_k_m": {
                    **resources.MODELS["q4_k_m"],
                    "size": len(payload),
                    "sha256": hashlib.sha256(payload).hexdigest(),
                },
            }
            patched_by_id = {spec["id"]: spec for spec in patched_models.values()}

            def fake_dl(url, dest, progress_cb=None, label=""):
                Path(dest).write_bytes(payload)

            svc = _make_download_service(ws, fake_dl)
            progress = []
            with (
                patch.object(resources, "MODELS", patched_models),
                patch.object(resources, "_MODEL_BY_ID", patched_by_id),
                patch.object(resources, "_unload_local_ai"),
            ):
                resources.download(svc, resources.MODEL_Q4_ID, progress_cb=lambda p, m: progress.append((p, m)))

            self.assertEqual(target.read_bytes(), payload)
            self.assertEqual(progress[-1][0], 100)

    def test_zip_slip_entry_raises_and_does_not_extract_outside(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            escaped = ws / "bin" / "evil.dll"

            def fake_dl(url, dest, progress_cb=None, label=""):
                _write_zip(
                    Path(dest),
                    {
                        "../evil.dll": b"MZevil",
                        "llama-server.exe": b"MZserver",
                    },
                )

            svc = _make_download_service(ws, fake_dl)
            with patch.object(resources, "_unload_local_ai"):
                with self.assertRaisesRegex(RuntimeError, "Unsafe llama.cpp archive entry"):
                    resources.download(svc, resources.CPU_ID)

            self.assertFalse(escaped.exists())
            self.assertFalse((ws / "evil.dll").exists())
            self.assertFalse((ws / "bin" / "llama_cpp" / "evil.dll").exists())
            self.assertFalse((ws / "bin" / "llama_cpp" / "cpu" / "llama-server.exe").exists())

    def test_atomic_replacement_fresh_install_and_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            cpu_dir = ws / "bin" / "llama_cpp" / "cpu"
            self.assertFalse(cpu_dir.exists())

            # Fresh install (target dir did not exist)
            def fake_dl_v1(url, dest, progress_cb=None, label=""):
                _write_zip(
                    Path(dest),
                    {
                        "wrapper/llama-server.exe": b"MZv1",
                        "wrapper/extra-v1.txt": b"old",
                    },
                )

            svc1 = _make_download_service(ws, fake_dl_v1)
            with patch.object(resources, "_unload_local_ai"):
                resources.download(svc1, resources.CPU_ID)

            self.assertTrue(resources.installed(ws, resources.CPU_ID))
            self.assertEqual((cpu_dir / "llama-server.exe").read_bytes(), b"MZv1")
            self.assertTrue((cpu_dir / "extra-v1.txt").is_file())
            receipt = json.loads((cpu_dir / "capcap-runtime.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt, {"version": resources.RUNTIME_VERSION, "backend": "cpu"})

            # Overwrite install (target dir existed)
            def fake_dl_v2(url, dest, progress_cb=None, label=""):
                _write_zip(
                    Path(dest),
                    {
                        "llama-server.exe": b"MZv2",
                        "extra-v2.txt": b"new",
                    },
                )

            svc2 = _make_download_service(ws, fake_dl_v2)
            with patch.object(resources, "_unload_local_ai"):
                resources.download(svc2, resources.CPU_ID)

            self.assertTrue(resources.installed(ws, resources.CPU_ID))
            self.assertEqual((cpu_dir / "llama-server.exe").read_bytes(), b"MZv2")
            self.assertFalse((cpu_dir / "extra-v1.txt").exists())
            self.assertTrue((cpu_dir / "extra-v2.txt").is_file())

    def test_cuda_download_skips_cudart_when_shared_cuda12_fw_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _write_shared_cuda(ws)
            urls = []

            def fake_dl(url, dest, progress_cb=None, label=""):
                urls.append(url)
                _write_zip(
                    Path(dest),
                    {
                        "llama-server.exe": b"MZcuda-server",
                        "ggml-cuda.dll": b"MZggml-cuda",
                    },
                )

            svc = _make_download_service(ws, fake_dl)
            with patch.object(resources, "_unload_local_ai"):
                resources.download(svc, resources.CUDA_ID)

            self.assertEqual(len(urls), 1)
            self.assertIn(resources._RUNTIMES[resources.CUDA_ID]["zip"], urls[0])
            self.assertNotIn("cudart-llama-bin-win-cuda-12.4-x64.zip", urls[0])
            self.assertTrue(resources.installed(ws, resources.CUDA_ID))

    def test_cuda_download_fetches_both_zips_when_shared_cuda12_fw_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            urls = []

            def fake_dl(url, dest, progress_cb=None, label=""):
                urls.append(url)
                if "cudart-llama-bin-win-cuda-12.4-x64.zip" in url:
                    members = {dll: b"MZdll" for dll in resources.CUDA_LIBRARIES}
                else:
                    members = {
                        "llama-server.exe": b"MZcuda-server",
                        "ggml-cuda.dll": b"MZggml-cuda",
                    }
                _write_zip(Path(dest), members)

            svc = _make_download_service(ws, fake_dl)
            with patch.object(resources, "_unload_local_ai"):
                resources.download(svc, resources.CUDA_ID)

            self.assertEqual(len(urls), 2)
            self.assertTrue(urls[0].endswith(resources._RUNTIMES[resources.CUDA_ID]["zip"]))
            self.assertTrue(urls[1].endswith("cudart-llama-bin-win-cuda-12.4-x64.zip"))
            self.assertTrue(resources.installed(ws, resources.CUDA_ID))
            cuda_dir = ws / "bin" / "llama_cpp" / "cuda"
            for dll in resources.CUDA_LIBRARIES:
                self.assertTrue((cuda_dir / dll).is_file())


class LocalTranslateResourcesResolveTest(unittest.TestCase):
    def test_resolve_model_path_priority_explicit_and_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            q4 = _write_file(resources._target(ws, resources.MODEL_Q4_ID), b"GGUFq4")
            q6 = _write_file(resources._target(ws, resources.MODEL_Q6_ID), b"GGUFq6")
            q8 = _write_file(resources._target(ws, resources.MODEL_Q8_ID), b"GGUFq8")
            size_map = {
                q4: resources.MODELS["q4_k_m"]["size"],
                q6: resources.MODELS["q6_k"]["size"],
                q8: resources.MODELS["q8_0"]["size"],
            }

            with patch.object(Path, "stat", _make_fake_stat_for_sizes(size_map)), patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CAPCAP_LOCAL_AI_MODEL_PATH", None)
                # All 3 present -> picks q8_0
                self.assertEqual(resources.resolve_model_path(ws, "auto"), ("q8_0", q8))
                # Explicit variant honored
                self.assertEqual(resources.resolve_model_path(ws, "q4_k_m"), ("q4_k_m", q4))
                self.assertEqual(resources.resolve_model_path(ws, "q6_k"), ("q6_k", q6))

                # Remove q8_0 -> picks q6_k
                q8.unlink()
                self.assertEqual(resources.resolve_model_path(ws, "auto"), ("q6_k", q6))
                self.assertEqual(resources.resolve_model_path(ws, "q8_0"), (None, None))

                # Remove q6_k -> picks q4_k_m
                q6.unlink()
                self.assertEqual(resources.resolve_model_path(ws, "auto"), ("q4_k_m", q4))

                # Unknown variant
                self.assertEqual(resources.resolve_model_path(ws, "unknown"), (None, None))

            # Explicit override env var wins (magic check only, no exact size required)
            override = _write_file(ws / "custom" / "MyModel.Q6_K.gguf", b"GGUFcustom")
            with patch.dict(os.environ, {"CAPCAP_LOCAL_AI_MODEL_PATH": str(override)}):
                self.assertEqual(resources.resolve_model_path(ws, "q4_k_m"), ("q6_k", override))

            # Invalid override (missing GGUF magic) is ignored
            bad_override = _write_file(ws / "custom" / "bad.gguf", b"NOPE")
            with (
                patch.dict(os.environ, {"CAPCAP_LOCAL_AI_MODEL_PATH": str(bad_override)}),
                patch.object(Path, "stat", _make_fake_stat_for_sizes({q4: resources.MODELS["q4_k_m"]["size"]})),
            ):
                self.assertEqual(resources.resolve_model_path(ws, "auto"), ("q4_k_m", q4))

    def test_resolve_runtime_auto_gpu_cpu_and_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            _write_shared_cuda(ws)
            cpu_exe = _install_runtime(ws, resources.CPU_ID)

            with patch.dict(os.environ, {"CAPCAP_DEVICE": ""}, clear=False):
                os.environ.pop("CAPCAP_LLAMA_SERVER", None)
                # Only CPU installed -> gpu NEVER falls back to CPU
                self.assertEqual(resources.resolve_runtime(ws, "gpu"), (None, None, None))
                self.assertEqual(resources.resolve_runtime(ws, "auto"), ("cpu", cpu_exe, None))
                self.assertEqual(resources.resolve_runtime(ws, "cpu"), ("cpu", cpu_exe, None))

                # Add Vulkan -> auto prefers Vulkan over CPU; gpu returns Vulkan
                vk_exe = _install_runtime(ws, resources.VULKAN_ID)
                self.assertEqual(resources.resolve_runtime(ws, "auto"), ("vulkan", vk_exe, None))
                self.assertEqual(resources.resolve_runtime(ws, "gpu"), ("vulkan", vk_exe, None))
                self.assertEqual(resources.resolve_runtime(ws, "cpu"), ("cpu", cpu_exe, None))

                # Add CUDA -> auto & gpu prefer CUDA
                cuda_exe = _install_runtime(ws, resources.CUDA_ID)
                expected_cuda_dir = (ws / "bin" / "cuda12_fw").resolve()
                self.assertEqual(resources.resolve_runtime(ws, "auto"), ("cuda", cuda_exe, expected_cuda_dir))
                self.assertEqual(resources.resolve_runtime(ws, "gpu"), ("cuda", cuda_exe, expected_cuda_dir))

            # CAPCAP_DEVICE=cpu prioritizes CPU runtime under auto
            with patch.dict(os.environ, {"CAPCAP_DEVICE": "cpu"}, clear=False):
                os.environ.pop("CAPCAP_LLAMA_SERVER", None)
                self.assertEqual(resources.resolve_runtime(ws, "auto"), ("cpu", cpu_exe, None))

            # device="cpu" falls back to vulkan/cuda binary with backend="cpu" and cuda_dir=None
            cpu_exe.unlink()
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CAPCAP_LLAMA_SERVER", None)
                self.assertEqual(resources.resolve_runtime(ws, "cpu"), ("cpu", vk_exe, None))
            vk_exe.unlink()
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("CAPCAP_LLAMA_SERVER", None)
                self.assertEqual(resources.resolve_runtime(ws, "cpu"), ("cpu", cuda_exe, None))

            # CAPCAP_LLAMA_SERVER override
            override_dir = ws / "override"
            override_exe = _write_pe(override_dir / "llama-server.exe")
            with patch.dict(os.environ, {"CAPCAP_LLAMA_SERVER": str(override_exe)}):
                self.assertEqual(resources.resolve_runtime(ws, "auto"), ("cpu", override_exe, None))
                _write_file(override_dir / "ggml-vulkan.dll", b"MZvk")
                self.assertEqual(resources.resolve_runtime(ws, "auto"), ("vulkan", override_exe, None))
                self.assertEqual(resources.resolve_runtime(ws, "cpu"), ("cpu", override_exe, None))
                _write_file(override_dir / "ggml-cuda.dll", b"MZcuda")
                self.assertEqual(resources.resolve_runtime(ws, "auto"), ("cuda", override_exe, expected_cuda_dir))

    def test_local_ai_status_keys_and_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            expected_keys = {
                "ready",
                "model_variant",
                "model_path",
                "installed_variants",
                "backend",
                "runtime_path",
                "cuda_dir",
                "missing_model",
                "missing_runtime",
                "recommended_runtime_id",
                "summary",
            }
            with patch.object(resources, "_detect_nvidia_gpu", return_value=False):
                status = resources.local_ai_status(ws)
                self.assertEqual(set(status.keys()), expected_keys)
                self.assertFalse(status["ready"])
                self.assertTrue(status["missing_model"])
                self.assertTrue(status["missing_runtime"])
                self.assertEqual(status["recommended_runtime_id"], resources.VULKAN_ID)
                self.assertEqual(status["installed_variants"], [])

            with patch.object(resources, "_detect_nvidia_gpu", return_value=True):
                q6 = _write_file(resources._target(ws, resources.MODEL_Q6_ID), b"GGUFq6")
                with patch.object(Path, "stat", _make_fake_stat_for_sizes({q6: resources.MODELS["q6_k"]["size"]})):
                    status_model_only = resources.local_ai_status(ws)
                    self.assertFalse(status_model_only["ready"])
                    self.assertFalse(status_model_only["missing_model"])
                    self.assertTrue(status_model_only["missing_runtime"])
                    self.assertEqual(status_model_only["model_variant"], "q6_k")
                    self.assertEqual(status_model_only["installed_variants"], ["q6_k"])
                    self.assertEqual(status_model_only["recommended_runtime_id"], resources.CUDA_ID)

                    _install_runtime(ws, resources.CPU_ID)
                    status_ready = resources.local_ai_status(ws)
                    self.assertTrue(status_ready["ready"])
                    self.assertFalse(status_ready["missing_model"])
                    self.assertFalse(status_ready["missing_runtime"])
                    self.assertEqual(status_ready["backend"], "cpu")
                    self.assertIn("Ready:", status_ready["summary"])

                    # GPU requested with only CPU runtime installed -> missing_runtime
                    status_gpu = resources.local_ai_status(ws, device="gpu")
                    self.assertFalse(status_gpu["ready"])
                    self.assertTrue(status_gpu["missing_runtime"])
                    self.assertIn("GPU", status_gpu["summary"])

    def test_resource_download_service_integration(self):
        with tempfile.TemporaryDirectory() as tmp:
            svc = ResourceDownloadService(tmp)
            for rid in resources.IDS:
                self.assertIn(rid, svc._AUTO_DOWNLOAD_IDS)
                self.assertTrue(svc.supports_auto_download(rid))
            listed = {item["id"]: item for item in svc.list_resources()}
            for rid in resources.IDS:
                self.assertIn(rid, listed)
                self.assertEqual(listed[rid]["kind"], "local_translate")
                self.assertTrue(listed[rid]["auto_download_supported"])
                self.assertFalse(svc.is_resource_installed(rid))


if __name__ == "__main__":
    unittest.main()

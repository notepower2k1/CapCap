"""CapCut Online Speech-to-Text (STT) Integration for CapCap."""

from __future__ import annotations

import binascii
import concurrent.futures
from difflib import SequenceMatcher
import hashlib
import json
import math
import os
import platform
import re
import secrets
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

import requests
from .transport import create_capcut_session, get_capcut_backend
from .api import PENDING, SUCCEEDED, checked_json, check_task_failure, request_headers, request_query, task_status
from .stt_common import normalize_language, query_common_stt

from runtime_paths import bin_path, subprocess_hidden_kwargs
try:
    from app.capcut.device import DeviceConfig, DEFAULT_DEVICE
    from app.capcut.signing import (
        aws4_authorization,
        compact_json,
        make_sign_header,
        make_trace_id,
        make_x_ss_stub,
        utc_now_for_vod,
    )
except ImportError:
    from .device import DeviceConfig, DEFAULT_DEVICE
    from .signing import (
        aws4_authorization,
        compact_json,
        make_sign_header,
        make_trace_id,
        make_x_ss_stub,
        utc_now_for_vod,
    )

DIRECT_API_BASE = "https://lv-pc-api-sinfonlinec.ulikecam.com"
VOD_API_HOST = "vod.bytedanceapi.com"
VOD_SPACE = "lv-mac-recognition"
JIANYING_USER_AGENT = "Cronet/TTNetVersion:7a947855 2024-05-06 QuicVersion:4bf243e0 2023-04-17"
REFERENCE_USER_AGENT = "Cronet/TTNetVersion:1d7cc3b1 2025-07-16 QuicVersion:52c2b40d 2025-04-03"


def _get_ffmpeg_path() -> str:
    path = bin_path("ffmpeg", "ffmpeg.exe")
    if path and os.path.exists(path):
        return path
    import shutil
    return shutil.which("ffmpeg") or "ffmpeg"


def _get_ffprobe_path() -> str:
    path = bin_path("ffmpeg", "ffprobe.exe")
    if path and os.path.exists(path):
        return path
    import shutil
    return shutil.which("ffprobe") or "ffprobe"


def _probe_duration_seconds(media_path: str) -> float:
    ffprobe = _get_ffprobe_path()
    try:
        cmd = [
            ffprobe,
            "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(media_path),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", **subprocess_hidden_kwargs())
        val = float(result.stdout.strip())
        if val > 0:
            return val
    except Exception:
        pass
    return 0.0


def _use_common_task(language="auto") -> bool:
    """Route all languages (including zh/auto) through CapCut's common_task ASR flow."""
    normalize_language(language)
    return True


def _build_stt_device(language="auto") -> DeviceConfig:
    if _use_common_task(language):
        values = dict(DEFAULT_DEVICE)
        if get_capcut_backend() == "pc":
            values.update(device_platform="windows", device_type="pc", device_brand="pc", channel="capcutpc_0", os_version=platform.version())
        return _new_worker_identity(DeviceConfig.from_dict(values))
    device = {
        "aid": "3704",
        "app_name": "JianyingPro",
        "appvr": "6.0.1",
        "version_name": "6.0.1",
        "version_code": "6.0.1",
        "channel": "jianyingpro_0",
        "device_platform": "windows",
        "device_type": "Windows",
        "device_brand": "American Megatrends Inc.",
        "os_version": "10.0.26200",
        "device_id": str(secrets.randbelow(10**16)).zfill(16),
        "iid": str(secrets.randbelow(10**16)).zfill(16),
        "tdid": str(secrets.randbelow(10**16)).zfill(16),
        "region": "VN",
        "loc": "VN",
        "lan": "vi-VN",
        "pf": "4",
    }
    return DeviceConfig.from_dict(device)


def _new_worker_identity(base_device: DeviceConfig) -> DeviceConfig:
    values = base_device.to_dict()
    for field in ("device_id", "iid", "tdid"):
        values[field] = str(secrets.randbelow(10**20)).zfill(20)
    return DeviceConfig.from_dict(values)


def _direct_upload_credentials(device: DeviceConfig, session: requests.Session, *, common_task=False) -> dict:
    device_dict = device.to_dict()
    user_agent = JIANYING_USER_AGENT if device_dict["app_name"] == "JianyingPro" else REFERENCE_USER_AGENT
    sign_body = compact_json({"biz": "pc-recognition"})
    query = {
        key: device_dict[key]
        for key in (
            "aid", "app_name", "channel", "device_brand", "device_id",
            "device_platform", "device_type", "iid", "os_version",
            "version_code", "version_name",
        )
    }
    sign_url = f"{DIRECT_API_BASE}/lv/v1/upload_sign?{urlencode(query)}"
    device_time = str(int(time.time()))
    sign_headers = {
        "content-type": "application/json",
        "app-sdk-version": device_dict["appvr"],
        "appvr": device_dict["appvr"],
        "device-time": device_time,
        "lan": device_dict["lan"],
        "loc": device_dict["loc"],
        "pf": device_dict["pf"],
        "sign-ver": "1",
        "tdid": device_dict["tdid"],
        "user-agent": user_agent,
        "x-ss-dp": device_dict["aid"],
        "x-ss-stub": make_x_ss_stub(sign_body),
        "x-tt-trace-id": make_trace_id(),
    }
    sign_headers["sign"] = make_sign_header(
        sign_url,
        device_dict["appvr"],
        device_time,
        device_dict["tdid"],
        device_dict["pf"],
    )
    if common_task:
        sign_body = compact_json({"biz": "cc_pc_text_recognize", "key_version": "v5"})
        sign_url = "https://editor-api-sg.capcutapi.com/lv/v1/upload_sign?" + urlencode(request_query(device_dict, False))
        sign_headers = request_headers(device_dict, sign_url, sign_body)
    resp = session.post(sign_url, headers=sign_headers, data=sign_body.encode("utf-8"), timeout=60)
    data = checked_json(resp, "upload_sign")
    credentials = dict(data.get("data") or {})
    required = ("access_key_id", "secret_access_key", "session_token") + (("domain", "space_name") if common_task else ())
    if any(not credentials.get(key) for key in required):
        raise RuntimeError("CapCut upload_sign did not return temporary credentials")
    return {
        **credentials,
        "domain": credentials["domain"] if common_task else VOD_API_HOST,
        "space_name": credentials["space_name"] if common_task else VOD_SPACE,
    }


def _direct_vod_upload(device: DeviceConfig, session: requests.Session, audio_path: Path, credentials: dict, *, common_task=False) -> str | dict:
    raw = audio_path.read_bytes()
    crc32 = f"{binascii.crc32(raw) & 0xFFFFFFFF:08x}"

    def vod_headers(method: str, url: str, body: bytes):
        amz_date, http_date = utc_now_for_vod()
        authorization = aws4_authorization(
            method,
            url,
            body,
            credentials["access_key_id"],
            credentials["secret_access_key"],
            credentials["session_token"],
            amz_date,
        )
        return {
            "Authorization": authorization,
            "Date": http_date,
            "User-Agent": f"BDFileUpload({int(time.time() * 1000)})",
            "X-Amz-Date": amz_date,
            "X-Amz-Expires": "31536000",
            "X-Amz-Security-Token": credentials["session_token"],
            "accept-encoding": "identity",
        }

    domain, space = credentials.get("domain", VOD_API_HOST), credentials.get("space_name", VOD_SPACE)
    apply_url = f"https://{domain}/top/v1?{urlencode({'Action': 'ApplyUploadInner', 'SpaceName': space, 'UseQuic': 'false', 'Version': '2020-11-19', 'device_platform': 'win'})}"
    apply_resp = session.get(apply_url, headers=vod_headers("GET", apply_url, b""), timeout=60)
    apply_resp.raise_for_status()
    apply_data = apply_resp.json()
    node = apply_data["Result"]["InnerUploadAddress"]["UploadNodes"][0]
    store = node["StoreInfos"][0]
    store_uri = store["StoreUri"]
    upload_auth = store["Auth"]
    upload_host = node["UploadHost"]

    transfer_url = f"https://{upload_host}/upload/v1/{store_uri}?{urlencode({'uploadid': store['UploadID'], 'part_number': '0', 'phase': 'transfer'})}"
    transfer_headers = {
        "Authorization": upload_auth,
        "User-Agent": f"BDFileUpload({int(time.time() * 1000)})",
        "X-Upload-Content-CRC32": crc32,
        "accept-encoding": "identity",
    }
    transfer_resp = session.post(transfer_url, headers=transfer_headers, data=raw, timeout=300)
    transfer_resp.raise_for_status()

    finish_url = f"https://{upload_host}/upload/v1/{store_uri}?{urlencode({'uploadmode': 'part', 'phase': 'finish', 'uploadid': store['UploadID']})}"
    finish_body = f"0:{crc32}".encode("ascii")
    finish_headers = dict(transfer_headers)
    finish_headers.pop("X-Upload-Content-CRC32", None)
    finish_resp = session.post(finish_url, headers=finish_headers, data=finish_body, timeout=60)
    finish_resp.raise_for_status()
    if common_task:
        commit_url = f"https://{domain}/top/v1?" + urlencode({"Action": "CommitUploadInner", "SpaceName": space,
                     "Version": "2020-11-19", "device_platform": "win"})
        body = compact_json({"Functions": [{"Input": {"SnapshotTime": 0.0}, "Name": "Snapshot"}], "SessionKey": node["SessionKey"]}).encode("utf-8")
        commit_resp = session.post(commit_url, headers=vod_headers("POST", commit_url, body), data=body, timeout=120)
        result = checked_json(commit_resp, "STT upload commit")
        rows = (result.get("Result") or {}).get("Results") or []
        if not rows or not rows[0].get("Vid"):
            raise RuntimeError("CapCut STT upload commit: no media VID")
        return {"vid": rows[0]["Vid"], "md5": (rows[0].get("VideoMeta") or {}).get("Md5") or hashlib.md5(raw).hexdigest()}
    return store_uri


def _direct_query(device: DeviceConfig, session: requests.Session, store_uri: str, duration_ms: int, timeout: float | None = None, poll_interval: float = 1.0, *, language="auto") -> list[dict]:
    if timeout is None:
        timeout = min(600.0, max(120.0, duration_ms / 1000.0 * 1.5))
    device_dict = device.to_dict()
    user_agent = JIANYING_USER_AGENT if device_dict["app_name"] == "JianyingPro" else REFERENCE_USER_AGENT
    query = {
        key: device_dict[key]
        for key in (
            "aid", "app_name", "channel", "device_brand", "device_id",
            "device_platform", "iid", "os_version", "version_code", "version_name",
        )
    }
    headers_base = {
        "content-type": "application/json",
        "user-agent": user_agent,
        "accept-encoding": "gzip, deflate",
        "x-ss-dp": device_dict["aid"],
    }

    submit = {
        "adjust_endtime": 200,
        "audio": store_uri,
        "caption_type": 2,
        "client_request_id": str(uuid.uuid4()),
        "max_lines": 1,
        "songs_info": [{"end_time": int(duration_ms), "id": "", "start_time": 0}],
        "words_per_line": 16,
    }
    selected_language = normalize_language(language)
    if selected_language != "auto":
        submit["language"] = selected_language
    submit_text = compact_json(submit)
    submit_headers = dict(headers_base)
    submit_headers["x-ss-stub"] = make_x_ss_stub(submit_text)
    submit_url = f"{DIRECT_API_BASE}/lv/v1/audio_subtitle/submit?{urlencode(query)}"
    submit_resp = session.post(submit_url, headers=submit_headers, data=submit_text.encode("utf-8"), timeout=60)
    submit_data = checked_json(submit_resp, "STT submit")
    query_id = ((submit_data.get("data") or {}).get("id"))
    if not query_id:
        raise RuntimeError(f"CapCut audio_subtitle submit returned no id: ret={submit_data.get('ret')}")

    query_body = {"id": query_id, "pack_options": {"need_attribute": True}}
    query_text = compact_json(query_body)
    query_headers = dict(headers_base)
    query_headers["x-ss-stub"] = make_x_ss_stub(query_text)
    query_url = f"{DIRECT_API_BASE}/lv/v1/audio_subtitle/query?{urlencode(query)}"

    started = time.monotonic()
    polls = 0
    print(f"[CapCut STT] Query started job={query_id} audio_seconds={duration_ms / 1000:.2f} timeout={timeout:.0f}s", flush=True)
    while time.monotonic() - started < timeout:
        remaining = timeout - (time.monotonic() - started)
        if remaining <= 0:
            break
        resp = session.post(query_url, headers=query_headers, data=query_text.encode("utf-8"), timeout=min(60.0, remaining))
        data = checked_json(resp, "STT query")
        polls += 1
        task = data.get("data") or {}
        check_task_failure(task, "STT", query_id)
        utterances = task.get("utterances")
        if utterances is not None and (not isinstance(utterances, list) or any(not isinstance(item, dict) for item in utterances)):
            raise RuntimeError(f"CapCut STT query: malformed utterances (job={query_id})")
        status = task_status(task)
        if status in SUCCEEDED or (utterances and status not in PENDING):
            if utterances is None:
                raise RuntimeError(f"CapCut STT query: completed task missing utterances (job={query_id})")
            print(f"[CapCut STT] Query completed job={query_id} elapsed={time.monotonic() - started:.2f}s polls={polls} utterances={len(utterances)}", flush=True)
            return utterances
        if polls == 1 or polls % 15 == 0:
            payload = data.get("data") or {}
            # Log response structure, not credentials/upload URLs or transcript.
            print(f"[CapCut STT] Query pending job={query_id} elapsed={time.monotonic() - started:.2f}s polls={polls} ret={data.get('ret')} data_keys={sorted(payload)}", flush=True)
        time.sleep(min(poll_interval, max(0.0, timeout - (time.monotonic() - started))))
    raise TimeoutError(f"CapCut STT query timed out after {timeout} seconds (job={query_id}, audio_seconds={duration_ms / 1000:.2f}, polls={polls})")


def _is_transient_stt_error(exc):
    if isinstance(exc, requests.HTTPError):
        response = exc.response
        return response is not None and response.status_code in {408, 429, 500, 502, 503, 504}
    if isinstance(exc, RuntimeError):
        text = str(exc).lower()
        return "ret=3100" in text or "rate limit" in text
    return isinstance(exc, (TimeoutError, requests.Timeout, requests.ConnectionError))


def _recognize_chunk(audio_path, temp_dir, label, device, session, creds, start, duration, *, allow_split=True, language="auto"):
    print(f"[CapCut STT] Chunk start chunk={label} start={start:.2f}s duration={duration:.2f}s", flush=True)
    chunk_file = Path(temp_dir) / f"{label}.mp3"
    _extract_chunk_mp3(audio_path, str(chunk_file), start, duration)
    common_task = _use_common_task(language)
    for attempt in range(1, 3):
        try:
            print(f"[CapCut STT] Uploading chunk={label} attempt={attempt}/2 duration={duration:.2f}s", flush=True)
            store = _direct_vod_upload(device, session, chunk_file, creds, **({"common_task": True} if common_task else {}))
            break
        except Exception as exc:
            response = getattr(exc, "response", None)
            status = response.status_code if response is not None else None
            print(f"[CapCut STT] Upload failed chunk={label} attempt={attempt}/2 error_type={type(exc).__name__} http_status={status}", flush=True)
            if attempt == 2 or not _is_transient_stt_error(exc):
                raise
            print(f"[CapCut STT] Retrying upload chunk={label} in 2s; completed chunks retained.", flush=True)
            time.sleep(2.0)
    try:
        for attempt in range(1, 3):
            try:
                print(f"[CapCut STT] Recognizing chunk={label} attempt={attempt}/2", flush=True)
                if common_task:
                    utterances = query_common_stt(device, session, store, int(duration * 1000), language)
                else:
                    utterances = _direct_query(device, session, store, int(duration * 1000), language=language)
                break
            except Exception as exc:
                response = getattr(exc, "response", None)
                status = response.status_code if response is not None else None
                print(f"[CapCut STT] Attempt failed chunk={label} attempt={attempt}/2 error_type={type(exc).__name__} http_status={status}", flush=True)
                if attempt == 2 or not _is_transient_stt_error(exc):
                    raise
                print(f"[CapCut STT] Retrying chunk={label} in 2s using the uploaded audio; completed chunks retained.", flush=True)
                time.sleep(2.0)
    except (TimeoutError, requests.Timeout):
        if not allow_split or duration <= 30:
            raise
        print(f"[CapCut STT] Recovering timed-out chunk={label} by splitting into two parts; completed chunks retained.", flush=True)
        midpoint = duration / 2
        # One second on each side of the cut preserves words across the boundary.
        parts = [(0.0, min(duration, midpoint + 1)), (max(0.0, midpoint - 1), duration - max(0.0, midpoint - 1))]
        completed = []
        for index, (offset, length) in enumerate(parts):
            items = _recognize_chunk(audio_path, temp_dir, f"{label}_part{index}", device, session, creds,
                                     start + offset, length, allow_split=False, language=language)
            completed.append((index, items))
        return _merge_chunks(completed)
    except Exception as exc:
        print(f"[CapCut STT] Chunk failed chunk={label} start={start:.2f}s duration={duration:.2f}s error_type={type(exc).__name__}", flush=True)
        raise
    adjusted = []
    for item in utterances:
        row = dict(item)
        row["start_time"] = int(item.get("start_time", 0)) + int(start * 1000)
        row["end_time"] = int(item.get("end_time", 0)) + int(start * 1000)
        if "words" in item:
            row["words"] = _word_timings(item.get("words"), offset_ms=start * 1000)
        adjusted.append(row)
    print(f"[CapCut STT] Chunk completed chunk={label} utterances={len(adjusted)}", flush=True)
    return adjusted


def _extract_chunk_mp3(source_audio: str, output_path: str, start: float, duration: float) -> None:
    ffmpeg = _get_ffmpeg_path()
    cmd = [
        ffmpeg,
        "-hide_banner", "-loglevel", "error",
        "-ss", f"{start:.3f}",
        "-i", str(source_audio),
        "-t", f"{duration:.3f}",
        "-vn", "-ac", "1", "-ar", "16000",
        "-codec:a", "libmp3lame", "-b:a", "32k",
        "-y", str(output_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, **subprocess_hidden_kwargs())


def _norm(text: str) -> str:
    return re.sub(r"[^\w\s]", "", str(text or "")).replace(" ", "").lower()


def _find_overlap_suffix_prefix(s1: str, s2: str, min_len: int = 2) -> int:
    """Find the length of the longest suffix of s1 that is a prefix of s2."""
    max_check = min(len(s1), len(s2))
    for length in range(max_check, min_len - 1, -1):
        if s1[-length:] == s2[:length]:
            return length
    return 0


def _plan_silence_aware_chunks(
    audio_path: str,
    total_duration: float,
    chunk_seconds: float = 600.0,
    overlap_seconds: float = 2.0,
    search_window: float = 20.0,
) -> list[tuple[float, float]]:
    ffmpeg = _get_ffmpeg_path()
    silences: list[tuple[float, float, float]] = []
    if os.path.exists(ffmpeg) and total_duration > chunk_seconds + 5.0:
        try:
            proc = subprocess.run(
                [
                    ffmpeg, "-nostdin", "-hide_banner", "-i", str(audio_path),
                    "-vn", "-sn", "-dn",
                    "-af", "silencedetect=noise=-30dB:d=0.3",
                    "-f", "null", "-",
                ],
                capture_output=True,
                text=True, encoding="utf-8", errors="replace",
                timeout=45,
                **subprocess_hidden_kwargs(),
            )
            s_starts = [float(m.group(1)) for m in re.finditer(r"silence_start:\s*([0-9.]+)", proc.stderr or "")]
            s_ends = [float(m.group(1)) for m in re.finditer(r"silence_end:\s*([0-9.]+)", proc.stderr or "")]
            for s, e in zip(s_starts, s_ends):
                if e > s:
                    silences.append(((s + e) / 2.0, s, e))
        except Exception as exc:
            print(f"[CapCut STT] Silence detection notice: {exc}, using fixed intervals.", flush=True)

    chunks: list[tuple[float, float]] = []
    cur = 0.0
    while cur < total_duration:
        target_end = cur + chunk_seconds
        if target_end >= total_duration:
            chunks.append((cur, total_duration - cur))
            break

        cut_point = target_end
        candidates = [sil for sil in silences if target_end - search_window <= sil[0] <= target_end + search_window]
        if candidates:
            best = min(candidates, key=lambda c: abs(c[0] - target_end))
            cut_point = best[0]

        dur = max(10.0, cut_point - cur)
        chunks.append((cur, dur))
        cur = max(cur + 10.0, cut_point - overlap_seconds)

    return chunks


def _word_timings(words, *, offset_ms=0, bounds=None):
    """Copy valid service word timestamps; all values here remain milliseconds."""
    normalized = []
    if not isinstance(words, list):
        return normalized
    for word in words:
        if not isinstance(word, dict):
            continue
        try:
            start, end = float(word["start_time"]) + offset_ms, float(word["end_time"]) + offset_ms
        except (KeyError, TypeError, ValueError):
            continue
        if not math.isfinite(start) or not math.isfinite(end) or end <= start:
            continue
        if bounds:
            start, end = max(start, bounds[0]), min(end, bounds[1])
        text = str(word.get("text") or word.get("word") or "").strip()
        if text and end > start:
            normalized.append(dict(word, text=text, start_time=start, end_time=end))
    return sorted(normalized, key=lambda word: (word["start_time"], word["end_time"]))


def _replace_transcript(target, source):
    target["text"] = source["text"]
    target.pop("words", None)
    if "words" in source:
        target["words"] = source["words"]


def _merge_chunks(chunks: list[tuple[int, list[dict]]]) -> list[dict]:
    all_items = [item for _, items in chunks for item in items if str(item.get("text") or "").strip()]
    all_items.sort(key=lambda item: (int(item.get("start_time", 0)), int(item.get("end_time", 0))))

    merged: list[dict] = []
    for item in all_items:
        text = str(item.get("text") or "").strip()
        start = int(item.get("start_time", 0))
        end = int(item.get("end_time", start))
        if end <= start:
            end = start + 200
        t_cur = _norm(text)
        if not t_cur:
            continue

        duplicate = False
        # Compare against recent merged items (last 16)
        for idx in range(len(merged) - 1, max(-1, len(merged) - 16), -1):
            old = merged[idx]
            old_start = int(old.get("start_time", 0))
            old_end = int(old.get("end_time", old_start))
            old_text = str(old.get("text") or "").strip()
            t_old = _norm(old_text)

            # Proximity check (ignore items far in the past or future)
            if old_start > end + 1000 or start > old_end + 3000:
                continue

            time_overlap = max(0, min(old_end, end) - max(old_start, start))
            dur_old = max(10, old_end - old_start)
            dur_cur = max(10, end - start)

            # 1. Exact text match
            if t_old == t_cur:
                duplicate = True
                break

            # 2. Substring / Fragment containment across chunk boundaries
            if t_old in t_cur and (time_overlap > 250 or abs(old_start - start) < 1000):
                # Old is an incomplete fragment -> upgrade old with complete cur text
                old["start_time"] = min(old_start, start)
                old["end_time"] = end
                _replace_transcript(old, item)
                duplicate = True
                break
            elif t_cur in t_old and (time_overlap > 250 or abs(old_start - start) < 1000):
                # Cur is an incomplete fragment -> discard cur
                duplicate = True
                break

            # 3. Fuzzy match with substantial time overlap
            ratio = SequenceMatcher(None, t_old, t_cur).ratio()
            if ratio >= 0.82 and time_overlap >= int(0.35 * min(dur_old, dur_cur)):
                if len(t_cur) > len(t_old):
                    old["start_time"] = min(old_start, start)
                    old["end_time"] = max(old_end, end)
                    _replace_transcript(old, item)
                duplicate = True
                break

            # 4. Suffix-Prefix overlap (speech split across chunk boundary with repeated words)
            overlap_len = _find_overlap_suffix_prefix(t_old, t_cur, min_len=2)
            if overlap_len >= 2 and (time_overlap > 80 or abs(old_end - start) < 800):
                if len(t_old) <= overlap_len + 1:
                    old["start_time"] = min(old_start, start)
                    old["end_time"] = end
                    _replace_transcript(old, item)
                    duplicate = True
                    break
                else:
                    trimmed_old = old_text[:-overlap_len].strip()
                    if trimmed_old:
                        old["text"] = trimmed_old
                        old["end_time"] = min(old_end, start)
                    break

        if not duplicate:
            item["start_time"] = max(0, start)
            item["end_time"] = max(start + 120, end)
            merged.append(item)

    # Timeline normalization: strictly enforce non-overlapping, monotonically increasing intervals
    normalized: list[dict] = []
    prev_end = 0
    for item in merged:
        s = int(item.get("start_time", 0))
        e = int(item.get("end_time", s))
        if e <= s:
            e = s + 120
        if s < prev_end:
            if e <= prev_end:
                continue
            s = prev_end
            if e <= s:
                e = s + 120
        item["start_time"] = s
        item["end_time"] = e
        if "words" in item:
            item["words"] = _word_timings(item["words"], bounds=(s, e))
        normalized.append(item)
        prev_end = e

    return normalized


def _emit_progress(cb, pct: int, msg: str, detail: str = ""):
    if not cb:
        return
    try:
        cb(pct, msg, detail)
    except TypeError:
        try:
            cb(pct, msg)
        except TypeError:
            try:
                cb(f"{msg} ({pct}%)" if pct is not None else msg)
            except Exception:
                pass
    except Exception:
        pass


def transcribe_audio_capcut(
    audio_path: str,
    *,
    language: str = "auto",
    chunk_seconds: float | None = None,
    overlap_seconds: float | None = None,
    max_workers: int | None = None,
    on_progress: callable = None,
) -> list[dict]:
    """Transcribe audio file using CapCut Online STT API and return standard segments."""
    if not audio_path or not os.path.exists(audio_path):
        raise FileNotFoundError(f"Audio file not found: {audio_path}")

    if chunk_seconds is None:
        try:
            chunk_seconds = float(os.getenv("CAPCUT_STT_CHUNK_SECONDS", "600.0"))
        except (TypeError, ValueError):
            chunk_seconds = 600.0
    if overlap_seconds is None:
        try:
            overlap_seconds = float(os.getenv("CAPCUT_STT_OVERLAP_SECONDS", "2.0"))
        except (TypeError, ValueError):
            overlap_seconds = 2.0
    if max_workers is None:
        try:
            max_workers = int(os.getenv("CAPCUT_STT_WORKERS", "5"))
        except (TypeError, ValueError):
            max_workers = 5

    total_duration = _probe_duration_seconds(audio_path)
    if total_duration <= 0.0:
        total_duration = 3600.0

    backend = get_capcut_backend()
    print(f"[CapCut STT] Connecting to CapCut Cloud Speech-to-Text (backend={backend})...", flush=True)
    _emit_progress(on_progress, 5, "CapCut STT: Connecting to cloud...", "[CapCut STT Progress] Connecting (5%)")

    language = normalize_language(language)
    common_task = _use_common_task(language)
    print(f"[CapCut STT] language={language} flow={'common_task' if common_task else 'direct'}", flush=True)
    base_device = _build_stt_device(language)
    session = create_capcut_session(base_device.to_dict())
    temp_dir = tempfile.mkdtemp(prefix="capcut_stt_")
    try:
        creds = _direct_upload_credentials(base_device, session, **({"common_task": True} if common_task else {}))
        # Determine chunk plan
        if total_duration <= chunk_seconds + 5.0:
            raw_items = _recognize_chunk(audio_path, temp_dir, "single_chunk", base_device, session, creds, 0.0, total_duration, language=language)

        else:
            # Multi-chunk parallel processing with silence-aware cut boundaries
            starts = _plan_silence_aware_chunks(
                audio_path=audio_path,
                total_duration=total_duration,
                chunk_seconds=chunk_seconds,
                overlap_seconds=overlap_seconds,
            )
            if not starts:
                step = chunk_seconds - overlap_seconds
                cur = 0.0
                while cur < total_duration:
                    dur = min(chunk_seconds, total_duration - cur)
                    starts.append((cur, dur))
                    if cur + dur >= total_duration:
                        break
                    cur += step

            _emit_progress(
                on_progress,
                10,
                f"CapCut STT: Processing {len(starts)} chunks ({chunk_seconds:.0f}s each)...",
                f"[CapCut STT] Processing {len(starts)} chunks ({chunk_seconds:.0f}s each)...",
            )

            def _process_one_chunk(idx: int, s: float, d: float):
                worker_device = _new_worker_identity(base_device)
                w_session = create_capcut_session(worker_device.to_dict())
                try:
                    adjusted = _recognize_chunk(audio_path, temp_dir, f"chunk_{idx:04d}", worker_device,
                                                w_session, creds, s, d, language=language)
                    for row in adjusted:
                        row["_chunk"] = idx
                    return idx, adjusted
                finally:
                    w_session.close()

            completed_chunks = []
            workers_count = min(max_workers, len(starts))
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers_count) as executor:
                futures = {
                    executor.submit(_process_one_chunk, i, s, d): i
                    for i, (s, d) in enumerate(starts)
                }
                for fut in concurrent.futures.as_completed(futures):
                    res = fut.result()
                    completed_chunks.append(res)
                    done = len(completed_chunks)
                    pct = min(95, max(10, int(done * 100 / len(starts))))
                    log_line = f"[CapCut STT Progress] {done}/{len(starts)} chunks ({pct}%)"
                    print(log_line, flush=True)
                    _emit_progress(on_progress, pct, f"CapCut STT: {pct}% ({done}/{len(starts)} chunks)", log_line)

            raw_items = _merge_chunks(completed_chunks)

        # Convert to CapCap segment format
        segments = []
        for item in raw_items:
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            start_s = round(float(item.get("start_time", 0)) / 1000.0, 3)
            end_s = round(float(item.get("end_time", 0)) / 1000.0, 3)
            if end_s <= start_s:
                end_s = start_s + 0.2
            segment = {
                "start": start_s,
                "end": end_s,
                "text": text,
            }
            words = _word_timings(item.get("words"), bounds=(start_s * 1000, end_s * 1000))
            if words:
                segment["words"] = [{"text": word["text"], "start": round(word["start_time"] / 1000, 3),
                                     "end": round(word["end_time"] / 1000, 3)} for word in words]
            segments.append(segment)

        log_line = f"[CapCut STT Progress] 100% completed: {len(segments)} subtitle lines"
        print(log_line, flush=True)
        _emit_progress(on_progress, 100, f"CapCut STT: 100% ({len(segments)} lines)", log_line)
        return segments

    finally:
        session.close()
        import shutil
        shutil.rmtree(temp_dir, ignore_errors=True)

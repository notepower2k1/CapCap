"""Bound and scrub the user-reviewed runtime log attached to a support report."""
import os
from pathlib import Path
import re

MAX_LOG_BYTES = 128 * 1024


def redact_log(value, secrets=()):
    text = str(value)
    for secret in secrets:
        if isinstance(secret, str) and len(secret) >= 6:
            text = text.replace(secret, '[removed]')
    text = re.sub(r'CCSP-[A-F0-9]{48}', '[supporter key removed]', text, flags=re.I)
    text = re.sub(r'CCDV\.[a-f0-9-]{36}\.[A-Za-z0-9_-]{43}', '[device credential removed]', text)
    text = re.sub(r'\bsk-[A-Za-z0-9_-]{16,}', '[API key removed]', text)
    text = re.sub(r'''((?:authorization|cookie|set-cookie)\s*["']?\s*[:=]\s*)[^\r\n]+''', r'\1[removed]', text, flags=re.I)
    return re.sub(r'''((?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|token|device_secret|password|secret|session[_ -]?id|sid)\s*["']?\s*[:=]\s*["']?)[^\s,;"'&}]+''', r'\1[removed]', text, flags=re.I)


def environment_secrets():
    return [value for name,value in os.environ.items()
            if re.search(r'(?:API_?KEY|TOKEN|SECRET|PASSWORD|COOKIE|(?:^|_)SID)(?:$|_)', name, re.I) and len(value) >= 6]


def bounded_log(text):
    return str(text).encode('utf-8')[-MAX_LOG_BYTES:].decode('utf-8', errors='ignore')


def collect_support_log(gui=None):
    from runtime_paths import workspace_root
    candidates = [Path(workspace_root()) / 'temp' / 'capcap_runtime.log']
    if getattr(gui, 'workspace_root', None):
        candidates.insert(0, Path(gui.workspace_root) / 'temp' / 'capcap_runtime.log')
    for path in candidates:
        try:
            with path.open('rb') as handle:
                handle.seek(0, 2)
                handle.seek(max(0, handle.tell() - MAX_LOG_BYTES))
                content = handle.read(MAX_LOG_BYTES).decode('utf-8', errors='ignore')
            if content.strip():
                return bounded_log(redact_log(content, environment_secrets()))
        except OSError:
            pass
    entries = list(getattr(gui, '_runtime_logs', []) or [])[-1000:] + list(getattr(gui, '_pending_runtime_log_entries', []) or [])[-1000:]
    return bounded_log(redact_log('\n'.join(map(str,entries)), environment_secrets()))

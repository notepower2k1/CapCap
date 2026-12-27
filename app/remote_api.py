from __future__ import annotations

import os

import requests


DEFAULT_REMOTE_API_URL = "http://127.0.0.1:8765"


def remote_api_base_url() -> str:
    return str(os.getenv("CAPCAP_REMOTE_API_URL", DEFAULT_REMOTE_API_URL) or DEFAULT_REMOTE_API_URL).strip().rstrip("/")


def remote_api_token() -> str:
    return str(os.getenv("CAPCAP_REMOTE_API_TOKEN", "") or "").strip()


def remote_api_timeout_seconds() -> int:
    raw = str(os.getenv("CAPCAP_REMOTE_API_TIMEOUT", "600") or "600").strip()
    try:
        return max(15, int(raw))
    except Exception:
        return 600


def remote_api_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    token = remote_api_token()
    if token:
        headers["X-CapCap-Token"] = token
    return headers


def remote_api_post(path: str, payload: dict, *, timeout: int | float | tuple[float | None, float | None] | None = None, retries: int = 3) -> dict:
    url = f"{remote_api_base_url()}{path}"
    last_error = None
    for attempt in range(max(1, retries)):
        try:
            response = requests.post(
                url,
                json=payload,
                headers=remote_api_headers(),
                timeout=timeout if timeout is not None else remote_api_timeout_seconds(),
            )
            if not response.ok:
                # ``raise_for_status`` loses the JSON body returned by the
                # local worker, leaving packaged builds to show only a vague
                # HTTP 500 URL. Preserve the server's actual root cause.
                detail = ""
                try:
                    error_payload = response.json()
                    if isinstance(error_payload, dict):
                        detail = str(error_payload.get("error") or "").strip()
                except (ValueError, TypeError):
                    pass
                if not detail:
                    detail = str(response.text or "").strip()
                endpoint = str(path or "/")
                if detail:
                    raise RuntimeError(
                        f"Local worker {endpoint} failed ({response.status_code}): {detail}"
                    )
                response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise RuntimeError("Remote API returned an invalid response.")
            if not data.get("ok", False):
                raise RuntimeError(str(data.get("error") or "Remote API request failed."))
            return data
        except (requests.ConnectionError, ConnectionError, ConnectionResetError, TimeoutError) as exc:
            last_error = exc
            if attempt < retries - 1:
                import time
                wait_s = (attempt + 1) * 2
                print(f"[Remote API] Connection error (attempt {attempt+1}/{retries}), retrying in {wait_s}s: {exc}")
                time.sleep(wait_s)
                continue
            raise
    raise last_error  # type: ignore[misc]


def remote_api_get(path: str, *, timeout: int | None = None) -> dict:
    url = f"{remote_api_base_url()}{path}"
    response = requests.get(url, headers=remote_api_headers(), timeout=timeout or 10)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise RuntimeError("Remote API returned an invalid response.")
    return data

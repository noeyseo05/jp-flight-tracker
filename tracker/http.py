from __future__ import annotations

import time
from typing import Any

import requests

from .sources.base import SourceError

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


def get_json(
    url: str,
    *,
    params: dict[str, Any],
    headers: dict[str, str],
    timeout: float,
    retries: int,
    backoff: float,
) -> Any:
    """재시도·지수 백오프가 있는 GET. 오류 메시지에 헤더(토큰)는 넣지 않는다."""
    last = "unknown error"
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=timeout)
        except requests.RequestException as exc:
            last = f"network error: {type(exc).__name__}"
        else:
            if resp.status_code == 200:
                try:
                    return resp.json()
                except ValueError as exc:
                    raise SourceError("응답이 JSON이 아님") from exc
            last = f"HTTP {resp.status_code}"
            if resp.status_code not in RETRYABLE_STATUS:
                raise SourceError(last)
        if attempt < retries:
            time.sleep(backoff * (2**attempt))
    raise SourceError(f"{last} (재시도 {retries}회 후)")

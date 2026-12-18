"""특가 알림 선정과 중복 발송 차단.

alert_cache.json 구조:
  {"schema_version": 1, "sent": {"ICN-NRT|2027-01-15": {"price_krw": 98000, "sent_at": "...",
                                                         "reason": "monthly"}}}

같은 노선·출발일은 직전에 알린 가격보다 renotify_drop_pct 이상 더 내려가야 다시 알린다.
그래서 같은 날짜·같은 가격은 물론, 몇백 원 오르내리는 경우에도 반복 알림이 가지 않는다.
출발일이 지난 항목은 정리한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from .analysis import Evaluation

CACHE_SCHEMA = 1
DEFAULTS: dict[str, Any] = {
    "renotify_drop_pct": 5,  # 이미 알린 날짜는 이만큼 더 싸져야 다시 알림
    "max_per_route": 3,  # 한 번 실행에서 노선당 최대 알림 수
    "max_per_run": 10,  # 한 번 실행에서 전체 최대 알림 수 (Discord 메시지 1건 = embed 10개)
    "log_keep": 200,  # alert_log.json에 남길 최근 알림 수 (대시보드 알림 목록)
}


def cache_key(route: str, depart: date | str) -> str:
    return f"{route}|{depart if isinstance(depart, str) else depart.isoformat()}"


def empty_cache() -> dict:
    return {"schema_version": CACHE_SCHEMA, "sent": {}}


def normalize_cache(doc: Any) -> dict:
    """비어 있거나({}) 모양이 다른 캐시도 받아들인다."""
    if not isinstance(doc, dict) or not isinstance(doc.get("sent"), dict):
        return empty_cache()
    return {"schema_version": CACHE_SCHEMA, "sent": dict(doc["sent"])}


def prune_cache(cache: dict, today: date) -> int:
    """출발일이 지난 항목 삭제. 지운 개수 반환."""
    stale = [k for k in cache["sent"] if k.split("|", 1)[-1] < today.isoformat()]
    for k in stale:
        del cache["sent"][k]
    return len(stale)


def is_duplicate(cache: dict, ev: Evaluation, renotify_drop_pct: float) -> bool:
    prev = cache["sent"].get(cache_key(ev.point.route, ev.point.depart))
    if not prev:
        return False
    try:
        last = int(prev["price_krw"])
    except (KeyError, TypeError, ValueError):
        return False
    return ev.point.price > last * (1 - renotify_drop_pct / 100)


@dataclass
class Selection:
    send: list[Evaluation]
    duplicates: int
    capped: int


def select(deals: list[Evaluation], cache: dict, settings: dict | None = None) -> Selection:
    """deals는 할인율 큰 순서로 들어온다."""
    cfg = {**DEFAULTS, **(settings or {})}
    send: list[Evaluation] = []
    per_route: dict[str, int] = {}
    dup = capped = 0
    for ev in deals:
        if is_duplicate(cache, ev, cfg["renotify_drop_pct"]):
            dup += 1
            continue
        r = ev.point.route
        if per_route.get(r, 0) >= cfg["max_per_route"] or len(send) >= cfg["max_per_run"]:
            capped += 1  # 캐시에 넣지 않으므로 다음 실행에서 다시 후보가 된다
            continue
        per_route[r] = per_route.get(r, 0) + 1
        send.append(ev)
    return Selection(send, dup, capped)


def mark_sent(cache: dict, evs: list[Evaluation], sent_at: str) -> None:
    for ev in evs:
        best = ev.best
        cache["sent"][cache_key(ev.point.route, ev.point.depart)] = {
            "price_krw": ev.point.price,
            "sent_at": sent_at,
            "reason": best.kind if best else None,
        }


def append_log(
    log: dict, evs: list[Evaluation], sent_at: str, settings: dict | None = None
) -> None:
    """발송한 알림을 alert_log.json에 남긴다. 캐시와 달리 출발일이 지나도 지우지 않는다."""
    cfg = {**DEFAULTS, **(settings or {})}
    entries = log.get("alerts") if isinstance(log.get("alerts"), list) else []
    for ev in evs:
        b = ev.best
        p = ev.point
        entries.append(
            {
                "sent_at": sent_at,
                "route": p.route,
                "city": p.city,
                "depart": p.depart.isoformat(),
                "price_krw": p.price,
                "airline": p.airline,
                "reason": b.kind if b else None,
                "reference_label": b.label if b else None,
                "reference_krw": b.value if b else None,
                "drop_pct": round(b.drop_pct(p.price), 1) if b else None,
            }
        )
    log["schema_version"] = CACHE_SCHEMA
    log["alerts"] = entries[-cfg["log_keep"] :]

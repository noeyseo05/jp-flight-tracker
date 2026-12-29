"""Discord Webhook 알림. URL은 DISCORD_WEBHOOK_URL 환경 변수(GitHub Secret)로만 받는다."""

from __future__ import annotations

import json
import os
import random
import time
from datetime import UTC, date, datetime, timedelta
from urllib.parse import quote

import requests

WEBHOOK_ENV = "DISCORD_WEBHOOK_URL"
CITY_KO = {"tokyo": "도쿄", "osaka": "오사카", "fukuoka": "후쿠오카", "sapporo": "삿포로"}
COLOR_DEAL = 0x2ECC71
COLOR_TEST = 0x95A5A6


class NotifyError(Exception):
    """발송 실패. 메시지에 Webhook URL을 넣지 않는다."""


def build_deal_embed(
    *,
    route: str,
    city: str,
    depart_date: str,
    price_krw: int,
    reference_krw: int,
    reason: str,
    source: str,
    test: bool = False,
) -> dict:
    drop = (reference_krw - price_krw) / reference_krw * 100
    title = f"{CITY_KO.get(city, city)} 특가 {price_krw:,}원 ({route})"
    return {
        "title": ("[테스트] " if test else "") + title,
        "description": (
            "알림 연결 확인용 테스트 메시지입니다. 실제 가격이 아닙니다."
            if test
            else f"{reason} 대비 {drop:.0f}% 저렴합니다."
        ),
        "color": COLOR_TEST if test else COLOR_DEAL,
        "fields": [
            {"name": "출발일", "value": depart_date, "inline": True},
            {"name": "현재가", "value": f"{price_krw:,}원", "inline": True},
            {
                "name": f"기준({reason})",
                "value": f"{reference_krw:,}원 (-{drop:.0f}%)",
                "inline": True,
            },
        ],
        "footer": {"text": f"jp-flight-tracker · source: {source}"},
        "timestamp": datetime.now(UTC).isoformat(),
    }


def search_url(route: str, depart_date: str) -> str:
    """Google Flights 검색 링크 (가격 확인·예약은 사용자가 직접)."""
    origin, dest = route.split("-", 1)
    q = f"Flights from {origin} to {dest} on {depart_date} one way"
    return f"https://www.google.com/travel/flights?q={quote(q)}&curr=KRW&hl=ko"


def build_evaluation_embed(ev) -> dict:
    """analysis.Evaluation 하나를 특가 embed로. 충족한 기준을 모두 보여준다."""
    p, best = ev.point, ev.best
    embed = build_deal_embed(
        route=p.route,
        city=p.city,
        depart_date=p.depart.isoformat(),
        price_krw=p.price,
        reference_krw=best.value,
        reason=best.label,
        source=p.source,
    )
    weekday = "월화수목금토일"[p.depart.weekday()]
    embed["fields"][0]["value"] = f"{p.depart.isoformat()} ({weekday})"
    shown = {best.label}
    for ref in ev.refs:
        if ref.label in shown:
            continue
        mark = " ✅" if ref in ev.triggered else ""
        sign = "-" if ref.drop_pct(p.price) >= 0 else "+"
        embed["fields"].append(
            {
                "name": ref.label,
                "value": f"{ref.value:,}원 ({sign}{abs(ref.drop_pct(p.price)):.0f}%){mark}",
                "inline": True,
            }
        )
    if p.airline:
        embed["fields"].append({"name": "항공사", "value": p.airline, "inline": True})
    if p.stops is not None:
        stops = "직항" if p.stops == 0 else f"경유 {p.stops}회"
        embed["fields"].append({"name": "경유", "value": stops, "inline": True})
    embed["url"] = search_url(p.route, p.depart.isoformat())
    return embed


def random_test_embed(rng: random.Random | None = None, today: date | None = None) -> dict:
    rng = rng or random.Random()
    today = today or datetime.now(UTC).date()
    route, city = rng.choice(
        [("ICN-NRT", "tokyo"), ("ICN-KIX", "osaka"), ("ICN-FUK", "fukuoka"), ("ICN-CTS", "sapporo")]
    )
    reference = rng.randrange(150_000, 300_001, 1_000)
    price = int(reference * rng.uniform(0.6, 0.85)) // 100 * 100
    return build_deal_embed(
        route=route,
        city=city,
        depart_date=(today + timedelta(days=rng.randint(14, 90))).isoformat(),
        price_krw=price,
        reference_krw=reference,
        reason=rng.choice(["월 평균가", "최근 7일 평균가", "작년 동기 평균가"]),
        source="test",
        test=True,
    )


MAX_EMBEDS = 10  # Discord 제한: 메시지 1건당 embed 수
MAX_CHARS = 6000  # Discord 제한: 메시지 1건의 embed 글자 수 합


def _embed_chars(e: dict) -> int:
    return (
        len(e.get("title", ""))
        + len(e.get("description", ""))
        + len((e.get("footer") or {}).get("text", ""))
        + sum(len(f["name"]) + len(f["value"]) for f in e.get("fields", []))
    )


def split_messages(embeds: list[dict]) -> list[list[dict]]:
    """Discord 제한에 맞게 여러 메시지로 나눈다."""
    out: list[list[dict]] = []
    size = 0
    for e in embeds:
        n = _embed_chars(e)
        if not out or len(out[-1]) >= MAX_EMBEDS or size + n > MAX_CHARS:
            out.append([])
            size = 0
        out[-1].append(e)
        size += n
    return out


def send_discord(
    embeds: list[dict],
    *,
    files: dict[str, bytes] | None = None,
    webhook_url: str | None = None,
    retries: int = 2,
) -> None:
    """embed를 보낸다. files는 embed가 attachment://이름 으로 가리키는 PNG만 함께 올린다."""
    url = webhook_url or os.environ.get(WEBHOOK_ENV)
    if not url:
        raise NotifyError(f"{WEBHOOK_ENV} 환경 변수가 없음")
    payload = {"username": "JP Flight Tracker", "embeds": embeds[:MAX_EMBEDS]}
    used = {(e.get("image") or {}).get("url", "").removeprefix("attachment://") for e in embeds}
    attached = {k: v for k, v in (files or {}).items() if k in used}
    if attached:
        body = {
            "data": {"payload_json": json.dumps(payload, ensure_ascii=False)},
            "files": {
                f"files[{i}]": (name, png, "image/png")
                for i, (name, png) in enumerate(attached.items())
            },
        }
    else:
        body = {"json": payload}
    last = "unknown"
    for attempt in range(retries + 1):
        try:
            resp = requests.post(url, timeout=30, **body)
        except requests.RequestException as exc:
            last = f"network error: {type(exc).__name__}"
        else:
            if resp.status_code in (200, 204):
                return
            last = f"HTTP {resp.status_code}"
            if resp.status_code == 429:
                try:
                    wait = float(resp.json().get("retry_after", 1))
                except ValueError:
                    wait = 1.0
                time.sleep(min(wait, 30))
                continue
            if resp.status_code < 500:
                raise NotifyError(last)
        if attempt < retries:
            time.sleep(2 * (2**attempt))
    raise NotifyError(f"{last} (재시도 {retries}회 후)")

"""Discord Webhook 알림. URL은 DISCORD_WEBHOOK_URL 환경 변수(GitHub Secret)로만 받는다."""

from __future__ import annotations

import os
import random
import time
from datetime import UTC, date, datetime, timedelta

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


def send_discord(embeds: list[dict], *, webhook_url: str | None = None, retries: int = 2) -> None:
    url = webhook_url or os.environ.get(WEBHOOK_ENV)
    if not url:
        raise NotifyError(f"{WEBHOOK_ENV} 환경 변수가 없음")
    payload = {"username": "JP Flight Tracker", "embeds": embeds[:10]}
    last = "unknown"
    for attempt in range(retries + 1):
        try:
            resp = requests.post(url, json=payload, timeout=15)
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

"""Travelpayouts(Aviasales) Data API — 1순위 소스.

문서: https://support.travelpayouts.com/hc/en-us/articles/203956163
사용자 검색 캐시(최근 48시간) 기반이라 날짜 공백이 있을 수 있다.
"""

from __future__ import annotations

import os
from datetime import date
from typing import Any

from ..models import Quote, QuoteFilter, Route, parse_iso_date
from .base import PriceSource, SourceError, cheapest_per_date

API_URL = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
TOKEN_ENV = "TRAVELPAYOUTS_TOKEN"


def months_between(start: date, end: date) -> list[str]:
    months, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        months.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return months


def parse_response(
    payload: Any,
    route: Route,
    start: date,
    end: date,
    currency: str,
    qfilter: QuoteFilter | None = None,
) -> list[Quote]:
    if not isinstance(payload, dict) or payload.get("success") is not True:
        err = payload.get("error") if isinstance(payload, dict) else None
        raise SourceError(f"API 실패 응답: {err!r}")
    got_currency = str(payload.get("currency", "")).lower()
    if got_currency and got_currency != currency.lower():
        raise SourceError(f"요청 통화({currency})와 응답 통화({got_currency})가 다름")
    data = payload.get("data")
    if not isinstance(data, list):
        raise SourceError("data 필드가 목록이 아님")

    quotes = []
    for item in data:
        try:
            origin = item.get("origin_airport") or item.get("origin")
            dest = item.get("destination_airport") or item.get("destination")
            if origin != route.origin or dest != route.destination:
                continue  # 같은 도시의 다른 공항(NRT/HND 등)은 해당 노선에서 따로 수집
            depart = parse_iso_date(item["departure_at"])
            price = int(round(float(item["price"])))
        except (KeyError, TypeError, ValueError):
            continue  # 형식이 다른 항목 하나 때문에 전체를 버리지 않는다
        if not (start <= depart <= end) or price <= 0:
            continue
        transfers = item.get("transfers")
        stops = transfers if isinstance(transfers, int) else None
        if qfilter and not qfilter.allows(item.get("airline"), stops):
            continue
        quotes.append(
            Quote(
                route=route.id,
                city=route.city,
                depart_date=depart.isoformat(),
                price_krw=price,
                source=TravelpayoutsSource.name,
                airline=item.get("airline"),
                stops=stops,
            )
        )
    return quotes


class TravelpayoutsSource(PriceSource):
    name = "travelpayouts"

    def available(self) -> tuple[bool, str]:
        if not os.environ.get(TOKEN_ENV):
            return False, f"{TOKEN_ENV} 환경 변수가 없음"
        return True, ""

    def fetch(self, route: Route, start: date, end: date) -> list[Quote]:
        from ..http import get_json

        http = self.settings["http"]
        cfg = self.settings.get("travelpayouts", {})
        currency = self.settings["currency"]
        qfilter = QuoteFilter.from_settings(self.settings)
        headers = {"X-Access-Token": os.environ[TOKEN_ENV], "Accept-Encoding": "gzip"}
        quotes: list[Quote] = []
        errors: list[str] = []
        months = months_between(start, end)
        for month in months:
            params = {
                "origin": route.origin,
                "destination": route.destination,
                "departure_at": month,
                "one_way": "true",
                # one_way=true면 날짜마다 최저가 1건만 온다. 직항만 원하면 API에서 거른다
                "direct": "true" if qfilter.direct_only else "false",
                "currency": currency,
                "sorting": "price",
                "limit": cfg.get("limit", 1000),
                "page": 1,
            }
            if cfg.get("market"):
                params["market"] = cfg["market"]
            try:
                payload = get_json(
                    API_URL,
                    params=params,
                    headers=headers,
                    timeout=http["timeout_seconds"],
                    retries=http["retries"],
                    backoff=http["backoff_seconds"],
                )
                self.dump_raw(f"{route.id}_{month}", payload)
                quotes.extend(parse_response(payload, route, start, end, currency, qfilter))
            except SourceError as exc:
                errors.append(f"{month}: {exc}")
        if errors and len(errors) == len(months):
            raise SourceError("; ".join(errors))
        return cheapest_per_date(quotes)

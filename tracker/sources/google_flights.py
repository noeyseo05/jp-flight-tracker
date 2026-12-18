"""Google Flights 무키 파싱(fast-flights) — 폴백 소스.

구글 페이지 구조가 바뀌면 깨질 수 있으므로 버전을 고정하고 실패는 SourceError로 감싼다.
날짜별 조회라 설정된 표본 날짜만 수집한다.
"""

from __future__ import annotations

import re
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from datetime import date, timedelta
from typing import Any

from ..models import Quote, QuoteFilter, Route
from .base import FillResult, PriceSource, SourceError


def page_hint(html: str) -> str:
    m = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.S | re.I)
    title = re.sub(r"\s+", " ", m.group(1)).strip()[:60] if m else "제목 없음"
    flags = [
        w for w in ("consent", "captcha", "unusual traffic", "sorry") if w in (html or "").lower()
    ]
    return f"page '{title}', {len(html or '')}B" + (f", {'/'.join(flags)}" if flags else "")


def _stops(f: Any) -> int | None:
    legs = getattr(f, "flights", None) or []
    return max(len(legs) - 1, 0) if legs else None


def cheapest_quote(
    flights: list[Any], route: Route, depart: date, qfilter: QuoteFilter | None = None
) -> Quote | None:
    best = None
    for f in flights:
        price = getattr(f, "price", None)
        if not isinstance(price, int) or price <= 0:
            continue
        if qfilter and not qfilter.allows(", ".join(getattr(f, "airlines", None) or []), _stops(f)):
            continue
        if best is None or price < best.price:
            best = f
    if best is None:
        return None
    airlines = getattr(best, "airlines", None) or []
    return Quote(
        route=route.id,
        city=route.city,
        depart_date=depart.isoformat(),
        price_krw=best.price,
        source=GoogleFlightsSource.name,
        airline=", ".join(airlines) or None,
        stops=_stops(best),
    )


class GoogleFlightsSource(PriceSource):
    name = "google_flights"

    def available(self) -> tuple[bool, str]:
        try:
            import fast_flights  # noqa: F401
        except Exception as exc:  # 설치 누락·의존성 오류 모두 폴백 불가로 처리
            return False, f"fast-flights 불러오기 실패: {type(exc).__name__}: {exc}"
        return True, ""

    def _search(self, route: Route, depart: date) -> list[Any]:
        from fast_flights import (
            FlightQuery,
            FlightsNotFound,
            Passengers,
            create_query,
            fetch_flights_html,
        )
        from fast_flights.parser import parse

        query = create_query(
            flights=[
                FlightQuery(
                    date=depart.isoformat(), from_airport=route.origin, to_airport=route.destination
                )
            ],
            trip="one-way",
            seat="economy",
            passengers=Passengers(adults=1),
            language="ko",
            currency=self.settings["currency"].upper(),
        )
        html = fetch_flights_html(query)
        try:
            return list(parse(html))
        except FlightsNotFound:
            return []
        except Exception as exc:
            # 동의 화면·차단 페이지 등 파싱 실패 원인을 알 수 있게 페이지 제목과 크기를 남긴다
            raise SourceError(f"{type(exc).__name__}: {page_hint(html)}") from exc

    def fetch_dates(self, route: Route, dates: list[date]) -> FillResult:
        cfg = self.settings.get("google_flights", {})
        timeout = cfg.get("timeout_seconds", 30)
        qfilter = QuoteFilter.from_settings(self.settings)
        res = FillResult()
        with ThreadPoolExecutor(max_workers=1) as pool:
            for i, depart in enumerate(dates):
                if i:
                    time.sleep(cfg.get("delay_seconds", 2))
                res.attempts += 1
                try:
                    flights = pool.submit(self._search, route, depart).result(timeout=timeout)
                except FutureTimeout:
                    res.errors.append(f"{depart}: timeout")
                    continue
                except Exception as exc:  # 파서 깨짐·차단 등 모든 예외를 소스 실패로 처리
                    res.errors.append(f"{depart}: {type(exc).__name__}: {str(exc)[:120]}")
                    continue
                self.dump_raw(
                    f"{route.id}_{depart}",
                    [
                        {
                            "price": getattr(f, "price", None),
                            "airlines": getattr(f, "airlines", None),
                            "stops": _stops(f),
                        }
                        for f in flights[:10]
                    ],
                )
                q = cheapest_quote(flights, route, depart, qfilter)
                if q:
                    res.quotes.append(q)
        return res

    def fetch(self, route: Route, start: date, end: date) -> list[Quote]:
        """1순위 소스가 실패했을 때: 표본 날짜만 조회."""
        cfg = self.settings.get("google_flights", {})
        today = start - timedelta(days=1)  # 오프셋은 오늘 기준
        dates = [today + timedelta(days=d) for d in cfg.get("sample_offsets_days", [])]
        res = self.fetch_dates(route, [d for d in dates if start <= d <= end])
        if not res.quotes and res.errors:
            raise SourceError("; ".join(res.errors[:3]))
        return res.quotes

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta

from .models import Route, RouteResult
from .sources import PriceSource, SourceError

log = logging.getLogger(__name__)


@dataclass
class CollectReport:
    results: list[RouteResult] = field(default_factory=list)
    skipped_sources: dict[str, str] = field(default_factory=dict)

    @property
    def quotes(self):
        return [q for r in self.results for q in r.quotes]

    @property
    def failed_routes(self) -> list[str]:
        return [r.route for r in self.results if not r.ok]


def collect(
    routes: list[Route], sources: list[PriceSource], today: date, horizon_days: int
) -> CollectReport:
    """노선마다 소스를 순서대로 시도한다. 예외나 빈 결과면 다음 소스로 폴백."""
    start, end = today + timedelta(days=1), today + timedelta(days=horizon_days)
    report = CollectReport()
    usable = []
    for s in sources:
        ok, why = s.available()
        if ok:
            usable.append(s)
        else:
            report.skipped_sources[s.name] = why
            log.warning("소스 %s 건너뜀: %s", s.name, why)

    for route in routes:
        result = RouteResult(route=route.id)
        for source in usable:
            try:
                quotes = source.fetch(route, start, end)
            except SourceError as exc:
                result.errors.append(f"{source.name}: {exc}")
                log.warning("%s %s 실패: %s", route.id, source.name, exc)
                continue
            except Exception as exc:  # 예상 못한 버그도 한 노선에서 멈추게 한다
                result.errors.append(f"{source.name}: unexpected {type(exc).__name__}")
                log.exception("%s %s 예외", route.id, source.name)
                continue
            if quotes:
                result.source, result.quotes = source.name, quotes
                break
            result.errors.append(f"{source.name}: 결과 없음")
        if not usable:
            result.errors.append("사용 가능한 소스 없음")
        report.results.append(result)
    return report

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, timedelta

from .models import QuoteFilter, Route, RouteResult
from .sources import PriceSource, SourceError

log = logging.getLogger(__name__)


@dataclass
class SourceHealth:
    attempts: int = 0  # 호출 수 (노선 또는 날짜)
    ok: int = 0  # 예외 없이 응답한 수 (결과가 비어도 성공)
    errors: list[str] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        """이번 실행에서 써 봤는데 한 번도 성공하지 못함."""
        return self.attempts > 0 and self.ok == 0


@dataclass
class CollectReport:
    results: list[RouteResult] = field(default_factory=list)
    skipped_sources: dict[str, str] = field(default_factory=dict)
    health: dict[str, SourceHealth] = field(default_factory=dict)
    filled: dict[str, int] = field(default_factory=dict)  # 노선별 보충 소스로 채운 날짜 수

    @property
    def quotes(self):
        return [q for r in self.results for q in r.quotes]

    @property
    def failed_routes(self) -> list[str]:
        return [r.route for r in self.results if not r.ok]


def collect(
    routes: list[Route],
    sources: list[PriceSource],
    today: date,
    horizon_days: int,
    qfilter: QuoteFilter | None = None,
    filler: PriceSource | None = None,
    fill_per_route: int = 8,
    rotation: int = 0,
) -> CollectReport:
    """노선마다 소스를 순서대로 시도한다. 예외나 빈 결과면 다음 소스로 폴백.

    qfilter(항공사·직항 조건)를 통과한 견적만 남긴다. 소스도 거르지만 한 번 더 확인한다.
    filler가 있으면 결과가 빈 출발일 중 fill_per_route개를 그 소스로 날짜별 조회해 채운다.
    매 실행 같은 날짜만 보지 않도록 rotation(예: 현재 시각)으로 시작 위치를 돌린다.
    """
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

    if filler is not None:
        ok, why = filler.available()
        if not ok:
            report.skipped_sources[f"{filler.name}(보충)"] = why
            report.health.setdefault(filler.name, SourceHealth()).errors.append(why)
            report.health[filler.name].attempts += 1
            filler = None

    for route in routes:
        result = RouteResult(route=route.id)
        for source in usable:
            h = report.health.setdefault(source.name, SourceHealth())
            h.attempts += 1
            try:
                quotes = source.fetch(route, start, end)
            except SourceError as exc:
                result.errors.append(f"{source.name}: {exc}")
                h.errors.append(f"{route.id}: {exc}")
                log.warning("%s %s 실패: %s", route.id, source.name, exc)
                continue
            except Exception as exc:  # 예상 못한 버그도 한 노선에서 멈추게 한다
                result.errors.append(f"{source.name}: unexpected {type(exc).__name__}")
                h.errors.append(f"{route.id}: unexpected {type(exc).__name__}")
                log.exception("%s %s 예외", route.id, source.name)
                continue
            h.ok += 1
            if qfilter:
                quotes = [q for q in quotes if qfilter.allows(q.airline, q.stops)]
            if quotes:
                result.source, result.quotes = source.name, quotes
                break
            result.errors.append(f"{source.name}: 조건에 맞는 결과 없음")
        if not usable:
            result.errors.append("사용 가능한 소스 없음")
        if filler is not None and result.source != filler.name:
            _fill_gaps(route, result, filler, start, end, qfilter, fill_per_route, rotation, report)
        report.results.append(result)
    return report


def _fill_gaps(route, result, filler, start, end, qfilter, limit, rotation, report) -> None:
    have = {q.depart_date for q in result.quotes}
    days = (end - start).days + 1
    missing = [
        d for d in (start + timedelta(days=i) for i in range(days)) if d.isoformat() not in have
    ]
    if not missing or limit <= 0:
        return
    offset = (rotation * limit) % len(missing)
    picked = sorted((missing[offset:] + missing[:offset])[:limit])
    h = report.health.setdefault(filler.name, SourceHealth())
    try:
        res = filler.fetch_dates(route, picked)
    except Exception as exc:
        h.attempts += 1
        h.errors.append(f"{route.id}: unexpected {type(exc).__name__}")
        log.exception("%s %s 보충 예외", route.id, filler.name)
        return
    if res is None:
        return
    h.attempts += res.attempts
    h.ok += res.attempts - len(res.errors)
    h.errors.extend(f"{route.id} {e}" for e in res.errors)
    quotes = res.quotes
    if qfilter:
        quotes = [q for q in quotes if qfilter.allows(q.airline, q.stops)]
    quotes = [q for q in quotes if q.depart_date not in have]
    result.quotes = sorted(result.quotes + quotes, key=lambda q: q.depart_date)
    if result.source is None and quotes:
        result.source = filler.name
    report.filled[route.id] = len(quotes)

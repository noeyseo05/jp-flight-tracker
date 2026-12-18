"""시세 비교 분석.

history.json 레코드는 (수집일, 노선, 출발일, 소스)당 하루 한 건이다. 분석은 소스를 합쳐
(수집일, 노선, 출발일)마다 최저가 하나로 줄인 뒤 아래 세 기준과 비교한다.

1. 월 평균가: 같은 노선, 같은 출발 월의 다른 출발일 가격 평균 (최근 N일 수집분)
2. 최근 7일 평균가: 같은 노선·같은 출발일을 지난 7일 동안 관측한 가격 평균 (오늘 제외)
3. 작년 동기 평균가: 실측 history에 작년 같은 출발 월 데이터가 충분하면 그 평균,
   없으면 data/baseline_2024_2025.json의 도시·월 기준치(출처 있는 값만)로 대체
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import mean
from typing import Any

from .models import parse_iso_date

DEFAULTS: dict[str, Any] = {
    "monthly_drop_pct": 25,  # 월 평균 대비 이 % 이상 싸면 알림
    "weekly_drop_pct": 15,  # 최근 7일 평균 대비
    "yoy_drop_pct": 20,  # 작년 동기 대비
    "monthly_window_days": 7,  # 월 평균에 쓸 수집 기간
    "monthly_min_samples": 5,  # 월 평균 최소 표본(출발일 수)
    "weekly_min_days": 3,  # 7일 평균 최소 관측 일수
    "yoy_min_samples": 10,  # 실측 작년 동기 최소 표본
    "min_days_ahead": 2,  # 출발이 이보다 가까우면 알림 제외
    "verdict_band_pct": 10,  # 저렴/보통/비쌈 판정 폭
}

KIND_LABEL = {
    "monthly": "월 평균가",
    "weekly": "최근 7일 평균가",
    "yoy": "작년 동기 평균가",
}


@dataclass(frozen=True)
class Point:
    day: date  # 수집일 (UTC)
    route: str
    city: str
    depart: date
    price: int
    source: str
    airline: str | None
    stops: int | None = None


@dataclass(frozen=True)
class Reference:
    kind: str  # monthly | weekly | yoy
    label: str  # 알림·대시보드에 보일 이름 (예: "작년 동기 평균가(기준치 2025)")
    value: int
    samples: int
    year: int | None = None  # 작년 동기 기준이면 실제로 쓴 연도

    def drop_pct(self, price: int) -> float:
        return (self.value - price) / self.value * 100


@dataclass
class Evaluation:
    point: Point
    refs: list[Reference] = field(default_factory=list)
    triggered: list[Reference] = field(default_factory=list)

    @property
    def best(self) -> Reference | None:
        """가장 크게 싸진 기준."""
        if not self.triggered:
            return None
        return max(self.triggered, key=lambda r: r.drop_pct(self.point.price))


def to_points(records: list[dict]) -> list[Point]:
    """(수집일, 노선, 출발일)마다 소스를 합쳐 최저가 하나만 남긴다."""
    best: dict[tuple, Point] = {}
    for r in records:
        try:
            p = Point(
                day=parse_iso_date(r["collected_at"]),
                route=r["route"],
                city=r["city"],
                depart=parse_iso_date(r["depart_date"]),
                price=int(r["price_krw"]),
                source=r.get("source", "?"),
                airline=r.get("airline"),
                stops=r.get("stops"),
            )
        except (KeyError, TypeError, ValueError):
            continue
        if p.price <= 0:
            continue
        k = (p.day, p.route, p.depart)
        if k not in best or p.price < best[k].price:
            best[k] = p
    return sorted(best.values(), key=lambda p: (p.day, p.route, p.depart))


def _add_years(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year + years)
    except ValueError:  # 2/29
        return d.replace(year=d.year + years, day=28)


class Analyzer:
    def __init__(self, records: list[dict], baseline: dict | None, settings: dict | None = None):
        self.cfg = {**DEFAULTS, **(settings or {})}
        self.points = to_points(records)
        self.baseline = (baseline or {}).get("cities", {})
        self.latest_day = self.points[-1].day if self.points else None

        # 인덱스
        self.by_route_depart: dict[tuple[str, date], list[Point]] = defaultdict(list)
        self.by_route_month: dict[tuple[str, int, int], list[Point]] = defaultdict(list)
        self.by_city_month: dict[tuple[str, int, int], list[Point]] = defaultdict(list)
        for p in self.points:
            self.by_route_depart[(p.route, p.depart)].append(p)
            self.by_route_month[(p.route, p.depart.year, p.depart.month)].append(p)
            self.by_city_month[(p.city, p.depart.year, p.depart.month)].append(p)

    # ---- 현재 시세 ----
    def current(self, today: date | None = None) -> list[Point]:
        """가장 최근 수집일의 관측. 출발일이 지났거나 수집이 하루 넘게 끊긴 노선은 뺀다."""
        if not self.latest_day:
            return []
        today = today or self.latest_day
        latest_by_route: dict[str, date] = {}
        for p in self.points:
            latest_by_route[p.route] = max(latest_by_route.get(p.route, p.day), p.day)
        return [
            p
            for p in self.points
            if p.day == latest_by_route[p.route] and (today - p.day).days <= 1 and p.depart >= today
        ]

    # ---- 기준 ----
    def monthly_ref(self, p: Point) -> Reference | None:
        """같은 노선·출발 월, 최근 window일 수집분 중 다른 출발일들의 평균.

        출발일마다 가장 최근 관측 한 건만 써서 자주 보인 날짜에 치우치지 않게 한다.
        """
        since = p.day - timedelta(days=self.cfg["monthly_window_days"] - 1)
        latest: dict[date, Point] = {}
        for q in self.by_route_month[(p.route, p.depart.year, p.depart.month)]:
            if q.depart == p.depart or not (since <= q.day <= p.day):
                continue
            if q.depart not in latest or q.day > latest[q.depart].day:
                latest[q.depart] = q
        if len(latest) < self.cfg["monthly_min_samples"]:
            return None
        return Reference(
            "monthly",
            f"{p.depart.month}월 평균가",
            round(mean(q.price for q in latest.values())),
            len(latest),
        )

    def weekly_ref(self, p: Point) -> Reference | None:
        """같은 노선·출발일을 오늘 전 7일 동안 관측한 가격 평균."""
        since = p.day - timedelta(days=7)
        prev = [q for q in self.by_route_depart[(p.route, p.depart)] if since <= q.day < p.day]
        if len(prev) < self.cfg["weekly_min_days"]:
            return None
        return Reference(
            "weekly", KIND_LABEL["weekly"], round(mean(q.price for q in prev)), len(prev)
        )

    def yoy_ref(self, p: Point, years: int = 1) -> Reference | None:
        """작년(years=2면 재작년) 같은 출발 월 평균. 실측 우선, 없으면 기준치."""
        prev = _add_years(p.depart, -years)
        real = self.by_city_month.get((p.city, prev.year, prev.month), [])
        # 출발 90일 전 이내에 본 가격만 쓴다 (지금 수집 범위와 맞춤)
        per_depart: dict[date, list[int]] = defaultdict(list)
        for q in real:
            if 0 <= (q.depart - q.day).days <= 90:
                per_depart[q.depart].append(q.price)
        if len(per_depart) >= self.cfg["yoy_min_samples"]:
            avg = round(mean(min(v) for v in per_depart.values()))
            name = "작년" if years == 1 else "재작년"
            return Reference(
                "yoy", f"{name} 동기 평균가({prev.year}년 실측)", avg, len(per_depart), prev.year
            )
        return self._baseline_ref(p.city, prev.year, prev.month, years)

    def _baseline_ref(self, city: str, year: int, month: int, years: int) -> Reference | None:
        entry = self.baseline.get(city, {}).get(str(month)) or {}
        if not entry.get("source"):
            return None  # 출처 없는 값은 쓰지 않는다
        val = entry.get(f"avg_{year}")
        used = year
        if not val and years == 1:
            # 작년 기준치가 아직 없으면(예: 2027년 출발 vs 2026년) 가장 최근 기준치로 대체
            for y in (2025, 2024):
                if entry.get(f"avg_{y}"):
                    val, used = entry[f"avg_{y}"], y
                    break
        if not val:
            return None
        name = "작년" if years == 1 else "재작년"
        return Reference("yoy", f"{name} 동기 평균가(기준치 {used})", int(val), 0, used)

    # ---- 판정 ----
    def evaluate(self, p: Point) -> Evaluation:
        ev = Evaluation(p)
        for ref, key in (
            (self.monthly_ref(p), "monthly_drop_pct"),
            (self.weekly_ref(p), "weekly_drop_pct"),
            (self.yoy_ref(p), "yoy_drop_pct"),
        ):
            if ref is None:
                continue
            ev.refs.append(ref)
            if ref.drop_pct(p.price) >= self.cfg[key]:
                ev.triggered.append(ref)
        return ev

    def deals(self, today: date | None = None) -> list[Evaluation]:
        today = today or self.latest_day
        if today is None:
            return []
        out = []
        for p in self.current(today):
            if (p.depart - today).days < self.cfg["min_days_ahead"]:
                continue
            ev = self.evaluate(p)
            if ev.triggered:
                out.append(ev)
        out.sort(key=lambda e: -e.best.drop_pct(e.point.price))
        return out

    def verdict(self, price: int, refs: list[Reference]) -> str | None:
        """작년·재작년 동기 대비 저렴/보통/비쌈. 기준이 없으면 None(판단 보류)."""
        pool = [r for r in refs if r.kind == "yoy"]
        if not pool:
            return None
        ref = mean(r.value for r in pool)
        diff = (price - ref) / ref * 100
        band = self.cfg["verdict_band_pct"]
        if diff <= -band:
            return "cheap"
        if diff >= band:
            return "expensive"
        return "normal"

    def summary(self, today: date | None = None) -> dict:
        """노선·출발 월별 요약. 3단계 대시보드가 읽는다."""
        today = today or self.latest_day
        groups: dict[tuple[str, str, int, int], list[Point]] = defaultdict(list)
        for p in self.current(today):
            groups[(p.route, p.city, p.depart.year, p.depart.month)].append(p)
        rows = []
        for (route, city, y, m), pts in sorted(groups.items()):
            low = min(pts, key=lambda p: p.price)
            avg = round(mean(p.price for p in pts))
            probe = Point(low.day, route, city, date(y, m, 1), avg, low.source, None)
            by_year = {r.year: r for r in (self.yoy_ref(probe, 2), self.yoy_ref(probe, 1)) if r}
            last, prev2 = by_year.get(y - 1), by_year.get(y - 2)
            refs = list(by_year.values())
            rows.append(
                {
                    "route": route,
                    "city": city,
                    "month": f"{y}-{m:02d}",
                    "dates": len(pts),
                    "avg_krw": avg,
                    "min_krw": low.price,
                    "min_date": low.depart.isoformat(),
                    "last_year_krw": last.value if last else None,
                    "two_years_ago_krw": prev2.value if prev2 else None,
                    "reference_labels": [r.label for r in refs],
                    "verdict": self.verdict(avg, refs),
                }
            )
        return {
            "generated_for": today.isoformat() if today else None,
            "thresholds": {k: self.cfg[k] for k in DEFAULTS},
            "months": rows,
        }

    # ---- 대시보드 ----
    def _diff_pct(self, price: int, ref: Reference | None) -> float | None:
        return None if ref is None else round((price - ref.value) / ref.value * 100, 1)

    def price_level(self, price: int, refs: list[Reference]) -> str | None:
        """월 평균·최근 7일 평균 대비 지금 가격 수준. 기준이 하나도 없으면 None."""
        pool = [r for r in refs if r.kind in ("monthly", "weekly")]
        if not pool:
            return None
        diff = (price - mean(r.value for r in pool)) / mean(r.value for r in pool) * 100
        band = self.cfg["verdict_band_pct"]
        if diff <= -band:
            return "cheap"
        if diff >= band:
            return "expensive"
        return "normal"

    def current_table(self, today: date | None = None) -> list[dict]:
        """최신 수집분 출발일별 가격과 각 기준 대비 차이. 대시보드 가격표·판정에 쓴다."""
        today = today or self.latest_day
        if today is None:
            return []
        rows = []
        for p in self.current(today):
            ev = self.evaluate(p)
            by_kind = {r.kind: r for r in ev.refs}
            m, w, y = by_kind.get("monthly"), by_kind.get("weekly"), by_kind.get("yoy")
            rows.append(
                {
                    "route": p.route,
                    "city": p.city,
                    "depart": p.depart.isoformat(),
                    "price_krw": p.price,
                    "airline": p.airline,
                    "stops": p.stops,
                    "source": p.source,
                    "collected": p.day.isoformat(),
                    "monthly_avg_krw": m.value if m else None,
                    "monthly_diff_pct": self._diff_pct(p.price, m),
                    "weekly_avg_krw": w.value if w else None,
                    "weekly_diff_pct": self._diff_pct(p.price, w),
                    "yoy_avg_krw": y.value if y else None,
                    "yoy_label": y.label if y else None,
                    "yoy_diff_pct": self._diff_pct(p.price, y),
                    "level": self.price_level(p.price, ev.refs),
                    "verdict": self.verdict(p.price, ev.refs),
                    "deal": [r.kind for r in ev.triggered],
                }
            )
        return rows

    def trend(self) -> list[dict]:
        """수집일·도시·노선별 최저가(그날 본 앞으로의 출발편 중). 시세 추이 차트에 쓴다."""
        lows: dict[tuple[date, str, str], Point] = {}
        for p in self.points:
            if p.depart < p.day:
                continue
            k = (p.day, p.city, p.route)
            if k not in lows or p.price < lows[k].price:
                lows[k] = p
        return [
            {
                "day": day.isoformat(),
                "city": city,
                "route": route,
                "min_krw": p.price,
                "min_date": p.depart.isoformat(),
            }
            for (day, city, route), p in sorted(lows.items())
        ]

    def dashboard(self, today: date | None = None) -> dict:
        """analysis.json 전체: 월별 요약 + 출발일별 현재가 + 추이."""
        return {**self.summary(today), "current": self.current_table(today), "trend": self.trend()}

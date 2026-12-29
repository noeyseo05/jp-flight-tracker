"""출발일별 가격: 지금 가격과, 과거 어느 시점에 같은 출발일이 얼마였는지.

최저가끼리 비교하면 서로 다른 출발일을 비교하게 되므로, 리포트의 변동률은 모두 여기서
'지금도 그때도 가격이 잡힌 출발일'만 골라 계산한다.

- 지금 가격: history.json에서 노선별 마지막 수집분
- 과거 가격: ticks(가격이 바뀐 시점 기록)에서 그 시점 직전 값. ticks는 가격이 사라진 것은
  남기지 않으므로, 그 무렵(당일·전날) history에 있던 출발일만 인정한다
"""

from __future__ import annotations

import csv
from bisect import bisect_right
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median

from .models import QuoteFilter
from .storage import load_history

MIN_COMPARE = 3  # 같은 출발일이 이보다 적게 겹치면 변동률을 내지 않는다
SLACK = timedelta(minutes=20)  # 실행 시각이 조금 밀려도 'N시간 전'으로 인정
MAX_AGE = timedelta(hours=24)  # 노선의 마지막 수집이 이보다 오래되면 지금 가격으로 보지 않는다


def _parse_ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


@dataclass(frozen=True)
class Fare:
    route: str
    city: str
    depart: str  # YYYY-MM-DD
    price: int
    airline: str | None


@dataclass(frozen=True)
class MonthStat:
    month: str  # YYYY-MM
    median: int
    low: Fare
    dates: int


@dataclass(frozen=True)
class Change:
    pct: float | None  # 겹치는 출발일이 MIN_COMPARE보다 적으면 None
    dates: int


class Fares:
    def __init__(
        self,
        records: list[dict],
        ticks: dict[tuple[str, str], list[tuple[datetime, int]]],
        now: datetime,
        qfilter: QuoteFilter | None = None,
    ):
        qfilter = qfilter or QuoteFilter()
        self.now = now
        self.ticks = ticks
        self.seen: dict[tuple[str, str], set] = defaultdict(set)  # (노선, 출발일) → 본 날짜(UTC)
        last: dict[str, datetime] = {}
        rows = []
        for r in records:
            if not qfilter.allows(r.get("airline"), r.get("stops")):
                continue
            at = _parse_ts(r["collected_at"])
            rows.append((at, r))
            self.seen[(r["route"], r["depart_date"])].add(at.date())
            last[r["route"]] = max(last.get(r["route"], at), at)
        self.last = {k: v for k, v in last.items() if now - v <= MAX_AGE}
        today = now.astimezone(UTC).date().isoformat()
        self.current: dict[tuple[str, str], Fare] = {}
        for at, r in rows:
            if at != self.last.get(r["route"]) or r["depart_date"] < today:
                continue
            k = (r["route"], r["depart_date"])
            f = Fare(r["route"], r["city"], r["depart_date"], int(r["price_krw"]), r.get("airline"))
            if k not in self.current or f.price < self.current[k].price:
                self.current[k] = f

    def of(self, *, route: str | None = None, city: str | None = None) -> list[Fare]:
        return sorted(
            (
                f
                for f in self.current.values()
                if (route is None or f.route == route) and (city is None or f.city == city)
            ),
            key=lambda f: (f.depart, f.route),
        )

    def price_at(self, route: str, depart: str, at: datetime) -> int | None:
        """그 시점에 알려진 가격. 그 무렵 잡히지 않던 출발일이면 None."""
        day = at.astimezone(UTC).date()
        if not self.seen.get((route, depart), set()) & {day, day - timedelta(days=1)}:
            return None
        return self.last_tick(route, depart, at)

    def last_tick(self, route: str, depart: str, at: datetime) -> int | None:
        hist = self.ticks.get((route, depart), [])
        i = bisect_right(hist, at, key=lambda t: t[0])
        return hist[i - 1][1] if i else None

    def months(self, route: str) -> list[MonthStat]:
        groups: dict[str, list[Fare]] = defaultdict(list)
        for f in self.of(route=route):
            groups[f.depart[:7]].append(f)
        return [
            MonthStat(
                month,
                round(median(f.price for f in fs)),
                min(fs, key=lambda f: (f.price, f.depart)),
                len(fs),
            )
            for month, fs in sorted(groups.items())
        ]

    def basket(self, fares: list[Fare], delta: timedelta) -> list[tuple[Fare, int]]:
        """delta 전에도 가격이 잡혀 있던 출발일과 그때 가격."""
        out = []
        for f in fares:
            old = self.price_at(f.route, f.depart, self.last[f.route] - delta + SLACK)
            if old:
                out.append((f, old))
        return out

    def change(self, fares: list[Fare], delta: timedelta) -> Change:
        """같은 출발일들의 평균 가격이 delta 전보다 몇 % 움직였는지."""
        pairs = self.basket(fares, delta)
        if len(pairs) < MIN_COMPARE:
            return Change(None, len(pairs))
        then = sum(old for _, old in pairs)
        return Change((sum(f.price for f, _ in pairs) - then) / then * 100, len(pairs))

    def trend(self, city: str, delta: timedelta) -> tuple[list[tuple[datetime, float]], int]:
        """delta 전을 0%로 둔 가격 흐름과 비교한 출발일 수. 마지막 값은 change()와 같다."""
        pairs = self.basket(self.of(city=city), delta)
        if len(pairs) < MIN_COMPARE:
            return [], len(pairs)
        base = sum(old for _, old in pairs)
        end = max(self.last[f.route] for f, _ in pairs)
        start = end - delta + SLACK
        moves = {
            t for f, _ in pairs for t, _p in self.ticks[(f.route, f.depart)] if start < t < end
        }
        pts = [(start, 0.0)]
        for t in sorted(moves):
            total = sum(self.last_tick(f.route, f.depart, t) or old for f, old in pairs)
            pts.append((t, (total - base) / base * 100))
        pts.append((end, (sum(f.price for f, _ in pairs) - base) / base * 100))
        return pts, len(pairs)


def load_ticks(data_dir: Path, now: datetime, months: int = 3) -> dict:
    out: dict[tuple[str, str], list[tuple[datetime, int]]] = defaultdict(list)
    first = now.astimezone(UTC)
    index = first.year * 12 + first.month - 1
    for i in range(index - months + 1, index + 1):
        path = data_dir / "ticks" / f"{i // 12:04d}-{i % 12 + 1:02d}.csv"
        if not path.exists():
            continue
        with open(path, encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                try:
                    out[(r["route"], r["depart_date"])].append(
                        (_parse_ts(r["collected_at"]), int(r["price_krw"]))
                    )
                except (KeyError, ValueError):
                    continue
    for v in out.values():
        v.sort()
    return out


def load_fares(data_dir: Path, now: datetime, qfilter: QuoteFilter | None = None) -> Fares:
    records = load_history(data_dir / "history.json")["records"]
    return Fares(records, load_ticks(data_dir, now), now, qfilter)

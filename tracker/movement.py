"""시세 변동 기록과 정기 리포트.

수집할 때마다 두 가지를 월별 CSV에 덧붙인다 (append-only라 git diff가 작다).

- data/series/YYYY-MM.csv: 실행마다 노선별 요약. scope=all(전체 출발일), 출발 월(YYYY-MM),
  항공사(air:<IATA 코드>)별로 최저가·최저가 출발일·평균가·출발일 수.
- data/ticks/YYYY-MM.csv: 노선·출발일 가격이 직전 관측과 달라졌을 때만 한 줄. 마지막 가격은
  data/ticks/latest.json에 둔다.

Discord 리포트의 월별 가격과 변동률은 fares.py가 같은 출발일끼리 비교해 계산한다.

history.json(하루 한 건)은 그대로 두므로 대시보드·분석 코드는 영향을 받지 않는다.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from statistics import mean
from typing import Any

from .fares import Change, Fares
from .models import AIRLINE_NAMES, Quote, airline_codes
from .storage import read_json, write_json_atomic

KST = timezone(timedelta(hours=9))
SERIES_FIELDS = [
    "collected_at",
    "route",
    "city",
    "scope",
    "dates",
    "min_krw",
    "min_date",
    "avg_krw",
]
TICK_FIELDS = ["collected_at", "route", "depart_date", "price_krw", "prev_krw", "source"]

DEFAULTS: dict[str, Any] = {
    "active_months": [12, 1, 2],  # 정기 리포트를 보낼 달 (한국 시간 기준)
    "summary_every_hours": 3,  # 변동 요약 간격. 0이면 끔
    "daily_hour_kst": 9,  # 일간 요약 시각
    "weekly_weekday": 0,  # 주간 요약 요일 (0=월)
    "instant_move_pct": 5,  # 노선·항공사별 최저가가 직전 실행보다 이만큼 움직이면 즉시 알림
    "instant_cooldown_hours": 3,  # 같은 노선·항공사 즉시 알림 최소 간격
}


def _ts(dt: datetime) -> str:
    return dt.astimezone(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _append_csv(path: Path, fields: list[str], rows: list[dict]) -> None:
    if not rows:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    if new:
        w.writeheader()
    w.writerows(rows)
    with open(path, "a", encoding="utf-8", newline="") as fh:
        fh.write(buf.getvalue())


# ---------------------------------------------------------------- 기록


def best_by_date(quotes: list[Quote]) -> dict[tuple[str, str], Quote]:
    """(노선, 출발일)마다 최저가 한 건."""
    best: dict[tuple[str, str], Quote] = {}
    for q in quotes:
        k = (q.route, q.depart_date)
        if k not in best or q.price_krw < best[k].price_krw:
            best[k] = q
    return best


AIR_PREFIX = "air:"


def airline_key(airline: str | None) -> str | None:
    """Quote.airline('KE', 'Korean Air', '제주항공, 진에어')을 scope용 코드로. 모르면 None."""
    codes = airline_codes(airline)
    return "+".join(sorted(codes)) if codes else None


def series_rows(quotes: list[Quote], collected_at: str) -> list[dict]:
    groups: dict[tuple[str, str, str], list[Quote]] = defaultdict(list)
    for q in best_by_date(quotes).values():
        groups[(q.route, q.city, "all")].append(q)
        groups[(q.route, q.city, q.depart_date[:7])].append(q)
        if code := airline_key(q.airline):
            groups[(q.route, q.city, AIR_PREFIX + code)].append(q)
    rows = []
    for (route, city, scope), qs in sorted(groups.items()):
        low = min(qs, key=lambda q: (q.price_krw, q.depart_date))
        rows.append(
            {
                "collected_at": collected_at,
                "route": route,
                "city": city,
                "scope": scope,
                "dates": len(qs),
                "min_krw": low.price_krw,
                "min_date": low.depart_date,
                "avg_krw": round(mean(q.price_krw for q in qs)),
            }
        )
    return rows


def record(data_dir: Path, quotes: list[Quote], now: datetime) -> tuple[int, int]:
    """series와 ticks에 이번 실행을 덧붙인다. 반환: (series 행 수, 바뀐 가격 수)."""
    stamp = _ts(now)
    month = now.astimezone(UTC).strftime("%Y-%m")
    srows = series_rows(quotes, stamp)
    _append_csv(data_dir / "series" / f"{month}.csv", SERIES_FIELDS, srows)

    latest_path = data_dir / "ticks" / "latest.json"
    latest: dict[str, int] = read_json(latest_path, {})
    today = now.astimezone(UTC).date().isoformat()
    ticks = []
    for (route, depart), q in sorted(best_by_date(quotes).items()):
        key = f"{route}|{depart}"
        prev = latest.get(key)
        if prev != q.price_krw:
            ticks.append(
                {
                    "collected_at": stamp,
                    "route": route,
                    "depart_date": depart,
                    "price_krw": q.price_krw,
                    "prev_krw": "" if prev is None else prev,
                    "source": q.source,
                }
            )
            latest[key] = q.price_krw
    _append_csv(data_dir / "ticks" / f"{month}.csv", TICK_FIELDS, ticks)
    latest = {k: v for k, v in latest.items() if k.split("|", 1)[1] >= today}
    if quotes or latest_path.exists():
        write_json_atomic(latest_path, dict(sorted(latest.items())))
    return len(srows), len(ticks)


# ---------------------------------------------------------------- 읽기·계산


@dataclass(frozen=True)
class SeriesPoint:
    at: datetime
    route: str
    city: str
    scope: str
    dates: int
    min_krw: int
    min_date: str
    avg_krw: int


def load_series(data_dir: Path, now: datetime, months: int = 2) -> list[SeriesPoint]:
    """최근 months개 월 파일을 읽는다 (7일 비교에 지난달 파일이 필요할 수 있음)."""
    out = []
    first = now.astimezone(UTC).replace(day=1)
    names = []
    for i in range(months):
        y, m = first.year, first.month - i
        while m <= 0:
            y, m = y - 1, m + 12
        names.append(f"{y:04d}-{m:02d}.csv")
    for name in reversed(names):
        path = data_dir / "series" / name
        if not path.exists():
            continue
        with open(path, encoding="utf-8", newline="") as fh:
            for r in csv.DictReader(fh):
                try:
                    out.append(
                        SeriesPoint(
                            _parse_ts(r["collected_at"]),
                            r["route"],
                            r["city"],
                            r["scope"],
                            int(r["dates"]),
                            int(r["min_krw"]),
                            r["min_date"],
                            int(r["avg_krw"]),
                        )
                    )
                except (KeyError, ValueError):
                    continue
    out.sort(key=lambda p: (p.at, p.route, p.scope))
    return out


def pct(new: int, old: int | None) -> float | None:
    if not old:
        return None
    return (new - old) / old * 100


class Movement:
    def __init__(self, points: list[SeriesPoint], scope: str = "all"):
        self.by_route: dict[str, list[SeriesPoint]] = defaultdict(list)
        for p in points:
            if p.scope == scope:
                self.by_route[p.route].append(p)
        # 항공사별 시계열 (scope=air:<코드>). 리포트와 큰 변동 알림은 이것을 쓴다
        self.airlines: dict[str, Movement] = {}
        if scope == "all":
            n = len(AIR_PREFIX)
            codes = sorted({p.scope[n:] for p in points if p.scope.startswith(AIR_PREFIX)})
            self.airlines = {c: Movement(points, AIR_PREFIX + c) for c in codes}

    def airlines_now(self, route: str) -> list[tuple[str, SeriesPoint]]:
        """이번 실행(노선의 마지막 관측)에 가격이 있는 항공사와 그 관측, 싼 순."""
        cur = self.latest(route)
        if not cur:
            return []
        out = []
        for code, am in self.airlines.items():
            p = am.latest(route)
            if p and p.at == cur.at:
                out.append((code, p))
        return sorted(out, key=lambda cp: (cp[1].min_krw, cp[0]))

    def routes(self) -> list[str]:
        order = list(CITY_KO)
        return sorted(
            self.by_route,
            key=lambda r: (
                order.index(c) if (c := self.by_route[r][-1].city) in order else 99,
                r,
            ),
        )

    def latest(self, route: str) -> SeriesPoint | None:
        pts = self.by_route.get(route)
        return pts[-1] if pts else None

    def previous(self, route: str) -> SeriesPoint | None:
        pts = self.by_route.get(route, [])
        return pts[-2] if len(pts) >= 2 else None


# ---------------------------------------------------------------- Discord embed

CITY_KO = {"tokyo": "도쿄", "osaka": "오사카", "fukuoka": "후쿠오카", "sapporo": "삿포로"}
COLOR_SUMMARY = 0x3498DB
COLOR_UP = 0xE74C3C
COLOR_DOWN = 0x2ECC71


def fmt_pct(v: float | None) -> str:
    if v is None:
        return "비교 없음"
    if abs(v) < 0.05:
        return "변동 없음"
    return f"{'▲' if v > 0 else '▼'}{abs(v):.1f}%"


def md(d: str) -> str:
    return f"{int(d[5:7])}/{int(d[8:10])}"


def airline_name(code: str) -> str:
    return "+".join(AIRLINE_NAMES[c][-1] if c in AIRLINE_NAMES else c for c in code.split("+"))


def fmt_man(won: int) -> str:
    """178,240 → '17.8만'."""
    return f"{won / 10_000:.1f}만"


def _route_name(city: str, route: str) -> str:
    return f"{CITY_KO.get(city, city)} {route}"


def _change_text(label: str, c: Change) -> str:
    if c.pct is None:
        return f"{label} 비교 부족({c.dates}일)"
    return f"{label} **{fmt_pct(c.pct)}**({c.dates}일)"


def _changes(fares: Fares, route: str, deltas: list[tuple[str, timedelta]]) -> str:
    fs = fares.of(route=route)
    return " · ".join(_change_text(label, fares.change(fs, d)) for label, d in deltas)


def _month_line(s) -> str:
    code = airline_key(s.low.airline)
    where = md(s.low.depart) + (f" {airline_name(code)}" if code else "")
    label = f"{int(s.month[5:])}월"
    if s.dates == 1:
        return f"{label} {fmt_man(s.low.price)} ({where}) · 하루만 잡힘"
    return (
        f"{label} 중간 **{fmt_man(s.median)}** · 최저 {fmt_man(s.low.price)} ({where}) "
        f"· {s.dates}일"
    )


def _route_fields(
    m: Movement, fares: Fares, deltas: list[tuple[str, timedelta]], months: bool = True
) -> list[dict]:
    fields = []
    for route in m.routes():
        lines = [_month_line(s) for s in fares.months(route)]
        if not lines:
            value = "대상 항공사 직항 가격 없음"
        else:
            change = _changes(fares, route, deltas)
            value = "\n".join([*lines, f"변동 {change}"]) if months else change
        city = m.latest(route).city
        fields.append({"name": _route_name(city, route), "value": value[:1024], "inline": False})
    return fields


NOTE_MONTH = (
    "직항 편도, 출발 월별 중간 가격과 최저가(만원)입니다. 끝의 날짜 수는 그 달에 가격이 잡힌 "
    "출발일 수입니다."
)
NOTE_CHANGE = "변동은 두 시점에 모두 가격이 있는 같은 출발일끼리 비교했고, 괄호는 그 날짜 수입니다."
DAY = ("24시간", timedelta(days=1))
WEEK = ("7일", timedelta(days=7))
MONTH = ("28일", timedelta(days=28))


def _report(title: str, note: str, fields: list[dict], kind: str, now: datetime) -> dict:
    return {
        "title": title,
        "description": note,
        "color": COLOR_SUMMARY,
        "fields": fields,
        "footer": {"text": f"jp-flight-tracker · {kind}"},
        "timestamp": _ts(now),
    }


def summary_embed(m: Movement, fares: Fares, now: datetime) -> dict:
    return _report(
        f"시세 요약 ({now.astimezone(KST):%m/%d %H시})",
        f"{NOTE_MONTH}\n{NOTE_CHANGE}",
        _route_fields(m, fares, [DAY]),
        "시세 요약",
        now,
    )


def daily_embed(m: Movement, fares: Fares, now: datetime) -> dict:
    return _report(
        f"일간 시세 요약 ({now.astimezone(KST):%m/%d})",
        f"{NOTE_MONTH}\n{NOTE_CHANGE}",
        _route_fields(m, fares, [DAY, WEEK]),
        "일간 요약",
        now,
    )


def weekly_embed(m: Movement, fares: Fares, now: datetime) -> dict:
    """월별 가격은 함께 가는 일간 요약에 있으므로 변동만 싣는다."""
    return _report(
        f"주간 시세 변동 ({now.astimezone(KST):%m/%d})",
        NOTE_CHANGE,
        _route_fields(m, fares, [WEEK, MONTH], months=False),
        "주간 요약",
        now,
    )


def attach_charts(
    embeds: list[dict], kinds: list[str], fares: Fares
) -> tuple[list[dict], dict[str, bytes]]:
    """정기 리포트에 그래프를 붙인다. 반환: (그래프를 더한 embed 목록, 파일명 → PNG).

    요약·일간에는 출발일별 가격, 일간에는 7일 흐름, 주간에는 28일 흐름을 붙인다.
    """
    from . import charts

    out: list[dict] = []
    files: dict[str, bytes] = {}

    def add(name: str, png: bytes | None) -> dict:
        if not png:
            return {}
        files[name] = png
        return {"image": {"url": f"attachment://{name}"}}

    for embed, kind in zip(embeds, kinds, strict=True):
        kind = kind.removeprefix("forced:")
        if kind in ("summary", "daily"):
            embed = {**embed, **add("prices.png", charts.price_chart(fares))}
        elif kind == "weekly":
            embed = {**embed, **add("trend28.png", charts.trend_chart(fares, 28))}
        out.append(embed)
        if kind == "daily" and (image := add("trend7.png", charts.trend_chart(fares, 7))):
            out.append({"color": COLOR_SUMMARY, **image})
    return out, files


@dataclass(frozen=True)
class InstantMove:
    airline: str
    cur: SeriesPoint
    depart: str
    old_krw: int
    new_krw: int

    @property
    def change(self) -> float:
        return pct(self.new_krw, self.old_krw)

    @property
    def key(self) -> str:
        return f"{self.cur.route}:{self.airline}"


def instant_moves(m: Movement, fares: Fares, threshold: float) -> list[InstantMove]:
    """항공사별 최저가 출발일의 가격이 직전 실행보다 threshold% 이상 움직인 노선.

    최저가가 내렸으면 지금 최저가 출발일, 올랐으면 직전 최저가 출발일의 가격을 두 시점에서
    비교한다. 싼 날짜가 새로 잡히거나 사라졌을 뿐이면 가격 변동이 아니므로 알리지 않는다.
    """
    out = []
    for r in m.routes():
        for code, cur in m.airlines_now(r):
            prev = m.airlines[code].previous(r)
            if not prev:
                continue
            # 직전 관측이 너무 오래됐으면(수집 공백, 그 항공사가 잠시 빠짐) 비교하지 않는다
            if cur.at - prev.at > timedelta(hours=4):
                continue
            depart = cur.min_date if cur.min_krw < prev.min_krw else prev.min_date
            old = fares.price_at(r, depart, prev.at)
            new = fares.current.get((r, depart))
            if not old or not new:
                continue
            mv = InstantMove(code, cur, depart, old, new.price)
            if abs(mv.change) >= threshold:
                out.append(mv)
    return out


def instant_embed(mv: InstantMove) -> dict:
    down = mv.change < 0
    return {
        "title": (
            f"{_route_name(mv.cur.city, mv.cur.route)} {airline_name(mv.airline)} "
            f"{md(mv.depart)} 출발 {'급락' if down else '급등'} {fmt_pct(mv.change)}"
        ),
        "description": f"{mv.old_krw:,}원 → **{mv.new_krw:,}원** (같은 출발일, 직전 수집 대비)",
        "color": COLOR_DOWN if down else COLOR_UP,
        "footer": {"text": "jp-flight-tracker · 큰 변동"},
        "timestamp": _ts(mv.cur.at),
    }


# ---------------------------------------------------------------- 무엇을 보낼지


@dataclass
class Plan:
    embeds: list[dict]
    kinds: list[str]  # summary | daily | weekly | instant:<route>:<항공사>
    state: dict


def plan_reports(
    m: Movement, fares: Fares, now: datetime, state: dict, settings: dict | None = None
) -> Plan:
    """이번 실행에 보낼 리포트를 고른다. 보낸 뒤 state를 저장해야 반복되지 않는다.

    - 3시간 요약: 한국 시간 0·3·6…시 구간마다 첫 실행에서 1회
    - 일간: daily_hour_kst 이후 그날 첫 실행 (그 구간의 3시간 요약을 대신함)
    - 주간: weekly_weekday의 일간 시각 이후 그 주 첫 실행 (일간과 같은 메시지로)
    - 큰 변동: 항공사별 최저가 출발일의 가격이 직전 실행 대비 instant_move_pct 이상,
      노선·항공사별 쿨다운
    """
    cfg = {**DEFAULTS, **(settings or {})}
    st = dict(state)
    st.setdefault("instant", {})
    st["instant"] = dict(st["instant"])
    embeds: list[dict] = []
    kinds: list[str] = []
    local = now.astimezone(KST)
    if not m.routes():
        return Plan(embeds, kinds, st)

    periodic = local.month in cfg["active_months"]
    if periodic:
        day_key = local.date().isoformat()
        week_key = f"{local.isocalendar().year}-W{local.isocalendar().week:02d}"
        daily_due = local.hour >= cfg["daily_hour_kst"] and st.get("daily") != day_key
        weekly_due = (
            local.weekday() == cfg["weekly_weekday"]
            and local.hour >= cfg["daily_hour_kst"]
            and st.get("weekly") != week_key
        )
        every = cfg["summary_every_hours"]
        slot_key = f"{day_key}T{(local.hour // every) * every:02d}" if every else None
        if weekly_due:
            embeds.append(weekly_embed(m, fares, now))
            kinds.append("weekly")
            st["weekly"] = week_key
        if daily_due:
            embeds.append(daily_embed(m, fares, now))
            kinds.append("daily")
            st["daily"] = day_key
        if slot_key and st.get("summary") != slot_key:
            if not daily_due:
                embeds.append(summary_embed(m, fares, now))
                kinds.append("summary")
            st["summary"] = slot_key

    # 큰 변동은 특가처럼 1년 내내 보낸다
    cooldown = timedelta(hours=cfg["instant_cooldown_hours"])
    for mv in instant_moves(m, fares, cfg["instant_move_pct"]):
        last = st["instant"].get(mv.key)
        if last and mv.cur.at - _parse_ts(last) < cooldown:
            continue
        embeds.append(instant_embed(mv))
        kinds.append(f"instant:{mv.key}")
        st["instant"][mv.key] = _ts(mv.cur.at)
    return Plan(embeds, kinds, st)


# ---------------------------------------------------------------- 수집 상태 경고

SOURCE_KO = {"travelpayouts": "Travelpayouts API", "google_flights": "Google Flights 조회"}
COLOR_WARN = 0xF39C12
HEALTH_DEFAULTS = {"health_fail_runs": 3, "health_repeat_hours": 24}


def plan_health(runs: dict, now: datetime, state: dict, settings: dict | None = None) -> Plan:
    """소스가 연속 health_fail_runs회 실패하면 경고, 실패가 이어지면 health_repeat_hours마다 다시,
    복구되면 한 번 알린다. state["health"][소스] = {"alerted_at": ...}."""
    cfg = {**HEALTH_DEFAULTS, **(settings or {})}
    st = dict(state)
    hs = dict(st.get("health") or {})
    embeds: list[dict] = []
    kinds: list[str] = []
    for name, info in sorted((runs.get("source_health") or {}).items()):
        fails = int(info.get("consecutive_failures", 0))
        label = SOURCE_KO.get(name, name)
        alerted = (hs.get(name) or {}).get("alerted_at")
        if fails >= cfg["health_fail_runs"]:
            due = not alerted or now - _parse_ts(alerted) >= timedelta(
                hours=cfg["health_repeat_hours"]
            )
            if due:
                fallback = (
                    "Travelpayouts 값만으로 계속 수집합니다."
                    if name != "travelpayouts"
                    else "다른 소스로 폴백을 시도합니다."
                )
                embeds.append(
                    {
                        "title": f"⚠️ {label} 실패 ({fails}회 연속)",
                        "description": f"{fallback}\n마지막 오류: {info.get('last_error') or '-'}",
                        "color": COLOR_WARN,
                        "footer": {"text": "jp-flight-tracker · 수집 상태"},
                        "timestamp": _ts(now),
                    }
                )
                kinds.append(f"health:{name}")
                hs[name] = {"alerted_at": _ts(now)}
        elif fails == 0 and alerted:
            embeds.append(
                {
                    "title": f"✅ {label} 복구",
                    "description": "다시 정상적으로 수집하고 있습니다.",
                    "color": COLOR_DOWN,
                    "footer": {"text": "jp-flight-tracker · 수집 상태"},
                    "timestamp": _ts(now),
                }
            )
            kinds.append(f"recovered:{name}")
            hs.pop(name, None)
    st["health"] = hs
    return Plan(embeds, kinds, st)

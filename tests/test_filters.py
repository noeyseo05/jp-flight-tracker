from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

from tracker import movement
from tracker.collector import collect
from tracker.models import Quote, QuoteFilter, Route, airline_codes
from tracker.sources.base import FillResult, PriceSource
from tracker.sources.google_flights import cheapest_quote

F = QuoteFilter(frozenset({"MM", "7C", "LJ", "KE"}), direct_only=True)
ROUTE = Route("ICN-NRT", "ICN", "NRT", "tokyo")


def test_airline_codes_from_codes_and_names():
    assert airline_codes("7C") == {"7C"}
    assert airline_codes("Jeju Air") == {"7C"}
    assert airline_codes("제주항공, 진에어") == {"7C", "LJ"}
    assert airline_codes("Peach Aviation") == {"MM"}
    assert airline_codes("T'way Air") == {"TW"}
    assert airline_codes(None) == set()


def test_filter_airlines_and_direct():
    assert F.allows("KE", 0)
    assert not F.allows("KE", 1)  # 경유
    assert not F.allows("KE", None)  # 경유 정보 없음
    assert not F.allows("TW", 0)  # 대상 외 항공사
    assert not F.allows("Korean Air, Asiana", 0)  # 공동 운항 중 대상 외 포함
    assert QuoteFilter().allows("ZZ", 3)  # 조건 없음
    assert QuoteFilter.from_settings({"filters": {"airlines": ["mm"], "direct_only": True}}) == (
        QuoteFilter(frozenset({"MM"}), True)
    )


def test_google_cheapest_respects_filter():
    flights = [
        SimpleNamespace(price=90_000, airlines=["T'way Air"], flights=[1]),
        SimpleNamespace(price=95_000, airlines=["Jeju Air"], flights=[1, 2]),  # 경유
        SimpleNamespace(price=120_000, airlines=["Jin Air"], flights=[1]),
    ]
    q = cheapest_quote(flights, ROUTE, date(2027, 1, 10), F)
    assert (q.price_krw, q.airline, q.stops) == (120_000, "Jin Air", 0)


class Primary(PriceSource):
    name = "travelpayouts"

    def __init__(self, quotes):
        super().__init__({})
        self.quotes = quotes

    def available(self):
        return True, ""

    def fetch(self, route, start, end):
        return self.quotes


class Filler(PriceSource):
    name = "google_flights"

    def __init__(self, fail=False):
        super().__init__({})
        self.asked, self.fail = [], fail

    def available(self):
        return True, ""

    def fetch(self, route, start, end):
        return []

    def fetch_dates(self, route, dates):
        self.asked.append(dates)
        if self.fail:
            return FillResult([], [f"{d}: blocked" for d in dates], len(dates))
        return FillResult(
            [
                Quote(route.id, route.city, d.isoformat(), 150_000, self.name, "KE", 0)
                for d in dates
            ],
            [],
            len(dates),
        )


TODAY = date(2026, 12, 18)


def test_gap_fill_only_missing_dates_and_rotates():
    have = [Quote("ICN-NRT", "tokyo", "2026-12-19", 100_000, "travelpayouts", "7C", 0)]
    other = [Quote("ICN-NRT", "tokyo", "2026-12-20", 80_000, "travelpayouts", "TW", 0)]
    f = Filler()
    rep = collect([ROUTE], [Primary(have + other)], TODAY, 10, F, filler=f, fill_per_route=3)
    asked = f.asked[0]
    assert date(2026, 12, 19) not in asked and len(asked) == 3
    assert date(2026, 12, 20) in asked  # 대상 외 항공사만 있던 날짜는 빈 날짜
    r = rep.results[0]
    assert len(r.quotes) == 4 and r.source == "travelpayouts"
    assert rep.filled == {"ICN-NRT": 3}
    assert not rep.health["google_flights"].failed

    f2 = Filler()
    collect([ROUTE], [Primary(have)], TODAY, 10, F, filler=f2, fill_per_route=3, rotation=1)
    assert f2.asked[0] != asked  # 다음 실행은 다른 날짜


def test_gap_fill_failure_is_recorded_not_raised():
    have = [Quote("ICN-NRT", "tokyo", "2026-12-19", 100_000, "travelpayouts", "7C", 0)]
    rep = collect([ROUTE], [Primary(have)], TODAY, 10, F, filler=Filler(fail=True))
    assert rep.results[0].ok
    assert rep.health["google_flights"].failed
    assert not rep.health["travelpayouts"].failed


NOW = datetime(2026, 12, 18, 3, 17, tzinfo=UTC)


def runs(fails, err="blocked"):
    return {"source_health": {"google_flights": {"consecutive_failures": fails, "last_error": err}}}


def test_health_alert_after_3_failures_repeat_daily_and_recover():
    assert movement.plan_health(runs(2), NOW, {}).kinds == []
    p = movement.plan_health(runs(3), NOW, {})
    assert p.kinds == ["health:google_flights"]
    assert "Travelpayouts 값만으로" in p.embeds[0]["description"]
    assert movement.plan_health(runs(4), NOW + timedelta(hours=1), p.state).kinds == []
    again = movement.plan_health(runs(27), NOW + timedelta(hours=24), p.state)
    assert again.kinds == ["health:google_flights"]
    rec = movement.plan_health(runs(0), NOW + timedelta(hours=25), again.state)
    assert rec.kinds == ["recovered:google_flights"]
    assert movement.plan_health(runs(0), NOW + timedelta(hours=26), rec.state).kinds == []


def test_google_stops_after_consecutive_errors(monkeypatch):
    from tracker.sources import google_flights as gf

    src = gf.GoogleFlightsSource({"google_flights": {"delay_seconds": 0, "stop_after_errors": 2}})
    calls = []

    def boom(route, depart):
        calls.append(depart)
        raise RuntimeError("blocked")

    monkeypatch.setattr(src, "_search", boom)
    days = [date(2027, 1, d) for d in range(1, 6)]
    r1 = src.fetch_dates(ROUTE, days)
    r2 = src.fetch_dates(ROUTE, days)  # 다음 노선도 건너뜀
    assert len(calls) == 2 and r1.attempts == 2 and r2.attempts == 0


def test_settings_exclude_peach():
    from tracker.config import load_config

    f = QuoteFilter.from_settings(load_config().settings)
    assert f.airlines == frozenset({"7C", "LJ", "KE"}) and f.direct_only
    assert not f.allows("MM", 0)

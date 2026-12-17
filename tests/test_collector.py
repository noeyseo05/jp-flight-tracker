from datetime import date

from tracker.collector import collect
from tracker.models import Quote, Route
from tracker.sources.base import PriceSource, SourceError, cheapest_per_date

ROUTES = [Route("ICN-NRT", "ICN", "NRT", "tokyo"), Route("ICN-FUK", "ICN", "FUK", "fukuoka")]


class Fake(PriceSource):
    def __init__(self, name, behavior, available=True):
        super().__init__({})
        self.name, self.behavior, self._available = name, behavior, available
        self.calls = []

    def available(self):
        return (self._available, "" if self._available else "no token")

    def fetch(self, route, start, end):
        self.calls.append(route.id)
        b = self.behavior.get(route.id, "empty")
        if b == "error":
            raise SourceError("boom")
        if b == "crash":
            raise RuntimeError("bug")
        if b == "empty":
            return []
        return [Quote(route.id, route.city, start.isoformat(), b, self.name)]


def test_primary_success_skips_fallback():
    p = Fake("p", {"ICN-NRT": 100, "ICN-FUK": 200})
    f = Fake("f", {})
    rep = collect(ROUTES, [p, f], date(2026, 12, 18), 90)
    assert [r.source for r in rep.results] == ["p", "p"]
    assert f.calls == []


def test_fallback_on_error_empty_and_crash():
    p = Fake("p", {"ICN-NRT": "error", "ICN-FUK": "crash"})
    f = Fake("f", {"ICN-NRT": 300})
    rep = collect(ROUTES, [p, f], date(2026, 12, 18), 90)
    nrt, fuk = rep.results
    assert nrt.source == "f" and nrt.quotes[0].price_krw == 300
    assert not fuk.ok and len(fuk.errors) == 2
    assert rep.failed_routes == ["ICN-FUK"]


def test_unavailable_source_is_skipped():
    p = Fake("p", {"ICN-NRT": 100}, available=False)
    f = Fake("f", {"ICN-NRT": 120, "ICN-FUK": 130})
    rep = collect(ROUTES, [p, f], date(2026, 12, 18), 90)
    assert rep.skipped_sources == {"p": "no token"}
    assert p.calls == [] and all(r.source == "f" for r in rep.results)


def test_cheapest_per_date():
    qs = [
        Quote("R", "c", "2027-01-01", 300, "s"),
        Quote("R", "c", "2027-01-01", 200, "s"),
        Quote("R", "c", "2027-01-02", 250, "s"),
    ]
    assert [q.price_krw for q in cheapest_per_date(qs)] == [200, 250]

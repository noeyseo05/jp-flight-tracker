from dataclasses import dataclass, field
from datetime import date

from tracker.models import Route
from tracker.sources.google_flights import cheapest_quote

ROUTE = Route("ICN-KIX", "ICN", "KIX", "osaka")


@dataclass
class F:
    price: object
    airlines: list = field(default_factory=list)
    flights: list = field(default_factory=list)


def test_cheapest_quote_picks_min_valid_price():
    q = cheapest_quote(
        [F(200000, ["A"], [1]), F(0), F("x"), F(150000, ["B", "C"], [1, 2])],
        ROUTE,
        date(2027, 1, 10),
    )
    assert q.price_krw == 150000 and q.airline == "B, C" and q.stops == 1
    assert q.depart_date == "2027-01-10" and q.source == "google_flights"


def test_cheapest_quote_none_when_empty():
    assert cheapest_quote([], ROUTE, date(2027, 1, 10)) is None

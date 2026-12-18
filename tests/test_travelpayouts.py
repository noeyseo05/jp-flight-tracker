import json
from datetime import date
from pathlib import Path

import pytest

from tracker.models import Route
from tracker.sources.base import SourceError
from tracker.sources.travelpayouts import months_between, parse_response

FIX = Path(__file__).parent / "fixtures"
ROUTE = Route("ICN-NRT", "ICN", "NRT", "tokyo")


def load(name):
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def test_parse_filters_airport_range_and_bad_items():
    quotes = parse_response(
        load("travelpayouts_synthetic.json"), ROUTE, date(2027, 1, 1), date(2027, 3, 31), "krw"
    )
    # HND 항목, 가격 오류 항목, 기간 밖 항목은 제외
    assert sorted(q.price_krw for q in quotes) == [175000, 189000]
    assert all(q.route == "ICN-NRT" and q.source == "travelpayouts" for q in quotes)
    assert quotes[0].depart_date == "2027-01-15"


def test_parse_rejects_failure_and_currency_mismatch():
    with pytest.raises(SourceError):
        parse_response(
            {"success": False, "error": "unauthorized"},
            ROUTE,
            date(2027, 1, 1),
            date(2027, 3, 31),
            "krw",
        )
    payload = load("travelpayouts_synthetic.json") | {"currency": "rub"}
    with pytest.raises(SourceError):
        parse_response(payload, ROUTE, date(2027, 1, 1), date(2027, 3, 31), "krw")


def test_months_between_crosses_year():
    assert months_between(date(2026, 12, 18), date(2027, 3, 17)) == [
        "2026-12",
        "2027-01",
        "2027-02",
        "2027-03",
    ]


def test_real_fixtures_parse_if_present():
    """PR 실행에서 받은 실제 응답이 있으면 파서가 깨지지 않는지 확인."""
    for path in FIX.glob("travelpayouts_ICN-*.json"):
        parse_response(
            json.loads(path.read_text(encoding="utf-8")),
            ROUTE,
            date(2000, 1, 1),
            date(2100, 1, 1),
            "krw",
        )


def test_parse_applies_airline_and_direct_filter():
    from tracker.models import QuoteFilter

    qf = QuoteFilter(frozenset({"7C", "KE"}), direct_only=True)
    quotes = parse_response(
        load("travelpayouts_synthetic.json"), ROUTE, date(2027, 1, 1), date(2027, 3, 31), "krw", qf
    )
    assert [(q.airline, q.price_krw) for q in quotes] == [("7C", 189000)]  # TW 제외

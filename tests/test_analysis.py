from datetime import date, timedelta

from tracker.analysis import Analyzer, to_points

TODAY = date(2026, 12, 20)


def rec(day, depart, price, route="ICN-NRT", city="tokyo", source="travelpayouts"):
    return {
        "collected_at": f"{day.isoformat()}T00:17:00Z",
        "route": route,
        "city": city,
        "depart_date": depart.isoformat() if isinstance(depart, date) else depart,
        "price_krw": price,
        "source": source,
        "airline": "7C",
        "stops": 0,
    }


def month_of(price_for_day, day=TODAY, month=(2027, 1), route="ICN-NRT"):
    """1월 1~20일 출발편을 day에 수집한 레코드."""
    y, m = month
    return [rec(day, date(y, m, d), price_for_day(d), route=route) for d in range(1, 21)]


def test_to_points_keeps_cheapest_source_and_skips_bad_rows():
    pts = to_points(
        [
            rec(TODAY, "2027-01-05", 120_000),
            rec(TODAY, "2027-01-05", 110_000, source="google_flights"),
            {"route": "ICN-NRT", "price_krw": None},
            rec(TODAY, "2027-01-06", 0),
        ]
    )
    assert [(p.price, p.source) for p in pts] == [(110_000, "google_flights")]


def test_monthly_drop_triggers_and_excludes_own_date():
    records = month_of(lambda d: 70_000 if d == 10 else 100_000)
    deals = Analyzer(records, None).deals(TODAY)
    assert [(e.point.depart.day, e.best.kind, e.best.value) for e in deals] == [
        (10, "monthly", 100_000)
    ]


def test_monthly_needs_min_samples():
    records = [rec(TODAY, date(2027, 1, d), 50_000 if d == 1 else 100_000) for d in range(1, 4)]
    assert Analyzer(records, None).deals(TODAY) == []


def test_weekly_drop_uses_same_depart_date_history():
    dep = date(2027, 1, 15)
    records = [rec(TODAY - timedelta(days=k), dep, 100_000) for k in range(1, 5)]
    records.append(rec(TODAY, dep, 84_000))
    ev = Analyzer(records, None).deals(TODAY)[0]
    assert ev.best.kind == "weekly" and ev.best.value == 100_000 and ev.best.samples == 4


def test_weekly_ignores_observations_older_than_7_days():
    dep = date(2027, 1, 15)
    records = [rec(TODAY - timedelta(days=k), dep, 100_000) for k in (8, 9, 10)]
    records.append(rec(TODAY, dep, 80_000))
    assert Analyzer(records, None).deals(TODAY) == []


def test_departures_too_soon_or_stale_routes_are_skipped():
    soon = month_of(lambda d: 100_000, month=(2026, 12))  # 12/1~20 출발, 오늘 12/20
    soon[-1]["price_krw"] = 10_000  # 12/20 출발 = 오늘
    stale = month_of(
        lambda d: 50_000 if d == 3 else 100_000, day=TODAY - timedelta(days=3), route="ICN-KIX"
    )
    assert Analyzer(soon + stale, None).deals(TODAY) == []


def baseline(city="tokyo", month=1, **vals):
    entry = {"avg_2024": None, "avg_2025": None, "source": None, **vals}
    return {"cities": {city: {str(month): entry}}}


def test_yoy_baseline_requires_source_and_falls_back_to_latest_year():
    records = month_of(lambda d: 100_000)
    no_src = Analyzer(records, baseline(avg_2025=200_000)).deals(TODAY)
    assert no_src == []
    deals = Analyzer(records, baseline(avg_2025=200_000, source="test")).deals(TODAY)
    assert len(deals) == 20
    assert deals[0].best.kind == "yoy"
    assert deals[0].best.label == "작년 동기 평균가(기준치 2025)"


def test_yoy_prefers_measured_history_over_baseline():
    last_year = TODAY - timedelta(days=365)
    old = [rec(last_year, date(2026, 1, d), 150_000) for d in range(1, 21)]
    now = month_of(lambda d: 100_000)
    a = Analyzer(old + now, baseline(avg_2025=300_000, source="test"))
    ev = a.deals(TODAY)[0]
    assert ev.best.kind == "yoy" and ev.best.value == 150_000
    assert "2026년 실측" in ev.best.label


def test_summary_verdict():
    records = month_of(lambda d: 100_000)
    s = Analyzer(records, baseline(avg_2024=130_000, avg_2025=125_000, source="t")).summary(TODAY)
    row = s["months"][0]
    assert row["month"] == "2027-01" and row["avg_krw"] == 100_000
    assert row["two_years_ago_krw"] == 125_000  # 2027년 출발의 재작년 = 2025
    assert row["last_year_krw"] is None  # 2026년 기준치는 없음
    assert row["verdict"] == "cheap"

    none = Analyzer(records, None).summary(TODAY)["months"][0]
    assert none["verdict"] is None


def test_current_table_levels_and_deal_flags():
    records = month_of(lambda d: 70_000 if d == 10 else (130_000 if d == 11 else 100_000))
    rows = {r["depart"]: r for r in Analyzer(records, None).current_table(TODAY)}
    cheap, pricey, flat = rows["2027-01-10"], rows["2027-01-11"], rows["2027-01-12"]
    assert cheap["level"] == "cheap" and cheap["deal"] == ["monthly"]
    assert cheap["monthly_diff_pct"] < -25 and cheap["weekly_avg_krw"] is None
    assert pricey["level"] == "expensive" and pricey["deal"] == []
    assert flat["level"] == "normal"
    assert cheap["verdict"] is None  # 작년 기준이 없으면 판정 보류


def test_current_table_without_refs_has_no_level():
    rows = Analyzer([rec(TODAY, "2027-01-05", 90_000)], None).current_table(TODAY)
    assert rows[0]["level"] is None and rows[0]["monthly_avg_krw"] is None


def test_trend_takes_daily_low_per_route_and_skips_past_departures():
    d1, d2 = TODAY - timedelta(days=1), TODAY
    records = [
        rec(d1, "2027-01-05", 120_000),
        rec(d1, "2027-01-06", 90_000),
        rec(d1, d1 - timedelta(days=1), 10_000),  # 이미 지난 출발편
        rec(d2, "2027-01-05", 95_000),
        rec(d2, "2027-01-05", 80_000, route="ICN-KIX", city="osaka"),
    ]
    trend = Analyzer(records, None).trend()
    assert [(t["day"], t["route"], t["min_krw"]) for t in trend] == [
        (d1.isoformat(), "ICN-NRT", 90_000),
        (d2.isoformat(), "ICN-KIX", 80_000),
        (d2.isoformat(), "ICN-NRT", 95_000),
    ]


def test_dashboard_merges_summary():
    out = Analyzer(month_of(lambda d: 100_000), None).dashboard(TODAY)
    assert out["generated_for"] == TODAY.isoformat()
    assert len(out["current"]) == 20 and len(out["trend"]) == 1 and out["months"]

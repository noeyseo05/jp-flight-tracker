import csv
import json
from datetime import UTC, datetime, timedelta

from tracker import __main__ as cli
from tracker import movement, notifier
from tracker.models import Quote

T0 = datetime(2026, 12, 20, 0, 17, tzinfo=UTC)  # 한국 시간 09:17 (일요일)


def q(price, depart="2027-01-10", route="ICN-NRT", city="tokyo", source="tp", airline="KE"):
    return Quote(route, city, depart, price, source, airline, 0)


def test_record_appends_series_and_only_changed_ticks(tmp_path):
    movement.record(tmp_path, [q(100_000), q(120_000, "2027-02-01"), q(90_000, source="g")], T0)
    movement.record(tmp_path, [q(90_000), q(110_000, "2027-02-01")], T0 + timedelta(hours=1))

    with open(tmp_path / "ticks" / "2026-12.csv") as fh:
        ticks = list(csv.DictReader(fh))
    # 첫 실행 2건(소스 중 최저가 90,000), 두 번째는 2월만 바뀜
    assert [(t["depart_date"], t["price_krw"], t["prev_krw"]) for t in ticks] == [
        ("2027-01-10", "90000", ""),
        ("2027-02-01", "120000", ""),
        ("2027-02-01", "110000", "120000"),
    ]
    pts = movement.load_series(tmp_path, T0 + timedelta(hours=1))
    first = [p for p in pts if p.at == T0]
    assert {p.scope for p in first} == {"all", "2027-01", "2027-02", "air:KE"}
    allp = next(p for p in first if p.scope == "all")
    assert (allp.min_krw, allp.min_date, allp.avg_krw, allp.dates) == (
        90_000,
        "2027-01-10",
        105_000,
        2,
    )


def test_latest_json_drops_departed_dates(tmp_path):
    movement.record(tmp_path, [q(1, "2026-12-19"), q(2, "2027-01-01")], T0)
    latest = json.loads((tmp_path / "ticks" / "latest.json").read_text())
    assert list(latest) == ["ICN-NRT|2027-01-01"]


def series(tmp_path, prices, step=timedelta(hours=1), start=T0, route="ICN-NRT"):
    for i, p in enumerate(prices):
        movement.record(tmp_path, [q(p, route=route)], start + i * step)
    return movement.Movement(movement.load_series(tmp_path, start + (len(prices) - 1) * step))


def test_ago_and_pct(tmp_path):
    m = series(tmp_path, [100_000, 100_000, 100_000, 90_000])
    assert m.ago("ICN-NRT", timedelta(hours=3)).min_krw == 100_000
    assert round(movement.pct(90_000, 100_000), 1) == -10.0
    assert m.ago("ICN-NRT", timedelta(days=1)) is None  # 그만큼 오래된 기록 없음
    assert movement.fmt_pct(-10.0) == "▼10.0%" and movement.fmt_pct(None) == "비교 없음"


def test_load_series_reads_previous_month(tmp_path):
    start = datetime(2026, 12, 31, 20, 0, tzinfo=UTC)
    m = series(tmp_path, [100_000] * 6, start=start)
    assert len(m.by_route["ICN-NRT"]) == 6
    assert (tmp_path / "series" / "2027-01.csv").exists()


def test_plan_summary_every_3h_daily_replaces_slot(tmp_path):
    m = series(tmp_path, [100_000, 100_000], start=T0 - timedelta(hours=1))
    # 09:17 KST: 일간 요약 (그 구간 3시간 요약 대신)
    plan = movement.plan_reports(m, T0, {})
    assert plan.kinds == ["daily"]
    # 같은 구간에 다시 돌면 아무것도 안 보냄
    assert movement.plan_reports(m, T0 + timedelta(minutes=30), plan.state).kinds == []
    # 10시대도 같은 구간(9~11시)
    assert movement.plan_reports(m, T0 + timedelta(hours=1), plan.state).kinds == []
    # 12시대 = 새 구간 → 3시간 요약
    later = movement.plan_reports(m, T0 + timedelta(hours=3), plan.state)
    assert later.kinds == ["summary"]
    assert later.embeds[0]["title"].startswith("3시간 시세 변동")


def test_plan_weekly_on_monday_with_daily(tmp_path):
    monday = T0 + timedelta(days=1)
    m = series(tmp_path, [100_000, 100_000], start=monday - timedelta(hours=1))
    assert movement.plan_reports(m, monday, {}).kinds == ["weekly", "daily"]


def test_plan_no_periodic_outside_active_months(tmp_path):
    march = datetime(2027, 3, 10, 0, 17, tzinfo=UTC)
    m = series(tmp_path, [100_000, 100_000], start=march - timedelta(hours=1))
    assert movement.plan_reports(m, march, {}).kinds == []


def test_instant_move_with_cooldown(tmp_path):
    march = datetime(2027, 3, 10, 0, 17, tzinfo=UTC)  # 정기 리포트 없는 달에도 동작
    m = series(tmp_path, [100_000, 94_000], start=march - timedelta(hours=1))
    plan = movement.plan_reports(m, march, {})
    assert plan.kinds == ["instant:ICN-NRT:KE"]
    assert "대한항공" in plan.embeds[0]["title"] and "급락" in plan.embeds[0]["title"]
    assert "94,000원" in plan.embeds[0]["description"]

    m2 = series(tmp_path, [100_000], start=march + timedelta(hours=1))  # 1시간 뒤 반등 6%
    assert movement.plan_reports(m2, march + timedelta(hours=1), plan.state).kinds == []


def test_instant_ignores_gap_in_collection(tmp_path):
    march = datetime(2027, 3, 10, 0, 17, tzinfo=UTC)
    m = series(tmp_path, [100_000, 50_000], step=timedelta(hours=10), start=march)
    assert movement.instant_moves(m, 5) == []


def test_cli_report_sends_and_saves_state(tmp_path, monkeypatch):
    series(tmp_path, [100_000, 100_000], start=T0 - timedelta(hours=1))
    monkeypatch.setattr(cli, "DATA_DIR", tmp_path)

    class FakeDT:
        @staticmethod
        def now(tz=None):
            return T0

    monkeypatch.setattr(cli, "datetime", FakeDT)
    sent = []
    monkeypatch.setenv(notifier.WEBHOOK_ENV, "https://example.invalid/hook")
    monkeypatch.setattr(notifier, "send_discord", lambda e, **k: sent.append(e))
    args = cli.argparse.Namespace(dry_run=False, notify=True, force=None)
    assert cli.cmd_report(args) == 0
    assert len(sent) == 1 and sent[0][0]["title"].startswith("일간 시세 요약")
    assert cli.cmd_report(args) == 0
    assert len(sent) == 1  # state로 반복 차단

    def boom(e, **k):
        raise notifier.NotifyError("HTTP 500")

    (tmp_path / "report_state.json").unlink()
    monkeypatch.setattr(notifier, "send_discord", boom)
    assert cli.cmd_report(args) == 1
    assert not (tmp_path / "report_state.json").exists()  # 실패하면 다음에 재시도


def test_series_has_airline_scopes(tmp_path):
    movement.record(
        tmp_path,
        [
            q(100_000, "2027-01-10", airline="KE"),
            q(80_000, "2027-01-11", airline="7C"),
            q(90_000, "2027-01-12", airline="7C"),
            q(70_000, "2027-01-13", airline=None),  # 항공사 모르면 항공사 scope에서 빠짐
            q(60_000, "2027-01-14", airline="Jin Air"),  # 이름도 코드로
        ],
        T0,
    )
    pts = {p.scope: p for p in movement.load_series(tmp_path, T0)}
    assert (pts["air:7C"].min_krw, pts["air:7C"].min_date, pts["air:7C"].dates) == (
        80_000,
        "2027-01-11",
        2,
    )
    assert pts["air:KE"].min_krw == 100_000 and pts["air:LJ"].min_krw == 60_000
    assert pts["all"].min_krw == 60_000 and pts["all"].dates == 5


def test_report_lists_cheapest_per_airline(tmp_path):
    def run(at, ke, jeju):
        movement.record(
            tmp_path, [q(ke, "2027-01-10", airline="KE"), q(jeju, "2027-01-11", airline="7C")], at
        )

    run(T0 - timedelta(hours=3), 200_000, 100_000)
    run(T0, 190_000, 110_000)
    m = movement.Movement(movement.load_series(tmp_path, T0))
    field = movement.summary_embed(m, T0, 3)["fields"][0]
    assert field["name"] == "도쿄 ICN-NRT"
    lines = field["value"].split("\n")
    # 싼 순: 제주항공 먼저
    assert lines[0].startswith("**제주항공** 110,000원 (1/11 출발 · 날짜 1개)")
    assert "3시간 ▲10.0%" in lines[1]
    assert lines[2].startswith("**대한항공** 190,000원")
    assert "3시간 ▼5.0%" in lines[3]


def test_report_skips_airline_missing_from_latest_run(tmp_path):
    movement.record(tmp_path, [q(100_000, airline="KE"), q(90_000, "2027-01-11", airline="7C")], T0)
    movement.record(tmp_path, [q(100_000, airline="KE")], T0 + timedelta(hours=1))
    m = movement.Movement(movement.load_series(tmp_path, T0 + timedelta(hours=1)))
    assert [c for c, _ in m.airlines_now("ICN-NRT")] == ["KE"]


def test_report_test_embed_falls_back_to_history(tmp_path, monkeypatch):
    (tmp_path / "history.json").write_text(
        json.dumps(
            {
                "schema_version": 1,
                "records": [
                    {
                        "collected_at": "2026-12-19T23:17:00Z",
                        "route": "ICN-KIX",
                        "city": "osaka",
                        "depart_date": "2027-01-10",
                        "price_krw": p,
                        "source": "travelpayouts",
                        "airline": a,
                        "stops": 0,
                        "return_date": None,
                    }
                    for p, a in [(120_000, "LJ"), (90_000, "MM")]
                ],
            }
        )
    )
    e = cli.report_test_embed(T0, tmp_path)
    assert e["title"].startswith("[테스트] 3시간 시세 변동")
    assert e["fields"][0]["name"] == "오사카 ICN-KIX"
    assert e["fields"][0]["value"].startswith("**진에어** 120,000원")  # 피치는 필터로 제외

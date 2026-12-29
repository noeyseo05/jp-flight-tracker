import csv
import json
from datetime import UTC, datetime, timedelta

from tracker import __main__ as cli
from tracker import fares, movement, notifier
from tracker.models import Quote
from tracker.storage import load_history, merge_records, save_history

T0 = datetime(2026, 12, 20, 0, 17, tzinfo=UTC)  # 한국 시간 09:17 (일요일)


def q(price, depart="2027-01-10", route="ICN-NRT", city="tokyo", source="tp", airline="KE"):
    return Quote(route, city, depart, price, source, airline, 0)


def collect(tmp_path, quotes, at):
    """실제 수집처럼 history와 series·ticks를 함께 남긴다."""
    path = tmp_path / "history.json"
    doc = load_history(path)
    stamp = at.isoformat().replace("+00:00", "Z")
    doc["records"], _ = merge_records(doc["records"], [x.to_record(stamp) for x in quotes])
    save_history(path, doc)
    movement.record(tmp_path, quotes, at)


def load(tmp_path, now):
    return movement.Movement(movement.load_series(tmp_path, now)), fares.load_fares(tmp_path, now)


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


def series(tmp_path, prices, step=timedelta(hours=1), start=T0, depart="2027-01-10"):
    for i, p in enumerate(prices):
        collect(tmp_path, [q(p, depart)], start + i * step)
    return movement.Movement(movement.load_series(tmp_path, start + (len(prices) - 1) * step))


def test_pct_format():
    assert round(movement.pct(90_000, 100_000), 1) == -10.0
    assert movement.fmt_pct(-10.0) == "▼10.0%" and movement.fmt_pct(None) == "비교 없음"


def test_load_series_reads_previous_month(tmp_path):
    start = datetime(2026, 12, 31, 20, 0, tzinfo=UTC)
    m = series(tmp_path, [100_000] * 6, start=start)
    assert len(m.by_route["ICN-NRT"]) == 6
    assert (tmp_path / "series" / "2027-01.csv").exists()


def test_plan_summary_every_3h_daily_replaces_slot(tmp_path):
    m = series(tmp_path, [100_000, 100_000], start=T0 - timedelta(hours=1))
    # 09:17 KST: 일간 요약 (그 구간 3시간 요약 대신)
    plan = movement.plan_reports(m, fares.load_fares(tmp_path, T0), T0, {})
    assert plan.kinds == ["daily"]
    # 같은 구간에 다시 돌면 아무것도 안 보냄
    assert (
        movement.plan_reports(
            m,
            fares.load_fares(tmp_path, T0 + timedelta(minutes=30)),
            T0 + timedelta(minutes=30),
            plan.state,
        ).kinds
        == []
    )
    # 10시대도 같은 구간(9~11시)
    assert (
        movement.plan_reports(
            m,
            fares.load_fares(tmp_path, T0 + timedelta(hours=1)),
            T0 + timedelta(hours=1),
            plan.state,
        ).kinds
        == []
    )
    # 12시대 = 새 구간 → 3시간 요약
    later = movement.plan_reports(
        m, fares.load_fares(tmp_path, T0 + timedelta(hours=3)), T0 + timedelta(hours=3), plan.state
    )
    assert later.kinds == ["summary"]
    assert later.embeds[0]["title"].startswith("시세 요약")


def test_plan_weekly_on_monday_with_daily(tmp_path):
    monday = T0 + timedelta(days=1)
    m = series(tmp_path, [100_000, 100_000], start=monday - timedelta(hours=1))
    assert movement.plan_reports(m, fares.load_fares(tmp_path, monday), monday, {}).kinds == [
        "weekly",
        "daily",
    ]


def test_plan_no_periodic_outside_active_months(tmp_path):
    march = datetime(2027, 3, 10, 0, 17, tzinfo=UTC)
    m = series(tmp_path, [100_000, 100_000], start=march - timedelta(hours=1))
    assert movement.plan_reports(m, fares.load_fares(tmp_path, march), march, {}).kinds == []


def test_instant_move_with_cooldown(tmp_path):
    march = datetime(2027, 3, 10, 0, 17, tzinfo=UTC)  # 정기 리포트 없는 달에도 동작
    m = series(tmp_path, [100_000, 94_000], start=march - timedelta(hours=1), depart="2027-04-10")
    plan = movement.plan_reports(m, fares.load_fares(tmp_path, march), march, {})
    assert plan.kinds == ["instant:ICN-NRT:KE"]
    assert "대한항공" in plan.embeds[0]["title"] and "급락" in plan.embeds[0]["title"]
    assert "4/10 출발" in plan.embeds[0]["title"]
    assert "94,000원" in plan.embeds[0]["description"]

    m2 = series(
        tmp_path, [100_000], start=march + timedelta(hours=1), depart="2027-04-10"
    )  # 1시간 뒤 반등 6%
    assert (
        movement.plan_reports(
            m2,
            fares.load_fares(tmp_path, march + timedelta(hours=1)),
            march + timedelta(hours=1),
            plan.state,
        ).kinds
        == []
    )


def test_instant_ignores_gap_in_collection(tmp_path):
    march = datetime(2027, 3, 10, 0, 17, tzinfo=UTC)
    m = series(
        tmp_path, [100_000, 50_000], step=timedelta(hours=10), start=march, depart="2027-04-10"
    )
    assert movement.instant_moves(m, fares.load_fares(tmp_path, m.latest("ICN-NRT").at), 5) == []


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
    monkeypatch.setattr(notifier, "send_discord", lambda e, **k: sent.append((e, k)))
    args = cli.argparse.Namespace(dry_run=False, notify=True, force=None, save_charts=None)
    assert cli.cmd_report(args) == 0
    assert len(sent) == 1 and sent[0][0][0]["title"].startswith("일간 시세 요약")
    assert sent[0][0][0]["image"]["url"] == "attachment://prices.png"
    assert sent[0][1]["files"]["prices.png"].startswith(b"\x89PNG")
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


def month(prices, first=1):
    return [q(p, f"2027-01-{first + i:02d}", airline="7C") for i, p in enumerate(prices)]


def test_change_compares_same_departure_dates(tmp_path):
    collect(tmp_path, month([100_000, 200_000, 300_000]), T0 - timedelta(days=1))
    # 있던 날짜는 그대로인데 훨씬 싼 날짜가 새로 잡힘 → 가격이 내린 것이 아니다
    collect(tmp_path, [*month([100_000, 200_000, 300_000]), q(50_000, "2027-01-20")], T0)
    _, f = load(tmp_path, T0)
    assert f.change(f.of(route="ICN-NRT"), timedelta(days=1)) == fares.Change(0.0, 3)
    s = f.months("ICN-NRT")[0]
    assert (s.median, s.low.price, s.low.depart, s.dates) == (150_000, 50_000, "2027-01-20", 4)


def test_change_ignores_dates_not_seen_then(tmp_path):
    collect(tmp_path, month([100_000] * 4), T0 - timedelta(days=5))
    collect(tmp_path, month([100_000] * 3), T0 - timedelta(days=1))  # 1/4은 이때 사라짐
    collect(tmp_path, month([110_000, 110_000, 110_000, 10_000]), T0)
    _, f = load(tmp_path, T0)
    ch = f.change(f.of(route="ICN-NRT"), timedelta(days=1))
    assert ch.dates == 3 and round(ch.pct, 1) == 10.0
    # 겹치는 날짜가 3일보다 적으면 변동률을 내지 않는다
    assert f.change(f.of(route="ICN-NRT")[:2], timedelta(days=1)) == fares.Change(None, 2)


def test_trend_ends_at_reported_change(tmp_path):
    for days, p in [(7, 100_000), (3, 120_000), (0, 90_000)]:
        collect(tmp_path, month([p] * 3), T0 - timedelta(days=days))
    _, f = load(tmp_path, T0)
    pts, n = f.trend("tokyo", timedelta(days=7))
    assert n == 3 and [round(v) for _, v in pts] == [0, 20, -10]
    assert pts[-1][1] == f.change(f.of(city="tokyo"), timedelta(days=7)).pct


def test_report_shows_months_and_change(tmp_path):
    feb = q(90_000, "2027-02-01", airline="LJ")
    collect(tmp_path, [*month([100_000, 200_000, 300_000]), feb], T0 - timedelta(days=1))
    collect(tmp_path, [*month([100_000, 200_000, 240_000]), feb], T0)
    m, f = load(tmp_path, T0)
    field = movement.daily_embed(m, f, T0)["fields"][0]
    assert field["name"] == "도쿄 ICN-NRT"
    assert field["value"].split("\n") == [
        "1월 중간 **20.0만** · 최저 10.0만 (1/1 제주항공) · 3일",
        "2월 9.0만 (2/1 진에어) · 하루만 잡힘",
        "변동 24시간 **▼8.7%**(4일) · 7일 비교 부족(0일)",
    ]


def test_instant_ignores_new_or_vanished_cheap_date(tmp_path):
    base, cheap = q(100_000, "2027-01-10"), q(50_000, "2027-01-11")
    for i, quotes in enumerate([[base], [base, cheap], [base]]):
        at = T0 + timedelta(hours=i)
        collect(tmp_path, quotes, at)
        assert movement.instant_moves(*load(tmp_path, at), 5) == []


def test_chart_failure_still_sends_text(tmp_path, monkeypatch, capsys):
    from tracker import charts

    now = datetime.now(UTC).replace(microsecond=0)
    depart = (now + timedelta(days=20)).date().isoformat()
    collect(tmp_path, [q(100_000, depart)], now)
    monkeypatch.setattr(cli, "DATA_DIR", tmp_path)
    monkeypatch.setattr(charts, "price_chart", lambda f: 1 / 0)
    sent = []
    monkeypatch.setenv(notifier.WEBHOOK_ENV, "https://example.invalid/hook")
    monkeypatch.setattr(notifier, "send_discord", lambda e, **k: sent.append((e, k)))
    args = cli.argparse.Namespace(dry_run=False, notify=True, force="summary", save_charts=None)
    assert cli.cmd_report(args) == 0
    assert "image" not in sent[0][0][0] and sent[0][1]["files"] == {}
    assert "그래프 생성 실패" in capsys.readouterr().out


def test_report_skips_airline_missing_from_latest_run(tmp_path):
    movement.record(tmp_path, [q(100_000, airline="KE"), q(90_000, "2027-01-11", airline="7C")], T0)
    movement.record(tmp_path, [q(100_000, airline="KE")], T0 + timedelta(hours=1))
    m = movement.Movement(movement.load_series(tmp_path, T0 + timedelta(hours=1)))
    assert [c for c, _ in m.airlines_now("ICN-NRT")] == ["KE"]

import json
from datetime import date

from tracker import __main__ as cli
from tracker import alerts, notifier
from tracker.analysis import Evaluation, Point, Reference


def ev(route="ICN-NRT", depart=date(2027, 1, 10), price=70_000, ref=100_000):
    r = Reference("monthly", "1월 평균가", ref, 10)
    p = Point(date(2026, 12, 20), route, "tokyo", depart, price, "travelpayouts", "7C", 0)
    return Evaluation(p, [r], [r])


def test_same_date_same_price_is_blocked():
    cache = alerts.empty_cache()
    alerts.mark_sent(cache, [ev()], "2026-12-20T00:17:00Z")
    sel = alerts.select([ev()], cache)
    assert sel.send == [] and sel.duplicates == 1


def test_small_wiggle_blocked_bigger_drop_resent():
    cache = alerts.empty_cache()
    alerts.mark_sent(cache, [ev(price=70_000)], "t")
    assert alerts.select([ev(price=68_000)], cache).send == []  # 3% 하락: 차단
    assert len(alerts.select([ev(price=66_000)], cache).send) == 1  # 5.7% 하락: 재알림


def test_caps_per_route_and_run():
    deals = [ev(route=r, depart=date(2027, 1, d)) for r in ("A-B", "C-D") for d in range(1, 6)]
    sel = alerts.select(deals, alerts.empty_cache(), {"max_per_route": 2, "max_per_run": 3})
    assert len(sel.send) == 3 and sel.capped == 7


def test_prune_and_normalize_cache():
    cache = alerts.normalize_cache({})
    assert cache == {"schema_version": 1, "sent": {}}
    cache["sent"] = {"X|2026-12-19": {}, "X|2026-12-20": {}}
    assert alerts.prune_cache(cache, date(2026, 12, 20)) == 1
    assert list(cache["sent"]) == ["X|2026-12-20"]


def test_evaluation_embed_has_link_and_refs():
    e = ev()
    e.refs.append(Reference("weekly", "최근 7일 평균가", 75_000, 3))
    embed = notifier.build_evaluation_embed(e)
    assert embed["title"] == "도쿄 특가 70,000원 (ICN-NRT)"
    assert "30%" in embed["description"]
    assert embed["url"].startswith("https://www.google.com/travel/flights?q=")
    names = [f["name"] for f in embed["fields"]]
    assert "최근 7일 평균가" in names and "경유" in names
    assert embed["fields"][0]["value"] == "2027-01-10 (일)"


def _setup_data(tmp_path, monkeypatch):
    recs = [
        {
            "collected_at": "2099-01-01T00:17:00Z",
            "route": "ICN-NRT",
            "city": "tokyo",
            "depart_date": f"2099-02-{d:02d}",
            "price_krw": 50_000 if d == 10 else 100_000,
            "source": "travelpayouts",
            "airline": "7C",
            "stops": 0,
        }
        for d in range(1, 21)
    ]
    (tmp_path / "history.json").write_text(json.dumps({"schema_version": 1, "records": recs}))
    (tmp_path / "alert_cache.json").write_text("{}")
    monkeypatch.setattr(cli, "DATA_DIR", tmp_path)

    class FakeDT:
        @staticmethod
        def now(tz=None):
            from datetime import datetime

            return datetime(2099, 1, 1, 1, 0, tzinfo=tz)

    monkeypatch.setattr(cli, "datetime", FakeDT)


def test_cli_sends_once_then_dedupes(tmp_path, monkeypatch):
    _setup_data(tmp_path, monkeypatch)
    sent = []
    monkeypatch.setenv(notifier.WEBHOOK_ENV, "https://example.invalid/hook")
    monkeypatch.setattr(notifier, "send_discord", lambda embeds, **k: sent.append(embeds))

    args = cli.argparse.Namespace(dry_run=False, notify=True)
    assert cli.cmd_analyze(args) == 0
    assert len(sent) == 1 and len(sent[0]) == 1
    cache = json.loads((tmp_path / "alert_cache.json").read_text())
    assert cache["sent"]["ICN-NRT|2099-02-10"]["price_krw"] == 50_000
    analysis = json.loads((tmp_path / "analysis.json").read_text())
    assert {"months", "current", "trend"} <= analysis.keys()
    log = json.loads((tmp_path / "alert_log.json").read_text())
    assert [(a["route"], a["depart"], a["price_krw"]) for a in log["alerts"]] == [
        ("ICN-NRT", "2099-02-10", 50_000)
    ]

    assert cli.cmd_analyze(args) == 0
    assert len(sent) == 1  # 두 번째 실행은 중복 차단
    log = json.loads((tmp_path / "alert_log.json").read_text())
    assert len(log["alerts"]) == 1


def test_cli_failed_send_is_retried_next_run(tmp_path, monkeypatch):
    _setup_data(tmp_path, monkeypatch)
    monkeypatch.setenv(notifier.WEBHOOK_ENV, "https://example.invalid/hook")

    def boom(embeds, **k):
        raise notifier.NotifyError("HTTP 500")

    monkeypatch.setattr(notifier, "send_discord", boom)
    assert cli.cmd_analyze(cli.argparse.Namespace(dry_run=False, notify=True)) == 1
    cache = json.loads((tmp_path / "alert_cache.json").read_text())
    assert cache["sent"] == {}
    assert not (tmp_path / "alert_log.json").exists()


def test_append_log_keeps_recent_and_survives_bad_doc():
    log = {"alerts": "broken"}
    for d in range(1, 6):
        alerts.append_log(log, [ev(depart=date(2027, 1, d))], f"t{d}", {"log_keep": 3})
    assert [a["depart"] for a in log["alerts"]] == ["2027-01-03", "2027-01-04", "2027-01-05"]
    a = log["alerts"][-1]
    assert a["reason"] == "monthly" and a["reference_krw"] == 100_000 and a["drop_pct"] == 30.0

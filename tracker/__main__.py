"""사용법:
python -m tracker collect [--dry-run] [--dump-raw DIR] [--routes ICN-NRT,...]
python -m tracker analyze [--dry-run] [--notify]
python -m tracker report [--dry-run] [--notify] [--force daily|weekly|summary]
python -m tracker notify-test
"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from .collector import CollectReport, collect
from .config import DATA_DIR, load_config
from .models import QuoteFilter
from .sources import build_sources
from .storage import load_history, merge_records, read_json, save_history, write_json_atomic


def _summary_md(report: CollectReport, started: str, added: int | None) -> str:
    lines = [
        f"### 수집 결과 ({started})",
        "",
        "| 노선 | 소스 | 건수 | 보충 | 최저가(KRW) | 오류 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for r in report.results:
        low = min((q.price_krw for q in r.quotes), default=None)
        filled = report.filled.get(r.route, "-")
        lines.append(
            f"| {r.route} | {r.source or '-'} | {len(r.quotes)} | {filled} | "
            f"{f'{low:,}' if low else '-'} | {'; '.join(r.errors)[:200] or '-'} |"
        )
    for name, h in report.health.items():
        if h.errors:
            lines += [
                "",
                f"{name}: {h.ok}/{h.attempts} 성공, 오류 예: {'; '.join(h.errors[:3])[:300]}",
            ]
    if report.skipped_sources:
        lines += [
            "",
            "건너뛴 소스: " + ", ".join(f"{k} ({v})" for k, v in report.skipped_sources.items()),
        ]
    if added is not None:
        lines += ["", f"history.json 신규 레코드: {added}건"]
    return "\n".join(lines) + "\n"


def cmd_collect(args: argparse.Namespace) -> int:
    cfg = load_config()
    routes = cfg.routes
    if args.routes:
        wanted = set(args.routes.split(","))
        routes = [r for r in routes if r.id in wanted]
    now = datetime.now(UTC).replace(microsecond=0)
    started = now.isoformat().replace("+00:00", "Z")
    raw_dir = Path(args.dump_raw) if args.dump_raw else None
    sources = build_sources(cfg.settings, raw_dir=raw_dir)
    qfilter = QuoteFilter.from_settings(cfg.settings)
    gap = cfg.settings.get("gap_fill") or {}
    filler = None
    if gap.get("source"):
        filler = build_sources({**cfg.settings, "sources": [gap["source"]]}, raw_dir=raw_dir)[0]
    report = collect(
        routes,
        sources,
        now.date(),
        cfg.settings["horizon_days"],
        qfilter,
        filler=filler,
        fill_per_route=gap.get("max_dates_per_route", 8),
        rotation=now.hour,
    )

    added = None
    if not args.dry_run:
        hist_path = DATA_DIR / "history.json"
        history = load_history(hist_path)
        new = [q.to_record(started) for q in report.quotes]
        history["records"], added = merge_records(history["records"], new)
        save_history(hist_path, history)

        runs_path = DATA_DIR / "runs.json"
        runs = read_json(runs_path, {"runs": [], "consecutive_total_failures": 0})
        all_failed = bool(report.results) and not report.quotes
        runs["consecutive_total_failures"] = (
            runs.get("consecutive_total_failures", 0) + 1 if all_failed else 0
        )
        health = runs.setdefault("source_health", {})
        for name, h in report.health.items():
            cur = health.setdefault(name, {"consecutive_failures": 0})
            if h.failed:
                cur["consecutive_failures"] = cur.get("consecutive_failures", 0) + 1
                cur["last_error"] = "; ".join(h.errors[:3])[:300]
            elif h.attempts:
                cur["consecutive_failures"] = 0
                cur["last_ok_at"] = started
        runs["runs"].append(
            {
                "started_at": started,
                "finished_at": datetime.now(UTC)
                .replace(microsecond=0)
                .isoformat()
                .replace("+00:00", "Z"),
                "quotes": len(report.quotes),
                "added": added,
                "skipped_sources": report.skipped_sources,
                "filled": report.filled,
                "routes": {
                    r.route: {"source": r.source, "quotes": len(r.quotes), "errors": r.errors}
                    for r in report.results
                },
            }
        )
        runs["runs"] = runs["runs"][-cfg.settings.get("runs_keep", 500) :]
        write_json_atomic(runs_path, runs)

        from . import movement

        n_series, n_ticks = movement.record(DATA_DIR, report.quotes, now)
        print(f"series {n_series}행, 가격 변동 {n_ticks}건 기록")

    md = _summary_md(report, started, added)
    print(md)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(md)
    # 워크플로 요약 화면의 주석으로도 남겨 로그를 열지 않아도 보이게 한다
    counts = ", ".join(
        f"{r.route} {len(r.quotes)}(+{report.filled.get(r.route, 0)})" for r in report.results
    )
    print(f"::notice::수집 건수(보충): {counts}")
    for name, h in report.health.items():
        if h.failed:
            print(f"::warning::{name} 이번 실행 전부 실패: {'; '.join(h.errors[:3])[:300]}")
    for r in report.results:
        if not r.ok:
            print(f"::warning::{r.route} 수집 실패: {'; '.join(r.errors)[:300]}")
    # 소스 실패는 폴백·기록으로 흡수하고 워크플로는 실패시키지 않는다 (커밋은 계속 진행)
    return 0


def _write_summary(md: str) -> None:
    print(md)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(md)


def cmd_analyze(args: argparse.Namespace) -> int:
    from . import alerts
    from .analysis import Analyzer
    from .notifier import WEBHOOK_ENV, NotifyError, build_evaluation_embed, send_discord

    cfg = load_config()
    history = load_history(DATA_DIR / "history.json")
    baseline = read_json(DATA_DIR / "baseline_2024_2025.json", {})
    # 수집 조건(항공사·직항)이 바뀌기 전 레코드도 같은 조건으로 걸러 비교 기준을 맞춘다
    qfilter = QuoteFilter.from_settings(cfg.settings)
    records = [r for r in history["records"] if qfilter.allows(r.get("airline"), r.get("stops"))]
    analyzer = Analyzer(records, baseline, cfg.settings.get("analysis"))
    today = datetime.now(UTC).date()
    now = datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    deals = analyzer.deals(today)
    cache_path = DATA_DIR / "alert_cache.json"
    cache = alerts.normalize_cache(read_json(cache_path, {}))
    pruned = alerts.prune_cache(cache, today)
    sel = alerts.select(deals, cache, cfg.settings.get("alerts"))

    lines = [
        f"### 특가 분석 ({now})",
        "",
        f"후보 {len(deals)}건, 중복 차단 {sel.duplicates}건, 상한 초과 보류 {sel.capped}건, "
        f"발송 대상 {len(sel.send)}건",
        "",
        "| 노선 | 출발일 | 가격 | 기준 | 할인 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for ev in sel.send:
        b = ev.best
        lines.append(
            f"| {ev.point.route} | {ev.point.depart} | {ev.point.price:,} | "
            f"{b.label} {b.value:,} | -{b.drop_pct(ev.point.price):.0f}% |"
        )

    status = 0
    sent = 0
    if args.notify and sel.send and not args.dry_run:
        if not os.environ.get(WEBHOOK_ENV):
            lines += ["", f"{WEBHOOK_ENV}가 없어 발송하지 않음"]
            print(f"::warning::{WEBHOOK_ENV} 없음, 알림 생략")
        else:
            for i in range(0, len(sel.send), 10):
                chunk = sel.send[i : i + 10]
                try:
                    send_discord([build_evaluation_embed(ev) for ev in chunk])
                except NotifyError as exc:
                    # 캐시에 넣지 않았으므로 다음 실행에서 다시 시도된다
                    print(f"::error::Discord 발송 실패: {exc}")
                    status = 1
                    break
                alerts.mark_sent(cache, chunk, now)
                sent += len(chunk)
            lines += ["", f"Discord 발송 {sent}건"]

    if not args.dry_run:
        if sent or pruned or not cache_path.exists() or read_json(cache_path, {}) != cache:
            write_json_atomic(cache_path, cache)
        write_json_atomic(DATA_DIR / "analysis.json", analyzer.dashboard(today))
        if sent:
            log_path = DATA_DIR / "alert_log.json"
            log = read_json(log_path, {})
            alerts.append_log(log, sel.send[:sent], now, cfg.settings.get("alerts"))
            write_json_atomic(log_path, log)
    _write_summary("\n".join(lines) + "\n")
    return status


def cmd_report(args: argparse.Namespace) -> int:
    from . import movement
    from .notifier import WEBHOOK_ENV, NotifyError, send_discord

    cfg = load_config()
    now = datetime.now(UTC).replace(microsecond=0)
    m = movement.Movement(movement.load_series(DATA_DIR, now))
    state_path = DATA_DIR / "report_state.json"
    state = read_json(state_path, {})
    plan = movement.plan_reports(m, now, state, cfg.settings.get("reports"))
    health = movement.plan_health(
        read_json(DATA_DIR / "runs.json", {}), now, plan.state, cfg.settings.get("reports")
    )
    plan = movement.Plan(health.embeds + plan.embeds, health.kinds + plan.kinds, health.state)
    if args.force:
        builders = {
            "daily": lambda: movement.daily_embed(m, now),
            "weekly": lambda: movement.weekly_embed(m, now),
            "summary": lambda: movement.summary_embed(
                m, now, (cfg.settings.get("reports") or {}).get("summary_every_hours", 3) or 3
            ),
        }
        if m.routes():
            plan.embeds.insert(0, builders[args.force]())
            plan.kinds.insert(0, f"forced:{args.force}")

    lines = [
        f"### 시세 리포트 ({now.isoformat()})",
        "",
        f"보낼 리포트: {', '.join(plan.kinds) or '없음'}",
    ]
    status = 0
    if plan.embeds and args.notify and not args.dry_run:
        if not os.environ.get(WEBHOOK_ENV):
            print(f"::warning::{WEBHOOK_ENV} 없음, 리포트 생략")
            lines.append(f"{WEBHOOK_ENV}가 없어 발송하지 않음")
        else:
            try:
                for i in range(0, len(plan.embeds), 10):
                    send_discord(plan.embeds[i : i + 10])
            except NotifyError as exc:
                # state를 저장하지 않으므로 다음 실행에서 다시 시도된다
                print(f"::error::Discord 발송 실패: {exc}")
                _write_summary("\n".join(lines) + "\n")
                return 1
            lines.append(f"Discord 발송 {len(plan.embeds)}건")
    if args.dry_run:
        import json

        for e in plan.embeds:
            print(json.dumps(e, ensure_ascii=False, indent=1))
    elif plan.state != state:
        write_json_atomic(state_path, plan.state)
    _write_summary("\n".join(lines) + "\n")
    return status


def report_test_embed(now: datetime, data_dir: Path = DATA_DIR) -> dict:
    """현재 데이터로 만든 3시간 요약 형식의 테스트 리포트.

    항공사별 시계열(series의 air:*)이 아직 없으면 history.json의 가장 최근 수집분으로
    임시 시계열을 만들어 형식만 보여 준다 (이때 변동률은 '비교 없음').
    """
    import tempfile

    from . import movement
    from .models import Quote

    cfg = load_config()
    hours = (cfg.settings.get("reports") or {}).get("summary_every_hours", 3) or 3
    m = movement.Movement(movement.load_series(data_dir, now))
    if not m.airlines:
        qfilter = QuoteFilter.from_settings(cfg.settings)
        records = load_history(data_dir / "history.json")["records"]
        last_day = max((r["collected_at"][:10] for r in records), default=None)
        today = now.date().isoformat()
        quotes = [
            Quote(
                r["route"],
                r["city"],
                r["depart_date"],
                r["price_krw"],
                r["source"],
                r.get("airline"),
                r.get("stops"),
            )
            for r in records
            if r["collected_at"][:10] == last_day
            and r["depart_date"] >= today
            and qfilter.allows(r.get("airline"), r.get("stops"))
        ]
        with tempfile.TemporaryDirectory() as tmp:
            movement.record(Path(tmp), quotes, now)
            m = movement.Movement(movement.load_series(Path(tmp), now))
    embed = movement.summary_embed(m, now, hours)
    embed["title"] = "[테스트] " + embed["title"]
    embed["description"] = (
        "실제 수집 가격으로 만든 리포트 형식 확인용 메시지입니다.\n" + embed["description"]
    )
    embed["footer"] = {"text": "jp-flight-tracker · 테스트"}
    return embed


def cmd_notify_test(args: argparse.Namespace) -> int:
    from .notifier import NotifyError, random_test_embed, send_discord

    if args.kind == "report":
        embed = report_test_embed(datetime.now(UTC).replace(microsecond=0))
    else:
        embed = random_test_embed()
    print(f"테스트 알림 발송: {embed['title']}")
    if args.dry_run:
        import json

        print(json.dumps(embed, ensure_ascii=False, indent=1))
        return 0
    try:
        send_discord([embed])
    except NotifyError as exc:
        print(f"::error::Discord 발송 실패: {exc}")
        return 1
    print("발송 완료")
    return 0


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="tracker")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("collect", help="항공권 시세 수집")
    c.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 결과만 출력")
    c.add_argument("--dump-raw", metavar="DIR", help="원본 응답을 DIR에 저장(픽스처용)")
    c.add_argument("--routes", help="쉼표로 구분한 노선 id만 수집")
    a = sub.add_parser("analyze", help="시세 비교 분석, analysis.json 갱신, 특가 알림")
    a.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 발송하지 않음")
    a.add_argument("--notify", action="store_true", help="특가를 Discord로 발송")
    rp = sub.add_parser("report", help="시간·일·주 시세 변동 리포트를 Discord로")
    rp.add_argument("--dry-run", action="store_true", help="파일을 쓰지 않고 embed만 출력")
    rp.add_argument("--notify", action="store_true", help="Discord로 발송")
    rp.add_argument("--force", choices=["daily", "weekly", "summary"], help="일정과 무관하게 추가")
    nt = sub.add_parser("notify-test", help="테스트 알림을 Discord로 1건 발송")
    nt.add_argument(
        "--kind",
        choices=["deal", "report"],
        default="deal",
        help="deal: 무작위 특가 알림, report: 실제 가격으로 만든 항공사별 시세 리포트",
    )
    nt.add_argument("--dry-run", action="store_true", help="발송하지 않고 embed만 출력")
    args = p.parse_args(argv)
    handlers = {
        "collect": cmd_collect,
        "analyze": cmd_analyze,
        "report": cmd_report,
        "notify-test": cmd_notify_test,
    }
    return handlers[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())

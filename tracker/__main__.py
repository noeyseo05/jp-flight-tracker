"""사용법: python -m tracker collect [--dry-run] [--dump-raw DIR] [--routes ICN-NRT,...]"""

from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import UTC, datetime
from pathlib import Path

from .collector import CollectReport, collect
from .config import DATA_DIR, load_config
from .sources import build_sources
from .storage import load_history, merge_records, read_json, save_history, write_json_atomic


def _summary_md(report: CollectReport, started: str, added: int | None) -> str:
    lines = [
        f"### 수집 결과 ({started})",
        "",
        "| 노선 | 소스 | 건수 | 최저가(KRW) | 오류 |",
        "| --- | --- | --- | --- | --- |",
    ]
    for r in report.results:
        low = min((q.price_krw for q in r.quotes), default=None)
        lines.append(
            f"| {r.route} | {r.source or '-'} | {len(r.quotes)} | "
            f"{f'{low:,}' if low else '-'} | {'; '.join(r.errors)[:200] or '-'} |"
        )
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
    sources = build_sources(cfg.settings, raw_dir=Path(args.dump_raw) if args.dump_raw else None)
    report = collect(routes, sources, now.date(), cfg.settings["horizon_days"])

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
                "routes": {
                    r.route: {"source": r.source, "quotes": len(r.quotes), "errors": r.errors}
                    for r in report.results
                },
            }
        )
        runs["runs"] = runs["runs"][-cfg.settings.get("runs_keep", 500) :]
        write_json_atomic(runs_path, runs)

    md = _summary_md(report, started, added)
    print(md)
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as fh:
            fh.write(md)
    for r in report.results:
        if not r.ok:
            print(f"::warning::{r.route} 수집 실패: {'; '.join(r.errors)[:300]}")
    # 소스 실패는 폴백·기록으로 흡수하고 워크플로는 실패시키지 않는다 (커밋은 계속 진행)
    return 0


def cmd_notify_test(args: argparse.Namespace) -> int:
    from .notifier import NotifyError, random_test_embed, send_discord

    embed = random_test_embed()
    print(f"테스트 알림 발송: {embed['title']}")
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
    sub.add_parser("notify-test", help="무작위 테스트 알림을 Discord로 1건 발송")
    args = p.parse_args(argv)
    return {"collect": cmd_collect, "notify-test": cmd_notify_test}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())

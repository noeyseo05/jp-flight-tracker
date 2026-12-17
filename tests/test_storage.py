import json

from tracker.storage import load_history, merge_records, save_history


def rec(ts, route="ICN-NRT", d="2027-01-15", price=100, source="travelpayouts"):
    return {
        "collected_at": ts,
        "route": route,
        "depart_date": d,
        "price_krw": price,
        "source": source,
    }


def test_same_day_is_replaced_new_day_is_appended():
    existing = [rec("2026-12-18T00:17:00Z", price=100)]
    merged, added = merge_records(
        existing, [rec("2026-12-18T06:17:00Z", price=90), rec("2026-12-19T00:17:00Z", price=95)]
    )
    assert added == 1
    assert [r["price_krw"] for r in merged] == [90, 95]


def test_different_source_kept_separately():
    merged, added = merge_records(
        [rec("2026-12-18T00:00:00Z")], [rec("2026-12-18T00:00:00Z", source="google_flights")]
    )
    assert added == 1 and len(merged) == 2


def test_history_roundtrip_one_record_per_line(tmp_path):
    path = tmp_path / "history.json"
    doc = load_history(path)
    doc["records"] = [rec("2026-12-18T00:00:00Z"), rec("2026-12-18T00:00:00Z", d="2027-01-16")]
    save_history(path, doc)
    text = path.read_text(encoding="utf-8")
    assert json.loads(text) == doc
    assert len(text.splitlines()) == 4  # 머리 + 레코드 2줄 + 닫기
    assert not list(tmp_path.glob(".*.tmp"))


def test_repo_history_file_loads():
    from tracker.config import DATA_DIR

    assert isinstance(load_history(DATA_DIR / "history.json")["records"], list)

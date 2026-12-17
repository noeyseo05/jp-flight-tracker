from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json_atomic(path: Path, obj: Any, *, one_record_per_line: str | None = None) -> None:
    """임시 파일에 쓴 뒤 rename해서 중간에 죽어도 파일이 깨지지 않게 한다.

    one_record_per_line: 지정한 키의 목록은 한 줄에 한 레코드로 써서 git diff를 작게 유지.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if one_record_per_line:
        records = obj[one_record_per_line]
        head = {k: v for k, v in obj.items() if k != one_record_per_line}
        lines = [json.dumps(r, ensure_ascii=False, sort_keys=True) for r in records]
        body = json.dumps(head, ensure_ascii=False)[:-1]
        sep = ", " if head else ""
        text = body + sep + f'"{one_record_per_line}": [\n' + ",\n".join(lines) + "\n]}\n"
    else:
        text = json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _key(rec: dict) -> tuple:
    return (rec["collected_at"][:10], rec["route"], rec["depart_date"], rec["source"])


def merge_records(existing: list[dict], new: list[dict]) -> tuple[list[dict], int]:
    """같은 (수집일, 노선, 출발일, 소스)는 하루 한 건만 남기고 가장 최근 관측으로 갱신.

    반환: (병합된 목록, 새로 추가된 건수)
    """
    index = {_key(r): i for i, r in enumerate(existing)}
    merged = list(existing)
    added = 0
    for rec in new:
        k = _key(rec)
        if k in index:
            merged[index[k]] = rec
        else:
            index[k] = len(merged)
            merged.append(rec)
            added += 1
    merged.sort(key=lambda r: (r["collected_at"], r["route"], r["depart_date"], r["source"]))
    return merged, added


def load_history(path: Path) -> dict:
    doc = read_json(path, {"schema_version": SCHEMA_VERSION, "records": []})
    if doc.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"history.json 스키마 버전 불일치: {doc.get('schema_version')}")
    return doc


def save_history(path: Path, doc: dict) -> None:
    write_json_atomic(path, doc, one_record_per_line="records")

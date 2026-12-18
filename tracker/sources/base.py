from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from ..models import Quote, Route


class SourceError(Exception):
    """소스 호출이 실패했을 때. 메시지에는 비밀값을 넣지 않는다."""


@dataclass
class FillResult:
    """날짜별 보충 조회 결과. errors는 예외가 난 날짜 수만큼, attempts는 조회한 날짜 수."""

    quotes: list[Quote] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    attempts: int = 0


class PriceSource(ABC):
    name: str = "base"

    def __init__(self, settings: dict[str, Any], raw_dir: Path | None = None):
        self.settings = settings
        self.raw_dir = raw_dir

    @abstractmethod
    def available(self) -> tuple[bool, str]:
        """(사용 가능 여부, 불가 사유)."""

    @abstractmethod
    def fetch(self, route: Route, start: date, end: date) -> list[Quote]:
        """start~end 출발편의 날짜별 최저가. 실패 시 SourceError."""

    def fetch_dates(self, route: Route, dates: list[date]) -> FillResult | None:
        """특정 출발일들만 조회(빈 날짜 보충용). 지원하지 않는 소스는 None."""
        return None

    def dump_raw(self, label: str, payload: Any) -> None:
        """--dump-raw 사용 시 원본 응답을 저장해 테스트 픽스처로 쓴다."""
        if self.raw_dir is None:
            return
        self.raw_dir.mkdir(parents=True, exist_ok=True)
        path = self.raw_dir / f"{self.name}_{label}.json"
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")


def cheapest_per_date(quotes: list[Quote]) -> list[Quote]:
    best: dict[str, Quote] = {}
    for q in quotes:
        cur = best.get(q.depart_date)
        if cur is None or q.price_krw < cur.price_krw:
            best[q.depart_date] = q
    return sorted(best.values(), key=lambda q: q.depart_date)

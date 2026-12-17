from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date


@dataclass(frozen=True)
class Route:
    id: str
    origin: str
    destination: str
    city: str


@dataclass(frozen=True)
class Quote:
    """수집된 편도 최저가 한 건."""

    route: str
    city: str
    depart_date: str  # YYYY-MM-DD
    price_krw: int
    source: str
    airline: str | None = None
    stops: int | None = None

    def to_record(self, collected_at: str) -> dict:
        return {"collected_at": collected_at, **asdict(self), "return_date": None}


@dataclass
class RouteResult:
    route: str
    source: str | None = None
    quotes: list[Quote] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return bool(self.quotes)


def parse_iso_date(value: str) -> date:
    return date.fromisoformat(value[:10])

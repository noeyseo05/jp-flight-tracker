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


# Google Flights(fast-flights)는 항공사 이름을 주므로 IATA 코드로 바꿔 비교한다
AIRLINE_NAMES = {
    "MM": ("peach", "피치"),
    "7C": ("jeju air", "제주항공"),
    "LJ": ("jin air", "진에어"),
    "KE": ("korean air", "대한항공"),
    "OZ": ("asiana", "아시아나"),
    "TW": ("t'way", "tway", "티웨이"),
    "BX": ("air busan", "에어부산"),
    "ZE": ("eastar", "이스타"),
    "RS": ("air seoul", "에어서울"),
    "JL": ("japan airlines", "일본항공"),
    "NH": ("all nippon", "ana", "전일본공수"),
}


def airline_codes(value: str | None) -> set[str]:
    """'7C', 'Jeju Air', '제주항공, 진에어' 같은 값을 IATA 코드 집합으로."""
    if not value:
        return set()
    out = set()
    for part in str(value).split(","):
        p = part.strip()
        if p.upper() in AIRLINE_NAMES:
            out.add(p.upper())
            continue
        low = p.lower()
        for code, names in AIRLINE_NAMES.items():
            if any(n == low or (len(n) > 3 and n in low) for n in names):
                out.add(code)
    return out


@dataclass(frozen=True)
class QuoteFilter:
    """settings.yaml의 filters. airlines가 비면 항공사 제한 없음."""

    airlines: frozenset[str] = frozenset()
    direct_only: bool = False

    @classmethod
    def from_settings(cls, settings: dict | None) -> QuoteFilter:
        f = (settings or {}).get("filters") or {}
        return cls(
            airlines=frozenset(str(a).upper() for a in f.get("airlines") or []),
            direct_only=bool(f.get("direct_only", False)),
        )

    def allows(self, airline: str | None, stops: int | None) -> bool:
        if self.direct_only and stops != 0:
            return False  # 경유 정보가 없으면 직항으로 보지 않는다
        if self.airlines:
            codes = airline_codes(airline)
            # 여러 항공사 공동 운항이면 모두 대상 항공사여야 한다
            if not codes or not codes <= self.airlines:
                return False
        return True

    def describe(self) -> str:
        parts = []
        if self.airlines:
            parts.append("항공사 " + "·".join(sorted(self.airlines)))
        if self.direct_only:
            parts.append("직항만")
        return ", ".join(parts) or "제한 없음"

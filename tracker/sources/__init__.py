from __future__ import annotations

from typing import Any

from .base import PriceSource, SourceError
from .google_flights import GoogleFlightsSource
from .travelpayouts import TravelpayoutsSource

__all__ = ["PriceSource", "SourceError", "build_sources"]

_REGISTRY = {
    TravelpayoutsSource.name: TravelpayoutsSource,
    GoogleFlightsSource.name: GoogleFlightsSource,
}


def build_sources(settings: dict[str, Any], raw_dir=None) -> list[PriceSource]:
    sources = []
    for name in settings["sources"]:
        if name not in _REGISTRY:
            raise ValueError(f"알 수 없는 소스: {name}")
        sources.append(_REGISTRY[name](settings, raw_dir=raw_dir))
    return sources

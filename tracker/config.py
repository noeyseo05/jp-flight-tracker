from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from .models import Route

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"


@dataclass(frozen=True)
class Config:
    routes: list[Route]
    settings: dict[str, Any]


def load_config(config_dir: Path = CONFIG_DIR) -> Config:
    routes_doc = yaml.safe_load((config_dir / "routes.yaml").read_text(encoding="utf-8"))
    settings = yaml.safe_load((config_dir / "settings.yaml").read_text(encoding="utf-8"))
    routes = [Route(**r) for r in routes_doc["routes"]]
    ids = [r.id for r in routes]
    if len(ids) != len(set(ids)):
        raise ValueError("routes.yaml에 중복된 route id가 있습니다")
    return Config(routes=routes, settings=settings)

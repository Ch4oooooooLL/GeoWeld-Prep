from __future__ import annotations

from copy import deepcopy
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml

from .schemas import AppConfig


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _merge(result[key], value)
        else:
            result[key] = value
    return result


def load_config(paths: list[Path] | None = None) -> AppConfig:
    """Load system defaults, followed by optional company/project overrides."""
    default_path = files("geoweld_prep.config").joinpath("defaults.yaml")
    data = yaml.safe_load(default_path.read_text(encoding="utf-8")) or {}
    for path in paths or []:
        if path.exists():
            override = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
            data = _merge(data, override)
    return AppConfig.model_validate(data)


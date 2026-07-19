from __future__ import annotations

from copy import deepcopy
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml

from legiverted.models import PipelineConfig

PROFILE_NAMES = ("fast", "standard", "academic", "strict-citation")


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def _repo_profile_path(profile: str) -> Path | None:
    candidate = Path(__file__).resolve().parents[2] / "configs" / f"{profile}.yaml"
    return candidate if candidate.exists() else None


def load_profile(profile: str, config_path: Path | None = None) -> PipelineConfig:
    if profile not in PROFILE_NAMES:
        names = ", ".join(PROFILE_NAMES)
        raise ValueError(f"Unknown profile '{profile}'. Expected one of: {names}.")

    profile_path = _repo_profile_path(profile)
    if profile_path is None:
        packaged = files("legiverted") / "profiles" / f"{profile}.yaml"
        base_data = yaml.safe_load(packaged.read_text(encoding="utf-8"))
    else:
        base_data = yaml.safe_load(profile_path.read_text(encoding="utf-8"))

    if config_path is not None:
        override_data = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        base_data = _deep_merge(base_data, override_data)

    return PipelineConfig.model_validate(base_data)

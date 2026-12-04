from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml


def load_yaml(path: str | Path) -> dict[str, Any]:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}


def load_profile(path: str | Path = "config/profile.yaml") -> dict[str, Any]:
    """The candidate profile: the SCOUT_PROFILE variable, else a local override file, else `path`."""
    inline = os.getenv("SCOUT_PROFILE", "").strip()
    if inline:
        data = yaml.safe_load(inline)
        if not isinstance(data, dict):
            raise ValueError("SCOUT_PROFILE must contain the profile as YAML")
        return data
    override = Path(path).with_name("profile.local.yaml")
    return load_yaml(override if override.exists() else path)


def load_labels(path: str | Path = "config/labels.yml") -> list[dict[str, str]]:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or []
    if not isinstance(data, list):
        raise ValueError("labels config must be a list")
    return data

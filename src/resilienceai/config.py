"""Load the experiment configuration. There are no hidden defaults elsewhere."""

from __future__ import annotations

from pathlib import Path

import yaml

REQUIRED_SECTIONS = ("capture", "pipeline", "models", "health", "experiment")


def load_config(path: str | Path = "config/default.yaml") -> dict:
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"Config file not found: {path}. Run from the project folder.")
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    missing = [s for s in REQUIRED_SECTIONS if s not in (config or {})]
    if missing:
        raise ValueError(f"Config {path} is missing sections: {missing}")
    return config

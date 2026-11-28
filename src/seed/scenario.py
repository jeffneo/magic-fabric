"""Scenario loading."""

from __future__ import annotations

from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SCENARIO_DIR = REPO_ROOT / "scenarios" / "investment_ops"


def load_scenario(scenario_dir: Path = DEFAULT_SCENARIO_DIR) -> dict:
    with open(scenario_dir / "scenario.yaml") as f:
        return yaml.safe_load(f)

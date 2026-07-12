"""Stable identity helpers shared by Bundle and legacy report readers."""

from __future__ import annotations


def legacy_strategy_id(source_path: str) -> str:
    normalized = str(source_path).replace("\\", "/").strip().casefold()
    return f"legacy:{normalized}"

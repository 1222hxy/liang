"""Script-style Python-file strategy façade over the single-symbol runtime."""

from __future__ import annotations

from .api import FacadeRuntime, build_namespace
from .loader import load_script_strategy
from .strategy import ScriptStrategy

__all__ = ["FacadeRuntime", "build_namespace", "load_script_strategy", "ScriptStrategy"]

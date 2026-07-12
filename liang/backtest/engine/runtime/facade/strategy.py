"""``ScriptStrategy`` — adapts a loaded strategy file to the runtime on_bar loop.

Implements the existing ``RuntimeStrategy`` contract (``prepare`` + ``on_bar``)
so it plugs into ``run_runtime_backtest`` unchanged. ``initialize`` runs once on
the first bar (the runner has no context before the loop starts); ``handle_data``
runs every bar; timed ``run_daily`` callbacks fire on the first bar at or after
their UTC ``HH:MM`` each day (or every bar when registered with
``time="every_bar"``).
"""

from __future__ import annotations

import datetime as _dt
import os as _os
from typing import Any, Callable

from ..strategies_runtime import RuntimeStrategy
from .api import FacadeRuntime


class ScriptStrategy(RuntimeStrategy):
    """A user strategy ``.py`` file, driven through the imperative ctx.orders runtime."""

    market = "futures"
    is_script_facade = True

    def __init__(self, *, runtime: FacadeRuntime, initialize: Callable[[Any], None],
                 handle_data: Callable[[Any, Any], None],
                 before_trading_start: Callable[[Any], None] | None,
                 after_trading_end: Callable[[Any], None] | None,
                 params: dict[str, Any] | None, filename: str) -> None:
        self.runtime = runtime
        self._initialize = initialize
        self._handle_data = handle_data
        self._before = before_trading_start
        self._after = after_trading_end
        self.params = params or {}
        base = _os.path.basename(filename or "strategy")
        self.id = f"script-{_os.path.splitext(base)[0] or 'strategy'}"
        self.name = f"Script strategy ({base})"
        self._initialized = False
        self._last_day: _dt.date | None = None

    def prepare(self, bars: list[dict[str, Any]]) -> None:
        self._bars = bars

    def initialize_context(self, ctx: Any) -> None:
        rt = self.runtime
        rt.bind(ctx)
        if not self._initialized:
            self._initialize(rt.context)
            self._initialized = True

    def on_bar(self, ctx: Any) -> None:
        self.initialize_context(ctx)
        rt = self.runtime
        current = _dt.datetime.fromtimestamp(ctx.now, _dt.timezone.utc)
        day = current.date()
        new_day = day != self._last_day
        if new_day:
            self._last_day = day
            if self._before is not None:
                self._before(rt.context)

        self._handle_data(rt.context, rt.current_data())

    def indicator_series(self) -> dict[str, list[float | None]]:
        return {}

    def custom_series(self) -> dict[str, list[dict[str, float | int]]]:
        return self.runtime.custom_series

    def reset_for_resume(self) -> None:
        self.runtime.reset_for_resume()
        self._initialized = False
        self._last_day = None

    def checkpoint_runtime_state(self) -> dict[str, Any]:
        return {
            "version": 1,
            "lastDay": self._last_day.isoformat() if self._last_day else None,
            "facade": self.runtime.checkpoint_state(),
        }

    def restore_runtime_state(self, snapshot: dict[str, Any]) -> None:
        if snapshot.get("version") != 1:
            raise ValueError("unsupported script runtime checkpoint version")
        last_day = snapshot.get("lastDay")
        self._last_day = (
            _dt.date.fromisoformat(str(last_day))
            if last_day is not None
            else None
        )
        self.runtime.restore_checkpoint_state(snapshot.get("facade") or {})

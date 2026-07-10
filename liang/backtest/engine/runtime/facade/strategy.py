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
        self._schedule_last_run: dict[int, _dt.date] = {}

    def prepare(self, bars: list[dict[str, Any]]) -> None:
        # No context yet; initialize() runs on the first on_bar instead.
        self._bars = bars

    def on_bar(self, ctx: Any) -> None:
        rt = self.runtime
        rt.bind(ctx)
        if not self._initialized:
            self._initialize(rt.context)
            self._initialized = True

        current = _dt.datetime.fromtimestamp(ctx.now, _dt.timezone.utc)
        day = current.date()
        new_day = day != self._last_day
        if new_day:
            self._last_day = day
            if self._before is not None:
                self._before(rt.context)

        current_minute = current.hour * 60 + current.minute
        for index, (func, when) in enumerate(rt.scheduled):
            if when == "every_bar":
                func(rt.context)
                continue
            hour, minute = (int(part) for part in when.split(":"))
            scheduled_minute = hour * 60 + minute
            if (
                self._schedule_last_run.get(index) != day
                and current_minute >= scheduled_minute
            ):
                func(rt.context)
                self._schedule_last_run[index] = day

        self._handle_data(rt.context, rt.current_data())

    def indicator_series(self) -> dict[str, list[float | None]]:
        return {}

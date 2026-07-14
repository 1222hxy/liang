"""Shared causal strategy lifecycle for replay and venue drivers."""

from __future__ import annotations

from typing import Any


class StrategyLifecycle:
    """Initialize once, dispatch prior facts, then enter a decision callback."""

    def __init__(self, ctx: Any, dispatcher: Any) -> None:
        self.ctx = ctx
        self.dispatcher = dispatcher
        self._initialized: set[int] = set()

    def initialize(self, strategy: Any) -> None:
        key = id(strategy)
        if key in self._initialized:
            return
        callback = getattr(strategy, "initialize_context", None)
        if not callable(callback):
            callback = getattr(strategy, "initialize", None)
        if callable(callback):
            callback(self.ctx)
        self._initialized.add(key)

    def dispatch_callbacks(self) -> None:
        self.dispatcher.dispatch_once()

    def dispatch_bar(
        self,
        strategy: Any,
        *,
        previous_time: int | None,
        now: int,
    ) -> None:
        self.initialize(strategy)
        self.dispatch_callbacks()
        self.ctx.scheduler.advance(previous_time, now, self.ctx)
        callback = getattr(strategy, "on_bar", None)
        if callable(callback):
            callback(self.ctx)

    def dispatch_market_event(self, strategy: Any, event: Any) -> None:
        self.initialize(strategy)
        self.dispatch_callbacks()
        callback = getattr(strategy, "on_market_event", None)
        if callable(callback):
            callback(self.ctx, event)


__all__ = ["StrategyLifecycle"]

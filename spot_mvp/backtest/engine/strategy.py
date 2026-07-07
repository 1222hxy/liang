"""Strategy base class, decision protocol, and registry.

A strategy is precomputed once over the full bar series (each indicator value
at index i uses only bars 0..i — see indicators.py), then queried per bar. It
returns a Decision describing intent for the CURRENT bar close; the engine
executes that intent on the NEXT bar open, which is what keeps the whole system
causal (no look-ahead).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class Decision:
    """Intent emitted on a bar close, executed on the next bar's open.

    Legacy long/flat spot protocol. Kept intact so the existing spot engine and
    its four built-in strategies keep producing byte-identical reports. Futures
    strategies use the declarative ``TargetPosition`` below instead.
    """
    action: str = "hold"                 # "enter" | "exit" | "hold"
    target_fraction: float = 0.0         # equity fraction to allocate on enter
    reason: str = "signal"
    stop_pct: float | None = None        # protective stop as fraction below entry
    take_pct: float | None = None        # take-profit as fraction above entry
    trail_pct: float | None = None       # trailing stop as fraction below peak
    indicators: dict[str, float] | None = None  # per-bar indicator values for charting


@dataclass
class TargetPosition:
    """Declarative target position a strategy wants to hold at a decision point.

    The engine is responsible for moving the current position to this target
    (how many units to trade, at what price, taker/maker). This decouples the
    strategy from any single engine's order API, so one strategy object drives
    both the bar-level and (future) tick-level futures engines. See design doc
    ``07-futures-strategy-framework.md`` §2.
    """
    target_fraction: float = 0.0         # target notional / equity; +long, -short, 0 flat
    leverage: float = 1.0                # target leverage (1 = unlevered)
    reason: str = "signal"
    stop_pct: float | None = None        # protective stop as fraction from entry (direction-aware)
    take_pct: float | None = None        # take-profit as fraction from entry (direction-aware)
    trail_pct: float | None = None       # trailing stop as fraction from the best price seen
    order_style: str = "taker"           # "taker" (market) | "maker" (passive) — bar engine treats both as taker
    limit_offset_ticks: int = 0          # maker limit offset from best price, in ticks (reserved)
    indicators: dict[str, float] | None = None  # per-bar indicator values for charting


@dataclass
class StrategyContext:
    """Engine-agnostic view of what a strategy can see at a decision point.

    Bar-level engine populates the bar fields; the tick-level engine will
    populate the same shared fields (position/equity/mark_price/funding_rate).
    Causality rule: only bars[0..index] are readable — never a future bar.
    """
    index: int
    bar: dict[str, Any]                  # current close bar
    bars: list[dict[str, Any]]           # full series (read only 0..index)
    position: float = 0.0                # current signed position quantity
    equity: float = 0.0
    mark_price: float = 0.0
    funding_rate: float = 0.0            # current funding interval rate (0 until funding is modelled)
    params: dict[str, Any] | None = None


class Strategy:
    id: str = "base"
    name: str = "Base"
    description: str = ""
    market: str = "spot"                 # "spot" | "futures" — gates shorting/leverage

    def __init__(self, params: dict[str, Any]):
        self.params = params

    def prepare(self, bars: list[dict[str, Any]]) -> None:
        """Precompute indicators over the whole series. Override in subclasses."""
        raise NotImplementedError

    def decide(self, index: int, bar: dict[str, Any], in_position: bool) -> Decision:
        """Return intent for this bar close. Override in subclasses.

        Spot strategies override this with the legacy signature (returning a
        ``Decision``). Futures strategies override with ``decide(self, ctx)``
        returning a ``TargetPosition``; the futures engine calls it with a
        single ``StrategyContext`` argument.
        """
        raise NotImplementedError

    def indicator_series(self) -> dict[str, list[float | None]]:
        """Named indicator curves for the report (aligned to bars)."""
        return {}


def decision_to_target(decision: Decision, *, cap_fraction: float) -> TargetPosition:
    """Adapt a legacy long/flat ``Decision`` to a declarative ``TargetPosition``.

    ``enter`` → hold ``+cap_fraction`` of equity long; ``exit`` → flat; ``hold``
    leaves the target unchanged (the caller keeps the current position). This is
    the forward-compatible bridge that lets existing spot strategies run on the
    unified futures engine (long-only, leverage 1). Not wired into the spot
    engine itself, which stays untouched for zero-regression.
    """
    if decision.action == "enter":
        frac = cap_fraction if decision.target_fraction <= 0 else decision.target_fraction
        return TargetPosition(
            target_fraction=abs(frac),
            leverage=1.0,
            reason=decision.reason,
            stop_pct=decision.stop_pct,
            take_pct=decision.take_pct,
            trail_pct=decision.trail_pct,
            indicators=decision.indicators,
        )
    if decision.action == "exit":
        return TargetPosition(target_fraction=0.0, reason=decision.reason,
                              indicators=decision.indicators)
    return TargetPosition(target_fraction=0.0, reason="hold", indicators=decision.indicators)


_REGISTRY: dict[str, Callable[[dict[str, Any]], Strategy]] = {}


def register_strategy(strategy_id: str, factory: Callable[[dict[str, Any]], Strategy]) -> None:
    _REGISTRY[strategy_id] = factory


def create_strategy(strategy_id: str, params: dict[str, Any]) -> Strategy:
    factory = _REGISTRY.get(strategy_id)
    if factory is None:
        raise ValueError(f"Unknown strategy id: {strategy_id}")
    return factory(params)


def registered_strategies() -> list[str]:
    return sorted(_REGISTRY)

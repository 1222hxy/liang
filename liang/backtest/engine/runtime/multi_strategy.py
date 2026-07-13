"""Deterministic multi-strategy scheduling over one standard runtime account."""

from __future__ import annotations

from dataclasses import dataclass
import traceback
from typing import Any, Mapping, Sequence

from .context import OrdersFacade, PositionsFacade, RuntimeContext, StrategyState
from .dispatcher import RuntimeEventDispatcher
from .orders import BacktestOrderGateway
from .risk_gate import RuntimeRiskStrategySpec, resolve_strategy_risk_settings


@dataclass(slots=True)
class StrategyRuntimeSlot:
    strategy_id: str
    strategy: Any
    context: RuntimeContext | None = None
    dispatcher: RuntimeEventDispatcher | None = None
    previous_time: int | None = None
    paused: bool = False
    pause_reason: str = ""


class MultiStrategyRuntime:
    """Compose isolated strategy contexts over one account, gateway, and Gate."""

    def __init__(
        self,
        strategies: Sequence[Any],
        *,
        pause_on_error: bool = True,
    ) -> None:
        if not strategies:
            raise ValueError("multi-strategy runtime requires at least one strategy")
        settings = [resolve_strategy_risk_settings(item) for item in strategies]
        strategy_ids = [item[0] for item in settings]
        if len(set(strategy_ids)) != len(strategy_ids):
            raise ValueError("multi-strategy runtime requires unique strategy ids")
        ordered = sorted(zip(settings, strategies, strict=True), key=lambda item: item[0][0])
        self._slots = {
            setting[0]: StrategyRuntimeSlot(setting[0], strategy)
            for setting, strategy in ordered
        }
        self.runtime_risk_specs = tuple(
            RuntimeRiskStrategySpec(
                strategy_id=setting[0],
                risk_mode=setting[1],
                clip_policy=setting[2],
                dynamic_risk_budget=(
                    getattr(strategy, "dynamic_risk_budget", None)
                ),
            )
            for setting, strategy in ordered
        )
        default = self.runtime_risk_specs[0]
        self.id = default.strategy_id
        self.risk_mode = default.risk_mode.value.lower()
        self.risk_clip_policy = default.clip_policy.value.lower()
        self.params: dict[str, Any] = {}
        self._pause_on_error = bool(pause_on_error)
        self._root_context: RuntimeContext | None = None

    @property
    def slots(self) -> Mapping[str, StrategyRuntimeSlot]:
        return self._slots

    def prepare(self, bars: list[dict[str, Any]]) -> None:
        for slot in self._slots.values():
            prepare = getattr(slot.strategy, "prepare", None)
            if callable(prepare):
                prepare(bars)

    def initialize_context(self, root: RuntimeContext) -> None:
        gateway = root.orders._gateway
        if not isinstance(gateway, BacktestOrderGateway):
            raise TypeError("multi-strategy runtime requires BacktestOrderGateway")
        provider = (
            root.positions._provider
            if isinstance(root.positions, PositionsFacade)
            else root.positions
        )
        self._root_context = root
        for strategy_id, slot in self._slots.items():
            scoped_gateway = gateway.for_strategy(strategy_id)
            orders = OrdersFacade(scoped_gateway)
            orders._advance(root.now, root.data.mark_price(), root.symbol)
            child = RuntimeContext(
                data=root.data,
                account=root.account,
                positions=provider,
                orders=orders,
                symbol=root.symbol,
                instrument_type=root.instrument_type,
                params=getattr(slot.strategy, "params", {}) or {},
                risk=scoped_gateway.risk_context,
                state=StrategyState(),
                candidate_symbols=tuple(root.candidate_symbols),
            )
            slot.context = child
            slot.dispatcher = RuntimeEventDispatcher(
                scoped_gateway,
                child,
                report_events=root.runtime_events,
            )
            initialize = getattr(slot.strategy, "initialize_context", None)
            if not callable(initialize):
                initialize = getattr(slot.strategy, "initialize", None)
            if callable(initialize):
                initialize(child)

    def on_bar(self, root: RuntimeContext) -> None:
        if self._root_context is None:
            raise RuntimeError("multi-strategy runtime is not initialized")
        for strategy_id, slot in self._slots.items():
            if slot.context is None or slot.dispatcher is None:
                raise RuntimeError(f"strategy slot {strategy_id!r} is not initialized")
            child = slot.context
            child.orders._advance(root.now, root.data.mark_price(), root.symbol)
            slot.dispatcher.dispatch_once()
            child.scheduler.advance(slot.previous_time, root.now, child)
            slot.previous_time = root.now
            if slot.paused:
                continue
            try:
                slot.strategy.on_bar(child)
            except Exception as exc:  # noqa: BLE001 - per-strategy isolation boundary
                if not self._pause_on_error:
                    raise
                self.pause(
                    strategy_id,
                    reason=f"strategy-error:{type(exc).__name__}",
                )
                root.runtime_events.append({
                    "eventType": "STRATEGY_PAUSED",
                    "time": root.now,
                    "strategyId": strategy_id,
                    "reason": slot.pause_reason,
                    "error": str(exc),
                    "traceback": traceback.format_exc(),
                })

    def pause(self, strategy_id: str, *, reason: str = "manual-pause") -> None:
        try:
            slot = self._slots[strategy_id]
        except KeyError as exc:
            raise KeyError(f"unknown strategy {strategy_id!r}") from exc
        if slot.paused:
            return
        slot.paused = True
        slot.pause_reason = str(reason)
        if slot.context is not None:
            slot.context.orders.cancel_all()

    def resume(self, strategy_id: str) -> None:
        try:
            slot = self._slots[strategy_id]
        except KeyError as exc:
            raise KeyError(f"unknown strategy {strategy_id!r}") from exc
        slot.paused = False
        slot.pause_reason = ""

    def checkpoint_runtime_state(self) -> dict[str, Any]:
        return {
            "version": 1,
            "strategies": {
                strategy_id: {
                    "paused": slot.paused,
                    "pauseReason": slot.pause_reason,
                    "previousTime": slot.previous_time,
                    "state": (
                        slot.context.state.snapshot()
                        if slot.context is not None
                        else {}
                    ),
                    "scheduler": (
                        slot.context.scheduler.snapshot()
                        if slot.context is not None
                        else {"version": 1, "events": []}
                    ),
                    "dispatcher": (
                        slot.dispatcher.snapshot()
                        if slot.dispatcher is not None
                        else {"version": 1, "orderCursor": 0, "fillCursor": 0, "sequence": 0}
                    ),
                    "strategyRuntime": _strategy_checkpoint(slot.strategy),
                }
                for strategy_id, slot in self._slots.items()
            },
        }

    def restore_runtime_state(self, snapshot: Mapping[str, Any]) -> None:
        if snapshot.get("version") != 1:
            raise ValueError("unsupported multi-strategy checkpoint version")
        strategies = snapshot.get("strategies")
        if not isinstance(strategies, Mapping) or set(strategies) != set(self._slots):
            raise ValueError("multi-strategy checkpoint identity differs")
        for strategy_id, slot in self._slots.items():
            if slot.context is None or slot.dispatcher is None:
                raise RuntimeError("multi-strategy restore requires initialized contexts")
            row = dict(strategies[strategy_id])
            slot.paused = bool(row["paused"])
            slot.pause_reason = str(row["pauseReason"])
            previous = row.get("previousTime")
            slot.previous_time = None if previous is None else int(previous)
            slot.context.state.restore(dict(row["state"]))
            slot.context.scheduler.restore(dict(row["scheduler"]))
            slot.dispatcher.restore(dict(row["dispatcher"]))
            _restore_strategy_checkpoint(slot.strategy, dict(row["strategyRuntime"]))

    def reset_for_resume(self) -> None:
        self._root_context = None
        for slot in self._slots.values():
            slot.context = None
            slot.dispatcher = None
            slot.previous_time = None
            reset = getattr(slot.strategy, "reset_for_resume", None)
            if callable(reset):
                reset()


def run_multi_strategy_backtest(
    bars: list[dict[str, Any]],
    strategies: Sequence[Any],
    config: Any,
    *,
    symbol: str,
    **kwargs: Any,
):
    from .runner import run_runtime_backtest

    runtime = MultiStrategyRuntime(strategies)
    return run_runtime_backtest(
        bars,
        runtime,
        config,
        symbol=symbol,
        **kwargs,
    )


def _strategy_checkpoint(strategy: Any) -> dict[str, Any]:
    snapshot = getattr(strategy, "checkpoint_runtime_state", None)
    if not callable(snapshot):
        return {}
    value = snapshot()
    if not isinstance(value, Mapping):
        raise ValueError("strategy runtime checkpoint hook must return an object")
    return dict(value)


def _restore_strategy_checkpoint(strategy: Any, snapshot: Mapping[str, Any]) -> None:
    if not snapshot:
        return
    restore = getattr(strategy, "restore_runtime_state", None)
    if not callable(restore):
        raise ValueError("strategy runtime checkpoint cannot be restored")
    restore(dict(snapshot))


__all__ = [
    "MultiStrategyRuntime",
    "StrategyRuntimeSlot",
    "run_multi_strategy_backtest",
]

"""Portfolio account used by observed-liquidity replay."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Mapping

from ..account_kernel import AccountKernel, LedgerPosition
from ..config import RunConfig
from ..types import FillEvent


ObservedPosition = LedgerPosition


@dataclass(slots=True)
class ObservedFuturesAccount:
    initial_capital: float
    market_type: str = "futures"
    position_mode: str = "one_way"
    margin_mode: str = "isolated"
    symbols: tuple[str, ...] = ("BTCUSDT",)
    wallet_balance: float = field(init=False)
    positions: dict[str, ObservedPosition] = field(default_factory=dict, init=False)
    trades: list[dict[str, Any]] = field(default_factory=list, init=False)
    total_fees: float = field(default=0.0, init=False)
    total_maker_fees: float = field(default=0.0, init=False)
    total_taker_fees: float = field(default=0.0, init=False)
    total_execution_slippage: float = field(default=0.0, init=False)
    _fill_sequence: int = field(default=0, init=False, repr=False)
    _kernel: AccountKernel = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if not math.isfinite(self.initial_capital) or self.initial_capital <= 0:
            raise ValueError("initial_capital must be positive and finite")
        self.market_type = str(self.market_type).strip().lower()
        if self.market_type not in {"spot", "futures"}:
            raise ValueError("market_type must be spot or futures")
        if self.position_mode not in {"one_way", "hedge"}:
            raise ValueError("position_mode must be one_way or hedge")
        if self.market_type == "spot":
            if self.position_mode != "one_way":
                raise ValueError("spot observed-liquidity replay requires one_way position mode")
            if self.margin_mode not in {"cash", "isolated"}:
                raise ValueError("spot observed-liquidity replay requires cash margin mode")
            self.margin_mode = "cash"
        elif self.margin_mode != "isolated":
            raise ValueError("observed-liquidity replay currently supports isolated margin only")
        self.symbols = tuple(
            dict.fromkeys(str(item).strip().upper() for item in self.symbols)
        )
        if not self.symbols or any(not item for item in self.symbols):
            raise ValueError("observed-liquidity account requires symbols")
        self._kernel = AccountKernel(
            RunConfig(
                market=self.market_type,
                symbols=self.symbols,
                primary_symbol=self.symbols[0],
                timeframe="1m",
                margin_mode=self.margin_mode,
                position_mode=self.position_mode,
                leverage_by_symbol={item: 1.0 for item in self.symbols},
                execution_mode="l1",
            ),
            self.initial_capital,
        )
        self.positions = self._kernel.positions
        self.trades = self._kernel.trades
        self._sync_kernel_totals()

    @property
    def is_spot(self) -> bool:
        return self.market_type == "spot"

    def position(
        self,
        position_side: str = "BOTH",
        *,
        symbol: str | None = None,
    ) -> ObservedPosition | None:
        side = "BOTH" if self.position_mode == "one_way" else str(position_side).upper()
        if symbol is not None:
            return self.positions.get(self._position_key(symbol, side))
        matches = [
            position
            for key, position in self.positions.items()
            if key.endswith(f":{side}")
        ]
        return matches[0] if len(matches) == 1 else None

    def equity(self, mark_price: float | Mapping[str, float]) -> float:
        marks = {
            position.symbol: self._mark(mark_price, position.symbol)
            for position in self.positions.values()
        }
        if marks:
            self._kernel.update_marks(marks)
        return self._kernel.equity

    @property
    def available_balance(self) -> float:
        return self._kernel.available_balance

    @property
    def initial_margin(self) -> float:
        return self._kernel.initial_margin

    def maintenance_margin(self, mark_price: float | Mapping[str, float]) -> float:
        self.equity(mark_price)
        return self._kernel.maintenance_margin

    def unrealized_pnl(self, mark_price: float | Mapping[str, float]) -> float:
        self.equity(mark_price)
        return self._kernel.unrealized_pnl

    def exposure(self, mark_price: float | Mapping[str, float]) -> float:
        notional = sum(
            abs(position.quantity) * self._mark(mark_price, position.symbol)
            for position in self.positions.values()
        )
        if notional <= 0:
            return 0.0
        equity = self.equity(mark_price)
        if equity <= 0:
            return float("inf")
        return notional / equity

    def apply_fill(
        self,
        *,
        symbol: str,
        side: str,
        position_side: str,
        price: float,
        quantity: float,
        fee: float,
        is_maker: bool,
        execution_slippage: float,
        time: int,
        sequence: int,
        reason: str,
    ) -> None:
        for label, value in (
            ("price", price),
            ("quantity", quantity),
            ("fee", fee),
            ("execution_slippage", execution_slippage),
        ):
            if not math.isfinite(value):
                raise ValueError(f"{label} must be finite")
        if price <= 0:
            raise ValueError("price must be positive")
        if quantity <= 0:
            return
        if fee < 0 and abs(fee) >= price * quantity:
            raise ValueError("fee rebate cannot equal or exceed fill notional")
        if execution_slippage < 0:
            raise ValueError("execution_slippage must be non-negative")
        symbol = str(symbol).upper()
        if self.is_spot:
            position = self.position("BOTH", symbol=symbol)
            if side == "SELL" and (
                position is None or quantity > position.quantity + 1e-12
            ):
                raise ValueError("spot fill would create a short position")
            notional = price * quantity
            if side == "BUY" and notional + fee > self.wallet_balance + 1e-12:
                raise ValueError("insufficient spot cash")
        if self.position_mode == "hedge":
            if position_side not in {"LONG", "SHORT"}:
                raise ValueError("hedge fills require position_side LONG or SHORT")
            opening = (position_side == "LONG" and side == "BUY") or (
                position_side == "SHORT" and side == "SELL"
            )
            position = self.position(position_side, symbol=symbol)
            if not opening and position is None:
                raise ValueError("hedge close fill has no position")
            if (
                not opening
                and position is not None
                and quantity > abs(position.quantity) + 1e-12
            ):
                raise ValueError("hedge close fill exceeds position quantity")
        self._fill_sequence += 1
        canonical_sequence = self._fill_sequence
        fill = FillEvent(
            fill_id=f"l1-account-{canonical_sequence}",
            engine_order_id="l1-account",
            client_order_id="l1-account",
            symbol=symbol,
            side=str(side).upper(),
            price=price,
            quantity=quantity,
            fee=fee,
            slippage=execution_slippage,
            precision_loss=0.0,
            notional=price * quantity,
            is_maker=is_maker,
            time=time,
            role=reason,
            position_side=str(position_side).upper(),
            sequence=canonical_sequence,
            source_event_id=f"l1-account:{canonical_sequence}:{sequence}",
            liquidity_role="maker" if is_maker else "taker",
            backend_timestamp=time,
        )
        self._kernel.apply_fill(fill)
        self._sync_kernel_totals()

    def snapshot_state(self) -> dict[str, Any]:
        return {
            "version": 2,
            "kernel": self._kernel.snapshot(),
        }

    def restore_state(self, value: Mapping[str, Any]) -> None:
        state = dict(value)
        if state.get("version") != 2 or not isinstance(state.get("kernel"), Mapping):
            raise ValueError("L1 account checkpoint identity differs")
        self._kernel.restore(state["kernel"])
        self._fill_sequence = int(state["kernel"].get("lastSequence", 0))
        self.positions = self._kernel.positions
        self.trades = self._kernel.trades
        self._sync_kernel_totals()

    def _sync_kernel_totals(self) -> None:
        self.wallet_balance = self._kernel.wallet_balance
        self.total_fees = self._kernel.total_fees
        self.total_maker_fees = self._kernel.total_maker_fees
        self.total_taker_fees = self._kernel.total_taker_fees
        self.total_execution_slippage = self._kernel.total_slippage

    @staticmethod
    def _position_key(symbol: str, position_side: str) -> str:
        return f"{str(symbol).upper()}:{str(position_side).upper()}"

    @staticmethod
    def _mark(mark_price: float | Mapping[str, float], symbol: str) -> float:
        if isinstance(mark_price, Mapping):
            return float(mark_price.get(str(symbol).upper(), 0.0))
        return float(mark_price)


__all__ = ["ObservedFuturesAccount", "ObservedPosition"]

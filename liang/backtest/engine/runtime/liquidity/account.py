"""Portfolio account used by observed-liquidity replay."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Mapping


@dataclass(slots=True)
class ObservedPosition:
    symbol: str
    position_side: str
    quantity: float
    entry_price: float
    entry_time: int
    entry_sequence: int
    entry_fee: float

    @property
    def sign(self) -> int:
        return 1 if self.quantity > 0 else (-1 if self.quantity < 0 else 0)

    @property
    def side(self) -> str:
        return "LONG" if self.quantity > 0 else "SHORT"

    def unrealized_pnl(self, mark_price: float) -> float:
        return (mark_price - self.entry_price) * self.quantity


@dataclass(slots=True)
class ObservedFuturesAccount:
    initial_capital: float
    market_type: str = "futures"
    position_mode: str = "one_way"
    margin_mode: str = "isolated"
    wallet_balance: float = field(init=False)
    positions: dict[str, ObservedPosition] = field(default_factory=dict, init=False)
    trades: list[dict[str, Any]] = field(default_factory=list, init=False)
    total_fees: float = field(default=0.0, init=False)
    total_maker_fees: float = field(default=0.0, init=False)
    total_taker_fees: float = field(default=0.0, init=False)
    total_execution_slippage: float = field(default=0.0, init=False)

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
        self.wallet_balance = float(self.initial_capital)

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
        if self.is_spot:
            return self.wallet_balance + sum(
                abs(position.quantity) * self._mark(mark_price, position.symbol)
                for position in self.positions.values()
            )
        return self.wallet_balance + sum(
            position.unrealized_pnl(self._mark(mark_price, position.symbol))
            for position in self.positions.values()
        )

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
        if self.is_spot:
            self.wallet_balance += (
                price * quantity - fee
                if side == "SELL"
                else -(price * quantity + fee)
            )
        else:
            self.wallet_balance -= fee
        self.total_fees += fee
        if is_maker:
            self.total_maker_fees += fee
        else:
            self.total_taker_fees += fee
        self.total_execution_slippage += execution_slippage
        if self.position_mode == "hedge":
            self._apply_hedge(
                symbol, side, position_side, price, quantity, fee, time, sequence, reason
            )
        else:
            self._apply_one_way(symbol, side, price, quantity, fee, time, sequence, reason)

    def _apply_one_way(
        self,
        symbol: str,
        side: str,
        price: float,
        quantity: float,
        fee: float,
        time: int,
        sequence: int,
        reason: str,
    ) -> None:
        signed = quantity if side == "BUY" else -quantity
        key = self._position_key(symbol, "BOTH")
        position = self.positions.get(key)
        if position is None:
            self.positions[key] = ObservedPosition(
                symbol, "BOTH", signed, price, time, sequence, fee
            )
            return
        if position.sign == (1 if signed > 0 else -1):
            self._add(position, signed, price, fee)
            return
        closing = min(abs(position.quantity), quantity)
        self._realize(position, price, closing, fee * closing / quantity, time, sequence, reason)
        remaining = quantity - closing
        if abs(position.quantity) <= 1e-12:
            self.positions.pop(key, None)
        if remaining > 1e-12:
            if self.is_spot:
                raise ValueError("spot fill would create a short position")
            new_signed = remaining if side == "BUY" else -remaining
            self.positions[key] = ObservedPosition(
                symbol, "BOTH", new_signed, price, time, sequence,
                fee * remaining / quantity,
            )

    def _apply_hedge(
        self,
        symbol: str,
        side: str,
        position_side: str,
        price: float,
        quantity: float,
        fee: float,
        time: int,
        sequence: int,
        reason: str,
    ) -> None:
        if position_side not in {"LONG", "SHORT"}:
            raise ValueError("hedge fills require position_side LONG or SHORT")
        opening = (position_side == "LONG" and side == "BUY") or (
            position_side == "SHORT" and side == "SELL"
        )
        key = self._position_key(symbol, position_side)
        position = self.positions.get(key)
        target_sign = 1 if position_side == "LONG" else -1
        if opening:
            if position is None:
                self.positions[key] = ObservedPosition(
                    symbol, position_side, target_sign * quantity, price,
                    time, sequence, fee,
                )
            else:
                self._add(position, target_sign * quantity, price, fee)
            return
        if position is None:
            return
        closing = min(abs(position.quantity), quantity)
        self._realize(position, price, closing, fee, time, sequence, reason)
        if abs(position.quantity) <= 1e-12:
            self.positions.pop(key, None)

    @staticmethod
    def _add(position: ObservedPosition, signed_quantity: float, price: float, fee: float) -> None:
        old = abs(position.quantity)
        added = abs(signed_quantity)
        position.entry_price = (position.entry_price * old + price * added) / (old + added)
        position.quantity += signed_quantity
        position.entry_fee += fee

    def _realize(
        self,
        position: ObservedPosition,
        price: float,
        quantity: float,
        exit_fee: float,
        time: int,
        sequence: int,
        reason: str,
    ) -> None:
        original = abs(position.quantity)
        fraction = quantity / original
        signed_quantity = position.sign * quantity
        gross = (price - position.entry_price) * signed_quantity
        entry_fee = position.entry_fee * fraction
        net = gross - entry_fee - exit_fee
        if not self.is_spot:
            self.wallet_balance += gross
        self.trades.append({
            "tradeId": f"T{len(self.trades) + 1:06d}",
            "symbol": position.symbol,
            "direction": position.side,
            "positionSide": position.position_side,
            "marginMode": self.margin_mode,
            "entryTime": position.entry_time,
            "exitTime": time,
            "entrySequence": position.entry_sequence,
            "exitSequence": sequence,
            "entryPrice": position.entry_price,
            "exitPrice": price,
            "quantity": quantity,
            "fees": entry_fee + exit_fee,
            "grossPnl": gross,
            "pnl": net,
            "exitReason": reason,
        })
        position.quantity -= signed_quantity
        position.entry_fee -= entry_fee

    @staticmethod
    def _position_key(symbol: str, position_side: str) -> str:
        return f"{str(symbol).upper()}:{str(position_side).upper()}"

    @staticmethod
    def _mark(mark_price: float | Mapping[str, float], symbol: str) -> float:
        if isinstance(mark_price, Mapping):
            return float(mark_price.get(str(symbol).upper(), 0.0))
        return float(mark_price)


__all__ = ["ObservedFuturesAccount", "ObservedPosition"]

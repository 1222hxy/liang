"""Single-symbol one-way/hedge account used by observed-liquidity replay."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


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
        if self.position_mode not in {"one_way", "hedge"}:
            raise ValueError("position_mode must be one_way or hedge")
        if self.margin_mode != "isolated":
            raise ValueError("observed-liquidity replay currently supports isolated margin only")
        self.wallet_balance = float(self.initial_capital)

    def position(self, position_side: str = "BOTH") -> ObservedPosition | None:
        key = "BOTH" if self.position_mode == "one_way" else position_side
        return self.positions.get(key)

    def equity(self, mark_price: float) -> float:
        return self.wallet_balance + sum(
            position.unrealized_pnl(mark_price) for position in self.positions.values()
        )

    def exposure(self, mark_price: float) -> float:
        notional = sum(abs(position.quantity) * mark_price for position in self.positions.values())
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
        if quantity <= 0:
            return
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
        position = self.positions.get("BOTH")
        if position is None:
            self.positions["BOTH"] = ObservedPosition(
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
            self.positions.pop("BOTH", None)
        if remaining > 1e-12:
            new_signed = remaining if side == "BUY" else -remaining
            self.positions["BOTH"] = ObservedPosition(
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
        position = self.positions.get(position_side)
        target_sign = 1 if position_side == "LONG" else -1
        if opening:
            if position is None:
                self.positions[position_side] = ObservedPosition(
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
            self.positions.pop(position_side, None)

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


__all__ = ["ObservedFuturesAccount", "ObservedPosition"]

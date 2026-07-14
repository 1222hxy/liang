"""Portfolio accounting: cash, position lots, exposure caps, trade ledger.

Tracks a single-symbol long/flat (optionally pyramided) position with average
cost, realized/unrealized PnL, fees and slippage, and produces closed-trade
records with MAE/MFE and R-multiple. Exposure and per-order sizing caps are
enforced here so strategies stay declarative.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any

from .broker import Fill


@dataclass
class OpenLot:
    quantity: float
    entry_price: float          # average fill price of the open position
    entry_time: int
    entry_index: int
    entry_fee: float
    entry_slippage: float
    entry_reason: str
    cost_basis: float           # cash paid to acquire (incl. entry fee)
    highest_price: float        # for MFE and trailing stop
    lowest_price: float         # for MAE
    stop_price: float | None = None
    take_price: float | None = None
    trail_price: float | None = None


@dataclass
class Portfolio:
    initial_capital: float
    max_position_fraction: float = 1.0     # per-entry cap on equity fraction
    max_total_exposure: float = 1.0        # cap on invested / equity
    allow_pyramiding: bool = False
    cash: float = field(init=False)
    lot: OpenLot | None = field(default=None, init=False)
    trades: list[dict[str, Any]] = field(default_factory=list, init=False)
    total_fees: float = field(default=0.0, init=False)
    total_slippage: float = field(default=0.0, init=False)
    total_precision_loss: float = field(default=0.0, init=False)

    def __post_init__(self) -> None:
        if not math.isfinite(self.initial_capital) or self.initial_capital <= 0:
            raise ValueError("initial_capital must be positive and finite")
        for label, value in (
            ("max_position_fraction", self.max_position_fraction),
            ("max_total_exposure", self.max_total_exposure),
        ):
            if not math.isfinite(value) or value < 0:
                raise ValueError(f"{label} must be non-negative and finite")
        self.cash = float(self.initial_capital)

    # --- valuation -------------------------------------------------------
    @property
    def position_quantity(self) -> float:
        return self.lot.quantity if self.lot else 0.0

    def equity(self, mark_price: float) -> float:
        return self.cash + self.position_quantity * mark_price

    def exposure(self, mark_price: float) -> float:
        if self.lot is None:
            return 0.0
        equity = self.equity(mark_price)
        if equity <= 0:
            return float("inf")
        return (self.position_quantity * mark_price) / equity

    # --- sizing ----------------------------------------------------------
    def affordable_quantity(self, price: float, target_fraction: float, mark_price: float) -> float:
        """Quantity buyable within per-entry and total-exposure caps and cash."""
        if price <= 0:
            return 0.0
        equity = self.equity(mark_price)
        per_entry_cap = equity * min(target_fraction, self.max_position_fraction)
        invested = self.position_quantity * mark_price
        total_cap_room = max(equity * self.max_total_exposure - invested, 0.0)
        budget = min(per_entry_cap, total_cap_room, self.cash)
        if budget <= 0:
            return 0.0
        return budget / price

    # --- mutations -------------------------------------------------------
    def apply_buy(self, fill: Fill, *, time: int, index: int, reason: str,
                  stop: float | None, take: float | None, trail: float | None) -> None:
        cash_out = fill.notional + fill.fee
        if cash_out > self.cash + 1e-9:
            return
        self.cash -= cash_out
        self.total_fees += fill.fee
        self.total_slippage += fill.slippage_cost
        self.total_precision_loss += fill.precision_loss
        if self.lot is None:
            self.lot = OpenLot(
                quantity=fill.quantity,
                entry_price=fill.fill_price,
                entry_time=time,
                entry_index=index,
                entry_fee=fill.fee,
                entry_slippage=fill.slippage_cost,
                entry_reason=reason,
                cost_basis=cash_out,
                highest_price=fill.fill_price,
                lowest_price=fill.fill_price,
                stop_price=stop,
                take_price=take,
                trail_price=trail,
            )
        else:
            # Pyramiding: blend into a single average-cost lot.
            total_qty = self.lot.quantity + fill.quantity
            self.lot.entry_price = (
                self.lot.entry_price * self.lot.quantity + fill.fill_price * fill.quantity
            ) / total_qty
            self.lot.quantity = total_qty
            self.lot.entry_fee += fill.fee
            self.lot.entry_slippage += fill.slippage_cost
            self.lot.cost_basis += cash_out
            if stop is not None:
                self.lot.stop_price = stop
            if take is not None:
                self.lot.take_price = take
            if trail is not None:
                self.lot.trail_price = trail

    def apply_sell(self, fill: Fill, *, time: int, index: int, exit_reason: str,
                   mark_price: float) -> dict[str, Any] | None:
        if self.lot is None or fill.quantity <= 0:
            return None
        lot = self.lot
        proceeds = fill.notional - fill.fee
        self.cash += proceeds
        self.total_fees += fill.fee
        self.total_slippage += fill.slippage_cost
        self.total_precision_loss += fill.precision_loss

        # Full close (engine sells the whole position).
        gross_pnl = (fill.fill_price - lot.entry_price) * lot.quantity
        total_fee = lot.entry_fee + fill.fee
        total_slip = lot.entry_slippage + fill.slippage_cost
        net_pnl = proceeds - lot.cost_basis
        entry_notional = lot.entry_price * lot.quantity
        return_pct = net_pnl / entry_notional if entry_notional else 0.0
        mae_pct = (lot.lowest_price / lot.entry_price - 1) if lot.entry_price else 0.0
        mfe_pct = (lot.highest_price / lot.entry_price - 1) if lot.entry_price else 0.0
        risk_per_unit = (lot.entry_price - lot.stop_price) if lot.stop_price else 0.0
        r_multiple = 0.0
        if risk_per_unit > 0:
            r_multiple = (fill.fill_price - lot.entry_price) / risk_per_unit

        trade = {
            "tradeId": f"T{len(self.trades) + 1:03d}",
            "direction": "LONG",
            "entryTime": lot.entry_time,
            "exitTime": time,
            "entryIndex": lot.entry_index,
            "exitIndex": index,
            "entryPrice": round(lot.entry_price, 8),
            "exitPrice": round(fill.fill_price, 8),
            "quantity": round(lot.quantity, 10),
            "fees": round(total_fee, 8),
            "slippage": round(total_slip, 8),
            "grossPnl": round(gross_pnl, 8),
            "pnl": round(net_pnl, 8),
            "returnPct": round(return_pct, 8),
            "holdingMinutes": round((time - lot.entry_time) / 60, 2),
            "barsHeld": index - lot.entry_index,
            "entryReason": lot.entry_reason,
            "exitReason": exit_reason,
            "status": (
                "WIN" if net_pnl > 0 else ("LOSS" if net_pnl < 0 else "BREAKEVEN")
            ),
            "maePct": round(mae_pct, 8),
            "mfePct": round(mfe_pct, 8),
            "rMultiple": round(r_multiple, 4),
            "netCapitalAfterTrade": round(self.cash, 8),
        }
        self.trades.append(trade)
        self.lot = None
        return trade

    def update_excursions(self, high: float, low: float) -> None:
        if self.lot is None:
            return
        self.lot.highest_price = max(self.lot.highest_price, high)
        self.lot.lowest_price = min(self.lot.lowest_price, low)

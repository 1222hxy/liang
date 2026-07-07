"""Signed futures position + isolated-margin account accounting.

Mirrors the spot ``portfolio.py`` but for a single **signed** position (long =
positive qty, short = negative qty) with leverage. PnL, equity and margin all
use the mark price (design doc §3.1/§8.3). This increment models **isolated
margin without funding or liquidation** — those layers snap on later via the
reserved hooks (``funding_rate`` in the context, ``fundingPaid`` in the trade
record). Reversals are booked as close-then-open (two legs), so every closed
trade is one clean entry→exit record.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..broker import Fill


@dataclass
class FuturesPosition:
    """A single signed position lot (long if qty>0, short if qty<0)."""
    quantity: float                 # signed
    entry_price: float              # average fill price
    entry_time: int
    entry_index: int
    entry_fee: float
    entry_slippage: float
    entry_reason: str
    leverage: float
    initial_margin: float           # notional / leverage at entry
    highest_price: float            # for MFE / trailing (long)
    lowest_price: float             # for MAE / trailing (short)
    stop_price: float | None = None
    take_price: float | None = None
    trail_pct: float | None = None

    @property
    def side(self) -> str:
        if self.quantity > 0:
            return "LONG"
        if self.quantity < 0:
            return "SHORT"
        return "FLAT"

    @property
    def sign(self) -> int:
        return 1 if self.quantity > 0 else (-1 if self.quantity < 0 else 0)

    def notional(self, mark_price: float) -> float:
        return abs(self.quantity) * mark_price

    def unrealized_pnl(self, mark_price: float) -> float:
        # Signed qty makes shorts profit when price falls, with no branch.
        return (mark_price - self.entry_price) * self.quantity


@dataclass
class FuturesAccount:
    """Wallet + single signed position + closed-trade ledger (isolated margin)."""
    initial_capital: float
    leverage: float = 1.0
    margin_mode: str = "isolated"
    max_position_fraction: float = 1.0     # cap on |target_fraction| per entry
    max_total_exposure: float = 1.0        # cap on notional / equity
    wallet_balance: float = field(init=False)
    position: FuturesPosition | None = field(default=None, init=False)
    trades: list[dict[str, Any]] = field(default_factory=list, init=False)
    total_fees: float = field(default=0.0, init=False)
    total_slippage: float = field(default=0.0, init=False)
    total_precision_loss: float = field(default=0.0, init=False)
    total_funding: float = field(default=0.0, init=False)      # reserved (0 this increment)
    liquidation_count: int = field(default=0, init=False)      # reserved (0 this increment)
    max_leverage_used: float = field(default=0.0, init=False)

    def __post_init__(self) -> None:
        self.wallet_balance = float(self.initial_capital)

    # --- valuation -------------------------------------------------------
    @property
    def position_quantity(self) -> float:
        return self.position.quantity if self.position else 0.0

    def equity(self, mark_price: float) -> float:
        unrealized = self.position.unrealized_pnl(mark_price) if self.position else 0.0
        return self.wallet_balance + unrealized

    def exposure(self, mark_price: float) -> float:
        equity = self.equity(mark_price)
        if equity <= 0:
            return 0.0
        notional = self.position.notional(mark_price) if self.position else 0.0
        return notional / equity

    def leverage_used(self, mark_price: float) -> float:
        """Effective leverage = notional / equity (0 when flat)."""
        return self.exposure(mark_price)

    # --- sizing ----------------------------------------------------------
    def target_quantity(self, price: float, target_fraction: float, mark_price: float) -> float:
        """Signed quantity for a target notional = |fraction| * equity, capped.

        Follows the doc: ``target_fraction`` is notional/equity. Leverage does
        not scale notional here; it sets the margin requirement and (later)
        liquidation distance.
        """
        if price <= 0:
            return 0.0
        equity = self.equity(mark_price)
        if equity <= 0:
            return 0.0
        # Magnitude caps: leverage ceiling, per-entry cap, total-exposure cap.
        magnitude = min(abs(target_fraction), self.leverage,
                        self.max_position_fraction, self.max_total_exposure)
        if magnitude <= 0:
            return 0.0
        qty = (magnitude * equity) / price
        return qty if target_fraction >= 0 else -qty

    # --- mutations -------------------------------------------------------
    def open(self, fill: Fill, *, side_sign: int, time: int, index: int, reason: str,
             leverage: float, mark_price: float, stop: float | None, take: float | None,
             trail: float | None) -> None:
        if fill.quantity <= 0 or side_sign == 0:
            return
        self.wallet_balance -= fill.fee
        self.total_fees += fill.fee
        self.total_slippage += fill.slippage_cost
        self.total_precision_loss += fill.precision_loss
        signed_qty = fill.quantity * side_sign
        notional = fill.fill_price * fill.quantity
        self.position = FuturesPosition(
            quantity=signed_qty,
            entry_price=fill.fill_price,
            entry_time=time,
            entry_index=index,
            entry_fee=fill.fee,
            entry_slippage=fill.slippage_cost,
            entry_reason=reason,
            leverage=leverage,
            initial_margin=notional / leverage if leverage > 0 else notional,
            highest_price=fill.fill_price,
            lowest_price=fill.fill_price,
            stop_price=stop,
            take_price=take,
            trail_pct=trail,
        )
        self.max_leverage_used = max(self.max_leverage_used, self.leverage_used(mark_price))

    def close(self, fill: Fill, *, time: int, index: int, exit_reason: str,
              liquidation: bool = False) -> dict[str, Any] | None:
        pos = self.position
        if pos is None or fill.quantity <= 0:
            return None
        self.wallet_balance -= fill.fee
        self.total_fees += fill.fee
        self.total_slippage += fill.slippage_cost
        self.total_precision_loss += fill.precision_loss

        # Realized PnL uses signed qty; short (qty<0) profits when exit < entry.
        gross_pnl = (fill.fill_price - pos.entry_price) * pos.quantity
        self.wallet_balance += gross_pnl
        total_fee = pos.entry_fee + fill.fee
        total_slip = pos.entry_slippage + fill.slippage_cost
        net_pnl = gross_pnl - total_fee
        entry_notional = pos.entry_price * abs(pos.quantity)
        return_pct = net_pnl / entry_notional if entry_notional else 0.0

        side = pos.side
        sign = pos.sign
        # Direction-aware excursions (in favorable/adverse PnL terms).
        if sign > 0:
            mfe_pct = (pos.highest_price / pos.entry_price - 1) if pos.entry_price else 0.0
            mae_pct = (pos.lowest_price / pos.entry_price - 1) if pos.entry_price else 0.0
        else:
            mfe_pct = (1 - pos.lowest_price / pos.entry_price) if pos.entry_price else 0.0
            mae_pct = (1 - pos.highest_price / pos.entry_price) if pos.entry_price else 0.0

        risk_per_unit = abs(pos.entry_price - pos.stop_price) if pos.stop_price else 0.0
        r_multiple = 0.0
        if risk_per_unit > 0:
            r_multiple = ((fill.fill_price - pos.entry_price) * sign) / risk_per_unit

        trade = {
            "tradeId": f"T{len(self.trades) + 1:03d}",
            "direction": side,
            "positionSide": side,
            "marginMode": self.margin_mode,
            "leverage": round(pos.leverage, 4),
            "fundingPaid": 0.0,
            "liquidation": liquidation,
            "entryTime": pos.entry_time,
            "exitTime": time,
            "entryIndex": pos.entry_index,
            "exitIndex": index,
            "entryPrice": round(pos.entry_price, 8),
            "exitPrice": round(fill.fill_price, 8),
            "quantity": round(abs(pos.quantity), 10),
            "fees": round(total_fee, 8),
            "slippage": round(total_slip, 8),
            "grossPnl": round(gross_pnl, 8),
            "pnl": round(net_pnl, 8),
            "returnPct": round(return_pct, 8),
            "holdingMinutes": round((time - pos.entry_time) / 60, 2),
            "barsHeld": index - pos.entry_index,
            "entryReason": pos.entry_reason,
            "exitReason": exit_reason,
            "status": "WIN" if net_pnl >= 0 else "LOSS",
            "maePct": round(mae_pct, 8),
            "mfePct": round(mfe_pct, 8),
            "rMultiple": round(r_multiple, 4),
            "netCapitalAfterTrade": round(self.wallet_balance, 8),
        }
        self.trades.append(trade)
        if liquidation:
            self.liquidation_count += 1
        self.position = None
        return trade

    def update_excursions(self, high: float, low: float) -> None:
        if self.position is None:
            return
        self.position.highest_price = max(self.position.highest_price, high)
        self.position.lowest_price = min(self.position.lowest_price, low)

"""Stage-5 order-contract tests: three-tier ids, OrderTicket, FillView, estimate.

Acceptance (doc 09 §4.5 / 阶段5):
- placing returns a *tracking ticket* immediately, carrying all three ids;
- the final state comes from the event stream / OrderView, not the ticket;
- every fill traces back to its order by engine_order_id (a flip books two);
- ``estimate`` is a pure dry-run — no position, trade, or fill is booked.
"""

from __future__ import annotations

from spot_mvp.backtest.engine.broker import Broker, CostModel, ExchangeRules
from spot_mvp.backtest.engine.futures import FuturesEngineConfig
from spot_mvp.backtest.engine.futures.position import FuturesAccount
from spot_mvp.backtest.engine.runtime import run_runtime_backtest
from spot_mvp.backtest.engine.runtime.orders import BacktestOrderGateway
from spot_mvp.backtest.engine.runtime.facade import load_script_strategy
from spot_mvp.backtest.engine.runtime.types import OrderIntent, OrderStatus, OrderTicket


def _bars(closes, *, start=1_700_000_000, step=3600, spread=0.5, volume=1_000_000.0):
    out = []
    for i, close in enumerate(closes):
        op = closes[i - 1] if i > 0 else close
        out.append({"time": start + i * step, "open": round(op, 4),
                    "high": round(max(op, close) + spread, 4),
                    "low": round(min(op, close) - spread, 4),
                    "close": round(close, 4), "volume": volume, "interval": "1h"})
    return out


def _broker(taker=0.0):
    return Broker(ExchangeRules(0.0001, 0.00001, 0.0), CostModel(taker, taker, "percent", 0.0))


def _gateway(taker=0.0):
    acc = FuturesAccount(initial_capital=1_000_000, leverage=1,
                         max_position_fraction=1, max_total_exposure=1)
    gw = BacktestOrderGateway("BTCUSDT", acc, leverage=1, broker=_broker(taker))
    return acc, gw, _broker(taker)


def test_place_returns_ticket_with_three_ids():
    _, gw, broker = _gateway()
    b0, _ = _bars([100, 100])
    ticket = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
                      now=b0["time"])
    assert isinstance(ticket, OrderTicket)
    assert ticket.engine_order_id.startswith("eng-")
    assert ticket.client_order_id.startswith("rt-")
    assert ticket.venue_order_id is None            # backtest never has a venue id
    assert ticket.accepted is True                  # synchronously accepted
    # The ticket is a handle, not a fill — the order is still active pre-match.
    assert gw.get(ticket.client_order_id).status == OrderStatus.ACCEPTED
    assert gw.get_by_engine_id(ticket.engine_order_id) is not None


def test_fill_traces_back_to_ticket_by_engine_id():
    acc, gw, broker = _gateway()
    b0, b1 = _bars([100, 100])
    ticket = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=3.0),
                      now=b0["time"])
    gw.match(b1, broker, 1)
    fills = gw.fills(ticket.client_order_id)
    assert len(fills) == 1
    f = fills[0]
    assert f.engine_order_id == ticket.engine_order_id      # linked by primary id
    assert f.role == "open" and f.quantity == 3.0
    # final state is read from the order, not the ticket
    assert gw.get(ticket.client_order_id).status == OrderStatus.FILLED


def test_flip_books_two_fills_under_one_engine_id():
    acc, gw, broker = _gateway()
    b0, b1, b2 = _bars([100, 100, 100])
    gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=10.0), now=b0["time"])
    gw.match(b1, broker, 1)
    flip = gw.place(OrderIntent(symbol="BTCUSDT", side="SELL", type="MARKET", quantity=15.0),
                    now=b1["time"])
    gw.match(b2, broker, 2)
    fills = gw.fills(flip.client_order_id)
    assert len(fills) == 2
    assert {f.role for f in fills} == {"flip-close", "flip-open"}
    assert {f.engine_order_id for f in fills} == {flip.engine_order_id}


def test_estimate_is_a_pure_dry_run():
    acc, gw, broker = _gateway(taker=0.001)
    est = gw.estimate(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=10.0),
                      reference_price=100.0)
    assert est.quantity == 10.0
    assert abs(est.notional - 1000.0) < 1e-9
    assert abs(est.fee - 1.0) < 1e-9                 # 100*10*0.001, taker
    assert est.rejected is False
    # nothing was booked
    assert acc.position is None
    assert acc.trades == []
    assert gw.fill_records == []
    assert gw.open_order_count() == 0


def test_order_events_carry_engine_order_id():
    acc, gw, broker = _gateway()
    b0, b1 = _bars([100, 100])
    ticket = gw.place(OrderIntent(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0),
                      now=b0["time"])
    gw.match(b1, broker, 1)
    dicts = [e.to_dict() for e in gw.events]
    assert all(d["engineOrderId"] == ticket.engine_order_id for d in dicts)
    assert all(d["engineOrderId"] for d in dicts)


_SCRIPT = """
def initialize(context):
    context.g.n = 0
    set_universe("BTCUSDT")

def handle_data(context, data):
    context.g.n += 1
    if context.g.n == 1:
        # estimate then place: the ticket comes back immediately
        est = context.g.est = None
    if context.g.n == 1:
        order_target_value("BTCUSDT", 5000)
    elif context.g.n == 4:
        order_target_value("BTCUSDT", 0)
"""


def test_runtime_result_exposes_fills_with_ids():
    bars = _bars([100.0] * 8)
    cfg = FuturesEngineConfig(initial_capital=100_000, rules=ExchangeRules(1e-4, 1e-5, 0.0),
                              cost=CostModel(0.0, 0.0, "percent", 0.0), leverage=1,
                              max_position_fraction=1.0, max_total_exposure=1.0)
    strat = load_script_strategy(source=_SCRIPT, filename="x.py", params={})
    runtime = run_runtime_backtest(bars, strat, cfg, symbol="BTCUSDT")
    assert runtime.order_fills, "runtime result should expose order fills"
    for f in runtime.order_fills:
        assert f["engineOrderId"] and f["clientOrderId"]
        assert f["role"] in {"open", "add", "reduce", "close", "flip-close", "flip-open"}

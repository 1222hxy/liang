# L1 Observed Data And Matching

For the current capability matrix and the implementation path from historical
L1 replay to realtime simulated, Demo, Live, and Shadow execution, see
[L1 实时模拟与交易能力差距路线图](./l1-realtime-trading-capability-roadmap.md).

## Scope

The implemented precision ladder is:

| Mode | Status | Use |
| --- | --- | --- |
| `BarTouchMatcher` | Active | Fast screening on OHLCV history |
| `BarVirtualLiquidityMatcher` | Deferred / UI preview | Synthetic intrabar scenarios |
| `L1ObservedLiquidityMatcher` | Active | BBO + trade replay and execution-quality checks |

Observed L1 is a backtest/shadow model. Demo and Live account truth must still come
from the exchange adapter's user stream and REST reconciliation. The local matcher
must never overwrite exchange order or position state.

## Data Flow

```text
Binance USD-M REST depth snapshot + once-per-bar closed-kline reconcile
          +
/public/stream: diff-depth + bookTicker
/market/stream: aggTrade + markPrice + kline
          |
          v
sequence check -> local receive timestamp -> bounded writer queue
          |
          v
60-second atomic ZSTD Parquet parts -> closed-hour compaction -> manifest/checksum
          |
          v
validated MarketEvent replay -> L1ObservedLiquidityMatcher -> standard report
```

Diff-depth-derived BBO is authoritative. `bookTicker` is stored only as a diagnostic
comparison stream. The documented USD-M `aggTrade` stream supplies observed trades
and a stable aggregate-trade ID for passive fills. Closed bars are reconciled from
REST once per configured bar interval, off the WS receive path, and deduplicated
against any kline WS close. Each persisted row includes exchange time, local receive
time, local receive sequence, collection session/segment, exchange update/trade ID,
and integer tick/lot values.

## Storage

Python 3.14 on Windows currently has no usable `pyarrow`, DuckDB, Polars, or
Fastparquet wheel. The collector therefore keeps Python for networking and uses the
small `bin/l1-parquet.exe` helper for Parquet encoding/decoding. The helper is built
from the pinned `github.com/parquet-go/parquet-go v0.25.1` module.

```powershell
.\build_l1_parquet_helper.ps1
```

Storage layout:

```text
data/l1/
  venue=binance/market=usdm_futures/symbol=BTCUSDT/
    date=YYYY-MM-DD/hour=HH/
      _manifest.json
      event_type=bbo/part-*.parquet
      event_type=trade/part-*.parquet
      event_type=mark_price/part-*.parquet
      event_type=bar_close/part-*.parquet
      event_type=control/part-*.parquet
```

The writer atomically renames completed parts and then updates the manifest. Closed
hours are compacted to `hour.parquet`; the manifest switches first, so an interrupted
compaction cannot cause duplicate replay. Replay reads manifest-referenced files only.

Validation checks file existence, SHA-256, explicit collection-gap events, requested
range coverage, and gaps in the one-second mark-price heartbeat when that optional
stream is present. Stable depth update IDs, trade IDs, and bar close times are
deduplicated during loading; conflicting duplicates reject the dataset.

## Collector Operations

The Workbench Manager supervises the collector as a third loopback service on port
`8010`, alongside backend and frontend. It has bounded storage buffering and managed
restart backoff. No API key is used; only public USD-M market-data endpoints are read.

```powershell
.\.venv\Scripts\python.exe -m liang l1 collect --symbols BTCUSDT ETHUSDT
.\.venv\Scripts\python.exe -m liang l1 status
.\.venv\Scripts\python.exe -m liang l1 watchlist BTCUSDT ETHUSDT
.\.venv\Scripts\python.exe -m liang l1 inventory
.\.venv\Scripts\python.exe -m liang l1 validate --symbol BTCUSDT
.\.venv\Scripts\python.exe -m liang l1 compact
.\.venv\Scripts\python.exe -m liang l1 replay --symbol BTCUSDT
```

Direct exchange connectivity remains the default. In a network that requires an
explicit proxy, set `LIANG_MARKETDATA_PROXY=http://127.0.0.1:7897` or pass
`l1 collect --proxy-url ...`; REST snapshots and WebSocket streams then use the same
proxy. Proxy credentials must remain outside the repository.

Binance USD-M separates streams by path. Depth and book ticker subscriptions use
`/public/stream`; aggregate trade, mark price, and kline subscriptions use
`/market/stream`. Combining both groups on the legacy `/stream` path can acknowledge
the subscriptions while leaving the market-derived streams silent.

The same status and watchlist controls are available in the backtest data center.

## Matching Semantics

- Market and marketable-limit orders consume shared opposite-side BBO quantity.
- Quantity beyond visible L1 expires for market/IOC orders; no unknown second level is invented.
- Passive limits require an opposite-side trade at the order price.
- Displayed queue at initial acceptance becomes conservative queue-ahead.
- Only observed trades consume queue-ahead. A BBO quantity drop does not grant fills.
- Price/time priority uses the command's effective acceptance time and sequence ID.
- Limit execution never crosses the order's limit, and no Bar Broker slippage is added.
- Submit and cancel latency use nanosecond effective timestamps.
- One-way and Hedge position modes are supported; Hedge orders require `positionSide`.
- Only isolated margin is accepted in observed replay.

`BarClose` invokes `on_bar(ctx)`. `BboUpdate`, `TradeTick`, and `MarkPriceUpdate`
invoke `on_market_event(ctx, event)`. Execution processes the event before the strategy
callback, so a decision cannot fill retroactively on the event that produced it.

## Explicit Limitations

L1 does not reveal deeper book levels, hidden orders, exact exchange queue position,
or all same-price cancellations/additions. Funding, liquidation, maintenance margin,
and cross margin are not modelled. Oversized orders that need multiple price levels
require L2 data or an explicitly configured impact model.

The existing Bar validation suite (walk-forward, Monte Carlo, PBO) remains Bar-based.
It is intentionally rejected for an L1 report instead of silently running on unrelated
mock/Kline data.

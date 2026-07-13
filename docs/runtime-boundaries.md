# Strategy Runtime Boundaries

This document is the normative source for strategy execution ownership. Older
design documents are historical context when they disagree with this file.

> **Transition status (2026-07-13):** The project has accepted NautilusTrader as
> the target trading runtime. The implementation has not switched yet. This file
> remains the source of truth for current execution paths, while
> [the runtime platform transition](./system-design/14-runtime-platform-transition.md)
> owns target boundaries and migration gates. The self-built runtime is frozen
> for feature expansion from this date.

## Current roles

| Component | Status | Responsibility |
|---|---|---|
| `liang/backtest/engine/runtime/` | Current legacy standard; frozen expansion | Current `ctx.*`, lifecycle, orders, risk, matching and execution; compatibility and migration oracle only |
| `liang/backtest/microstructure/hftbacktest/` | Archived and frozen | Retained HftBacktest research code; not installed or exposed for new runs |
| `liang/backtest/engine/runner.py` | Frozen compatibility | Existing declarative Spot presets and regression baselines only |
| `liang/backtest/engine/futures/runner.py` | Frozen compatibility | Existing declarative Futures presets and regression baselines only |

"Frozen" does not mean removed. Existing callers continue to work and defects
may be fixed, but no new strategy lifecycle, order type, matching, risk, account,
or execution feature may be added to either compatibility runner.

## Dependency rules

1. No new generic matching, order lifecycle, account, position, venue, recovery,
   or execution feature is added under `engine/runtime/`.
2. Security, correctness, historical reproducibility, and migration-support
   defects may still be fixed in the current runtime.
3. New target runtime work starts only behind the planned `RuntimeProvider`
   boundary; upper layers must not import NautilusTrader directly.
4. Runtime may use shared broker, account, metric, and result infrastructure but
   must not import either compatibility runner.
5. Runtime must not import `microstructure/` or HftBacktest.
6. HftBacktest has no active run entry point or default dependency. Its source
   is retained only as an archived research reference and must not own the
   standard strategy contract.
7. Application reports may normalize outputs from multiple providers, but shared report
   shape does not imply a shared event loop or ledger.

## Migration state

The analysis dispatcher still routes existing declarative Spot and Futures
presets to the frozen runners. Runtime and script strategies already use the
current legacy standard runtime. The previous plan to consolidate every strategy
onto this self-built runtime is superseded. New migration proceeds through the
provider stages in the platform transition document: first establish a boundary,
then migrate one strategy at a time with golden data, events, and reports. No
caller moves silently and no legacy route is removed before its exit gates pass.

The shared futures config/result finalizer lives in
`engine/futures/common.py`. This is infrastructure, not a third runner.

## Target direction

The target provider set is:

| Provider | Target status | Purpose |
|---|---|---|
| `NautilusRuntimeProvider` | Planned target default | NautilusTrader backtest, Demo and eventually explicitly enabled Live execution |
| `LegacyLiangRuntimeProvider` | Planned compatibility adapter | Existing `ctx-v1`, historical reproduction and migration comparisons |

Neither provider exists yet. Until T1 is implemented, current API and CLI calls
continue to use the paths documented below. A target statement must never be
reported as an installed or available capability.

## Universe contract

- `set_universe(...)` in a script is a static candidate-pool declaration. The
  analysis layer resolves it before execution and preloads that complete data
  pool; runtime code cannot add a symbol that was not preloaded.
- Native strategies use `ctx.universe.set_active(symbols)` and script strategies
  use `set_active_universe(...)` to change only the trading-active subset.
  `ctx.data` continues exposing every candidate, including stale/listing state.
- The bar runtime passes the active subset into pre-order risk. An inactive
  symbol may reduce or close existing projected exposure, but an open, add, or
  flip-through-zero order is rejected as `symbol-not-active`.
- Explicit active state is stored under `ctx.state["active_universe"]`; changes
  append additive `UNIVERSE` records to the normalized runtime/report event
  stream. If a strategy never calls `set_active`, state and event output remain
  unchanged.
- Live and observed-liquidity backends currently expose the same context object
  but reject a material active-subset change as unsupported instead of silently
  bypassing the policy. Their data sessions remain single-symbol.

## Order capability contract

| Backend | Accepted order surface |
|---|---|
| Bar replay | `MARKET`, `LIMIT`, STOP/TAKE_PROFIT market and limit variants, `TRAILING_STOP_MARKET` |
| Observed-liquidity L1 replay | `MARKET`, `LIMIT`, STOP/TAKE_PROFIT market and limit variants |
| Demo/live adapter | `MARKET`, `LIMIT` only |

- Limit TIF is `GTC` by default. `IOC` may partially fill and moves its same-bar
  remainder to terminal `EXPIRED`; `FOK` consumes no liquidity and books no fill
  unless its full remaining quantity is available atomically.
- Bar-only `TRAILING_STOP_MARKET` follows Binance percentage spelling:
  `callbackRate=1` means 1%, with an accepted range of 0.1–10. Its optional
  `activationPrice` and all trailing watermarks are evaluated against mark OHLC;
  execution remains a taker fill through the normal broker, cost, precision,
  shared-liquidity, risk, and account paths.
- OHLC cannot reveal whether a bar's high or low occurred first. A trailing
  order therefore checks the current bar only against the watermark known on
  entry to that bar. If it does not trigger, the bar's mark high/low updates the
  next bar's watermark. Activation inside a bar cannot also trigger a same-bar
  reversal. This conservative rule is deterministic and avoids an implicit
  favourable intrabar path.
- Capability differences are enforced before adapter submission. Adding the
  bar-only trailing type does not widen the demo/live or L1 surfaces.

## Position command contract

- `ctx.positions` combines read-only position views with controlled commands:
  `config`, `set_leverage`, `target_quantity`, `target_value`,
  `target_percent`, `target_portfolio`, and `close`.
- Target commands never mutate a provider directly. They calculate a signed
  delta and submit an `OrderIntent` through the normal order, risk, matching,
  adapter-safety, and audit path. An `OrderTicket` is still not a fill.
- A target or leverage change is rejected while the symbol has active orders,
  preventing repeated targets from stale position snapshots.
- `target_portfolio` submits reductions before increases in deterministic
  symbol order. Risk remains conservative and may defer an increase until a
  reduction actually fills.
- Bar replay can update per-symbol leverage and checkpoints the configuration.
  Demo/live delegates leverage changes to the exchange adapter, including live
  confirmation and configured leverage limits. Observed L1 currently accepts
  only 1x and rejects wider leverage explicitly.
- A per-order leverage value must match the effective position configuration;
  it is not an implicit venue leverage-change request.

## Checkpoint and scheduler contract

- `ctx.state` is the strategy-owned persistence boundary. It accepts only
  strict JSON-native values: null, strings, booleans, integers, finite floats,
  lists, and string-keyed objects. Snapshot and restore reject tuples, custom
  objects, non-finite numbers, non-string object keys, and reference cycles.
- `run_runtime_backtest(..., checkpoint_at=index)` captures state after the
  indexed bar is fully processed. A non-final checkpoint does not expire open
  orders or force-close positions. `resume_from=checkpoint` continues at the
  next absolute bar/clock index and rejects a different engine version, mode,
  symbol, data fingerprint, config fingerprint, or scheduler registration.
- Checkpoints contain only data: account ledger, orders and identifiers,
  dispatcher cursors, scheduler occurrence cursors, report prefixes, runtime
  audit events, and script façade state. Python callbacks are re-registered by
  equivalent strategy initialization during restore. Arbitrary strategy
  instance attributes are not persisted; durable user state belongs in
  `ctx.state` (script `g`).
- Scheduled callbacks preserve legacy catch-up behavior when `misfire` is not
  supplied. Explicit `misfire="skip"` drops occurrences crossed by a data gap;
  `misfire="fire_once"` coalesces them into one callback. Both policies append
  additive `MISFIRE` audit events with the missed range and action.

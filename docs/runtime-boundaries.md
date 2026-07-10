# Strategy Runtime Boundaries

This document is the normative source for strategy execution ownership. Older
design documents are historical context when they disagree with this file.

## Current roles

| Component | Status | Responsibility |
|---|---|---|
| `liang/backtest/engine/runtime/` | Standard | The only standard strategy runtime: `ctx.*`, lifecycle, orders, risk, matching, execution orchestration |
| `liang/backtest/microstructure/hftbacktest/` | Archived and frozen | Retained HftBacktest research code; not installed or exposed for new runs |
| `liang/backtest/engine/runner.py` | Frozen compatibility | Existing declarative Spot presets and regression baselines only |
| `liang/backtest/engine/futures/runner.py` | Frozen compatibility | Existing declarative Futures presets and regression baselines only |

"Frozen" does not mean removed. Existing callers continue to work and defects
may be fixed, but no new strategy lifecycle, order type, matching, risk, account,
or execution feature may be added to either compatibility runner.

## Dependency rules

1. Standard strategy features are implemented under `engine/runtime/`.
2. Runtime may use shared broker, account, metric, and result infrastructure but
   must not import either compatibility runner.
3. Runtime must not import `microstructure/` or HftBacktest.
4. HftBacktest has no active run entry point or default dependency. Its source
   is retained only as an archived research reference and must not own the
   standard strategy contract.
5. Application reports may normalize outputs from both paths, but shared report
   shape does not imply a shared event loop or ledger.

## Migration state

The analysis dispatcher still routes existing declarative Spot and Futures
presets to the frozen runners. Runtime and script strategies already use the
standard runtime. Preset migration is a separate, incremental task: migrate one
strategy at a time, compare reports with golden tests, then remove the legacy
route only after all callers have moved.

The shared futures config/result finalizer lives in
`engine/futures/common.py`. This is infrastructure, not a third runner.

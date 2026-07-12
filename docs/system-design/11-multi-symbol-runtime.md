# Multi-Symbol Runtime Delivery Plan

Status: phases G-L remediated after independent audit (2026-07-11)

## Invariants

1. All symbols share one logical bar clock. The clock is the sorted union of
   bar open timestamps. At a clock point a symbol exposes only its most recent
   already-closed bar. If it has no bar closing at that decision point, the
   view is marked `stale`; it never exposes a future bar.
2. USD-M futures use one USDT cross-margin wallet. All symbols share wallet,
   equity, maintenance margin, funding debits/credits, and account-level
   liquidation. Isolated margin and multiple quote assets are out of scope.
3. Every symbol traversal is lexicographically sorted. Matching, settlement,
   liquidation, callbacks, report rows, and bulk target orders must therefore
   be reproducible.
4. Every phase preserves the legacy single-symbol path. Existing single-symbol
   reports and event streams are parity fixtures, not migration targets.
5. Exchange access remains behind the exchange-adapter boundary. Simulation is
   the default; live mode remains explicitly configured, confirmed, and guarded.

## Phase G: Multi-Symbol Data

- Load K-lines, funding history, mark-price bars, leverage brackets, and symbol
  filters per symbol without adding download concurrency.
- Align input bars into a union clock with a per-symbol visible-bar index and
  explicit stale intervals.
- Add `ctx.data.of(symbol)` while preserving primary-symbol calls such as
  `ctx.data.value(...)`.
- Include symbol in base and resampled indicator cache keys.
- Declare the observed L1 backend capability `multi_symbol = false`.

Acceptance: misaligned BTC/ETH fixtures prove that ETH never exposes a future
bar, stale periods are explicit, a BTC trend can gate an ETH signal, and the
single-symbol byte/event output is unchanged.

## Phase H: Multi-Symbol Cross-Margin Account

- Replace the single net position with `positions[symbol]`, retaining a
  per-symbol signed net position model and compatibility access for the primary
  symbol where required.
- Compute equity as wallet plus the sum of unrealized PnL at each symbol's mark.
- Store maintenance brackets per symbol and sum maintenance margin account-wide.
- If margin balance falls below total maintenance margin, liquidate every open
  position at its own mark in symbol order. Partial liquidation is out of scope
  and must be disclosed in reports.
- Settle funding independently for every held symbol and expose all positions
  through `PositionProvider`.

Acceptance: hand-verifiable BTC long/ETH short accounting, cross-symbol
liquidation, per-symbol funding, and cent-exact single-symbol parity.

## Phase I: Multi-Symbol Orders

- Route active orders, matching bars, conditional triggers, reference prices,
  exchange filters, and reserved margin by symbol.
- Replace the order facade's scalar last close with a per-symbol map.
- Apply per-symbol and account-wide notional limits with compatibility-friendly
  defaults.
- Match and dispatch simultaneous events in symbol order.

Acceptance: two-symbol fills are deterministic; one symbol cannot match against
another symbol's bar; taker estimates use the intended symbol's price; repeated
runs have an empty event-stream diff.

## Phase J: Strategy API Closure

- `set_universe` accepts one or more symbols; the first is the primary symbol
  and remains available as `ctx.symbol`.
- Route `history`, target-order helpers, and `data["SYMBOL"].close` through the
  selected symbol while recommending `ctx.data.of(symbol)` for new code.
- Keep schedules account-scoped and verify callback ordering parity.
- Update `docs/ctx/03-data-api.md`, `04-account-and-positions.md`, and
  `05-orders-and-risk.md` to mark multi-symbol support current.

Acceptance: unchanged old scripts plus a working two-symbol momentum rotation.

## Phase K: Reports and Frontend

- Keep the account equity curve unchanged and add camelCase `perSymbol`
  realized/unrealized PnL, fill count, fees, and funding attribution.
- Preserve the existing `symbol` field through every trade row.
- Add a symbol selector for K-lines/fill markers and a per-symbol contribution
  table to the report UI.
- Run validation smoke tests against the unchanged account return series.

Acceptance: complete two-symbol report rendering and no single-symbol rendering
regression.

## Phase L: Portfolio Research

- Expose read-only total and per-symbol exposure, net/gross leverage, and weights.
- Add `order_target_portfolio`, executing target percentages in symbol order.
- Add contribution, simple correlation, and largest-symbol drawdown contribution
  metrics. Portfolio optimizers remain strategy code, not platform code.
- Optionally treat a symbol pool as one validation heat-map dimension.

Acceptance: portfolio views reconcile to account totals and bulk rebalance order
and callback streams are deterministic.

## Delivery Gates

- Run focused tests after every phase.
- After G-I: run the complete Python and frontend suites, then commit only the
  phase implementation and its tests/docs.
- After J-L: run the complete Python and frontend suites, then commit the second
  phase group.
- Stop a phase from advancing when its single-symbol parity gate fails.

## Verification Record

- The 2026-07-10 verification record was incomplete: it covered a narrow
  same-interval mock path and did not prove production data wiring, intrabar
  portfolio liquidation, pre-listing behavior, or account-wide risk limits.
- The 2026-07-11 remediation added adversarial tests for liquidation parity and
  conservation, real and mock multi-symbol data wiring, causal alignment,
  pending-order exposure, universe enforcement, report marker routing, and
  single-symbol schema parity.
- The 2026-07-12 follow-up fixed symbol-local trade indices, mark-to-equity
  exposure checks, flip/pending-order netting, spot-only data routing, and
  futures-rules cache recovery/expiry.
- The complete Python suite passes with 551 tests, including an API-level
  two-symbol script run. The frontend production build passes; its existing
  bundle-size warning is unchanged.
- L1 remains explicitly `multi_symbol = false`; live trading defaults and the
  exchange-adapter boundary are unchanged.

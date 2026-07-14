---
name: write-liang-strategy
description: Create, modify, validate, or migrate Liang ctx-v1 Strategy Bundles with strategy.toml, strategy.py, private lib helpers, and package tests. Use for new trading strategies, strategy parameter or risk declarations, Bundle validation failures, causal strategy refactors, and legacy strategies/*.py migrations.
---

# Write Liang Strategy

## Workflow

1. Read the repository `AGENTS.md` and inspect one nearby Bundle before editing.
2. Create exactly one directory under `strategies/` for each strategy. Start from `assets/strategy-bundle/` when creating a new Bundle; replace its ID, metadata, parameters, and logic.
3. Define all static capabilities and author-owned configuration in `strategy.toml`. Keep market, timeframe, and universe out of `ctx.params`.
4. Implement only `initialize(ctx)`, `on_bar(ctx)`, and the optional order/fill callbacks in `strategy.py`. Put reusable runtime helpers under `lib/` and import them relatively.
5. Keep decisions causal. Read only bars available at the current decision point and persist mutable strategy data only in `ctx.state` as JSON-native values.
6. Express trades through `ctx.orders` or `ctx.positions`. Track tickets, order updates, and fills instead of treating submission as execution.
7. Add or update package tests, validate the Bundle, run its focused tests, and report the resulting Bundle hash.

## Hard Boundaries

- Generate a Bundle directory, never a new top-level `strategies/*.py` facade file.
- Never implement `prepare(all_bars)`, `handle_data`, `set_universe`, or other legacy facade APIs.
- Import public strategy types only from `liang.strategy`. Never import `liang.backtest.engine.*`, `liang.risk.*`, exchange SDKs, adapter implementations, network clients, installers, or secret loaders.
- Never access Binance or another venue directly. Keep strategy code exchange-neutral and let the configured adapter handle backtest/demo/live execution.
- Keep Live off. Do not add code or configuration that enables Live, reads API keys, bypasses confirmation, or weakens safety rails.
- Declare only `mode` and `clip_policy` in `[risk]`. Never author policy IDs, hard limits, model versions, budgets, enforcement state, or Gate evidence.
- Never describe a parsed declaration by itself as enforced. The active platform Gate is the only writer of `riskEnforcementStatus = "enforced"`, and only after its canonical evidence validates; strategy code never writes or infers this status.
- Do not weaken validation, suppress diagnostics, or add runtime dependencies to make a Bundle pass.

## Load References As Needed

- Read [references/bundle-contract.md](references/bundle-contract.md) when creating or changing layout, manifest fields, parameters, market, timeframe, or universe.
- Read [references/ctx-v1.md](references/ctx-v1.md) when implementing lifecycle, data access, state, helpers, callbacks, or imports.
- Read [references/orders-and-risk.md](references/orders-and-risk.md) when placing orders, targeting positions, declaring risk preferences, or reading active `ctx.risk` facts.
- Read [references/testing-and-migration.md](references/testing-and-migration.md) when validating, testing, diagnosing, or migrating a legacy file.

## Validate

Use the project virtual environment on Windows:

```powershell
.\.venv\Scripts\python.exe -m liang strategies validate strategies\<bundle-dir>
.\.venv\Scripts\python.exe -m pytest strategies\<bundle-dir>\tests -q
```

Run related platform tests when changing shared SDK behavior. Fix the first structured diagnostic at its source, rerun the narrow command, and stop rather than bypassing a platform capability or safety check.

In the handoff, name the Bundle path and strategy ID, include the validator/test results and Bundle SHA-256, state that enforcement status comes from validated platform Gate evidence, and call out any migration behavior that still needs human parity review. Runtime reports separately record the installed-environment fingerprint; do not treat the Bundle hash as an environment hash.

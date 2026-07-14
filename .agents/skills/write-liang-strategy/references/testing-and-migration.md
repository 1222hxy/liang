# Testing, Diagnostics, And Migration

## Focused Validation

Run from the repository root with the project virtual environment:

```powershell
.\.venv\Scripts\python.exe -m liang strategies validate strategies\<bundle-dir>
.\.venv\Scripts\python.exe -m pytest strategies\<bundle-dir>\tests -q
```

Validation parses and statically checks the Bundle, freezes exact runtime bytes, and prints its stable SHA-256. It must not import or execute strategy code. Package tests may load the frozen snapshot through `liang.strategy.testing`.

Add focused tests for:

- manifest parameter defaults, overrides, and boundaries;
- warm-up behavior and causal signals;
- private helper behavior;
- duplicate-order prevention and callback state transitions;
- spot/futures or multi-symbol behavior actually declared by the manifest;
- checkpoint/resume behavior when stateful logic changes.

Every Bundle test suite must execute real strategy behavior, such as a causal signal transition and the resulting target/order command. A freeze/load-only smoke test is insufficient. Shared runtime changes additionally use the repository's four-backend conformance fixture; Bundle source must not branch on backend, execution mode, venue, matcher, or adapter.

Do not connect to a network, exchange, demo endpoint, or Live endpoint in Bundle tests. Use repository test harnesses and deterministic fixtures.

When a diagnostic appears, fix the named field/file first. Do not rename an invalid import, hide a dependency in dynamic import code, relax a test, or move unsupported behavior into a helper.

## Legacy Migration

Create a non-destructive migration scaffold with:

```powershell
.\.venv\Scripts\python.exe -m liang strategies migrate strategies\legacy_name.py
```

The assistant preserves the original source in `fixtures/legacy_strategy.py`, creates a valid Bundle skeleton, and deliberately leaves a runtime guard. It does not translate facade semantics automatically.

Complete migration manually:

1. Move literal universe, market, timeframe, parameters, and risk preferences into `strategy.toml`.
2. Convert `initialize(context)` to `initialize(ctx)` and `handle_data(context, data)` to causal `on_bar(ctx)` logic.
3. Replace facade globals with `ctx.data`, `ctx.orders`, `ctx.positions`, `ctx.account`, `ctx.params`, and `ctx.state`.
4. Remove the migration guard only after focused tests pass.
5. Compare representative legacy and Bundle backtests for signal timing, orders, fills, fees, and risk outcomes.
6. Keep the legacy file until parity is reviewed; the migration command never deletes it.

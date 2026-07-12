# ctx-v1 Runtime

## Entrypoints

Export these exact synchronous functions from `strategy.py`:

```python
def initialize(ctx):
    ctx.state.setdefault("last_signal", None)


def on_bar(ctx):
    ...
```

Optionally export:

```python
def on_order_update(ctx, order):
    ...


def on_fill(ctx, fill):
    ...
```

Do not export a class entrypoint, async/generator callback, configurable function name, `prepare(all_bars)`, or legacy facade callback. The runtime loads frozen bytes, calls `initialize` once per fresh or restored execution, then calls `on_bar` at causal decision points and dispatches optional callbacks in runtime order.

Make `initialize` resume-safe by using `setdefault` rather than overwriting restored state.

## Data And State

- Treat `ctx.params` as deeply immutable.
- Store mutable persistent strategy facts only in `ctx.state`.
- Store only JSON-native values: null, booleans, finite numbers, strings, lists, and string-keyed objects. Do not store modules, classes, Decimal, datetime, NumPy scalars, providers, tickets, or views.
- Use `ctx.data.bars(limit=...)` for completed bars visible at the current point. Return without trading when warm-up data is insufficient.
- Do not read a complete dataset, shift future values backward, or calculate a decision from a later bar.
- Treat account, position, order, fill, and data views as read-only snapshots.

## Helpers And Imports

Put runtime helpers under `lib/` and import them from the entrypoint with a relative import:

```python
from .lib.signals import cross_direction
```

Different Bundles receive isolated synthetic package names, so relative helpers do not collide. Use the Python standard-library allowlist or existing allowed numerical packages only when needed. Import public SDK types with:

```python
from liang.strategy import OrderIntent
```

Never import repository internals, another Bundle, filesystem/process/network modules, exchange packages, environment loaders, or package installers. Runtime import guards reduce accidental capabilities but are not a security sandbox; strategy code remains trusted repository code.

## Context Surfaces

Use the public behavior exposed on the context rather than concrete runtime classes:

- `ctx.symbol` and the configured universe identify current instruments.
- `ctx.data` provides causal market data.
- `ctx.account` and `ctx.positions` provide account and position views.
- `ctx.orders` submits and queries exchange-neutral orders.
- `ctx.state` holds strategy-owned persistent state.
- `ctx.params` holds validated manifest parameters.
- `ctx.risk` is a read-only target surface when the run advertises unified risk capability; see `orders-and-risk.md`.

Do not probe private attributes or branch on a specific exchange/backend implementation.

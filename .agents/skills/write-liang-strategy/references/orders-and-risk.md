# Orders And Risk

## Express Intent, Then Observe

Use target helpers for portfolio intent when they fit:

```python
ctx.positions.target_percent(0.25, ctx.symbol)
ctx.positions.target_quantity(0.0, ctx.symbol)
```

Use the public order contract for explicit orders:

```python
from liang.strategy import OrderIntent

ticket = ctx.orders.place(OrderIntent(
    symbol=ctx.symbol,
    side="BUY",
    type="MARKET",
    quantity=0.001,
    tags=["entry"],
))
```

Target helpers also route through the normal order gateway and Gate. Never mutate positions/accounts directly or call an adapter.

A ticket records submission; it is not a fill. Query `ctx.orders.get(ticket.client_order_id)`, inspect `ctx.orders.fills(...)`, or handle `on_order_update`/`on_fill`. Avoid duplicate exposure while an order is open. Treat `UNKNOWN` as unresolved, never as a safe rejection to resubmit.

Use only capabilities common to the selected run. Do not add Binance-specific types or backend branches. Live remains a platform mode behind explicit configuration, confirmation, and safety rails; strategy code must not enable it.

## Manifest Risk Declaration

The author controls exactly two preferences:

```toml
[risk]
mode = "dynamic"          # or "guardrail_only"
clip_policy = "auto"      # or "all_or_none"
```

- `dynamic` participates in the dynamic model and all hard Gates.
- `guardrail_only` skips dynamic budgeting but never skips hard Gates.
- `auto` permits the Gate to clip toward a safer quantity.
- `all_or_none` rejects when the complete requested quantity cannot be approved.

The platform owns policy/model/capability versions, hard limits, resolved budgets, recovery authorization, activation status, and Live controls. Never put them in the Bundle or derive them in strategy code.

## Read-Only Risk Context

The target unified runtime exposes read-only facts such as `ctx.risk.snapshot`, `ctx.risk.state`, `ctx.risk.limits`, `ctx.risk.risk_mode`, `ctx.risk.clip_policy`, and decision evidence. Reading them is optional; the Gate must protect orders even when a strategy never reads `ctx.risk`.

Only depend on `ctx.risk` when the task and runtime capability explicitly provide it. Before the coordinated R7 Gate cutover it is a staged contract, not a universally active runtime feature. Do not import `liang.risk`, construct internal Gate requests, treat a preflight estimate as permission, or invent PASS/CLIP/REJECT evidence.

`riskEnforcementStatus` is platform evidence:

- Keep `declared-only` when the Bundle declaration was parsed but the unified Gate did not author evidence.
- Use `enforced` only when the platform's active Gate recorded immutable policy, requested/approved/reserved quantities, decision, and reason codes.

The strategy must never write or claim this status itself.

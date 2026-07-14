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

The standard runtime exposes read-only facts such as `ctx.risk.snapshot`, `ctx.risk.state`, `ctx.risk.limits`, `ctx.risk.risk_mode`, `ctx.risk.clip_policy`, and decision evidence. Reading them is optional; the active Gate protects orders even when a strategy never reads `ctx.risk`.

Bar, L1, Demo, and Live use the same canonical Gate contract. Do not branch on the backend, import `liang.risk`, construct internal Gate requests, treat a preflight estimate as permission, or invent PASS/CLIP/REJECT evidence. Every placement is evaluated again and an approved opening command carries one single-use Gate decision identity to its driver.

`riskEnforcementStatus` is platform evidence:

- `enforced` is written only when the platform's active Gate recorded immutable policy, requested/approved/reserved quantities, decision and reason codes, and the complete evidence validates.
- Zero-order runs can still be `enforced` when active capability, policy, and initial/final snapshots form valid evidence.
- Missing evidence is `unavailable`; failed integrity validation is `invalid`. Historical `declared-only` reports remain readable but are never rewritten.

The strategy must never write or claim this status itself.

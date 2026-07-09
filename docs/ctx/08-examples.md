# `ctx` 策略示例

本页同时给出当前可运行写法和未来接口草图。每个示例都标明状态。示例默认
用于回测或模拟环境。

## 1. 当前原生均线策略

**状态：当前接口可运行**

该策略不使用 `prepare(all_bars)`，所有指标只基于当前可见数据：

```python
from liang.backtest.engine.runtime.strategies_runtime import RuntimeStrategy
from liang.backtest.engine.runtime.types import OrderIntent


class SmaCrossStrategy(RuntimeStrategy):
    market = "futures"

    def prepare(self, bars):
        # 当前 runner 要求该方法存在；新策略不在这里读取未来数据。
        pass

    def on_bar(self, ctx):
        fast_period = int(ctx.params.get("fast", 10))
        slow_period = int(ctx.params.get("slow", 30))
        capital_fraction = float(ctx.params.get("capital_fraction", 0.25))

        fast = ctx.data.indicator("sma", period=fast_period)
        slow = ctx.data.indicator("sma", period=slow_period)
        price = ctx.data.value("close")
        if fast is None or slow is None or price is None or price <= 0:
            return

        if ctx.orders.open_order_count(ctx.symbol) > 0:
            return

        position = ctx.positions.get(ctx.symbol)
        quantity = (ctx.account.equity * capital_fraction) / price
        if quantity <= 0:
            return

        if fast > slow and position is None:
            ticket = ctx.orders.place(OrderIntent(
                symbol=ctx.symbol,
                side="BUY",
                type="MARKET",
                quantity=quantity,
                tags=["sma-cross", "open-long"],
            ))
            if not ticket.accepted:
                return

        if fast < slow and position is not None and position.qty > 0:
            ctx.orders.place(OrderIntent(
                symbol=ctx.symbol,
                side="SELL",
                type="MARKET",
                quantity=abs(position.qty),
                close_position=True,
                tags=["sma-cross", "close-long"],
            ))
```

注意：

- Ticket 被接受不等于成交；
- 当前回测最早在下一根 bar 撮合；
- 数量还会经过风险、精度、成本和撮合规则；
- 实际策略应根据交易规则控制最小数量和名义额。

## 2. 当前脚本 façade 均线策略

**状态：当前接口可运行**

```python
def initialize(context):
    context.g.fast = 10
    context.g.slow = 30
    set_universe("BTCUSDT")


def handle_data(context, data):
    closes = history("BTCUSDT", context.g.slow, "close")
    if len(closes) < context.g.slow:
        return

    fast = sum(closes[-context.g.fast:]) / context.g.fast
    slow = sum(closes) / context.g.slow

    if fast > slow:
        order_target_percent("BTCUSDT", 0.25)
    elif fast < slow:
        order_target_percent("BTCUSDT", 0.0)
```

当前 `order_target_percent()` 根据当前权益和 close 计算目标数量差额，再归一化为
市价 `OrderIntent`。

限制：

- 单 symbol；
- `history()` 只读取当前输入周期；
- 每根 bar 调用目标函数可能产生调整单，复杂策略应检查活动订单；
- `context.portfolio` 是单账户兼容视图；
- 当前 façade 没有订单事件回调。

## 3. 当前合约多空切换

**状态：当前接口可运行**

当前回测是单净仓。切换方向时先提交平仓，下一次决策再开反向仓：

```python
from liang.backtest.engine.runtime.strategies_runtime import RuntimeStrategy
from liang.backtest.engine.runtime.types import OrderIntent


class FuturesTrendStrategy(RuntimeStrategy):
    market = "futures"

    def prepare(self, bars):
        pass

    def on_bar(self, ctx):
        fast = ctx.data.indicator("ema", period=12)
        slow = ctx.data.indicator("ema", period=26)
        price = ctx.data.value("close")
        if fast is None or slow is None or price is None or price <= 0:
            return
        if ctx.orders.open_order_count(ctx.symbol) > 0:
            return

        position = ctx.positions.get(ctx.symbol)
        desired = "LONG" if fast > slow else "SHORT" if fast < slow else None
        if desired is None:
            return

        if position is not None:
            current = "LONG" if position.qty > 0 else "SHORT"
            if current == desired:
                return

            ctx.orders.place(OrderIntent(
                symbol=ctx.symbol,
                side="SELL" if position.qty > 0 else "BUY",
                type="MARKET",
                quantity=abs(position.qty),
                close_position=True,
                tags=["trend", "close-before-flip"],
            ))
            return

        leverage = float(ctx.params.get("leverage", 3.0))
        fraction = float(ctx.params.get("capital_fraction", 0.2))
        notional = ctx.account.equity * fraction
        required_margin = notional / leverage
        if ctx.account.available_balance < required_margin:
            return

        ctx.orders.place(OrderIntent(
            symbol=ctx.symbol,
            side="BUY" if desired == "LONG" else "SELL",
            type="MARKET",
            quantity=notional / price,
            leverage=leverage,
            position_side="BOTH",
            tags=["trend", f"open-{desired.lower()}"],
        ))
```

当前 `leverage` 会参与风险校验，但执行账户的实际杠杆主要来自回测配置。策略
不能把 per-order leverage 字段当作已经完成 venue 杠杆切换。

## 4. 当前限价单与 Ticket 追踪

**状态：当前接口可运行**

```python
from liang.backtest.engine.runtime.types import OrderIntent, OrderStatus


def submit_limit(ctx):
    close = ctx.data.value("close")
    if close is None:
        return None

    intent = OrderIntent(
        symbol=ctx.symbol,
        side="BUY",
        type="LIMIT",
        quantity=0.001,
        price=close * 0.99,
        time_in_force="GTC",
        post_only=True,
        tags=["pullback-entry"],
    )

    estimate = ctx.orders.estimate(intent, price=intent.price, is_maker=True)
    if estimate.rejected:
        return None

    ticket = ctx.orders.place(intent)
    if not ticket.accepted:
        return None
    return ticket.client_order_id


def inspect_limit(ctx, client_order_id):
    view = ctx.orders.get(client_order_id)
    if view is None:
        return "missing"
    if view.status == OrderStatus.PARTIALLY_FILLED:
        fills = ctx.orders.fills(client_order_id)
        return f"partial:{sum(fill.quantity for fill in fills)}"
    if view.status.is_terminal:
        return view.status.value
    return "working"
```

## 5. 当前风险拒绝示例

**状态：当前接口可运行**

```python
from liang.backtest.engine.runtime.types import OrderIntent


def try_order(ctx):
    ticket = ctx.orders.place(OrderIntent(
        symbol=ctx.symbol,
        side="BUY",
        type="LIMIT",
        quantity=-1.0,
        price=60000.0,
    ))

    if not ticket.accepted:
        # 当前会得到 invalid-quantity。
        return {
            "client_order_id": ticket.client_order_id,
            "status": ticket.status.value,
            "reason": ticket.reject_reason,
        }
```

实际策略不应故意提交非法订单；该示例用于说明本地风险拒绝也会生成 Ticket 和
可审计订单状态。

## 6. IOC 和 FOK

**状态：当前回测可用**

IOC：

```python
ctx.orders.place(OrderIntent(
    symbol=ctx.symbol,
    side="BUY",
    type="LIMIT",
    quantity=1.0,
    price=60000.0,
    time_in_force="IOC",
))
```

如果当前可撮合 bar 只能成交 `0.4`：

```text
成交 0.4
记录 FillView
剩余 0.6 EXPIRED
```

FOK：

```python
ctx.orders.place(OrderIntent(
    symbol=ctx.symbol,
    side="BUY",
    type="LIMIT",
    quantity=1.0,
    price=60000.0,
    time_in_force="FOK",
))
```

如果 bar 容量不足以成交完整 `1.0`：

```text
成交 0
订单 EXPIRED
```

## 7. reduce-only 平仓

**状态：当前接口可运行**

```python
position = ctx.positions.get(ctx.symbol)
if position is None:
    return

ticket = ctx.orders.place(OrderIntent(
    symbol=ctx.symbol,
    side="SELL" if position.qty > 0 else "BUY",
    type="MARKET",
    quantity=abs(position.qty),
    reduce_only=True,
    tags=["risk-exit"],
))
```

`reduce_only` 在没有可减少的反向仓位时会被执行层拒绝。不要同时设置
`reduce_only=True` 和 `close_position=True`，当前风险引擎会拒绝该组合。

## 8. `params` 与策略状态

**状态：当前原生 `params` 可用，原生 `state` 已设计**

当前原生策略可以把简单状态保存在实例字段：

```python
class CooldownStrategy(RuntimeStrategy):
    def prepare(self, bars):
        self.cooldown = 0

    def on_bar(self, ctx):
        if self.cooldown > 0:
            self.cooldown -= 1
            return

        # 提交订单后：
        # self.cooldown = int(ctx.params.get("cooldown_bars", 5))
```

这适合回测，但没有 checkpoint 恢复保证。长期写法：

```python
remaining = ctx.state.get("cooldown", 0)
if remaining > 0:
    ctx.state.set("cooldown", remaining - 1)
    return
```

## 9. 未来事件回调策略

**状态：已设计，不是当前可调用 API**

```python
class EventAwareStrategy:
    def initialize(self, ctx):
        ctx.state.set("entry_order_id", None)

    def on_bar(self, ctx):
        if ctx.state.get("entry_order_id") is not None:
            return

        ticket = ctx.orders.place(...)
        if ticket.accepted:
            ctx.state.set("entry_order_id", ticket.client_order_id)

    def on_order(self, ctx, event):
        if event.status in {"REJECTED", "CANCELED", "EXPIRED"}:
            if event.client_order_id == ctx.state.get("entry_order_id"):
                ctx.state.set("entry_order_id", None)

    def on_fill(self, ctx, fill):
        ctx.log.info(
            "fill",
            client_order_id=fill.client_order_id,
            price=fill.price,
            quantity=fill.quantity,
        )
```

这套写法依赖未来的 EventLog、回调分发、`ctx.state` 和 `ctx.log`。

## 10. 未来多标的 façade

**状态：规划中**

```python
def initialize(context):
    set_universe(["BTCUSDT", "ETHUSDT"])
    run_daily(rebalance, time="00:00")


def rebalance(context):
    btc = history("BTCUSDT", 60, "close")
    eth = history("ETHUSDT", 60, "close")
    if len(btc) < 60 or len(eth) < 60:
        return

    btc_strength = btc[-1] / btc[-20] - 1
    eth_strength = eth[-1] / eth[-20] - 1

    if btc_strength > eth_strength:
        order_target_percent("BTCUSDT", 0.5)
        order_target_percent("ETHUSDT", 0.0)
    else:
        order_target_percent("BTCUSDT", 0.0)
        order_target_percent("ETHUSDT", 0.5)
```

当前 `set_universe()` 收到多个 symbol 会抛 `ValueError`。该示例只能在多标的
数据、组合账户和 PositionRegistry 实现后使用。

## 11. 编写策略前检查

- 确认所用 API 状态是“当前可用”还是设计稿；
- 指标 warm-up 时返回；
- 数据为 `None` 或陈旧时不下单；
- 活动订单存在时避免重复提交；
- Ticket 被接受后仍追踪 OrderView/Fill；
- 订单数量和方向基于当前仓位重新计算；
- 不修改 `ctx` 返回对象；
- 不访问交易所 SDK；
- 不把回测 funding、maint margin 等占位值当真实模型；
- 默认只在 backtest/demo 验证。

# `ctx` 策略示例

新策略以 `strategies/example-sma-cross/` 的 `ctx-v1` Bundle 为规范样例；它把静态
能力和参数放进 `strategy.toml`，只从当前可见的 `ctx.data` 计算信号，并通过统一
订单路径表达目标仓位。本页其余原生 class 和脚本 facade 示例保留用于理解内部能力、
历史兼容和迁移，不作为 Agent 新建策略的格式。示例默认用于回测或模拟环境。

该规范 Bundle 的包内测试会真实执行因果上穿/下穿并断言目标仓位命令，不再只验证
freeze/load smoke；同一冻结 Bundle 还由四后端 conformance fixture 原样运行，策略源码
不包含 backend、execution mode、venue 或 adapter 分支。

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
set_strategy_config(
    market="futures",
    leverage=3,
    margin_mode="cross",
    max_position_fraction=0.6,
    max_total_exposure=1.5,
)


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

- `history(unit=...)` 支持从基础周期向上整数倍聚合；
- 每根 bar 调用目标函数可能产生调整单，复杂策略应检查活动订单；
- `context.portfolio` 是单账户兼容视图；
- façade 本身没有独立订单回调 API；原生策略使用 `ctx.on(...)`。

## 3. 当前多品种过滤与组合调仓

**状态：当前接口可运行**

下面的策略只在 BTC 最近两根已收盘 bar 上涨时持有 ETH。两品种共享统一时钟；
ETH 缺 bar 时 `data["ETHUSDT"].stale` 为真，读取到的是最近已收盘 bar，不会
拿到未来价格。

```python
set_strategy_config(
    market="futures",
    leverage=3,
    margin_mode="cross",
    max_position_fraction=0.6,
    max_total_exposure=1.5,
)


def initialize(context):
    set_universe(["BTCUSDT", "ETHUSDT"])


def handle_data(context, data):
    btc = history("BTCUSDT", 2, "close")
    if len(btc) < 2 or data["ETHUSDT"].stale:
        return

    if btc[-1] > btc[-2]:
        order_target_portfolio({"BTCUSDT": 0.0, "ETHUSDT": 0.3})
    else:
        order_target_portfolio({"BTCUSDT": 0.0, "ETHUSDT": 0.0})
```

`order_target_portfolio()` 内部按 symbol 字典序调用目标比例订单。`ctx.symbol`
仍是 universe 第一个品种；新策略可通过 `ctx.data.of(symbol)` 或脚本 façade 的
`data[symbol]` 读取其他品种。

`set_strategy_config()` 必须写在模块顶层。`leverage`、保证金模式、单标的仓位上限
和组合总敞口上限属于策略契约，Playground 和正式回测都读取同一声明，不在运行
页面临时覆盖。同一 symbol 仍按交易所净仓语义合并，但策略可反复加仓、减仓、反手，
并可同时管理 universe 中多个 symbol 的净仓。

## 4. 当前动态杠杆与多仓位目标

**状态：当前原生接口和脚本 facade 均可运行**

运行前的 `set_strategy_config(leverage=...)` 是默认值和回测风险假设；策略可以在
运行中按 symbol 调整有效杠杆和目标仓位：

```python
class DynamicPortfolioStrategy(RuntimeStrategy):
    market = "futures"

    def prepare(self, bars):
        pass

    def on_bar(self, ctx):
        if any(ctx.orders.open_order_count(symbol) for symbol in ctx.universe.active_symbols):
            return

        volatility = ctx.data.indicator("bollinger", period=20)
        if volatility is None:
            return

        # 每个 symbol 独立配置；组合共享账户权益和总敞口风控。
        ctx.positions.set_leverage(4, "BTCUSDT")
        ctx.positions.set_leverage(2, "ETHUSDT")
        ctx.positions.target_portfolio({
            "BTCUSDT": 0.35,
            "ETHUSDT": -0.20,
        })
```

脚本 facade 可使用全局 `set_leverage(symbol, value)`，也可以通过
`context.positions` 访问同一个动态仓位接口：

```python
def handle_data(context, data):
    if context.portfolio.gross_leverage > 1.0:
        context.positions.target_portfolio({
            "BTCUSDT": 0.20,
            "ETHUSDT": 0.0,
        })
        return

    set_leverage("BTCUSDT", 3)
    context.positions.target_percent(0.30, "BTCUSDT")
```

不要在每根 bar 无条件重复调用目标命令。目标接口会在该 symbol 有活动订单时拒绝
新命令；策略应等待订单终态，或根据策略规则显式撤单后重新计算。

## 5. 当前合约多空切换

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

`OrderIntent.leverage` 必须与当前 symbol 的有效杠杆一致，不能单独用它切换 venue
杠杆。需要动态修改时先调用 `ctx.positions.set_leverage()`；Bar runtime 会更新后续
成交配置，Demo/Live 会经过 adapter 与 live 安全门，L1 当前只支持 1x。

## 6. 当前限价单与 Ticket 追踪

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

## 7. 当前风险拒绝示例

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

## 8. IOC 和 FOK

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

## 9. reduce-only 平仓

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

## 10. `params` 与策略状态

**状态：当前可用**

原生策略使用 JSON 可序列化的 `ctx.state`：

```python
from liang.backtest.engine.runtime.strategies_runtime import RuntimeStrategy


class CooldownStrategy(RuntimeStrategy):
    def prepare(self, bars):
        pass

    def initialize(self, ctx):
        ctx.state["cooldown"] = 0

    def on_bar(self, ctx):
        remaining = int(ctx.state.get("cooldown", 0))
        if remaining > 0:
            ctx.state["cooldown"] = remaining - 1
            return

        # 提交订单后：
        # ctx.state["cooldown"] = int(ctx.params.get("cooldown_bars", 5))
```

脚本 façade 的 `context.g` 代理同一状态：

```python
context.g.cooldown = 5
assert context.g["cooldown"] == 5
```

不可 JSON 序列化的值会在写入时立即抛 `TypeError`。当前状态只在一次运行内存中
保存。Bar runtime 可把严格 JSON-native state 纳入 checkpoint 并确定性续跑；任务系统
仍未把 checkpoint 持久化，Demo/Live 也没有跨进程恢复闭环。

## 11. 当前事件回调策略

**状态：当前可用**

```python
from liang.backtest.engine.runtime.strategies_runtime import RuntimeStrategy
from liang.backtest.engine.runtime.types import OrderIntent


class EventAwareStrategy(RuntimeStrategy):
    def prepare(self, bars):
        pass

    def initialize(self, ctx):
        ctx.state["entry_order_id"] = None
        ctx.state["fills"] = 0
        ctx.on("order_update", self.on_order)
        ctx.on("fill", self.on_fill)

    def on_bar(self, ctx):
        if ctx.index != 0 or ctx.state["entry_order_id"] is not None:
            return

        ticket = ctx.orders.place(OrderIntent(
            symbol=ctx.symbol,
            side="BUY",
            type="MARKET",
            quantity=0.001,
        ))
        if ticket.accepted:
            ctx.state["entry_order_id"] = ticket.client_order_id

    def on_order(self, ctx, order):
        if order.status.is_terminal and order.executed_qty == 0:
            if order.client_order_id == ctx.state["entry_order_id"]:
                ctx.state["entry_order_id"] = None

    def on_fill(self, ctx, fill):
        ctx.state["fills"] += 1
```

回调签名是 `(ctx, FillView)` 或 `(ctx, OrderView)`。回调内可以下单/撤单；由此
产生的新事件留到下一轮 dispatcher。回调异常生成 `CALLBACK_ERROR`，不回滚
成交事实且不中断回测。

## 12. 当前 UTC 定时调仓

**状态：当前可用**

```python
def rebalance(context):
    closes = history("BTCUSDT", 20, "close", unit="1h")
    if len(closes) < 20:
        return
    target = 0.25 if closes[-1] > sum(closes) / len(closes) else 0.0
    order_target_percent("BTCUSDT", target)


def initialize(context):
    set_universe("BTCUSDT")
    run_daily(rebalance, time="00:00")


def handle_data(context, data):
    pass
```

调度使用 UTC bar open event time，并在 `handle_data` 前执行。`run_weekly` 的
`weekday=1..7` 表示周一到周日；`run_monthly` 使用 `monthday=1..31`。

## 13. 当前多周期信号

**状态：当前可用（仅向上整数倍）**

基础数据为 `5m` 时：

```python
def handle_data(context, data):
    hourly = history("BTCUSDT", 24, "close", unit="1h")
    if len(hourly) < 24:
        return
    direction = 1.0 if hourly[-1] > sum(hourly) / len(hourly) else 0.0
    order_target_percent("BTCUSDT", 0.25 * direction)
```

当前未走完的 `1h` 桶不可见。目标周期必须是基础周期整数倍；向下钻取和跨
symbol 对齐尚未实现。

## 14. 当前 funding 与强平风险读取

**状态：K 线回测当前可用**

```python
def on_bar(self, ctx):
    rate = ctx.data.funding_rate()
    position = ctx.positions.get(ctx.symbol)
    if position is None:
        return
    if position.liquidation_price is not None:
        distance = abs(ctx.data.mark_price() / position.liquidation_price - 1.0)
        if distance < 0.02 or ctx.account.equity <= ctx.account.maint_margin * 1.2:
            ctx.orders.cancel_all(ctx.symbol)
```

报告事件流用 `FUNDING` 和 `LIQUIDATION` 记录结算事实。mark 历史缺失时会降级
到普通 close，并在报告中设置 `markPriceFallback=true`，不能静默视为真 mark。

## 15. 当前多标的轮动 façade

**状态：当前可用**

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

该示例在统一账户权益上计算两个目标比例；实际下单、撮合、资金费与强平均按
symbol 路由，并保持确定性事件顺序。

## 16. 编写策略前检查

- 确认所用 API 状态是“当前可用”还是设计稿；
- 指标 warm-up 时返回；
- 数据为 `None` 或陈旧时不下单；
- 活动订单存在时避免重复提交；
- Ticket 被接受后仍追踪 OrderView/Fill；
- 订单数量和方向基于当前仓位重新计算；
- 不修改 `ctx` 返回对象；
- 不访问交易所 SDK；
- 检查报告中的 funding/bracket/mark 来源和 mark fallback 标记；
- 默认只在 backtest/demo 验证。

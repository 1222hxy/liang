# `ctx.orders`、订单生命周期与风险

> 2026-07-14 统一后端切换：Bar、L1、Demo、Live 的 opening order 都只经过一个
> canonical Gate。公共 gateway 将获批意图变成 `OrderCommand`，命令携带不可重复消费的
> Gate decision identity；Replay/Venue Driver 不重新实现风险规则。主报告嵌入可独立
> 复验的 canonical risk evidence，篡改证据会把状态降为 `invalid`。

## 1. 核心语义

```python
ticket = ctx.orders.place(intent)
```

`ticket` 是跟踪句柄，不是成交确认。策略必须区分：

```text
想下什么单        OrderIntent / OrderRequest
命令是否被接收    OrderTicket
订单当前状态      OrderView
发生了什么变化    OrderEvent
实际成交了什么    FillView
```

这条规则同时适用于回测、模拟盘和显式启用的实盘。

## 2. 当前 `ctx.orders`

**状态：当前可用（bar 回测多 symbol），实时 reconcile 有限**

```python
ctx.orders.place(intent)
ctx.orders.cancel(client_order_id)
ctx.orders.cancel_all(symbol=None)
ctx.orders.open_orders(symbol=None)
ctx.orders.open_order_count(symbol=None)
ctx.orders.get(client_order_id)
ctx.orders.fills(client_order_id=None)
ctx.orders.estimate(intent, price=None, is_maker=False)
ctx.orders.next_client_order_id()
```

### `place()`

接受：

```python
OrderIntent(...)
```

或兼容字典：

```python
ctx.orders.place({
    "symbol": "BTCUSDT",
    "side": "BUY",
    "type": "LIMIT",
    "quantity": 0.001,
    "price": 60000,
    "timeInForce": "GTC",
})
```

返回 `OrderTicket`。回测中：

1. 生成 engine/client ID；
2. 记录 `SUBMITTED`；
3. 执行前置风险检查；
4. 风险通过后计算最早可撮合 bar；
5. 同步进入 `ACCEPTED`；
6. 后续 bar 由 matcher 产生工作、成交、拒绝或过期状态。

### `cancel()`

当前参数是 `client_order_id`：

```python
ok = ctx.orders.cancel(ticket.client_order_id)
```

回测返回 `True` 表示活动订单已被本地状态机取消。实时环境只有在 adapter
返回可识别的 `CANCELED` 状态时返回 `True`。响应缺少状态、订单 ID 缺失或
非法、调用异常等不确定结果会 fail closed：返回 `False`，并使订单保持或进入
活动 `UNKNOWN`，等待 reconcile；不能据此盲目重发撤单或新订单。

长期契约中，撤单也应返回命令结果或 Ticket，最终 `CANCELED` 仍以订单事件为准。

### `get()` 和 `open_orders()`

```python
view = ctx.orders.get(ticket.client_order_id)
working = ctx.orders.open_orders(ctx.symbol)
```

当前 `get()` 按 `client_order_id` 查询，不按 `engine_order_id`。长期
`OrderRef` 应允许明确指定 ID 类型，避免字符串猜测。

### `fills()`

bar/L1 回测可返回全部或单订单的 `FillView`：

```python
fills = ctx.orders.fills(ticket.client_order_id)
```

demo/live pull session 可轮询 open orders、订单历史和 trades，更新已知订单，
收编查询窗口内的 venue 订单，并从 trade 记录重建、去重 `FillView`。可选 USD-M
user stream 会增量合并订单/成交；初连、重连、乱序、未匹配成交和账户/仓位变化均
重新锁定新增风险，直到稳定边界上的完整 REST sync。严格 checkpoint 保存订单映射、
成交键、canonical ledger 和本地 user-stream generation/cursor/health；EventLog 将
风险决定、订单迁移、fill、账户/仓位快照和 reconcile 以 fsync + SHA-256 链持久化，
并与 checkpoint 水位绑定。

这仍不是完整的实时 venue 账本：当前每次同步只拉取最多 100 条订单历史和 100 条
trades，也没有 REST 分页追赶或交易所可回放消费游标。因此只能保证本地 checkpoint、
私有流在线增量和 REST 查询窗口覆盖范围内的跨进程恢复。

因此实时空列表只表示当前轮询和本地已知范围内尚未重建到 fill，不能证明 venue
一定没有成交。

当前 reconcile 还会：

- 按 venue/client order ID 对账；
- 忽略时间更旧的订单行，防止终态倒退；
- 根据订单快照和累计 trades 推进 `WORKING`、`PARTIALLY_FILLED`、`FILLED`
  等状态；
- 当 venue 成交累计量超过订单原数量时钳制 `OrderView.executed_qty`，同时
  保留原始 fills 并生成 `RECONCILE_ANOMALY` 审计事件。

### `estimate()`

```python
estimate = ctx.orders.estimate(intent)
```

回测会使用 Broker 成本模型估算：

- reference price；
- expected fill price；
- quantity；
- notional；
- fee；
- slippage；
- maker/taker；
- rejection reason。

估算不修改账户、仓位或订单状态，也不保证实际成交结果相同。

## 3. `OrderIntent`

**状态：当前可用**

```python
OrderIntent(
    symbol: str,
    side: str,
    type: str = "MARKET",
    quantity: float | None = None,
    quote_order_qty: float | None = None,
    price: float | None = None,
    trigger_price: float | None = None,
    working_type: str = "LAST_PRICE",
    time_in_force: str | None = None,
    post_only: bool = False,
    reduce_only: bool = False,
    close_position: bool = False,
    position_side: str = "BOTH",
    leverage: float | None = None,
    margin_mode: str | None = None,
    client_order_id: str | None = None,
    tags: list[str] = field(default_factory=list),
)
```

上面的 `tags` 使用独立的默认工厂；不同订单不会共享同一个可变列表。

### 当前支持程度

| 字段 | 当前语义 |
|---|---|
| `symbol` | 必须属于当前 runtime universe；按 symbol 路由数据、filters 和撮合 |
| `side` | `BUY` / `SELL` |
| `type` | 统一类型包括 `MARKET`、`LIMIT`、STOP/TP 变体；各后端能力见下表 |
| `quantity` | 当前必需，必须为正有限数 |
| `quote_order_qty` | 字段预留；当前风险检查仍要求 `quantity` |
| `price` | 限价类必需 |
| `trigger_price` | 条件单必需 |
| `working_type` | `LAST_PRICE`、`MARK_PRICE`；用于条件触发价格来源 |
| `time_in_force` | `GTC`、`IOC`、`FOK`、`GTX`；不支持 `GTD` |
| `post_only` | 限价/条件限价 maker-only |
| `reduce_only` | 只允许降低反向持仓 |
| `close_position` | 平掉当前反向持仓；不能同时 `reduce_only` |
| `position_side` | 校验 `BOTH/LONG/SHORT`；回测账本为每 symbol 单净仓 |
| `leverage` | 风险校验使用；当前执行杠杆仍主要来自 engine config |
| `margin_mode` | 校验 `isolated/cross`；与当前账户模式不一致时拒单，不按单切换 |
| `client_order_id` | 可自定义；调用方负责唯一性 |
| `tags` | 进入订单 view 和审计记录 |

策略不要仅因为字段存在就假定其完整生效。

### 当前后端能力

| 能力 | bar 回测 | L1 回测 | demo/live pull |
|---|---|---|---|
| `MARKET` / `LIMIT` | 支持 | 支持 | 支持 |
| `STOP` / `STOP_MARKET` | 支持 | 支持 | 不支持，当前明确拒绝 |
| `TAKE_PROFIT` / `TAKE_PROFIT_MARKET` | 支持 | 支持 | 不支持，当前明确拒绝 |
| `GTC` | 限价类支持 | 限价类支持 | LIMIT 支持 |
| `IOC` / `FOK` | 限价类支持 | 限价类支持 | LIMIT 支持，最终行为仍由 venue 决定 |
| `GTX` / `post_only` | 限价类支持 | 限价类支持 | LIMIT 支持，adapter 映射为 `GTX` |
| `working_type` 条件触发 | 字段会校验；bar matcher 只有 OHLC 触发源，不区分 mark/last | 支持 LAST/MARK 事件源 | 字段会校验，但当前不提交条件单 |
| `modify` | 不支持 | 不支持 | 不支持 |

上层策略应按 runtime/adapter capability 选择订单，不应加入 Binance 专用分支。

## 4. Ticket、View、Fill

### `OrderTicket`

```python
ticket.engine_order_id
ticket.client_order_id
ticket.venue_order_id
ticket.symbol
ticket.side
ticket.type
ticket.status
ticket.accepted
ticket.created_at
ticket.reject_reason
```

`accepted=False` 只表示命令已被本地校验、风险检查或 venue **确定拒绝**，
对应 `status=REJECTED`。

`accepted=True` 表示命令没有被确定拒绝；契约上除 `REJECTED` 外的状态都为
True，包括 `SUBMITTING`、`UNKNOWN` 和 `PARTIALLY_FILLED`。它不保证 venue
已经确认，更不保证成交。Ticket 是提交时快照；后续状态必须通过 `get()`、订单
事件和 fill 查询追踪。尤其 `UNKNOWN` 不能被当作“可以安全重下”的拒绝。

长期如需直接表达 venue ACK，可新增 `REJECTED / ACCEPTED / UNKNOWN` 三态命令
结果；兼容期内不能把现有 `accepted` 改成“是否已确认”的另一种布尔语义。

### `OrderView`

```python
view.client_order_id
view.engine_order_id
view.venue_order_id
view.symbol
view.side
view.type
view.status
view.orig_qty
view.executed_qty
view.price
view.reduce_only
view.close_position
view.position_side
view.created_at
view.updated_at
view.reject_reason
view.tags
```

当前返回普通 dataclass，策略应只读。

### `FillView`

```python
fill.fill_id
fill.engine_order_id
fill.client_order_id
fill.symbol
fill.side
fill.price
fill.quantity
fill.notional
fill.fee
fill.slippage
fill.precision_loss
fill.is_maker
fill.time
fill.role
```

`role` 可描述：

```text
open
add
reduce
close
flip-close
flip-open
```

一次反向超量订单可能在账户执行层产生平仓腿和反向开仓腿，但仍关联同一个
订单 ID。

## 5. 当前订单状态

```text
DRAFT
SUBMITTING
ACCEPTED
WORKING
PARTIALLY_FILLED
FILLED
CANCELED
REJECTED
EXPIRED
UNKNOWN
```

状态分类：

| 状态 | 活动订单 | 终态 | 说明 |
|---|---:|---:|---|
| `DRAFT` | 是 | 否 | 本地创建 |
| `SUBMITTING` | 是 | 否 | 正在提交 |
| `ACCEPTED` | 是 | 否 | 已接收，尚未确定 resting/fill |
| `WORKING` | 是 | 否 | 正在等待撮合 |
| `PARTIALLY_FILLED` | 是 | 否 | 已部分成交，仍有剩余 |
| `FILLED` | 否 | 是 | 全部成交或执行完成 |
| `CANCELED` | 否 | 是 | 已取消 |
| `REJECTED` | 否 | 是 | 本地、撮合或 venue 拒绝 |
| `EXPIRED` | 否 | 是 | TIF 或范围结束导致过期 |
| `UNKNOWN` | 是 | 否 | 最终结果未知，按安全原则占用活动订单集合并等待对账 |

`UNKNOWN` 故意是活动状态且不是终态。请求可能已经到达 venue，因此它会计入
`open_orders()` / `open_order_count()` 的安全集合。此时不能盲目提交同一业务
订单，否则可能重复成交。

## 6. 回测生命周期

常见路径：

```text
SUBMITTING -> ACCEPTED -> FILLED
SUBMITTING -> ACCEPTED -> WORKING -> FILLED
SUBMITTING -> ACCEPTED -> WORKING -> PARTIALLY_FILLED -> FILLED
SUBMITTING -> REJECTED
SUBMITTING -> ACCEPTED -> REJECTED
SUBMITTING -> ACCEPTED -> EXPIRED
SUBMITTING -> ACCEPTED -> WORKING -> CANCELED
```

事件中的 `SUBMITTED` 是 event type，订单 view 会进入 `SUBMITTING`。

## 7. 撮合语义

**状态：当前回测可用**

### 因果延迟

策略在第 `t` 根 bar 收盘提交订单，默认最早在第 `t+1` 根 bar 撮合。
`fill_latency_bars` 可以增加 bar 级延迟，但插件返回当前或过去索引时会被
guardrail 强制夹到下一根 bar。

### MARKET

在最早可撮合 bar 的 open/reference price 附近，由 Broker 应用：

- 手续费；
- 滑点；
- 数量精度；
- 参与率和容量限制。

### LIMIT

- 买单价格触及 bar 范围后可成交；
- 卖单同理；
- 未触及则进入/保持 `WORKING`；
- marketable limit 可在 bar open 执行；
- `post_only` 如果会立即吃单则 `REJECTED`。

### 条件单

当前 matcher 支持：

```text
STOP
STOP_MARKET
TAKE_PROFIT
TAKE_PROFIT_MARKET
```

bar 模型无法知道同一根 K 线内部高低价的真实先后。策略和验证报告必须承认
这一不确定性，不能把条件单回测视为逐笔级精确重放。

### IOC

允许当前 bar 立即成交可用数量：

- 有成交则记录 fill；
- 剩余数量立即 `EXPIRED`；
- 不会把剩余部分留到下一根 bar。

### FOK

只有当前 bar 容量足以全量成交时才成交：

- 容量足够：全量 fill；
- 容量不足：零成交并 `EXPIRED`。

### 部分成交

GTC 订单可进入 `PARTIALLY_FILLED` 并在后续 bar 继续撮合。

## 8. 当前前置风险

**状态：当前可用**

固定链路：

```text
SUBMITTED -> canonical Risk Gate -> latency -> ACCEPTED -> matcher -> execution
```

标准 runtime 的唯一 `RuntimeRiskGateController` 检查：

- symbol 是否属于 universe；
- side 和 order type；
- quantity、price、trigger price 是否为正有限数；
- time in force；
- MARKET 是否错误携带 TIF；
- post-only 与订单类型/TIF 组合；
- `close_position` 与 `reduce_only` 冲突；
- `position_side`；
- `margin_mode`；
- leverage 有效性和上限；
- 最大活动订单数；
- 最大订单名义额、每 symbol 名义额和账户总名义额。

活动挂单按“每笔订单可能独立成交”计算最坏可达仓位，不会把两笔反向挂单
直接净额抵消。明确的 `reduce_only` / `close_position` 退出单不受挂单数和
开仓名义额上限阻挡，但执行端和交易所仍必须保证它们不能反向开仓。

demo/live 的 `LiveOrderGateway` 同样固定经过 canonical Gate。具备真实下单
能力的 `LiveRuntimeSession` 要求账户/持仓快照已经同步，并默认检查：

- venue 持仓模式必须明确为 one-way；hedge 或未知模式在下单前 fail closed；
- 最大活动订单数；
- 单笔订单名义额（配置后）；
- 单品种名义敞口 / 权益；
- 账户总名义敞口 / 权益；
- 订单杠杆与实际品种杠杆一致。

live adapter 的启用开关、确认短语和硬性单笔上限仍是更外层的独立安全门，
不能被 runtime 风控替代。

风险事实装配或 Gate 授权抛异常时，订单会被拒绝：

```text
risk-engine-error:<ExceptionType>
```

插件返回非法结果时：

```text
risk-engine-invalid-decision
```

策略可立即检查 Ticket：

```python
ticket = ctx.orders.place(intent)
if not ticket.accepted:
    reason = ticket.reject_reason
```

也可以随后查询：

```python
view = ctx.orders.get(ticket.client_order_id)
```

## 9. 风险的长期分层

**状态：已设计**

`ctx.orders.place()` 前的一次校验不够。长期风险系统分三层：

| 层级 | 示例 |
|---|---|
| 前置风险 | 参数、过滤器、余额、杠杆、订单名义额、敞口 |
| 盘中风险 | 组合回撤、保证金率、数据陈旧、连接状态、集中度 |
| 灾难风险 | kill switch、账户异常、清算逼近、adapter 失联 |

未来 `ctx.risk` 只提供只读状态和预检，不允许策略绕过风险：

```python
ctx.risk.snapshot()
ctx.risk.preview(intent)
ctx.risk.limits
ctx.risk.is_trading_allowed
ctx.risk.block_reasons
```

即使 `preview()` 通过，真正 `place()` 时仍必须重新校验，因为账户和价格可能
已经变化。

## 10. 订单修改

**状态：规划中**

目标 API：

```python
ctx.orders.modify(order_ref, patch)
```

adapter 可声明：

- 原生改单；
- cancel-replace；
- 不支持。

cancel-replace 必须产生新订单 ID 或明确的 replacement 关联，不能静默把两个
venue 订单伪装成同一事实。

## 11. `reject_reason` 与报告事件命名

**状态：当前契约**

订单拒绝原因使用稳定的 kebab-case；需要携带异常类型时仅在末尾使用冒号：

| 原因 | 含义 |
|---|---|
| `invalid-quantity` | 数量缺失、非正或非有限数 |
| `invalid-price` | 价格或触发价非法 |
| `invalid-leverage` | 杠杆非法或超过上限 |
| `duplicate-client-order-id` | client order ID 重复 |
| `below-min-notional` | 名义额低于交易规则 |
| `post-only-would-take` | post-only 会立即吃单 |
| `max-open-orders-exceeded` | 活动订单数超过风险限制 |
| `risk-engine-invalid-decision` | 风险插件返回非法对象 |
| `risk-engine-error:<ExceptionType>` | 风险插件抛异常，fail closed |
| `matcher-invalid-decision` | matcher 返回非法决策 |
| `matcher-invalid-fill-price` | matcher 成交价非法 |
| `matcher-invalid-fill-quantity` | matcher 成交量非法 |

报告财务/系统事件使用大写 `eventType`：

| `eventType` | 来源与语义 |
|---|---|
| `FUNDING` | 历史资金费结算，包含 rate、mark、payment、wallet delta |
| `LIQUIDATION` | 强平事实，包含 mark、taker fee、insurance fee 和缺口吸收 |
| `CALLBACK_ERROR` | fill/order callback 异常；事实不回滚，运行继续 |
| `RECONCILE_ANOMALY` | demo/live 对账观察到数量或状态异常 |

调度时间非法、state 不可序列化、timeframe 非整数倍属于 API 使用错误，分别抛
`ValueError` 或 `TypeError`；它们不是订单拒绝，不写入 `reject_reason`。

## 12. `OrderRequest` 命名

**状态：兼容别名当前可用，独立模型不应新增**

当前 runtime 已定义：

```python
OrderRequest = OrderIntent
```

`OrderIntent` 仍是当前规范名称，`OrderRequest` 只是同一类型的兼容别名，不是
字段或行为不同的第二套请求模型。长期如决定正式改名，应保留旧名称作为兼容
别名并提供迁移期。

不应同时维护两个字段不同、行为不同的请求类型。

长期需要补充的维度：

```python
account_id
market
quote_quantity
callback_rate
good_till_time
self_trade_prevention
strategy_id
structured_tags
```

字段加入前必须先定义跨市场语义和 capability，不直接复制某个交易所 payload。

## 13. 策略使用模式

防止重复挂单：

```python
if ctx.orders.open_order_count(ctx.symbol) > 0:
    return
```

提交并追踪：

```python
ticket = ctx.orders.place(intent)
if not ticket.accepted:
    return

view = ctx.orders.get(ticket.client_order_id)
```

平仓时读取当前数量：

```python
position = ctx.positions.get(ctx.symbol)
if position is not None:
    ctx.orders.place(OrderIntent(
        symbol=ctx.symbol,
        side="SELL" if position.qty > 0 else "BUY",
        type="MARKET",
        quantity=abs(position.qty),
        close_position=True,
    ))
```

不要提交固定数量的 `reduce_only` 单而不检查当前持仓和方向。

## 14. 当前/目标对照

| 能力 | 当前 | 长期 |
|---|---|---|
| Ticket | 可用 | 保留并事件化 |
| 三层 ID | 可用 | 跨恢复稳定 |
| OrderView | 可用 | 不可变、带版本 |
| FillView | bar/L1 可用；demo/live 可由私有流或 REST 重建、去重并进入 checkpoint/EventLog | 分页追赶和可回放 venue 游标 |
| MARKET/LIMIT | bar/L1/demo/live 可用 | adapter capability 持续声明 |
| STOP/TP | bar/L1 matcher 可用；demo/live 当前拒绝 | 实时普通/Algo 归一 |
| IOC/FOK | bar/L1 限价类可用；demo/live LIMIT 接受，实时结果由 venue 决定 | venue 细节与事件对齐 |
| post-only / GTX | bar/L1 限价类可用；demo/live LIMIT 映射为 GTX | venue 细节与事件对齐 |
| modify | 不支持 | capability + cancel-replace |
| UNKNOWN | 活动状态；实时提交不确定结果进入 UNKNOWN，持久恢复且由私有流/REST reconcile 尝试解析 | 查询窗口外的完整订单发现 |
| 风险前置 | canonical Gate 与 user-stream 健康门可用 | 长期运维和真实故障证据 |
| 订单事件回调 | 不支持 | `on_order` / `on_fill` |

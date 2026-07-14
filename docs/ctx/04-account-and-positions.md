# `ctx.account`、`ctx.positions` 与组合视图

> 2026-07-14 统一后端切换：Bar/L1 的成交只通过规范 `FillEvent` 进入共享
> `PositionLedger` 和 `AccountKernel`；Demo/Live 由 venue 账户/仓位快照保持权威，并
> 原子投影到同一内核视图。Cash、cross、isolated 是运行配置选择的 policy，不是三套
> backend 专属账户实现。

## 1. 为什么账户和仓位必须分开

`ctx.account` 表示资金池和保证金总账，`ctx.positions` 表示标的风险敞口。

两者不能合并成一个巨型 `portfolio`：

- 现货的核心是资产余额，没有交易所原生的 `BTCUSDT position`；
- 合约有方向、杠杆、保证金模式、标记价格和强平价；
- 一个组合未来可以同时持有 Spot 和 USD-M 账户；
- 挂单冻结资金属于账户，但订单暴露和潜在仓位又需要单独计算；
- 多账户和子账户要求账户 ID 成为明确维度。

聚宽风格 `context.portfolio` 可以作为便捷汇总视图，但不能代替账户和仓位的
领域模型。

## 2. 当前 `ctx.account`

**状态：当前可用（共享 Account Kernel；cash/cross/isolated policy）**

当前 Provider 暴露：

```python
ctx.account.account_type
ctx.account.equity
ctx.account.wallet_balance
ctx.account.available_balance
ctx.account.initial_margin
ctx.account.maint_margin
ctx.account.unrealized_pnl
ctx.account.fee_maker
ctx.account.fee_taker
ctx.account.snapshot()
```

`snapshot()` 返回 `AccountView`：

```python
AccountView(
    account_type="USDM_FUTURES",
    equity=...,
    wallet_balance=...,
    available_balance=...,
    initial_margin=...,
    maint_margin=...,
    unrealized_pnl=...,
    fee_maker=...,
    fee_taker=...,
    balances=[...],
    permissions=[...],
)
```

当前回测语义：

```text
equity = wallet_balance + Σ per-symbol unrealized_pnl
initial_margin = Σ open_position_margin + working_order_reserved_margin
available_balance = max(equity - initial_margin, 0)
maint_margin = Σ per-symbol bracket maintenance margin
```

限制：

- 标准 runtime 只有一个权威 `AccountKernel`；`FuturesAccount` 与
  `ObservedFuturesAccount` 仅保留兼容/报告投影并委托该内核；
- K 线回测已按当前 bracket 快照建模维持保证金和全仓强平；
- 强平使用 mark OHLC 保守判定并优先于止损，属于 bar 内路径近似；
- 历史资金费已结算进 wallet、`totalFunding` 和持仓交易归属；
- 余额列表主要投影 quote asset；
- 财务值仍为 `float`；
- `margin_mode` 与 `position_mode` 在 `RunConfig` 装配时固定，订单字段只校验预期，
  不会切换账户模式或创建第二套账本。

当前实时 USD-M Provider 从 adapter 归一化账户快照读取：

- total margin balance 作为 `equity`；
- total wallet balance；
- available balance；
- total initial/maintenance margin；
- total unrealized profit；
- 资产级余额。

### 2.1 四后端字段可信度

同一个策略可以运行在 K 线回测、live/demo 和 L1 事件回放上，但当前并非所有
字段都具有同等建模深度。下表中的“占位”表示接口已存在、模型尚未实现；`0.0`
或 `None` 不能被解释为“真实值恰好为零”或“没有清算风险”。

`fee_maker` / `fee_taker` 的统一契约是**配置费率**，例如 `0.0002`；它们不是
累计已付手续费金额。累计手续费应从回测结果或账户账本读取，不能通过这两个
属性推导。

| 字段 | K 线回测 | live/demo | L1 事件回放 |
| --- | --- | --- | --- |
| `account_type` | `USDM_FUTURES` | `USDM_FUTURES` | `USDM_FUTURES` |
| `fee_maker` / `fee_taker` | 配置费率 | 配置费率 | `L1EngineConfig.cost` 配置费率 |
| `available_balance` | 共享 cash/cross/isolated policy 计算，并叠加活动挂单预占 | 交易所账户快照的内核镜像 | 共享 policy 计算 |
| `initial_margin` | 共享 policy 逐仓位计算并叠加活动挂单预占 | 交易所账户/仓位快照 | 共享 policy 逐仓位计算 |
| `maint_margin` | 当前 bracket 快照计算值 | 交易所账户/仓位快照 | 使用共享 bracket 公式；缺少规则输入时的 `0.0` 仍不是无风险证明 |
| `break_even_price` | 近似为 `entry_price`，未计手续费和资金费 | 交易所仓位快照（字段可用时） | 占位 `None` |
| `liquidation_price` | 单净仓全仓模型推算值 | 交易所仓位快照（字段可用时） | 占位 `None` |
| `ctx.data.funding_rate()` | 启用模型时返回最近已生效历史费率；关闭时 `0.0` | adapter 返回的最新费率 | 占位 `0.0` |

依赖“占位”字段的策略必须显式处理能力缺失。例如，使用强平价做预警时先判断
`liquidation_price is not None`，并为回测/L1 配置独立的风险阈值；不要让
`None` 静默关闭整段风控逻辑。

## 3. 当前 `ctx.positions`

**状态：当前可用（多 symbol 净仓位表）**

```python
ctx.positions.list()
ctx.positions.get(symbol=None, side=None)
ctx.positions.net_exposure(quote_asset="USDT")
ctx.positions.config(symbol=None)
ctx.positions.set_leverage(leverage, symbol=None)
ctx.positions.target_quantity(quantity, symbol=None, **order_options)
ctx.positions.target_value(value, symbol=None, **order_options)
ctx.positions.target_percent(percent, symbol=None, **order_options)
ctx.positions.target_portfolio(targets, leverage=None, tags=())
ctx.positions.close(symbol=None, tags=())
```

`get()` 返回 `PositionView | None`：

```python
PositionView(
    symbol="BTCUSDT",
    kind="futures",
    position_side="LONG",
    qty=0.01,
    entry_price=60000.0,
    mark_price=60500.0,
    notional=605.0,
    unrealized_pnl=5.0,
    leverage=5.0,
    margin_mode="cross",
    initial_margin=121.0,
    maint_margin=242.0,
    break_even_price=60000.0,
    liquidation_price=48210.0,
    updated_at=1700000000,
)
```

one-way 模式使用 `symbol:BOTH` 的 signed futures position；hedge 模式使用
`symbol:LONG/SHORT` 独立 key。Cross 共享钱包，isolated 为每个 position 维护独立余额，
spot cash 禁止负库存；Bar 与 L1 对相同规范 fill 和同一 policy 产生相同权威账本结果。

- 多头 `qty > 0`；
- 空头 `qty < 0`；
- `position_side` 为 `LONG` 或 `SHORT`；
- 同一 symbol 不同时保留独立 LONG/SHORT 仓；
- 反向超量订单会先平旧方向，再打开剩余反向仓。
- `list()` 按 symbol 字典序返回全部持仓；
- `get(symbol)` 精确查询；`net_exposure()` 汇总所有品种的有符号名义敞口；
- 账户保证金不足时按各自 mark price 全部强平，不模拟逐仓或部分减仓。

`net_exposure()` 返回：

```text
signed quantity * mark price
```

因此多头为正、空头为负。

当前实时 Provider 可以保存 adapter 返回的同 symbol 多条仓位，但 `get()` 只返回
第一个符合 symbol/side 的 view，尚不是完整多账户 PositionRegistry。

### 3.1 动态仓位命令

`ctx.positions` 的查询部分仍是只读快照；写操作是受控命令，不会直接修改
Provider。所有 `target_*()` 和 `close()` 都先计算当前 signed quantity 与目标值
的差额，再创建 `OrderIntent` 交给 `ctx.orders`。因此它们仍经过相同的风险校验、
撮合、交易所 adapter、安全确认和订单审计。

```python
# BTC 目标名义价值为当前账户权益的 40%，使用该 symbol 的 5x 初始杠杆。
ctx.positions.set_leverage(5, "BTCUSDT")
ticket = ctx.positions.target_percent(
    0.40,
    "BTCUSDT",
    tags=["rebalance", "btc"],
)

# 空头使用负目标；0 表示平仓。
ctx.positions.target_percent(-0.20, "ETHUSDT", leverage=3)
ctx.positions.close("BTCUSDT")
```

目标比例定义为 signed notional / 当前 `ctx.account.equity`，杠杆只决定初始保证金
和风险上限，不会再次放大目标名义价值。`target_*()` 返回 `OrderTicket | None`：
已经处于目标时返回 `None`；返回 Ticket 只代表订单已提交/接受，不代表已成交。

同一 symbol 存在活动订单时，目标命令会拒绝再次计算，要求策略先等待成交或调用
`ctx.orders.cancel_all(symbol)`。这一约束避免异步成交环境中使用旧仓位快照连续提交
重复调仓单。杠杆变更同样禁止与该 symbol 的活动订单并发。`target_portfolio()` 先
提交减仓，再提交增仓，并按 symbol 保持确定性；实际成交仍是异步的，组合风控可以
在减仓成交前保守拒绝增仓，策略下一次决策再继续即可。

`set_leverage()` 是逐 symbol 配置命令：

- K 线回测更新后续成交杠杆；已有仓位会按当前 mark 重新计算初始保证金；
- demo/live 通过 exchange adapter 的 `change_leverage` 能力提交，仍受 live 显式确认和
  `LIANG_LIVE_MAX_LEVERAGE` 限制；
- dry-run 只更新模拟配置，不发送网络写请求；
- L1 observed-liquidity 后端当前只接受 1x，其他值明确抛出能力错误；
- 配置变化写入 runtime event，并进入回测 checkpoint 的订单网关状态。

`ctx.positions.config(symbol)` 返回 `PositionConfigView(symbol, leverage,
margin_mode, updated_at)`。有交易所仓位快照且没有本轮新配置时，以快照为准；提交
动态配置后，以新配置为准，直到后续同步确认。

## 4. 字段语义

### `equity`

账户当前总权益。合约通常包含未实现盈亏；Spot 组合权益未来需要使用当前可见
估值价格将资产余额折算为基准资产。

### `wallet_balance`

不含未实现盈亏的账面余额。不能与可提现余额、可用保证金或组合现金混用。

### `available_balance`

当前允许用于新交易的资金视图。它会受仓位保证金、挂单冻结、手续费预留、
风险规则和 venue 规则影响。

策略只能把它当作上限参考，不能据此保证订单一定通过风险或交易所过滤器。

### `initial_margin` / `maint_margin`

- `initial_margin`：当前仓位和挂单需要的初始保证金；
- `maint_margin`：避免清算所需的维持保证金。

回放使用共享 bracket 计算；规则输入缺失时的 `maint_margin=0.0` 仍不能解释为没有
清算风险。Venue 模式以交易所原子快照为权威，不用回放近似覆盖更新的 venue 事实。

### `qty`

当前回测合约仓位使用 signed quantity。未来双向持仓模式下：

- `position_side="LONG"` 的 `qty` 建议保持非负；
- `position_side="SHORT"` 的 `qty` 建议保持非负；
- 净仓位视图再使用 signed quantity；
- 迁移期间必须避免同一个字段在不同模式下含义漂移。

稳定方案倾向于同时提供：

```python
position.quantity       # 绝对数量
position.side           # LONG | SHORT
net_position.signed_qty # 汇总后有符号数量
```

现有 `PositionView.qty` 在契约升级前保持兼容。

## 5. 长期账户注册表

**状态：已设计**

```python
ctx.account                 # 当前策略默认账户
ctx.accounts["spot_main"]
ctx.accounts["um_main"]
```

账户键不应隐含交易所：

```python
AccountRef(
    account_id="um_main",
    venue="configured_venue",
    market="usdm_futures",
)
```

目标账户视图：

```python
ctx.account.account_id
ctx.account.market
ctx.account.equity
ctx.account.wallet_balance
ctx.account.available_balance
ctx.account.realized_pnl
ctx.account.unrealized_pnl
ctx.account.balances
ctx.account.margin_summary
ctx.account.updated_at
ctx.account.is_stale
```

所有账户快照都应有更新时间和陈旧度，防止实时策略在断连后继续使用旧余额。

## 6. 长期 PositionRegistry

**状态：已设计**

建议主键：

```text
(account_id, symbol, position_side)
```

目标 API：

```python
ctx.positions.get(
    symbol,
    side=None,
    account_id=None,
)
ctx.positions.all(account_id=None)
ctx.positions.by_symbol(symbol, account_id=None)
ctx.positions.net(symbol, account_id=None)
ctx.positions.net_exposure(
    quote_asset="USDT",
    account_id=None,
)
```

其中：

- `get()` 获取明确方向的单仓位；
- `by_symbol()` 返回同 symbol 的所有方向和账户明细；
- `net()` 返回聚合后的净仓位；
- `net_exposure()` 返回基准资产口径风险敞口。

## 7. Spot synthetic position

**状态：已设计**

Spot 不应伪造成交易所原生仓位。未来 `PositionView.kind` 使用：

```text
futures
synthetic_spot
```

例如 BTCUSDT 的 synthetic spot position 可能来自：

```text
BTC free + BTC locked
减去不计入策略的隔离资产
使用当前可见 BTCUSDT 价格估值
```

必须处理：

- 同一 BTC 被多个交易对引用；
- 多报价资产；
- 手续费资产；
- 锁定余额；
- 不可交易的小额余额；
- 估值价格缺失或陈旧。

因此 synthetic position 是只读分析视图，资产余额仍是 Spot 账户的原始事实。

## 8. `ctx.portfolio`

**状态：单账户组合只读视图当前可用；多账户字段仍为长期设计**

`ctx.portfolio` 是汇总，不是可变账户：

```python
ctx.portfolio.total_value
ctx.portfolio.base_asset
ctx.portfolio.available_cash
ctx.portfolio.accounts
ctx.portfolio.positions
ctx.portfolio.gross_exposure
ctx.portfolio.net_exposure
ctx.portfolio.unrealized_pnl
ctx.portfolio.updated_at
```

脚本 façade 当前已有简化版：

```python
context.portfolio.total_value
context.portfolio.available_cash
context.portfolio.positions
context.portfolio.long_positions
context.portfolio.short_positions
context.portfolio.exposures
context.portfolio.weights
context.portfolio.gross_exposure
context.portfolio.net_exposure
context.portfolio.gross_leverage
context.portfolio.net_leverage
```

当前 façade 是单账户、多 symbol 映射：

```text
total_value    -> ctx.account.equity
available_cash -> ctx.account.available_balance
positions      -> ctx.positions.list()
exposures      -> 各 symbol signed notional
weights        -> signed notional / total_value
```

不能据此认为多账户组合已经实现。

## 9. 一致快照要求

长期 `ctx` 在一次策略回调中应提供逻辑一致的快照：

```text
data_version
account_version
position_version
order_version
visible_ts
```

至少满足：

1. `on_fill()` 时仓位已包含该 fill；
2. `account.unrealized_pnl` 与 position mark price 使用兼容时间点；
3. `available_balance` 已扣除当前已知冻结和保证金；
4. 断连恢复期间标记 snapshot stale/reconciling；
5. reconcile 完成前禁止把不一致快照描述为正常。

## 10. 策略使用建议

安全读取：

```python
position = ctx.positions.get(ctx.symbol)
if position is None:
    current_qty = 0.0
else:
    current_qty = position.qty

if ctx.account.available_balance <= 0:
    return
```

不要使用精确相等判断财务值：

```python
# 不推荐
if ctx.account.available_balance == 1000.0:
    ...
```

不要通过修改 view 控制仓位：

```python
# 无效且违反契约
position.qty = 0
```

正确方式是提交减仓或平仓意图，并追踪订单状态。

## 11. 当前/目标对照

| 能力 | 当前 | 长期 |
|---|---|---|
| 单 USD-M 账户 | 可用 | 保留为默认账户 |
| 账户只读字段 | 可用 | 不可变、带版本和陈旧度 |
| 单净仓位 | 可用 | PositionRegistry |
| 多账户 | 不支持 | `ctx.accounts` |
| 组合汇总 | façade 简化视图 | `ctx.portfolio` |
| Spot 余额 | adapter 已有边界，ctx 未接通 | Spot AccountView |
| Spot synthetic position | 类型预留 | 正式实现 |
| hedge mode | Account Kernel/L1 使用 LONG/SHORT 独立 key；Venue 产品会话仍 one-way | 扩展到全部 venue 会话 |
| 维持保证金 | 回放共享 bracket 公式；Venue 读取权威快照 | 增加历史规则版本与跨 venue 对齐 |
| 强平价 | Bar 有保守模型；L1/内核 view 可为 `None`；Venue 映射快照 | 更精细风险事件和 tick 模拟 |
| Decimal | 未实现 | 分阶段迁移 |

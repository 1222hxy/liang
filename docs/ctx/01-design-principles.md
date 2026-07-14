# `ctx` 设计原则

> 2026-07-14 统一后端切换：Bar、L1、Demo、Live 共享 `RunConfig`、
> `StrategyLifecycle`、规范订单/成交事件、Account Kernel 和 canonical Gate。执行模式只由
> 平台装配 Replay/Venue Driver，不进入策略可见对象、`ctx.params` 或策略状态。

## 1. 策略只依赖领域契约

策略层允许依赖：

```text
ctx
DataRead / AccountRead / PositionRead / OrderGatewayLike
OrderIntent / OrderRequest
OrderTicket / OrderView / FillView
AccountView / PositionView
稳定的指标与数据返回类型
```

上述四个后端边界由 `runtime/contracts.py` 的 `Protocol` 显式定义，并由
bar 回测、live/demo、L1 回放的 parity 测试共同锁定；同名属性的手工镜像
或 docstring 不再视为契约。协议成员同时是抽象接口，显式声明实现却遗漏
成员的后端不能被实例化。

策略层不允许依赖：

```text
Binance SDK
具体交易所 REST / WebSocket 客户端
BacktestOrderGateway
FuturesAccount 可变对象
Broker 或 Matcher
交易所原始响应字典
```

Binance 是首个 adapter，不是 `ctx` 的固定组成部分。未来增加其他交易所时，
上层策略不应因为 venue 改变而重写。

## 2. 读取快照，提交命令

`ctx` 的接口分为两类：

| 类型 | 示例 | 语义 |
|---|---|---|
| 只读查询 | `ctx.data.value()`、`ctx.account.equity`、`ctx.positions.get()` | 读取当前已知快照 |
| 命令入口 | `ctx.orders.place()`、`ctx.orders.cancel()` | 请求系统执行动作 |

订单命令不能伪装成同步状态修改。例如：

```python
ticket = ctx.orders.place(intent)
```

这行代码只表示“提交了命令并获得跟踪票据”。策略不能紧接着假设仓位已经变化：

```python
# 错误思路：place 返回后立即假定成交
ctx.orders.place(intent)
assert ctx.positions.get(ctx.symbol) is not None
```

应通过 `ticket.status`、`ctx.orders.get()`、成交记录或当前可用的
`on_order_update` / `on_fill` 回调确认进展。

## 3. 时间可见性优先于方便

所有市场数据读取都必须受当前决策时间限制。长期契约使用
`ctx.clock.visible_ts_ns` 作为统一上界；当前 bar runtime 通过只把
`bars[0:index+1]` 暴露给 `DataProvider` 来实现基础因果保护。

当前回测的明确规则是：

```text
第 t 根 bar 开始：
  1. 撮合此前已提交订单
  2. 更新账户和仓位
  3. 将第 t 根已完成 bar 暴露给策略
  4. 调用 strategy.on_bar(ctx)
  5. 新订单最早在第 t+1 根 bar 撮合
```

因此，当前 `on_bar(ctx)` 可以读取第 `t` 根 bar 的最终 `close`，但不能读取
第 `t+1` 根 bar。

## 4. 事件是订单最终事实

稳定设计将以下对象分开：

| 对象 | 作用 |
|---|---|
| `OrderIntent` / `OrderRequest` | 策略希望执行什么 |
| `OrderTicket` | 命令提交后的跟踪句柄 |
| `OrderView` | 当前已知订单快照 |
| `OrderEvent` | 一次订单生命周期变化 |
| `FillView` | 一笔实际成交 |

REST 成功只说明请求被某一层接收，不保证：

- 订单已经在交易所存在；
- 订单仍处于活动状态；
- 订单已经成交；
- 本地账户和仓位已经同步到最新状态。

实时时间线必须允许 `UNKNOWN`，随后通过用户数据流或主动查询进行 reconcile。

## 5. 回测、模拟盘和实盘共享接口，不强求物理过程相同

共享的是策略层契约和领域语义，不是把三种环境伪装成完全相同：

| 维度 | 应保持一致 | 允许不同 |
|---|---|---|
| 数据访问 | 字段含义、可见性规则、缺失处理 | 数据延迟、粒度、来源 |
| 订单 | Intent、Ticket、状态和 ID 语义 | 撮合模型、网络延迟、venue 能力 |
| 账户 | 权益、余额、保证金字段含义 | 更新频率、交易所计算细节 |
| 仓位 | symbol、方向、数量和 PnL 语义 | 强平价和保证金精度 |
| 风控 | 所有写操作先过风险边界 | 不同环境的风险规则可更严格 |

无法保证一致的地方必须记录差异，不能默默改变含义。

## 6. 上层使用统一命名

长期 Python API 采用 `snake_case`：

```python
client_order_id
position_side
time_in_force
available_balance
unrealized_pnl
```

当前 `ctx.orders.place()` 为迁移方便，也接受部分 camelCase 字典键：

```python
ctx.orders.place({
    "symbol": "BTCUSDT",
    "side": "BUY",
    "type": "LIMIT",
    "quantity": 0.001,
    "timeInForce": "GTC",
    "postOnly": True,
})
```

这只是输入兼容层。文档和新策略优先使用 `OrderIntent` 与 `snake_case`。

报告事件的 `eventType` 使用稳定大写名称：`FUNDING` 表示资金费结算，
`LIQUIDATION` 表示引擎强平，`CALLBACK_ERROR` 表示策略事件回调失败。新增事件
不得复用订单 `reject_reason` 表达财务事实。

## 7. 返回对象应只读、可序列化、可审计

当前 view 使用普通 `dataclass`，Provider 也按只读方式暴露，但 Python 层尚未
完全阻止调用者修改对象或原始 bar 字典。稳定契约应做到：

- `AccountView`、`PositionView`、`OrderView`、`FillView` 为不可变快照；
- 快照携带明确的 `updated_at` 或版本；
- 返回集合不暴露引擎内部可变容器；
- 所有领域对象有稳定的序列化形式；
- 财务值逐步从 `float` 迁移到 `Decimal` 或 decimal string；
- 快照变化能追溯到领域事件。

在完成不可变化之前，策略作者必须把所有返回值当作只读对象，不修改 bar
字典、订单 view、余额或仓位字段。

## 8. 能力差异由平台在运行前校验

Capability matrix 是平台装配和 conformance 验收输入，不是策略 API。平台根据冻结的
Bundle manifest、任务配置和 driver 能力在启动前 fail closed；策略不能读取 backend、
execution mode、venue 或 capability 集合后自行降级。四后端未通过相同契约时，应修复
平台适配，而不是在策略中增加分支。

`market`、`timeframe` 和 universe 来自冻结 manifest 与任务配置的合法交集；
`margin_mode`、`position_mode` 和 leverage 属于不可变运行配置。策略只读取公共 `ctx`
表面，并通过交换所无关的 `OrderIntent` 表达交易意图。

## 9. 失败必须可分类

稳定契约至少区分：

| 分类 | 示例 | 对策略的表现 |
|---|---|---|
| 编程错误 | 参数类型错误、缺少必填字段 | 抛出明确异常 |
| 本地风险拒绝 | 超杠杆、超名义额、非法组合 | `REJECTED` Ticket/Event，带 reason |
| venue 拒绝 | 过滤器、权限、订单类型不支持 | 归一化的 `REJECTED` 事件 |
| 结果未知 | timeout、连接断开、5xx | `UNKNOWN`，禁止盲目重下 |
| 数据不可用 | 缺 bar、mark 过期 | 返回缺失值或抛稳定的数据异常 |
| 能力不支持 | 调用 `modify` 但 adapter 不支持 | 明确 capability 错误 |

策略不应解析交易所错误文本来决定业务行为。adapter 应先把错误归一化为稳定
代码和可读原因。

## 10. 确定性与幂等

回测必须满足相同输入、配置、策略和随机种子产生相同结果。当前回测订单 ID
使用单调计数器：

```text
engine_order_id: eng-000001
client_order_id: rt-000001
fill_id:         fill-000001
```

实时环境的 ID 还需要满足跨重启恢复和幂等查询。无论具体 ID 算法如何变化，
三层 ID 的职责不变：

| ID | 责任 |
|---|---|
| `engine_order_id` | 引擎内部主键和事件关联 |
| `client_order_id` | adapter 提交、幂等和查询 |
| `venue_order_id` | 交易所对账和诊断 |

## 11. façade 不得成为第二个真相

聚宽风格 API 的目标是易写：

```python
history(...)
order_target_value(...)
context.portfolio.total_value
```

但这些接口必须映射到原生 `ctx`：

```text
history                  -> ctx.data
context.portfolio        -> ctx.account + ctx.positions 的汇总视图
order_target_value       -> 计算目标差额 -> ctx.orders.place(OrderIntent)
run_daily                -> ctx.scheduler
context.g                -> ctx.state
log                      -> ctx.log
```

当 façade 与原生契约出现冲突时，以原生 `ctx` 的时间、订单和账户语义为准。

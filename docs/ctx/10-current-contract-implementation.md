# 当前 `ctx` 契约实施说明（A–F）

本文记录截至 2026-07-10 已由代码和测试锁定、但过去在文档中描述不完整或
已经过时的契约。它是实施索引，不替代各主题文档：

- 生命周期以 [02-strategy-lifecycle.md](./02-strategy-lifecycle.md) 为准；
- 订单、状态和风险以 [05-orders-and-risk.md](./05-orders-and-risk.md) 为准；
- 调度以 [06-scheduling-and-state.md](./06-scheduling-and-state.md) 为准；
- backtest/demo/live 边界以
  [07-backtest-demo-live-consistency.md](./07-backtest-demo-live-consistency.md)
  为准；
- 后续交付顺序以 [09-roadmap.md](./09-roadmap.md) 为准。

本说明按 A–F 分层，每层都区分“当前实现”“公共契约”“验证”和“尚未完成”。
任何真实交易仍默认关闭；以下 live 行为只描述显式启用订单并通过安全门后的
runtime，不授权连接 mainnet 或提交真实订单。

## A. 文档和契约基线

### 当前实现

原生 `RuntimeContext` 当前公开：

```text
data
account
positions
orders
symbol
instrument_type
params
now
index
```

订单主链路使用同一组领域对象：

```text
OrderIntent -> OrderTicket -> OrderView / OrderEvent -> FillView
```

bar backtest、L1 replay 和 demo/live gateway 共用 `OrderIntent`、订单状态枚举、
公共 validation 和 Ticket 语义；后端差异通过 capability 和 adapter 边界表达。

### 公共契约

- 文档必须明确区分“当前可用、有限可用、已设计、规划中”。
- 字段存在不等于所有后端都支持；订单能力必须按后端说明。
- `OrderTicket` 是提交时跟踪句柄，不是成交证明。
- demo/live 默认 dry-run；真实订单必须经过显式配置、确认和安全限制。
- 上层策略不依赖 Binance 原始 payload；交易所差异留在可替换 adapter 中。

### 验证

核心契约由 `tests/test_ctx_parity.py`、`tests/test_order_contract.py` 和
`tests/test_architecture_boundaries.py` 覆盖。

### 尚未完成

`ctx.clock/state/log/scheduler/risk/environment/portfolio/accounts` 仍是后续原生
对象；Spot `ctx`、多 symbol 和统一事件内核也未完成。

## B. demo/live 订单 polling reconcile

### 当前实现

订单启用的 `LiveRuntimeSession.sync()` 会在每次同步时并行拉取：

```text
open orders
order history（当前 limit=100）
trades（当前 limit=100）
```

`LiveOrderGateway.reconcile()` 仅对当前进程内已经存在本地 `OrderView` 的订单
执行以下处理：

1. 按 venue order ID 和 client order ID 建立快照索引；
2. 合并 open orders 与 order history，并优先采用更新时间较新的行；
3. 将 venue 状态映射为 `WORKING`、`PARTIALLY_FILLED`、`FILLED`、
   `CANCELED`、`REJECTED`、`EXPIRED` 等本地状态；
4. 根据 trades 重建 `FillView`；
5. 使用 trade ID 或稳定复合键在当前进程内去重；
6. 从累计 trade 数量推进 `PARTIALLY_FILLED` / `FILLED`；
7. 忽略时间更旧的 venue 行，并禁止终态回退到活动状态；
8. venue 成交累计量超过订单原数量时，将 `OrderView.executed_qty` 钳制到
   `orig_qty`，保留原始 `FillView`，并生成一次
   `RECONCILE_ANOMALY` 审计事件。

提交与撤单按 fail-closed 处理：

- 提交超时、断连或其他无法判断是否到达 venue 的异常进入 `UNKNOWN`；
- 提交响应缺少 venue order ID 时进入 `UNKNOWN`；
- 撤单响应缺少状态、venue ID 缺失/非法或撤单异常时保持或进入 `UNKNOWN`；
- `UNKNOWN` 属于活动订单集合，防止策略把不确定结果当作确定拒绝后盲目重下。

### 公共契约

> 当前已实现针对本进程已知订单的轮询式 reconcile，包括 open orders、
> order history、trades、`UNKNOWN` 解析和 `FillView` 重建；user stream、
> 跨进程恢复、断线补偿及完整状态恢复尚未实现。

实时 `fills()` 返回当前进程已经重建到的实际结果。空列表只表示本地已知范围
内尚未观察到 fill，不证明 venue 没有成交。

### 验证

`tests/test_live_ctx.py` 覆盖：

- transport error 保持活动 `UNKNOWN`；
- venue 状态更新和 fill 去重；
- 旧快照不能导致终态回退；
- venue/order trade 数量异常时钳制累计数量并记录审计事件；
- session 同步主动调用 reconcile。

### 尚未完成

- user data stream 和 WebSocket 事件内核；
- 断线检测、自动重连、事件缺口检测和补偿；
- 跨进程订单、成交及去重键持久化；
- 进程重启后重建完整本地订单图；
- 发现本地从未记录的 venue 订单；
- 历史订单和 trades 的分页/游标追赶；
- 对外公开 stale/reconciling/last-success 状态。

因此当前能力是“本进程已知订单的有限轮询对账”，不是完整 venue 账本恢复。

## C. `prepare()` 生命周期

### 当前实现

| 后端 | 调用次数 | 可见数据 |
|---|---:|---|
| bar backtest | 运行前一次 | 完整回测数组，包括未来 bar |
| L1 replay | 运行前一次 | 数据集内全部 `BarClose` |
| demo/live pull session | 每根新的已关闭 bar 一次 | 当前轮询得到的滚动窗口 |

demo/live 对同一根已关闭 bar 的重复轮询不会重复分发；出现新关闭 bar 时，
runtime 先调用 `prepare(current_window)`，再调用 `on_bar(ctx)`。

### 公共契约

- live 下的 `prepare()` 必须允许重复调用并保持幂等。
- 不在 `prepare()` 中下单、写外部系统或执行其他一次性副作用。
- 不在 `prepare()` 中重置策略状态、订单跟踪 ID、计数器或待处理信号。
- live 输入是当前滚动窗口，不是完整历史。
- backtest/L1 的完整数组可用于批量预计算，但存在未来函数风险；预计算结果必须
  在 `on_bar()` 中按 `ctx.index` 或当前可见边界切片。
- 跨 backtest/live 的新策略优先在 `on_bar()` 中通过 `ctx.data` 做因果计算。

### 验证

`tests/test_live_ctx.py::test_session_repeats_prepare_once_for_each_new_closed_bar`
锁定 demo/live 的重复调用和窗口增长行为。bar 和 L1 的一次调用分别由各自
runner 测试覆盖。

### 尚未完成

长期稳定生命周期应拆成：

```text
initialize(ctx)  # 每次策略运行严格一次
on_bar(ctx)      # 每个可决策 bar
```

`prepare()` 只保留为旧策略兼容/高级批量预计算接口，不再承担跨后端稳定的
一次性初始化承诺。

## D. `run_daily("HH:MM")` 调度

### 当前实现

`run_daily` 接受：

```text
every_bar
严格 UTC HH:MM
```

`HH:MM` 必须是带前导零的 24 小时格式。`9:30`、`24:00`、`12:60`、`noon`
等输入会被拒绝。

每个可决策 bar 到达时，调度器使用该 bar 的 UTC 事件时间计算当前分钟。若
当前分钟达到或越过目标分钟，且该回调当天尚未运行，则在该 bar 上执行一次。
如果缺少目标分钟的 bar，则在当天第一根越过目标时刻的 bar 上执行；如果当天
没有目标时刻之后的 bar，则当天不执行。

同一根 bar 内的 façade 顺序是：

```text
initialize（仅首次）
before_trading_start（UTC 新日期）
run_daily callbacks
handle_data
```

### 公共契约

> `run_daily(func, time="HH:MM")` 使用 UTC。每天在第一根事件时间达到或越过
> 目标 `HH:MM` 的可决策 bar 上执行一次。它由 bar event time 驱动，不是
> wall-clock timer。

### 验证

`tests/test_script_facade.py` 覆盖 09:30 UTC 准点触发、缺少 09:30 bar 时在
09:31 触发，以及非法时间格式拒绝。

### 尚未完成

当前没有 `run_weekly`、`run_monthly`、时区参数、occurrence ID、misfire policy、
checkpoint 后去重或独立 wall-clock timer。

## E. `OrderIntent` 与后端能力

### 当前实现

`OrderIntent` 包含：

```python
working_type: str = "LAST_PRICE"
time_in_force: str | None = None
post_only: bool = False
```

公共 validation 接受 `GTC`、`IOC`、`FOK`、`GTX`，不接受 `GTD`。
`GTX` 会被规范化为 `post_only=True`；demo/live adapter payload 会把
post-only LIMIT 映射为 venue `GTX`。

| 能力 | bar backtest | L1 replay | demo/live gateway |
|---|---|---|---|
| `MARKET` | 支持 | 支持 | 支持 |
| `LIMIT` | 支持 | 支持 | 支持 |
| STOP/TP 变体 | 支持 | 支持 | 不支持，明确拒绝 |
| `GTC` | 支持 | 支持 | LIMIT 支持 |
| `IOC` / `FOK` | 支持 | 支持 | LIMIT 支持，最终受 venue 能力约束 |
| `GTX` / post-only | 支持 | 支持 | LIMIT 支持，映射为 `GTX` |
| `working_type` | 条件单字段会校验；OHLC bar matcher 不区分 last/mark 来源 | 条件单按 LAST/MARK 事件源触发 | 字段会校验；当前只提交 MARKET/LIMIT，基本不产生执行作用 |

### 公共契约

- 订单类型和 TIF 必须先通过共享 validation，再通过具体后端 capability。
- 策略不能因为统一 `OrderIntent` 有某字段，就推断所有后端都执行该能力。
- MARKET 订单不能携带 TIF；GTX/post-only 只适用于限价类订单。
- IOC/FOK 与 post-only 互斥。
- `GTD` 当前不是可用 TIF。

### 验证

`tests/test_ctx_parity.py` 验证公共拒绝原因跨 gateway 一致，以及 `GTX` 在
bar/L1/live 中统一规范化为 post-only。

### 尚未完成

demo/live 条件单、adapter capability 的公开查询、venue 特定 TIF 细节、
GTD/good-till-time 和 modify/cancel-replace 仍未完成。

## F. `OrderTicket.accepted`

### 当前实现

三个 gateway 统一调用 `order_ticket_accepted(status)`：

```python
accepted = status is not OrderStatus.REJECTED
```

因此：

| `status` | `accepted` | 含义 |
|---|---:|---|
| `REJECTED` | `False` | 已确定被本地、风险层或 venue 拒绝 |
| `SUBMITTING` | `True` | 命令仍在处理，不代表 venue ACK |
| `UNKNOWN` | `True` | 结果不确定，必须停止盲目重试并等待 reconcile |
| 其他状态 | `True` | 命令未被确定拒绝；最终事实仍读取 `OrderView`/事件/fills |

### 公共契约

> `accepted=False` 只表示命令已经确定被拒绝。`accepted=True` 表示没有确定
> 拒绝，不代表 venue 已确认接受，更不代表成交。

Ticket 是提交时快照。策略即使看到 `accepted=True`，也必须保存
`client_order_id`，通过 `ctx.orders.get()`、订单事件和 `fills()` 追踪后续事实。

### 验证

`tests/test_ctx_parity.py::test_order_ticket_accepted_means_not_definitively_rejected`
遍历全部 `OrderStatus`，锁定“只有 `REJECTED` 为 False”。各 gateway 的
`_ticket()` 均使用同一辅助函数；live transport-error 测试同时锁定
`UNKNOWN + accepted=True` 的安全行为。

### 尚未完成

布尔值不能直接区分“venue 已确认”和“结果未知”。长期可增加三态命令结果：

```text
REJECTED
ACCEPTED
UNKNOWN
```

在兼容期内保留 `accepted`，但不能改变其“是否确定拒绝”的现有含义。

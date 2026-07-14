# 当前 `ctx` 契约实施说明（A–K）

> 历史交付快照：本文的 A–K 主要记录 2026-07-10 的基线。其后的动态 universe、
> checkpoint/misfire、研究函数和工作台能力见
> [12-delivery-plan-research-workbench-completion.md](./12-delivery-plan-research-workbench-completion.md)
> 与 [`runtime-boundaries.md`](../runtime-boundaries.md)。当前统一后端事实以本文 L、
> [阶段 A-I 记录](./27-unified-strategy-backend-convergence-plan.md)和当前测试为准；A–K
> 中与其冲突的旧“尚未”仅用于历史追溯。
>
> 2026-07-14 增量：canonical Gate、R8 Demo 验收以及 Bar/L1/Demo/Live 共享交易内核、
> 生命周期、checkpoint 和报告证据已经完成；Live 发布门仍保持关闭。

本文记录截至 2026-07-10 已由代码和测试锁定、但过去在文档中描述不完整或
已经过时的契约。它是实施索引，不替代各主题文档：

- 生命周期以 [02-strategy-lifecycle.md](./02-strategy-lifecycle.md) 为准；
- 订单、状态和风险以 [05-orders-and-risk.md](./05-orders-and-risk.md) 为准；
- 调度以 [06-scheduling-and-state.md](./06-scheduling-and-state.md) 为准；
- backtest/demo/live 边界以
  [07-backtest-demo-live-consistency.md](./07-backtest-demo-live-consistency.md)
  为准；
- 后续交付顺序以 [09-roadmap.md](./09-roadmap.md) 为准。

本说明按 A–J 分层，每层都区分“当前实现”“公共契约”“验证”和“尚未完成”。
任何真实交易仍默认关闭；以下 live 行为只描述显式启用订单并通过安全门后的
runtime，不授权连接 mainnet 或提交真实订单。

## L. 统一策略后端与共享交易内核（当前）

### 当前实现

- `RunConfig` 在装配前冻结 market、symbols、primary symbol、timeframe、margin mode、
  position mode、逐 symbol leverage 和 execution mode；execution mode 不进入策略表面。
- Bar/L1 由 `ReplayDriver` 驱动，Demo/Live 由 `VenueDriver` 驱动；Driver 只交换规范
  `OrderEvent`/`FillEvent`，拒绝重复、冲突和乱序事实。
- 四后端共用 `StrategyLifecycle`；新 Bundle 只有 `initialize/on_bar` 与可选
  `on_order_update/on_fill`，没有 `prepare(all_bars)`。
- Bar/L1 的 fill、钱包、仓位、funding 和保证金权威状态进入同一 Account Kernel；
  Demo/Live 将 venue 原子快照投影到该内核镜像。
- Cash、cross、isolated 由 policy 组合；one-way 使用 `symbol:BOTH`，hedge 使用
  `symbol:LONG/SHORT`。
- 每个 opening `OrderCommand` 携带只能消费一次的 canonical Gate decision identity。
- checkpoint v2 固定为 `identity/sharedKernel/driverState`；Bundle SHA-256 和环境指纹
  参与恢复身份校验。
- 主报告保存 `runtime.runConfig`、driver descriptor、Bundle/环境身份、approximations、
  risk capability/enforcement 状态和完整 canonical risk evidence。读取报告时重新校验
  evidence，篡改降为 `invalid`；有效零订单运行仍为 `enforced`。

### 验证

`tests/test_unified_trading_kernel.py` 覆盖配置、事件、approval、ledger、cash/cross/
isolated 与 checkpoint；`tests/test_backend_conformance.py` 将同一个冻结 Bundle 不改源码
运行在 Bar、L1、离线 Demo 和离线 Live，并比较统一身份、风险证据与 checkpoint 结构。

## A. 文档和契约基线

### 当前实现

原生 `RuntimeContext` 当前公开：

```text
data
account
positions
orders
state
scheduler
risk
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

`ctx.risk` 已是标准 runtime 的原生只读对象；`ctx.clock/log/portfolio/accounts`
仍是后续原生对象，backend/mode capability 刻意不作为 `ctx.environment` 暴露；`ctx.state`
与 `ctx.scheduler` 已进入当前契约，Bar runtime checkpoint/resume 和显式 misfire policy
已由后续阶段交付，L1 与 Live 也具备 v2 checkpoint；但应用任务持久化、完整 Spot 产品
工作流、L1/demo/live 多 symbol 和原生多账户/portfolio 仍未完成。规范执行事件、共享
账户内核和风险证据已经由本页 L 完成。

## B. demo/live 订单 polling reconcile

### 当前实现

订单启用的 `LiveRuntimeSession.sync()` 会在每次同步时并行拉取：

```text
position mode
open orders
order history（当前 limit=100）
trades（当前 limit=100）
```

当前下单模型是 signed net position，只支持 one-way 模式。adapter 缺少
`position_mode()`，或交易所返回 hedge / 未知模式时，会话在应用账户快照和
订单 reconcile 前 fail closed；不会把 LONG/SHORT 两行错误净额化后继续下单。

`LiveOrderGateway.reconcile()` 对 checkpoint 恢复的本地订单以及 REST 查询窗口内可
收编的 venue 订单执行以下处理：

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

> 当前已实现轮询式 reconcile、startup order adoption、`UNKNOWN` 解析、`FillView`
> 重建、跨进程 checkpoint/EventLog、首次 sync 锁，以及 USD-M user stream 重连、
> 订单/成交增量合并、健康门和稳定 REST gap 屏障；分页追赶、venue replay cursor 及
> 查询窗口外的完整状态恢复尚未实现。

实时 `fills()` 返回当前进程已经重建到的实际结果。空列表只表示本地已知范围
内尚未观察到 fill，不证明 venue 没有成交。

### 验证

`tests/test_live_ctx.py` 和 `tests/test_live_user_stream.py` 覆盖：

- transport error 保持活动 `UNKNOWN`；
- venue 状态更新和 fill 去重；
- 旧快照不能导致终态回退；
- venue/order trade 数量异常时钳制累计数量并记录审计事件；
- session 同步主动调用 reconcile；
- checkpoint 与 EventLog hash 水位不匹配时 fail closed；
- 只读 Demo soak 不暴露 adapter 写能力，恢复后先 reconcile 再继续。
- 私有流重复/乱序事件不回退终态或重复 fill，断线和未匹配成交重新锁定新增风险；
- user-stream checkpoint 恢复后必须重连并通过稳定 REST gap 屏障。

### 尚未完成

- 账户/仓位 user event 的直接增量入账；当前事件会要求完整 REST reconcile；
- 交易所可回放的 user-stream 消费游标；当前 checkpoint 只保存本地 cursor；
- 查询窗口外、本地从未记录的 venue 订单发现；
- 历史订单和 trades 的分页/游标追赶；
- Manager/API 级 stale/reconciling/last-success 运维视图；session 和 soak 已公开状态；
- 生产时长 Demo SLO、真实外部断网/限流观测和 Live 人工签署；R8 已完成有界写入
  soak 与受控 network/429/418/user-stream 故障演练。

因此当前能力是“可跨进程恢复的有限 user-stream + REST 对账”，不是完整 venue 账本。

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

当前已经拆出：

```text
initialize(ctx)  # 每次策略运行严格一次
on_bar(ctx)      # 每个可决策 bar
```

`initialize(ctx)` 已在 bar、L1 和 demo/live runtime 每次运行调用一次；
`prepare()` 只保留为旧策略兼容/高级批量预计算接口，不承担跨后端稳定的
一次性初始化承诺。`before_session/after_session/shutdown` 仍未成为统一原生回调。

## D. `run_daily("HH:MM")` 调度

### 当前实现

`run_daily` 接受：

```text
every_bar
严格 UTC HH:MM
```

`HH:MM` 必须是带前导零的 24 小时格式。`9:30`、`24:00`、`12:60`、`noon`
等输入会被拒绝。

每个可决策 bar 到达时，调度器按
`previous_open < occurrence <= current_open` 查找 UTC occurrence。缺少目标分钟
的 bar 时在第一根越过目标的 bar 上执行；长周期 bar 跨过多个 occurrence 时
逐个执行。daily、weekly、monthly 使用同一机制，同点按注册顺序执行。

同一根 bar 内的 façade 顺序是：

```text
initialize（仅首次）
daily/weekly/monthly callbacks
before_trading_start（UTC 新日期）
handle_data
```

### 公共契约

> `run_daily(func, time="HH:MM")` 使用 UTC。每天在第一根事件时间达到或越过
> 目标 `HH:MM` 的可决策 bar 上执行一次。它由 bar event time 驱动，不是
> wall-clock timer。

### 验证

`tests/test_script_facade.py` 与 `tests/test_scheduler.py` 覆盖 UTC 准点、跨点、
长 bar 多 occurrence、注册顺序、weekly/monthly 和非法时间格式。

### 尚未完成

`run_weekly` 和 `run_monthly` 已使用同一 UTC 跨点机制。当前仍没有时区参数、
occurrence ID、misfire policy、checkpoint 后去重或独立 wall-clock timer。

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

## G. state、scheduler 与回调

### 当前实现

- `ctx.state` 是写入即做 JSON 序列化检查的进程内 `MutableMapping`；
- `context.g` 的属性/键访问与 `ctx.state` 双向可见；
- `ctx.scheduler.run_daily/weekly/monthly` 按 UTC bar event time 跨点触发；
- `ctx.on("fill" | "order_update", fn)` 在 bar、L1、demo/live 共用 dispatcher；
- 回调按时间、engine order ID、累积序号稳定排序，回调中新事件下一轮派发。

### 公共契约

state 只保存策略派生状态，不保存账户、仓位或订单事实。调度发生在 `on_bar`
之前；回调异常写入 `CALLBACK_ERROR`，不回滚成交事实。

### 验证

`tests/test_scheduler.py`、`tests/test_callbacks.py`、`tests/test_ctx_parity.py` 和
`tests/test_script_facade.py` 锁定状态互见、序列化拒绝、跨点调度和回调确定性。

### 尚未完成

state checkpoint/schema version、scheduler misfire/occurrence 持久化、统一 Clock、
L1 tick 级多轮回调和异步派发尚未实现。

## H. funding、维护保证金与强平

### 当前实现

- funding 历史经公共 adapter 拉取并尾部增量缓存，缺失且网络失败时明确报错；
- `FuturesAccount.settle_funding()` 结算 wallet 与 `totalFunding`；
- demo 签名 adapter 拉 bracket，BTC/ETH 无凭证时使用标注来源的内置档位；
- mark-price K 线尾部缓存；缺失时显式标记 ordinary-close fallback；
- 两条 bar runner 共用维护保证金、强平价、费用和 `LIQUIDATION` 事件逻辑。

### 公共契约

顺序是 funding 后检查强平，mark OHLC 触及强平价时强平优先于止损。报告必须
记录 funding/bracket/mark 来源和 fallback，不能静默用零费率或普通价格冒充。

### 验证

`tests/test_funding.py` 和 `tests/test_liquidation.py` 覆盖方向、跨点、跨档、
mark/last 分叉、强平优先级、费用和账户非负。

### 尚未完成

ADL、逐仓独立钱包、多资产保证金、追加保证金、bracket 历史演化和 tick 级
强平路径尚未实现。

## I. 向上多周期聚合

### 当前实现

`ctx.data.bars(timeframe=...)` 支持 `m/h/d` 基础周期向上整数倍聚合；只输出
连续且完整收盘的 UTC 桶。`indicator(..., timeframe=...)` 和 façade
`history/attribute_history(unit=...)` 使用同一缓存序列。

### 公共契约

open/high/low/close/volume 分别为首值/最大/最小/末值/求和。未完成桶不可见，
向下周期、非整数倍和不支持格式明确报错。

### 验证

`tests/test_multitimeframe.py` 覆盖 5m 到 1h、未完成桶、非法倍数、周期指标和
单周期兼容路径。

### 尚未完成

独立高周期数据源、向下钻取、跨 symbol 高周期联合查询、周/月交易日历和
partial bar 配置尚未实现。基础 bar 的多 symbol 因果对齐已完成。

## J. 报告事件与命名

当前财务/系统事件使用稳定大写 `eventType`：`FUNDING`、`LIQUIDATION`、
`CALLBACK_ERROR`。订单 `reject_reason` 保持 kebab-case；财务事实不能塞入
`reject_reason`。完整命名表见 [05-orders-and-risk.md](./05-orders-and-risk.md)。

## K. 多 symbol bar runtime 与组合投影

### 当前实现

- 多 symbol K 线、funding、mark-price 和 bracket 按 symbol 加载；
- union clock 只暴露当前时点已关闭的 bar，缺 bar 时标记 stale；
- `ctx.data.of(symbol)`、订单路由、撮合和回调按 symbol 确定性排序；
- 每个 symbol 保留一个 signed 净仓，共享一个 USDT cross-margin wallet；
- funding 按 symbol 结算，保证金不足时按 symbol 顺序执行账户级全部强平；
- façade 支持 `set_universe()`、symbol history、目标订单和
  `order_target_portfolio()`；
- 报告提供 per-symbol 贡献、组合风险指标和前端 symbol 选择。

### 公共契约

多 symbol bar runtime 仍是单账户、单向净仓模型。stale bar 可用于因果观察，
但不能被解释为当前时点的新行情；同一 clock point 的 symbol 遍历按字典序稳定
执行。旧单 symbol 路径保持兼容。

### 验证

`tests/test_multi_symbol_data.py`、`tests/test_multi_symbol_account.py`、
`tests/test_multi_symbol_orders.py`、`tests/test_multi_symbol_report.py` 和
`tests/test_script_facade.py` 覆盖因果对齐、账户守恒、订单隔离、确定性和报告。

### 尚未完成

L1 replay、demo/live session 的多 symbol 事件循环，原生 `ctx.portfolio` /
`ctx.accounts`、多账户、完整 Spot 组合和部分清算尚未实现。共享内核的 hedge position
key 与 isolated 独立余额 policy 已完成，但 Venue 产品会话仍限制为 one-way。

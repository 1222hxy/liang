# `ctx` 契约演进路线

> 基线更新：2026-07-12。近期 A–F 工程实施已经按
> [11-delivery-plan-funding-to-contract-closure.md](./11-delivery-plan-funding-to-contract-closure.md)
> 完成，后续研究工作台阶段见 [12](./12-delivery-plan-research-workbench-completion.md)。
> 本文继续作为长期架构路线；冲突时以当前代码、测试、
> [`runtime-boundaries.md`](../runtime-boundaries.md) 和后续交付记录为准。
>
> 2026-07-14 增量：R7/R8 与
> [统一策略后端 A-I 计划](./27-unified-strategy-backend-convergence-plan.md) 已完成产品
> 主路径切换。Bar/L1 使用 Replay Driver，Demo/Live 使用 Venue Driver；四者共享
> `RunConfig`、生命周期、规范事件、Account Kernel、canonical Gate、checkpoint 分区和
> 报告证据。本文后续阶段仍保留更长期的统一持久 EventLog、多账户、实时 L1 与完整
> venue 游标目标，不能反向覆盖已切换事实。

L1 采集、历史观察流动性撮合、实时模拟、Demo/Live user stream、合约账务与
Shadow 的专项能力矩阵和验收顺序见
[L1 实时模拟与交易能力差距路线图](../l1-realtime-trading-capability-roadmap.md)。

## 1. 目标形态

```text
策略作者
  |
  +-- 原生 Strategy callbacks
  |     initialize / on_bar / on_timer / on_order / on_fill
  |
  +-- 聚宽风格 façade
        initialize / handle_data / history / order_target_value
                         |
                         v
稳定 RuntimeContext
  data / clock / account / accounts / portfolio / positions
  orders / risk / scheduler / state / log / environment
                         |
                         v
事件驱动内核
  Canonical events / DataView / AccountKernel / OrderStateMachine / Risk
                         |
                         v
可替换环境适配器
  Replay Driver (Bar / L1) / Venue Driver (Demo / Live)
  Spot / USD-M Futures / future venues
```

## 2. 当前基线

截至 2026-07-10，已经存在：

- 原生 `RuntimeContext`；
- `ctx.data/account/positions/orders`；
- `OrderIntent` 及其 `OrderRequest` 兼容别名、`OrderTicket`、`OrderView`、
  `FillView`、`OrderEvent`；
- bar 级 MARKET/LIMIT/条件单撮合；
- IOC、FOK、post-only、部分成交；
- 所有标准后端唯一的 canonical Risk Gate、四层账本和公开 `ctx.risk`；
- 三层订单 ID；
- 单/多 symbol USD-M bar 回测；
- 单 symbol USD-M demo/live pull session；
- demo/live 对本进程已知订单的 open orders/history/trades 主动轮询；
- Live checkpoint/EventLog、启动订单收编、restart reconcile 锁和只读 Demo soak；
- USD-M Demo/Live 私有流重连、订单/成交增量合并、健康门和稳定 REST gap 屏障；
- 实时不确定提交进入活动 `UNKNOWN`，并可经 pull reconcile 解析；
- 实时 trade fill 重建与进程内去重；
- 旧订单快照防终态回退、异常成交累计量钳制和审计；
- `OrderTicket.accepted` 已统一为“只有确定 `REJECTED` 才为 False”；
- `ctx.state` 与 JSON 可序列化写入边界；
- Bar runtime 严格 JSON checkpoint/resume，覆盖单/多标的、脚本 façade、账户、订单、
  scheduler/dispatcher cursor、报告前缀和审计事件；
- `context.g` 已代理 `ctx.state`；
- `run_daily/weekly/monthly` 已按 UTC bar event time 跨点触发；
- `ctx.on("fill" | "order_update", callback)` 与四后端共享 dispatcher；
- 回调异常进入 `CALLBACK_ERROR`，不回滚成交事实；
- 历史 funding、mark-price K 线、维护保证金与 bar 级强平；
- `ctx.data.bars(timeframe=...)` 向上整数倍聚合与周期指标；
- 聚宽风格脚本 loader、多 symbol façade 和 `context.portfolio` 组合投影；
- adapter registry；
- `backtest/demo/live` 模式；
- live 显式安全门。
- 不可变 `RunConfig` 与 backend-neutral Replay/Venue Driver；
- 共享 Position Ledger、Account Kernel 及 cash/cross/isolated policy；
- Bar/L1/Demo/Live 共用 `StrategyLifecycle` 和 v2 checkpoint 顶层分区；
- Bundle SHA-256 与已安装 Python 环境指纹分别进入运行身份；
- 主报告嵌入可重新校验、可检测篡改的 canonical risk evidence。

当前主要限制：

- K 线 for-loop 仍是核心；
- 四后端已有统一规范执行事件、sequence/去重规则和 checkpoint 分区；跨全部 driver 的
  持久 append-only EventLog 与应用任务数据库仍未统一；
- 当前时间是输入整数，没有统一纳秒 Clock；
- bar 数据、订单、账户和报告已支持多 symbol；L1 replay 与 demo/live 仍为单
  symbol，多周期只支持从基础 bar 向上整数倍聚合；
- 共享内核已支持 spot cash、futures cross/isolated 与 one-way/hedge position key；
  Demo/Live 产品会话仍是单 symbol/one-way，原生多账户注册表尚未提供；
- Spot adapter 尚未接到 `RuntimeContext`；
- 实时 user stream 最小路径和断线补偿已接入；仍缺分页追赶、venue replay cursor、
  完整订单发现和长时真实故障验收；
- `ctx-v1` 已统一为 `initialize/on_bar` 和可选订单/成交回调；`prepare()` 只剩兼容入口；
- `ctx.risk` 已成为原生只读对象；`ctx.log/portfolio/accounts` 尚未完成，backend/mode
  capability 刻意不作为 `ctx.environment` 暴露；
- `ctx.state` 已进入 Bar 与 Live checkpoint，但尚无显式用户 schema migration、
  应用任务落盘或常驻 session 自动恢复；
- scheduler 已进入 Bar/L1/Live shared-kernel checkpoint；应用级常驻任务恢复仍缺失；
- L1 回调仍按 bar close 单次派发，不是 tick 级派发；
- 财务值仍为 `float`；
- 回测历史 funding、maintenance margin 和 liquidation 已完成；ADL、逐仓独立钱包
  与 bracket 历史演化未实现。

## 3. 阶段 A：冻结文档与契约测试

**优先级：最高**

交付：

- 本目录成为策略作者文档入口；
- 给每个 API 标明当前/有限/设计/规划状态；
- 为当前公开 view 和 Provider 增加契约测试；
- 定义兼容和弃用规则；
- 清理旧路线图中已经过时的“缺 Ticket/Fill”等描述。

验收：

- 文档示例与当前签名一致；
- 当前 API 变更必须有测试和迁移说明；
- façade 映射到原生 `ctx` 的关系可追踪。

## 4. 阶段 B：统一 EventLog

**状态：规范运行事件与四后端 checkpoint 分区已完成；跨 driver 持久 EventLog 仍规划中。**

交付：

- append-only `EventLog`；
- market、strategy、risk、order、fill、account、position、system 事件族；
- 当前 `OrderEvent` 和 `FillView` 并行写入 EventLog；
- 稳定 event ID 和同时间戳排序；
- 报告先保持旧输出，同时验证可从事件派生。

验收：

- 相同输入产生确定性事件序列；
- Ticket 能追到所有 order/fill 事件；
- 风险拒绝、取消、过期、UNKNOWN 都有事件；
- 现有报告和测试不回归。

## 5. 阶段 C：`ctx.clock` 与可见性

交付：

- UTC 纳秒事件时间；
- `visible_ts_ns`；
- bar open/close 边界；
- 当前时间单位归一化；
- `include_partial`；
- 数据查询统一受可见边界约束。

验收：

- 秒/毫秒/微秒输入不会混用；
- 未来 bar 无法通过普通 API 读取；
- partial bar 行为有明确测试；
- 回测与实时已完成 bar 决策语义一致。

## 6. 阶段 D：稳定数据 API

交付：

```python
ctx.data.current()
ctx.data.history()
ctx.data.bars()
ctx.data.value()
ctx.data.indicator()
ctx.data.mark()
ctx.data.funding()
```

同时：

- 返回只读 frame/view；
- 明确缺失和 stale；
- timeframe 不再静默忽略；
- 指标缓存包含可见时间；
- façade `history/attribute_history/get_current_data` 代理同一实现。

验收：

- 当前单 symbol 策略无迁移或只有机械迁移；
- 数据缺失不会产生未来填充；
- 当前和 façade 指标/历史值一致。

## 7. 阶段 E：生命周期和策略服务

**当前进度：订单/成交注册回调与一次性 `initialize(ctx)` 已完成；其余待完成。**

交付：

```text
initialize
before_session
on_bar
on_timer
on_order
on_fill
after_session
shutdown
```

同时：

- 当前 `prepare()` 降级为兼容/高级接口；
- 接通 `after_trading_end`；
- 回调异常策略；
- 每个策略独立运行状态；
- 脚本 loader 继续受控导入。

验收：

- `on_fill` 时 account/position 已更新；
- 回调失败不回滚成交事实；
- 旧 `on_bar(ctx)` 策略继续运行。

## 8. 阶段 F：状态、日志和调度

**当前进度：严格 JSON `ctx.state`、`context.g` 代理、UTC
`run_daily/weekly/monthly`、`skip`/`fire_once` misfire 和 Bar checkpoint/resume
已完成；任务/live 持久化与结构化日志待完成。**

交付：

```python
ctx.state
ctx.log
ctx.scheduler
```

同时：

- `context.g` 代理 `ctx.state`；【已完成】
- 全局 `log` 代理 `ctx.log`；
- `run_daily/weekly/monthly` 代理 scheduler；【已完成】
- occurrence cursor、misfire policy 和事件时间调度；【Bar 已完成】
- 受控序列化；【Bar 已完成】
- state schema migration 与 live durable occurrence watermark。【待完成】

验收：

- 回测暂停恢复后不重复执行调度；
- 状态可 checkpoint；
- 日志自动带 run/strategy/event 信息；
- API 密钥和确认短语不进入日志。

## 9. 阶段 G：多 symbol 数据

**当前进度：bar runtime 的多 symbol 数据加载、因果对齐、stale 标记、
`ctx.data.of(symbol)` 和 façade symbol 路由已完成；L1/demo/live 仍待扩展。**

交付：

- universe；【bar/façade 已完成】
- 多 symbol 数据源；【bar 已完成】
- 时间轴对齐；【bar 已完成】
- `ctx.data.of(symbol)`；【bar 已完成】
- façade `history(symbol, ...)` 路由；【已完成】
- 缺 bar 和 stale 处理；【bar 已完成】
- 单 symbol 兼容。【已完成】
- L1/demo/live 多 symbol event/session。【待完成】

验收：

- 不同缺口的 BTC/ETH 数据不会读取未来值；
- 当前不可交易 symbol 会产生明确状态；
- 单 symbol 报告继续可用。

## 10. 阶段 H：组合账户与仓位

**当前进度：共享 Position Ledger/Account Kernel 与 cash/cross/isolated policy 已完成，
one-way/hedge 使用统一 position key；多账户注册表、完整 Spot 产品工作流与原生
`ctx.portfolio/accounts` 仍待完成。**

交付：

```python
ctx.account
ctx.accounts
ctx.portfolio
ctx.positions
```

以及：

- 单账户多 symbol Position registry；【已完成】
- 共享 cross-margin wallet、组合估值和敞口；【已完成】
- façade `context.portfolio`；【已完成】
- AccountRegistry 与原生 `ctx.accounts`；【待完成】
- 原生 `ctx.portfolio`；【待完成】
- `(account_id, symbol, position_side)` 完整主键；【待完成】
- Spot synthetic position；【待完成】
- USD-M hedge mode 双向独立仓位。【待完成】

验收：

- 多账户权益守恒；
- Spot 不出现负库存；
- Futures LONG/SHORT 明细和净仓一致；
- façade `context.portfolio` 使用同一组合投影。

## 11. 阶段 I：实时订单事件和 reconcile

当前已完成的基础能力：

- open orders/order history/trades 主动查询；
- 当前进程内已知订单的 polling reconcile；
- `UNKNOWN -> resolved` 的基础路径；
- trade fill 重建和进程内去重；
- 旧快照防终态回退和异常成交数量审计；
- 不确定提交保持活动状态，避免按确定拒绝盲目重下。

剩余交付：

- user data stream；
- 订单、成交、余额和仓位事件归一化；
- 断线检测、重连和缺口补偿；
- 跨进程订单/成交持久化与恢复；
- 完整订单发现；
- order history/trades 分页或游标追赶；
- client order ID 跨恢复幂等；
- stale/reconciling 状态；
- 风险扩大命令门控。

验收：

- timeout 不会导致盲目重复订单；
- 乱序/重复事件可幂等合并；
- 断连恢复后本地快照与 venue 一致；
- demo 长时间运行通过故障注入。

## 12. 阶段 J：Spot `ctx` 与跨市场能力

交付：

- Spot Data/Account/Order Provider；
- synthetic position；
- quote quantity；
- Spot maker-only 和条件订单能力；
- market capability；
- Spot 与 USD-M 共用上层 view；
- 不支持字段返回明确不适用。

验收：

- 同一基础策略可在 Spot 和 USD-M 明确配置下运行；
- Spot 不暴露虚假保证金/强平语义；
- 上层没有 Binance 或 demo 硬编码。

## 13. 阶段 K：合约账务完整性

**当前进度：funding、bracket、mark-price、maintenance margin、bar 级 liquidation 与
共享 isolated 独立余额 policy 已完成；ADL/force-order、venue income 事实和更精细的
tick 级清算仍待实现。**

交付：

- maintenance margin（已完成 bar 模型）；
- leverage bracket（已完成当前快照与 BTC/ETH fallback）；
- funding event/payment（已完成历史回测）；
- isolated/cross 完整状态；
- liquidation（已完成 bar 内保守模型）；
- mark-price 驱动盯市（已完成 K 线级）；
- ADL/force-order 领域事件预留。

验收：

- 正负资金费测试；
- 高杠杆逆向行情触发清算；
- 回测报告能追踪资金费和清算；
- 关键计算与 demo 快照进行差异验证。

## 14. 阶段 L：tick/depth 与更细撮合

交付：

- tick、book ticker、depth 数据视图；
- 本地 order book；
- tick/depth matcher；
- 与 bar matcher 共用订单状态机；
- 数据版本和回放格式；
- slippage/queue 模型插件。

验收：

- 更换 matcher 不改变策略订单契约；
- EventLog 可重放；
- 插件异常被 guardrail 隔离；
- bar 策略继续走低成本路径。

## 15. 兼容规则

1. `on_bar(ctx)` 保持稳定。
2. `ctx.data/account/positions/orders` 四个核心对象不删除。
3. 新顶层对象以增量方式加入。
4. `OrderIntent` 是当前规范模型，`OrderRequest` 保持兼容别名；不得演化为
   字段或行为不同的第二套请求模型。
5. 当前 snake_case 字段保持兼容。
6. façade 函数可以扩展，但不能绕过原生订单、风险和数据边界。
7. 不支持的能力抛明确错误，不静默降级为不同语义。
8. 破坏性变更必须有版本、弃用期和迁移示例。

## 16. 不应提前做的事

- 把当前 Bar/Live checkpoint 和本地 user-stream cursor 误当成应用任务数据库或
  venue 可回放的完整流恢复；
- 在统一 Clock 前继续扩展独立跨数据源或 partial bar；
- 在 AccountRegistry 前伪造多账户 portfolio；
- 在分页追赶、长时故障演练和人工验收前宣称实时订单状态完整；
- 在 ADL、逐仓独立钱包、tick 级强平等完成前宣称合约回测完全对齐；
- 为了兼容聚宽脚本而实现股票基本面、指数、行业或 A 股交易日历；
- 在策略层加入 Binance 专用分支；
- 让 `ctx.orders.place()` 返回最终成交对象；
- 通过放宽 live 安全门提高“易用性”。

## 17. 文档维护规则

每次实现 `ctx` 能力时：

1. 更新对应专题文档的状态；
2. 更新 [README](./README.md) 兼容矩阵；
3. 加当前可运行示例；
4. 记录与回测/demo/live 的差异；
5. 更新本路线阶段；
6. 增加契约测试；
7. 检查 façade 是否需要同步映射；
8. 不把设计接口写成当前可用。

# L1 实时模拟与交易能力差距路线图

## 1. 文档目的

本文记录 Liang 在 L1 行情、历史回放、实时本地模拟、Demo 交易和 Live
交易之间的当前能力边界，以及后续实施优先级。

本文中的“可用”表示当前代码已经存在可运行路径和自动化测试，不代表 L1
模型能够观察交易所的完整队列或深层盘口。任何 Demo/Live 账户的订单、成交、
余额和仓位真值都必须来自交易所 user stream 和 REST reconcile，本地 matcher
只能用于回测、paper 或 shadow。

截至 2026-07-10，系统的准确定位是：

> 已具备可靠的 L1 行情长期采集、历史 L1 回放和本地观察流动性撮合；尚未形成
> 可以长期无人值守运行的“实时模拟盘 / Demo / Live / Shadow”完整交易闭环。

2026-07-14 增量：标准风险 Gate、Live checkpoint、链式 EventLog、REST startup
reconcile、kill switch、USD-M 私有流健康门/REST gap 屏障、只读/有界写入 Demo soak、
跨进程恢复和受控故障演练已完成。实时 L1 session、私有流生产时长 SLO、shadow 和
完整 Live 闭环仍未完成；下表已更新这些增量。

## 2. 当前已完成的主链

```text
Binance USD-M 公共行情
        |
        v
REST snapshot + public/market WebSocket
        |
        v
sequence 检查 / gap 检测 / 本地接收时间
        |
        v
原子滚动 ZSTD Parquet / manifest / checksum / compaction
        |
        v
数据完整性校验
        |
        v
历史 MarketEvent 回放
        |
        v
L1ObservedLiquidityMatcher
        |
        v
标准回测报告
```

已经完成的关键正确性能力包括：

- Bar 模式共享每个 `(symbol, bar_index)` 的流动性预算；
- 新单和 resting order 使用统一价格/时间优先级；
- 零成交量 Bar 不产生被动限价成交；
- 多张订单不能重复消费同一份 Bar 容量；
- 限价保护不会再被 Broker 人工滑点穿透；
- 条件限价部分成交后保留已触发状态；
- L1 taker 只消费当前可见 BBO 数量，不虚构二档价格；
- L1 maker 只由相反方向的观察成交推进；
- submit/cancel latency 使用纳秒有效时间；
- L1 回放使用整数 tick/lot 处理价格和数量。

L1 采集和历史撮合的具体保证见
[l1-observed-data-and-matching.md](./l1-observed-data-and-matching.md)。

## 3. 当前能力矩阵

| 能力 | 状态 | 当前边界 |
|---|---|---|
| Bar 快速回测 | **当前可用** | 适合参数扫描和策略初筛 |
| L1 长期采集 | **当前可用** | BBO、aggTrade、markPrice、BarClose、sequence、本地接收时间 |
| 深度断档恢复 | **当前可用** | gap 记录、重连、重新 snapshot |
| Parquet 滚动压缩 | **当前可用** | 原子落盘、ZSTD、manifest、SHA-256、小时合并 |
| L1 数据完整性校验 | **当前可用** | 文件、checksum、gap、重复冲突、markPrice heartbeat |
| L1 历史精细回放 | **当前可用** | BBO+Trade、可见容量、queue-ahead、延迟、部分成交 |
| 实时行情本地模拟盘 | **尚未打通** | 采集器会持续写盘，但不会把实时事件直接送入常驻 matcher/session |
| Demo 交易所订单 | **有限可用** | 单 symbol、canonical Gate、REST Bar/reconcile、MARKET/LIMIT；只读和确认短语保护的有界写入 soak 已验收 |
| 实时订单 user stream | **有限可用** | USD-M Demo/Live 已接入 mode-bound listen key、自动重连、订单/成交增量、健康门和 REST gap 屏障；Demo 受控断连已验收，仍缺生产时长 SLO、分页追赶和 venue replay cursor |
| 进程重启后恢复订单 | **有限可用** | checkpoint 保存映射、去重水位、策略、canonical ledger 和本地 user-stream cursor/health；EventLog 水位校验后重连并先 REST reconcile 再解锁 |
| Live 主网安全门 | **当前可用** | 默认关闭、显式确认、订单额和杠杆上限 |
| Live 实盘完整闭环 | **未达到** | checkpoint/EventLog、恢复锁、熔断、kill switch、私有流和 R8 Demo 验收已有；仍缺生产时长 SLO、真实外部网络/限流观测、完整账务事件和人工签署 |
| Live + 本地 Shadow | **未完成** | 尚未并行比较 venue fill 与本地 L1 fill |
| Funding 结算 | **bar 回测可用** | 历史 funding 已进入 cross-margin 账本；L1 和 demo/live 的实际 income 事件尚未接入 |
| Maintenance margin / 强平 | **bar 回测可用** | 当前 bracket、mark-price K 线、bar 内保守强平和费用已实现；L1 与 venue 强平事实事件尚未接入 |
| Cross margin | **bar 回测可用** | 多 symbol 共用 USDT cross-margin 钱包；L1 回放仍使用独立 isolated 近似模型 |
| 多 symbol 组合运行 | **bar 回测可用** | bar runtime、订单、组合账户和报告已支持；L1 replay 与 demo/live session 仍是单 symbol |
| 完整 BarVirtual 模型 | **延后** | pulse、dual path 和完整合成流动性尚未完成 |
| L2 扫多档 | **不支持** | L1 吃完最优档后不会虚构更深档位 |

## 4. 当前不等于实时模拟盘的原因

历史 L1 入口当前接收有限事件集合并完成一次回放：

```python
run_l1_backtest(
    events: Iterable[MarketEvent],
    strategy,
    config,
    symbol=...,
)
```

事件会先排序，然后从头运行到尾。这适合确定性的历史重放，但不是常驻实时
session。采集器和 L1 matcher 当前仍是两个独立运行路径：

```text
实时采集器
  WS -> 校验 -> Parquet

历史撮合器
  Parquet -> MarketEvent[] -> L1 matcher -> report
```

目标实时链路应为：

```text
Public WS
   |
   v
RealtimeMarketEventSource
   |
   +-- BboUpdate -----------+
   +-- TradeTick -----------+--> ExecutionEventLoop
   +-- MarkPriceUpdate -----+          |
   +-- BarClose ------------+          v
                                  L1ObservedMatcher
                                         |
                                         v
                                 SimulatedOrderGateway
```

执行和策略驱动必须分开：

- 每个 `BboUpdate`、`TradeTick`、`MarkPriceUpdate` 立即推进撮合、估值和风控；
- 只有 `BarClose` 调用策略 `on_bar()`；
- 市场事件必须先推进已有订单，策略根据该事件产生的新订单不能追溯成交；
- 行情 gap、depth resync 或关键 stream stale 时禁止扩大本地模拟风险。

## 5. 第一优先级：`RealtimeL1Session`

下一阶段推荐实现一个单 symbol、公共行情、本地模拟成交的常驻 session。

建议范围：

```text
公共实时行情
+ 单 symbol
+ 本地模拟订单
+ MARKET/LIMIT
+ L1ObservedLiquidityMatcher
+ BarClose 驱动策略
+ BBO/Trade 推进撮合
+ markPrice 推进估值
+ stale/gap 风险门
+ EventLog
+ 启停和状态查询
```

建议核心接口：

```python
class RealtimeMarketEventSource(Protocol):
    async def events(self) -> AsyncIterator[MarketEvent]:
        ...


class RealtimeL1Session:
    async def run(self, strategy, *, should_stop=None) -> None:
        ...

    async def stop(self) -> None:
        ...

    def status(self) -> RealtimeSessionStatus:
        ...
```

`RealtimeL1Session` 应复用已经存在的：

- `MarketEvent` 领域类型；
- `L1ObservedLiquidityMatcher`；
- `EventOrderGateway` 的订单生命周期和 latency 语义；
- `RuntimeContext`、`OrdersFacade` 和账户/仓位 Provider；
- Binance USD-M 公共行情 adapter 的解码与 sequence 校验。

不应让策略直接访问 collector、WebSocket 或 Binance SDK。

### 5.1 验收标准

- 同一录制事件流在历史 runner 和 realtime runner 中产生相同确定性结果；
- public/market 任一通道 stale 时，session 明确进入 degraded 状态；
- depth gap 后 matcher 暂停使用未同步 BBO，snapshot 恢复后才继续；
- `BarClose` 只触发一次 `on_bar()`；
- 策略在事件回调中新提交的订单不能成交在同一历史事件之前；
- stop 能够排空 EventLog writer 并完成有界时间退出；
- session 状态可通过本地 API 或 Manager 查看；
- 默认只运行本地 simulated gateway，不发送交易所订单。

## 6. 第二优先级：实时订单 user stream 与 reconcile

当前 `LiveRuntimeSession` 仍通过 REST 定期读取最终快照：

```text
klines
mark price
account
positions
open orders
order history
trades
```

可选 USD-M user stream 会在两次快照之间增量推进订单/成交，并把账户/仓位变化、
乱序和未匹配成交转成强制 REST reconcile。策略时钟仍是 bar pull，REST 仍是初连、
重连和 gap 后的最终同步屏障。

目标链路：

```text
Exchange user stream
    |
    +-- OrderUpdate
    +-- FillUpdate
    +-- AccountUpdate
    +-- PositionUpdate
    |
    v
VenueEventNormalizer
    |
    v
OrderStateMachine / Account / Positions / EventLog
```

必须包含：

- 用户数据流鉴权、续期、连接轮换和自动重连；
- 订单、成交、余额、仓位事件归一化；
- 乱序和重复事件的幂等合并；
- REST timeout 后订单进入 `UNKNOWN`，禁止盲目重发；
- open orders、order history、trades、account、positions 主动查询；
- WS 增量和 REST snapshot 之间的同步屏障；
- 重连期间标记 `stale/reconciling`；
- reconcile 完成前只允许撤单、减仓和平仓；
- client order ID 幂等；
- 进程重启后收编交易所已有活动订单；
- `UNKNOWN -> WORKING/FILLED/CANCELED/REJECTED` 最终解析。

2026-07-14 最小工程路径已覆盖 listen-key 建立/续期/关闭、mode-bound 端点、自动重连、
connecting/reconciling/healthy/stale 健康状态、本地 cursor checkpoint、订单/成交单调合并
和稳定 REST gap 屏障。短时 Binance Demo 只读运行已观察到 `healthy` 和跨进程第二代
连接恢复；后续 5 分钟有界订单 soak 与受控 network/429/418/user-stream 断连演练也已
完成，且最终无持仓、活动单、UNKNOWN 或预算残留。429/418 是 adapter 注入，不冒充
交易所主动返回。账户/仓位事件当前触发完整 REST sync，不直接作为完整账务分录；
分页追赶、venue replay cursor、生产时长 SLO 和真实外部故障观测仍未完成。

### 6.1 验收标准

- 下单请求超时不会造成重复订单；
- 重复、乱序 user event 不会回退终态或重复生成 Fill；
- user stream 断线期间新增风险命令被拒绝；
- 重连后本地 open orders、positions、balances 与 venue 一致；
- 进程重启后能够恢复此前创建的订单和成交映射；
- Demo 环境通过断网、超时、重复帧、乱序帧和进程重启故障注入；
- 本地 L1 matcher 永远不能覆盖 Demo/Live 的交易所账户真值。

## 7. 第三优先级：EventLog、Checkpoint 与恢复

需要把以下事实统一写入 append-only EventLog：

```text
market
strategy
risk
order command
venue acknowledgement
order update
fill
account
position
reconcile
system/reconnect
```

建议稳定排序键至少包含：

```text
event_ts_ns
local_receive_ts_ns
source_sequence
local_sequence
```

至少需要持久化：

- strategy state；
- engine/client order ID sequence；
- client order ID 到 venue order ID 的映射；
- 已处理 trade/event ID 和去重水位；
- 当前订单状态；
- 当前持仓和账户快照版本；
- 最近 market/user event sequence；
- scheduler occurrence ID；
- 当前 stale/reconciling 状态。

推荐恢复顺序：

```text
启动
→ 加载 checkpoint
→ 加载 EventLog watermark
→ 暂停新增风险
→ 查询 venue account / positions / open orders / trades
→ 合并 user stream 增量
→ 恢复订单状态机
→ 验证一致
→ 允许策略继续运行
```

复杂 checkpoint 应在 EventLog 和 reconcile 稳定后接入，不能只序列化一个
内存对象然后假设交易所状态没有变化。

## 8. 第四优先级：补齐 USD-M 合约账务数据与实时事件

bar 回测已经具备历史 funding、当前 leverage bracket、mark-price K 线、
cross-margin maintenance margin 和 bar 级全平模型。这里的后续工作不再是从零
实现这些计算，而是补齐历史版本数据、live/demo 权威事件和尚未支持的保证金
模式。

### 8.1 Funding

bar 回测当前已经记录并结算：

```text
funding_rate
funding_interval
settlement_mark_price
position_notional_at_settlement
funding_payment
```

资金费已经进入 wallet balance、account equity、`totalFunding`、持仓交易归属
和报告，并覆盖多头/空头、正/负 funding、跨多个结算点和结算边界仓位变化。
funding history 支持按请求区间分页、覆盖校验和本地缓存；数据缺失不会静默按
零费率处理。

剩余工作：

- 把 funding cap/floor 和 interval 变化做成 effective-dated 配置；
- 将 demo/live `/income` 和 user stream 的实际入账归一为
  `FundingSettlementEvent`；
- 持久化 venue transaction ID、去重水位和断线追赶游标；
- 用 venue booked amount 对账本地 calculated amount；
- 在 L1 realtime/replay 账本中接入同一资金费事件。

### 8.2 Maintenance margin

当前 bar 回测已经按 leverage bracket 计算：

```text
notional floor
notional cap
maintenance margin rate
cumulative maintenance amount
initial leverage
```

维持保证金使用 `notional * maintMarginRatio - cum`，不会用简单的
`notional / leverage` 替代。当前 bracket 来自 demo 签名 adapter 快照；无凭证
时 BTC/ETH 可使用明确标注来源的内置档位。

剩余工作是把 bracket 和合约规则做成 effective-dated、带原始 payload/hash 的
版本化数据集，并持续与 venue 的 `maintMargin`、风险率和强平价做差异验证。

### 8.3 Liquidation

当前 bar 回测已经具备：

- mark-price driven unrealized PnL；
- 单账户、多 symbol cross-margin balance；
- maintenance margin；
- liquidation fee；
- 清算前取消活动订单；
- 保守的 bar 内触发判断和账户级全部平仓；
- bankruptcy/negative-equity 处理；
- `LIQUIDATION` 事件和报告标记。

当前模型明确不支持：

```text
isolated 独立钱包
部分减仓阶梯
追加保证金
ADL
venue force-order / margin-call 事件
tick 级清算路径
```

报告根据本次配置输出 `fundingModelled` 和 `liquidationModelled`，并记录
funding、mark-price 和 bracket 来源及 fallback。即使两项为 `true`，也只表示
当前 bar 级模型已启用，不表示与交易所逐事件完全对齐。

## 9. 第五优先级：生产风险控制

现有静态检查和 Live fail-closed 安全门需要继续保留，但无人值守运行还需要
动态风险状态机。

### 9.1 数据风险

- public/market/user 任一关键 stream 超时；
- BBO、trade、markPrice 分类型 staleness；
- depth resync 期间禁止基于未同步盘口撮合；
- markPrice 陈旧时禁止依赖 markPrice 的风险决策；
- user stream 断线时只允许减仓；
- 本地和 venue 状态不一致时进入 reconciling。

### 9.2 账户风险

- 单订单和单 symbol 最大名义价值；
- 最大净敞口和总敞口；
- 最大持仓和最大活动订单数；
- 最大杠杆使用率；
- 最低 available balance；
- 最大 maintenance margin ratio；
- 单日最大亏损和最大回撤；
- 异常连续亏损熔断。

### 9.3 执行风险

- 单位时间最大下单/撤单次数；
- 重复订单意图检测；
- `UNKNOWN` 数量和持续时间阈值；
- 下单、ACK、Fill 延迟阈值；
- 成交价偏离 BBO/markPrice 阈值；
- 429、418、超时和服务繁忙退避；
- kill switch；
- 启动后必须先 reconcile，再开放新增风险。

## 10. 交易所规则和数值精度

实时订单必须在发送前经过 symbol 规则和量化：

```text
PRICE_FILTER
LOT_SIZE
MARKET_LOT_SIZE
MIN_NOTIONAL / NOTIONAL
percent-price restrictions
maximum quantity/orders
trigger protection
position-mode constraints
```

推荐下单路径：

```text
OrderIntent
→ 通用语义校验
→ 风险检查
→ InstrumentRules 量化
→ 量化损失审计
→ venue payload
→ adapter
```

L1 matcher 已经使用整数 tick/lot，但 live account/order Provider 仍大量使用
`float`。价格和数量应继续优先使用 tick/lot，费用、余额、funding 和保证金应
逐步迁移为 `Decimal` 或等价定点表示，展示层再转换为字符串或浮点数。

## 11. 多 symbol 和组合账户

当前 bar runtime 已支持多 symbol 数据对齐、订单路由、共享 USDT cross-margin
账户、分 symbol funding、账户级强平、组合投影和报告。时间轴采用各 symbol bar
open 的有序并集；缺 bar 时只暴露最近已关闭 bar 并标记 stale，不读取未来值。

当前仍为单 symbol 的路径是 L1 runtime/replay 和 demo/live session。把这些路径
扩展为多 symbol 仍需要：

- 多 symbol MarketEvent 时间线合并；
- `ctx.data.current(symbol)` 和 `history(symbol)`；
- `(account_id, symbol, position_side)` 仓位主键；
- 组合权益、保证金和风险敞口；
- 不同 symbol 数据缺口和 stale 处理；
- 同时间戳确定性排序；
- 分 symbol market/user stream 健康与恢复游标；
- 单个 symbol 故障时的局部或全局风险策略。

如果近期只运行一个实时 USD-M symbol，此项优先级仍低于 realtime session、
user stream、EventLog 和恢复能力。

## 12. Shadow 模式

目标 shadow 链路：

```text
                   +--> Venue order/fill truth
Strategy command --+
                   +--> Local L1 shadow matcher
```

需要比较：

- 是否成交；
- 首次和完成成交延迟；
- 成交数量和均价偏差；
- Maker/Taker 偏差；
- queue-ahead 模型误差；
- 本地可见容量是否过于乐观；
- cancel 在本地模型和 venue 的生效时间偏差。

Shadow 数据用于校准：

- `visible_queue_multiplier`；
- submit/cancel latency；
- BBO 可见容量使用规则；
- 可选 impact 模型。

本地 shadow 结果只能作为对照，不能修改 Live/Demo 账户真值。

## 13. 长期采集运维增强

采集主链已经可用，但建议增加以下生产指标。

### 13.1 分通道和分事件健康

```text
publicLastEventNs
marketLastEventNs
depthLastEventNs
bookTickerLastEventNs
tradeLastEventNs
markPriceLastEventNs
klineLastEventNs
```

仅有一个总 `lastEventNs` 无法识别 `/public/stream` 卡死但
`/market/stream` 仍持续收到事件的情况。

### 13.2 存储健康

- 每分钟/小时事件数；
- depth resnapshot 和 sequence gap 次数；
- BBO 与 bookTicker 不一致次数；
- writer queue 使用率和写盘耗时；
- part 数量和 compact 失败次数；
- 磁盘剩余空间和日增长量；
- 数据保留策略；
- 低磁盘水位告警或安全停采。

### 13.3 自动质量任务

```text
关闭小时
→ compact
→ checksum
→ validate
→ 生成质量摘要
→ 异常小时标记 quarantined
```

回测默认只使用 `Ready` 数据；使用 degraded/quarantined 数据必须显式配置并
写入报告。

### 13.4 时钟健康

采集器已经记录 `clock_offset_ns` 和 `clock_rtt_ns`。后续应增加配置化阈值和
告警，并将时间质量写入回放报告。例如：

```text
abs(clock_offset) > 100 ms → warning
abs(clock_offset) > 500 ms → unhealthy
RTT 过高                  → 本次 offset 估计降级
```

## 14. 实时订单类型演进

本地 Bar/L1 matcher 已覆盖 MARKET、LIMIT 和 STOP/TAKE_PROFIT 变体，但
`LiveOrderGateway` 当前有意只开放 MARKET/LIMIT。

建议顺序：

```text
MARKET / LIMIT
→ cancel / partial fill / reconnect
→ reduce-only / close-position
→ STOP_MARKET / TAKE_PROFIT_MARKET
→ 条件限价
→ amend / bracket / OCO / trailing stop
```

在 user stream 和 reconcile 稳定前，不应优先扩张复杂订单类型。

## 15. BarVirtual 和 L2 的位置

完整 BarVirtual 后续仍可补：

- `O-H-L-C` / `O-L-H-C` 双路径；
- `LiquidityPulse[]`；
- pulse 共享容量和跨 pulse 多次成交；
- 主动买卖量拆分；
- gap pulse；
- dual-scenario；
- synthetic spread/impact/VWAP；
- queue-ahead 和撤单估算。

但其优先级低于：

```text
RealtimeL1Session
→ user stream/reconcile
→ EventLog/checkpoint
→ 合约数据版本化与 live 账务事件
→ shadow
```

L1 也不等于完整真实盘口。需要模拟大单扫多档、深层排队或档位冲击时，应升级
L2 或显式配置 impact 模型，不能从 L1 最优档推断未知二档。

## 16. 分目标的完成定义

### 16.1 L1 历史回测

当前已经可用。后续重点是：

- 扩大连续历史覆盖；
- 自动 validate/compact；
- queue 和 latency 参数敏感性；
- 保存 aggregate trade 的底层 first/last trade ID 以增强审计；
- 明确标记数据 gap 和模型限制。

### 16.2 实时本地模拟盘

完成定义：

- `RealtimeMarketEventSource`；
- 常驻 `ExecutionEventLoop`；
- L1 matcher 实时推进；
- BarClose 驱动策略；
- simulated gateway；
- stale/gap 风险门；
- EventLog；
- session 启停、状态和故障恢复。

### 16.3 Demo 交易所运行

完成定义：

- user data stream；
- WS + REST reconcile；
- 重启后订单收编；
- exchange rules 量化；
- account/position 实时事件；
- `UNKNOWN` 自动解析；
- 动态风险熔断；
- 长时间 soak test 和故障注入通过。

### 16.4 Live 实盘

完成定义：

- live funding/MMR/liquidation 权威事件和账户风险语义明确；
- EventLog/checkpoint 可恢复；
- kill switch 和告警；
- 数据、订单和用户流健康监控；
- shadow 对照；
- 小额、低杠杆、单 symbol 灰度；
- Demo/Live 差异审计；
- Live 仍保持默认关闭和显式安全门。

## 17. 推荐实施顺序

```text
1. RealtimeL1Session
2. 统一 EventLog 最小版本（Live session 已完成，跨后端仍待统一）
3. Demo user stream + REST reconcile（最小路径已完成，长时故障验收仍待完成）
4. 重启恢复和 checkpoint（Live session 已完成）
5. 动态风险状态机（canonical Gate 已完成）
6. funding/bracket/fee/contract effective-dated 数据
7. live funding、margin-call 和 force-order 账务事件
8. isolated、部分清算和 ADL 领域模型
9. Live/Demo shadow 对照
10. L1/live 多 symbol
11. 完整 BarVirtual 或 L2
```

第一阶段应保持单 symbol、公共行情、本地 simulated，并继续确保默认不会发送
任何交易所订单。Demo 和 Live 的账户事实必须始终留在可替换 exchange-adapter
边界内，上层 runtime 不得硬编码 Binance。

历史 funding、当前 bracket/mark-price、cross-margin bar 强平以及 bar
multi-symbol/portfolio 已属于现有基线，不再列为待从零建设的阶段。

## 18. 当前验证命令

Python 全量回归：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Go 包验证：

```powershell
go test ./cmd/... ./internal/...
```

长期采集常用命令：

```powershell
.\.venv\Scripts\python.exe -m liang l1 status
.\.venv\Scripts\python.exe -m liang l1 inventory
.\.venv\Scripts\python.exe -m liang l1 validate --symbol BTCUSDT
.\.venv\Scripts\python.exe -m liang l1 replay --symbol BTCUSDT
```

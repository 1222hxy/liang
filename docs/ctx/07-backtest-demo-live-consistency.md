# 回测、模拟盘与实盘一致性

## 1. 目标

同一份策略代码应尽量只通过运行配置切换：

```text
backtest
demo
live
```

共享的核心对象：

```text
ctx.data
ctx.account
ctx.positions
ctx.orders
OrderIntent / OrderTicket / OrderView / FillView
```

但“一套接口”不表示三种环境的物理执行完全相同。文档必须把可保证的一致性和
无法保证的差异分开。

## 2. 当前模式边界

| 能力 | backtest | demo | live |
|---|---|---|---|
| `RuntimeContext` | 可用 | USD-M pull session 可用 | USD-M pull session 可构造，受安全门控 |
| 数据 | 固定历史 bars | adapter 轮询已完成 K 线 | adapter 轮询已完成 K 线 |
| 账户/仓位 | 模拟账本 | adapter 快照 | adapter 快照 |
| 下单默认 | 本地撮合 | session 默认 dry-run | 默认关闭且需显式安全配置 |
| 订单状态 | 本地状态机 | 私有流增量 + REST reconcile、checkpoint/EventLog 恢复 | 私有流增量 + REST reconcile、checkpoint/EventLog 恢复；仍受 live 安全门控 |
| Spot `ctx` | 未接通 | 未接通 | 未接通 |
| 多 symbol | bar runtime、订单、共享账户和报告可用；L1 replay 仍单 symbol | pull session 仍单 symbol | pull session 仍单 symbol |
| user stream | 不适用 | USD-M 单 symbol 有限可用；短时只读证据 | USD-M 单 symbol 已接入；生产启用仍受安全门和验收门槛约束 |

当前 live/demo session 的策略时钟仍是 bar-close pull，不是完整的实时行情事件内核。
启用订单或只读 reconcile 时会主动拉取 open orders、订单历史和 trades，更新或收编
查询窗口中的订单并重建、去重 fills；可选私有流加速订单/成交事实，并通过
connecting/stale/reconciling 风险门和稳定 REST gap 屏障收敛。跨进程 checkpoint/
EventLog、首次 reconcile 锁和本地流游标已完成；分页追赶、venue replay cursor 和
完整订单发现仍未完成。

## 3. 运行模式与 adapter

网络访问通过：

```text
ExchangeAdapterRegistry
venue + market + TradingMode
```

解析。上层策略和 runtime 不直接构造 Binance SDK 客户端。

模式：

```text
backtest  禁止创建网络 adapter
demo      默认网络交易模式
live      必须显式启用并通过安全门
```

Binance 是当前首个 adapter，未来其他 venue 应实现相同领域边界。

## 4. live 安全规则

live 默认关闭。当前安全门要求运行环境显式提供：

```text
LIANG_TRADING_MODE=live
LIANG_LIVE_TRADING_ENABLED=true
LIANG_LIVE_CONFIRMATION=<固定确认短语>
LIANG_LIVE_MAX_ORDER_NOTIONAL=<正有限数>
LIANG_LIVE_MAX_LEVERAGE=<正有限数且不超过系统上限>
独立 live API key/secret
```

每次 live 写操作还必须携带确认短语。普通 `confirm=true` 不能解锁实盘。

策略代码不应读取、记录或传递这些密钥和确认配置；安全门属于 runtime 和
adapter。

本文档示例默认只用于 backtest 或 demo，不给出绕过安全门的做法。

## 5. 可以保持一致的语义

### 数据字段

相同字段应表达相同概念：

```text
open/high/low/close/volume
mark_price
funding_rate
event time
bar open/close time
```

adapter 在进入 Provider 前负责字段名、数字类型和时间单位归一化。

### 账户和仓位

策略始终通过 view 读取：

```python
ctx.account.equity
ctx.account.available_balance
ctx.positions.get(...)
```

不得在 demo/live 中突然返回交易所原始字典。

### 订单命令

相同 `OrderIntent` 表达相同业务意图。adapter 负责转换：

```text
统一 order type -> venue 普通订单或条件订单
统一 post_only  -> venue maker-only 语义
统一 client_order_id -> venue 客户端 ID
统一 position_side -> venue 持仓模式字段
```

### Ticket 和状态

三种模式都必须区分：

```text
命令提交
订单接受
订单工作
部分成交
完全成交
撤销
拒绝
过期
结果未知
```

## 6. 无法完全一致的地方

### 成交价格

回测基于历史 bar 和成本模型；demo/live 由 venue 订单簿决定。即使信号相同，
成交价、成交量和时间也可能不同。

### bar 内路径

一根 bar 同时出现 high 和 low 时，回测通常不知道先后顺序。STOP、TP、LIMIT
组合在 bar matcher 中只能使用约定模型，无法等同于逐笔成交。

### 延迟

回测使用可配置 bar latency；实时包含：

- 网络延迟；
- adapter 排队；
- venue 接收延迟；
- 用户数据流延迟；
- 本地 reconcile 延迟。

### 过滤器和精度

回测使用缓存或配置的规则；venue 规则可能变化。实时下单必须以 adapter 最新
能力和过滤器为准。

### 资金费和清算

bar 回测已支持历史 funding、当前 leverage bracket、mark-price K 线、
cross-margin maintenance margin 和 bar 内保守强平；demo/live 仍以 venue
账户事实为准。当前模型不包含 isolated 独立钱包、部分清算、ADL、历史 bracket
演化或 venue force-order 逐事件回放，因此不能宣称已与实时完全对齐。

## 7. 决策时间一致性

当前约定：

```text
回测：第 t 根已完成 bar 决策，第 t+1 根最早成交
实时：只在新完成 bar 上决策，提交后由 venue 处理
```

这保证策略不会在回测里使用未完成 bar 的最终 close，同时在实时中也默认丢弃
最后一根形成中 K 线。

长期 `ctx.clock` 应进一步统一：

```python
ctx.clock.event_ts_ns
ctx.clock.visible_ts_ns
ctx.clock.bar_close_ts_ns
ctx.clock.include_partial
```

## 8. 订单返回一致性

回测 `place()` 可以同步完成本地风险校验并进入 `ACCEPTED`，但策略仍必须按
异步思维编写：

```python
ticket = ctx.orders.place(intent)
if not ticket.accepted:
    handle_local_reject(ticket)
    return

# 不在这里假设 filled
```

`accepted=False` 只代表确定的 `REJECTED`。`accepted=True` 也可能对应
`SUBMITTING` 或 `UNKNOWN`，不能据此推断 venue ACK 或 fill。

这样同一策略迁移到 demo/live 时，不会把 REST ACK 当作成交。

## 9. `UNKNOWN` 与 reconcile

实时请求可能出现：

```text
请求已送达但响应超时
venue 已创建订单但本地断连
取消请求状态未知
用户数据流先后顺序异常
本地快照落后
```

处理原则：

```text
1. 标记 UNKNOWN
2. 停止对同一业务意图盲目重试
3. 使用 client_order_id 查询
4. 拉取 open orders / order status / trades
5. 启用时合并 user stream 事件
6. 解析为确定状态
7. 记录状态变化和 reconcile 审计信息
```

当前实时 gateway 已把提交传输异常或无法确认的响应记录为活动
`UNKNOWN`，并在订单启用的 pull session 中轮询 open orders、订单历史和
trades，按 `client_order_id` / venue order ID 更新已知订单、解析状态并去重
fills。启用私有流时，同一合并器会消费订单/成交增量；未匹配成交会要求完整 REST
reconcile。`UNKNOWN` 会占用活动订单安全集合，避免被当作确定拒绝后盲目重试。

同一 fail-closed 原则也用于：

- venue 提交响应缺少订单 ID；
- 撤单时缺少/无法解析 venue order ID；
- 撤单响应缺少可识别状态；
- 撤单调用超时、断连或抛出其他不确定异常。

reconcile 会优先采用较新的订单行，忽略可能导致终态回退的旧快照；会从
trades 重建并去重 `FillView`。若 venue 累计成交量超过订单原数量，本地
`executed_qty` 会被钳制并产生审计异常事件，原始 fill 记录仍保留以便调查。

当前范围覆盖 checkpoint 恢复订单和 REST 查询窗口内可收编的 venue 订单。尚未完成：

- user data stream 的乱序事件合并、消费游标和 gap 后增量回补；
- 断线检测、重连与 REST gap 同步屏障；
- 查询窗口以外、本地从未记录订单的完整发现；
- order history/trades 分页或游标追赶；当前每次各查询最多 100 条；
- 显式 stale/reconciling 状态。

## 10. 数据和快照陈旧

实时策略必须考虑：

```text
行情最新，但账户快照旧
账户最新，但订单流断开
mark price 更新，position snapshot 未更新
网络恢复后本地事件有缺口
```

长期 `ctx.environment` 和各 view 应暴露：

```python
ctx.environment.connection_state
ctx.environment.reconciling
view.updated_at
view.is_stale
```

默认规则应是：关键订单或账户事实不确定时禁止扩大风险，但允许经过独立规则
验证的风险降低命令。

## 11. 环境能力声明

**状态：已设计**

```python
ctx.environment.mode
ctx.environment.market
ctx.environment.venue
ctx.environment.capabilities
ctx.environment.is_replay
ctx.environment.orders_enabled
ctx.environment.connection_state
ctx.environment.reconciling
```

策略启动时检查必要能力：

```python
required = {"limit_order", "post_only", "funding"}
missing = required - ctx.environment.capabilities
if missing:
    raise RuntimeError(f"missing capabilities: {sorted(missing)}")
```

不要写：

```python
if ctx.environment.venue == "binance":
    ...
```

这会重新把上层绑死到交易所。

## 12. 策略可移植性清单

一份可迁移策略应满足：

- 只通过 `ctx` 或 façade 读取市场与账户；
- 不 import Binance、ccxt、requests、socket 等网络模块；
- 不解析 venue 原始错误文本；
- 不假设 `place()` 等于 fill；
- 不依赖回测 `prepare(all_bars)` 获得未来信息；
- 显式处理指标 warm-up 和缺失值；
- 显式处理活动订单，避免每根 bar 重复下单；
- 使用 `client_order_id` / Ticket 追踪命令；
- 对数据陈旧和 reconcile 状态有保护；
- 在 L1 或未启用强平模型时，不把 `maint_margin=0` 当成无清算风险；
- 在 L1 或未启用 funding 模型时，不把 funding `0.0` 当成真实资金费；
- 不修改 Provider 返回对象；
- 参数和状态可序列化。

## 13. 验证路线

### 契约测试

同一组 Provider fixture 验证：

- 字段名；
- 缺失行为；
- view 序列化；
- OrderIntent 转换；
- 状态归一化。

### 影子比较

同一策略在：

```text
历史回放
demo 只读/干跑
demo 允许订单
```

比较：

- 决策时间；
- 信号；
- 订单 intent；
- 风险拒绝；
- 成交偏差；
- 仓位偏差；
- 账户偏差。

### live 前置验收

在任何 live 运行前至少确认：

- demo reconcile 完整；
- user stream 断线恢复测试通过；
- UNKNOWN 不会重复下单；
- 名义额和杠杆安全限额生效；
- kill switch 和撤单路径经过演练；
- 凭证与日志脱敏；
- 策略明确声明所需 capability。

## 14. 现有数据源覆盖审计

**审计日期：2026-07-10**

### 14.1 结论

当前数据源：

- 足以支持 demo/live 当前账户、仓位、mark price、最近订单和成交的只读展示；
- 足以支持只使用普通 OHLCV 和固定成本参数的基础回测；
- 在具备完整 funding、mark-price K 线和 bracket 输入时，已能支持
  cross-margin bar 级资金费、维持保证金和强平模拟；
- **不足以支持“回测成本和风险在统计上预测 live”的合约账务回测**。

Binance 作为第一个 exchange adapter 的数据来源，可以支撑当前 cross-margin
bar 模型，并为后续 isolated USD-M 模型提供所需原始数据，不要求立即增加第二家
外部数据供应商。当前主要缺口不是 venue 没有接口，而是项目尚未把相关接口变成：

```text
按时间生效
可分页追赶
可持久化
可验证覆盖
可确定性回放
可与 demo/live 账务对账
```

历史账户专属手续费、账户专属 leverage bracket、逐时账户快照等数据通常不能
在事后完整回填。需要从现在开始持续保存快照；快照覆盖之前的回测只能使用显式
配置或近似模型，并在报告中标记数据质量，不能声称精确历史对齐。

### 14.2 能力覆盖矩阵

| 能力 | 当前来源 | 当前状态 | 结论 |
|---|---|---|---|
| 普通 Futures K 线 | `/fapi/v1/klines` | adapter 只读取最近 `limit` 条 | 只够当前窗口，不够任意历史区间 |
| 本地普通历史 K 线 | `data/binance/klines` | 当前下载器使用 Spot archive | 不能作为 USD-M 合约权威行情 |
| 当前 mark price | `/fapi/v1/premiumIndex` | 已归一化 | 足够当前估值 |
| 实时 mark price | Futures mark-price WS | L1 collector 已支持 | 采集能力有，本地只有短时 smoke 数据 |
| 历史 mark-price K 线 | `/fapi/v1/markPriceKlines` | 已接入区间分页、连续性校验与 JSON 缓存 | 引擎可用于 bar 级强平；本地仍缺长期完整覆盖 |
| 历史 funding rate | `/fapi/v1/fundingRate` | 已接入 start/end 分页、缺口覆盖与 JSON 缓存 | 可补请求区间，但本地尚未形成长期连续数据集 |
| 实际 funding 入账 | `/fapi/v1/income` | 可轮询读取 | 未形成统一 FundingSettlementEvent |
| funding interval/cap/floor 调整 | `/fapi/v1/fundingInfo` 已读取 interval | cap/floor 尚未进入策略契约 | 结算周期不再硬编码固定八小时 |
| 当前 leverage bracket | `/fapi/v1/leverageBracket` | 已接入快照缓存；BTC/ETH 可显式降级到内置档位 | 足够当前近似，不够历史精确回测 |
| 历史 leverage bracket | 无版本快照 | 缺失 | 必须从现在开始采集 |
| 当前账户维持保证金 | Account/Position V3 | 已读取 | 可作为 venue 对齐值 |
| 当前 venue 强平价 | Position V3 | 已读取 | 可作为当前对照，不能代替历史强平事件 |
| 实际强平事实 | user/force-order/margin-call 事件 | 未接入 | 缺失 |
| 实际成交手续费 | account trades `commission` | 已归一化 | 可对账已拉取成交，但追赶窗口有限 |
| 当前 maker/taker 费率 | commission-rate endpoint | 未接入 | live/runtime 仍存在硬编码默认值 |
| 历史手续费率 | 无版本快照 | 缺失 | 必须显式配置 fallback 或持续快照 |
| 合约规则 | Futures exchange info | gateway 可读取 | 尚未形成版本化 ContractSpec provider |
| 用户数据流 | Futures user data stream | 未接入 runtime | 只能轮询，不能保证完整事件顺序和及时性 |
| bar 级 maintenance/liquidation | funding + mark-price K 线 + bracket | cross-margin 计算、bar 内保守触发、费用和事件已实现 | 不等于 isolated、部分清算或 venue 逐事件回放 |
| 多 symbol bar 组合 | 多 symbol K 线/funding/mark/bracket | 数据因果对齐、订单、共享账户、组合投影和报告已实现 | L1 replay 与 demo/live session 仍为单 symbol |
| Scheduler 数据 | 内部 event clock/checkpoint | 不依赖 venue | daily/weekly/monthly 已按事件时间运行；Bar checkpoint 保存 occurrence cursor 并支持 `skip`/`fire_once` misfire，仍缺 live 持久化与重启恢复 |

### 14.3 当前本地数据实况

当前 `data/binance/klines/BTCUSDT/1h` 只有 11 个日文件，文件日期在
2026-06-20 至 2026-07-03 之间且存在缺日。更重要的是，当前历史下载器使用：

```python
BINANCE_PUBLIC_DATA_BASE_URL = "https://data.binance.vision/data/spot"
```

因此这些文件是 Spot BTCUSDT K 线，只适合基础信号研究，不能作为 USD-M
合约账务的权威价格数据。

当前 Futures L1 数据主要位于 `data/l1-smoke*`、`data/l1-ws-*` 等验证目录，
集中在 2026-07-10 的短时采集窗口。collector 已能存储：

```text
bbo
trade
mark_price
bar_close
control
```

但现有数据只能证明采集和回放链路可用，不能作为连续历史数据集。其中带
`mark_price` 的 smoke 数据覆盖很短，不能支撑统计回测。

本地目前没有形成以下长期、版本化或账户权威可回放数据集：

```text
长期连续的历史 funding 覆盖
funding interval/config 版本
leverage bracket 版本
账户手续费版本
合约规则版本
demo/live funding income 事件
账户与仓位风险快照历史
强平事件
engine-vs-venue 风险对齐记录
```

### 14.4 Funding 数据缺口

现有 adapter 已经归一化：

```text
fundingRate
fundingTime
markPrice
```

也可以读取 income 中的：

```text
incomeType
income
asset
time
tranId
```

当前 funding history 已支持 `symbol + startTime + endTime + limit` 分页、去重、
覆盖验证和本地缓存；income/trades 仍默认只读取最近有限条数。要支持 live
断线恢复，仍必须增加：

```text
income/trades startTime/endTime
income/trades 自动分页
tranId 去重
live 缺口重抓
原始 payload 和 schema version
live 事件 append-only 持久化
```

回测与 demo/live 最终都应产生同一种事件：

```text
FundingSettlementEvent:
  event_id
  event_ts_ms
  account_id
  venue
  market
  symbol
  position_side
  signed_qty
  funding_rate
  settlement_mark_price
  calculated_amount
  booked_amount
  asset
  venue_transaction_id
  sequence
  source
```

回测以 `calculated_amount` 入账；demo/live 以 venue 的实际 `booked_amount`
为权威值，本地计算值只用于对账。

在 signed quantity 约定为多头正数、空头负数的线性合约中，基础计算为：

```text
funding_wallet_delta
    = -signed_qty * settlement_mark_price * funding_rate
```

当前两条 Futures runner 已共用历史 funding schedule 并结算到账户；配置提供
历史 mark-price K 线时使用 settlement mark，缺失时必须在报告中披露价格
fallback。多 symbol bar runtime 也会按 symbol 分别结算。

### 14.5 维持保证金与 bracket 数据缺口

当前 leverage-bracket normalizer 已保留：

```text
notionalFloor
notionalCap
initialLeverage
maintMarginRatio
cum
notionalCoef
```

这些字段足以实现 Binance 风格的当前风险近似：

```text
notional = abs(qty) * mark_price
maintenance_margin = notional * maint_margin_ratio - cum
```

但当前读取的是调用时的 bracket，没有：

```text
effective_from_ms
observed_at_ms
payload_hash
normalized_version
raw_payload
```

必须增加 bracket 快照任务。建议至少在下列时机读取并比较 payload hash：

- runtime 启动；
- 每日定时；
- 回测数据集构建；
- venue/account 配置变化后；
- demo 风险对齐任务启动前。

内容变化时创建新版本，不能覆盖旧版本。对于最早 bracket 快照之前的区间，
风险报告必须标记：

```text
risk_model_quality = APPROXIMATE
reason = MISSING_HISTORICAL_BRACKET
```

### 14.6 强平数据缺口

当前 position snapshot 已保留：

```text
markPrice
liquidationPrice
initialMargin
maintMargin
isolatedMargin
leverage
marginType
```

这足以把 venue 当前 `maintMargin` 和 `liquidationPrice` 作为对齐基准，但不能
用来回放历史强平。历史强平至少需要：

1. 历史 mark-price OHLC 或更细粒度 mark-price events；
2. 当时生效的 ContractSpec；
3. 当时生效的 leverage bracket；
4. 结算时刻的仓位、钱包和保证金状态；
5. funding、fill、fee 与账户调整事件；
6. 实际强平订单和费用，用于 demo/live 校验。

历史 mark-price K 线当前已经接入：

```text
symbol
interval
startTime
endTime
pagination
JSON 缓存
覆盖验证
连续性校验
```

bar 级回测已经使用 mark high/low 保守判断是否触发强平，并让强平优先于止损。
缺少 mark-price 数据时可显式退化到普通 OHLC，但报告必须标记
ordinary-close fallback，不能静默宣称精确。

实际强平还应进入独立账务事件，而不是直接把仓位数量清零：

```text
LiquidationEvent:
  event_id
  event_ts_ms
  account_id
  symbol
  position_side
  pre_qty
  liquidated_qty
  remaining_qty
  trigger_mark_price
  execution_price
  liquidation_fee
  commission
  realized_pnl
  wallet_delta
  venue_order_id
  venue_trade_id
  source
```

当前第一版 bar 模型已经按账户全局余额和全部共享仓位实现 cross margin。
isolated USD-M 必须增加逐仓独立钱包、追加保证金和逐仓清算状态，不能复用
cross-margin 全钱包公式冒充。

### 14.7 手续费数据缺口

account trades 已包含实际：

```text
commission
commissionAsset
maker
trade ID
order ID
```

所以 demo/live 已发生的成交可以按实际 commission 入账和对账。但是当前没有
接入账户 commission-rate 查询，也没有 effective-dated fee schedule；live
session 和部分回测入口仍使用固定 maker/taker 默认值。

需要增加：

```text
FeeScheduleSnapshot:
  account_id
  venue
  market
  symbol_or_scope
  effective_from_ms
  observed_at_ms
  maker_rate
  taker_rate
  discount_configuration
  source
  version
  raw_payload
```

live/demo 以 fill 中的实际 commission 为权威；费率快照用于预估和校验。无法
回填历史费率时，必须显式配置 fallback 并记录：

```text
fee_quality = CONFIGURED_APPROXIMATION
reason = MISSING_HISTORICAL_FEE_SCHEDULE
```

不得把缺失手续费静默转换为零。

### 14.8 live/demo 权威事件源缺口

当前 live/demo runtime 是 bar-close pull 模型，轮询：

```text
klines
mark price
account
positions
open orders
order history
trades
```

REST 快照仍是私有流初连、重连和 gap 后的最终同步屏障。当前组合足够做有限订单/
成交增量和快照恢复，但不足以成为完整账务事件源：

- 两次轮询之间的 funding、成交和余额变化可能无法精确排序；
- 长时间断线后，最近 100 条窗口可能不足以追平；
- 进程重启已恢复本地订单/成交去重水位和 user-stream 本地 cursor，但没有交易所
  可回放 cursor；
- 强平后可能只看到仓位结果，看不到触发和清算过程；
- 无法保证同一 venue transaction 只入账一次。

目标结构应为：

```text
user data stream 实时事件
        +
REST trades/income/orders/account 定期 reconcile
        +
position/account snapshot 最终状态验证
        |
        v
统一 append-only accounting event log
```

每个事件必须有稳定 ID、交易所时间、本地接收时间和可重放顺序。checkpoint
保存消费游标和已提交事件 ID，恢复后不能重复扣 funding、手续费或重复应用 fill。

### 14.9 时间可见性的数据约束

本阶段内部统一使用毫秒整数：

```text
event_ts_ms
exchange_ts_ms
receive_ts_ms
visible_ts_ms
effective_from_ms
observed_at_ms
```

当前 kline normalizer 把 open time 除以 1000 变成秒，但 `closeTime` 保持
毫秒；L1/runtime 的部分类型又使用纳秒。实现 `visible_ts` 前必须先统一内部
时间契约，adapter 入口负责把秒、微秒、纳秒归一为毫秒。

完整历史 K 线只能安全支持：

```text
include_partial=False
```

如果支持 `include_partial=True`，必须从截至 `visible_ts_ms` 已经到达的
trade/tick/子周期 bar 重新聚合 partial OHLCV，不能读取完整历史 bar 的最终
high、low、close 和 volume。

### 14.10 数据质量等级

每次回测报告必须声明数据质量，建议至少分为：

#### `EXACT_ACCOUNTING`

要求同时具备：

```text
mark-price coverage
funding coverage
effective bracket
effective fee schedule
actual demo fill commission
actual demo funding income
venue parity snapshots
```

#### `VENUE_MODEL_APPROXIMATE`

具备 mark price、funding 和显式配置的 bracket/fee，但没有完整历史账户专属
版本。可以运行，但不得声称历史精确对齐。

#### `PRICE_ONLY`

只有普通 OHLCV 和固定成本参数。只能用于信号研究和初筛，不能用于预测真实
合约清算风险。

当前大部分历史回测属于 `PRICE_ONLY`；当前 demo runtime 接近
`CURRENT_VENUE_SNAPSHOT`，但尚未形成完整事件化账务。

缺失数据必须产生 warning 或 failure，禁止以下静默降级：

```text
缺 funding       -> funding = 0
缺 bracket       -> maintenance margin = 0
缺 mark price    -> 用 last price 冒充且不告警
缺 fee schedule  -> fee = 0
缺 liquidation   -> 永不强平
```

### 14.11 P0 数据建设清单

第一版可长期验证的 USD-M 数据集至少补齐：

1. USD-M Futures 普通 K 线历史下载和分页；
2. mark-price K 线历史下载和分页；
3. funding history 全量分页、去重、覆盖验证；
4. funding interval/cap/floor 配置快照；
5. leverage bracket effective-dated 快照；
6. maker/taker commission-rate effective-dated 快照；
7. Futures ContractSpec 版本化；
8. demo trades 与实际 commission 持久化；
9. demo funding income 持久化；
10. position/account 风险快照持久化；
11. engine 与 venue 的 `maintMargin`、风险率和 `liquidationPrice` diff；
12. 统一账务事件 ID、顺序、checkpoint 和去重。

P0 完成后，可以在当前已实现的 cross-margin bar 引擎上提供质量更高的：

```text
cross-margin linear USD-M
+ historical funding
+ dynamic fees
+ maintenance-margin tiers
+ bar-level estimated liquidation
+ demo parity validation
```

isolated 独立钱包、部分清算、ADL 和 venue force-order 事实事件不属于当前已完成
模型，需要单独建设，不能由 cross-margin 结果推断。

### 14.12 P1 数据建设清单

P1 再补：

1. 将当前 Futures user data stream 扩展到长期运行和完整账务事件；
2. 对断线、重连与 REST 缺口回补做真实长时故障验收；
3. margin-call、force-order 和 liquidation 事实事件；
4. venue 可回放的 user-stream 账务游标（本地 cursor/checkpoint/EventLog 水位已完成）；
5. Cross-margin account-wide risk snapshots；
6. 多资产模式的资产折算配置；
7. fee/bracket/contract-config 变化检测；
8. 更长周期的 engine-vs-venue 误差统计。

### 14.13 当前阶段的准入规则

在 P0 数据建设完成前：

- 允许继续做普通 OHLCV 策略研究；
- 允许使用 demo 当前 position/account snapshot 做只读验证；
- 允许用当前 bracket 运行已披露近似边界的 cross-margin 风险模型；
- 不允许把 funding 缺失默认成零后宣称净收益可预测；
- 不允许用 Spot K 线冒充 USD-M 合约权威行情；
- 不允许用普通 last-price bar 无提示地替代 mark-price 强平判断；
- 不允许把当前 leverage bracket 当成任意历史时点的精确配置；
- 不允许把硬编码 maker/taker 费率描述为账户真实历史费率；
- 不允许在缺少事件对账的情况下宣称 backtest/demo/live 账务一致。

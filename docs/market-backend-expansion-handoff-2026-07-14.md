# Spot / Multi-Symbol Backend Expansion Handoff

状态：**暂停；错误能力广告已冻结，试验性底层形状不可视为已完成功能**

日期：2026-07-14

## 1. 需求背景

目标是把以下三个当前以 USD-M Futures 单品种为主的能力扩展为 Spot/Futures
双市场，并支持同一市场内的多品种组合：

| 后端 | 当前基线 | 目标 |
|---|---|---|
| L1 Replay | Futures，单品种 | Spot/Futures，多品种 |
| Demo Runtime | Futures，单品种 | Spot/Futures，多品种 |
| Live Runtime | Futures，单品种 | Spot/Futures，多品种 |

本轮在深入实现前发现，这不是放宽 `symbol` 参数或复制多个 Session 就能安全完成的
改动。账户、撮合簿、精度、组合风险、事件时钟、私有流、checkpoint 和报告归属必须
先明确所有权。本轮实现已暂停，先留下此接手记录。

## 2. 最高优先级警告

`liang/backtest/engine/runtime/liquidity/runtime.py` 中的
`L1_BACKEND_CAPABILITIES` 曾被试验性改成：

```python
{"multi_symbol": True, "spot": True, "futures": True}
```

但 `run_l1_backtest()` 仍然执行单品种校验，分析层和报告层也仍按单品种 Futures
工作。该声明是**错误的能力广告**。接手整合已将公开声明冻结为：

```python
{"multi_symbol": False, "spot": False, "futures": True}
```

`tests/test_multi_symbol_data.py` 同时锁定这三个值。账户和 Provider 的试验性形状可以
保留为后续 WP0/WP1 的输入，但上层不得据此路由 Spot 或多品种 L1 运行。

完整实现前必须继续遵守以下二选一原则：

1. 在完整实现前恢复保守能力声明；或
2. 先增加后端能力契约测试，使未完成的组合能力保持不可发布状态。

不得仅删除 `run_l1_backtest()` 的单品种异常来宣称完成。这样会让不同品种事件进入
同一个撮合状态、使用同一精度，并可能产生错误成交和错误资金结果。

## 3. 本轮实际修改

本轮只改动了以下两个文件，且没有继续修改 Demo/Live 或 Spot adapter：

- `liang/backtest/engine/runtime/liquidity/account.py`
- `liang/backtest/engine/runtime/liquidity/runtime.py`

### 3.1 L1 账户试验

在 `ObservedFuturesAccount` 上进行了以下试验性扩展：

- 增加 `market_type`，接受 `spot` 或 `futures`。
- Spot 强制 one-way 和 cash 语义。
- 增加 `is_spot`。
- 持仓键从单独的 `BOTH/LONG/SHORT` 改为 `SYMBOL:POSITION_SIDE`。
- `position()` 增加可选 `symbol` 参数，同时尝试保留单品种旧调用。
- `equity()` 和 `exposure()` 开始接受 `{symbol: mark}` 映射。
- Spot 买入尝试扣减成交额和手续费，卖出尝试增加成交额并禁止形成空头。
- Futures 仍保留原有以 wallet balance 加未实现盈亏计算权益的语义。

注意：该文件在本轮开始前已经有未提交的用户修改，例如有限数校验、手续费返佣边界和
Hedge 超量平仓防护。不要用整文件相对 `HEAD` 的 diff 认定哪些内容属于本轮，也不要
回滚这些既有改动。

### 3.2 L1 Runtime 试验

进行了以下不完整扩展：

- `L1EngineConfig` 增加 `market_type` 和 `rules_by_symbol`。
- `EventDataProvider` 可接收 `instrument_type`，但尚未实现组合数据视图。
- `EventAccountProvider` 开始根据账户类型返回 Spot/Futures `AccountType`。
- `EventAccountProvider` 和 `EventPositionProvider` 开始接受多品种 mark 映射。
- `EventPositionProvider` 开始从持仓自身读取 symbol，而不是固定使用主 symbol。
- Spot position view 使用 `synthetic_spot` 和 `cash`。
- `EventOrderGateway` 的 position lookup 开始显式带 symbol，防止同方向持仓串号。
- position config 根据市场返回 `cash` 或 `isolated`。

这些修改只是底层形状调整，不构成可运行的 Spot 或多品种 L1 Replay。

## 4. 当前未完成和已知错误

### 4.1 L1 Replay

以下关键工作均未完成：

- `run_l1_backtest()` 仍只接受一个 `symbol`，并拒绝混合 symbol 的事件集。
- `run_l1_backtest()` 尚未把 `config.market_type` 传入账户和 RuntimeContext。
- `rules_by_symbol` 尚未被消费。
- 每个品种尚无独立 `InstrumentPrecision`、`MatchingState`、matcher、command queue 和
  latency lane。
- `EventDataProvider` 尚未实现 `ctx.data.of(symbol)` 的组合实时视图。
- `OrdersFacade` 尚未连接按 symbol 路由的组合 gateway。
- `_runtime_risk_facts()` 仍会把账户全部持仓标成当前 gateway 的 symbol，并使用单一
  mark。这在多品种下会生成错误风险快照。
- 订单 ID、事件列表、fill 列表和 dispatcher cursor 尚未定义组合聚合顺序。
- 多品种同一时间戳下 `on_bar` 和 scheduler 应执行一次还是每品种一次尚未定约。
- Spot working BUY orders 尚未预占现金；多个并发订单可能各自通过余额检查后总额超支。
- Spot working SELL orders 尚未预占库存；多个卖单可能重复占用同一持仓。
- Spot fill 的资金和持仓更新尚未包装为原子事务，异常路径需要验证不会部分修改余额。
- L1 报告仍硬编码 `marketType=futures` 和单 dataset/symbol。
- 分析 API 仍拒绝 L1 多品种输入。
- 没有新增测试，也没有在这批试验性修改后运行测试。

### 4.2 Demo / Live 多品种

本轮没有修改 `LiveRuntimeSession` 或 `LiveOrderGateway`。它们仍是单品种设计：

- Session 只有一个 `symbol`、一个 `LiveDataProvider` 和一个主策略时钟。
- `LiveOrderGateway` 的订单缓存、配置、风险 controller 和对账逻辑以单 symbol 为中心。
- checkpoint、EventLog payload、保护订单 watchdog 和 UNKNOWN 阈值都需要定义组合语义。
- 当前账户 REST 快照本身可能包含多品种，但 session 风险控制器并不等于组合级所有者。

不能把多个 `LiveRuntimeSession` 简单并排启动作为正式多品种实现。这样会让每个 Session
分别读取同一账户，但各自持有独立风险预算和订单状态，存在账户级限额竞态、重复恢复和
kill switch 不一致。

### 4.3 Spot Demo / Live

本轮没有修改 `SpotExchangeAdapter`。它目前仍是薄边界：

- 有 mode/safety/client/public/response 包装。
- 没有与 Futures adapter 对等的规范化 account/position/order/trade 方法。
- 没有 Spot 私有流规范化和 supervisor 接口。
- 没有 Spot Live Runtime gateway。
- FastAPI Spot 写接口仍直接调用 SDK，Live 开仓被安全门拒绝，并不是完整策略运行路径。

Spot 支持不能仅通过给 Futures DTO 增加 `market_type=spot` 完成。Spot 的现金、库存、
locked balance、quote/base asset、成交结算和无做空约束是不同账户模型。

## 5. 发现的核心设计问题

### 5.1 组合所有权必须唯一

推荐的所有权关系是：

```text
Portfolio Runtime Core
  account ledger
  portfolio risk controller / risk ledger
  global order and event identity
  dispatcher / scheduler / checkpoint
  kill switch

  Symbol Execution Lane [BTCUSDT]
    market-data state
    instrument rules / precision
    matcher or venue adapter routing
    symbol order state

  Symbol Execution Lane [ETHUSDT]
    ...
```

组合 Core 必须是账户权益、现金/保证金预占、账户风险预算、checkpoint 和 kill switch
的唯一写入者。每个品种 Lane 只拥有本品种行情、精度、撮合队列和 venue 路由。

### 5.2 不建议采用“多个单品种 Session 聚合”

该方案实现快，但会产生以下问题：

- 同一账户余额被多个 Session 独立判断和预占。
- 账户级风险上限无法原子裁决。
- 私有流事件需要广播，容易重复消费订单或成交。
- 每个 Session 都可能执行 REST 全量对账并互相覆盖状态。
- checkpoint 无法证明账户、订单和策略状态来自同一水位。
- 任一 Session 的 kill switch 是否阻断其他品种没有权威答案。

只有只读研究工具可以临时采用 child session 聚合；写订单的 Demo/Live 不应采用。

### 5.3 首阶段不应混合 Spot 和 Futures 账户

建议第一阶段支持：

- 一个 Spot 账户内多个 Spot symbol；或
- 一个 USD-M Futures 账户内多个 Futures symbol。

不要在同一 RuntimeContext 中同时混合 Spot 和 Futures。跨账户组合需要更上层的资金池、
风险币种转换和两套私有流水位，应该单独设计。

### 5.4 多品种事件时钟需要显式契约

建议定义：

- `ctx.now` 是全局按 `(local_receive_ts_ns, receive_seq, stable identity)` 排序后的事件时钟。
- `ctx.data.of(symbol)` 保留该 symbol 最近可见状态和 stale/age。
- `on_market_event` 对每个事件调用一次。
- `on_bar` 仅由主 symbol 的 `BarClose` 驱动，或改为显式 `on_bar(ctx, symbol)`；二者必须
  选择一种，不能由排序偶然决定。
- scheduler 使用全局时钟，每个 occurrence 只触发一次。

### 5.5 风险快照必须是组合原子快照

风险 controller 输入必须同时包含：

- 全账户 equity、wallet、available、initial/maintenance margin；
- 全部 symbol 的 position、mark、数据年龄和 instrument rules；
- 全部 active/UNKNOWN orders；
- 现金、保证金、库存和保护订单预占；
- 同一 reconciliation id、event time 和 recovery epoch。

禁止每个 symbol gateway 用局部 mark 构造一个声称 `complete=True` 的账户快照。

## 6. 推荐实施顺序

### WP0：冻结错误能力广告并建立契约测试

- 将未完成能力保持为 unavailable。
- 增加 capability 与实际入口一致性测试。
- 固定首阶段范围为“同一 market/account 下多 symbol”。
- 为 `market_type`、`symbols`、`primary_symbol` 定义公共配置。

验收：能力表、配置校验和执行入口不会互相矛盾。

### WP1：组合 Runtime Core

- 抽出 portfolio account owner。
- 抽出 shared risk controller/ledger。
- 定义全局 order/fill/event ID 和稳定事件排序。
- 定义 per-symbol execution lane 协议。
- 定义组合 checkpoint schema 和恢复 barrier。

验收：用纯内存 fake lanes 证明两个 symbol 不串单、账户预算原子、checkpoint 可确定重放。

### WP2：L1 Replay

- 每个 symbol 独立 precision/matcher/state/queue。
- 组合 data provider 提供 `ctx.data.of(symbol)`。
- Spot 使用现金和库存预占；Futures 使用保证金和 reduce-only 语义。
- 加载多个 dataset partition 并稳定合并事件。
- 报告输出 `symbols/prices/perSymbol/portfolio`，保留主 symbol 兼容字段。

验收：Spot/Futures 各自完成双 symbol replay，结果与拆分单 symbol 基线可解释对齐。

### WP3：Futures Demo / Live 多品种

- 复用组合 Core，不复制 Session。
- 私有流只消费一次，按 normalized event symbol 路由到 lane。
- REST gap reconciliation 生成一个组合原子快照。
- 账户级 kill switch 和 UNKNOWN 阈值覆盖全部 symbols。
- checkpoint/EventLog 升 schema，并提供旧单品种 checkpoint 迁移或明确拒绝。

验收：只读 Demo 长时运行、写启用 Demo 故障演练、进程恢复和多品种并发订单预算测试。

### WP4：Spot Demo / Live

- 扩充 adapter-neutral Spot 读写 DTO。
- 实现 Spot account/balance/open-order/history/trade 规范化。
- 实现 Spot user stream 规范化、listen-key 生命周期和 REST gap barrier。
- 实现 base/quote asset inventory reservation。
- Live 保持显式配置、确认短语、canonical risk approval 和账户级限额门。

验收：只使用 Binance Demo，完成多 symbol 下单/撤单/部分成交/断流/恢复演练；不得访问
mainnet 或真实下单。

### WP5：API、前端、报告和文档

- API 接受 `marketType`、`symbols`、`primarySymbol`。
- 前端展示组合账户和 per-symbol health。
- 报告和任务记录明确 market/account/symbol universe。
- 更新后端能力清单，但只在测试和 Demo 证据完成后标记可用。

## 7. 必须增加的刁钻测试

### 账户与订单

- 两个 Spot BUY 单独都小于余额、合计大于余额，第二个必须被原子拒绝或裁剪。
- 两个 Spot SELL 同时占用同一库存，不得形成负库存。
- BTC 与 ETH 使用不同 tick/lot size，不得交叉量化。
- BTC 市价单不能被 ETH BBO/Trade 事件成交。
- 同一 receive timestamp 的跨品种事件重排后结果保持确定。
- 单品种 reduce-only 不能消耗另一品种持仓。
- 一个品种 UNKNOWN order 必须进入组合风险和恢复 barrier。

### 时钟与数据

- 主品种无事件、次品种持续更新时，`ctx.now` 前进但主品种 stale。
- 两个品种同一 BarClose 时 scheduler occurrence 只能执行一次。
- 策略从 `ctx.data.of("ETHUSDT")` 读到的只能是当前全局水位前已发生的数据。
- 缺 mark、过期 mark 或 collection gap 必须阻断该品种新风险，不能静默使用 0 或旧值。

### 财务与恢复

- Spot 手续费分别以 quote/base asset 收取时的现金和库存守恒。
- Futures 多品种未实现盈亏、margin room 和 account gross limit 同时生效。
- checkpoint 恢复后订单、预占、dispatcher cursor、scheduler cursor 与 EventLog watermark
  完全一致。
- 私有流重复成交、乱序成交、断流后 REST 补洞不得重复记账。
- kill switch 在任一 symbol 触发后阻断全部组合新风险，但允许减仓和撤单。

## 8. 当前验证状态

2026-07-14 接手整合已执行：

```text
L1/多品种相关定向：109 passed
Python 全量：954 passed, 1 skipped
Ruff：passed
```

这些结果证明保守 capability 和现有单品种 Futures 路径未回归，不证明 Spot 或
多品种 L1 Replay 已完成。后续继续修改这两个试验文件时至少运行：

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_liquidity_matching.py -q
.\.venv\Scripts\python.exe -m pytest tests/test_live_ctx.py tests/test_live_user_stream.py -q
```

所有 Python 命令必须使用项目虚拟环境。

## 9. 工作区注意事项

工作区在本轮开始前已有大量未提交或已暂存变更。尤其：

- `liquidity/account.py` 已有其他人的财务防护改动。
- Live EventLog、user stream、soak、风险切换和相关文档/测试属于既有工作。
- 不得用 `git checkout --`、`git reset --hard` 或整文件覆盖来清理本轮试验。
- 使用以下命令审查两个文件相对当前 `HEAD` 的总体差异，但要结合本文件区分来源：

```powershell
git diff HEAD -- liang/backtest/engine/runtime/liquidity/account.py
git diff HEAD -- liang/backtest/engine/runtime/liquidity/runtime.py
```

## 10. 接手者的第一组动作

1. 阅读 `AGENTS.md`、`docs/runtime-boundaries.md`、`docs/system-design/11-multi-symbol-runtime.md`
   和本文件。
2. 不继续扩写当前单 symbol `EventOrderGateway`，先决定 Portfolio Core / Symbol Lane 契约。
3. 【已完成】恢复并冻结错误的 `L1_BACKEND_CAPABILITIES` 声明。
4. 先写组合账户预算、撮合簿隔离和事件时钟测试，再迁移实现。
5. 明确旧 checkpoint/report schema 的兼容策略。
6. L1 通过后再接 Demo/Live；Spot adapter 放在组合所有权稳定之后。

完成这些决策前，不应把当前试验代码接入 API、前端或能力清单。

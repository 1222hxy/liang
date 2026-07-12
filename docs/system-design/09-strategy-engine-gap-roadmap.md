# 09 · 策略引擎功能差距路线：从单标的 Runtime 到事件驱动组合内核

> **历史路线图**：本文基于早期单标的 runtime，多个阶段已经由后续工程交付，
> 不能用正文的“当前”判断 2026-07-12 的实现。当前能力以
> [`runtime-boundaries.md`](../runtime-boundaries.md)、[`ctx/README.md`](../ctx/README.md)
> 和 [`backend-capability-inventory.md`](../backend-capability-inventory.md) 为准。

> **本篇是功能性路线图，不是风控优先级表。** 目标：把 `D:\Downloads\聚宽.md` 中的目标架构，落成 Liang 当前代码库可执行的阶段计划。
>
> 核心判断：项目当前已有 `ctx.*` 与单标的订单状态机雏形，但距离“聚宽式易写 + Binance 加密交易真实语义 + 回测/模拟盘共用”的目标，还缺一个**事件驱动组合策略内核**。
>
> 标签沿用本目录约定：**【现状】** 已实现可依赖；**【目标】** 计划演进方向；**【约束】** 硬规则；**【验收】** 如何自证。

---

## 0. 一句话结论

```
当前：单 symbol K 线循环 + ctx.orders runtime + 单 FuturesAccount
目标：事件驱动内核 + 同步策略 facade + 异步 Binance Spot/Futures demo adapter
```

不要把“聚宽式 API”误认为底座。`initialize`、`handle_data`、`order_target_value`、`history` 只是策略作者看到的 façade；底层必须是事件、时钟、数据可见性、账户/仓位快照、订单 Ticket 和状态机。

---

## 1. 当前状态盘点【现状】

### 1.1 已经做对的方向

| 能力 | 位置 | 现状 |
|---|---|---|
| 统一策略上下文雏形 | `liang/backtest/engine/runtime/` | 已有 `ctx.data`、`ctx.orders`、`ctx.account`、`ctx.positions` |
| 命令式下单接口 | `runtime/context.py`、`runtime/orders.py` | 策略可调用 `ctx.orders.place(OrderIntent)` |
| 订单生命周期 | `runtime/types.py`、`runtime/orders.py` | 已有 `DRAFT/SUBMITTING/ACCEPTED/WORKING/FILLED/CANCELED/REJECTED/UNKNOWN` |
| 合约单标的雏形 | `engine/futures/` | 支持 signed position、LONG/SHORT、杠杆、逐仓基础账务 |
| 报告接入 | `backtest/analysis.py` | 已能输出 futures 字段和 `orderLifecycle` 审计流 |

### 1.2 当前核心限制

- **单标的假设重**：`analysis.py`、API、前端 wizard、报告 ID、数据加载都围绕单 `symbol`。
- **K 线 for-loop 仍是内核**：runner 按 bar 循环推进，不是统一事件调度器。
- **数据接口较窄**：只有单 symbol K 线、可见窗口和少量指标，没有 ticks/depth/mark/funding/多 timeframe panel。
- **账户模型较窄**：只有单 `FuturesAccount` + 单仓位；没有 `portfolio/accounts/positions` 注册表。
- **订单领域模型不完整**：当前是 `OrderIntent` + `OrderView`，缺 `OrderRequest`、`OrderTicket`、`FillView`、三层 ID 和交易所事件归一化。
- **Binance adapter 未接 runtime**：现有 runtime 只跑回测，未接 Spot Demo/Testnet 或 USD-M Futures Testnet 的 REST/WS/user data stream。

---

## 2. 目标架构【目标】

### 2.1 三层结构

```
┌──────────────────────────────────────────────────────────┐
│ 策略 facade：同步写法                                    │
│ initialize / handle_data / on_bar / on_order / history   │
│ order_target_value / ctx.orders.place / ctx.account      │
└──────────────────────────┬───────────────────────────────┘
                           │
┌──────────────────────────▼───────────────────────────────┐
│ 事件驱动核心：唯一事实源                                  │
│ clock / event log / data view / matching / ledger         │
│ order state machine / account snapshots / position views  │
└──────────────────────────┬───────────────────────────────┘
                           │
┌──────────────────────────▼───────────────────────────────┐
│ 环境适配层                                                │
│ Backtest replay / Spot Demo-Testnet / USD-M Futures Testnet│
│ REST / WebSocket / user data stream / reconciliation      │
└──────────────────────────────────────────────────────────┘
```

### 2.2 策略作者体验

第一层应保留聚宽/RQAlpha 这类平台的易写性，但语义限定为 Binance 加密资产：

```python
def initialize(context):
    context.g.fast = 20
    context.g.slow = 60
    set_universe(["BTCUSDT", "ETHUSDT"])
    run_daily(rebalance, time="00:00")

def rebalance(context):
    btc = history("BTCUSDT", count=120, field="close")
    eth = history("ETHUSDT", count=120, field="close")
    if btc[-1] > sum(btc[-20:]) / 20:
        order_target_value("BTCUSDT", context.portfolio.total_value * 0.5)
    else:
        order_target_value("BTCUSDT", 0)
```

**【约束】** 这是 façade，不是底层状态真相。`order_target_value` 只能生成交易意图/订单命令；最终订单状态必须来自订单事件流。

---

## 3. 功能差距矩阵

| 维度 | 当前 | 目标 | 差距判断 |
|---|---|---|---|
| 运行模型 | K 线循环调用策略 | 事件驱动调度器 | 缺统一 `Event`、事件队列、append-only event log |
| 策略接口 | `decide(ctx)` / `on_bar(ctx)` | 同步 façade + 事件回调 | 缺 `initialize`、`handle_data`、`on_order`、`on_trade`、调度函数 |
| 时间语义 | `index` / `now` | `ctx.clock.visible_ts` | 缺可见边界、partial bar 策略、UTC 高精度时间 |
| 数据平面 | 单 symbol K 线 | 多 symbol、多 timeframe、tick/depth/mark/funding | 缺 panel、重采样、数据版本、订单簿视图 |
| 账户 | 单 FuturesAccount | portfolio + accounts registry | 缺 spot/futures 分账户、多资产余额、组合权益 |
| 仓位 | 单 symbol signed position | `(account_id, symbol, position_side)` | 缺多 symbol、多账户、spot synthetic position |
| 订单 | `OrderIntent` | `OrderRequest + OrderTicket + FillView` | 缺 Ticket、三层 ID、fills、estimate、modify、触发单族 |
| 撮合 | MARKET/LIMIT 简化 | 按订单类型和数据粒度分层 | 缺 STOP/TP/TRAILING、部分成交、tick/depth 队列 |
| Binance 适配 | API/gateway 分散存在 | runtime 接 REST/WS/user stream | 缺能力声明、重连、对账、事件归一化 |
| 报告 | 单 symbol report | portfolio report | 缺 universe、positionsBySymbol、exposureBySymbol |

---

## 4. 关键领域模型【目标】

### 4.1 统一事件

最小事件族：

| 事件族 | 示例 | 用途 |
|---|---|---|
| market | `MarketBarEvent`、`TradeEvent`、`DepthEvent`、`MarkPriceEvent` | 驱动数据视图和策略触发 |
| strategy | `StrategyStarted`、`SignalComputed`、`ScheduledCallbackFired` | 审计策略决策 |
| order | `OrderSubmitted`、`OrderAcked`、`OrderRejected`、`OrderFilled`、`OrderCanceled`、`OrderUnknown` | 唯一订单事实 |
| account | `BalanceUpdated`、`MarginUpdated`、`FundingPaid` | 更新资金快照 |
| position | `PositionOpened`、`PositionChanged`、`PositionClosed`、`Liquidated` | 更新仓位快照 |
| system | `Disconnected`、`Reconnected`、`Reconciled` | 模拟盘恢复与审计 |

**【约束】** 回测和模拟盘都必须产出同一种领域事件。回测撮合器只是事件来源之一，不能有一套专用报告捷径绕过事件。

### 4.2 Clock 与可见性

新增 `ctx.clock`：

| 字段 | 说明 |
|---|---|
| `event_ts_ns` | 当前事件 UTC 纳秒时间 |
| `visible_ts_ns` | 策略当前允许读取的数据上界 |
| `bar_open_ts_ns` / `bar_close_ts_ns` | 当前 bar 分箱边界 |
| `timezone` | 展示/分箱配置，默认 `UTC` |
| `include_partial` | 当前策略是否允许看未完成 bar |

**【约束】**

- `history(..., end=None)` 默认截断到 `visible_ts_ns`。
- `indicator(...)` 缓存键必须包含 `visible_ts_ns` 和 `include_partial`。
- 正式回测默认禁用未来数据 peek；调试接口必须显式命名为 `peek`。

### 4.3 数据视图

目标接口：

```python
ctx.data.current(symbol)
ctx.data.history(symbol, timeframe, count=None, start=None, end=None, fields=None, include_partial=False)
ctx.data.bars(symbols, timeframe, window, align="right")
ctx.data.ticks(symbol, count=None, since=None)
ctx.data.depth(symbol, levels=20, local_book=True)
ctx.data.mark(symbol)
ctx.data.funding(symbol, count=100)
ctx.data.indicator(name, symbol, timeframe, **params)
ctx.data.resample(source_tf, target_tf, agg=None)
```

第一版实现优先级：

1. `current/history/bars/indicator`
2. `mark/funding`
3. `ticks/depth/resample`

### 4.4 账户与仓位

目标关系：

```text
Portfolio
  ├─ accounts["spot_main"]      # spot cash/inventory ledger
  ├─ accounts["um_main"]        # USD-M futures margin ledger
  └─ positions[(account_id, symbol, position_side)]
```

策略可读：

```python
ctx.portfolio.total_value
ctx.account.available
ctx.accounts["um_main"].margin_summary
ctx.positions.net("BTCUSDT")
ctx.positions.by_symbol("ETHUSDT")
```

**【约束】**

- Spot 仓位由资产余额推导为 synthetic position，不伪造成交易所原生仓位。
- Futures 仓位必须保留 `position_side`、`margin_mode`、`leverage`、`mark_price`、`liquidation_price` 等维度。
- 组合账户默认使用本地回测或 demo；live 必须经过统一 adapter 安全门。

### 4.5 订单领域模型

目标对象：

| 对象 | 作用 |
|---|---|
| `OrderRequest` | 策略/高级函数生成的统一订单命令 |
| `OrderTicket` | 提交后立即返回的跟踪票据，不代表最终成交 |
| `OrderView` | 当前已知订单快照 |
| `FillView` | 成交明细 |
| `OrderEvent` | 生命周期事实 |

必须区分三类 ID：

| ID | 来源 | 用途 |
|---|---|---|
| `engine_order_id` | 引擎生成 | 内部唯一主键，事件日志和恢复使用 |
| `client_order_id` | 引擎生成并发给交易所 | 幂等提交、交易所查询/撤单 |
| `venue_order_id` | 交易所返回 | 对账、诊断 |

---

## 5. 聚宽式 façade 边界【目标】

### 5.1 第一版提供

```python
initialize(context)
handle_data(context, data)
before_trading_start(context)
after_trading_end(context)
run_daily(func, time="00:00")
run_weekly(func, weekday=1, time="00:00")
run_monthly(func, day=1, time="00:00")
set_universe(symbols)
history(symbol, count, field, timeframe=None)
attribute_history(symbol, count, fields, timeframe=None)
get_price(symbols, start_date=None, end_date=None, fields=None, timeframe=None)
get_current_data()
order(symbol, amount)
order_value(symbol, value)
order_target(symbol, amount)
order_target_value(symbol, value)
order_percent(symbol, percent)
order_target_percent(symbol, percent)
```

### 5.2 第一版不提供

- 股票基本面：`get_fundamentals`
- 行业/指数成分
- A 股交易日历语义
- 主网实盘订单
- 聚宽脚本零修改兼容保证

**【约束】** 如果用户策略调用未实现的股票语义接口，必须抛出清晰错误，例如 `NotImplementedError("get_fundamentals is not available in Binance crypto runtime")`。

---

## 6. 分阶段路线图

### 阶段 1：事件模型与 Event Log【目标】

交付：

- 新增统一 `Event` 类型族。
- 新增 append-only `EventLog`。
- 回测 runner 能把 bar、策略信号、订单状态、成交、账户/仓位变化写入 event log。
- 现有报告仍由旧路径输出，event log 先并行存在。

验收：

- 同一组 bars + strategy + seed 生成逐字节稳定的 event log。
- `UNKNOWN`、reject、fill、cancel 都能在 event log 中追踪。
- 现有 `tests/test_runtime_engine.py` 继续通过。

### 阶段 2：Clock 与可见性数据 API【目标】

交付：

- 新增 `ctx.clock`。
- `ctx.data.history(...)`、`ctx.data.bars(...)` 受 `visible_ts` 约束。
- 当前 bar 是否可见由配置控制，不再靠隐式约定。

验收：

- 构造未来函数测试：策略请求未来 bar 必须拿不到。
- `include_partial=False` 不暴露未完成 bar final close。
- 指标缓存不会跨 `visible_ts` 污染。

### 阶段 3：多 Symbol 数据对齐【目标】

交付：

- `universe` / `symbols[]` 数据加载。
- 多 symbol bar 时间轴对齐。
- `ctx.data.current(symbol)` 和 `ctx.data.bars(symbols, ...)`。

验收：

- BTCUSDT/ETHUSDT 不同缺口数据能对齐。
- 缺 bar 的 symbol 在该时点不可交易，并产生 warning。
- 单 symbol 旧报告零回归。

### 阶段 4：组合账户与多仓位【目标】

交付：

- `Portfolio`、`AccountRegistry`、`PositionRegistry`。
- `positions[(account_id, symbol, position_side)]`。
- spot synthetic position 和 futures signed position 并存。

验收：

- 多 symbol trades 汇总后组合权益正确。
- `ctx.positions.net(symbol)` 与逐仓位明细一致。
- spot 不允许负库存；futures 允许 long/short。

### 阶段 5：订单模型升级【目标】

交付：

- `OrderRequest`、`OrderTicket`、`FillView`。
- `engine_order_id/client_order_id/venue_order_id` 三层 ID。
- `ctx.orders.fills(...)`、`ctx.orders.estimate(...)`。
- 高级函数 `order_target_value` 等全部归一化到 `OrderRequest`。

验收：

- 策略下单立即得到 Ticket，但最终状态来自事件。
- MARKET/LIMIT/post-only 行为与当前 runtime 保持兼容。
- 订单审计能从 Ticket 追到每个 fill。

### 阶段 6：事件化 K 线撮合器【目标】

交付：

- K 线回测撮合器消费 market events，产出 order/fill/account/position events。
- 支持 MARKET、LIMIT、POST_ONLY。
- 预留 STOP/TP/TRAILING 触发单。

验收：

- 当前 `runtime-ema-cross` 可迁移到事件撮合路径。
- 报告中的 orders/trades/orderLifecycle 可由 event log 派生。
- 旧 runner 在迁移完成前保留作为回归基线。

### 阶段 7：聚宽式 Python 文件策略【目标】

交付：

- 策略 `.py` 文件加载器。
- 注入 `initialize/handle_data/run_daily/history/order_target_value` façade。
- `context.g` 跨 bar 保存用户状态。

验收：

- 一个双 symbol 轮动策略能以 Python 文件运行。
- `initialize` 只调用一次，`handle_data` 按 bar 调用，`run_daily` 每日只触发一次。
- 调用未实现股票接口时错误清晰。

### 阶段 8：Exchange Adapter 与运行模式【目标】

交付：

- 按 venue/market 注册的 Spot 与 USD-M Futures adapter。
- backtest/demo/live 模式切换；demo 默认，backtest 禁止网络访问。
- live 独立凭证、显式 enable、逐次确认和名义额/杠杆限额。
- REST/WS/user data stream 归一化到同一事件模型。
- 断连恢复：重连、重订阅、查开放订单、查账户/仓位、补事件、恢复调度。

验收：

- 同一策略代码可跑回测、demo 和显式启用的 live。
- REST timeout 后订单进入 `UNKNOWN`，后续通过 user stream 或查询 reconcile。
- 上层不硬编码 Binance、demo 或 live endpoint。

---

## 7. 报告与 UI 演进【目标】

组合报告只增不改：

```jsonc
{
  "source": {
    "universe": ["BTCUSDT", "ETHUSDT"]
  },
  "portfolio": {
    "totalValue": 10000.0,
    "cash": 5000.0,
    "accounts": {}
  },
  "positionsBySymbol": {
    "BTCUSDT": [],
    "ETHUSDT": []
  },
  "series": {
    "equity": [],
    "exposureBySymbol": {}
  },
  "orders": [
    {"engineOrderId": "...", "clientOrderId": "...", "symbol": "BTCUSDT"}
  ],
  "trades": [
    {"symbol": "BTCUSDT", "direction": "LONG"}
  ],
  "eventLogRef": "reports/events/..."
}
```

**【约束】**

- 现有 `BacktestAnalysisReport` 字段不改名、不删除。
- 单 symbol 报告继续可被当前 UI 打开。
- 组合字段作为增量块出现，前端逐步支持。

---

## 8. 绝对红线【约束】

- Binance 是首个 adapter，不是上层运行时的固定依赖。
- live 默认关闭；没有显式模式、确认短语、安全限额和独立凭证时禁止主网下单。
- 不实现股票基本面/行业/指数语义。
- 策略不能 import Binance SDK；只能通过 `ctx` 和 façade API。
- 订单最终状态只能来自事件流或对账结果，不能把 REST 返回当成最终事实。
- 数据 API 必须保护未来函数；不能为了方便策略写法牺牲可见性边界。

---

## 9. 给后续 Agent 的执行提醒

如果用户说“按聚宽做策略引擎功能”，不要直接去补 funding/强平，也不要只加 `order_target_value` 语法糖。先判断任务落在哪个阶段：

1. 事件模型/Event Log
2. Clock/可见性
3. 多 symbol 数据
4. 组合账户/仓位
5. 订单 Ticket 模型
6. 事件化撮合
7. Python 文件策略 façade
8. Exchange adapter registry 与运行模式

每阶段必须保持现有单标的回测测试绿色。新增能力优先走增量路径，不直接删除当前 `run_runtime_backtest` 或 `run_futures_backtest`。

---

## 10. 相关文档

- [02-backtest](./02-backtest.md)：现有 `BacktestAnalysisReport` schema 和回测链路。
- [07-futures-strategy-framework](./07-futures-strategy-framework.md)：单标的合约策略框架与进度表。
- [08-backtest-validation-suite](./08-backtest-validation-suite.md)：回测验证套件，属于引擎外层可信度，不是本篇的事件内核。
- `docs/strategy-engine-implementation-plan.md`：早期 `ctx.*` runtime 实施计划，已完成阶段 0-2。
- `D:\Downloads\聚宽.md`：本篇的外部参考报告，重点是“事件驱动内核 + 同步策略接口 + 异步交易适配层”。

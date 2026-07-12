# 币安模拟盘策略引擎的上下文与接口规范分析与设计报告

> **研究原稿，不是当前契约**：引用和建议保留用于设计追溯。当前可调用接口见
> [`ctx/README.md`](./ctx/README.md)，执行所有权见
> [`runtime-boundaries.md`](./runtime-boundaries.md)。

建议采用“统一策略上下文 + 环境适配器 + 事件驱动内核”方案：对现货与合约、回测与实盘暴露同一套 `ctx.*` 契约，差异沉入 Binance 适配层与回测兼容层，以控制复杂度并降低后续扩展成本。 citeturn17view0turn9search0turn29view0turn29view1

## 执行摘要

从产品与研发双视角看，这个策略引擎最核心的设计目标不是“把 Binance API 直接包一层”，而是把 Binance 的现货、USDⓈ-M 合约、模拟环境、实盘环境，以及回测场景中“不同但相似”的能力，统一抽象为同一套策略运行时接口。币安官方文档已经明确给出：现货存在 Spot Testnet 与 Spot Demo Mode 两类测试环境，二者在市场数据逼真度、功能同步性和数据重置策略上并不相同；USDⓈ-M Futures 则提供 testnet 基础环境，并且其 WebSocket、用户数据流、条件单能力在近几个版本中有过重要调整。工程上如果不做标准化上下文，策略代码很容易被环境差异绑死。 citeturn17view0turn17view1turn9search0turn26view0

因此，本报告建议采用四层结构：`策略 SDK 层`、`统一上下文层`、`执行与风控层`、`Binance/Backtest 适配层`。其中，策略只读写 `ctx.data / ctx.orders / ctx.account / ctx.positions` 等受控对象；真实 Binance 接口细节，如 Spot 的 `executionReport`、Futures 的 `ORDER_TRADE_UPDATE`、`ACCOUNT_UPDATE`、`positionRisk`、`algoOrder` 等，全部在适配层被归一化。这样可以保证同一份策略在“实时模拟盘”“实时实盘”“历史回放”之间切换时，主要只更换运行配置而非重写逻辑。 citeturn31view2turn13search2turn10search8turn24view0

## 目标与约束

### 需求边界

本项目的明确目标包括：接入币安模拟盘 API；同时支持现货与合约；保证回测与实盘的上下文和事件模型兼容；提供清晰的上下文数据模型与接口契约；覆盖下单与订单生命周期；覆盖行情、指标、风控、日志、监控、审计。币安官方资料表明，现货可通过 Spot Testnet 与 Spot Demo Mode 进行 API 测试，而 USDⓈ-M Futures 官方提供 testnet REST 与 WebSocket 基础地址；因此“模拟盘”不应在实现上被简化为单一后端，而应被建模为多环境能力矩阵。 citeturn17view0turn17view1turn9search0turn9search10

### 约束清单

| 约束项 | 当前需求状态 | 设计解释 |
|---|---|---|
| 币安模拟盘 API | 明确要求 | 需支持 Spot Demo/Testnet 与 USDⓈ-M Futures Testnet/Demo 差异化配置 |
| 合约与现货均支持 | 明确要求 | 采用统一 `instrumentType` 与标准化订单/仓位视图 |
| 回测与实盘兼容 | 明确要求 | 同一 `ctx` 契约；事件驱动；适配器切换 |
| 低延迟要求 | 无特定约束 | 建议以 WebSocket 优先、REST 补偿、内存窗口缓存实现 |
| 可扩展性要求 | 无特定约束 | 建议插件化适配器、事件总线、分层存储 |
| 容错性要求 | 无特定约束 | 建议引入未知状态补偿查询、幂等键、重放审计轨迹 |

上表中后三项之所以标注“无特定约束”，是因为用户需求没有给出明确 SLA/SLO，例如撮合后到策略可见的最大延迟、吞吐上限、可用性要求或恢复时间目标；因此报告会提供“建议目标”，但不会把它们当成既定约束。 citeturn28view0turn28view1

### Binance 环境差异带来的设计约束

现货侧，Spot Testnet 的数据会周期性重置，且价格与订单簿独立于正式交易所；Spot Demo Mode 则强调“类似真实”的市场数据，并说明其功能与正式交易所保持同步，但并不保证策略在实盘有效。合约侧，USDⓈ-M Futures testnet 提供独立 REST 与 WebSocket 基础地址；其 WebSocket API 连接有效期为 24 小时，并要求按协议回 `pong`。这意味着策略引擎必须把“环境特性”“会话生命周期”“数据可靠性等级”内建到运行时元数据中，而不是假设所有测试环境都等价。 citeturn17view0turn17view1turn9search0turn29view1turn29view0

### 建议的工程目标

尽管需求未指定非功能指标，仍建议在项目立项时补充以下工程目标：  
其一，行情从交易所可见到策略上下文更新的内部处理延迟建议控制在单进程内毫秒级；  
其二，订单状态采用“WebSocket 主、REST 补偿”的一致性策略；  
其三，所有交易请求必须具备幂等主键和审计流水；  
其四，策略引擎内部数值统一用十进制字符串或高精度小数类型，避免浮点误差。Binance 官方文档中，Spot 与 Futures 的价格、数量、余额等字段大多以字符串表达，Futures WebSocket API 还明确要求 `DECIMAL` 参数为 JSON 字符串。 citeturn29view1turn12view0turn15view0turn11view1

## 总体架构

建议把系统拆成“策略运行时 + 适配器 + 事件存储”的三大主干。策略代码不得直接调用 Binance SDK，而是只能访问 `ctx.*`。这样做的价值在于：Spot/Futures 的交易参数、事件名、错误码、测试地址、用户数据流续期、条件单接口迁移等变化，都被隔离在 adapter 内部。尤其是 Futures 条件单在 2025 年底迁移到 Algo Service 后，`STOP_MARKET / TAKE_PROFIT_MARKET / STOP / TAKE_PROFIT / TRAILING_STOP_MARKET` 不再适合继续被当成普通 `/fapi/v1/order` 的简单变体，适配层必须显式分流到 `algoOrder` 系列接口。 citeturn26view0turn24view0turn27view0

```mermaid
flowchart LR
    S[Strategy Script]
    C[Unified Strategy Context]
    R[Risk Engine]
    E[Execution Engine]
    M[Market Data Engine]
    B[Backtest Adapter]
    A1[Binance Spot Adapter]
    A2[Binance Futures Adapter]
    ES[Event Store]
    CA[Cache and Window Store]
    OB[Order Book Service]

    S --> C
    C --> R
    C --> E
    C --> M

    E --> A1
    E --> A2
    M --> A1
    M --> A2

    M --> OB
    M --> CA
    E --> ES
    M --> ES
    R --> ES

    C --> B
    B --> ES
    B --> CA
```

上图对应的运行原则是：市场数据先进入 `Market Data Engine`，由它维护缓存窗口、本地订单簿与指标输入；策略通过 `ctx.data` 读取；下单时先经过 `Risk Engine` 做额度、杠杆、模式、仓位、保证金和规则检查，再交给 `Execution Engine`；真实环境由 Binance 适配器实现，回测环境由 Backtest Adapter 回放相同事件类型。Binance 官方文档也明确建议，在获取订单、仓位等高时效账户状态时优先依赖用户数据流而非高频 REST 轮询。 citeturn7search3turn31view2turn28view1

```mermaid
sequenceDiagram
    participant Strategy as Strategy
    participant Ctx as ctx.orders
    participant Risk as Risk Engine
    participant Exec as Execution Engine
    participant Binance as Binance Adapter
    participant UDS as User Data Stream

    Strategy->>Ctx: place(intent)
    Ctx->>Risk: validate(intent, account, positions, rules)
    Risk-->>Ctx: approved / rejected
    Ctx->>Exec: submit(normalizedOrder)
    Exec->>Binance: REST / WS API order request
    Binance-->>Exec: ACK / RESULT / error
    Binance-->>UDS: executionReport / ORDER_TRADE_UPDATE
    UDS-->>Exec: normalized order event
    Exec-->>Strategy: onOrder / ctx.orders.get()
```

对于上线版本，我建议采用“一主两辅”的接口路径：  
主路径是 Binance WebSocket 数据流和用户数据流；  
第一辅路径是 REST 查询用于快照、历史数据和未知状态补偿；  
第二辅路径是 WebSocket API/FIX 作为后续低延迟增强选项。官方说明中，Spot WebSocket API 与 USDⓈ-M Futures WebSocket API 均有 24 小时连接寿命；Spot WebSocket API 默认 20 秒 ping，Futures WebSocket API 每 3 分钟 ping；这要求引擎必须具备连接轮换与心跳管理。 citeturn29view0turn29view1turn6search12

## 上下文数据模型与接口契约

### 统一建模原则

统一建模时，最重要的不是“完全复制 Binance 字段”，而是“让策略稳定”。本报告建议采用如下原则：

一是**金额、价格、数量统一使用 `DecimalString`**，因为 Binance Spot/Futures 响应中大量价格数量字段本就是字符串，且 Futures WebSocket API 明确要求 `DECIMAL` 参数使用 JSON 字符串。 citeturn29view1turn19view2turn15view0

二是**时间统一使用毫秒 UTC 的 `number`**，并保留 `eventTime` 与 `exchangeTime` 两类时间；Spot 与 Futures 文档都强调时间字段默认毫秒，Spot 还支持微秒接收方式。 citeturn29view0turn28view0

三是**上下文字段优先面向策略语义，而非交易所原词**。例如 `ctx.positions` 对 Futures 是交易所原生仓位，对 Spot 则建议生成“合成库存仓位视图”，这样策略可以用统一方式处理“是否持有、持有多少、均价多少、未实现盈亏多少”。这属于引擎层设计，不是 Binance 原生接口字段。  

### 核心类型定义

```ts
type DecimalString = string;   // 例如 "0.12345"
type UnixMs = number;
type Venue = "binance";
type Env = "spot_testnet" | "spot_demo" | "futures_testnet" | "live";
type InstrumentType = "spot" | "usdm_futures";
type MarginMode = "none" | "isolated" | "cross";
type PositionSide = "BOTH" | "LONG" | "SHORT";
type OrderSide = "BUY" | "SELL";

interface StrategyContext {
  readonly venue: Venue;
  readonly env: Env;
  readonly strategyId: string;
  readonly runId: string;
  readonly instrumentType: InstrumentType;
  readonly data: CtxData;
  readonly orders: CtxOrders;
  readonly account: CtxAccount;
  readonly positions: CtxPositions;
}
```

### `ctx.data` 契约表

`ctx.data` 主要归一化 Spot 的市场数据请求与流、Spot 用户数据中的账户变更关联数据，以及 Futures 的 Kline、aggTrade、mark price、depth、bookTicker 等能力。Spot 推荐通过 WebSocket 订阅实时市场数据；Futures 文档同样建议通过流维护本地订单簿，并提供了正确的 depth+snapshot 拼接规则。 citeturn20view0turn20view1turn4search2turn1search11

| 字段 | 类型 | 说明 | 只读 |
|---|---|---|---|
| `symbol` | `string` | 当前策略主交易对，例如 `BTCUSDT` | 是 |
| `instrumentType` | `InstrumentType` | `spot` 或 `usdm_futures` | 是 |
| `now` | `UnixMs` | 当前上下文时间 | 是 |
| `lastTrade` | `{ price: DecimalString; qty: DecimalString; ts: UnixMs } \| null` | 最新成交摘要 | 是 |
| `bestBid` | `{ price: DecimalString; qty: DecimalString } \| null` | 最优买一 | 是 |
| `bestAsk` | `{ price: DecimalString; qty: DecimalString } \| null` | 最优卖一 | 是 |
| `markPrice` | `DecimalString \| null` | 合约标记价格；现货为 `null` | 是 |
| `indexPrice` | `DecimalString \| null` | 合约指数价；现货为 `null` | 是 |
| `fundingRate` | `DecimalString \| null` | 合约资金费率；现货为 `null` | 是 |
| `orderBook` | `{ bids: [DecimalString, DecimalString][], asks: [DecimalString, DecimalString][], lastUpdateId?: number }` | 本地订单簿快照 | 是 |
| `bars` | `(tf: string, limit?: number) => Bar[]` | 获取已缓存 K 线窗口 | 是 |
| `history` | `(query: HistoryQuery) => Promise<Bar[] \| Trade[]>` | 历史回溯接口 | 是 |
| `indicator` | `<T>(name: string, input: IndicatorInput) => T` | 指标计算统一入口 | 是 |
| `cacheMeta` | `{ snapshotTs?: UnixMs; streamLagMs?: number; source: "ws" \| "rest" \| "replay" }` | 数据来源与延迟元数据 | 是 |

示例：

```json
{
  "symbol": "BTCUSDT",
  "instrumentType": "usdm_futures",
  "now": 1783400000123,
  "lastTrade": { "price": "68250.10", "qty": "0.005", "ts": 1783400000100 },
  "bestBid": { "price": "68250.00", "qty": "1.240" },
  "bestAsk": { "price": "68250.10", "qty": "0.880" },
  "markPrice": "68249.82",
  "indexPrice": "68248.90",
  "fundingRate": "0.00010000",
  "orderBook": {
    "bids": [["68250.00", "1.240"], ["68249.90", "0.530"]],
    "asks": [["68250.10", "0.880"], ["68250.20", "1.120"]]
  },
  "cacheMeta": { "snapshotTs": 1783400000000, "streamLagMs": 12, "source": "ws" }
}
```

### `ctx.orders` 契约表

`ctx.orders` 归一化 Spot 的 `executionReport`、现货下单/改单/撤单接口，以及 Futures 的普通订单、Algo 条件单、`ORDER_TRADE_UPDATE` 与 `ALGO_UPDATE`。Spot 的订单更新事件统一是 `executionReport`；Futures 则有 `ORDER_TRADE_UPDATE`，并且条件单在迁移后需通过 `algoOrder` 系列接口管理。 citeturn31view2turn7search6turn24view0turn26view0

| 字段 | 类型 | 说明 | 只读 |
|---|---|---|---|
| `open` | `OrderView[]` | 当前活动订单 | 是 |
| `history` | `(query?: OrderQuery) => Promise<OrderView[]>` | 查询历史订单 | 是 |
| `place` | `(intent: OrderIntent) => Promise<OrderAck>` | 提交新订单 | 否 |
| `cancel` | `(ref: OrderRef) => Promise<CancelResult>` | 撤单 | 否 |
| `cancelAll` | `(symbol?: string) => Promise<CancelAllResult>` | 批量撤单 | 否 |
| `replace` | `(ref: OrderRef, patch: AmendOrderPatch) => Promise<OrderAck>` | 改单/撤单重下 | 否 |
| `get` | `(ref: OrderRef) => Promise<OrderView \| null>` | 查询单笔订单 | 是 |
| `onEvent` | `(handler: (e: OrderEvent) => void) => Unsubscribe` | 订阅订单事件 | 是 |
| `nextClientOrderId` | `() => string` | 生成幂等单号 | 是 |

示例：

```json
{
  "open": [
    {
      "venueOrderId": "921774001",
      "clientOrderId": "stratA-20260707-0001",
      "symbol": "ETHUSDT",
      "instrumentType": "spot",
      "side": "BUY",
      "type": "LIMIT",
      "timeInForce": "GTC",
      "price": "3500.00",
      "origQty": "0.200",
      "executedQty": "0.000",
      "status": "NEW",
      "reduceOnly": false,
      "createdAt": 1783401000000,
      "updatedAt": 1783401000000
    }
  ]
}
```

### `ctx.account` 契约表

Spot 账户信息可以从 `account.status` 读取余额、手续费率、账户权限等；USDⓈ-M Futures 则可从 `/fapi/v3/account`、`/fapi/v3/balance` 获取账户维度与资产维度信息。统一模型应把这些信息投影成“账户净值、可用余额、保证金、费用、权限”几类字段。Spot 示例中可见 `balances.free/locked` 与 `commissionRates`；Futures 示例中可见 `totalWalletBalance`、`availableBalance`、`totalMaintMargin`、`assets[].walletBalance` 等。 citeturn12view0turn12view3turn15view0

| 字段 | 类型 | 说明 | 只读 |
|---|---|---|---|
| `accountType` | `"SPOT" \| "USDM_FUTURES"` | 账户类型 | 是 |
| `equity` | `DecimalString` | 账户权益；Spot 为总资产估值或基准币估值，Futures 为 `marginBalance/equity` 语义 | 是 |
| `walletBalance` | `DecimalString` | 钱包余额 | 是 |
| `availableBalance` | `DecimalString` | 可用余额 | 是 |
| `maintMargin` | `DecimalString` | 维持保证金；Spot 固定为 `"0"` | 是 |
| `initialMargin` | `DecimalString` | 初始保证金；Spot 固定为 `"0"` | 是 |
| `unrealizedPnl` | `DecimalString` | 未实现盈亏 | 是 |
| `maxWithdrawAmount` | `DecimalString` | 最大可转出/可提额 | 是 |
| `fee` | `{ maker: DecimalString; taker: DecimalString }` | 手续费率 | 是 |
| `balances` | `BalanceView[]` | 资产列表 | 是 |
| `permissions` | `string[]` | 账户权限，例如 `SPOT` | 是 |
| `refresh` | `() => Promise<void>` | 拉取并刷新账户快照 | 否 |

示例：

```json
{
  "accountType": "USDM_FUTURES",
  "equity": "25342.12000000",
  "walletBalance": "25000.00000000",
  "availableBalance": "23850.00000000",
  "maintMargin": "215.00000000",
  "initialMargin": "980.00000000",
  "unrealizedPnl": "342.12000000",
  "maxWithdrawAmount": "23850.00000000",
  "fee": { "maker": "0.0002", "taker": "0.0005" },
  "balances": [
    {
      "asset": "USDT",
      "free": "23850.00000000",
      "locked": "0",
      "walletBalance": "25000.00000000",
      "marginAvailable": true
    }
  ]
}
```

### `ctx.positions` 契约表

USDⓈ-M Futures 的原生仓位数据可以直接对齐 `positionRisk V3`，其中含 `positionAmt`、`entryPrice`、`breakEvenPrice`、`markPrice`、`liquidationPrice`、`isolatedMargin`、`notional`、`initialMargin`、`maintMargin`、`positionSide` 等字段。Spot 原生并无“仓位”接口，因此建议用余额派生合成持仓：例如持有 `0.5 BTC`，可以生成一条 `kind="synthetic_spot"` 的只读持仓视图，供策略统一读取。 citeturn11view1turn13search4

| 字段 | 类型 | 说明 | 只读 |
|---|---|---|---|
| `list` | `PositionView[]` | 当前仓位列表 | 是 |
| `get` | `(symbol: string, side?: PositionSide) => PositionView \| null` | 查询单一仓位 | 是 |
| `netExposure` | `(quoteAsset?: string) => DecimalString` | 账户净敞口估算 | 是 |
| `refresh` | `() => Promise<void>` | 刷新仓位快照 | 否 |

`PositionView` 建议字段：

| 字段 | 类型 | 说明 | 只读 |
|---|---|---|---|
| `symbol` | `string` | 交易对 | 是 |
| `kind` | `"futures" \| "synthetic_spot"` | 仓位来源 | 是 |
| `positionSide` | `PositionSide` | `BOTH/LONG/SHORT`；Spot 固定 `BOTH` | 是 |
| `qty` | `DecimalString` | 数量；Futures 可带正负，Spot 仅正数 | 是 |
| `entryPrice` | `DecimalString` | 开仓均价/库存均价 | 是 |
| `breakEvenPrice` | `DecimalString` | 盈亏平衡价；无则与 `entryPrice` 相同 | 是 |
| `markPrice` | `DecimalString \| null` | 标记价；Spot 为最新估值价 | 是 |
| `notional` | `DecimalString` | 名义价值 | 是 |
| `unrealizedPnl` | `DecimalString` | 未实现盈亏 | 是 |
| `liquidationPrice` | `DecimalString \| null` | 强平参考价；Spot 为 `null` | 是 |
| `leverage` | `number` | 杠杆；Spot 固定 1 | 是 |
| `marginMode` | `MarginMode` | `isolated/cross/none` | 是 |
| `initialMargin` | `DecimalString` | 初始保证金 | 是 |
| `maintMargin` | `DecimalString` | 维持保证金 | 是 |
| `updatedAt` | `UnixMs` | 更新时间 | 是 |

示例：

```json
[
  {
    "symbol": "ADAUSDT",
    "kind": "futures",
    "positionSide": "BOTH",
    "qty": "30",
    "entryPrice": "0.385",
    "breakEvenPrice": "0.385077",
    "markPrice": "0.41047590",
    "notional": "12.31427700",
    "unrealizedPnl": "0.76427700",
    "liquidationPrice": "0",
    "leverage": 10,
    "marginMode": "cross",
    "initialMargin": "0.61571385",
    "maintMargin": "0.08004280",
    "updatedAt": 1720736417660
  }
]
```

### 策略代码示例

TypeScript 示例：

```ts
export async function onTick(ctx: StrategyContext) {
  const fast = ctx.data.indicator<number>("ema", {
    source: ctx.data.bars("1m", 50).map(b => b.close),
    period: 10,
  });

  const slow = ctx.data.indicator<number>("ema", {
    source: ctx.data.bars("1m", 100).map(b => b.close),
    period: 30,
  });

  const pos = ctx.positions.get(ctx.data.symbol);
  const account = ctx.account;

  // 简单风控：只在可用余额充足、无持仓时开仓
  if (!pos && Number(account.availableBalance) > 100 && fast > slow) {
    await ctx.orders.place({
      symbol: ctx.data.symbol,
      side: "BUY",
      type: "MARKET",
      quantity: "0.001",
      tags: ["ema_cross", "demo"],
    });
  }

  // 止盈/止损示例
  if (pos && Number(pos.unrealizedPnl) > 10) {
    await ctx.orders.place({
      symbol: pos.symbol,
      side: "SELL",
      type: "TAKE_PROFIT_MARKET",
      closePosition: true,
      triggerPrice: ctx.data.lastTrade?.price ?? pos.markPrice ?? pos.entryPrice,
      tags: ["take_profit"],
    });
  }
}
```

Python 示例：

```python
def on_bar(ctx):
    closes = [b["close"] for b in ctx.data.bars("5m", 60)]
    ma20 = ctx.data.indicator("sma", {"source": closes, "period": 20})
    ma50 = ctx.data.indicator("sma", {"source": closes, "period": 50})

    pos = ctx.positions.get(ctx.data.symbol)

    if pos is None and ma20 > ma50:
        ctx.orders.place({
            "symbol": ctx.data.symbol,
            "side": "BUY",
            "type": "LIMIT",
            "timeInForce": "GTC",
            "price": ctx.data.bestBid["price"],
            "quantity": "0.002",
            "postOnly": True
        })

    if pos is not None and float(pos["unrealizedPnl"]) < -15:
        ctx.orders.cancel_all(ctx.data.symbol)
```

## 交易抽象与订单生命周期

### 统一下单抽象

Spot 与 Futures 都支持 `MARKET` / `LIMIT`；Spot 支持 `STOP_LOSS`、`STOP_LOSS_LIMIT`、`TAKE_PROFIT`、`TAKE_PROFIT_LIMIT`、`LIMIT_MAKER`，并支持 `GTC / IOC / FOK`；USDⓈ-M Futures 支持 `LIMIT / MARKET / STOP / STOP_MARKET / TAKE_PROFIT / TAKE_PROFIT_MARKET / TRAILING_STOP_MARKET`，支持 `GTC / IOC / FOK / GTX / GTD / RPI`，同时具备 `positionSide`、`reduceOnly`、`closePosition`、`workingType`、杠杆与逐全仓模式变更接口。 citeturn19view0turn19view2turn18view2turn10search12

因此建议定义一个跨市场的 `OrderIntent`：

```ts
interface OrderIntent {
  symbol: string;
  side: "BUY" | "SELL";
  type:
    | "MARKET" | "LIMIT"
    | "STOP_MARKET" | "STOP_LIMIT"
    | "TAKE_PROFIT_MARKET" | "TAKE_PROFIT_LIMIT"
    | "TRAILING_STOP_MARKET";
  quantity?: DecimalString;
  quoteOrderQty?: DecimalString;   // 主要给 Spot MARKET BUY/SELL
  price?: DecimalString;
  triggerPrice?: DecimalString;
  activationPrice?: DecimalString;
  callbackRate?: DecimalString;
  timeInForce?: "GTC" | "IOC" | "FOK" | "GTX" | "GTD";
  postOnly?: boolean;
  reduceOnly?: boolean;
  closePosition?: boolean;
  positionSide?: "BOTH" | "LONG" | "SHORT";
  leverage?: number;
  marginMode?: "isolated" | "cross";
  clientOrderId?: string;
  tags?: string[];
}
```

再由适配层做映射：

| 统一抽象 | Spot 映射 | Futures 映射 |
|---|---|---|
| `MARKET` | `/api/v3/order` `type=MARKET` | `/fapi/v1/order` `type=MARKET` |
| `LIMIT + postOnly=true` | `LIMIT_MAKER` | `LIMIT + GTX` |
| `STOP_LIMIT` | `STOP_LOSS_LIMIT` 或 `TAKE_PROFIT_LIMIT` 依买卖/触发方向映射 | `STOP` / `TAKE_PROFIT` |
| `STOP_MARKET` | `STOP_LOSS` / `TAKE_PROFIT` 依方向映射 | **迁移后优先 `algoOrder`** |
| `TAKE_PROFIT_MARKET` | `TAKE_PROFIT` | **迁移后优先 `algoOrder`** |
| `TRAILING_STOP_MARKET` | Spot 可走 trailing 相关字段 | Futures **走 `algoOrder`** |
| `reduceOnly` | 不适用 | 原生支持 |
| `leverage / marginMode` | 不适用 | 原生支持 |

这里特别要强调：对于 USDⓈ-M Futures，2025-12-09 起条件单已迁移到 Algo Service，相关订单类型在旧 `/fapi/v1/order` 路径上会返回 `-4120 STOP_ORDER_SWITCH_ALGO`，官方要求改走 `/fapi/v1/algoOrder` 及其查询/撤销接口。策略引擎在接口设计上应直接隐藏这层复杂性，对策略仍暴露统一 `OrderIntent`。 citeturn26view0turn27view0turn24view0

### 订单生命周期

Spot 的订单状态包括 `NEW / PARTIALLY_FILLED / FILLED / CANCELED / REJECTED / EXPIRED / EXPIRED_IN_MATCH`；用户数据流中的执行类型包括 `NEW / CANCELED / REPLACED / REJECTED / TRADE / EXPIRED / TRADE_PREVENTION`。Futures 的订单更新文档则包含 `NEW / PARTIALLY_FILLED / FILLED / CANCELED / EXPIRED / EXPIRED_IN_MATCH` 与 `NEW / CANCELED / CALCULATED / EXPIRED / TRADE / AMENDMENT` 等执行语义。 citeturn16search4turn31view2turn7search6

建议统一生命周期状态机如下：

```mermaid
stateDiagram-v2
    [*] --> DRAFT
    DRAFT --> SUBMITTING
    SUBMITTING --> ACCEPTED
    SUBMITTING --> REJECTED
    SUBMITTING --> UNKNOWN

    ACCEPTED --> WORKING
    ACCEPTED --> FILLED
    ACCEPTED --> EXPIRED

    WORKING --> PARTIALLY_FILLED
    WORKING --> CANCELED
    WORKING --> EXPIRED
    WORKING --> EXPIRED_IN_MATCH
    WORKING --> FILLED

    PARTIALLY_FILLED --> FILLED
    PARTIALLY_FILLED --> CANCELED
    PARTIALLY_FILLED --> EXPIRED

    UNKNOWN --> ACCEPTED
    UNKNOWN --> FILLED
    UNKNOWN --> CANCELED
    UNKNOWN --> REJECTED
```

其中 `UNKNOWN` 是非常关键的引擎内部状态。无论 Spot 还是 Futures，官方都明确说明：当请求因超时或某些 5xx/503 异常返回时，执行状态可能是“未知但已成功”。这时不能直接重试下单，否则会造成重复下单；正确做法是先依赖用户数据流或订单查询确认结果。 citeturn28view0turn28view1

### 错误分类与重试策略

建议把错误分成四类：

**参数与规则类**  
如 `INVALID_PARAMETER`、过滤器不满足、`PRICE_FILTER`、`LOT_SIZE`、最小名义金额等。这类错误一般不可重试，必须修正参数。Spot 与 Futures 都通过 `exchangeInfo` / 过滤器定义描述价格步长、数量步长、最小名义金额等交易规则。 citeturn18view0turn18view1turn2search11

**业务拒绝类**  
如 Futures 的 `-2021 ORDER_WOULD_IMMEDIATELY_TRIGGER`、`-2022 REDUCE_ONLY_REJECT`、`-2024 POSITION_NOT_SUFFICIENT`。这类错误应直接透传给策略或风控模块，不自动重试；因为重试大概率仍失败。 citeturn27view2turn27view3

**限流与拥塞类**  
如 `429`、`418`、Futures `-1008 Request Throttled`。官方要求收到 `429` 时必须退避；持续无退避会触发 `418` 自动封禁。Futures 还说明 `-1008` 表示系统级保护触发，且 reduce-only / close-position / cancel 类型订单可被豁免或优先处理。工程上应对非减仓单做指数退避，并允许减仓/平仓单走高优先级通道。 citeturn28view0turn28view1turn27view1

**未知状态类**  
如 Spot `-1007 TIMEOUT` 或 Futures `503 Unknown error`。这类错误一律进入 `UNKNOWN`，先查用户数据流，再做 `order query`，最后才决定是否补发。 citeturn28view0turn28view1

建议的重试伪代码：

```ts
async function resilientSubmit(intent: OrderIntent): Promise<OrderAck> {
  const cid = intent.clientOrderId ?? ctx.orders.nextClientOrderId();
  const req = { ...intent, clientOrderId: cid };

  try {
    return await adapter.place(req);
  } catch (e) {
    if (e.kind === "RATE_LIMIT" || e.code === -1008) {
      await backoff(e.attempt);
      return adapter.place(req);
    }

    if (e.kind === "UNKNOWN_EXECUTION") {
      const byStream = await waitOrderEvent(cid, 1500);
      if (byStream) return byStream;
      const byQuery = await adapter.queryByClientOrderId(req.symbol, cid);
      if (byQuery) return toAck(byQuery);
      throw new UnknownOrderStateError(req, e);
    }

    throw e;
  }
}
```

## 行情与指标获取策略及回测兼容层

### 实时行情策略

实时模式下，建议默认使用以下优先级：

`bookTicker / depth / aggTrade / kline / markPrice` WebSocket 流  
→ 本地缓存与窗口更新  
→ 触发策略事件  

这么设计的依据很直接：Spot 与 Futures 官方都给出 WebSocket 市场数据流，且 Futures 文档特别强调应通过 depth snapshot + diff depth 流来维护本地订单簿；Spot 文档也给出了完全对应的本地订单簿维护步骤。Futures 还给出 `markPrice` 流、`aggTrade` 流、`kline` 流的更新节奏。 citeturn20view0turn20view1turn1search13turn4search3turn1search11turn33search8

实盘/模拟盘中建议的缓存层次如下：

| 层 | 内容 | 存储建议 | 典型 TTL |
|---|---|---|---|
| 热缓存 | 最新 tick、bookTicker、markPrice、持仓快照 | 进程内内存 | 秒级 |
| 窗口缓存 | 最近 N 根 K 线、最近 N 笔成交、深度窗口 | 环形缓冲区 | 分钟到小时 |
| 会话缓存 | symbol 元数据、filters、手续费率、账户权限 | Redis/本地缓存 | 分钟到小时 |
| 冷存储 | 历史 bars/trades/order events | Parquet/ClickHouse | 长期 |

### 本地订单簿窗口策略

Spot 的 diff depth 与 Futures 的 diff depth 都要求以 REST depth 快照为基准，再拼接流式增量；如果增量序号不连续，就必须丢弃本地簿并重新初始化。Spot 文档明确使用 `U/u/lastUpdateId` 规则；Futures 文档则要求 `pu` 必须等于前一个事件的 `u`，否则重建。 citeturn20view0turn20view1

因此建议 `ctx.data.orderBook` 只暴露“已经过一致性校验的本地簿”，而不是原始 Binance 消息。内部维护结构应：

```ts
interface LocalOrderBookState {
  symbol: string;
  bids: Map<string, string>;
  asks: Map<string, string>;
  lastUpdateId: number;
  prevFinalUpdateId?: number;
  isSynchronized: boolean;
  snapshotTs: UnixMs;
}
```

当 `isSynchronized=false` 时，策略层应默认拿不到 `orderBook`，或者只能拿到带 `stale=true` 标记的只读快照，防止策略在簿不同步时误用数据。  

### 指标计算接口

建议指标接口保持纯函数风格，避免策略把指标状态散落在全局变量中：

```ts
interface IndicatorInput {
  source: Array<number | DecimalString>;
  period?: number;
  fast?: number;
  slow?: number;
  signal?: number;
  extra?: Record<string, unknown>;
}

ctx.data.indicator<number>("ema", { source, period: 20 });
ctx.data.indicator<{ macd:number; signal:number; hist:number }>("macd", {
  source,
  fast: 12,
  slow: 26,
  signal: 9
});
```

实现建议分三层：  
第一层是 `rolling window`；  
第二层是 `incremental indicator kernel`；  
第三层是 `strategy-facing wrapper`。  
如果需要回测与实盘完全一致，务必让双方复用同一套指标实现，而不是回测用 pandas、实盘用手写 JS。  

### 历史回溯策略

Spot 公共市场数据可使用专门的 market-data-only 基础地址；Spot/Futures 都提供 K 线、成交、深度快照等历史接口。对于策略引擎，应把历史拉取分成三类：  
一类是策略预热所需的 bars；  
二类是回测完整回放所需的 ticks/trades/depth；  
三类是恢复一致性所需的 snapshots。 citeturn28view0turn4search11turn4search12turn9search8turn3search14

### 回测兼容层设计

建议回测使用**事件驱动模型**而不是“每根 K 线调用一次策略”的简化模型。回放事件至少应包括：

- `market.trade`
- `market.bookTicker`
- `market.depth`
- `market.kline`
- `account.balance`
- `order.update`
- `position.update`
- `timer`

这样设计的好处是：实盘与回测共享同一个主循环，只是事件来源不同。Futures 官方还强调同一 WebSocket 连接上相同事件类型消息在 `T` 与 `E` 上严格有序，并建议比较不同类型事件时用 `E` 排序；回测层应直接复刻这种排序规则。 citeturn7search3turn3search5

建议回测时序模型如下：

```ts
interface ReplayClock {
  mode: "realtime" | "accelerated" | "step";
  speed: number;        // 1x / 10x / 100x
  currentTime: UnixMs;
  sleepUntil(ts: UnixMs): Promise<void>;
}
```

并增加以下一致性约束：

| 设计点 | 建议 |
|---|---|
| 订单撮合时间 | 使用回放事件时间，不用机器本地时间 |
| 手续费 | 采用环境配置或历史费率快照 |
| 交易规则 | 使用回测区间对应的 filters/version 快照 |
| 条件单 | 模拟触发、触发后实际下子单、再走订单生命周期 |
| 强平 | 以 mark price、maint margin、liquidation state 规则模拟 |
| 时间加速 | 仅加速“等待”，不改变事件相对顺序 |

如果仅做 K 线级回测，那也应在接口上保留“未来可插入 tick/depth 回放”的能力，否则之后再演进到微观结构策略会造成 SDK 破坏性变更。  

## 风险资金管理、日志监控与审计

### 风险与资金管理模块

风控层建议在策略前置而非后置。因为 Binance 自身虽然会做参数、保证金、仓位和过滤器校验，但那是“交易所兜底”，不是“策略风控”。你的引擎内部最少应包含以下规则：

| 风控类别 | 规则示例 |
|---|---|
| 仓位限制 | 单交易对最大名义敞口、单方向最大仓位、组合净敞口上限 |
| 下单限制 | 单次下单最大数量、单位时间最大下单次数、同方向挂单数上限 |
| 保证金限制 | 开仓前预估 `initialMargin`，预留安全缓冲 |
| 杠杆限制 | 每个 symbol 的最大允许杠杆、禁止高杠杆新开仓 |
| 账户风险 | 可用余额下限、权益回撤阈值、连续亏损熔断 |
| 策略风险 | 同策略 / 同标签 / 同信号源的总风险预算 |

这些规则的底层数据可以对齐 Futures `account` 与 `positionRisk V3` 字段，例如 `availableBalance`、`initialMargin`、`maintMargin`、`liquidationPrice`、`notional`、`positionAmt` 等；交易规则则来自 `exchangeInfo` 中的 `PRICE_FILTER`、`LOT_SIZE`、`triggerProtect` 等。 citeturn15view0turn11view1turn18view1turn18view0

### 保证金与强平模拟

对于 USDⓈ-M Futures，建议内部统一使用以下预估公式族：

- **仓位名义价值**：`abs(positionQty) * markPrice`
- **开仓初始保证金估算**：`notional / leverage + feeBuffer`
- **维持保证金估算**：按交易所返回值优先；无值时按 symbol risk tier 配置估算
- **可开仓检查**：`availableBalance - reservedMargin >= requiredInitialMargin`
- **强平模拟**：当权益不足以覆盖维持保证金，或 `markPrice` 趋近 `liquidationPrice` 触发风险阈值时，进入 `LIQUIDATION_PENDING`

官方返回中已经提供了 `liquidationPrice`、`initialMargin`、`maintMargin`、`openOrderInitialMargin` 等字段，因此引擎不应自己“从零推导全部公式”，而应优先复用交易所原生返回，再在回测中模拟相同语义。 citeturn11view1turn15view0

### 日志、监控与审计

日志与监控不应只记录“策略说了什么”，而应记录“交易引擎实际发生了什么”。建议最少具备以下三类产物：

**结构化日志**  
记录请求 ID、clientOrderId、venueOrderId、strategyId、symbol、intent、riskDecision、adapterResponse、latencyMs、errorCode、eventTime、exchangeTime。

**指标监控**  
建议输出以下监控项：行情延迟、用户数据流延迟、订单提交耗时、ACK 成功率、未知状态订单数、重试次数、429/418/-1008 计数、listenKey 剩余有效期、24 小时轮换次数、订单簿重建次数、风控拒单次数。Spot/Futures 的 WebSocket 都存在 24 小时连接寿命；Futures 用户数据流的 listenKey 默认 60 分钟续期；这些都应成为显式监控项。 citeturn29view0turn29view1turn30view0turn9search9turn7search9

**审计事件流**  
建议落盘以下事件：`StrategyDecisionMade`、`RiskApproved`、`RiskRejected`、`OrderSubmitted`、`OrderAcked`、`OrderUnknown`、`OrderReconciled`、`OrderFilled`、`PositionChanged`、`AccountChanged`。  
如果后续需要“为什么这笔单下了两次”“为什么回测和模拟盘结果不同”，审计事件流会比普通日志有用得多。

### 容错恢复建议

恢复策略建议采用“三段式”：

第一段，连接恢复：WebSocket 断线自动重连，重建订阅；若超过 24 小时主动轮换连接。 citeturn29view0turn29view1

第二段，状态恢复：重新拉取 `exchangeInfo`、账户快照、当前挂单、持仓风险；对比事件流 offset。Spot/Futures 官方都提供账户与订单查询路径。 citeturn12view0turn10search3turn15view0turn11view1

第三段，一致性恢复：若本地订单簿序号不连续，按官方 depth snapshot 流程重建；若订单进入 UNKNOWN，则用 `clientOrderId` 对账。 citeturn20view0turn20view1turn28view0turn28view1

## 建议的技术栈与优先参考资料

### 技术栈建议

如果你以“开发者 / 产品经理”视角推进这类项目，我更推荐**TypeScript 作为核心运行时、Python 作为研究与离线回测补充**。

选择 TypeScript 的理由是：Binance 官方 JavaScript 连接器已经模块化到产品维度，明确支持 REST API、WebSocket API、WebSocket Streams、自动连接管理，并提供 TypeScript 类型定义，还支持测试网环境；这非常适合把“策略接口契约”本身也写成强类型 API。 citeturn34search5turn34search0turn34search1

Python 仍然值得保留，原因是官方 Python 连接器同样是模块化的，适合研究、数据分析和回测脚本层；但如果把核心执行引擎也放在 Python，需要额外投入更多精力处理类型约束、并发模型与长连接治理。 citeturn6search6turn6search0

建议的栈组合如下：

| 层 | 推荐方案 |
|---|---|
| 策略运行时 | TypeScript + Node.js |
| Web 服务 | Fastify / NestJS |
| Binance 连接器 | 官方 `@binance/spot`、`@binance/derivatives-trading-usds-futures` |
| 精度处理 | `decimal.js` 或同类高精度库 |
| 缓存 | Redis |
| 热路径事件总线 | NATS / Redis Streams |
| 历史存储 | Parquet + DuckDB；或 ClickHouse |
| 指标库 | 自研增量指标核 + Python 离线校验 |
| 监控 | Prometheus + Grafana + OpenTelemetry |
| 审计 | 事件溯源表 + 对象存储归档 |

### 实施优先级

如果只能分阶段做，我建议按下面顺序落地：

先做 **统一 `ctx.*` 契约 + Spot/Futures 市价/限价单 + 账户/仓位同步 + K 线级回测**；  
再做 **本地订单簿 + 条件单 + reduce-only/closePosition + 回测事件重放**；  
最后做 **组合风控、审计回放、FIX/低延迟增强、策略沙箱与多租户**。  

这样做能最快形成“可跑、可演示、可回测、可验证”的最小有用系统。

### 优先参考资料

以下资料建议按优先级阅读，均以币安官方为主，并优先列出中文入口：

| 优先级 | 资料 | 用途 |
|---|---|---|
| 高 | 币安官方总览与产品入口 citeturn34search10turn33search12 | 统一了解产品族、SDK 与环境 |
| 高 | 现货模拟交易文档 citeturn17view0turn33search14 | 明确 Spot Demo Mode 与 Testnet 差异 |
| 高 | 现货 Testnet General Info citeturn17view1 | 获取 Spot Testnet REST/WS 基础地址与重置规则 |
| 高 | USDⓈ-M Futures 基本信息 / Testnet 信息 citeturn9search0turn28view1 | 获取 Futures testnet 地址、状态码和限流说明 |
| 高 | Spot REST 交易接口与过滤器 citeturn19view0turn19view2turn18view0 | 现货下单类型、TIF、过滤器 |
| 高 | Futures 交易接口、账户信息、持仓风险、错误码 citeturn18view2turn15view0turn11view1turn27view2turn27view0 | 合约下单、保证金、仓位、错误处理 |
| 高 | Spot 用户数据流与 Futures 用户数据流 citeturn31view2turn30view0turn7search3 | 订单、账户、仓位更新的主数据源 |
| 高 | Spot/Futures WebSocket API 基本信息 citeturn29view0turn29view1 | 长连接、心跳、签名、速率限制 |
| 中 | 现货与合约本地订单簿维护文档 citeturn20view0turn20view1 | 深度数据一致性 |
| 中 | Futures 条件单迁移与 Algo Order 文档 citeturn26view0turn24view0 | 处理 2025-12 后的条件单架构变化 |
| 中 | 官方 JavaScript / Python 连接器文档 citeturn34search5turn6search6 | 研发选型与 SDK 接入 |
| 中 | 币安支持中心关于现货测试网与合约模拟交易的 FAQ citeturn9search1turn9search10 | 面向产品与运营侧理解模拟环境入口 |

### 最终建议

如果把这份设计报告压缩成一句路线建议，那就是：**不要把“策略引擎”做成 Binance SDK 的语法糖，而要把它做成“受控交易运行时”**。真正重要的是：  
同一份策略代码能否在 Spot/Futures、模拟盘/实盘、回测/重放之间稳定迁移；  
同一笔订单能否在超时、断线、重连、限流、条件单迁移之后仍保持可解释；  
同一套上下文契约能否支撑你未来加第二家交易所而不推翻第一版设计。  
按这个目标建模，本报告给出的 `ctx.*` 契约、事件驱动内核、适配器分层与审计机制，是一条相对稳妥且可扩展的实现路径。

# 策略引擎实现流程规划

来源文档：`docs/deep-research-report-策略.md`

本文档把 deep research 报告中的架构建议落成可执行的工程路线。目标不是立刻实现代码，而是让后续 Agent 和开发者按同一条路径推进，避免每次重新理解全项目。

## 实施状态（换会话先读这里）

> 本节是本 track 的进度真相。新会话读它即知做到哪。

- ✅ **阶段 0（类型）+ 阶段 1（Backtest Provider）+ 阶段 2（订单状态机）已合流完成**，落在合约 K 线引擎之上。
- 新增包 `spot_mvp/backtest/engine/runtime/`：`types.py`（OrderIntent/OrderView/OrderEvent/OrderStatus 含 UNKNOWN/AccountView/PositionView）、`providers.py`（DataProvider/AccountProvider/PositionProvider 只读封装现有 `FuturesAccount`+indicators）、`orders.py`（`BacktestOrderGateway` place/cancel/cancel_all/open_orders/open_order_count/get + 每 bar 撮合 + 完整生命周期状态机）、`context.py`（`RuntimeContext` + `OrdersFacade`）、`runner.py`（`run_runtime_backtest`，复用 broker/account/metrics/`_finalize`）、`strategies_runtime.py`（示例 `runtime-ema-cross`）。
- **命令式路径**：策略实现 `on_bar(ctx)`，通过 `ctx.orders.place(OrderIntent)` 主动下市价/限价单；MARKET 次开盘成交、LIMIT 转 WORKING 后 intrabar 穿越成交；`UNKNOWN` 状态经 `mark_unknown`/`reconcile` 定死（回测不自然触发，为 demo adapter 预留）。
- **接入**：`analysis.simulate_strategy` 加 `interface=="runtime"` 分支 → `_simulate_runtime_strategy`；报告 `meta.engine="futures-runtime-engine"` + 新增 `orderLifecycle` 审计流；preset `runtime-ema-cross`。
- **零回归**：现货 `engine/runner.py`、声明式合约 `engine/futures/runner.py`、`FuturesAccount` 账务一行未动；全量 `pytest` 112 项绿。
- **本版最小档局限（字段已留、后续补）**：单仓单活动订单；反手需先平后开；部分成交为保留态；风控前置（阶段3）、funding/强平（doc 07 §2/§3）、demo adapter（阶段7）、Decimal 迁移、现货 synthetic_spot 仓位均未做。
- **下一步候选**：阶段 3 风控前置（intent 先过风控）或与 doc 07 的 funding/强平在 runtime runner 保留步骤接入。

## 1. 核心判断

策略引擎不应该做成 Binance SDK 的薄封装。正确方向是做成“受控交易运行时”：

- 策略只依赖统一 `ctx.*` 契约。
- 回测、模拟盘、未来实盘只替换环境适配器。
- 订单、账户、仓位、行情、风控、审计都进入统一事件模型。
- Binance Spot / USD-M Futures 的差异留在 adapter 层，不泄漏给策略。

当前项目是 Python/FastAPI/Vue 工作台，且范围限定为模拟交易、Binance demo/testnet 和本地回测。因此落地时应优先保留 Python 栈，不急于按报告建议切到 TypeScript 核心运行时。报告里的 TypeScript 类型可以转译为 Python `dataclass` / `Protocol` / `TypedDict`。

## 2. Agent 工作约束

后续 Agent 必须节省 token，不要每次扫完整项目。

默认流程：

1. 先读本文件。
2. 再按任务只读必要文件。
3. 除非任务明确要求全局审计，不要运行全仓库 `rg`。
4. 搜索时限定路径，例如：
   - `spot_mvp/backtest/engine`
   - `spot_mvp/backtest/analysis.py`
   - `spot_mvp/api.py`
   - `tests/test_futures_engine.py`
   - `docs/deep-research-report-策略.md`
5. 不要读取 `.tmp`、`.venv`、`__pycache__`、`dist`、日志、缓存目录。
6. 改代码前先说明要改哪些文件；如果用户只要计划，只能写文档或回答，不要改代码。

建议的最小上下文读取：

| 任务 | 只读文件 |
|---|---|
| 设计策略 SDK | 本文件、`docs/deep-research-report-策略.md`、`spot_mvp/backtest/engine/strategy.py` |
| 改合约回测 | 本文件、`spot_mvp/backtest/engine/futures/*`、`tests/test_futures_engine.py` |
| 接报告输出 | 本文件、`spot_mvp/backtest/analysis.py`、相关测试 |
| 接 API/UI | 本文件、`spot_mvp/api.py`、目标 Vue 组件 |
| 写测试 | 本文件、目标模块、对应测试文件 |

## 3. 总体架构

分四层实现：

1. 策略 SDK 层
   - 暴露 `ctx.data`
   - 暴露 `ctx.orders`
   - 暴露 `ctx.account`
   - 暴露 `ctx.positions`

2. 策略运行时层
   - 构造 `StrategyContext`
   - 注入各类 Provider
   - 驱动策略生命周期
   - 把策略输出变成 `StrategyDecision`

3. 执行与风控层
   - 校验订单 intent
   - 管理资金、仓位、保证金、挂单数量
   - 生成模拟成交或 demo 下单请求
   - 处理 UNKNOWN、限流、拒单、撤单

4. 环境适配层
   - Backtest adapter
   - Binance Spot demo/testnet adapter
   - Binance USD-M futures demo/testnet adapter

第一阶段只做 Backtest adapter，不接真实下单路径。

## 4. 统一上下文契约

### 4.1 `ctx.data`

职责：给策略提供只读数据。

第一阶段最小 API：

```python
ctx.data.symbol
ctx.data.instrument_type
ctx.data.now
ctx.data.current_bar()
ctx.data.bars(timeframe="1h", limit=100)
ctx.data.value("close", offset=0)
ctx.data.mark_price()
ctx.data.funding_rate()
ctx.data.indicator("ema", source=[...], period=20)
```

约束：

- 只能看到当前事件时间以前的数据。
- 回测不能读未来 K 线。
- `mark_price` 在现货为 `None`。
- `funding_rate` 在现货为 `None`。

### 4.2 `ctx.orders`

职责：策略表达抽象订单意图，不直接真实下单。

第一阶段最小 API：

```python
ctx.orders.place(intent)
ctx.orders.market_target(symbol, target_fraction, leverage=1)
ctx.orders.close_position(symbol)
ctx.orders.cancel(order_id)
ctx.orders.cancel_all(symbol=None)
ctx.orders.open_orders()
ctx.orders.open_order_count()
ctx.orders.next_client_order_id()
```

输出统一 `OrderIntent`，后续由回测撮合器或 Binance adapter 转换。

第一阶段 `OrderIntent` 字段：

```python
symbol
side
type
quantity
quote_order_qty
price
trigger_price
time_in_force
post_only
reduce_only
close_position
position_side
leverage
margin_mode
client_order_id
tags
```

### 4.3 `ctx.account`

职责：提供只读资金池状态。

第一阶段字段：

```python
account_type
equity
wallet_balance
available_balance
initial_margin
maint_margin
unrealized_pnl
fee_maker
fee_taker
balances
permissions
```

要求：

- Spot 没有保证金时，`initial_margin` / `maint_margin` 为 0。
- Futures 优先对齐交易所账户语义。
- 数值字段最终应迁移到 `Decimal` 或 decimal string，不继续扩大 float 使用范围。

### 4.4 `ctx.positions`

职责：统一现货库存和合约仓位视图。

第一阶段 API：

```python
ctx.positions.list()
ctx.positions.get(symbol, side=None)
ctx.positions.net_exposure(quote_asset="USDT")
```

`PositionView` 字段：

```python
symbol
kind                    # futures | synthetic_spot
position_side           # BOTH | LONG | SHORT
qty
entry_price
break_even_price
mark_price
notional
unrealized_pnl
liquidation_price
leverage
margin_mode
initial_margin
maint_margin
updated_at
```

## 5. 实施阶段

### 阶段 0：冻结接口，不接 runner

目标：先把策略运行时契约定住。

交付：

- `strategy_runtime` 设计文档或 Python 类型草稿。
- `OrderIntent`
- `OrderView`
- `OrderEvent`
- `AccountView`
- `PositionView`
- `StrategyDecision`
- `StrategyContext`

验收：

- 现有策略不用迁移。
- 新策略可以看懂未来如何写。
- 不改撮合、不改报告、不改 UI。

### 阶段 1：Backtest Provider 骨架

目标：为 K 线级回测注入 `ctx.data/account/positions/orders`。

交付：

- `BacktestDataProvider`
- `BacktestAccountProvider`
- `BacktestPositionProvider`
- `BacktestOrderGateway`
- `StrategyRuntime`

行为：

- `ctx.orders.place()` 只生成 intent。
- runner 消费 intent 后再调用现有 broker/account。
- 不接 Binance SDK。

验收：

- 一个测试策略可以通过 `ctx.account.available_balance` 判断是否开仓。
- 一个测试策略可以通过 `ctx.orders.open_order_count()` 避免重复挂单。
- 一个测试策略可以通过 `ctx.orders.market_target()` 发出合约目标仓位。

### 阶段 2：订单意图与状态机

目标：把订单从“列表记录”提升为完整生命周期。

交付：

- `DRAFT`
- `SUBMITTING`
- `ACCEPTED`
- `WORKING`
- `PARTIALLY_FILLED`
- `FILLED`
- `CANCELED`
- `REJECTED`
- `EXPIRED`
- `UNKNOWN`

重点：

- `UNKNOWN` 必须保留。
- 回测中也要经过状态机，而不是直接生成成交。
- `client_order_id` 必须唯一且可复现。

验收：

- 市价单从 intent 到 filled 有事件。
- 限价单可以保持 working。
- 撤单、部分成交、拒单有明确事件。

### 阶段 3：风控前置

目标：策略 intent 先过风控，再进入执行。

第一批规则：

- 最小名义金额。
- tick/step 过滤。
- 单笔最大名义金额。
- 同 symbol 最大挂单数。
- 单方向最大敞口。
- leverage 上限。
- available balance 检查。
- reduce-only 优先级。

验收：

- 风控拒单写入审计事件。
- 策略能看到拒单原因。
- 不把交易所拒绝当作主要风控手段。

### 阶段 4：合约保证金、资金费、强平

目标：让合约回测从“能做多做空”升级为“可信合约模拟”。

交付：

- isolated/cross margin state。
- initial margin。
- maintenance margin。
- funding payment。
- liquidation check。
- liquidation event。

规则：

- mark price 用于盯市和强平。
- funding 按事件时间结算。
- leverage bracket 优先使用缓存快照。

验收：

- 正/负 funding 都有测试。
- 高杠杆逆向行情能触发强平。
- 强平写入报告和事件流。

### 阶段 5：事件驱动回放

目标：从 K 线循环逐步过渡到事件驱动内核。

事件类型：

- `market.kline`
- `market.trade`
- `market.bookTicker`
- `market.depth`
- `account.balance`
- `position.update`
- `order.update`
- `timer`

第一步可以仍由 K 线生成事件，不必马上接 tick/depth 数据。

验收：

- 回测 runner 的时间来自事件时间。
- 时间加速不改变事件顺序。
- 策略同一入口可处理 bar 与 timer。

### 阶段 6：报告与 UI

目标：把策略运行时结果进入现有 `BacktestAnalysisReport`。

新增报告内容：

- order lifecycle。
- risk rejects。
- funding payments。
- liquidation events。
- margin usage series。
- leverage series。
- long/short trade split。

约束：

- Spot 报告不能泄漏 futures-only 字段。
- 前端旧报告仍能打开。

验收：

- 合约报告展示 LONG/SHORT。
- 展示资金费、强平、杠杆、保证金占用。
- 全量测试保持绿色。

### 阶段 7：Binance Demo/Testnet Adapter

目标：在回测接口稳定后再接模拟环境。

交付：

- Spot demo/testnet adapter。
- USD-M futures demo/testnet adapter。
- user data stream normalization。
- REST reconciliation。
- listenKey / 24h websocket lifecycle。

重要规则：

- 本项目仍禁止主网真实账户。
- 签名订单只允许 demo/testnet。
- Futures 条件单 adapter 必须隐藏普通订单和 algoOrder 差异。

验收：

- 同一 `OrderIntent` 可以映射为 Spot/Futures 请求。
- UNKNOWN 状态不会重复下单。
- WebSocket 事件可归一化为统一 `OrderEvent`。

## 6. 推荐文件落点

建议新增或演进以下模块：

```text
spot_mvp/backtest/engine/runtime/
  context.py
  types.py
  providers.py
  orders.py
  events.py
  risk.py

spot_mvp/backtest/engine/futures/
  margin.py
  funding.py
  liquidation.py

spot_mvp/adapters/
  binance_spot_demo.py
  binance_futures_demo.py
```

如果当前仓库已有同名或相近模块，优先复用，不要重复造第二套。

## 7. 测试路线

按风险从低到高补测试：

1. 类型与转换测试
   - `OrderIntent` 转内部订单。
   - `PositionView` 合约/现货字段。
   - `AccountView` 资金字段。

2. 策略上下文测试
   - 策略只能读到历史数据。
   - 策略通过 `ctx.orders` 生成 intent。
   - 策略读取资金池和挂单数量。

3. 订单生命周期测试
   - market filled。
   - limit working。
   - partial fill。
   - cancel。
   - reject。
   - unknown reconcile。

4. 合约专项测试
   - short PnL。
   - leverage exposure。
   - isolated margin。
   - funding。
   - liquidation。

5. 报告零回归测试
   - Spot 报告无 futures 字段。
   - Futures 报告有 futures 字段。
   - 旧 UI 字段保持兼容。

## 8. 第一版最小可交付

建议第一版只做：

1. Python 版统一 `StrategyContext`。
2. `ctx.data/account/positions/orders` 四个 provider。
3. `OrderIntent` 和 `StrategyDecision`。
4. K 线级 Backtest adapter。
5. 一个示例合约策略：
   - 读取最近 K 线。
   - 读取账户可用余额。
   - 检查当前挂单数。
   - 发出 long/short/flat intent。
6. 对应单测。

暂不做：

- WebSocket 实时运行。
- 真实 Binance demo 下单。
- 多交易所。
- UI 大改。
- TypeScript 重写。

## 9. 实施顺序

推荐顺序：

1. 写类型，不接 runner。
2. 写 provider，不改策略。
3. 写一个新 runner 适配入口，保持旧 runner 可用。
4. 用测试策略打通 `ctx.orders`。
5. 接入 futures bar runner。
6. 接报告。
7. 再做 margin/funding/liquidation。
8. 最后接 demo adapter。

关键原则：每一步都能单独测试，每一步都不破坏现有 spot/backtest。

## 10. 设计注意事项

- 不要让策略 import Binance SDK。
- 不要让策略直接修改账户对象。
- 不要让策略直接调用 broker。
- 不要把 REST 超时当作订单失败。
- 不要把回测写成只支持 K 线的死接口。
- 不要扩大 float 财务计算，逐步迁移 `Decimal`。
- 不要在 adapter 外暴露 Binance 原始事件名。
- 不要为了第一版完整而牺牲最小闭环。

## 11. 给后续 Agent 的提醒

如果用户说“计划”“设计”“规划”，只输出文档或文字，不要改代码。

如果用户说“实现”，也不要先扫完整仓库。先读：

1. 本文件。
2. 用户点名文件。
3. 目标模块。
4. 对应测试。

只有在遇到跨模块不确定性时，才用限定路径 `rg`。不要从仓库根目录做大范围内容搜索，除非用户明确要求全局审计。

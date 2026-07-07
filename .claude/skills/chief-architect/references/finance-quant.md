# 财经与量化知识库 (Finance & Quant Reference)

> 本文件是**总设计师教 Codex 财经能力**的核心。每一条规则都配了**为什么**和**本仓库对应代码**。
> 设计涉及钱的任何东西时，逐条对照，把具体数值/公式写进 spec。
> 原则：**回测里的每一个假设都是一次潜在的谎言。把假设写死，别让 Codex 默认。**

---

## 0. 心智模型：回测为什么会骗人

一个回测的收益 = 真实 alpha − 手续费 − 滑点 − 错误假设制造的虚假收益。
新手（和不懂财经的 Codex）默认会把后三项**算漏或算错**，于是回测很漂亮、实盘亏钱。总设计师的工作就是**堵住每一个虚假收益来源**：

| 虚假收益来源 | 典型错误 | 正确做法 |
|---|---|---|
| 未来函数 (look-ahead) | 用当根 bar 的 close 出信号，又用当根成交 | 信号在 bar t 收盘确认 → 最早在 bar t+1 开盘成交 |
| 幸存者偏差 | 只回测现在还在交易的币 | 记录数据来源与退市处理 |
| 忽略手续费 | 只算价差 | maker/taker 两腿都扣，见 §1 |
| 忽略滑点 | 假设以 mid 成交 | percent 滑点 + taker 穿价，见 §2 |
| 忽略成交规则 | 任意价任意量都成交 | tick/lot/minNotional 过滤，post-only 不碰价不成交，见 §3/§4 |
| 忽略资金费率 | 合约持仓不扣 funding | 每 8h 结算，见 §6 |
| 过拟合 | 在同一段数据上调参又报告 | 样本内/外分离，参数来源写清 |

---

## 1. 手续费 (Fees)

### 规则
- **maker vs taker 必须分开**。maker = 挂单被动成交（提供流动性）；taker = 吃单主动成交（消耗流动性）。
- **一笔 round-trip 收两次费**：开仓一次、平仓一次。回测里最常见的漏算就是只扣一腿。
- 费基 = `|price × quantity|`（名义额），不是数量。
- 现货 Binance 默认约 0.1%（0.001），BNB 抵扣、VIP 等级会降。合约 taker 通常高于 maker（如 U 本位 0.02%/0.04% 量级）。**费率来源必须在 spec 里写死**（默认？VIP？BNB 抵扣？）。

### 本仓库对应
- `spot_mvp/backtest/fees.py`：`FeeSchedule(maker=0.001, taker=0.001)`，`maker_fee/taker_fee = |price*qty| * rate`。
- HftBacktest 回放里通过 `.trading_value_fee_model(maker_fee, taker_fee)` 注入（`hft_runner.py`）。
- CLI/回测参数 `--maker-fee` / `--taker-fee`（`README.md` backtest run）。
- 报告里 `summary.fees`、`costAudit.totalFeeCost`、每笔 `trades[].fees`。

### 设计 spec 时必须回答
- maker/taker 各取多少？来源？
- 策略主要产生 maker 还是 taker 成交？（post-only → maker；市价 → taker）
- 开平两腿都扣了吗？报告的 `netProfit` 是**扣费后**吗（`afterFeesReturn`）？

---

## 2. 滑点 (Slippage)

### 规则
- 滑点 = 期望成交价与实际成交价之差。来源：盘口深度不足、价格在下单到成交间移动、市价单逐档吃单。
- **市价/taker 单滑点最大**：要吃穿多档盘口，成交均价劣于最优价。
- **限价/maker 单理论无滑点**（以挂单价成交），但有**不成交风险**（价格没到）。
- 买卖方向：买入滑点使成交价**更高**，卖出使成交价**更低**——都往不利方向。

### 本仓库对应
- percent 模型：`slippageRate` 作用在成交价上。STRATEGY_PRESETS 里 `trend-follow=0.0006`、`mean-reversion=0.0005`、`breakout-swing=0.0008`（`analysis.py:41/60/79`）。
- `build_cost_audit`（`analysis.py:1256`）汇总 `totalSlippageCost` + `slippageSensitivity`（滑点敏感度扫描）。
- 每笔 `trades[].slippage` / `slippageCost`；`summary.slippage`、`summary.totalTradingCost = fees + slippage`。

### 设计 spec 时必须回答
- 用什么滑点模型（percent / 固定 tick / 深度加权）？本仓库现状是 percent，除非明确要升级。
- 买卖是否对称？taker 是否额外叠加穿价？
- 要不要做滑点敏感度分析（`slippageSensitivity`）证明策略在更差滑点下仍活？

---

## 3. 交易规则过滤 (Exchange Filters)

Binance 每个交易对有硬性下单规则，**违反直接被拒**，回测里必须同样拒绝（否则是虚假成交）。

| Filter | 含义 | 处理 |
|---|---|---|
| `PRICE_FILTER.tickSize` | 价格最小步长 | 价格**向下**取整到 tick |
| `LOT_SIZE.stepSize` | 数量最小步长 | 数量**向下**取整到 step |
| `MIN_NOTIONAL`/`NOTIONAL.minNotional` | 最小名义额 (price×qty) | 不足则**不能下单/不成交** |

### 为什么向下取整
向上取整可能超出可用余额或造成超买；交易所对超精度的价格/数量直接拒单。统一 `ROUND_DOWN` 保守且可复现。

### 本仓库对应
- `spot_mvp/backtest/filters.py`：`SymbolRules.from_exchange_info` 解析 filters；`quantize_price`/`quantize_quantity` 用 `_floor_to_step`（`ROUND_DOWN`）；`validate_notional` 判断 `price*qty >= min_notional`。
- 前端下单同理：`roundDownStep`/`roundDownPrecision`（`App.vue`）。
- exchangeInfo 来源：现货公共 REST；合约 `/fapi/v1/exchangeInfo`（`futures_gateway.py:58`）。

### 设计 spec 时必须回答
- 交易对的 tick/step/minNotional 从哪拿（exchangeInfo）、什么时候刷新？
- 回测/下单是否都过了这三道过滤？minNotional 不足的单**明确拒绝**而非静默成交？

---

## 4. 订单类型与成交假设 (Order Types & Fill Assumptions)

**回测最大的谎言在这里。** 每种单的成交条件必须写死。

| 类型 | 成交条件 | 费类 | 回测陷阱 |
|---|---|---|---|
| MARKET | 立即以对手盘成交 | taker | 别用 mid 价，要吃盘口 + 滑点 |
| LIMIT | 价格触及挂单价才成交 | 触发方式定 maker/taker | 价格没到**不成交**，别假装成交 |
| LIMIT_MAKER / post-only | 只做 maker，会 taker 就撤单 | maker | 价格穿过时该单**被拒/不成交**，不是以市价成交 |
| STOP/STOP_MARKET | 触发价到达后转市价/限价 | 视触发后类型 | 触发≠成交；触发后仍要吃盘口 |

### 成交时序铁律（防未来函数）
- 信号在 bar `t` **收盘**才确认 → 最早只能在 bar `t+1` 开盘成交。
- 用 bar `t` 的 close 出信号却用 bar `t` 的 close/open 成交 = **look-ahead**，收益虚高。
- 日内/tick 回测同理：下单时间戳 < 成交时间戳。

### 本仓库对应
- tiny-maker 策略：每步撤旧挂单，在 best bid 挂买、best ask 挂卖，**post-only**（`hft_runner.py` `run_tiny_maker_strategy`）——是**管线冒烟测试，不是盈利策略**（`README.md:126`）。
- HftBacktest 用真实盘口回放（REST 深度快照 + WS 增量 → npz），比 kline 级更接近真实成交。
- kline 级样本生成器（STRATEGY_PRESETS）是 bar 级近似，成交假设更粗——spec 里要说清用哪条路径。

### 设计 spec 时必须回答
- 用什么单型？成交条件是什么？
- 成交用哪根 bar 的什么价？有没有 look-ahead？
- post-only 单在不利价格时的行为（撤/拒/不成交）写清了吗？

---

## 5. 盈亏与绩效指标口径 (PnL & Metrics)

**口径混淆 = 报告说谎。** 每个数字都要标明是 gross 还是 net、什么基准。

| 指标 | 定义 | 本仓库 |
|---|---|---|
| gross PnL | 仅价差 | `trades[].grossPnl` |
| net PnL | 扣费扣滑点后 | `trades[].pnl`、`summary.netProfit` |
| totalReturn / netReturn / grossReturn / afterFeesReturn | 不同口径收益率，**别混** | `summary.*`（`analysis.py` enrich） |
| annualizedReturn | 年化，**365 天**基准 | `years = period_days/365`（`analysis.py:2091`） |
| sharpeRatio | 近似夏普，年化用 **√252** | `approximate_sharpe`（`analysis.py:1486`） |
| maxDrawdown / maxDrawdownAmount | 最大回撤（比例/金额） | `summary.*` |
| winRate / profitFactor / tradeCount | 胜率 / 盈亏比 / 笔数 | `summary.*` |
| costToProfitRatio | 成本占净利比 | `summary.*` |
| reliabilityScore | 可靠性评分（基于成本+执行假设） | `reliability_score_from_costs`（`analysis.py:1489`） |

> ⚠️ **两套 summary 字段别混**：回测报告用 `finalCapital/netProfit/...`；仪表盘旧 HFT 摘要用 `final_equity/net_pnl/win_rate/...`（`App.vue`）。设计新字段时对准正确那套。

### 为什么 365 vs 252
加密货币 **7×24 交易**，年化按 365 日历天。传统股票一年约 252 个交易日，夏普的 √252 是沿用传统惯例做波动率年化。**本仓库现状就是这样混用**——spec 里若涉及新指标，明确选哪个基准并说明理由，别默默改。

### 设计 spec 时必须回答
- 报告的收益是 gross 还是 net？年化/夏普基准是什么？
- 无风险利率取 0 还是别的（影响夏普）？
- 回撤用净值还是价格？

---

## 6. 合约特有 (USD-M Futures) —— 只在涉及合约时

本仓库有 U 本位合约的**公共行情**通道（`spot_mvp/futures_gateway.py`，`/api/futures/*`），签名端点 `https://demo-fapi.binance.com`。**合约下单目前未实现**——新增前先确认在范围内且不越红线（仍只能 Demo）。

| 概念 | 说明 | 设计要点 |
|---|---|---|
| 杠杆 leverage | 名义仓位/保证金倍数 | 放大盈亏与强平风险；spec 写死倍数 |
| 保证金 margin | isolated（逐仓）vs cross（全仓） | 影响强平计算，必须指明 |
| 维持保证金率 MMR | 保证金率低于此触发强平 | 分档，随名义额变化 |
| 强平价 liquidation price | 触及则被强制平仓 | 必须能算并在回测/风控里检查 |
| mark price vs last price | 强平/未实现盈亏用 **mark price**，不是最新成交价 | `premium_index` → `/api/futures/mark-price`（`futures_gateway.py:90`, `api.py:970`） |
| 资金费率 funding rate | 每 **8h** 多空互付，持仓过结算点就扣/收 | 回测持仓必须计入 funding；来源 `premiumIndex` |
| positionSide | 单向 / 双向持仓 | 影响开平逻辑 |
| reduceOnly | 只减仓不加仓 | 平仓单应带 |

### 为什么用 mark price
last price 易被瞬时插针操纵，交易所用 mark price（指数价+基差）算未实现盈亏和强平，避免恶意插针爆仓。**回测强平判定也要用 mark price 口径**。

### 设计 spec 时必须回答（合约）
- 杠杆倍数、逐仓/全仓、强平价公式与检查点？
- funding 每 8h 如何计入 PnL？费率来源？
- 用 mark price 还是 last price 算盈亏/强平？

---

## 7. 数据质量 (Data Quality)

- **时间戳**：`series.price` 的 time 必须**秒级、严格升序、唯一**（lightweight-charts 硬要求）。HFT 路径靠每秒聚合 + `last_point_per_time` 保证（`analysis.py:1040`）。
- **缺口**：K 线缺失如何处理（跳过/插值/标注）？回测别在缺口上假装连续。
- **mock 回退**：本地数据缺失时 `load_price_bars` 回退合成 mock，并在 `source.notes` 记原因、`meta.mock=true`、`dataQualityScore` 降到 92（`analysis.py:1204`）。**mock 报告不能当真实结论**。
- **数据来源**：现货公共 REST（`data-api.binance.vision` → `api.binance.com` 回退）、历史 zip（`data.binance.vision`）、合约 `fapi.binance.com`。

### 设计 spec 时必须回答
- 数据从哪来、覆盖哪段、缺口怎么办？
- 是否可能落到 mock？报告里怎么标注让人不误信？

---

## 8. 总设计师财经审查清单（把它塞进每份涉及钱的 spec）

- [ ] maker/taker 费率明确，开平两腿都扣，费率来源写清
- [ ] 滑点模型明确，买卖方向处理清楚，taker 是否叠加穿价
- [ ] tick/step/minNotional 三道过滤都过，minNotional 不足明确拒绝
- [ ] 订单类型与成交条件写死，post-only 不碰价不成交
- [ ] 无 look-ahead：信号 bar t 收盘 → 最早 t+1 成交
- [ ] PnL 口径 (gross/net) 与收益/夏普基准 (365/252) 明确
- [ ] 合约（若涉及）：杠杆/保证金/强平价/funding/mark price 全部覆盖
- [ ] 数据质量：时间戳升序唯一、缺口处理、mock 是否可能及如何标注
- [ ] 报告字段对准正确的那套 summary，未知字段前端可忽略
- [ ] 新增财经计算**配了单元测试**，用已知输入验证已知输出

# 02 · 回测与报告 Schema（Backtest）

> 回测子系统的权威参考。**核心原则：UI 不绑定引擎原始输出，只消费规范化的
> `BacktestAnalysisReport` JSON。** 接新引擎 = 产出这个 schema，或写转换器。
>
> 代码位于 `liang/backtest/`；报告构建集中在 `analysis.py`。
> 策略运行时边界以 [`../runtime-boundaries.md`](../runtime-boundaries.md) 为准。

---

## 1. 子系统文件职责

| 文件 | 职责 |
|---|---|
| `backtest/analysis.py`（2314 行） | 报告 schema 构建、指标计算、Binance kline 摄取、mock 生成、CSV 导入、导出 |
| `backtest/engine/runtime/` | 唯一标准策略运行时，承载 `ctx.*`、订单生命周期和 bar 撮合 |
| `backtest/binance_data.py` | Binance 公共数据 zip 下载（daily klines/aggTrades/trades） |
| `backtest/fees.py` | 费用常量/计算（`FeeSchedule`） |
| `backtest/filters.py` | 交易规则（tick/lot/notional）过滤（`SymbolRules`） |
| `backtest/microstructure/hftbacktest/data.py` | 已归档冻结的数据转换源码 |
| `backtest/microstructure/hftbacktest/runner.py` | 已归档冻结的回放源码 |

> **职责不是平行的两个策略运行时**：
> - `engine/runtime/` 是唯一标准策略运行时。
> - `engine/runner.py` 与 `engine/futures/runner.py` 仅为尚未迁移预设保留，已经冻结。
> - `microstructure/hftbacktest/` 已归档冻结，不实现标准 `ctx.*`，也没有活动运行入口。见 §6.3。

### 1.1 标准 runtime 的订单能力

bar runtime 支持 `MARKET`、`LIMIT`、STOP/TAKE_PROFIT 两组 market/limit
变体，以及仅回测可用的 `TRAILING_STOP_MARKET`。限价单 TIF 默认 GTC；IOC
同 bar 部分成交后余量进入 `EXPIRED`，FOK 只有在共享 bar 流动性足够覆盖全部
余量时才原子成交。observed-liquidity L1 暂不声明 trailing 能力，demo/live
能力表仍仅允许 MARKET/LIMIT。

Trailing 参数沿用 Binance 百分数口径：`callbackRate=1` 表示 1%，可选
`activationPrice`。水位和触发均使用 mark OHLC；触发后作为 taker 走既有 broker、
费用、精度、共享流动性、risk 和 account 链。为避免 OHLC 内部先后顺序的未来函数，
当前 bar 只按入 bar 前水位判断触发，未触发后才用该 bar high/low 更新下一 bar
水位；bar 内首次激活也不能在同一 bar 反转触发。详细边界见
[`../runtime-boundaries.md`](../runtime-boundaries.md)。

---

## 2. `BacktestAnalysisReport` Schema【现状 · 权威】

由 `build_analysis_report`（`analysis.py:883`，样本/Binance 路径）和
`build_analysis_report_from_hft_records`（`analysis.py:1017`，HFT 路径）产出，**两者结构一致**。
`REPORT_VERSION = "1.0"`（`analysis.py:17`）。

顶层键（`analysis.py:948`）：

```jsonc
{
  "reportId":  "btcusdt-1h-trend-follow-balanced-<start>-<end>",  // 稳定可复现
  "reportVersion": "1.0",
  "generatedAt": 1234567890,          // unix 秒
  "source": {
    "mode": "binance-download" | "mock" | "hftbacktest-replay",
    "symbol": "BTCUSDT", "interval": "1h",
    "timeRange": { "start": <unix>, "end": <unix>, "label": "YYYY-MM-DD to YYYY-MM-DD" },
    "dataFiles": [ ... ],             // 参与的数据文件
    "notes": [ ... ]                  // ANALYSIS_NOTES + fallback 说明
  },
  "strategy": {                        // 来自 STRATEGY_PRESETS 或 HFT 参数
    "id", "name", "description",
    "parameterSetId", "parameterLabel",
    "parameters": { ... }
  },
  "summary": { /* 见 §3，summarize_report 输出 + timeRange */ },
  "series": {
    "price":            [ {time,open,high,low,close,volume}, ... ],  // 秒级、升序、唯一
    "equity":           [ {time,value}, ... ],
    "equityComparison": [ ... ],   // 策略 vs 基准
    "drawdown":         [ {time,value}, ... ],
    "monthlyReturns":   [ ... ],
    "pnlDistribution":  [ {tradeId,pnl,returnPct,exitReason}, ... ],
    "markers":          [ ... ]    // 买卖点
  },
  "trades":    [ /* 见 §4 */ ],
  "orders":    [ /* build_order_records */ ],
  "positions": [ /* build_position_snapshots */ ],
  "costAudit": { /* build_cost_audit：费用/滑点审计 */ },
  "configSnapshot": { /* build_config_snapshot：可复现快照，含 id、dataQualityScore */ },
  "logs":      [ /* build_report_logs */ ],
  "meta": {
    "mock": bool,
    "engine": "analysis-schema-sample-generator" | "hftbacktest-replay",
    "downloadedFrom": "https://data.binance.vision" | "synthetic",
    "tags": [symbol, interval, strategyId, parameterSetId]
  }
}
```

> **【约束】** 加字段安全（前端忽略未知字段）；**改名 / 删字段**要同步前端回测组件（见 [03-frontend](./03-frontend.md#回测工作台组件)）。
> `series.price` 的 `time` 必须**秒级、严格升序、唯一**——lightweight-charts 的硬性要求。HFT 路径通过
> 每秒聚合 + `last_point_per_time` 保证（`analysis.py:1040`）。

---

## 3. `summary` 字段【现状】

`summarize_report`（`analysis.py:1900`）输出，`enrich_analysis_report`（`analysis.py:722`）再补齐派生字段：

| 字段 | 含义 |
|---|---|
| `initialCapital` / `finalCapital` / `netProfit` | 起始 / 期末 / 净盈亏 |
| `totalReturn` / `netReturn` / `grossReturn` / `afterFeesReturn` / `annualizedReturn` | 各口径收益率 |
| `maxDrawdown` / `maxDrawdownAmount` | 最大回撤（比例 / 金额） |
| `sharpeRatio` | 近似夏普（`approximate_sharpe`） |
| `winRate` / `profitFactor` / `tradeCount` | 胜率 / 盈亏比 / 交易数 |
| `fees` / `slippage` / `totalTradingCost` | 手续费 / 滑点 / 总成本 |
| `costToProfitRatio` | 成本占净利比 |
| `reliabilityScore` | 可靠性评分（基于成本 + 快照/延迟执行假设） |
| `avgHoldingMinutes` / `bestTrade` / `worstTrade`… | 交易质量 |
| `timeRange` | `{start,end,label}` |

> 前端 KPI 卡直接读这些键；仪表盘旧摘要读的是 **另一套** `reportSummary`（HFT 原始报告的
> `final_equity/net_pnl/win_rate/...`，见 `App.vue:309`），**不要混淆两套字段名**。

---

## 4. `trades` 记录【现状】

`enrich_trade_records`（`analysis.py:1342`）产出，单笔含：
`tradeId, entryTime, exitTime, direction, entryPrice, exitPrice, quantity, fees, slippage, pnl, returnPct, holdingMinutes, exitReason, netCapitalAfterTrade`。

CSV 导出列见 `export_trades_csv`（`analysis.py:809`）。

---

## 5. 策略预设 `STRATEGY_PRESETS`【现状】

`analysis.py:25`，四个 long-only 真指标策略（由 `backtest/engine/strategies_builtin.py` 实现）：

| id | name | behavior | 核心逻辑 |
|---|---|---|---|
| `trend-follow` | Trend Follow | trend | EMA 快慢交叉 + ADX 趋势过滤，ATR 止损 + 移动止损 |
| `mean-reversion` | Mean Reversion | mean_reversion | RSI 超卖且跌破布林下轨买入，回中轨离场 |
| `breakout-swing` | Breakout Swing | breakout | Donchian 通道突破，ATR 移动止损跟随 |
| `macd-momentum` | MACD Momentum | momentum | MACD 柱状图由负转正入场，动量转弱离场 |

参数是真实指标参数（`emaFast/emaSlow/adxPeriod/adxThreshold/atrPeriod/atrStopMult/rsiPeriod/bbPeriod/donchianLen/macdFast/...` + 成本/仓位：`capitalFraction/maxTotalExposure/makerFee/takerFee/slippageModel/slippageRate`）。

`generate_analysis_bundle`（`analysis.py:86`）：对 `strategies` 过滤后，对每个预设跑
`build_analysis_report` → `simulate_strategy` → bar 引擎，并写入 `reports/backtests/`。`strategies=None` → 全部。

> **加策略预设**分两步：(1) 在 `strategies_builtin.py` 写一个 `Strategy` 子类并 `register_strategy`；
> (2) 往 `STRATEGY_PRESETS` 追加一项（`id` 与注册 id 一致，`parameters` 提供该策略需要的指标参数）。
> 步骤见 [06 · D](./06-playbooks.md#d-加一个回测策略预设)。

---

## 6. 数据准备与来源【现状】

### 6.1 Binance 公共 K 线（UI 分析路径）

```text
POST /api/backtests/analysis/prepare-data {symbol,interval,startDate,endDate}
  → prepare_binance_klines (analysis.py:594)
  → 下载日级 zip 到 data/binance/klines/<SYMBOL>/<INTERVAL>/
  → 每个 zip 解析一次，返回 fileCount / barCount / 数据集清单
```
CLI 等价：`backtest analysis-data`（`cli.py:465`）。

`load_price_bars`（`analysis.py:2100`）：优先读本地 Binance kline，缺失/失败则**回退合成 mock**，
并在 `source.notes` 记 fallback 原因、`meta.mock=true`。

### 6.2 CSV 导入

`POST /api/backtests/analysis/upload-csv` → `import_csv_klines`（`analysis.py:334`）→
`parse_uploaded_kline_csv` 自动推断字段映射（`infer_kline_field_mapping` `analysis.py:421`）→
写标准 CSV 到 `data/csv/klines/`。

### 6.3 HftBacktest 归档

源码和历史报告保留用于参考，但 CLI 命令已撤下，执行 API 固定返回
`410 Gone`，数据中心不再列出 HFT 数据集，HftBacktest/Numba 也不属于
默认依赖。恢复前必须先明确 L2 数据质量、延迟模型和独立验收标准。

---

## 7. 目录与命名约定【现状 · 约束】

```text
data/
  binance/klines/<SYMBOL>/<INTERVAL>/   # prepare-data 下载的日级 zip
  binance/raw/<SYMBOL>-feed.jsonl        # 历史逐笔采集文件（归档）
  csv/klines/                            # CSV 导入的标准化 K 线
  hft/<SYMBOL>-*.npz                     # 历史 HFT 产物（归档）
  fund_pool.json                         # 资金池持久化
reports/
  backtests/*.json                       # 规范化 BacktestAnalysisReport（UI 消费）
  hft-raw/*                              # HftBacktest 原始 recorder 输出
  *.npz                                  # BBO probe / tiny-maker 原始输出
```

- `data/` 与 `reports/` **整个 git 忽略**（`.gitignore`）。**永不提交数据/报告。**
- 客户端看到的 path 经 `_path_for_client`（`api.py:1444`）转成相对路径，避免泄漏绝对路径。
- 报告清单为空时，`analysis_runs` 自动 `ensure_mock_reports` 生成占位（`api.py:1006`）。

---

## 8. 回测任务生命周期【现状 · 易错】

`POST /api/backtests` 的「任务」并非真异步：

1. `create_backtest`（`api.py:932`）→ `build_backtest_task`（`api.py:1193`）**同步跑完整个回测**。
2. 过程中把 `progress/log/trade/metric/completed` 事件**预生成**进 `task["events"]`。
3. 任务存内存 `BACKTEST_TASKS`（`api.py:70`），**重启即丢**。
4. `GET /{id}/stream`（`api.py:977`）只是把这批已生成事件按 SSE 顺序吐出——**不是实时进度**。
5. `GET /{id}/result`（`api.py:990`）：`status=="completed"` 才读 `reportFile`，否则 409。

> **【目标】** 若要真异步任务队列 + 实时流 + 持久化，需要重写 steps 1–4（后台 worker、
> 真进度回调、把任务落盘或入库）。当前实现足够 demo，不要误以为它已经是并发引擎。

---

## 9. 相关既有文档

`docs/backtest-ui-architecture.md` 详述了 UI 信息架构（控制栏 / 运行浏览器 / 分析画布 / 交易账本）
与前端组件拆分。本篇聚焦后端 schema 与数据链路，二者互补。

---

## 10. Bar 回测引擎 `backtest/engine/`【现状 · 核心】

专业事件驱动 K 线引擎，取代旧的玩具 `simulate_strategy`。纯 Python、无 numpy 硬依赖、确定性。

### 10.1 模块
| 文件 | 职责 |
|---|---|
| `engine/indicators.py` | 纯 stdlib 指标库：SMA/EMA/RSI/ATR/MACD/Bollinger/Donchian/ADX/VWAP/OBV/KDJ/Stochastic/CCI/StochRSI/Williams %R。**因果**：输出 i 只用 bar 0..i，warmup 位为 `None` |
| `engine/cross_section.py` | 纯截面算子 `rank` / `zscore` / `rolling_corr`；缺失输入逐点传播 `None`，不读取策略运行时或交易状态 |
| `engine/broker.py` | 执行模型：tick/lot 向下取整 + 最小名义额校验（记 `precisionLoss`）、maker/taker 费用、三种滑点模型（`percent`/`fixed`/`volume_based`，恒为逆向） |
| `engine/portfolio.py` | 现金/持仓/权益核算、单笔仓位上限、总敞口上限、加仓（均价合并）、逐笔盈亏（含 MAE/MFE/R 倍数） |
| `engine/strategy.py` | `Strategy` 基类 + `Decision` + 注册表（`register_strategy`/`create_strategy`） |
| `engine/strategies_builtin.py` | 四个内置策略（见 §5），import 即自注册 |
| `engine/metrics.py` | Sharpe/Sortino/Calmar、最大回撤及持续期、暴露度、换手率、期望值、盈亏金额比、连胜连亏 |
| `engine/runtime/universe.py` | 静态候选池 + 动态 active 子集；状态写入 `ctx.state`，变更产生 `UNIVERSE` 审计事件，开仓权限由 runtime risk 执行 |
| `engine/runner.py` | 已冻结的 Spot 兼容循环，仅供现有预设和回归基线使用 |

### 10.2 因果契约（消除未来函数）【约束】
1. 在 bar `t` 的 **close** 用截至 `t` 的指标算信号（`strategy.decide`）。
2. 该信号在 bar `t+1` 的 **open** 成交（`runner` 用 `pending` 队列延迟一根）。
3. 止损/止盈/移动止损按 bar `t+1` 的**盘中 high/low** 判定，不是只看 close。
4. 循环内**任何分支都不读 index 更大的 bar**。
> 测试 `tests/test_engine.py::test_no_lookahead_fills_at_next_open` 断言此性质；
> `test_intrabar_stop_triggers_on_low_not_close` 断言盘中触发。

### 10.3 接入 `analysis.py`
`simulate_strategy`（`analysis.py`）现在是**薄适配层**：把预设 params 映射到 `EngineConfig` +
`create_strategy`，跑 `run_backtest`，再把 `EngineResult` 映射回报告的 `equitySeries/drawdownSeries/
markers/trades` 等旧键，**并新增**：`exposureSeries`、`indicatorSeries`、`engineOrders`、`metrics`、
`totalPrecisionLoss`。引擎的高级指标经 `summary.update(metrics)` 折叠进 `summary`。

### 10.4 报告 schema 的扩展【现状】
相对旧版新增：
- `series.exposure` —— 逐 bar 仓位占比曲线
- `series.indicators` —— 各策略的指标曲线（如 `emaFast/emaSlow/adx`、`rsi/bbMid/bbLower`、`channelHigh/channelLow/atr`、`macd/macdSignal/macdHist`），供前端叠加画图
- `series.custom` —— 脚本策略通过 `record(**kwargs)` 记录的自定义研究序列；仅在
  实际记录到数据时出现。每个 façade runtime 最多 16 条，同一 bar 的同名序列取末次值，
  React 报告页在价格图下方的独立 pane 中绘制
- `engineOrders` —— 引擎逐单日志（含 `expectedFillPrice/actualFillPrice/slippageCost/precisionLoss/rejected/reason`）
- 多标的报告额外增加 `source.symbols`、`series.prices`、`perSymbol` 与
  `portfolioMetrics`；原 `series.price` 始终保留为主标的序列，组合绩效以共享账户的
  `series.equity` 为准
- `validation` —— 仅 `build_validation_report` 添加的稳健性验证块；普通报告不出现。
  支持 `dict[symbol, bars]`，walk-forward、参数/成本敏感性均按 `align_bars` 的统一时钟
  同步切片，DSR/PBO 使用组合权益逐 bar 收益，block bootstrap 对所有标的复用同一份
  块索引以保留跨标的相关性；单标的 dict 会折叠为 list，结果逐位一致
- `summary` 新字段 —— `sortinoRatio/calmarRatio/exposure/turnover/expectancy/payoffRatio/avgRMultiple/maxDrawdownDurationBars/avgWin/avgLoss/maxConsecutiveWins/maxConsecutiveLosses/precisionLoss`
- 每笔 `trades[]` 新增 —— `rMultiple/maePct/mfePct/barsHeld/entryReason`
- `meta.engine = "liang-bar-engine-v2"`，`meta.engineFeatures` 列能力

前端已消费：`BacktestKpiGrid.vue` 展示新 KPI 卡；`backtestDisplay.js` 映射新入场/出场原因；
`BacktestWizard.vue` 增加 `macd-momentum`。

### 10.5 验收【验收】
- `pytest tests/test_engine.py` 全绿（16 项：因果、盘中止损/止盈、最小名义额拒单、lot 量化精度损失、滑点方向性、成交量滑点、总敞口上限、指标正确性）。
- `pytest` 全量全绿（67 项）。
- `cd frontend && npm run build` 成功。

### 10.6 脚本研究函数边界【现状 · 约束】

- 用户脚本只允许从 `liang.backtest.engine.indicators` 与
  `liang.backtest.engine.cross_section` 使用 `from ... import ...`；运行时、网关、账户等
  其他项目模块仍由脚本加载器拒绝，纯研究函数不会绕过交易边界。
- 指标输入长度不一致、非法 period 会抛 `ValueError`；warm-up 输出 `None`。VWAP 的
  零成交量窗口输出 `None`，常数序列的震荡类指标与截面 z-score 有稳定退化值。
- `rank` 并列值取平均 percentile，单个可用标的为 `0.5`；`rolling_corr` 返回对称矩阵，
  窗口内任一缺失点输出 `None`，零方差的跨标的相关系数退化为 `0.0`。

### 10.7 动态 Universe【现状 · 约束】

- `set_universe(...)` 只声明静态候选池，首次声明后不能在运行中改成另一组；数据装载仍由
  `declared_script_universe` 在执行前完成，不允许运行时拉取新标的。
- native runtime 调用 `ctx.universe.set_active(symbols)`；脚本 façade 调用
  `set_active_universe(...)`。active 必须是候选池子集，可以为空；`context.universe` 仍返回
  静态候选池，`context.active_universe` 返回当前 active 子集。
- inactive 只限制风险增加：开仓、加仓、反手穿零后的新仓以 `symbol-not-active` 拒绝；
  不穿零的减仓和全平继续放行。行情、history 与截面计算仍覆盖所有候选标的。
- 显式 active 集合存为 `ctx.state["active_universe"]`，可从 JSON state 恢复；每次实际变化
  向报告 `events[]` 追加 `{eventType:"UNIVERSE", candidateSymbols,
  previousActiveSymbols, activeSymbols}`。从不调用时不新增 state 字段或事件，守住旧路径 parity。

### 10.8 Checkpoint 与调度缺口【现状 · 约束】

- `ctx.state.snapshot()/restore()` 只接受严格 JSON-native 值，拒绝非有限浮点、tuple、
  自定义对象、非字符串对象键与循环引用；脚本 `g` 与 `ctx.state` 是同一份持久状态。
- 标准 bar runtime 支持 `checkpoint_at=<绝对 bar/clock index>`，在该 bar 完整处理后保存
  账户、订单簿与 ID、回调消费游标、scheduler 游标、事件、报告序列前缀、mark/funding
  游标及脚本 custom series/log。非末 bar checkpoint 不做强平或挂单过期。
- `resume_from` 从下一根继续，并校验 engine/version、单/多标的模式、主标的、数据与配置
  fingerprint、scheduler 注册规格。callback 由同一策略代码重新初始化注册，不序列化；
  任意策略实例 `self.*` 不自动持久化，需续跑的用户状态必须放 `ctx.state` / `g`。
- `run_daily/run_weekly/run_monthly` 不传 `misfire` 时保留旧版逐次 catch-up；显式
  `skip` 丢弃数据缺口内触发，`fire_once` 合并补偿一次，并向报告 `events[]` 写入
  `MISFIRE`（policy/action/missedCount/firstScheduledTime/lastScheduledTime）。

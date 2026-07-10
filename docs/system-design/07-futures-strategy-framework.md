# 07 · 合约策略框架：从「写策略」到「扔进回测平台跑」

> **历史设计，已停止作为实施依据。** 其中“同一个策略直接驱动 bar runner 与
> HftBacktest”的路线已被取代。当前权威边界见
> [`../runtime-boundaries.md`](../runtime-boundaries.md)：runtime 是唯一标准策略运行时，
> HftBacktest 是隔离的微观结构重放后端，旧 Spot/Futures runner 已冻结。
>
> 本篇原始目标：把「用户写一个合约策略 → 扔进回测平台运行 → 拿到规范化报告」这条链路的**框架**定死。
> 本篇**不写具体交易策略**，只建**运行策略的地基**。策略作者（用户）以后只需实现一个接口，不碰引擎。
>
> 标签沿用本目录约定：**【现状】** 已实现可依赖；**【目标】** 本框架要新建；**【约束】** 硬规则不得违反；**【验收】** 如何自证。
> 决策依据：统一策略接口（同一策略既跑 K 线级快筛、又跑逐笔级精验）+ **完整档**合约建模（做空/杠杆/分档维持保证金/资金费/强平/部分成交/ADL）。

---

## 0. 一句话架构

```
                   ┌───────────────────────────────────────────────┐
   用户写的策略  →  │  统一策略接口 Strategy (Python, 声明式目标仓位)  │
   (只实现 decide) │  prepare(ctx) + decide(ctx) -> TargetPosition   │
                   └───────┬───────────────────────────┬───────────┘
                           │ 同一个策略对象              │
              ┌────────────▼──────────┐     ┌───────────▼───────────────┐
              │ K线级合约引擎          │     │ 逐笔级合约引擎              │
              │ engine/ (扩展现有)     │     │ hft_runner (加插拔接口)     │
              │ 快筛 / 参数扫描        │     │ 精验 / 微观结构 / 做市      │
              │ next-open 成交         │     │ 真实盘口+延迟+排队          │
              └────────────┬──────────┘     └───────────┬───────────────┘
                           │  两条路径产出同一 schema     │
                           ▼                              ▼
              ┌───────────────────────────────────────────────────────┐
              │  规范化 BacktestAnalysisReport (加合约字段, 见 §5)      │
              │  → reports/backtests/*.json → 前端工作台 (不变)         │
              └───────────────────────────────────────────────────────┘
```

**核心思想：策略作者只写一次策略，两条引擎都能跑。** 决定策略与引擎解耦的关键是**声明式目标仓位**（见 §2），而不是命令式下单。

---

## 1. 现状盘点：能复用什么，缺什么

### 1.1 已有的干净地基【现状】——直接站在它上面

| 组件 | 位置 | 能复用的部分 | 局限（合约要补） |
|---|---|---|---|
| 策略接口 + 注册表 | `engine/strategy.py` | `Strategy.prepare/decide`、`register_strategy/create_strategy` 插拔机制 | `Decision` 只有 enter/exit/hold，**只做多** |
| K 线级引擎 | `engine/runner.py` | 严格因果（t 收盘信号 → t+1 开盘成交）、bar 内 high/low 触发止损 | 只处理单个多头 lot |
| 撮合/成本 | `engine/broker.py` | maker/taker 费、三种滑点模型、tick/lot/minNotional 取整、`Fill` | 无资金费、无强平费、无 mark price |
| 组合账务 | `engine/portfolio.py` | 现金、均价、已实现/未实现、MAE/MFE/R 倍数、成交账本 | **`direction="LONG"` 写死**；`equity=cash+qty×price`（无保证金/杠杆/负仓位） |
| 绩效指标 | `engine/metrics.py` | Sharpe/Sortino/Calmar/回撤/交易统计（bar 间隔年化，365 基准） | 可直接复用，指标对多空通用 |
| 逐笔引擎 | `hft_runner.py` | HftBacktest 资产装配、`state_values`、费用模型、成交账本重建 | 策略是**手写 `@njit` 函数**，无插拔接口 |
| 合约公共行情 | `futures_gateway.py`、`/api/futures/*` | klines/depth/aggTrades/ticker24/**premiumIndex(mark price)** 已通 | **无 funding 历史、无 leverage bracket 下载**；无合约回测执行 |

### 1.2 明确的缺口【目标】——本框架要建的东西

1. **统一策略接口**：一个 `Strategy` 抽象，能表达做多/做空/杠杆/目标仓位，被两条引擎共同驱动。
2. **合约执行引擎（K 线级）**：有符号仓位、逐仓/全仓保证金、分档维持保证金率、mark price 盯市、资金费结算、强平、部分成交、ADL。
3. **合约执行引擎（逐笔级）**：给 `hft_runner` 加一个策略插拔接口，让同一个 `Strategy` 能驱动 HftBacktest（合约资产：`.linear_asset` + funding + 保证金层由我们在外层账务实现）。
4. **合约数据管线**：下载/缓存资金费率历史、mark price、leverage bracket（维持保证金分档表）。
5. **报告契约扩展**：`BacktestAnalysisReport` 增量加合约字段（做空、杠杆、保证金、funding、强平），前端可忽略未知字段。

---

## 2. 统一策略接口【目标 · 框架核心】

> **这是用户唯一要碰的东西。** 设计目标：写一次，两条引擎都能跑；表达力覆盖多空杠杆；杜绝未来函数。

### 2.1 为什么用「声明式目标仓位」而不是「命令式下单」

- **命令式**（strategy 直接调 `submit_buy_order`）会把策略和某一条引擎的 API 焊死——K 线引擎没有 `submit_buy_order`，逐笔引擎的下单还要管 order id / 撤单 / 排队。策略作者被迫懂引擎内部。
- **声明式**：策略只回答「此刻我想要的**目标仓位**是多少」（带方向和杠杆），**由引擎负责把当前仓位调到目标**（下多少单、什么价、taker 还是 maker、部分成交、拒单）。这样：
  - 同一个 `decide()` 输出，K 线引擎在 t+1 开盘用市价补齐；逐笔引擎用限价挂到盘口慢慢补。
  - 平仓/反手/加减仓全都变成「目标仓位变化」，账务逻辑统一，不会漏平。
  - 风控（杠杆上限、保证金不足）在引擎层统一拦，策略保持纯净。

### 2.2 接口定义（放 `engine/strategy.py`，扩展现有）

```python
@dataclass
class TargetPosition:
    """策略在某个决策点想要达到的目标仓位（声明式意图，引擎负责补齐）。"""
    target_fraction: float = 0.0      # 目标名义仓位 / 权益。正=多，负=空，0=平。
    leverage: float = 1.0             # 目标杠杆（1=不加杠杆）。约束见 §3 风控。
    reason: str = "signal"
    stop_pct: float | None = None     # 保护止损（相对入场，方向自适应多空）
    take_pct: float | None = None     # 止盈
    trail_pct: float | None = None    # 移动止损
    order_style: str = "taker"        # "taker"(吃单/市价) | "maker"(挂单/被动)
    limit_offset_ticks: int = 0       # maker 时相对最优价的挂单偏移（tick 数）
    indicators: dict[str, float] | None = None  # 画图用指标值

class Strategy:
    id: str; name: str; description: str
    market: str = "futures"           # "spot" | "futures"，决定可否做空/杠杆
    def prepare(self, ctx: StrategyContext) -> None: ...   # 全序列预计算指标（因果）
    def decide(self, ctx: StrategyContext) -> TargetPosition: ...  # 当前决策点的目标仓位
    def indicator_series(self) -> dict[str, list[float | None]]: return {}
```

- **`StrategyContext`**：把「当前决策点能看到的信息」封装成**引擎无关**的对象，两条引擎各自实现，但字段一致：
  - K 线级：`ctx.index`、`ctx.bar`（当前收盘 bar）、`ctx.bars`（0..index，**只读历史**）、`ctx.position`（当前符号仓位）、`ctx.equity`、`ctx.mark_price`。
  - 逐笔级：`ctx.timestamp`、`ctx.best_bid/best_ask/mid`、`ctx.depth`、`ctx.position`、`ctx.equity`、`ctx.mark_price`。
  - **两者共有**：`ctx.position`（符号数量）、`ctx.equity`、`ctx.mark_price`、`ctx.funding_rate`（当前区间资金费率）、`ctx.params`。
- **因果铁律【约束】**：`prepare` 里指标在 index i 只用 bars[0..i]（现有 `indicators.py` 已保证）；`decide` 用 t 收盘信息，引擎在 **t+1 成交**。逐笔级同理：决策时间戳 < 成交时间戳（靠 `constant_order_latency`）。**任何 decide 读到未来数据 = 框架 bug**。

### 2.3 向后兼容现有现货策略【约束】

现有 4 个内置策略用的是 `Decision(action=enter/exit)`。**不删不改它们**，加一个适配层：`enter → TargetPosition(target_fraction=+capFrac)`、`exit → TargetPosition(target_fraction=0)`。现货 `market="spot"` 时引擎拒绝 `target_fraction<0` 或 `leverage>1`（现货不能做空/加杠杆，除非用户显式改范围——见红线）。

### 2.4 用户怎么写一个合约策略（目标使用姿势）

```python
# liang/backtest/engine/strategies_futures.py （用户往这里加，或单独文件后 register）
class MyFundingCarry(Strategy):
    id = "my-funding-carry"; name = "..."; market = "futures"
    def prepare(self, ctx):
        self.ema = indicators.ema([b["close"] for b in ctx.bars], int(self.params["emaLen"]))
    def decide(self, ctx):
        # 例：资金费为正做空吃 funding，趋势向上则不逆势
        if ctx.funding_rate > self.params["fundingThresh"] and ctx.bar["close"] < self.ema[ctx.index]:
            return TargetPosition(target_fraction=-0.5, leverage=3, stop_pct=0.02, order_style="taker")
        return TargetPosition(target_fraction=0.0)

register_strategy(MyFundingCarry.id, lambda p: MyFundingCarry(p))
```

**就这些。** 用户不碰引擎、不管保证金/强平/funding/下单——全在引擎层。加策略 = 写一个类 + 注册一行 + 加一条 preset（见 §6）。

---

## 3. 合约执行引擎（K 线级）【目标 · 完整档】

> 新建 `engine/futures/`，与现有现货 `engine/` 平行；复用 `broker` 的费用/滑点/取整、`metrics`、因果 runner 骨架。**完整档**：做空 + 杠杆 + 逐仓/全仓 + 分档 MMR + mark price + funding + 强平 + 部分成交 + ADL。

### 3.1 有符号仓位与保证金账务（替换 `portfolio.py` 的多头假设）

新建 `engine/futures/position.py`：

- **符号仓位**：`position_qty` 可正可负；`entry_price` 为持仓均价；`side ∈ {LONG, SHORT, FLAT}`。反手 = 先平后开，账务分两笔。
- **保证金模式**【约束·必填】：`isolated`（逐仓，每仓独立保证金，强平只亏该仓）vs `cross`（全仓，账户余额共担）。v1 两种都要，默认逐仓。
- **权益/未实现盈亏用 mark price**，不是最新成交价（防插针）：
  - `unrealized_pnl = (mark_price − entry_price) × position_qty`（做空时 position_qty<0，自然反号）。
  - `equity = wallet_balance + unrealized_pnl`（cross）；逐仓则每仓 `isolated_margin + unrealized_pnl`。
- **初始保证金** `initial_margin = notional / leverage`；开仓要求 `available_balance ≥ initial_margin + 开仓费`。

### 3.2 分档维持保证金率 (Tiered MMR)【目标】

新建 `engine/futures/margin.py`：

- Binance 维持保证金**随名义额分档递增**（notional 越大，MMR 越高，`maintAmount` 速算额）。数据来自 leverage bracket（见 §4.3）。
- `maintenance_margin(notional) = notional × mmr_rate(notional) − maint_amount(notional)`。
- **为什么分档**：大仓位风险更高，交易所要求更多维持保证金；用错档 = 强平价算错。**必须用真实 bracket 表，不能用单一 MMR 常量**。

### 3.3 强平 (Liquidation)【目标 · 完整档核心】

- **强平触发**：`margin_ratio = maintenance_margin / equity ≥ 1`（等价：`mark_price` 触及强平价）时触发。
- **强平价公式**（逐仓，做多示意；做空对称）：
  ```
  liq_price = (entry_price × qty − isolated_margin + maint_amount) / (qty × (1 − mmr_rate))
  ```
  实现时以「令 `equity = maintenance_margin` 反解 mark_price」为准，逐仓/全仓分别推。
- **每根 bar 用 intrabar high/low 对 mark price 判定强平**（沿用现货引擎「bar 内触发止损」的机制，但比的是强平价、用的是 mark price 序列）。
- 强平后：仓位清零，扣**强平费**（taker 费率量级或更高），逐仓亏光该仓保证金，全仓可能亏到穿仓（记 `bankruptcy`）。
- **【约束】** 强平判定必须在「策略 decide 之前」每 bar 检查——策略无权阻止已触发的强平。

### 3.4 资金费率结算 (Funding)【目标】

- 永续合约**每 8h**（UTC 00/08/16）结算一次：`funding_payment = position_notional × funding_rate`。多头在费率为正时**付**给空头，反之收。
- 引擎按 mark price 计名义额，在跨越结算时间点的 bar 上结算，计入 `wallet_balance` 并累计到报告 `costAudit.totalFunding`。
- **为什么不能漏**：持仓过夜的合约策略，funding 常是盈亏的主要部分之一；漏掉 = 回测系统性偏乐观（尤其做多高费率币）。数据源见 §4.2。

### 3.5 部分成交 + ADL【目标 · 完整档】

- **部分成交**：taker 大单吃穿盘口只成交一部分——K 线级用 `volume_based` 滑点 + 「单根 bar 最多成交 bar 成交量的 X%」上限近似（可配 `maxBarParticipation`）。剩余未成交量转下一 bar 或撤单，按 `order_style` 决定。
- **ADL（自动减仓）**：极端行情对手方穿仓时，盈利方被强制减仓。K 线级用**低频近似**：仅当账户接近穿仓且行情剧烈时触发，记 `adlEvents`；v1 可先记录不强制，但**接口和字段要留好**（完整档要求覆盖，实现可分阶段，见 §7）。

### 3.6 引擎主循环（扩展 `runner.py` 因果骨架）

每根 bar 顺序（保持现货引擎的因果结构）：
1. 用 **mark price** 结算上一步 pending 目标仓位的成交（t+1 开盘）。
2. **funding 结算**（若本 bar 跨越 8h 结算点）。
3. **强平检查**（mark price 对 intrabar high/low）——先于策略。
4. 保护性止损/止盈/移动止损（对符号仓位，方向自适应）。
5. 策略 `decide(ctx)` → `TargetPosition`，与当前仓位求差 → 生成补齐订单 → 排队到下一 bar 开盘。
6. mark-to-market：`equity`、`drawdown`、`exposure`、`leverage`、`marginRatio` 落序列。

---

## 4. 合约数据管线【目标】

> 沿用现有 `binance_data.py`（zip 下载）+ `futures_gateway.py`（公共 REST）的模式，加三类合约数据。**只读公共端点，不越 Demo 红线。**

| 数据 | 来源 | 落盘 | 用途 |
|---|---|---|---|
| 合约 K 线 | `fapi.binance.com /fapi/v1/klines`（已有 gateway 方法） | `data/futures/klines/<SYMBOL>/<INTERVAL>/` | 引擎价格序列 |
| **资金费率历史** | `fapi.binance.com /fapi/v1/fundingRate` | `data/futures/funding/<SYMBOL>.json` | §3.4 funding 结算 |
| **mark price 历史** | `/fapi/v1/markPriceKlines` 或 premiumIndex 采集 | `data/futures/markprice/<SYMBOL>/<INTERVAL>/` | §3.1/§3.3 盯市与强平 |
| **leverage bracket** | `/fapi/v1/leverageBracket`（需签名，Demo 可取）或静态快照 | `data/futures/brackets/<SYMBOL>.json` | §3.2 分档 MMR |

- **【约束】** 数据缺失时的回退：mark price 缺 → 用 K 线 close 近似并在 `source.notes` 标注 + 降 `dataQualityScore`；启用 funding 时若缓存不完整且网络失败 → 明确报错，禁止按 0 继续；只有显式关闭 funding 模型的运行才使用 0。
- CLI/API 入口仿现有 `analysis-data` / `prepare-data`（`cli.py:465`、`/api/backtests/analysis/prepare-data`）加合约版。

---

## 5. 报告契约扩展【目标 · 约束：只增不改】

> `BacktestAnalysisReport`（[02-backtest](./02-backtest.md#schema)）是前端契约。**加字段安全（前端忽略未知字段），绝不改名/删字段。** 两条引擎产出同一 schema。

新增（合约专属，现货报告不含或为默认值）：

```jsonc
{
  "strategy": { "market": "futures", "leverage": 3, "marginMode": "isolated", ... },
  "summary": {
    "totalFunding": -12.34,          // 累计资金费（付为负）
    "liquidationCount": 0,
    "maxLeverageUsed": 3.0,
    "minMarginRatio": 0.18,          // 最接近强平的时刻
    "longTrades": 5, "shortTrades": 7   // 多空分别统计
  },
  "series": {
    "leverage":    [ {time,value}, ... ],
    "marginRatio": [ {time,value}, ... ],
    "funding":     [ {time, rate, payment}, ... ]
  },
  "trades": [ { "direction": "SHORT", "leverage": 3, "fundingPaid": -1.2,
               "liquidation": false, "marginMode": "isolated", ... } ],
  "costAudit": { "totalFunding": -12.34, "totalLiquidationFees": 0.0, ... },
  "meta": { "engine": "futures-bar-engine" | "futures-hft-replay" }
}
```

- `direction` 字段现货恒为 `LONG`；合约可为 `SHORT`。前端交易账本已读 `direction`，加 SHORT 只需配色/文案（见 [03-frontend](./03-frontend.md)）。
- **【约束】** 新增 series key（leverage/marginRatio/funding）时间戳仍须**秒级、升序、唯一**（lightweight-charts 硬要求）。

---

## 6. 「扔进平台跑」的完整流程【目标 · 用户视角】

这是本篇要交付的**主链路**。用户写完策略后：

```
① 写策略      在 engine/strategies_futures.py 实现 Strategy 子类 + register_strategy
② 加 preset   往 STRATEGY_PRESETS (analysis.py:25) 追加一项:
              id / name / market:"futures" / parameters{leverage,marginMode,
              makerFee,takerFee,slippageRate, ...策略参数} / behavior
③ 备数据      CLI: backtest futures-data --symbol BTCUSDT --interval 1h \
                    --start ... --end ...   (下载 K线+funding+markprice+bracket)
④ 跑快筛      K线级:  POST /api/backtests/analysis/generate-sample {strategies:[id]}
              或 CLI  backtest analysis-sample
              → 秒级出报告，扫参数、看权益/回撤/强平
⑤ 跑精验      逐笔级:  先 collect-spot-feed→prepare-hft-data (合约 feed),
              再 POST /api/backtests/analysis/run-hft {strategy:id, ...}
              → 真实盘口+延迟验证成交假设
⑥ 看报告      前端工作台 (reports/backtests/*.json) — 不变,自动多出合约字段
```

**两条路径产出同一 schema**，所以第 ⑥ 步前端零改动即可看多空/杠杆/funding（配色文案微调）。

### 要改的文件清单（给 Codex，跨层列全）

| 层 | 文件 | 改什么 |
|---|---|---|
| 策略接口 | `engine/strategy.py` | 加 `TargetPosition`、`StrategyContext`、`market` 字段；`Decision→TargetPosition` 适配 |
| 现货兼容 | `engine/strategies_builtin.py` | 不动逻辑，经适配层输出 TargetPosition |
| 合约引擎 | `engine/futures/{position,margin,liquidation,funding,runner}.py`（新建） | §3 全部 |
| 撮合复用 | `engine/broker.py` | 加强平费、可选加 funding 钩子；滑点/取整复用 |
| 逐笔插拔 | `backtest/hft_runner.py` | 加 `run_strategy_replay(strategy, ...)`：用 Python 驱动 HftBacktest 调 `decide`（njit 为可选快路，见 §8） |
| 数据 | `backtest/binance_data.py` + 新 `futures_data.py` | §4 funding/markprice/bracket 下载 |
| 报告 | `backtest/analysis.py` | `build_analysis_report*` 加 §5 合约字段；`STRATEGY_PRESETS` 支持 `market/leverage/marginMode`；`simulate_strategy` 按 `market` 分派到合约引擎 |
| API | `liang/api.py` | `BacktestHftRunRequest` 加合约参数；`/api/backtests/analysis/prepare-data` 支持 futures；（可选）新 `/api/futures-backtests/*` |
| CLI | `liang/cli.py` | 加 `backtest futures-data`；`analysis-sample` 支持合约 preset |
| 前端 | `frontend/src/components/backtest/*` | 交易账本认 SHORT；KPI 加 funding/杠杆/强平；新 series 图（可后置） |
| 测试 | `tests/` | §9 每项财经计算配已知输入→已知输出断言 |

---

## 7. 分阶段落地（Codex 一次一阶段，别一口吃完）

> 每阶段自成闭环、可验收、`pytest` 全绿再进下一阶段。

- **阶段 0｜接口地基**：`TargetPosition/StrategyContext/market`，现货适配层。验收：现有 4 策略经新接口跑出**与改造前逐字节一致**的报告（回归保护）。
- **阶段 1｜合约 K 线引擎（无 funding/强平）**：符号仓位 + 杠杆 + 逐仓保证金 + mark price 盯市。验收：一个做空策略能开空、平空、盈亏用 mark price、report 出 `direction:SHORT`。
- **阶段 2｜强平 + 分档 MMR**：leverage bracket 下载 + 强平价 + intrabar 强平。验收：构造必爆场景，`liquidationCount≥1`、强平价与手算一致。
- **阶段 3｜资金费率**：funding 下载 + 每 8h 结算。验收：持仓跨结算点，`totalFunding` 与手算一致。
- **阶段 4｜逐笔引擎插拔**：`hft_runner` 加 `run_strategy_replay`，同一策略跑逐笔。验收：tiny-maker 用新接口重写，输出与旧 `run_tiny_maker_strategy` 一致。
- **阶段 5｜部分成交 + ADL + 全仓**：完整档补齐。验收：部分成交/ADL 事件被记录，全仓与逐仓强平差异正确。
  - **账务收敛约束**：阶段 5 必须以 L1 `ObservedFuturesAccount` 已覆盖的 one-way/hedge 能力边界为基准，收敛现有 `FuturesAccount` 与 `ObservedFuturesAccount` 的公共账务内核或明确适配边界；不得为部分成交、ADL 或 cross 再新增第三套平行钱包。这里的“基准”指能力与事件语义，不要求直接复用当前 L1 实现。
- **阶段 6｜前端合约视图**：SHORT 配色、funding/杠杆/强平 KPI 与图。

### 实施进度（换会话先读这张表；每完成一步就更新）

> 本表是合约回测的**唯一进度真相**。新会话读它即知做到哪、下一步做什么，不必重新扫全项目。

| 阶段 | 状态 | 备注 |
|---|---|---|
| 0 接口地基（`TargetPosition`/`StrategyContext`/`market` + 现货适配层 + 零回归测试） | ✅ 完成 | `engine/strategy.py` 加三件套 + `decision_to_target`；现货 runner 未动，`test_futures_engine.py::test_spot_report_untouched_by_futures_fields` 守回归 |
| 1 合约 K 线引擎（符号仓位/杠杆/逐仓/mark price，无 funding/强平）+ 最小前端看 SHORT | ✅ 完成 | 新建 `engine/futures/{position,runner,strategies_futures}.py`；`analysis.simulate_strategy` 按 market 分派 + `_augment_futures_report` 只增字段；两 preset `futures-ma-cross`/`futures-breakout-ls`；数据暂复用 `load_price_bars`，`mark_price≈close` |
| 2 强平 + 分档 MMR（leverage bracket 下载） | ⬜ 未开始 | **下一步**。account 已留 `liquidation_count`/`total_funding` 钩子；强平判定要先于 `strategy.decide`（§3.3） |
| 3 资金费率（funding 下载 + 按 symbol 周期结算） | ✅ 完成 | `/fapi/v1/fundingRate` 分页缓存、`fundingInfo` 周期元数据、两条 runner 共用结算、`FUNDING` 事件、trade `fundingPaid` 与报告 `totalFunding` 已接通；阶段 A 暂用当前 bar open 近似 mark |
| 4 逐笔引擎插拔（`hft_runner.run_strategy_replay`） | ⬜ 未开始 | 统一接口 `decide(ctx)->TargetPosition` 已就绪，可驱动逐笔 |
| 5 部分成交 + ADL + 全仓 cross | ⬜ 未开始 | 现单仓 all-or-nothing、仅 isolated |
| 6 前端合约完整视图（funding/杠杆/强平 KPI 与图、wizard 合约配置步） | ⬜ 部分 | 已做：交易表 SHORT 过滤 + 图表 marker 按 LONG/SHORT 方向（开多/开空/平多/平空）。待做：KPI/series 图/wizard 合约步 |

---

## 8. 关键设计难点与决议

### 8.1 numba `@njit` 与 Python 策略接口的冲突【重要】

现有逐笔策略是 `@njit` 函数（`hft_runner.py`），**njit 里不能调用普通 Python 对象的方法**——而统一策略接口是 Python 类。决议：

- **默认路径**：逐笔引擎用**纯 Python** 驱动 HftBacktest（`hbt.elapse` / `hbt.depth` / `submit_*` 都能在 Python 层调，njit 只是性能优化不是必需）。这样**同一个 Python `Strategy` 两条引擎通吃**，是本框架的核心妥协——牺牲一点逐笔速度换「写一次到处跑」。
- **可选快路【目标·后置】**：对性能敏感的高频做市策略，允许作者额外提供一个 `@njit` 内核（signature 固定），逐笔引擎检测到就走快路。**非必需**，v1 不做，接口预留。
- **【约束】** 不允许为了 njit 把统一接口拆成两套——那会让用户写两遍策略，违背框架目标。

### 8.2 现货引擎既有报告必须零回归【约束】

阶段 0 的验收是「现有 4 策略输出逐字节不变」。做法：把现货路径也走 `TargetPosition`，但用适配层保证语义等价，并用现有 `tests/test_backtest_helpers.py` + 新增快照测试锁死。**任何现货报告漂移都算 bug。**

### 8.3 mark price vs last price 一以贯之【约束】

盈亏、保证金率、强平**一律用 mark price**；成交价用「盘口/开盘价 + 滑点」。两者不能混——混了强平会被 last price 插针误触发，正是 mark price 要防的。见 [finance-quant.md §6](../../.claude/skills/chief-architect/references/finance-quant.md)。

---

## 9. 财经正确性验收清单【验收 · 涉及钱逐条打勾】

对照 `chief-architect` skill 的 `references/finance-quant.md §8`，合约专项补充：

- [ ] 做空盈亏符号正确：价格跌，空仓 `unrealized_pnl>0`
- [ ] 杠杆放大盈亏与保证金：`initial_margin = notional/leverage`，杠杆越高强平价越近
- [ ] 分档 MMR 用真实 bracket，不是单一常量；跨档时 MMR 跳变正确
- [ ] 强平价手算与引擎一致（逐仓/全仓分别验）；强平用 mark price + intrabar high/low
- [ ] 强平先于策略 decide，策略无法阻止
- [x] funding 按 symbol 周期结算，方向正确（多头正费率付钱），`totalFunding` 手算一致
- [ ] maker/taker 分开，开平两腿都扣，强平额外扣强平费
- [ ] 盈亏/保证金/强平用 mark price，成交价用盘口+滑点，两者不混
- [ ] 无未来函数：decide 用 t 收盘/当前时间戳，成交在之后
- [ ] 数据缺口（funding/markprice 缺失）显式标注 + 降 dataQualityScore，不静默乐观
- [ ] 报告只增字段不改名；新 series 时间戳秒级升序唯一
- [ ] 现货既有报告零回归

---

## 10. 绝对红线（继承项目，本框架不得越）【约束】

- **只回测 + Demo 模拟**：本框架是**回测**框架，不接实盘/主网合约下单。合约 Demo 签名端点 `https://demo-fapi.binance.com` 仅用于（若将来做）模拟下单，**回测只读公共行情**。禁实盘/主网/真实账户，除非用户显式改范围（`AGENTS.md`）。
- 前端不直连 Binance；合约公共 REST 只经 `BinanceFuturesPublicRestGateway`。
- `data/`、`reports/` 永不入库。
- 详见 [05-conventions](./05-conventions.md#硬约束)。

---

## 11. 相关文档

- [00-overview](./00-overview.md)（架构总览）· [02-backtest](./02-backtest.md)（报告 schema 权威）· [05-conventions](./05-conventions.md)（硬约束）· [06-playbooks](./06-playbooks.md)（分步操作）。
- `chief-architect` skill：`.claude/skills/chief-architect/`——本篇的财经正确性依据是其 `references/finance-quant.md`（费用/滑点/funding/保证金/强平/mark price 逐条 why）。
- **交给 Codex 实施时**：用 `chief-architect` skill 的 `references/spec-template.md`，把本篇 §6 文件清单 + §9 财经清单填进模板，一阶段一份 spec。

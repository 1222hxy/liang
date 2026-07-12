# 研究工作台补全实施计划（阶段 0 + A–F）与验证套件前端设计

> 状态：**阶段 0、A、B、C、D、E 已完成；下一阶段 F（2026-07-12）**
>
> 目标：把"个人量化策略研究工作台"从 ~85% 的策略编写层补到研究闭环可日常使用。
> 阶段字母为**本文档局部命名空间**（与 ctx/11 的 A–F、doc 11 的 G–L 无关）。
> 排序按研究价值优先：先补写策略时会实际撞到的墙（record/指标/多标的验证/动态 universe），
> 实盘前置项（checkpoint/misfire）放最后。每阶段独立可交付、pytest 全绿再进、零回归。

## 总原则

1. 沿用既有边界：交易访问只经交易所适配器；回测只读公共行情；报告字段**只增不改**。
2. 每阶段有确定性测试；`build_analysis_report` 单标的输出保持逐字节 parity。
3. 前端阶段（G）吃的是既有 API，可与后端阶段并行。

---

## 阶段 0：G–L 整改收口（前置，必须最先做）

实施状态：**已完成**，提交 `4ec88c6`；完整 Python 测试 `551 passed`。

目标：把压在工作区的多标的整改落袋，修掉 2026-07-12 审出的 4 个逻辑问题。

1. `runner.py` entry_index 回填后，match 平仓与强平路径统一换算成**每标的源索引**再传
   `close/liquidate`（消除 `barsHeld`/`exitIndex` 混用时钟索引与源索引）。
2. `risk.py` 总敞口检查的限额基数从 `wallet_balance` 改为 `equity`（与 `target_quantity`
   及 `max_total_exposure` "notional/equity" 语义一致）；存量仓位统一按 mark 计价。
3. 反手订单敞口按"成交后净敞口"口径计算，替代"现仓全额 + 翻转增量"的重复计算。
4. `generate_analysis_bundle` 多标的分支按 `any(market=="futures")` 门控
   `include_funding/mark/brackets/rules`，纯现货 universe 不再强拉 USD-M 端点。
5. 顺手：`fetch_futures_exchange_rules` 缓存损坏时重拉覆盖而非永久抛错；
   `liquidate_all` 删除未取整的 `netCapitalAfterTrade` 死写。

验收：新增回归测试覆盖 1–4 各一条（稀疏时间线 barsHeld、浮盈下单不误拒、反手不误拒、
现货多标的可跑）；全量 pytest 绿后**提交** G–L 整改 + 本阶段修复。

## 阶段 A：`record()` 自定义研究序列

实施状态：**已完成**。后端 façade/report 定向测试 `33 passed`；前端 Zod 契约与
lightweight-charts 附加 pane 定向测试 `2 passed`，TypeScript typecheck 通过。

目标：策略中间变量（信号强度、阈值、自定义指标）可进报告可视化——研究体验最大单点提升。

1. façade namespace 增加 `record(**kwargs)`（对齐聚宽/zipline 习惯）；每次调用按当前
   bar 时间落点，同名序列追加。
2. runtime 收集为 `{name: [{"time", "value"}]}`，挂到报告 `series.custom`（只增字段）。
3. 上限保护：序列数 ≤16、每序列点数 = bar 数（同 bar 重复调用取末次），防报告膨胀。
4. 前端报告"价格与信号"tab 支持把 custom 序列叠加为折线（lightweight-charts 附加 pane）。

本阶段不做：绘图样式 DSL（颜色/子图指定），前端统一默认样式。

验收：脚本 record 两条序列，逐位确定性复现；不 record 的报告输出逐字节不变。

## 阶段 B：指标库扩充 + 跨标的截面算子

实施状态：**已完成**。新增指标与截面算子金标、引擎既有指标回归、脚本安全导入定向测试
`47 passed`；只开放两个纯研究模块的精确 `from ... import ...`，其余项目模块继续拒绝。

目标：多标的/量价策略不再手搓基础件。

1. `engine/indicators.py` 增：VWAP、OBV、KDJ(Stochastic)、CCI、StochRSI、
   Williams %R（纯 stdlib，风格对齐现有 sma/ema：前置 None + 全量列表）。
2. 新建 `engine/cross_section.py`：`rank/zscore/rolling_corr`，输入
   `dict[symbol, list[float]]`，按统一时钟对齐、stale 点传播 None。
3. `ctx.data` / façade `history` 保持不变——指标是纯函数库，策略侧 import 使用；
   preset 策略可选接入（不强制）。

本阶段不做：TA-Lib 兼容层、numpy 加速。

验收：每个指标对手算金标精确匹配（含边界：period>len、常数序列）；截面算子对
稀疏对齐 fixture（BTC/ETH 错开时间线）行为确定。

## 阶段 C：多标的验证套件

实施状态：**已完成**。统一时钟折切、组合权益统计、同步 block bootstrap、单标的
dict/list parity 与两标的 API/SSE 冒烟均已覆盖；阶段 C 验证链路定向回归 `143 passed`。

阶段 A+B+C 累计验收（2026-07-12）：Python 全量 `564 passed`；React/Vitest 全量
`14 passed`；`npm run lint`、`npm run typecheck`、`npm run build` 全部通过。

目标：多标的策略也能过 walk-forward/热图/蒙卡/DSR-PBO——当前研究流程最大断点。

1. `run_validation` / `build_validation_report` 接受 `dict[symbol, bars]`；折切分与
   块采样一律在**统一时钟**上做（复用 `align_bars` 的 timeline），再按 symbol 切片。
2. 统计口径：一律用**组合权益曲线**（报告 `equitySeries`）的逐 bar 收益率，
   walk-forward 的 IS/OOS 网格搜索按时钟切 bars 后喂多标的引擎。
3. 蒙卡三方法的多标的语义：成交顺序打乱、交易重采样直接可用（交易已含 symbol）；
   块 bootstrap 对**所有 symbol 用同一块索引序列**同步采样（保留跨标的相关性）。
4. 单标的 dict 路径与既有 list 路径结果 parity（同数据两种入参逐位一致）。

本阶段不做：组合级 CPCV、按 symbol 分层的独立蒙卡。

验收：parity 测试 + 同步块采样白盒验证（两 symbol 的块切片索引完全一致）+
多标的端到端 `POST /api/backtests/validate` smoke。

## 阶段 D：动态 universe（候选池模式）

实施状态：**已完成**。静态候选池、native `ctx.universe.set_active`、脚本
`set_active_universe`、inactive 开仓/flip 风控、平仓放行、JSON state 恢复与
`UNIVERSE` 审计事件均已覆盖；runtime/live/L1/多标的相关定向回归 `260 passed`。

目标：调仓期换池子的策略写得出来，同时不动数据预载边界。

1. `set_universe` 语义扩展为**静态候选池**声明（数据仍按候选池全量预载，
   `declared_script_universe` 静态解析不变——保持可分析性）。
2. 新增 `ctx.universe.set_active(symbols)` / façade `set_active_universe(...)`：
   在候选池内动态启停；未激活标的照常喂数据（可读、可算指标），但**开仓单被
   risk 引擎以 `symbol-not-active` 拒绝**（减仓/平仓不拦）。
3. 激活状态入 `ctx.state`，事件流记 `UNIVERSE` 事件供报告审计。

本阶段不做：运行时增删候选池成员（那要动数据层）、按流动性自动选股。

验收：轮动策略（每月激活 top-1）确定性回放；未激活标的下单拒绝原因稳定；
不调用 set_active 时行为与现状逐字节一致。

## 阶段 E：订单类型面补全

实施状态：**已完成**。核验并保留既有 GTC/IOC/FOK 状态机；新增 bar-only
`TRAILING_STOP_MARKET`、mark OHLC 传递和保守 prior-watermark 规则；live/L1
能力表未扩大。runtime/order/L1/live/risk/façade/scheduler 定向回归 `184 passed`，
Ruff 通过。

目标：回测撮合语义对齐币安常用面。

1. TIF：核验既有 `time_in_force`（GTC 默认 / IOC / FOK）；IOC 同 bar 可部分成交、
   余量进入终态 `EXPIRED`，FOK 在共享流动性不足时零成交并原子过期。
2. `TRAILING_STOP_MARKET`：新增 `callback_rate` / `activation_price`（dict façade 同时
   接受 `callbackRate` / `activationPrice`），对齐 Binance 百分数语义和 0.1–10 范围；
   以 mark 高低水位回撤触发，触发后按 taker 市价路径撮合，与既有仓位 bracket
   `trail_pct` 并存不冲突。
3. OHLC 内部路径不明时采用 prior-watermark 规则：本 bar 只按入 bar 前水位判断，
   未触发后才更新下一 bar 水位；bar 内首次激活不能同 bar 反转触发。
4. live 路径能力表**不变**（仍只 MARKET/LIMIT），差异继续由
   `OrderValidationCapabilities` 表达。

本阶段不做：post-only、iceberg、GTX。

验收：既有 IOC 部分成交与 FOK 零成交金标继续通过；新增 SELL/BUY trailing 手算
触发价、activation、跨 bar 部分成交、runner mark 数据传递，以及 live/L1 拒绝能力
扩张测试；既有订单状态机零回归。

## 阶段 F：`ctx.state` checkpoint + 调度 misfire（实盘前置）

实施状态：**已完成**。`ctx.state` 已提供 strict JSON snapshot/restore；标准 runtime
可在单标的或稀疏多标的任意非末 bar 边界保存并用 fresh strategy 实例恢复，账户、
订单、ID、回调游标、调度游标、报告前缀与脚本 `g`/custom series 均逐位一致；显式
`skip`/`fire_once` 已接入 daily/weekly/monthly façade 并写入 `MISFIRE` 审计事件。

目标：同一份策略未来能在实时环境中断续跑；回测先把语义定死。

1. `ctx.state` 增 snapshot/restore（JSON-safe 校验，拒绝不可序列化值并给出稳定错误）。
2. runner 支持从 checkpoint（bar 游标 + state + 订单簿 + 账户）恢复并逐位续跑。
3. scheduler misfire 策略显式化：`run_daily(..., misfire="skip"|"fire_once")`，
   数据缺口跨过触发点时按声明行为补偿，事件流记 `MISFIRE`。

验收：任意 bar 断点保存-恢复后与一次性跑完逐字节一致；misfire 两种策略对
带缺口 fixture 行为确定。

---

## 阶段 G：验证套件前端（可与 A–F 并行）

现状：新 React 前端（`liang-quant-console`）报告详情页已有"稳健性验证"tab，
`ValidationPanel` 为占位实现（平铺 key-value）；`lib/api` 已接
`POST /api/backtests/validate` + SSE + `useValidateBacktestMutation`。
本阶段 = 把占位换成真设计，**不需要后端改动**。

### G1 入口与任务流

- 报告详情页头部加"运行稳健性验证"按钮（复用 `useValidateBacktestMutation`）；
  发起后落 tasks 页任务卡，SSE 按 cost/walkForward/paramSensitivity/monteCarlo/
  overfitting 五阶段显示进度；完成后 toast + 跳转新验证报告。
- 验证 tab 空态保留现有 Alert 引导文案，附"运行验证"按钮。

### G2 组件结构

```
features/reports/validation/
  validation-panel.tsx        # 编排五区 + 部分态（某块缺失只隐藏对应卡）
  scorecard.tsx               # 评分卡行
  walkforward-folds.tsx       # 折视图
  param-heatmap.tsx           # 参数热图
  montecarlo-distribution.tsx # 蒙卡分布
  cost-curves.tsx             # 成本敏感性曲线
src/schemas/validation.ts     # validation 块 zod schema（宽松解析，未知字段忽略）
```

### G3 五区设计

1. **评分卡行**（4 个 stat tile，sm:grid-cols-2 lg:grid-cols-4）：
   DSR、PBO、OOS 一致性、高原评分。每卡：主数值 + 阈值语义色
   （DSR≥0.85 success / 0.5–0.85 warning / <0.5 destructive；PBO 反向）+
   hover tooltip 一句话口径解释 + `validation.config` 的 seed/trials 角标。
2. **Walk-forward 折视图**：顶部时间轴条带图（每折 IS 段/OOS 段/purge 间隙三色）；
   下方 recharts 分组 BarChart 每折 IS vs OOS 指标对比，折卡片展示该折选中参数。
3. **参数热图**：1 轴 → 水平 BarChart；2 轴 → CSS grid 色块矩阵
   （recharts 无原生 heatmap，不引第三方库），发散色阶（负分→destructive 系、
   正分→success 系、0 中性），单元格 hover 显示参数组合 + 分数，
   角落徽标 plateauScore。
4. **蒙卡分布**：方法切换（Select：tradeOrderShuffle/blockBootstrap/tradeResample）
   + 指标切换；直方图 BarChart + p05/p50/p95 ReferenceLine，卡片头显示三分位数值。
5. **成本敏感性**：fee/slippage 两张 LineChart（x=成本水平，y=Sharpe 与总收益双序列），
   ReferenceDot 标注当前回测配置所在点；存在 startShift/slippageModel curve 时追加。

### G4 约束与验收

- 图表统一走 recharts + 主题 CSS 变量（暗/亮双模式可读）；数字格式化复用
  `lib/format.ts`；所有解析经 zod，后端加字段不崩。
- vitest：五个子组件各一条 golden-数据渲染测试 + 空态/部分态；
  playwright：mock 数据源跑通"运行验证 → 进度 → 验证 tab 五区可见"冒烟。
- 验收：用真实单标的验证报告（阶段 C 前）人工核对五区数值与后端 JSON 一致；
  `npm run build`、`typecheck`、`lint` 全绿。

---

## 阶段验收门（沿用 ctx/11）

1. 每阶段跑新增定向测试；累计 2–3 阶段后跑全量 pytest，涉及前端时同步跑完整
   vitest/build/typecheck/lint，并提交这一批阶段成果。
2. 报告契约只增不改；单标的输出 parity 是常驻守卫。
3. 更新本文状态行与相关专题文档；必要时可按风险动态提前完整回归与提交。

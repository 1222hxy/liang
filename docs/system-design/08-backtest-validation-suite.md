# 08 · 回测验证套件：从「跑出一条曲线」到「防自己骗自己」

> **本篇是权威设计 + 实施规格。** 目标：在现有回测引擎**外面**套一层「实验编排」，把回测从"一个数字"升级成"一次有统计效力的实验"。
> **不碰引擎内核**（`run_backtest` / `run_futures_backtest` 一行不改），只在它们之上做多次运行、切片、扰动、聚合。
> 标签沿用本目录约定：**【现状】** 已实现可依赖；**【目标】** 本套件要新建；**【约束】** 硬规则；**【验收】** 如何自证。
> 依赖顺序：**建议在合约阶段 2/3（强平/funding，见 [07](./07-futures-strategy-framework.md) 进度表）收完后再做本篇**——那是*正确性*，本篇是*可信度*，正确性没到位时验证也没意义。但本篇与合约引擎解耦，可独立推进。

---

## 0. 一句话架构

```
                        ┌─────────────────────────────────────────────┐
   一个策略 + 参数空间 → │  验证编排层 ValidationRunner (新建)           │
                        │  切时间 / 扫参数 / 扰动成本 / 重采样            │
                        └───────┬──────────────────────┬──────────────┘
                                │ 每个 cell 调一次       │
                   ┌────────────▼──────────┐  ┌─────────▼──────────────┐
                   │ run_backtest          │  │ run_futures_backtest    │
                   │ (现货, 不改)          │  │ (合约, 不改)            │
                   └────────────┬──────────┘  └─────────┬──────────────┘
                                │  N 份 EngineResult      │
                                ▼                         ▼
                   ┌───────────────────────────────────────────────────┐
                   │  聚合成 ValidationReport (report.validation 增量块) │
                   │  → 前端"验证"视图 (walk-forward / 热图 / 分布 / 过拟合评分) │
                   └───────────────────────────────────────────────────┘
```

**核心思想：单次回测的一个 Sharpe 是无意义的。** 专业性 = 回答「这条 alpha 是真的，还是我在这段数据、这组参数上拟合出来的？」本套件把这句话变成可计算的指标。

---

## 1. 现状盘点：能复用什么，缺什么

### 1.1 已有地基【现状】——直接站在它上面

| 组件 | 位置 | 复用点 |
|---|---|---|
| 引擎入口 | `engine/runner.py::run_backtest`、`engine/futures/runner.py::run_futures_backtest` | 幂等、纯函数式（bars+strategy+config → result），天生适合被批量调用 |
| 编排/报告 | `analysis.py::generate_analysis_bundle` / `build_analysis_report` / `simulate_strategy` | 已有"选 preset → 跑 → 写 JSON"链路，本套件是它的多次版 |
| 参数集 | `analysis.py::STRATEGY_PRESETS` | 参数空间的种子；扫参数在其基础上 grid |
| 数据切片 | `analysis.py::load_price_bars` | 按 start/end 切 IS/OOS 窗口 |
| 指标 | `engine/metrics.py`（Sharpe/Sortino/Calmar/回撤…） | 每个 cell 的绩效直接复用；本篇只加*分布*与*校正* |
| 报告契约 | `BacktestAnalysisReport`（dict，只校验 `summary`+`trades`） | 加 `validation` 块安全（前端忽略未知字段） |
| 前端工作台 | `components/backtest/BacktestWorkbench.vue` 多 tab | 加一个"验证"tab，复用图表组件 |

### 1.2 明确的缺口【目标】——本套件要建

1. **样本外验证**：Walk-forward / 锚定滚动 / 组合式净化交叉验证（CPCV，带 purge+embargo）。
2. **参数稳健性**：参数网格 → OOS 指标热图 + 高原检测（robust=宽高原，fragile=尖峰）。
3. **假设敏感性**：费/滑点 ×k、起始日平移、数据扰动下结论是否存活。
4. **蒙特卡洛稳健性**：成交顺序打乱 / bar 收益块 bootstrap / 交易重采样 → maxDD、CAGR、Sharpe 的**分布**与置信区间。
5. **过拟合量化**：Deflated Sharpe Ratio、PBO（回测过拟合概率）、多重检验校正。
6. **前端验证视图**：把上面五项可视化，一眼看出"稳"还是"拟合"。

---

## 2. 核心理念：回测是统计实验，不是一个数字【目标 · 思想】

- **单次回测 = 一次抽样**。样本量小、噪声大、还被你反复挑选过。直接看它的 Sharpe 等于看一次抛硬币。
- **专业做法是回答三个问题**：
  1. 换一段没见过的数据还成立吗？（→ §3.1 样本外）
  2. 参数动一点就崩吗？（→ §3.2 稳健性）
  3. 我试了多少次才挑出这个结果？（→ §3.5 过拟合校正）
- **【约束】** 本套件产出的头等指标不是"收益率"，而是 **PBO / DSR / OOS 一致性 / 分布置信区间**。收益率是被这些指标"打折"后才可信。

---

## 3. 验证方法【目标 · 逐项规格】

> 每项都是「多次调用引擎 + 聚合」，新建 `spot_mvp/backtest/validation/`（与 `engine/` 平行）。

### 3.1 样本外 / Walk-forward【目标 · 头等】

新建 `validation/walkforward.py`：

- **锚定 / 滚动窗口**：把 [start,end] 切成 K 段；每段用前段（IS）优化参数、当段（OOS）验证。产出每段 IS vs OOS 指标对。
- **CPCV（组合式净化交叉验证）**：多折训练/测试组合，**purge**（剔除跨越训练/测试边界、指标有重叠的样本）+ **embargo**（测试段后再空一小段），杜绝信息泄漏。这是 López de Prado 对时间序列 CV 的标准修正。
- **产出**：`walkForward.folds[]`（每折 IS/OOS 指标、参数）、`oosConsistency`（OOS 与 IS 绩效的衰减比、方向一致率）。
- **【约束】** 折与折之间**不得泄漏**：OOS 段绝不参与该段参数选择；purge/embargo 必须实现，不能只是简单切片。

### 3.2 参数稳健性热图【目标】

新建 `validation/sensitivity.py`：

- 在 `STRATEGY_PRESETS` 参数基础上，对 1–2 个关键参数做网格；每格跑一次，取 **OOS**（非 IS）指标。
- **高原检测**：稳健策略在参数空间是一片**宽高原**（邻格绩效接近）；过拟合是**孤立尖峰**。产出 `paramSensitivity.grid[]` + `plateauScore`（邻域方差/梯度）。
- **【约束】** 热图用 OOS 指标，不是 IS——否则只是在展示过拟合本身。

### 3.3 成本 / 假设敏感性【目标 · 便宜的高价值】

新建 `validation/stress.py`：

- 对同一策略跑多遍，每遍改一个假设：`fee×{1,1.5,2}`、`slippage×{1,2}`、起始日 `±N bars`、滑点模型切换。
- 产出 `costSensitivity.curves[]`：净收益/ Sharpe 随成本倍数的曲线。**很多 alpha 就死在这一步**——费翻倍就归零 = 边缘太薄。
- 复用 `simulate_strategy` 的 `CostModel` 装配，只改入参。

### 3.4 蒙特卡洛稳健性【目标】

新建 `validation/montecarlo.py`：

- 三种重采样（可配）：
  1. **成交顺序打乱**：保留每笔 PnL、打乱顺序 → maxDD 分布（回撤对顺序极敏感）。
  2. **bar 收益块 bootstrap**：对价格收益做 block bootstrap（保留自相关）→ 重跑 → 绩效分布。
  3. **交易重采样**（有放回）→ 期望收益/ Sharpe 分布。
- 产出 `monteCarlo.{metric}.{p05,p50,p95}` 置信区间 + 直方图数据。**把一条曲线变成一个分布**。
- **【约束】** 需要确定性：随机种子入 `configSnapshot`，同种子同输出（可复现）。

### 3.5 过拟合量化【目标 · 头等】

新建 `validation/overfitting.py`：

- **Deflated Sharpe Ratio (DSR)**：用尝试次数 N、收益偏度/峰度校正观测 Sharpe，得"这个 Sharpe 有多少概率是真的非零"。需要全局记录**本次实验试了多少组**（多重检验计数）。
- **PBO（Probability of Backtest Overfitting）**：用 CSCV——把数据切多块、组合成多个 IS/OOS 划分，统计"IS 最优参数在 OOS 掉到中位数以下"的频率。PBO≈0.5 = 纯过拟合；越低越可信。
- 产出 `overfitting.{deflatedSharpe, pbo, trials, minTRL}`。
- **【约束】** N（试验次数）必须**如实统计**，包括扫参数、多策略。谎报 N=1 会让 DSR 假性乐观——这是自欺的重灾区。

---

## 4. 报告契约扩展【目标 · 只增不改】

在 `BacktestAnalysisReport` 加**一个** `validation` 顶层块（现有单次报告不含此块，前端忽略未知字段）：

```jsonc
{
  "validation": {
    "method": "walk-forward+cpcv+montecarlo",
    "trials": 128,                          // 多重检验计数，喂给 DSR
    "walkForward": { "folds": [ {"is":{...},"oos":{...},"params":{...}} ],
                     "oosConsistency": 0.62, "oosDecay": 0.38 },
    "paramSensitivity": { "axes": ["emaFast","emaSlow"], "grid": [...], "plateauScore": 0.71 },
    "costSensitivity": { "curves": [ {"axis":"fee","x":[1,1.5,2],"sharpe":[...]} ] },
    "monteCarlo": { "maxDrawdown": {"p05":..,"p50":..,"p95":..},
                    "cagr": {...}, "histograms": {...} },
    "overfitting": { "deflatedSharpe": 0.41, "pbo": 0.18, "minTRL": 14 }
  }
}
```

- **【约束】** 新增时间序列（热图/直方图）时间戳仍须秒级升序唯一（lightweight-charts 硬要求）；分布类用数值 bins，不用时间轴。
- 单次回测报告**不变**（零回归）；`validation` 只在走验证编排时出现。

---

## 5. 接入：CLI / API / 前端【目标】

| 层 | 文件 | 加什么 |
|---|---|---|
| 编排 | 新 `validation/runner.py::run_validation(strategy, param_space, splits, mc_config)` | 顶层入口：产出 `validation` 块 |
| 报告 | `analysis.py` | `build_validation_report(...)`：复用 `build_analysis_report` 的基础报告 + 挂 `validation` 块 |
| API | `spot_mvp/api.py` | 新 `POST /api/backtests/validate`（异步任务，复用现有 `BACKTEST_TASKS` + SSE 进度，验证很慢要流式进度） |
| CLI | `spot_mvp/cli.py` | `backtest validate --strategy <id> --walk-forward K --mc 1000 --param-grid ...` |
| 前端 | `components/backtest/` | 新增 `BacktestValidationPanel.vue`：walk-forward IS/OOS 对比、参数热图、蒙卡分布直方图、过拟合评分卡（PBO/DSR 红黄绿）。复用现有图表组件 |

- **【约束】** 验证跑 N×M 次引擎，慢——必须异步 + SSE 进度 + 可取消（复用现有 `/api/backtests/{id}/stream`、`cancel` 模式），别做成同步阻塞。

---

## 6. 分阶段落地（一次一阶段，`pytest` 全绿再进）

- **阶段 A｜成本/假设敏感性**（§3.3）：最便宜、最高性价比、纯外层循环。验收：费×2 曲线正确，边缘薄的策略被曝光。**✅ 完成**——新建 `spot_mvp/backtest/validation/stress.py::run_cost_sensitivity`，反复调用 `analysis.simulate_strategy` 并只改 `strategy["parameters"]` 里的 fee/slippage/slippageModel（引擎、API、CLI、前端未动）；覆盖 fee/slippage 必出 curve + startShift/slippageModel 按需出现；`tests/test_validation_stress.py` 验证费×2 精确匹配手算、零成本退化、纯函数无副作用。尚未接入 `analysis.py` 的 `validation` 顶层块/API/CLI/前端——留给阶段 C/E/F 统一挂载。
- **阶段 B｜蒙特卡洛**（§3.4）：成交顺序打乱 + 交易重采样 → maxDD/收益分布。验收：分布 p05/p50/p95 与手算一致；同种子可复现。**✅ 完成**——新建 `spot_mvp/backtest/validation/montecarlo.py::run_monte_carlo`，三种重采样方法按同一个 `random.Random(seed)` 依次消费（禁止全局 `random` 状态，保证可复现）：①成交顺序打乱（复用 `engine/metrics.py::max_drawdown`，纯数值不重跑引擎）②bar 收益循环块 bootstrap（重建等比缩放的 OHLC 价格路径后重跑 `simulate_strategy`，是唯一重跑引擎的方法）③交易有放回重采样（期望收益 + 交易级 Sharpe-like，未年化）。输出按方法分区 `{"seed", "iterations", "methods": {"tradeOrderShuffle"|"blockBootstrap"|"tradeResample": {metric: {p05,p50,p95}, "histograms": {...}}}}`，而非拼平命名空间（不同方法算出的同名指标语义不同，混在一起会误导）。`tests/test_validation_montecarlo.py`（13 用例）验证百分位/直方图工具手算一致、成交顺序打乱与白盒手算逐位匹配、块 bootstrap 保留连续片段（circular wrap-around）、价格重建保持 OHLC 排序、同种子可复现/不同种子不同、端到端 p05≤p50≤p95、可选方法按需出现。同样未接入 `analysis.py`/API/CLI/前端——留给阶段 C/E/F。
- **阶段 C｜Walk-forward + OOS**（§3.1，不含 CPCV）：滚动 IS/OOS。验收：OOS 段不参与参数选择（构造泄漏用例应被 purge 挡掉）。
- **阶段 D｜参数热图**（§3.2）：OOS 网格 + 高原评分。验收：宽高原策略 plateauScore 高、尖峰策略低。
- **阶段 E｜过拟合量化**（§3.5，DSR + PBO/CSCV）：验收见 §7。
- **阶段 F｜前端验证视图**（§5）：评分卡 + 分布 + 热图。
- （后置）CPCV purge/embargo 完整版、组合级多标的验证、White Reality Check / SPA 多策略校正。

---

## 7. 统计正确性验收清单【验收 · 逐条打勾】

- [ ] Walk-forward 各折 OOS 绝不参与该折参数选择；构造边界泄漏用例被 purge/embargo 挡掉
- [ ] 参数热图用 OOS 指标而非 IS
- [ ] 蒙卡分布同随机种子可逐位复现（种子入 configSnapshot）
- [ ] **对照实验：一个纯随机/无 edge 策略 → PBO≈0.5、DSR≈0、OOS 一致性≈0**（套件不能把噪声判成 alpha）
- [ ] **对照实验：一个植入真实 edge 的合成策略 → PBO 低、DSR 显著、OOS 绩效存活**（套件不能把真 alpha 误杀）
- [ ] DSR 的试验次数 N 如实统计（含扫参数/多策略），不谎报 N=1
- [ ] 成本敏感性：费/滑点为 0 时退化回单次回测结果
- [ ] `validation` 块只增不改；单次报告零回归
- [ ] 验证任务异步、可取消、有进度；不阻塞事件循环

---

## 8. 绝对红线（继承项目）【约束】

- 只读公共/本地行情做回测；不接实盘/主网/真实账户（除非显式改范围）。验证套件只是**多跑几次同样的只读回测**，不新增任何交易面。
- `data/`、`reports/` 永不入库。
- 引擎内核（`run_backtest` / `run_futures_backtest`）**不得为验证而改**——本套件是纯外层。任何引擎改动都算越界，走 07/02 的流程。

---

## 9. 相关文档

- [02-backtest](./02-backtest.md)（报告 schema 权威）· [07-futures-strategy-framework](./07-futures-strategy-framework.md)（合约引擎，先于本篇）· [05-conventions](./05-conventions.md)（硬约束）。
- 统计方法论依据：`chief-architect` skill 的 `references/finance-quant.md`（Sharpe/回撤/过拟合口径）；López de Prado *Advances in Financial Machine Learning*（CPCV / PBO / DSR 出处）。
- **交给实施时**：用 `chief-architect` 的 `references/spec-template.md`，一阶段一份 spec，把 §6 阶段 + §7 验收填进去。

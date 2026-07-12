# Quick Test Playground 与策略进步查看器交付计划

> 状态：已实施
> 更新日期：2026-07-12
> 目标：策略详情页上的"试跑 Playground"——日期/Bar/资金/币种/市场（合约加杠杆）+ 播放按钮，
> 原地反复迭代、秒级出结果、带基本图表；快测报告全部保留，汇总成"策略进步查看器"。
> 关系：本文是 Quick Test 的**权威规格**，取代 ctx/15 暂停的阶段 F 与 ctx/14 的旧
> 固定预设 Quick Test（阶段 C / D2 的快测部分）。依赖 ctx/14（本地策略）+ ctx/15（仓库）。

## 1. 定位：两条并行的回测入口

策略详情页提供两条路，分工明确：

| | Quick Test Playground | 完整回测（向导） |
|---|---|---|
| 入口 | 详情页常驻面板 | 4 步向导 / 一键便捷按钮 |
| 参数 | 日期 / Bar 周期 / 初始资金 / 币种 / 市场；合约加杠杆 | 全可调 + 多标的 + L1 |
| 触发 | 播放按钮，手动、可反复 | 提交一次 |
| 结果 | 行内 KPI + 基本图表，原地替换 | 完整报告页 |
| 报告 | draft，全留、隐藏于报告中心、归策略名下 | 正式报告，进报告中心 |
| 手感 | 秒回，迭代 | 一次性正式跑 |

**工作流**：本地建好 `strategies/<bundle-dir>/` → 网站按 `strategyId` 看见 → 点进策略详情页 →
Playground 改参数点播放、看结果、再改再播 → 满意后"一键完整回测"出正式报告 →
历次运行在"策略进步查看器"里看指标随源码版本的演化。

## 2. 关键设计决策（定死，防实现走偏）

| 决策 | 取值 | 理由 |
|---|---|---|
| 触发方式 | **手动点播放**，改字段不自动跑 | 避免每次输入都烧一次；用户明确"改完再点" |
| 数据来源 | **warehouse 优先；不够按需联网补一次；仍缺则明确失败** | 禁止 archive/mock 隐式回退污染研究结果 |
| 报告保留 | **快测 draft 全部保留**，隐藏于报告中心、按策略归档 | 不占多少空间，且是"进步查看器"的数据源 |
| 结果展示 | KPI + **基本图表（权益/回撤）** + dataOrigin 徽章 + 报错 | 不只数字；完整图表留给正式回测 |
| 默认时间窗 | **最近 30 个完整 UTC 日**，可改 | 结束于昨天 UTC，避免未收盘数据 |
| 币种默认 | `declaredUniverse[0]`，可在声明候选内切 | 简易 |
| 详情页动作 | 播放（快测）+ 一键完整回测 + 高级向导入口 | 快测迭代 / 便捷正式 / 细调三档 |
| 多标的快测 | 不做，走完整向导 | 保持 Playground 轻 |
| 结果可比性 | 只有相同 `scenarioKey` 的成功运行连线 | 参数变化不能冒充源码进步 |
| 失败历史 | 成功/失败/取消全部持久化 | 失败进入时间线但不进入绩效曲线 |

**手感可达性**：默认 30 天 1h ≈ 720 根 bar，仓库数据本地、读取毫秒、回测亚秒。
数据在本地时每次播放就是"秒回"，前提是 ctx/15 仓库就绪。

## 3. 依赖

- QA/QB（后端）依赖 ctx/15（warehouse 数据源、REST 拉取、on-demand 采集）。
- QC/QD/QE（前端）依赖 ctx/14 D1（本地策略列表）+ ctx/15 E（仓库数据源）。
- QF（进步查看器）依赖 QA 的报告按策略索引。
- 推进顺序：ctx/15 主链 → ctx/14 A–D1 → 本文 QA–QE → QF。

---

## 阶段 QA：后端——quick 语义与报告全留

**目标**：`quick=true` 走用户 Playground 参数 + 默认设置，产出可保留、可索引的 draft 报告。

1. `BacktestCreateRequest.quick=true` 语义：配置取用户面板
   `{symbol, interval, start, end, capital, market, leverage?}` + sourcePath（ctx/14 冻结源码），
   成本/执行/风险由服务端补默认值（前端不必传）。**不含任何固定时间预设。**
2. `defaultsProfile=playground-v1` 由服务端补齐并冻结成本、执行和风险模型；
   `GET /api/backtests/playground/defaults` 给确认界面提供同一份真源。
   面板显式选择的 `market` / `leverage` 是本次工作流覆盖，优先于脚本声明；
   脚本中的仓位比例、总敞口和 margin mode 等策略契约仍参与归一化与校验。
3. 报告 metadata：`draft: true`、`runKind: quick-test`、`sourcePath`、
   `sourceSha256`、`sourceMtime`、`dataOrigin`、`scenarioKey`、`defaultsProfile`。
4. **全部保留**（不覆盖）；报告索引新增按策略聚合的键
   `strategyKey(sourcePath) + sourceSha256 + createdAt`，供 QF 汇总。
5. 报告列表 `GET analysis/runs` 默认隐藏 draft；`?includeDrafts=true` 或按
   `?strategyPath=<sourcePath>` 显式取。
6. 完全复用现有任务 / SSE / 取消管线；`_quick_runs/` sidecar 原子保存所有尝试。

**不做**：draft 自动清理（全留；如需保留策略可后置）。

**验收**：quick 走完整任务/SSE 生命周期；draft 带全部源码版本字段；默认列表不含
draft；按策略取回该策略全部历次运行。`pytest tests/test_api.py -k quick`。

## 阶段 QB：后端——仓库优先 + 按需联网

**目标**：数据在本地即秒回；不够时联网补一次、落地、后续本地。

1. 建任务时查 warehouse 对 `(symbol, interval, range)` 覆盖：
   - 齐 → 直接 resample 跑，`dataOrigin=warehouse`；
   - 缺 → 触发 ctx/15 on-demand 联网补齐 → 落地缓存 →
     `dataOrigin=warehouse-fetched`；
   - 补不到（如缺口或无此标的）→ 任务失败并返回 `missingRanges`，绝不回退 mock。
2. `dataOrigin` 回前端，让结果标"真实仓库/本次已联网补齐"。

**不做**：热循环内反复下载（只在缺口时补一次）。

**验收**：本地齐则不联网、秒回；缺口精确联网补、不重下；补齐后再跑走本地；
缺口失败文案和范围正确。

## 阶段 QC：前端——策略详情页

**目标**：新增独立策略详情页，承载 Playground 与便捷动作。

1. 新路由 `/strategies/:strategyId`：展示 docstring、声明标的、语法状态（✓/✗ 行号）、
   源码 hash、修改时间。
2. 三个入口：Quick Test 面板（QD）、一键完整回测（QE）、高级向导（QE）。

**验收**：从策略列表点入正确渲染；语法错误策略显示行号且禁用播放并给出提示。

## 阶段 QD：前端——Quick Test Playground（核心）

**目标**：五字段（合约六字段）+ 播放的原地迭代面板。

1. 常驻控制条：
   - **时间**：UTC 日期区间 + 智能默认（最近 30 个完整日），可改；
   - **Bar 周期**：`1m/5m/15m/1h/4h/1d`；
   - **初始资金**：数字输入 + 默认；
   - **币种**：下拉，默认 `declaredUniverse[0]`，声明候选内可切。
   - **市场**：现货/合约；合约动态增加 `1–125x` 杠杆输入。
2. **播放按钮**：手动触发，一次一跑；运行中转 spinner、可取消；改字段不自动跑。
3. 结果区：KPI（收益/回撤/交易数）+ **基本图表（权益曲线、回撤）** +
   `dataOrigin` 徽章 + 报错（语法行/列、可折叠完整 traceback、mono）。
4. **原地替换、跑时保留上一次结果**（不闪白屏）。复用 ctx/14 D2 的 SSE watcher，
   不新建重连器。

**不做**：完整报告级图表矩阵（留给正式回测）、多标的。

**验收**：改参→播放→行内出结果全链路；连续多次播放结果原地更新；报错原文可展开；
不点播放不触发运行；取消可用。

## 阶段 QE：前端——便捷完整回测

**目标**：从 Playground 一步跨到正式报告。

1. "运行一次完整回测"：先展示 `playground-v1` 参数摘要，确认后用当前参数 +
   sourcePath 跑**正式**（非 draft）报告，产出进报告中心。
2. "高级向导"：同参数预填 4 步向导（复用 ctx/14 E 克隆机制），可细调成本/执行/
   风险/多标的/L1。

**验收**：一键正式回测产出非 draft 报告并入报告中心；向导预填参数正确；
现有向导 validation/L1/防重复提交不回归。

## 阶段 QF：策略进步查看器

**目标**：把一个策略的历次运行汇总，看指标随每次修改的演化——"策略进步情况"。

1. 后端：`GET /api/strategies/local/runs?strategyId=` 返回该 Bundle 全部成功、失败；
   `sourcePath` query 只用于读取 legacy 历史。响应包含该策略全部
   取消快测及 Playground 正式运行的
   `{createdAt, sourceSha256, symbol, interval, range, return, maxDrawdown,
   trades, sharpe, reportPath, runKind}`。
2. 前端：策略详情页新增"进步"视图：
   - 历次运行时间线表（时间 / 源码 hash 短值 / 窗口 / 币种 / 指标 / draft·正式）；
   - 选定 `scenarioKey` 后按源码版本展示演化折线；失败不参与连线；
   - 每行链到对应完整报告。

**不做**：跨策略横向对比（本视图聚焦单策略进步）。

**验收**：同一策略多次运行按时间/版本正确汇总；改源码后指标跳变在图上可见；
逐条链到报告；draft 与正式区分显示。

---

## 4. 建议提交拆分

1. `feat(api): quick-test semantics with retained per-strategy drafts`（QA）
2. `feat(backtest): warehouse-first with on-demand fetch for quick test`（QB）
3. `feat(frontend): strategy detail page`（QC）
4. `feat(frontend): quick-test playground panel`（QD）
5. `feat(frontend): one-click formal backtest and wizard prefill`（QE）
6. `feat(research): strategy progress viewer`（QF）

## 5. 实施结果与质量门禁

- 后端：Quick/正式默认模型、spot/futures 引擎路由、严格仓库、结构化错误、
  实际最大回撤熔断、报告/sidecar 原子写入、轻量报告索引、draft 过滤和
  scenarioKey 已完成。
- 前端：独立策略详情、Quick Test、取消、KPI/权益/回撤、正式确认、高级向导预填、
  同场景进步曲线和全状态时间线已完成。

- Python：`.\.venv\Scripts\python.exe -m pytest -q`；draft 索引与正式报告契约只增不改。
- 前端：`npm run test`、`npm run typecheck`、`npm run build`。
- 端到端：本地改 `strategies/<bundle-dir>/` → 详情页改参数点播放 → 秒出 KPI+图表或
  报错；连续多播原地更新；一键完整回测入报告中心；进步视图汇总历次运行。

## 6. 边界（不做）

- Playground 多标的、保存时自动跑、draft/sidecar 自动清理、mock 冒烟模式。
- 完整报告级图表矩阵进 Playground。
- 跨策略横向对比（QF 聚焦单策略）。

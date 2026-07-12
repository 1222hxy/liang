# 1 分钟基准 Bar 仓库与采集器交付计划

> 状态：A–E、G 已交付；F 已暂停，等待 Quick Test 重新设计
> 更新日期：2026-07-12
> 目标：本地维护 **1min 基准** K 线仓库，向上重采样出任意周期；统一数据拉取；
> 并把现有 bar 回测的数据源切到该仓库，取代"每次回测临时下 zip"。
> 边界：单机单用户、公共行情、离线优先；不引入服务器型数据库（拒绝 ClickHouse）。

### 存储决策记录（2026-07-12）

- **持久化真源是月度 Parquet 文件**，不是单一 DuckDB 数据库文件。
- **DuckDB 只作为无状态的嵌入式查询、范围过滤和聚合层**，不保存业务状态。
- SQLite 已评估并否决：行存不适合时间序列范围扫描与列式分析。
- 单文件 DuckDB 存储已评估并否决：会牺牲月分区增量、故障隔离和按文件备份能力。
- 阶段 A 门禁已通过：Python 3.14.6 / Windows 下 DuckDB 1.5.4 可读写 Parquet，
  `time_bucket` 聚合验证通过。

## 1. 目标工作流

```text
采集器 backfill/increment  →  data/bars/{symbol}/{YYYY-MM}.parquet（1min 基准 + manifest）
                                        │
                        DuckDB 查询 + resample_complete_bars 向上聚合
                                        │
        Quick Test / 正式回测 / history() 透明取数  ←  统一读这里，不再临时下载
```

## 2. 现状与要改的点

### 2.1 数据现状（调研结论）

- 来源：`data.binance.vision` 归档 zip，`download_public_zip()` 按天拉、`_read_kline_zip()`
  解压取前 6 列（`binance_data.py`）。**丢弃** quote volume、成交笔数、taker buy volume。
- 落盘：`data/binance/klines/{symbol}/{interval}/{symbol}-{interval}-{day}.zip`，
  **每 interval 各存一份、无索引、无完整性层**（能力清单 `DAT-05` 缺失）。
- 取数入口：单标的 `load_price_bars()`（`analysis.py:3692`）、多标的
  `load_multi_symbol_market_data()`（`binance_data.py:772`），均由
  `generate_analysis_bundle()` 调度。
- 数据源分派（`api.py`）：`mock` / `binance-download` / `local-kline` / `l1-parquet`。
  **`local-kline` 已存在**：读 `dataset.dataPath` → `_resolve_data_path()` → 传
  `local_data_path` 给 bundle。
- 重采样：`resample_complete_bars(bars, base_timeframe, target_timeframe)`
  （`resample.py:23`）已就绪，只聚合"含全部基准 bar 的完整桶"，可直接复用。
- Parquet 栈：**Python 侧无 Parquet 库**（requirements 仅 numpy）；L1 走外部编译助手
  `l1-parquet.exe`（`marketdata/l1/storage.py`），schema 是 L1 事件专用。
  运行环境 Python 3.14.6 / Windows。

### 2.2 必须改的核心点

> 用户明确要求：**把现在跑 bar 回测的数据源改掉**，让回测读新仓库。
> 落点在阶段 E：新增 `warehouse` 数据源（或复用 `local-kline` 语义），
> 让 `load_price_bars` / `load_multi_symbol_market_data` 优先读仓库、缺口用采集器补，
> 而不是每次 `download_public_zip` 逐日下载。旧 `binance-download` 保留为回退。

## 3. 工具口径

- **采用 DuckDB 1.5.4**（单一 pip 依赖、嵌入式、无服务进程）：原生读写 Parquet，
  且能用 SQL `time_bucket` 直接在库内做 1min→任意周期聚合，替代大量自写取数代码。
- **门禁结论**：DuckDB 在 Python 3.14 / Windows 的 wheel、Parquet 读写和
  `time_bucket` 均已实测通过。
- 回退顺序：① 复用 `l1-parquet.exe` 助手（无新 Python 依赖，但需扩其 schema/构建）
  ② `pyarrow` ③ **numpy `.npz` 列存**（零新依赖，牺牲"Parquet"名义，此数据量完全够用）。
- 拉取只用公共端点、无需凭证；不连主网、不下真单。所有交易所访问仍经 adapter 边界。

## 4. 数据量与写入（定调，消除顾虑）

- 单标的 1min：1 年 ~52.6 万行 ≈ Parquet 4–6MB；5 年 ≈ 20–30MB。
- 50 标的 × 5 年 ≈ 1.3 亿行 ≈ 0.5–0.9GB。**几个 GB 是天花板，DuckDB 毫秒级扫。**
- SSD：全量回补写一次 ~300MB；日常增量 ~2MB/天。按 TBW 计算等效可写数万年，
  **磁盘磨损非问题**。写入策略仍按"内存攒批、按月 flush、月文件写完 immutable"，
  避免高频小写。

## 5. 交付顺序

```text
A 选型 + 仓库骨架  →  B 重采样读取接口  →  C REST 拉取
   →  D 采集器（backfill / increment / on-demand）
   →  E 回测数据源切换（核心）  →  F Quick Test 对接  →  G 前端数据中心
```

依赖：A 是硬前置（工具选型门禁）；B 依赖 A 的存储格式（可用 fixture 先行）；
C 与 B 并行；D 依赖 B+C；E 依赖 D；F 依赖 E + ctx/14 阶段 C；G 依赖 D/E。

---

## 阶段 A：工具选型门禁 + 仓库骨架

**目标**：定死 Parquet 工具与磁盘布局，提供最小读写。

1. **选型门禁**：在 `.venv`(3.14/Win) 实测 `duckdb` 安装 + 读写 Parquet + 一条
   `time_bucket` 聚合；通过则采用，失败按 §3 回退并记录结论。
2. 新建 `liang/backtest/warehouse.py`（不要把逻辑堆进 `api.py`/`binance_data.py`）：
   - 布局 `data/bars/{SYMBOL}/{YYYY-MM}.parquet`，列：
     `time, open, high, low, close, volume, quoteVolume, trades, takerBuyVolume`
     （**保留现在被丢弃的三列**，为 VWAP/成交额因子留料）。
   - `data/bars/{SYMBOL}/_manifest.json`：每月文件 sha256 + 覆盖区间 + 行数
     （补 `DAT-05` 完整性缺口）。
   - `write_month(symbol, rows)` 原子写（temp→rename）、`read_range(symbol, start, end)`。
3. `market="futures"` 与 `spot` 分目录隔离（`data/bars/spot|futures/...`），避免混淆。

**不做**：查询/重采样接口（阶段 B）、拉取（阶段 C）。

**验收**：写一个月 1min → 读回逐行一致；manifest checksum 校验；temp 文件不残留；
选型门禁结论写入本文。`pytest tests/test_bar_warehouse.py`。

## 阶段 B：重采样读取接口

**目标**：仓库对策略/回测透明——请求任意周期即得。

1. `warehouse.load_bars(symbol, interval, start, end, market)`：读 1min →
   目标周期。若采用 DuckDB，用 SQL `time_bucket` 聚合；否则读 1min 后走
   现成 `resample_complete_bars(base="1m", target=interval)`。
2. 只返回**完整桶**（沿用 `resample_complete_bars` 语义，不吐半根未收盘 bar）。
3. 输出 dict 结构对齐现有 bar（`time/open/high/low/close/volume/symbol/interval`），
   下游 `simulate_strategy` 零改动即可消费。
4. 封聚宽式 `history(symbol, count, unit, field)` 薄封装（可选，D2 前端/策略可用）。

**不做**：向下钻取、跨源合并。

**验收**：1min→1h 聚合与手算金标逐值匹配；桶不完整时不产出；与旧 `_read_kline_zip`
读同区间 1h 的结果 parity（同数据两条路一致）。

## 阶段 C：REST K 线拉取

**目标**：能不依赖归档、直接按需拉 1min（含最近 24h，归档有 ~1 天延迟）。

1. 扩现有 REST 网关（`fetch_mark_price_klines` 是现成先例）：新增
   `fetch_klines(symbol, interval="1m", start, end, market)`，现货
   `api.binance.com/api/v3/klines`、合约 `fapi.../fapi/v1/klines`，翻页
   （单次 1000/1500 根）、退避、限速。
2. 返回归一化 rows（含 quoteVolume/trades/takerBuyVolume），直接可喂 `write_month`。
3. 缺口检测：请求区间与返回覆盖比对，缺口显式记录不静默补零。

**不做**：websocket 常驻流（K 线用不上，见阶段 D 判断）。

**验收**：拉一段已知区间行数正确、跨页无重叠/无缺行；限速退避可控；
mark/funding 现有路径零回归。

## 阶段 D：采集器（三模式）

**目标**：轻量周期同步维护仓库；**明确不是 L1 那种 websocket daemon**。

1. `liang/backtest/bar_collector.py`，三模式一套代码：
   - **backfill**：走归档 zip（复用 `download_public_zip` 固定 `interval=1m`）批量回补，
     归一化后 `write_month`，一次写满、免重复下载。
   - **increment**：按 watchlist 各标的"上次 → 现在"用阶段 C REST 拉新 1min，
     内存攒批、按月 flush。
   - **on-demand**：建回测/Quick Test 前检查目标区间是否齐，缺口用 REST 补。
2. CLI：`python -m liang bars sync <symbol> --from <date>` / `--watchlist`。
3. 可选后台：Go 管理器监管一个**轻量**周期任务（与 L1 collector 平级但简单得多），
   或先只做 on-demand，不常驻。

**不做**：秒级新鲜、L1 式质量隔离流水线。

**验收**：backfill 一年 1min 落库、manifest 完整；increment 只拉缺失段不重下；
on-demand 精确补洞；重复运行幂等。

## 阶段 E：回测数据源切换（核心）

**目标**：现有 bar 回测改读仓库，取代逐日下载。

1. `generate_analysis_bundle` 新增/复用数据源 `warehouse`：
   - 单标的：`load_price_bars` 增加"仓库优先"分支——先 `warehouse.load_bars`，
     缺口触发 on-demand 采集，仍缺才回退旧 `download_public_zip` 或 mock。
   - 多标的：`load_multi_symbol_market_data` 的 klines 段同样改走仓库，
     funding/mark/brackets/rules 维持现路径不动。
2. API 数据源枚举：加 `warehouse`（前端向导数据源新增一项）；
   旧 `binance-download` 保留为显式回退，`local-kline`/`l1-parquet`/`mock` 不变。
3. **零回归守卫**：同一 symbol/interval/区间，仓库路径与旧 zip 路径产出的报告
   逐字节一致（`build_analysis_report` parity）。

**不做**：删除旧 `binance-download`（保留回退）。

**验收**：warehouse 源跑通单/多标的回测；与旧源同数据 parity；缺口自动补齐；
全量 pytest 绿。

## 阶段 F：Quick Test 对接（已暂停，待重新设计）

> 原固定 7 天 / 1h / cache-or-mock 方案已否决，不得按下列旧设计实现。
> 后续需按聚宽式交互重新设计，由用户指定回测时间范围和 bar 参数。

**目标（旧设计，仅留历史）**：ctx/14 阶段 C 的 `cache-or-mock` 架在仓库上。

1. Quick Test 预设固定 7 天 / 由 1min 仓库 resample 到 1h：仓库有数据→用真实、
   resample；无数据→mock 并标注"仅代码冒烟"。
2. 不触发网络下载（离线优先）；draft 报告记 `dataOrigin=warehouse|mock`。
3. 在能力清单登记 `DAT-06 cache-or-mock 数据来源`（缺失→可用）。

**验收**：有缓存走真实 resample、无缓存走 mock 且不联网；draft 字段正确；
接 ctx/14 阶段 C/D 的行内快测。

## 阶段 G：前端数据中心接线（可后置）

**目标**：让仓库覆盖度与采集在 UI 可见可控。

1. 数据中心新增"1min 仓库"视图：按 symbol 展示覆盖区间/行数/缺口/大小（读 manifest）。
2. 动作："回补""增量同步""用此数据建实验"（跳向导预填 symbol/interval/范围）。
3. 复用现有 `@tanstack/react-table` 紧凑表格与 SSE 任务流，不新建。

**验收**：覆盖度真实反映 manifest；同步任务走既有任务/SSE；建实验预填正确；
`npm run build/typecheck/lint` 绿。

---

## 6. 建议提交拆分

1. `feat(warehouse): add 1m parquet bar store + manifest`（A）
2. `feat(warehouse): resample-on-read for arbitrary timeframes`（B）
3. `feat(data): fetch klines via public REST`（C）
4. `feat(data): add bar collector (backfill/increment/on-demand)`（D）
5. `refactor(backtest): read bars from warehouse data source`（E，核心）
6. `feat(backtest): back quick-test with warehouse cache-or-mock`（F）
7. `feat(frontend): bar warehouse coverage and sync`（G）

## 7. 质量门禁

- Python：`.\.venv\Scripts\python.exe -m pytest tests\test_bar_warehouse.py -q`；
  累计后 `... -m pytest -q` 全量；单标的 parity 是常驻守卫。
- 阶段 A 选型门禁不通过不得进入 B，且回退结论必须写回本文 §3。
- 报告契约只增不改；旧 `binance-download` 路径保留可用。

## 8. 预计排期

| 阶段 | 预计 |
|---|---:|
| A 选型 + 仓库骨架 | 1 天 |
| B 重采样读取 | 0.5 天 |
| C REST 拉取 | 1 天 |
| D 采集器 | 1–1.5 天 |
| E 回测数据源切换 | 1 天 |
| F Quick Test 对接 | 0.5 天 |
| G 前端数据中心 | 1 天 |

A–E 主链约 4.5–5 天；F/G 视需要追加。

## 9. 实际交付结果（2026-07-12）

| 阶段 | 状态 | 实现落点 |
|---|---|---|
| A | 已完成 | `warehouse.py` 月 Parquet、原子替换、manifest/checksum、spot/futures 隔离 |
| B | 已完成 | DuckDB 范围查询和完整桶聚合；与运行时重采样金标 parity |
| C | 已完成 | `PublicKlineAdapter` 边界、现货/合约 REST 分页、退避与显式缺口 |
| D | 已完成 | `bar_collector.py` backfill/increment/on-demand；`liang bars` CLI |
| E | 已完成 | `warehouse` 数据源接入普通/验证、单/多标的回测；旧归档路径保留回退 |
| F | 已暂停 | 固定 7 天设计已否决；未实现 quick/draft/cache-or-mock |
| G | 已完成 | 数据中心 warehouse 清单、后台同步任务、SSE/状态复用、建实验预填 |

实现约束：月 Parquet 是持久化真源；DuckDB 只作无状态查询层。新建 bar
实验默认选择 `warehouse`，缺口由 on-demand collector 补齐；旧
`binance-download`、`local-kline`、`l1-parquet`、`mock` 均继续可用。

交付验证：

```text
.\.venv\Scripts\python.exe -m pytest -q
npm run test -- --run
npm run typecheck
npm run build
git diff --check
```

# 06 · Agent 上手手册（Playbooks）

> 照做即可的分步操作手册。每个 playbook 给出：**改哪些文件 → 具体步骤 → 命令 → 验收标准**。
> 动手前先扫 [05-conventions 硬约束](./05-conventions.md#1-硬约束最高优先级)。

---

## 通用前置

```powershell
# 1. 确保虚拟环境依赖就绪
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
cd frontend; npm install; cd ..

# 2. 起后端 + 前端（两种方式二选一）
#   a) 手动
.\.venv\Scripts\python.exe -m uvicorn spot_mvp.api:app --host 127.0.0.1 --port 8000
cd frontend; npm run dev
#   b) 管理器： bin\workbench-manager.exe 或 bin\workbenchctl.exe
```

---

## A. 加一个公共行情接口

**场景**：把 Binance 某个公共 REST（如 `avgPrice`）暴露给前端。多数 gateway 方法已存在（见 `binance_gateway.py`）。

**改文件**：`spot_mvp/binance_gateway.py`（若无对应方法）→ `spot_mvp/api.py`（route + fetch + normalize）→ `frontend/src/api.js` 调用点（通常无需改）→ 消费组件。

**步骤**：
1. **Gateway**：确认 `BinancePublicRestGateway` 有对应方法；没有就照 `klines`/`depth` 的写法加一个 `async def`（`binance_gateway.py:131` 起）。
2. **fetch 辅助**：在 `api.py` 仿照 `fetch_public_klines`（`api.py:384`）加 `fetch_public_<x>`，内部用 `public_rest_gateway()`。
3. **规范化**：加 `normalize_<x>`（`api.py:439-701` 区域），产出稳定 camelCase DTO。
4. **路由**：加 `@app.get("/api/market/<x>")`，校验入参用 `_market_symbol/_market_interval/_market_asset`，`limit` 用 `Query(ge=,le=)`。
5. **覆盖清单**：把该端点从 `BINANCE_INTERFACE_COVERAGE`（`binance_gateway.py:17`）的 `next` 挪到 `implemented`，同步 `docs/binance_interface_coverage.md`。
6. **前端**：在 `App.vue` 加 `loadMarket<X>` 调 `apiGet('/api/market/<x>?...')`，绑定到视图。
7. **测试**：`tests/test_api.py` 补一条。

**【验收】** `pytest` 全绿；`GET http://127.0.0.1:8000/api/market/<x>?symbol=BTCUSDT` 返回规范化 JSON；前端视图显示数据。

---

## B. 加一个 REST 路由（含 Demo 账户/订单类）

**改文件**：`spot_mvp/api.py`（DTO + route）→（可选）`spot_mvp/cli.py`（同能力 CLI）→ 前端。

**步骤**：
1. **DTO**：需要请求体就加 Pydantic 模型（`api.py:89` 区），字段用 `alias` camelCase。
2. **路由**：
   - 只读账户/订单 → `build_client(require_credentials=True)`，响应经 `response_payload` + `normalize_*`。
   - 写操作（下单/撤单）→ **必须**保留 `confirm` 门槛（仿 `place_order` `api.py:802`）。
3. **错误**：`try/except` 具体异常 → `raise _http_error(exc)`。
4. **CLI（可选）**：在 `cli.py` `build_parser` 加子命令 + handler（仿 `cmd_place_order` `cli.py:159`）。
5. **前端**：`App.vue` / 组件里 `apiPost('/api/...', payload)`。
6. **测试**：补 `tests/test_api.py`。

**【验收】** `pytest` 全绿；缺凭证时账户类接口报 `ConfigError`（行情类不受影响）；写操作无 `confirm` 时 400。

**【约束】** 不得引入实盘/主网路径；base_path 只能是 `DEMO_REST_BASE_URL`。

---

## C. 加一个前端组件 / 视图

**改文件**：`frontend/src/App.vue`（或 `components/backtest/*`）→ 必要时 `src/style.css`。

**步骤**：
1. 新视图：往 `navItems`（`App.vue:70`）加一项（`id/label/icon`），在 `<template>` 加 `v-if="activeView==='<id>'"` 区块。
2. 新回测组件：放 `components/backtest/`，通过 props 消费 `BacktestAnalysisReport` 的切片，在 `BacktestWorkbench.vue` 里挂载。
3. 数据获取**只经** `src/api.js`；加载态用 `loading` reactive + `withLoading`（`App.vue:1558`）。
4. 样式用 Tailwind + 既有自定义类（`.panel .btn .field .market-*`）；文案中文；配色用 Binance 色值。
5. 图表复用 `lightweight-charts`（价格/权益/回撤）或既有 SVG 模式。

**【验收】** `npm run dev` 无报错；新 UI 手测通过；深链参数（若加）可用；无直连 Binance。

---

## D. 加一个回测策略预设

**改文件**：`spot_mvp/backtest/engine/strategies_builtin.py`（策略实现）+ `spot_mvp/backtest/analysis.py`（`STRATEGY_PRESETS`）+ 前端 `backtestDisplay.js`/`BacktestWizard.vue`。

**步骤**：
1. **实现策略**：在 `strategies_builtin.py` 写一个 `Strategy` 子类：
   - `prepare(bars)`：用 `engine/indicators.py` 预计算指标（**因果**：输出 i 只用 0..i）。
   - `decide(index, bar, in_position)`：返回 `Decision(action="enter"/"exit"/"hold", target_fraction, reason, stop_pct, take_pct, trail_pct, indicators)`。
   - 文件底部 `register_strategy("<id>", lambda p: MyStrategy(p))`。
2. **加预设**：往 `STRATEGY_PRESETS`（`analysis.py:25`）追加一项，`id` 与注册 id 一致，`parameters` 提供该策略需要的指标参数 + 成本/仓位键（`capitalFraction/maxTotalExposure/makerFee/takerFee/slippageModel/slippageRate`）。
3. **前端**：`backtestDisplay.js` 的 `strategyLabels/strategyDescriptions` 加中文；`BacktestWizard.vue` 策略卡片列表加一项。
4. **测试**：`tests/test_engine.py` 补该策略的信号/因果断言；`tests/test_backtest_helpers.py` 若断言预设数量需同步。

**【约束】** `decide` 只能读当前及历史 bar，**不得读未来 bar**（引擎在 `t+1` 开盘成交，靠此保证无前视）。

**【验收】** `POST /api/backtests/analysis/generate-sample {strategies:["<new-id>"]}` 产出该策略报告；
`reports/backtests/` 出现对应 JSON；UI 能打开并渲染 KPI/图表/账本；`pytest` 全绿。

---

## E. 改端口

**改文件（四处，缺一不可）**：
1. `config.toml` — `[backend].port` / `[frontend].port`
2. `cmd/workbench-manager/app.go` — `defaultConfig()` 与 `defaultConfigNoNormalize()` 里的默认端口
3. `cmd/workbenchctl/main.go` — 常量 `backendPort` / `frontendPort`（`main.go:22`）
4. `spot_mvp/api.py` — CORS `allow_origins` 白名单（`api.py:75`）加入新前端端口

**步骤**：
1. 定端口值，四处统一改。
2. 重建管理器：`.\build_workbench_manager.ps1`（若用 GUI）；`go build ./cmd/workbenchctl`（若用 TUI）。
3. 若已有 `config.toml` 落盘，手动改它（`normalizeConfig` 不会覆盖已有非零值）。
4. 前端经管理器启动时会自动拿到 `LIANG_FRONTEND_PORT`/`LIANG_BACKEND_URL`（`vite.config.js`）。

**【验收】** 管理器启动后前端能连后端；浏览器 Network 无 CORS 错误；`GET /api/health` 可达；WS `/ws/market` 能连。

**【易错】** 三处端口本就不一致（config 7584 / app.go 7586 / ctl 5173），改时务必想清楚你走哪条启动路径，四处都要顾。见 [00 端口表](./00-overview.md#3-进程拓扑与端口)。

---

## F. 把回测任务改成真异步（较大改造）【目标】

**现状**：`POST /api/backtests` 在 `build_backtest_task`（`api.py:1193`）里**同步**跑完，事件**预生成**，任务只存内存 `BACKTEST_TASKS`。

**要做**：
1. 引入后台执行（`asyncio.Task` 或 worker 线程/进程），`create_backtest` 立即返回 `queued`。
2. 执行过程中**真实**追加 `task["events"]` 并更新 `status/progress/processedBars`。
3. `/{id}/stream` 改为**实时**推送新事件（当前只是回放已存列表）。
4. 任务持久化（落盘或 SQLite），避免重启丢失。
5. 前端 `BacktestWorkbench` 的 `apiStreamEvents` 消费方式基本不用改（SSE 契约不变）。

**【验收】** 长回测期间 `/status` 进度真实增长；`/stream` 实时到达；重启后历史任务仍可查。

**【约束】** 不改变 `BacktestAnalysisReport` schema（前端契约稳定）。

---

## G. 加/改 Binance 数据下载能力

**改文件**：`spot_mvp/backtest/binance_data.py`（下载）+ `analysis.py`（清单/校验）+ `cli.py`/`api.py`（暴露）。

**现状 → 目标**（`binance_gateway.py:83` 覆盖清单）：日级 zip 已实现；月级、checksum 校验、数据集清单与缺口报告是 `next`。

**步骤**：仿现有日级下载加月级；加 checksum 校验步骤；`dataset_inventory`（`analysis.py:207`）扩展缺口报告。

**【验收】** 下载落到 `data/binance/...` 正确目录；`/api/backtests/analysis/datasets` 反映新数据；`pytest` 全绿。

---

## 常见陷阱清单【现状】

| 陷阱 | 说明 |
|---|---|
| 端口四处不一致 | config 7584 / app.go 7586 / ctl 5173，改端口要同步 CORS |
| 回测任务不是真异步 | `POST /api/backtests` 同步跑、事件预生成、内存存储、重启即丢 |
| 两套 summary 字段 | 仪表盘旧摘要用 `final_equity/net_pnl/...`；回测报告用 `finalCapital/netProfit/...`，别混 |
| camelCase/snake_case | DTO 用 alias，前端一律 camelCase |
| 凭证 bool | `/api/health` 只回 apiKey/apiSecret 的 bool，不回密钥 |
| gateway 有方法≠有路由 | `ui_klines` 等网关已实现但未必接了 REST 路由 |
| lightweight-charts 时间戳 | `series.price` 的 time 必须秒级、升序、唯一 |
| 前端直连 Binance | 禁止，一律经本地 `/api`、`/ws` |

---

## 每个 playbook 的通用收尾【验收】
1. `pytest`（动后端）/ `npm run dev` 手测（动前端）/ `go build ./cmd/...`（动 Go）全过。
2. 对照 [05 §7 安全红线](./05-conventions.md#7-安全红线速查约束) 逐条打勾。
3. 若改了契约或覆盖清单，同步更新对应文档（本指南 + `docs/binance_interface_coverage.md`）。
4. `git status` 确认无被忽略目录的意外文件。

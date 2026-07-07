# 00 · 系统总览

> 建立整体心智模型。读完你应能回答：Liang 是什么、由哪些进程组成、数据怎么流动、
> 哪些已经做好、哪些还没做。

---

## 1. 系统目标与范围

### 1.1 目标【现状】

Liang Trading Workbench 是一个**面向 Binance Demo 环境的现货交易与回测分析工作台**，用途：

1. **实时行情**：展示现货 K 线、盘口深度、逐笔成交、24h 统计（走 Binance **公共**行情端点，无需凭证）。
2. **Demo 下单**：在 `https://demo-api.binance.com` 上做**模拟**下单 / 撤单 / 查询（需 Demo 凭证）。
3. **回测分析**：从 Binance 公共 K 线或本地 HftBacktest npz 数据，产出规范化的
   `BacktestAnalysisReport`，在 UI 上可视化（权益曲线、回撤、交易分布、逐笔账本）。
4. **进程编排**：用 Go 管理器一键启停 backend + frontend，处理端口冲突与日志。

### 1.2 范围红线【约束】

- **只连 Demo / 公共端点**。禁止实盘、主网下单、真实账户接入。见 `AGENTS.md:7`、`README.md:189`。
- 凭证仅用 `BINANCE_DEMO_API_KEY` / `BINANCE_DEMO_API_SECRET`。
- `data/`、`reports/`、`.env`、密钥、日志、缓存**永不入库**。

### 1.3 非目标【目标 / 明确不做】

- 不做真实资金管理、不做撮合引擎、不做多用户/权限系统（当前是单机单用户桌面工具）。
- HftBacktest 的 tiny-maker 策略是**管线冒烟测试**，不是盈利策略。见 `README.md:126`。

---

## 2. 三层架构

```text
┌─────────────────────────────────────────────────────────────────────┐
│  Orchestration 层  (Go)                                              │
│                                                                     │
│   workbench-manager (Wails GUI)      workbenchctl (终端 TUI)          │
│   cmd/workbench-manager/app.go       cmd/workbenchctl/main.go        │
│        │  读 config.toml                   │  固定端口 8000/5173      │
│        │  注入 LIANG_* 环境变量             │                          │
│        ▼                                   ▼                          │
│   spawn / stop / 端口冲突处理 / 日志采集（两者都管这两个子进程）        │
└──────────┬──────────────────────────────────────┬───────────────────┘
           │ 启动                                   │ 启动
           ▼                                        ▼
┌────────────────────────────┐        ┌────────────────────────────────┐
│  Backend  (Python/FastAPI) │        │  Frontend  (Vue 3/Vite)        │
│  spot_mvp/api.py           │        │  frontend/src/App.vue          │
│  uvicorn :8000             │◀──────▶│  vite dev :7584 (或 5173)      │
│                            │  HTTP  │                                │
│  /api/market/*  公共行情    │  + WS  │  api.js: 当前 origin → 8000 回退 │
│  /api/account,orders/* Demo│        │  lightweight-charts 画图        │
│  /api/backtests/* 回测      │        │                                │
│  /ws/market     行情推送    │        │                                │
└─────────┬──────────────────┘        └────────────────────────────────┘
          │ httpx / websockets
          ▼
┌────────────────────────────────────────────────────────────────────┐
│  外部：Binance                                                       │
│   公共 REST: data-api.binance.vision → api.binance.com（回退）        │
│   公共 WS:   data-stream.binance.vision → stream.binance.com         │
│   Demo REST: demo-api.binance.com（签名，需凭证）                     │
│   历史数据:  data.binance.vision（zip 下载）                          │
└────────────────────────────────────────────────────────────────────┘
```

**关键分层原则**【约束】：
- 前端**只**调本地后端路由，**绝不**直连 Binance。见 `docs/binance_interface_coverage.md:67`。
- 所有 Binance 公共 REST 走 `spot_mvp.binance_gateway.BinancePublicRestGateway`（`spot_mvp/binance_gateway.py:93`）。
- 后端把 Binance 原始响应**规范化**成稳定 DTO 再给前端。

---

## 3. 进程拓扑与端口

| 进程 | 启动命令 | 默认端口 | 由谁启动 |
|---|---|---|---|
| backend | `.\.venv\Scripts\python.exe -m uvicorn spot_mvp.api:app --host {host} --port {port}` | **8000** | manager / ctl / 手动 |
| frontend (dev) | `npm.cmd run dev` | **7584**（`config.toml`）/ 7586（`app.go` 默认）/ 5173（Vite 默认 & ctl） | manager / ctl / 手动 |

> ⚠️ **端口有三处来源，值不一致**【现状 · 注意】：
> - `config.toml:19` frontend port = **7584**
> - `cmd/workbench-manager/app.go` 默认 = **7586**（`defaultConfig`）
> - `cmd/workbenchctl/main.go:23` 固定 = **5173**
> - 后端 CORS 白名单（`spot_mvp/api.py:75`）放行 5173 / 7584 / 7586。
>
> 改端口时**四处都要顾到**：`config.toml`、`app.go` 默认、`workbenchctl` 常量、`api.py` CORS。
> 见 [06-playbooks](./06-playbooks.md#改端口).

后端注入给子进程的环境变量（`cmd/workbench-manager/app.go:318` `envFor`）【现状】：
`LIANG_BACKEND_URL`、`LIANG_BACKEND_HOST`、`LIANG_BACKEND_PORT`、`LIANG_FRONTEND_HOST`、`LIANG_FRONTEND_PORT`。

---

## 4. 数据流（三条主线）

### 4.1 实时行情（无凭证）

```text
浏览器 App.vue
  ├─ 初次快照:  GET /api/market/klines|depth|recent-trades|ticker24|symbol-info|symbols
  │              → 后端 fetch_public_* → BinancePublicRestGateway → Binance 公共 REST
  └─ 实时推送:  WS /ws/market?symbol&interval&depth&include{Depth,Trades,Kline}
                 → 后端连 Binance 公共 WS（combined stream）→ 规范化 → 转发给浏览器
```
- 后端 WS 处理：`spot_mvp/api.py:297` `market_ws`，上游连接 `connect_public_market_stream`（`api.py:362`）。
- 前端 WS 客户端：`frontend/src/App.vue:871` `connectMarketStream`，带指数退避重连。

### 4.2 Demo 交易（需凭证）

```text
App.vue 下单票 → POST /api/orders/test | /api/orders/place | /api/orders/cancel-all
  → 后端 build_client(require_credentials=True) （spot_mvp/cli.py:34）
  → binance-sdk-spot Spot 客户端，base_path = demo-api.binance.com（签名）
  → 规范化响应 → 前端
```
- 账户/订单只读：`GET /api/account/balances`、`/api/orders/open|history|trades`。
- 缺凭证时前端降级：`App.vue:1289` 直接给出「缺少 Demo API」提示，不发请求。

### 4.3 回测分析

```text
准备数据 → POST /api/backtests/analysis/prepare-data （下载 Binance kline zip 到 data/binance/klines）
生成报告 → POST /api/backtests/analysis/generate-sample （对每个策略预设产出 BacktestAnalysisReport JSON）
          或 POST /api/backtests （同步执行，预生成 SSE 事件序列）
          或 POST /api/backtests/analysis/run-hft （HftBacktest npz 回放 → 规范化报告）
浏览 / 导出 → GET /api/backtests/analysis/runs|run|export
报告落盘 → reports/backtests/*.json（规范化）；reports/hft-raw/*（原始 recorder）
```
- 详见 [02-backtest](./02-backtest.md).

---

## 5. 现状 vs 目标 全景表

| 能力 | 现状【现状】 | 目标【目标】 |
|---|---|---|
| 公共行情 REST | exchangeInfo/depth/aggTrades/klines/ticker24 已实现 | +uiKlines/trades/avgPrice/ticker price&bookTicker（`binance_gateway.py:29`） |
| 公共行情 WS | depth/trade/kline 已实现 | +aggTrade/bookTicker/miniTicker/!ticker@arr |
| Demo 账户/订单 | account/openOrders/allOrders/myTrades/order(test)/order/cancel-all 已实现 | +GET order / DELETE order / rateLimit / allocations |
| 历史数据下载 | 日级 klines/aggTrades/trades zip | +月级 / 校验和 / 数据清单与缺口报告 |
| 回测引擎 | 样本生成器 + HftBacktest 回放（tiny-maker / aggressive-replay） | 接入真实策略引擎（产出同一 schema） |
| 回测任务 | `POST /api/backtests` **同步**执行，事件是**预生成回放**（非真并发流） | 真正的异步任务队列 + 实时进度流 |
| 编排 | Wails GUI + 终端 TUI，本机启停 | —— |
| 多用户 / 鉴权 | 无（单机单用户） | 非目标 |

> **【现状 · 易错点】** `POST /api/backtests` 创建的「任务」在 `build_backtest_task`（`spot_mvp/api.py:1193`）里
> **一次性同步跑完**，把进度/日志/成交事件**预先塞进 `task["events"]`**；`/stream` 只是把这批事件按 SSE 依次吐出，
> 并非实时。改造成真异步时要重写这套机制。任务只存**内存** `BACKTEST_TASKS`（`api.py:70`），重启即丢。

---

## 6. 技术栈与版本【现状】

- **Python**：3.14（Windows）。依赖见 `requirements.txt`。HftBacktest 在 3.14 需 `--no-deps` 变通装
  `numpy==2.4.6 numba==0.66.0 hftbacktest==2.4.4`（`README.md:85`）。
- **后端库**：`fastapi==0.125.0`、`uvicorn[standard]==0.38.0`、`httpx==0.28.1`、`websockets==15.0.1`、
  `binance-sdk-spot==9.2.0`、`python-dotenv==1.1.1`、`pydantic`。
- **前端**：Vue 3 + Vite + Tailwind + `lightweight-charts` + `@lucide/vue`。见 [03-frontend](./03-frontend.md).
- **Go**：`go 1.22.0`，`github.com/wailsapp/wails/v2 v2.12.0`、`github.com/pelletier/go-toml/v2`。见 `go.mod`.
- **测试**：`pytest==9.1.1`，配置 `pytest.ini`（testpaths=tests，basetemp=.tmp/pytest）。

---

## 7. 一眼看懂「改一个东西要动哪些文件」

| 想做的事 | 至少要碰 | 参考 |
|---|---|---|
| 新增一个后端行情接口 | `binance_gateway.py` + `api.py`（route+normalize）+ 前端 `api.js`/`App.vue` | [06 · A](./06-playbooks.md#a-加一个公共行情接口) |
| 新增一个 Demo 订单相关接口 | `api.py`（DTO+route）+ `cli.py`（若也要 CLI）+ 前端 | [06 · B](./06-playbooks.md#b-加一个-rest-路由) |
| 改回测报告字段 | `backtest/analysis.py`（build_*）+ 前端回测组件 | [02](./02-backtest.md#schema) |
| 加一个策略预设 | `backtest/analysis.py:25` `STRATEGY_PRESETS` | [06 · D](./06-playbooks.md#d-加一个回测策略预设) |
| 改端口 | `config.toml` + `app.go` + `workbenchctl` + `api.py` CORS | [06 · E](./06-playbooks.md#e-改端口) |
| 改管理器行为 | `cmd/workbench-manager/app.go` + 重新构建 | [04](./04-orchestration.md) |

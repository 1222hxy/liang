# 架构参考 (Architecture Reference)

> 总设计师做架构合规审查时的速查。**权威来源是 `docs/system-design/`**；本文件只做浓缩 + 指路。
> 冲突时信代码，其次信 `docs/system-design/`，最后才是本文件。

---

## 1. 三层架构（改任何东西先定位在哪层）

```
Orchestration (Go)          workbench-manager (Wails GUI) / workbenchctl (TUI)
  cmd/                      读 config.toml，注入 LIANG_* 环境变量，启停 backend+frontend
        │
        ▼
Backend (Python/FastAPI)    spot_mvp/  uvicorn :8000
  spot_mvp/api.py             所有 HTTP/WS 路由；把 Binance 原始响应 normalize 成稳定 DTO
  spot_mvp/binance_gateway    现货公共 REST 网关（唯一出口）
  spot_mvp/futures_gateway    合约公共 REST 网关 + Demo 签名客户端
  spot_mvp/cli.py             CLI + build_client(demo 签名)
  spot_mvp/backtest/          回测子系统（见 finance-quant.md）
        │  HTTP + WS
        ▼
Frontend (Vue 3/Vite)       frontend/src/  vite dev :7584/5173
  api.js                       HTTP 客户端（当前 origin → 8000 回退），唯一 HTTP 出口
  App.vue                      主壳 + 视图；components/backtest/ 回测工作台
```

**分层铁律**：
- 前端**只**调本地 `/api`、`/ws`，**绝不**直连 Binance。
- 现货公共 REST **只经** `BinancePublicRestGateway`；合约经 `BinanceFuturesPublicRestGateway`；Demo 签名**只经** `build_client()`/`build_futures_client()`。
- 后端**先 normalize 再返回**，不把 SDK 原始对象抛给前端。

---

## 2. 硬约束（继承自 05-conventions，不得违反）

- **Demo/公共端点 only**：下单 `demo-api.binance.com`（合约 `demo-fapi.binance.com`）。**禁实盘/主网/真实账户**，除非用户显式改范围。
- **凭证**：只 `BINANCE_DEMO_API_KEY`/`BINANCE_DEMO_API_SECRET`；不硬编码/提交/打印。`/api/health` 只回 bool。
- **下单二次确认**：`/api/orders/place`、`/cancel-all` 需 `confirm=true`，否则 400。
- **永不入库**：`.venv/`、`__pycache__/`、`.env`（除 `.env.example`）、`*.log`、`data/`、`reports/`、`node_modules/`、`dist/`、缓存。
- **虚拟环境**：Windows 一律 `.\.venv\Scripts\python.exe`。

---

## 3. 契约同步纪律（改一侧必须核对另一侧）

| 改了什么 | 必须同步 |
|---|---|
| 新增/改 REST 路由或字段 | `frontend/src/api.js` 调用点 + 消费组件 |
| 改 `normalize_*` 输出字段 | `App.vue` / 回测组件读取处 |
| 改 `BacktestAnalysisReport` schema | 回测组件（KpiGrid/TradeTable/TimeSeriesChart…） |
| 新增前端端口 | `api.py` CORS 白名单 + config.toml/app.go/workbenchctl |
| 改 DTO alias | 前端传参键名（前端一律 camelCase） |
| 新增财经计算 | `tests/` 断言 |

**单一事实来源**：后端路由定义（`api.py`）↔ 前端调用点（`api.js` + 组件）。两侧不一致就是 bug。

---

## 4. "改一个东西要动哪些文件"（Codex 最需要的清单）

| 想做的事 | 至少要碰 |
|---|---|
| 新增公共行情接口 | `binance_gateway.py`（若无方法）→ `api.py`（route+fetch+normalize）→ 前端组件 |
| 新增 Demo 订单接口 | `api.py`（DTO+route，写操作留 confirm）→（可选）`cli.py` → 前端 |
| 改回测报告字段 | `backtest/analysis.py`（build_*）→ 前端回测组件 |
| 加回测策略预设 | `backtest/analysis.py` `STRATEGY_PRESETS`（`id` 唯一、`behavior` 被模拟器支持）|
| 加合约能力 | `futures_gateway.py` → `api.py`（`/api/futures/*`）→ 前端；**下单需先确认范围** |
| 改端口 | `config.toml` + `app.go` + `workbenchctl` + `api.py` CORS（**四处**）|

详细分步见 `docs/system-design/06-playbooks.md`。

---

## 5. 常见陷阱（Codex 最容易踩）

| 陷阱 | 说明 |
|---|---|
| 端口四处不一致 | config 7584 / app.go 7586 / ctl 5173，改端口连 CORS 一起改 |
| 回测任务**不是真异步** | `POST /api/backtests` 同步跑完、事件**预生成**进 `task["events"]`、只存内存 `BACKTEST_TASKS`、重启即丢。`/stream` 只是回放，不是实时。要真异步得重写（06-playbooks F）|
| 两套 summary 字段 | 回测报告 `finalCapital/netProfit`；仪表盘 HFT 摘要 `final_equity/net_pnl`，别混 |
| gateway 有方法 ≠ 有路由 | `ui_klines` 等已在网关但未必接了 REST |
| lightweight-charts 时间戳 | `series.price` time 秒级、升序、唯一 |
| HftBacktest 装法 | Py3.14/Win 要 `--no-deps` 装 `numpy==2.4.6 numba==0.66.0 hftbacktest==2.4.4` |
| 前端直连 Binance | 禁止，一律经本地 `/api`、`/ws` |

---

## 6. 提交前验收（放进每份 spec 的收尾）

1. `pytest` 全绿（动后端）。
2. `npm run dev` 无报错 + 相关 UI 手测（动前端）。
3. `go build ./cmd/...` 通过（动 Go）。
4. `git status` 无被忽略目录的意外文件。
5. 逐条打勾 05-conventions §7 安全红线 + finance-quant.md §8 财经清单。

---

## 7. 系统设计文档地图（Codex 深入时的权威读物）

| # | 文档 | 什么时候读 |
|---|---|---|
| 00 | `docs/system-design/00-overview.md` | 建立整体心智模型 |
| 01 | `docs/system-design/01-backend.md` | 改后端/加接口前 |
| 02 | `docs/system-design/02-backtest.md` | 改回测/报告 schema 前 |
| 03 | `docs/system-design/03-frontend.md` | 改前端前 |
| 04 | `docs/system-design/04-orchestration.md` | 改管理器/端口/部署前 |
| 05 | `docs/system-design/05-conventions.md` | **每次动手前扫一遍** |
| 06 | `docs/system-design/06-playbooks.md` | 执行具体任务照做 |

标签约定：**【现状】** 已实现可依赖；**【目标】** 未实现动前确认范围；**【约束】** 硬规则不得违反；**【验收】** 如何自证。

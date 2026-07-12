# CLAUDE.md

> 每个新会话自动加载本文件。它是**地图 + 硬约束 + 命令速查**。
> 细节不写在这里——按需去读 `docs/system-design/`（下方有索引），避免每次重复灌背景、省 token。

## 这是什么

**Liang Trading Workbench**：面向 **Binance Demo 环境**的现货交易 + 回测分析桌面工作台。四大能力：
1. 实时行情（现货 K 线 / 盘口 / 逐笔 / 24h，走 Binance **公共**端点，无需凭证）
2. Demo 下单（`demo-api.binance.com` 上**模拟**下单/撤单/查询，需 Demo 凭证）
3. 回测分析（Binance 公共 K 线或本地 HftBacktest npz → 规范化 `BacktestAnalysisReport` → UI 可视化）
4. 进程编排（Go 管理器一键启停 backend + frontend）

单机、单用户、桌面工具。**不做**实盘、撮合引擎、多用户/权限。

## 三层架构（多语言）

```
Orchestration (Go)  ──启动/停止──▶  Backend (Python/FastAPI :8000)  ◀──HTTP+WS──▶  Frontend (Vue3/Vite :7584)
  workbench-manager (Wails GUI)        liang/api.py                                frontend/src/App.vue
  workbenchctl (终端 TUI)              uvicorn                                        lightweight-charts 画图
  internal/manager/*                   ──httpx/websockets──▶ Binance（公共 + Demo）
```

- 前端**只**调本地后端 `/api`、`/ws`，**绝不**直连 Binance。
- Binance 公共 REST 只经 `liang/binance_gateway.py` 的 `BinancePublicRestGateway`；Demo 调用只经 `cli.py` 的 `build_client()`。
- 后端把 Binance 原始响应**规范化成稳定 DTO** 再返回前端。

## 目录地图

| 路径 | 内容 |
|---|---|
| `liang/api.py` | FastAPI 后端主入口（行情/账户/订单/回测/WS 路由） |
| `liang/binance_gateway.py` `futures_gateway.py` `cli.py` `network.py` | Binance 网关、CLI、网络层 |
| `liang/backtest/` | 回测：`analysis.py` `binance_data.py` `fees.py` `filters.py` `hft_*.py` |
| `liang/backtest/engine/` | 现货回测引擎：`runner` `broker` `portfolio` `metrics` `indicators` `strategy(_builtin)` |
| `liang/backtest/engine/futures/` | 合约回测引擎；`risk.py` 负责 bracket、mark bar 强平，`funding.py` 负责资金费 |
| `liang/backtest/engine/runtime/` | 统一 `ctx.*` 策略运行时；`scheduler.py` 调度，`dispatcher.py` 回调，`resample.py` 多周期聚合 |
| `frontend/src/` | Vue 3 前端：`App.vue`、`api.js`、`components/backtest/*`、`components/futures/*` |
| `cmd/workbench-manager/` | Go Wails GUI 管理器（`app.go` `tray.go` `memory.go`） |
| `cmd/workbenchctl/` | Go 终端 TUI 管理器 |
| `internal/manager/` | Go 编排共享包（`manager` `config` `port` `service` `proc_*`） |
| `tests/` | pytest：`test_api` `test_engine` `test_backtest_helpers` `test_binance_data` |
| `docs/system-design/` | **权威系统设计文档，深入前先读这里** |
| `docs/ctx/12-delivery-plan-research-workbench-completion.md` | 研究工作台后端阶段 0、A–F 与验证前端 G 已完成关闭；量化控制台 UI-A–UI-L 亦已按 `docs/ctx/13-quant-console-workbench-remediation-plan.md` 完成关闭 |
| `config.toml` | 管理器配置（端口、启动命令） |

## 常用命令（Windows / bash shell）

**Python 一律用项目虚拟环境 `.\.venv\Scripts\python.exe`，不要用系统 python。**

```bash
# 后端
.\.venv\Scripts\python.exe -m uvicorn liang.api:app --host 127.0.0.1 --port 8000
# 前端
cd frontend && npm install && npm run dev        # :7584
# CLI
.\.venv\Scripts\python.exe -m liang ping|ticker|account|balances|open-orders|test-order|place-order|backtest ...
# 测试
.\.venv\Scripts\python.exe -m pytest
# 装依赖（只改 requirements.txt / package.json / go.mod）
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# 构建 Go 管理器
.\build_workbench_manager.ps1
```

Python 3.14/Windows 装 HftBacktest 的变通：`pip install numpy==2.4.6 numba==0.66.0 hftbacktest==2.4.4 --no-deps`（见 `README.md`）。

## 网络与代理

- 访问外网时如果需要代理（包括 Git 推送/拉取、依赖下载和 HTTP 请求），使用本机代理 `http://127.0.0.1:7897`。
- 优先通过当前命令或当前终端会话的 `HTTP_PROXY` / `HTTPS_PROXY` 环境变量启用代理，不要修改用户或系统的全局代理配置。
- PowerShell 示例：`$env:HTTP_PROXY='http://127.0.0.1:7897'; $env:HTTPS_PROXY='http://127.0.0.1:7897'; git push`。

## 硬约束（最高优先级，违反的改动不接受）

1. **交易环境可切换（demo/live/backtest）+ 交易所适配器化**（2026-07-09 用户显式变更范围）：最终目标服务**实盘**，故交易访问必须经**交易所适配器**边界（币安 = 首个 adapter，后续可加其它所），**禁止把 demo 或币安焊死进上层**。但**默认仍只跑 Demo/公共端点**；实盘（主网 `fapi.binance.com`/真实密钥/真单）**默认关闭**，须**显式配置 + 实盘二次确认 + 安全护栏**方可启用——未经用户显式指示，不得连主网或下真单。
2. **凭证**只用 `BINANCE_DEMO_API_KEY` / `BINANCE_DEMO_API_SECRET`（老名字 `BINANCE_TESTNET_*` 已废弃）。绝不硬编码/提交/打印密钥；`/api/health` 只回 bool。
3. **下单二次确认**：`POST /api/orders/place` 与 `/cancel-all` 必须 `confirm=true`，否则 400。前端不得绕过 Demo 确认勾选。
4. **永不入库**：`.venv/`、`__pycache__/`、`.env`（`.env.example` 除外）、`*.log`、`data/`、`reports/`、各 `node_modules/`、`dist/`、缓存。`.gitignore` 已覆盖，别强加。

## 编码规范（要点）

- **Python**：全量类型注解 + PEP585 泛型；Pydantic DTO 用 `alias` 做 camelCase↔snake_case（**前端一律 camelCase**）；错误统一经 `_http_error()`→`HTTPException`，捕获具体异常不裸 `except`；响应先 `normalize_*` 再返回。
- **Vue/JS**：Vue 3 `<script setup>` + `ref/reactive/computed`（**无 Pinia**）；HTTP 只经 `src/api.js` 的 `apiGet/apiPost/...`，不散落 `fetch`。
- **Go**：编排逻辑集中在 `internal/manager/`，两个前端（GUI/TUI）共用。

## 深入文档索引（`docs/system-design/`）

按需读，不要预先全读：

| 文件 | 何时读 |
|---|---|
| `00-overview.md` | 建整体心智模型 |
| `01-backend.md` | 改后端 / API 路由 |
| `02-backtest.md` | 改回测引擎或分析 |
| `03-frontend.md` | 改 Vue 前端 |
| `04-orchestration.md` | 改 Go 管理器 / 进程编排 |
| `05-conventions.md` | **动手前必扫**：硬约束 + 编码/目录/测试规范 |
| `06-playbooks.md` | 常见任务的操作手册 |
| `07-futures-strategy-framework.md` | 合约策略框架 + **合约回测实施进度表**（改合约回测先读这张表看做到哪） |
| `08-backtest-validation-suite.md` | 回测验证套件路线图（walk-forward/过拟合/蒙卡/敏感性）——引擎外层，合约阶段之后做 |

`09-gap-analysis.md` | **差距分析**：现有现货(80%)/合约(35%) vs 币安原版 — 布局/功能/设计/架构四维度 + 4 阶段改进路线图
`09-spot-trading-page-analysis.md` | 现货交易页完整前端逆向：固定flex布局/左右双屏下单/市场选择器/与合约布局差异表
`09-futures-frontend-design.md` | 币安合约页前端设计逆向：布局/字体/颜色/间距/组件规格/交互动效/CSS变量（附完整复刻指南）
`09-futures-contract-ui.md` | 合约专属 UI 深度逆向：三种下单Tab/杠杆弹窗/TP-SL/仓位表12列/信息Tab/浮动交易条/复刻清单
`09-futures-trading-page-analysis.md` | 同上页的后端视角：API 清单/WS 端点/数据结构/认证机制
`10-futures-frontend-remediation.md` | **合约前端整改施工单**：11处"接空气"交互诊断/后端接口可用性表/逐组件差距/7阶段路线(下单闭环→仓位表→底部tab→InfoTab→盘口虚拟滚动→悬浮条→响应式)/不做清单
`12-quant-console-frontend.md` | **新 React 前端（quant console）逐页设计报告**：路由/布局/数据接线/缺口/完成度；旧 Vue 前端已被其取代

## 省 token 的工作习惯（给用户 + 给我自己）

- **换任务就开新会话**（`/clear`），别续着已经变巨大的会话聊——续大会话每轮都要重吃整段历史，最费 token。
- 会话变长但任务没完时，用 `/compact` 压缩历史再继续。
- 有了本文件，新会话不必重讲项目背景；需要细节时按上表**精准读单个文档**，别一次性读一堆。

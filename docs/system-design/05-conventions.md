# 05 · 约束、规范与工作流（Conventions）

> **每次动手前扫一遍。** 这里是不可协商的硬约束 + 编码/目录/测试规范。违反硬约束的改动一律不接受。

---

## 1. 硬约束【约束 · 最高优先级】

来源：`AGENTS.md`、`README.md` Safety Notes、`.gitignore`。

### 1.1 只连 Demo / 公共端点
- **下单/账户只走 `https://demo-api.binance.com`**（`DEMO_REST_BASE_URL`，`cli.py:25`）。
- **禁止**：实盘交易、主网下单、真实账户接入。除非用户**显式变更项目范围**（`AGENTS.md:8`）。
- 公共行情走 `data-api.binance.vision`/`api.binance.com`；历史数据走 `data.binance.vision`。
- 前端**绝不**直连 Binance，一切经本地 `/api`、`/ws`（`docs/binance_interface_coverage.md:67`）。

### 1.2 凭证
- 只用 `BINANCE_DEMO_API_KEY` / `BINANCE_DEMO_API_SECRET`。
- 老名字 `BINANCE_TESTNET_*` 已废弃、代码忽略（`README.md:53`）。
- 来源：`.env`（git 忽略）或 Windows 用户级环境变量。已加载的 Windows 环境变量**优先**于 `.env` 同名项。
- **绝不硬编码、绝不提交、绝不打印密钥**。`/api/health` 只回 bool，不回密钥（`api.py:193`）。

### 1.3 下单二次确认
- `POST /api/orders/place` 与 `/cancel-all` 必须 `confirm=true`，否则 `400`（`api.py:804`,`:833`）。
- 不得在前端绕过「Demo 确认」勾选（`App.vue:1436`）。

### 1.4 永不入库
`.gitignore` 已忽略，**不要强加**：
`.venv/`、`__pycache__/`、`.env`、`.env.*`（除 `.env.example`）、`*.log`、
`data/`、`reports/`、`frontend/node_modules/`、`frontend/dist/`、
`cmd/workbench-manager/frontend/{node_modules,dist}/`、各类缓存。

---

## 2. 环境与命令规范【约束】

来源 `AGENTS.md`：
- **永远用项目虚拟环境跑 Python**。Windows：`.\.venv\Scripts\python.exe`。
- 装依赖：`.\.venv\Scripts\python.exe -m pip install -r requirements.txt`。
- 依赖声明只放 `requirements.txt`（Python）/ `frontend/package.json`（前端）/ `go.mod`（Go）。
- Python 3.14/Windows 的 HftBacktest 变通：`pip install numpy==2.4.6 numba==0.66.0 hftbacktest==2.4.4 --no-deps`（`README.md:85`）。

常用命令速查：
```powershell
# 后端
.\.venv\Scripts\python.exe -m uvicorn spot_mvp.api:app --host 127.0.0.1 --port 8000
# 前端
cd frontend; npm install; npm run dev
# CLI
.\.venv\Scripts\python.exe -m spot_mvp ping|ticker|account|balances|open-orders|test-order|place-order|backtest ...
# 测试
.\.venv\Scripts\python.exe -m pytest
# 构建管理器
.\build_workbench_manager.ps1
```

---

## 3. 编码规范【现状 · 从代码归纳】

### Python
- 全量类型注解，`from __future__ import annotations` 风格；`dict[str, Any]` 等 PEP585 泛型。
- Pydantic DTO 用 `alias` 做 camelCase↔snake_case；**前端一律 camelCase**。
- 错误统一经 `_http_error()`→`HTTPException(detail=...)`；捕获具体异常类型，不裸 `except`。
- Binance 公共 REST **只经** `BinancePublicRestGateway`；Demo 调用**只经** `build_client()`。
- 响应**先规范化再返回**（`normalize_*`），不把 SDK 原始对象直接抛给前端。

### Vue / JS
- Vue 3 `<script setup>`；状态用 `ref/reactive/computed`，**无 Pinia**。
- HTTP **只经** `src/api.js` 的 `apiGet/apiPost/...`，不散落 `fetch`。
- 金额/数量按交易规则取整：`roundDownStep`/`roundDownPrecision`（`App.vue:1146`）。
- 文案中文；数值/时间用 `formatNumber/formatPrice/formatTime` 等统一格式化函数。

### Go
- 每个 `ManagedService`/`service` 用 `sync.Mutex` 保护共享状态。
- 子进程 Windows 下隐藏窗口（`hideCommandWindow`）；kill 用 `taskkill /T /F`。
- 路径/命令解析支持 `{root}/{host}/{port}` 占位。

### 通用注释规范
- 默认**不写注释**；只在「为什么非显而易见」时写一行（隐藏约束、坑、变通）。
- 不写解释「做什么」的注释（好命名自解释），不写引用当前任务/调用方的注释。

---

## 4. 目录与命名约定【现状】

见 [00 目录速查](./00-overview.md#6-一眼看懂改一个东西要动哪些文件) 与 [02 回测目录](./02-backtest.md#7-目录与命名约定现状--约束)。要点：
- 数据集：`data/binance/klines/<SYMBOL>/<INTERVAL>/`、`data/hft/<SYMBOL>-*.npz`、`data/csv/klines/`。
- 报告：`reports/backtests/*.json`（规范化，UI 消费）、`reports/hft-raw/*`（原始）。
- 报告文件名含策略与回放参数，避免互相覆盖。
- 客户端路径经 `_path_for_client` 转相对路径，不泄漏绝对路径。

---

## 5. 测试【现状 · 约束】

- 框架：`pytest==9.1.1`；配置 `pytest.ini`（`testpaths=tests`，`--basetemp=.tmp/pytest`，禁用 cacheprovider）。
- 现有：`tests/test_api.py`（路由）、`tests/test_backtest_helpers.py`（回测辅助）。
- **【约束】** 改后端**必须** `pytest` 全绿；新增路由/schema 字段应补测试。
- 前端无自动化测试 → **UI 改动需手动在浏览器验证**金路径与边界（起 dev server 实际点一遍）。

---

## 6. 契约同步纪律【约束】

后端与前端共享隐式契约，改一侧必须核对另一侧：

| 改了什么 | 必须同步 |
|---|---|
| 新增/改 REST 路由或字段 | `frontend/src/api.js` 调用点 + 消费该字段的组件 |
| 改 `normalize_*` 输出字段 | `App.vue` / 回测组件对应读取处 |
| 改 `BacktestAnalysisReport` schema | 回测组件（KpiGrid/TradeTable/TimeSeriesChart 等） |
| 新增前端端口 | `api.py` CORS 白名单 + config/app.go/workbenchctl（若走管理器） |
| 改 DTO alias | 前端传参键名 |

---

## 7. 安全红线速查【约束】

- [ ] 没有实盘/主网/真实账户代码
- [ ] 没有硬编码或打印的密钥
- [ ] `/place`、`/cancel-all` 保留 `confirm` 门槛
- [ ] 没有把 `data/`、`reports/`、`.env`、日志、`node_modules`、`dist`、`.venv` 加入提交
- [ ] 前端没有直连 Binance
- [ ] 公共 REST 经 gateway，Demo 调用经 `build_client`

---

## 8. 提交前自检【验收】
1. `pytest` 全绿（若动了后端）。
2. `npm run dev` 无报错、相关 UI 手测通过（若动了前端）。
3. `go build ./cmd/...` 通过（若动了 Go）。
4. `git status` 里没有被忽略目录的意外文件。
5. 对照 §7 安全红线逐条打勾。

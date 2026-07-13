# CLAUDE.md

> 新会话快速入口。安全与工程约束以 `AGENTS.md` 为最高优先级；详细文档从
> `docs/README.md` 进入。项目已决定进行运行时平台转型，先读
> `docs/system-design/14-runtime-platform-transition.md`，不要把历史路线图当作当前契约。

## 项目定位

Liang 是单机、单用户的自动化量化研究工作台，主链路包括数据准备、本地策略、
回测与验证、任务运行、风险监控和报告审计。活跃前端是 React 19，不是人工现货
或合约交易终端；旧 Vue 前端已冻结在 `archive/frontend-vue-legacy-20260712/`。

目标产品不再自研完整交易内核：NautilusTrader 将承载事件循环、回测/Live 执行、
订单/账户状态和 venue adapter；Liang 保留 Strategy Bundle、验证、产品级风险政策、
任务编排、报告和 UI。当前代码尚未接入 NautilusTrader，现行标准运行时仍是
`liang/backtest/engine/runtime/`，但已冻结功能扩展，只作为兼容和迁移基线。当前事实
看 `docs/runtime-boundaries.md`，目标和迁移门看
`docs/system-design/14-runtime-platform-transition.md`。

## 不可违反的边界

1. 交易所访问必须经可替换 adapter，以 `venue + market + mode` 解析；Binance 只是
   第一个 adapter，上层不得硬编码 Binance 或 Demo。
2. 支持 `backtest`、`demo`、`live`，默认 `demo`。未经用户显式启用，不连接 live
   主网、不使用真实凭证、不提交真实订单。
3. Live 写操作还必须满足 enable flag、确认短语、单次请求确认和 notional/leverage
   上限；任何一项缺失都应 fail closed。
4. 凭证只放本地 `.env` 或环境变量。禁止提交或打印密钥、`.env`、日志、缓存、
   `data/`、`reports/`、`.venv/`、`node_modules/` 或构建产物。
5. Python 命令一律使用项目虚拟环境；Windows 根目录写法是
   `.\.venv\Scripts\python.exe`。依赖声明只改 `requirements.txt`。

## 当前架构

| 层 | 位置 | 当前职责 |
|---|---|---|
| Backend | `liang/` | FastAPI、CLI、adapter、数据、runtime、回测、报告 |
| Frontend | `frontend/` | React/TypeScript/Vite 研究控制台，使用相对 `/api` 和 SSE |
| Orchestration | `cmd/`、`internal/manager/` | Wails GUI 与终端管理器，共享服务监管逻辑 |
| Strategies | `strategies/` | 本地 Python 策略唯一文件真源 |
| Tests | `tests/`、`frontend/src/**/*.test.*` | Python 和前端契约/行为回归 |

默认服务来自 `config.toml`：backend `127.0.0.1:8000`、collector
`127.0.0.1:8010`、frontend `127.0.0.1:7584`。不要在文档或代码中另造默认端口。

## 常用命令

```powershell
# 安装 Python 依赖
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 后端与前端
.\.venv\Scripts\python.exe -m uvicorn liang.api:app --host 127.0.0.1 --port 8000
Set-Location frontend
npm install
npm run dev

# 质量检查（前端命令在 frontend/ 下）
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe scripts\check_docs.py
npm run typecheck
npm run lint
npm run test
npm run build

# 管理器
.\build_workbench_manager.ps1
```

## 任务入口

| 任务 | 先读 |
|---|---|
| 全局架构或查文档 | `docs/README.md`、`docs/system-design/14-runtime-platform-transition.md`、`docs/system-design/00-overview.md` |
| 运行时转型或 NautilusTrader | `docs/system-design/14-runtime-platform-transition.md`、`docs/runtime-boundaries.md` |
| 后端/API/adapter | `docs/backend-capability-inventory.md`、`docs/system-design/01-backend.md` |
| 策略与 `ctx` | `docs/ctx/README.md`、`docs/runtime-boundaries.md` |
| 回测、报告、验证 | `docs/system-design/02-backtest.md`、`docs/system-design/08-backtest-validation-suite.md` |
| React 前端 | `frontend/README.md`、`docs/system-design/03-frontend.md` |
| L1 | `docs/l1-observed-data-and-matching.md`、`docs/l1-realtime-trading-capability-roadmap.md` |
| 进程、端口、构建 | `docs/system-design/04-orchestration.md`、`config.toml` |

当前代码和测试优先于带日期的交付记录；交付记录优先于早期研究和页面逆向。

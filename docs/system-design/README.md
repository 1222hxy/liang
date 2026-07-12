# Liang 系统设计指南（主索引）

> 本目录是 **Liang Quantitative System** 的权威系统设计指南。目标：任何 agent 读完对应章节后，
> 都能**立即、无偏差地**在现有代码上继续开发。指南同时描述**现状（as-built）**与**目标（target）**，
> 二者用醒目标签区分，见 [约定](#标签约定)。
>
> 正文用中文；**代码符号、接口路径、文件路径、环境变量、命令一律保留英文原文**，以防歧义。

---

## 这是什么系统（30 秒版本）

Liang 是一个以数据、策略、回测、验证、自动任务、风险监控和报告审计为主链路的量化系统。交易所访问必须经过可替换的 adapter 边界；支持 `backtest`、`demo`、`live` 模式，默认使用模拟/Demo，Binance 只是首个 adapter。三层：

| 层 | 技术 | 目录 | 作用 |
|---|---|---|---|
| Backend | Python 3.14 / FastAPI / uvicorn | `liang/` | REST + WebSocket API、exchange adapters、回测与报告生成 |
| Frontend | React 19 / TypeScript / Vite / Tailwind 4 / shadcn | `frontend/` | 自动化量化工作台：策略、实验、数据、任务、报告、审计 |
| Orchestration | Go / Wails | `cmd/workbench-manager`, `cmd/workbenchctl` | 桌面/终端进程管理器，启停 backend + frontend |

**绝对红线**：实盘默认关闭。没有显式 live 配置、确认短语和安全上限时，禁止连接主网、使用真实密钥或提交真实订单；上层不得绕过 exchange-adapter 边界。主前端不提供人工交易终端。
详见根级 `AGENTS.md` 和 [05-conventions](./05-conventions.md#硬约束)。

---

## 文档地图与推荐阅读顺序

按顺序读；每篇都可独立作为参考手册。

| # | 文档 | 内容 | 什么时候读 |
|---|---|---|---|
| — | [README.md](./README.md)（本篇） | 文档地图、标签约定、agent 上手须知 | **最先读** |
| 00 | [00-overview.md](./00-overview.md) | 系统目标、范围、架构图、进程拓扑、数据流、现状/目标全景 | 建立整体心智模型 |
| 01 | [01-backend.md](./01-backend.md) | FastAPI 路由全清单、DTO、Binance gateway、CLI、启动方式 | 改后端 / 加接口前 |
| 02 | [02-backtest.md](./02-backtest.md) | `BacktestAnalysisReport` schema、策略预设、HFT 回测链路、数据/报告目录 | 改回测 / 报告前 |
| 03 | [03-frontend.md](./03-frontend.md) | React 应用壳、路由、API/Query/SSE、主题中心、自动量化 UI 边界 | 改前端前 |
| 04 | [04-orchestration.md](./04-orchestration.md) | `workbench-manager`(Wails) 与 `workbenchctl`(TUI)、`config.toml`、端口/进程逻辑、构建 | 改管理器 / 端口 / 部署前 |
| L1 | [L1 observed data and matching](../l1-observed-data-and-matching.md) | USD-M BBO/Trade 采集、Parquet、完整性校验与 L1 回放 | 行情采集 / 精细撮合 |
| 05 | [05-conventions.md](./05-conventions.md) | 硬约束、编码规范、目录/命名约定、测试、环境变量、安全红线 | **每次动手前都应扫一遍** |
| 06 | [06-playbooks.md](./06-playbooks.md) | 分步操作手册：加行情接口 / 加 REST 路由 / 加前端组件 / 加策略 / 改端口，每步带命令与验收标准 | 执行具体任务时照做 |
| 07 | [07-futures-strategy-framework.md](./07-futures-strategy-framework.md) | 合约策略框架【目标】：统一策略接口、合约执行引擎（做空/杠杆/保证金/强平/资金费）、数据管线、报告扩展、「把策略扔进平台跑」的完整流程与分阶段落地 | 写合约策略 / 建策略运行框架前 |

---

## 标签约定

正文中每个可能引起「现在 vs 将来」混淆的点，都会打标签：

- **【现状】** —— 代码里已经这样实现，可直接依赖。
- **【目标】** —— 计划演进方向，**尚未实现**；动手前需确认是否在本次任务范围内。
- **【约束】** —— 硬性规则，任何改动都不得违反。
- **【验收】** —— 完成某步后如何自证正确。

引用代码位置一律用 `文件路径:行号` 格式，例如 `liang/api.py:932`。行号可能随代码变动漂移，
**以符号名 / 路由路径为准，行号仅作快速定位**。

---

## Agent 上手须知（读完就能动手）

1. **先读根级约束文件**，它们优先级高于本指南的任何建议：
   - `AGENTS.md`（虚拟环境、依赖、demo-only 红线）
   - `README.md`（命令速查）
   - `.gitignore`（哪些东西永远不提交）
2. **永远用项目虚拟环境跑 Python**：Windows 下 `.\.venv\Scripts\python.exe`。见 `AGENTS.md:1`。
3. **默认只用模拟/Demo**：Demo 凭证来自本地 `.env`（git 忽略）或环境变量。Live 使用独立凭证，且只有在显式模式、enable flag、确认短语和安全上限全部满足时才允许。见根级 `AGENTS.md` 与 [05-conventions](./05-conventions.md#环境变量)。
4. **不要提交** `data/`、`reports/`、`.env`、`node_modules/`、`dist/`、`.venv/`、日志、缓存。
5. **改前端契约就要同步后端**，反之亦然：契约的单一事实来源是
   - 后端路由定义（`liang/api.py`）
   - 前端调用点（`frontend/src/lib/api/endpoints.ts`、`queries.ts`、`schemas/` 与对应 `features/`）
   两侧必须一致，见 [06-playbooks](./06-playbooks.md).
6. **回测报告不直接绑定引擎输出**：UI 只消费规范化的 `BacktestAnalysisReport` JSON。
   加引擎 = 产出该 schema 或写一个转换器。见 [02-backtest](./02-backtest.md#schema).

---

## 目录结构速查（顶层）

```text
liang/
├─ liang/               # Python 后端（FastAPI + CLI + 回测）
│  ├─ api.py               #   FastAPI app：所有 HTTP/WS 路由
│  ├─ binance_gateway.py   #   Binance 公共 REST 网关 + 接口覆盖清单
│  ├─ cli.py               #   命令行：ping/ticker/account/order/backtest…
│  ├─ network.py           #   代理绕过（NO_PROXY）辅助
│  └─ backtest/            #   回测子系统
│     ├─ analysis.py       #     报告 schema 构建 + 指标计算 + 数据准备
│     ├─ binance_data.py   #     Binance 公共数据 zip 下载
│     ├─ fees.py filters.py #    费用 / 交易规则
│     ├─ engine/runtime/    #     唯一标准策略运行时
│     └─ microstructure/hftbacktest/ # 归档冻结，仅保留源码
├─ frontend/               # React 19 + TypeScript 主前端
│  └─ src/
│     ├─ app/              #   providers、Hash Router、导航、主题偏好
│     ├─ lib/api/          #   same-origin 客户端、端点、Query hooks、SSE
│     ├─ features/         #   总览/策略/实验/数据/任务/报告/设置/主题
│     └─ components/       #   shadcn UI、布局与只读研究图表
├─ archive/
│  └─ frontend-vue-legacy-20260712/ # 冻结的旧 Vue 前端，不参与构建
├─ cmd/
│  ├─ workbench-manager/   # Wails 桌面进程管理器（GUI）
│  └─ workbenchctl/        # 终端 TUI 进程管理器
├─ bin/                    # 预构建可执行文件
├─ config.toml            # 管理器配置（端口、命令、超时）
├─ data/                   # 本地数据集（git 忽略）
├─ reports/                # 回测报告输出（git 忽略）
├─ tests/                  # pytest
└─ docs/                   # 架构文档（含本指南）
```

---

## 相关既有文档（不要重复，注意交叉引用）

- `docs/backtest-ui-architecture.md` —— 回测 UI 信息架构与报告 schema 的既有说明。本指南 [02](./02-backtest.md) 是其超集。
- `docs/binance_interface_coverage.md` —— Binance 接口覆盖清单（已实现 / next）。与 `liang/binance_gateway.py:17` 的 `BINANCE_INTERFACE_COVERAGE` 同源。

> 若本指南与代码冲突：**以代码为准**，并顺手修正本指南对应条目。

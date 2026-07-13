# Liang 系统设计索引

最后核对：2026-07-13

本目录包含当前架构说明，也保留了已经结束的方案和页面逆向。项目级文档分类、
真相优先级和维护规则以 [`docs/README.md`](../README.md) 为准。

## 当前系统

Liang 是自动化量化研究工作台。活跃产品前端是 React 19，覆盖策略、数据、实验、
任务、验证和报告；不提供人工现货或合约交易终端。Python 后端提供 FastAPI、CLI、
交易所 adapter、标准策略 runtime、回测和报告；Go 层负责桌面与终端进程编排。

项目已决定进行运行时平台转型：目标由 NautilusTrader 承载通用交易内核，Liang
保留产品、策略、验证、风险政策、编排和审计层。当前尚未接入，上述自研 runtime
仍是现行路径但已冻结扩展。目标边界和迁移门以
[14-runtime-platform-transition.md](./14-runtime-platform-transition.md) 为准。

交易所通过 `venue + market + mode` 解析，模式为 `backtest`、`demo`、`live`，默认
`demo`。Binance 是首个 adapter，不是上层固定依赖。Live 默认关闭，必须同时满足
显式模式、enable flag、确认短语、每次写确认和安全上限。

## 当前说明

| 文档 | 状态 | 内容 |
|---|---|---|
| [00-overview.md](./00-overview.md) | 现行 | 产品边界、架构、进程和数据流 |
| [01-backend.md](./01-backend.md) | 现行导航 | 后端模块、API 分组、adapter 和 CLI |
| [02-backtest.md](./02-backtest.md) | 现行 | runtime、兼容 runner、任务、数据和报告边界 |
| [03-frontend.md](./03-frontend.md) | 现行 | React 应用、路由、API、SSE 和 UI 边界 |
| [04-orchestration.md](./04-orchestration.md) | 现行 | Wails/TUI 管理器和 `config.toml` |
| [05-conventions.md](./05-conventions.md) | 现行约束 | 安全、代码、契约、测试和文档规范 |
| [06-playbooks.md](./06-playbooks.md) | 现行操作 | 常见改动的文件范围和验证命令 |
| [08-backtest-validation-suite.md](./08-backtest-validation-suite.md) | 混合 | 已实现验证能力与剩余设计，逐项看状态 |
| [11-multi-symbol-runtime.md](./11-multi-symbol-runtime.md) | 交付记录 | 多标的 runtime 阶段 G–L 的验收记录 |
| [12-quant-console-frontend.md](./12-quant-console-frontend.md) | 交付记录 | 当前 React Quant Console 的设计结果 |
| [13-risk-system-target-architecture.md](./13-risk-system-target-architecture.md) | 目标规范 | 完整风险系统的最终分层、契约、不变量和端到端证据 |
| [14-runtime-platform-transition.md](./14-runtime-platform-transition.md) | 决策规范 | NautilusTrader 目标所有权、legacy 冻结、风险重新分层和 T0-T8 迁移门 |

更细的策略契约从 [`docs/ctx/README.md`](../ctx/README.md) 进入；后端能力状态以
[`backend-capability-inventory.md`](../backend-capability-inventory.md) 为日期快照；
当前标准运行时所有权以 [`runtime-boundaries.md`](../runtime-boundaries.md) 为规范来源；
目标所有权以 [运行时平台转型](./14-runtime-platform-transition.md) 为规范来源。

## 历史材料

以下文档保留作决策追溯，不描述当前产品：

| 文档 | 原用途 | 当前替代入口 |
|---|---|---|
| [07-futures-strategy-framework.md](./07-futures-strategy-framework.md) | 早期合约 runtime 方案 | [runtime boundaries](../runtime-boundaries.md)、[`ctx`](../ctx/README.md) |
| [09-strategy-engine-gap-roadmap.md](./09-strategy-engine-gap-roadmap.md) | 单标的到组合内核的早期差距路线 | [`ctx/09`](../ctx/09-roadmap.md)、[能力清单](../backend-capability-inventory.md) |
| [09-futures-contract-ui.md](./09-futures-contract-ui.md) | Binance 合约 UI 逆向 | [03-frontend](./03-frontend.md) |
| [09-futures-frontend-design.md](./09-futures-frontend-design.md) | Binance 合约视觉逆向 | [03-frontend](./03-frontend.md) |
| [09-futures-trading-page-analysis.md](./09-futures-trading-page-analysis.md) | Binance 合约页面/API 调研 | [后端能力清单](../backend-capability-inventory.md) |
| [09-spot-trading-page-analysis.md](./09-spot-trading-page-analysis.md) | Binance 现货 UI 逆向 | [03-frontend](./03-frontend.md) |
| [09-gap-analysis.md](./09-gap-analysis.md) | 旧 Vue 交易页差距 | [12-quant-console-frontend](./12-quant-console-frontend.md) |
| [10-futures-frontend-remediation.md](./10-futures-frontend-remediation.md) | 旧 Vue 交易页整改 | [12-quant-console-frontend](./12-quant-console-frontend.md) |

历史文件中的 `.vue`、`App.vue`、人工下单组件、旧端口和完成度只反映归档前状态。

## 阅读约定

- **当前可用**：代码已有运行路径，并有测试或明确证据。
- **有限可用**：只覆盖特定 mode、market、backend 或数据规模。
- **目标 / 规划中**：尚不能依赖。
- **交付记录**：记录某日验收结果，不自动覆盖后续代码。
- **历史材料**：只用于理解决策，不得作为实现规格。

代码路径引用优先使用符号或路由；行号可能漂移。任何 live 相关文档都不能降低
`AGENTS.md` 的门控要求。

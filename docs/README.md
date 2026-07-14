# Liang 文档中心

最后核对：2026-07-14

这里是项目文档的唯一入口。仓库里既有当前契约，也保留了实施记录、早期方案、
页面逆向和 Binance 官方文档快照；它们的用途不同，不能按文件名或编号推断权威性。

## 真相优先级

发生冲突时，按以下顺序判断：

1. `AGENTS.md` 的安全和工程约束。
2. 当前代码、配置和自动化测试。
3. 本页列为“现行”的文档。
4. 专题契约和带日期的能力清单。
5. 已完成的交付记录。
6. 路线图、研究报告、页面逆向和外部资料。

路线图描述目标，不证明功能已经实现；交付记录证明某个时间点做过什么，也不自动
覆盖之后的代码。文档中的行号只用于快速定位，符号名、路由和测试才是稳定锚点。

## 先读这些

| 文档 | 状态 | 用途 |
|---|---|---|
| [根 README](../README.md) | 现行 | 安装、启动、常用命令、安全门和产品入口 |
| [系统设计索引](./system-design/README.md) | 现行 | 架构分层、专题地图和历史材料目录 |
| [运行时边界](./runtime-boundaries.md) | 规范 | 标准 runtime、兼容 runner 与冻结 HftBacktest 的所有权 |
| [`ctx` 接口](./ctx/README.md) | 现行 | 策略作者可依赖的接口、状态和限制 |
| [后端能力清单](./backend-capability-inventory.md) | 日期快照 | 原子能力、限制、证据和后续工作包 |
| [React 前端](./system-design/03-frontend.md) | 现行 | 当前工作台路由、数据访问和产品边界 |
| [进程编排](./system-design/04-orchestration.md) | 现行 | Go 管理器、`config.toml` 和服务生命周期 |

## 按任务查找

| 任务 | 入口 |
|---|---|
| 策略生命周期、数据、账户、订单、调度 | [`docs/ctx/`](./ctx/README.md) |
| 撮合、订单能力和 checkpoint | [运行时边界](./runtime-boundaries.md)、[撮合架构](./runtime-matching-engine.md) |
| 回测任务、报告与验证 | [回测与报告](./system-design/02-backtest.md)、[验证套件](./system-design/08-backtest-validation-suite.md) |
| 本地策略、Quick Test、Bar 仓库 | [本地策略交付记录](./ctx/14-local-strategy-workflow-delivery-plan.md)、[Bar 仓库](./ctx/15-bar-warehouse-and-collector.md)、[Quick Test](./ctx/16-quick-test-playground-and-progress.md) |
| Strategy Bundle 目标与迁移 | [Bundle 契约与 A-I 路线图](./ctx/21-strategy-bundle-contract-and-roadmap.md) |
| 四后端共享内核与切换证据 | [统一后端 A-I 实施记录](./ctx/27-unified-strategy-backend-convergence-plan.md)、[运行时边界](./runtime-boundaries.md) |
| L1 采集、质量和回放 | [L1 数据与撮合](./l1-observed-data-and-matching.md)、[能力路线图](./l1-realtime-trading-capability-roadmap.md) |
| Exchange adapter、账户和订单 API | [后端能力清单](./backend-capability-inventory.md)、[Binance 覆盖](./binance_interface_coverage.md) |
| 风险系统目标、路线与当前差距 | [目标架构](./system-design/13-risk-system-target-architecture.md)、[收敛路线图](./ctx/17-risk-system-convergence-roadmap.md)、[R0 契约](./ctx/18-risk-contract-r0.md)、[R1 纯内核](./ctx/19-risk-kernel-r1.md)、[R2 预占账本](./ctx/20-risk-ledger-r2.md)、[R6 后端一致性](./ctx/25-risk-backend-parity-r6-progress.md)、[R7/R8 就绪记录](./ctx/26-risk-cutover-and-live-readiness-r7-r8.md)、[对抗审计](./risk-r2-r3-adversarial-audit.md)、[后端能力清单](./backend-capability-inventory.md) |
| 前端页面和交互 | [React 前端](./system-design/03-frontend.md)、[Quant Console 设计记录](./system-design/12-quant-console-frontend.md) |
| 启动、端口和进程管理 | [根 README](../README.md)、[进程编排](./system-design/04-orchestration.md) |

## 文档分类

### 现行规范

- `runtime-boundaries.md`：策略执行所有权和后端能力差异。
- `runtime-matching-engine.md`：runtime 内部撮合职责。
- `ctx/01` 至 `ctx/08`：按主题拆分的策略接口说明。
- `system-design/00` 至 `06`：系统、后端、回测、前端、编排和工程规范。
- `l1-observed-data-and-matching.md`：L1 存储与重放保证。

### 能力快照与交付记录

- `backend-capability-inventory.md` 是带日期的后端能力底账。
- `ctx/10` 至 `ctx/16`、`ctx/18` 至 `ctx/20`、`system-design/11`、`system-design/12` 记录已实施阶段和验收边界。
- 这些文档适合追溯设计决定；若与当前代码冲突，以代码和测试为准。

### 路线图

- `ctx/09-roadmap.md`、`l1-realtime-trading-capability-roadmap.md` 和部分
  `system-design/08` 内容描述尚未完成的目标。
- [Spot/L1 多品种扩展交接](./market-backend-expansion-handoff-2026-07-14.md)
  记录暂停的试验、错误 capability 冻结和后续组合所有权工作包；它不是已交付能力声明。
- 每一项必须以明确的“当前可用 / 有限可用 / 规划中”标记判断，不能把整篇路线图
  当成已实现功能清单。
- `ctx/17-risk-system-convergence-roadmap.md` 持续记录完整风险系统的交付顺序和证据；
  `system-design/13-risk-system-target-architecture.md` 是最终目标规范，但两者都不证明
  目标能力已经实现。R0-R8 已完成并由 canonical Gate、多策略调度、四后端 parity、
  旧路径零引用、持久 EventLog、恢复锁、USD-M 私有流、受控故障与有界 Demo 写入证明。
  R8 完成不启用 Live：真实外部限流/物理断网、生产时长 SLO 和人工签署继续作为独立
  Live 发布门，当前能力仍以代码、测试和后端能力清单为准。
- `ctx/21-strategy-bundle-contract-and-roadmap.md` 是每策略一个 Bundle 的当前契约；
  新建策略使用 `ctx-v1` 文件包，顶层 `strategies/*.py` 只保留兼容。统一风险 Gate
  已执行 Bundle 的 `risk.mode/clip_policy`，当前产品状态为 `enforced`；历史报告保留
  其生成时的 `declared-only` 值，不做原地改写。
- `ctx/27-unified-strategy-backend-convergence-plan.md` 记录 Bar/L1 Replay Driver、
  Demo/Live Venue Driver、共享 Account Kernel、统一 checkpoint/报告证据和四后端
  conformance 的 A-I 切换。它不授权 Live；mainnet 仍默认关闭。

### 历史与研究材料

以下内容保留用于决策追溯，不是当前实现规格：

- `system-design/14-runtime-platform-transition.md` 是已冻结的 NautilusTrader 备选底座
  架构、迁移成本和测试参考；不属于当前路线图，不授权安装或迁移。
- `system-design/07-futures-strategy-framework.md` 和
  `system-design/09-strategy-engine-gap-roadmap.md` 的早期 runtime 方案。
- `system-design/09-futures-*`、`09-spot-*`、`09-gap-analysis.md`、
  `10-futures-frontend-remediation.md` 的旧 Vue 人工交易终端材料。
- `聚宽.md`、`deep-research-report-策略.md`、`Bar级虚拟流动性模型设计.md` 的
  调研原稿。
- `基于风险的风控系统模型设计报告.md` 的原始风险模型推导；已对齐结论以
  `system-design/13-risk-system-target-architecture.md` 为准。
- `backtest-backend-hardening.md`、`backtest-ui-architecture.md` 和
  `strategy-engine-implementation-plan.md` 的早期交接或实施计划。

### 外部快照与本机工具

- `external/binance-api/` 是 2026-07-10 的 Binance 官方文档镜像，不描述 Liang
  的实现状态；先读该目录自己的 README。
- `mcp-chrome-devtools.md` 是本机 Agent 工具说明，不属于产品架构。
- `Typora_Hook_Log.txt` 是工具诊断记录，不属于项目文档阅读路径。

## 维护规则

1. 新增现行文档时必须在本页登记状态和入口。
2. 同一个事实只设一个规范来源，其他文档使用链接，不复制长段内容。
3. 设计目标必须标“规划中”或“目标”，已实现能力必须给出代码或测试锚点。
4. 变更端口、路由、环境变量、运行时边界或前端技术栈时，同步更新根 README、
   本页及对应专题文档。
5. 旧方案不静默删除；在文件顶部标明“历史材料”和替代文档。
6. 提交前运行：

   ```powershell
   .\.venv\Scripts\python.exe scripts\check_docs.py
   ```

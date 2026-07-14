# 完整风险系统收敛路线图

> 状态：**R0–R8 已完成；Live 发布门保持关闭**
> 更新日期：2026-07-14
> 目标规范：[完整风险系统目标架构](../system-design/13-risk-system-target-architecture.md)
> 当前事实：[后端能力清单](../backend-capability-inventory.md)、[订单与风险](./05-orders-and-risk.md)

本文只管理从当前实现到目标架构的交付顺序和验收门槛。目标语义以目标架构为准；
本文的“完成”必须附代码、测试、报告或运行证据，不能用文档勾选代替实现。

## 1. 已锁定决策

| 主题 | 决策 |
|---|---|
| 风控分层 | 可选策略上下文、可屏蔽动态模型、不可屏蔽硬安全 Gate |
| 策略模式 | `dynamic` 与 `guardrail_only` |
| 无保护订单 | 不强制拒绝，标记 `UNPROTECTED` 并按保守名义敞口放缩 |
| 有效保护 | 必须是当前后端可执行、数量绑定、可审计的 `ProtectionPlan` |
| Gate 输出 | `PASS / CLIP / REJECT`；默认缩量，可声明 `all_or_none` |
| 动态状态 | 完整 `NORMAL / CAUTION / DELEVERAGE / LOCKED` |
| 灾难状态 | 独立 `HALTED`，任何策略不能屏蔽 |
| 策略预算 | 先稳定单策略标识和账本，最终支持多策略原子竞争 |
| 后端范围 | Bar、L1、Demo、Live 使用统一风险语义 |
| 当前引擎 | canonical Gate；临时 RiskEngine 已删除，不提供 legacy 模式 |
| 切换方式 | 已一次性替换，生产路径不存在运行时双轨 |
| 产品证据 | 端到端覆盖报告、UI 和 AI Context |

## 2. 当前基线

当前 runtime 已有确定性的订单前检查、名义敞口限制、挂单最坏路径、杠杆一致性、
回测回撤停机，以及 Demo/Live session 的快照门禁和清理行为。这些能力是过渡期安全
措施，不是最终领域模型。

R0 已在独立 `liang.risk` 包中冻结目标领域对象、单位、严格序列化和保护能力矩阵；
R1 已实现无副作用指标规则、硬规则、最严格聚合、完整动态档位和独立 HALTED 状态
迁移；R2 已实现四层预算、原子预占、UNKNOWN 对账、持仓风险释放和 checkpoint
重放；R3 已实现受保护最大损失、未保护名义敞口、安全 CLIP 和原子 Gate 预占。R4
已完成 `ctx.risk` 的独立只读接口，R5 已完成 staged 报告、API、UI 和 AI Context。
R6 已完成 adapter-neutral venue 对账、四后端 parity、多策略共享账户调度、原子预算
竞争、策略暂停隔离和 checkpoint 等价验证。R7 已把 Bar、L1、Demo、Live 一次性切换
到 canonical Gate，并删除临时 RiskEngine 和兼容双轨。R8 已完成 checkpoint/恢复锁、
UNKNOWN 熔断、持久 kill switch、保护守护、结构化告警、fsync + SHA-256 EventLog、
USD-M 私有流健康门/REST gap 屏障、只读 Demo soak/跨进程恢复、受控故障演练和有界
Demo 订单 soak。真实 Demo 写入验收结束时无持仓、活动单、UNKNOWN 或风险预算残留。

Live 默认关闭、显式确认、adapter 安全上限和 canonical approval 防重放均继续生效。

## 3. 里程碑总览

| 里程碑 | 状态 | 目标 |
|---|---|---|
| R0 · 契约冻结 | 已完成 | 冻结领域对象、单位、状态、策略模式和后端能力 |
| R1 · 纯风险内核 | 已完成 | 建立无副作用规则评估、聚合和完整状态机 |
| R2 · 预算与预占 | 已完成 | 建立四层风险账本和可靠订单状态迁移 |
| R3 · 双路径与缩量 | 已完成 | 实现 ProtectionPlan、UNPROTECTED 和安全 CLIP |
| R4 · 策略与解释接口 | 已完成 | 提供可选 `ctx.risk` 和不可变决定证据 |
| R5 · 产品证据链 | 已完成 | 接入快照、报告、UI 和 AI Context |
| R6 · 多策略与后端一致性 | 已完成 | 原子预算竞争和 Bar/L1/Demo/Live 契约验证 |
| R7 · 一次性切换 | 已完成 | 统一替换临时 RiskEngine 并删除旧路径 |
| R8 · Demo 与 Live 验证 | 已完成 | 离线安全、恢复、受控故障和有界 Demo 写入验收完成；Live 仍关闭 |

## 4. R0 · 契约冻结

**目标**：在写执行代码前冻结风险语言，确保所有后端和产品层使用同一含义。

**主要交付物**：领域对象字段和版本规则；USDT 风险金额、名义额、比例、数量和
方向的单位约定；`dynamic/guardrail_only`；`auto/all_or_none`；受保护/未保护分类；
四档动态状态与 `HALTED`；后端 ProtectionPlan 能力矩阵；配置和不可变快照结构。

**验收门槛**：目标对象可以表达单/多品种、部分成交、未知订单、保护替换、策略
标识和恢复状态；不存在同名字段跨后端单位不同；所有目标字段明确 required、
optional 或 capability-gated。

**完成证据**：契约评审记录、序列化样例、兼容性表和契约测试清单。

**完成记录（2026-07-12）**：领域对象位于 `liang/risk/contracts.py`，严格 v1 JSON
编解码位于 `liang/risk/serialization.py`，Bar/L1/Demo/Live 保护能力矩阵位于
`liang/risk/capabilities.py`。评审结论、单位表、字段分类、序列化样例和兼容性表见
[R0 契约冻结记录](./18-risk-contract-r0.md)。`tests/test_risk_contracts.py` 定向验收
结果为 `19 passed`，全量 Python 回归为 `709 passed`。该完成状态只代表 R0 公共语言
已冻结，不代表新 Gate 已接管订单。

## 5. R1 · 纯风险内核

**依赖**：R0。

**目标**：实现不访问网络、不修改账户和订单的确定性风险计算核心。

**主要交付物**：规则协议、`RuleResult`、规则聚合器、完整四档状态机、灾难状态、
权益高点与交易日边界、回撤/日亏/连亏/保证金/未保护风险/数据质量/订单异常规则，
以及政策版本和原因码注册表。

**验收门槛**：相同快照和政策产生字节级稳定决定；多规则取最严格状态和数量上限；
进入、保持、恢复和重启状态均可确定回放；异常或缺失输入不能默认为安全。

**完成证据**：规则单元测试、状态迁移表、属性测试和固定输入输出向量。

**完成记录（2026-07-12）**：原因码和版本注册位于 `liang/risk/reasons.py`，纯规则
位于 `liang/risk/rules.py`，确定性聚合和状态迁移位于
`liang/risk/state_machine.py`，编排与固定证据位于 `liang/risk/kernel.py`。指标定义、
硬规则、迁移表、固定 SHA-256 和边界见 [R1 纯内核交付记录](./19-risk-kernel-r1.md)。
R0+R1 定向验收为 `41 passed`。纯内核没有 runtime、adapter、网络或订单写依赖，
全量 Python 回归为 `731 passed`；当前临时 Gate 仍保持权威。

## 6. R2 · 预算与预占账本

**依赖**：R0、R1。

**目标**：使同一风险预算不能被活动订单或策略重复消费。

**主要交付物**：账户、策略、品种和订单四层账本；稳定 `strategy_id`；风险预占
事件；接受、部分成交、完全成交、撤单、拒绝、过期、UNKNOWN 和对账迁移；
checkpoint、恢复与幂等规则。

**验收门槛**：接受与预占原子完成；部分成交守恒；仅在确认终态后释放；UNKNOWN
不释放；checkpoint 前后预算一致；单策略 session 已使用与多策略兼容的标识和账本。

**完成证据**：守恒测试、故障注入、checkpoint parity 和并发预占测试。

**完成记录（2026-07-12）**：纯订单迁移位于 `liang/risk/ledger_events.py`，原子四层
账本位于 `liang/risk/ledger.py`，持仓风险绝对值对账位于
`liang/risk/ledger_positions.py`，严格 checkpoint 和事件重放位于
`liang/risk/ledger_checkpoint.py`。状态表、守恒式、幂等规则、固定 SHA-256 和边界见
[R2 预算与预占账本交付记录](./20-risk-ledger-r2.md)。初始定向验收为 `17 passed`；
2026-07-13 对抗硬化后为 `24 passed`，R0–R2 风险定向为 `65 passed`。当前 runtime
仍未接入该账本。

## 7. R3 · 双路径与安全缩量

**依赖**：R1、R2，以及各后端交易规则能力声明。

**目标**：让任何策略都可以提交目标数量，由 Gate 计算最终安全数量。

**主要交付物**：ProtectionPlan 有效性和原子覆盖分配；包含费用、滑点和缓冲的最大损失模型；
UNPROTECTED 名义敞口模型；保证金和流动性数量上限；`PASS/CLIP/REJECT`；安全步长
取整；`auto/all_or_none`；Reduce-only 和反转分类。

**验收门槛**：无保护订单可以缩量而非强制拒绝；无可执行绑定保护不得冒充受保护；
缩量后不突破任何批准上限；低于最小订单时拒绝；减仓永不反向；请求、批准和预占
数量完全一致。

**完成证据**：边界表、精度和最小名义额测试、保护失效测试、跨后端决定向量。

**完成记录（2026-07-12）**：交易所无关意图和交易规则位于
`liang/risk/gate_types.py`，纯数量计算位于 `liang/risk/sizing.py`，最新预算重算和
原子预占编排位于 `liang/risk/gate.py`。双路径公式、决定顺序、固定 SHA-256、反转
边界和未接管 runtime 的说明见 [R3 双路径与安全缩量交付记录](./22-risk-gate-r3.md)。
2026-07-13 对抗硬化后定向验收为 `21 passed`；完整 Python 回归在 R3–R5 合并验收中
执行。

## 8. R4 · 策略与解释接口

**依赖**：R1–R3。

**目标**：让风险参与策略决策，但不成为策略必须使用的仓位算法。

**主要交付物**：只读 `ctx.risk` 快照、纯预检和限制视图；策略风险模式与缩量政策；
订单计划中的可选保护和审计原因；不可变 Risk Decision；策略回调和查询接口。

**验收门槛**：完全不读取 `ctx.risk` 的策略仍可运行并由 Gate 缩量；
`guardrail_only` 只跳过动态规则；预检不预占且不等于许可；真实 place 使用最新
快照重新评估；策略无法修改政策、账本或状态。

**完成证据**：ctx parity、策略兼容性、权限边界和回调顺序测试。

**完成记录（2026-07-12）**：未来 `ctx.risk` 的只读接口、最新快照装配和追加式决定
日志位于 `liang/risk/strategy_api.py`。读取/预检/place 语义、回调顺序、Ledger
source snapshot 边界和未接管 runtime 的说明见
[R4 策略与解释接口交付记录](./23-risk-strategy-api-r4.md)。R4 定向验收为 `7 passed`，
2026-07-13 对抗硬化后，受影响的 R2–R4 联合回归为 `52 passed`。

## 9. R5 · 产品证据链

**依赖**：R4 和稳定的报告 schema。

**目标**：从每次风险判断追溯到报告、UI 和 AI 可解释证据。

**主要交付物**：不可变风险参数快照；决定和状态事件；PASS/CLIP/REJECT、原因、
缩量率、开放风险、预占和保护偏差报告；风险工作区；AI Context 结构化读取接口。

**验收门槛**：前端不重新计算风险；报告能解释任何缩量或拒绝；动态状态和灾难
状态明确区分；AI 只能解释和比较，不能改政策、解除状态或启用 Live。

**完成证据**：schema 测试、报告 fixture、UI 组件测试、端到端审计样例。

**完成记录（2026-07-12）**：canonical 报告和原子持久化位于
`liang/risk/evidence.py`，workspace/AI 只读投影位于 `liang/risk/product.py`，GET-only
路由位于 `liang/risk/api.py`，前端页面位于
`frontend/src/features/risk/risk-workspace-page.tsx`。报告 schema、API/AI 权限边界、
UI 字段和未接管 runtime 的说明见
[R5 产品证据链交付记录](./24-risk-product-evidence-r5.md)。后端定向为 `6 passed`，
前端风险相关为 `8 passed`。R3–R5 合并验收：风险定向 `99 passed`，全量 Python
`862 passed, 1 skipped`，全量前端 `66 passed`；Ruff、文档检查、TypeScript、前端
lint、生产构建和桌面/移动视觉检查全部通过。

## 10. R6 · 多策略与跨后端一致性

**依赖**：R2–R5。

**目标**：完成最终并发模型并证明统一语义不是文档声明。

**主要交付物**：多策略共享账户调度、原子预算竞争、策略暂停隔离；Bar、L1、Demo
和 Live adapter 的风险输入适配；统一能力降级和一致性测试矩阵；可比较的 venue
source sequence、fill watermark 和 reconciliation boundary；ProtectionPlan 激活、
取消、失败、替换和风险迁移事件；终态后的迟到成交收敛。

**验收门槛**：并发订单不能重复消费预算；某策略恶化不错误锁死其他策略；所有
后端对共同能力产生相同决定；能力不足时明确降级或拒绝；因果等价的成交、撤单和
持仓快照排列收敛到相同预算与 checkpoint；过期 source sequence 不得覆盖新风险；
保护失效立即迁移为未保护风险或执行政策动作；Live 路径测试不连接 mainnet、不使用
真实密钥、不发送真实订单。

**完成证据**：并发测试、后端 parity、故障注入和离线 Live adapter 测试。

**完成记录（2026-07-13）**：`MultiStrategyRuntime`、strategy-scoped gateway、
多 profile `RuntimeRiskGateController` 和 venue reconciler 已进入标准 runtime。
`tests/test_multi_strategy_runtime.py` 覆盖共享账户预算、异常隔离和逐 bar checkpoint
等价；四后端实际 gateway parity、乱序/迟到成交/保护迁移证据见
[R6 完成记录](./25-risk-backend-parity-r6-progress.md)。

## 11. R7 · 一次性切换

**依赖**：R0–R6 全部完成。

**目标**：在一个受控变更中将标准 runtime 全部切换到新 Gate，不保留长期双轨。

**切换前门槛**：完整回归通过；配置和 checkpoint 迁移可验证；历史报告仍可读取；
Bar、L1、Demo 的决定和账本已验收；对抗审计中的 venue 水位线、乱序事件和保护
生命周期问题已全部关闭；回滚方案只回滚整个发布，不在运行时选择 legacy 引擎；
Live 继续关闭。

**主要交付物**：统一装配点、配置迁移、旧原因码映射、临时 RiskEngine 删除、旧
测试迁移和文档状态更新。

**完成证据**：全量测试、迁移测试、代表性策略回测对比、发布检查表和旧路径零引用。

**完成记录（2026-07-13）**：Bar、L1、Demo 和 Live 订单路径只调用
`RuntimeRiskGateController`；临时 `runtime/risk.py`、legacy 构造参数和双决定分支已
删除。全量 Python 回归为 `901 passed, 1 skipped`，Ruff 通过，旧类名在产品和测试中
零引用。2026-07-14 Bundle/API/UI 的 `riskEnforcementStatus` 已由 `declared-only`
切为 `enforced`，历史报告保持原值。原因码、all-or-none 反手迁移和 Live canonical
approval 防重放见
[R7/R8 记录](./26-risk-cutover-and-live-readiness-r7-r8.md)。

## 12. R8 · Demo 与 Live 验证

**依赖**：R7，以及账户/订单流、持久事件日志、恢复和运维能力。

**目标**：先用 Demo 验证真实接口稳定性，再建立 Live 显式启用条件。

**主要交付物**：快照新鲜度、订单 UNKNOWN 对账、重启恢复、保护守护、kill switch、
告警、运行手册和人工确认流程。

**验收门槛**：Demo 长时间运行无预算泄漏；断网、超时、重复响应、进程重启和保护
失效均有确定行为；Live 默认仍为关闭；只有显式配置、确认短语、每次写确认、安全
上限和运维检查全部满足时才允许进入 Live adapter。

**完成证据**：Demo soak、受控故障演练、恢复审计和 Live safety dry-run。人工签署
检查表属于后续 Live 启用发布门，不由自动化代签，也不阻塞 R8 工程里程碑收口。

**完成记录（2026-07-14）**：严格 JSON live checkpoint、重启 reconcile 锁、持久
kill switch、UNKNOWN 阈值、保护 watchdog、结构化 alert、链式 durable EventLog、
venue 时间校准、USD-M 私有流自动重连/健康门/REST gap 屏障，以及 timeout/重复响应/
UNKNOWN 恢复演练均已完成。真实 Demo 已完成私有流、新进程 checkpoint 恢复、5 分钟
有界写入 soak 和只读受控故障演练。429/418 是 adapter 边界的一次性注入，用于验证
风险锁和退避恢复；没有主动制造交易所限流，也不冒充交易所主动返回。运行中自然出现
的网络超时被保留在证据中，所有已提交订单的验收或清理最终均归零。

Live 默认关闭、独立凭证、全局确认、逐次写确认、上限和 canonical approval 防重放
继续生效。真实 exchange-originated 429/418、长期无人值守运行和人工签署是 Live 发布
评审输入，不改变 R8 工程完成状态，也不授权连接 mainnet。详细证据见
[R7/R8 记录](./26-risk-cutover-and-live-readiness-r7-r8.md)。

## 13. 一次性替换完成后的约束

R7 已遵守一次性替换原则：R0–R6 独立开发和验收，最终在一个变更中删除临时 Gate，
没有建立供用户选择的 legacy/new 双引擎配置。

一次性替换不等于无验证切换：所有规则、账本和后端适配必须先通过离线、回放和
Demo 证据；区别只是最终运行时不会长期保留两套权威风险决定。

## 14. 路线图维护规则

1. 里程碑状态只使用“规划中 / 进行中 / 已完成 / 阻塞”。
2. 标记完成时必须填写完成日期、代码符号、测试命令和结果、报告或运行证据。
3. 新需求先判断属于哪个目标对象或里程碑，不得重新引入临时 RiskEngine 或风险双轨。
4. 若目标规范发生变化，先更新规范和决策表，再调整里程碑，不让代码反向定义契约。
5. 当前能力变化同步更新 `05-orders-and-risk.md` 和后端能力清单。
6. R7 后只有代码、测试和运行证据已接入标准路径的能力才能标记为当前可用。

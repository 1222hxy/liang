# R5 产品证据链交付记录

> 状态：**已完成（只读产品面，默认 staged）**
> 完成日期：2026-07-12
> 目标规范：[完整风险系统目标架构](../system-design/13-risk-system-target-architecture.md)
> R4 依赖：[策略与解释接口交付记录](./23-risk-strategy-api-r4.md)

R5 将 R0–R4 的不可变风险事实连接到 canonical 报告、只读 API、结构化 AI Context
和前端风险工作区。所有输出默认 `activationStatus=staged`，明确表示新版 Gate 尚未在
R7 前接管当前订单路径。

## 1. 证据报告

`liang/risk/evidence.py` 定义 `liang.risk.report` v1。报告冻结：

- 完整版本化 `RiskPolicy` 参数快照；
- 按事件时间排序的 `RiskSnapshot`；
- 绑定原始 `RiskOrderIntent` 的 `RiskDecisionNotice`；
- 当前四层预算、预占和完整 Ledger 事件；
- 动态状态与灾难状态的独立迁移事件；
- 后端近似声明和 staged/active 状态。

服务端汇总而不是前端重算以下事实：

| 类别 | 字段 |
|---|---|
| 决定 | PASS/CLIP/REJECT 数量、决定缩量率、批准数量缩减率 |
| 风险 | 请求/批准/预占风险、开放风险、剩余风险 |
| 峰值 | 预占峰值、未保护风险峰值 |
| 预算 | 账户、策略、品种和订单作用域 |
| 保护 | 受保护/未保护决定、无效保护回退、覆盖不足缩量 |
| 贡献 | 策略和品种的请求、批准与预占风险 |
| 状态 | 动态/灾难组合的停留时间和状态事件 |
| 恢复 | 活动预占、UNKNOWN 预占和 Ledger 序列 |

报告使用 canonical JSON 和原子 `os.replace()` 落盘。读取时严格验证顶层字段、版本化
契约 envelope、Decimal 文本、意图字段、决定/状态/Ledger 连续序列和汇总守恒；未知
字段、重复字段、非有限数、断裂序列或契约漂移均 fail closed。固定报告 SHA-256 为：

```text
74ed734d70b597fa88e81c631ca696bde8932b01ef22daa127fdb12681052982
```

## 2. 只读 API

`liang/risk/api.py` 只注册 GET 路由：

| 路由 | 输出 |
|---|---|
| `GET /api/risk/workspace` | 最新报告的前端投影；无报告时返回稳定空状态 |
| `GET /api/risk/reports` | 风险报告索引 |
| `GET /api/risk/report` | 严格原始报告 |
| `GET /api/risk/ai-context` | 全报告或指定决定的结构化解释事实 |

报告路径限定在 `reports/risk` 的直接子文件，拒绝绝对路径、目录和越界。没有创建、
修改、删除、解锁、Live enable 或真实交易确认端点。

## 3. AI Context 边界

`liang/risk/product.py` 将原因和决定性规则分类到 `hard_gate`、`dynamic_model`、
`protection` 和 `trading_rules`，并提供批准比例、适用预算剩余量、策略/品种比较和后端
近似。响应固定声明能力：

```text
explainDecisions=true
compareContributions=true
modifyPolicy=false
releaseReservations=false
changeRiskState=false
enableLive=false
confirmRealTrading=false
```

AI Context 只能读取和比较证据，不能借助该接口改变系统状态。

## 4. 风险工作区

前端实现位于 `frontend/src/features/risk/risk-workspace-page.tsx`，API schema 位于
`frontend/src/schemas/risk.ts`。导航新增“风险工作区”，页面展示：

- 独立的动态状态与灾难状态；
- 当前策略模式和缩量政策；
- 四层预算、预占、未保护和剩余风险；
- 请求数量到服务端批准数量的决定审计；
- 原因、保护偏差、策略贡献、品种贡献和后端近似；
- staged/active 权威状态及稳定空状态。

浏览器只做格式化和展示筛选，不从价格、仓位、政策或预算重新计算批准数量。

## 5. 定向验收

后端：

```powershell
.\.venv\Scripts\python.exe -m ruff check liang\risk liang\api.py tests\test_risk_evidence.py
.\.venv\Scripts\python.exe -m pytest tests\test_risk_evidence.py -q
```

结果：Ruff 通过，`6 passed`。覆盖三种决定汇总、原始证据、固定向量、原子持久化、
严格 schema、workspace/AI 投影、空状态、路径越界和 GET-only 路由。

前端：

```powershell
npm run typecheck
npm run lint
npm run test -- src/schemas/risk.test.ts src/features/risk/risk-workspace-page.test.tsx src/app/navigation.test.ts
npm run build
```

结果：类型检查、lint、生产构建通过，风险相关 `8 passed`。

R3–R5 合并验收（2026-07-13）：风险定向 `99 passed`，全量 Python
`862 passed, 1 skipped`，全量前端 `66 passed`；Ruff、文档检查、TypeScript、前端
lint 和生产构建全部通过。Chrome DevTools 在 1440×1000 和 412×915 视口验证风险工作区，
两端均无横向页面溢出、控制台错误或页面异常，staged 状态、预算和决定审计完整渲染。

## 6. 未包含范围

- R7 前不会从当前 runtime 自动生成 active 报告或接管订单。
- Bar/L1/Demo/Live 证据 parity、provider 和多策略隔离属于 R6。
- 当前没有启用 Live、连接 mainnet、读取真实密钥或发送真实订单。
- venue source sequence、fill watermark、乱序成交/持仓快照收敛、ProtectionPlan
  取消/失败/替换和终态迟到成交必须在 R6/R8 关闭，R7 前不得切换。

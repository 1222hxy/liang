# R4 策略与解释接口交付记录

> 状态：**已完成（独立装配，R7 前不暴露到当前 runtime）**
> 完成日期：2026-07-12
> 目标规范：[完整风险系统目标架构](../system-design/13-risk-system-target-architecture.md)
> R3 依赖：[双路径与安全缩量交付记录](./22-risk-gate-r3.md)

R4 提供未来 `ctx.risk` 的完整只读接口，同时保持策略可以完全不使用该接口。策略只
决定目标订单；`RiskStrategySession.place()` 仍会用最新快照重新评估并调用不可绕过
的 Gate。当前实现是 R7 前的独立装配件，没有挂入现有 runtime 或 Live 路径。

## 1. 公共接口

核心实现位于 `liang/risk/strategy_api.py`：

| 对象 | 职责 |
|---|---|
| `RiskContext` | 冻结快照、状态、限制、纯预检、决定查询和回调注册 |
| `RiskContextRead` | 一次内部一致的政策、快照、策略档案、评估和限制读取 |
| `RiskLimitsView` | 当前策略可见的硬上限、动态状态、灾难状态和账本余额 |
| `RiskStrategySession` | 每次读取最新事实，组装 Gate 请求并执行最终预占 |
| `RiskDecisionJournal` | 追加式决定通知、幂等查询和回调失败记录 |
| `RiskDecisionNotice` | 绑定原始意图、最终决定和预占事件的不可变证据 |

`RiskContext` 不暴露 Ledger、reserve、政策修改或状态迁移方法。它返回的政策、快照、
策略档案、限制、预算和通知均为 frozen dataclass 或 tuple。策略可以注册观察回调，但
不能借此修改最终决定。

## 2. 读取与预检语义

`ctx.risk.read()` 从同一个最新 `RiskSnapshot` 生成 `RiskEvaluation` 和限制视图，保证
读取内的 `snapshot_id` 一致。限制视图明确区分：

- `risk_mode=dynamic / guardrail_only`；
- 动态 `NORMAL / CAUTION / DELEVERAGE / LOCKED`；
- 独立 `disaster_state` 和 `halted`；
- `hard_blocked` 与 `dynamic_blocked`；
- 当前策略可见的账户、策略和品种预算；
- 冻结硬上限和全部触发原因。

`ctx.risk.preflight(intent)` 每次读取新快照并调用纯 Gate 预检。它不写决定日志、不创建
预占，也不产生执行许可。后续 place 不复用预检结果。

## 3. 最终 place 与快照推进

`RiskStrategySession.place()` 固定执行：

```text
latest RiskSnapshot
  -> evaluate_risk(policy, snapshot)
  -> normalize InstrumentTradingRules
  -> Gate 在 Ledger 锁内重新计算
  -> PASS/CLIP 时原子预占
  -> 追加 RiskDecisionNotice
  -> 按注册顺序通知观察回调
```

Ledger 的初始化 `source_snapshot` 冻结会话账户、后端、币种、模型、策略模式和政策，
但不再错误地把启动时 `snapshot_id` 当作永久 ID。决定可以引用 Gate 验证过的更新
快照；Ledger 继续拒绝早于会话基线或与会话身份、模型和政策冲突的决定。这一调整
保持 checkpoint v1 和事件重放字节契约不变。

## 4. 决定解释与回调

每个通知同时保存冻结的 `RiskOrderIntent` 和 `RiskDecision`，因此策略审计原因、可选
保护计划、请求参数、批准数量、原因和预占事件不会在接口层丢失。查询支持全部通知、
按 `decision_id` 查询和按 `intent_id` 查询最新决定。

回调只用于观察：它们在预占成功后按注册顺序执行。单个回调异常会转为不可变
`RiskCallbackFailure`，不会撤销 Gate 决定、跳过后续回调或伪装成下单失败。R7 接入
执行网关时，回调和实际提交之间的运维事件顺序还需纳入端到端验收。

## 5. 定向验收

```powershell
.\.venv\Scripts\python.exe -m compileall -q liang\risk tests\risk_testkit.py tests\test_risk_strategy_api.py
.\.venv\Scripts\python.exe -m ruff check liang\risk tests\risk_testkit.py tests\test_risk_strategy_api.py
.\.venv\Scripts\python.exe -m pytest tests\test_risk_strategy_api.py -q
```

R4 定向结果为 `7 passed`。2026-07-13 对抗硬化后，受影响的 R2–R4 账本、Gate 和
策略接口测试为 `52 passed`。覆盖只读边界、预检无副作用、不读取 context 的策略、最新快照重算、
`guardrail_only` 硬上限、回调顺序/隔离和不可变查询。

## 6. 未包含范围

- 当前 `RuntimeContext` 尚无 `risk` 字段；R7 才执行一次性接线。
- 当前订单路径仍使用临时 `RiskEngine`，没有双权威决定。
- 报告、持久证据、API、UI 和 AI Context 属于 R5。
- Bar/L1/Demo/Live provider 与执行 parity 属于 R6。
- Live 仍默认关闭；本阶段没有网络访问或真实订单。

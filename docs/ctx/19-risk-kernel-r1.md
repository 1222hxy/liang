# 风险系统 R1 纯内核交付记录

> 状态：**已完成（纯计算内核，未接管订单 Gate）**
> 完成日期：2026-07-12
> 输入契约：[R0 风险契约冻结记录](./18-risk-contract-r0.md)
> 目标与后续：[完整风险系统收敛路线图](./17-risk-system-convergence-roadmap.md)

R1 把复杂度收敛到三条单向边界：

```text
RiskPolicy + RiskSnapshot
          ↓
rules.py：每条规则独立读取，产出不可变 RuleResult
          ↓
state_machine.py：取最严格状态、最小数量上限并迁移 RiskState
          ↓
kernel.py：校验版本/时间，编排并输出稳定 RiskEvaluation 证据
```

这些模块不导入 runtime、adapter、交易所 SDK、网络客户端、账户可变账本或订单
gateway。它们不能提交订单、预占预算、修改账户、解除 `HALTED` 或启用 Live。

## 1. 交付对象

| 代码 | 单一职责 |
|---|---|
| `liang/risk/reasons.py` | 稳定原因码、动态 threshold 原因生成和独立 registry version |
| `liang/risk/rules.py` | `RiskRule` 协议、政策指标规则、不可屏蔽快照/灾难规则 |
| `liang/risk/state_machine.py` | `RuleAggregation`、最严格聚合、进入/保持/恢复和交易日迁移 |
| `liang/risk/kernel.py` | 输入一致性校验、规则编排、`RiskEvaluation` 和固定证据序列化 |

公共入口是：

```python
from liang.risk import evaluate_risk, dumps_risk_evaluation

evaluation = evaluate_risk(policy, snapshot)
evidence = dumps_risk_evaluation(evaluation)
```

`manual_recovery_confirmed` 是纯输入事实，默认 `False`。R1 不提供产生该确认的权限
接口；未来只能由受控运维边界提供，策略不能自行确认。

## 2. 动态指标定义

全部计算使用固定精度 34 位、`ROUND_HALF_EVEN` 的局部 Decimal context，不读取进程
全局 Decimal context。阈值比较使用 `observed >= threshold`，因此边界值会立即进入
对应档位。

| `RiskMetric` | v1 观测值 | 缺失/非法行为 |
|---|---|---|
| `DRAWDOWN_RATIO` | `(max(high_watermark, equity) - equity) / max(...)`，不小于 0 | 高水位或权益无法形成正分母时 `LOCKED` |
| `DAILY_LOSS_RATIO` | 同一政策时区交易日内 `(day_start_equity - equity) / day_start_equity` | 非正分母时 `LOCKED`；跨日先按 0 评估并重置日初权益 |
| `CONSECUTIVE_LOSS_COUNT` | `RiskState.consecutive_loss_count` | 契约已保证非负整数 |
| `MARGIN_UTILIZATION_RATIO` | `initial_margin_amount / equity_amount` | 非正权益时 fail closed |
| `UNPROTECTED_RISK_RATIO` | 当前 scope 预算的 `unprotected_risk_amount / account equity` | scope 预算缺失时 `LOCKED`，不假设为 0 |
| `MARKET_DATA_AGE_MS` | 数据质量快照的行情年龄 | `null` 时 `LOCKED` |
| `ACCOUNT_DATA_AGE_MS` | 账户快照年龄 | `null` 时 `LOCKED` |
| `ORDER_DATA_AGE_MS` | 订单快照年龄 | `null` 时 `LOCKED` |
| `UNKNOWN_ORDER_COUNT` | scope 内 `UNKNOWN` 或要求对账的订单数 | 无订单时为 0；UNKNOWN 不释放由 R2 账本实现 |

阈值输出完整 `NORMAL / CAUTION / DELEVERAGE / LOCKED`。当指标已经低于触发阈值、
但仍高于 `recover_below` 时，规则保持 `CAUTION` recovery band，防止阈值附近抖动。

账户级回撤、日亏、连亏、保证金和数据时效只产生 ACCOUNT scope 结果；未保护风险
与 UNKNOWN 数量可展开到账户、策略、品种和订单。多策略 scope 各自生成
`RuleResult`，聚合前不会把 A 策略的 UNKNOWN 归因给 B 策略。

## 3. 不可屏蔽硬规则

R1 将硬规则和动态规则分开返回。未来 `guardrail_only` 只能忽略
`dynamic_results`，不能忽略 `hard_results`。

| 硬规则 | 触发结果 |
|---|---|
| 权益 `<= 0` | `HALTED`，原因 `risk.disaster.invalid_equity` |
| 账户未对账 | `LOCKED + reject` |
| 数据质量 `STALE / UNAVAILABLE` | `LOCKED + reject` |
| 任一行情/账户/订单年龄缺失或超过硬上限 | `LOCKED + reject` |
| 存在 UNKNOWN 或要求对账的订单 | `LOCKED + reject` |
| 保证金利用率达到普通硬上限 | `LOCKED + reject` |
| 回撤达到灾难线 | `HALTED` |
| 保证金利用率达到灾难线 | `HALTED` |

R1 尚未接收订单意图，因此杠杆、单笔名义额、账户/品种敞口和交易规则的逐单硬检查
仍由当前临时 Gate 负责；它们会在 R3 新 Gate 评估中接入，不属于本次状态快照规则。

## 4. 聚合语义

`aggregate_rule_results()` 与输入顺序无关，先按稳定 `result_id` 排序，再执行：

1. 动态档位取最严格状态。
2. 所有非空 `quantity_limit` 取最小值。
3. 任一 `reject` 即聚合拒绝，任一 `halt` 即聚合停机。
4. 原因码去重排序，保留所有触发原因。
5. `decisive_rule_ids` 同时记录造成最严格状态、拒绝、停机或最小数量的规则。
6. 不同 snapshot、不同 policy version 或重复 result ID 直接拒绝聚合。

`RiskEvaluation` 同时保存 `dynamic_aggregation`、`hard_aggregation` 和
`combined_aggregation`。R4 可以据策略模式选择应用层次，状态机仍使用 combined
事实保持账户安全。

## 5. 状态迁移

| 当前与输入 | 下一状态 |
|---|---|
| 更严格规则触发 | 立即升级到目标档位 |
| 同档规则持续 | 保持档位与进入时间 |
| 规则缓解但最短保持期未结束 | 保持原档，记录 `risk.state.minimum_hold` |
| 规则缓解但要求人工恢复且未确认 | 保持原档，记录 `risk.state.manual_confirmation` |
| 恢复条件、保持期和人工确认全部满足 | 降到当前规则要求的档位，可直接恢复 `NORMAL` |
| 新灾难规则触发 | 动态档位置 `LOCKED`，独立灾难状态进入 `HALTED` |
| 已经 `HALTED`，指标恢复或传入普通恢复确认 | 继续 `HALTED`，只接受未来专用 operator clear 流程 |

每次评估递增 `state_version`。只有档位或灾难状态变化才更新 `entered_at_ms` 和
`last_transition_at_ms`。状态同时更新权益高水位；跨政策时区交易日时，将本地午夜
转换回 UTC epoch ms，并以当前权益建立新的日初基线。

`RiskState` 保存最短保持截止、人工确认要求和恢复条件，因此 checkpoint round-trip
之后相同下一快照会产生相同结果。短暂价格反弹不会绕过 recovery band、保持期或
人工门。

## 6. 版本与确定性

一次评估证据同时锚定：

- R0 wire `schema_version`；
- `policy_id / policy_version`；
- `model_version`；
- `capability_version`（后续逐单决定使用）；
- R1 `RISK_EVALUATION_VERSION`；
- 独立 `RISK_REASON_REGISTRY_VERSION`；
- 输入 `snapshot_id` 和每条结果的 `result_id`。

输入政策与快照的币种、模型版本或政策版本不一致，时间倒退、快照组成部分来自未来、
政策时区不可用，都会抛出 `RiskKernelInputError`。未来 Gate 必须把该异常解释为
fail closed，不能转换成 PASS。

固定正常向量的规范 JSON SHA-256 为：

```text
76a7e2e45c3ad12419a0ce6c52a2bbfc0a1a864ba4d4f3ad88856de502ca8347
```

## 7. 验收证据

`tests/test_risk_kernel.py` 覆盖：

- 九类动态驱动和 inclusive 阈值边界；
- 动态/硬/combined 三类聚合、输入顺序不变和最小数量上限；
- NORMAL、CAUTION、DELEVERAGE、LOCKED、独立 HALTED；
- 最短保持、人工恢复、recovery band 和 HALTED 粘滞；
- 高水位、政策时区交易日边界、连续亏损输入；
- 多策略 scope 归因；
- 未对账、缺失年龄、陈旧数据、UNKNOWN、缺失预算和非法权益 fail closed；
- checkpoint JSON round-trip 后的下一步 parity；
- 原因码注册、纯规则协议和固定字节向量；
- 政策/快照版本错配、未来输入、时间倒退和非法时区拒绝。

定向命令：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_risk_kernel.py tests\test_risk_contracts.py -q
```

结果：`41 passed`（R1 `22`，R0 `19`）。

全量回归：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

结果：`731 passed`。

## 8. R2 接口边界

R2 可以消费 `RiskEvaluation` 建立账户、策略、品种和订单四层预占账本，但不得：

1. 在规则内直接修改账本；
2. 在订单 UNKNOWN 时释放 held risk；
3. 用 float 重算 R1 Decimal 结果；
4. 把预检当作许可；
5. 在 R7 前让新内核部分接管现有订单路径。

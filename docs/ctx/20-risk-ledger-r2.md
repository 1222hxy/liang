# 风险系统 R2 预算与预占账本交付记录

> 状态：**已完成（独立内存账本，未接管订单 Gate）**
> 完成日期：2026-07-12
> 上游：[R0 契约](./18-risk-contract-r0.md)、[R1 纯内核](./19-risk-kernel-r1.md)
> 路线：[完整风险系统收敛路线图](./17-risk-system-convergence-roadmap.md)

R2 解决一个具体问题：风险决定通过后，到订单明确终态前，同一预算不能被再次消费。
实现仍位于独立 `liang.risk` 包，不调用当前 runtime、订单 gateway 或交易所 adapter。

```text
已批准 RiskDecision
       ↓ 同一账本锁内检查预算并写 held risk
RiskLedgerEvent(RESERVED) + 四层 RiskBudgetSnapshot
       ↓
ACK / PARTIAL / FILLED / CANCEL / REJECT / EXPIRE / UNKNOWN / RECONCILE
       ↓
held risk ↔ position risk / released risk（严格守恒）
       ↓
确认持仓快照 PositionRiskReconciliationEvent
       ↓
平仓后释放 position risk，保留订单级历史证据
```

## 1. 模块所有权

| 模块 | 职责 |
|---|---|
| `liang/risk/ledger_events.py` | 订单状态到 `RiskReservation` 的纯迁移和不可变事件 |
| `liang/risk/ledger.py` | 四层预算、单锁原子预占、事件提交和回放 |
| `liang/risk/ledger_positions.py` | 权威持仓风险绝对值更新，解决平仓后的预算释放 |
| `liang/risk/ledger_checkpoint.py` | 严格 JSON checkpoint、版本拒绝、事件重放和 fingerprint |

所有外部可见对象是 frozen dataclass 或 tuple。账本内部字典和锁不暴露；查询返回不可变
快照。R2 没有文件落盘服务，checkpoint 字符串由未来持久层负责原子保存。

## 2. 四层预算

每次风险增加预占同时更新：

| Scope | Key | 作用 |
|---|---|---|
| `ACCOUNT` | `account_id` | 所有策略共享的账户风险上限 |
| `STRATEGY` | `account_id + strategy_id` | 单策略预算和归因 |
| `SYMBOL` | `account_id + optional strategy_id + symbol` | 品种总预算或策略内品种预算 |
| `ORDER` | `account_id + strategy_id + symbol + engine_order_id` | 单项批准、预占、成交与释放证据 |

动态模式要求账户、策略和至少一个适用品种预算都存在且有 `dynamic_risk_limit_amount`。
`projected position_risk + reserved_risk` 在写入前逐层检查；任一层超限，整个事务不变。

`guardrail_only` 不执行动态预算拒绝，但仍在四层账本记录实际风险。它可以让共享账户的
动态预算剩余变成 0，从而阻止其他 `dynamic` 策略继续增加风险；不能通过屏蔽自己的
模型伪造账户仍有余量。逐单名义额、杠杆和保证金硬上限仍由当前 Gate 和后续 R3 Gate
负责。

## 3. 预占与订单状态

批准的风险增加决定必须有正的 `reservation_id`，且 R2 要求
`reserved_risk_amount == approved_risk_amount`。`REDUCING` 和 `REJECT` 不创建预占。

| 输入事实 | Reservation | 风险变化 |
|---|---|---|
| `RESERVED` | `HELD / SUBMITTING` | 全部批准风险进入 held |
| `ACCEPTED / WORKING` | `HELD` | 不释放、不转换 |
| `PARTIALLY_FILLED` | `PARTIALLY_CONVERTED` | 按累计成交比例从 held 转到 position |
| `FILLED` | `CONVERTED` | 全部 held 转到 position |
| 确认 `CANCELED / REJECTED / EXPIRED` | `RELEASED` 或 `PARTIALLY_CONVERTED` | 已成交部分转 position，剩余确认释放 |
| `UNKNOWN` | `UNKNOWN` | 数量和 held risk 原样保留，必须对账 |
| UNKNOWN 后已知状态 | `RECONCILED` 事件 | 使用同一迁移规则，绝不按超时猜终态 |

两条守恒式每次构造 `RiskReservation` 都会校验：

```text
filled_quantity + remaining_quantity + released_quantity = approved_quantity
held_risk + converted_risk + released_risk = approved_risk
```

成交风险比例使用固定 34 位 Decimal context；最后一个 held/released 分量用总额减法
吸收 Decimal 除法余数，因此守恒是精确相等，不使用 float epsilon。

累计成交只能单调增加。终态不能再次迁移，已经确认释放的数量不能后来成交。UNKNOWN
不允许携带未经确认的新成交；对账回与先前相同的部分成交量合法且不会重复转换风险。

## 4. 持仓风险对账

订单预占只负责从 held 转到 position，不能推断仓位何时真正关闭。R2 因此使用
`PositionRiskReconciliationEvent` 接收账户系统已经确认的绝对持仓风险：

- 一个事件必须同时包含账户、策略和品种 scope；
- 只替换 position risk、未保护持仓风险和持仓名义额；
- 活动订单 held risk 与剩余挂单名义额由账本重新叠加，不能被持仓快照覆盖；
- ORDER scope 保留原订单转换历史，不作为当前账户可用预算的重复来源；
- 平仓对账为 0 后，账户/策略/品种预算立即可以重新预占；
- `source_version` 全局去重，同一持仓快照不能换 event ID 重放。

该边界避免根据 reduce-only 文本、策略标签或本地目标仓位猜测风险已经消失。只有确认的
账户持仓快照可以释放 position risk。

## 5. 原子性与幂等

`RiskLedger.reserve()` 在同一个 `RLock` 临界区内执行：

1. 校验决定与冻结策略、账户、后端、政策、snapshot ID 一致；
2. 检查账户、策略和品种预算；
3. 构造 `RiskReservation` 和 ORDER budget；
4. 计算四层余额候选副本；
5. 全部成功后一次替换内部状态并追加连续 sequence 事件。

异常发生在提交前，预算、预占、事件数和 sequence 保持不变。并发测试用两个线程同时
竞争 100 USDT 预算、各请求 60，只允许一个成功。

`event_id` 是所有记录的幂等键：完全相同命令返回原事件；同 ID 不同内容抛出
`RiskLedgerConflict`。`decision_id`、`reservation_id` 和持仓 `source_version` 也各自
唯一。事件 sequence 从 1 连续递增，checkpoint 重放不接受缺口或乱序。

## 6. Checkpoint 与恢复

checkpoint envelope 为：

```json
{
  "schema": "liang.risk.ledger",
  "schema_version": 1,
  "ledger_sequence": 3,
  "source_snapshot": {"schema": "liang.risk", "contract_type": "RiskSnapshot"},
  "events": []
}
```

真实对象包含完整 R0 envelope 和事件。每条记录显式标记 `reservation` 或
`position_reconciliation`；Decimal 仍以规范字符串保存。reader 拒绝未知版本、未知或
缺失字段、重复 JSON key、非规范 Decimal、未知事件类型和非连续 sequence。

恢复不是直接信任最终余额，而是从冻结 `source_snapshot` 通过同一公开 `reserve()`、
`record_order_state()` 和 `reconcile_position_risk()` 顺序重放。任何一步得到不同事件，
恢复立即失败。恢复后事件、预占、四层预算、幂等水位和再次序列化字节完全相同。

单预占固定 checkpoint 的 SHA-256 为：

```text
f61930909e7d3c3f015bbddd7027699cf381164c45a793024c5a2d3f54fc5793
```

## 7. 验收证据

`tests/test_risk_ledger.py` 当前覆盖：

- 账户/策略/品种/订单四层原子预占；
- 动态预算超限事务回滚和缺失预算 fail closed；
- `guardrail_only` 跳过动态拒绝但继续完整记账；
- 两线程共享账户预算竞争；
- ACK、部分成交、完全成交、撤单、UNKNOWN 和对账迁移；
- UNKNOWN held risk 不释放及相同部分成交对账；
- 数量与风险精确守恒、受保护/未保护归因；
- 平仓持仓对账释放预算，以及持仓和剩余挂单分离；
- event ID、decision ID、reservation ID、source version 幂等；
- 回退成交、终态写入和事件碰撞的故障注入；
- checkpoint strict reader、完整重放、fingerprint 和固定向量；
- 多策略共享账户、策略预算隔离；
- 动态风险与硬名义额的双线程原子竞争；
- 全局 engine order ID、共享预算时间和固定 Decimal context；
- 完整作用域持仓对账及账户/策略/品种汇总守恒；
- source、sequence、events 的单锁 checkpoint 读取。

定向命令：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_risk_ledger.py -q
```

初始交付结果为 `17 passed`。2026-07-13 对抗硬化后结果为 `24 passed`。

R0–R2 风险定向与全量回归：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_risk_contracts.py tests\test_risk_kernel.py tests\test_risk_ledger.py -q
.\.venv\Scripts\python.exe -m pytest -q
```

初始交付结果为风险定向 `58 passed`、全量 `748 passed`。对抗硬化后的 R0–R2 风险
定向为 `65 passed`；最新全量结果记录在 R3–R5 合并验收中。

## 8. 当前限制与 R3 边界

R2 只接受已经批准的 `RiskDecision`，不计算最大安全数量。当前限制是有意的：

1. `RiskLedger` 仍是进程内对象；checkpoint 不自动写数据库或磁盘。
2. `source_snapshot` 冻结账本会话身份和初始预算。R3/R4 Gate 可以提交引用更新
   `snapshot_id` 的决定，但必须在同一临界区验证快照/评估，并与 source snapshot 的
   账户、后端、币种、模型、策略模式和政策一致；不能拿旧预检结果直接调用。
3. 持仓风险金额来自账户风险适配层的确认快照，R2 不自行给仓位定价。
4. 多策略数据结构和原子竞争已经可用，但生产调度、隔离与跨后端 parity 属于 R6。
5. 在 R7 前，该账本不会部分接管当前 runtime 订单。
6. 跨订单成交与权威持仓快照要做到任意因果等价排列收敛，仍需要 R6 adapter 提供
   可比较的 venue source sequence、fill watermark 和 reconciliation boundary。
7. 保护取消、失败和替换后的风险迁移需要 R6/R8 的 ProtectionPlan 事件适配；在此
   之前不得切换 R7。

R3 已在同一 Decimal 语义上实现 ProtectionPlan 最大损失、UNPROTECTED 名义敞口、
连续数量上限、步长向下取整和 `PASS / CLIP / REJECT`，并把批准结果原子交给本账本
预占；R4 已验证 place 使用更新快照时仍保持账本连续性和 checkpoint v1 契约。

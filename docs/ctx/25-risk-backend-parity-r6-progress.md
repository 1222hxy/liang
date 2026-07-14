# R6 场所对账与后端一致性完成记录

> 状态：**已完成**
> 更新日期：2026-07-13
> 路线图：[完整风险系统收敛路线图](./17-risk-system-convergence-roadmap.md)
> 目标规范：[完整风险系统目标架构](../system-design/13-risk-system-target-architecture.md)

本记录说明 R6 已实现的边界和完成证据。R7/R8 后续记录见
[R7 风险切换与 R8 Live 就绪记录](./26-risk-cutover-and-live-readiness-r7-r8.md)。
本文不授权 Live 交易。

## 1. 已实现范围

`liang/risk/venue.py` 建立 adapter-neutral 场所事实和确定性重物化边界：

- 使用可比较的 source epoch/sequence、fill watermark 和 reconciliation boundary；
- 因果等价的成交、撤单和持仓快照排列收敛为相同 ledger/checkpoint；
- 过期 source sequence 只能保留为证据，不能覆盖更新风险；
- 终态后的迟到成交仍转换已成交风险，不错误释放预算；
- ProtectionPlan 激活、替换、失败和 UNKNOWN 会迁移覆盖、锁定新风险或触发 HALT；
- canonical checkpoint 可严格恢复并保持物化 fingerprint。

`liang/backtest/engine/runtime/risk_gate.py` 组装每次运行唯一的 canonical Gate、
风险账本、场所 reconciler、决定 journal 和只读 `ctx.risk`。Bar、L1、Demo 和 Live
标准订单网关均通过该控制器授权有效订单；runtime/adapter 硬约束对开仓、减仓和
翻仓路径都不可绕过。

策略 Bundle 的 `risk.mode` 与 `risk.clip_policy` 已进入 Bar 和 L1 运行装配；Live
session 可显式接收相同声明，并按 `environment=demo|live` 生成正确 backend 证据。
Live 默认仍为 demo/dry-run，真实写入继续受 adapter 安全配置、确认短语和限额约束。

## 2. 一致性和故障证据

测试覆盖：

- 实际 Bar、L1、Demo、Live 网关对共同无保护订单产生相同 outcome、批准数量、
  名义风险、风险金额和预占语义；
- Live parity 使用离线 dry-run adapter，不创建网络连接、不读取密钥、不发送订单；
- 并发 Gate 和 Ledger 测试证明账户预算、保证金空间、挂单槽位和保护覆盖不会双花；
- L1 竞争 reduce-only 订单不能绕过 backend 数量约束；
- 混合秒/毫秒时间源按单调 snapshot 时间归一化，订单事实不能落在快照未来；
- Live 成交领先仓位快照时保持 fail closed，并在仓位水位追平后恢复正常判断。

本轮验收：

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check liang tests scripts
.\.venv\Scripts\python.exe scripts\check_docs.py
```

R6 切换基线为 Python `901 passed, 1 skipped`。加入 R7/R8 当前改动后的最新结果为
Python `954 passed, 1 skipped`；Ruff、文档检查、前端 TypeScript、lint、`70 passed`、
生产构建和 Go `./cmd/... ./internal/...` 均通过。最终跨栈证据见
[R7/R8 记录](./26-risk-cutover-and-live-readiness-r7-r8.md)。

## 3. 多策略完成证据

`MultiStrategyRuntime` 已实现标准 runtime 的多策略共享账户调度、稳定 strategy ID
路由、scoped order view、独立 state/scheduler/callback 和策略暂停隔离。所有策略共享
一个账户、订单簿、Gate、Ledger 和 venue reconciler，账户预算不会被多个 controller
重复消费。

产品级测试覆盖：

- 两个策略并发申请时账户预算原子缩量且不双花；
- 单个策略异常只暂停并撤销自身订单；
- 每个 bar checkpoint 边界恢复后结果与不中断运行完全相等；
- 多策略 profile、预算、订单归属和 controller checkpoint 严格恢复。

R6 至此完成。Demo soak、人工签署和 Live 运行授权仍属于 R8，不能从 R6 完成状态
推导为已完成。

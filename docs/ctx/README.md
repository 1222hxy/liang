# Liang `ctx` 策略接口文档

最后核对：2026-07-14。项目级文档分类和真相优先级见
[`docs/README.md`](../README.md)，执行后端能力差异以
[`runtime-boundaries.md`](../runtime-boundaries.md) 为准。

`ctx` 是策略代码与交易引擎之间的稳定边界。策略通过它读取当前时点可见的
行情、账户和仓位快照，并通过订单命令表达交易意图；策略不直接访问撮合器、
账户可变对象、交易所 SDK 或网络客户端。

本文档集同时承担两项职责：

1. 准确说明当前代码已经提供的接口。
2. 继续设计可供回测、模拟盘和显式启用的实盘共同使用的长期契约。

参考设计来自 [聚宽研究报告](../聚宽.md)，但 Liang 不照搬股票平台语义。
加密交易所的订单状态不确定性、现货库存、合约双向仓位、保证金、24/7
交易和适配器边界都需要显式建模。

## 状态标记

所有文档使用以下状态，策略作者应先看状态再使用接口：

| 标记 | 含义 |
|---|---|
| **当前可用** | 已在当前代码中实现并有运行路径 |
| **有限可用** | 已实现，但有单标的、单周期、回测专用或语义不完整等限制 |
| **已设计** | 契约方向已经确定，尚不能当作当前 API 调用 |
| **规划中** | 仅记录演进方向，名称和签名仍可能调整 |

文档中的代码块如果没有特别标注，默认以回测或模拟环境为例。任何真实交易都
必须经过运行模式、显式确认、安全限额和独立凭证门控。

## 文档导航

| 文档 | 内容 |
|---|---|
| [01-design-principles.md](./01-design-principles.md) | `ctx` 的边界、命名、兼容性和设计原则 |
| [02-strategy-lifecycle.md](./02-strategy-lifecycle.md) | 原生策略、脚本 façade、生命周期和回调设计 |
| [03-data-api.md](./03-data-api.md) | `ctx.data`、时间可见性、历史窗口和指标 |
| [04-account-and-positions.md](./04-account-and-positions.md) | `ctx.account`、`ctx.positions` 和未来组合视图 |
| [05-orders-and-risk.md](./05-orders-and-risk.md) | 订单意图、Ticket、状态机、成交和风险拒绝 |
| [06-scheduling-and-state.md](./06-scheduling-and-state.md) | `params`、策略状态、调度、日志和检查点 |
| [07-backtest-demo-live-consistency.md](./07-backtest-demo-live-consistency.md) | 回测、模拟盘、实盘的一致性边界 |
| [08-examples.md](./08-examples.md) | 均线、合约多空、订单追踪和风险示例 |
| [09-roadmap.md](./09-roadmap.md) | 从当前实现演进到稳定 `ctx` 契约的顺序 |
| [10-current-contract-implementation.md](./10-current-contract-implementation.md) | A–F 分层记录当前实现、公共契约、测试锚点与剩余边界 |
| [11-delivery-plan-funding-to-contract-closure.md](./11-delivery-plan-funding-to-contract-closure.md) | 已完成的 funding、state/scheduler、回调、强平、多周期和文档收口计划 |
| [12-delivery-plan-research-workbench-completion.md](./12-delivery-plan-research-workbench-completion.md) | 已完成的研究函数、验证、动态 universe、checkpoint 与 misfire 交付记录 |
| [13-quant-console-workbench-remediation-plan.md](./13-quant-console-workbench-remediation-plan.md) | 已完成的 React Quant Console UI-A–UI-L 交付记录 |
| [14-local-strategy-workflow-delivery-plan.md](./14-local-strategy-workflow-delivery-plan.md) | 本地策略工作流交付记录；顶层 `*.py` 现为兼容入口 |
| [15-bar-warehouse-and-collector.md](./15-bar-warehouse-and-collector.md) | 1m Bar 仓库、采集、重采样与数据源迁移 |
| [16-quick-test-playground-and-progress.md](./16-quick-test-playground-and-progress.md) | Quick Test Playground 与策略进步查看器的当前规格/交付记录 |
| [17-risk-system-convergence-roadmap.md](./17-risk-system-convergence-roadmap.md) | canonical Gate 已切换，R8 Demo/Live 验收继续推进的风险路线图 |
| [18-risk-contract-r0.md](./18-risk-contract-r0.md) | 已冻结的风险领域对象、单位、版本规则、能力矩阵和 R0 验收证据 |
| [19-risk-kernel-r1.md](./19-risk-kernel-r1.md) | 已完成的纯风险规则、聚合、状态迁移、确定性和 R1 验收证据 |
| [20-risk-ledger-r2.md](./20-risk-ledger-r2.md) | 已完成的四层预算、原子预占、UNKNOWN 对账、持仓释放和 checkpoint 证据 |
| [21-strategy-bundle-contract-and-roadmap.md](./21-strategy-bundle-contract-and-roadmap.md) | 当前 Bundle-first 契约、`ctx-v1`、冻结快照、迁移与 Agent Skill 路线图 |
| [22-risk-gate-r3.md](./22-risk-gate-r3.md) | 已完成的双路径风险、ProtectionPlan、安全 CLIP 和原子 Gate 证据 |
| [23-risk-strategy-api-r4.md](./23-risk-strategy-api-r4.md) | 已完成的只读 `ctx.risk` 契约与决定解释接口 |
| [24-risk-product-evidence-r5.md](./24-risk-product-evidence-r5.md) | 已完成的 staged 报告、只读 API、风险工作区和 AI Context |
| [25-risk-backend-parity-r6-progress.md](./25-risk-backend-parity-r6-progress.md) | 已完成的 R6 场所对账、四后端 Gate parity 与多策略调度证据 |
| [26-risk-cutover-and-live-readiness-r7-r8.md](./26-risk-cutover-and-live-readiness-r7-r8.md) | R7 单 Gate 切换证据与 R8 离线恢复、熔断及外部待办 |
| [27-unified-strategy-backend-convergence-plan.md](./27-unified-strategy-backend-convergence-plan.md) | 已完成的 A-I 统一策略后端、共享交易内核、保证金 policy 与四后端切换证据 |

## 当前顶层对象

当前原生 `RuntimeContext` 的公开表面如下：

```python
ctx.data
ctx.account
ctx.positions
ctx.orders
ctx.universe
ctx.state
ctx.scheduler
ctx.risk
ctx.symbol
ctx.instrument_type
ctx.params
ctx.now
ctx.index
```

兼容性盘点：

| 对象 | 状态 | 当前说明 |
|---|---|---|
| `ctx.data` | **有限可用** | bar 回测支持多 symbol 因果窗口、向上多周期聚合、mark、funding 和周期指标；L1/live 仍单 symbol |
| `ctx.account` | **当前可用** | Bar/L1 读取共享 Account Kernel；Demo/Live 读取 venue 权威快照的原子内核投影；cash/cross/isolated 使用统一 policy |
| `ctx.positions` | **有限可用** | one-way/hedge 使用统一 position key；`target_*`/`close`/`set_leverage` 仍路由到正常订单、风险和 adapter 链路；产品多账户/多 symbol venue 会话仍有限 |
| `ctx.orders` | **当前可用** | 下单、撤单、查询挂单、查询成交、成本估算和 ID 生成 |
| `ctx.universe` | **有限可用** | Bar runtime 可切换已预加载候选池的 active subset；L1/live 拒绝实质动态变化 |
| `ctx.params` | **当前可用** | `ctx-v1` 由冻结 manifest 严格解析并深只读；旧 class/façade 字典只属 compatibility |
| `ctx.now` / `ctx.index` | **当前可用** | 当前决策点的时间整数和 bar 索引 |
| `ctx.clock` | **已设计** | 统一事件时间、可见时间和 bar 边界 |
| `ctx.state` | **当前可用** | 严格 JSON-native 策略状态；Bar runtime 支持确定性 checkpoint/resume，Live session 支持原子 checkpoint、EventLog 水位绑定和首次 reconcile 锁；应用任务服务仍未持久化 |
| `ctx.portfolio` | **已设计** | 原生对象尚未加入；脚本 façade 已有当前 cross-margin 账户的多 symbol 组合投影 |
| `ctx.accounts` | **规划中** | Spot、USD-M 等账户注册表 |
| `ctx.risk` | **当前可用** | Bar、L1、Demo/Live 标准 runtime 使用唯一 canonical Gate，并暴露只读快照、限制、预检和决定；多策略共享账户预算与隔离已验收 |
| `ctx.scheduler` | **当前可用** | UTC bar event time 驱动的 daily/weekly/monthly 调度；Bar 与 Live checkpoint 保存 occurrence 状态，尚无应用级常驻任务恢复编排 |
| `ctx.log` | **已设计** | 结构化策略日志；脚本 façade 当前注入全局 `log` |
| backend / environment capability | **不属于策略 API** | execution mode、venue、matcher、adapter 和 capability matrix 只用于平台装配与 conformance，不进入 `ctx.params`/state |

## 两种策略写法

当前存在两种入口，它们不是两套交易内核：

### 原生 `ctx-v1` Bundle

新策略固定使用 Bundle 的函数入口，直接调用公共 `ctx.*`：

```python
from liang.strategy import OrderIntent


def initialize(ctx):
    ctx.state.setdefault("pending", None)


def on_bar(ctx):
    if ctx.orders.open_order_count() == 0:
        ctx.orders.place(OrderIntent(
            symbol=ctx.symbol,
            side="BUY",
            type="MARKET",
            quantity=0.001,
        ))
```

这是新建策略的规范入口；`prepare(all_bars)` 和 runtime class 只保留兼容，不进入
`ctx-v1`。同一冻结 Bundle 由平台原样装配到 Bar、L1、Demo、Live。

### 聚宽风格脚本 façade

脚本策略使用 `initialize(context)`、`handle_data(context, data)`、
`history()` 和 `order_target_value()`。这些函数最终仍归一化为
`ctx.orders.place(OrderIntent)`：

```python
def initialize(context):
    context.g.lookback = 20
    set_universe("BTCUSDT")


def handle_data(context, data):
    closes = history("BTCUSDT", context.g.lookback, "close")
    if len(closes) < context.g.lookback:
        return
    target = 0.5 if closes[-1] > sum(closes) / len(closes) else 0.0
    order_target_percent("BTCUSDT", target)
```

façade 负责降低策略编写门槛，不负责定义订单最终事实。长期设计中，façade
只应是原生 `ctx` 的可替换适配层。

## 最重要的语义

1. `ctx` 表示策略当前决策点可见的只读真相，不是交易所客户端。
2. `ctx.orders.place()` 返回 `OrderTicket`，不代表订单已经成交。
3. 回测在第 `t` 根 bar 收盘决策，订单最早在第 `t+1` 根 bar 撮合。
4. 模拟盘和实盘的最终订单状态必须来自事件流或对账，不能只看 REST 返回。
5. 所有交易写操作必须经过风险引擎和可替换的交易所适配器边界。
6. 策略不能根据 Binance 原始字段编写业务逻辑；交易所差异应留在 adapter。
7. 共享内核已统一多 symbol、cash/cross/isolated 和 one-way/hedge 记账语义；L1 与
   demo/live 产品数据会话仍有单 symbol 限制，多账户注册表也尚未完成。

## 文档真相优先级

当旧路线图与当前代码不一致时，按以下顺序判断：

1. 根 `AGENTS.md` 的安全约束。
2. 当前代码和测试。
3. [Runtime 执行边界](../runtime-boundaries.md)和本目录中标记为“当前可用”的说明。
4. [Runtime 撮合引擎架构](../runtime-matching-engine.md)与带日期的交付记录。
5. [完整风险系统目标架构](../system-design/13-risk-system-target-architecture.md)
   等明确标记的目标规范，仅约束未来实现，不证明当前可用。
6. 路线图、[策略引擎实现流程规划](../strategy-engine-implementation-plan.md)、
   [聚宽研究报告](../聚宽.md)和其他设计研究。

研究报告用于提供方向，不自动成为已实现契约。

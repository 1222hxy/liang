# 后端能力调研与原子能力清单

> **用途**：为 Liang 后端的后续完整设计提供可追踪的能力底账。本文把“一个
> 模块”继续拆到可以独立实现、测试、验收或排期的原子能力；它不是接口说明书，
> 也不把设计意图写成已交付事实。
>
> **调研基线**：2026-07-14 工作树。结论以 `liang/` 当前代码、`tests/` 自动化
> 测试和现有运行时文档为准；历史 Vue 归档和已冻结 HftBacktest 不计入活跃后端
> 能力。接口级字段以 `liang/api.py` 的 Pydantic 模型和 OpenAPI 为准。

> **2026-07-12 增量复核**：标准 Bar runtime 已新增确定性 checkpoint/resume。
> 本文据此更新了 `RUN-04`、`RUN-20`、`BT-34..36` 和 `OPS-09`；单标的、
> 多标的和脚本 façade 的续跑测试均已通过。2026-07-13 又加入 Live session 严格
> checkpoint、原子文件替换和重启 reconcile 锁。2026-07-14 Live session 又加入
> fsync + SHA-256 链式 EventLog、checkpoint 水位校验、只读 Demo soak/跨进程恢复、
> mode 一致的公共 REST 路由和交易所时钟校准，以及 USD-M 私有流重连、健康门和
> REST gap 屏障；应用任务数据库仍未实现。

> **统一后端 A-I 增量（2026-07-14）**：Bar/L1 已收敛为 Replay Driver，Demo/Live
> 已收敛为 Venue Driver；四者共享不可变 `RunConfig`、`StrategyLifecycle`、规范执行
> 事件、Account Kernel、canonical Gate、v2 checkpoint 分区和报告证据。Bundle SHA-256
> 与安装环境指纹分离，策略不可见 backend/execution mode。Live 默认关闭。

> **风险系统 R0–R8 边界**：R0–R8 已完成并接管标准订单路径；R8 已完成离线安全、
> Demo 私有流/恢复、受控故障和有界写入 soak。429/418 为 adapter 注入，人工签署
> 仍是未来 Live 发布门；Live 默认关闭。证据见
> [风险路线图](./ctx/17-risk-system-convergence-roadmap.md)与
> [R7/R8 记录](./ctx/26-risk-cutover-and-live-readiness-r7-r8.md)。

## 1. 阅读方式与状态定义

每项能力都有稳定编号，便于需求、测试、Issue 和发布说明相互引用。

| 标记 | 含义 | 可作为产品承诺？ |
| --- | --- | --- |
| **可用** | 已有运行路径，且代码或测试能证明关键行为。 | 可以，但须遵守写出的边界。 |
| **有限** | 已实现，但只覆盖特定市场、模式、数量级或仍有关键可靠性缺口。 | 只能按限制承诺。 |
| **设计中** | 已有明确目标和分层，但没有完整运行路径。 | 不可以。 |
| **缺失** | 当前没有实现，或实现被显式冻结/拒绝。 | 不可以。 |

“原子”表示一项能力应有单一可验证结果。例如“接入用户数据流”不是原子项；
“续期 listen key”“去重订单更新”“用 REST 快照建立同步屏障”才是可分别验收的项。

## 2. 当前设计成熟度

以“可扩展到多交易所、支持回测 / 模拟 / Demo / 显式解锁 Live，且能长期安全
运行”为目标，当前综合设计成熟度评估为 **约 72%（±5%）**。这个数字不是简单
按接口数求和，而是按端到端闭环的重要性加权：研究/Bar 回测约 88%，L1 历史
采集和回放约 80%，而无人值守 Demo/Live 仍约 30%--40%。

本次确定性 checkpoint/resume 使离线回测的可中断、可审计和可复现性明显提升，
因此由先前的约 70% 上调至约 72%；R8 的有界 Demo 验收**不**等于无人值守 Live
闭环。后者仍受生产时长/SLO、公共行情健康、分页追赶、动态账户风险、真实外部限流
观测和人工运维签署等高权重缺口限制。

## 3. 当前后端边界（先确定什么不应该被误设计）

```text
React Web / CLI / Manager
          │  仅调用 Liang 后端或其本机 collector 控制面
          ▼
FastAPI ──┼── exchange adapter registry ── Binance Spot / USD-M adapter
          │             │
          │             ├── backtest：禁止创建网络 adapter
          │             ├── demo：默认模式
          │             └── live：多重 fail-closed 门控
          │
          ├── standard runtime（bar / L1 replay / REST-polled live session）
          ├── data & report filesystem（data/, reports/）
          └── L1 collector daemon（独立的 loopback :8010）
```

| 编号 | 原子边界 | 状态 | 当前事实 / 设计约束 |
| --- | --- | --- | --- |
| ARC-01 | 上层业务不直接依赖交易所 SDK | **可用** | 现货、USD-M 由 `configured_exchange_adapter(venue, market, mode)` 解析；前端走 `/api`。 |
| ARC-02 | 交易所按 `venue + market + mode` 可替换 | **可用** | 注册表已支持自定义 factory；当前只注册 Binance 的 `spot` 与 `usdm_futures`。 |
| ARC-03 | 无网络回测边界 | **可用** | `backtest` mode 创建 network adapter 会失败；历史数据/回放是本地工作流。 |
| ARC-04 | Demo 为默认交易模式 | **可用** | 未配置时为 `demo`；不能在业务层硬编码某个 Demo endpoint。 |
| ARC-05 | Live 默认关闭且 fail-closed | **可用** | 必须同时有 live mode、enable flag、固定确认短语、正的订单额/杠杆上限、独立 live 凭证。 |
| ARC-06 | 交易所原始负载隔离 | **有限** | API 多数读接口已规范化 DTO；部分写接口仍回传 adapter/SDK payload，需继续统一命令与回执模型。 |
| ARC-07 | 统一领域事件与日志 | **有限** | 四后端已有规范订单/成交事件、单调 sequence、去重/冲突拒绝和统一 checkpoint 分区；Live 有持久 hash-chain EventLog，跨全部 driver 的持久 append-only log 尚未统一。 |
| ARC-08 | 多交易所实际接入 | **缺失** | 架构允许，除 Binance 外没有 adapter、规则映射或验收夹具。 |

## 4. 平台配置、安全与通用 API 能力

### 4.1 运行模式与凭证安全

| 编号 | 原子能力 | 状态 | 可验证结果与当前边界 |
| --- | --- | --- | --- |
| SEC-01 | 解析 `backtest` / `demo` / `live` 三种模式 | **可用** | `TradingMode.parse` 归一模式；无值默认 demo。 |
| SEC-02 | 按模式选择凭证命名空间 | **可用** | Demo 使用 `BINANCE_DEMO_*`，live 使用 `BINANCE_LIVE_*`，不会混用。 |
| SEC-03 | 拒绝缺失 live 启用开关 | **可用** | `LIANG_LIVE_TRADING_ENABLED` 不为真时 adapter 在构建前失败。 |
| SEC-04 | 验证 live 全局确认短语 | **可用** | 环境确认必须是 `ENABLE_LIANG_LIVE_TRADING`。 |
| SEC-05 | 验证每次 live 写请求确认 | **可用** | 写操作必须另传 `liveConfirmation`，仅 `confirm=true` 不足以解锁。 |
| SEC-06 | 限制 live 开仓名义价值 | **可用** | 开仓必须可计算正且有限的 notional，且不超过 `LIANG_LIVE_MAX_ORDER_NOTIONAL`。 |
| SEC-07 | 限制 live 杠杆 | **可用** | 杠杆不得超过配置上限，也不得超过 125。 |
| SEC-08 | 放行明确减风险写操作 | **可用** | 撤单、减仓/平仓等以 `reduces_exposure` 走安全校验；仍需 live 请求确认。 |
| SEC-09 | 保护密钥不经健康接口泄漏 | **可用** | `/api/health` 仅返回凭证是否存在的布尔值。 |
| SEC-10 | 秘密集中管理与审计 | **有限** | `.env` 已忽略且示例无秘密；尚无 secret provider、轮换、访问审计或多账户隔离。 |

### 4.2 服务契约、校验和文件安全

| 编号 | 原子能力 | 状态 | 可验证结果与当前边界 |
| --- | --- | --- | --- |
| API-01 | 健康与当前环境报告 | **可用** | `GET /api/health` 报 status、mode/base URL、凭证准备状态与 live 配置错误。 |
| API-02 | 本地开发 CORS 白名单 | **可用** | 只放行登记的 localhost/127.0.0.1 前端端口；部署 origin 仍应配置化。 |
| API-03 | 市场代码格式校验 | **可用** | symbol、asset、interval、depth、limit 均在 API 边界校验。 |
| API-04 | 请求 DTO camelCase 映射 | **可用** | Pydantic request model 用 alias 接收前端字段，内部保持 snake_case。 |
| API-05 | 统一错误载体 | **有限** | 路由将常见异常归为 HTTP `detail`；尚无稳定机器错误码、correlation ID 和问题详情标准。 |
| API-06 | 客户端路径限制在数据/报告根目录 | **可用** | 读取、删除、导出均解析并拒绝路径逃逸或 sibling-prefix 绕过。 |
| API-07 | 相对路径回传 | **可用** | 数据集和报告不会向浏览器泄漏本机绝对路径。 |
| API-08 | API 版本化与弃用策略 | **缺失** | 当前所有接口均在无版本 `/api/*` 下；需在稳定外部集成前设计。 |
| API-09 | 认证、授权、租户隔离 | **缺失（当前非目标）** | 当前是单机单用户工作台；若扩展服务化必须先建立身份、账户所有权和权限模型。 |
| API-10 | 请求限速、幂等键和审计 ID | **缺失** | 特别是交易写操作和任务创建，尚无 HTTP 级 idempotency/correlation 机制。 |

## 5. 交易所适配器与公共市场数据

### 5.1 适配器基础设施

| 编号 | 原子能力 | 状态 | 可验证结果与当前边界 |
| --- | --- | --- | --- |
| ADP-01 | 注册 adapter factory | **可用** | registry 以规范化 venue、market、mode 查找 factory。 |
| ADP-02 | 拒绝未注册 venue/market/mode | **可用** | 缺 adapter 直接失败，不退回错误交易所。 |
| ADP-03 | 构建 Spot adapter | **可用** | Binance Spot 读写通过 `SpotExchangeAdapter`，受 mode/safety 约束。 |
| ADP-04 | 构建 USD-M adapter | **可用** | `FuturesExchangeAdapter` 提供公有行情、签名账户读写与标准化。 |
| ADP-05 | 公共 REST 多 base URL 回退 | **有限** | Spot gateway 已有可用回退；USD-M 公共端点的可用性、退避与熔断仍应统一。 |
| ADP-06 | 交易所规则统一领域模型 | **有限** | API 已抽取 tick/lot/notional 等必要字段；完整 `InstrumentRules`、版本和所有限制未统一。 |
| ADP-07 | 数值精度统一为固定点/Decimal | **有限** | L1 用 integer tick/lot；账户、适配器和大量 API DTO 仍主要使用 `float`。 |

### 5.2 Spot 公共行情（无需凭证）

| 编号 | 原子能力 | 状态 | 当前接口 / 原子结果 |
| --- | --- | --- | --- |
| MKT-S-01 | 查询最新成交价 | **可用** | `GET /api/market/ticker?symbol=`。 |
| MKT-S-02 | 查询 OHLCV K 线 | **可用** | `GET /api/market/klines`；interval 白名单、limit 1..1000、行数据规范化。 |
| MKT-S-03 | 查询 24 小时统计 | **可用** | `GET /api/market/ticker24`；输出稳定的数值字段。 |
| MKT-S-04 | 查询交易对规则 | **可用** | `GET /api/market/symbol-info`；抽取 price/lot/notional 过滤器。 |
| MKT-S-05 | 查询订单簿快照 | **可用** | `GET /api/market/depth`；返回 bids/asks、lastUpdateId 等规范化结构。 |
| MKT-S-06 | 查询近期聚合成交 | **可用** | `GET /api/market/recent-trades`；统一成交方向、价格、量、时间。 |
| MKT-S-07 | 按报价资产筛选交易对 | **可用** | `GET /api/market/symbols`；可限制条数并合并需要的 listing 信息。 |
| MKT-S-08 | 转发深度实时流 | **可用** | `WS /ws/market` 支持 selective depth 订阅和状态/错误消息。 |
| MKT-S-09 | 转发 K 线实时流 | **可用** | 同一 WS 支持 interval kline 消息归一。 |
| MKT-S-10 | 转发成交实时流 | **可用** | 同一 WS 支持 trade 消息归一。 |
| MKT-S-11 | 上游 WS 连接回退 | **有限** | 已有多个 Binance stream base URL；无会话级健康、断线指标或下游断点恢复语义。 |
| MKT-S-12 | Spot 行情完整性恢复 | **缺失** | API WS 转发不维护本地 order book sequence，也未做 snapshot+delta 同步屏障。 |

### 5.3 USD-M 公共行情（无需账户凭证）

| 编号 | 原子能力 | 状态 | 当前接口 / 原子结果 |
| --- | --- | --- | --- |
| MKT-F-01 | 查询合约 K 线 | **可用** | `GET /api/futures/klines`，输出 runtime 可消费 bar。 |
| MKT-F-02 | 查询合约 24 小时统计 | **可用** | `GET /api/futures/ticker24`。 |
| MKT-F-03 | 查询合约盘口 | **可用** | `GET /api/futures/depth`。 |
| MKT-F-04 | 查询合约近期成交 | **可用** | `GET /api/futures/recent-trades`。 |
| MKT-F-05 | 查询 mark/index/funding 快照 | **可用** | `GET /api/futures/mark-price`，含 mark、index、上次费率、下一结算时间。 |
| MKT-F-06 | 查询合约列表 | **可用** | `GET /api/futures/symbols`，可按 quote asset 筛选。 |
| MKT-F-07 | 查询合约交易规则 | **可用** | `GET /api/futures/symbol-info`，抽取价格、数量、名义额约束。 |
| MKT-F-08 | 查询历史 funding rate | **可用** | `GET /api/futures/funding-rate-history`，公共读取、标准化 funding row。 |
| MKT-F-09 | 转发合约 depth/bookTicker | **可用** | `WS /ws/futures` 可选择 book 通道。 |
| MKT-F-10 | 转发合约 aggTrade | **可用** | `WS /ws/futures` 可选择 aggregated trade 通道。 |
| MKT-F-11 | 转发 markPrice | **可用** | `WS /ws/futures` 可选择 mark-price/funding 字段。 |
| MKT-F-12 | 转发合约 K 线 | **可用** | `WS /ws/futures` 可选择 kline 通道。 |
| MKT-F-13 | 生产行情与交易模式解耦 | **有限** | 公共 USD-M 行情来自 production 公共端点；这不代表已连接或授权 live 账户。 |

## 6. 账户、订单与交易所写操作

### 6.1 Spot 账户与订单

| 编号 | 原子能力 | 状态 | 当前接口 / 原子结果 |
| --- | --- | --- | --- |
| ORD-S-01 | 读取账户余额 | **可用** | `GET /api/account/balances`，可过滤零余额。 |
| ORD-S-02 | 读取某交易对活动委托 | **可用** | `GET /api/orders/open?symbol=`。 |
| ORD-S-03 | 读取历史委托 | **可用** | `GET /api/orders/history`，支持条数限制。 |
| ORD-S-04 | 读取账户成交历史 | **可用** | `GET /api/orders/trades`，对表格 DTO 规范化。 |
| ORD-S-05 | 对订单做 venue 校验而不下单 | **可用** | `POST /api/orders/test`。 |
| ORD-S-06 | 创建 MARKET/LIMIT/LIMIT_MAKER 委托 | **有限** | `POST /api/orders/place`；要求 `confirm=true`，当前直接经 adapter/SDK。 |
| ORD-S-07 | 全撤单 | **有限** | `POST /api/orders/cancel-all`；需 `confirm=true`，按 symbol 生效。 |
| ORD-S-08 | 精确查询单笔订单 | **缺失** | 尚无单订单 GET；调用方只能通过列表/历史推断。 |
| ORD-S-09 | 精确撤销单笔订单 | **缺失** | 当前只有按 symbol 全撤。 |
| ORD-S-10 | 订单 client ID 幂等与不确定状态 | **缺失** | SDK/REST 超时后尚未将订单转为 `UNKNOWN` 并防止盲目重发。 |
| ORD-S-11 | Spot 用户事件驱动账实同步 | **缺失** | 无 listen key/user stream、事件去重或 REST 对账屏障。 |

### 6.2 USD-M 账户、仓位与订单

| 编号 | 原子能力 | 状态 | 当前接口 / 原子结果 |
| --- | --- | --- | --- |
| ORD-F-01 | 读取合约账户汇总和非零资产 | **可用** | `GET /api/futures/account`；包含 wallet/margin/available/initial/maintenance 等。 |
| ORD-F-02 | 读取非零仓位 | **可用** | `GET /api/futures/positions`，可按 symbol 过滤。 |
| ORD-F-03 | 读取 one-way/hedge position mode | **可用** | `GET /api/futures/position-mode`。 |
| ORD-F-04 | 读取活动委托 | **可用** | `GET /api/futures/orders/open`。 |
| ORD-F-05 | 读取历史委托 | **可用** | `GET /api/futures/orders/history`。 |
| ORD-F-06 | 读取成交历史 | **可用** | `GET /api/futures/trades/history`。 |
| ORD-F-07 | 读取收入流水 | **可用** | `GET /api/futures/income`；可按 symbol/income type 查询。 |
| ORD-F-08 | 读取 leverage bracket | **可用** | `GET /api/futures/leverage-brackets`，输出档位、MMR、cum 等。 |
| ORD-F-09 | 构造并校验 futures 下单 payload | **可用** | MARKET、LIMIT、STOP/TAKE_PROFIT、reduce-only、close-position 等字段组合在 API 层校验。 |
| ORD-F-10 | 下达合约订单 | **有限** | `POST /api/futures/orders/place`；`confirm=true`，live 还须 SEC-03..07。 |
| ORD-F-11 | 撤销单个合约订单 | **有限** | `POST /api/futures/orders/cancel`；当前 ID 语义以 venue order ID 为主。 |
| ORD-F-12 | 全撤合约活动订单 | **有限** | `POST /api/futures/orders/cancel-all`。 |
| ORD-F-13 | 变更杠杆 | **有限** | `POST /api/futures/leverage`；live 上限校验已接入。 |
| ORD-F-14 | 变更逐仓/全仓类型 | **有限** | `POST /api/futures/margin-type`；缺少运行前仓位/订单状态策略。 |
| ORD-F-15 | 变更 one-way/hedge 模式 | **有限** | `POST /api/futures/position-mode`；缺少切换前/后状态收敛流程。 |
| ORD-F-16 | 归一化仓位风险展示字段 | **有限** | 包含 entry、mark、break-even、ROE、margin ratio；cross 仓位的单仓风险率只是近似。 |
| ORD-F-17 | USD-M user stream 与 REST 对账 | **有限** | Demo/Live mode 绑定的 listen key、续期/关闭、自动重连、订单/成交增量合并和稳定 REST gap 屏障已接入；账户/仓位事件当前要求完整 REST reconcile，仍缺分页追赶和长时故障验收。 |
| ORD-F-18 | 交易所规则量化后再发单 | **有限** | 报告/回测已有 tick/lot 思路，线上 adapter 仍未统一执行完整量化、损失审计与所有 filter。 |

### 6.3 交易命令的长期标准链路（设计约束）

```text
OrderIntent
  → 通用语义校验
  → 当前账户/行情的动态风险预检
  → InstrumentRules 量化与量化损失审计
  → adapter venue payload
  → request acknowledgement / UNKNOWN
  → user event + REST reconcile 解析终态
```

其中“HTTP 返回成功”只能证明请求收到响应，不能证明成交或本地账户已经一致。

## 7. 标准策略运行时与订单领域模型

| 编号 | 原子能力 | 状态 | 可验证结果与当前边界 |
| --- | --- | --- | --- |
| RUN-01 | 原生策略生命周期 | **可用** | `ctx-v1` 固定 `initialize/on_bar` 与可选订单/成交回调，四后端共用 `StrategyLifecycle`；`prepare` 仅属兼容 class。 |
| RUN-02 | 受控脚本策略加载 | **有限** | script façade 提供聚宽式入口及受限 imports/builtins；不是通用安全沙箱。 |
| RUN-03 | 构建受控决策上下文 | **可用** | `ctx.data/account` 为只读投影；`positions/orders/universe` 的命令仍经过风险、执行和审计边界。 |
| RUN-04 | 严格 JSON 策略状态快照与恢复 | **可用** | `ctx.state` 拒绝非 JSON 值；snapshot/restore 是 detached 且原位恢复，脚本 `g` 同步纳入 checkpoint。 |
| RUN-05 | 参数注入 | **可用** | Bundle manifest 默认值与 override 严格校验后以深只读 `ctx.params` 暴露；旧 class 字典只属兼容。 |
| RUN-06 | 静态候选池声明 | **可用** | universe 在数据加载前声明，运行中不可任意拉取未声明标的。 |
| RUN-07 | 动态 active universe | **可用** | active 集合是候选子集，变动记入 state 和 `UNIVERSE` 审计事件。 |
| RUN-08 | inactive 仅拒绝加风险 | **可用** | 不活跃标的开/加/反手穿零被拒，减仓和平仓仍允许。 |
| RUN-09 | 因果历史窗口 | **可用** | DataProvider 只能暴露当前已收盘及之前的数据。 |
| RUN-10 | 多标的 bar 对齐 | **可用** | 各 symbol 的 bar open 有序并集；缺 bar 标为 stale 且不读取未来。 |
| RUN-11 | 完整上采样多周期 bar | **可用** | 仅以已完成 bar 聚合，避免未结束高周期数据泄漏。 |
| RUN-12 | 指标缓存和因果序列 | **可用** | 内建指标 warm-up 为 `None`，不从 future bar 取值。 |
| RUN-13 | 标准订单意图 | **可用** | `OrderIntent` 描述 side/type/quantity/price/trigger/reduce-only/position-side 等。 |
| RUN-14 | 订单票据不等于成交 | **可用** | `OrderTicket` 明确 accepted/status/IDs；策略不能将提交当作 fill。 |
| RUN-15 | 标准订单状态机 | **可用** | 统一 DRAFT、SUBMITTING、ACCEPTED、WORKING、PARTIALLY_FILLED、FILLED、CANCELED、REJECTED、EXPIRED、UNKNOWN。 |
| RUN-16 | 订单、成交、成本查询 | **可用** | `OrdersFacade` 可下单、取消、查活动单/成交、估算成本及生成 ID。 |
| RUN-17 | 统一订单意图校验 | **可用** | 检查类型组合、数量/价格/trigger、position side 与 capability。 |
| RUN-18 | 运行时风险预检 | **可用** | Bar/L1/Demo/Live 只经过 canonical Gate；公开 `ctx.risk` 提供快照、限制、预检和决定，多策略共享预算已验收。线上 user stream 与长期运维证据另见 Live 项。 |
| RUN-19 | 日/周/月 UTC 调度 | **可用** | Scheduler 基于 bar event time 触发，支持 occurrence 语义。 |
| RUN-20 | Bar scheduler occurrence checkpoint 与 misfire 策略 | **可用** | checkpoint 保存 occurrence cursor；`skip` / `fire_once` 对数据 gap 生成 `MISFIRE` 审计事件，未指定时保持 catch-up 兼容行为。 |
| RUN-21 | 结构化策略日志 | **有限** | façade 已有 log 与报告日志；没有统一日志 schema、关联 ID 和外部收集。 |
| RUN-22 | `RunConfig` 与平台能力装配 | **可用** | market/symbols/timeframe/margin/position/leverage/execution mode 在装配前冻结；backend/mode capability 不暴露给策略。统一纳秒 Clock 仍是独立后续项。 |
| RUN-23 | Live scheduler checkpoint 与恢复 | **有限** | scheduler 已进入 Live shared-kernel checkpoint，恢复受 EventLog 和 venue reconcile 门保护；仍无应用级常驻 supervisor 与完整任务恢复编排。 |
| RUN-24 | 目标仓位与组合命令 | **可用** | `ctx.positions.target_quantity/value/percent/portfolio/close` 只生成正常 `OrderIntent`；活动订单存在时拒绝基于旧快照重复调仓。 |
| RUN-25 | 逐 symbol 动态杠杆 | **有限** | Bar 可配置并 checkpoint；Demo/Live 经 adapter 和 live 上限；L1 明确只支持 1x。 |
| RUN-26 | 脚本策略运行配置声明 | **可用** | 顶层 `set_strategy_config` 声明 market/leverage/margin mode/仓位与总敞口上限，Playground 和正式回测读取同一契约。 |

## 8. 历史回测、验证与研究报告

### 8.1 Bar 回测与合约账本

| 编号 | 原子能力 | 状态 | 可验证结果与当前边界 |
| --- | --- | --- | --- |
| BT-01 | 下一根 bar 开盘成交的因果执行 | **可用** | 信号在 bar t close 决策，最早 t+1 open 撮合。 |
| BT-02 | OHLC 内止盈/止损与条件单触发 | **可用** | 使用后续 bar high/low，不仅使用 close。 |
| BT-03 | bar 共享流动性预算 | **可用** | 同一 `(symbol, bar)` 的订单不能重复消费容量。 |
| BT-04 | 价格/时间优先 | **可用** | 新单和 resting order 经过统一候选排序。 |
| BT-05 | maker/taker 费率和滑点 | **可用** | 支持固定比例、固定值、成交量相关模型，方向不利。 |
| BT-06 | tick/lot 量化与精度损失审计 | **可用** | 量化、min notional 拒绝和 precision loss 可进入订单/报告。 |
| BT-07 | 单标的资金、仓位、权益核算 | **可用** | 维护成交、费用、未实现/已实现 PnL 与权益。 |
| BT-08 | 多标的共享 cross-margin 组合 | **可用** | bar runtime 可在一份 USDT 钱包下路由多标的订单与组合报告。 |
| BT-09 | 历史 funding 费结算 | **可用** | 结算进入 wallet/equity/report；数据缺失不会静默按零处理。 |
| BT-10 | funding 历史分页与缓存覆盖校验 | **可用** | tail 更新、缺口/空响应不冒充覆盖完成。 |
| BT-11 | mark-price 驱动未实现 PnL | **可用** | 合约回测可使用 mark data，不以 last price 代替。 |
| BT-12 | leverage bracket 维持保证金 | **可用** | 使用 notional floor/cap/MMR/cum，而非简单 `notional/leverage`。 |
| BT-13 | bar 内保守账户级强平 | **有限** | 可取消活动单、全平、处理负权益和强平费；不等于交易所 tick 级清算。 |
| BT-14 | isolated、部分减仓、ADL、margin-call 建模 | **缺失** | 当前 bar 强平不覆盖这些交易所语义。 |
| BT-15 | 多标的步进与定时进度回调 | **可用** | runtime 可报告逐 bar 进度，用于任务 SSE。 |
| BT-34 | 生成严格 JSON runtime checkpoint | **可用** | Bar/L1/Live v2 checkpoint 均分为 identity/sharedKernel/driverState；策略、账户、订单、风险、scheduler/dispatcher 与 driver cursor/watermark 分属明确边界。 |
| BT-35 | 拒绝不兼容 checkpoint 续跑 | **可用** | resume 校验 engine/version、RunConfig、Bundle/环境身份、数据/config 指纹、cursor 和 scheduler 注册；Venue 还需 EventLog/reconcile。 |
| BT-36 | 确定性回放续跑 | **可用** | Bar/L1 任意非终点 checkpoint 续跑与不中断结果等价；Demo/Live 恢复必须先对账，不把本地快照冒充 venue 权威。 |

### 8.2 任务、验证与报告

| 编号 | 原子能力 | 状态 | 当前接口 / 原子结果 |
| --- | --- | --- | --- |
| BT-16 | 创建后台回测任务 | **可用** | `POST /api/backtests` 用 `asyncio.create_task` 后台执行。 |
| BT-17 | 查询任务列表/状态 | **可用** | `GET /api/backtests`、`/{id}/status` 返回状态、进度、消息、报告位置。 |
| BT-18 | 推送真实任务事件 | **可用** | `GET /{id}/stream` 先回放已发生事件，再从 async queue 推送 progress/log/trade/metric/completed/error。 |
| BT-19 | 取消运行任务 | **可用** | `POST /{id}/cancel` 取消 runner；终态任务不可重复取消。 |
| BT-20 | 删除终态任务记录 | **可用** | `DELETE /{id}` 只允许 terminal task。 |
| BT-21 | 任务异常显式失败 | **可用** | 未捕获异常会生成 error/failed，而不是无限挂起。 |
| BT-22 | 任务重启恢复 / 跨进程队列 | **缺失** | 注册表、队列、事件都在内存；服务重启即丢，不能横向扩展。 |
| BT-23 | 创建稳健性验证任务 | **可用** | `POST /api/backtests/validate` 为 bar 模式执行验证任务。 |
| BT-24 | Walk-forward 验证 | **可用** | 支持时间分段、训练/测试结果写入报告。 |
| BT-25 | 参数与成本敏感性 | **可用** | 验证套件能扫描参数和执行成本假设。 |
| BT-26 | Monte Carlo / block bootstrap | **可用** | 多标的使用共享 block index 保留相关性。 |
| BT-27 | 过拟合诊断（PBO/DSR 等） | **可用** | 基于组合权益序列计算并写入 validation。 |
| BT-28 | L1 上运行 bar 验证套件 | **明确拒绝** | L1 replay 请求 validation 会返回 400，避免用不相干的 K 线验证伪装结果。 |
| BT-29 | 规范化 `BacktestAnalysisReport` | **可用** | 报告含 source/config/summary/series/trades/orders/positions/cost audit/logs/metadata。 |
| BT-30 | 多标的组合报告 | **可用** | 报告含 symbols、prices、perSymbol、portfolio metrics，主标的 price 兼容保留。 |
| BT-31 | 报告 JSON/交易 CSV 导出 | **可用** | `GET /api/backtests/analysis/export`。 |
| BT-32 | 报告读、列举、删除 | **可用** | `analysis/runs`、`analysis/run` 的读删均受路径限制。 |
| BT-33 | 冻结 HftBacktest 入口 | **可用（冻结）** | 两个执行 API 返回 410；历史资产只作参考，不能误接入活跃路径。 |

### 8.3 数据准备与研究策略

| 编号 | 原子能力 | 状态 | 当前接口 / 原子结果 |
| --- | --- | --- | --- |
| DAT-01 | 下载 Binance 日级 K 线归档 | **可用** | `POST /api/backtests/analysis/prepare-data` 写入本地受控目录。 |
| DAT-02 | 盘点本地 K 线/CSV/L1 数据集 | **可用** | `GET /api/backtests/analysis/datasets` 返回客户端安全路径和 inventory。 |
| DAT-03 | 导入 CSV K 线 | **可用** | `POST /api/backtests/analysis/upload-csv` 推断字段并写标准化 CSV。 |
| DAT-04 | 严格数据来源与质量报告 | **有限** | 报告记录 source/mock/notes；部分 UI 分析路径在本地数据不足时会生成 mock，不能当成真实历史结果。 |
| DAT-05 | 数据 manifest、缺口、checksum（K 线/CSV） | **缺失** | 这套完整性保障目前主要在 L1 路径。 |
| STR-01 | 列举可选策略 | **可用** | `GET /api/backtests/strategies`。 |
| STR-02 | 内置指标策略预设 | **可用** | trend-follow、mean-reversion、breakout-swing、macd-momentum 等在报告生成路径可选。 |
| STR-03 | 执行自定义脚本策略 | **有限** | 任务可带 source code 进入 façade；需要进一步资源配额、版本、依赖与安全模型。 |
| STR-04 | 策略版本、工件签名、可复现依赖锁定 | **缺失** | 当前报告保留配置快照，但没有完整策略 artifact registry。 |

## 9. L1 市场数据、存储与精细回放

### 9.1 采集、存储与数据质量

| 编号 | 原子能力 | 状态 | 可验证结果与当前边界 |
| --- | --- | --- | --- |
| L1-01 | 启动独立 collector daemon | **可用** | `liang.marketdata.l1.daemon` 是本机 loopback 服务，Manager 可监管。 |
| L1-02 | 配置/替换采集 watchlist | **可用** | collector 有 CLI，后端代理 `GET /collector` 和 `PUT /collector/watchlist`。 |
| L1-03 | 获取 REST depth snapshot | **可用** | USD-M L1 adapter 用 snapshot 建立 depth 起点。 |
| L1-04 | 消费 diff-depth 并校验 sequence | **可用** | 检测 gap，记录控制事件，重连后重新 snapshot。 |
| L1-05 | 从 depth 派生权威 BBO | **可用** | diff-depth BBO 为撮合真源；bookTicker 仅作诊断比较。 |
| L1-06 | 采集 aggTrade | **可用** | 持久化稳定 aggregate trade ID，用于被动单推进。 |
| L1-07 | 采集 markPrice | **可用** | 保留 funding 相关字段和一秒 heartbeat，可做完整性校验。 |
| L1-08 | 采集/REST 对齐 closed bar | **可用** | bar close 与 WS 去重，REST reconcile 不阻塞 WS 接收。 |
| L1-09 | 记录 exchange/local 时间和本地序号 | **可用** | 每行有 exchange time、local receive time/sequence、session/segment、source IDs。 |
| L1-10 | 有界写入队列 | **可用** | 采集与磁盘写入解耦，避免无限内存增长。 |
| L1-11 | 原子滚动 ZSTD Parquet part | **可用** | 60 秒 part 完成后 rename，再更新 manifest。 |
| L1-12 | 关闭小时 compaction | **可用** | 切换 manifest 后生成 `hour.parquet`，中断不会造成重复 replay。 |
| L1-13 | manifest + SHA-256 | **可用** | replay 只读 manifest 引用文件，校验文件存在和 checksum。 |
| L1-14 | L1 数据集 inventory | **可用** | `GET /api/market-data/l1/datasets`。 |
| L1-15 | L1 数据完整性验证 | **可用** | `POST /api/market-data/l1/validate` 检查文件、checksum、gap、覆盖、重复冲突、mark heartbeat。 |
| L1-16 | 自动 quarantine/质量调度 | **设计中** | 尚无关闭小时后的自动 compact→validate→quality summary→隔离流水线。 |
| L1-17 | 细粒度健康指标与告警 | **缺失** | 需分 stream staleness、writer backlog、resnapshot、磁盘水位、时钟偏移/RTT 阈值。 |

### 9.2 L1 回放与观察流动性撮合

| 编号 | 原子能力 | 状态 | 可验证结果与当前边界 |
| --- | --- | --- | --- |
| L1-18 | 从 manifest 加载、排序、去重 MarketEvent | **可用** | 稳定 depth/trade/bar IDs 去重；冲突重复会拒绝数据集。 |
| L1-19 | 整数 tick/lot 价格数量运算 | **可用** | `InstrumentPrecision` 避免 float 撮合误差。 |
| L1-20 | BBO 可见量驱动 taker 成交 | **可用** | MARKET/marketable-limit 只消费对手最优档，绝不虚构二档。 |
| L1-21 | 超过可见量的处理 | **可用** | 市价/IOC 剩余过期；不会伪造深度成交。 |
| L1-22 | 观察成交驱动 maker 队列 | **可用** | 被动限价需要相反方向真实 trade；BBO 缩量不赠送成交。 |
| L1-23 | 保守 queue-ahead | **可用** | 初始可见同价量作为 queue ahead，仅由观察 trade 消耗。 |
| L1-24 | 纳秒提交/撤单延迟 | **可用** | 命令有 effective timestamp 和 sequence，按价格/时间排序。 |
| L1-25 | 市场事件先撮合、后策略回调 | **可用** | 防止当前事件产生的新订单回溯成交。 |
| L1-26 | BarClose 驱动 `on_bar` | **可用** | BBO/trade/mark 事件可用 `on_market_event`，bar close 只触发一次决策。 |
| L1-27 | one-way/hedge position mode | **有限** | L1 observed replay 可处理 positionSide；仅允许 isolated margin 近似账本。 |
| L1-28 | cross margin、funding、维持保证金、强平 | **缺失（L1 路径）** | 这些目前是 bar futures 模型能力，未进入 observed replay。 |
| L1-29 | L2 扫多档、隐藏流动性和真实排队 | **明确不支持** | L1 数据无法观察，必须接 L2 或显式 impact 模型。 |

## 10. Demo/Live 运行时、对账与生产风险

这一节是后端设计的关键缺口：当前已有 `LiveRuntimeSession` 和
`LiveOrderGateway`，但它们是**单 symbol、REST bar pull 加可选私有流的有限路径**，
不能被表述为无人值守交易闭环。

| 编号 | 原子能力 | 状态 | 可验证结果与当前边界 |
| --- | --- | --- | --- |
| LIV-01 | 用标准 `RuntimeContext` 驱动 demo/live 策略 | **有限** | live session 与 backtest 共用 context/orders view，减少策略 API 分叉。 |
| LIV-02 | 周期性拉取 closed K 线 | **有限** | REST polling 驱动 bar 决策，有轮询延迟。 |
| LIV-03 | 周期性拉取 mark/account/position/order/trade | **有限** | 可构建 live provider 并调用 reconcile；Demo 有只读和有界写入 soak runner。私有流加速订单/成交事实，账户/仓位仍以 REST reconcile 为最终同步屏障。 |
| LIV-04 | 将 venue order status 单调合并 | **可用** | 不允许滞后 REST snapshot 将终态回退；未知 venue 状态标为 `UNKNOWN`。 |
| LIV-05 | 对 venue trade 去重生成 Fill | **可用** | 以 venue order + trade ID/备用字段去重，避免重复 fill。 |
| LIV-06 | 提交回执映射 client/venue order ID | **可用** | gateway 保存映射并可由后续 REST rows 收编。 |
| LIV-07 | 提交超时进入 UNKNOWN 并禁止重复意图 | **有限** | timeout/断连进入活动 UNKNOWN，client ID、订单映射和 trade 去重键进入 checkpoint，user stream 或 REST reconcile 可最终解析；仍缺查询窗口外的完整订单发现。 |
| LIV-08 | 建立/续期/轮换 user listen key | **有限** | USD-M Demo/Live 已实现 mode 绑定的建立、keepalive、关闭和端点回退；Spot 与长时轮换验收仍缺失。 |
| LIV-09 | 归一化 user order/fill/account/position event | **有限** | adapter 已归一化 USD-M 订单、成交、账户、仓位和 margin-call 事件；订单/成交直接合并，账户/仓位事件触发完整 REST reconcile。 |
| LIV-10 | user event 去重、乱序合并 | **有限** | trade ID 去重和订单终态单调合并已接入；时间回退和未匹配成交会重新锁定并要求 REST reconcile，尚无 venue 可回放消费游标。 |
| LIV-11 | WS 增量与 REST 快照同步屏障 | **有限** | 初连、重连、乱序和账户变更进入 reconciling，只有稳定边界上的完整 REST sync 才转为 healthy；已有离线、真实 Demo 写入和受控故障证据，仍缺生产时长 SLO 与 venue replay cursor。 |
| LIV-12 | 首次风险快照门 | **有限** | 账户/仓位未同步以及 user stream connecting/stale/reconciling 时拒绝新增风险；减仓和 adapter 级应急清理保持可用，Live 长期证据仍待发布评审。 |
| LIV-13 | 启动后收编既有 venue 订单 | **有限** | REST startup reconcile 可收编既有订单；client→venue 映射持久恢复，并由 restart lock 与 user-stream gap 屏障共同锁定新增风险。 |
| LIV-14 | checkpoint 与 EventLog 恢复 | **有限** | 严格 JSON checkpoint 保存策略、订单、去重水位、scheduler/dispatcher、canonical ledger 和本地 user-stream generation/cursor/health；EventLog 每条 fsync、SHA-256 链式校验并与 checkpoint 水位绑定。恢复后仍须重连和完整 REST reconcile，不能把本地 cursor 当作 venue replay cursor。 |
| LIV-15 | 公共行情 stale/gap 风险门 | **缺失** | L1 collector 能检测 depth gap，但 live execution session 尚未消费这类健康状态。 |
| LIV-16 | 用户流断线风险门 | **有限** | connecting、stale 和 reconciling 均拒绝新增风险，重连后须通过 REST gap 屏障；自动化、真实 Demo 和受控断连演练已通过，物理断网长时证据仍属 Live 发布评审。 |
| LIV-17 | 动态账户风险限额 | **有限** | 已覆盖活动订单数、可配置单单限额、单品种/账户总敞口占权益和杠杆一致性；可用余额/MMR、日损失、回撤仍缺失。 |
| LIV-18 | 执行速率与异常熔断 | **有限** | UNKNOWN 阈值会持久锁定新增风险；签名请求校准 venue 时间且仅对 `-1021` 重试一次，soak 单轮同步有硬超时并节流恢复。受控 429/418 注入验证了配置化退避，但仍缺通用下撤单速率、ACK/fill 延迟和生产级分级策略。 |
| LIV-19 | kill switch | **可用** | 原子阻止新增风险、允许减仓、可调用 venue 全撤、进入 checkpoint，reset 要求固定人工确认短语并留下结构化审计。 |
| LIV-20 | 实时 L1 本地模拟 session | **缺失** | 采集器与历史 matcher 尚未连接为常驻 event loop；默认仍应是 simulated gateway。 |
| LIV-21 | Demo/Live 与本地 L1 shadow 对照 | **缺失** | 尚无同一命令同时记录 venue truth 与 local expected fills 的比较管线。 |
| LIV-22 | 多标的 demo/live 组合会话 | **缺失** | 当前 live/L1 session 单 symbol；bar runtime 的多标的能力不能直接外推。 |
| LIV-23 | Session 退出/故障订单清理 | **可用** | 正常停止、策略异常、同步异常和 kill switch 会尝试 adapter 全撤并记录 safety event/alert；Demo order soak 在 session health 不可用时还能从 adapter 权威持仓显式 reduce-only 清理；歧义撤单保持 UNKNOWN，kill 状态可持久恢复。 |

## 11. 本地持久化、运维和可观测性

| 编号 | 原子能力 | 状态 | 可验证结果与当前边界 |
| --- | --- | --- | --- |
| OPS-01 | 管理器启动/停止 backend | **可用** | Go Manager/CLI 用 `config.toml` 管理 uvicorn。 |
| OPS-02 | 管理器启动/停止 L1 collector | **可用** | collector 为第三个可配置 loopback service。 |
| OPS-03 | 管理器启动/停止前端 | **可用** | 同一 supervisor 管理 Vite。 |
| OPS-04 | 端口占用保护 | **可用** | 可配置是否杀死冲突 owner；默认保留外部服务。 |
| OPS-05 | 进程健康等待与自动重启 | **可用** | 已启动成功的子进程意外退出按退避重启，连续失败有上限。 |
| OPS-06 | 回测报告持久化 | **可用** | 规范化 JSON 报告落在 `reports/backtests/`，可读/导出/删除。 |
| OPS-07 | 资金池本地持久化 | **可用** | `data/fund_pool.json` 有非负与比例校验、按 asset totals。 |
| OPS-08 | 原子持久化基金池/报告 | **有限** | L1 manifest/part 有原子协议；fund pool/report 写入的一致性和并发控制需审视并统一。 |
| OPS-09 | 应用级任务、订单、会话持久化 | **有限** | Bar runtime 返回 JSON checkpoint；Live session 原子保存/加载状态、绑定 durable EventLog 水位并强制首次 reconcile。回测任务数据库和常驻 session supervisor 仍缺失。 |
| OPS-10 | 结构化日志、metrics、traces | **有限** | Live session 输出带 schema、severity、code、details 的结构化安全告警；仍缺统一指标端点、外部通知和 trace/correlation。 |
| OPS-11 | 备份、保留、清理策略 | **缺失** | L1/data/reports 无统一 retention、磁盘配额和恢复演练。 |
| OPS-12 | 配置单一真源 | **有限** | `config.toml` 管服务，环境变量管 mode/keys；端口等配置仍需确保所有消费者统一。 |

## 12. 推荐的后端设计工作包（按依赖而非按界面排期）

下列是把上述清单变成可交付后端的建议顺序。每个工作包都以已编号原子能力
为范围，避免“大而全的实时交易”无法验收。

| 工作包 | 先决条件 | 应交付的原子能力 | 最小验收 |
| --- | --- | --- | --- |
| WP-1：统一领域契约 | ARC-01..06、RUN-13..17 | InstrumentRules、统一 command/result/error、Decimal/fixed-point 边界 | 两个 adapter 对相同 intent 给出一致领域结果；SDK payload 不越过业务层。 |
| WP-2：实时本地模拟 | L1-01..25、RUN-01..18 | LIV-20、LIV-15 的 market-health 子集、事件日志最小版 | 录制事件在历史/realtime runner 得到相同结果；gap/stale 时停止新增模拟风险。 |
| WP-3：用户流与对账 | WP-1 | LIV-08..13、LIV-16、LIV-07 | 重复/乱序/断线/REST 超时/重启故障注入不产生重复单或重复 fill。 |
| WP-4：持久恢复 | WP-3 | ARC-07、LIV-14、OPS-09、RUN-23 | 复用 Bar checkpoint schema 的可迁移部分；checkpoint+reconcile 后订单、余额、仓位和去重水位与 venue 一致。 |
| WP-5：动态风控与运维 | WP-2、WP-3、WP-4 | LIV-17..19、OPS-10..12、L1-16..17 | 任一数据/用户流不健康时拒绝新增风险；kill switch 与告警可审计。 |
| WP-6：多标的与 Shadow | WP-4、WP-5 | LIV-21..22，L1-28 的必要扩展 | 每标的健康独立可见；venue fill 与 local L1 结果可按订单对照。 |

**Live 开放门槛**不应由“存在 `/api/futures/orders/place`”决定，而至少应要求
WP-3、WP-4、WP-5 的验收完成，并通过 demo 环境的长时间运行和故障注入。没有
这些能力时，live safety gate 仍应保持关闭。

## 13. 证据索引

| 主题 | 一手实现证据 | 关键测试/说明 |
| --- | --- | --- |
| API、任务、路径校验 | `liang/api.py` | `tests/test_api.py` |
| 模式、注册表、live safety | `liang/exchange/`、`liang/spot_adapter.py`、`liang/futures_adapter.py` | `tests/test_exchange_registry.py` |
| 标准 runtime、订单、风险、多标的、checkpoint | `liang/backtest/engine/runtime/` | `tests/test_runtime_*.py`、`tests/test_scheduler.py`、`tests/test_script_facade.py`、`tests/test_multi_symbol_*.py`、`tests/test_order_contract.py` |
| 合约 funding/维持保证金/强平 | `liang/backtest/engine/futures/`、runtime runner | `tests/test_funding.py`、`tests/test_liquidation.py` |
| L1 采集、Parquet、回放、撮合 | `liang/marketdata/l1/`、`runtime/liquidity/` | `tests/test_l1_*.py`、`tests/test_liquidity_matching.py` |
| 现有实时边界和后续路线 | `docs/l1-realtime-trading-capability-roadmap.md` | `docs/l1-observed-data-and-matching.md` |
| 策略 `ctx` 契约 | `docs/ctx/` | `docs/ctx/10-current-contract-implementation.md` |

## 14. 使用本清单时的规则

1. 新需求先映射到本清单的一个或多个编号；若无法映射，先补充原子能力定义和
   验收条件，再开始实现。
2. 一个能力从“设计中/缺失”变成“可用”，需要同时具备运行路径、自动化测试和
   本文中的边界更新；仅有 API 路由或前端按钮不构成完成。
3. 所有 Demo/Live 写能力均保持经过 adapter、模式和安全闸门；不要为 UI 或脚本
   方便绕开这些边界。
4. 当代码与本文冲突时，以代码和测试为准，修正文档并记录影响的编号。

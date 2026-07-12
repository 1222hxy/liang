# Funding 到策略契约收口实施计划

> 状态：**已完成（阶段 A–F，2026-07-10）**
>
> 基线日期：2026-07-10
>
> 这是历史交付快照。之后完成的动态 universe、checkpoint/misfire 和研究工作台阶段
> 见 [12-delivery-plan-research-workbench-completion.md](./12-delivery-plan-research-workbench-completion.md)；
> 本文末尾保留的缺口不代表 2026-07-12 的当前状态。
>
> 本文记录当前优先实施顺序。它把既有长期 `ctx` 路线图拆成可独立验收的
> A–F 阶段；长期架构方向仍以 [09-roadmap.md](./09-roadmap.md) 为准。

## 总体约束

- 交易访问继续经过可替换 exchange adapter；Binance 只是首个 adapter。
- 回测、demo、live 的上层契约不得硬编码 Binance 或 demo。
- live 默认关闭；本计划不会连接真实账户或下真实订单。
- 每阶段必须有确定性测试，并保持既有测试零回归。
- 涉及数据缺失时必须显式报错或在报告中标注降级，不允许静默改成更乐观的
  财务语义。

## 阶段 A：funding 数据层与结算记账【已完成：2026-07-10】

目标：回测按历史资金费率结算，使 `totalFunding` 从占位常量变为真实账务。

### A1 数据拉取与缓存

实施位置：`liang/backtest/binance_data.py`，公共网络访问经 Binance futures
public REST adapter。

1. 新增 `fetch_funding_rates(symbol, start, end)`：
   - 调用 `GET /fapi/v1/fundingRate`；
   - 每页最多 1000 条；
   - 按 `startTime` 递增翻页，直到覆盖请求区间。
2. 缓存到 `data/funding/<SYMBOL>.json`：
   - 数据字段为 `fundingTime`、`fundingRate`、`markPrice`；
   - 文件头部 metadata 记录 symbol、覆盖区间、结算周期和更新时间；
   - 已有缓存只向尾部增量补齐，不静默重写历史头部。
3. 首次建缓存时调用 `GET /fapi/v1/fundingInfo`：
   - 读取该 symbol 的 `fundingIntervalHours`；
   - symbol 未出现在调整列表时按 Binance 默认值 8 小时记录；
   - 少数调整为 4 小时或其他周期的 symbol 使用端点返回值。
4. 网络失败：
   - 缓存已完整覆盖请求区间时可离线复用；
   - 缓存不存在或覆盖不足且网络失败时抛出明确错误；
   - 禁止把缺失 funding 数据静默解释成零费率。

### A2 共享账本结算

1. `FuturesAccount.settle_funding(rate, mark_price, time)`：
   - 原始应付额：`position_qty × mark_price × rate`；
   - 多头遇正费率时现金减少，空头遇正费率时现金增加；
   - `wallet_balance`、当前持仓归属资金费和 `total_funding` 同步更新；
   - 产出 `FUNDING` 财务事件。
2. 两条 bar runner 共用同一个 funding schedule/跨点判断：
   - 结算条件为 `上一 bar 开盘时间 < fundingTime <= 当前 bar 开盘时间`；
   - 当前阶段使用当前 bar 开盘价近似 mark price；
   - 长周期 bar 跨多个 fundingTime 时逐个结算；
   - 早于当前开盘的跨点先对跨 bar 持有的仓位结算；
   - 恰好等于当前开盘的跨点在开盘成交后结算，使上一 bar 发出的平仓指令可在
     结算前生效。
3. `ctx.data.funding_rate()` 返回当前决策点已生效的 funding 周期费率，不再由
   runner 固定传入 `0.0`。
4. 报告：
   - `summary.totalFunding` 和 `costAudit.totalFunding` 使用真实账本值；
   - 增加 funding series；
   - 财务事件流增加 `FUNDING`。

测试：

- 正费率：多头扣钱、空头收钱；
- 负费率方向反转；
- 结算点前一 bar 发出平仓后不收费；
- 长周期 bar 跨两个结算点时结算两次；
- 无缓存且网络失败时明确报错；
- 同一策略开启/关闭 funding 后的收益差与手工资金费一致。

本阶段不做：

- live funding 事件接入；
- 多资产保证金下的复杂计息；
- 真 mark-price 历史，阶段 D 再替换当前开盘价近似。

## 阶段 B：`ctx.state` 与调度【已完成：2026-07-10】

目标：策略拥有正式的可持久化状态边界和基于事件时间的定时钩子。

### B1 `ctx.state`

1. `RuntimeContext` 增加 `StrategyState(MutableMapping)`。
2. 写入时通过 `json.dumps` 验证 JSON 可序列化；失败立即抛出带字段说明的
   `TypeError`。
3. `context.g` 改为 `ctx.state` 的属性风格代理，键风格与属性风格双向可见，
   旧脚本无需迁移。

### B2 `run_daily` / `run_weekly` / `run_monthly`

1. 新增 `runtime/scheduler.py` 注册表。
2. 每 bar 推进时按事件时间检查：
   `上一 bar 开盘时间 < 触发时点 <= 当前 bar 开盘时间`。
3. 调度函数在 `on_bar` 前执行；同一 bar 多个触发按注册顺序执行。
4. 两条 runner 接入相同调度机制；façade API 不再使用 bar 计数近似。
5. 回测阶段不做停机 misfire 策略。

测试：

- 日界只触发一次；
- bar 周期大于一天时不漏触发；
- `context.g` 与 `ctx.state` 互见；
- 不可序列化对象写入时立即报错。

实现结果：

- `StrategyState`、`RuntimeScheduler` 已接入 bar、L1、demo/live runtime；
- `context.g` 的属性和键访问与 `ctx.state` 双向互见；
- daily/weekly/monthly 使用统一 UTC 跨点规则，同点按注册顺序执行；
- 阶段 B 定向测试：72 passed。

## 阶段 C：`on_fill` / `on_order` 回调【已完成：2026-07-10】

目标：策略可确定性响应成交和订单状态变化，例如成交后立即挂保护单。

1. `RuntimeContext` 增加 `ctx.on(event, fn)`，支持 `fill`、`order_update`。
2. dispatcher 读取 gateway 已产生的 `OrderEvent` / `FillView`，持有独立游标，
   按时间、engine order ID、累积序号稳定排序。
3. 每 bar 撮合后、`on_bar` 前单遍派发；回调产生的新事件留到下一轮，禁止递归。
4. 回调中允许 `ctx.orders.place/cancel`，时间戳为当前 bar。
5. 回调异常写入 `CALLBACK_ERROR` 财务/系统事件，不回滚成交，不中断回测。
6. bar、L1、live gateway 复用同一 dispatcher 接口；live 只消费 reconcile
   归一化队列，不建立第二真相通道。
7. 更新生命周期文档状态。

测试：

- 同一回测重复运行的逐事件 diff 为零；
- 市价成交后 `on_fill` 挂止损；
- 回调中撤单；
- 回调异常不中断；
- 未注册回调保持低开销路径；
- 三后端契约一致。

实现结果：

- `ctx.on("fill", fn)` 与 `ctx.on("order_update", fn)` 当前可用；
- bar、L1、demo/live 共用游标式 `RuntimeEventDispatcher`；
- 回调产生的新订单事件下一轮派发，异常记录为 `CALLBACK_ERROR`；
- L1 保持每个 `BarClose` 前单次派发，未扩张到 tick 级递归回调；
- demo/live 仍服从现有订单 capability 与 live 安全门；
- 阶段 C 定向测试：162 passed。

## 阶段 D：维持保证金与强平模拟【已完成：2026-07-10】

目标：高杠杆回测具备可信的维护保证金与强平行为。

### D1 数据

1. `GET /fapi/v1/leverageBracket` 通过 demo 签名 adapter 拉快照，缓存到
   `data/brackets/<SYMBOL>.json`。
2. 无凭证时使用代码内置 BTC/ETH 主流档位，并在报告标注“内置档位”。
3. `GET /fapi/v1/markPriceKlines` 拉取并缓存历史 mark-price K 线。
4. mark K 线按开盘时间与普通 K 线对齐；缺失时退化为普通 close，并在报告标注。

### D2 账务与强平

1. `maint_margin(mark_price)` 按名义额查 bracket：
   `notional × rate − cumulative_amount`。
2. `margin_balance = wallet_balance + unrealized_pnl(mark)`。
3. 每 bar 先 funding、再检查强平：
   - `margin_balance < maint_margin` 时按 mark price 全平；
   - 扣 taker 费和可配置强平保险费；
   - 增加 `liquidation_count`；
   - 产出 `LIQUIDATION` 事件和图表标记；
   - 强平后空仓继续运行。
4. bar 内使用 mark K 线 high/low 保守判断是否触及强平价，强平优先于止损。
5. `PositionView.liquidation_price` 和 `ctx.account.maint_margin` 返回引擎真实计算值。
6. 阶段 A 的 funding mark price 从 bar open 近似升级为历史 mark price。

本阶段不做 ADL、逐仓独立钱包、多资产追加保证金和 bracket 历史演化。

实现结果：

- demo 签名 adapter 快照与 BTC/ETH 内置 bracket 降级均写入来源元数据；
- mark-price K 线按尾部增量缓存，缺失时报告明确标记 ordinary-close fallback；
- 两条 bar runner 共用维护保证金、强平价和强平记账实现；
- `LIQUIDATION` 事件拆分 taker fee、insurance fee 和保险基金吸收的穿仓缺口；
- 阶段 D 定向测试：9 passed。

## 阶段 E：多周期向上聚合【已完成：2026-07-10】

目标：真实支持“高周期定方向、低周期执行”，并保持无前视。

1. 新增 resample：
   - open=首、high=max、low=min、close=末、volume=和；
   - 只返回已完整收盘的高周期桶；
   - 目标周期必须是基础周期整数倍。
2. 聚合缓存键包含目标周期和当前可见 index。
3. `indicator(..., timeframe=...)` 在聚合序列上计算，缓存键包含周期。
4. façade `history(unit=...)` 映射同一实现。
5. 更新数据 API 文档和 capabilities。

测试：

- 5m 聚合 1h 与 Binance 原生 1h 快照逐字段一致；
- 未收盘高周期桶不可见；
- 非整数倍报错；
- 聚合指标与手算一致；
- 单周期路径零回归。

本阶段不做向下钻取、多数据源独立加载和跨 symbol 对齐。

实现结果：

- `ctx.data.bars(timeframe=...)` 支持分钟/小时/日周期向上整数倍聚合；
- 聚合序列只暴露连续且完整收盘的 UTC 高周期桶；
- `indicator(..., timeframe=...)` 与 façade `history(unit=...)` 共用聚合缓存；
- 阶段 E 定向测试：6 passed。

## 阶段 F：文档与契约收口【已完成：2026-07-10】

1. 更新 `docs/ctx/` 中 state、scheduler、回调、funding、强平、多周期状态与示例。
2. 同步 [09-roadmap.md](./09-roadmap.md) 的基线和限制清单。
3. 新文件加入 `CLAUDE.md` 目录地图。
4. 把每阶段新增的 `reject_reason` 和事件类型加入命名表。
5. 每个示例都必须能在默认 backtest/demo 安全模式下运行；live 示例只描述门控，
   不自动启用。

实现结果：

- state、scheduler、回调、funding、强平和多周期专题页均已改为当前实现状态；
- `08-examples.md` 增加当前可运行的状态、调度、回调、多周期和风险读取示例；
- `09-roadmap.md` 与 `10-current-contract-implementation.md` 同步当前基线和限制；
- `CLAUDE.md` 已登记 `risk.py`、`resample.py`、`scheduler.py`、`dispatcher.py`；
- `05-orders-and-risk.md` 收录稳定 `reject_reason` 和报告事件命名表；
- 文档仍明确保留 checkpoint、misfire、ADL、多 symbol、向下钻取等未完成边界。
- state/scheduler、回调、funding、强平、多周期和 façade 定向测试：57 passed。

## 阶段验收门

每一阶段完成后必须：

1. 运行该阶段新增的定向测试。
2. 核对回测/demo/live 和 adapter 边界没有被绕过。
3. 更新本文状态和对应专题文档。
4. 不把 `data/`、报告、日志、缓存、虚拟环境或任何凭证加入版本控制。

累计完成 2–3 个阶段后再运行完整 pytest 回归并提交一次，避免每阶段重复执行
高成本全量检查。

# R7 风险切换与 R8 Live 就绪记录

> 状态：**R7、R8 已完成；Live 发布门保持关闭**
> 更新日期：2026-07-14
> 路线图：[完整风险系统收敛路线图](./17-risk-system-convergence-roadmap.md)

本文记录 canonical Risk Gate 的一次性切换证据，以及不连接 mainnet 的 Demo/Live
恢复和故障演练边界。它不授权真实交易。

## 1. R7 一次性切换

Bar、L1、Demo 和 Live 标准订单网关现在只通过
`RuntimeRiskGateController.authorize()` 取得最终授权，并共享 Gate、Ledger、决定
journal 和 venue reconciler。账户、交易规则、维护保证金档位、快照新鲜度和 adapter
能力只作为事实或约束输入，不再产生第二个权威风险决定。

已完成：

- 删除 `liang/backtest/engine/runtime/risk.py` 中的临时
  `BacktestRiskEngine`、`LiveRiskEngine` 和插件协议；
- Bar 与 Live gateway 移除 `risk=`、supplemental risk 和 compatibility 分支；
- 原因码迁移到 canonical Gate 映射，具体超限原因优先于 `all_or_none`；
- all-or-none 单笔反手在撮合或 venue submit 前拒绝，策略应先归零再开反向仓；
- Live adapter 对 opening order 要求未消费、backend 为 LIVE、且数量/方向/名义额一致
  的 canonical approval；
- Bundle discovery、任务快照和 UI 对新运行输出 `riskEnforcementStatus=enforced`；历史
  `declared-only` 报告保持生成时事实；
- `rg` 对产品和测试中的旧 runtime 风险引擎名称为零结果。

## 2. R6 多策略完成证据

`MultiStrategyRuntime` 在一个账户、订单簿、Gate、Ledger 和 reconciler 上调度稳定
strategy ID。每个策略拥有独立 context、state、scheduler、callback 和 scoped order
视图；单策略异常只暂停并撤销该策略订单。

验收覆盖账户预算原子竞争、策略预算隔离、异常暂停隔离，以及每个 bar 边界恢复后
与不中断运行完全相等的 checkpoint 测试。

## 3. R8 离线工程证据

`LiveRuntimeSession` 和 `LiveOrderGateway` 已提供：

- 严格 JSON checkpoint、原子文件替换、订单/成交/事件/ID 水位/去重键/venue 映射/
  scheduler/strategy state/canonical ledger 恢复；
- 追加式严格 JSONL EventLog，每条 `flush + fsync`，SHA-256 前向链校验，并把
  session/sequence/hash watermark 绑定到 checkpoint；
- 恢复后 `restart-reconcile-required` 锁，新风险只能在首次完整 venue sync 后解锁；
- 持久 kill switch，显式 reset 短语，全撤活动订单，新增风险 fail closed；
- UNKNOWN 数量阈值熔断和结构化 CRITICAL alert；
- 可选 protection watchdog：有仓位但无活动减仓保护单时锁定新增风险；
- 提交超时进入活动 UNKNOWN、不盲目重发；重复 venue trade 去重；终态不被旧快照回退；
- sync、strategy、session、bar regression、重启、kill switch 和保护异常的结构化告警。
- Demo/Live adapter 的公共与签名 REST 均跟随 mode；签名请求先校准 venue server time，
  只对明确 `-1021` 重校准并重试一次；
- USD-M Demo/Live 私有流通过 adapter 边界建立、续期和关闭 mode-bound listen key；
  supervisor 暴露 connecting/reconciling/healthy/stale/stopped、generation 和本地 cursor；
- 初连、重连、乱序、未匹配成交及账户/仓位变化会锁定新增风险，只有稳定边界上的
  完整 REST sync 才能恢复 healthy；订单/成交增量使用与 REST 相同的单调合并和去重；
- checkpoint 保存私有流 generation/cursor/health，但恢复后仍强制重新连接并执行 REST
  gap reconcile；本地 cursor 不冒充交易所可回放游标；
- `risk demo-soak` 固定 `environment=demo`、`allow_orders=False`，可读取并对账账户、
  仓位、订单和成交，但对象图中没有下单/撤单方法；支持 `--user-stream` 和新进程
  `--resume-run`；
- `risk demo-order-soak` 固定 Demo、要求精确短语 `SUBMIT LIANG DEMO ORDERS`、限制单次
  名义额并使用显式 reduce-only 数量全平；异常路径会全撤并从 adapter 权威持仓执行
  最终减仓，结束判定要求仓位、活动单、UNKNOWN 和风险预算全部归零；
- `risk demo-fault-drill` 保持 `allow_orders=False`，在 adapter 边界分别注入网络错误、
  HTTP 429、HTTP 418 和私有流断连，验证风险锁、配置化退避、完整 REST reconcile、
  新 generation 和 checkpoint 重启恢复。429/418 均为受控注入，不会故意压测交易所。

自动化测试使用内存 fake adapter，不接触网络、真实凭证、mainnet endpoint 或真实订单；
下述运行证据仅使用 Binance Demo 凭证和 Demo endpoint。

## 4. 自动化与真实 Demo 清单

1. 确认环境未设置 Live enable、真实凭证和确认短语。
2. 使用 `environment="demo"`、`allow_orders=False` 创建 session。
3. 执行首次 `sync()`，确认账户、仓位和快照时间已更新。
4. 保存 checkpoint，创建新 session 加载，确认 opening order 以
   `restart-reconcile-required` 拒绝。
5. 执行一次完整 `sync()`，确认出现 `LIVE_RESTART_RECONCILED`。
6. 注入 timeout，确认订单为 UNKNOWN 且相同 client order ID 不会产生第二次提交。
7. 注入空订单快照，确认 UNKNOWN 阈值触发 kill switch 和 CRITICAL alert。
8. 注入重复 trade，确认 fill 数量不增加；注入旧 order row，确认终态不回退。
9. 启用 protection watchdog 并注入无保护仓位，确认新风险被锁定。
10. 使用错误 reset 短语确认失败；正确短语只在 reconcile lock 已解除后允许 reset。

自动化命令：

```powershell
.\.venv\Scripts\python.exe -m pytest tests\test_live_ctx.py tests\test_runtime_risk_gate.py -q
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check liang tests scripts
.\.venv\Scripts\python.exe scripts\check_docs.py
.\.venv\Scripts\python.exe -m liang risk demo-soak --duration-seconds 300
.\.venv\Scripts\python.exe -m liang risk demo-soak --duration-seconds 300 --user-stream
.\.venv\Scripts\python.exe -m liang risk demo-soak --resume-run <run-directory>
.\.venv\Scripts\python.exe -m liang risk demo-fault-drill
.\.venv\Scripts\python.exe -m liang risk demo-order-soak --duration-seconds 300 `
  --cycle-interval-seconds 60 --max-order-notional 75 `
  --confirmation "SUBMIT LIANG DEMO ORDERS"
```

R7 切换基线为 Python `901 passed, 1 skipped`。加入本记录的 R8 工程改动后，全量回归
为 Python `954 passed, 1 skipped`；Ruff 和文档检查通过；前端 typecheck、lint、
`70 passed` 与生产构建通过；Go `./cmd/... ./internal/...` 通过。仓库根目录
`go test ./...` 会被无权限的 `pytest-cache-files-*` 临时目录干扰，因此最终 Go 验收
使用明确包范围，未删除这些目录。

2026-07-14 真实 Binance Demo 只读证据（未提交/撤销订单）：

- 初始 5 秒段：`4/4` sync 成功，0 UNKNOWN、0 预算残留，checkpoint 已保存；
- 新进程 30 秒恢复段：EventLog/checkpoint 水位验证通过，先产生
  `LIVE_RESTART_RECONCILE_REQUIRED`，首次 REST sync 后产生
  `LIVE_RESTART_RECONCILED`，`13/13` sync 成功；
- 首次连接暴露本机时钟 `-1021`，adapter 加入 venue 时间校准后复测通过；
- 一次短恢复段捕获到瞬时 `ConnectError` 并按严格零失败标准标记失败，证据未被覆盖；
- 新进程 5 分钟恢复段运行 `300.614` 秒：第 1 轮发生 Binance Demo HTTPS
  `read timeout=5.0`，随后 54 轮连续成功，合计 `54/55`，最大连续失败数为 1；结束时
  活动订单、UNKNOWN、持仓和风险预算残留均为 0，kill switch 未触发，EventLog 水位为
  `sequence=328`。该段严格按零失败标准保持 `passed=false`；
- 首个 30 秒私有流段 REST `6/6` 成功，但私有流连接超时，健康状态未通过，严格保持
  `passed=false`；
- 第二个 30 秒私有流段成功完成 listen-key 连接和 REST gap reconcile，结束状态为
  `healthy`；REST 因两次瞬时网络错误为 `2/4`，严格保持 `passed=false`；
- 同一 run 的 60 秒新进程恢复段验证 EventLog/checkpoint 水位、restart lock 和
  user-stream lock，私有流在第二代连接完成 gap reconcile 后为 `healthy`；REST `9/10`，
  一次 `ConnectError`，严格保持 `passed=false`；
- 三个私有流段均保持 `writesEnabled=false`，结束时 0 UNKNOWN、0 活动订单、0 持仓、
  0 风险预算残留且 kill switch 未触发；
- 原始证据位于被 `.gitignore` 排除的 `reports/risk/demo-soak/`，不包含密钥。

2026-07-14 真实 Binance Demo 写入和故障证据：

- 受控故障演练运行 `65.373` 秒并通过；网络、429、418 和 user-stream disconnect 四项
  均先观察到风险锁，再恢复为 `healthy`；断连后 generation 从 1 增至 2，checkpoint
  新进程恢复通过，`writeAttempts=0`，结束时仓位、活动单和预算均为 0；
- 订单 soak 运行 `307.267` 秒并通过，完成 4 轮开仓/全平、8 笔 Demo MARKET 订单，
  每次计划名义额约 56.54 USDT，低于 75 USDT 上限；期间记录并恢复 37 次 Demo 网络/
  HTTP 异常，结束时 user stream 为 `healthy`，仓位、活动单、UNKNOWN、预算均为 0；
- 后续 RunConfig 集成演练暴露 V3 活跃持仓可能省略 leverage/margin 字段，以及清理不应
  依赖 session 已恢复 healthy。一次失败演练由人工触发 adapter reduce-only 应急清仓；
  修复后两次失败演练均由 runner 自动 adapter 级清理，权威结果为仓位和活动单 0；
- runner 现先用只读 V2 symbol 配置冻结 margin/leverage，V3 缺失字段回退到该不可变
  配置；同步 apply 失败也会锁定新增风险并记录结构化阶段。所有异常证据均保留，未把
  失败运行改写为通过；
- 原始证据位于被 `.gitignore` 排除的 `reports/risk/demo-fault-drill/` 和
  `reports/risk/demo-order-soak/`，不提交账户数据、日志或凭证。

## 5. R8 完成边界与 Live 发布门

R8 的工程与 Demo 验收已完成。以下项目继续作为未来 Live 启用的独立发布门：

- 更长时间的无人值守 Demo 私有流与订单运行，用于评估生产 SLO，而不是重开 R8；
- 真实 exchange-originated 429/418 和物理网络中断的观测。当前确定性 429/418 证据是
  受控注入；不得为取得证据主动攻击交易所限流；
- 由真实操作者和安全负责人完成检查表、密钥管理、告警值班和回滚签署。自动化不得
  代签或伪造签署；
- 只有上述发布门另行通过后，才可评审显式启用 Live。当前 Live 默认关闭，本记录不
  授权 mainnet 连接、真实密钥或真实订单。

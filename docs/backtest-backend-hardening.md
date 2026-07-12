# 回测功能后端整改记录 / 交接文档

> **历史交付记录**：本文基线为 2026-07-07，不能作为当前缺口清单。当前回测、
> 后台任务、checkpoint 和报告边界见
> [`system-design/02-backtest.md`](./system-design/02-backtest.md) 与
> [`backend-capability-inventory.md`](./backend-capability-inventory.md)。

最后更新：2026-07-07

本文档记录"回测研究台"整改工作的**已完成成果**，以及**当前正在推进、尚未实现**的后端加固任务的完整背景，供后续接手继续。

---

## 一、已完成并验证的三项整改（详见 `robust-purring-eclipse` 计划）

用户最初反馈："回测功能现在写得太垃圾了"，随后确认三项整改范围，均已实现并通过验证：

### 1. 策略引擎去伪存真
- **文件**：`liang/backtest/analysis.py`
- 删除了 `simulate_strategy` 中的 `scheduled_entry` 伪造开仓逻辑（原先无论真实信号是否触发，都会周期性强制开仓，标记 `entryReason: "scheduled-sample"`）。
- 允许零交易结果：`cost_warnings` 新增 `trade_count` 参数，零交易时返回专属提示："当前参数下策略未产生任何真实信号，报告仅反映无操作的空仓结果，不代表策略有效或无效。"
- `load_price_bars` 从原来的裸 `except Exception: pass` 静默降级，改为返回 4 元组 `(bars, data_files, mode, fallback_reason)`，失败原因会经 `generate_analysis_bundle` → `build_analysis_report` → `build_report_logs` 一路传递，最终写入报告的 `source.notes` / 日志中的 `fallbackReason` 字段，mock 数据不再能被误认成真实回放。

### 2. 修复假进度条 / 假任务系统
- **文件**：`liang/api.py`
- `create_backtest` 改为 `async def`：立即创建 `status="queued"` 的任务记录并存入 `BACKTEST_TASKS`，用 `asyncio.create_task(run_backtest_task(...))` 触发真实后台执行，请求立即返回，不再同步阻塞。
- 新增 `run_backtest_task`：真实分阶段推进（`loading` → `simulating`（50%）→ `completed`（100%）/`failed`），用 `await asyncio.to_thread(generate_analysis_bundle, ...)` 把 CPU/IO 密集操作丢到线程池，避免阻塞事件循环。
- `/api/backtests/{backtest_id}/stream` 改为：先重放该任务已发生的历史事件（`task["events"]`），再从 `task["queue"]` 里 `await` 实时事件，直到 `completed`/`error`，并通过 `request.is_disconnected()` 处理客户端断开。
- **验证**：`pytest tests/ -q` → 51 passed。

### 3. 清理死代码与 UX 粗糙点
- **文件**：`frontend/src/components/backtest/*.vue`
- 删除未被引用的 `BacktestControlBar.vue`（已被 `BacktestWizard.vue` 取代）。
- `BacktestWorkbench.vue`：`friendlyError` 统一处理网络错误 / 通用 HTTP 状态码，不再只特判 404；`deleteRun` 用 `pendingDelete` ref + 内联确认条替换原生 `window.confirm`，视觉上复用现有 `.backtest-workbench__error`/`__status` 提示条风格。
- **验证**：`npm run build` 成功（1801 modules）。

以上三项均已完成、已验证，**无需再处理**，除非用户重新提出要求。

---

## 二、后端进一步加固（已完成并通过验证）

用户新需求："回测功能的后端继续补强。"

我先派发了一个只读的 Explore 型 Agent 对后端做了六个维度的审计（任务生命周期/泄漏、成本模型/输入校验/网络健壮性、hftbacktest 引擎成熟度、测试覆盖率、路径穿越一致性、TODO/魔法数字），产出了按 Critical/High/Medium/Low 分级的报告。

向用户展示后，用户通过 `AskUserQuestion` **明确选择**：

> "先修 Critical 三项（推荐），同时做 High 里的输入校验与网络重试"

即：**做** Critical #1、#2、#3 + High #5、#6；**暂不做** High #4（成本模型校准）、High #7（下载数据完整性校验）、Medium #8/#9/#10（hft_runner 成熟度、路径解析加固、测试覆盖率缺口独立任务）。

### 待实现清单与关键代码位置

#### Critical #1 — `BACKTEST_TASKS` 内存泄漏，无淘汰、无取消
- `liang/api.py:84` — 模块级 `BACKTEST_TASKS: dict[str, dict[str, Any]] = {}`，无上限、无 TTL。
- 任务创建于 `create_backtest`（约 1540-1556 行），`task["runner"]` 保存了 `asyncio.Task` 句柄，但从未被 `await`/`cancel()`。
- **需要设计**：淘汰策略（TTL？还是最大数量 + LRU？），以及/或者一个显式的取消端点，调用 `task["runner"].cancel()` 并移除该条目。

#### Critical #2 — 未捕获异常导致客户端永久挂起
- `run_backtest_task`（`api.py:1826-1994` 区间内）目前只捕获 `except (OSError, RuntimeError, ValueError, json.JSONDecodeError)`（约 1978 行），不是全捕获（例如 `KeyError`、`ZeroDivisionError`、numpy 相关异常都会漏网）。
- 一旦漏网异常发生，`status` 永远不会转成 `"failed"`，也不会有 `completed`/`error` 事件被 emit，导致 `/stream` 和 `/status` 无限期挂起。
- **需要**：改成兜底 `except Exception as exc:`，确保任何异常都能让状态收敛并推送事件；目前异常信息只有 `str(exc)`，可考虑额外记录 traceback 便于排查（不一定要暴露给客户端）。

#### Critical #3 — 并发相同参数回测的报告文件互相覆盖
- `report_filename()`（`liang/backtest/analysis.py:2148`）：
  ```python
  def report_filename(report: dict[str, Any]) -> str:
      source = report["source"]
      strategy = report["strategy"]
      time_range = source["timeRange"]
      return (
          f"{source['symbol']}-{source['interval']}-"
          f"{strategy['id']}-{strategy['parameterSetId']}-"
          f"{iso_date(time_range['start'])}-{iso_date(time_range['end'])}.json"
      )
  ```
  纯粹由 symbol/interval/strategy/parameterSetId/日期范围决定，**不含任何唯一标识**。两个并发的、参数完全相同的回测任务会写同一个文件名，互相覆盖。
- 调用点：`analysis.py:155`（`ensure_mock_reports` 内，生成内置样例报告时）和 `analysis.py:745`（真实回测报告落盘时）。
- 消费端：`report_index_item`（`analysis.py:2159`）、`list_analysis_reports`（`analysis.py:186`，对 `reports_root.glob("*.json")` 排序后逐个加载）、`ensure_mock_reports`（`analysis.py:168`，同样 glob `*.json`）——这些都只依赖"文件名在 `reports_root` 下唯一"这一约束，不依赖文件名的具体格式，因此**可以安全地在文件名里加入唯一后缀**而不破坏发现/列表逻辑。
- **需要设计**：最直接的方案是在文件名末尾加入 backtest task id 或短 uuid 后缀（例如 `...{end_date}-{short_id}.json`），需要确认 `report_filename` 的调用方是否都能拿到一个唯一 id 可传入（`ensure_mock_reports` 场景下可能没有天然的 task id，需要生成一个）。

#### High #5 — `config_snapshot` 无参数校验
- `create_backtest` / `run_backtest_task`（`api.py:1837-1852` 附近）直接使用客户端传入的 `strategyId`、`initialBalance`、`capitalFraction` 等字段，没有做范围/合法性校验；未知 `strategyId` 会静默 fallback 成 `"trend-follow"`，而不是返回 4xx。
- **参考**：`STRATEGY_PRESETS`（`analysis.py:20-118`，共 4 个内置策略：`trend-follow`、`mean-reversion`、`breakout-swing`、`macd-momentum`）应作为合法 `strategyId` 的唯一真值来源（`{preset["id"] for preset in STRATEGY_PRESETS}`），而不是硬编码一份重复列表。
- **需要**：拒绝非正数的 `initialBalance`；给 `capitalFraction` 限定合理范围；`strategyId` 未命中预设集合时直接 400，而不是静默改写成默认策略。

#### High #6 — Binance 下载无重试/限流处理
- `liang/backtest/binance_data.py` 的 `fetch_json`（32-36 行）与 `download_public_zip`（48-74 行）都是单次 `urllib.request.urlopen`（30s/60s 裸超时），没有重试、没有指数退避、没有对 429/`Retry-After` 的处理。
- 用到的两个公开数据源：`BINANCE_REST_BASE_URL = "https://api.binance.com"`（12 行）、`BINANCE_PUBLIC_DATA_BASE_URL = "https://data.binance.vision/data/spot"`（13 行）——这些是 Binance 公开行情镜像，和项目"仅使用 demo API"的账户交易约束是两回事，**加固时不能引入任何新的带凭证/实盘交易网络路径**，只能在这两个既有公开端点上做重试/退避。
- **需要**：加入有限次数的重试（例如 3 次）+ 指数退避，识别 HTTP 429/5xx 并尊重 `Retry-After` 响应头（如果存在）。

### 明确不在本次范围内（用户未要求，不要主动做）
- High #4：成本模型校准
- High #7：下载数据完整性校验（K 线数据完整性/连续性校验）
- Medium #8：hft_runner / hft_data 成熟度改进
- Medium #9：`_resolve_client_path` 系列路径安全 fallback 加固
- Medium #10：作为独立任务补齐测试覆盖率缺口（但 Critical/High 修复自身需要的新增/更新测试仍然要做）

### 已知的技术细节（供实现时参考）
- `TestClient(app)` 若不用 `with TestClient(app) as client:` 包裹，每次请求会各自开关一个新的 anyio portal，`asyncio.create_task` 派生的后台任务不保证跨请求存活。已在 `test_create_backtest_task_status_stream_and_result` 中改用 `with TestClient(app) as client:` 规避（详见 `tests/test_api.py:164` 起）。新增涉及后台任务的测试需沿用这个模式。

### 下一步建议
1. 针对 Critical #1 的淘汰策略、Critical #3 的文件名唯一后缀方案、High #5 的参数校验边界值，这几个点存在设计选择空间，建议在正式动手前用 `EnterPlanMode` 或 `AskUserQuestion` 与用户过一遍具体方案，再落地代码——避免返工。
2. 实现完成后，运行 `pytest tests/ -q` 全量回归，并针对每个 Critical/High 项目补充至少一个覆盖性测试（例如：并发提交两个相同参数回测确认报告不互相覆盖；提交非法 `strategyId`/负数 `initialBalance` 确认返回 400；模拟下载抛出 429 确认重试后成功或最终优雅失败）。

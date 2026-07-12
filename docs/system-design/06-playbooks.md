# 06 · 常见改动 Playbook

最后核对：2026-07-12

先读 [05-conventions.md](./05-conventions.md) 和任务对应的专题文档。以下是文件范围与
验收清单，不替代代码探索。

## A. 修改 HTTP API

1. 在 `liang/api.py` 找到现有请求模型、normalize helper 和相邻路由。
2. 若涉及交易所，先扩 adapter/gateway 契约，再由 API 调用；不要让路由直接依赖某个
   exchange SDK。
3. 同步 `frontend/src/lib/api/endpoints.ts`、`queries.ts`、`schemas/`、领域类型和页面。
4. 增补成功、输入校验、上游失败、权限/确认和路径安全测试。
5. 运行相关 pytest、前端 typecheck/test/build。

验收：前后端字段语义一致，错误不泄露敏感信息，live 写仍 fail closed。

## B. 新增 exchange adapter 能力

1. 先在 venue-neutral Protocol/DTO 定义最小能力。
2. 在 Binance adapter 实现首个映射，保留原始字段只在 adapter 内。
3. 明确 Spot/USD-M 与 backtest/demo/live 的 capability difference。
4. 在提交前做 mode 和 capability 校验；live 写再做 per-write safety 校验。
5. 用 fake adapter 测上层，用 adapter 单元测试锁定 Binance 映射。

验收：替换 venue 不需要修改策略/runtime/产品 UI；backtest 不创建网络客户端。

## C. 新增或修改策略 API

1. 先读 `docs/runtime-boundaries.md` 和 `docs/ctx/README.md`。
2. 所有新能力放在 `liang/backtest/engine/runtime/`，必要时扩 Protocol 与 read-only view。
3. 原生 `ctx` 先落地，脚本 façade 只做薄适配。
4. 明确 Bar、L1、Demo/Live 各 backend 是否支持；不支持时前置拒绝。
5. 增加因果性、订单状态、账户账务、风险拒绝、checkpoint 和多标的回归测试。
6. 更新 `ctx` 专题页与 runtime capability matrix。

验收：旧兼容 runner 没有新增功能，策略看不到可变账本或 exchange SDK。

## D. 修改回测报告

1. 从 `liang/backtest/analysis.py` 的构建/normalize 边界改 schema。
2. 同步 `frontend/src/schemas/backtests.ts`、`types/domain.ts` 和报告消费页面。
3. 保留旧报告兼容；新增字段优于改名/删除。
4. 验证单标的、多标的、空成交、失败任务、validation 和导出。
5. 更新 [02-backtest.md](./02-backtest.md)；若能力状态变化，再更新能力清单。

验收：JSON 严格可序列化，前端不会因历史报告或未知新字段崩溃。

## E. 修改 React 页面或工作流

1. 从 `frontend/src/app/router.tsx`、`navigation.ts` 和对应 `features/` 找入口。
2. 复用 `lib/api` query/mutation、Zod schema 和已有 UI primitives。
3. 覆盖 loading、empty、error、stale、disabled、confirm 和窄屏状态。
4. 不引入人工交易终端能力；执行类动作必须保留后端安全边界和明确确认。
5. 运行：

   ```powershell
   npm run typecheck
   npm run lint
   npm run test
   npm run build
   ```

关键跨页流程再运行 `npm run test:e2e` 并在桌面/移动 viewport 做视觉检查。

## F. 修改服务、端口或启动命令

1. 以根 `config.toml` 为事实源，检查 `internal/manager/` 的默认解析和替换逻辑。
2. 同步 manager GUI、TUI、Vite 环境注入、代理配置、README 和测试。
3. 默认保留端口 owner；不要把 `kill_on_port_conflict` 改成隐式 true。
4. 验证 ready timeout、stop timeout、端口释放、重启退避和 crash-loop 上限。
5. 运行 `go test ./...`，需要产物时再运行 `.\build_workbench_manager.ps1`。

验收：backend/collector/frontend 默认仍为 `8000/8010/7584`，没有第二套漂移默认值。

## G. 修改 L1 采集或撮合

1. 先读 `docs/l1-observed-data-and-matching.md`。
2. 保持 diff-depth sequence、snapshot/resync、BBO 真源、aggTrade 去重和 mark heartbeat。
3. 文件先完整写入再原子切换 manifest；replay 只读 manifest 引用且校验 checksum。
4. 不用 BBO 缩量虚构 maker fill，不用 L1 数据扫多档或声称真实 queue position。
5. 增补断线、gap、重复冲突、部分写、checksum、队列和重放确定性测试。

验收：坏数据 fail closed，撮合结论不超出观察数据能力。

## H. 更新文档

1. 判断内容属于现行规范、日期快照、交付记录、路线图、历史研究还是外部资料。
2. 在 `docs/README.md` 登记入口和状态。
3. 只在一个规范页维护事实，其他文档使用链接。
4. 给旧方案加替代入口，不静默让它继续自称“权威”。
5. 运行 `.\.venv\Scripts\python.exe scripts\check_docs.py`。

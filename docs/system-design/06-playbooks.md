# 06 · 常见改动 Playbook

最后核对：2026-07-13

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

1. 先读 [运行时平台转型](./14-runtime-platform-transition.md)，确认目标 NautilusTrader
   adapter 是否已有该能力；不要默认扩建自研 transport。
2. 在 venue-neutral provider capability/DTO 定义产品真正需要的最小能力。
3. 在 provider 私有实现中映射 NautilusTrader adapter，保留原始字段只在边界内。
4. 明确 Spot/USD-M 与 backtest/demo/live 的 capability difference。
5. 在构造 client 和提交前做 mode/capability 校验；Live 写再做 per-write safety 校验。
6. 用 fake provider 测上层，用集成测试锁定上游版本和 Binance 映射。

验收：替换 venue 不需要修改策略/runtime/产品 UI；backtest 不创建网络客户端。

## C. 新增或修改策略 API

1. 先读 [运行时平台转型](./14-runtime-platform-transition.md)、
   `docs/runtime-boundaries.md` 和 `docs/ctx/README.md`。
2. 先判断是 legacy 缺陷/迁移支持，还是目标 provider 的新策略能力；前者不得扩大公共面。
3. 目标能力优先采用固定版本的 NautilusTrader Strategy API；只为稳定的产品价值增加
   极薄 Liang helper，不重新仿制完整 `ctx`。
4. 明确 provider、Bar/tick/book、Demo/Live 的 capability；不支持时前置拒绝。
5. 增加因果性、事件映射、风险裁决、停止/恢复和多策略回归测试。
6. 更新 Bundle interface、provider capability 和迁移 golden fixture。

验收：legacy runtime/runner 没有新增通用功能，策略看不到可变账本、exchange SDK 或
未包装的 NautilusTrader client。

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

## G. 修改 L1 采集或 legacy 撮合

1. 先读 `docs/l1-observed-data-and-matching.md`。
2. 保持 diff-depth sequence、snapshot/resync、BBO 真源、aggTrade 去重和 mark heartbeat。
3. 文件先完整写入再原子切换 manifest；replay 只读 manifest 引用且校验 checksum。
4. 不用 BBO 缩量虚构 maker fill，不用 L1 数据扫多档或声称真实 queue position。
5. legacy 撮合只允许正确性和迁移修复；新模型先映射到目标 provider 的原生数据/回测
   能力，不再扩建自研 matcher。
6. 增补断线、gap、重复冲突、部分写、checksum、队列和重放确定性测试。

验收：坏数据 fail closed，撮合结论不超出观察数据能力。

## H. 更新文档

1. 判断内容属于现行规范、日期快照、交付记录、路线图、历史研究还是外部资料。
2. 在 `docs/README.md` 登记入口和状态。
3. 只在一个规范页维护事实，其他文档使用链接。
4. 给旧方案加替代入口，不静默让它继续自称“权威”。
5. 运行 `.\.venv\Scripts\python.exe scripts\check_docs.py`。

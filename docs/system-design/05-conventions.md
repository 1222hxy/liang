# 05 · 工程约束与约定

最后核对：2026-07-13

`AGENTS.md` 优先于本文。本文把当前仓库约定展开为实施检查项。

## 1. 交易与安全

- 所有交易所访问经过可替换 adapter；以 `venue + market + mode` 解析。
- 支持 `backtest`、`demo`、`live`，默认 `demo`；上层不能硬编码 Demo 或 Binance。
- Live 默认关闭。没有显式 mode、enable、正确确认短语、每次写确认、notional 和
  leverage 上限时必须 fail closed。
- 未经用户显式授权，不主动连接 live 主网、不读取真实凭证、不提交真实订单。
- `backtest` mode 不得创建网络 exchange adapter。
- 策略、API 或前端不能绕过 adapter、安全门、风险预检或订单状态对账。
- 订单提交返回不是最终成交事实；Demo/Live 最终状态来自 venue 事件或对账。

## 2. 凭证和本地产物

允许提交 `.env.example` 的空占位符；禁止提交或打印：

```text
.env  API keys/secrets  account identifiers  *.log
.venv/  __pycache__/  caches  node_modules/  dist/
data/  reports/  local task/session artifacts
```

Demo 与 live 凭证使用独立环境变量，不能自动回退、复用或迁移旧变量。

## 3. Python

- Windows 一律使用 `.\.venv\Scripts\python.exe`。
- 依赖声明保存在根 `requirements.txt`，安装命令为
  `.\.venv\Scripts\python.exe -m pip install -r requirements.txt`。
- 使用完整类型注解和 PEP 585 泛型；边界对象优先 dataclass/Pydantic/Protocol。
- 捕获具体异常；API 错误走统一转换，不能用裸 `except` 吞掉问题。
- JSON 必须拒绝 NaN/Infinity 和不可序列化对象；路径输入必须限定在允许根目录。
- `engine/runtime/` 已冻结通用功能扩展，只接受安全、正确性、复现和迁移支持修复。
- 新运行时能力只能进入 `RuntimeProvider` 边界后的目标 provider；上层不得直接 import
  NautilusTrader，具体规则见 [运行时平台转型](./14-runtime-platform-transition.md)。

## 4. API 与 adapter

- 前端 JSON 使用 camelCase，后端内部可以 snake_case；转换集中在 DTO/normalize 边界。
- 不向浏览器暴露 Binance SDK 对象、原始异常、密钥值或本机绝对路径。
- HTTP 路由、前端 endpoint、Zod schema、领域类型和测试必须同步修改。
- Adapter 实现可以知道 Binance endpoint/字段；runtime、策略和产品 UI 不可以。
- NautilusTrader venue client 也属于 adapter 私有实现，不能绕过 Liang 的 mode、Live
  safety 和 provider 配置边界。
- 公共行情读取与 signed account/order write 是不同权限边界，文档必须明确区分。

## 5. React 前端

- 活跃前端是 React 19 + TypeScript；旧 Vue 代码只在 `archive/`，不得继续开发。
- API 路径集中在 `frontend/src/lib/api/`，schema 集中在 `frontend/src/schemas/`。
- 远端状态使用 TanStack Query；表单使用 React Hook Form + Zod；不要散落裸 fetch。
- 产品是研究控制台，不新增人工交易票、盘口盯盘、调杠杆或一键平仓入口。
- 回测成交只读展示；任何自动执行能力仍由后端配置和安全门决定。
- UI 修改至少运行 typecheck、lint、unit test 和 build；关键流程再跑 Playwright。

## 6. Go 编排

- GUI/TUI 共用逻辑放在 `internal/manager/`，入口层只做展示和交互。
- `config.toml` 是服务默认地址和命令的事实源。
- 端口冲突默认不杀进程；终止 owner 必须由显式配置授权。
- Windows 进程组、停止 timeout、端口释放、重启退避和 crash loop 必须有测试。

## 7. 数据、报告与 runtime

- `data/` 和 `reports/` 是本地产物；API 只能返回受控的客户端相对标识。
- 报告契约是规范化 `BacktestAnalysisReport`，不是任一引擎的原始输出。
- Provider、引擎、adapter、Bundle、数据和风险政策版本必须进入运行 provenance。
- L1 结果只能声明 L1 可观察能力，不能暗示 L2 扫档、隐藏量或真实队列位置。
- Runtime checkpoint 是严格 JSON 数据快照，不等于任务持久化或 Live 恢复已经完成。
- 设计中、有限可用、兼容冻结和当前可用必须在代码注释/文档中明确区分。

## 8. 测试基线

```powershell
# 根目录
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\python.exe scripts\check_docs.py
go test ./...

# frontend/
npm run typecheck
npm run lint
npm run test
npm run build
```

根据改动范围选择测试，但共享契约、runtime、live safety、文件安全和用户工作流需要扩大
覆盖。不要用 mock 成功结果替代关键失败路径测试。

## 9. 文档

- `docs/README.md` 是唯一入口；新增现行文档必须登记。
- 同一事实只指定一个规范来源，其他页面链接过去。
- 路线图不写成已实现；完成记录必须带日期和验证证据。
- 历史方案保留但在顶部标“历史材料”和替代入口。
- 避免依赖漂移的行号；优先引用模块、符号、路由和测试名。

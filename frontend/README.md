# Liang Quantitative System Frontend

Liang 的主前端是一个面向自动化量化研究、回测、验证、任务运行和报告审计的 React 工作台。它不是人工盯盘或手工下单终端。

## 技术栈

- React 19 + TypeScript + Vite
- Tailwind CSS 4 + shadcn/ui + Radix UI
- React Router、TanStack Query、TanStack Table
- React Hook Form + Zod
- Recharts
- TradingView Lightweight Charts（仅用于只读价格与信号图）
- next-themes + 自定义主题中心
- Vitest + Testing Library；Playwright 配置可用于浏览器级测试

## 本地运行

```powershell
npm install
npm run dev
```

Vite 配置不会提供写死的 host 或 port。需要指定时，通过运行环境传入：

```powershell
$env:LIANG_FRONTEND_HOST = '<host>'
$env:LIANG_FRONTEND_PORT = '<port>'
npm run dev
```

后端代理由 `LIANG_BACKEND_URL` 控制。浏览器 API 默认使用同源相对路径 `/api`；如部署拓扑需要，也可在构建时提供 `VITE_API_BASE_URL`。前端 API 客户端拒绝任意绝对端点参数。

## 质量命令

```powershell
npm run typecheck
npm run lint
npm run test
npm run build
```

Playwright 不写死目标地址；运行 E2E 时由外部提供：

```powershell
$env:PLAYWRIGHT_BASE_URL = '<frontend-url>'
npm run test:e2e
```

## 产品边界

活跃前端只包含量化总览、策略中心、回测实验、数据中心、任务中心、报告中心、只读风险工作区、系统设置和主题中心。报告与风险详情采用“结构化组件/图表 + 可搜索原始证据检查器”，确保后端计算结果和未知增量字段均可审计。以下能力不属于主前端：

- 现货或合约人工交易页面
- 订单簿、逐笔成交和盯盘资产面板
- 人工买入、卖出、撤单、调杠杆或仓位控制
- 冻结、锁定或保留资产展示

回测成交仅作为只读审计记录展示。实盘默认关闭，任何自动执行能力都必须由后端配置、明确确认和安全门控制。

## 主题

主题中心支持亮色、暗色、跟随系统，以及金融绿、石墨、海蓝、研究紫和琥珀五套完整表面方案。主题会同步改变页面底色、侧栏、卡片、弹层、边框、图表主色和浏览器主题色；盈利、亏损、警告等语义色保持稳定含义。偏好保存在当前浏览器的 `liang.theme.preferences` 中。

## 旧版归档

被替换的 Vue 前端已冻结归档在：

```text
archive/frontend-vue-legacy-20260712/frontend
```

归档不参与当前前端构建或运行。

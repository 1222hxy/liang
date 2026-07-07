# Codex 设计规格模板 (Design Spec Template)

> 总设计师填这个模板，产出交给 Codex 的规格。**目标：Codex 读完无需再猜任何架构或财经决策。**
> 用法：复制下面 `=== SPEC ===` 之间的内容，逐项填实，删掉不适用的小节（但**财经小节涉及钱时不能删**）。
> 填完后走一遍本文件末尾的「总设计师自检」。

---

## === SPEC START ===

# 设计规格：<任务标题>

## 1. 目标 / 非目标
- **目标**：<一句话，本次要交付什么可验证的能力>
- **非目标（明确不做）**：<划清边界，防 Codex 过度设计。例：不改 schema / 不做真异步 / 不接实盘>

## 2. 背景与现状定位
- 涉及的层：☐ Backend ☐ Frontend ☐ Orchestration ☐ Backtest
- 相关现有代码（符号/路由，非行号）：
  - `spot_mvp/...` <做什么>
  - `frontend/src/...` <做什么>
- 相关文档：`docs/system-design/<0x>.md` <哪节>

## 3. 要改的文件清单（精确、跨层列全）
| 文件 | 符号/路由 | 改什么 |
|---|---|---|
| `spot_mvp/api.py` | `<route>` | <加 DTO / route / normalize> |
| `spot_mvp/...` | `<fn>` | <...> |
| `frontend/src/api.js` | `<call>` | <调用点> |
| `frontend/src/...` | `<component>` | <消费字段> |
| `tests/...` | — | <断言> |

> 契约同步：改了后端字段，上表**必须**同时列出前端同步点（见 architecture.md §3）。

## 4. 财经规则清单 ⚠️（涉及钱必填，逐条给数值/公式/来源）
> 对照 `references/finance-quant.md` §8 逐条落地。不涉及钱可整节删除。

- **手续费**：maker=<?> taker=<?>，来源=<Binance 默认/VIP/BNB 抵扣>；开平两腿都扣：<是/否>。
- **滑点**：模型=<percent/固定/深度>；rate=<?>；买卖对称=<?>；taker 叠加穿价=<?>。
- **交易规则过滤**：tick/step/minNotional 来源=<exchangeInfo>；不足 minNotional 处理=<拒绝>。
- **订单类型 & 成交假设**：类型=<MARKET/LIMIT/post-only>；成交条件=<...>；成交用 bar=<t+1 open?>；无 look-ahead：<确认>。
- **PnL/指标口径**：报告收益=<gross/net>；年化基准=<365>；夏普=<√252>；无风险利率=<0?>。
- **合约（若涉及）**：杠杆=<?>；保证金=<逐仓/全仓>；强平价公式=<?>；funding=<每8h，来源?>；盈亏/强平用 mark price=<确认>。
- **数据质量**：来源=<?>；时间戳升序唯一=<确认>；缺口处理=<?>；可能落 mock=<是/否，如何标注 meta.mock>。

## 5. 数据契约（DTO / schema / 事件）
- 请求 DTO（camelCase alias）：`{ ... }`
- 响应/报告字段（对准正确那套 summary）：`{ ... }`
- 若改 `BacktestAnalysisReport`：列出改动的 schema 切片 + 对应前端组件。
- SSE/WS 事件（若涉及）：`{ ... }`

## 6. 验收标准（可执行的自证）
- [ ] `pytest` 全绿（动后端）
- [ ] `GET/POST <具体 URL>` 返回 `<预期 JSON 形状>`
- [ ] UI：<在哪个视图点什么，看到什么>
- [ ] `go build ./cmd/...` 通过（动 Go）
- [ ] <财经计算> 用已知输入 <X> 得已知输出 <Y>

## 7. 测试要求
- 新增路由/schema 字段/财经计算**必须**配 `tests/` 断言。
- 财经计算的测试要用**已知输入验证已知输出**（例：qty=1, price=100, taker=0.001 → fee=0.1）。

## 8. 红线自检（Codex 交付前逐条打勾）
- [ ] 无实盘/主网/真实账户代码；base_path 仅 Demo
- [ ] 无硬编码/打印/提交密钥
- [ ] `/place`、`/cancel-all` 保留 `confirm` 门槛
- [ ] 未把 `data/`/`reports/`/`.env`/日志/`node_modules`/`dist`/`.venv` 入库
- [ ] 前端未直连 Binance；公共 REST 经 gateway，Demo 经 build_client
- [ ] 财经清单（§4）逐条已落地，成交无 look-ahead，费用两腿都扣

## === SPEC END ===

---

## 总设计师自检（交 spec 前，你自己走一遍）

1. **意图对齐**：目标/非目标能让 Codex 一眼分清做什么、不做什么？模糊处是否已用 AskUserQuestion 澄清而非猜测？
2. **现状核实**：文件清单里的符号名/路由**对着真实代码核过**了吗（行号会漂移，别只信 doc）？
3. **财经无漏**：`finance-quant.md §8` 十条，涉及的每条都在 §4 给了具体数值/公式/来源？最容易漏的：**开平两腿手续费**、**look-ahead 成交时序**、**minNotional 拒单**、**合约 funding**。
4. **契约成对**：§3 里每个后端改动都有配对的前端同步点？反之亦然？
5. **可验证**：§6 每条验收都是**可执行**的（有具体命令/URL/点击路径），不是「应该能跑」这种空话？
6. **有测试**：财经计算和新接口都要求了测试？
7. **红线**：§8 对得上 `05-conventions.md §7` + `finance-quant.md §8`？

> 全过了再交。总设计师的价值 = **Codex 不用再问一句就能对**。

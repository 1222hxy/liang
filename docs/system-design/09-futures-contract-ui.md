# 币安合约交易页 — 合约专属前端设计深度逆向

> **历史研究材料（2026-07-08）**：本文面向已归档的 Vue 人工交易终端，
> 不属于当前 React Quant Console 的产品范围或实施规格。当前前端见
> [03-frontend.md](./03-frontend.md)，归档代码位于 `archive/frontend-vue-legacy-20260712/`。

> 续 `09-futures-frontend-design.md`，专注合约特有 UI 组件
> 页面：`https://demo.binance.com/zh-CN/futures/ETHUSDT`

---

## 1. 三种订单 Tab 对比

### 1.1 限价单 (Limit)

```
┌──────────────────────────────┐
│ 委托价格  [1,735.04] USDT    │  ← 带 BBO checkbox
│ ☐ BBO                        │  ← "Best Bid Offer" 参考价
│ 数量      [_______]  ETH     │
│ [═══════ slider ═══════]     │
│ ☑ 止盈/止损     [高级]       │  ← 展开后有止盈价+止损价
│    止盈  最新  [______] USDT │
│    止损  最新  [______] USDT │
│ ☐ 只减仓                     │
│ 生效时间  GTC                 │  ← GTC / IOC / FOK
│ [══════ 买入/做多 ══════]    │
│ [══════ 卖出/做空 ══════]    │
│ 强平价格  -- USDT  (做多)    │
│ 强平价格  -- USDT  (做空)    │
│ 保证金   0.00 USDT  (做多)   │
│ 保证金   0.00 USDT  (做空)   │
│ 可开   57.530 ETH  (做多)    │
│ 可开   57.549 ETH  (做空)    │
└──────────────────────────────┘
```

**BBO (Best Bid Offer)**: checkbox，用于自动填入当前最佳买卖价。数量为 0 时 disabled。

### 1.2 市价单 (Market)

与限价单的区别：
- **无委托价格输入框**
- **新增"滑点容差" checkbox**（防止市价单滑点过大）
- 其余相同（数量/滑块/TP-SL/只减仓/按钮/底部计算）

```
│ 数量      [_______]  ETH     │
│ [═══════ slider ═══════]     │
│ ☐ 滑点容差                    │  ← 市价单独有
│ ☑ 止盈/止损     [高级]       │
│ ☐ 只减仓                     │
```

### 1.3 条件委托 (Stop / Conditional)

与限价单的区别：
- **新增"触发价格"** 输入框，旁边显示"最新"参考价
- **"委托价格"** 带下拉选择器（可选"限价"类型），旁边也有"最新"
- 有"生效时间 GTC"

```
│ 触发价格  [_______] USDT     │  ← 条件单独有
│   最新 1,734.47              │
│ 委托价格  [_______] [限价▾] │  ← 带类型选择器
│   最新 1,734.47     USDT     │
│ 数量      [_______]  ETH     │
│ [═══════ slider ═══════]     │
│ ☑ 止盈/止损     [高级]       │
│ ☐ 只减仓                     │
│ 生效时间  GTC                 │
```

---

## 2. 保证金模式 & 杠杆选择器

### 2.1 芯片组 (Chips)

位于下单区最顶部，三个 chip 水平排列：

```
┌──────┬──────┬──────┐
│ 全仓 │ 20x  │  S   │
└──────┴──────┴──────┘
 24px高  24px   24px
 12px字  12px   12px
  
全仓 = 保证金模式 (全仓/逐仓)
20x  = 当前杠杆倍数
S    = 单位模式 (S=稳定币/数量)
```

```css
.mode-chip {
  height: 24px;
  padding: 0 8px;
  font-size: 12px;
  font-weight: 500;
  color: #EAECEF;
  background: #333B47;
  border: 0;
  border-radius: 4px;
  cursor: pointer;
}
.mode-chip:hover {
  background: #434B59;
}
```

### 2.2 杠杆调整弹窗 (Modal)

点击"20x" chip 弹出 Modal Dialog：

```
┌──────────────────────────────────┐
│  调整杠杆                      ✕ │  ← Modal header
├──────────────────────────────────┤
│                                  │
│  杠杆    [-] [  20  ] [+]  x    │  ← Spinbutton: decrease/input/increase
│                                  │
│  ├────●──────────────────────┤   │  ← Slider 1x-100x
│  1x   20x   40x   60x   80x  100x│  ← Tick marks at 20x intervals
│                                  │
│  • 当前杠杆倍数最高可持有头寸：   │
│    15,000,000 USDT              │  ← 根据杠杆显示最大名义价值
│  • 杠杆调整将同时影响当前仓位    │
│    和挂单的杠杆。               │
│  • 选择超过 [10x] 杠杆交易会     │
│    增加强行平仓风险... [这里]   │
│                                  │
│         [══════ 确认 ══════]     │  ← 确认按钮
└──────────────────────────────────┘
```

```css
.leverage-modal {
  /* 推测尺寸约 380×320px */
  background: #1E2026;          /* 比卡片略亮 */
  border-radius: 12px;
  padding: 24px;
}
.leverage-modal h2 {
  font-size: 16px;
  font-weight: 600;
  color: #EAECEF;
}
.leverage-slider {
  /* 自定义样式滑动条，背景轨道 #333B47 */
  /* 滑块激活部分渐变色 (推测黄绿渐变) */
  /* 刻度标记: 12px, #707A8A */
}
.leverage-spinbutton {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 20px;
  font-weight: 600;
}
.leverage-spinbutton input {
  width: 60px;
  text-align: center;
  font-size: 20px;
  font-weight: 600;
  color: #EAECEF;
  background: transparent;
  border: 1px solid #333B47;
  border-radius: 6px;
}
.leverage-info {
  font-size: 12px;
  color: #929AA5;
  line-height: 18px;
}
.leverage-info li::before {
  content: '•';
  margin-right: 6px;
  color: #707A8A;
}
.leverage-confirm-btn {
  width: 100%;
  height: 40px;
  font-size: 14px;
  font-weight: 500;
  color: #0B0E11;              /* 深色文字 */
  background: #F0B90B;         /* 币安黄色 */
  border-radius: 6px;
  border: 0;
  cursor: pointer;
}
```

**弹窗暗色背景**: Modal 背底使用 `rgba(0,0,0, 0.6)` 遮罩。

---

## 3. 止盈/止损 (TP/SL)

### 3.1 基础模式

勾选"止盈/止损"展开：

```
┌──────────────────────────────┐
│ ☑ 止盈/止损         [高级]  │  ← checkbox + 高级按钮
├──────────────────────────────┤
│ 止盈  最新  [_________] USDT │  ← TP 价格
│ 止损  最新  [_________] USDT │  ← SL 价格
└──────────────────────────────┘
```

- "最新" = 参考当前价格
- 输入框 placeholder "委托价格"
- [高级] 按钮推测展开更多选项（如触发类型：最新价/标记价/指数价）

### 3.2 触发类型 Tooltip

页面加载时出现 tooltip：
> "默认触发类型现在为最新价格，以更好地与市场走势保持一致。您可以在 **默认触发类型** 中更改此设置。"

出现在止盈/止损区域附近，带指向箭头。

```css
.tp-sl-tooltip {
  background: #2B3139;
  border-radius: 6px;
  padding: 8px 12px;
  font-size: 12px;
  color: #929AA5;
  max-width: 280px;
  box-shadow: 0 4px 12px rgba(0,0,0, 0.3);
}
.tp-sl-tooltip .link {
  color: #F0B90B;
  cursor: pointer;
}
```

---

## 4. 下单区底部计算行

下单区底部始终显示计算数据，颜色语义：绿色=做多，红色=做空。

```
│ 强平价格        -- USDT  │  ← 做多方向 (绿色小字)
│ 强平价格        -- USDT  │  ← 做空方向 (红色小字)
│ 保证金       0.00 USDT   │  ← 做多方向
│ 保证金       0.00 USDT   │  ← 做空方向
│ 可开        57.530 ETH   │  ← 做多方向可开
│ 可开        57.549 ETH   │  ← 做空方向可开
```

```css
.calc-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 2px 16px;
  font-size: 12px;
}
.calc-row.long .label { color: #2EBD85; }   /* 做多: 绿色 */
.calc-row.short .label { color: #F6465D; }  /* 做空: 红色 */
.calc-row .value {
  color: #EAECEF;
  font-variant-numeric: tabular-nums;
}
```

---

## 5. 仓位表 (Positions Table)

### 5.1 表头完整列

```
┌────┬────┬────┬────┬────┬────┬────┬────┬────┬────┬────┬──────────┐
│合约│数量│开仓│损益│标记│强平│保证│保证│盈亏│预估│一键│反手│仓位│止盈│
│    │    │价格│平价│价格│价格│金率│金  │回报│资金│平仓│交易│止盈│止损│
│    │    │    │    │    │    │    │    │    │费用│    │    │止损│    │
└────┴────┴────┴────┴────┴────┴────┴────┴────┴────┴────┴────┴────┴──┘
 12 列数据 + 4 列操作
```

### 5.2 列说明

| 列 | 字段 | 说明 |
|---|---|---|
| 合约 | symbol | ETHUSDT 永续 |
| 数量 | positionAmt | 正=多, 负=空 |
| 开仓价格 | entryPrice | 均价 |
| 损益两平价 | breakEvenPrice | 考虑手续费后的盈亏平衡价 |
| 标记价格 | markPrice | 当前 mark |
| 强平价格 | liquidationPrice | 预估强平价 |
| 保证金比率 | marginRatio | 百分比 |
| 保证金 | margin | 占用保证金 |
| 盈亏(回报率) | unrealizedProfit + ROE% | PnL |
| 预估资金费用 | estimatedFundingFee | 下次结算预估 |
| 一键平仓 | action | 市价全平按钮 |
| 反手交易 | action | 平仓反向开同量 |
| 仓位止盈止损 | action | 打开 TP/SL 设置弹窗 |
| 止盈/止损 | status | 显示已设置的 TP/SL |

### 5.3 空状态

"暂无仓位。" — 居中，14px / `#707A8A`

### 5.4 操作按钮样式

```css
.position-action-btn {
  font-size: 12px;
  color: #707A8A;
  padding: 2px 6px;
  border: 1px solid #333B47;
  border-radius: 4px;
  background: transparent;
  cursor: pointer;
  white-space: nowrap;
}
.position-action-btn:hover {
  color: #EAECEF;
  border-color: #929AA5;
}
.position-action-btn.danger {
  color: #F6465D;
  border-color: #F6465D33;
}
.position-action-btn.danger:hover {
  background: rgba(246,70,93, 0.1);
}
```

---

## 6. 仓位止盈止损弹窗 (Position TP/SL)

点击"仓位止盈止损"触发弹窗（推测结构，未实际操作但有仓位才能看到）：

```
┌──────────────────────────────────┐
│  ETHUSDT 永续  止盈止损        ✕ │
├──────────────────────────────────┤
│                                  │
│ 止盈                             │
│ ○ 最新价格  [______]  USDT      │  ← 触发类型 + 价格
│    数量  [______]  ETH          │  ← TP 数量
│                                │
│ 止损                             │
│ ○ 最新价格  [______]  USDT      │
│    数量  [______]  ETH          │
│                                │
│         [══════ 确认 ══════]    │
└──────────────────────────────────┘
```

---

## 7. 信息 Tab（图表区）

图表区切换到"信息"Tab 后，显示 4 个子 Tab：

### 7.1 交易参数

```
┌─────────────────────────────────────────┐
│ ETHUSDT 永续                             │
├─────────────────────────────────────────┤
│ 最小下单数量             0.001 ETH      │
│ 最小价格波动              0.01 USDT     │
│ 价格精度                  0.01          │
│ 限价买单价格上限比例       5%            │
│ 限价卖单价格下限比例       5%            │
│ 市价单单笔最大数量         10,000 ETH   │
│ 限价单单笔最大数量         10,000 ETH   │
│ 最大挂单数量               10,000       │
│ 最小名义价值               20 USDT      │
│ 价差保护阈值               5%            │
│ 强平清算费                 2.00%         │
│ 市价单价格上限/下限比例     10%           │
├─────────────────────────────────────────┤
│ * 条件单上限 10 单/仓位，总挂单 ≤ 10,000 │
└─────────────────────────────────────────┘
```

```css
.info-table-row {
  display: flex;
  justify-content: space-between;
  padding: 8px 16px;
  font-size: 12px;
  border-bottom: 1px solid rgba(51,59,71, 0.5);
}
.info-table-row .label { color: #707A8A; }
.info-table-row .value { color: #EAECEF; }
```

### 7.2 杠杆与保证金

杠杆阶梯表（推测显示不同杠杆对应的最大头寸和保证金率）。

### 7.3 资金费率历史

显示最近 N 次资金费率结算记录（与 API `get-funding-rate-history` 数据对应）。

### 7.4 指数信息

显示 ETHUSDT 的指数构成（多个交易所价格加权）。

---

## 8. 底部快速交易浮窗

页面底部始终悬浮的交易条：

```
┌──────────────────────────────────────────────────────────────┐
│ 买入/做多 1,734.66    数量 (ETH) [输入数量]    卖出/做空 1,734.47 │
└──────────────────────────────────────────────────────────────┘
```

- **位置**: `position: fixed; bottom: 0;` 或 `position: sticky;`
- **背景**: `#181A20` 带顶部分割线 `1px solid #333B47`
- **高度**: 约 `48-56px`
- **买入文字**: `#2EBD85`（绿色）
- **卖出文字**: `#F6465D`（红色）
- **输入框**: 较小尺寸，居中

```css
.floating-trade-bar {
  position: fixed;
  bottom: 0;
  left: 0;
  right: 0;
  height: 48px;
  background: #181A20;
  border-top: 1px solid #333B47;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  padding: 0 16px;
  z-index: 100;
}
.floating-trade-bar .side-label {
  font-size: 14px;
  font-weight: 500;
}
.floating-trade-bar .side-label.buy { color: #2EBD85; }
.floating-trade-bar .side-label.sell { color: #F6465D; }
.floating-trade-bar input {
  height: 32px;
  font-size: 14px;
  background: #2B3139;
  border: 1px solid #333B47;
  border-radius: 4px;
  color: #EAECEF;
  padding: 0 8px;
}
.floating-trade-bar .price {
  font-size: 16px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
```

---

## 9. 底部面板选项卡详情

### 9.1 6 个 Tab

| Tab | API | 内容 |
|---|---|---|
| 仓位(0) | `POST user-position` | 持仓列表 (数量在括号里) |
| 当前委托(0) | `POST open-orders` | 挂单列表 |
| 历史委托 | — | 历史订单 |
| 历史成交 | `POST filled-order` | 已成交 |
| 资金流水 | — | 资金变动记录 |
| 资产 | `POST user-balance` | 各币种余额明细 |

### 9.2 仓位表右侧操作列

```
┌──────────┬──────┬──────┬──────────┬──────────┐
│ 一键平仓  │ 反手  │ 仓位  │ 止盈/止损  │          │
│          │ 交易  │ 止盈止损│ (状态显示) │          │
└──────────┴──────┴──────┴──────────┴──────────┘
  text btn   btn     btn      status
  #707A8A    #707A8A  #707A8A   (#2EBD85=已设置)
```

---

## 10. 账户面板合约专属内容

```
┌──────────────────────────────┐
│ 账户                          │
├──────────────────────────────┤
│ 保证金比率          0.00%    │  ← 关键风险指标
│ 维持保证金      0.0000 USDT  │
│ 保证金余额   4,998.3451 USDT │  ← 所有资产合计
│ [单币保证金模式: USDT ▾]    │  ← 下拉选择 USDT/USDC/BTC...
├──────────────────────────────┤
│ USDT 钱包余额   4,998.3451   │
│ 未实现盈亏       0.0000 USDT │
│                              │
│ USDC 钱包余额   5,000.0000   │
│ 未实现盈亏       0.0000 USDC │
│                              │
│ BTC 钱包余额     0.0100      │
│ 未实现盈亏       0.0000 BTC  │
├──────────────────────────────┤
│ [资金划转]  [购买]  [充值]    │  ← 操作按钮行
└──────────────────────────────┘
```

---

## 11. 复刻合约 UI 的实现清单

按优先级：

### P0 - 核心下单流程
- [ ] 三种订单类型 Tab 切换 + 表单内容切换
- [ ] 限价单: 价格 + 数量 + BBO checkbox + GTC 下拉
- [ ] 市价单: 数量 + 滑点容差 checkbox
- [ ] 条件委托: 触发价 + 委托价类型 + 委托价 + 数量 + GTC
- [ ] 买入/做多 + 卖出/做空 双按钮
- [ ] 底部计算行: 强平×2 / 保证金×2 / 可开×2

### P1 - 保证金 & 杠杆
- [ ] 全仓/逐仓 chip 切换
- [ ] 杠杆 chip → 弹窗（spinbutton + slider 1x-100x + 持仓限制提示）
- [ ] 弹窗组件 (Modal + 暗色遮罩)

### P2 - 止盈止损
- [ ] TP/SL checkbox 展开
- [ ] 止盈价 + 止损价输入
- [ ] 高级选项（触发类型选择）
- [ ] 仓位 TP/SL 弹窗

### P3 - 仓位表
- [ ] 12 列数据表 + 虚拟滚动
- [ ] 操作按钮列（一键平仓/反手/仓位止盈止损）
- [ ] 空状态占位

### P4 - 其他合约 UI
- [ ] 信息 Tab（交易参数 / 杠杆与保证金 / 资金费率历史 / 指数信息）
- [ ] 底部浮动交易条
- [ ] 账户面板余额明细
- [ ] 隐藏其他合约 checkbox

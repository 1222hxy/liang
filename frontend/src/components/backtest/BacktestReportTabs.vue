<script setup>
import { computed, ref } from 'vue'
import BacktestTradeTable from './BacktestTradeTable.vue'
import LiquidityAuditPanel from './LiquidityAuditPanel.vue'
import { displayDirection, displayReason, displaySourceMode, displayStatus } from './backtestDisplay'
import { LIQUIDITY_AUDIT_PREVIEW } from './liquidityPreview'

const props = defineProps({
  report: { type: Object, default: null },
})

const activeTab = ref('trades')

const costAudit = computed(() => props.report?.costAudit || {})
const summary = computed(() => props.report?.summary || {})
const snapshot = computed(() => props.report?.configSnapshot || null)
const validation = computed(() => props.report?.validation || null)
const orders = computed(() => props.report?.orders || [])
const positions = computed(() => props.report?.positions || [])
const logs = computed(() => props.report?.logs || [])
const symbolRows = computed(() => Object.entries(props.report?.perSymbol || {})
  .sort(([left], [right]) => left.localeCompare(right))
  .map(([symbol, values]) => ({ symbol, ...values })))
const rawJson = computed(() => JSON.stringify(props.report || {}, null, 2))

const tabs = computed(() => [
  ...(symbolRows.value.length > 1 ? [{ id: 'symbols', label: '品种贡献' }] : []),
  { id: 'trades', label: '交易记录' },
  { id: 'orders', label: '订单明细' },
  { id: 'liquidity', label: '流动性审计 · 示例' },
  { id: 'positions', label: '持仓变化' },
  { id: 'cost', label: '成本审计' },
  ...(validation.value ? [{ id: 'validation', label: '验证' }] : []),
  { id: 'snapshot', label: '参数快照' },
  { id: 'logs', label: '回测日志' },
  { id: 'raw', label: '原始 JSON' },
])

const costCards = computed(() => [
  { label: '总手续费', value: formatNumber(costAudit.value.totalFees, 6) },
  { label: '总滑点成本', value: formatNumber(costAudit.value.totalSlippageCost, 6) },
  { label: '总交易成本', value: formatNumber(costAudit.value.totalTradingCost, 6), danger: true },
  { label: '单笔平均成本', value: formatNumber(costAudit.value.averageCostPerTrade, 6) },
  { label: '成本 / 净利润', value: formatPercent(costAudit.value.costToProfitRatio), danger: Number(costAudit.value.costToProfitRatio) > 0.3 },
  { label: '可信度评分', value: `${summary.value.reliabilityScore ?? '--'} / 100` },
])

const returnRows = computed(() => [
  { label: '扣成本前收益', value: formatPercent(costAudit.value.grossReturn) },
  { label: '扣手续费后收益', value: formatPercent(costAudit.value.afterFeesReturn) },
  { label: '扣手续费和滑点后收益', value: formatPercent(costAudit.value.afterFeesAndSlippageReturn) },
  { label: '最终净收益', value: formatPercent(costAudit.value.netReturn) },
])

const validationCards = computed(() => {
  const item = validation.value || {}
  const overfitting = item.overfitting || {}
  return [
    { label: 'PBO', value: formatPercent(overfitting.pbo), danger: Number(overfitting.pbo) > 0.35 },
    { label: 'DSR', value: formatPercent(overfitting.deflatedSharpe), danger: Number(overfitting.deflatedSharpe) < 0.65 },
    { label: 'OOS 一致性', value: formatPercent(item.walkForward?.oosConsistency), danger: Number(item.walkForward?.oosConsistency) < 0.5 },
    { label: 'OOS 衰减', value: formatPercent(item.walkForward?.oosDecay), danger: Number(item.walkForward?.oosDecay) > 0.5 },
    { label: '高原评分', value: formatNumber(item.paramSensitivity?.plateauScore, 3), danger: Number(item.paramSensitivity?.plateauScore) < 0.5 },
    { label: '试验次数', value: formatNumber(item.trials, 0) },
  ]
})

const heatmapCells = computed(() => {
  const block = validation.value?.paramSensitivity
  if (!block?.grid?.length) return []
  const values = block.grid.map((cell) => Number(cell.value)).filter(Number.isFinite)
  const min = Math.min(...values)
  const max = Math.max(...values)
  const span = max - min || 1
  return block.grid.map((cell) => {
    const value = Number(cell.value)
    const intensity = Number.isFinite(value) ? (value - min) / span : 0
    return { ...cell, intensity }
  })
})

const heatmapStyle = computed(() => {
  const shape = validation.value?.paramSensitivity?.shape || [1]
  return {
    gridTemplateColumns: `repeat(${shape[1] || shape[0] || 1}, minmax(76px, 1fr))`,
  }
})

const monteCarloRows = computed(() => {
  const methods = validation.value?.monteCarlo?.methods || {}
  const rows = []
  Object.entries(methods).forEach(([method, payload]) => {
    Object.entries(payload || {}).forEach(([metric, value]) => {
      if (metric === 'histograms' || !value || typeof value !== 'object') return
      rows.push({ method, metric, ...value })
    })
  })
  return rows
})

const costCurves = computed(() => validation.value?.costSensitivity?.curves || [])

const snapshotGroups = computed(() => {
  if (!snapshot.value) return []
  return [
    { title: '策略快照', rows: snapshotRows(snapshot.value.strategy) },
    { title: '数据快照', rows: snapshotRows(snapshot.value.dataset) },
    { title: '资金快照', rows: snapshotRows(snapshot.value.capital) },
    { title: '成本快照', rows: snapshotRows(snapshot.value.cost) },
    { title: '成交模型快照', rows: snapshotRows(snapshot.value.execution) },
    { title: '风控快照', rows: snapshotRows(snapshot.value.risk) },
  ]
})

function snapshotRows(value) {
  return Object.entries(value || {}).map(([key, item]) => ({
    key,
    value: typeof item === 'object' && item !== null ? JSON.stringify(item) : formatSnapshotValue(item),
  }))
}

function formatSnapshotValue(value) {
  if (value === true) return '是'
  if (value === false) return '否'
  if (value === null || value === undefined || value === '') return '--'
  return value
}

function formatNumber(value, digits = 2) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function formatPercent(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return `${(number * 100).toFixed(2)}%`
}

function formatTime(value) {
  if (!value) return '--'
  if (typeof value === 'string') return value.replace('T', ' ').replace('Z', '')
  return new Date(Number(value) * 1000).toISOString().replace('T', ' ').slice(0, 19)
}
</script>

<template>
  <section class="report-tabs">
    <div class="report-tabs__nav">
      <button
        v-for="tab in tabs"
        :key="tab.id"
        class="report-tabs__button"
        :class="activeTab === tab.id ? 'report-tabs__button--active' : ''"
        @click="activeTab = tab.id"
      >
        {{ tab.label }}
      </button>
    </div>

    <BacktestTradeTable v-if="activeTab === 'trades'" :trades="report?.trades || []" />

    <div v-else-if="activeTab === 'symbols'" class="report-tabs__panel">
      <div class="report-tabs__header">
        <h4>分品种贡献</h4>
        <p>账户总权益保持统一口径，以下拆分各品种的已实现收益、成本与资金费。</p>
      </div>
      <div class="report-tabs__table-wrap">
        <table>
          <thead>
            <tr>
              <th>品种</th>
              <th>已实现盈亏</th>
              <th>未实现盈亏</th>
              <th>净盈亏</th>
              <th>手续费</th>
              <th>Funding</th>
              <th>交易 / 成交</th>
              <th>收益贡献</th>
              <th>最大回撤贡献</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in symbolRows" :key="item.symbol">
              <td class="font-mono"><strong>{{ item.symbol }}</strong></td>
              <td class="font-mono">{{ formatNumber(item.realizedPnl, 6) }}</td>
              <td class="font-mono">{{ formatNumber(item.unrealizedPnl, 6) }}</td>
              <td class="font-mono">{{ formatNumber(item.netPnl, 6) }}</td>
              <td class="font-mono">{{ formatNumber(item.fees, 6) }}</td>
              <td class="font-mono">{{ formatNumber(item.funding, 6) }}</td>
              <td class="font-mono">{{ item.tradeCount }} / {{ item.fillCount }}</td>
              <td class="font-mono">{{ formatPercent(item.returnContribution) }}</td>
              <td class="font-mono">{{ formatPercent(item.maxDrawdownContribution) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <LiquidityAuditPanel
      v-else-if="activeTab === 'liquidity'"
      :audit="LIQUIDITY_AUDIT_PREVIEW"
      preview
    />

    <div v-else-if="activeTab === 'orders'" class="report-tabs__panel">
      <div class="report-tabs__header">
        <h4>订单明细</h4>
        <p>记录策略发出订单到实际成交的价格、成本和状态。</p>
      </div>
      <div class="report-tabs__table-wrap">
        <table>
          <thead>
            <tr>
              <th>订单 ID</th>
              <th>品种</th>
              <th>时间</th>
              <th>方向</th>
              <th>状态</th>
              <th>信号价</th>
              <th>实际成交价</th>
              <th>数量</th>
              <th>手续费</th>
              <th>滑点</th>
              <th>成交模型</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="order in orders" :key="order.orderId">
              <td class="font-mono">{{ order.orderId }}</td>
              <td class="font-mono">{{ order.symbol || '--' }}</td>
              <td>{{ formatTime(order.filledTime || order.createdTime) }}</td>
              <td>{{ displayDirection(String(order.side || '').toUpperCase()) }}</td>
              <td>{{ displayStatus(String(order.status || '').toUpperCase()) }}</td>
              <td class="font-mono">{{ formatNumber(order.signalPrice, 2) }}</td>
              <td class="font-mono">{{ formatNumber(order.actualFillPrice, 2) }}</td>
              <td class="font-mono">{{ formatNumber(order.quantity, 6) }}</td>
              <td class="font-mono">{{ formatNumber(order.fee, 6) }}</td>
              <td class="font-mono">{{ formatNumber(order.slippageCost, 6) }}</td>
              <td>{{ order.executionModel || '--' }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="!orders.length" class="report-tabs__empty">暂无订单明细。</div>
    </div>

    <div v-else-if="activeTab === 'positions'" class="report-tabs__panel">
      <div class="report-tabs__header">
        <h4>持仓变化</h4>
        <p>跟踪现金、持仓市值、总权益和浮动盈亏变化。</p>
      </div>
      <div class="report-tabs__table-wrap">
        <table>
          <thead>
            <tr>
              <th>时间</th>
              <th>现金余额</th>
              <th>资产数量</th>
              <th>持仓市值</th>
              <th>总权益</th>
              <th>仓位比例</th>
              <th>浮动盈亏</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in positions.slice(-80)" :key="item.time">
              <td>{{ formatTime(item.time) }}</td>
              <td class="font-mono">{{ formatNumber(item.cashBalance, 2) }}</td>
              <td class="font-mono">{{ formatNumber(item.assetQuantity, 8) }}</td>
              <td class="font-mono">{{ formatNumber(item.positionValue, 2) }}</td>
              <td class="font-mono">{{ formatNumber(item.totalEquity, 2) }}</td>
              <td class="font-mono">{{ formatPercent(item.exposurePercent) }}</td>
              <td class="font-mono">{{ formatNumber(item.unrealizedPnl, 2) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <div v-else-if="activeTab === 'cost'" class="report-tabs__panel">
      <div class="report-tabs__header">
        <h4>成本审计</h4>
        <p>拆开手续费、滑点和扣成本前后收益，判断策略是否真的扛得住交易成本。</p>
      </div>
      <div v-if="costAudit.warnings?.length" class="report-tabs__warnings">
        <div v-for="warning in costAudit.warnings" :key="warning">{{ warning }}</div>
      </div>
      <div class="report-tabs__cards">
        <article v-for="item in costCards" :key="item.label" class="report-tabs__card" :class="item.danger ? 'report-tabs__card--danger' : ''">
          <span>{{ item.label }}</span>
          <strong>{{ item.value }}</strong>
        </article>
      </div>
      <div class="report-tabs__split">
        <div class="report-tabs__mini">
          <h5>成本前后收益</h5>
          <div v-for="row in returnRows" :key="row.label" class="report-tabs__kv">
            <span>{{ row.label }}</span>
            <strong>{{ row.value }}</strong>
          </div>
        </div>
        <div class="report-tabs__mini">
          <h5>数据源与可信度</h5>
          <div class="report-tabs__kv">
            <span>数据模式</span>
            <strong>{{ displaySourceMode(report?.source?.mode) }}</strong>
          </div>
          <div class="report-tabs__kv">
            <span>参数快照</span>
            <strong>{{ snapshot?.locked ? 'Snapshot Locked' : '未锁定' }}</strong>
          </div>
        </div>
      </div>
    </div>

    <div v-else-if="activeTab === 'validation'" class="report-tabs__panel">
      <div class="report-tabs__header">
        <h4>验证评分</h4>
        <p>样本外折、成本扰动、蒙特卡洛分布和过拟合校正汇总。</p>
      </div>
      <div class="report-tabs__cards">
        <article v-for="item in validationCards" :key="item.label" class="report-tabs__card" :class="item.danger ? 'report-tabs__card--danger' : ''">
          <span>{{ item.label }}</span>
          <strong>{{ item.value }}</strong>
        </article>
      </div>

      <div class="report-tabs__split">
        <div class="report-tabs__mini">
          <h5>Walk-forward OOS</h5>
          <div v-for="fold in validation?.walkForward?.folds || []" :key="fold.foldIndex" class="report-tabs__kv">
            <span>Fold {{ fold.foldIndex + 1 }}</span>
            <strong>
              IS {{ formatNumber(fold.is?.sharpeRatio, 3) }}
              / OOS {{ formatNumber(fold.oos?.sharpeRatio, 3) }}
            </strong>
          </div>
        </div>
        <div class="report-tabs__mini">
          <h5>过拟合校正</h5>
          <div class="report-tabs__kv">
            <span>入选参数</span>
            <strong>{{ JSON.stringify(validation?.overfitting?.selectedParams || {}) }}</strong>
          </div>
          <div class="report-tabs__kv">
            <span>最小记录长度</span>
            <strong>{{ formatNumber(validation?.overfitting?.minTRL, 2) }}</strong>
          </div>
          <div class="report-tabs__kv">
            <span>验证方法</span>
            <strong>{{ validation?.method || '--' }}</strong>
          </div>
        </div>
      </div>

      <div class="report-tabs__mini">
        <h5>参数热图 · {{ validation?.paramSensitivity?.axes?.join(' × ') || '--' }}</h5>
        <div class="report-tabs__heatmap" :style="heatmapStyle">
          <div
            v-for="cell in heatmapCells"
            :key="JSON.stringify(cell.coords)"
            class="report-tabs__heat-cell"
            :style="{ background: `rgba(5, 150, 105, ${0.12 + cell.intensity * 0.68})` }"
          >
            <span>{{ JSON.stringify(cell.params) }}</span>
            <strong>{{ formatNumber(cell.value, 3) }}</strong>
          </div>
        </div>
      </div>

      <div class="report-tabs__split">
        <div class="report-tabs__mini">
          <h5>成本敏感性</h5>
          <div v-for="curve in costCurves" :key="curve.axis" class="report-tabs__curve">
            <span>{{ curve.axis }}</span>
            <strong>{{ curve.x.join(' / ') }}</strong>
            <small>Sharpe: {{ curve.sharpe.map((value) => formatNumber(value, 2)).join(' / ') }}</small>
          </div>
        </div>
        <div class="report-tabs__mini">
          <h5>蒙特卡洛分布</h5>
          <div v-for="row in monteCarloRows" :key="`${row.method}-${row.metric}`" class="report-tabs__kv">
            <span>{{ row.method }} · {{ row.metric }}</span>
            <strong>{{ formatNumber(row.p05, 3) }} / {{ formatNumber(row.p50, 3) }} / {{ formatNumber(row.p95, 3) }}</strong>
          </div>
        </div>
      </div>
    </div>

    <div v-else-if="activeTab === 'snapshot'" class="report-tabs__panel">
      <div class="report-tabs__header">
        <h4>参数快照</h4>
        <p>Snapshot Locked：该回测结果已经绑定到固定参数快照，后续配置变化不会影响该报告。</p>
      </div>
      <div class="report-tabs__snapshot-lock">{{ snapshot?.id || '未生成快照' }}</div>
      <div class="report-tabs__snapshot-grid">
        <article v-for="group in snapshotGroups" :key="group.title" class="report-tabs__mini">
          <h5>{{ group.title }}</h5>
          <div v-for="row in group.rows" :key="row.key" class="report-tabs__kv">
            <span>{{ row.key }}</span>
            <strong>{{ row.value }}</strong>
          </div>
        </article>
      </div>
    </div>

    <div v-else-if="activeTab === 'logs'" class="report-tabs__panel">
      <div class="report-tabs__header">
        <h4>回测日志</h4>
        <p>保留本次回测的数据加载、参数锁定、成本模型和完成摘要。</p>
      </div>
      <div class="report-tabs__logs">
        <div v-for="item in logs" :key="item.id" class="report-tabs__log" :class="`report-tabs__log--${item.level}`">
          <span>{{ formatTime(item.time) }}</span>
          <strong>{{ item.level }}</strong>
          <p>{{ item.message }}</p>
        </div>
      </div>
    </div>

    <div v-else class="report-tabs__panel">
      <div class="report-tabs__header">
        <h4>原始 JSON</h4>
        <p>用于审计报告结构、参数快照和导出内容。</p>
      </div>
      <pre class="report-tabs__raw">{{ rawJson }}</pre>
    </div>
  </section>
</template>

<style scoped>
.report-tabs {
  display: grid;
  gap: 10px;
}

.report-tabs__nav {
  display: flex;
  flex-wrap: wrap;
  gap: 0;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-subtle, #f8fafc);
  padding: 0;
}

.report-tabs__button {
  height: 38px;
  border: 0;
  border-right: 1px solid var(--bt-line-soft, #e2e8f0);
  background: transparent;
  padding: 0 13px;
  color: var(--bt-text, #334155);
  font-size: 12px;
  font-weight: 600;
}

.report-tabs__button--active {
  box-shadow: inset 0 -2px 0 var(--bt-green-solid, #059669);
  background: #ffffff;
  color: var(--bt-green, #047857);
}

.report-tabs__panel {
  display: grid;
  gap: 10px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 12px;
}

.report-tabs__header h4,
.report-tabs__mini h5 {
  margin: 0;
  color: var(--bt-ink, #0f172a);
  font-size: 14px;
}

.report-tabs__header p {
  margin: 4px 0 0;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
  line-height: 1.6;
}

.report-tabs__cards,
.report-tabs__snapshot-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.report-tabs__card,
.report-tabs__mini {
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 10px;
}

.report-tabs__card span {
  display: block;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
  font-weight: 700;
}

.report-tabs__card strong {
  display: block;
  margin-top: 6px;
  color: var(--bt-ink, #0f172a);
  font-family: BinanceNova, Arial, sans-serif;
  font-variant-numeric: tabular-nums;
  font-size: 18px;
}

.report-tabs__card--danger strong {
  color: var(--bt-red, #be123c);
}

.report-tabs__warnings {
  display: grid;
  gap: 8px;
}

.report-tabs__warnings div {
  border: 1px solid #fcd34d;
  background: var(--bt-amber-soft, #fffbeb);
  padding: 10px 12px;
  color: var(--bt-amber, #92400e);
  font-size: 12px;
  font-weight: 700;
}

.report-tabs__heatmap {
  display: grid;
  gap: 6px;
  margin-top: 10px;
}

.report-tabs__heat-cell {
  min-height: 76px;
  border: 1px solid rgba(4, 120, 87, 0.22);
  padding: 8px;
  color: var(--bt-ink, #0f172a);
}

.report-tabs__heat-cell span,
.report-tabs__curve span,
.report-tabs__curve small {
  display: block;
  overflow-wrap: anywhere;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.report-tabs__heat-cell strong,
.report-tabs__curve strong {
  display: block;
  margin-top: 6px;
  color: var(--bt-ink, #0f172a);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 15px;
}

.report-tabs__curve {
  border-top: 1px solid var(--bt-line-soft, #e2e8f0);
  margin-top: 8px;
  padding-top: 8px;
}

.report-tabs__split {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 8px;
}

.report-tabs__kv {
  display: grid;
  grid-template-columns: minmax(110px, 0.42fr) minmax(0, 1fr);
  gap: 10px;
  border-top: 1px solid var(--bt-line-soft, #e2e8f0);
  padding-top: 7px;
  margin-top: 7px;
  font-size: 12px;
}

.report-tabs__kv span {
  color: var(--bt-muted, #64748b);
}

.report-tabs__kv strong {
  min-width: 0;
  overflow-wrap: anywhere;
  color: var(--bt-ink, #0f172a);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-weight: 700;
}

.report-tabs__snapshot-lock {
  border: 1px solid var(--bt-green-solid, #059669);
  background: var(--bt-green-soft, #ecfdf5);
  padding: 10px 12px;
  color: var(--bt-green, #047857);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 12px;
  font-weight: 700;
}

.report-tabs__table-wrap {
  overflow-x: auto;
}

.report-tabs table {
  width: 100%;
  min-width: 980px;
  border-collapse: collapse;
}

.report-tabs th,
.report-tabs td {
  border-bottom: 1px solid var(--bt-line-soft, #e2e8f0);
  padding: 8px;
  text-align: left;
  color: var(--bt-text, #334155);
  font-size: 12px;
}

.report-tabs th {
  background: var(--bt-subtle, #f8fafc);
  color: var(--bt-muted, #64748b);
  font-weight: 700;
}

.report-tabs__empty {
  border: 1px dashed var(--bt-line, #d7e3dc);
  padding: 14px;
  color: var(--bt-muted, #64748b);
  font-size: 12px;
}

.report-tabs__logs {
  display: grid;
  gap: 6px;
}

.report-tabs__log {
  display: grid;
  grid-template-columns: 170px 80px minmax(0, 1fr);
  gap: 10px;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 8px 10px;
  font-size: 12px;
}

.report-tabs__log span,
.report-tabs__log strong {
  color: var(--bt-muted, #64748b);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.report-tabs__log p {
  margin: 0;
  color: var(--bt-text, #334155);
}

.report-tabs__log--warning {
  border-color: #fcd34d;
}

.report-tabs__log--error {
  border-color: #fecdd3;
}

.report-tabs__raw {
  max-height: 520px;
  overflow: auto;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: #0f172a;
  padding: 12px;
  color: #e2e8f0;
  font-size: 12px;
  line-height: 1.6;
}

@media (max-width: 1080px) {
  .report-tabs__cards,
  .report-tabs__snapshot-grid,
  .report-tabs__split {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 720px) {
  .report-tabs__log,
  .report-tabs__kv {
    grid-template-columns: 1fr;
  }
}
</style>

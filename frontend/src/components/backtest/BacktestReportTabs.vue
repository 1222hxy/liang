<script setup>
import { computed, ref } from 'vue'
import BacktestTradeTable from './BacktestTradeTable.vue'
import { displayDirection, displayReason, displaySourceMode, displayStatus } from './backtestDisplay'

const props = defineProps({
  report: { type: Object, default: null },
})

const activeTab = ref('trades')

const tabs = [
  { id: 'trades', label: '交易记录' },
  { id: 'orders', label: '订单明细' },
  { id: 'positions', label: '持仓变化' },
  { id: 'cost', label: '成本审计' },
  { id: 'snapshot', label: '参数快照' },
  { id: 'logs', label: '回测日志' },
  { id: 'raw', label: '原始 JSON' },
]

const costAudit = computed(() => props.report?.costAudit || {})
const summary = computed(() => props.report?.summary || {})
const snapshot = computed(() => props.report?.configSnapshot || null)
const orders = computed(() => props.report?.orders || [])
const positions = computed(() => props.report?.positions || [])
const logs = computed(() => props.report?.logs || [])
const rawJson = computed(() => JSON.stringify(props.report || {}, null, 2))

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

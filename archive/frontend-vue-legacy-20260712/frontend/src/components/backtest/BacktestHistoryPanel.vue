<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { Copy, Download, Eye, GitCompare, RotateCcw, Trash2, X } from '@lucide/vue'
import { displayParameterLabel, displaySourceMode, displayStrategyName } from './backtestDisplay'

const props = defineProps({
  runs: { type: Array, default: () => [] },
  selectedPath: { type: String, default: '' },
  loading: { type: Boolean, default: false },
})

const emit = defineEmits(['select', 'delete', 'rerun', 'export-json', 'export-csv'])

const filters = reactive({
  strategyId: 'all',
  symbol: 'all',
  interval: 'all',
  status: 'all',
  startDate: '',
  endDate: '',
  minReturn: '',
  maxDrawdown: '',
})

const selectedPaths = ref([])
const showCompare = ref(false)

const strategyOptions = computed(() => uniqueOptions(props.runs, 'strategyId', (run) =>
  displayStrategyName({ id: run.strategyId, name: run.strategyName }),
))
const symbolOptions = computed(() => uniqueOptions(props.runs, 'symbol'))
const intervalOptions = computed(() => uniqueOptions(props.runs, 'interval'))

const filteredRuns = computed(() =>
  props.runs.filter((run) => {
    if (filters.strategyId !== 'all' && run.strategyId !== filters.strategyId) return false
    if (filters.symbol !== 'all' && run.symbol !== filters.symbol) return false
    if (filters.interval !== 'all' && run.interval !== filters.interval) return false
    if (filters.status !== 'all' && runStatus(run) !== filters.status) return false
    if (filters.startDate && rangeEndDate(run) < filters.startDate) return false
    if (filters.endDate && rangeStartDate(run) > filters.endDate) return false
    if (filters.minReturn !== '' && asNumber(run.totalReturn) < Number(filters.minReturn) / 100) return false
    if (filters.maxDrawdown !== '' && asNumber(run.maxDrawdown) > Number(filters.maxDrawdown) / 100) return false
    return true
  }),
)

const compareRuns = computed(() =>
  selectedPaths.value
    .map((path) => props.runs.find((run) => run.path === path))
    .filter(Boolean),
)

const selectedSet = computed(() => new Set(selectedPaths.value))

const allVisibleSelected = computed(() =>
  filteredRuns.value.length > 0 && filteredRuns.value.every((run) => selectedSet.value.has(run.path)),
)

const aggregate = computed(() => {
  const rows = filteredRuns.value
  if (!rows.length) {
    return { count: 0, avgReturn: null, bestReturn: null, worstDrawdown: null, totalFees: 0, totalSlippage: 0 }
  }
  return {
    count: rows.length,
    avgReturn: average(rows.map((run) => run.totalReturn)),
    bestReturn: Math.max(...rows.map((run) => asNumber(run.totalReturn))),
    worstDrawdown: Math.max(...rows.map((run) => asNumber(run.maxDrawdown))),
    totalFees: sum(rows.map((run) => run.totalFees)),
    totalSlippage: sum(rows.map((run) => run.totalSlippage)),
  }
})

watch(
  () => props.runs,
  () => {
    const valid = new Set(props.runs.map((run) => run.path))
    selectedPaths.value = selectedPaths.value.filter((path) => valid.has(path))
  },
)

function uniqueOptions(rows, key, labelGetter = (run) => run[key]) {
  const map = new Map()
  for (const run of rows) {
    const value = run[key]
    if (!value || map.has(value)) continue
    map.set(value, labelGetter(run))
  }
  return [...map.entries()].map(([value, label]) => ({ value, label }))
}

function toggleVisible(checked) {
  if (!checked) {
    const visible = new Set(filteredRuns.value.map((run) => run.path))
    selectedPaths.value = selectedPaths.value.filter((path) => !visible.has(path))
    return
  }
  selectedPaths.value = [...new Set([...selectedPaths.value, ...filteredRuns.value.map((run) => run.path)])]
}

function toggleRun(run, checked) {
  selectedPaths.value = checked
    ? [...new Set([...selectedPaths.value, run.path])]
    : selectedPaths.value.filter((path) => path !== run.path)
}

function clearFilters() {
  filters.strategyId = 'all'
  filters.symbol = 'all'
  filters.interval = 'all'
  filters.status = 'all'
  filters.startDate = ''
  filters.endDate = ''
  filters.minReturn = ''
  filters.maxDrawdown = ''
}

function runStatus(run) {
  if (asNumber(run.totalReturn) > 0 && asNumber(run.maxDrawdown) <= 0.15) return 'stable'
  if (asNumber(run.totalReturn) <= 0) return 'loss'
  if (asNumber(run.maxDrawdown) > 0.2) return 'drawdown'
  if (asNumber(run.totalTradingCost) > 0 && asNumber(run.totalTradingCost) / Math.max(Math.abs(asNumber(run.finalCapital) - asNumber(run.initialCapital)), 1) > 0.3) return 'cost-risk'
  return 'review'
}

function statusLabel(run) {
  const labels = {
    stable: '可复核',
    loss: '亏损',
    drawdown: '回撤偏高',
    'cost-risk': '成本偏高',
    review: '待复核',
  }
  return labels[runStatus(run)]
}

function rangeStartDate(run) {
  return formatDateInput(run.timeRange?.start)
}

function rangeEndDate(run) {
  return formatDateInput(run.timeRange?.end)
}

function formatRange(range) {
  if (!range) return '--'
  return `${formatDateTime(range.start, true)} 至 ${formatDateTime(range.end, true)}`
}

function formatDateInput(value) {
  if (!value) return ''
  return new Date(Number(value) * 1000).toISOString().slice(0, 10)
}

function formatDateTime(value, dateOnly = false) {
  if (!value) return '--'
  const text = new Date(Number(value) * 1000).toISOString().replace('T', ' ').replace('Z', '')
  return dateOnly ? text.slice(0, 10) : text.slice(0, 16)
}

function formatModified(run) {
  return run.createdAt || formatDateTime(run.modified)
}

function formatPercent(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return `${(number * 100).toFixed(2)}%`
}

function formatNumber(value, digits = 2) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString('zh-CN', { maximumFractionDigits: digits, minimumFractionDigits: digits })
}

function asNumber(value) {
  const number = Number(value)
  return Number.isFinite(number) ? number : 0
}

function sum(values) {
  return values.reduce((total, value) => total + asNumber(value), 0)
}

function average(values) {
  if (!values.length) return null
  return sum(values) / values.length
}
</script>

<template>
  <section class="history-panel">
    <div class="history-panel__head">
      <div>
        <h3>历史回测管理</h3>
        <p>按策略、标的、周期、收益、回撤和成本筛选历史报告；选中多条后可横向对比。</p>
      </div>
      <div class="history-panel__actions">
        <button class="history-panel__button" :disabled="selectedPaths.length < 2" @click="showCompare = true">
          <GitCompare class="h-4 w-4" />
          对比 {{ selectedPaths.length }}
        </button>
        <button class="history-panel__button" @click="clearFilters">
          <X class="h-4 w-4" />
          清空筛选
        </button>
      </div>
    </div>

    <div class="history-panel__filters" aria-label="历史回测筛选">
      <label>
        <span>策略</span>
        <select v-model="filters.strategyId">
          <option value="all">全部策略</option>
          <option v-for="item in strategyOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
        </select>
      </label>
      <label>
        <span>交易对</span>
        <select v-model="filters.symbol">
          <option value="all">全部交易对</option>
          <option v-for="item in symbolOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
        </select>
      </label>
      <label>
        <span>周期</span>
        <select v-model="filters.interval">
          <option value="all">全部周期</option>
          <option v-for="item in intervalOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
        </select>
      </label>
      <label>
        <span>状态</span>
        <select v-model="filters.status">
          <option value="all">全部状态</option>
          <option value="stable">可复核</option>
          <option value="loss">亏损</option>
          <option value="drawdown">回撤偏高</option>
          <option value="cost-risk">成本偏高</option>
          <option value="review">待复核</option>
        </select>
      </label>
      <label>
        <span>开始不晚于</span>
        <input v-model="filters.endDate" type="date" />
      </label>
      <label>
        <span>结束不早于</span>
        <input v-model="filters.startDate" type="date" />
      </label>
      <label>
        <span>最低收益 %</span>
        <input v-model="filters.minReturn" type="number" step="0.1" placeholder="例如 2" />
      </label>
      <label>
        <span>最大回撤 %</span>
        <input v-model="filters.maxDrawdown" type="number" step="0.1" placeholder="例如 12" />
      </label>
    </div>

    <div class="history-panel__summary">
      <div><span>报告数</span><strong>{{ aggregate.count }}</strong></div>
      <div><span>平均收益</span><strong>{{ formatPercent(aggregate.avgReturn) }}</strong></div>
      <div><span>最佳收益</span><strong>{{ formatPercent(aggregate.bestReturn) }}</strong></div>
      <div><span>最深回撤</span><strong>{{ formatPercent(aggregate.worstDrawdown) }}</strong></div>
      <div><span>手续费合计</span><strong>{{ formatNumber(aggregate.totalFees, 6) }}</strong></div>
      <div><span>滑点合计</span><strong>{{ formatNumber(aggregate.totalSlippage, 6) }}</strong></div>
    </div>

    <div class="history-panel__table-wrap">
      <table class="history-panel__table">
        <thead>
          <tr>
            <th class="history-panel__select">
              <input type="checkbox" :checked="allVisibleSelected" @change="toggleVisible($event.target.checked)" />
            </th>
            <th>名称</th>
            <th>策略</th>
            <th>交易对</th>
            <th>周期</th>
            <th>时间范围</th>
            <th>收益</th>
            <th>回撤</th>
            <th>Sharpe</th>
            <th>胜率</th>
            <th>交易数</th>
            <th>手续费</th>
            <th>滑点</th>
            <th>可信度</th>
            <th>创建时间</th>
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="run in filteredRuns"
            :key="run.path"
            :class="selectedPath === run.path ? 'history-panel__row--active' : ''"
          >
            <td class="history-panel__select">
              <input
                type="checkbox"
                :checked="selectedSet.has(run.path)"
                @change="toggleRun(run, $event.target.checked)"
              />
            </td>
            <td>
              <button class="history-panel__link" @click="emit('select', run)">{{ run.name }}</button>
              <small>{{ displaySourceMode(run.mode) }}</small>
            </td>
            <td>
              <strong>{{ displayStrategyName({ id: run.strategyId, name: run.strategyName }) }}</strong>
              <small>{{ displayParameterLabel(run.parameterLabel) }}</small>
            </td>
            <td>{{ run.symbol }}</td>
            <td>{{ run.interval }}</td>
            <td>{{ formatRange(run.timeRange) }}</td>
            <td :class="asNumber(run.totalReturn) >= 0 ? 'is-positive' : 'is-negative'">{{ formatPercent(run.totalReturn) }}</td>
            <td class="is-risk">{{ formatPercent(run.maxDrawdown) }}</td>
            <td>{{ formatNumber(run.sharpeRatio, 2) }}</td>
            <td>{{ formatPercent(run.winRate) }}</td>
            <td>{{ run.tradeCount ?? '--' }}</td>
            <td>{{ formatNumber(run.totalFees, 6) }}</td>
            <td>{{ formatNumber(run.totalSlippage, 6) }}</td>
            <td>
              <span class="history-panel__status">{{ statusLabel(run) }}</span>
              <small>{{ run.reliabilityScore ?? '--' }} / 100</small>
            </td>
            <td>{{ formatModified(run) }}</td>
            <td>
              <div class="history-panel__row-actions">
                <button title="查看报告" @click="emit('select', run)"><Eye class="h-4 w-4" /></button>
                <button title="复制配置再跑" @click="emit('rerun', run)"><Copy class="h-4 w-4" /></button>
                <button title="导出报告 JSON" @click="emit('export-json', run)"><Download class="h-4 w-4" /></button>
                <button title="导出交易 CSV" @click="emit('export-csv', run)"><RotateCcw class="h-4 w-4" /></button>
                <button title="删除记录" class="history-panel__danger" @click="emit('delete', run)"><Trash2 class="h-4 w-4" /></button>
              </div>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-if="!filteredRuns.length" class="history-panel__empty">
        {{ loading ? '正在加载历史回测...' : '没有符合筛选条件的历史回测。' }}
      </div>
    </div>

    <div v-if="showCompare" class="history-panel__compare">
      <div class="history-panel__compare-head">
        <div>
          <h4>多报告对比</h4>
          <p>横向检查同一策略或不同策略的收益、回撤、成本和可信度。</p>
        </div>
        <button class="history-panel__button" @click="showCompare = false">
          <X class="h-4 w-4" />
          关闭
        </button>
      </div>
      <div class="history-panel__table-wrap">
        <table class="history-panel__table history-panel__table--compare">
          <thead>
            <tr>
              <th>报告</th>
              <th>策略</th>
              <th>交易对</th>
              <th>收益</th>
              <th>回撤</th>
              <th>Sharpe</th>
              <th>胜率</th>
              <th>交易数</th>
              <th>总成本</th>
              <th>可信度</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="run in compareRuns" :key="run.path">
              <td>{{ run.name }}</td>
              <td>{{ displayStrategyName({ id: run.strategyId, name: run.strategyName }) }}</td>
              <td>{{ run.symbol }} / {{ run.interval }}</td>
              <td>{{ formatPercent(run.totalReturn) }}</td>
              <td>{{ formatPercent(run.maxDrawdown) }}</td>
              <td>{{ formatNumber(run.sharpeRatio, 2) }}</td>
              <td>{{ formatPercent(run.winRate) }}</td>
              <td>{{ run.tradeCount ?? '--' }}</td>
              <td>{{ formatNumber(run.totalTradingCost, 6) }}</td>
              <td>{{ run.reliabilityScore ?? '--' }} / 100</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </section>
</template>

<style scoped>
.history-panel {
  display: grid;
  gap: 14px;
}

.history-panel__head,
.history-panel__compare-head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
}

.history-panel h3,
.history-panel h4 {
  margin: 0;
  color: var(--bt-ink, #0f172a);
  font-size: 18px;
}

.history-panel p {
  margin: 6px 0 0;
  color: var(--bt-muted, #64748b);
  font-size: 13px;
  line-height: 1.5;
}

.history-panel__actions,
.history-panel__row-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: flex-end;
}

.history-panel__button,
.history-panel__row-actions button {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: #ffffff;
  color: var(--bt-text, #334155);
  min-height: 34px;
  padding: 8px 10px;
  font-size: 12px;
  font-weight: 700;
}

.history-panel__button:disabled {
  opacity: 0.5;
}

.history-panel__row-actions button {
  width: 34px;
  padding: 0;
}

.history-panel__danger {
  color: var(--bt-red, #be123c) !important;
}

.history-panel__filters {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 12px;
}

.history-panel__filters label {
  display: grid;
  gap: 6px;
}

.history-panel__filters span {
  color: var(--bt-muted, #64748b);
  font-size: 11px;
  font-weight: 700;
}

.history-panel__filters select,
.history-panel__filters input {
  min-height: 36px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: #ffffff;
  color: var(--bt-ink, #0f172a);
  padding: 7px 9px;
  font-size: 12px;
}

.history-panel__summary {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 10px;
}

.history-panel__summary div {
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: #ffffff;
  padding: 10px;
}

.history-panel__summary span,
.history-panel__table small {
  display: block;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
}

.history-panel__summary strong {
  display: block;
  margin-top: 6px;
  color: var(--bt-ink, #0f172a);
  font-size: 15px;
}

.history-panel__table-wrap {
  overflow-x: auto;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
}

.history-panel__table {
  width: 100%;
  min-width: 1900px;
  border-collapse: collapse;
  background: #ffffff;
  color: var(--bt-text, #334155);
  font-size: 12px;
}

.history-panel__table th,
.history-panel__table td {
  border-bottom: 1px solid var(--bt-line-soft, #e2e8f0);
  padding: 10px;
  text-align: left;
  vertical-align: middle;
  white-space: nowrap;
}

.history-panel__table th {
  position: sticky;
  top: 0;
  background: var(--bt-subtle, #f8fafc);
  color: var(--bt-muted, #64748b);
  font-size: 11px;
  font-weight: 800;
  white-space: nowrap;
  z-index: 1;
}

.history-panel__table th:nth-child(2),
.history-panel__table td:nth-child(2) {
  width: 300px;
  min-width: 300px;
  white-space: normal;
}

.history-panel__table th:last-child,
.history-panel__table td:last-child {
  position: sticky;
  right: 0;
  width: 230px;
  min-width: 230px;
  background: #ffffff;
  box-shadow: -8px 0 14px rgba(15, 23, 42, 0.06);
}

.history-panel__table th:last-child {
  background: var(--bt-subtle, #f8fafc);
}

.history-panel__row--active td:last-child {
  background: var(--bt-green-soft, #ecfdf5);
}

.history-panel__row--active td {
  background: var(--bt-green-soft, #ecfdf5);
}

.history-panel__select {
  width: 38px;
  text-align: center !important;
}

.history-panel__link {
  border: 0;
  background: transparent;
  padding: 0;
  color: var(--bt-green, #047857);
  font-size: 12px;
  font-weight: 800;
  text-align: left;
}

.history-panel__status {
  display: inline-flex;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-soft, #f5faf7);
  padding: 3px 7px;
  color: var(--bt-green, #047857);
  font-size: 11px;
  font-weight: 800;
}

.history-panel__empty {
  padding: 18px;
  color: var(--bt-muted, #64748b);
  font-size: 13px;
}

.history-panel__compare {
  display: grid;
  gap: 12px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: #ffffff;
  padding: 14px;
}

.history-panel__table--compare {
  min-width: 980px;
}

.is-positive {
  color: var(--bt-green, #047857);
  font-weight: 800;
}

.is-negative,
.is-risk {
  color: var(--bt-red, #be123c);
  font-weight: 800;
}

@media (max-width: 1100px) {
  .history-panel__filters,
  .history-panel__summary {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 760px) {
  .history-panel__head,
  .history-panel__compare-head {
    display: grid;
  }

  .history-panel__filters,
  .history-panel__summary {
    grid-template-columns: 1fr;
  }
}
</style>

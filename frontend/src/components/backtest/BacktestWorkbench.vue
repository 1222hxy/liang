<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { AlertTriangle, BarChart3, CandlestickChart, Database, Download, RefreshCw } from '@lucide/vue'
import { apiDownload, apiGet, apiPost } from '../../api'
import BacktestControlBar from './BacktestControlBar.vue'
import BacktestDatasetPanel from './BacktestDatasetPanel.vue'
import BacktestKpiGrid from './BacktestKpiGrid.vue'
import BacktestPnlHistogram from './BacktestPnlHistogram.vue'
import BacktestRunList from './BacktestRunList.vue'
import BacktestTimeSeriesChart from './BacktestTimeSeriesChart.vue'
import BacktestTradeTable from './BacktestTradeTable.vue'
import {
  displayParameterLabel,
  displaySourceMode,
  displayStrategyDescription,
  displayStrategyName,
} from './backtestDisplay'

const form = reactive({
  symbol: 'BTCUSDT',
  interval: '1h',
  startDate: '2026-06-20',
  endDate: '2026-06-27',
  initialCapital: 10000,
  useBinanceData: true,
  strategyId: 'all',
  parameterSetId: 'all',
  dataPath: '',
  hftStrategy: 'aggressive-replay',
  tickSize: 0.01,
  lotSize: 0.00001,
  makerFee: 0.001,
  takerFee: 0.001,
  orderQty: 0.0001,
  intervalNs: 1000000000,
  maxSteps: 1000,
})

const loading = reactive({
  runs: false,
  report: false,
  prepare: false,
  generate: false,
  hft: false,
})
const error = ref('')
const dataStatus = ref('')
const runs = ref([])
const datasets = ref([])
const datasetInventory = ref({ hftDatasets: [], rawFeeds: [], binanceKlines: [] })
const report = ref(null)
const selectedRunPath = ref('')

onMounted(async () => {
  await Promise.all([loadRuns(), loadDatasets()])
})

const strategyOptions = computed(() =>
  [...new Map(runs.value.map((item) => [item.strategyId, item.strategyName])).entries()].map(([value, label]) => ({
    value,
    label: displayStrategyName({ id: value, name: label }),
  })),
)

const parameterSetOptions = computed(() =>
  [...new Map(runs.value.map((item) => [item.parameterSetId, item.parameterLabel])).entries()].map(([value, label]) => ({
    value,
    label: displayParameterLabel(label || value),
  })),
)

const filteredRuns = computed(() =>
  runs.value.filter((item) => {
    if (form.strategyId !== 'all' && item.strategyId !== form.strategyId) return false
    if (form.parameterSetId !== 'all' && item.parameterSetId !== form.parameterSetId) return false
    return true
  }),
)

const selectedRunLabel = computed(() => {
  if (!report.value) return ''
  return `${displayStrategyName(report.value.strategy)} · ${displayParameterLabel(report.value.strategy.parameterLabel)} · ${report.value.source.timeRange.label}`
})

const sourceFacts = computed(() => {
  if (!report.value) return []
  return [
    { label: '数据模式', value: displaySourceMode(report.value.source.mode) },
    { label: '交易对', value: report.value.source.symbol },
    { label: '周期', value: report.value.source.interval },
    { label: '样本区间', value: report.value.summary.timeRange.label },
  ]
})

async function loadRuns(preferredPath = '') {
  loading.runs = true
  error.value = ''
  try {
    const payload = await apiGet('/api/backtests/analysis/runs')
    runs.value = payload.runs || []
    const target =
      runs.value.find((item) => item.path === preferredPath) ||
      runs.value.find((item) => item.path === selectedRunPath.value) ||
      filteredRuns.value[0] ||
      runs.value[0]
    if (target) {
      await selectRun(target)
    }
  } catch (exc) {
    error.value = friendlyError(exc)
  } finally {
    loading.runs = false
  }
}

async function loadDatasets() {
  try {
    const payload = await apiGet('/api/backtests/analysis/datasets')
    datasets.value = payload.datasets || []
    datasetInventory.value = payload.inventory || { hftDatasets: [], rawFeeds: [], binanceKlines: [] }
    if (!form.dataPath && datasets.value.length) {
      form.dataPath = datasets.value[0].path
    }
  } catch (exc) {
    error.value = friendlyError(exc)
  }
}

async function selectRun(run) {
  selectedRunPath.value = run.path
  loading.report = true
  error.value = ''
  try {
    report.value = await apiGet(`/api/backtests/analysis/run?path=${encodeURIComponent(run.path)}`)
  } catch (exc) {
    error.value = friendlyError(exc)
  } finally {
    loading.report = false
  }
}

async function generateRuns() {
  loading.generate = true
  error.value = ''
  try {
    const payload = await apiPost('/api/backtests/analysis/generate-sample', {
      symbol: form.symbol,
      interval: form.interval,
      startDate: form.startDate,
      endDate: form.endDate,
      initialCapital: form.initialCapital,
      useBinanceData: form.useBinanceData,
      strategies: form.strategyId === 'all' ? [] : [form.strategyId],
    })
    const preferred = payload.created?.[0]?.path || ''
    await loadRuns(preferred)
  } catch (exc) {
    error.value = friendlyError(exc)
  } finally {
    loading.generate = false
  }
}

async function prepareData() {
  loading.prepare = true
  error.value = ''
  dataStatus.value = ''
  try {
    const payload = await apiPost('/api/backtests/analysis/prepare-data', {
      symbol: form.symbol,
      interval: form.interval,
      startDate: form.startDate,
      endDate: form.endDate,
    })
    datasetInventory.value = payload.inventory || datasetInventory.value
    dataStatus.value = `已准备 ${payload.fileCount || 0} 个 Binance 文件，共 ${payload.barCount || 0} 根 K 线。`
  } catch (exc) {
    error.value = friendlyError(exc)
  } finally {
    loading.prepare = false
  }
}

async function runHftReplay() {
  if (!form.dataPath) return
  loading.hft = true
  error.value = ''
  try {
    const payload = await apiPost('/api/backtests/analysis/run-hft', {
      data: form.dataPath,
      symbol: form.symbol,
      interval: form.interval,
      strategy: form.hftStrategy,
      initialCapital: form.initialCapital,
      tickSize: form.tickSize,
      lotSize: form.lotSize,
      makerFee: form.makerFee,
      takerFee: form.takerFee,
      orderQty: form.orderQty,
      intervalNs: form.intervalNs,
      maxSteps: form.maxSteps,
    })
    await loadRuns(payload.run?.path || '')
  } catch (exc) {
    error.value = friendlyError(exc)
  } finally {
    loading.hft = false
  }
}

async function exportJson() {
  if (!selectedRunPath.value) return
  await apiDownload(`/api/backtests/analysis/export?path=${encodeURIComponent(selectedRunPath.value)}&format=json`)
}

async function exportCsv() {
  if (!selectedRunPath.value) return
  await apiDownload(`/api/backtests/analysis/export?path=${encodeURIComponent(selectedRunPath.value)}&format=csv`)
}

function friendlyError(exc) {
  const message = exc?.message || String(exc)
  if (message === 'Not Found' || message === 'HTTP 404') {
    return '当前后端进程尚未提供回测分析接口。请用最新代码重启后端，再加载报告、数据集和 HFT 回放。'
  }
  return message
}
</script>

<template>
  <section class="backtest-workbench">
    <BacktestControlBar
      v-model:form="form"
      :generating="loading.generate"
      :preparing-data="loading.prepare"
      :running-hft="loading.hft"
      :loading-runs="loading.runs"
      :can-export="Boolean(selectedRunPath)"
      :strategies="strategyOptions"
      :parameter-sets="parameterSetOptions"
      :datasets="datasets"
      :selected-run-label="selectedRunLabel"
      @prepare-data="prepareData"
      @generate="generateRuns"
      @run-hft="runHftReplay"
      @refresh="loadRuns()"
      @export-json="exportJson"
      @export-csv="exportCsv"
    />

    <div v-if="error" class="backtest-workbench__error">
      <AlertTriangle class="h-4 w-4" />
      <span>{{ error }}</span>
    </div>
    <div v-else-if="dataStatus" class="backtest-workbench__status">
      <Database class="h-4 w-4" />
      <span>{{ dataStatus }}</span>
    </div>

    <div class="backtest-workbench__grid">
      <BacktestRunList :runs="filteredRuns" :selected-path="selectedRunPath" @select="selectRun" />

      <div class="backtest-workbench__main">
        <div class="backtest-workbench__heading">
          <div>
            <div class="backtest-workbench__eyebrow">
              <Database class="h-4 w-4" />
              <span>回测研究工作台</span>
            </div>
            <h2>{{ report ? displayStrategyName(report.strategy) : '请选择回测报告' }}</h2>
            <p>
              {{ report ? displayStrategyDescription(report.strategy) : '可基于 Binance 公共 K 线生成分析报告，也可加载本地 HFT 数据进行回放。' }}
            </p>
          </div>
          <div class="backtest-workbench__icons">
            <span class="backtest-workbench__icon-pill"><CandlestickChart class="h-4 w-4" /> 价格与成交标记</span>
            <span class="backtest-workbench__icon-pill"><BarChart3 class="h-4 w-4" /> 资金 / 风险 / 交易</span>
            <button class="backtest-workbench__icon-pill" @click="loadRuns(selectedRunPath)">
              <RefreshCw class="h-4 w-4" />
              刷新
            </button>
            <button class="backtest-workbench__icon-pill" :disabled="!selectedRunPath" @click="exportJson">
              <Download class="h-4 w-4" />
              JSON
            </button>
          </div>
        </div>

        <BacktestKpiGrid :summary="report?.summary" :strategy="report?.strategy" />

        <BacktestDatasetPanel
          :inventory="datasetInventory"
          :selected-path="form.dataPath"
          @select-dataset="form.dataPath = $event"
        />

        <div class="backtest-workbench__facts">
          <div v-for="item in sourceFacts" :key="item.label" class="backtest-workbench__fact">
            <span>{{ item.label }}</span>
            <strong>{{ item.value }}</strong>
          </div>
        </div>

        <div class="backtest-workbench__charts">
          <BacktestTimeSeriesChart
            title="标的价格"
            subtitle="K 线视图叠加入场和离场标记。"
            mode="candles"
            :data="report?.series?.price || []"
            :markers="report?.series?.markers || []"
          />
          <BacktestTimeSeriesChart
            title="权益曲线"
            subtitle="所选回测区间内按市值计量的资金路径。"
            mode="area"
            accent="#047857"
            :data="report?.series?.equity || []"
          />
          <BacktestTimeSeriesChart
            title="回撤曲线"
            subtitle="相对滚动高点的资金回撤。"
            mode="line"
            accent="#be123c"
            :data="report?.series?.drawdown?.map((item) => ({ time: item.time, value: item.value })) || []"
          />
          <BacktestPnlHistogram :trades="report?.trades || []" />
        </div>

        <BacktestTradeTable :trades="report?.trades || []" />
      </div>
    </div>
  </section>
</template>

<style scoped>
.backtest-workbench {
  --bt-panel: #ffffff;
  --bt-subtle: #f8fafc;
  --bt-soft: #f5faf7;
  --bt-line: #d7e3dc;
  --bt-line-soft: #e2e8f0;
  --bt-ink: #0f172a;
  --bt-text: #334155;
  --bt-muted: #64748b;
  --bt-green: #047857;
  --bt-green-solid: #059669;
  --bt-green-soft: #ecfdf5;
  --bt-red: #be123c;
  --bt-red-soft: #fff1f2;
  --bt-amber: #92400e;
  --bt-amber-soft: #fffbeb;
  display: grid;
  gap: 16px;
}

.backtest-workbench__error {
  display: flex;
  align-items: center;
  gap: 10px;
  border: 1px solid #fecdd3;
  background: var(--bt-red-soft);
  padding: 12px 14px;
  color: var(--bt-red);
}

.backtest-workbench__status {
  display: flex;
  align-items: center;
  gap: 10px;
  border: 1px solid #bbf7d0;
  background: var(--bt-green-soft);
  padding: 12px 14px;
  color: var(--bt-green);
}

.backtest-workbench__grid {
  display: grid;
  grid-template-columns: 320px minmax(0, 1fr);
  gap: 16px;
  align-items: start;
}

.backtest-workbench__main {
  display: grid;
  gap: 16px;
}

.backtest-workbench__heading {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
  border: 1px solid var(--bt-line);
  background: var(--bt-panel);
  padding: 18px;
}

.backtest-workbench__eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--bt-green);
  font-size: 12px;
  font-weight: 700;
  text-transform: uppercase;
}

.backtest-workbench__heading h2 {
  margin: 10px 0 0;
  color: var(--bt-ink);
  font-size: 24px;
}

.backtest-workbench__heading p {
  margin: 8px 0 0;
  max-width: 820px;
  color: var(--bt-muted);
  font-size: 13px;
  line-height: 1.6;
}

.backtest-workbench__icons {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  justify-content: flex-end;
}

.backtest-workbench__icon-pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  border: 1px solid var(--bt-line);
  background: var(--bt-panel);
  padding: 10px 12px;
  color: var(--bt-text);
  font-size: 12px;
  font-weight: 600;
}

.backtest-workbench__icon-pill:disabled {
  opacity: 0.5;
}

.backtest-workbench__facts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 12px;
}

.backtest-workbench__fact {
  border: 1px solid var(--bt-line);
  background: var(--bt-panel);
  padding: 12px;
}

.backtest-workbench__fact span {
  display: block;
  font-size: 11px;
  color: var(--bt-muted);
  text-transform: uppercase;
}

.backtest-workbench__fact strong {
  display: block;
  margin-top: 8px;
  color: var(--bt-ink);
  font-size: 14px;
  font-weight: 700;
}

.backtest-workbench__charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 16px;
}

@media (max-width: 1280px) {
  .backtest-workbench__grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 900px) {
  .backtest-workbench__charts,
  .backtest-workbench__facts {
    grid-template-columns: 1fr;
  }

  .backtest-workbench__heading {
    display: grid;
  }
}
</style>

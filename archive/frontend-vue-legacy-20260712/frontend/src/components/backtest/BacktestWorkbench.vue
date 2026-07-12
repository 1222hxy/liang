<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { Activity, AlertTriangle, BarChart3, CandlestickChart, Database, Download, RefreshCw } from '@lucide/vue'
import { apiDelete, apiDownload, apiGet, apiPost, apiPut, apiStreamEvents } from '../../api'
import BacktestDatasetPanel from './BacktestDatasetPanel.vue'
import BacktestEquityComparisonChart from './BacktestEquityComparisonChart.vue'
import BacktestHistoryPanel from './BacktestHistoryPanel.vue'
import BacktestKpiGrid from './BacktestKpiGrid.vue'
import BacktestMonthlyHeatmap from './BacktestMonthlyHeatmap.vue'
import BacktestPnlHistogram from './BacktestPnlHistogram.vue'
import BacktestReportTabs from './BacktestReportTabs.vue'
import BacktestRunnerPanel from './BacktestRunnerPanel.vue'
import BacktestTimeSeriesChart from './BacktestTimeSeriesChart.vue'
import BacktestWizard from './BacktestWizard.vue'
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
  scriptName: '我的脚本策略',
  scriptLeverage: 2,
  scriptSource: '',
  dataPath: '',
  makerFee: 0.001,
  takerFee: 0.001,
  lotSize: 0.00001,
})

const loading = reactive({
  runs: false,
  report: false,
  prepare: false,
  generate: false,
  runner: false,
  validation: false,
  csv: false,
  collector: false,
})

const SCRIPT_TEMPLATE = `# 手写脚本策略：定义 initialize(context) 与 handle_data(context, data)
# 通过 order_target_value / order_target_percent 等下单，单标的现货/合约回测。
def initialize(context):
    context.g.fast = 12
    context.g.slow = 26
    set_universe("BTCUSDT")

def handle_data(context, data):
    closes = history("BTCUSDT", context.g.slow + 1, "close")
    if len(closes) < context.g.slow:
        return
    fast = sum(closes[-context.g.fast:]) / context.g.fast
    slow = sum(closes[-context.g.slow:]) / context.g.slow
    if fast > slow:
        order_target_percent("BTCUSDT", 0.8)
    else:
        order_target_percent("BTCUSDT", 0.0)
`
const error = ref('')
const dataStatus = ref('')
const runs = ref([])
const datasets = ref([])
const presets = ref([])
const datasetInventory = ref({ hftDatasets: [], l1Datasets: [], rawFeeds: [], binanceKlines: [], csvKlines: [] })
const report = ref(null)
const selectedRunPath = ref('')
const runnerTask = ref(null)
const runnerEvents = ref([])
const activeSection = ref(initialBacktestSection())
const csvImportResult = ref(null)
const pendingDelete = ref(null)
const collectorStatus = ref({ status: 'offline', watchlist: [], receiveSequence: 0 })
const collectorWatchlist = ref('BTCUSDT')
const isL1Report = computed(() => report.value?.meta?.engine === 'l1-observed-liquidity-engine')
const selectedPriceSymbol = ref('')
const priceSymbols = computed(() => {
  const symbols = report.value?.source?.symbols || Object.keys(report.value?.series?.prices || {})
  if (symbols.length) return [...symbols].sort()
  return report.value?.source?.symbol ? [report.value.source.symbol] : []
})
const activePriceSymbol = computed(() => (
  priceSymbols.value.includes(selectedPriceSymbol.value)
    ? selectedPriceSymbol.value
    : priceSymbols.value[0] || ''
))
const selectedPriceSeries = computed(() => (
  report.value?.series?.prices?.[activePriceSymbol.value]
  || report.value?.series?.price
  || []
))
const selectedPriceMarkers = computed(() => {
  const primary = report.value?.source?.symbol || ''
  return (report.value?.series?.markers || []).filter((marker) => (
    (marker.symbol || primary) === activePriceSymbol.value
  ))
})

onMounted(async () => {
  await Promise.all([loadRuns(), loadDatasets(), loadPresets(), loadCollectorStatus()])
})

async function loadCollectorStatus() {
  loading.collector = true
  try {
    collectorStatus.value = await apiGet('/api/market-data/l1/collector')
    collectorWatchlist.value = (collectorStatus.value.watchlist || []).join(', ')
  } catch (_exc) {
    collectorStatus.value = { status: 'offline', watchlist: [], receiveSequence: 0 }
  } finally {
    loading.collector = false
  }
}

async function saveCollectorWatchlist() {
  loading.collector = true
  try {
    const symbols = collectorWatchlist.value.split(',').map((item) => item.trim()).filter(Boolean)
    await apiPut('/api/market-data/l1/collector/watchlist', { symbols })
    await Promise.all([loadCollectorStatus(), loadDatasets()])
  } catch (exc) {
    error.value = friendlyError(exc)
  } finally {
    loading.collector = false
  }
}

async function loadPresets() {
  try {
    const payload = await apiGet('/api/backtests/strategies')
    presets.value = payload.strategies || []
  } catch (exc) {
    presets.value = []
  }
}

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

const workflowTabs = computed(() => [
  {
    id: 'new',
    label: '配置',
    meta: '策略 · 数据 · 风控',
  },
  {
    id: 'script',
    label: '脚本',
    meta: '手写 .py 策略',
  },
  {
    id: 'runner',
    label: '执行',
    meta: runnerTask.value ? `${runnerTask.value.status} · ${runnerTask.value.progress || 0}%` : '等待任务',
  },
  {
    id: 'report',
    label: '报告',
    meta: report.value ? displayStrategyName(report.value.strategy) : '未选择报告',
  },
  {
    id: 'data',
    label: '数据',
    meta: `${datasetInventory.value.csvKlines?.length || 0} CSV · ${datasetInventory.value.binanceKlines?.length || 0} K线包`,
  },
  {
    id: 'history',
    label: '历史',
    meta: `${filteredRuns.value.length} 条报告`,
  },
])

function initialBacktestSection() {
  const requested = new URLSearchParams(window.location.search).get('backtestSection')
  return ['new', 'script', 'runner', 'report', 'data', 'history'].includes(requested) ? requested : 'new'
}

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
      await selectRun(target, { activate: false })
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
    datasetInventory.value = payload.inventory || { hftDatasets: [], l1Datasets: [], rawFeeds: [], binanceKlines: [], csvKlines: [] }
    if (!form.dataPath && datasets.value.length) {
      form.dataPath = datasets.value[0].path
    }
  } catch (exc) {
    error.value = friendlyError(exc)
  }
}

async function selectRun(run, { activate = true } = {}) {
  selectedRunPath.value = run.path
  loading.report = true
  error.value = ''
  try {
    report.value = await apiGet(`/api/backtests/analysis/run?path=${encodeURIComponent(run.path)}`)
    if (activate) activeSection.value = 'report'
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

function buildScriptSnapshot() {
  const source = (form.scriptSource || '').trim()
  return {
    strategy: {
      strategyId: 'script-strategy',
      strategyName: form.scriptName || '脚本策略',
      strategyVersion: 'v1',
      interface: 'script',
      params: {
        sourceCode: source,
        leverage: Number(form.scriptLeverage) || 1,
        interface: 'script',
      },
    },
    dataset: {
      symbol: form.symbol,
      timeframe: form.interval,
      startTime: form.startDate,
      endTime: form.endDate,
      dataSource: form.useBinanceData ? 'binance-download' : 'mock',
    },
    capital: { initialBalance: Number(form.initialCapital) || 10000 },
  }
}

async function runScriptStrategy() {
  if (!(form.scriptSource || '').trim()) {
    error.value = '请先填写策略脚本（initialize / handle_data）。'
    return
  }
  // Same streaming run path as presets: one engine path, live progress, and the
  // saved report's snapshot carries the source so it can be rerun from history.
  await runWizardBacktest(buildScriptSnapshot())
}

function resetScriptTemplate() {
  form.scriptSource = SCRIPT_TEMPLATE
}

async function runWizardBacktest(configSnapshot) {
  loading.runner = true
  activeSection.value = 'runner'
  error.value = ''
  dataStatus.value = ''
  runnerEvents.value = []
  runnerTask.value = {
    status: 'queued',
    progress: 0,
    message: '回测任务已创建，等待流式输出。',
    processedBars: 0,
    totalBars: 0,
    metric: {},
  }
  try {
    const task = await apiPost('/api/backtests', {
      name: `${configSnapshot.strategy.strategyName} ${configSnapshot.dataset.symbol} ${configSnapshot.dataset.timeframe}`,
      configSnapshot,
    })
    runnerTask.value = { ...runnerTask.value, ...task, message: '正在订阅回测运行事件。' }
    await apiStreamEvents(`/api/backtests/${encodeURIComponent(task.backtestId)}/stream`, ({ data }) => {
      appendRunnerEvent(data)
    })
    const result = await apiGet(`/api/backtests/${encodeURIComponent(task.backtestId)}/result`)
    // Refresh the history list first, then set the fresh report authoritatively
    // (loadRuns/selectRun would otherwise clobber report.value), and jump to it.
    await loadRuns(task.reportPath || '')
    report.value = result
    selectedRunPath.value = task.reportPath || selectedRunPath.value
    activeSection.value = 'report'
  } catch (exc) {
    error.value = friendlyError(exc)
    runnerTask.value = {
      ...(runnerTask.value || {}),
      status: 'failed',
      message: error.value,
    }
  } finally {
    loading.runner = false
  }
}

async function runValidationForCurrentReport() {
  if (!report.value?.configSnapshot) {
    error.value = '请先选择一个回测报告。'
    return
  }
  loading.validation = true
  activeSection.value = 'runner'
  error.value = ''
  runnerEvents.value = []
  runnerTask.value = {
    status: 'queued',
    progress: 0,
    message: '验证任务已创建，等待流式输出。',
    processedBars: 0,
    totalBars: 0,
    metric: {},
  }
  try {
    const configSnapshot = {
      ...report.value.configSnapshot,
      validation: {
        folds: 3,
        monteCarloIterations: 40,
        monteCarloSeed: 17,
        pboBlocks: 4,
      },
    }
    const task = await apiPost('/api/backtests/validate', {
      name: `${report.value.strategy?.name || 'strategy'} validation`,
      configSnapshot,
    })
    runnerTask.value = { ...runnerTask.value, ...task, message: '正在订阅验证运行事件。' }
    await apiStreamEvents(`/api/backtests/${encodeURIComponent(task.backtestId)}/stream`, ({ data }) => {
      appendRunnerEvent(data)
    })
    const result = await apiGet(`/api/backtests/${encodeURIComponent(task.backtestId)}/result`)
    await loadRuns(task.reportPath || '')
    report.value = result
    selectedRunPath.value = task.reportPath || selectedRunPath.value
    activeSection.value = 'report'
  } catch (exc) {
    error.value = friendlyError(exc)
    runnerTask.value = {
      ...(runnerTask.value || {}),
      status: 'failed',
      message: error.value,
    }
  } finally {
    loading.validation = false
  }
}

function openReportSection() {
  activeSection.value = 'report'
}

function appendRunnerEvent(event) {
  runnerEvents.value = [...runnerEvents.value, event]
  if (event.type === 'progress') {
    runnerTask.value = {
      ...(runnerTask.value || {}),
      status: event.progress >= 100 ? 'completed' : 'running',
      progress: event.progress,
      processedBars: event.processedBars,
      totalBars: event.totalBars,
      message: event.message,
    }
  } else if (event.type === 'metric') {
    runnerTask.value = {
      ...(runnerTask.value || {}),
      metric: event,
      message: '实时指标已更新。',
    }
  } else if (event.type === 'completed') {
    runnerTask.value = {
      ...(runnerTask.value || {}),
      status: 'completed',
      progress: 100,
      reportPath: event.reportPath,
      message: '回测完成，报告已生成。',
    }
  } else if (event.type === 'error') {
    runnerTask.value = {
      ...(runnerTask.value || {}),
      status: 'failed',
      message: event.message,
    }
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

async function uploadCsvDataset(payload) {
  loading.csv = true
  error.value = ''
  dataStatus.value = ''
  try {
    const result = await apiPost('/api/backtests/analysis/upload-csv', payload)
    csvImportResult.value = result
    datasetInventory.value = result.inventory || datasetInventory.value
    datasets.value = [
      ...(datasetInventory.value.csvKlines || []),
      ...(datasetInventory.value.binanceKlines || []),
      ...(datasetInventory.value.l1Datasets || []),
    ]
    if (result.dataset?.path) {
      form.dataPath = result.dataset.path
    }
    dataStatus.value = `CSV 已导入：${result.dataset?.name || payload.fileName}，识别 ${result.rowCount || 0} 行，质量分 ${result.dataset?.qualityScore ?? '--'}。`
  } catch (exc) {
    error.value = friendlyError(exc)
  } finally {
    loading.csv = false
  }
}

async function exportJson(run = null) {
  const path = run?.path || selectedRunPath.value
  if (!path) return
  await apiDownload(`/api/backtests/analysis/export?path=${encodeURIComponent(path)}&format=json`)
}

async function exportCsv(run = null) {
  const path = run?.path || selectedRunPath.value
  if (!path) return
  await apiDownload(`/api/backtests/analysis/export?path=${encodeURIComponent(path)}&format=csv`)
}

function deleteRun(run) {
  if (!run?.path) return
  pendingDelete.value = run
}

async function confirmDeleteRun() {
  const run = pendingDelete.value
  if (!run?.path) return
  pendingDelete.value = null
  error.value = ''
  try {
    await apiDelete(`/api/backtests/analysis/run?path=${encodeURIComponent(run.path)}`)
    if (selectedRunPath.value === run.path) {
      selectedRunPath.value = ''
      report.value = null
    }
    await loadRuns()
  } catch (exc) {
    error.value = friendlyError(exc)
  }
}

function cancelDeleteRun() {
  pendingDelete.value = null
}

async function rerunFromHistory(run) {
  if (!run?.path) return
  error.value = ''
  try {
    const detail = await apiGet(`/api/backtests/analysis/run?path=${encodeURIComponent(run.path)}`)
    const snapshot = detail.configSnapshot
    if (!snapshot) {
      throw new Error('该历史报告缺少参数快照，无法复制配置重跑。')
    }
    await runWizardBacktest(snapshot)
  } catch (exc) {
    error.value = friendlyError(exc)
  }
}

function friendlyError(exc) {
  const message = exc?.message || String(exc)
  if (message === 'Not Found' || message === 'HTTP 404') {
    return '当前后端进程尚未提供回测分析接口。请用最新代码重启后端，再加载报告和数据集。'
  }
  if (exc?.name === 'TypeError' || /Failed to fetch|NetworkError|Load failed/i.test(message)) {
    return '无法连接后端服务，请确认后端进程正在运行，并检查网络或代理设置。'
  }
  const httpMatch = message.match(/^HTTP (\d+)$/)
  if (httpMatch) {
    const status = Number(httpMatch[1])
    if (status >= 500) {
      return `后端处理请求时发生错误（HTTP ${status}），请稍后重试或查看后端日志。`
    }
    return `请求被拒绝（HTTP ${status}）。`
  }
  return message
}
</script>

<template>
  <section class="backtest-workbench">
    <div class="backtest-workbench__shell">
      <div class="backtest-workbench__title">
        <div>
          <div class="backtest-workbench__eyebrow">
            <Database class="h-4 w-4" />
            <span>Backtest Lab</span>
          </div>
          <h2>回测研究台</h2>
          <p>参数快照、数据版本、成交模型和成本审计统一收敛到同一条研究链路。</p>
        </div>
        <div class="backtest-workbench__title-actions">
          <button class="backtest-workbench__icon-pill" @click="loadRuns(selectedRunPath)">
            <RefreshCw class="h-4 w-4" />
            刷新
          </button>
          <button class="backtest-workbench__icon-pill" :disabled="!selectedRunPath" @click="exportJson()">
            <Download class="h-4 w-4" />
            JSON
          </button>
          <button class="backtest-workbench__icon-pill" :disabled="!selectedRunPath" @click="exportCsv()">
            <Download class="h-4 w-4" />
            CSV
          </button>
        </div>
      </div>

      <nav class="backtest-workbench__tabs" aria-label="回测流程">
        <button
          v-for="tab in workflowTabs"
          :key="tab.id"
          class="backtest-workbench__tab"
          :class="activeSection === tab.id ? 'backtest-workbench__tab--active' : ''"
          @click="activeSection = tab.id"
        >
          <span>{{ tab.label }}</span>
          <small>{{ tab.meta }}</small>
        </button>
      </nav>
    </div>

    <div v-if="error" class="backtest-workbench__error">
      <AlertTriangle class="h-4 w-4" />
      <span>{{ error }}</span>
    </div>
    <div v-else-if="dataStatus" class="backtest-workbench__status">
      <Database class="h-4 w-4" />
      <span>{{ dataStatus }}</span>
    </div>

    <div v-if="pendingDelete" class="backtest-workbench__confirm">
      <AlertTriangle class="h-4 w-4" />
      <span>确定删除这条回测记录吗？{{ pendingDelete.name }}</span>
      <div class="backtest-workbench__confirm-actions">
        <button class="backtest-workbench__icon-pill backtest-workbench__icon-pill--danger" @click="confirmDeleteRun">
          确认删除
        </button>
        <button class="backtest-workbench__icon-pill" @click="cancelDeleteRun">取消</button>
      </div>
    </div>

    <BacktestWizard
      v-if="activeSection === 'new'"
      v-model:form="form"
      :strategies="strategyOptions"
      :presets="presets"
      :datasets="datasets"
      :running="loading.runner"
      @run="runWizardBacktest"
    />

    <section v-else-if="activeSection === 'script'" class="backtest-workbench__section">
      <div class="backtest-workbench__section-head">
        <div>
          <h3>脚本策略</h3>
          <p>用 <code>initialize</code> / <code>handle_data</code> 手写策略，通过 <code>order_target_percent</code> 等下单。单标的，Demo/回测环境，禁止导入交易所 SDK。</p>
        </div>
        <div class="backtest-workbench__title-actions">
          <button class="backtest-workbench__icon-pill" @click="resetScriptTemplate">载入示例</button>
          <button
            class="backtest-workbench__icon-pill backtest-workbench__icon-pill--primary"
            :disabled="loading.runner"
            @click="runScriptStrategy"
          >
            {{ loading.runner ? '运行中...' : '运行脚本回测（流式）' }}
          </button>
        </div>
      </div>

      <div class="backtest-workbench__script-grid">
        <label class="backtest-workbench__script-field">
          <span>策略名称</span>
          <input v-model="form.scriptName" type="text" placeholder="我的脚本策略" />
        </label>
        <label class="backtest-workbench__script-field">
          <span>标的</span>
          <input v-model="form.symbol" type="text" placeholder="BTCUSDT" />
        </label>
        <label class="backtest-workbench__script-field">
          <span>周期</span>
          <input v-model="form.interval" type="text" placeholder="1h" />
        </label>
        <label class="backtest-workbench__script-field">
          <span>杠杆</span>
          <input v-model.number="form.scriptLeverage" type="number" min="1" step="1" />
        </label>
      </div>

      <textarea
        v-model="form.scriptSource"
        class="backtest-workbench__script-editor"
        spellcheck="false"
        placeholder="# 点击“载入示例”获取一个双均线模板，或直接粘贴你的 initialize / handle_data。"
      ></textarea>
    </section>

    <section v-else-if="activeSection === 'runner'" class="backtest-workbench__section">
      <BacktestRunnerPanel
        :task="runnerTask"
        :events="runnerEvents"
        :loading="loading.runner"
      />
      <div class="backtest-workbench__section-actions">
        <button class="backtest-workbench__icon-pill" :disabled="!report" @click="openReportSection">
          <BarChart3 class="h-4 w-4" />
          查看报告
        </button>
        <button class="backtest-workbench__icon-pill" @click="activeSection = 'new'">
          新建一次
        </button>
      </div>
    </section>

    <section v-else-if="activeSection === 'data'" class="backtest-workbench__section">
      <div class="backtest-workbench__section-head">
        <div>
          <h3>数据中心</h3>
          <p>管理本地 CSV 和 Binance K 线包。正式回测前确认数据质量和覆盖区间。</p>
        </div>
        <button class="backtest-workbench__icon-pill" :disabled="loading.prepare" @click="prepareData">
          {{ loading.prepare ? '同步中...' : '同步 Binance K 线' }}
        </button>
      </div>
      <div class="backtest-workbench__collector">
        <div class="backtest-workbench__collector-state">
          <Activity class="h-4 w-4" />
          <span>L1 Collector</span>
          <strong>{{ collectorStatus.status }}</strong>
          <small>seq {{ collectorStatus.receiveSequence || 0 }}</small>
        </div>
        <input v-model="collectorWatchlist" type="text" aria-label="L1 collector watchlist" />
        <button class="backtest-workbench__icon-pill" :disabled="loading.collector" @click="saveCollectorWatchlist">更新 Watchlist</button>
        <button class="backtest-workbench__icon-pill" :disabled="loading.collector" title="刷新采集状态" @click="loadCollectorStatus">
          <RefreshCw class="h-4 w-4" />
        </button>
      </div>
      <BacktestDatasetPanel
        :inventory="datasetInventory"
        :selected-path="form.dataPath"
        :csv-import="csvImportResult"
        :uploading-csv="loading.csv"
        @select-dataset="form.dataPath = $event"
        @upload-csv="uploadCsvDataset"
      />
    </section>

    <section v-else-if="activeSection === 'history'" class="backtest-workbench__history">
      <BacktestHistoryPanel
        :runs="runs"
        :selected-path="selectedRunPath"
        :loading="loading.runs"
        @select="selectRun"
        @delete="deleteRun"
        @rerun="rerunFromHistory"
        @export-json="exportJson"
        @export-csv="exportCsv"
      />
    </section>

    <section v-else class="backtest-workbench__section">
      <div class="backtest-workbench__heading">
        <div>
          <div class="backtest-workbench__eyebrow">
            <Database class="h-4 w-4" />
            <span>Report</span>
          </div>
          <h2>{{ report ? displayStrategyName(report.strategy) : '请选择回测报告' }}</h2>
          <p>
            {{ report ? displayStrategyDescription(report.strategy) : '请先在历史回测中选择报告，或从新建回测向导运行一次。' }}
          </p>
        </div>
        <div class="backtest-workbench__icons">
          <span class="backtest-workbench__icon-pill"><CandlestickChart class="h-4 w-4" /> Price / Fill</span>
          <span class="backtest-workbench__icon-pill"><BarChart3 class="h-4 w-4" /> Equity / Risk</span>
          <button
            class="backtest-workbench__icon-pill"
            type="button"
            :disabled="!report || isL1Report || loading.validation || loading.runner"
            @click="runValidationForCurrentReport"
          >
            <RefreshCw class="h-4 w-4" /> 运行验证
          </button>
        </div>
      </div>

      <BacktestKpiGrid :summary="report?.summary" :strategy="report?.strategy" />

      <div class="backtest-workbench__facts">
        <div v-for="item in sourceFacts" :key="item.label" class="backtest-workbench__fact">
          <span>{{ item.label }}</span>
          <strong>{{ item.value }}</strong>
        </div>
      </div>

      <div class="backtest-workbench__charts">
        <BacktestEquityComparisonChart
          class="backtest-workbench__chart-wide"
          :data="report?.series?.equityComparison || []"
        />
        <div class="backtest-workbench__price-chart">
          <div v-if="priceSymbols.length > 1" class="backtest-workbench__symbol-switch" role="group" aria-label="价格图品种">
            <button
              v-for="symbol in priceSymbols"
              :key="symbol"
              type="button"
              :class="activePriceSymbol === symbol ? 'backtest-workbench__symbol-switch--active' : ''"
              @click="selectedPriceSymbol = symbol"
            >
              {{ symbol }}
            </button>
          </div>
          <BacktestTimeSeriesChart
            :title="activePriceSymbol ? `${activePriceSymbol} 价格` : '标的价格'"
            subtitle="K 线视图叠加入场和离场标记。"
            mode="candles"
            :data="selectedPriceSeries"
            :markers="selectedPriceMarkers"
          />
        </div>
        <BacktestTimeSeriesChart
          title="回撤曲线"
          subtitle="相对滚动高点的资金回撤。"
          mode="line"
          accent="#be123c"
          :data="report?.series?.drawdown?.map((item) => ({ time: item.time, value: item.value })) || []"
        />
        <BacktestMonthlyHeatmap :months="report?.series?.monthlyReturns || []" />
        <BacktestPnlHistogram :trades="report?.trades || []" />
      </div>

      <BacktestReportTabs :report="report" />
    </section>
  </section>
</template>

<style scoped>
.backtest-workbench {
  --bt-panel: #ffffff;
  --bt-subtle: #f8fafc;
  --bt-soft: #f3f6f8;
  --bt-line: #cfd8df;
  --bt-line-soft: #e1e7ec;
  --bt-ink: #111827;
  --bt-text: #2f3b4a;
  --bt-muted: #6b7788;
  --bt-green: #047857;
  --bt-green-solid: #00845f;
  --bt-green-soft: #eef8f4;
  --bt-red: #c4123f;
  --bt-red-soft: #fff4f6;
  --bt-amber: #9a5b00;
  --bt-amber-soft: #fff8e6;
  display: grid;
  gap: 10px;
  color: var(--bt-text);
}

.backtest-workbench__shell,
.backtest-workbench__section,
.backtest-workbench__history {
  border: 1px solid var(--bt-line);
  background: var(--bt-panel);
  padding: 14px 16px;
}

.backtest-workbench__shell {
  display: grid;
  gap: 12px;
}

.backtest-workbench__title,
.backtest-workbench__section-head {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
}

.backtest-workbench__title h2,
.backtest-workbench__section-head h3 {
  margin: 4px 0 0;
  color: var(--bt-ink);
  font-size: 18px;
  line-height: 1.2;
}

.backtest-workbench__title p,
.backtest-workbench__section-head p {
  margin: 5px 0 0;
  max-width: 760px;
  color: var(--bt-muted);
  font-size: 12px;
  line-height: 1.45;
}

.backtest-workbench__title-actions,
.backtest-workbench__section-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  justify-content: flex-end;
}

.backtest-workbench__tabs {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 0;
  border: 1px solid var(--bt-line);
  background: var(--bt-subtle);
}

.backtest-workbench__tab {
  min-height: 44px;
  border: 0;
  border-right: 1px solid var(--bt-line-soft);
  background: transparent;
  padding: 7px 10px;
  text-align: left;
  color: var(--bt-text);
}

.backtest-workbench__tab:last-child {
  border-right: 0;
}

.backtest-workbench__tab span,
.backtest-workbench__tab small {
  display: block;
}

.backtest-workbench__tab span {
  font-size: 12px;
  font-weight: 700;
}

.backtest-workbench__tab small {
  margin-top: 3px;
  color: var(--bt-muted);
  font-size: 11px;
  line-height: 1.25;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.backtest-workbench__tab--active {
  box-shadow: inset 0 -2px 0 var(--bt-green-solid);
  background: #ffffff;
  color: var(--bt-green);
}

.backtest-workbench__section {
  display: grid;
  gap: 10px;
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

.backtest-workbench__confirm {
  display: flex;
  align-items: center;
  gap: 10px;
  border: 1px solid #fecdd3;
  background: var(--bt-red-soft);
  padding: 12px 14px;
  color: var(--bt-red);
}

.backtest-workbench__confirm span {
  flex: 1;
}

.backtest-workbench__confirm-actions {
  display: flex;
  gap: 8px;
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
  padding: 14px 16px;
}

.backtest-workbench__eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--bt-green);
  font-size: 11px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: 0.04em;
}

.backtest-workbench__heading h2 {
  margin: 6px 0 0;
  color: var(--bt-ink);
  font-size: 20px;
}

.backtest-workbench__heading p {
  margin: 8px 0 0;
  max-width: 820px;
  color: var(--bt-muted);
  font-size: 13px;
  line-height: 1.45;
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
  padding: 8px 10px;
  color: var(--bt-text);
  font-size: 12px;
  font-weight: 600;
}

.backtest-workbench__icon-pill:disabled {
  opacity: 0.5;
}

.backtest-workbench__icon-pill--danger {
  border-color: #fecdd3;
  color: var(--bt-red, #be123c);
}

.backtest-workbench__icon-pill--primary {
  border-color: var(--bt-accent, #2563eb);
  background: var(--bt-accent, #2563eb);
  color: #fff;
}

.backtest-workbench__script-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 10px;
  margin-bottom: 12px;
}

.backtest-workbench__script-field {
  display: flex;
  flex-direction: column;
  gap: 4px;
  font-size: 12px;
  font-weight: 600;
  color: var(--bt-muted, #64748b);
}

.backtest-workbench__script-field input {
  border: 1px solid var(--bt-line);
  background: var(--bt-panel);
  padding: 8px 10px;
  color: var(--bt-text);
  font-size: 13px;
}

.backtest-workbench__script-editor {
  width: 100%;
  min-height: 340px;
  border: 1px solid var(--bt-line);
  background: var(--bt-panel);
  padding: 12px;
  color: var(--bt-text);
  font-family: "JetBrains Mono", ui-monospace, "SF Mono", Menlo, Consolas, monospace;
  font-size: 13px;
  line-height: 1.5;
  tab-size: 4;
  resize: vertical;
}

.backtest-workbench__collector {
  display: grid;
  grid-template-columns: auto minmax(220px, 1fr) auto 38px;
  gap: 8px;
  align-items: center;
  border: 1px solid var(--bt-line-soft);
  background: var(--bt-subtle);
  padding: 9px 10px;
}

.backtest-workbench__collector-state {
  display: flex;
  align-items: center;
  gap: 7px;
  font-size: 12px;
}

.backtest-workbench__collector-state strong {
  color: var(--bt-green);
}

.backtest-workbench__collector-state small {
  color: var(--bt-muted);
}

.backtest-workbench__collector input {
  min-width: 0;
  height: 34px;
  border: 1px solid var(--bt-line);
  background: var(--bt-panel);
  padding: 0 10px;
}

.backtest-workbench__facts {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 8px;
}

.backtest-workbench__fact {
  border: 1px solid var(--bt-line);
  background: var(--bt-panel);
  padding: 10px;
}

.backtest-workbench__fact span {
  display: block;
  font-size: 11px;
  color: var(--bt-muted);
  text-transform: uppercase;
}

.backtest-workbench__fact strong {
  display: block;
  margin-top: 6px;
  color: var(--bt-ink);
  font-size: 13px;
  font-weight: 700;
}

.backtest-workbench__charts {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.backtest-workbench__chart-wide {
  grid-column: 1 / -1;
}

.backtest-workbench__price-chart {
  display: grid;
  min-width: 0;
}

.backtest-workbench__symbol-switch {
  display: flex;
  min-width: 0;
  overflow-x: auto;
  border: 1px solid var(--bt-line);
  border-bottom: 0;
  background: var(--bt-subtle);
}

.backtest-workbench__symbol-switch button {
  min-width: 108px;
  height: 34px;
  border: 0;
  border-right: 1px solid var(--bt-line-soft);
  background: transparent;
  padding: 0 12px;
  color: var(--bt-muted);
  font-size: 12px;
  font-weight: 700;
}

.backtest-workbench__symbol-switch--active {
  box-shadow: inset 0 -2px 0 var(--bt-green-solid);
  background: var(--bt-panel) !important;
  color: var(--bt-green) !important;
}

@media (max-width: 1280px) {
  .backtest-workbench__grid {
    grid-template-columns: 1fr;
  }

  .backtest-workbench__tabs {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 900px) {
  .backtest-workbench__charts,
  .backtest-workbench__facts {
    grid-template-columns: 1fr;
  }

  .backtest-workbench__title,
  .backtest-workbench__section-head {
    display: grid;
  }

  .backtest-workbench__tabs {
    grid-template-columns: 1fr;
  }

  .backtest-workbench__heading {
    display: grid;
  }

  .backtest-workbench__collector {
    grid-template-columns: 1fr;
  }
}
</style>

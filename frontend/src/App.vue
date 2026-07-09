<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import {
  Activity,
  AlertTriangle,
  BarChart3,
  ChartCandlestick,
  CircleQuestionMark,
  CircleUserRound,
  Database,
  FileText,
  Globe,
  LogOut,
  Moon,
  RefreshCw,
  Send,
  Server,
  ShieldCheck,
  SunMedium,
  TrendingUp,
  Wallet,
  WalletCards,
} from '@lucide/vue'
import { apiGet, apiPost, apiPut } from './api'
import BacktestWorkbench from './components/backtest/BacktestWorkbench.vue'
import FuturesWorkbench from './components/futures/FuturesWorkbench.vue'
import SpotWorkbench from './components/spot/SpotWorkbench.vue'
import { useTheme } from './composables/useTheme.js'

const { theme, toggle: toggleTheme } = useTheme()

const orderTabs = [
  { id: 'open', label: '当前委托' },
  { id: 'history', label: '历史委托' },
  { id: 'assets', label: '持有币种' },
  { id: 'trades', label: '历史成交' },
  { id: 'funds', label: '个人资金池' },
]
const navItems = [
  { id: 'dashboard', label: '总览', icon: BarChart3 },
  { id: 'market', label: '行情', icon: ChartCandlestick },
  { id: 'futures', label: '合约', icon: TrendingUp },
  { id: 'backtests', label: '回测', icon: Database },
  { id: 'orders', label: 'Demo 订单', icon: Send },
  { id: 'settings', label: '设置', icon: ShieldCheck },
]
const navItemIds = new Set(navItems.map((item) => item.id))
const marketTopActions = [
  { id: 'account', icon: CircleUserRound, label: '账户' },
  { id: 'wallet', icon: WalletCards, label: '钱包' },
  { id: 'globe', icon: Globe, label: '语言' },
  { id: 'help', icon: CircleQuestionMark, label: '帮助' },
  { id: 'shield', icon: ShieldCheck, label: '安全' },
  { id: 'theme', icon: SunMedium, label: '主题' },
]

const activeView = ref(initialActiveView())
const loading = reactive({
  health: false,
  ticker: false,
  balances: false,
  orders: false,
  reports: false,
  strategy: false,
  order: false,
})
const error = ref('')
const health = ref(null)
const ticker = ref(null)
const balances = ref([])
const openOrders = ref([])
const orderHistory = ref([])
const tradeHistory = ref([])
const activeOrderTab = ref('open')
const reports = ref([])
const selectedReport = ref(null)
const reportSummary = ref(null)
const orderResult = ref(null)
const orderError = ref('')
const fundPool = ref({ items: [], totals: {} })

const symbol = ref('BTCUSDT')
// Retained for the Demo-orders form: trading rules fall back to sane defaults
// when no symbol-info has been loaded (matches pre-market-visit behaviour).
const marketSymbolInfo = ref(null)

const orderForm = reactive({
  symbol: 'BTCUSDT',
  side: 'BUY',
  type: 'MARKET',
  quantity: '',
  quoteOrderQty: 20,
  price: '',
  timeInForce: '',
  confirm: false,
})

const backtestForm = reactive({
  data: 'data/hft/BTCUSDT-quick-feed.npz',
  output: 'reports/BTCUSDT-tiny-maker-web.npz',
  tickSize: 0.01,
  lotSize: 0.00001,
  makerFee: 0.001,
  takerFee: 0.001,
  orderQty: 0.0001,
  intervalNs: 1000000000,
  maxSteps: 1000,
})

const tickerPrice = computed(() => ticker.value?.data?.price ?? '--')
const marketTradingRules = computed(() => marketSymbolInfo.value || {})
const priceTickSize = computed(() => Number(marketTradingRules.value.priceFilter?.tickSize || 0.01))
const quantityStepSize = computed(() =>
  Number(
    marketTradingRules.value.marketLotSize?.stepSize ||
      marketTradingRules.value.lotSize?.stepSize ||
      0.00001,
  ),
)
const minOrderQuantity = computed(() =>
  Number(
    marketTradingRules.value.marketLotSize?.minQty ||
      marketTradingRules.value.lotSize?.minQty ||
      0,
  ),
)
const minOrderNotional = computed(() => Number(marketTradingRules.value.notional?.minNotional || 0))
const quoteAssetPrecision = computed(() => Number(marketTradingRules.value.quoteAssetPrecision ?? 8))
const quoteAmountStep = computed(() => 10 ** -Math.min(quoteAssetPrecision.value, 8))
const nonzeroBalanceCount = computed(() => balances.value.length)
const totalFreeAssets = computed(() =>
  balances.value.reduce((total, item) => total + Number(item.free || 0), 0),
)
const credentialsReady = computed(
  () => Boolean(health.value?.credentials?.apiKey) && Boolean(health.value?.credentials?.apiSecret),
)
const pnlClass = computed(() => {
  const value = Number(reportSummary.value?.final_equity ?? 0)
  if (value > 0) return 'text-emerald-700'
  if (value < 0) return 'text-rose-700'
  return 'text-slate-900'
})

function initialActiveView() {
  const queryView = new URLSearchParams(window.location.search).get('view')
  const hashView = window.location.hash.replace(/^#\/?/, '')
  const requestedView = queryView || hashView
  return navItemIds.has(requestedView) ? requestedView : 'dashboard'
}

onMounted(async () => {
  applyInitialViewFromUrl()
  await refreshAll()
  if (activeView.value === 'orders') {
    await loadOrderWorkbench()
  }
})

watch(activeView, async (view) => {
  if (view === 'orders') {
    await loadOrderWorkbench()
  }
})

// SpotWorkbench owns its own symbol; mirror the selection into the shared
// symbol + Demo-order form so the orders view stays in sync (as before).
function onSpotSymbol(nextSymbol) {
  const normalized = String(nextSymbol || '').trim().toUpperCase()
  if (!normalized) return
  symbol.value = normalized
  orderForm.symbol = normalized
  loadTicker()
}

async function refreshAll() {
  const tasks = [loadHealth(), loadReports()]
  if (activeView.value === 'dashboard' || activeView.value === 'market' || activeView.value === 'orders') {
    tasks.push(loadTicker())
  }
  await Promise.allSettled(tasks)
  if (credentialsReady.value && activeView.value !== 'backtests' && activeView.value !== 'settings') {
    await Promise.allSettled([loadBalances(), loadOpenOrders()])
  }
}

async function loadHealth() {
  return withLoading('health', async () => {
    health.value = await apiGet('/api/health')
  })
}

async function loadTicker() {
  return withLoading('ticker', async () => {
    ticker.value = await apiGet(`/api/market/ticker?symbol=${encodeURIComponent(symbol.value)}`)
  })
}

async function loadBalances() {
  return withLoading('balances', async () => {
    const payload = await apiGet('/api/account/balances?nonzero_only=true')
    balances.value = payload.balances || []
  })
}

async function loadOpenOrders() {
  return withLoading('orders', async () => {
    const payload = await apiGet(`/api/orders/open?symbol=${encodeURIComponent(orderForm.symbol || symbol.value)}`)
    openOrders.value = payload.data || []
  })
}

async function loadOrderWorkbench() {
  loading.orders = true
  orderError.value = ''
  try {
    const fundResult = await apiGet('/api/fund-pool').catch((err) => {
      orderError.value = err.message || String(err)
      return null
    })
    if (fundResult) fundPool.value = fundResult

    if (!credentialsReady.value) {
      balances.value = []
      openOrders.value = []
      orderHistory.value = []
      tradeHistory.value = []
      orderError.value = '缺少 Binance Demo API Key/Secret，当前委托、历史委托、持有币种、历史成交暂不可用。'
      return
    }

    const selectedSymbol = encodeURIComponent(orderForm.symbol || symbol.value)
    const results = await Promise.allSettled([
      apiGet('/api/account/balances?nonzero_only=true'),
      apiGet(`/api/orders/open?symbol=${selectedSymbol}`),
      apiGet(`/api/orders/history?symbol=${selectedSymbol}&limit=100`),
      apiGet(`/api/orders/trades?symbol=${selectedSymbol}&limit=100`),
    ])

    if (results[0].status === 'fulfilled') balances.value = results[0].value.balances || []
    if (results[1].status === 'fulfilled') openOrders.value = results[1].value.data || []
    if (results[2].status === 'fulfilled') orderHistory.value = results[2].value.data || []
    if (results[3].status === 'fulfilled') tradeHistory.value = results[3].value.data || []

    const failures = results
      .filter((result) => result.status === 'rejected')
      .map((result) => result.reason?.message || String(result.reason))
    if (failures.length) {
      orderError.value = failures.join(' / ')
    }
  } finally {
    loading.orders = false
  }
}

async function loadReports() {
  return withLoading('reports', async () => {
    const payload = await apiGet('/api/backtests/reports')
    reports.value = payload.reports || []
    if (!selectedReport.value && reports.value.length) {
      selectReport(reports.value[0])
    }
  })
}

async function selectReport(report) {
  selectedReport.value = report
  await withLoading('reports', async () => {
    reportSummary.value = await apiGet(
      `/api/backtests/report?path=${encodeURIComponent(report.path)}&kind=${encodeURIComponent(report.kind)}`,
    )
  })
}

async function runTinyMaker() {
  await withLoading('strategy', async () => {
    reportSummary.value = await apiPost('/api/backtests/run-tiny-maker', { ...backtestForm })
    await loadReports()
  })
}

async function testOrder() {
  orderResult.value = null
  await withLoading('order', async () => {
    orderResult.value = await apiPost('/api/orders/test', normalizeOrder(false))
  })
}

async function placeDemoOrder() {
  orderResult.value = null
  await withLoading('order', async () => {
    orderResult.value = await apiPost('/api/orders/place', normalizeOrder(true))
    await loadOrderWorkbench()
  })
}

async function cancelAllOpenOrders() {
  orderResult.value = null
  await withLoading('order', async () => {
    orderResult.value = await apiPost('/api/orders/cancel-all', {
      symbol: orderForm.symbol || symbol.value,
      recvWindow: 5000,
      confirm: orderForm.confirm,
    })
    await loadOrderWorkbench()
  })
}

async function saveFundPool() {
  await withLoading('orders', async () => {
    fundPool.value = await apiPut('/api/fund-pool', {
      items: fundPool.value.items.map((item) => ({
        id: item.id,
        name: item.name,
        asset: item.asset,
        available: Number(item.available || 0),
        reserved: Number(item.reserved || 0),
        targetPercent: item.targetPercent === '' || item.targetPercent == null ? null : Number(item.targetPercent),
        note: item.note || '',
      })),
    })
  })
}

function addFundPoolItem() {
  fundPool.value.items = [
    ...fundPool.value.items,
    {
      id: `pool-${Date.now()}`,
      name: '新资金池',
      asset: 'USDT',
      available: 0,
      reserved: 0,
      targetPercent: null,
      note: '',
    },
  ]
}

function removeFundPoolItem(id) {
  fundPool.value.items = fundPool.value.items.filter((item) => item.id !== id)
}

function normalizeOrder(confirm) {
  const payload = {
    symbol: orderForm.symbol,
    side: orderForm.side,
    type: orderForm.type,
    confirm,
    recvWindow: 5000,
  }
  if (orderForm.quantity !== '') payload.quantity = roundDownStep(Number(orderForm.quantity), quantityStepSize.value)
  if (orderForm.quoteOrderQty !== '') payload.quoteOrderQty = roundDownPrecision(Number(orderForm.quoteOrderQty), quoteAssetPrecision.value)
  if (orderForm.price !== '') payload.price = roundDownStep(Number(orderForm.price), priceTickSize.value)
  if (orderForm.timeInForce) payload.timeInForce = orderForm.timeInForce
  return payload
}

async function withLoading(key, task) {
  loading[key] = true
  error.value = ''
  try {
    await task()
  } catch (err) {
    error.value = err.message || String(err)
  } finally {
    loading[key] = false
  }
}

function isBlankValue(value) {
  return value === null || value === undefined || value === ''
}

function formatNumber(value, digits = 6) {
  if (isBlankValue(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString('en-US', {
    minimumFractionDigits: digits === 2 ? 2 : 0,
    maximumFractionDigits: digits,
  })
}

function clampDigits(value, min, max) {
  const number = Number(value)
  if (!Number.isFinite(number)) return min
  return Math.min(Math.max(Math.round(number), min), max)
}

function formatPrice(value, digits) {
  if (isBlankValue(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  const fractionDigits = digits === undefined ? 2 : clampDigits(digits, 0, 8)
  return number.toLocaleString('en-US', {
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  })
}

function formatPercent(value) {
  if (isBlankValue(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return `${formatNumber(number * 100, 4)}%`
}

function formatTime(value) {
  if (!value) return '--'
  return new Date(value * 1000).toLocaleString()
}

function formatDateTimeMs(value) {
  if (!value || Number(value) <= 0) return '--'
  return new Date(Number(value)).toLocaleString()
}

function stepPrecision(step) {
  const text = String(step)
  if (text.includes('e-')) return Number(text.split('e-')[1])
  const [, decimals = ''] = text.split('.')
  return decimals.replace(/0+$/, '').length
}

function roundDownStep(value, step) {
  const number = Number(value)
  const size = Number(step)
  if (!Number.isFinite(number) || number <= 0) return 0
  if (!Number.isFinite(size) || size <= 0) return number
  const precision = Math.min(stepPrecision(size), 12)
  const scale = 10 ** precision
  const scaledStep = Math.round(size * scale)
  if (scaledStep <= 0) return number
  const units = Math.floor((number * scale) / scaledStep + 1e-9)
  return Number(((units * scaledStep) / scale).toFixed(precision))
}

function roundDownPrecision(value, precision) {
  const number = Number(value)
  const digits = Number(precision)
  if (!Number.isFinite(number) || number <= 0) return 0
  if (!Number.isFinite(digits) || digits < 0) return number
  const safeDigits = Math.min(digits, 12)
  const scale = 10 ** safeDigits
  const units = Math.floor(number * scale + 1e-9)
  return Number((units / scale).toFixed(safeDigits))
}

function orderTimestamp(item) {
  return item.date || item.time || item.updateTime || item.transactTime || item.workingTime
}

function orderFilledPercent(item) {
  if (Number.isFinite(Number(item.filledPercent))) {
    return `${Number(item.filledPercent).toFixed(1)}%`
  }
  const original = Number(item.origQty || item.quantity || 0)
  const executed = Number(item.executedQty || item.executedQuantity || 0)
  if (!original) return '--'
  return `${Math.min(100, (executed / original) * 100).toFixed(1)}%`
}

function orderAmount(item) {
  if (Number.isFinite(Number(item.amount))) return Number(item.amount)
  const quote = Number(item.cummulativeQuoteQty || item.cumulativeQuoteQty || 0)
  if (quote > 0) return quote
  return Number(item.price || 0) * Number(item.origQty || item.quantity || 0)
}

function orderTrigger(item) {
  return item.triggerCondition || item.stopPrice || item.trailingDelta || item.trailingTime || '--'
}

function orderSor(item) {
  return item.sor || item.usedSor || item.workingFloor === 'SOR' ? '是' : '否'
}

function orderTakeProfitStopLoss(item) {
  if (item.takeProfitStopLoss) return item.takeProfitStopLoss
  const values = [item.stopPrice, item.trailingDelta].filter(Boolean)
  return values.length ? values.join(' / ') : '--'
}

function tradeSide(item) {
  if (item.isBuyer === true) return 'BUY'
  if (item.isBuyer === false) return 'SELL'
  return item.side || '--'
}

function applyInitialViewFromUrl() {
  const params = new URLSearchParams(window.location.search)
  const requestedView = params.get('view')
  const requestedSymbol = params.get('symbol')
  const requestedOrderTab = params.get('orderTab')

  if (navItems.some((item) => item.id === requestedView)) {
    activeView.value = requestedView
  }
  if (requestedSymbol) {
    const normalized = requestedSymbol.trim().toUpperCase()
    if (normalized) {
      symbol.value = normalized
      orderForm.symbol = normalized
    }
  }
  if (orderTabs.some((tab) => tab.id === requestedOrderTab)) {
    activeOrderTab.value = requestedOrderTab
  }
}
</script>

<template>
  <div class="min-h-screen text-slate-900">
    <header v-if="activeView === 'market'" class="market-topbar">
      <div class="flex min-w-0 flex-wrap items-center gap-3 sm:gap-4 lg:gap-6">
        <div class="flex items-center gap-2 text-xl font-bold text-amber-500 sm:text-2xl">
          <span class="text-2xl sm:text-3xl">◆</span>
          <span>币安</span>
        </div>
        <span class="rounded-sm bg-amber-400 px-2 py-1 text-[10px] font-bold text-white">DEMO TRADING</span>
        <button class="text-sm font-semibold text-amber-500 sm:text-base" @click="activeView = 'market'">现货</button>
        <button class="text-sm font-semibold text-slate-900 hover:text-amber-500 sm:inline sm:text-base" @click="activeView = 'futures'">合约</button>
      </div>
      <div class="flex items-center gap-3 lg:gap-5">
        <button class="flex items-center gap-2 rounded-md bg-slate-100 px-2.5 py-1.5 text-xs font-semibold sm:px-4 sm:py-2 sm:text-sm" @click="activeView = 'dashboard'">
          <LogOut class="h-3.5 w-3.5 sm:h-4 sm:w-4" />
          返回实盘
        </button>
        <button
          v-for="action in marketTopActions"
          :key="action.id"
          class="market-icon-button"
          :title="action.label"
        >
          <component :is="action.icon" class="market-icon" />
        </button>
        <button class="market-icon-button" :title="theme === 'dark' ? '亮色主题' : '暗色主题'" @click="toggleTheme">
          <Moon v-if="theme === 'dark'" class="market-icon" />
          <SunMedium v-else class="market-icon" />
        </button>
      </div>
    </header>

    <header v-else class="border-b border-line bg-white/95">
      <div class="flex min-h-16 items-center justify-between gap-3 px-4 sm:px-6">
        <div class="flex min-w-0 items-center gap-3">
          <div class="flex h-10 w-10 shrink-0 items-center justify-center border border-emerald-600 bg-emerald-600 text-white">
            <Activity class="h-5 w-5" />
          </div>
          <div class="min-w-0">
            <div class="truncate text-base font-semibold leading-5">Liang Trading Workbench</div>
            <div class="mt-1 flex flex-wrap items-center gap-2 text-xs text-slate-500">
              <span class="border border-amber-soft bg-amber-50 px-2 py-0.5 font-semibold text-amber-soft">BINANCE DEMO</span>
              <span class="truncate">{{ health?.baseUrl || 'API 未连接' }}</span>
            </div>
          </div>
        </div>
        <nav class="hidden items-center gap-1 xl:flex">
          <button
            v-for="item in navItems"
            :key="item.id"
            class="h-9 border px-3 text-sm font-semibold transition"
            :class="activeView === item.id ? 'border-emerald-500 bg-emerald-50 text-emerald-800' : 'border-transparent text-slate-700 hover:bg-slate-50'"
            @click="activeView = item.id"
          >
            {{ item.label }}
          </button>
        </nav>
        <div class="flex shrink-0 items-center gap-2">
          <input v-model="symbol" class="field hidden w-32 sm:block" @keyup.enter="loadTicker" />
          <button class="btn" :disabled="loading.ticker" @click="refreshAll">
            <RefreshCw class="h-4 w-4" />
            刷新
          </button>
          <button class="btn" :title="theme === 'dark' ? '亮色主题' : '暗色主题'" @click="toggleTheme">
            <Moon v-if="theme === 'dark'" class="h-4 w-4" />
            <SunMedium v-else class="h-4 w-4" />
          </button>
        </div>
      </div>
    </header>

    <SpotWorkbench v-if="activeView === 'market'" @symbol-change="onSpotSymbol" />

    <div
      v-else
      class="grid min-h-[calc(100vh-65px)] min-w-0 grid-cols-1 overflow-x-hidden lg:grid-cols-[220px_1fr_320px]"
    >
      <aside class="min-w-0 border-b border-line bg-ink-950 lg:border-b-0 lg:border-r">
        <nav class="flex gap-2 overflow-x-auto p-3 lg:block lg:space-y-2">
          <button
            v-for="item in navItems"
            :key="item.id"
            class="flex h-11 min-w-24 items-center gap-3 border px-3 text-left text-sm font-semibold transition lg:w-full"
            :class="activeView === item.id ? 'border-emerald-500 bg-emerald-50 text-emerald-800' : 'border-transparent text-slate-600 hover:border-line hover:bg-white hover:text-slate-900'"
            @click="activeView = item.id"
          >
            <component :is="item.icon" class="h-4 w-4 shrink-0" />
            {{ item.label }}
          </button>
        </nav>
      </aside>

      <main class="min-w-0 space-y-4 p-4 sm:p-6">
        <div v-if="error" class="flex items-start gap-3 border border-rose-200 bg-rose-50 p-3 text-sm text-rose-700">
          <AlertTriangle class="mt-0.5 h-4 w-4 shrink-0" />
          <span>{{ error }}</span>
        </div>

        <section v-if="activeView === 'dashboard'" class="space-y-4">
          <div class="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
            <div class="panel p-4">
              <div class="metric-label">BTCUSDT</div>
              <div class="metric-value mt-3">{{ formatNumber(tickerPrice, 2) }}</div>
              <div class="mt-2 text-xs text-slate-500">Demo 行情价格</div>
            </div>
            <div class="panel p-4">
              <div class="metric-label">非零资产</div>
              <div class="metric-value mt-3">{{ nonzeroBalanceCount }}</div>
              <div class="mt-2 text-xs text-slate-500">Demo 账户余额</div>
            </div>
            <div class="panel p-4">
              <div class="metric-label">最近净收益</div>
              <div class="metric-value mt-3" :class="pnlClass">{{ formatNumber(reportSummary?.final_equity, 6) }}</div>
              <div class="mt-2 text-xs text-slate-500">按市值计价 USDT</div>
            </div>
            <div class="panel p-4">
              <div class="metric-label">当前委托</div>
              <div class="metric-value mt-3">{{ openOrders.length }}</div>
              <div class="mt-2 text-xs text-slate-500">仅 Demo 环境</div>
            </div>
          </div>

          <div class="grid gap-4 xl:grid-cols-[1.4fr_1fr]">
            <section class="panel p-4">
              <div class="mb-4 flex items-center justify-between">
                <h2 class="text-sm font-semibold text-slate-900">最近回测报告</h2>
                <button class="btn h-8" @click="loadReports">
                  <FileText class="h-4 w-4" />
                  扫描
                </button>
              </div>
              <div class="overflow-x-auto">
                <table class="w-full min-w-[560px] text-left text-sm">
                  <thead class="text-xs uppercase text-slate-500">
                    <tr>
                      <th class="border-b border-line py-2">文件</th>
                      <th class="border-b border-line py-2">类型</th>
                      <th class="border-b border-line py-2">大小</th>
                      <th class="border-b border-line py-2">时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr
                      v-for="report in reports.slice(0, 6)"
                      :key="report.path"
                      class="cursor-pointer text-slate-700 hover:bg-emerald-50"
                      @click="selectReport(report)"
                    >
                      <td class="border-b border-line py-2 font-mono text-xs">{{ report.name }}</td>
                      <td class="border-b border-line py-2">{{ report.kind }}</td>
                      <td class="border-b border-line py-2">{{ formatNumber(report.bytes, 0) }} B</td>
                      <td class="border-b border-line py-2">{{ formatTime(report.modified) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </section>

            <section class="panel p-4">
              <h2 class="mb-4 text-sm font-semibold">策略摘要</h2>
              <dl class="grid grid-cols-2 gap-3 text-sm">
                <div>
                  <dt class="metric-label">记录数</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ reportSummary?.records ?? '--' }}</dd>
                </div>
                <div>
                  <dt class="metric-label">交易笔数</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ reportSummary?.num_trades ?? '--' }}</dd>
                </div>
                <div>
                  <dt class="metric-label">期末持仓</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ formatNumber(reportSummary?.final_position, 8) }}</dd>
                </div>
                <div>
                  <dt class="metric-label">手续费</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ formatNumber(reportSummary?.final_fee, 6) }}</dd>
                </div>
                <div>
                  <dt class="metric-label">权益</dt>
                  <dd class="mt-1 font-mono" :class="pnlClass">{{ formatNumber(reportSummary?.final_equity, 6) }}</dd>
                </div>
                <div>
                  <dt class="metric-label">回撤</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ formatNumber(reportSummary?.max_drawdown, 6) }}</dd>
                </div>
                <div>
                  <dt class="metric-label">胜率</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ formatPercent(reportSummary?.win_rate) }}</dd>
                </div>
                <div>
                  <dt class="metric-label">单笔盈亏</dt>
                  <dd class="mt-1 font-mono text-slate-900">{{ formatNumber(reportSummary?.pnl_per_trade, 8) }}</dd>
                </div>
              </dl>
            </section>
          </div>
        </section>

        <section v-if="activeView === 'backtests'">
          <BacktestWorkbench />
        </section>

        <section v-if="activeView === 'futures'">
          <FuturesWorkbench />
        </section>

        <section v-if="activeView === 'orders'" class="grid gap-4 xl:grid-cols-[420px_minmax(0,1fr)]">
          <form class="panel space-y-3 p-4" @submit.prevent="testOrder">
            <div class="flex items-center justify-between">
              <h2 class="text-sm font-semibold">Demo 订单</h2>
              <span class="border border-amber-soft bg-amber-50 px-2 py-1 text-xs font-semibold text-amber-soft">DEMO ONLY</span>
            </div>
            <div class="grid grid-cols-2 gap-3">
              <label class="block text-sm">
                <span class="metric-label">Symbol</span>
                <input v-model="orderForm.symbol" class="field mt-2" />
              </label>
              <label class="block text-sm">
                <span class="metric-label">Side</span>
                <select v-model="orderForm.side" class="field mt-2">
                  <option>BUY</option>
                  <option>SELL</option>
                </select>
              </label>
              <label class="block text-sm">
                <span class="metric-label">Type</span>
                <select v-model="orderForm.type" class="field mt-2">
                  <option>MARKET</option>
                  <option>LIMIT</option>
                  <option>LIMIT_MAKER</option>
                </select>
              </label>
              <label class="block text-sm">
                <span class="metric-label">Time in force</span>
                <select v-model="orderForm.timeInForce" class="field mt-2">
                  <option value="">None</option>
                  <option>GTC</option>
                  <option>IOC</option>
                  <option>FOK</option>
                </select>
              </label>
              <label class="block text-sm">
                <span class="metric-label">Quantity</span>
                <input v-model="orderForm.quantity" type="number" :step="quantityStepSize" :min="minOrderQuantity || undefined" class="field mt-2" />
              </label>
              <label class="block text-sm">
                <span class="metric-label">Quote amount</span>
                <input v-model="orderForm.quoteOrderQty" type="number" :step="quoteAmountStep" :min="minOrderNotional || undefined" class="field mt-2" />
              </label>
            </div>
            <label class="block text-sm">
              <span class="metric-label">Limit price</span>
              <input v-model="orderForm.price" type="number" :step="priceTickSize" class="field mt-2" />
            </label>
            <label class="flex items-center gap-2 border border-amber-200 bg-amber-50 p-3 text-sm text-slate-700">
              <input v-model="orderForm.confirm" type="checkbox" class="h-4 w-4" />
              我确认这是 Binance demo-api 订单，不是主网实盘。
            </label>
            <div class="grid grid-cols-2 gap-3">
              <button class="btn" type="submit" :disabled="loading.order">校验订单</button>
              <button class="btn btn-danger" type="button" :disabled="loading.order || !orderForm.confirm" @click="placeDemoOrder">
                提交 Demo
              </button>
            </div>
            <button class="btn btn-danger w-full" type="button" :disabled="loading.order || !orderForm.confirm || !openOrders.length" @click="cancelAllOpenOrders">
              全撤
            </button>
            <pre class="max-h-52 overflow-auto border border-line bg-slate-50 p-3 text-xs text-slate-700">{{ orderResult || '暂无响应' }}</pre>
          </form>

          <section class="panel min-w-0 p-4">
            <div v-if="orderError && activeOrderTab !== 'funds'" class="mb-4 flex items-start gap-3 border border-amber-200 bg-amber-50 p-3 text-sm text-amber-soft">
              <AlertTriangle class="mt-0.5 h-4 w-4 shrink-0" />
              <span>{{ orderError }}</span>
            </div>
            <div class="mb-4 flex flex-col gap-3 xl:flex-row xl:items-center xl:justify-between">
              <div class="flex flex-wrap gap-2">
                <button
                  v-for="tab in orderTabs"
                  :key="tab.id"
                  class="btn h-9 px-2 text-xs"
                  :class="activeOrderTab === tab.id ? 'border-emerald-600 bg-emerald-600 text-white hover:border-emerald-700 hover:bg-emerald-700 hover:text-white' : ''"
                  @click="activeOrderTab = tab.id"
                >
                  {{ tab.label }}
                </button>
              </div>
              <button class="btn h-9" :disabled="loading.orders" @click="loadOrderWorkbench">
                <RefreshCw class="h-4 w-4" />
                刷新
              </button>
            </div>

            <div v-if="activeOrderTab === 'open'" class="overflow-x-auto">
              <table class="w-full min-w-[1120px] text-left text-xs">
                <thead class="text-[11px] uppercase text-slate-500">
                  <tr>
                    <th class="border-b border-line py-2">日期</th>
                    <th class="border-b border-line py-2">交易对</th>
                    <th class="border-b border-line py-2">类型</th>
                    <th class="border-b border-line py-2">方向</th>
                    <th class="border-b border-line py-2 text-right">价格</th>
                    <th class="border-b border-line py-2 text-right">数量</th>
                    <th class="border-b border-line py-2 text-right">单笔冰山单数量</th>
                    <th class="border-b border-line py-2 text-right">完成度</th>
                    <th class="border-b border-line py-2 text-right">金额</th>
                    <th class="border-b border-line py-2">触发条件</th>
                    <th class="border-b border-line py-2">SOR</th>
                    <th class="border-b border-line py-2">止盈/止损</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in openOrders" :key="item.orderId || item.clientOrderId" class="text-slate-700">
                    <td class="border-b border-line py-2">{{ formatDateTimeMs(orderTimestamp(item)) }}</td>
                    <td class="border-b border-line py-2 font-mono">{{ item.symbol }}</td>
                    <td class="border-b border-line py-2">{{ item.type || '--' }}</td>
                    <td class="border-b border-line py-2" :class="item.side === 'BUY' ? 'text-emerald-700' : 'text-rose-700'">{{ item.side || '--' }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatPrice(item.price) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.quantity, 8) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.icebergQuantity, 8) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ orderFilledPercent(item) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(orderAmount(item), 4) }}</td>
                    <td class="border-b border-line py-2">{{ orderTrigger(item) }}</td>
                    <td class="border-b border-line py-2">{{ orderSor(item) }}</td>
                    <td class="border-b border-line py-2">{{ orderTakeProfitStopLoss(item) }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-if="!openOrders.length" class="border-t border-line py-4 text-center text-sm text-slate-500">暂无当前委托。</div>
            </div>

            <div v-else-if="activeOrderTab === 'history'" class="overflow-x-auto">
              <table class="w-full min-w-[920px] text-left text-xs">
                <thead class="text-[11px] uppercase text-slate-500">
                  <tr>
                    <th class="border-b border-line py-2">日期</th>
                    <th class="border-b border-line py-2">交易对</th>
                    <th class="border-b border-line py-2">类型</th>
                    <th class="border-b border-line py-2">方向</th>
                    <th class="border-b border-line py-2">状态</th>
                    <th class="border-b border-line py-2 text-right">价格</th>
                    <th class="border-b border-line py-2 text-right">数量</th>
                    <th class="border-b border-line py-2 text-right">完成度</th>
                    <th class="border-b border-line py-2 text-right">金额</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in orderHistory" :key="item.orderId || item.clientOrderId" class="text-slate-700">
                    <td class="border-b border-line py-2">{{ formatDateTimeMs(orderTimestamp(item)) }}</td>
                    <td class="border-b border-line py-2 font-mono">{{ item.symbol }}</td>
                    <td class="border-b border-line py-2">{{ item.type || '--' }}</td>
                    <td class="border-b border-line py-2" :class="item.side === 'BUY' ? 'text-emerald-700' : 'text-rose-700'">{{ item.side || '--' }}</td>
                    <td class="border-b border-line py-2">{{ item.status || '--' }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatPrice(item.price) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.quantity, 8) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ orderFilledPercent(item) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(orderAmount(item), 4) }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-if="!orderHistory.length" class="border-t border-line py-4 text-center text-sm text-slate-500">暂无历史委托。</div>
            </div>

            <div v-else-if="activeOrderTab === 'assets'" class="overflow-x-auto">
              <table class="w-full min-w-[560px] text-left text-sm">
                <thead class="text-xs uppercase text-slate-500">
                  <tr>
                    <th class="border-b border-line py-2">持有币种</th>
                    <th class="border-b border-line py-2 text-right">可用</th>
                    <th class="border-b border-line py-2 text-right">冻结</th>
                    <th class="border-b border-line py-2 text-right">合计</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in balances" :key="item.asset" class="text-slate-700">
                    <td class="border-b border-line py-2 font-mono">{{ item.asset }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.free, 8) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.locked, 8) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(Number(item.free || 0) + Number(item.locked || 0), 8) }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-if="!balances.length" class="border-t border-line py-4 text-center text-sm text-slate-500">暂无持有币种。</div>
            </div>

            <div v-else-if="activeOrderTab === 'trades'" class="overflow-x-auto">
              <table class="w-full min-w-[860px] text-left text-xs">
                <thead class="text-[11px] uppercase text-slate-500">
                  <tr>
                    <th class="border-b border-line py-2">日期</th>
                    <th class="border-b border-line py-2">交易对</th>
                    <th class="border-b border-line py-2">方向</th>
                    <th class="border-b border-line py-2 text-right">价格</th>
                    <th class="border-b border-line py-2 text-right">数量</th>
                    <th class="border-b border-line py-2 text-right">金额</th>
                    <th class="border-b border-line py-2 text-right">手续费</th>
                    <th class="border-b border-line py-2">订单ID</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="item in tradeHistory" :key="item.id" class="text-slate-700">
                    <td class="border-b border-line py-2">{{ formatDateTimeMs(item.date) }}</td>
                    <td class="border-b border-line py-2 font-mono">{{ item.symbol || orderForm.symbol }}</td>
                    <td class="border-b border-line py-2" :class="tradeSide(item) === 'BUY' ? 'text-emerald-700' : 'text-rose-700'">{{ tradeSide(item) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatPrice(item.price) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.quantity, 8) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.amount, 4) }}</td>
                    <td class="border-b border-line py-2 text-right font-mono">{{ formatNumber(item.commission, 8) }} {{ item.commissionAsset }}</td>
                    <td class="border-b border-line py-2 font-mono">{{ item.orderId || '--' }}</td>
                  </tr>
                </tbody>
              </table>
              <div v-if="!tradeHistory.length" class="border-t border-line py-4 text-center text-sm text-slate-500">暂无历史成交。</div>
            </div>

            <div v-else class="space-y-4">
              <div class="grid gap-3 md:grid-cols-3">
                <div v-for="(total, asset) in fundPool.totals" :key="asset" class="border border-line bg-ink-950 p-3">
                  <div class="metric-label">{{ asset }}</div>
                  <div class="metric-value mt-2">{{ formatNumber(total.total, 4) }}</div>
                  <div class="mt-2 text-xs text-slate-500">可用 {{ formatNumber(total.available, 4) }} / 预留 {{ formatNumber(total.reserved, 4) }}</div>
                </div>
              </div>
              <div class="overflow-x-auto">
                <table class="w-full min-w-[880px] text-left text-xs">
                  <thead class="text-[11px] uppercase text-slate-500">
                    <tr>
                      <th class="border-b border-line py-2">资金池</th>
                      <th class="border-b border-line py-2">资产</th>
                      <th class="border-b border-line py-2 text-right">可用</th>
                      <th class="border-b border-line py-2 text-right">预留</th>
                      <th class="border-b border-line py-2 text-right">目标%</th>
                      <th class="border-b border-line py-2">备注</th>
                      <th class="border-b border-line py-2"></th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr v-for="item in fundPool.items" :key="item.id">
                      <td class="border-b border-line py-2"><input v-model="item.name" class="field h-8" /></td>
                      <td class="border-b border-line py-2"><input v-model="item.asset" class="field h-8 uppercase" /></td>
                      <td class="border-b border-line py-2"><input v-model.number="item.available" type="number" min="0" step="0.00000001" class="field h-8 text-right" /></td>
                      <td class="border-b border-line py-2"><input v-model.number="item.reserved" type="number" min="0" step="0.00000001" class="field h-8 text-right" /></td>
                      <td class="border-b border-line py-2"><input v-model.number="item.targetPercent" type="number" min="0" max="100" step="0.01" class="field h-8 text-right" /></td>
                      <td class="border-b border-line py-2"><input v-model="item.note" class="field h-8" /></td>
                      <td class="border-b border-line py-2 text-right"><button class="btn h-8" @click="removeFundPoolItem(item.id)">删除</button></td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div class="flex flex-wrap gap-2">
                <button class="btn" @click="addFundPoolItem">新增资金池</button>
                <button class="btn btn-primary" :disabled="loading.orders" @click="saveFundPool">保存资金池</button>
              </div>
            </div>
          </section>
        </section>

        <section v-if="activeView === 'settings'" class="grid gap-4 xl:grid-cols-2">
          <section class="panel p-4">
            <h2 class="mb-4 text-sm font-semibold">环境</h2>
            <dl class="space-y-3 text-sm">
              <div class="flex justify-between gap-4">
                <dt class="text-slate-500">API</dt>
                <dd class="font-mono">{{ health?.baseUrl || '--' }}</dd>
              </div>
              <div class="flex justify-between gap-4">
                <dt class="text-slate-500">Credentials</dt>
                <dd :class="credentialsReady ? 'text-emerald-700' : 'text-amber-soft'">
                  {{ credentialsReady ? 'Ready' : 'Missing / partial' }}
                </dd>
              </div>
            </dl>
          </section>
          <section class="panel p-4">
            <h2 class="mb-4 text-sm font-semibold">默认参数</h2>
            <div class="grid grid-cols-2 gap-3">
              <label>
                <span class="metric-label">Tick size</span>
                <input v-model.number="backtestForm.tickSize" class="field mt-2" type="number" step="0.01" />
              </label>
              <label>
                <span class="metric-label">Lot size</span>
                <input v-model.number="backtestForm.lotSize" class="field mt-2" type="number" step="0.00001" />
              </label>
              <label>
                <span class="metric-label">Taker 吃单费率</span>
                <input v-model.number="backtestForm.takerFee" class="field mt-2" type="number" step="0.0001" min="0" />
                <span class="mt-1 block text-xs text-slate-500">{{ formatPercent(backtestForm.takerFee) }}</span>
              </label>
              <label>
                <span class="metric-label">Maker 挂单费率</span>
                <input v-model.number="backtestForm.makerFee" class="field mt-2" type="number" step="0.0001" min="0" />
                <span class="mt-1 block text-xs text-slate-500">{{ formatPercent(backtestForm.makerFee) }}</span>
              </label>
            </div>
          </section>
        </section>
      </main>

      <aside class="min-w-0 border-t border-line bg-ink-950 p-4 lg:border-l lg:border-t-0">
        <div class="space-y-4">
          <section class="panel p-4">
            <div class="mb-3 flex items-center gap-2">
              <Server class="h-4 w-4 text-emerald-600" />
              <h2 class="text-sm font-semibold">连接状态</h2>
            </div>
            <div class="space-y-2 text-sm">
              <div class="flex justify-between">
                <span class="text-slate-500">API</span>
                <span class="text-emerald-700">{{ health?.status || 'unknown' }}</span>
              </div>
              <div class="flex justify-between">
                <span class="text-slate-500">Keys</span>
                <span :class="credentialsReady ? 'text-emerald-700' : 'text-amber-soft'">{{ credentialsReady ? 'ready' : 'missing' }}</span>
              </div>
            </div>
          </section>

          <section class="panel p-4">
            <div class="mb-3 flex items-center gap-2">
              <Wallet class="h-4 w-4 text-emerald-600" />
              <h2 class="text-sm font-semibold">余额</h2>
            </div>
            <div class="space-y-2">
              <div v-for="item in balances.slice(0, 8)" :key="item.asset" class="flex justify-between gap-3 text-sm">
                <span class="text-slate-700">{{ item.asset }}</span>
                <span class="font-mono text-slate-900">{{ formatNumber(item.free, 8) }}</span>
              </div>
              <div v-if="!balances.length" class="text-sm text-slate-500">暂无可显示余额</div>
            </div>
          </section>

          <section class="panel p-4">
            <h2 class="mb-3 text-sm font-semibold">风险提示</h2>
            <p class="text-sm leading-6 text-slate-600">
              当前工作台仅面向 Binance demo API 和本地回测数据。网页不会接入主网实盘；提交订单前必须勾选 demo 确认。
            </p>
            <div class="mt-3 text-xs text-slate-500">Total free fields: {{ formatNumber(totalFreeAssets, 4) }}</div>
          </section>
        </div>
      </aside>
    </div>
  </div>
</template>

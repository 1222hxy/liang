<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { displayStrategyName } from './backtestDisplay'
import ExecutionModelPanel from './ExecutionModelPanel.vue'
import { createLiquidityPreviewConfig } from './liquidityPreview'

const form = defineModel('form', { type: Object, required: true })

const props = defineProps({
  strategies: { type: Array, default: () => [] },
  presets: { type: Array, default: () => [] },
  datasets: { type: Array, default: () => [] },
  running: Boolean,
})

const FALLBACK_CARDS = [
  { value: 'trend-follow', label: '趋势跟随', market: 'spot' },
  { value: 'mean-reversion', label: '均值回归', market: 'spot' },
  { value: 'breakout-swing', label: '突破波段', market: 'spot' },
  { value: 'macd-momentum', label: 'MACD 动量', market: 'spot' },
]

const strategyCards = computed(() => {
  if (!props.presets.length) return FALLBACK_CARDS
  return props.presets.map((p) => ({
    value: p.id,
    label: p.name || p.id,
    market: p.market || 'spot',
    interface: p.interface || '',
  }))
})

const emit = defineEmits(['run'])

const stepIndex = ref(0)
const executionMode = ref('current')
const liquidityPreview = ref(createLiquidityPreviewConfig())
const l1Execution = reactive({
  submitLatencyMs: 0,
  cancelLatencyMs: 0,
  visibleQueueMultiplier: 1,
  positionMode: 'one_way',
})
const extra = reactive({
  quoteCurrency: 'USDT',
  maxPositionPercent: 0.2,
  maxTotalExposurePercent: 1,
  allowFullPosition: false,
  allowAddPosition: false,
  feeCurrencyMode: 'quote',
  minimumFee: 0,
  slippageModel: 'percent',
  buySlippageRate: 0.0005,
  sellSlippageRate: 0.0005,
  minimumOrderNotional: 5,
  pricePrecision: 2,
  quantityPrecision: 6,
  signalPriceModel: 'current_close',
  fillPriceModel: 'next_open',
  executionDelayBars: 1,
  orderType: 'market',
  allowPartialFill: false,
  volumeLimitPercent: 0.1,
  rejectOnInsufficientLiquidity: true,
  stopLossPercent: 0.014,
  takeProfitPercent: 0.032,
  trailingStopPercent: '',
  maxDrawdownStopPercent: '',
  maxConsecutiveLosses: '',
  dailyLossLimitPercent: '',
})

const steps = [
  { id: 'strategy', label: '选择策略' },
  { id: 'data', label: '选择数据' },
  { id: 'capital', label: '资金仓位' },
  { id: 'cost', label: '手续费滑点' },
  { id: 'execution', label: '成交模型' },
  { id: 'risk', label: '风控参数' },
  { id: 'snapshot', label: '确认快照' },
]

const activeStep = computed(() => steps[stepIndex.value])
const isLiquidityPreview = computed(() => executionMode.value === 'virtual-liquidity')
const isL1Observed = computed(() => executionMode.value === 'l1-observed')
const selectedStrategy = computed(() => form.value.strategyId === 'all' ? 'trend-follow' : form.value.strategyId)
const selectedDataset = computed(() => props.datasets.find((item) => item.path === form.value.dataPath) || null)
const selectedStrategyCard = computed(() => strategyCards.value.find((item) => item.value === selectedStrategy.value) || null)
const l1CanRun = computed(() => !isL1Observed.value || (
  selectedDataset.value?.kind === 'l1-parquet'
  && selectedDataset.value?.status === 'Ready'
  && selectedStrategyCard.value?.interface === 'runtime'
))

watch(executionMode, (value) => {
  if (value !== 'l1-observed') return
  const dataset = props.datasets.find((item) => item.kind === 'l1-parquet' && item.status === 'Ready')
  if (dataset) {
    form.value.dataPath = dataset.path
    form.value.symbol = dataset.symbol || form.value.symbol
    form.value.interval = dataset.interval === 'tick' ? '1m' : (dataset.interval || form.value.interval)
    if (dataset.firstTime) form.value.startDate = new Date(Number(dataset.firstTime) * 1000).toISOString().slice(0, 10)
    if (dataset.lastTime) form.value.endDate = new Date(Number(dataset.lastTime) * 1000).toISOString().slice(0, 10)
  }
  if (selectedStrategyCard.value?.interface !== 'runtime') {
    const runtime = strategyCards.value.find((item) => item.interface === 'runtime')
    if (runtime) form.value.strategyId = runtime.value
  }
})
const costWarnings = computed(() => {
  const warnings = []
  if (Number(form.value.makerFee) <= 0 || Number(form.value.takerFee) <= 0) {
    warnings.push('关闭手续费后，回测结果只能用于策略逻辑验证，不应作为正式研究结论。')
  }
  if (!isL1Observed.value && Number(extra.buySlippageRate) <= 0 && Number(extra.sellSlippageRate) <= 0) {
    warnings.push('关闭滑点会让成交价格过于理想化，可能高估策略表现。')
  }
  if (extra.maxPositionPercent > 0.5) {
    warnings.push('当前单笔仓位较高，回测结果可能对单次错误信号非常敏感。')
  }
  if (extra.allowFullPosition) {
    warnings.push('满仓模式会显著放大回撤风险，请谨慎使用。')
  }
  if (!isL1Observed.value && extra.fillPriceModel === 'current_close') {
    warnings.push('当前成交模型可能存在未来函数风险，建议使用下一根 K 线开盘价或带延迟的成交模型。')
  }
  if (isLiquidityPreview.value) {
    warnings.push('虚拟流动性目前是前端设计预览，参数不会提交到撮合后端。')
  }
  if (isL1Observed.value && !l1CanRun.value) {
    warnings.push('Observed L1 需要 Ready 的 L1 Parquet 数据集和 runtime 策略。')
  }
  return warnings
})

const snapshot = computed(() => {
  const value = {
    strategy: {
      strategyId: selectedStrategy.value,
      strategyName: displayStrategyName(selectedStrategy.value),
      strategyVersion: 'v1',
      strategyHash: 'ui-preview',
      params: {
        parameterSetId: form.value.parameterSetId,
      },
    },
    dataset: {
      datasetId: selectedDataset.value?.path || `${form.value.symbol}-${form.value.interval}`,
      datasetVersion: selectedDataset.value?.datasetVersion || selectedDataset.value?.modified || 'ui-preview',
      dataPath: selectedDataset.value?.path || '',
      exchange: isL1Observed.value ? 'Binance' : (form.value.useBinanceData ? 'Binance' : 'Local'),
      marketType: isL1Observed.value ? 'futures' : 'spot',
      symbol: isL1Observed.value ? (selectedDataset.value?.symbol || form.value.symbol) : form.value.symbol,
      timeframe: isL1Observed.value ? (selectedDataset.value?.interval || 'tick') : form.value.interval,
      dataSource: isL1Observed.value ? 'l1-parquet' : (form.value.useBinanceData ? 'binance-download' : 'mock'),
      startTime: form.value.startDate,
      endTime: form.value.endDate,
      startNs: isL1Observed.value ? selectedDataset.value?.startNs : undefined,
      endNs: isL1Observed.value ? selectedDataset.value?.endNs : undefined,
      dataQualityScore: selectedDataset.value?.qualityScore ?? (selectedDataset.value ? 100 : 92),
      missingBars: isL1Observed.value ? (selectedDataset.value?.gapCount || 0) : 0,
      duplicatedBars: 0,
      allowIncompleteData: false,
    },
    capital: {
      initialBalance: Number(form.value.initialCapital),
      quoteCurrency: extra.quoteCurrency,
      maxPositionPercent: extra.maxPositionPercent,
      maxTotalExposurePercent: extra.maxTotalExposurePercent,
      allowFullPosition: extra.allowFullPosition,
      allowAddPosition: extra.allowAddPosition,
    },
    cost: {
      makerFeeRate: Number(form.value.makerFee),
      takerFeeRate: Number(form.value.takerFee),
      feeCurrencyMode: extra.feeCurrencyMode,
      minimumFee: Number(extra.minimumFee),
      slippageModel: isL1Observed.value ? 'observed' : extra.slippageModel,
      buySlippageRate: isL1Observed.value ? 0 : Number(extra.buySlippageRate),
      sellSlippageRate: isL1Observed.value ? 0 : Number(extra.sellSlippageRate),
      minimumOrderNotional: Number(extra.minimumOrderNotional),
      minimumOrderQuantity: Number(form.value.lotSize),
      pricePrecision: Number(extra.pricePrecision),
      quantityPrecision: Number(extra.quantityPrecision),
    },
    execution: isL1Observed.value ? {
      matchingMode: 'l1_observed',
      fillPriceModel: 'observed_bbo_and_trade',
      executionDelayBars: 0,
      allowPartialFill: true,
      rejectOnInsufficientLiquidity: true,
      artificialSlippage: false,
      ...l1Execution,
    } : {
      signalPriceModel: extra.signalPriceModel,
      fillPriceModel: extra.fillPriceModel,
      executionDelayBars: Number(extra.executionDelayBars),
      orderType: extra.orderType,
      allowPartialFill: extra.allowPartialFill,
      volumeLimitPercent: Number(extra.volumeLimitPercent),
      rejectOnInsufficientLiquidity: extra.rejectOnInsufficientLiquidity,
    },
    risk: {
      stopLossPercent: optionalNumber(extra.stopLossPercent),
      takeProfitPercent: optionalNumber(extra.takeProfitPercent),
      trailingStopPercent: optionalNumber(extra.trailingStopPercent),
      maxDrawdownStopPercent: optionalNumber(extra.maxDrawdownStopPercent),
      maxConsecutiveLosses: optionalNumber(extra.maxConsecutiveLosses),
      dailyLossLimitPercent: optionalNumber(extra.dailyLossLimitPercent),
    },
  }
  if (isLiquidityPreview.value) {
    value.executionPreview = {
      status: 'frontend-preview',
      backendEnabled: false,
      fidelity: 'bar-shared-liquidity',
      ...liquidityPreview.value,
    }
  }
  return value
})

function optionalNumber(value) {
  if (value === '' || value === null || value === undefined) return null
  const number = Number(value)
  return Number.isFinite(number) ? number : null
}

function nextStep() {
  stepIndex.value = Math.min(stepIndex.value + 1, steps.length - 1)
}

function prevStep() {
  stepIndex.value = Math.max(stepIndex.value - 1, 0)
}

function runBacktest() {
  if (isLiquidityPreview.value || !l1CanRun.value) return
  emit('run', snapshot.value)
}
</script>

<template>
  <section class="wizard">
    <div class="wizard__top">
      <div>
        <h3>参数工作流</h3>
        <p>逐项锁定策略、数据、资金、成本、成交和风控参数。</p>
      </div>
      <div class="wizard__steps">
        <button
          v-for="(step, index) in steps"
          :key="step.id"
          class="wizard__step"
          :class="index === stepIndex ? 'wizard__step--active' : index < stepIndex ? 'wizard__step--done' : ''"
          @click="stepIndex = index"
        >
          <span>{{ index + 1 }}</span>{{ step.label }}
        </button>
      </div>
    </div>

    <div class="wizard__body">
      <div v-if="activeStep.id === 'strategy'" class="wizard__section">
        <h4>策略</h4>
        <div class="wizard__cards">
          <button
            v-for="item in strategyCards"
            :key="item.value"
            class="wizard__card"
            :class="selectedStrategy === item.value ? 'wizard__card--active' : ''"
            @click="form.strategyId = item.value"
          >
            <strong>{{ item.label }}</strong>
            <span>{{ (item.market || 'spot') === 'futures' ? '合约' : '现货' }}{{ item.interface ? ' · ' + item.interface : '' }} · 参数集 {{ form.parameterSetId === 'all' ? '默认' : form.parameterSetId }}</span>
          </button>
        </div>
        <label class="wizard__field">
          <span>参数集</span>
          <select v-model="form.parameterSetId">
            <option value="all">默认参数</option>
            <option value="balanced">均衡</option>
            <option value="tight">紧凑</option>
            <option value="wide">宽松</option>
          </select>
        </label>
      </div>

      <div v-else-if="activeStep.id === 'data'" class="wizard__section">
        <h4>历史数据</h4>
        <div class="wizard__grid">
          <label class="wizard__field"><span>本地数据集</span><select v-model="form.dataPath"><option value="">自动 / Mock</option><option v-for="item in datasets" :key="item.path" :value="item.path">{{ item.name }} · {{ item.status }}</option></select></label>
          <label class="wizard__field"><span>交易对</span><input v-model="form.symbol" /></label>
          <label class="wizard__field"><span>K 线周期</span><select v-model="form.interval"><option>1m</option><option>5m</option><option>15m</option><option>1h</option><option>4h</option><option>1d</option></select></label>
          <label class="wizard__field"><span>开始日期</span><input v-model="form.startDate" type="date" /></label>
          <label class="wizard__field"><span>结束日期</span><input v-model="form.endDate" type="date" /></label>
        </div>
        <label class="wizard__toggle"><input v-model="form.useBinanceData" type="checkbox" />优先使用 Binance 公共数据</label>
        <div class="wizard__notice">Data Quality: {{ selectedDataset ? '100.0%' : '92.0%' }} · Status: {{ selectedDataset ? 'Ready' : 'Mock / Preview' }}</div>
      </div>

      <div v-else-if="activeStep.id === 'capital'" class="wizard__section">
        <h4>资金与仓位</h4>
        <div class="wizard__grid">
          <label class="wizard__field"><span>初始资金</span><input v-model.number="form.initialCapital" type="number" /></label>
          <label class="wizard__field"><span>计价货币</span><select v-model="extra.quoteCurrency"><option>USDT</option><option>USDC</option></select></label>
          <label class="wizard__field"><span>单笔最大仓位</span><input v-model.number="extra.maxPositionPercent" type="number" step="0.01" /></label>
          <label class="wizard__field"><span>最大总仓位</span><input v-model.number="extra.maxTotalExposurePercent" type="number" step="0.01" /></label>
        </div>
        <label class="wizard__toggle"><input v-model="extra.allowFullPosition" type="checkbox" />允许满仓</label>
        <label class="wizard__toggle"><input v-model="extra.allowAddPosition" type="checkbox" />允许加仓</label>
      </div>

      <div v-else-if="activeStep.id === 'cost'" class="wizard__section">
        <h4>手续费与滑点</h4>
        <div class="wizard__grid">
          <label class="wizard__field"><span>Maker 手续费</span><input v-model.number="form.makerFee" type="number" step="0.0001" /></label>
          <label class="wizard__field"><span>Taker 手续费</span><input v-model.number="form.takerFee" type="number" step="0.0001" /></label>
          <label class="wizard__field"><span>买入滑点</span><input v-model.number="extra.buySlippageRate" type="number" step="0.0001" /></label>
          <label class="wizard__field"><span>卖出滑点</span><input v-model.number="extra.sellSlippageRate" type="number" step="0.0001" /></label>
          <label class="wizard__field"><span>最小下单金额</span><input v-model.number="extra.minimumOrderNotional" type="number" /></label>
          <label class="wizard__field"><span>滑点模型</span><select v-model="extra.slippageModel"><option value="percent">百分比滑点</option><option value="fixed">固定金额滑点</option><option value="volume_based">成交量估算</option></select></label>
        </div>
        <div class="wizard__estimate">假设交易 100 次、每次 1000 USDT，预估总成本约 {{ ((Number(form.makerFee) + Number(extra.buySlippageRate)) * 100000).toFixed(2) }} USDT。</div>
      </div>

      <div v-else-if="activeStep.id === 'execution'" class="wizard__section">
        <h4>成交模型</h4>
        <ExecutionModelPanel v-model:mode="executionMode" v-model:model="liquidityPreview" v-model:l1="l1Execution" />
        <div v-if="executionMode === 'current'" class="wizard__grid">
          <label class="wizard__field"><span>信号触发价格</span><select v-model="extra.signalPriceModel"><option value="current_close">当前 K 线收盘价</option><option value="next_open">下一根 K 线开盘价</option></select></label>
          <label class="wizard__field"><span>实际成交价格</span><select v-model="extra.fillPriceModel"><option value="next_open">下一根 K 线开盘价</option><option value="next_close">下一根 K 线收盘价</option><option value="current_close">当前 K 线收盘价</option><option value="vwap">VWAP</option></select></label>
          <label class="wizard__field"><span>成交延迟 K 线数</span><input v-model.number="extra.executionDelayBars" type="number" /></label>
          <label class="wizard__field"><span>单笔成交量上限</span><input v-model.number="extra.volumeLimitPercent" type="number" step="0.01" /></label>
        </div>
        <template v-if="executionMode === 'current'">
          <label class="wizard__toggle"><input v-model="extra.allowPartialFill" type="checkbox" />允许部分成交</label>
          <label class="wizard__toggle"><input v-model="extra.rejectOnInsufficientLiquidity" type="checkbox" />流动性不足时拒单</label>
        </template>
      </div>

      <div v-else-if="activeStep.id === 'risk'" class="wizard__section">
        <h4>风控参数</h4>
        <div class="wizard__grid">
          <label class="wizard__field"><span>单笔止损</span><input v-model="extra.stopLossPercent" type="number" step="0.001" /></label>
          <label class="wizard__field"><span>单笔止盈</span><input v-model="extra.takeProfitPercent" type="number" step="0.001" /></label>
          <label class="wizard__field"><span>移动止损</span><input v-model="extra.trailingStopPercent" type="number" step="0.001" placeholder="Disabled" /></label>
          <label class="wizard__field"><span>最大回撤停止</span><input v-model="extra.maxDrawdownStopPercent" type="number" step="0.001" placeholder="Disabled" /></label>
          <label class="wizard__field"><span>最大连续亏损</span><input v-model="extra.maxConsecutiveLosses" type="number" placeholder="Disabled" /></label>
          <label class="wizard__field"><span>每日最大亏损</span><input v-model="extra.dailyLossLimitPercent" type="number" step="0.001" placeholder="Disabled" /></label>
        </div>
      </div>

      <div v-else class="wizard__section">
        <h4>参数快照</h4>
        <div v-if="costWarnings.length" class="wizard__warnings">
          <div v-for="warning in costWarnings" :key="warning">{{ warning }}</div>
        </div>
        <div class="wizard__snapshot">
          <div><span>策略</span><strong>{{ snapshot.strategy.strategyName }}</strong></div>
          <div><span>数据</span><strong>{{ snapshot.dataset.symbol }} · {{ snapshot.dataset.timeframe }} · {{ snapshot.dataset.dataSource }}</strong></div>
          <div><span>资金</span><strong>{{ snapshot.capital.initialBalance }} {{ snapshot.capital.quoteCurrency }}</strong></div>
          <div><span>成本</span><strong>Maker {{ (snapshot.cost.makerFeeRate * 100).toFixed(3) }}% · 滑点 {{ (snapshot.cost.buySlippageRate * 100).toFixed(3) }}%</strong></div>
          <div><span>成交</span><strong>{{ isLiquidityPreview ? '虚拟流动性 · ' + snapshot.executionPreview.preset : isL1Observed ? 'Observed L1 · ' + snapshot.execution.submitLatencyMs + ' ms' : snapshot.execution.fillPriceModel + ' · 延迟 ' + snapshot.execution.executionDelayBars + ' 根' }}</strong></div>
          <div><span>快照状态</span><strong>{{ isLiquidityPreview ? 'Preview Only' : 'Snapshot Locked' }}</strong></div>
        </div>
        <pre class="wizard__json">{{ JSON.stringify(snapshot, null, 2) }}</pre>
      </div>
    </div>

    <div class="wizard__footer">
      <button class="wizard__button" :disabled="stepIndex === 0" @click="prevStep">上一步</button>
      <button v-if="stepIndex < steps.length - 1" class="wizard__button wizard__button--primary" @click="nextStep">下一步</button>
      <button
        v-else-if="isLiquidityPreview"
        class="wizard__button wizard__footer-preview"
        disabled
        title="虚拟流动性仍是前端预览，尚未接入撮合后端"
      >
        后端尚未接入
      </button>
      <button v-else class="wizard__button wizard__button--primary" :disabled="running || isLiquidityPreview || !l1CanRun" @click="runBacktest">
        {{ running ? '运行中...' : isLiquidityPreview ? '后端尚未接入' : '锁定快照并运行回测' }}
      </button>
    </div>
  </section>
</template>

<style scoped>
.wizard {
  display: grid;
  gap: 10px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 14px;
}

.wizard__top {
  display: grid;
  grid-template-columns: 220px minmax(0, 1fr);
  gap: 14px;
  align-items: start;
}

.wizard__top h3,
.wizard__section h4 {
  margin: 0;
  color: var(--bt-ink, #0f172a);
  font-size: 14px;
  line-height: 1.25;
}

.wizard__top p {
  margin: 6px 0 0;
  color: var(--bt-muted, #64748b);
  font-size: 12px;
  line-height: 1.45;
}

.wizard__steps {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 0;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
}

.wizard__step {
  display: flex;
  min-height: 38px;
  align-items: center;
  gap: 8px;
  border: 0;
  border-right: 1px solid var(--bt-line-soft, #e2e8f0);
  background: transparent;
  padding: 0 8px;
  color: var(--bt-text, #334155);
  font-size: 11px;
  font-weight: 700;
  text-align: left;
}

.wizard__step:last-child {
  border-right: 0;
}

.wizard__step span {
  display: inline-flex;
  width: 18px;
  height: 18px;
  align-items: center;
  justify-content: center;
  background: #e2e8f0;
  color: var(--bt-text, #334155);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 11px;
}

.wizard__step--active {
  box-shadow: inset 0 -2px 0 var(--bt-green-solid, #059669);
  background: #ffffff;
  color: var(--bt-green, #047857);
}

.wizard__step--done span,
.wizard__step--active span {
  background: var(--bt-green-solid, #059669);
  color: #fff;
}

.wizard__body,
.wizard__section {
  display: grid;
  gap: 10px;
}

.wizard__grid,
.wizard__cards,
.wizard__snapshot {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.wizard__field {
  display: grid;
  gap: 6px;
  color: var(--bt-muted, #64748b);
  font-size: 12px;
}

.wizard__field input,
.wizard__field select {
  height: 38px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 0 10px;
  color: var(--bt-ink, #0f172a);
  font-size: 12px;
}

.wizard__toggle {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--bt-text, #334155);
  font-size: 12px;
}

.wizard__card,
.wizard__snapshot > div {
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 10px;
  text-align: left;
}

.wizard__card strong,
.wizard__snapshot strong {
  display: block;
  margin-top: 4px;
  color: var(--bt-ink, #0f172a);
}

.wizard__card span,
.wizard__snapshot span {
  color: var(--bt-muted, #64748b);
  font-size: 11px;
}

.wizard__card--active {
  border-color: var(--bt-green-solid, #059669);
  box-shadow: inset 3px 0 0 var(--bt-green-solid, #059669);
  background: #ffffff;
}

.wizard__notice,
.wizard__estimate,
.wizard__warnings div {
  border: 1px solid #fcd34d;
  background: var(--bt-amber-soft, #fffbeb);
  padding: 9px 10px;
  color: var(--bt-amber, #92400e);
  font-size: 12px;
  font-weight: 700;
}

.wizard__warnings {
  display: grid;
  gap: 8px;
}

.wizard__json {
  max-height: 260px;
  overflow: auto;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: #0f172a;
  padding: 12px;
  color: #e2e8f0;
  font-size: 11px;
  line-height: 1.55;
}

.wizard__footer {
  display: flex;
  justify-content: flex-end;
  gap: 8px;
  border-top: 1px solid var(--bt-line-soft, #e2e8f0);
  padding-top: 10px;
}

.wizard__footer-preview {
  border: 1px solid #fcd34d;
  background: #fffbeb;
  color: #92400e;
  font-size: 11px;
}

.wizard__button {
  height: 38px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 0 14px;
  color: var(--bt-text, #334155);
  font-weight: 700;
}

.wizard__button--primary {
  border-color: var(--bt-green-solid, #059669);
  background: var(--bt-green-solid, #059669);
  color: #fff;
}

.wizard__button:disabled {
  opacity: 0.5;
}

@media (max-width: 1180px) {
  .wizard__top {
    grid-template-columns: 1fr;
  }

  .wizard__steps,
  .wizard__grid,
  .wizard__cards,
  .wizard__snapshot {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 720px) {
  .wizard__steps,
  .wizard__grid,
  .wizard__cards,
  .wizard__snapshot {
    grid-template-columns: 1fr;
  }
}
</style>

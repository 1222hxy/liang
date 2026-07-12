<script setup>
import { computed, ref, watch } from 'vue'
import { ArrowDownRight, ArrowUpRight, Gauge } from '@lucide/vue'

const props = defineProps({
  symbol: { type: String, default: '' },
  baseAsset: { type: String, default: 'BTC' },
  quoteAsset: { type: String, default: 'USDT' },
  lastPrice: { type: Number, default: 0 },
  bestBid: { type: Number, default: 0 },
  bestAsk: { type: Number, default: 0 },
  tickSize: { type: Number, default: 0.1 },
  stepSize: { type: Number, default: 0.001 },
  pricePrecision: { type: Number, default: 2 },
  quantityPrecision: { type: Number, default: 3 },
  leverage: { type: Number, default: 20 },
  marginType: { type: String, default: 'CROSSED' },
  maxPosition: { type: Number, default: 0 },
  liqPriceLong: { type: Number, default: 0 },
  liqPriceShort: { type: Number, default: 0 },
  credentialsReady: { type: Boolean, default: false },
})

const emit = defineEmits([
  'submitLong', 'submitShort',
  'update:marginType', 'update:leverage', 'openLeverageModal',
])

const orderType = defineModel('orderType', { type: String, default: 'LIMIT' })

// Long form
const longPrice = defineModel('longPrice', { type: String, default: '' })
const longQuantity = defineModel('longQuantity', { type: String, default: '' })
const longConfirm = defineModel('longConfirm', { type: Boolean, default: false })
const longTriggerPrice = defineModel('longTriggerPrice', { type: String, default: '' })
const longReduceOnly = defineModel('longReduceOnly', { type: Boolean, default: false })
const longTimeInForce = defineModel('longTimeInForce', { type: String, default: 'GTC' })
const longTpslEnabled = defineModel('longTpslEnabled', { type: Boolean, default: false })
const longTpPrice = defineModel('longTpPrice', { type: String, default: '' })
const longSlPrice = defineModel('longSlPrice', { type: String, default: '' })
const longBbo = defineModel('longBbo', { type: Boolean, default: false })

// Short form
const shortPrice = defineModel('shortPrice', { type: String, default: '' })
const shortQuantity = defineModel('shortQuantity', { type: String, default: '' })
const shortConfirm = defineModel('shortConfirm', { type: Boolean, default: false })
const shortTriggerPrice = defineModel('shortTriggerPrice', { type: String, default: '' })
const shortReduceOnly = defineModel('shortReduceOnly', { type: Boolean, default: false })
const shortTimeInForce = defineModel('shortTimeInForce', { type: String, default: 'GTC' })
const shortTpslEnabled = defineModel('shortTpslEnabled', { type: Boolean, default: false })
const shortTpPrice = defineModel('shortTpPrice', { type: String, default: '' })
const shortSlPrice = defineModel('shortSlPrice', { type: String, default: '' })
const shortBbo = defineModel('shortBbo', { type: Boolean, default: false })

// Trigger-price reference for conditional orders (标记价格 / 最新价格).
const workingType = defineModel('workingType', { type: String, default: 'CONTRACT_PRICE' })

// Evaluation results from parent
const longEval = defineModel('longEval', { type: Object, default: () => ({ ok: false, reason: '', cost: 0 }) })
const shortEval = defineModel('shortEval', { type: Object, default: () => ({ ok: false, reason: '', cost: 0 }) })

const showTPSL = ref(false)

const orderTabTypes = [
  { id: 'LIMIT', label: '限价' },
  { id: 'MARKET', label: '市价' },
  { id: 'STOP', label: '条件委托' },
]

const isLimit = computed(() => orderType.value === 'LIMIT')
const isMarket = computed(() => orderType.value === 'MARKET')
const isStop = computed(() => orderType.value === 'STOP')

const timeInForceOptions = ['GTC', 'IOC', 'FOK']

function fmtNumber(v, d = 2) {
  if (v == null || v === '') return '--'
  const n = Number(v)
  if (!isFinite(n)) return '--'
  return n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
}

// Quantity slider: derive % from current qty, and set qty (step-rounded) from %.
function pctOf(qty) {
  if (!(props.maxPosition > 0)) return 0
  return Math.min(100, Math.round((Number(qty) / props.maxPosition) * 100)) || 0
}

function qtyFromPct(pct) {
  if (!(props.maxPosition > 0)) return ''
  const raw = (props.maxPosition * Number(pct)) / 100
  const step = Number(props.stepSize) || 0
  const rounded = step > 0 ? Math.floor(raw / step) * step : raw
  return String(Number(rounded.toFixed(8)))
}

function applyQtyPct(side, pct) {
  const val = qtyFromPct(pct)
  if (val === '') return
  if (side === 'LONG') longQuantity.value = val
  else shortQuantity.value = val
}

// BBO (对手价): lock the limit price to the best opposite quote so the order is
// marketable. Long buys at best ask, short sells at best bid. Recomputes as the
// book moves while the checkbox stays on.
const longBboPrice = computed(() => Number(props.bestAsk) || 0)
const shortBboPrice = computed(() => Number(props.bestBid) || 0)

watch([longBbo, longBboPrice], ([on, px]) => {
  if (on && isLimit.value && px > 0) longPrice.value = String(px)
})
watch([shortBbo, shortBboPrice], ([on, px]) => {
  if (on && isLimit.value && px > 0) shortPrice.value = String(px)
})
// Leaving limit mode has no BBO concept — clear the lock.
watch(orderType, (t) => { if (t !== 'LIMIT') { longBbo.value = false; shortBbo.value = false } })

const workingTypeOptions = [
  { id: 'CONTRACT_PRICE', label: '最新价格' },
  { id: 'MARK_PRICE', label: '标记价格' },
]
</script>

<template>
  <div class="futures-of">
    <!-- Margin mode + Leverage chips -->
    <div class="futures-of__chips">
      <button
        class="futures-of__chip"
        :class="{ 'futures-of__chip--active': marginType === 'CROSSED' }"
        @click="emit('update:marginType', 'CROSSED')"
      >全仓</button>
      <button
        class="futures-of__chip"
        :class="{ 'futures-of__chip--active': marginType === 'ISOLATED' }"
        @click="emit('update:marginType', 'ISOLATED')"
      >逐仓</button>
      <button class="futures-of__chip" @click="emit('openLeverageModal')">
        <Gauge class="h-3.5 w-3.5" /> {{ leverage }}x
      </button>
    </div>

    <!-- Order type tabs -->
    <div class="futures-of__tabs">
      <button
        v-for="ot in orderTabTypes"
        :key="ot.id"
        class="futures-of__tab"
        :class="{ 'futures-of__tab--active': orderType === ot.id }"
        @click="orderType = ot.id"
      >{{ ot.label }}</button>
    </div>

    <!-- LONG / SHORT dual column grid -->
    <div class="futures-of__grid">
      <!-- ===== LONG ===== -->
      <div class="futures-of__side futures-of__side--long">
        <!-- Trigger price (stop only) -->
        <label v-if="isStop" class="futures-of__field">
          <span class="futures-of__field-label">触发价</span>
          <input
            v-model="longTriggerPrice"
            type="number"
            inputmode="decimal"
            :step="tickSize"
            placeholder="触发价"
            class="futures-of__field-input"
          />
          <span class="futures-of__field-unit">{{ quoteAsset }}</span>
        </label>

        <!-- Trigger price reference (stop only) -->
        <div v-if="isStop" class="futures-of__tif">
          <span class="futures-of__field-label">触发类型</span>
          <select v-model="workingType" class="futures-of__tif-select">
            <option v-for="o in workingTypeOptions" :key="o.id" :value="o.id">{{ o.label }}</option>
          </select>
        </div>

        <!-- Price (limit + stop) -->
        <label v-if="!isMarket" class="futures-of__field">
          <span class="futures-of__field-label">价格</span>
          <input
            v-model="longPrice"
            type="number"
            inputmode="decimal"
            :step="tickSize"
            :disabled="isLimit && longBbo"
            :placeholder="isStop ? '委托价' : '限价'"
            class="futures-of__field-input"
          />
          <span class="futures-of__field-unit">{{ quoteAsset }}</span>
        </label>

        <!-- BBO checkbox (limit only) -->
        <label v-if="isLimit" class="futures-of__check">
          <input v-model="longBbo" type="checkbox" />
          <span>对手价 (BBO)</span>
        </label>

        <!-- Quantity -->
        <label class="futures-of__field">
          <span class="futures-of__field-label">数量</span>
          <input
            v-model="longQuantity"
            type="number"
            inputmode="decimal"
            :step="stepSize"
            placeholder="数量"
            class="futures-of__field-input"
          />
          <span class="futures-of__field-unit">{{ baseAsset }}</span>
        </label>

        <!-- Quantity slider -->
        <input
          type="range"
          min="0"
          max="100"
          step="1"
          class="futures-of__qty-slider"
          :value="pctOf(longQuantity)"
          @input="(e) => applyQtyPct('LONG', e.target.value)"
        />

        <!-- Demo confirm -->
        <label class="futures-of__check">
          <input v-model="longConfirm" type="checkbox" />
          <span>Demo 确认</span>
        </label>

        <!-- TP/SL (per side) -->
        <label class="futures-of__check">
          <input v-model="longTpslEnabled" type="checkbox" />
          <span>止盈/止损</span>
        </label>
        <div v-if="longTpslEnabled" class="futures-of__tpsl">
          <div class="futures-of__tpsl-row">
            <span class="futures-of__tpsl-label">止盈</span>
            <input v-model="longTpPrice" class="futures-of__tpsl-input" placeholder="TP 价格" />
          </div>
          <div class="futures-of__tpsl-row">
            <span class="futures-of__tpsl-label">止损</span>
            <input v-model="longSlPrice" class="futures-of__tpsl-input" placeholder="SL 价格" />
          </div>
        </div>

        <!-- Reduce Only -->
        <label class="futures-of__check">
          <input v-model="longReduceOnly" type="checkbox" />
          <span>只减仓</span>
        </label>

        <!-- Time in Force (limit + stop) -->
        <div v-if="!isMarket" class="futures-of__tif">
          <span class="futures-of__field-label">生效时间</span>
          <select v-model="longTimeInForce" class="futures-of__tif-select">
            <option v-for="o in timeInForceOptions" :key="o" :value="o">{{ o }}</option>
          </select>
        </div>

        <!-- Calculation rows -->
        <div class="futures-of__calcs">
          <div class="futures-of__calc-row">
            <span class="text-buy">强平价格</span>
            <span class="futures-of__calc-val">{{ liqPriceLong > 0 ? fmtNumber(liqPriceLong, pricePrecision) : '--' }} {{ quoteAsset }}</span>
          </div>
          <div class="futures-of__calc-row">
            <span class="text-buy">保证金</span>
            <span class="futures-of__calc-val">{{ fmtNumber(longEval.cost, 2) }} {{ quoteAsset }}</span>
          </div>
          <div class="futures-of__calc-row">
            <span class="text-buy">可开</span>
            <span class="futures-of__calc-val">{{ fmtNumber(maxPosition, quantityPrecision) }} {{ baseAsset }}</span>
          </div>
        </div>

        <!-- Submit -->
        <button
          class="futures-of__submit futures-of__submit--long"
          :disabled="!longEval.ok"
          @click="emit('submitLong')"
        >
          <ArrowUpRight class="h-4 w-4" /> 买入/做多
        </button>
      </div>

      <!-- ===== SHORT ===== -->
      <div class="futures-of__side futures-of__side--short">
        <!-- Trigger price (stop only) -->
        <label v-if="isStop" class="futures-of__field">
          <span class="futures-of__field-label">触发价</span>
          <input
            v-model="shortTriggerPrice"
            type="number"
            inputmode="decimal"
            :step="tickSize"
            placeholder="触发价"
            class="futures-of__field-input"
          />
          <span class="futures-of__field-unit">{{ quoteAsset }}</span>
        </label>

        <!-- Trigger price reference (stop only) -->
        <div v-if="isStop" class="futures-of__tif">
          <span class="futures-of__field-label">触发类型</span>
          <select v-model="workingType" class="futures-of__tif-select">
            <option v-for="o in workingTypeOptions" :key="o.id" :value="o.id">{{ o.label }}</option>
          </select>
        </div>

        <!-- Price (limit + stop) -->
        <label v-if="!isMarket" class="futures-of__field">
          <span class="futures-of__field-label">价格</span>
          <input
            v-model="shortPrice"
            type="number"
            inputmode="decimal"
            :step="tickSize"
            :disabled="isLimit && shortBbo"
            :placeholder="isStop ? '委托价' : '限价'"
            class="futures-of__field-input"
          />
          <span class="futures-of__field-unit">{{ quoteAsset }}</span>
        </label>

        <!-- BBO checkbox (limit only) -->
        <label v-if="isLimit" class="futures-of__check">
          <input v-model="shortBbo" type="checkbox" />
          <span>对手价 (BBO)</span>
        </label>

        <!-- Quantity -->
        <label class="futures-of__field">
          <span class="futures-of__field-label">数量</span>
          <input
            v-model="shortQuantity"
            type="number"
            inputmode="decimal"
            :step="stepSize"
            placeholder="数量"
            class="futures-of__field-input"
          />
          <span class="futures-of__field-unit">{{ baseAsset }}</span>
        </label>

        <!-- Quantity slider -->
        <input
          type="range"
          min="0"
          max="100"
          step="1"
          class="futures-of__qty-slider"
          :value="pctOf(shortQuantity)"
          @input="(e) => applyQtyPct('SHORT', e.target.value)"
        />

        <!-- Demo confirm -->
        <label class="futures-of__check">
          <input v-model="shortConfirm" type="checkbox" />
          <span>Demo 确认</span>
        </label>

        <!-- TP/SL (per side) -->
        <label class="futures-of__check">
          <input v-model="shortTpslEnabled" type="checkbox" />
          <span>止盈/止损</span>
        </label>
        <div v-if="shortTpslEnabled" class="futures-of__tpsl">
          <div class="futures-of__tpsl-row">
            <span class="futures-of__tpsl-label">止盈</span>
            <input v-model="shortTpPrice" class="futures-of__tpsl-input" placeholder="TP 价格" />
          </div>
          <div class="futures-of__tpsl-row">
            <span class="futures-of__tpsl-label">止损</span>
            <input v-model="shortSlPrice" class="futures-of__tpsl-input" placeholder="SL 价格" />
          </div>
        </div>

        <!-- Reduce Only -->
        <label class="futures-of__check">
          <input v-model="shortReduceOnly" type="checkbox" />
          <span>只减仓</span>
        </label>

        <!-- Time in Force (limit + stop) -->
        <div v-if="!isMarket" class="futures-of__tif">
          <span class="futures-of__field-label">生效时间</span>
          <select v-model="shortTimeInForce" class="futures-of__tif-select">
            <option v-for="o in timeInForceOptions" :key="o" :value="o">{{ o }}</option>
          </select>
        </div>

        <!-- Calculation rows -->
        <div class="futures-of__calcs">
          <div class="futures-of__calc-row">
            <span class="text-sell">强平价格</span>
            <span class="futures-of__calc-val">{{ liqPriceShort > 0 ? fmtNumber(liqPriceShort, pricePrecision) : '--' }} {{ quoteAsset }}</span>
          </div>
          <div class="futures-of__calc-row">
            <span class="text-sell">保证金</span>
            <span class="futures-of__calc-val">{{ fmtNumber(shortEval.cost, 2) }} {{ quoteAsset }}</span>
          </div>
          <div class="futures-of__calc-row">
            <span class="text-sell">可开</span>
            <span class="futures-of__calc-val">{{ fmtNumber(maxPosition, quantityPrecision) }} {{ baseAsset }}</span>
          </div>
        </div>

        <!-- Submit -->
        <button
          class="futures-of__submit futures-of__submit--short"
          :disabled="!shortEval.ok"
          @click="emit('submitShort')"
        >
          <ArrowDownRight class="h-4 w-4" /> 卖出/做空
        </button>
      </div>
    </div>
  </div>
</template>

<style scoped>
.futures-of {
  background: var(--color-BasicBg);
  border-radius: var(--radii-lg);
  overflow: hidden;
}

/* Chips */
.futures-of__chips {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--color-Line);
}

.futures-of__chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  height: 24px;
  padding: 0 8px;
  font-size: 12px;
  font-weight: 500;
  border: 0;
  border-radius: var(--radii-xs);
  background: var(--color-Input);
  color: var(--color-PrimaryText);
  cursor: pointer;
  transition: background 0.15s;
}

.futures-of__chip:hover {
  background: var(--color-LineStrong);
}

.futures-of__chip--active {
  background: var(--color-Yellow);
  color: #000;
}

.futures-of__chip--active:hover {
  background: var(--color-Yellow);
}

/* Tabs */
.futures-of__tabs {
  display: flex;
  align-items: center;
  gap: 16px;
  padding: 8px 12px 0;
}

.futures-of__tab {
  padding: 8px 0 5px;
  font-size: 14px;
  font-weight: 500;
  color: var(--color-TertiaryText);
  background: transparent;
  border: 0;
  border-bottom: 2px solid transparent;
  cursor: pointer;
  transition: color 0.15s;
}

.futures-of__tab:hover {
  color: var(--color-PrimaryText);
}

.futures-of__tab--active {
  color: var(--color-PrimaryText);
  border-bottom-color: var(--color-Buy);
}

/* Grid */
.futures-of__grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
  padding: 12px;
}

.futures-of__side {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px;
  border-radius: var(--radii-md);
}

.futures-of__side--long {
  border: 1px solid var(--color-BuyBorder);
  background: var(--color-BuyBg);
}

.futures-of__side--short {
  border: 1px solid var(--color-SellBorder);
  background: var(--color-SellBg);
}

/* Fields */
.futures-of__field {
  display: flex;
  align-items: center;
  gap: 6px;
  height: 34px;
  padding: 0 8px;
  border: 1px solid var(--color-Line);
  border-radius: var(--radii-xs);
  background: var(--color-BasicBg);
}

.futures-of__field:focus-within {
  border-color: var(--color-Yellow);
}

.futures-of__field-label {
  width: 42px;
  font-size: 11px;
  font-weight: 500;
  color: var(--color-TertiaryText);
  flex-shrink: 0;
}

.futures-of__field-input {
  flex: 1;
  min-width: 0;
  height: 100%;
  border: 0;
  background: transparent;
  font-size: 13px;
  font-weight: 600;
  font-family: 'BinanceNova', Arial, sans-serif;
  font-variant-numeric: tabular-nums;
  color: var(--color-PrimaryText);
  text-align: right;
  outline: none;
}

.futures-of__field-input::placeholder {
  color: var(--color-TertiaryText);
  font-weight: 400;
}

.futures-of__field-unit {
  width: 38px;
  font-size: 11px;
  color: var(--color-TertiaryText);
  text-align: right;
  flex-shrink: 0;
}

/* Checkbox */
.futures-of__check {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--color-SecondaryText);
  cursor: pointer;
}

.futures-of__check input {
  width: 14px;
  height: 14px;
  accent-color: var(--color-Buy);
}

/* TP/SL */
.futures-of__tpsl {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 6px 8px;
  background: var(--color-SurfaceSunken);
  border-radius: var(--radii-xs);
}

.futures-of__tpsl-row {
  display: flex;
  align-items: center;
  gap: 6px;
}

.futures-of__tpsl-label {
  width: 32px;
  font-size: 11px;
  color: var(--color-TertiaryText);
  flex-shrink: 0;
}

.futures-of__tpsl-input {
  flex: 1;
  min-width: 0;
  height: 24px;
  padding: 0 6px;
  font-size: 12px;
  font-family: 'BinanceNova', Arial, sans-serif;
  border: 1px solid var(--color-Line);
  border-radius: var(--radii-xs);
  background: var(--color-BasicBg);
  color: var(--color-PrimaryText);
  outline: none;
}

/* Time in force */
.futures-of__tif {
  display: flex;
  align-items: center;
  gap: 6px;
}

.futures-of__tif-select {
  height: 28px;
  padding: 0 6px;
  font-size: 12px;
  border: 1px solid var(--color-Line);
  border-radius: var(--radii-xs);
  background: var(--color-BasicBg);
  color: var(--color-PrimaryText);
  outline: none;
}

/* Qty slider */
.futures-of__qty-slider {
  width: 100%;
  height: 4px;
  -webkit-appearance: none;
  appearance: none;
  background: var(--color-Line);
  border-radius: 2px;
  outline: none;
}

.futures-of__qty-slider::-webkit-slider-thumb {
  -webkit-appearance: none;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: var(--color-Buy);
  cursor: pointer;
}

/* Calculation rows */
.futures-of__calcs {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding-top: 4px;
  border-top: 1px dashed var(--color-Line);
}

.futures-of__calc-row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  font-size: 11px;
}

.futures-of__calc-val {
  color: var(--color-SecondaryText);
  font-variant-numeric: tabular-nums;
  font-family: 'BinanceNova', Arial, sans-serif;
}

/* Submit */
.futures-of__submit {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 4px;
  width: 100%;
  height: 36px;
  font-size: 14px;
  font-weight: 600;
  color: #fff;
  border: 0;
  border-radius: var(--radii-md);
  cursor: pointer;
  transition: opacity 0.15s;
}

.futures-of__submit:hover:not(:disabled) {
  opacity: 0.9;
}

.futures-of__submit:disabled {
  opacity: 0.4;
  cursor: not-allowed;
}

.futures-of__submit--long {
  background: var(--color-Buy);
}

.futures-of__submit--short {
  background: var(--color-Sell);
}
</style>

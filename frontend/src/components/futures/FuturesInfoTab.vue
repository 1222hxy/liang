<script setup>
import { ref, watch } from 'vue'
import { apiGet } from '../../api'

const props = defineProps({
  symbolInfo: { type: Object, default: null },
  symbol: { type: String, default: '' },
  baseAsset: { type: String, default: '' },
  quoteAsset: { type: String, default: 'USDT' },
  markPrice: { type: Object, default: null },
  credentialsReady: { type: Boolean, default: false },
})

const activeTab = ref('params') // 'params' | 'leverage' | 'funding' | 'index'

const tabs = [
  { id: 'params', label: '交易参数' },
  { id: 'leverage', label: '杠杆与保证金' },
  { id: 'funding', label: '资金费率历史' },
  { id: 'index', label: '指数信息' },
]

const brackets = ref([])
const bracketsError = ref('')
const loadingBrackets = ref(false)
const funding = ref([])
const fundingError = ref('')
const loadingFunding = ref(false)

async function loadBrackets() {
  if (!props.symbol) return
  loadingBrackets.value = true
  bracketsError.value = ''
  try {
    const p = await apiGet(`/api/futures/leverage-brackets?symbol=${encodeURIComponent(props.symbol)}`)
    brackets.value = p.data?.[0]?.brackets || []
  } catch (e) {
    bracketsError.value = e.message || String(e)
    brackets.value = []
  } finally {
    loadingBrackets.value = false
  }
}

async function loadFunding() {
  if (!props.symbol) return
  loadingFunding.value = true
  fundingError.value = ''
  try {
    const p = await apiGet(`/api/futures/funding-rate-history?symbol=${encodeURIComponent(props.symbol)}&limit=50`)
    funding.value = (p.data || []).slice().reverse()
  } catch (e) {
    fundingError.value = e.message || String(e)
    funding.value = []
  } finally {
    loadingFunding.value = false
  }
}

function triggerLoad() {
  if (activeTab.value === 'leverage' && !brackets.value.length && !loadingBrackets.value) loadBrackets()
  if (activeTab.value === 'funding' && !funding.value.length && !loadingFunding.value) loadFunding()
}

watch(activeTab, triggerLoad)
watch(() => props.symbol, () => {
  brackets.value = []
  funding.value = []
  triggerLoad()
})

function fmtVal(v, d = 2) {
  if (v == null || v === '') return '--'
  const n = Number(v)
  if (!isFinite(n)) return '--'
  return n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
}

function fmtPercent(v, d = 4) {
  if (v == null || v === '') return '--'
  const n = Number(v)
  if (!isFinite(n)) return '--'
  return `${(n * 100).toFixed(d)}%`
}

function fundingClass(v) {
  const n = Number(v || 0)
  if (n > 0) return 'text-buy'
  if (n < 0) return 'text-sell'
  return ''
}

function fmtTime(ms) {
  if (!ms) return '--'
  const d = new Date(Number(ms))
  if (isNaN(d.getTime())) return '--'
  const p = (x) => String(x).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`
}
</script>

<template>
  <div class="futures-info">
    <!-- Sub-tabs -->
    <div class="futures-info__tabs">
      <button
        v-for="tab in tabs"
        :key="tab.id"
        class="futures-info__tab"
        :class="{ 'futures-info__tab--active': activeTab === tab.id }"
        @click="activeTab = tab.id"
      >{{ tab.label }}</button>
    </div>

    <!-- Content area -->
    <div class="futures-info__body">
      <!-- Trading Parameters -->
      <div v-if="activeTab === 'params'" class="futures-info__table">
        <div v-for="row in [
          { label: '最小价格波动', value: fmtVal(symbolInfo?.priceFilter?.tickSize, 8) + ' ' + quoteAsset },
          { label: '最小下单数量', value: fmtVal(symbolInfo?.lotSize?.minQty, 5) + ' ' + baseAsset },
          { label: '最小下单总金额', value: fmtVal(symbolInfo?.minNotionalValue, 2) + ' ' + quoteAsset },
          { label: '最大下单数量', value: fmtVal(symbolInfo?.lotSize?.maxQty || symbolInfo?.marketLotSize?.maxQty, 2) + ' ' + baseAsset },
          { label: '限价单最大挂单数量', value: fmtVal(symbolInfo?.maxNumOrders, 0) || '200' },
          { label: '条件单最大挂单数量', value: fmtVal(symbolInfo?.maxNumAlgoOrders, 0) || '5' },
          { label: '最小数量波动', value: fmtVal(symbolInfo?.marketLotSize?.stepSize || symbolInfo?.lotSize?.stepSize, 5) + ' ' + baseAsset },
          { label: '价格精度', value: fmtVal(symbolInfo?.pricePrecision, 0) },
          { label: '数量精度', value: fmtVal(symbolInfo?.quantityPrecision, 0) },
        ]" :key="row.label" class="futures-info__row">
          <span class="futures-info__row-label">{{ row.label }}</span>
          <span class="futures-info__row-value">{{ row.value }}</span>
        </div>
        <div v-if="!symbolInfo" class="futures-info__empty">等待加载交易对信息...</div>
      </div>

      <!-- Leverage & Margin brackets -->
      <div v-else-if="activeTab === 'leverage'">
        <div v-if="loadingBrackets" class="futures-info__empty">加载中...</div>
        <div v-else-if="bracketsError" class="futures-info__empty">
          {{ credentialsReady ? '加载失败：' + bracketsError : '需要 Demo API Key 才能查看杠杆阶梯' }}
        </div>
        <table v-else-if="brackets.length" class="futures-info__grid">
          <thead>
            <tr>
              <th>层级</th>
              <th class="text-right">名义价值 (USDT)</th>
              <th class="text-right">最大杠杆</th>
              <th class="text-right">维持保证金率</th>
              <th class="text-right">维持保证金速算额</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="b in brackets" :key="b.bracket">
              <td>{{ b.bracket }}</td>
              <td class="text-right font-mono">{{ fmtVal(b.notionalFloor, 0) }} - {{ fmtVal(b.notionalCap, 0) }}</td>
              <td class="text-right font-mono">{{ b.initialLeverage }}x</td>
              <td class="text-right font-mono">{{ fmtPercent(b.maintMarginRatio, 2) }}</td>
              <td class="text-right font-mono">{{ fmtVal(b.cum, 2) }}</td>
            </tr>
          </tbody>
        </table>
        <div v-else class="futures-info__empty">暂无数据</div>
      </div>

      <!-- Funding Rate History -->
      <div v-else-if="activeTab === 'funding'">
        <div v-if="loadingFunding" class="futures-info__empty">加载中...</div>
        <div v-else-if="fundingError" class="futures-info__empty">加载失败：{{ fundingError }}</div>
        <table v-else-if="funding.length" class="futures-info__grid">
          <thead>
            <tr>
              <th>时间</th>
              <th class="text-right">资金费率</th>
              <th class="text-right">标记价格</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(f, i) in funding" :key="f.fundingTime + '-' + i">
              <td>{{ fmtTime(f.fundingTime) }}</td>
              <td class="text-right font-mono" :class="fundingClass(f.fundingRate)">{{ fmtPercent(f.fundingRate) }}</td>
              <td class="text-right font-mono">{{ f.markPrice == null ? '--' : fmtVal(f.markPrice, 2) }}</td>
            </tr>
          </tbody>
        </table>
        <div v-else class="futures-info__empty">暂无数据</div>
      </div>

      <!-- Index Info -->
      <div v-else-if="activeTab === 'index'" class="futures-info__table">
        <div v-for="row in [
          { label: '标记价格', value: fmtVal(markPrice?.markPrice, 2) + ' ' + quoteAsset },
          { label: '指数价格', value: fmtVal(markPrice?.indexPrice, 2) + ' ' + quoteAsset },
          { label: '预估结算价', value: fmtVal(markPrice?.estimatedSettlePrice, 2) + ' ' + quoteAsset },
          { label: '当前资金费率', value: fmtPercent(markPrice?.lastFundingRate) },
          { label: '利率', value: fmtPercent(markPrice?.interestRate) },
          { label: '下次结算时间', value: fmtTime(markPrice?.nextFundingTime) },
        ]" :key="row.label" class="futures-info__row">
          <span class="futures-info__row-label">{{ row.label }}</span>
          <span class="futures-info__row-value">{{ row.value }}</span>
        </div>
        <div v-if="!markPrice" class="futures-info__empty">等待加载标记价格...</div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.futures-info {
  display: flex;
  flex-direction: column;
  height: 100%;
}

.futures-info__tabs {
  display: flex;
  gap: 0;
  border-bottom: 1px solid var(--color-Line);
  flex-shrink: 0;
}

.futures-info__tab {
  padding: 10px 16px;
  font-size: 14px;
  font-weight: 500;
  color: var(--color-TertiaryText);
  background: transparent;
  border: 0;
  border-bottom: 2px solid transparent;
  cursor: pointer;
  transition: color 0.15s;
}

.futures-info__tab:hover {
  color: var(--color-PrimaryText);
}

.futures-info__tab--active {
  color: var(--color-PrimaryText);
  border-bottom-color: var(--color-Buy);
}

.futures-info__body {
  flex: 1;
  overflow-y: auto;
  padding: 8px 0;
  min-height: 0;
}

.futures-info__table {
  padding: 0;
}

.futures-info__row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 8px 16px;
  border-bottom: 1px dashed var(--color-Line);
}

.futures-info__row-label {
  font-size: 12px;
  color: var(--color-TertiaryText);
}

.futures-info__row-value {
  font-size: 12px;
  color: var(--color-PrimaryText);
  font-variant-numeric: tabular-nums;
  font-family: 'BinanceNova', Arial, sans-serif;
}

.futures-info__grid {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.futures-info__grid th {
  padding: 8px 16px;
  font-weight: 500;
  color: var(--color-TertiaryText);
  text-align: left;
  border-bottom: 1px solid var(--color-Line);
  white-space: nowrap;
  position: sticky;
  top: 0;
  background: var(--color-BasicBg);
}

.futures-info__grid td {
  padding: 6px 16px;
  color: var(--color-PrimaryText);
  border-bottom: 1px solid rgba(51, 59, 71, 0.5);
  white-space: nowrap;
}

.futures-info__grid .text-right {
  text-align: right;
}

.futures-info__grid tr:hover td {
  background: var(--color-Hover);
}

.futures-info__empty {
  padding: 32px 16px;
  text-align: center;
  font-size: 13px;
  color: var(--color-TertiaryText);
}
</style>

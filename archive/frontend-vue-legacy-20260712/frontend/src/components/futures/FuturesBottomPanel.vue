<script setup>
import { ref, computed } from 'vue'
import FuturesPositionTable from './FuturesPositionTable.vue'
import FuturesOrderTable from './FuturesOrderTable.vue'
import FuturesOrderHistoryTable from './FuturesOrderHistoryTable.vue'
import FuturesTradeHistoryTable from './FuturesTradeHistoryTable.vue'
import FuturesIncomeTable from './FuturesIncomeTable.vue'
import FuturesAssetsTable from './FuturesAssetsTable.vue'

const props = defineProps({
  positions: { type: Array, default: () => [] },
  openOrders: { type: Array, default: () => [] },
  orderHistory: { type: Array, default: () => [] },
  tradeHistory: { type: Array, default: () => [] },
  income: { type: Array, default: () => [] },
  assets: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  credentialsReady: { type: Boolean, default: false },
  pricePrecision: { type: Number, default: 2 },
  quantityPrecision: { type: Number, default: 3 },
  fundingRate: { type: Number, default: 0 },
  baseAsset: { type: String, default: '' },
  quoteAsset: { type: String, default: 'USDT' },
})

const emit = defineEmits([
  'closePosition', 'reversePosition', 'openTpslModal',
  'cancelAllOrders', 'cancelOrder',
])

const activeTab = defineModel('activeTab', { type: String, default: 'positions' })

const tabs = computed(() => [
  { id: 'positions', label: '仓位', count: props.positions.length },
  { id: 'orders', label: '当前委托', count: props.openOrders.length },
  { id: 'orderHistory', label: '历史委托', count: null },
  { id: 'tradeHistory', label: '历史成交', count: null },
  { id: 'fundFlow', label: '资金流水', count: null },
  { id: 'assets', label: '资产', count: null },
])
</script>

<template>
  <div class="futures-bottom">
    <!-- Tab bar -->
    <div class="futures-bottom__tabs">
      <button
        v-for="tab in tabs"
        :key="tab.id"
        class="futures-bottom__tab"
        :class="{ 'futures-bottom__tab--active': activeTab === tab.id }"
        @click="activeTab = tab.id"
      >
        {{ tab.label }}<span v-if="tab.count != null">({{ tab.count }})</span>
      </button>
      <div class="futures-bottom__spacer" />
      <button
        v-if="openOrders.length && activeTab === 'orders'"
        class="futures-bottom__cancel-all"
        @click="emit('cancelAllOrders')"
      >撤销全部</button>
    </div>

    <!-- Content -->
    <div class="futures-bottom__body">
      <FuturesPositionTable
        v-if="activeTab === 'positions'"
        :positions="positions"
        :open-orders="openOrders"
        :loading="loading"
        :credentials-ready="credentialsReady"
        :price-precision="pricePrecision"
        :quantity-precision="quantityPrecision"
        :funding-rate="fundingRate"
        :base-asset="baseAsset"
        :quote-asset="quoteAsset"
        @close-position="emit('closePosition', $event)"
        @reverse-position="emit('reversePosition', $event)"
        @open-tpsl-modal="emit('openTpslModal', $event)"
      />

      <FuturesOrderTable
        v-else-if="activeTab === 'orders'"
        :open-orders="openOrders"
        :loading="loading"
        :credentials-ready="credentialsReady"
        :price-precision="pricePrecision"
        :quantity-precision="quantityPrecision"
        @cancel-order="emit('cancelOrder', $event)"
      />

      <FuturesOrderHistoryTable
        v-else-if="activeTab === 'orderHistory'"
        :orders="orderHistory"
        :loading="loading"
        :credentials-ready="credentialsReady"
        :quantity-precision="quantityPrecision"
      />

      <FuturesTradeHistoryTable
        v-else-if="activeTab === 'tradeHistory'"
        :trades="tradeHistory"
        :loading="loading"
        :credentials-ready="credentialsReady"
        :quantity-precision="quantityPrecision"
      />

      <FuturesIncomeTable
        v-else-if="activeTab === 'fundFlow'"
        :income="income"
        :loading="loading"
        :credentials-ready="credentialsReady"
      />

      <FuturesAssetsTable
        v-else-if="activeTab === 'assets'"
        :assets="assets"
        :loading="loading"
        :credentials-ready="credentialsReady"
      />
    </div>
  </div>
</template>

<style scoped>
.futures-bottom {
  background: var(--color-BasicBg);
  border-radius: var(--radii-lg);
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.futures-bottom__tabs {
  display: flex;
  align-items: center;
  gap: 0;
  border-bottom: 1px solid var(--color-Line);
  padding: 0 12px;
  flex-shrink: 0;
}

.futures-bottom__tab {
  padding: 12px 12px 8px;
  font-size: 14px;
  font-weight: 500;
  color: var(--color-TertiaryText);
  background: transparent;
  border: 0;
  border-bottom: 2px solid transparent;
  cursor: pointer;
  transition: color 0.15s;
  white-space: nowrap;
}

.futures-bottom__tab:hover {
  color: var(--color-PrimaryText);
}

.futures-bottom__tab--active {
  color: var(--color-PrimaryText);
  border-bottom-color: var(--color-Buy);
}

.futures-bottom__spacer {
  flex: 1;
}

.futures-bottom__cancel-all {
  padding: 4px 12px;
  font-size: 11px;
  font-weight: 600;
  color: var(--color-Sell);
  border: 1px solid var(--color-Sell);
  border-radius: var(--radii-xs);
  background: rgba(246, 70, 93, 0.05);
  cursor: pointer;
  transition: background 0.15s;
}

.futures-bottom__cancel-all:hover {
  background: rgba(246, 70, 93, 0.12);
}

.futures-bottom__body {
  flex: 1;
  overflow: hidden;
  min-height: 0;
}

.futures-bottom__empty-tab {
  display: flex;
  align-items: center;
  justify-content: center;
  height: 160px;
  font-size: 13px;
  color: var(--color-TertiaryText);
}
</style>

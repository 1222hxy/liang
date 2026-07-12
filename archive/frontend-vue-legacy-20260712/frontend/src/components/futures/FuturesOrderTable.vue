<script setup>
defineProps({
  openOrders: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  credentialsReady: { type: Boolean, default: false },
  pricePrecision: { type: Number, default: 2 },
  quantityPrecision: { type: Number, default: 3 },
})

const emit = defineEmits(['cancelOrder'])

function fmtNumber(v, d = 2) {
  if (v == null) return '--'
  const n = Number(v)
  if (!isFinite(n)) return '--'
  return n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
}

function fmtPrice(v) {
  if (v == null) return '--'
  const n = Number(v)
  if (!isFinite(n)) return '--'
  return n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 8 })
}
</script>

<template>
  <div class="futures-order-table">
    <table>
      <thead>
        <tr>
          <th>合约</th>
          <th>类型</th>
          <th>方向</th>
          <th class="text-right">价格</th>
          <th class="text-right">数量</th>
          <th class="text-right">已成交</th>
          <th>状态</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="o in openOrders" :key="o.orderId">
          <td class="font-mono">{{ o.symbol }}</td>
          <td>{{ o.type }}</td>
          <td><span :class="o.side === 'BUY' ? 'text-buy' : 'text-sell'">{{ o.side === 'BUY' ? '买' : '卖' }}</span></td>
          <td class="text-right font-mono">{{ fmtPrice(o.price) }}</td>
          <td class="text-right font-mono">{{ fmtNumber(o.quantity, quantityPrecision) }}</td>
          <td class="text-right">{{ o.filledPercent == null ? '--' : o.filledPercent.toFixed(1) + '%' }}</td>
          <td style="color: var(--color-TertiaryText)">{{ o.status }}</td>
        </tr>
        <tr v-if="!openOrders.length">
          <td colspan="7" class="futures-order-table__empty">
            {{ credentialsReady ? '暂无委托' : '缺少 Demo API Key' }}
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.futures-order-table {
  overflow-x: auto;
}

table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

th {
  padding: 8px 12px;
  font-weight: 500;
  color: var(--color-TertiaryText);
  text-align: left;
  border-bottom: 1px solid var(--color-Line);
  white-space: nowrap;
}

td {
  padding: 6px 12px;
  color: var(--color-PrimaryText);
  border-bottom: 1px solid rgba(51, 59, 71, 0.5);
  white-space: nowrap;
}

tr:hover td {
  background: var(--color-Hover);
}

.futures-order-table__empty {
  text-align: center !important;
  padding: 40px 12px !important;
  color: var(--color-TertiaryText);
  font-size: 13px;
}
</style>

<script setup>
defineProps({
  orders: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  credentialsReady: { type: Boolean, default: false },
  quantityPrecision: { type: Number, default: 3 },
})

function fmtNumber(v, d = 2) {
  if (v == null) return '--'
  const n = Number(v)
  if (!isFinite(n)) return '--'
  return n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
}

function fmtPrice(v) {
  if (v == null) return '--'
  const n = Number(v)
  if (!isFinite(n) || n <= 0) return '--'
  return n.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 8 })
}

function fmtTime(ms) {
  if (!ms) return '--'
  const d = new Date(Number(ms))
  if (isNaN(d.getTime())) return '--'
  const p = (x) => String(x).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}
</script>

<template>
  <div class="futures-hist-table">
    <table>
      <thead>
        <tr>
          <th>时间</th>
          <th>合约</th>
          <th>类型</th>
          <th>方向</th>
          <th class="text-right">价格</th>
          <th class="text-right">成交均价</th>
          <th class="text-right">数量</th>
          <th class="text-right">已成交</th>
          <th>状态</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="o in orders" :key="o.orderId">
          <td class="futures-hist-table__time">{{ fmtTime(o.date || o.updateTime) }}</td>
          <td class="font-mono">{{ o.symbol }}</td>
          <td>{{ o.type }}</td>
          <td><span :class="o.side === 'BUY' ? 'text-buy' : 'text-sell'">{{ o.side === 'BUY' ? '买' : '卖' }}</span></td>
          <td class="text-right font-mono">{{ fmtPrice(o.price) }}</td>
          <td class="text-right font-mono">{{ fmtPrice(o.avgPrice) }}</td>
          <td class="text-right font-mono">{{ fmtNumber(o.quantity, quantityPrecision) }}</td>
          <td class="text-right">{{ o.filledPercent == null ? '--' : o.filledPercent.toFixed(1) + '%' }}</td>
          <td style="color: var(--color-TertiaryText)">{{ o.status }}</td>
        </tr>
        <tr v-if="!orders.length">
          <td colspan="9" class="futures-hist-table__empty">
            {{ credentialsReady ? (loading ? '加载中...' : '暂无历史委托') : '缺少 Demo API Key' }}
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.futures-hist-table { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; font-size: 12px; }
th {
  padding: 8px 12px; font-weight: 500; color: var(--color-TertiaryText);
  text-align: left; border-bottom: 1px solid var(--color-Line);
  white-space: nowrap; position: sticky; top: 0; background: var(--color-BasicBg); z-index: 1;
}
td {
  padding: 6px 12px; color: var(--color-PrimaryText);
  border-bottom: 1px solid rgba(51, 59, 71, 0.5); white-space: nowrap;
}
.text-right { text-align: right; }
tr:hover td { background: var(--color-Hover); }
.futures-hist-table__time { color: var(--color-TertiaryText); font-variant-numeric: tabular-nums; }
.futures-hist-table__empty {
  text-align: center !important; padding: 40px 12px !important;
  color: var(--color-TertiaryText); font-size: 13px;
}
</style>

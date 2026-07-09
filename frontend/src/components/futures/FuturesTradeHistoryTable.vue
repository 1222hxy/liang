<script setup>
defineProps({
  trades: { type: Array, default: () => [] },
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

function fmtSigned(v, d = 2) {
  const n = Number(v || 0)
  const t = fmtNumber(Math.abs(n), d)
  return n > 0 ? `+${t}` : n < 0 ? `-${t}` : t
}

function pnlClass(v) {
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
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`
}
</script>

<template>
  <div class="futures-trade-table">
    <table>
      <thead>
        <tr>
          <th>时间</th>
          <th>合约</th>
          <th>方向</th>
          <th class="text-right">成交价</th>
          <th class="text-right">数量</th>
          <th class="text-right">成交额</th>
          <th class="text-right">已实现盈亏</th>
          <th class="text-right">手续费</th>
          <th>角色</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="t in trades" :key="t.id">
          <td class="futures-trade-table__time">{{ fmtTime(t.time) }}</td>
          <td class="font-mono">{{ t.symbol }}</td>
          <td><span :class="t.side === 'BUY' ? 'text-buy' : 'text-sell'">{{ t.side === 'BUY' ? '买' : '卖' }}</span></td>
          <td class="text-right font-mono">{{ fmtPrice(t.price) }}</td>
          <td class="text-right font-mono">{{ fmtNumber(t.quantity, quantityPrecision) }}</td>
          <td class="text-right font-mono">{{ fmtNumber(t.quoteQuantity, 2) }}</td>
          <td class="text-right font-mono" :class="pnlClass(t.realizedPnl)">{{ fmtSigned(t.realizedPnl) }}</td>
          <td class="text-right font-mono">{{ fmtNumber(t.commission, 4) }} <span class="futures-trade-table__unit">{{ t.commissionAsset }}</span></td>
          <td style="color: var(--color-TertiaryText)">{{ t.maker ? 'Maker' : 'Taker' }}</td>
        </tr>
        <tr v-if="!trades.length">
          <td colspan="9" class="futures-trade-table__empty">
            {{ credentialsReady ? (loading ? '加载中...' : '暂无历史成交') : '缺少 Demo API Key' }}
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.futures-trade-table { overflow-x: auto; }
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
.futures-trade-table__time { color: var(--color-TertiaryText); font-variant-numeric: tabular-nums; }
.futures-trade-table__unit { font-size: 10px; color: var(--color-TertiaryText); }
.futures-trade-table__empty {
  text-align: center !important; padding: 40px 12px !important;
  color: var(--color-TertiaryText); font-size: 13px;
}
</style>

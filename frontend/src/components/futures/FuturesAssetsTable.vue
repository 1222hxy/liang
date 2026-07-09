<script setup>
defineProps({
  assets: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  credentialsReady: { type: Boolean, default: false },
})

function fmtNumber(v, d = 2) {
  if (v == null) return '--'
  const n = Number(v)
  if (!isFinite(n)) return '--'
  return n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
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
</script>

<template>
  <div class="futures-assets-table">
    <table>
      <thead>
        <tr>
          <th>资产</th>
          <th class="text-right">钱包余额</th>
          <th class="text-right">保证金余额</th>
          <th class="text-right">未实现盈亏</th>
          <th class="text-right">可用划转</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="a in assets" :key="a.asset">
          <td class="font-mono">{{ a.asset }}</td>
          <td class="text-right font-mono">{{ fmtNumber(a.walletBalance, 8) }}</td>
          <td class="text-right font-mono">{{ fmtNumber(a.marginBalance, 8) }}</td>
          <td class="text-right font-mono" :class="pnlClass(a.unrealizedProfit)">{{ fmtSigned(a.unrealizedProfit, 8) }}</td>
          <td class="text-right font-mono">{{ fmtNumber(a.availableBalance, 8) }}</td>
        </tr>
        <tr v-if="!assets.length">
          <td colspan="5" class="futures-assets-table__empty">
            {{ credentialsReady ? (loading ? '加载中...' : '暂无资产') : '缺少 Demo API Key' }}
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.futures-assets-table { overflow-x: auto; }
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
.futures-assets-table__empty {
  text-align: center !important; padding: 40px 12px !important;
  color: var(--color-TertiaryText); font-size: 13px;
}
</style>

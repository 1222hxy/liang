<script setup>
defineProps({
  income: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  credentialsReady: { type: Boolean, default: false },
})

// Human labels for the incomeType enum Binance returns.
const INCOME_LABELS = {
  TRANSFER: '划转',
  WELCOME_BONUS: '欢迎奖金',
  REALIZED_PNL: '已实现盈亏',
  FUNDING_FEE: '资金费用',
  COMMISSION: '手续费',
  INSURANCE_CLEAR: '强平',
  REFERRAL_KICKBACK: '返佣',
  COMMISSION_REBATE: '手续费返还',
  API_REBATE: 'API 返佣',
  CONTEST_REWARD: '赛事奖励',
  CROSS_COLLATERAL_TRANSFER: '跨币种划转',
  OPTIONS_PREMIUM_FEE: '期权权利金',
  OPTIONS_SETTLE_PROFIT: '期权结算',
  INTERNAL_TRANSFER: '内部划转',
  AUTO_EXCHANGE: '自动兑换',
  DELIVERED_SETTELMENT: '交割结算',
}

function incomeLabel(t) {
  return INCOME_LABELS[t] || t || '--'
}

function fmtNumber(v, d = 2) {
  if (v == null) return '--'
  const n = Number(v)
  if (!isFinite(n)) return '--'
  return n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
}

function fmtSigned(v, d = 8) {
  const n = Number(v || 0)
  const t = fmtNumber(Math.abs(n), d).replace(/\.?0+$/, '')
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
  <div class="futures-income-table">
    <table>
      <thead>
        <tr>
          <th>时间</th>
          <th>类型</th>
          <th>合约</th>
          <th class="text-right">金额</th>
          <th>资产</th>
          <th>备注</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(row, i) in income" :key="(row.tranId || '') + '-' + i">
          <td class="futures-income-table__time">{{ fmtTime(row.time) }}</td>
          <td>{{ incomeLabel(row.incomeType) }}</td>
          <td class="font-mono">{{ row.symbol || '--' }}</td>
          <td class="text-right font-mono" :class="pnlClass(row.income)">{{ fmtSigned(row.income) }}</td>
          <td>{{ row.asset || '--' }}</td>
          <td style="color: var(--color-TertiaryText)">{{ row.info || '--' }}</td>
        </tr>
        <tr v-if="!income.length">
          <td colspan="6" class="futures-income-table__empty">
            {{ credentialsReady ? (loading ? '加载中...' : '暂无资金流水') : '缺少 Demo API Key' }}
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.futures-income-table { overflow-x: auto; }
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
.futures-income-table__time { color: var(--color-TertiaryText); font-variant-numeric: tabular-nums; }
.futures-income-table__empty {
  text-align: center !important; padding: 40px 12px !important;
  color: var(--color-TertiaryText); font-size: 13px;
}
</style>

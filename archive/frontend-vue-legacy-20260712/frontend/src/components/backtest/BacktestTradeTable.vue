<script setup>
import { computed, reactive, ref, watch } from 'vue'
import { displayDirection, displayReason, displayStatus } from './backtestDisplay'

const props = defineProps({
  trades: { type: Array, default: () => [] },
})

const expandedTradeId = ref('')
const controls = reactive({
  search: '',
  direction: 'all',
  exitReason: 'all',
  result: 'all',
  sortBy: 'exitTime',
  sortDirection: 'desc',
  page: 1,
  pageSize: 12,
})

watch(
  () => props.trades,
  () => {
    controls.page = 1
    expandedTradeId.value = ''
  },
)

const exitReasons = computed(() =>
  [...new Set(props.trades.map((item) => item.exitReason).filter(Boolean))].sort(),
)

const filteredTrades = computed(() =>
  props.trades.filter((trade) => {
    if (controls.direction !== 'all' && trade.direction !== controls.direction) return false
    if (controls.exitReason !== 'all' && trade.exitReason !== controls.exitReason) return false
    if (controls.result === 'win' && Number(trade.netPnl ?? trade.pnl) < 0) return false
    if (controls.result === 'loss' && Number(trade.netPnl ?? trade.pnl) >= 0) return false
    if (!controls.search) return true
    const search = controls.search.toLowerCase()
    return [
      trade.tradeId,
      trade.exitReason,
      displayReason(trade.exitReason),
      trade.entryReason,
      displayReason(trade.entryReason),
      trade.direction,
      trade.symbol,
      trade.side,
      displayDirection(trade.direction),
    ]
      .join(' ')
      .toLowerCase()
      .includes(search)
  }),
)

const sortedTrades = computed(() => {
  const items = [...filteredTrades.value]
  items.sort((left, right) => {
    const a = left[controls.sortBy]
    const b = right[controls.sortBy]
    if (a === b) return 0
    if (controls.sortDirection === 'asc') return a > b ? 1 : -1
    return a < b ? 1 : -1
  })
  return items
})

const pageCount = computed(() => Math.max(1, Math.ceil(sortedTrades.value.length / controls.pageSize)))
const pagedTrades = computed(() => {
  const start = (controls.page - 1) * controls.pageSize
  return sortedTrades.value.slice(start, start + controls.pageSize)
})

function setSort(field) {
  if (controls.sortBy === field) {
    controls.sortDirection = controls.sortDirection === 'asc' ? 'desc' : 'asc'
    return
  }
  controls.sortBy = field
  controls.sortDirection = field === 'pnl' ? 'desc' : 'asc'
}

function toggleTrade(tradeId) {
  expandedTradeId.value = expandedTradeId.value === tradeId ? '' : tradeId
}

function exportFilteredCsv() {
  const headers = [
    ['time', '成交时间'],
    ['symbol', '交易对'],
    ['side', '方向'],
    ['orderType', '订单类型'],
    ['signalPrice', '信号价格'],
    ['expectedFillPrice', '预期成交价'],
    ['actualFillPrice', '实际成交价'],
    ['quantity', '数量'],
    ['rawNotional', '成交金额'],
    ['fee', '手续费'],
    ['slippageCost', '滑点成本'],
    ['precisionLoss', '精度损耗'],
    ['grossPnl', '扣成本前盈亏'],
    ['netPnl', '扣成本后盈亏'],
    ['balanceAfter', '持仓后余额'],
    ['positionAfter', '持仓后数量'],
    ['exitReason', '离场原因'],
  ]
  const rows = [
    headers.map((item) => item[1]),
    ...sortedTrades.value.map((trade) => headers.map(([key]) => csvValue(trade[key]))),
  ]
  const blob = new Blob([rows.map((row) => row.map(csvEscape).join(',')).join('\n')], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = 'backtest-trades-filtered.csv'
  document.body.appendChild(link)
  link.click()
  link.remove()
  URL.revokeObjectURL(url)
}

function csvValue(value) {
  if (value === null || value === undefined) return ''
  return value
}

function csvEscape(value) {
  const text = String(value ?? '')
  if (/[",\n]/.test(text)) return `"${text.replace(/"/g, '""')}"`
  return text
}

function formatNumber(value, digits = 2) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function formatDateTime(value) {
  if (!value) return '--'
  return new Date(Number(value) * 1000).toISOString().replace('T', ' ').slice(0, 16)
}
</script>

<template>
  <section class="trade-table">
    <div class="trade-table__header">
      <div>
        <h4>交易流水</h4>
        <p>支持排序、筛选、分页，并展开查看每笔交易的生命周期。</p>
      </div>
      <div class="trade-table__filters">
        <input v-model="controls.search" class="trade-table__input" placeholder="搜索交易编号或原因" />
        <select v-model="controls.direction" class="trade-table__input">
          <option value="all">全部方向</option>
          <option value="LONG">做多</option>
          <option value="SHORT">做空</option>
        </select>
        <select v-model="controls.exitReason" class="trade-table__input">
          <option value="all">全部离场原因</option>
          <option v-for="item in exitReasons" :key="item" :value="item">{{ displayReason(item) }}</option>
        </select>
        <select v-model="controls.result" class="trade-table__input">
          <option value="all">全部盈亏</option>
          <option value="win">只看盈利</option>
          <option value="loss">只看亏损</option>
        </select>
        <button class="trade-table__export" @click="exportFilteredCsv">导出 CSV</button>
      </div>
    </div>

    <div class="trade-table__body">
      <table>
        <thead>
          <tr>
            <th @click="setSort('time')">成交时间</th>
            <th>交易对</th>
            <th>方向</th>
            <th>订单类型</th>
            <th @click="setSort('signalPrice')">信号价格</th>
            <th @click="setSort('expectedFillPrice')">预期成交价</th>
            <th @click="setSort('actualFillPrice')">实际成交价</th>
            <th @click="setSort('quantity')">数量</th>
            <th @click="setSort('rawNotional')">成交金额</th>
            <th @click="setSort('fee')">手续费</th>
            <th @click="setSort('slippageCost')">滑点成本</th>
            <th @click="setSort('precisionLoss')">精度损耗</th>
            <th @click="setSort('grossPnl')">扣成本前盈亏</th>
            <th @click="setSort('netPnl')">扣成本后盈亏</th>
            <th @click="setSort('balanceAfter')">持仓后余额</th>
            <th @click="setSort('positionAfter')">持仓后数量</th>
            <th>离场原因</th>
          </tr>
        </thead>
        <tbody>
          <template v-for="trade in pagedTrades" :key="trade.tradeId">
            <tr class="trade-row" @click="toggleTrade(trade.tradeId)">
              <td>{{ formatDateTime(trade.time || trade.exitTime) }}</td>
              <td class="font-mono">{{ trade.symbol || '--' }}</td>
              <td>{{ displayDirection(String(trade.direction || trade.side || '').toUpperCase()) }}</td>
              <td>{{ trade.orderType || 'market' }}</td>
              <td class="font-mono">{{ formatNumber(trade.signalPrice, 2) }}</td>
              <td class="font-mono">{{ formatNumber(trade.expectedFillPrice, 2) }}</td>
              <td class="font-mono">{{ formatNumber(trade.actualFillPrice, 2) }}</td>
              <td class="font-mono">{{ formatNumber(trade.quantity, 6) }}</td>
              <td class="font-mono">{{ formatNumber(trade.rawNotional, 2) }}</td>
              <td class="font-mono">{{ formatNumber(trade.fee ?? trade.fees, 6) }}</td>
              <td class="font-mono">{{ formatNumber(trade.slippageCost ?? trade.slippage, 6) }}</td>
              <td class="font-mono">{{ formatNumber(trade.precisionLoss, 6) }}</td>
              <td class="font-mono" :class="trade.grossPnl >= 0 ? 'trade-row__positive' : 'trade-row__negative'">
                {{ formatNumber(trade.grossPnl, 2) }}
              </td>
              <td class="font-mono" :class="(trade.netPnl ?? trade.pnl) >= 0 ? 'trade-row__positive' : 'trade-row__negative'">
                {{ formatNumber(trade.netPnl ?? trade.pnl, 2) }}
              </td>
              <td class="font-mono">{{ formatNumber(trade.balanceAfter, 2) }}</td>
              <td class="font-mono">{{ formatNumber(trade.positionAfter, 8) }}</td>
              <td>{{ displayReason(trade.exitReason) }}</td>
            </tr>
            <tr v-if="expandedTradeId === trade.tradeId" class="trade-row trade-row--detail">
              <td colspan="17">
                <div class="trade-row__detail-grid">
                  <div><span>交易编号</span><strong>{{ trade.tradeId }}</strong></div>
                  <div><span>入场时间</span><strong>{{ formatDateTime(trade.entryTime) }}</strong></div>
                  <div><span>离场时间</span><strong>{{ formatDateTime(trade.exitTime) }}</strong></div>
                  <div><span>入场原因</span><strong>{{ displayReason(trade.entryReason) }}</strong></div>
                  <div><span>状态</span><strong>{{ displayStatus(trade.status) }}</strong></div>
                  <div><span>收益率</span><strong>{{ formatNumber(trade.returnPct * 100, 2) }}%</strong></div>
                  <div><span>持有 K 线数</span><strong>{{ trade.barsHeld }}</strong></div>
                  <div><span>持仓分钟</span><strong>{{ formatNumber(trade.holdingMinutes, 0) }}m</strong></div>
                </div>
              </td>
            </tr>
          </template>
        </tbody>
      </table>
    </div>

    <div class="trade-table__footer">
      <span>{{ sortedTrades.length }} 笔符合条件的交易</span>
      <div class="trade-table__pager">
        <button class="trade-table__pager-button" :disabled="controls.page === 1" @click="controls.page -= 1">上一页</button>
        <span>第 {{ controls.page }} / {{ pageCount }} 页</span>
        <button class="trade-table__pager-button" :disabled="controls.page >= pageCount" @click="controls.page += 1">下一页</button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.trade-table {
  display: grid;
  gap: 10px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 12px;
}

.trade-table__header {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
}

.trade-table__header h4 {
  margin: 0;
  color: var(--bt-ink, #0f172a);
  font-size: 14px;
}

.trade-table__header p {
  margin: 4px 0 0;
  font-size: 11px;
  color: var(--bt-muted, #64748b);
}

.trade-table__filters {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.trade-table__input {
  height: 34px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 0 12px;
  color: var(--bt-ink, #0f172a);
  font-size: 12px;
}

.trade-table__export {
  height: 34px;
  border: 1px solid var(--bt-green-solid, #059669);
  background: var(--bt-green-soft, #ecfdf5);
  padding: 0 12px;
  color: var(--bt-green, #047857);
  font-size: 12px;
  font-weight: 700;
}

.trade-table__body {
  overflow-x: auto;
}

.trade-table table {
  width: 100%;
  min-width: 1780px;
  border-collapse: collapse;
}

.trade-table th,
.trade-table td {
  border-bottom: 1px solid var(--bt-line-soft, #e2e8f0);
  padding: 7px 8px;
  text-align: left;
  font-size: 12px;
  color: var(--bt-text, #334155);
}

.trade-table th {
  background: var(--bt-subtle, #f8fafc);
  color: var(--bt-muted, #64748b);
  cursor: pointer;
  font-weight: 700;
}

.trade-row {
  cursor: pointer;
}

.trade-row:hover td {
  background: var(--bt-subtle, #f8fafc);
}

.trade-row__positive {
  color: var(--bt-green, #047857);
}

.trade-row__negative {
  color: var(--bt-red, #be123c);
}

.trade-row--detail td {
  background: var(--bt-subtle, #f8fafc);
}

.trade-row__detail-grid {
  display: grid;
  grid-template-columns: repeat(6, minmax(0, 1fr));
  gap: 8px;
}

.trade-row__detail-grid span {
  display: block;
  font-size: 11px;
  color: var(--bt-muted, #64748b);
}

.trade-row__detail-grid strong {
  display: block;
  margin-top: 4px;
  color: var(--bt-ink, #0f172a);
  font-size: 13px;
  font-weight: 700;
}

.trade-table__footer {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: center;
  font-size: 12px;
  color: var(--bt-muted, #64748b);
}

.trade-table__pager {
  display: flex;
  gap: 10px;
  align-items: center;
}

.trade-table__pager-button {
  height: 30px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 0 12px;
  color: var(--bt-text, #334155);
}

.trade-table__pager-button:disabled {
  opacity: 0.45;
}

@media (max-width: 960px) {
  .trade-table__header {
    display: grid;
  }

  .trade-row__detail-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>

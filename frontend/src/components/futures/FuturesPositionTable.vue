<script setup>
import { computed } from 'vue'

const props = defineProps({
  positions: { type: Array, default: () => [] },
  openOrders: { type: Array, default: () => [] },
  loading: { type: Boolean, default: false },
  credentialsReady: { type: Boolean, default: false },
  pricePrecision: { type: Number, default: 2 },
  quantityPrecision: { type: Number, default: 3 },
  fundingRate: { type: Number, default: 0 },
  baseAsset: { type: String, default: '' },
  quoteAsset: { type: String, default: 'USDT' },
})

const emit = defineEmits(['closePosition', 'reversePosition', 'openTpslModal'])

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

function fmtPercent(v, d = 2) {
  if (v == null) return '--'
  return `${(Number(v) * 100).toFixed(d)}%`
}

function marginOf(pos) {
  const iso = Number(pos.isolatedMargin)
  if (iso > 0) return iso
  return Number(pos.initialMargin) || 0
}

// Estimated next-settlement funding: notional × rate, sign flipped so that a long
// paying (rate > 0) shows as a cost. Position payload has no rate, so we use the
// live mark-price funding rate threaded from the workbench.
function estFunding(pos) {
  const amt = Number(pos.positionAmt) || 0
  const mark = Number(pos.markPrice) || 0
  if (!amt || !mark || !props.fundingRate) return null
  return -(amt * mark * props.fundingRate)
}

// Attached reduce-only TP/SL orders for a position, keyed by symbol + positionSide.
const tpslIndex = computed(() => {
  const map = {}
  for (const o of props.openOrders) {
    const type = String(o.type || '')
    const isTrigger = type.includes('TAKE_PROFIT') || type.includes('STOP')
    if (!isTrigger) continue
    if (!o.closePosition && !o.reduceOnly) continue
    const key = `${o.symbol}|${o.positionSide || 'BOTH'}`
    const bucket = map[key] || (map[key] = { tp: null, sl: null })
    if (type.includes('TAKE_PROFIT')) bucket.tp = Number(o.stopPrice) || bucket.tp
    else bucket.sl = Number(o.stopPrice) || bucket.sl
  }
  return map
})

function tpslFor(pos) {
  return tpslIndex.value[`${pos.symbol}|${pos.positionSide || 'BOTH'}`] || { tp: null, sl: null }
}
</script>

<template>
  <div class="futures-pos-table">
    <table>
      <thead>
        <tr>
          <th>合约</th>
          <th class="text-right">数量</th>
          <th class="text-right">开仓价格</th>
          <th class="text-right">损益两平价</th>
          <th class="text-right">标记价格</th>
          <th class="text-right">强平价格</th>
          <th class="text-right">保证金比率</th>
          <th class="text-right">保证金</th>
          <th class="text-right">盈亏(回报率)</th>
          <th class="text-right">预估资金费用</th>
          <th class="text-right">止盈/止损</th>
          <th class="text-right">操作</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="pos in positions" :key="pos.symbol + pos.positionSide">
          <!-- 合约 -->
          <td>
            <div class="futures-pos-table__sym">
              <span class="font-mono">{{ pos.symbol }}</span>
              <span class="futures-pos-table__tag">
                {{ pos.marginType === 'isolated' ? '逐仓' : '全仓' }} {{ fmtNumber(pos.leverage, 0) }}x
              </span>
            </div>
          </td>
          <!-- 数量 -->
          <td class="text-right font-mono" :class="Number(pos.positionAmt) >= 0 ? 'text-buy' : 'text-sell'">
            {{ Number(pos.positionAmt) >= 0 ? '+' : '-' }}{{ fmtNumber(Math.abs(pos.positionAmt), quantityPrecision) }}
          </td>
          <!-- 开仓价格 -->
          <td class="text-right font-mono">{{ fmtPrice(pos.entryPrice) }}</td>
          <!-- 损益两平价 -->
          <td class="text-right font-mono">{{ fmtPrice(pos.breakEvenPrice) }}</td>
          <!-- 标记价格 -->
          <td class="text-right font-mono">{{ fmtPrice(pos.markPrice) }}</td>
          <!-- 强平价格 -->
          <td class="text-right font-mono text-warn">{{ fmtPrice(pos.liquidationPrice) }}</td>
          <!-- 保证金比率 -->
          <td class="text-right font-mono">{{ pos.marginRatio == null ? '--' : fmtPercent(pos.marginRatio) }}</td>
          <!-- 保证金 -->
          <td class="text-right font-mono">
            {{ fmtNumber(marginOf(pos), 2) }}
            <span class="futures-pos-table__unit">{{ quoteAsset }}</span>
          </td>
          <!-- 盈亏(回报率) -->
          <td class="text-right font-mono" :class="pnlClass(pos.unrealizedProfit)">
            {{ fmtSigned(pos.unrealizedProfit) }}
            <br />
            <span class="futures-pos-table__sub">{{ pos.roe == null ? '--' : fmtPercent(pos.roe) }}</span>
          </td>
          <!-- 预估资金费用 -->
          <td class="text-right font-mono" :class="pnlClass(estFunding(pos))">
            {{ estFunding(pos) == null ? '--' : fmtSigned(estFunding(pos), 4) }}
          </td>
          <!-- 止盈/止损 状态 -->
          <td class="text-right font-mono">
            <template v-if="tpslFor(pos).tp || tpslFor(pos).sl">
              <span class="text-buy">{{ tpslFor(pos).tp ? fmtPrice(tpslFor(pos).tp) : '--' }}</span>
              <span class="futures-pos-table__sep"> / </span>
              <span class="text-sell">{{ tpslFor(pos).sl ? fmtPrice(tpslFor(pos).sl) : '--' }}</span>
            </template>
            <span v-else style="color: var(--color-TertiaryText)">--</span>
          </td>
          <!-- 操作 -->
          <td class="text-right">
            <div class="futures-pos-table__actions">
              <button class="futures-pos-table__action-btn futures-pos-table__action-btn--danger" @click="emit('closePosition', pos)">平仓</button>
              <button class="futures-pos-table__action-btn" @click="emit('reversePosition', pos)">反手</button>
              <button class="futures-pos-table__action-btn" @click="emit('openTpslModal', pos)">止盈止损</button>
            </div>
          </td>
        </tr>
        <tr v-if="!positions.length">
          <td colspan="12" class="futures-pos-table__empty">
            {{ credentialsReady ? '暂无仓位' : '缺少 Demo API Key' }}
          </td>
        </tr>
      </tbody>
    </table>
  </div>
</template>

<style scoped>
.futures-pos-table {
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
  position: sticky;
  top: 0;
  background: var(--color-BasicBg);
  z-index: 1;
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

.text-right {
  text-align: right;
}

.futures-pos-table__sym {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.futures-pos-table__tag {
  font-size: 10px;
  color: var(--color-TertiaryText);
}

.futures-pos-table__unit {
  font-size: 10px;
  color: var(--color-TertiaryText);
}

.futures-pos-table__sub {
  font-size: 10px;
  color: var(--color-TertiaryText);
}

.futures-pos-table__sep {
  color: var(--color-TertiaryText);
}

.futures-pos-table__actions {
  display: flex;
  gap: 4px;
  justify-content: flex-end;
}

.futures-pos-table__action-btn {
  padding: 2px 6px;
  font-size: 11px;
  font-weight: 500;
  color: var(--color-TertiaryText);
  border: 1px solid var(--color-Line);
  border-radius: var(--radii-xs);
  background: transparent;
  cursor: pointer;
  white-space: nowrap;
  transition: color 0.15s, border-color 0.15s;
}

.futures-pos-table__action-btn:hover {
  color: var(--color-PrimaryText);
  border-color: var(--color-SecondaryText);
}

.futures-pos-table__action-btn--danger {
  color: var(--color-Sell);
  border-color: rgba(246, 70, 93, 0.33);
}

.futures-pos-table__action-btn--danger:hover {
  background: rgba(246, 70, 93, 0.1);
}

.futures-pos-table__empty {
  text-align: center !important;
  padding: 40px 12px !important;
  color: var(--color-TertiaryText);
  font-size: 13px;
}
</style>

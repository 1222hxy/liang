<script setup>
import { computed } from 'vue'
import { ChevronDown } from '@lucide/vue'

const props = defineProps({
  account: { type: Object, default: null },
  marginRatio: { type: Number, default: null },
  quoteAsset: { type: String, default: 'USDT' },
})

const assets = computed(() => {
  if (!props.account?.assets) return []
  return props.account.assets.filter(a => Number(a.walletBalance || 0) > 0 || Number(a.unrealizedProfit || 0) !== 0)
})

function fmtNumber(v, d = 2) {
  if (v == null) return '--'
  const n = Number(v)
  if (!isFinite(n)) return '--'
  return n.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
}

function fmtPercent(v) {
  if (v == null) return '--'
  return `${(Number(v) * 100).toFixed(2)}%`
}

function pnlClass(v) {
  const n = Number(v || 0)
  if (n > 0) return 'text-buy'
  if (n < 0) return 'text-sell'
  return ''
}
</script>

<template>
  <div class="futures-account" v-if="account">
    <div class="futures-account__header">账户</div>

    <div class="futures-account__body">
      <!-- Key metrics -->
      <div class="futures-account__row">
        <span class="futures-account__label">保证金比率</span>
        <span class="futures-account__value">{{ fmtPercent(marginRatio) }}</span>
      </div>
      <div class="futures-account__row">
        <span class="futures-account__label">维持保证金</span>
        <span class="futures-account__value">{{ fmtNumber(account.totalMaintMargin, 4) }} {{ quoteAsset }}</span>
      </div>
      <div class="futures-account__row">
        <span class="futures-account__label">保证金余额</span>
        <span class="futures-account__value">{{ fmtNumber(account.totalMarginBalance, 4) }} {{ quoteAsset }}</span>
      </div>

      <!-- Margin mode selector -->
      <div class="futures-account__selector">
        <span class="futures-account__selector-label">单币保证金模式</span>
        <span class="futures-account__selector-value">{{ quoteAsset }} <ChevronDown class="h-3 w-3" /></span>
      </div>

      <!-- Asset list -->
      <div class="futures-account__divider" />
      <div
        v-for="asset in assets"
        :key="asset.asset"
        class="futures-account__asset-row"
      >
        <div class="futures-account__asset-header">
          <span class="futures-account__asset-name">{{ asset.asset }}</span>
          <span class="futures-account__asset-label">钱包余额</span>
        </div>
        <div class="futures-account__asset-values">
          <span class="futures-account__asset-balance">{{ fmtNumber(asset.walletBalance, 4) }}</span>
          <span class="futures-account__asset-pnl" :class="pnlClass(asset.unrealizedProfit)">
            {{ fmtNumber(asset.unrealizedProfit, 4) }} {{ asset.asset }}
          </span>
        </div>
      </div>

      <!-- Action buttons -->
      <div class="futures-account__actions">
        <button class="futures-account__action-btn">资金划转</button>
        <button class="futures-account__action-btn">购买</button>
        <button class="futures-account__action-btn">充值</button>
      </div>
    </div>
  </div>
  <div v-else class="futures-account futures-account--empty">
    <div class="futures-account__header">账户</div>
    <div class="futures-account__empty">缺少 Demo API Key</div>
  </div>
</template>

<style scoped>
.futures-account {
  background: var(--color-BasicBg);
  border-radius: var(--radii-lg);
  overflow: hidden;
}

.futures-account__header {
  padding: 10px 16px;
  font-size: 14px;
  font-weight: 500;
  color: var(--color-PrimaryText);
  border-bottom: 1px solid var(--color-Line);
}

.futures-account__body {
  padding: 8px 0;
}

.futures-account__row {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 6px 16px;
}

.futures-account__label {
  font-size: 12px;
  color: var(--color-TertiaryText);
}

.futures-account__value {
  font-size: 14px;
  font-weight: 500;
  color: var(--color-PrimaryText);
  font-variant-numeric: tabular-nums;
  font-family: 'BinanceNova', Arial, sans-serif;
}

.futures-account__selector {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 8px 16px;
  margin: 4px 16px;
  background: var(--color-Input);
  border-radius: var(--radii-xs);
  cursor: pointer;
}

.futures-account__selector-label {
  font-size: 12px;
  color: var(--color-SecondaryText);
}

.futures-account__selector-value {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--color-PrimaryText);
}

.futures-account__divider {
  height: 1px;
  background: var(--color-Line);
  margin: 4px 16px;
}

.futures-account__asset-row {
  padding: 6px 16px;
  cursor: pointer;
  transition: background 0.15s;
}

.futures-account__asset-row:hover {
  background: var(--color-Hover);
}

.futures-account__asset-header {
  display: flex;
  justify-content: space-between;
  margin-bottom: 2px;
}

.futures-account__asset-name {
  font-size: 13px;
  font-weight: 500;
  color: var(--color-PrimaryText);
}

.futures-account__asset-label {
  font-size: 11px;
  color: var(--color-TertiaryText);
}

.futures-account__asset-values {
  display: flex;
  justify-content: space-between;
}

.futures-account__asset-balance {
  font-size: 14px;
  color: var(--color-PrimaryText);
  font-variant-numeric: tabular-nums;
  font-family: 'BinanceNova', Arial, sans-serif;
}

.futures-account__asset-pnl {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  font-family: 'BinanceNova', Arial, sans-serif;
}

.futures-account__actions {
  display: flex;
  gap: 8px;
  padding: 12px 16px;
  border-top: 1px solid var(--color-Line);
  margin-top: 4px;
}

.futures-account__action-btn {
  flex: 1;
  height: 28px;
  font-size: 12px;
  font-weight: 500;
  border: 1px solid var(--color-Line);
  border-radius: var(--radii-xs);
  background: var(--color-BasicBg);
  color: var(--color-SecondaryText);
  cursor: pointer;
  transition: color 0.15s;
}

.futures-account__action-btn:hover {
  color: var(--color-PrimaryText);
}

.futures-account--empty .futures-account__empty {
  padding: 24px 16px;
  text-align: center;
  font-size: 13px;
  color: var(--color-TertiaryText);
}
</style>

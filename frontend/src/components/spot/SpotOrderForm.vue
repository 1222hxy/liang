<script setup>
import { formatNumber } from '../../composables/formatters.js'

defineProps({
  orderTicketTypes: { type: Array, default: () => [] },
  ticketType: { type: String, default: 'limit' },
  isLimitTicket: { type: Boolean, default: true },
  isStopTicket: { type: Boolean, default: false },
  isMarketTicket: { type: Boolean, default: false },
  orderTicketMarks: { type: Array, default: () => [] },
  quote: { type: String, default: 'USDT' },
  baseAsset: { type: String, default: 'BTC' },
  minOrderNotional: { type: Number, default: 0 },
  quantityStepSize: { type: Number, default: 0.00001 },
  priceTickSize: { type: Number, default: 0.01 },
  quoteAmountStep: { type: Number, default: 0.01 },
  baseAssetPrecision: { type: Number, default: 8 },
  confirm: { type: Boolean, default: false },
  quoteBalanceFree: { type: Number, default: 0 },
  baseBalanceFree: { type: Number, default: 0 },
  buyTicket: { type: Object, required: true },
  sellTicket: { type: Object, required: true },
  buyOrderQuantity: { type: Number, default: 0 },
  buyOrderAmount: { type: Number, default: 0 },
  sellOrderQuantity: { type: Number, default: 0 },
  sellOrderAmount: { type: Number, default: 0 },
  buyValidation: { type: Object, default: () => ({ ok: false, reason: '' }) },
  sellValidation: { type: Object, default: () => ({ ok: false, reason: '' }) },
  loadingOrder: { type: Boolean, default: false },
})

defineEmits([
  'update:ticketType',
  'update:confirm',
  'input-trigger',
  'input-price',
  'input-quantity',
  'input-amount',
  'apply-percent',
  'fill-price',
  'submit',
])
</script>

<template>
  <section class="market-order-ticket">
    <div class="market-ticket-header">
      <div class="market-order-type-tabs">
        <button
          v-for="item in orderTicketTypes"
          :key="item.id"
          class="market-order-type-tab"
          :class="[
            ticketType === item.id ? 'market-order-type-tab--active' : '',
            item.enabled ? '' : 'market-order-type-tab--disabled',
          ]"
          :disabled="!item.enabled"
          :title="item.enabled ? '' : '即将上线'"
          @click="item.enabled && $emit('update:ticketType', item.id)"
        >
          {{ item.label }}
        </button>
      </div>
      <div class="market-ticket-rules">
        min {{ formatNumber(minOrderNotional, 2) }} {{ quote }} · step {{ formatNumber(quantityStepSize, 8) }} · tick {{ formatNumber(priceTickSize, 8) }}
      </div>
      <label class="market-ticket-confirm">
        <input :checked="confirm" type="checkbox" @change="$emit('update:confirm', $event.target.checked)" />
        <span>Demo确认</span>
      </label>
    </div>
    <div class="market-ticket-grid">
      <div class="market-ticket-col market-ticket-col--buy">
        <div class="market-ticket-avail">
          <span>可用</span>
          <strong class="font-mono">{{ formatNumber(quoteBalanceFree, 2) }} {{ quote }}</strong>
        </div>
        <label v-if="isStopTicket" class="market-field">
          <span class="market-field-label">触发价</span>
          <input
            :value="buyTicket.triggerPrice"
            type="number"
            inputmode="decimal"
            :step="priceTickSize"
            placeholder="触发价"
            class="market-field-input"
            @input="$emit('input-trigger', 'BUY', $event.target.value)"
          />
          <span class="market-field-unit">{{ quote }}</span>
        </label>
        <label class="market-field" :class="{ 'market-field--muted': isMarketTicket }">
          <span class="market-field-label">价格</span>
          <input
            :value="isMarketTicket ? '' : buyTicket.price"
            type="number"
            inputmode="decimal"
            :step="priceTickSize"
            :disabled="isMarketTicket"
            :placeholder="isMarketTicket ? '市价' : isStopTicket ? '委托价' : '限价'"
            class="market-field-input"
            @input="$emit('input-price', 'BUY', $event.target.value)"
          />
          <button v-if="!isMarketTicket" type="button" class="market-field-suffix" @click="$emit('fill-price', 'BUY')">最新</button>
          <span v-else class="market-field-unit">{{ quote }}</span>
        </label>
        <label class="market-field">
          <span class="market-field-label">数量</span>
          <input
            :value="buyTicket.quantity"
            type="number"
            inputmode="decimal"
            :step="quantityStepSize"
            :disabled="isMarketTicket"
            :placeholder="isMarketTicket ? '按成交额自动计算' : '数量'"
            class="market-field-input"
            @input="$emit('input-quantity', 'BUY', $event.target.value)"
          />
          <span class="market-field-unit">{{ baseAsset }}</span>
        </label>
        <label class="market-field">
          <span class="market-field-label">成交额</span>
          <input
            :value="buyTicket.amount"
            type="number"
            inputmode="decimal"
            :step="quoteAmountStep"
            :placeholder="isLimitTicket ? '价格 × 数量' : '买入金额'"
            class="market-field-input"
            @input="$emit('input-amount', 'BUY', $event.target.value)"
          />
          <span class="market-field-unit">{{ quote }}</span>
        </label>
        <div class="market-percent-row">
          <button
            v-for="mark in orderTicketMarks"
            :key="`buy-mark-${mark}`"
            type="button"
            class="market-percent-chip"
            :class="{ 'market-percent-chip--active': buyTicket.percent === mark && mark > 0 }"
            @click="$emit('apply-percent', 'BUY', mark)"
          >
            {{ mark }}%
          </button>
        </div>
        <div class="market-ticket-estimate">
          <span>预计</span>
          <span class="font-mono">{{ formatNumber(buyOrderQuantity, 8) }} {{ baseAsset }} · {{ formatNumber(buyOrderAmount, 2) }} {{ quote }}</span>
        </div>
        <button
          class="market-submit market-submit--buy"
          :disabled="loadingOrder || !buyValidation.ok"
          :title="buyValidation.ok ? '' : buyValidation.reason"
          @click="$emit('submit', 'BUY')"
        >
          {{ loadingOrder ? '处理中...' : `买入 ${baseAsset}` }}
        </button>
        <div class="market-submit-hint" :class="{ 'is-warning': !buyValidation.ok }">
          {{ buyValidation.ok ? '可提交 Demo 订单' : buyValidation.reason }}
        </div>
      </div>

      <div class="market-ticket-col market-ticket-col--sell">
        <div class="market-ticket-avail">
          <span>可用</span>
          <strong class="font-mono">{{ formatNumber(baseBalanceFree, baseAssetPrecision) }} {{ baseAsset }}</strong>
        </div>
        <label v-if="isStopTicket" class="market-field">
          <span class="market-field-label">触发价</span>
          <input
            :value="sellTicket.triggerPrice"
            type="number"
            inputmode="decimal"
            :step="priceTickSize"
            placeholder="触发价"
            class="market-field-input"
            @input="$emit('input-trigger', 'SELL', $event.target.value)"
          />
          <span class="market-field-unit">{{ quote }}</span>
        </label>
        <label class="market-field" :class="{ 'market-field--muted': isMarketTicket }">
          <span class="market-field-label">价格</span>
          <input
            :value="isMarketTicket ? '' : sellTicket.price"
            type="number"
            inputmode="decimal"
            :step="priceTickSize"
            :disabled="isMarketTicket"
            :placeholder="isMarketTicket ? '市价' : isStopTicket ? '委托价' : '限价'"
            class="market-field-input"
            @input="$emit('input-price', 'SELL', $event.target.value)"
          />
          <button v-if="!isMarketTicket" type="button" class="market-field-suffix" @click="$emit('fill-price', 'SELL')">最新</button>
          <span v-else class="market-field-unit">{{ quote }}</span>
        </label>
        <label class="market-field">
          <span class="market-field-label">数量</span>
          <input
            :value="sellTicket.quantity"
            type="number"
            inputmode="decimal"
            :step="quantityStepSize"
            placeholder="卖出数量"
            class="market-field-input"
            @input="$emit('input-quantity', 'SELL', $event.target.value)"
          />
          <span class="market-field-unit">{{ baseAsset }}</span>
        </label>
        <label class="market-field market-field--muted">
          <span class="market-field-label">成交额</span>
          <input
            :value="formatNumber(sellOrderAmount, 2)"
            type="text"
            readonly
            class="market-field-input"
          />
          <span class="market-field-unit">{{ quote }}</span>
        </label>
        <div class="market-percent-row">
          <button
            v-for="mark in orderTicketMarks"
            :key="`sell-mark-${mark}`"
            type="button"
            class="market-percent-chip"
            :class="{ 'market-percent-chip--active': sellTicket.percent === mark && mark > 0 }"
            @click="$emit('apply-percent', 'SELL', mark)"
          >
            {{ mark }}%
          </button>
        </div>
        <div class="market-ticket-estimate">
          <span>预计</span>
          <span class="font-mono">{{ formatNumber(sellOrderQuantity, 8) }} {{ baseAsset }} · {{ formatNumber(sellOrderAmount, 2) }} {{ quote }}</span>
        </div>
        <button
          class="market-submit market-submit--sell"
          :disabled="loadingOrder || !sellValidation.ok"
          :title="sellValidation.ok ? '' : sellValidation.reason"
          @click="$emit('submit', 'SELL')"
        >
          {{ loadingOrder ? '处理中...' : `卖出 ${baseAsset}` }}
        </button>
        <div class="market-submit-hint" :class="{ 'is-warning': !sellValidation.ok }">
          {{ sellValidation.ok ? '可提交 Demo 订单' : sellValidation.reason }}
        </div>
      </div>
    </div>
  </section>
</template>

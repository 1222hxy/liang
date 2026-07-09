<script setup>
import { X } from '@lucide/vue'

defineProps({
  position: { type: Object, default: () => ({}) },
  baseAsset: { type: String, default: 'ETH' },
  quantityPrecision: { type: Number, default: 3 },
})

const emit = defineEmits(['close', 'confirm'])

const tpPrice = defineModel('tpPrice', { type: String, default: '' })
const slPrice = defineModel('slPrice', { type: String, default: '' })

function fmtQty(v) {
  if (v == null) return ''
  return Math.abs(Number(v)).toFixed(2)
}
</script>

<template>
  <Teleport to="body">
    <div class="futures-tpsl-modal__backdrop" @click.self="emit('close')">
      <div class="futures-tpsl-modal">
        <div class="futures-tpsl-modal__header">
          <h3>{{ position.symbol }} 永续 止盈止损</h3>
          <button class="futures-tpsl-modal__close-btn" @click="emit('close')">
            <X class="h-4 w-4" />
          </button>
        </div>

        <div class="futures-tpsl-modal__body">
          <!-- Take Profit -->
          <div class="futures-tpsl-modal__section">
            <div class="futures-tpsl-modal__section-title">止盈</div>
            <div class="futures-tpsl-modal__field">
              <span class="futures-tpsl-modal__label">触发价格</span>
              <input v-model="tpPrice" class="futures-tpsl-modal__input" placeholder="输入止盈价格" />
            </div>
            <div class="futures-tpsl-modal__field">
              <span class="futures-tpsl-modal__label">数量</span>
              <span class="futures-tpsl-modal__qty">{{ fmtQty(position.positionAmt) }} {{ baseAsset }}</span>
            </div>
          </div>

          <!-- Stop Loss -->
          <div class="futures-tpsl-modal__section">
            <div class="futures-tpsl-modal__section-title">止损</div>
            <div class="futures-tpsl-modal__field">
              <span class="futures-tpsl-modal__label">触发价格</span>
              <input v-model="slPrice" class="futures-tpsl-modal__input" placeholder="输入止损价格" />
            </div>
            <div class="futures-tpsl-modal__field">
              <span class="futures-tpsl-modal__label">数量</span>
              <span class="futures-tpsl-modal__qty">{{ fmtQty(position.positionAmt) }} {{ baseAsset }}</span>
            </div>
          </div>
        </div>

        <button class="futures-tpsl-modal__confirm" @click="emit('confirm', { tpPrice, slPrice })">
          确认
        </button>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.futures-tpsl-modal__backdrop {
  position: fixed;
  inset: 0;
  z-index: 100;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(0, 0, 0, 0.6);
}

.futures-tpsl-modal {
  width: 360px;
  max-width: 95vw;
  padding: 24px;
  background: var(--color-BasicBg);
  border: 1px solid var(--color-Line);
  border-radius: 12px;
  color: var(--color-PrimaryText);
}

.futures-tpsl-modal__header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;
}

.futures-tpsl-modal__header h3 {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
}

.futures-tpsl-modal__close-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: 0;
  background: transparent;
  color: var(--color-TertiaryText);
  cursor: pointer;
  border-radius: var(--radii-xs);
}

.futures-tpsl-modal__close-btn:hover {
  color: var(--color-PrimaryText);
  background: var(--color-Hover);
}

.futures-tpsl-modal__body {
  display: flex;
  flex-direction: column;
  gap: 16px;
  margin-bottom: 20px;
}

.futures-tpsl-modal__section-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--color-SecondaryText);
  margin-bottom: 8px;
}

.futures-tpsl-modal__field {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}

.futures-tpsl-modal__label {
  font-size: 12px;
  color: var(--color-TertiaryText);
}

.futures-tpsl-modal__input {
  width: 180px;
  height: 32px;
  padding: 0 10px;
  font-size: 13px;
  font-family: 'BinanceNova', Arial, sans-serif;
  font-variant-numeric: tabular-nums;
  border: 1px solid var(--color-Line);
  border-radius: var(--radii-xs);
  background: var(--color-Input);
  color: var(--color-PrimaryText);
  outline: none;
  text-align: right;
}

.futures-tpsl-modal__input:focus {
  border-color: var(--color-Yellow);
}

.futures-tpsl-modal__qty {
  font-size: 12px;
  color: var(--color-SecondaryText);
  font-variant-numeric: tabular-nums;
}

.futures-tpsl-modal__confirm {
  width: 100%;
  height: 40px;
  font-size: 14px;
  font-weight: 600;
  color: #000;
  background: var(--color-Yellow);
  border: 0;
  border-radius: var(--radii-md);
  cursor: pointer;
  transition: opacity 0.15s;
}

.futures-tpsl-modal__confirm:hover {
  opacity: 0.9;
}
</style>

<script setup>
import { computed } from 'vue'
import { X } from '@lucide/vue'

const props = defineProps({
  visible: { type: Boolean, default: false },
  leverage: { type: Number, default: 20 },
  maxPosition: { type: Number, default: 0 },
  lastPrice: { type: Number, default: 0 },
  baseAsset: { type: String, default: 'BTC' },
  quoteAsset: { type: String, default: 'USDT' },
})

const emit = defineEmits(['update:leverage', 'confirm', 'close'])

const leverageMarks = [1, 5, 10, 20, 50, 75, 125]

const localLeverage = computed({
  get: () => props.leverage,
  set: (v) => emit('update:leverage', Math.max(1, Math.min(125, Number(v) || 1))),
})

const maxNotional = computed(() => {
  const lev = Number(props.leverage)
  if (lev <= 0 || props.lastPrice <= 0) return 0
  return props.maxPosition * props.lastPrice
})

function fmtNumber(v, d = 0) {
  if (v == null) return '--'
  return Number(v).toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d })
}

function dec() { localLeverage.value = props.leverage - 1 }
function inc() { localLeverage.value = props.leverage + 1 }
</script>

<template>
  <Teleport to="body">
    <div
      v-if="visible"
      class="futures-lev-modal__backdrop"
      @click.self="emit('close')"
    >
      <div class="futures-lev-modal">
        <!-- Header -->
        <div class="futures-lev-modal__header">
          <h2 class="futures-lev-modal__title">调整杠杆</h2>
          <button class="futures-lev-modal__close" @click="emit('close')">
            <X class="h-5 w-5" />
          </button>
        </div>

        <!-- Spinbutton -->
        <div class="futures-lev-modal__spin">
          <button class="futures-lev-modal__spin-btn" @click="dec">−</button>
          <input
            v-model.number="localLeverage"
            class="futures-lev-modal__spin-input"
            type="number"
            min="1"
            max="125"
          />
          <span class="futures-lev-modal__spin-suffix">x</span>
          <button class="futures-lev-modal__spin-btn" @click="inc">+</button>
        </div>

        <!-- Slider -->
        <div class="futures-lev-modal__slider-wrap">
          <input
            v-model.number="localLeverage"
            type="range"
            min="1"
            max="125"
            step="1"
            class="futures-lev-modal__slider"
          />
        </div>
        <div class="futures-lev-modal__marks">
          <button
            v-for="m in leverageMarks"
            :key="m"
            class="futures-lev-modal__mark"
            :class="{ 'futures-lev-modal__mark--active': leverage === m }"
            @click="localLeverage = m"
          >{{ m }}x</button>
        </div>

        <!-- Info -->
        <div class="futures-lev-modal__info">
          <p>• 当前杠杆倍数最高可持有头寸：{{ fmtNumber(maxNotional, 0) }} {{ quoteAsset }}</p>
          <p>• 杠杆调整将同时影响当前仓位和挂单的杠杆。</p>
          <p>• 选择超过 10x 杠杆交易会增加强行平仓风险。</p>
        </div>

        <!-- Confirm -->
        <button class="futures-lev-modal__confirm" @click="emit('confirm')">
          确认
        </button>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.futures-lev-modal__backdrop {
  position: fixed;
  inset: 0;
  z-index: 100;
  display: flex;
  align-items: center;
  justify-content: center;
  background: rgba(0, 0, 0, 0.6);
}

.futures-lev-modal {
  width: 380px;
  max-width: 95vw;
  padding: 24px;
  background: var(--color-BasicBg);
  border: 1px solid var(--color-Line);
  border-radius: 12px;
  color: var(--color-PrimaryText);
}

.futures-lev-modal__header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;
}

.futures-lev-modal__title {
  font-size: 16px;
  font-weight: 600;
  color: var(--color-PrimaryText);
  margin: 0;
}

.futures-lev-modal__close {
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

.futures-lev-modal__close:hover {
  color: var(--color-PrimaryText);
  background: var(--color-Hover);
}

.futures-lev-modal__spin {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 12px;
  margin-bottom: 16px;
}

.futures-lev-modal__spin-btn {
  width: 36px;
  height: 36px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 20px;
  font-weight: 600;
  border: 1px solid var(--color-Line);
  border-radius: var(--radii-md);
  background: var(--color-BasicBg);
  color: var(--color-PrimaryText);
  cursor: pointer;
  transition: background 0.15s;
}

.futures-lev-modal__spin-btn:hover {
  background: var(--color-Hover);
}

.futures-lev-modal__spin-input {
  width: 72px;
  height: 48px;
  text-align: center;
  font-size: 22px;
  font-weight: 700;
  font-family: 'BinanceNova', Arial, sans-serif;
  border: 1px solid var(--color-Line);
  border-radius: var(--radii-md);
  background: transparent;
  color: var(--color-PrimaryText);
  outline: none;
}

.futures-lev-modal__spin-input:focus {
  border-color: var(--color-Yellow);
}

.futures-lev-modal__spin-suffix {
  font-size: 22px;
  font-weight: 700;
  color: var(--color-PrimaryText);
}

.futures-lev-modal__slider-wrap {
  margin-bottom: 8px;
}

.futures-lev-modal__slider {
  width: 100%;
  height: 6px;
  -webkit-appearance: none;
  appearance: none;
  background: var(--color-Line);
  border-radius: 3px;
  outline: none;
  cursor: pointer;
}

.futures-lev-modal__slider::-webkit-slider-thumb {
  -webkit-appearance: none;
  width: 18px;
  height: 18px;
  border-radius: 50%;
  background: var(--color-Yellow);
  cursor: pointer;
  border: 0;
}

.futures-lev-modal__marks {
  display: flex;
  justify-content: space-between;
  margin-bottom: 16px;
}

.futures-lev-modal__mark {
  font-size: 11px;
  color: var(--color-TertiaryText);
  background: transparent;
  border: 0;
  cursor: pointer;
  padding: 2px 4px;
  border-radius: var(--radii-xs);
}

.futures-lev-modal__mark:hover {
  color: var(--color-PrimaryText);
}

.futures-lev-modal__mark--active {
  color: var(--color-Yellow);
  background: rgba(240, 185, 11, 0.1);
}

.futures-lev-modal__info {
  font-size: 12px;
  color: var(--color-SecondaryText);
  line-height: 20px;
  margin-bottom: 20px;
}

.futures-lev-modal__info p {
  margin: 0;
}

.futures-lev-modal__confirm {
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

.futures-lev-modal__confirm:hover {
  opacity: 0.9;
}
</style>

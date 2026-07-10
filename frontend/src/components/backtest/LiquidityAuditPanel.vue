<script setup>
import { computed, ref, watch } from 'vue'
import { ChevronDown, Gauge, Layers, ListOrdered } from '@lucide/vue'

const props = defineProps({
  audit: { type: Object, required: true },
  preview: Boolean,
})

const detailsOpen = ref(false)
const selectedPulseId = ref(props.audit.selectedPulseId || props.audit.pulses?.[0]?.id || '')

watch(
  () => props.audit,
  (audit) => {
    selectedPulseId.value = audit.selectedPulseId || audit.pulses?.[0]?.id || ''
  },
)

const selectedPulse = computed(() =>
  props.audit.pulses?.find((pulse) => pulse.id === selectedPulseId.value) || props.audit.pulses?.[0] || null,
)

const summaryItems = computed(() => [
  { label: 'Bar 容量', value: formatQty(props.audit.summary?.barCapacity) },
  { label: '已消耗', value: formatQty(props.audit.summary?.consumed) },
  { label: '容量利用率', value: formatPercent(props.audit.summary?.utilization) },
  { label: 'Maker 数量', value: formatQty(props.audit.summary?.makerQty) },
  { label: 'Taker 数量', value: formatQty(props.audit.summary?.takerQty) },
  { label: '部分成交', value: String(props.audit.summary?.partialFillCount ?? '--') },
])

function capacityWidth(item) {
  const total = Number(item.total)
  const used = Number(item.used)
  if (!Number.isFinite(total) || total <= 0 || !Number.isFinite(used)) return '0%'
  return `${Math.min(Math.max((used / total) * 100, 0), 100)}%`
}

function pulseWeight(pulse) {
  const volume = Number(pulse.volume)
  return Math.max(Number.isFinite(volume) ? volume : 0, 40)
}

function formatQty(value) {
  const number = Number(value)
  return Number.isFinite(number) ? number.toLocaleString(undefined, { maximumFractionDigits: 4 }) : '--'
}

function formatPrice(value) {
  const number = Number(value)
  return Number.isFinite(number) ? number.toFixed(2) : '--'
}

function formatPercent(value) {
  const number = Number(value)
  return Number.isFinite(number) ? `${(number * 100).toFixed(1)}%` : '--'
}
</script>

<template>
  <section class="liquidity-audit">
    <div v-if="preview" class="liquidity-audit__preview">
      <Layers class="liquidity-audit__icon" />
      <div>
        <strong>示例审计数据</strong>
        <span>以下 Pulse、队列和成交不属于当前报告，仅用于验证未来审计界面。</span>
      </div>
      <b>PREVIEW</b>
    </div>

    <div class="liquidity-audit__model">
      <div>
        <span>执行精度</span>
        <strong>{{ audit.model?.fidelity || '--' }}</strong>
      </div>
      <div>
        <span>路径场景</span>
        <strong>{{ audit.model?.pathScenario || '--' }}</strong>
      </div>
      <div>
        <span>Pulse</span>
        <strong>{{ audit.model?.pulseCount ?? '--' }}</strong>
      </div>
      <div>
        <span>排队模型</span>
        <strong>{{ audit.model?.queueModel || '--' }}</strong>
      </div>
    </div>

    <div class="liquidity-audit__summary">
      <div v-for="item in summaryItems" :key="item.label">
        <span>{{ item.label }}</span>
        <strong>{{ item.value }}</strong>
      </div>
    </div>

    <div class="liquidity-audit__capacity-layout">
      <div class="liquidity-audit__capacities">
        <div v-for="item in audit.capacities || []" :key="item.id" class="liquidity-audit__capacity">
          <div><span>{{ item.label }}</span><strong>{{ formatQty(item.used) }} / {{ formatQty(item.total) }}</strong></div>
          <div class="liquidity-audit__track"><span :style="{ width: capacityWidth(item) }"></span></div>
        </div>
      </div>
      <div v-if="selectedPulse" class="liquidity-audit__selected">
        <div class="liquidity-audit__selected-head">
          <Gauge class="liquidity-audit__icon" />
          <strong>{{ selectedPulse.id }} · {{ selectedPulse.ts }}</strong>
        </div>
        <dl>
          <div><dt>价格路径</dt><dd>{{ formatPrice(selectedPulse.from) }} → {{ formatPrice(selectedPulse.to) }}</dd></div>
          <div><dt>成交量</dt><dd>{{ formatQty(selectedPulse.volume) }}</dd></div>
          <div><dt>方向</dt><dd>{{ selectedPulse.side }}</dd></div>
          <div><dt>我方容量</dt><dd>{{ formatQty(selectedPulse.capacity) }}</dd></div>
        </dl>
      </div>
    </div>

    <div class="liquidity-audit__pulse-block">
      <div class="liquidity-audit__section-head">
        <div><h5>Pulse 时间线</h5><p>选择片段查看价格和容量。</p></div>
      </div>
      <div class="liquidity-audit__pulses">
        <button
          v-for="pulse in audit.pulses || []"
          :key="pulse.id"
          class="liquidity-audit__pulse"
          :class="[
            selectedPulseId === pulse.id ? 'liquidity-audit__pulse--active' : '',
            `liquidity-audit__pulse--${pulse.side}`,
          ]"
          :style="{ flexGrow: pulseWeight(pulse) }"
          @click="selectedPulseId = pulse.id"
        >
          <strong>{{ pulse.id }}</strong>
          <span>{{ formatPrice(pulse.to) }}</span>
          <small>{{ pulse.ts }}</small>
        </button>
      </div>
    </div>

    <button class="liquidity-audit__details-toggle" :aria-expanded="detailsOpen" @click="detailsOpen = !detailsOpen">
      <ListOrdered class="liquidity-audit__icon" />
      队列与 Fill 明细
      <ChevronDown class="liquidity-audit__chevron" :class="detailsOpen ? 'liquidity-audit__chevron--open' : ''" />
    </button>

    <div v-if="detailsOpen" class="liquidity-audit__details">
      <section v-for="queue in audit.queues || []" :key="`${queue.side}-${queue.price}`" class="liquidity-audit__queue">
        <div class="liquidity-audit__section-head">
          <div>
            <h5>{{ queue.side }} @ {{ formatPrice(queue.price) }}</h5>
            <p>外部排队 {{ formatQty(queue.externalAheadBefore) }} → {{ formatQty(queue.externalAheadAfter) }}</p>
          </div>
        </div>
        <div class="liquidity-audit__table-wrap">
          <table>
            <thead><tr><th>FIFO</th><th>订单</th><th>委托</th><th>成交</th><th>剩余</th><th>状态</th></tr></thead>
            <tbody>
              <tr v-for="order in queue.orders" :key="order.orderId">
                <td class="font-mono">{{ order.sequence }}</td>
                <td class="font-mono">{{ order.orderId }}</td>
                <td class="font-mono">{{ formatQty(order.requested) }}</td>
                <td class="font-mono">{{ formatQty(order.filled) }}</td>
                <td class="font-mono">{{ formatQty(order.remaining) }}</td>
                <td><span class="liquidity-audit__status">{{ order.status }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="liquidity-audit__fills">
        <div class="liquidity-audit__section-head"><div><h5>Fill 审计</h5><p>每笔成交独立记录流动性角色与容量变化。</p></div></div>
        <div class="liquidity-audit__table-wrap">
          <table>
            <thead><tr><th>Fill</th><th>Pulse</th><th>订单</th><th>价格</th><th>数量</th><th>角色</th><th>原因</th><th>容量变化</th></tr></thead>
            <tbody>
              <tr v-for="fill in audit.fills || []" :key="fill.fillId">
                <td class="font-mono">{{ fill.fillId }}</td>
                <td class="font-mono">{{ fill.pulseId }}</td>
                <td class="font-mono">{{ fill.orderId }}</td>
                <td class="font-mono">{{ formatPrice(fill.price) }}</td>
                <td class="font-mono">{{ formatQty(fill.qty) }}</td>
                <td><span class="liquidity-audit__role">{{ fill.liquidity }}</span></td>
                <td>{{ fill.reason }}</td>
                <td class="font-mono">{{ formatQty(fill.capacityBefore) }} → {{ formatQty(fill.capacityAfter) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>
    </div>
  </section>
</template>

<style scoped>
.liquidity-audit {
  display: grid;
  gap: 10px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 12px;
}

.liquidity-audit__preview {
  display: grid;
  grid-template-columns: 18px minmax(0, 1fr) auto;
  gap: 9px;
  align-items: center;
  border: 1px solid #fcd34d;
  background: #fffbeb;
  padding: 9px 10px;
  color: #92400e;
}

.liquidity-audit__preview strong,
.liquidity-audit__preview span {
  display: block;
}

.liquidity-audit__preview span {
  margin-top: 2px;
  font-size: 11px;
}

.liquidity-audit__preview b {
  border: 1px solid #f59e0b;
  padding: 2px 5px;
  font-size: 9px;
}

.liquidity-audit__icon,
.liquidity-audit__chevron {
  width: 15px;
  height: 15px;
  flex: 0 0 auto;
}

.liquidity-audit__model,
.liquidity-audit__summary {
  display: grid;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
}

.liquidity-audit__model {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.liquidity-audit__summary {
  grid-template-columns: repeat(6, minmax(0, 1fr));
}

.liquidity-audit__model > div,
.liquidity-audit__summary > div {
  min-width: 0;
  border-right: 1px solid var(--bt-line-soft, #e2e8f0);
  padding: 9px 10px;
}

.liquidity-audit__model > div:last-child,
.liquidity-audit__summary > div:last-child {
  border-right: 0;
}

.liquidity-audit__model span,
.liquidity-audit__summary span {
  display: block;
  color: var(--bt-muted, #64748b);
  font-size: 10px;
  font-weight: 700;
}

.liquidity-audit__model strong,
.liquidity-audit__summary strong {
  display: block;
  margin-top: 5px;
  overflow-wrap: anywhere;
  color: var(--bt-ink, #0f172a);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 13px;
}

.liquidity-audit__capacity-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.5fr) minmax(220px, 0.7fr);
  gap: 10px;
}

.liquidity-audit__capacities,
.liquidity-audit__selected,
.liquidity-audit__pulse-block,
.liquidity-audit__queue,
.liquidity-audit__fills {
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 10px;
}

.liquidity-audit__capacities {
  display: grid;
  gap: 10px;
}

.liquidity-audit__capacity > div:first-child {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  color: var(--bt-text, #334155);
  font-size: 11px;
}

.liquidity-audit__capacity strong {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.liquidity-audit__track {
  height: 7px;
  margin-top: 5px;
  overflow: hidden;
  background: #e2e8f0;
}

.liquidity-audit__track span {
  display: block;
  height: 100%;
  background: #059669;
}

.liquidity-audit__selected-head {
  display: flex;
  align-items: center;
  gap: 7px;
  color: var(--bt-green, #047857);
  font-size: 12px;
}

.liquidity-audit__selected dl {
  display: grid;
  gap: 6px;
  margin: 9px 0 0;
}

.liquidity-audit__selected dl div {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  border-top: 1px solid var(--bt-line-soft, #e2e8f0);
  padding-top: 6px;
  font-size: 11px;
}

.liquidity-audit__selected dt {
  color: var(--bt-muted, #64748b);
}

.liquidity-audit__selected dd {
  margin: 0;
  color: var(--bt-ink, #0f172a);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

.liquidity-audit__section-head h5,
.liquidity-audit__section-head p {
  margin: 0;
}

.liquidity-audit__section-head h5 {
  color: var(--bt-ink, #0f172a);
  font-size: 12px;
}

.liquidity-audit__section-head p {
  margin-top: 3px;
  color: var(--bt-muted, #64748b);
  font-size: 10px;
}

.liquidity-audit__pulses {
  display: flex;
  min-width: 0;
  gap: 4px;
  margin-top: 9px;
  overflow-x: auto;
}

.liquidity-audit__pulse {
  flex-basis: 78px;
  min-width: 68px;
  min-height: 62px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: #ffffff;
  padding: 6px;
  color: var(--bt-text, #334155);
  text-align: left;
}

.liquidity-audit__pulse strong,
.liquidity-audit__pulse span,
.liquidity-audit__pulse small {
  display: block;
}

.liquidity-audit__pulse span {
  margin-top: 5px;
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 12px;
}

.liquidity-audit__pulse small {
  margin-top: 3px;
  color: var(--bt-muted, #64748b);
  font-size: 9px;
}

.liquidity-audit__pulse--buy {
  box-shadow: inset 0 3px 0 #059669;
}

.liquidity-audit__pulse--sell {
  box-shadow: inset 0 3px 0 #e11d48;
}

.liquidity-audit__pulse--gap {
  box-shadow: inset 0 3px 0 #d97706;
}

.liquidity-audit__pulse--active {
  border-color: var(--bt-ink, #0f172a);
  background: #f1f5f9;
}

.liquidity-audit__details-toggle {
  display: inline-flex;
  width: max-content;
  height: 34px;
  align-items: center;
  gap: 7px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: #ffffff;
  padding: 0 10px;
  color: var(--bt-text, #334155);
  font-size: 12px;
  font-weight: 700;
}

.liquidity-audit__chevron {
  transition: transform 160ms ease;
}

.liquidity-audit__chevron--open {
  transform: rotate(180deg);
}

.liquidity-audit__details {
  display: grid;
  grid-template-columns: minmax(0, 0.8fr) minmax(0, 1.2fr);
  gap: 10px;
}

.liquidity-audit__table-wrap {
  margin-top: 8px;
  overflow-x: auto;
}

.liquidity-audit table {
  width: 100%;
  min-width: 560px;
  border-collapse: collapse;
}

.liquidity-audit th,
.liquidity-audit td {
  border-bottom: 1px solid var(--bt-line-soft, #e2e8f0);
  padding: 7px;
  color: var(--bt-text, #334155);
  font-size: 10px;
  text-align: left;
}

.liquidity-audit th {
  color: var(--bt-muted, #64748b);
  font-weight: 700;
}

.liquidity-audit__status,
.liquidity-audit__role {
  border: 1px solid #a7f3d0;
  background: #ecfdf5;
  padding: 2px 5px;
  color: #047857;
  font-size: 9px;
  font-weight: 700;
}

.font-mono {
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
}

@media (max-width: 980px) {
  .liquidity-audit__model,
  .liquidity-audit__summary {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .liquidity-audit__capacity-layout,
  .liquidity-audit__details {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 620px) {
  .liquidity-audit__model,
  .liquidity-audit__summary {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .liquidity-audit__preview {
    grid-template-columns: 18px minmax(0, 1fr);
  }

  .liquidity-audit__preview b {
    grid-column: 2;
    width: max-content;
  }
}
</style>

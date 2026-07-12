<script setup>
import { computed, ref } from 'vue'
import { Activity, CandlestickChart, ChevronDown, Layers, ListOrdered, SlidersHorizontal } from '@lucide/vue'
import { LIQUIDITY_PRESETS } from './liquidityPreview'

const mode = defineModel('mode', { type: String, required: true })
const model = defineModel('model', { type: Object, required: true })
const l1 = defineModel('l1', { type: Object, required: true })
const advancedOpen = ref(false)

const presetEntries = Object.entries(LIQUIDITY_PRESETS)
const selectedPresetLabel = computed(() => {
  if (model.value.preset === 'custom') return '自定义'
  return LIQUIDITY_PRESETS[model.value.preset]?.label || '均衡'
})

function selectPreset(id) {
  model.value = {
    preset: id,
    ...LIQUIDITY_PRESETS[id].values,
  }
}

function markCustom() {
  if (model.value.preset !== 'custom') {
    model.value.preset = 'custom'
  }
}
</script>

<template>
  <div class="execution-model">
    <div class="execution-model__modes" role="tablist" aria-label="成交模型模式">
      <button
        class="execution-model__mode"
        :class="mode === 'l1-observed' ? 'execution-model__mode--active' : ''"
        role="tab"
        :aria-selected="mode === 'l1-observed'"
        @click="mode = 'l1-observed'"
      >
        <Activity class="execution-model__icon" />
        <span><strong>Observed L1</strong><small>BBO + Trade 事件回放</small></span>
        <b class="execution-model__ready">READY</b>
      </button>
      <button
        class="execution-model__mode"
        :class="mode === 'current' ? 'execution-model__mode--active' : ''"
        role="tab"
        :aria-selected="mode === 'current'"
        @click="mode = 'current'"
      >
        <CandlestickChart class="execution-model__icon" />
        <span><strong>当前 Bar 撮合</strong><small>已接入 runtime，可运行</small></span>
      </button>
      <button
        class="execution-model__mode"
        :class="mode === 'virtual-liquidity' ? 'execution-model__mode--active execution-model__mode--preview' : ''"
        role="tab"
        :aria-selected="mode === 'virtual-liquidity'"
        @click="mode = 'virtual-liquidity'"
      >
        <Layers class="execution-model__icon" />
        <span><strong>虚拟流动性</strong><small>Pulse、共享容量与 FIFO</small></span>
        <b>PREVIEW</b>
      </button>
    </div>

    <template v-if="mode === 'l1-observed'">
      <div class="execution-model__invariants">
        <span><ListOrdered class="execution-model__small-icon" />共享 BBO 可见量</span>
        <span>Trade 驱动 Maker</span>
        <span>整数 Tick / Lot</span>
        <span>无人工滑点</span>
      </div>
      <div class="execution-model__advanced execution-model__advanced--open">
        <label><span>提交延迟 ms</span><input v-model.number="l1.submitLatencyMs" type="number" min="0" step="0.1" /></label>
        <label><span>撤单延迟 ms</span><input v-model.number="l1.cancelLatencyMs" type="number" min="0" step="0.1" /></label>
        <label><span>可见队列倍数</span><input v-model.number="l1.visibleQueueMultiplier" type="number" min="0" max="10" step="0.1" /></label>
        <label><span>持仓模式</span><select v-model="l1.positionMode"><option value="one_way">One-way</option><option value="hedge">Hedge</option></select></label>
      </div>
    </template>

    <template v-if="mode === 'virtual-liquidity'">
      <div class="execution-model__preview-status">
        <Layers class="execution-model__status-icon" />
        <span>前端设计预览，尚未接入撮合后端。本模式不会提交回测任务。</span>
      </div>

      <div class="execution-model__section-head">
        <div>
          <h5>流动性预设</h5>
          <p>当前：{{ selectedPresetLabel }}</p>
        </div>
      </div>
      <div class="execution-model__presets">
        <button
          v-for="([id, preset]) in presetEntries"
          :key="id"
          class="execution-model__preset"
          :class="model.preset === id ? 'execution-model__preset--active' : ''"
          @click="selectPreset(id)"
        >
          <strong>{{ preset.label }}</strong>
          <span>{{ preset.description }}</span>
          <small>
            {{ preset.values.pulseCount }} pulses · Bar {{ (preset.values.barParticipation * 100).toFixed(0) }}%
          </small>
        </button>
      </div>

      <div class="execution-model__invariants">
        <span><ListOrdered class="execution-model__small-icon" />同价 FIFO</span>
        <span>共享 Bar / Pulse / Side 容量</span>
        <span>跳空只触发，不产生容量</span>
        <span>逐 Fill Maker / Taker</span>
      </div>

      <button
        class="execution-model__advanced-toggle"
        :aria-expanded="advancedOpen"
        @click="advancedOpen = !advancedOpen"
      >
        <SlidersHorizontal class="execution-model__small-icon" />
        高级参数
        <ChevronDown class="execution-model__chevron" :class="advancedOpen ? 'execution-model__chevron--open' : ''" />
      </button>

      <div v-if="advancedOpen" class="execution-model__advanced">
        <label><span>Bar 内路径</span><select v-model="model.pathMode" @change="markCustom"><option value="dual_scenario">双路径区间</option><option value="seeded_path">固定种子路径</option><option value="lower_timeframe">更小周期优先</option><option value="heuristic">快速启发式</option></select></label>
        <label><span>Pulse 数量</span><input v-model.number="model.pulseCount" type="number" min="4" max="64" step="4" @input="markCustom" /></label>
        <label><span>随机种子</span><input v-model.number="model.seed" type="number" min="0" step="1" @input="markCustom" /></label>
        <label><span>Bar 参与率</span><input v-model.number="model.barParticipation" type="number" min="0.001" max="1" step="0.005" @input="markCustom" /></label>
        <label><span>Pulse 参与率</span><input v-model.number="model.pulseParticipation" type="number" min="0.001" max="1" step="0.01" @input="markCustom" /></label>
        <label><span>Side 参与率</span><input v-model.number="model.sideParticipation" type="number" min="0.001" max="1" step="0.01" @input="markCustom" /></label>
        <label><span>单订单参与率</span><input v-model.number="model.orderParticipation" type="number" min="0.001" max="1" step="0.005" @input="markCustom" /></label>
        <label><span>外部排队倍数</span><input v-model.number="model.queueMultiplier" type="number" min="0" max="10" step="0.1" @input="markCustom" /></label>
        <label><span>虚拟价差 bps</span><input v-model.number="model.spreadBps" type="number" min="0" max="100" step="0.5" @input="markCustom" /></label>
        <label><span>冲击强度 eta</span><input v-model.number="model.impactEta" type="number" min="0" max="0.1" step="0.0001" @input="markCustom" /></label>
        <label><span>冲击指数 gamma</span><input v-model.number="model.impactGamma" type="number" min="0.25" max="4" step="0.05" @input="markCustom" /></label>
      </div>
    </template>
  </div>
</template>

<style scoped>
.execution-model {
  display: grid;
  gap: 10px;
}

.execution-model__modes {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-subtle, #f8fafc);
}

.execution-model__mode {
  position: relative;
  display: grid;
  min-height: 64px;
  grid-template-columns: 20px minmax(0, 1fr) auto;
  gap: 10px;
  align-items: center;
  border: 0;
  border-right: 1px solid var(--bt-line, #d7e3dc);
  background: transparent;
  padding: 10px 12px;
  color: var(--bt-text, #334155);
  text-align: left;
}

.execution-model__mode:last-child {
  border-right: 0;
}

.execution-model__mode--active {
  box-shadow: inset 0 -2px 0 var(--bt-green-solid, #059669);
  background: #ffffff;
  color: var(--bt-green, #047857);
}

.execution-model__mode--preview {
  box-shadow: inset 0 -2px 0 #d97706;
  color: #92400e;
}

.execution-model__mode span,
.execution-model__mode strong,
.execution-model__mode small {
  display: block;
  min-width: 0;
}

.execution-model__mode small {
  margin-top: 3px;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
}

.execution-model__mode b {
  border: 1px solid #f59e0b;
  padding: 2px 5px;
  color: #92400e;
  font-size: 9px;
}

.execution-model__mode b.execution-model__ready {
  border-color: #059669;
  color: #047857;
}

.execution-model__icon {
  width: 18px;
  height: 18px;
}

.execution-model__small-icon,
.execution-model__status-icon,
.execution-model__chevron {
  width: 14px;
  height: 14px;
  flex: 0 0 auto;
}

.execution-model__preview-status {
  display: flex;
  align-items: center;
  gap: 8px;
  border: 1px solid #fcd34d;
  background: #fffbeb;
  padding: 9px 10px;
  color: #92400e;
  font-size: 12px;
  font-weight: 700;
}

.execution-model__section-head {
  display: flex;
  align-items: end;
  justify-content: space-between;
}

.execution-model__section-head h5,
.execution-model__section-head p {
  margin: 0;
}

.execution-model__section-head h5 {
  color: var(--bt-ink, #0f172a);
  font-size: 12px;
}

.execution-model__section-head p {
  margin-top: 3px;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
}

.execution-model__presets {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
}

.execution-model__preset {
  min-height: 92px;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 10px;
  color: var(--bt-text, #334155);
  text-align: left;
}

.execution-model__preset strong,
.execution-model__preset span,
.execution-model__preset small {
  display: block;
}

.execution-model__preset span,
.execution-model__preset small {
  margin-top: 5px;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
  line-height: 1.4;
}

.execution-model__preset--active {
  border-color: #d97706;
  box-shadow: inset 3px 0 0 #d97706;
  background: #ffffff;
}

.execution-model__invariants {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.execution-model__invariants span {
  display: inline-flex;
  min-height: 28px;
  align-items: center;
  gap: 5px;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: #ffffff;
  padding: 4px 8px;
  color: var(--bt-text, #334155);
  font-size: 11px;
}

.execution-model__advanced-toggle {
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

.execution-model__chevron {
  transition: transform 160ms ease;
}

.execution-model__chevron--open {
  transform: rotate(180deg);
}

.execution-model__advanced {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  border-top: 1px solid var(--bt-line-soft, #e2e8f0);
  padding-top: 10px;
}

.execution-model__advanced--open {
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  padding: 10px;
}

.execution-model__advanced label {
  display: grid;
  gap: 5px;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
}

.execution-model__advanced input,
.execution-model__advanced select {
  width: 100%;
  height: 36px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: #ffffff;
  padding: 0 9px;
  color: var(--bt-ink, #0f172a);
  font-size: 12px;
}

@media (max-width: 900px) {
  .execution-model__presets,
  .execution-model__advanced {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 620px) {
  .execution-model__modes,
  .execution-model__presets,
  .execution-model__advanced {
    grid-template-columns: 1fr;
  }

  .execution-model__mode {
    border-right: 0;
    border-bottom: 1px solid var(--bt-line, #d7e3dc);
  }
}
</style>

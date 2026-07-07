<script setup>
const form = defineModel('form', { type: Object, required: true })

defineProps({
  generating: Boolean,
  preparingData: Boolean,
  runningHft: Boolean,
  loadingRuns: Boolean,
  canExport: Boolean,
  strategies: { type: Array, default: () => [] },
  parameterSets: { type: Array, default: () => [] },
  datasets: { type: Array, default: () => [] },
  selectedRunLabel: { type: String, default: '' },
})

defineEmits(['prepare-data', 'generate', 'run-hft', 'refresh', 'export-json', 'export-csv'])

const intervals = ['1m', '5m', '15m', '1h', '4h', '1d']
</script>

<template>
  <section class="backtest-toolbar">
    <div class="backtest-toolbar__status">
      <span class="backtest-chip">{{ form.useBinanceData ? 'Binance 公共数据' : '模拟数据' }}</span>
      <span class="backtest-toolbar__text">{{ selectedRunLabel || '选择一条报告后查看完整收益、风险和成交明细。' }}</span>
    </div>

    <div class="backtest-toolbar__matrix">
      <fieldset class="backtest-toolbar__group">
        <legend>标的与区间</legend>
        <div class="backtest-toolbar__fields backtest-toolbar__fields--market">
          <label class="backtest-toolbar__field">
            <span>交易对</span>
            <input v-model="form.symbol" class="backtest-input" />
          </label>
          <label class="backtest-toolbar__field">
            <span>K 线周期</span>
            <select v-model="form.interval" class="backtest-input">
              <option v-for="item in intervals" :key="item" :value="item">{{ item }}</option>
            </select>
          </label>
          <label class="backtest-toolbar__field">
            <span>开始日期</span>
            <input v-model="form.startDate" type="date" class="backtest-input" />
          </label>
          <label class="backtest-toolbar__field">
            <span>结束日期</span>
            <input v-model="form.endDate" type="date" class="backtest-input" />
          </label>
          <label class="backtest-toolbar__field">
            <span>初始资金</span>
            <input v-model.number="form.initialCapital" type="number" step="100" min="1000" class="backtest-input" />
          </label>
        </div>
      </fieldset>

      <fieldset class="backtest-toolbar__group">
        <legend>数据与筛选</legend>
        <div class="backtest-toolbar__fields backtest-toolbar__fields--data">
          <label class="backtest-toolbar__field backtest-toolbar__field--wide">
            <span>HFT 数据集</span>
            <select v-model="form.dataPath" class="backtest-input">
              <option value="">未选择本地 HFT 数据集</option>
              <option v-for="item in datasets" :key="item.path" :value="item.path">{{ item.name }}</option>
            </select>
          </label>
          <label class="backtest-toolbar__field">
            <span>报告策略</span>
            <select v-model="form.strategyId" class="backtest-input">
              <option value="all">全部策略</option>
              <option v-for="item in strategies" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </label>
          <label class="backtest-toolbar__field">
            <span>参数集</span>
            <select v-model="form.parameterSetId" class="backtest-input">
              <option value="all">全部参数集</option>
              <option v-for="item in parameterSets" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </label>
          <label class="backtest-toolbar__toggle">
            <input v-model="form.useBinanceData" type="checkbox" />
            <span>优先使用 Binance 公共下载数据</span>
          </label>
        </div>
      </fieldset>

      <fieldset class="backtest-toolbar__group">
        <legend>成交模型</legend>
        <div class="backtest-toolbar__fields backtest-toolbar__fields--execution">
          <label class="backtest-toolbar__field">
            <span>回放策略</span>
            <select v-model="form.hftStrategy" class="backtest-input">
              <option value="aggressive-replay">主动吃单回放</option>
              <option value="tiny-maker">微型挂单</option>
            </select>
          </label>
          <label class="backtest-toolbar__field">
            <span>最小报价单位</span>
            <input v-model.number="form.tickSize" type="number" step="0.01" class="backtest-input" />
          </label>
          <label class="backtest-toolbar__field">
            <span>最小下单单位</span>
            <input v-model.number="form.lotSize" type="number" step="0.00001" class="backtest-input" />
          </label>
          <label class="backtest-toolbar__field">
            <span>单笔数量</span>
            <input v-model.number="form.orderQty" type="number" step="0.00001" class="backtest-input" />
          </label>
          <label class="backtest-toolbar__field">
            <span>最大步数</span>
            <input v-model.number="form.maxSteps" type="number" step="1" class="backtest-input" />
          </label>
        </div>
      </fieldset>

      <div class="backtest-toolbar__group backtest-toolbar__group--actions">
        <div class="backtest-toolbar__actions">
          <button class="backtest-button backtest-button--primary" :disabled="generating" @click="$emit('generate')">
            {{ generating ? '生成中...' : '生成分析报告' }}
          </button>
          <button class="backtest-button backtest-button--accent" :disabled="preparingData" @click="$emit('prepare-data')">
            {{ preparingData ? '准备数据中...' : '准备 Binance 数据' }}
          </button>
          <button class="backtest-button backtest-button--accent" :disabled="runningHft || !form.dataPath" @click="$emit('run-hft')">
            {{ runningHft ? '回放中...' : '运行 HFT 回放' }}
          </button>
          <button class="backtest-button" :disabled="loadingRuns" @click="$emit('refresh')">
            刷新报告
          </button>
          <button class="backtest-button" :disabled="!canExport" @click="$emit('export-json')">
            导出 JSON
          </button>
          <button class="backtest-button" :disabled="!canExport" @click="$emit('export-csv')">
            导出 CSV
          </button>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.backtest-toolbar {
  display: grid;
  gap: 12px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 18px;
  color: var(--bt-ink, #0f172a);
}

.backtest-toolbar__matrix {
  display: grid;
  grid-template-columns: 1.3fr 1fr;
  gap: 12px;
}

.backtest-toolbar__group {
  display: grid;
  gap: 12px;
  margin: 0;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 12px;
}

.backtest-toolbar__group legend {
  padding: 0 6px;
  color: var(--bt-text, #334155);
  font-size: 12px;
  font-weight: 700;
}

.backtest-toolbar__group--actions {
  align-content: start;
}

.backtest-toolbar__fields {
  display: grid;
  gap: 12px;
}

.backtest-toolbar__fields--market {
  grid-template-columns: repeat(5, minmax(0, 1fr));
}

.backtest-toolbar__fields--data,
.backtest-toolbar__fields--execution {
  grid-template-columns: repeat(2, minmax(0, 1fr));
}

.backtest-toolbar__field {
  display: grid;
  gap: 6px;
  align-content: start;
  font-size: 12px;
  color: var(--bt-muted, #64748b);
}

.backtest-toolbar__field--wide {
  grid-column: span 2;
}

.backtest-toolbar__actions {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.backtest-toolbar__toggle {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 40px;
  font-size: 12px;
  color: var(--bt-text, #334155);
}

.backtest-toolbar__status {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.backtest-toolbar__text {
  font-size: 12px;
  color: var(--bt-muted, #64748b);
}

.backtest-input {
  height: 40px;
  width: 100%;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 0 12px;
  color: var(--bt-ink, #0f172a);
  outline: none;
}

.backtest-input:focus {
  border-color: var(--bt-green-solid, #059669);
  box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.12);
}

.backtest-button {
  height: 40px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  padding: 0 14px;
  color: var(--bt-text, #334155);
  font-weight: 600;
  white-space: nowrap;
}

.backtest-button--primary {
  border-color: var(--bt-green-solid, #059669);
  background: var(--bt-green-solid, #059669);
  color: white;
}

.backtest-button--accent {
  border-color: var(--bt-line, #d7e3dc);
  background: var(--bt-green-soft, #ecfdf5);
  color: var(--bt-green, #047857);
}

.backtest-button:disabled {
  opacity: 0.5;
}

.backtest-chip {
  display: inline-flex;
  align-items: center;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-green-soft, #ecfdf5);
  padding: 4px 8px;
  font-size: 11px;
  font-weight: 700;
  color: var(--bt-green, #047857);
}

@media (max-width: 1280px) {
  .backtest-toolbar__matrix {
    grid-template-columns: 1fr;
  }

  .backtest-toolbar__fields--market {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}

@media (max-width: 900px) {
  .backtest-toolbar__fields--market,
  .backtest-toolbar__fields--data,
  .backtest-toolbar__fields--execution {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .backtest-toolbar__field--wide {
    grid-column: span 2;
  }
}

@media (max-width: 640px) {
  .backtest-toolbar__fields--market,
  .backtest-toolbar__fields--data,
  .backtest-toolbar__fields--execution,
  .backtest-toolbar__actions {
    grid-template-columns: 1fr;
  }

  .backtest-toolbar__field--wide {
    grid-column: span 1;
  }
}
</style>

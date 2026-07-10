<script setup>
import { computed, ref } from 'vue'

const props = defineProps({
  inventory: { type: Object, default: () => ({ hftDatasets: [], l1Datasets: [], rawFeeds: [], binanceKlines: [], csvKlines: [] }) },
  selectedPath: { type: String, default: '' },
  csvImport: { type: Object, default: null },
  uploadingCsv: { type: Boolean, default: false },
})

const emit = defineEmits(['select-dataset', 'upload-csv'])

const sourceFilter = ref('all')
const statusFilter = ref('all')
const csvFile = ref(null)
const csvSymbol = ref('BTCUSDT')
const csvInterval = ref('1h')
const csvExchange = ref('Custom')
const csvError = ref('')

const datasets = computed(() => [
  ...(props.inventory.l1Datasets || []).map((item) => normalizeDataset(item, 'L1')),
  ...(props.inventory.rawFeeds || []).map((item) => normalizeDataset(item, 'Raw')),
  ...(props.inventory.binanceKlines || []).map((item) => normalizeDataset(item, 'Kline')),
  ...(props.inventory.csvKlines || []).map((item) => normalizeDataset(item, 'CSV')),
])

const filteredDatasets = computed(() =>
  datasets.value.filter((item) => {
    if (sourceFilter.value !== 'all' && item.kind !== sourceFilter.value) return false
    if (statusFilter.value !== 'all' && item.status !== statusFilter.value) return false
    return true
  }),
)

const selectedDataset = computed(
  () => datasets.value.find((item) => item.path === props.selectedPath) || filteredDatasets.value[0] || null,
)

const totals = computed(() => ({
  datasets: datasets.value.length,
  ready: datasets.value.filter((item) => item.status === 'Ready').length,
  incomplete: datasets.value.filter((item) => item.status === 'Incomplete').length,
  error: datasets.value.filter((item) => item.status === 'Error').length,
}))

const qualityChecks = computed(() => {
  const item = selectedDataset.value
  if (!item) return []
  if (item.kind === 'L1') {
    return [
      { label: 'Manifest 文件', value: formatInteger(item.files), ok: item.files > 0 },
      { label: '采集断档', value: formatInteger(item.gapCount), ok: item.gapCount === 0 },
      { label: '完整性错误', value: formatInteger(item.errors?.length || 0), ok: !item.errors?.length },
      { label: 'Schema', value: item.schemaVersion || '--', ok: item.schemaVersion === 'l1-v1' },
    ]
  }
  return [
    { label: '时间戳连续性', value: formatPercent(item.completeness), ok: item.completeness >= 0.99 },
    { label: '缺失 K 线', value: formatInteger(item.missingBars), ok: item.missingBars === 0 },
    { label: '重复 K 线', value: formatInteger(item.duplicateBars), ok: item.duplicateBars === 0 },
    { label: 'OHLC 合理性异常', value: formatInteger(item.ohlcAnomalies), ok: item.ohlcAnomalies === 0 },
    { label: '异常价格', value: formatInteger(item.priceAnomalies), ok: item.priceAnomalies === 0 },
    { label: '异常成交量', value: formatInteger(item.volumeAnomalies), ok: item.volumeAnomalies === 0 },
  ]
})

function normalizeDataset(item, kind) {
  return {
    ...item,
    kind,
    exchange: item.exchange || (kind === 'Kline' ? 'Binance' : kind === 'CSV' ? 'Custom' : 'Local'),
    marketType: item.marketType || 'Spot',
    symbol: item.symbol || symbolFromName(item.name),
    interval: item.interval || (kind === 'Raw' ? 'tick' : '--'),
    rows: item.rows ?? item.bars ?? item.lineCount ?? 0,
    source: item.source || kind,
    datasetVersion: item.datasetVersion || '--',
    completeness: Number(item.completeness ?? 0),
    missingBars: Number(item.missingBars ?? 0),
    duplicateBars: Number(item.duplicateBars ?? 0),
    ohlcAnomalies: Number(item.ohlcAnomalies ?? 0),
    priceAnomalies: Number(item.priceAnomalies ?? 0),
    volumeAnomalies: Number(item.volumeAnomalies ?? 0),
    qualityScore: Number(item.qualityScore ?? (item.error ? 0 : 100)),
    status: item.status || (item.error ? 'Error' : 'Ready'),
    gapCount: Number(item.gapCount ?? item.gaps?.length ?? 0),
  }
}

function symbolFromName(name = '') {
  const match = String(name).toUpperCase().match(/[A-Z0-9]{3,20}/)
  return match?.[0] || '--'
}

function formatBytes(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  if (number >= 1024 * 1024) return `${(number / (1024 * 1024)).toFixed(2)} MB`
  if (number >= 1024) return `${(number / 1024).toFixed(1)} KB`
  return `${number.toFixed(0)} B`
}

function formatTime(value) {
  if (!value) return '--'
  return new Date(Number(value) * 1000).toISOString().replace('T', ' ').slice(0, 16)
}

function formatNumber(value, digits = 2) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString(undefined, {
    maximumFractionDigits: digits,
    minimumFractionDigits: digits,
  })
}

function formatInteger(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString(undefined, { maximumFractionDigits: 0 })
}

function formatPercent(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return `${(number * 100).toFixed(2)}%`
}

function handleFileChange(event) {
  csvFile.value = event.target.files?.[0] || null
  csvError.value = ''
}

async function submitCsvUpload() {
  csvError.value = ''
  if (!csvFile.value) {
    csvError.value = '请选择 CSV 文件。'
    return
  }
  const content = await csvFile.value.text()
  emit('upload-csv', {
    fileName: csvFile.value.name,
    content,
    symbol: csvSymbol.value,
    interval: csvInterval.value,
    exchange: csvExchange.value || 'Custom',
    marketType: 'Spot',
  })
}
</script>

<template>
  <section class="dataset-panel">
    <div class="dataset-panel__header">
      <div>
        <h4>历史数据中心</h4>
        <p>按 PRD 统一查看数据版本、完整度、质量评分、缺失 K 线和异常统计。</p>
      </div>
      <div class="dataset-panel__counts">
        <span>{{ totals.datasets }} 数据集</span>
        <span>{{ totals.ready }} Ready</span>
        <span>{{ totals.incomplete }} Incomplete</span>
        <span>{{ totals.error }} Error</span>
      </div>
    </div>

    <div class="dataset-panel__filters">
      <label>
        <span>数据来源</span>
        <select v-model="sourceFilter">
          <option value="all">全部</option>
          <option value="Raw">原始流</option>
          <option value="L1">Observed L1</option>
          <option value="Kline">K 线</option>
          <option value="CSV">CSV</option>
        </select>
      </label>
      <label>
        <span>状态</span>
        <select v-model="statusFilter">
          <option value="all">全部</option>
          <option value="Ready">Ready</option>
          <option value="Incomplete">Incomplete</option>
          <option value="Error">Error</option>
        </select>
      </label>
    </div>

    <div class="dataset-panel__upload">
      <div>
        <h5>CSV 导入</h5>
        <p>支持自动识别 timestamp / open / high / low / close / volume 字段，导入后立即生成预览和质量评分。</p>
      </div>
      <div class="dataset-panel__upload-grid">
        <label>
          <span>CSV 文件</span>
          <input type="file" accept=".csv,text/csv" @change="handleFileChange" />
        </label>
        <label>
          <span>交易对</span>
          <input v-model="csvSymbol" type="text" />
        </label>
        <label>
          <span>周期</span>
          <select v-model="csvInterval">
            <option value="1m">1m</option>
            <option value="5m">5m</option>
            <option value="15m">15m</option>
            <option value="1h">1h</option>
            <option value="4h">4h</option>
            <option value="1d">1d</option>
          </select>
        </label>
        <label>
          <span>交易所</span>
          <input v-model="csvExchange" type="text" />
        </label>
        <button :disabled="uploadingCsv" @click="submitCsvUpload">
          {{ uploadingCsv ? '导入中...' : '导入并检查' }}
        </button>
      </div>
      <div v-if="csvError" class="dataset-panel__upload-error">{{ csvError }}</div>
      <div v-if="csvImport" class="dataset-panel__import-result">
        <div>
          <span>字段识别</span>
          <strong>
            timestamp={{ csvImport.fieldMapping?.timestamp || '--' }},
            open={{ csvImport.fieldMapping?.open || '--' }},
            high={{ csvImport.fieldMapping?.high || '--' }},
            low={{ csvImport.fieldMapping?.low || '--' }},
            close={{ csvImport.fieldMapping?.close || '--' }},
            volume={{ csvImport.fieldMapping?.volume || '--' }}
          </strong>
        </div>
        <div>
          <span>导入结果</span>
          <strong>{{ csvImport.rowCount || 0 }} 行 · 质量分 {{ formatNumber(csvImport.dataset?.qualityScore, 1) }} · {{ csvImport.dataset?.status }}</strong>
        </div>
        <div class="dataset-panel__preview">
          <table>
            <thead>
              <tr>
                <th>时间</th>
                <th>Open</th>
                <th>High</th>
                <th>Low</th>
                <th>Close</th>
                <th>Volume</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in csvImport.preview || []" :key="`${row.time}-${row.close}`">
                <td>{{ row.time }}</td>
                <td>{{ formatNumber(row.open, 8) }}</td>
                <td>{{ formatNumber(row.high, 8) }}</td>
                <td>{{ formatNumber(row.low, 8) }}</td>
                <td>{{ formatNumber(row.close, 8) }}</td>
                <td>{{ formatNumber(row.volume, 8) }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>

    <div class="dataset-panel__table-wrap">
      <table>
        <thead>
          <tr>
            <th>数据集名称</th>
            <th>交易所</th>
            <th>市场</th>
            <th>交易对</th>
            <th>周期</th>
            <th>时间范围</th>
            <th>K 线/行数</th>
            <th>完整度</th>
            <th>缺失</th>
            <th>重复</th>
            <th>异常</th>
            <th>质量分</th>
            <th>状态</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="item in filteredDatasets"
            :key="item.path"
            :class="item.path === selectedPath ? 'dataset-panel__row--active' : ''"
            @click="$emit('select-dataset', item.path)"
          >
            <td>
              <strong>{{ item.name }}</strong>
              <small>{{ item.datasetVersion }}</small>
            </td>
            <td>{{ item.exchange }}</td>
            <td>{{ item.marketType }}</td>
            <td class="font-mono">{{ item.symbol }}</td>
            <td>{{ item.interval }}</td>
            <td>{{ formatTime(item.firstTime) }} - {{ formatTime(item.lastTime) }}</td>
            <td class="font-mono">{{ formatInteger(item.rows) }}</td>
            <td>{{ formatPercent(item.completeness) }}</td>
            <td>{{ formatInteger(item.missingBars) }}</td>
            <td>{{ formatInteger(item.duplicateBars) }}</td>
            <td>{{ formatInteger(item.ohlcAnomalies + item.priceAnomalies + item.volumeAnomalies) }}</td>
            <td>
              <span class="dataset-panel__score" :class="item.qualityScore < 90 ? 'dataset-panel__score--warn' : ''">
                {{ formatNumber(item.qualityScore, 1) }}
              </span>
            </td>
            <td>
              <span class="dataset-panel__status" :class="`dataset-panel__status--${item.status.toLowerCase()}`">
                {{ item.status }}
              </span>
            </td>
          </tr>
        </tbody>
      </table>
      <div v-if="!filteredDatasets.length" class="dataset-panel__empty">暂无符合条件的数据集。</div>
    </div>

    <div v-if="selectedDataset" class="dataset-panel__detail">
      <div class="dataset-panel__selected">
        <span>当前数据集</span>
        <strong>{{ selectedDataset.name }}</strong>
        <small>{{ selectedDataset.path }}</small>
        <small>{{ formatBytes(selectedDataset.bytes) }} · 最近更新 {{ formatTime(selectedDataset.modified) }}</small>
      </div>

      <div class="dataset-panel__quality">
        <article v-for="check in qualityChecks" :key="check.label" :class="check.ok ? 'ok' : 'warn'">
          <span>{{ check.label }}</span>
          <strong>{{ check.value }}</strong>
        </article>
      </div>
    </div>
  </section>
</template>

<style scoped>
.dataset-panel {
  display: grid;
  gap: 14px;
}

.dataset-panel__header {
  display: flex;
  justify-content: space-between;
  gap: 12px;
  align-items: flex-start;
}

.dataset-panel__header h4 {
  margin: 0;
  color: var(--bt-ink, #0f172a);
  font-size: 16px;
}

.dataset-panel__header p {
  margin: 5px 0 0;
  font-size: 12px;
  color: var(--bt-muted, #64748b);
}

.dataset-panel__counts,
.dataset-panel__filters {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.dataset-panel__counts span {
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-green-soft, #ecfdf5);
  padding: 5px 8px;
  color: var(--bt-green, #047857);
  font-size: 11px;
  font-weight: 700;
}

.dataset-panel__filters label {
  display: grid;
  gap: 5px;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
  font-weight: 700;
}

.dataset-panel__filters select {
  height: 34px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #fff);
  padding: 0 10px;
}

.dataset-panel__upload {
  display: grid;
  gap: 12px;
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 12px;
}

.dataset-panel__upload h5 {
  margin: 0;
  color: var(--bt-ink, #0f172a);
  font-size: 14px;
}

.dataset-panel__upload p {
  margin: 5px 0 0;
  color: var(--bt-muted, #64748b);
  font-size: 12px;
  line-height: 1.5;
}

.dataset-panel__upload-grid {
  display: grid;
  grid-template-columns: minmax(240px, 1.2fr) repeat(3, minmax(120px, 0.7fr)) auto;
  gap: 10px;
  align-items: end;
}

.dataset-panel__upload label {
  display: grid;
  gap: 5px;
}

.dataset-panel__upload label span,
.dataset-panel__import-result span {
  color: var(--bt-muted, #64748b);
  font-size: 11px;
  font-weight: 700;
}

.dataset-panel__upload input,
.dataset-panel__upload select {
  min-height: 34px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #fff);
  padding: 7px 9px;
  color: var(--bt-ink, #0f172a);
  font-size: 12px;
}

.dataset-panel__upload button {
  min-height: 34px;
  border: 1px solid var(--bt-green-solid, #059669);
  background: var(--bt-green-soft, #ecfdf5);
  color: var(--bt-green, #047857);
  padding: 0 12px;
  font-size: 12px;
  font-weight: 800;
}

.dataset-panel__upload button:disabled {
  opacity: 0.55;
}

.dataset-panel__upload-error {
  border: 1px solid #fecdd3;
  background: var(--bt-red-soft, #fff1f2);
  padding: 8px 10px;
  color: var(--bt-red, #be123c);
  font-size: 12px;
}

.dataset-panel__import-result {
  display: grid;
  gap: 10px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #fff);
  padding: 10px;
}

.dataset-panel__import-result strong {
  display: block;
  margin-top: 5px;
  color: var(--bt-ink, #0f172a);
  font-size: 12px;
}

.dataset-panel__preview {
  overflow-x: auto;
}

.dataset-panel__preview table {
  min-width: 760px;
}

.dataset-panel__table-wrap {
  overflow-x: auto;
  border: 1px solid var(--bt-line, #d7e3dc);
}

.dataset-panel table {
  width: 100%;
  min-width: 1280px;
  border-collapse: collapse;
  background: var(--bt-panel, #fff);
}

.dataset-panel th,
.dataset-panel td {
  border-bottom: 1px solid var(--bt-line-soft, #e2e8f0);
  padding: 10px 8px;
  text-align: left;
  color: var(--bt-text, #334155);
  font-size: 12px;
}

.dataset-panel th {
  background: var(--bt-subtle, #f8fafc);
  color: var(--bt-muted, #64748b);
  font-size: 11px;
  font-weight: 800;
}

.dataset-panel td strong,
.dataset-panel td small {
  display: block;
}

.dataset-panel td small {
  margin-top: 3px;
  color: var(--bt-muted, #64748b);
  font-family: ui-monospace, SFMono-Regular, Consolas, monospace;
  font-size: 10px;
}

.dataset-panel tbody tr {
  cursor: pointer;
}

.dataset-panel tbody tr:hover td,
.dataset-panel__row--active td {
  background: var(--bt-green-soft, #ecfdf5);
}

.dataset-panel__score,
.dataset-panel__status {
  display: inline-flex;
  border: 1px solid var(--bt-line, #d7e3dc);
  padding: 3px 6px;
  font-weight: 800;
}

.dataset-panel__score {
  color: var(--bt-green, #047857);
}

.dataset-panel__score--warn {
  color: var(--bt-amber, #92400e);
}

.dataset-panel__status--ready {
  color: var(--bt-green, #047857);
}

.dataset-panel__status--incomplete {
  color: var(--bt-amber, #92400e);
}

.dataset-panel__status--error {
  color: var(--bt-red, #be123c);
}

.dataset-panel__detail {
  display: grid;
  grid-template-columns: 0.9fr 1.6fr;
  gap: 12px;
}

.dataset-panel__selected,
.dataset-panel__quality article {
  border: 1px solid var(--bt-line-soft, #e2e8f0);
  background: var(--bt-subtle, #f8fafc);
  padding: 12px;
}

.dataset-panel__selected span,
.dataset-panel__selected small,
.dataset-panel__quality span {
  display: block;
  color: var(--bt-muted, #64748b);
  font-size: 11px;
}

.dataset-panel__selected strong,
.dataset-panel__quality strong {
  display: block;
  margin-top: 6px;
  color: var(--bt-ink, #0f172a);
}

.dataset-panel__quality {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}

.dataset-panel__quality article.warn {
  border-color: #fcd34d;
  background: var(--bt-amber-soft, #fffbeb);
}

.dataset-panel__empty {
  padding: 16px;
  color: var(--bt-muted, #64748b);
  font-size: 12px;
}

@media (max-width: 1080px) {
  .dataset-panel__header,
  .dataset-panel__detail {
    display: grid;
    grid-template-columns: 1fr;
  }

  .dataset-panel__upload-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .dataset-panel__quality {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}

@media (max-width: 720px) {
  .dataset-panel__quality {
    grid-template-columns: 1fr;
  }

  .dataset-panel__upload-grid {
    grid-template-columns: 1fr;
  }
}
</style>

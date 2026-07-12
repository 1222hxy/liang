<script setup>
import { computed } from 'vue'
import { displayParameterLabel, displayStrategyDescription, displayStrategyName } from './backtestDisplay'

const props = defineProps({
  summary: { type: Object, default: null },
  strategy: { type: Object, default: null },
})

function formatNumber(value, digits = 2) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString(undefined, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  })
}

function formatPercent(value) {
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return `${(number * 100).toFixed(2)}%`
}

const cards = computed(() => {
  if (!props.summary) return []
  return [
    { label: '初始资金', value: formatNumber(props.summary.initialCapital, 2) },
    { label: '期末资金', value: formatNumber(props.summary.finalCapital, 2) },
    { label: '净利润', value: formatNumber(props.summary.netProfit, 2), positive: props.summary.netProfit >= 0 },
    { label: '累计收益率', value: formatPercent(props.summary.totalReturn), positive: props.summary.totalReturn >= 0 },
    { label: '年化收益率', value: formatPercent(props.summary.annualizedReturn), positive: props.summary.annualizedReturn >= 0 },
    { label: '最大回撤', value: formatPercent(props.summary.maxDrawdown), danger: true },
    { label: '夏普比率', value: formatNumber(props.summary.sharpeRatio, 2) },
    { label: '索提诺比率', value: formatNumber(props.summary.sortinoRatio, 2) },
    { label: '卡玛比率', value: formatNumber(props.summary.calmarRatio, 2) },
    { label: '盈亏比', value: formatNumber(props.summary.profitFactor, 2) },
    { label: '盈亏金额比', value: formatNumber(props.summary.payoffRatio, 2) },
    { label: '期望收益/笔', value: formatNumber(props.summary.expectancy, 2), positive: props.summary.expectancy >= 0 },
    { label: '平均 R 倍数', value: formatNumber(props.summary.avgRMultiple, 2), positive: (props.summary.avgRMultiple ?? 0) >= 0 },
    { label: '胜率', value: formatPercent(props.summary.winRate) },
    { label: '交易笔数', value: props.summary.tradeCount ?? '--' },
    { label: '平均仓位暴露', value: formatPercent(props.summary.exposure) },
    { label: '换手率', value: formatNumber(props.summary.turnover, 2) },
    { label: '回撤持续(bar)', value: props.summary.maxDrawdownDurationBars ?? '--', danger: true },
    { label: '手续费', value: formatNumber(props.summary.fees, 2) },
    { label: '滑点成本', value: formatNumber(props.summary.slippage, 2) },
    { label: '精度损失', value: formatNumber(props.summary.precisionLoss, 4) },
    { label: '总交易成本', value: formatNumber(props.summary.totalTradingCost, 2), danger: props.summary.totalTradingCost > 0 },
    { label: '成本/净利润', value: formatPercent(props.summary.costToProfitRatio), danger: props.summary.costToProfitRatio > 0.3 },
  ]
})
</script>

<template>
  <section class="kpi-grid">
    <div class="kpi-grid__header">
      <div>
        <h3>{{ strategy ? displayStrategyName(strategy) : '回测摘要' }}</h3>
        <p>{{ strategy ? displayStrategyDescription(strategy) : '标准化绩效报告已就绪，可用于收益、风险和成交分析。' }}</p>
      </div>
      <div class="kpi-grid__badge">
        <span>{{ displayParameterLabel(strategy?.parameterLabel) || '预设' }}</span>
      </div>
    </div>

    <div class="kpi-grid__cards">
      <article
        v-for="item in cards"
        :key="item.label"
        class="kpi-card"
        :class="item.positive ? 'kpi-card--positive' : item.danger ? 'kpi-card--danger' : ''"
      >
        <span>{{ item.label }}</span>
        <strong>{{ item.value }}</strong>
      </article>
    </div>
  </section>
</template>

<style scoped>
.kpi-grid {
  display: grid;
  gap: 10px;
}

.kpi-grid__header {
  display: flex;
  justify-content: space-between;
  gap: 16px;
  align-items: flex-start;
}

.kpi-grid__header h3 {
  margin: 0;
  color: var(--bt-ink, #0f172a);
  font-size: 16px;
}

.kpi-grid__header p {
  margin: 6px 0 0;
  color: var(--bt-muted, #64748b);
  font-size: 12px;
  line-height: 1.4;
}

.kpi-grid__badge {
  border: 1px solid #fcd34d;
  background: var(--bt-amber-soft, #fffbeb);
  padding: 6px 8px;
  color: var(--bt-amber, #92400e);
  font-size: 12px;
  font-weight: 700;
}

.kpi-grid__cards {
  display: grid;
  grid-template-columns: repeat(7, minmax(0, 1fr));
  gap: 8px;
}

.kpi-card {
  display: grid;
  gap: 6px;
  border: 1px solid var(--bt-line, #d7e3dc);
  background: var(--bt-panel, #ffffff);
  min-height: 76px;
  padding: 10px;
  align-content: center;
}

.kpi-card span {
  font-size: 11px;
  font-weight: 600;
  color: var(--bt-muted, #64748b);
}

.kpi-card strong {
  color: var(--bt-ink, #0f172a);
  font-size: 19px;
  font-weight: 700;
  font-family: BinanceNova, Arial, sans-serif;
  font-variant-numeric: tabular-nums;
}

.kpi-card--positive strong {
  color: var(--bt-green, #047857);
}

.kpi-card--danger strong {
  color: var(--bt-red, #be123c);
}

@media (max-width: 1280px) {
  .kpi-grid__cards {
    grid-template-columns: repeat(4, minmax(0, 1fr));
  }
}

@media (max-width: 720px) {
  .kpi-grid__cards {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
}
</style>

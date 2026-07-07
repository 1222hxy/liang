const strategyLabels = {
  'trend-follow': '趋势跟随',
  'mean-reversion': '均值回归',
  'breakout-swing': '突破波段',
  'tiny-maker': '微型挂单',
  'aggressive-replay': '主动吃单回放',
}

const strategyDescriptions = {
  'trend-follow': '基于快慢均线扩张的只做多趋势样本，用于观察趋势段的资金曲线与回撤压力。',
  'mean-reversion': '基于短周期超跌后的只做多回归样本，用于评估回补速度、止损距离和持仓时长。',
  'breakout-swing': '基于近期区间高点突破的波段样本，持仓窗口更宽，重点观察假突破风险。',
  'tiny-maker': '使用现有微型 Maker 策略做 HftBacktest 真实回放。',
  'aggressive-replay': '主动吃单式回放，用于在较短 HFT 样本中稳定暴露成交与滑点。',
}

const parameterLabels = {
  balanced: '均衡',
  tight: '紧凑',
  wide: '宽松',
  replay: '回放',
  'replay+': '强化回放',
}

const sourceModeLabels = {
  'binance-download': 'Binance 公共数据',
  mock: '模拟数据',
  'hftbacktest-replay': 'HftBacktest 回放',
}

const directionLabels = {
  LONG: '做多',
  SHORT: '做空',
  BUY: '买入',
  SELL: '卖出',
}

const reasonLabels = {
  'trend-follow': '趋势跟随入场',
  'mean-reversion': '均值回归入场',
  'range-breakout': '区间突破入场',
  'scheduled-sample': '定时样本入场',
  'take-profit': '止盈',
  'stop-loss': '止损',
  'max-hold': '达到最长持仓',
  'mean-recovered': '均值回补',
  'breakout-failed': '突破失败',
  'end-of-sample': '样本结束',
}

const statusLabels = {
  CLOSED: '已平仓',
  OPEN: '持仓中',
  FILLED: '已成交',
  PARTIALLY_FILLED: '部分成交',
  REJECTED: '已拒绝',
  CANCELLED: '已取消',
}

export function displayStrategyName(strategy) {
  const id = typeof strategy === 'string' ? strategy : strategy?.id
  return strategyLabels[id] || strategy?.name || id || '--'
}

export function displayStrategyDescription(strategy) {
  const id = typeof strategy === 'string' ? strategy : strategy?.id
  return strategyDescriptions[id] || strategy?.description || '已生成标准化绩效报告，可继续检查收益、风险和成交明细。'
}

export function displayParameterLabel(value) {
  const key = String(value || '').toLowerCase()
  return parameterLabels[key] || value || '--'
}

export function displaySourceMode(value) {
  return sourceModeLabels[value] || value || '--'
}

export function displayDirection(value) {
  return directionLabels[value] || value || '--'
}

export function displayReason(value) {
  return reasonLabels[value] || value || '--'
}

export function displayStatus(value) {
  return statusLabels[value] || value || '--'
}

const strategyLabels = {
  'trend-follow': '趋势跟随',
  'mean-reversion': '均值回归',
  'breakout-swing': '突破波段',
  'macd-momentum': 'MACD 动量',
  'tiny-maker': '微型挂单',
  'aggressive-replay': '主动吃单回放',
}

const strategyDescriptions = {
  'trend-follow': 'EMA 快慢线交叉、ADX 趋势强度过滤，配 ATR 止损与移动止损的只做多趋势策略。',
  'mean-reversion': 'RSI 超卖且跌破布林带下轨买入、回到中轨离场的只做多均值回归策略。',
  'breakout-swing': 'Donchian 通道突破入场、ATR 移动止损跟随的波段突破策略。',
  'macd-momentum': 'MACD 柱状图由负转正（信号线金叉）入场、动量转弱离场的动量策略。',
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
  // 新引擎入场原因
  'ema-cross-adx': 'EMA 金叉+ADX 确认',
  'rsi-bb-oversold': 'RSI 超卖+布林下轨',
  'donchian-breakout': 'Donchian 通道突破',
  'macd-cross-up': 'MACD 金叉',
  // 出场原因
  'take-profit': '止盈',
  'stop-loss': '止损',
  'trailing-stop': '移动止损',
  'time-exit': '达到最长持仓',
  'max-hold': '达到最长持仓',
  'mean-recovered': '均值回补',
  'trend-fade': '趋势衰竭',
  'channel-breakdown': '通道跌破',
  'macd-cross-down': 'MACD 死叉',
  'breakout-failed': '突破失败',
  'end-of-range': '样本结束',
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

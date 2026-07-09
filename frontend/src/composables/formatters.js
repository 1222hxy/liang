// Pure formatting + number helpers extracted from App.vue.
// Kept framework-free so both spot components and (later) futures can reuse them.

export const QUOTE_ASSETS = ['USDT', 'USDC', 'FDUSD', 'BTC', 'ETH', 'BNB']

export function isBlankValue(value) {
  return value === null || value === undefined || value === ''
}

export function clampDigits(value, min, max) {
  const number = Number(value)
  if (!Number.isFinite(number)) return min
  return Math.min(Math.max(Math.round(number), min), max)
}

export function formatNumber(value, digits = 6) {
  if (isBlankValue(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return number.toLocaleString('en-US', {
    minimumFractionDigits: digits === 2 ? 2 : 0,
    maximumFractionDigits: digits,
  })
}

export function formatPrice(value, digits) {
  if (isBlankValue(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  const fractionDigits = digits === undefined ? 2 : clampDigits(digits, 0, 8)
  return number.toLocaleString('en-US', {
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  })
}

export function formatQuantity(value, digits) {
  if (isBlankValue(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  const fractionDigits = digits === undefined ? 5 : clampDigits(digits, 0, 8)
  return number.toLocaleString('en-US', {
    minimumFractionDigits: fractionDigits,
    maximumFractionDigits: fractionDigits,
  })
}

export function formatCompact(value, digits = 2) {
  if (isBlankValue(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  if (Math.abs(number) >= 1_000_000) return `${formatNumber(number / 1_000_000, digits)}M`
  if (Math.abs(number) >= 1_000) return `${formatNumber(number / 1_000, digits)}K`
  return formatNumber(number, digits)
}

export function formatPercent(value) {
  if (isBlankValue(value)) return '--'
  const number = Number(value)
  if (!Number.isFinite(number)) return '--'
  return `${formatNumber(number * 100, 4)}%`
}

export function formatTime(value) {
  if (!value) return '--'
  return new Date(value * 1000).toLocaleString()
}

export function formatClock(value) {
  if (!value) return '--'
  return new Date(value).toLocaleTimeString()
}

export function formatDateTimeMs(value) {
  if (!value || Number(value) <= 0) return '--'
  return new Date(Number(value)).toLocaleString()
}

export function stepPrecision(step) {
  const text = String(step)
  if (text.includes('e-')) return Number(text.split('e-')[1])
  const [, decimals = ''] = text.split('.')
  return decimals.replace(/0+$/, '').length
}

export function roundDownStep(value, step) {
  const number = Number(value)
  const size = Number(step)
  if (!Number.isFinite(number) || number <= 0) return 0
  if (!Number.isFinite(size) || size <= 0) return number
  const precision = Math.min(stepPrecision(size), 12)
  const scale = 10 ** precision
  const scaledStep = Math.round(size * scale)
  if (scaledStep <= 0) return number
  const units = Math.floor((number * scale) / scaledStep + 1e-9)
  return Number(((units * scaledStep) / scale).toFixed(precision))
}

export function roundDownPrecision(value, precision) {
  const number = Number(value)
  const digits = Number(precision)
  if (!Number.isFinite(number) || number <= 0) return 0
  if (!Number.isFinite(digits) || digits < 0) return number
  const safeDigits = Math.min(digits, 12)
  const scale = 10 ** safeDigits
  const units = Math.floor(number * scale + 1e-9)
  return Number((units / scale).toFixed(safeDigits))
}

export function toPositiveNumber(value) {
  const number = Number(value)
  return Number.isFinite(number) && number > 0 ? number : 0
}

export function splitSymbol(value) {
  const normalized = String(value || '').toUpperCase()
  const quote = QUOTE_ASSETS.find((asset) => normalized.endsWith(asset))
  if (!quote) return { base: normalized, quote: '' }
  return {
    base: normalized.slice(0, -quote.length),
    quote,
  }
}

export function formatSymbolPair(value, quote) {
  const normalized = String(value || '').toUpperCase()
  const suffix = String(quote || '').toUpperCase()
  if (suffix && normalized.endsWith(suffix)) {
    return `${normalized.slice(0, -suffix.length)}/${suffix}`
  }
  const pair = splitSymbol(normalized)
  return pair.quote ? `${pair.base}/${pair.quote}` : normalized
}

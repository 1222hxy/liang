const OKLCH_PATTERN = /^oklch\(\s*(-?[\d.]+)(%)?\s+(-?[\d.]+)\s+(-?[\d.]+)(?:deg)?(?:\s*\/\s*(-?[\d.]+)(%)?)?\s*\)$/i

function clamp(value: number, min = 0, max = 1) {
  return Math.min(max, Math.max(min, value))
}

function linearToSrgb(value: number) {
  const channel = clamp(value)
  return channel <= 0.0031308
    ? 12.92 * channel
    : 1.055 * channel ** (1 / 2.4) - 0.055
}

/** Lightweight Charts does not parse CSS Color 4 oklch() values. */
export function chartColor(value: string, fallback: string) {
  const normalized = value.trim()
  if (/^(?:#[\da-f]{3,8}|rgba?\()/i.test(normalized)) return normalized

  const match = normalized.match(OKLCH_PATTERN)
  if (!match) return fallback

  const lightness = Number(match[1]) / (match[2] ? 100 : 1)
  const chroma = Number(match[3])
  const hue = Number(match[4]) * Math.PI / 180
  const alpha = match[5] === undefined ? 1 : Number(match[5]) / (match[6] ? 100 : 1)
  if (![lightness, chroma, hue, alpha].every(Number.isFinite)) return fallback

  const a = chroma * Math.cos(hue)
  const b = chroma * Math.sin(hue)
  const lPrime = lightness + 0.3963377774 * a + 0.2158037573 * b
  const mPrime = lightness - 0.1055613458 * a - 0.0638541728 * b
  const sPrime = lightness - 0.0894841775 * a - 1.291485548 * b
  const l = lPrime ** 3
  const m = mPrime ** 3
  const s = sPrime ** 3

  const red = linearToSrgb(4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s)
  const green = linearToSrgb(-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s)
  const blue = linearToSrgb(-0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s)
  const channels = [red, green, blue].map((channel) => Math.round(channel * 255))

  return alpha < 1
    ? `rgba(${channels.join(', ')}, ${clamp(alpha)})`
    : `rgb(${channels.join(', ')})`
}

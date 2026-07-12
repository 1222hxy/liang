import { describe, expect, it } from 'vitest'
import { chartColor } from './chart-color'

describe('chartColor', () => {
  it('converts CSS oklch tokens to a Lightweight Charts compatible RGB value', () => {
    expect(chartColor('oklch(1 0 0)', '#fff')).toBe('rgb(255, 255, 255)')
    expect(chartColor('oklch(0 0 0)', '#fff')).toBe('rgb(0, 0, 0)')
    expect(chartColor('oklch(0.51 0.024 151)', '#fff')).toMatch(/^rgb\(\d+, \d+, \d+\)$/)
  })

  it('preserves supported colors and safely falls back for unknown syntax', () => {
    expect(chartColor('#15966a', '#fff')).toBe('#15966a')
    expect(chartColor('var(--missing)', '#15966a')).toBe('#15966a')
  })
})

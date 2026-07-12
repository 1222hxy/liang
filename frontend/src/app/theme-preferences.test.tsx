import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, describe, expect, it } from 'vitest'
import themeCss from '@/index.css?raw'
import { ThemePreferencesProvider, useThemePreferences } from './theme-preferences'

const storageKey = 'liang.theme.preferences'

function ThemeHarness() {
  const preferences = useThemePreferences()
  return (
    <button type="button" onClick={() => preferences.setPalette('ocean')}>
      {preferences.palette}
    </button>
  )
}

beforeEach(() => {
  window.localStorage.clear()
  delete document.documentElement.dataset.palette
  delete document.documentElement.dataset.radius
  delete document.documentElement.dataset.density
  delete document.documentElement.dataset.reduceMotion
})

describe('theme preferences', () => {
  it('applies and persists a non-financial palette', () => {
    render(
      <ThemePreferencesProvider>
        <ThemeHarness />
      </ThemePreferencesProvider>,
    )

    fireEvent.click(screen.getByRole('button', { name: 'financial' }))

    expect(screen.getByRole('button', { name: 'ocean' })).toBeInTheDocument()
    expect(document.documentElement.dataset.palette).toBe('ocean')
    expect(JSON.parse(window.localStorage.getItem(storageKey) || '{}')).toMatchObject({ palette: 'ocean' })

    const oceanSurfaceRules = themeCss.match(/\[data-palette="ocean"\]\s*\{([^}]*)\}/)?.[1] ?? ''
    expect(oceanSurfaceRules).toContain('--background: oklch(0.976 0.014 240)')
    expect(oceanSurfaceRules).toContain('--sidebar: oklch(0.955 0.026 240)')
    expect(oceanSurfaceRules).toContain('--card: oklch(0.996 0.004 240)')
  })

  it('rejects stale or unknown stored values', () => {
    window.localStorage.setItem(storageKey, JSON.stringify({
      palette: 'legacy-green',
      radius: 'oversized',
      density: 'tiny',
      reduceMotion: 'yes',
    }))

    render(
      <ThemePreferencesProvider>
        <ThemeHarness />
      </ThemePreferencesProvider>,
    )

    expect(screen.getByRole('button', { name: 'financial' })).toBeInTheDocument()
    expect(document.documentElement.dataset.palette).toBe('financial')
    expect(document.documentElement.dataset.radius).toBe('balanced')
    expect(document.documentElement.dataset.density).toBe('comfortable')
    expect(document.documentElement.dataset.reduceMotion).toBe('false')
  })
})

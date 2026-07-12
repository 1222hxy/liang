import { createContext, type PropsWithChildren, useContext, useLayoutEffect, useMemo, useState } from 'react'

export type PaletteName = 'financial' | 'graphite' | 'ocean' | 'violet' | 'amber'
export type RadiusName = 'precise' | 'balanced' | 'soft'
export type DensityName = 'comfortable' | 'compact'

interface ThemePreferences {
  palette: PaletteName
  radius: RadiusName
  density: DensityName
  reduceMotion: boolean
  setPalette: (value: PaletteName) => void
  setRadius: (value: RadiusName) => void
  setDensity: (value: DensityName) => void
  setReduceMotion: (value: boolean) => void
  reset: () => void
}

const THEME_PREFERENCES_STORAGE_KEY = 'liang.theme.preferences'

const paletteNames: PaletteName[] = ['financial', 'graphite', 'ocean', 'violet', 'amber']
const radiusNames: RadiusName[] = ['precise', 'balanced', 'soft']
const densityNames: DensityName[] = ['comfortable', 'compact']
const defaults = { palette: 'financial' as PaletteName, radius: 'balanced' as RadiusName, density: 'comfortable' as DensityName, reduceMotion: false }
const ThemePreferencesContext = createContext<ThemePreferences | null>(null)

function includes<T extends string>(values: T[], value: unknown): value is T {
  return typeof value === 'string' && values.includes(value as T)
}

function applyPreferences(preferences: typeof defaults) {
  const root = document.documentElement
  root.dataset.palette = preferences.palette
  root.dataset.radius = preferences.radius
  root.dataset.density = preferences.density
  root.dataset.reduceMotion = String(preferences.reduceMotion)
}

function loadThemePreferences() {
  try {
    const value = JSON.parse(window.localStorage.getItem(THEME_PREFERENCES_STORAGE_KEY) || '{}') as Partial<typeof defaults>
    return {
      palette: includes(paletteNames, value.palette) ? value.palette : defaults.palette,
      radius: includes(radiusNames, value.radius) ? value.radius : defaults.radius,
      density: includes(densityNames, value.density) ? value.density : defaults.density,
      reduceMotion: typeof value.reduceMotion === 'boolean' ? value.reduceMotion : defaults.reduceMotion,
    }
  } catch { return defaults }
}

export function ThemePreferencesProvider({ children }: PropsWithChildren) {
  const [preferences, setPreferences] = useState(loadThemePreferences)

  useLayoutEffect(() => {
    applyPreferences(preferences)
    window.localStorage.setItem(THEME_PREFERENCES_STORAGE_KEY, JSON.stringify(preferences))
  }, [preferences])

  const value = useMemo<ThemePreferences>(() => ({
    ...preferences,
    setPalette: (palette) => setPreferences((current) => ({ ...current, palette })),
    setRadius: (radius) => setPreferences((current) => ({ ...current, radius })),
    setDensity: (density) => setPreferences((current) => ({ ...current, density })),
    setReduceMotion: (reduceMotion) => setPreferences((current) => ({ ...current, reduceMotion })),
    reset: () => setPreferences(defaults),
  }), [preferences])

  return <ThemePreferencesContext.Provider value={value}>{children}</ThemePreferencesContext.Provider>
}

export function useThemePreferences() {
  const value = useContext(ThemePreferencesContext)
  if (!value) throw new Error('useThemePreferences must be used within ThemePreferencesProvider.')
  return value
}

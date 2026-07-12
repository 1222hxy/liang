import { onMounted, ref, watch } from 'vue'

const STORAGE_KEY = 'liang.theme'
const theme = ref(loadTheme())

function loadTheme() {
  if (typeof window === 'undefined') return 'light'
  try {
    const stored = window.localStorage.getItem(STORAGE_KEY)
    if (stored === 'dark' || stored === 'light') return stored
  } catch { /* localStorage unavailable */ }
  return window.matchMedia?.('(prefers-color-scheme: dark)').matches ? 'dark' : 'light'
}

function applyTheme(value) {
  if (typeof document === 'undefined') return
  document.documentElement.setAttribute('data-theme', value)
  try {
    window.localStorage.setItem(STORAGE_KEY, value)
  } catch { /* unavailable */ }
}

export function useTheme() {
  onMounted(() => {
    applyTheme(theme.value)
  })

  watch(theme, (value) => {
    applyTheme(value)
  })

  function toggle() {
    theme.value = theme.value === 'dark' ? 'light' : 'dark'
  }

  function setTheme(value) {
    if (value === 'dark' || value === 'light') {
      theme.value = value
    }
  }

  return {
    theme,
    toggle,
    setTheme,
    isDark: () => theme.value === 'dark',
  }
}

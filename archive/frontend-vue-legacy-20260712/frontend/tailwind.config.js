export default {
  content: ['./index.html', './src/**/*.{vue,js}'],
  theme: {
    extend: {
      fontFamily: {
        sans: ['BinanceNova', 'Arial', 'Helvetica Neue', 'sans-serif'],
        mono: ['BinanceNova', 'Arial', 'Helvetica Neue', 'sans-serif'],
      },
      colors: {
        ink: {
          950: 'var(--color-BgBase)',
          900: 'var(--color-BasicBg)',
          850: 'var(--color-SurfaceSunken)',
          800: 'var(--color-Line)',
        },
        line: 'var(--color-Line)',
        'line-strong': 'var(--color-LineStrong)',
        surface: {
          DEFAULT: 'var(--color-BasicBg)',
          sunken: 'var(--color-SurfaceSunken)',
          raised: 'var(--color-BasicBg)',
        },
        amber: {
          soft: 'var(--color-Warn)',
        },
      },
    },
  },
  plugins: [],
}

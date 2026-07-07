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
          950: '#f5faf7',
          900: '#ffffff',
          850: '#eef8f1',
          800: '#dcebe2',
        },
        line: '#e6ede9',
        'line-strong': '#d3ded7',
        surface: {
          DEFAULT: '#ffffff',
          sunken: '#f6faf8',
          raised: '#fbfdfc',
        },
        amber: {
          soft: '#b7791f',
        },
      },
    },
  },
  plugins: [],
}

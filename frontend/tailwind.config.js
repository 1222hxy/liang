export default {
  content: ['./index.html', './src/**/*.{vue,js}'],
  theme: {
    extend: {
      fontFamily: {
        sans: ['Inter', 'Segoe UI', 'Arial', 'sans-serif'],
        mono: ['JetBrains Mono', 'Cascadia Code', 'Consolas', 'monospace'],
      },
      colors: {
        ink: {
          950: '#f5faf7',
          900: '#ffffff',
          850: '#eef8f1',
          800: '#dcebe2',
        },
        line: '#d7e3dc',
        amber: {
          soft: '#b7791f',
        },
      },
    },
  },
  plugins: [],
}

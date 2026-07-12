import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {
    host: process.env.LIANG_FRONTEND_HOST || '127.0.0.1',
    port: Number(process.env.LIANG_FRONTEND_PORT || 7586),
    strictPort: true,
    proxy: {
      '/api': {
        target: process.env.LIANG_BACKEND_URL || 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
      '/ws': {
        target: process.env.LIANG_BACKEND_URL || 'http://127.0.0.1:8000',
        changeOrigin: true,
        ws: true,
      },
    },
  },
})

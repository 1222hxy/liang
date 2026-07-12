import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'
import path from 'node:path'

export default defineConfig(() => {
  const frontendHost = process.env.LIANG_FRONTEND_HOST?.trim()
  const frontendPort = optionalPort(process.env.LIANG_FRONTEND_PORT)
  const backendUrl = process.env.LIANG_BACKEND_URL?.trim()

  return {
    plugins: [react(), tailwindcss()],
    resolve: {
      alias: {
        '@': path.resolve(__dirname, './src'),
      },
    },
    server: {
      ...(frontendHost ? { host: frontendHost } : {}),
      ...(frontendPort ? { port: frontendPort, strictPort: true } : {}),
      ...(backendUrl
        ? {
            proxy: {
              '/api': { target: backendUrl, changeOrigin: true },
              '/ws': { target: backendUrl, changeOrigin: true, ws: true },
            },
          }
        : {}),
    },
  }
})

function optionalPort(value: string | undefined): number | undefined {
  if (!value?.trim()) return undefined
  const port = Number(value)
  if (!Number.isInteger(port) || port <= 0) {
    throw new Error('LIANG_FRONTEND_PORT must be a positive integer when provided.')
  }
  return port
}

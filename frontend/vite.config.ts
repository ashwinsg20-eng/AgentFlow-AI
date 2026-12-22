import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

const backend = process.env.AGENTFLOW_BACKEND ?? 'http://127.0.0.1:8788'
const server = {
  port: 5176,
  strictPort: true,
  host: '127.0.0.1',
  proxy: { '/api': { target: backend, changeOrigin: true } },
}

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server,
  preview: server,
})

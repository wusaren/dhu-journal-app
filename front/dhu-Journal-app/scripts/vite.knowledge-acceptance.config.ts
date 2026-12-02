import { defineConfig } from 'vite'
import { fileURLToPath, URL } from 'node:url'
import config from '../vite.config'

export default defineConfig({
  ...config,
  root: fileURLToPath(new URL('../', import.meta.url)),
  server: {
    host: '127.0.0.1', port: 5175, strictPort: true,
    proxy: { '/api': { target: 'http://127.0.0.1:5060', changeOrigin: true } },
  },
})

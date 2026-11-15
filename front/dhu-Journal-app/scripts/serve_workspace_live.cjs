// Dedicated Vite proxy for isolated live acceptance; never proxies to production :5000.
const path = require('node:path')
async function main() {
  const { createServer } = await import('vite')
  const port = Number(process.env.WORKSPACE_LIVE_FRONT_PORT), backend = Number(process.env.WORKSPACE_LIVE_BACK_PORT)
  if (!Number.isInteger(port) || !Number.isInteger(backend) || port < 1024 || backend < 1024) throw new Error('Explicit acceptance ports required')
  const server = await createServer({ root: path.resolve(__dirname, '..'), envFile: false,
    define: { 'import.meta.env.VITE_API_BASE_URL': JSON.stringify('/api') },
    server: { host: '127.0.0.1', port, strictPort: true, proxy: { '/api': { target: `http://127.0.0.1:${backend}`, changeOrigin: true }, '/acceptance': { target: `http://127.0.0.1:${backend}` } } },
  })
  await server.listen()
  console.log(`Isolated UI listening on http://127.0.0.1:${port}; backend ${backend}`)
  const stop = async () => { await server.close(); process.exit(0) }
  process.on('SIGINT', stop); process.on('SIGTERM', stop)
}
main().catch(error => { console.error(error); process.exitCode = 1 })

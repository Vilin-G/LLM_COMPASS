import { fileURLToPath, URL } from 'node:url'
import { defineConfig, loadEnv, type ProxyOptions } from 'vite'
import vue from '@vitejs/plugin-vue'

/**
 * 开发代理：
 * - 生产构建始终使用相对路径（`/conversations`、`/ask` 等），由 FastAPI 同源托管 frontend/dist，
 *   不硬编码 http://127.0.0.1:8000，避免 CORS / Cookie 跨域问题。
 * - 开发时通过 Vite proxy 转发到 VITE_API_TARGET（默认 http://127.0.0.1:8000），
 *   Cookie 仍然落在 Vite 源（同源），fetch 的 credentials: 'same-origin' 正常携带。
 * - SSE 端点关闭缓冲/压缩，并放宽超时，保证 token 帧逐条到达浏览器。
 */
const PROXY_PREFIXES = [
  '/conversations',
  '/ask',
  '/auth',
  '/sources',
  '/feedback',
  '/admin',
  '/knowledge',
  '/metrics',
  '/login',
  '/logout',
  '/livez',
  '/readyz',
  '/health',
]

function isEventStreamRequest(url: string | undefined): boolean {
  if (!url) return false
  const path = url.split('?')[0] ?? ''
  return path === '/ask/stream' || /^\/conversations\/[^/]+\/ask$/.test(path)
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), '')
  const target =
    process.env.VITE_API_TARGET || env.VITE_API_TARGET || 'http://127.0.0.1:8000'

  const proxy: Record<string, ProxyOptions> = {}
  for (const prefix of PROXY_PREFIXES) {
    proxy[prefix] = {
      target,
      changeOrigin: true,
      ws: false,
      // 问答/检索可能较慢（后端自身有 API_REQUEST_TIMEOUT_SECONDS），代理层给 5 分钟余量。
      timeout: 300_000,
      proxyTimeout: 300_000,
      configure(proxyServer) {
        proxyServer.on('proxyReq', (proxyReq, req) => {
          if (isEventStreamRequest(req.url)) {
            // 避免上游压缩/分块缓冲，SSE 需要逐帧透传。
            proxyReq.setHeader('accept-encoding', 'identity')
            proxyReq.setHeader('accept', 'text/event-stream')
          }
        })
        proxyServer.on('proxyRes', (proxyRes) => {
          const contentType = String(proxyRes.headers['content-type'] || '')
          if (contentType.includes('text/event-stream')) {
            proxyRes.headers['cache-control'] = 'no-cache'
            proxyRes.headers['x-accel-buffering'] = 'no'
          }
        })
      },
    }
  }

  return {
    plugins: [vue()],
    resolve: {
      alias: {
        '@': fileURLToPath(new URL('./src', import.meta.url)),
      },
    },
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: false,
      proxy,
    },
    preview: {
      host: '127.0.0.1',
      port: 4173,
    },
    build: {
      outDir: 'dist',
      emptyOutDir: true,
      sourcemap: false,
      chunkSizeWarningLimit: 1200,
    },
  }
})

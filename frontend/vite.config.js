import { defineConfig } from 'vitest/config'
import { svelte } from '@sveltejs/vite-plugin-svelte'

// Vite config for the customer SPA (ticket 10). In development the SPA runs
// on http://127.0.0.1:5173 and proxies /api to the local FastAPI backend on
// 127.0.0.1:8000 (scripts/api-start.sh), so cookies and relative API paths work
// exactly as in production, where FastAPI serves dist/ same-origin.
export default defineConfig(() => {
  const config = {
    plugins: [svelte()],
    server: {
      host: '127.0.0.1',
      port: Number(process.env.FRONTEND_PORT || 5173),
      strictPort: true,
      proxy: {
        '/api': {
          target: process.env.API_PROXY_TARGET || 'http://127.0.0.1:8000',
          changeOrigin: true,
        },
      },
    },
    build: {
      outDir: 'dist',
    },
    test: {
      environment: 'node',
      include: ['src/**/*.test.js'],
    },
  }
  // Under vitest only: resolve the browser build of svelte so component tests
  // can mount (the SSR pipeline would otherwise load index-server.js). The
  // production/dev client build keeps Vite's default conditions untouched.
  if (process.env.VITEST) {
    config.resolve = { conditions: ['browser'] }
  }
  return config
})

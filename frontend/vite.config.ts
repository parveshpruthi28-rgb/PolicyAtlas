import { loadEnv } from 'vite'
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

export default defineConfig(({ command, mode }) => {
  const env = { ...loadEnv(mode, process.cwd(), ''), ...process.env }
  if (command === 'build') {
    if (env.VITE_AUTH_MODE !== 'supabase') throw new Error('Production builds require VITE_AUTH_MODE=supabase.')
    if (!env.VITE_SUPABASE_URL?.startsWith('https://') || !env.VITE_SUPABASE_PUBLISHABLE_KEY) {
      throw new Error('Set the public Supabase URL and publishable key before building.')
    }
    const key = env.VITE_SUPABASE_PUBLISHABLE_KEY
    let legacyAnon = false
    try { legacyAnon = JSON.parse(Buffer.from(key.split('.')[1], 'base64url').toString()).role === 'anon' } catch { /* Not a legacy JWT. */ }
    if (!key.startsWith('sb_publishable_') && !legacyAnon) throw new Error('Only a publishable/anon Supabase key may be bundled into the frontend.')
    if (!env.VITE_API_URL?.startsWith('https://')) throw new Error('Production builds require an HTTPS VITE_API_URL.')
  }
  return {
    plugins: [react(), tailwindcss()],
    build: { rollupOptions: { output: { manualChunks(id) {
      if (id.includes('/node_modules/@supabase/')) return 'auth-vendor'
      if (id.includes('/node_modules/@tanstack/')) return 'data-vendor'
      if (id.includes('/node_modules/@radix-ui/')) return 'dialog-vendor'
      if (/\/node_modules\/(react|react-dom|scheduler)\//.test(id)) return 'react-vendor'
    } } } },
    server: { port: 5173, strictPort: true, proxy: { '/backend': {
      target: env.POLICYATLAS_PROXY_TARGET || 'http://127.0.0.1:8000', changeOrigin: true, rewrite: (path) => path.replace(/^\/backend/, ''),
    } } },
    test: { environment: 'jsdom', setupFiles: './src/test/setup.ts', clearMocks: true },
  }
})

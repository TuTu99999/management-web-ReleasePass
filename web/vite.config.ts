import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath, URL } from 'node:url'
import { loadEnv } from 'vite'
import { defineConfig } from 'vitest/config'

export default defineConfig(({ mode }) => ({
  define: ['mock', 'real'].includes(mode) ? { 'import.meta.env.VITE_API_MODE': JSON.stringify(mode) } : {},
  plugins: [react(), tailwindcss()],
  assetsInclude: ['**/*.apk'],
  resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
  server: {
    host: '127.0.0.1',
    fs: ['mock', 'test'].includes(mode) || loadEnv(mode, process.cwd()).VITE_API_MODE === 'mock'
      ? { allow: [
        fileURLToPath(new URL('.', import.meta.url)),
        fileURLToPath(new URL('../backend/tests/fixtures/apk', import.meta.url)),
      ] }
      : undefined,
    proxy: {
      '/api': {
        target: loadEnv(mode, process.cwd()).VITE_BACKEND_PROXY ?? 'http://127.0.0.1:8000',
        rewrite: (path) => path.replace(/^\/api(?=\/|\?|$)/, ''),
      },
    },
  },
  test: { include: ['src/**/*.{test,spec}.{ts,tsx}'], environment: 'jsdom', setupFiles: ['./src/test/setup.ts'] },
}))

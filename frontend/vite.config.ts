import { loadEnv } from 'vite'
import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'

export default defineConfig(({ command, mode }) => {
  const env = loadEnv(mode, '.', 'VITE_')

  // A production bundle without VITE_API_URL would call http://localhost:8000 from users' browsers.
  if (command === 'build' && mode === 'production') {
    const url = env.VITE_API_URL ?? ''
    if (!/^https:\/\//.test(url)) {
      throw new Error(
        `VITE_API_URL must be set to the deployed API's https origin for production builds (got "${url}"). ` +
          'Example: VITE_API_URL=https://api.example.com npm run build',
      )
    }
  }

  return {
    plugins: [react()],
    build: { sourcemap: false },
    test: {
      environment: 'jsdom',
      include: ['src/**/*.test.{ts,tsx}'],
      setupFiles: ['./src/viz/test-setup.ts'],
      globals: false,
    },
    server: {
      port: 5173,
      proxy: {
        '/api': {
          target: 'http://localhost:8000',
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/api/, ''),
        },
      },
    },
  }
})

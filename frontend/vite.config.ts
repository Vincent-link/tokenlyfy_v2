import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  define: {
    global: 'globalThis',
  },
  resolve: {
    alias: {
      // @solana/web3.js imports Node's `buffer` package when serializing
      // transactions. Force Vite to bundle the browser implementation instead
      // of replacing it with its runtime "browser external" shim.
      buffer: 'buffer/',
    },
  },
  build: {
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (id.includes('node_modules/@privy-io')) {
            return 'privy';
          }
          if (id.includes('node_modules/@solana') || id.includes('node_modules/@wallet-standard')) {
            return 'solana-wallet';
          }
          if (id.includes('node_modules/react-markdown') || id.includes('node_modules/remark-')) {
            return 'markdown';
          }
          if (id.includes('node_modules/react') || id.includes('node_modules/@tanstack')) {
            return 'react-vendor';
          }
          return undefined;
        },
      },
    },
  },
  server: {
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
      '/openapi.json': {
        target: 'http://127.0.0.1:8000',
        changeOrigin: true,
      },
    },
  },
})

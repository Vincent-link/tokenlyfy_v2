import { defineConfig, loadEnv } from 'vite'
import react from '@vitejs/plugin-react'

const RPC_SECRET_QUERY_KEYS = new Set([
  'api-key',
  'apikey',
  'api_key',
  'key',
  'token',
  'access_token',
  'secret',
  'auth',
])
const PUBLIC_SOLANA_HOSTS = new Set([
  'api.mainnet-beta.solana.com',
  'api.devnet.solana.com',
])

function validateBundledFrontendRpcUrl(rpcUrl: string, mode: string): void {
  if (!rpcUrl) {
    return
  }
  let parsed: URL
  try {
    parsed = new URL(rpcUrl)
  } catch {
    throw new Error('VITE_SOLANA_RPC_URL must be a valid HTTPS URL (leave empty to proxy via backend /api/trading/solana/rpc).')
  }
  if (parsed.username || parsed.password) {
    throw new Error('Refusing to bundle VITE_SOLANA_RPC_URL containing basic-auth credentials into static frontend assets.')
  }
  for (const key of Array.from(parsed.searchParams.keys())) {
    if (RPC_SECRET_QUERY_KEYS.has(key.toLowerCase())) {
      throw new Error('Refusing to bundle VITE_SOLANA_RPC_URL containing an API key query parameter into static frontend assets.')
    }
  }
  const backendRpc = (process.env.SOLANA_RPC_URL || '').trim()
  if (backendRpc && rpcUrl === backendRpc) {
    throw new Error('Refusing to reuse backend SOLANA_RPC_URL as VITE_SOLANA_RPC_URL; leave VITE_SOLANA_RPC_URL empty to proxy via backend.')
  }
  if (mode === 'production' && PUBLIC_SOLANA_HOSTS.has(parsed.hostname)) {
    throw new Error('Refusing to bundle public Solana RPC host in production VITE_SOLANA_RPC_URL; leave empty to proxy via backend.')
  }
}

export default defineConfig(({ command, mode }) => {
  if (command === 'build') {
    const env = loadEnv(mode, process.cwd(), 'VITE_')
    const rpcUrl = (env.VITE_SOLANA_RPC_URL || process.env.VITE_SOLANA_RPC_URL || '').trim()
    validateBundledFrontendRpcUrl(rpcUrl, mode)
  }

  return {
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
  }
})

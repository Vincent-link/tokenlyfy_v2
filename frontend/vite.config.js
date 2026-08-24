import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
export default defineConfig({
    plugins: [react()],
    build: {
        rollupOptions: {
            output: {
                manualChunks: function (id) {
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
        host: '0.0.0.0',
        port: 5173,
        allowedHosts: true,
        proxy: {
            '/api': {
                target: 'http://127.0.0.1:8000',
                changeOrigin: true,
                rewrite: function (path) { return path.replace(/^\/api/, ''); },
            },
        },
    },
});

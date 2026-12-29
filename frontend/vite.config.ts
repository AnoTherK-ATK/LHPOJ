import { fileURLToPath } from 'node:url'
import { defineConfig } from 'vite'
import { svelte } from '@sveltejs/vite-plugin-svelte'

export default defineConfig(({ command }) => ({
    plugins: [svelte()],
    base: command === 'serve' ? (process.env.INK_VITE_BASE || '/static/ink/') : './',
    server: {
        host: '127.0.0.1',
        port: 5173,
        strictPort: true,
        fs: { allow: [fileURLToPath(new URL('.', import.meta.url)),
                      fileURLToPath(new URL('../resources/contest-replay-engine.js', import.meta.url))] },
    },
    build: {
        outDir: '../static_vite/ink',
        emptyOutDir: true,
        manifest: 'manifest.json',
        rollupOptions: { input: 'src/main.ts' },
    },
}))

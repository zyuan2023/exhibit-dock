/// <reference types="vitest/config" />
import fs from 'node:fs';
import path from 'node:path';
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

/**
 * The theme and UI kit are bundled source (./ux), compiled through the `@theme` and
 * `@ux-kit` aliases (tsconfig.json `paths` mirrors `@ux-kit`). The dev server proxies
 * /api to the local backend (EXHIBIT_DOCK_API, default :8070), so the app is same-origin
 * in development as it is when the backend serves dist/.
 */
const uxLanguage = path.resolve(__dirname, './ux');
const themeLayer = path.join(uxLanguage, 'theme');
const uxKit = path.join(uxLanguage, 'kits/ui');
for (const dir of [themeLayer, uxKit]) {
  if (!fs.existsSync(dir)) {
    throw new Error(`exhibit_dock frontend: the bundled UI kit is missing at ${dir}.`);
  }
}

export default defineConfig({
  plugins: [react()],
  resolve: {
    alias: { '@theme': themeLayer, '@ux-kit': uxKit },
    dedupe: ['react', 'react-dom'],
  },
  server: {
    host: '127.0.0.1',
    port: 5193,
    strictPort: true,
    fs: { allow: [path.resolve(__dirname), themeLayer, uxKit] },
    proxy: { '/api': { target: process.env.EXHIBIT_DOCK_API ?? 'http://127.0.0.1:8070', changeOrigin: false } },
  },
  build: { outDir: 'dist', emptyOutDir: true, sourcemap: false },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['src/test/setup.ts'],
    include: ['src/**/*.test.{ts,tsx}'],
  },
});

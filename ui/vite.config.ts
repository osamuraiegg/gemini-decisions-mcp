import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { viteSingleFile } from 'vite-plugin-singlefile';
import path from 'node:path';
import fs from 'node:fs';

function renameToAppHtml() {
  return {
    name: 'rename-index-to-app-html',
    closeBundle() {
      const outDir = path.resolve(__dirname, '../src/gemini_decisions_mcp/assets');
      const indexFile = path.join(outDir, 'index.html');
      const targetFile = path.join(outDir, 'app.html');
      if (fs.existsSync(indexFile)) {
        fs.renameSync(indexFile, targetFile);
      }
    },
  };
}

export default defineConfig({
  plugins: [react(), viteSingleFile(), renameToAppHtml()],
  build: {
    outDir: path.resolve(__dirname, '../src/gemini_decisions_mcp/assets'),
    emptyOutDir: false,
    assetsInlineLimit: 100_000_000,
    cssCodeSplit: false,
    minify: 'esbuild',
    rollupOptions: {
      input: path.resolve(__dirname, 'index.html'),
    },
  },
});

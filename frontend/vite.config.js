import {defineConfig} from 'vite'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: {proxy: {'/api': 'http://127.0.0.1:8765'}},
  build: {rollupOptions: {output: {entryFileNames:'assets/app.js', chunkFileNames:'assets/[name].js', assetFileNames:'assets/[name][extname]'}}},
})

import { cpSync } from 'node:fs'
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

const libav = {
  name: 'copy-libav',
  apply: 'build',
  closeBundle() {
    cpSync('node_modules/avbridge/vendor/libav', 'dist/vendor/libav', { recursive: true })
  },
}

export default defineConfig({
  plugins: [
    vue({ template: { compilerOptions: { isCustomElement: tag => tag.startsWith('avbridge-') } } }),
    libav,
  ],
  optimizeDeps: { exclude: ['avbridge'] },
  server: {
    port: Number(process.env.POLARIS_WEB_PORT || 5173),
    proxy: {
      '/api': {
        target: process.env.POLARIS_API || 'http://localhost:8000',
        changeOrigin: true,
      },
    },
  },
})

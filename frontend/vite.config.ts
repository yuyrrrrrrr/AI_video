import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react()],
  server: {
    // Windows 上 Vite 默认绑定 localhost(::1)，导致 README 中的 http://127.0.0.1:5173 无法访问；
    // 固定绑定 IPv4 本机回环，与后端 127.0.0.1:7777 及 CORS 白名单一致。
    host: '127.0.0.1',
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:7777',
        changeOrigin: true,
      },
    },
  },
})

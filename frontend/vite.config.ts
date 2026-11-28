import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Vercel, Netlify and GitHub Pages host only this web app, with no server behind it, so those builds are demos.
const demo = process.env.VITE_DEMO_MODE ?? (process.env.VERCEL || process.env.NETLIFY ? 'true' : 'false')

// https://vite.dev/config/
export default defineConfig({
  base: '/',
  define: { 'import.meta.env.VITE_DEMO_MODE': JSON.stringify(demo) },
  plugins: [react()],
  build: {
    chunkSizeWarningLimit: 600,
    rollupOptions: {
      output: {
        manualChunks(id: string) {
          if (id.includes('node_modules/react/') || id.includes('node_modules/react-dom/')) {
            return 'vendor-react';
          }
          if (id.includes('node_modules/lucide-react/')) {
            return 'vendor-icons';
          }
        }
      }
    }
  },
  server: {
    port: 5173,
    proxy: {
      '/api': {
        target: 'http://localhost:8000',
        changeOrigin: true,
      }
    }
  }
})

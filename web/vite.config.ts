/// <reference types="vitest/config" />
import tailwindcss from '@tailwindcss/vite'
import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // The browser talks to this dev server, which forwards the API calls to
    // FastAPI. Same origin in the browser means no CORS preflight on every
    // turn, and the microphone permission stays attached to a single origin.
    proxy: {
      '/api': 'http://localhost:8000',
      '/text': 'http://localhost:8000',
      '/voice': 'http://localhost:8000',
      '/ws': { target: 'ws://localhost:8000', ws: true },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    setupFiles: ['./src/test/setup.ts'],
    css: true,
  },
})

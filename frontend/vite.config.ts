import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// In development these go to the backend, so pages and API share one origin, as in production.
const API_PATHS = ['/flights', '/holds', '/bookings', '/payments', '/live', '/agent', '/fare-rules', '/mcp', '/health', '/docs', '/openapi.json']

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: Object.fromEntries(API_PATHS.map((path) => [path, 'http://127.0.0.1:8000'])),
  },
})

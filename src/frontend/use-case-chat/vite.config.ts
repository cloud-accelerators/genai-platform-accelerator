import path from 'path'
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  // A fixed port, so the address matches a callback URL of the example UIs' app client (EXAMPLE_FRONTEND_URLS in the ExampleFrontends stack)
  server: { port: 5174, strictPort: true },
  resolve: {
    alias: {
      '@shared': path.resolve(import.meta.dirname, '../shared/src'),
    },
  },
})

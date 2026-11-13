import adapter from '@sveltejs/adapter-node';
import { sveltekit } from '@sveltejs/kit/vite';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite';

const apiTarget = process.env.CONECTA_DEMO_API_TARGET ?? 'http://127.0.0.1:8080';
const productApiTarget = process.env.CONECTA_PRODUCT_API_TARGET ?? 'http://127.0.0.1:8089';

export default defineConfig({
  plugins: [tailwindcss(), sveltekit({ adapter: adapter() })],
  server: {
    proxy: {
      '/api/v1': {
        target: productApiTarget,
        changeOrigin: false
      },
      '/api': {
        target: apiTarget,
        changeOrigin: true,
        headers: { Origin: apiTarget }
      }
    }
  }
});

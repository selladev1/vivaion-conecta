import adapter from '@sveltejs/adapter-node';
import { sveltekit } from '@sveltejs/kit/vite';
import tailwindcss from '@tailwindcss/vite';
import { defineConfig } from 'vite';

const apiTarget = process.env.CONECTA_DEMO_API_TARGET ?? 'http://127.0.0.1:8080';
const productApiTarget = process.env.CONECTA_PRODUCT_API_TARGET ?? 'http://127.0.0.1:8089';
const webBasePath = process.env.CONECTA_WEB_BASE_PATH?.trim() ?? '';

if (webBasePath && (!webBasePath.startsWith('/') || webBasePath.endsWith('/') || webBasePath.includes('..') || /[?#\\]/.test(webBasePath))) {
  throw new Error('CONECTA_WEB_BASE_PATH must be an absolute path without a trailing slash');
}

export default defineConfig({
  define: { 'import.meta.env.VITE_CONECTA_WEB_BASE_PATH': JSON.stringify(webBasePath) },
  plugins: [tailwindcss(), sveltekit({ adapter: adapter(), paths: { base: webBasePath as '' | `/${string}` } })],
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

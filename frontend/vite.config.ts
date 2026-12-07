import { defineConfig, loadEnv } from 'vite';
import { readFileSync } from 'node:fs';
import { fileURLToPath, URL } from 'node:url';
import react from '@vitejs/plugin-react';
import tailwindcss from '@tailwindcss/vite';
import { codeInspectorPlugin } from 'code-inspector-plugin';
import { VitePWA } from 'vite-plugin-pwa';

export default defineConfig(({ command, isPreview, mode }) => {
  const env = loadEnv(mode, process.cwd(), '');
  return {
    resolve: { alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) } },
    plugins: [
      ...(command === 'serve' && !isPreview
        ? [
            codeInspectorPlugin({
              bundler: 'vite',
              hotKeys: ['ctrlKey', 'altKey'],
              showSwitch: false,
            }),
          ]
        : []),
      react(),
      tailwindcss(),
      ...(command === 'build'
        ? [
            VitePWA({
              manifest: {
                id: '/representative',
                name: 'RouteRoad — выездные встречи',
                short_name: 'RouteRoad',
                lang: 'ru',
                start_url: '/representative',
                scope: '/',
                display: 'standalone',
                theme_color: '#ffdd2d',
                background_color: '#ffffff',
                icons: [
                  { src: '/assets/icons/pwa-192.png', sizes: '192x192', type: 'image/png' },
                  { src: '/assets/icons/pwa-512.png', sizes: '512x512', type: 'image/png' },
                ],
              },
              workbox: {
                clientsClaim: true,
                cleanupOutdatedCaches: true,
                globPatterns: ['**/*.{html,js,css,svg,png,woff,woff2}'],
                // Плагин отдельно добавляет манифест и его иконки с собственными ревизиями.
                globIgnores: ['**/assets/icons/pwa-*.png'],
                navigateFallbackAllowlist: [
                  /^\/(?:representative(?:[/?]|$)|(?:login\/?)?(?:\?|$))/,
                ],
              },
            }),
          ]
        : []),
      ...(command === 'serve' && !isPreview && mode === 'mock'
        ? [
            {
              name: 'mock-service-worker',
              configureServer(server: import('vite').ViteDevServer) {
                server.middlewares.use('/mockServiceWorker.js', (_request, response) => {
                  response.setHeader('Content-Type', 'application/javascript');
                  response.setHeader('Cache-Control', 'no-store');
                  response.end(
                    readFileSync(new URL('./src/api/mock/mockServiceWorker.js', import.meta.url)),
                  );
                });
              },
            },
          ]
        : []),
    ],
    server: {
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': {
          target: env.API_PROXY_TARGET || 'http://127.0.0.1:8081',
          changeOrigin: false,
          configure(proxy) {
            proxy.on('error', (_error, _request, response) => {
              if ('writeHead' in response && !response.headersSent) {
                response.writeHead(503, { 'Content-Type': 'application/json' });
                response.end(
                  JSON.stringify({
                    error: {
                      code: 'API_UNAVAILABLE',
                      message: 'Java API недоступен. Запустите backend или npm run dev:mock.',
                      details: null,
                    },
                  }),
                );
              }
            });
          },
        },
      },
      watch: { ignored: ['**/.artifacts/**'] },
    },
  };
});

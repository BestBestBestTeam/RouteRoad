import { setupWorker } from 'msw/browser';
import { handlers } from './handlers';

export async function startMockApi() {
  const worker = setupWorker(...handlers);

  await worker.start({
    serviceWorker: { url: '/mockServiceWorker.js' },
    onUnhandledRequest(request, print) {
      if (new URL(request.url).pathname.startsWith('/api/')) {
        print.error();
      }
    },
  });
}

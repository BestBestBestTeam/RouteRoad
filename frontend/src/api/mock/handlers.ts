import { delay, http, HttpResponse } from 'msw';
import { dispatchMock } from './backend';

const latency = Number(import.meta.env.VITE_MOCK_LATENCY_MS ?? 150);

if (!Number.isFinite(latency) || latency < 0 || latency > 10_000) {
  throw new Error('VITE_MOCK_LATENCY_MS: число от 0 до 10000.');
}

const failOnce = new Set(
  (import.meta.env.VITE_MOCK_FAIL_ONCE ?? '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean),
);
const failed = new Set<string>();

export const handlers = [
  http.all('*/api/*', async ({ request }) => {
    const path = new URL(request.url).pathname.replace(/^\/api/, '');
    const route = `${request.method} ${path}`;

    await delay(latency);
    if (failOnce.has(route) && !failed.has(route)) {
      failed.add(route);

      return HttpResponse.json(
        {
          error: {
            code: 'MOCK_TEMPORARY_ERROR',
            message: 'Тестовая ошибка API. Повторите запрос.',
            details: null,
          },
        },
        { status: 503 },
      );
    }

    const result = await dispatchMock(request, path);

    return new HttpResponse(result.status === 204 ? null : JSON.stringify(result.body), {
      status: result.status,
      headers:
        result.status === 204
          ? result.headers
          : { 'Content-Type': 'application/json', ...result.headers },
    });
  }),
];

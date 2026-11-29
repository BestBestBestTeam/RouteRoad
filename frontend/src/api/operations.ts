import type { ApiCommand } from '@/types/workdayApi';
import { operationSchema, operationAcceptedSchema } from './dto';
import { request, ApiError } from './http';

const POLL_INTERVAL_MS = 500;
const OPERATION_TIMEOUT_MS = 120_000;

/** Опрос не меняет намерение и UUID. Поколение после reset выбирают свежие GET, не этот ответ. */
export async function waitForOperation(id: string, signal?: AbortSignal) {
  const deadline = Date.now() + OPERATION_TIMEOUT_MS;

  while (true) {
    const response = await request(`/operations/${encodeURIComponent(id)}`, operationSchema, {
      signal,
    });

    if (response.status === 'failed') {
      throw new ApiError(
        422,
        response.error?.code ?? 'OPERATION_FAILED',
        response.error?.message ?? 'Операция завершилась ошибкой.',
        response.error?.details,
      );
    }

    if (response.status === 'succeeded') {
      return response;
    }

    if (Date.now() >= deadline) {
      throw new ApiError(
        0,
        'OPERATION_TIMEOUT',
        'Операция ещё выполняется. Повторите проверку; команда не будет создана заново.',
      );
    }

    await waitBeforeNextPoll(signal);
  }
}

export async function startOperation(
  path: string,
  body: unknown,
  command: ApiCommand,
  signal?: AbortSignal,
) {
  const accepted = await request(path, operationAcceptedSchema, {
    method: 'POST',
    body,
    command,
    signal,
  });

  return waitForOperation(accepted.operation_id, signal);
}

/** Отмена прерывает и fetch, и паузу между попытками опроса. */
function waitBeforeNextPoll(signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const abort = () => {
      clearTimeout(timer);
      reject(new DOMException('Aborted', 'AbortError'));
    };
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', abort);
      resolve();
    }, POLL_INTERVAL_MS);

    signal?.addEventListener('abort', abort, { once: true });

    if (signal?.aborted) {
      abort();
    }
  });
}

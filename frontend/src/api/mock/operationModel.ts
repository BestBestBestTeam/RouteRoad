import { getMockUser, getModelClock } from './model';
import type { Operation } from './state';
import { mockState } from './state';
import { MockFailure } from './errors';

/** Задача завершается независимо от того, продолжает ли клиент опрашивать её. */
export function startMockOperation(task: () => unknown) {
  const principal = getMockUser();
  const op: Operation = { id: crypto.randomUUID(), status: 'running', result: null, error: null };

  mockState.operations.set(op.id, op);
  const currentScenario = mockState.scenarioId;

  setTimeout(() => {
    if (currentScenario !== mockState.scenarioId) {
      return;
    }

    mockState.taskUser = principal;
    try {
      op.result = task();
      op.status = 'succeeded';
    } catch (error) {
      op.status = 'failed';
      op.error = {
        code: error instanceof MockFailure ? error.code : 'MOCK_OPERATION_FAILED',
        message: error instanceof Error ? error.message : 'Ошибка мок-операции.',
        details: null,
      };
    } finally {
      mockState.taskUser = undefined;
    }
  }, 400);

  return { operation_id: op.id, clock: getModelClock() };
}

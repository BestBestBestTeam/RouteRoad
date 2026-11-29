import { ApiError } from './errors';
import type { CommandAttempt, CommandExecutor } from '@/types/workdayCommands';

let generation = 0;
const activeControllers = new Set<AbortController>();

export function getCommandGeneration(): number {
  return generation;
}

/** После сброса или выхода ни одна старая команда не должна обновить интерфейс. */
export function cancelWorkdayCommands() {
  generation++;

  for (const controller of activeControllers) {
    controller.abort();
  }

  activeControllers.clear();
}

/** Отмена прекращает клиентское ожидание, но уже принятую работу Java не откатывает. */
export async function executeCommandAttempt<TPayload>(
  attempt: CommandAttempt<TPayload>,
  execute: CommandExecutor<TPayload>,
): Promise<unknown> {
  if (attempt.generation !== generation) {
    throw new ApiError(409, 'SCENARIO_RESET', 'Сценарий изменился. Обновите данные.');
  }

  const controller = new AbortController();

  activeControllers.add(controller);

  try {
    const result = await execute(attempt.payload, attempt.command, controller.signal);

    if (controller.signal.aborted || attempt.generation !== generation) {
      throw new DOMException('Aborted', 'AbortError');
    }

    return result;
  } finally {
    activeControllers.delete(controller);
  }
}

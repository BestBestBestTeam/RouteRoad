import type { ClockDto } from './dto/common';
import { ApiError } from './errors';

let csrfToken: string | undefined;
let contextGeneration = 0;
let clock: { value: ClockDto; receivedAt: number } | undefined;
let onUnauthorized: (() => void) | undefined;
let onScenarioChanged: (() => void) | undefined;

export function setScenarioChangedHandler(handler: () => void) {
  onScenarioChanged = handler;
}

export function clearWorkdayClock() {
  clock = undefined;
}

export function setUnauthorizedHandler(handler: () => void) {
  onUnauthorized = handler;
}

export function setCsrfToken(token?: string) {
  csrfToken = token;
}

/** Новая сессия делает ответы предыдущего пользователя непригодными для UI. */
export function clearApiContext() {
  contextGeneration++;
  csrfToken = undefined;
  clock = undefined;
}

/** Запоздалый ответ не должен откатывать модельные часы или настройку их скорости. */
export function acceptClock(value: ClockDto) {
  if (clock?.value.scenario_id === value.scenario_id && isOlderClock(value, clock.value)) {
    return;
  }

  const changed = clock !== undefined && clock.value.scenario_id !== value.scenario_id;

  clock = { value, receivedAt: Date.now() };
  if (changed) {
    onScenarioChanged?.();
  }
}

/** Время действия вычисляется по часам Java, а не по часовому поясу устройства. */
export function commandContext() {
  if (!clock) {
    throw new ApiError(409, 'CLOCK_REQUIRED', 'Сначала загрузите актуальный рабочий день.');
  }

  const elapsedWallTime = Date.now() - clock.receivedAt;
  const modelNow = Date.parse(clock.value.now) + elapsedWallTime * clock.value.speed;

  return {
    scenarioId: clock.value.scenario_id,
    occurredAt: new Date(modelNow).toISOString(),
  };
}

export function getRequestContext() {
  return { csrfToken, generation: contextGeneration };
}

export function notifyUnauthorized() {
  onUnauthorized?.();
}

/** Ревизии сравниваются без потери точности; при одной ревизии сравниваем модельное время. */
function isOlderClock(next: ClockDto, previous: ClockDto): boolean {
  const nextRevision = BigInt(next.revision);
  const previousRevision = BigInt(previous.revision);

  if (nextRevision !== previousRevision) {
    return nextRevision < previousRevision;
  }

  return Date.parse(next.now) < Date.parse(previous.now);
}

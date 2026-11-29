import type { Visit } from './workday';
import type { ApiCommand, PlanningAlgorithm } from './workdayApi';

/** Аргументы UI-команд. Snake_case тела HTTP формирует API, а не компонент. */
export interface BuildRoutesInput {
  date: string;
  algorithm: PlanningAlgorithm;
}

export interface ChangeVisitStatusInput {
  visit: Visit;
  status: string;
}

export interface ReportDelayInput {
  visit: Visit;
  minutes: number;
}

export interface RefuseVisitInput {
  visit: Visit;
  reason: string;
}

export interface RefuseWorkdayInput {
  id: string;
  date: string;
  reason: string;
}

export interface ReassignVisitInput {
  visit: Visit;
  alertId: string;
  target: string;
  reason: string;
}

/** Повтор использует тот же payload и command, пока не сменилось поколение сценария. */
export interface CommandAttempt<TPayload> {
  hash: string;
  payload: TPayload;
  command: ApiCommand;
  generation: number;
}

export interface CommandCallbacks {
  onSuccess?: () => void;
}

export type CommandExecutor<TPayload> = (
  payload: TPayload,
  command: ApiCommand,
  signal: AbortSignal,
) => Promise<unknown>;

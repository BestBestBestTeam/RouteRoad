import type { Visit, VisitStatus } from '@/types/workday';

export const visitStatusLabels: Record<VisitStatus, string> = {
  new: 'Новая',
  assigned: 'Назначена',
  unassigned: 'Не назначена',
  'en-route': 'В пути',
  arrived: 'Прибыл',
  'in-progress': 'Встреча начата',
  completed: 'Завершена',
  cancelled: 'Отменена',
  rescheduled: 'Перенесена',
};
export function getVisitStatusLabel(visit: Pick<Visit, 'status'>): string {
  return visitStatusLabels[visit.status];
}

export function isActiveVisit(visit: Visit): boolean {
  return !['completed', 'cancelled', 'rescheduled'].includes(visit.status);
}

/** В текущем расписании отказ блокирует все действия по незавершённой встрече. */
export function isRefusedVisit(visit: Visit): boolean {
  return (
    ['assigned', 'en-route', 'arrived'].includes(visit.status) &&
    visit.availableActions.length === 0
  );
}

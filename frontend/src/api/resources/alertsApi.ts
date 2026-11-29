import { alertSchema, pageSchema } from '../dto';
import { queryString } from '../http';
import { readWithClock, mapPage, buildPageParams } from '../read';
import { startOperation } from '../operations';
import { mapAlert } from '../mappers';
import type { ApiCommand } from '@/types/workdayApi';
import type { AlertQuery } from '@/types/workdayQuery';
import { DEFAULT_ALERT_QUERY } from '@/utils/workdayQuery';

export const alertsApi = {
  /** Загружает алерты, включая отдельные решения по заявкам группы. */
  async listAlerts(query: Partial<AlertQuery> = {}, signal?: AbortSignal) {
    const normalizedQuery = { ...DEFAULT_ALERT_QUERY, ...query };
    const response = await readWithClock(
      '/alerts' +
        queryString({
          ...buildPageParams(normalizedQuery),
          status: normalizedQuery.status === 'all' ? undefined : normalizedQuery.status,
          severity: normalizedQuery.severity === 'all' ? undefined : normalizedQuery.severity,
        }),
      pageSchema(alertSchema),
      signal,
    );

    return mapPage(response, mapAlert);
  },

  /** Запускает решение только оставшихся нерешённых заявок алерта. */
  autoReassign: (alertId: string, command: ApiCommand, signal?: AbortSignal) =>
    startOperation(`/alerts/${alertId}/auto-reassignment`, undefined, command, signal),
};

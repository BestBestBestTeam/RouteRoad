import {
  orderSchema,
  pageSchema,
  detailsSchema,
  statusResultSchema,
  refusalResultSchema,
  delayResultSchema,
} from '../dto';
import { queryString, request } from '../http';
import { readWithClock, mapPage, buildPageParams } from '../read';
import { startOperation } from '../operations';
import { mapAlert, mapOrder } from '../mappers';
import type { Visit } from '@/types/workday';
import type { VisitDetails, ApiCommand } from '@/types/workdayApi';
import type { RequestQuery } from '@/types/workdayQuery';
import { DEFAULT_REQUEST_QUERY } from '@/utils/workdayQuery';

export const ordersApi = {
  /** Передаёт поиск и фильтры серверу и возвращает только запрошенную страницу. */
  async listRequests(query: Partial<RequestQuery> = {}, signal?: AbortSignal, orderDate?: string) {
    const normalizedQuery = { ...DEFAULT_REQUEST_QUERY, ...query };
    const status =
      normalizedQuery.status === 'all'
        ? undefined
        : normalizedQuery.status.toUpperCase().replaceAll('-', '_');
    const response = await readWithClock(
      '/orders' +
        queryString({
          ...buildPageParams(normalizedQuery),
          date: orderDate,
          status,
          courier_id: !['all', 'unassigned'].includes(normalizedQuery.representativeId)
            ? normalizedQuery.representativeId
            : undefined,
          assigned: normalizedQuery.representativeId === 'unassigned' ? false : undefined,
        }),
      pageSchema(orderSchema),
      signal,
    );

    return mapPage(response, mapOrder);
  },

  /** Читает заявку по ID независимо от открытой страницы списка. */
  async getVisitDetails(id: string, signal?: AbortSignal): Promise<VisitDetails> {
    const response = await readWithClock(
      `/orders/${encodeURIComponent(id)}`,
      detailsSchema,
      signal,
    );

    return {
      visit: mapOrder(response.order),
      representativeName: response.order.assignment?.courier_name ?? null,
      alerts: response.alerts.map(mapAlert),
    };
  },

  /** Личность берётся из сессии; courier_id в тело не добавляется. */
  async setVisitStatus(visit: Visit, status: string, command: ApiCommand, signal?: AbortSignal) {
    return request(`/orders/${visit.id}/status`, statusResultSchema, {
      method: 'POST',
      body: { status, occurred_at: command.occurredAt, base_version: visit.version },
      command,
      signal,
    });
  },

  /** Форма вводит минуты, контракт принимает секунды. */
  reportDelay: async (visit: Visit, minutes: number, command: ApiCommand, signal?: AbortSignal) => {
    const operation = await startOperation(
      `/orders/${visit.id}/delay`,
      { delay_s: minutes * 60, occurred_at: command.occurredAt, base_version: visit.version },
      command,
      signal,
    );

    return { ...operation, result: delayResultSchema.parse(operation.result) };
  },

  /** Отказ от одной заявки сохраняет доступность для остальных встреч. */
  refuseVisit: (visit: Visit, reason: string, command: ApiCommand, signal?: AbortSignal) =>
    request(`/orders/${visit.id}/refusal`, refusalResultSchema, {
      method: 'POST',
      body: { reason, occurred_at: command.occurredAt, base_version: visit.version },
      command,
      signal,
    }),

  /** Передаёт версию заявки и открытый алерт; разрешение повторно проверяет Java. */
  reassignVisit: (
    visit: Visit,
    alertId: string,
    representativeId: string,
    reason: string,
    command: ApiCommand,
    signal?: AbortSignal,
  ) =>
    startOperation(
      `/orders/${visit.id}/reassignment`,
      {
        alert_id: alertId,
        target_courier_id: representativeId,
        base_version: visit.version,
        reason: reason || undefined,
      },
      command,
      signal,
    ),
};

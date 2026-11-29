import type { OrderDto, AlertDto } from '../dto';
import { mockState } from './state';
import {
  getModelNow,
  appendHistoryEvent,
  getMockActor,
  findOrder,
  incrementOrderVersion,
} from './model';
import { assignOrder, rebuildMockRoutes } from './scenario';

/** Один отказ на день объединяет несколько заявок в общий алерт. */
export function createAlert(
  items: OrderDto[],
  kind: 'delay' | 'refusal',
  reason: string,
  cId: string,
  scope: AlertDto['scope'] = 'order',
) {
  const a: AlertDto = {
    id: crypto.randomUUID(),
    source_event_id: crypto.randomUUID(),
    service_date: mockState.serviceDate,
    courier_id: cId,
    kind,
    scope,
    severity: kind === 'refusal' ? 'critical' : 'warning',
    status: 'open',
    reason_code:
      kind === 'refusal'
        ? scope === 'courier_day'
          ? 'COURIER_REFUSED'
          : 'ORDER_REFUSED'
        : 'COURIER_DELAYED',
    reason_text: reason,
    created_at: getModelNow(),
    deadline_at: new Date(Date.parse(getModelNow()) + 600_000).toISOString(),
    resolved_at: null,
    resolved_by: null,
    resolution_reason: null,
    order_ids: items.map((o) => o.id),
    orders: items.map((o) => ({ order_id: o.id, status: 'pending', resolution: null })),
    title:
      kind === 'refusal'
        ? scope === 'courier_day'
          ? 'Отказ от оставшихся встреч'
          : 'Отказ от встречи'
        : 'Представитель сообщил о задержке',
    impact: [
      'Мок создаёт алерт для проверки UI. Оценку нарушения окон выполняет настоящий расчётчик.',
    ],
    resolution: null,
    available_actions: [],
  };

  mockState.alerts.unshift(a);
  appendHistoryEvent(
    'alert_created',
    a.title,
    reason,
    items.length === 1 ? items[0] : undefined,
    a,
  );

  return a;
}

/** Ручное решение одной заявки не закрывает остальные элементы группы. */
export function resolveAlertOrder(a: AlertDto, id: string, reason: string) {
  const item = a.orders.find((i) => i.order_id === id);

  if (item) {
    item.status = 'resolved';
    item.resolution = { at: getModelNow(), actor: getMockActor(), reason };
  }

  if (a.orders.every((i) => i.status === 'resolved')) {
    a.status = 'resolved';
    a.resolved_at = getModelNow();
    a.resolved_by = getMockActor().id;
    a.resolution_reason = reason;
    a.resolution = { at: getModelNow(), actor: getMockActor(), reason };
    appendHistoryEvent('alert_resolved', 'Алерт обработан', reason, undefined, a);
  }
}

/** Предопределённое решение для UI; настоящий подбор исполнителя выполняет Python. */
export function resolveAlertAutomatically(a: AlertDto) {
  mockState.planVersion++;
  for (const item of a.orders.filter((i) => i.status === 'pending')) {
    const o = findOrder(item.order_id);
    const excluded = new Set(
      mockState.alerts
        .filter((alert) => alert.kind === 'refusal' && alert.order_ids.includes(o.id))
        .map((alert) => alert.courier_id),
    );
    const target = mockState.couriers.find(
      (c) => c.is_available && c.id !== o.assignment?.courier_id && !excluded.has(c.id),
    );

    if (target) {
      assignOrder(o, target, 'Автоматическое решение в мок-сценарии.');
    } else {
      o.status = 'RESCHEDULED';
      o.day_status = 'RESCHEDULED';
      incrementOrderVersion(o);
    }

    resolveAlertOrder(
      a,
      o.id,
      target
        ? 'Передана другому представителю.'
        : 'Вынесена из рабочего дня: нет свободного представителя.',
    );
  }

  rebuildMockRoutes();
}

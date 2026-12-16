import { mockState } from './state';
import type { ClockDto, UserDto, OrderDto, HistoryDto, AlertDto, CourierDto } from '../dto';
import { fail } from './errors';

/** Часы мока идут от фиксированного начала рабочего дня. */
export function getModelNow() {
  return new Date(
    Date.parse(`${mockState.serviceDate}T09:00:00+07:00`) + Date.now() - mockState.origin,
  ).toISOString();
}

export function getModelClock(): ClockDto {
  return { scenario_id: mockState.scenarioId, now: getModelNow(), speed: 1, revision: '1' };
}

/** Внутренняя операция сохраняет автора, даже если вкладка уже вышла из сессии. */
export function getMockUser(): UserDto {
  if (mockState.taskUser) {
    return mockState.taskUser;
  }

  const a = mockState.activeAccount ?? fail(401, 'UNAUTHENTICATED', 'Войдите в систему.');

  return {
    id: a.id,
    name: a.name,
    role: a.role,
    courier_id: a.courier_id,
    csrf_token: `mock-csrf-${a.id}`,
  };
}

export function getMockActor() {
  if (mockState.automaticAction) {
    return { id: null, name: 'Система', role: 'system' as const };
  }

  const a = getMockUser();

  return { id: a.id, name: a.name, role: a.role };
}

export function requireDispatcher() {
  if (getMockUser().role !== 'dispatcher') {
    fail(403, 'FORBIDDEN', 'Нужна роль диспетчера.');
  }
}

export function findOrder(id: string) {
  return (
    mockState.orders.find((o) => o.id === id) ?? fail(404, 'ORDER_NOT_FOUND', 'Заявка не найдена.')
  );
}

export function findCourier(id: string) {
  return (
    mockState.couriers.find((c) => c.id === id) ??
    fail(404, 'COURIER_NOT_FOUND', 'Представитель не найден.')
  );
}

export function requireOwnOrder(o: OrderDto) {
  if (
    getMockUser().role !== 'representative' ||
    o.assignment?.courier_id !== getMockUser().courier_id
  ) {
    fail(403, 'FORBIDDEN', 'Эта встреча не назначена вам.');
  }
}

export function incrementOrderVersion(o: OrderDto) {
  o.version = String(BigInt(o.version) + 1n);
}

/** История — часть состояния мока, отдельная от очереди запросов интерфейса. */
export function appendHistoryEvent(
  type: HistoryDto['type'],
  title: string,
  reason: string,
  o?: OrderDto,
  alert?: AlertDto,
  changes: HistoryDto['changes'] = [],
) {
  mockState.history.unshift({
    id: crypto.randomUUID(),
    type,
    created_at: getModelNow(),
    actor: getMockActor(),
    order_id: o?.id ?? null,
    alert_id: alert?.id ?? null,
    title,
    description: o ? `Заявка #${o.number} · ${o.address}` : title,
    reason,
    changes,
  });
}

export function hasPendingAlert(o: OrderDto) {
  return mockState.alerts.some(
    (a) =>
      a.status === 'open' && a.orders.some((i) => i.order_id === o.id && i.status === 'pending'),
  );
}

export const nextStatus: Partial<Record<OrderDto['status'], OrderDto['status']>> = {
  ASSIGNED: 'EN_ROUTE',
  EN_ROUTE: 'ARRIVED',
  ARRIVED: 'IN_PROGRESS',
  IN_PROGRESS: 'COMPLETED',
};

export function ordersInRouteOrder(courierId: string): OrderDto[] {
  const route = mockState.routes.find((item) => item.courier_id === courierId);
  const ownOrders = mockState.orders.filter((order) => order.assignment?.courier_id === courierId);
  const positions = new Map(route?.stops.map((stop) => [stop.order_id, stop.sequence]));

  return ownOrders.sort(
    (a, b) => (positions.get(a.id) ?? Infinity) - (positions.get(b.id) ?? Infinity),
  );
}

function isRefused(o: OrderDto) {
  return mockState.alerts.some(
    (alert) =>
      alert.kind === 'refusal' &&
      alert.courier_id === o.assignment?.courier_id &&
      alert.order_ids.includes(o.id),
  );
}

/** Разрешённые действия вычисляются здесь, а не в JSX. */
export function toOrderView(o: OrderDto): OrderDto {
  const actions: string[] = [];

  if (
    getMockUser().role === 'representative' &&
    o.assignment?.courier_id &&
    getMockUser().courier_id === o.assignment.courier_id &&
    !isRefused(o)
  ) {
    const next = nextStatus[o.status];

    const queue = ordersInRouteOrder(o.assignment.courier_id).filter(
      (item) => nextStatus[item.status] && !isRefused(item),
    );
    const waitingForAlert = o.status === 'ARRIVED' && hasPendingAlert(o);

    if (next && queue[0]?.id === o.id && !waitingForAlert) {
      actions.push(next);
    }

    if (o.status === 'IN_PROGRESS') {
      actions.push('REPORT_DELAY');
    }

    if (['ASSIGNED', 'EN_ROUTE', 'ARRIVED'].includes(o.status)) {
      actions.push('REPORT_DELAY', 'REFUSE_ORDER');
    }
  }

  if (
    getMockUser().role === 'dispatcher' &&
    hasPendingAlert(o) &&
    ['ASSIGNED', 'EN_ROUTE', 'ARRIVED', 'UNASSIGNED'].includes(o.status)
  ) {
    actions.push('REASSIGN');
  }

  return { ...o, available_actions: actions };
}

export function toCourierView(c: CourierDto): CourierDto {
  const ownOrders = mockState.orders.filter((o) => o.assignment?.courier_id === c.id);

  return {
    ...c,
    total_orders: ownOrders.length,
    completed_orders: ownOrders.filter((o) => o.status === 'COMPLETED').length,
    open_alert_count: mockState.alerts.filter((a) => a.courier_id === c.id && a.status === 'open')
      .length,
    available_actions:
      getMockUser().courier_id === c.id && c.is_available ? ['REFUSE_WORKDAY'] : [],
  };
}

export function toAlertView(a: AlertDto): AlertDto {
  return {
    ...a,
    available_actions:
      getMockUser().role === 'dispatcher' && a.status === 'open'
        ? ['REASSIGN', 'AUTO_REASSIGN']
        : [],
  };
}

export function paginate<T>(items: T[], url: URL) {
  const page = Math.max(1, Number(url.searchParams.get('page') ?? 1));
  const size = Math.min(100, Math.max(1, Number(url.searchParams.get('page_size') ?? 10)));

  return {
    items: items.slice((page - 1) * size, page * size),
    total: items.length,
    page,
    page_size: size,
    clock: getModelClock(),
  };
}

export function matchesSearch(url: URL, text: string) {
  return text
    .toLocaleLowerCase('ru')
    .includes((url.searchParams.get('search') ?? '').trim().toLocaleLowerCase('ru'));
}

export function requireOrderVersion(o: OrderDto, value: string) {
  if (o.version !== value) {
    fail(409, 'VERSION_CONFLICT', 'Заявка изменилась. Данные обновлены; проверьте действие.');
  }
}

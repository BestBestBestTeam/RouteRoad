import type { UserDto } from '../dto';
import type { MockReply } from './state';
import { accounts, mockState, office } from './state';
import {
  getModelNow,
  requireDispatcher,
  getModelClock,
  matchesSearch,
  paginate,
  toOrderView,
  findOrder,
  requireOwnOrder,
  toAlertView,
  toCourierView,
  findCourier,
} from './model';
import { resolveAlertAutomatically } from './alertModel';
import { fail } from './errors';

/** Обработчики HTTP сгруппированы отдельно от изменения состояния сценария. */
export function handleRead(path: string, url: URL, current: UserDto): MockReply | undefined {
  // Мок проверяет срок при GET; в Java будет собственный фоновый планировщик.
  mockState.automaticAction = true;
  try {
    for (const a of mockState.alerts.filter(
      (a) => a.status === 'open' && a.deadline_at <= getModelNow(),
    )) {
      resolveAlertAutomatically(a);
    }
  } finally {
    mockState.automaticAction = false;
  }

  if (path === '/workday') {
    requireDispatcher();

    return {
      status: 200,
      body: {
        date: mockState.serviceDate,
        counts: {
          orders_total: mockState.orders.length,
          orders_assigned: mockState.orders.filter(
            (o) => o.assignment?.courier_id && !['CANCELLED', 'RESCHEDULED'].includes(o.status),
          ).length,
          orders_completed: mockState.orders.filter((o) => o.status === 'COMPLETED').length,
          couriers_total: mockState.couriers.length,
          open_alerts: mockState.alerts.filter((a) => a.status === 'open').length,
        },
        has_routes: mockState.routes.length > 0,
        algorithm: mockState.algorithm,
        offices: mockState.loaded ? [office] : [],
        clock: getModelClock(),
      },
    };
  }

  if (path === '/orders') {
    const status = url.searchParams.get('status');
    const filtered = mockState.orders
      .filter(
        (o) => current.role === 'dispatcher' || o.assignment?.courier_id === current.courier_id,
      )
      .filter((o) => matchesSearch(url, `${o.number} ${o.client_name} ${o.address}`))
      .filter((o) => status === null || o.day_status === status)
      .filter(
        (o) =>
          !url.searchParams.has('courier_id') ||
          o.assignment?.courier_id === url.searchParams.get('courier_id'),
      )
      .filter((o) => url.searchParams.get('assigned') !== 'false' || !o.assignment?.courier_id);

    return { status: 200, body: paginate(filtered.map(toOrderView), url) };
  }

  const detailsId = /^\/orders\/([^/]+)$/.exec(path)?.[1];

  if (detailsId) {
    const o = findOrder(detailsId);

    if (current.role !== 'dispatcher') {
      requireOwnOrder(o);
    }

    return {
      status: 200,
      body: {
        order: toOrderView(o),
        alerts: mockState.alerts.filter((a) => a.order_ids.includes(o.id)).map(toAlertView),
        clock: getModelClock(),
      },
    };
  }

  if (path === '/couriers') {
    requireDispatcher();
    const list = mockState.couriers
      .map((courier) => ({
        ...toCourierView(courier),
        login: accounts.find((account) => account.courier_id === courier.id)?.login,
      }))
      .filter((c) => matchesSearch(url, c.name))
      .filter(
        (c) =>
          !url.searchParams.has('is_available') ||
          String(c.is_available) === url.searchParams.get('is_available'),
      )
      .filter((c) => url.searchParams.get('has_open_alerts') !== 'true' || c.open_alert_count > 0)
      .filter(
        (c) =>
          !url.searchParams.has('workload') ||
          (url.searchParams.get('workload') === 'assigned'
            ? c.total_orders > 0
            : c.total_orders === 0),
      );

    return { status: 200, body: paginate(list, url) };
  }

  const scheduleId = /^\/couriers\/([^/]+)\/schedule$/.exec(path)?.[1];

  if (scheduleId) {
    if (current.role !== 'dispatcher' && scheduleId !== current.courier_id) {
      fail(403, 'FORBIDDEN', 'Чужое расписание недоступно.');
    }

    const c = findCourier(scheduleId);

    return {
      status: 200,
      body: {
        date: mockState.serviceDate,
        courier: toCourierView(c),
        route: mockState.routes.find((r) => r.courier_id === c.id) ?? null,
        orders: mockState.orders.filter((o) => o.assignment?.courier_id === c.id).map(toOrderView),
        offices: [office],
        clock: getModelClock(),
      },
    };
  }

  if (path === '/workday/map') {
    requireDispatcher();

    return {
      status: 200,
      body: {
        orders: mockState.orders.map((o) => ({
          id: o.id,
          number: o.number,
          address: o.address,
          client_name: o.client_name,
          lat: o.lat,
          lon: o.lon,
          day_status: o.day_status,
        })),
        couriers: mockState.couriers.map((c) => ({ id: c.id, name: c.name, position: c.position })),
        offices: mockState.loaded ? [office] : [],
        routes: mockState.routes,
        alerts: mockState.alerts
          .filter((a) => a.status === 'open')
          .map((a) => ({
            id: a.id,
            order_ids: a.orders.filter((o) => o.status === 'pending').map((o) => o.order_id),
            courier_id: a.courier_id,
          })),
        clock: getModelClock(),
      },
    };
  }

  if (path === '/alerts') {
    requireDispatcher();

    return {
      status: 200,
      body: paginate(
        mockState.alerts
          .filter((a) =>
            matchesSearch(
              url,
              `${a.title} ${a.reason_text} ${a.order_ids.map((id) => findOrder(id).number).join(' ')}`,
            ),
          )
          .filter(
            (a) => !url.searchParams.has('status') || a.status === url.searchParams.get('status'),
          )
          .filter(
            (a) =>
              !url.searchParams.has('severity') || a.severity === url.searchParams.get('severity'),
          )
          .map(toAlertView),
        url,
      ),
    };
  }

  if (path === '/history') {
    requireDispatcher();

    return {
      status: 200,
      body: paginate(
        mockState.history
          .filter((h) => matchesSearch(url, `${h.title} ${h.reason} ${h.description}`))
          .filter((h) => !url.searchParams.has('type') || h.type === url.searchParams.get('type'))
          .filter(
            (h) =>
              !url.searchParams.has('actor_role') ||
              h.actor.role === url.searchParams.get('actor_role'),
          )
          .filter(
            (h) =>
              !url.searchParams.has('order_id') || h.order_id === url.searchParams.get('order_id'),
          ),
        url,
      ),
    };
  }

  const opId = /^\/operations\/([^/]+)$/.exec(path)?.[1];

  if (opId) {
    const op =
      mockState.operations.get(opId) ?? fail(404, 'OPERATION_NOT_FOUND', 'Операция не найдена.');

    return { status: 200, body: { ...op, clock: getModelClock() } };
  }
}

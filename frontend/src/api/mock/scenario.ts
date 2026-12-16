import { accounts, mockState, fixture, uuid, office } from './state';
import { appendHistoryEvent, getModelNow, getMockActor, incrementOrderVersion } from './model';
import type { OrderDto, CourierDto, RouteDto } from '../dto';

/** Создаёт синтетические записи, но ещё не назначает представителей. */
export function generateScenario(date: string) {
  mockState.serviceDate = date;
  mockState.origin = Date.now();
  mockState.loaded = true;
  mockState.couriers = fixture.representatives.map((c) => {
    const id = uuid(c.id);
    const account = accounts.find((item) => item.courier_id === id);

    return {
      id,
      name: account?.name ?? c.name,
      office_id: office.id,
      shift_start: `${date}T09:00:00+07:00`,
      shift_end: `${date}T18:00:00+07:00`,
      position: null,
      is_available: true,
      total_orders: 0,
      completed_orders: 0,
      open_alert_count: 0,
      available_actions: [],
    };
  });
  mockState.orders = fixture.visits.map((o) => ({
    id: uuid(o.id),
    number: o.number,
    client_name: o.client,
    address: o.address,
    district: o.district,
    product: o.product,
    lat: o.location.lat,
    lon: o.location.lon,
    window_from: `${date}T${o.time}:00+07:00`,
    window_to: `${date}T${o.endTime}:00+07:00`,
    service_duration_s: o.duration * 60,
    status: 'NEW',
    day_status: 'NEW',
    service_date: date,
    version: '1',
    assignment: null,
    available_actions: [],
  }));
  appendHistoryEvent('data_loaded', 'Заявки загружены', 'Загружен синтетический сценарий.');
}

/** Изменяет назначение и версию заявки одним синхронным шагом мока. */
export function assignOrder(o: OrderDto, c: CourierDto, reason: string) {
  const previous = o.assignment?.courier_name ?? null;

  o.assignment = {
    order_id: o.id,
    courier_id: c.id,
    courier_name: c.name,
    route_id: uuid(`route-${c.id}`),
    plan_version: String(mockState.planVersion),
    source_order_version: o.version,
    reason_code: 'OPTIMIZED',
    reason_text: reason,
    decided_by: 'SYSTEM',
    created_at: getModelNow(),
    actor: getMockActor(),
  };
  o.status = 'ASSIGNED';
  o.day_status = o.status;
  incrementOrderVersion(o);
  appendHistoryEvent('assignment_changed', `Назначена заявка #${o.number}`, reason, o, undefined, [
    { field: 'courier', before: previous, after: c.name },
  ]);
}

/** Порядок и прямые линии нужны для UI; оптимизации по дорогам здесь нет. */
export function rebuildMockRoutes() {
  mockState.routes = mockState.couriers.flatMap((c) => {
    const assigned = mockState.orders
      .filter(
        (o) =>
          o.assignment?.courier_id === c.id && !['CANCELLED', 'RESCHEDULED'].includes(o.status),
      )
      .sort((a, b) => a.window_from.localeCompare(b.window_from));

    if (!assigned.length) {
      return [];
    }

    const id = uuid(`route-${c.id}`);
    const stops: RouteDto['stops'] = [
      {
        route_id: id,
        sequence: 0,
        type: 'OFFICE',
        order_id: null,
        office_id: office.id,
        arrival_eta: c.shift_start,
        departure_eta: c.shift_start,
        distance_from_prev_m: 0,
        window_violation_s: 0,
      },
      ...assigned.map((o, i) => ({
        route_id: id,
        sequence: i + 1,
        type: 'ORDER',
        order_id: o.id,
        office_id: null,
        arrival_eta: o.window_from,
        departure_eta: new Date(
          Date.parse(o.window_from) + o.service_duration_s * 1000,
        ).toISOString(),
        distance_from_prev_m: 0,
        window_violation_s: 0,
      })),
    ];

    return [
      {
        id,
        courier_id: c.id,
        plan_date: mockState.serviceDate,
        plan_version: String(mockState.planVersion),
        is_active: true,
        algorithm: mockState.algorithm,
        total_distance_m: 0,
        violated_windows: 0,
        created_at: getModelNow(),
        stops,
        geometry: {
          type: 'LineString' as const,
          coordinates: [
            [office.lon, office.lat] as [number, number],
            ...assigned.map((o) => [o.lon, o.lat] as [number, number]),
          ],
        },
        geometry_kind: 'straight' as const,
      },
    ];
  });
}

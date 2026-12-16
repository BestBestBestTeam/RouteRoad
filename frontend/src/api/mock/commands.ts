import type { UserDto } from '../dto';
import type { MockReply } from './state';
import { z } from 'zod';
import { fail } from './errors';
import { mockState, uuid } from './state';
import {
  requireDispatcher,
  findOrder,
  findCourier,
  appendHistoryEvent,
  requireOwnOrder,
  requireOrderVersion,
  toOrderView,
  incrementOrderVersion,
  getModelClock,
  toAlertView,
  toCourierView,
} from './model';
import { startMockOperation } from './operationModel';
import { generateScenario, assignOrder, rebuildMockRoutes } from './scenario';
import { algorithmSchema, orderStatusSchema } from '../dto';
import { demoAssignments } from './data';
import { createAlert, resolveAlertOrder, resolveAlertAutomatically } from './alertModel';

/** Обработчики HTTP сгруппированы отдельно от изменения состояния сценария. */
const reasonBody = z.object({
  reason: z.string().trim().min(3).max(500),
  occurred_at: z.iso.datetime({ offset: true }),
  base_version: z.string(),
});

export function handleCommand(
  request: Request,
  path: string,
  raw: unknown,
  current: UserDto,
): MockReply {
  const key =
    request.headers.get('Idempotency-Key') ?? fail(400, 'KEY_REQUIRED', 'Нужен Idempotency-Key.');
  const receiptKey = `${current.id}:${key}`;
  const hash = JSON.stringify([request.headers.get('X-Scenario-ID'), path, raw]);
  const receipt = mockState.receipts.get(receiptKey);

  if (receipt) {
    if (receipt.hash !== hash) {
      fail(409, 'IDEMPOTENCY_KEY_REUSED', 'Ключ уже использован для другой команды.');
    }

    if (
      path.endsWith('/status') &&
      receipt.status === 200 &&
      receipt.body &&
      typeof receipt.body === 'object'
    ) {
      return { status: 200, body: { ...receipt.body, result: 'DUPLICATE' } };
    }

    return { status: receipt.status, body: receipt.body };
  }

  if (request.headers.get('X-Scenario-ID') !== mockState.scenarioId) {
    fail(409, 'SCENARIO_RESET', 'Сценарий изменился. Загрузите актуальные данные.');
  }

  let body: unknown;
  let status = 200;

  if (path === '/demo/scenarios') {
    requireDispatcher();
    if (mockState.loaded) {
      fail(409, 'SCENARIO_ALREADY_LOADED', 'Сначала очистите рабочий день.');
    }

    const { date } = z.object({ date: z.iso.date() }).parse(raw);

    body = startMockOperation(() => {
      if (mockState.loaded) {
        fail(409, 'SCENARIO_ALREADY_LOADED', 'Сценарий уже загружен.');
      }

      generateScenario(date);

      return {
        seed: 1,
        orders_count: mockState.orders.length,
        couriers_count: mockState.couriers.length,
      };
    });
    status = 202;
  } else if (path === '/planning-jobs') {
    requireDispatcher();
    if (!mockState.loaded || mockState.routes.length) {
      fail(409, 'PLAN_ALREADY_ACTIVE', 'Нужны загруженные заявки без активного плана.');
    }

    const input = z.object({ date: z.iso.date(), algorithm: algorithmSchema }).parse(raw);

    body = startMockOperation(() => {
      if (mockState.routes.length) {
        fail(409, 'PLAN_ALREADY_ACTIVE', 'План уже активирован.');
      }

      mockState.algorithm = input.algorithm;
      mockState.planVersion++;
      for (const [cId, ids] of Object.entries(demoAssignments)) {
        for (const id of ids) {
          assignOrder(
            findOrder(uuid(id)),
            findCourier(uuid(cId)),
            `Предопределённое назначение для проверки UI (${mockState.algorithm}).`,
          );
        }
      }

      rebuildMockRoutes();
      appendHistoryEvent(
        'routes_built',
        'Маршруты построены',
        'Мок использует прямые линии и фиксированное распределение для обоих алгоритмов.',
      );

      return {
        plan_version: String(mockState.planVersion),
        affected_courier_ids: mockState.couriers.map((c) => c.id),
        metrics: {},
      };
    });
    status = 202;
  } else if (path === '/demo/reset') {
    requireDispatcher();
    body = startMockOperation(() => {
      mockState.scenarioId = crypto.randomUUID();
      mockState.loaded = false;
      mockState.orders = [];
      mockState.couriers = [];
      mockState.routes = [];
      mockState.alerts = [];
      mockState.history = [];
      mockState.algorithm = 'greedy';
      mockState.planVersion = 0n;
      mockState.origin = Date.now();

      return { scenario_id: mockState.scenarioId };
    });
    status = 202;
  } else {
    const target = /^\/orders\/([^/]+)\/(status|delay|refusal|reassignment)$/.exec(path);

    if (target?.[1]) {
      const o = findOrder(target[1]);
      const kind = target[2];

      if (kind === 'status') {
        requireOwnOrder(o);
        const input = z
          .object({
            status: orderStatusSchema,
            occurred_at: z.iso.datetime({ offset: true }),
            base_version: z.string(),
          })
          .parse(raw);

        requireOrderVersion(o, input.base_version);
        if (!toOrderView(o).available_actions.includes(input.status)) {
          fail(409, 'INVALID_STATUS_TRANSITION', 'Переход сейчас недоступен.');
        }

        const before = o.status;

        o.status = input.status;
        o.day_status = o.status;
        incrementOrderVersion(o);
        appendHistoryEvent(
          'status_changed',
          `Обновлена заявка #${o.number}`,
          'Действие представителя.',
          o,
          undefined,
          [{ field: 'status', before, after: o.status }],
        );
        body = { result: 'APPLIED', order: toOrderView(o), clock: getModelClock() };
      } else if (kind === 'refusal') {
        requireOwnOrder(o);
        const input = reasonBody.parse(raw);

        requireOrderVersion(o, input.base_version);
        if (!toOrderView(o).available_actions.includes('REFUSE_ORDER')) {
          fail(409, 'ORDER_UNAVAILABLE', 'Отказ сейчас недоступен.');
        }

        incrementOrderVersion(o);
        const a = createAlert([o], 'refusal', input.reason, o.assignment?.courier_id ?? '');

        body = { order: toOrderView(o), alert: toAlertView(a), clock: getModelClock() };
      } else if (kind === 'delay') {
        requireOwnOrder(o);
        const input = z
          .object({
            delay_s: z.number().int().min(60).max(14400),
            occurred_at: z.iso.datetime({ offset: true }),
            base_version: z.string(),
          })
          .parse(raw);

        requireOrderVersion(o, input.base_version);
        if (!toOrderView(o).available_actions.includes('REPORT_DELAY')) {
          fail(409, 'ORDER_UNAVAILABLE', 'Задержка сейчас недоступна.');
        }

        body = startMockOperation(() => {
          requireOrderVersion(o, input.base_version);
          incrementOrderVersion(o);
          appendHistoryEvent(
            'status_changed',
            'Представитель сообщил о задержке',
            `Задержка на ${input.delay_s / 60} мин.`,
            o,
          );

          return { alert_id: null, eta_recalculated: false };
        });
        status = 202;
      } else {
        requireDispatcher();
        const input = z
          .object({
            alert_id: z.uuid(),
            target_courier_id: z.uuid(),
            base_version: z.string(),
            reason: z.string().optional(),
          })
          .parse(raw);

        requireOrderVersion(o, input.base_version);
        const a =
          mockState.alerts.find(
            (a) =>
              a.id === input.alert_id &&
              a.status === 'open' &&
              a.orders.some((i) => i.order_id === o.id && i.status === 'pending'),
          ) ?? fail(409, 'ORDER_UNAVAILABLE', 'Нет открытого алерта по этой заявке.');

        if (!toOrderView(o).available_actions.includes('REASSIGN')) {
          fail(409, 'ORDER_UNAVAILABLE', 'Передача недоступна.');
        }

        const c = findCourier(input.target_courier_id);

        if (
          !c.is_available ||
          c.id === o.assignment?.courier_id ||
          mockState.alerts.some(
            (a) => a.kind === 'refusal' && a.courier_id === c.id && a.order_ids.includes(o.id),
          )
        ) {
          fail(409, 'ORDER_UNAVAILABLE', 'Этот представитель недоступен для заявки.');
        }

        body = startMockOperation(() => {
          requireOrderVersion(o, input.base_version);
          mockState.planVersion++;
          assignOrder(o, c, input.reason || 'Ручное назначение диспетчером.');
          resolveAlertOrder(a, o.id, 'Назначен другой представитель.');
          rebuildMockRoutes();

          return { plan_version: String(mockState.planVersion) };
        });
        status = 202;
      }
    } else {
      const alertId = /^\/alerts\/([^/]+)\/auto-reassignment$/.exec(path)?.[1];
      const dayId = /^\/couriers\/([^/]+)\/refusal$/.exec(path)?.[1];

      if (alertId) {
        requireDispatcher();
        const a =
          mockState.alerts.find((a) => a.id === alertId && a.status === 'open') ??
          fail(409, 'ORDER_UNAVAILABLE', 'Алерт уже обработан.');

        body = startMockOperation(() => {
          resolveAlertAutomatically(a);

          return { plan_version: String(mockState.planVersion) };
        });
        status = 202;
      } else if (dayId) {
        if (current.courier_id !== dayId) {
          fail(403, 'FORBIDDEN', 'Можно отказаться только от своего дня.');
        }

        const input = z
          .object({
            date: z.iso.date(),
            reason: z.string().trim().min(3).max(500),
            occurred_at: z.iso.datetime({ offset: true }),
          })
          .parse(raw);
        const c = findCourier(dayId);

        if (input.date !== mockState.serviceDate) {
          fail(400, 'INVALID_REQUEST', 'Выберите текущий рабочий день.');
        }

        if (!c.is_available) {
          fail(409, 'REFUSAL_ALREADY_ACCEPTED', 'Отказ на день уже принят.');
        }

        c.is_available = false;
        const affected = mockState.orders.filter(
          (o) =>
            o.assignment?.courier_id === c.id &&
            ['ASSIGNED', 'EN_ROUTE', 'ARRIVED'].includes(o.status),
        );

        for (const o of affected) {
          incrementOrderVersion(o);
        }

        const uncovered = affected.filter(
          (o) =>
            !mockState.alerts.some(
              (a) =>
                a.kind === 'refusal' &&
                a.courier_id === dayId &&
                a.status === 'open' &&
                a.orders.some((item) => item.order_id === o.id && item.status === 'pending'),
            ),
        );
        const a = uncovered.length
          ? createAlert(uncovered, 'refusal', input.reason, c.id, 'courier_day')
          : null;

        if (!a) {
          appendHistoryEvent('alert_created', 'Отказ от встреч на день', input.reason);
        }

        body = {
          courier: toCourierView(c),
          alert: a ? toAlertView(a) : null,
          affected_order_ids: affected.map((o) => o.id),
          clock: getModelClock(),
        };
      } else {
        fail(501, 'MOCK_NOT_IMPLEMENTED', `Нет мок-обработчика: ${request.method} ${path}`);
      }
    }
  }

  mockState.receipts.set(receiptKey, { hash, status, body: structuredClone(body) });

  return { status, body };
}

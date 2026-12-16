import assert from 'node:assert/strict';
import console from 'node:console';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { http, HttpResponse } from 'msw';
import { setupServer } from 'msw/node';
import { QueryClient } from '@tanstack/react-query';
import 'fake-indexeddb/auto';

process.env.VITE_MOCK_LATENCY_MS = '0';
process.env.VITE_MOCK_FAIL_ONCE = '';

// Real fetch client + the same handlers as the browser, without a browser or Java.
const vite = await createServer({
  configFile: false,
  mode: 'mock',
  resolve: { alias: { '@': fileURLToPath(new URL('../src', import.meta.url)) } },
  server: { middlewareMode: true },
  appType: 'custom',
});
const { handlers } = await vite.ssrLoadModule('/src/api/mock/handlers.ts');
const server = setupServer(...handlers);
server.listen({ onUnhandledRequest: 'error' });
const interceptedFetch = globalThis.fetch;
globalThis.fetch = (input, init) =>
  interceptedFetch(
    typeof input === 'string' && input.startsWith('/') ? `http://routeroad.test${input}` : input,
    init,
  );
const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
let requests = 0;
server.events.on('request:match', () => {
  requests++;
});
try {
  const { workdayApi: api } = await vite.ssrLoadModule('/src/api/workdayApi.ts');
  const { sessionApi: auth } = await vite.ssrLoadModule('/src/api/sessionApi.ts');
  const { ApiError, commandContext, request, setCsrfToken } =
    await vite.ssrLoadModule('/src/api/http.ts');
  const { orderSchema, workdaySchema } = await vite.ssrLoadModule('/src/api/dto/index.ts');
  const command = () => ({ id: crypto.randomUUID(), ...commandContext() });
  const expectCode = async (action, code) =>
    assert.rejects(action, (error) => error instanceof ApiError && error.code === code);

  assert.equal(await auth.me(), null);
  const loginWithoutCsrf = await fetch('/api/auth/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ login: 'dispatcher', password: 'demo' }),
  });
  assert.equal(loginWithoutCsrf.status, 403);
  await expectCode(
    () => auth.login({ login: 'dispatcher', password: 'wrong' }),
    'INVALID_CREDENTIALS',
  );
  const dispatcher = await auth.login({ login: 'dispatcher', password: 'demo' });
  assert.equal(dispatcher.role, 'dispatcher');
  assert.equal((await api.getWorkday()).counts.total, 0, 'login must not load requests');
  const load = command();
  await api.loadRequests('2026-10-26', load);
  await api.loadRequests('2026-10-26', load);
  assert.equal(
    (await api.getWorkday()).counts.total,
    18,
    'idempotent load must not duplicate orders',
  );
  const newRequests = await api.listRequests({ status: 'new' });
  assert.equal(newRequests.total, 18);
  assert(newRequests.items.every((order) => order.status === 'new'));

  const completedRequests = await api.listRequests({ status: 'completed' });
  assert.equal(completedRequests.total, 0);
  assert.deepEqual(completedRequests.items, []);
  assert.equal((await api.listRequests({ status: 'all' })).total, 18);

  const statusResponse = await fetch('/api/orders?status=COMPLETED');
  assert.equal(statusResponse.status, 200);
  assert.equal((await statusResponse.json()).total, 0);

  const firstPage = await api.listRequests({ page: 1, pageSize: 10 });
  const secondPage = await api.listRequests({ page: 2, pageSize: 10 });
  assert.equal(firstPage.items.length, 10);
  assert.equal(secondPage.items.length, 8);
  assert.equal(new Set([...firstPage.items, ...secondPage.items].map((o) => o.id)).size, 18);
  assert.equal((await api.listRequests({ search: '024' })).total, 1);
  assert((await api.listRepresentatives()).items.some(({ login }) => login === 'representative'));
  await api.buildRoutes('2026-10-26', 'ortools', command());
  assert.equal((await api.getWorkday()).algorithm, 'ortools');
  assert.equal((await api.listRequests({ status: 'assigned' })).total, 18);
  assert.equal((await api.listRequests({ status: 'rescheduled' })).total, 0);
  const map = await api.getMap();
  assert.equal(map.routes.length, 6);
  assert.equal(map.visits.length, 18, 'map is independent of list pagination');
  assert.equal(map.routes[0].stops[0].type, 'OFFICE');
  const mapUrl = 'http://routeroad.test/api/workday/map';
  const roadMap = await interceptedFetch(mapUrl).then((response) => response.json());
  const roadRoute = roadMap.routes[0];
  roadRoute.geometry_kind = 'road';
  roadRoute.geometry.coordinates.splice(1, 0, [82.916234, 55.030412], [82.918412, 55.031743]);
  server.use(http.get(mapUrl, () => HttpResponse.json(roadMap), { once: true }));
  const mappedRoad = (await api.getMap()).routes[0];
  assert.equal(mappedRoad.geometryKind, 'road');
  assert.deepEqual(mappedRoad.geometry, roadRoute.geometry);
  assert.deepEqual(mappedRoad.stops, map.routes[0].stops);
  const mapWithoutGeometry = await interceptedFetch(mapUrl).then((response) => response.json());
  mapWithoutGeometry.routes[0].geometry = null;
  server.use(http.get(mapUrl, () => HttpResponse.json(mapWithoutGeometry), { once: true }));
  const mapRouteWithoutGeometry = (await api.getMap()).routes[0];
  assert.equal(mapRouteWithoutGeometry.geometry, null);
  assert.deepEqual(mapRouteWithoutGeometry.stops, map.routes[0].stops);
  const deepLink = await api.getVisitDetails(secondPage.items[7].id);
  assert.equal(
    deepLink.visit.id,
    secondPage.items[7].id,
    'details must work outside loaded list page',
  );
  assert(
    !deepLink.visit.availableActions.includes('REASSIGN'),
    'ordinary order must not allow reassignment',
  );
  await expectCode(
    () =>
      api.reassignVisit(
        deepLink.visit,
        crypto.randomUUID(),
        map.representatives[0].id,
        'test',
        command(),
      ),
    'ORDER_UNAVAILABLE',
  );
  const hugeVersion = '9223372036854775807';
  const raw = await interceptedFetch(`http://routeroad.test/api/orders/${deepLink.visit.id}`).then(
    (r) => r.json(),
  );
  assert.equal(orderSchema.parse({ ...raw.order, version: hugeVersion }).version, hugeVersion);
  assert.equal(
    orderSchema.safeParse({ ...raw.order, version: 1 }).success,
    false,
    'Long must never become a JS number',
  );

  await auth.logout();
  const rep = await auth.login({ login: 'representative', password: 'demo' });
  const schedule = await api.getSchedule(rep.representativeId);
  assert.equal(schedule.visits.length, 4);
  const offline = await vite.ssrLoadModule('/src/offline/representativeSnapshot.ts');
  const confirmedSchedule = await api.getScheduleDto(rep.representativeId);
  const readSignal = new AbortController().signal;
  const token = await offline.beginSnapshotWrite();
  await offline.saveRepresentativeSnapshot(token, rep, confirmedSchedule, readSignal);
  assert.deepEqual((await offline.readRepresentativeSnapshot()).schedule, confirmedSchedule);

  const pendingToken = await offline.beginSnapshotWrite();
  await offline.clearRepresentativeSnapshot();
  await offline.saveRepresentativeSnapshot(pendingToken, rep, confirmedSchedule, readSignal);
  assert.equal(await offline.readRepresentativeSnapshot(), null);

  const nextToken = await offline.beginSnapshotWrite();
  await offline.saveRepresentativeSnapshot(nextToken, rep, confirmedSchedule, readSignal);
  const beforeSwitch = await offline.beginSnapshotWrite();
  await offline.discardSnapshotForOtherUser(dispatcher);
  await offline.saveRepresentativeSnapshot(beforeSwitch, rep, confirmedSchedule, readSignal);
  assert.equal(await offline.readRepresentativeSnapshot(), null);

  const wrongCourier = { ...rep, representativeId: crypto.randomUUID() };
  await offline.saveRepresentativeSnapshot(
    await offline.beginSnapshotWrite(),
    wrongCourier,
    confirmedSchedule,
    readSignal,
  );
  assert.equal(await offline.readRepresentativeSnapshot(), null);

  const scheduleUrl = `http://routeroad.test/api/couriers/${rep.representativeId}/schedule`;
  const roadSchedule = structuredClone(confirmedSchedule);
  assert.equal(roadSchedule.route.id, roadRoute.id);
  roadSchedule.route.geometry_kind = 'road';
  roadSchedule.route.geometry = roadRoute.geometry;
  server.use(http.get(scheduleUrl, () => HttpResponse.json(roadSchedule), { once: true }));
  const scheduledRoad = (await api.getSchedule(rep.representativeId)).route;
  assert.equal(scheduledRoad.geometryKind, 'road');
  assert.deepEqual(scheduledRoad.geometry, mappedRoad.geometry);
  const scheduleWithoutGeometry = await interceptedFetch(scheduleUrl).then((response) =>
    response.json(),
  );
  scheduleWithoutGeometry.route.geometry = null;
  server.use(
    http.get(scheduleUrl, () => HttpResponse.json(scheduleWithoutGeometry), { once: true }),
  );
  const scheduleRouteWithoutGeometry = (await api.getSchedule(rep.representativeId)).route;
  assert.equal(scheduleRouteWithoutGeometry.geometry, null);
  assert.deepEqual(scheduleRouteWithoutGeometry.stops, schedule.route.stops);
  assert.deepEqual(
    schedule.visits.map((visit) => visit.id),
    schedule.route.visitIds,
  );
  const ownVisit = schedule.visits[0];
  const laterVisit = schedule.visits[1];
  assert.deepEqual(laterVisit.availableActions, ['REPORT_DELAY', 'REFUSE_ORDER']);
  await expectCode(
    () => api.setVisitStatus(laterVisit, 'EN_ROUTE', command()),
    'INVALID_STATUS_TRANSITION',
  );
  assert(ownVisit.availableActions.includes('EN_ROUTE'));
  const action = command();
  assert.equal((await api.setVisitStatus(ownVisit, 'EN_ROUTE', action)).result, 'APPLIED');
  assert.equal((await api.setVisitStatus(ownVisit, 'EN_ROUTE', action)).result, 'DUPLICATE');
  const updated = (await api.getVisitDetails(ownVisit.id)).visit;
  assert.equal(BigInt(updated.version), BigInt(ownVisit.version) + 1n);
  await expectCode(() => api.setVisitStatus(ownVisit, 'ARRIVED', command()), 'VERSION_CONFLICT');
  await expectCode(
    () => api.setVisitStatus(updated, 'COMPLETED', command()),
    'INVALID_STATUS_TRANSITION',
  );
  await expectCode(() => api.getVisitDetails(deepLink.visit.id), 'FORBIDDEN');
  const refusal = command();
  await api.refuseVisit(updated, 'Не могу провести встречу', refusal);
  const refused = (await api.getVisitDetails(updated.id)).visit;
  assert.equal(refused.representativeId, rep.representativeId);
  assert.equal(refused.availableActions.length, 0, 'refused order blocks further work');
  assert(
    (await api.getVisitDetails(schedule.visits[1].id)).visit.availableActions.includes('EN_ROUTE'),
    'one refusal must not block other orders',
  );
  await auth.logout();
  await auth.login({ login: 'dispatcher', password: 'demo' });
  const open = await api.listAlerts({ status: 'open' });
  assert.equal(open.total, 1);
  const attention = (await api.getVisitDetails(refused.id)).visit;
  assert(attention.availableActions.includes('REASSIGN'));
  const target = (await api.listRepresentatives()).items.find((c) => c.id !== rep.representativeId);
  await api.reassignVisit(attention, open.items[0].id, target.id, 'Передача по алерту', command());
  assert.equal((await api.getVisitDetails(refused.id)).visit.representativeId, target.id);
  assert.equal((await api.listAlerts({ status: 'open' })).total, 0);
  assert(
    (await api.listHistory({ orderId: refused.id })).items.some(
      (e) => e.type === 'assignment-changed',
    ),
  );

  await auth.logout();
  await auth.login({ login: 'representative', password: 'demo' });
  const rest = await api.getSchedule(rep.representativeId);
  const delay = await api.reportDelay(rest.visits[0], 10, command());
  assert.deepEqual(delay.result, { alert_id: null, eta_recalculated: false });
  const first = (await api.getVisitDetails(rest.visits[0].id)).visit;
  const single = await api.refuseVisit(first, 'Отказ от отдельной заявки', command());
  let started = rest.visits[1];
  for (const step of ['EN_ROUTE', 'ARRIVED', 'IN_PROGRESS']) {
    await api.setVisitStatus(started, step, command());
    started = (await api.getVisitDetails(started.id)).visit;
  }
  assert(started.availableActions.includes('REPORT_DELAY'));
  await api.refuseDay(rep.representativeId, rest.date, 'Не могу продолжать смену', command());
  assert.equal((await api.getSchedule(rep.representativeId)).representative.isAvailable, false);
  await api.setVisitStatus(started, 'COMPLETED', command());
  assert.equal((await api.getVisitDetails(started.id)).visit.status, 'completed');
  await auth.logout();
  await auth.login({ login: 'dispatcher', password: 'demo' });
  const grouped = await api.listAlerts({ status: 'open' });
  assert.equal(grouped.items.length, 2);
  assert.equal(
    grouped.items.find((a) => a.id === single.alert.id).deadlineAt,
    single.alert.deadline_at,
  );
  assert.equal(grouped.items.find((a) => a.id !== single.alert.id).orderIds.length, 1);
  for (const alert of grouped.items) {
    await api.autoReassign(alert.id, command());
  }
  assert.equal((await api.listAlerts({ status: 'open' })).total, 0);

  setCsrfToken('invalid');
  await expectCode(() => api.reset(command()), 'CSRF_INVALID');
  await auth.me();
  const reset = command();
  await api.reset(reset);
  const empty = await api.getWorkday();
  assert.equal(empty.counts.total, 0);
  assert.notEqual(commandContext().scenarioId, reset.scenarioId);
  await api.reset(reset); // Lost reset response: the receipt survives scenario change.
  assert.equal((await api.getWorkday()).counts.total, 0);
  await expectCode(
    () => api.loadRequests('2026-10-26', { ...command(), scenarioId: reset.scenarioId }),
    'SCENARIO_RESET',
  );
  await expectCode(() => api.loadRequests('2026-10-27', load), 'IDEMPOTENCY_KEY_REUSED');

  // An accepted request can lose its response. Retry must recover the operation,
  // not create another scenario or a second history event.
  const { dispatchMock } = await vite.ssrLoadModule('/src/api/mock/backend.ts');
  server.use(
    http.post(
      '*/api/demo/scenarios',
      async ({ request }) => {
        await dispatchMock(request, '/demo/scenarios');
        return HttpResponse.error();
      },
      { once: true },
    ),
  );
  const lostResponse = command();
  await expectCode(() => api.loadRequests('2026-10-26', lostResponse), 'NETWORK_ERROR');
  await api.loadRequests('2026-10-26', lostResponse);
  assert.equal((await api.getWorkday()).counts.total, 18);
  assert.equal((await api.listHistory({ type: 'data-loaded' })).total, 1);
  server.resetHandlers();

  // Delayed responses from a previous session must not restore its profile/CSRF.
  const previousUser = await interceptedFetch('http://routeroad.test/api/me').then((r) => r.json());
  let releaseProfile;
  let profileStarted;
  const profileGate = new Promise((resolve) => {
    releaseProfile = resolve;
  });
  const profileSeen = new Promise((resolve) => {
    profileStarted = resolve;
  });
  server.use(
    http.patch(
      '*/api/me',
      async () => {
        profileStarted();
        await profileGate;
        return HttpResponse.json({ ...previousUser, name: 'Old session response' });
      },
      { once: true },
    ),
  );
  const lateProfile = auth.updateProfile('Old session response');
  const rejectedProfile = assert.rejects(lateProfile, (error) => error.name === 'AbortError');
  await profileSeen;
  await auth.logout();
  await auth.login({ login: 'representative', password: 'demo' });
  releaseProfile();
  await rejectedProfile;
  const renamed = await auth.updateProfile('Александр Новиков');
  assert.equal(renamed.role, 'representative');
  assert.equal(renamed.name, 'Александр Новиков');
  server.resetHandlers();
  await auth.logout();
  await auth.login({ login: 'dispatcher', password: 'demo' });
  const renamedResults = await api.listRepresentatives({ search: 'Новиков' });
  assert.equal(renamedResults.total, 1);
  assert.equal(renamedResults.items[0].id, renamed.representativeId);
  assert.equal(renamedResults.items[0].name, renamed.name);
  assert.equal((await api.listRepresentatives({ search: 'Александр Смирнов' })).total, 0);
  const renamedMap = await api.getMap();
  assert.equal(
    renamedMap.representatives.find(({ id }) => id === renamed.representativeId)?.name,
    renamed.name,
  );
  await api.getWorkday();
  const cancelled = new AbortController();
  const building = api.buildRoutes('2026-10-26', 'greedy', command(), cancelled.signal);
  const rejectedBuild = assert.rejects(building, (error) => error.name === 'AbortError');
  cancelled.abort();
  await rejectedBuild;
  await api.reset(command());
  assert.equal((await api.getWorkday()).counts.total, 0);

  server.use(
    http.get('*/api/workday', () =>
      HttpResponse.json(
        { error: { code: 'TEMPORARY', message: 'Temporary', details: null } },
        { status: 503 },
      ),
    ),
  );
  await expectCode(() => api.getWorkday(), 'TEMPORARY');
  server.resetHandlers();
  server.use(http.get('*/api/workday', () => HttpResponse.json({ date: 'bad' })));
  await expectCode(() => api.getWorkday(), 'INVALID_RESPONSE');
  server.resetHandlers();
  server.use(http.get('*/api/workday', () => HttpResponse.error()));
  await expectCode(() => api.getWorkday(), 'NETWORK_ERROR');
  server.resetHandlers();

  let receivedSignal;
  const key = ['workday', dispatcher.id, 'abort-test'];
  const pending = client.fetchQuery({
    queryKey: key,
    queryFn: ({ signal }) => {
      receivedSignal = signal;
      return request('/workday', workdaySchema, { signal });
    },
  });
  await client.cancelQueries({ queryKey: key });
  await assert.rejects(pending);
  assert.equal(receivedSignal.aborted, true);
  assert.equal(client.getQueryData(key), undefined, 'cancelled read must not populate cache');
  console.log(
    `API integration: passed (${requests} HTTP requests; auth, paging, operations, versions, refusals, reassignment, reset, lost response, stale session, errors and cancellation).`,
  );
} finally {
  client.clear();
  globalThis.fetch = interceptedFetch;
  server.close();
  await vite.close();
}

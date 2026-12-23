"""POST /assign без БД: валидация тела/заголовков, in-flight 503, форма
ответа. Чтение/запись подменяются, солвер и проверки — настоящие."""
from __future__ import annotations

import contextlib
import logging
import threading
from datetime import timezone
from typing import Any, Iterator
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

import app.api.assign as assign
from app.api.main import app
from app.callback import MODE_AFTER_RESPONSE, MODE_BEFORE_RESPONSE, CallbackSettings
from app.db.reading import Snapshot
from app.db.writing import PlanWriteError, PlanWriteResult, UnassignedItem
from app.osrm.client import OsrmUnavailable
from app.osrm.matrix import OsrmMatrix
from tests.factories import build_scenario
from tests.test_osrm_solvers import osrm_like_table

client = TestClient(app)

RESPONSE_KEYS = {
    "request_id", "plan_version", "routes_written",
    "assignments_written", "unassigned", "metrics",
}

# Секрет callback для тестов (длина >= MIN_TOKEN_LEN важна: короткий сам
# по себе даёт 503).
CALLBACK_TOKEN = "c" * 32


class JavaSpy:
    """httpx.MockTransport с ответами по списку (исключение — бросить,
    после исчерпания повторяется последний элемент) и записью запросов."""

    def __init__(self, script: list[Any]) -> None:
        self.requests: list[httpx.Request] = []
        self._script = script
        self._n = 0

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self._script[min(self._n, len(self._script) - 1)]
        self._n += 1
        if isinstance(item, BaseException):
            raise item
        return httpx.Response(item)


def callback_settings(script: list[Any] | None = None,
                      mode: str = MODE_AFTER_RESPONSE) -> (
        tuple[CallbackSettings, JavaSpy]):
    spy = JavaSpy(script or [204])
    settings = CallbackSettings(
        java_url="http://java.test:8080", token=CALLBACK_TOKEN, mode=mode,
        transport=httpx.MockTransport(spy.handler),
    )
    return settings, spy


def headers() -> dict[str, str]:
    return {
        "X-Scenario-ID": str(uuid4()),
        "X-Execution-Token": str(uuid4()),
    }


def body(now: str = "2026-11-09T08:00:00+07:00",
         **overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "request_id": str(uuid4()),
        "now": now,
        "algorithm": "greedy",
        "scope": {"date": "2026-11-09"},
        "config": {"speed_kmh": 30.0, "window_mode": "soft"},
    }
    doc.update(overrides)
    return doc


# lifespan в тестах не запускается, поэтому дефолт в app.state кладём
# заранее: тогда monkeypatch.setattr(..., raising=False) на teardown
# восстанавливает значение, а не удаляет атрибут.
app.state.callback = callback_settings()[0]


class _FakePool:
    """Эндпоинт пул только одалживает под короткие чтения/запись."""

    @staticmethod
    @contextlib.contextmanager
    def connection() -> Iterator[object]:
        yield object()


@pytest.fixture()
def replay_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    """Сверка содержания повтора (P02) смотрит в БД, а соединение здесь
    фальшивое (_FakePool отдаёт object()). Проверка покрыта
    tests/test_assign_integration_guards.py; здесь важен только короткий путь
    /assign к сохранённому плану."""
    monkeypatch.setattr(assign, "ensure_replay_matches_command",
                        lambda conn, request: None)


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(assign, "state", assign.AssignState())
    monkeypatch.setattr(app.state, "db_pool", _FakePool(), raising=False)
    # callback всегда 204: иначе каждый тест получал бы 503 про секрет.
    # Кладём значение напрямую (не monkeypatch): lifespan из tests/test_api.py
    # затирает app.state.callback, а monkeypatch на один ключ дважды pytest
    # переживает только с одним удалением на teardown.
    app.state.callback = callback_settings()[0]
    monkeypatch.setattr(assign, "callback_sleep", lambda seconds: None)


@pytest.fixture()
def spy_callback(monkeypatch: pytest.MonkeyPatch):
    """Подмена Java с записью запросов: spy_callback(script, mode)."""

    def make(script: list[Any] | None = None,
             mode: str = MODE_AFTER_RESPONSE) -> JavaSpy:
        settings, spy = callback_settings(script, mode)
        monkeypatch.setattr(app.state, "callback", settings, raising=False)
        return spy

    return make


@pytest.fixture()
def fake_db(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Снимок из factories, запись — в captured; солвер и проверки реальные."""
    sc = build_scenario()
    captured: dict[str, Any] = {}

    def fake_load(conn: Any, scope_date: Any, now: Any, algorithm: Any,
                  speed_kmh: Any) -> Snapshot:
        problem = sc.problem.model_copy(update={"now": now})
        return Snapshot(
            scenario_id=uuid4(),
            problem=problem,
            order_versions={o.id: o.version for o in problem.orders},
        )

    def fake_write(pool: Any, request: Any, req_headers: Any,
                   snapshot: Any, solution: Any,
                   *, road_coordinates: Any) -> PlanWriteResult:
        captured["request"] = request
        captured["headers"] = req_headers
        captured["routes"] = solution.routes
        captured["lines"] = road_coordinates
        return PlanWriteResult(
            plan_version="42",
            routes_written=len(solution.routes),
            assignments_written=len(solution.assignments),
            unassigned=[
                UnassignedItem(a.order_id, a.reason_code.value,
                               a.reason_text)
                for a in solution.unassigned
            ],
            metrics=solution.metrics.model_dump(),
        )

    monkeypatch.setattr(assign, "load_snapshot", fake_load)
    monkeypatch.setattr(assign, "find_stored_plan",
                        lambda conn, request_id: None)
    monkeypatch.setattr(assign, "write_plan", fake_write)
    return captured


def assert_error(response: Any, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status
    error = response.json()["error"]
    assert set(error) == {"code", "message", "details"}
    assert error["code"] == code
    return error


def test_assign_ok_and_exact_response(fake_db) -> None:
    response = client.post("/assign", json=body(), headers=headers())
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == RESPONSE_KEYS
    assert data["plan_version"] == "42"
    assert set(data["metrics"]) == {
        "total_distance_m", "violated_windows", "unassigned_count",
        "solve_time_ms",
    }
    for item in data["unassigned"]:
        assert set(item) == {"order_id", "reason_code", "reason_text"}


def test_now_both_forms_same_instant(fake_db) -> None:
    plus7 = client.post("/assign",
                        json=body(now="2026-11-09T08:00:00+07:00"),
                        headers=headers())
    assert plus7.status_code == 200, plus7.text
    first = fake_db["request"].now
    zed = client.post("/assign", json=body(now="2026-11-09T01:00:00Z"),
                      headers=headers())
    assert zed.status_code == 200, zed.text
    second = fake_db["request"].now
    assert first == second
    assert first.utcoffset().total_seconds() == 7 * 3600
    assert second == second.astimezone(timezone.utc)


@pytest.mark.parametrize("missing", ["scenario", "token", "both"])
def test_headers_required(fake_db, missing: str) -> None:
    sent = headers()
    if missing in ("scenario", "both"):
        sent.pop("X-Scenario-ID")
    if missing in ("token", "both"):
        sent.pop("X-Execution-Token")
    assert_error(client.post("/assign", json=body(), headers=sent),
                 400, "VALIDATION_ERROR")


def test_headers_must_be_uuid(fake_db) -> None:
    sent = headers()
    sent["X-Scenario-ID"] = "ne-uuid"  # в заголовках только ASCII
    assert_error(client.post("/assign", json=body(), headers=sent),
                 400, "VALIDATION_ERROR")


@pytest.mark.parametrize("mutation", [
    {"config": {"speed_kmh": 30.0, "window_mode": "hard"}},
    {"config": {"speed_kmh": 0.0, "window_mode": "soft"}},
    {"config": {"speed_kmh": 120.5, "window_mode": "soft"}},
    {"extra_field": True},
    {"scope": {"date": "2026-11-09", "courier_id": str(uuid4())}},
    {"config": {"speed_kmh": 30.0, "window_mode": "soft", "turbo": True}},
    {"algorithm": "simulated_annealing"},
    {"now": "2026-11-09T08:00:00"},  # без пояса
    {"request_id": "не-uuid"},
])
def test_bad_bodies_rejected(fake_db, mutation: dict[str, Any]) -> None:
    doc = body()
    doc.update(mutation)
    assert_error(client.post("/assign", json=doc, headers=headers()),
                 400, "VALIDATION_ERROR")


def _blocked_load(monkeypatch: pytest.MonkeyPatch, fake_db,
                  entered: threading.Event,
                  release: threading.Event, needed: int) -> None:
    real_load = assign.load_snapshot
    counter_lock = threading.Lock()
    remaining = {"n": needed}

    def blocked(conn: Any, *args: Any, **kwargs: Any) -> Snapshot:
        with counter_lock:
            remaining["n"] -= 1
            if remaining["n"] <= 0:
                entered.set()
        assert release.wait(30), "расчёт не отпустили"
        return real_load(conn, *args, **kwargs)

    monkeypatch.setattr(assign, "load_snapshot", blocked)


def _post_in_thread(doc: dict[str, Any],
                    out: list[Any]) -> None:
    # Второй клиент: TestClient не обязан быть потокобезопасным общим.
    out.append(TestClient(app).post("/assign", json=doc, headers=headers()))


def test_inflight_same_request_id_gets_503(
    monkeypatch: pytest.MonkeyPatch, fake_db,
) -> None:
    entered, release = threading.Event(), threading.Event()
    _blocked_load(monkeypatch, fake_db, entered, release, needed=1)
    doc = body()
    first: list[Any] = []
    thread = threading.Thread(target=_post_in_thread, args=(doc, first))
    thread.start()
    assert entered.wait(10)
    try:
        second = TestClient(app).post("/assign", json=doc, headers=headers())
        assert second.status_code == 503
        assert second.json()["error"]["code"] == "UNAVAILABLE"
    finally:
        release.set()
        thread.join(30)
    assert first[0].status_code == 200


def test_third_parallel_calculation_gets_503(
    monkeypatch: pytest.MonkeyPatch, fake_db,
) -> None:
    entered, release = threading.Event(), threading.Event()
    _blocked_load(monkeypatch, fake_db, entered, release, needed=2)
    workers: list[list[Any]] = []
    threads = []
    for _ in range(2):
        out: list[Any] = []
        workers.append(out)
        thread = threading.Thread(target=_post_in_thread, args=(body(), out))
        threads.append(thread)
        thread.start()
    assert entered.wait(10)
    try:
        third = TestClient(app).post("/assign", json=body(),
                                     headers=headers())
        assert third.status_code == 503
        assert third.json()["error"]["code"] == "UNAVAILABLE"
    finally:
        release.set()
        for thread in threads:
            thread.join(30)
    assert all(w[0].status_code == 200 for w in workers)


def test_stored_plan_short_circuits(fake_db, monkeypatch,
                                    replay_ok) -> None:
    """Записанный план возвращается без расчёта (find_stored_plan -> hit)."""
    from app.db.reading import StoredPlan, StoredUnassigned
    order_id = uuid4()
    monkeypatch.setattr(assign, "find_stored_plan", lambda conn, rid: (
        StoredPlan(plan_version=7,
                   metrics={"total_distance_m": 1, "violated_windows": 0,
                            "unassigned_count": 1, "solve_time_ms": 2},
                   routes_count=0, assignments_count=1,
                   unassigned=[StoredUnassigned(order_id, "NO_CAPACITY",
                                                "нет мест")])
    ))

    def explode(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("расчёт для сохранённого плана не нужен")

    monkeypatch.setattr(assign, "load_snapshot", explode)
    sent = headers()
    response = client.post("/assign", json=body(), headers=sent)
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == RESPONSE_KEYS
    assert data["plan_version"] == "7"
    assert data["unassigned"][0]["reason_code"] == "NO_CAPACITY"


def test_stored_plan_resends_callback(fake_db, monkeypatch, spy_callback,
                                      replay_ok) -> None:
    """Повтор request_id (план уже в БД) снова зовёт Java — apply идемпотентен."""
    from app.db.reading import StoredPlan
    monkeypatch.setattr(assign, "find_stored_plan", lambda conn, rid: (
        StoredPlan(plan_version=7,
                   metrics={"total_distance_m": 1, "violated_windows": 0,
                            "unassigned_count": 0, "solve_time_ms": 2},
                   routes_count=1, assignments_count=1, unassigned=[])
    ))
    monkeypatch.setattr(assign, "write_plan", lambda *a, **k: (
        pytest.fail("для сохранённого плана запись не нужна")))
    spy = spy_callback()
    response = client.post("/assign", json=body(), headers=headers())
    assert response.status_code == 200, response.text
    assert len(spy.requests) == 1
    import json
    assert json.loads(spy.requests[0].content) == {"plan_version": "7"}


def test_callback_contract_through_endpoint(spy_callback, fake_db) -> None:
    spy = spy_callback()
    sent = headers()
    response = client.post("/assign", json=body(), headers=sent)
    assert response.status_code == 200, response.text
    assert len(spy.requests) == 1
    request = spy.requests[0]
    assert request.method == "POST"
    assert request.url.path == "/plans/ready"
    assert request.headers["Authorization"] == f"Bearer {CALLBACK_TOKEN}"
    assert request.headers["X-Scenario-ID"] == sent["X-Scenario-ID"]
    assert request.headers["X-Execution-Token"] == sent["X-Execution-Token"]
    import json
    assert json.loads(request.content) == {"plan_version": "42"}


def test_callback_before_response_through_endpoint(spy_callback,
                                                   fake_db) -> None:
    spy = spy_callback(mode=MODE_BEFORE_RESPONSE)
    response = client.post("/assign", json=body(), headers=headers())
    assert response.status_code == 200, response.text
    assert len(spy.requests) == 1


class _FakeTasks:
    """BackgroundTasks в миниатюре: пишет, что к нему попали."""

    def __init__(self) -> None:
        self.tasks: list[tuple[Any, tuple[Any, ...], dict[str, Any]]] = []

    def add_task(self, func: Any, *args: Any, **kwargs: Any) -> None:
        self.tasks.append((func, args, kwargs))


def _mode_case(mode: str) -> tuple[_FakeTasks, JavaSpy]:
    settings, spy = callback_settings(mode=mode)
    tasks = _FakeTasks()
    assign._schedule_callback(settings, tasks, "42", uuid4(), uuid4())  # type: ignore[arg-type]
    return tasks, spy


def test_mode_before_response_sends_inline() -> None:
    tasks, spy = _mode_case(MODE_BEFORE_RESPONSE)
    assert len(spy.requests) == 1
    assert tasks.tasks == []


def test_mode_after_response_defers_until_after_response() -> None:
    tasks, spy = _mode_case(MODE_AFTER_RESPONSE)
    assert spy.requests == []  # до ответа Java не трогали
    assert len(tasks.tasks) == 1
    func, args, kwargs = tasks.tasks[0]
    func(*args, **kwargs)
    assert len(spy.requests) == 1


def test_callback_not_configured_gives_503(monkeypatch, fake_db) -> None:
    """Короткий секрет — 503 без расчёта; остальной сервис жив."""
    monkeypatch.setattr(
        app.state, "callback",
        CallbackSettings(java_url="http://java.test:8080", token="korotkiy"),
        raising=False,
    )
    response = client.post("/assign", json=body(), headers=headers())
    assert_error(response, 503, "UNAVAILABLE")
    assert "ROUTEROAD_PLANNING_CALLBACK_TOKEN" in response.json()["error"]["message"]
    assert client.get("/health").status_code == 200


def test_no_callback_when_write_fails(spy_callback, fake_db,
                                       monkeypatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise PlanWriteError("CONFLICT", "версия уже занята")

    monkeypatch.setattr(assign, "write_plan", refuse)
    spy = spy_callback()
    assert_error(client.post("/assign", json=body(), headers=headers()),
                 409, "CONFLICT")
    assert spy.requests == []


def test_assign_unaffected_when_java_down(spy_callback, fake_db) -> None:
    """Java молчит сетью: /assign всё равно 200, попытки исчерпаны."""
    spy = spy_callback([httpx.ConnectError("Java ne otvechaet")])
    response = client.post("/assign", json=body(), headers=headers())
    assert response.status_code == 200, response.text
    assert response.json()["plan_version"] == "42"
    assert len(spy.requests) == 3  # MAX_ATTEMPTS, паузы — no-op


def _info_text(caplog: pytest.LogCaptureFixture) -> str:
    return "\n".join(record.getMessage() for record in caplog.records
                     if record.levelno >= logging.INFO)


def test_assign_logs_info_without_secrets(
        fake_db, caplog: pytest.LogCaptureFixture) -> None:
    """INFO про расчёт: request_id, алгоритм, заказы, время решения.
    Секреты (callback и execution-token) в лог не попадают."""
    doc, hs = body(), headers()
    with caplog.at_level(logging.INFO, logger="app.api.assign"):
        response = client.post("/assign", json=doc, headers=hs)
    assert response.status_code == 200, response.text
    info = _info_text(caplog)
    assert f"request_id={doc['request_id']}" in info
    assert "algorithm=greedy" in info
    assert "orders=" in info
    assert "solve_time_ms=" in info
    assert "plan_version=42" in info
    assert CALLBACK_TOKEN not in caplog.text
    assert hs["X-Execution-Token"] not in caplog.text


def test_stored_plan_logs_info(fake_db, monkeypatch, replay_ok,
                               caplog: pytest.LogCaptureFixture) -> None:
    """Повтор того же request_id тоже оставляет строку INFO."""
    from app.db.reading import StoredPlan

    doc = body()
    monkeypatch.setattr(assign, "find_stored_plan", lambda conn, rid: (
        StoredPlan(plan_version=7,
                   metrics={"total_distance_m": 1, "violated_windows": 0,
                            "unassigned_count": 0, "solve_time_ms": 2},
                   routes_count=1, assignments_count=3, unassigned=[])
    ))
    with caplog.at_level(logging.INFO, logger="app.api.assign"):
        response = client.post("/assign", json=doc, headers=headers())
    assert response.status_code == 200, response.text
    assert f"request_id={doc['request_id']}" in _info_text(caplog)


def test_stored_plan_replay_mismatch_is_conflict(fake_db,
                                                 monkeypatch) -> None:
    """Тот же request_id с другим по смыслу телом — 409 с reason, плана нет.

    Само сравнение (P02) живёт в app.db.writing и покрыто db-тестами; здесь
    форма HTTP-ответа: код, cause-код и details.reason для Java.
    """
    from app.db.reading import StoredPlan

    monkeypatch.setattr(assign, "find_stored_plan", lambda conn, rid: (
        StoredPlan(plan_version=7,
                   metrics={"total_distance_m": 1, "violated_windows": 0,
                            "unassigned_count": 0, "solve_time_ms": 2},
                   routes_count=1, assignments_count=1, unassigned=[])
    ))
    def reject(conn: Any, request: Any) -> None:
        raise PlanWriteError(
            "CONFLICT", "запрос расходится с resolved.calculation команды",
            reason="request_mismatch",
        )

    monkeypatch.setattr(assign, "ensure_replay_matches_command", reject)
    response = client.post("/assign", json=body(), headers=headers())
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "CONFLICT"
    assert error["details"] == {"reason": "request_mismatch"}


# --- выбор матрицы: haversine (по умолчанию) или OSRM ----------------------


class FakeOsrm:
    """Замена OsrmClient: считает обращения и отвечает готовой таблицей."""

    def __init__(self, failing: bool = False) -> None:
        self.table_calls = 0
        self.route_calls: list[list[Any]] = []
        self.points_asked: list[Any] = []
        self._failing = failing

    def __enter__(self) -> "FakeOsrm":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def table(self, points: Any) -> Any:
        self.table_calls += 1
        self.points_asked = list(points)
        if self._failing:
            raise OsrmUnavailable("контейнер остановлен")
        return osrm_like_table(points)

    def route(self, points: Any) -> Any:
        self.route_calls.append(points)
        return [(p.lon, p.lat) for p in points]


@pytest.fixture()
def fake_osrm(monkeypatch: pytest.MonkeyPatch,
              ) -> dict[str, Any]:
    """Клиент OSRM подменён; registry["created"] — кого создавали и звали."""
    registry: dict[str, Any] = {"created": [], "failing": False}

    class _Client(FakeOsrm):
        @classmethod
        def from_env(cls) -> FakeOsrm:
            client = cls(failing=registry["failing"])
            registry["created"].append(client)
            return client

    monkeypatch.setenv("ROUTEROAD_OSRM_URL", "http://osrm.test:5000")
    monkeypatch.setattr(assign, "OsrmClient", _Client)  # type: ignore[arg-type]
    return registry


def test_matrix_is_haversine_by_default(
        fake_db: dict[str, Any], fake_osrm: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ROUTEROAD_MATRIX", raising=False)
    response = client.post("/assign", json=body(), headers=headers())
    assert response.status_code == 200, response.text
    assert fake_osrm["created"] == [], "без ROUTEROAD_MATRIX в OSRM не ходим"
    assert fake_db["lines"] == {}


def test_osrm_matrix_built_once_and_logged(
        fake_db: dict[str, Any], fake_osrm: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("ROUTEROAD_MATRIX", "osrm")
    with caplog.at_level(logging.INFO, logger="app.api.assign"):
        response = client.post("/assign", json=body(), headers=headers())
    assert response.status_code == 200, response.text

    created = fake_osrm["created"]
    assert len(created) == 1, "на расчёт — один клиент OSRM"
    # check_plan и validate_solution читают готовую матрицу, а не просят её заново.
    assert created[0].table_calls == 1, "таблица строится ровно один раз"
    assert len(created[0].points_asked) == 5, "офис и четыре заявки снимка"
    routes = fake_db["routes"]
    assert len(created[0].route_calls) == len(routes) > 0
    for route, points in zip(routes, created[0].route_calls, strict=True):
        assert [p.id for p in points] == [
            s.office_id or s.order_id for s in route.stops]
        assert fake_db["lines"][route.id] == [(p.lon, p.lat) for p in points]

    info = _info_text(caplog)
    assert "матрица osrm:" in info
    assert "точек=5" in info and "привязка_макс=" in info
    assert ">300м=" in info
    assert response.json()["metrics"]["total_distance_m"] > 0


def test_osrm_matrix_reaches_the_written_plan(
        fake_db: dict[str, Any], fake_osrm: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch) -> None:
    """План считается по OSRM-числам: метрики не равны плану по прямой."""
    monkeypatch.setenv("ROUTEROAD_MATRIX", "osrm")
    osrm_response = client.post("/assign", json=body(), headers=headers())
    assert osrm_response.status_code == 200, osrm_response.text
    osrm_distance = osrm_response.json()["metrics"]["total_distance_m"]

    monkeypatch.delenv("ROUTEROAD_MATRIX", raising=False)
    assign.state = assign.AssignState()
    haversine_response = client.post("/assign", json=body(), headers=headers())
    assert haversine_response.status_code == 200, haversine_response.text
    assert osrm_distance != haversine_response.json()["metrics"][
        "total_distance_m"]


def test_osrm_unavailable_is_503_and_plan_not_written(
        fake_db: dict[str, Any], fake_osrm: dict[str, Any],
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    fake_osrm["failing"] = True
    monkeypatch.setenv("ROUTEROAD_MATRIX", "osrm")
    with caplog.at_level(logging.INFO, logger="app.api.assign"):
        response = client.post("/assign", json=body(), headers=headers())
    assert_error(response, 503, "UNAVAILABLE")
    assert "OSRM" in response.json()["error"]["message"]
    assert "request" not in fake_db, "при отказе OSRM план в БД не уходит"
    assert "OSRM недоступен" in _info_text(caplog)


def test_route_failure_does_not_write_partial_plan(
        fake_db, fake_osrm, spy_callback, monkeypatch) -> None:
    def fail(self, points):
        raise OsrmUnavailable("NoRoute")

    spy = spy_callback()
    monkeypatch.setattr(FakeOsrm, "route", fail)
    monkeypatch.setenv("ROUTEROAD_MATRIX", "osrm")
    assert_error(client.post("/assign", json=body(), headers=headers()),
                 503, "UNAVAILABLE")
    assert "request" not in fake_db
    assert not spy.requests


def test_matrix_for_returns_osrm_matrix_without_network() -> None:
    """Матрица — OsrmMatrix, и после постройки запросов в OSRM больше нет."""
    problem = build_scenario().problem
    client = FakeOsrm()
    matrix = assign._matrix_for(problem, client)
    assert isinstance(matrix, OsrmMatrix)
    assert client.table_calls == 1
    # Солвер и валидатор обращаются к матрице многократно — сеть молчит.
    for order_a in problem.orders:
        for order_b in problem.orders:
            matrix.travel_time_s(order_a, order_b)
            matrix.distance_m(order_a, problem.offices[0])
    assert client.table_calls == 1

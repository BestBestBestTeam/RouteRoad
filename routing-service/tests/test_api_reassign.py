"""POST /reassign без БД: тело/заголовки, форма ответа, коды ошибок, callback.
Чтение и запись подменяются; перерасчёт, validate_solution и check_plan —
настоящие (день из tests.test_reassign_core)."""
from __future__ import annotations

import contextlib
import json
import logging
import threading
from datetime import date
from types import SimpleNamespace
from typing import Any, Iterator
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

import app.api.assign as assign
import app.api.reassign as reassign
from app.api.main import app
from app.callback import MODE_AFTER_RESPONSE, MODE_BEFORE_RESPONSE
from app.core.model import Algorithm, Order
from app.db.reading import (
    ScenarioContext, Snapshot, StoredPlan, StoredUnassigned,
)
from app.db.writing import PlanWriteError, PlanWriteResult, UnassignedItem
from app.osrm.client import OsrmUnavailable
from tests.test_api_assign import (
    CALLBACK_TOKEN, JavaSpy, callback_settings, headers,
)
from tests.test_reassign_core import Day, build_day

client = TestClient(app)

RESPONSE_KEYS = {
    "request_id", "plan_version", "changed_couriers",
    "assignments_written", "unassigned", "metrics",
}

# Середина дня из build_day: o1 закрыта, x1/x2 у C1, y1 у C2.
NOW = "2026-11-09T09:30:00+07:00"
PLAN_DATE = "2026-11-09"


def cancel_doc(day: Day, *orders: Order, **overrides: Any) -> dict[str, Any]:
    """Событие CLIENT_CANCELLED: заявка снята с маршрута представителя."""
    doc: dict[str, Any] = {
        "type": "CLIENT_CANCELLED",
        "courier_id": str(day.c1.id),
        "order_ids": [str(o.id) for o in (orders or (day.x1,))],
    }
    doc.update(overrides)
    return doc


def manual_doc(day: Day, order: Order, target: UUID,
               **overrides: Any) -> dict[str, Any]:
    """Событие MANUAL_REASSIGN: заявку везёт другой представитель."""
    doc: dict[str, Any] = {
        "type": "MANUAL_REASSIGN",
        "order_ids": [str(order.id)],
        "target_courier_id": str(target),
    }
    doc.update(overrides)
    return doc


def body(event: dict[str, Any], now: str = NOW,
         **overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "request_id": str(uuid4()),
        "now": now,
        "algorithm": "greedy",
        "event": event,
    }
    doc.update(overrides)
    return doc


# lifespan в тестах не запускается: дефолт в app.state кладём заранее, чтобы
# monkeypatch(..., raising=False) на teardown восстановил значение.
app.state.callback = callback_settings()[0]


class _FakePool:
    """Эндпоинт пул только одалживает под короткие чтения/запись."""

    @staticmethod
    @contextlib.contextmanager
    def connection() -> Iterator[object]:
        yield object()


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reassign, "state", assign.AssignState())
    monkeypatch.setattr(app.state, "db_pool", _FakePool(), raising=False)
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
def day() -> Day:
    return build_day()


@pytest.fixture()
def fake_db(monkeypatch: pytest.MonkeyPatch, day: Day) -> dict[str, Any]:
    """Снимок дня и запись — подменены; перерасчёт и проверки реальные."""
    captured: dict[str, Any] = {}

    def fake_active(conn: Any, service_date: Any) -> list[Any]:
        captured["active_date"] = service_date
        return [day.active1, day.active2]

    def fake_ctx(conn: Any) -> ScenarioContext:
        return ScenarioContext(
            scenario_id=uuid4(), service_date=date.fromisoformat(PLAN_DATE),
            speed_kmh=40.0)

    def fake_load(conn: Any, scope_date: Any, now: Any, algorithm: Any,
                  speed_kmh: Any, **kwargs: Any) -> Snapshot:
        captured["algorithm"] = algorithm
        captured["speed_kmh"] = speed_kmh
        captured["allowed_statuses"] = kwargs.get("allowed_statuses")
        captured["active_routes"] = kwargs.get("active_routes")
        problem = day.problem.model_copy(
            update={"now": now, "algorithm": Algorithm(algorithm)})
        return Snapshot(
            scenario_id=uuid4(),
            problem=problem,
            order_versions={o.id: o.version for o in problem.orders},
            order_statuses=day.statuses,
            active_routes=[day.active1, day.active2],
        )

    def fake_write(pool: Any, request: Any, req_headers: Any,
                   snapshot: Any, solution: Any,
                   lock_timeout: str = "5s", *,
                   road_coordinates: Any = None) -> PlanWriteResult:
        captured["request"] = request
        captured["headers"] = req_headers
        captured["road_coordinates"] = road_coordinates
        return PlanWriteResult(
            plan_version="42",
            routes_written=len(solution.routes),
            assignments_written=len(solution.assignments),
            unassigned=[
                UnassignedItem(a.order_id, a.reason_code.value, a.reason_text)
                for a in solution.unassigned
            ],
            metrics=solution.metrics.model_dump(),
            changed_couriers=[r.courier_id for r in solution.routes],
        )

    monkeypatch.setattr(reassign, "load_scenario_context", fake_ctx)
    monkeypatch.setattr(reassign, "load_active_plan", fake_active)
    monkeypatch.setattr(reassign, "load_snapshot", fake_load)
    monkeypatch.setattr(reassign, "find_stored_plan",
                        lambda conn, request_id: None)
    monkeypatch.setattr(reassign, "ensure_replay_matches_command",
                        lambda conn, request: None)
    monkeypatch.setattr(reassign, "write_plan", fake_write)
    # Матрица дня та же, что у солвера и валидатора в тестах core.
    monkeypatch.setattr(reassign, "_matrix_for",
                        lambda problem, client=None: day.matrix)
    captured["day"] = day
    return captured


def assert_error(response: Any, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status, response.text
    error = response.json()["error"]
    assert set(error) == {"code", "message", "details"}
    assert error["code"] == code
    return error


def _no_write(monkeypatch: pytest.MonkeyPatch) -> None:
    def explode(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("при отказе БД не пишут")

    monkeypatch.setattr(reassign, "write_plan", explode)


# --- успешный ответ ----------------------------------------------------------

def test_reassign_ok_and_exact_response(fake_db) -> None:
    day = fake_db["day"]
    response = client.post("/reassign", json=body(cancel_doc(day)),
                           headers=headers())
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == RESPONSE_KEYS
    assert data["plan_version"] == "42"
    assert isinstance(data["plan_version"], str)
    assert data["changed_couriers"] == [str(day.c1.id)]
    assert set(data["metrics"]) == {
        "total_distance_m", "violated_windows", "unassigned_count",
        "solve_time_ms",
    }
    for item in data["unassigned"]:
        assert set(item) == {"order_id", "reason_code", "reason_text"}


def test_request_to_write_plan_reassign_flavoured(fake_db) -> None:
    """PlanRequest прогона: REASSIGN, тип команды — тип события, SYSTEM."""
    day = fake_db["day"]
    doc = body(cancel_doc(day))
    assert client.post("/reassign", json=doc,
                       headers=headers()).status_code == 200
    request = fake_db["request"]
    assert request.run_type == "REASSIGN"
    assert request.command_type == "CLIENT_CANCELLED"
    assert request.decided_by == "SYSTEM"
    assert request.event is not None
    assert request.event.type.value == "CLIENT_CANCELLED"
    assert request.event.order_ids == [day.x1.id]
    assert request.request_id.hex == doc["request_id"].replace("-", "")
    assert fake_db["active_date"].isoformat() == PLAN_DATE
    assert fake_db["active_routes"] == [day.active1, day.active2]


def test_manual_reassign_decided_by_dispatcher(fake_db) -> None:
    day = fake_db["day"]
    doc = body(manual_doc(day, day.y1, day.c1.id))
    response = client.post("/reassign", json=doc, headers=headers())
    assert response.status_code == 200, response.text
    assert set(response.json()["changed_couriers"]) == {str(day.c1.id),
                                                        str(day.c2.id)}
    request = fake_db["request"]
    assert request.decided_by == "DISPATCHER"
    assert request.event is not None
    assert request.event.target_courier_id == day.c1.id


def test_ortools_request_accepted_but_greedy_logged(
        fake_db, caplog: pytest.LogCaptureFixture) -> None:
    """Запрос с ortools принимается: метка алгоритма — из запроса, перерасчёт
    жадной вставкой; секреты в лог не попадают."""
    day = fake_db["day"]
    sent = headers()
    with caplog.at_level(logging.INFO):
        response = client.post("/reassign",
                               json=body(cancel_doc(day), algorithm="ortools"),
                               headers=sent)
    assert response.status_code == 200, response.text
    assert fake_db["request"].algorithm == "ortools"
    assert fake_db["algorithm"] == "ortools"  # метка задачи — алгоритм запроса
    text = "\n".join(r.getMessage() for r in caplog.records
                     if r.levelno >= logging.INFO)
    assert "перерасчёт считается жадной вставкой" in text
    assert sent["X-Execution-Token"] not in text
    assert "c" * 32 not in text


def test_changed_couriers_from_stored_plan_pass_through(
        fake_db, monkeypatch) -> None:
    """changed_couriers ответа — то, что вернула запись плана."""
    day = fake_db["day"]
    monkeypatch.setattr(
        reassign, "write_plan",
        lambda *a, **k: PlanWriteResult(
            plan_version="43", routes_written=1, assignments_written=2,
            unassigned=[], metrics=_metrics(), changed_couriers=[day.c2.id]))
    response = client.post("/reassign", json=body(cancel_doc(day)),
                           headers=headers())
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["plan_version"] == "43"
    # Прежний исполнитель (courier_id события) входит в changed_couriers
    # всегда, поэтому ответ объединяет его с тем, что вернула запись.
    assert sorted(data["changed_couriers"]) == sorted(
        [str(day.c1.id), str(day.c2.id)])
    assert data["assignments_written"] == 2


def _metrics() -> dict[str, int]:
    return {"total_distance_m": 1000, "violated_windows": 0,
            "unassigned_count": 0, "solve_time_ms": 5}


# --- заголовки и тело --------------------------------------------------------

@pytest.mark.parametrize("missing", ["scenario", "token", "both"])
def test_headers_required(fake_db, missing: str) -> None:
    day = fake_db["day"]
    sent = headers()
    if missing in ("scenario", "both"):
        sent.pop("X-Scenario-ID")
    if missing in ("token", "both"):
        sent.pop("X-Execution-Token")
    assert_error(client.post("/reassign", json=body(cancel_doc(day)),
                             headers=sent), 400, "VALIDATION_ERROR")


def test_headers_must_be_uuid(fake_db) -> None:
    day = fake_db["day"]
    sent = headers()
    sent["X-Scenario-ID"] = "ne-uuid"
    assert_error(client.post("/reassign", json=body(cancel_doc(day)),
                             headers=sent), 400, "VALIDATION_ERROR")


@pytest.mark.parametrize("mutation", [
    {"extra_field": True},
    {"algorithm": "simulated_annealing"},
    {"algorithm": "GREEDY"},
    {"now": "2026-11-09T09:30:00"},
    {"request_id": "ne-uuid"},
    {"scope": {"date": PLAN_DATE, "courier_id": "x"}},
    {"config": {"speed_kmh": 0.0, "window_mode": "soft"}},
    {"config": {"speed_kmh": 40.0, "window_mode": "hard"}},
    {"event": None},
])
def test_bad_bodies_rejected(fake_db, mutation: dict[str, Any]) -> None:
    day = fake_db["day"]
    doc = body(cancel_doc(day))
    doc.update(mutation)
    assert_error(client.post("/reassign", json=doc, headers=headers()),
                 400, "VALIDATION_ERROR")


@pytest.mark.parametrize("event_mutation", [
    {"courier_id": None},
    {"order_ids": []},
    {"target_courier_id": "00000000-0000-0000-0000-000000000000"},
    {"delay_s": 600},
    {"by_timeout": True},
    {"order_ids": ["ne-uuid"]},
    {"extra": 1},
    {"type": "UNKNOWN_EVENT"},
])
def test_bad_event_rejected(fake_db, monkeypatch: pytest.MonkeyPatch,
                            event_mutation: dict[str, Any]) -> None:
    """Лишние поля события и поля не того типа — 400 (extra="forbid")."""
    day = fake_db["day"]
    _no_write(monkeypatch)
    doc = body(cancel_doc(day, **event_mutation))
    assert_error(client.post("/reassign", json=doc, headers=headers()),
                 400, "VALIDATION_ERROR")


@pytest.mark.parametrize("event_mutation", [
    {"target_courier_id": None},
    {"target_courier_id": "ne-uuid"},
    {"order_ids": []},
    {"order_ids": [str("00000000-0000-0000-0000-000000000000"),
                   str("00000000-0000-0000-0000-000000000001")]},
    {"delay_s": 60},
])
def test_bad_manual_event_rejected(fake_db,
                                   event_mutation: dict[str, Any]) -> None:
    day = fake_db["day"]
    doc = body(manual_doc(day, day.y1, day.c1.id, **event_mutation))
    assert_error(client.post("/reassign", json=doc, headers=headers()),
                 400, "VALIDATION_ERROR")


# --- невозможное и неподдерживаемое -----------------------------------------

def test_infeasible_is_422_and_writes_nothing(
        fake_db, monkeypatch: pytest.MonkeyPatch) -> None:
    """Закрытую встречу перераспределить нельзя: 422 INFEASIBLE, БД цела."""
    day = fake_db["day"]
    _no_write(monkeypatch)
    error = assert_error(
        client.post("/reassign",
                    json=body(manual_doc(day, day.o1, day.c2.id)),
                    headers=headers()),
        422, "INFEASIBLE")
    assert error["message"].strip()


def test_cancelled_order_of_another_route_is_infeasible(
        fake_db, monkeypatch: pytest.MonkeyPatch) -> None:
    """Отмена заявки, которой нет у этого представителя, — тоже 422."""
    day = fake_db["day"]
    _no_write(monkeypatch)
    assert_error(
        client.post("/reassign", json=body(cancel_doc(day, day.y1)),
                    headers=headers()), 422, "INFEASIBLE")


def test_manual_event_courier_must_own_the_order(
        fake_db, monkeypatch: pytest.MonkeyPatch) -> None:
    """courier_id события не совпал с владельцем заявки — 422, не 400."""
    day = fake_db["day"]
    _no_write(monkeypatch)
    error = assert_error(
        client.post("/reassign",
                    json=body(manual_doc(day, day.y1, day.c1.id,
                                         courier_id=str(day.c1.id))),
                    headers=headers()),
        422, "INFEASIBLE")
    assert "другому представителю" in error["message"]


# --- события этапа B: считаются, а не 501 -----------------------------------

def order_refused_doc(day: Day, order: Order,
                      courier: UUID | None = None,
                      **overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "type": "ORDER_REFUSED", "courier_id": str(courier or day.c1.id),
        "order_ids": [str(order.id)],
    }
    doc.update(overrides)
    return doc


def courier_refused_doc(day: Day, courier: UUID | None = None,
                        **overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {"type": "COURIER_REFUSED",
                           "courier_id": str(courier or day.c1.id)}
    doc.update(overrides)
    return doc


def auto_doc(day: Day, order: Order, courier: UUID | None = None,
             by_timeout: bool = True, **overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {
        "type": "AUTO_REASSIGN_REQUEST", "courier_id": str(courier or day.c1.id),
        "order_ids": [str(order.id)], "by_timeout": by_timeout,
    }
    doc.update(overrides)
    return doc


def delay_doc(day: Day, delay_s: int = 1800,
              courier: UUID | None = None, **overrides: Any) -> dict[str, Any]:
    doc: dict[str, Any] = {"type": "COURIER_DELAYED",
                           "courier_id": str(courier or day.c1.id),
                           "delay_s": delay_s}
    doc.update(overrides)
    return doc


STAGE_B_DOCS = {
    "order_refused": lambda d: order_refused_doc(d, d.x1),
    "courier_refused": lambda d: courier_refused_doc(d),
    "auto_after_timeout": lambda d: auto_doc(d, d.x1),
    "courier_delayed": lambda d: delay_doc(d),
}


@pytest.mark.parametrize("kind", list(STAGE_B_DOCS))
def test_stage_b_event_types_are_served(fake_db, kind: str) -> None:
    """Все шесть типов контракта считаются: ни одного 501."""
    day = fake_db["day"]
    response = client.post("/reassign", json=body(STAGE_B_DOCS[kind](day)),
                           headers=headers())
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == RESPONSE_KEYS
    assert int(data["assignments_written"]) >= 1
    assert str(day.c1.id) in data["changed_couriers"]


def test_changed_couriers_include_refused_courier_without_route(
        fake_db) -> None:
    """Отказавшемуся без посещённых встреч маршрут не пишем — в ответе он есть."""
    day = fake_db["day"]
    response = client.post(
        "/reassign", json=body(courier_refused_doc(day, day.c2.id)),
        headers=headers())
    assert response.status_code == 200, response.text
    assert str(day.c2.id) in response.json()["changed_couriers"]


def test_stored_plan_changed_couriers_include_refused_courier(
        fake_db, monkeypatch: pytest.MonkeyPatch) -> None:
    """Повтор request_id отвечает тем же набором changed_couriers."""
    day = fake_db["day"]
    monkeypatch.setattr(reassign, "find_stored_plan", lambda conn, rid: (
        StoredPlan(plan_version=7, metrics=_metrics(), routes_count=1,
                   assignments_count=1, changed_couriers=[day.c1.id],
                   unassigned=[])
    ))
    response = client.post(
        "/reassign", json=body(courier_refused_doc(day, day.c2.id)),
        headers=headers())
    assert response.status_code == 200, response.text
    assert sorted(response.json()["changed_couriers"]) == sorted(
        [str(day.c1.id), str(day.c2.id)])


def test_courier_refused_without_courier_id_is_400(
        fake_db, monkeypatch: pytest.MonkeyPatch) -> None:
    day = fake_db["day"]
    _no_write(monkeypatch)
    assert_error(client.post("/reassign",
                             json=body({"type": "COURIER_REFUSED"}),
                             headers=headers()), 400, "VALIDATION_ERROR")
    assert day.c1.id  # событие без представителя даже до снимка не доходит


def test_courier_delayed_without_delay_is_400(
        fake_db, monkeypatch: pytest.MonkeyPatch) -> None:
    """delay_s обязателен: без него задержку считать не от чего."""
    day = fake_db["day"]
    _no_write(monkeypatch)
    assert_error(client.post(
        "/reassign",
        json=body({"type": "COURIER_DELAYED", "courier_id": str(day.c1.id)}),
        headers=headers()), 400, "VALIDATION_ERROR")


@pytest.mark.parametrize("mutation", [
    {},                       # ORDER_REFUSED без заявок
    {"order_ids": []},
])
def test_stage_b_order_events_require_orders(
        fake_db, monkeypatch: pytest.MonkeyPatch,
        mutation: dict[str, Any]) -> None:
    """Отказ от заявки и автоперенос без order_ids — 400 (пустой список тоже)."""
    day = fake_db["day"]
    _no_write(monkeypatch)
    doc: dict[str, Any] = {"type": "ORDER_REFUSED",
                           "courier_id": str(day.c1.id)}
    doc.update(mutation)
    assert_error(client.post("/reassign", json=body(doc), headers=headers()),
                 400, "VALIDATION_ERROR")


STAGE_B_INFEASIBLE = {
    "order_refused_of_another_courier": lambda d: order_refused_doc(
        d, d.y1, courier=d.c1.id),
    "auto_of_another_courier": lambda d: auto_doc(d, d.y1, courier=d.c1.id),
    "courier_refused_named_foreign_order": lambda d: courier_refused_doc(
        d, order_ids=[str(d.y1.id)]),
    "delay_beyond_shift": lambda d: delay_doc(d, delay_s=32400),
}


@pytest.mark.parametrize("kind", list(STAGE_B_INFEASIBLE))
def test_stage_b_infeasible_is_422_without_write(
        fake_db, monkeypatch: pytest.MonkeyPatch, kind: str) -> None:
    """Невыполнимое событие этапа Б — 422 INFEASIBLE, БД не тронута."""
    day = fake_db["day"]
    _no_write(monkeypatch)
    error = assert_error(
        client.post("/reassign", json=body(STAGE_B_INFEASIBLE[kind](day)),
                    headers=headers()),
        422, "INFEASIBLE")
    assert error["message"].strip()


# --- ошибки проверки плана и расчёта ----------------------------------------

def test_validator_violation_is_500(fake_db,
                                    monkeypatch: pytest.MonkeyPatch) -> None:
    day = fake_db["day"]
    _no_write(monkeypatch)
    monkeypatch.setattr(
        reassign, "validate_solution",
        lambda *a, **k: [SimpleNamespace(code="STOP_SEQUENCE", message="x")])
    assert_error(client.post("/reassign", json=body(cancel_doc(day)),
                             headers=headers()), 500, "INTERNAL_ERROR")


def test_plan_check_violation_is_500(fake_db,
                                     monkeypatch: pytest.MonkeyPatch) -> None:
    from app.db.plan_check import PlanCheckError
    day = fake_db["day"]
    _no_write(monkeypatch)

    def refuse(*args: Any, **kwargs: Any) -> None:
        raise PlanCheckError("REASSIGN_COURIERS", "маршрут не затронутого")

    monkeypatch.setattr(reassign, "check_plan", refuse)
    assert_error(client.post("/reassign", json=body(cancel_doc(day)),
                             headers=headers()), 500, "INTERNAL_ERROR")


def test_osrm_unavailable_is_503(fake_db,
                                 monkeypatch: pytest.MonkeyPatch) -> None:
    day = fake_db["day"]
    _no_write(monkeypatch)

    def down(problem: Any, client: Any = None) -> Any:
        raise OsrmUnavailable("osrm molchit")

    monkeypatch.setattr(reassign, "_matrix_for", down)
    assert_error(client.post("/reassign", json=body(cancel_doc(day)),
                             headers=headers()), 503, "UNAVAILABLE")


def test_snapshot_error_maps_to_conflict(fake_db,
                                         monkeypatch: pytest.MonkeyPatch) -> None:
    from app.db.reading import SnapshotError
    day = fake_db["day"]
    _no_write(monkeypatch)

    def stale(*args: Any, **kwargs: Any) -> Any:
        raise SnapshotError("STALE", "заявки изменились")

    monkeypatch.setattr(reassign, "load_snapshot", stale)
    response = client.post("/reassign", json=body(cancel_doc(day)),
                           headers=headers())
    assert_error(response, 409, "CONFLICT")
    assert response.json()["error"]["details"] == {"stale": True}


def test_write_conflict_is_409_with_reason(fake_db,
                                           monkeypatch: pytest.MonkeyPatch) -> None:
    day = fake_db["day"]

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise PlanWriteError("CONFLICT", "план уже записан",
                             reason="request_mismatch")

    monkeypatch.setattr(reassign, "write_plan", refuse)
    response = client.post("/reassign", json=body(cancel_doc(day)),
                           headers=headers())
    assert_error(response, 409, "CONFLICT")
    assert response.json()["error"]["details"] == {"reason": "request_mismatch"}


# --- конфигурация и параллельность ------------------------------------------

def test_no_db_pool_gives_503(day: Day) -> None:
    # Присваивание, не monkeypatch: fresh_state уже регистрирует db_pool,
    # а два отката одного атрибута starlette переживает только с одним.
    app.state.db_pool = None
    assert_error(client.post("/reassign", json=body(cancel_doc(day)),
                             headers=headers()), 503, "UNAVAILABLE")


def test_no_callback_gives_503(monkeypatch, fake_db) -> None:
    from app.callback import CallbackSettings
    day = fake_db["day"]
    monkeypatch.setattr(
        app.state, "callback",
        CallbackSettings(java_url="http://java.test:8080", token="korotkiy"),
        raising=False,
    )
    response = client.post("/reassign", json=body(cancel_doc(day)),
                           headers=headers())
    assert_error(response, 503, "UNAVAILABLE")
    assert "ROUTEROAD_PLANNING_CALLBACK_TOKEN" in (
        response.json()["error"]["message"])
    assert client.get("/health").status_code == 200


def _blocked_active(monkeypatch: pytest.MonkeyPatch, day: Day,
                    entered: threading.Event,
                    release: threading.Event) -> None:
    def blocked(*args: Any, **kwargs: Any) -> list[Any]:
        entered.set()
        assert release.wait(30), "расчёт не отпустили"
        return [day.active1, day.active2]

    monkeypatch.setattr(reassign, "load_active_plan", blocked)


def test_inflight_same_request_id_gets_503(
        monkeypatch: pytest.MonkeyPatch, fake_db) -> None:
    day = fake_db["day"]
    entered, release = threading.Event(), threading.Event()
    _blocked_active(monkeypatch, day, entered, release)
    doc = body(cancel_doc(day))
    first: list[Any] = []

    def post() -> None:
        first.append(TestClient(app).post("/reassign", json=doc,
                                          headers=headers()))

    thread = threading.Thread(target=post)
    thread.start()
    assert entered.wait(10)
    try:
        second = TestClient(app).post("/reassign", json=doc, headers=headers())
        assert second.status_code == 503
        assert second.json()["error"]["code"] == "UNAVAILABLE"
    finally:
        release.set()
        thread.join(30)
    assert first[0].status_code == 200


# --- повтор request_id и callback -------------------------------------------

def test_stored_plan_short_circuits(fake_db, monkeypatch) -> None:
    """Записанный план возвращается без расчёта (find_stored_plan -> hit)."""
    day = fake_db["day"]
    monkeypatch.setattr(reassign, "find_stored_plan", lambda conn, rid: (
        StoredPlan(plan_version=7, metrics=_metrics(), routes_count=1,
                   assignments_count=2, changed_couriers=[day.c1.id],
                   unassigned=[StoredUnassigned(day.x1.id, "NO_CAPACITY",
                                                "нет мест")])
    ))

    def explode(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("расчёт для сохранённого плана не нужен")

    monkeypatch.setattr(reassign, "load_snapshot", explode)
    response = client.post("/reassign", json=body(cancel_doc(day)),
                           headers=headers())
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == RESPONSE_KEYS
    assert data["plan_version"] == "7"
    assert data["changed_couriers"] == [str(day.c1.id)]
    assert data["unassigned"][0]["reason_code"] == "NO_CAPACITY"


def test_stored_plan_resends_callback(fake_db, monkeypatch,
                                      spy_callback) -> None:
    """Повтор request_id снова зовёт Java — apply идемпотентен."""
    day = fake_db["day"]
    monkeypatch.setattr(reassign, "find_stored_plan", lambda conn, rid: (
        StoredPlan(plan_version=7, metrics=_metrics(), routes_count=1,
                   assignments_count=2, changed_couriers=[day.c1.id],
                   unassigned=[])
    ))
    monkeypatch.setattr(reassign, "write_plan", lambda *a, **k: (
        pytest.fail("для сохранённого плана запись не нужна")))
    spy = spy_callback()
    response = client.post("/reassign", json=body(cancel_doc(day)),
                           headers=headers())
    assert response.status_code == 200, response.text
    assert len(spy.requests) == 1
    assert json.loads(spy.requests[0].content) == {"plan_version": "7"}


def test_stored_plan_replay_mismatch_is_conflict(fake_db,
                                                 monkeypatch) -> None:
    """Тот же request_id с другим событием — не повтор: 409 request_mismatch."""
    day = fake_db["day"]
    monkeypatch.setattr(reassign, "find_stored_plan", lambda conn, rid: (
        StoredPlan(plan_version=7, metrics=_metrics(), routes_count=1,
                   assignments_count=1, unassigned=[])
    ))

    def refuse(conn: Any, request: Any) -> None:
        raise PlanWriteError("CONFLICT", "событие другое",
                             reason="request_mismatch")

    monkeypatch.setattr(reassign, "ensure_replay_matches_command", refuse)
    response = client.post("/reassign", json=body(cancel_doc(day)),
                           headers=headers())
    assert_error(response, 409, "CONFLICT")
    assert response.json()["error"]["details"] == {"reason": "request_mismatch"}


def test_callback_contract_through_endpoint(spy_callback, fake_db) -> None:
    day = fake_db["day"]
    spy = spy_callback()
    sent = headers()
    response = client.post("/reassign", json=body(cancel_doc(day)),
                           headers=sent)
    assert response.status_code == 200, response.text
    assert len(spy.requests) == 1
    request = spy.requests[0]
    assert request.method == "POST"
    assert request.url.path == "/plans/ready"
    assert request.headers["Authorization"] == f"Bearer {CALLBACK_TOKEN}"
    assert request.headers["X-Scenario-ID"] == sent["X-Scenario-ID"]
    assert request.headers["X-Execution-Token"] == sent["X-Execution-Token"]
    assert json.loads(request.content) == {"plan_version": "42"}


def test_callback_before_response_through_endpoint(spy_callback,
                                                   fake_db) -> None:
    day = fake_db["day"]
    spy = spy_callback(mode=MODE_BEFORE_RESPONSE)
    response = client.post("/reassign", json=body(cancel_doc(day)),
                           headers=headers())
    assert response.status_code == 200, response.text
    assert len(spy.requests) == 1


def test_no_callback_when_write_fails(spy_callback, fake_db,
                                      monkeypatch) -> None:
    day = fake_db["day"]

    def refuse(*args: Any, **kwargs: Any) -> Any:
        raise PlanWriteError("CONFLICT", "версия уже занята")

    monkeypatch.setattr(reassign, "write_plan", refuse)
    spy = spy_callback()
    assert_error(client.post("/reassign", json=body(cancel_doc(day)),
                             headers=headers()), 409, "CONFLICT")
    assert spy.requests == []


def test_reassign_unaffected_when_java_down(spy_callback, fake_db) -> None:
    """Java молчит сетью: /reassign всё равно 200, попытки исчерпаны."""
    day = fake_db["day"]
    import httpx
    spy = spy_callback([httpx.ConnectError("java ne otvechaet")])
    response = client.post("/reassign", json=body(cancel_doc(day)),
                           headers=headers())
    assert response.status_code == 200, response.text
    assert response.json()["plan_version"] == "42"
    assert len(spy.requests) == 3

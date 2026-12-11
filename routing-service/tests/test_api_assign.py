"""POST /assign без БД: валидация тела/заголовков, in-flight 503, форма
ответа. Чтение/запись подменяются, солвер и проверки — настоящие."""
from __future__ import annotations

import contextlib
import threading
from datetime import timezone
from typing import Any, Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

import app.api.assign as assign
from app.api.main import app
from app.db.reading import Snapshot
from app.db.writing import PlanWriteResult, UnassignedItem
from tests.factories import build_scenario

client = TestClient(app)

RESPONSE_KEYS = {
    "request_id", "plan_version", "routes_written",
    "assignments_written", "unassigned", "metrics",
}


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


class _FakePool:
    """Эндпоинт пул только одалживает под короткие чтения/запись."""

    @staticmethod
    @contextlib.contextmanager
    def connection() -> Iterator[object]:
        yield object()


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(assign, "state", assign.AssignState())
    monkeypatch.setattr(app.state, "db_pool", _FakePool(), raising=False)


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
                   lock_timeout: str = "5s") -> PlanWriteResult:
        captured["request"] = request
        captured["headers"] = req_headers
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


def test_stored_plan_short_circuits(fake_db, monkeypatch) -> None:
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
    response = client.post("/assign", json=body(), headers=headers())
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == RESPONSE_KEYS
    assert data["plan_version"] == "7"
    assert data["unassigned"][0]["reason_code"] == "NO_CAPACITY"

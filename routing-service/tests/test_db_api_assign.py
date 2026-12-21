"""POST /assign на настоящем PostgreSQL (маркер db): успешный расчёт,
идемпотентность по request_id, обе формы now, чужой сценарий -> stale, откат на
greedy с фактическим algorithm=GREEDY, когда OR-Tools не вернул решение."""
from __future__ import annotations

import json
import logging
import re
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

import app.api.assign as assign
from app.api.main import app
from app.callback import CallbackSettings
from app.core.model import Algorithm, Solution
from app.generator.dto import scenario_to_problem  # noqa: F401 (control)
from tests.db_pg import (
    NOW, business_event, future_lease, insert_command, load_scenario,
    make_db, pg_server, pool_for, scenario,
)

pytestmark = pytest.mark.db

client = TestClient(app)

# lifespan в тестах не запускается: дефолт кладём заранее, чтобы teardown
# monkeypatch восстанавливал значение вместо удаления атрибута.
app.state.callback = CallbackSettings(
    java_url="http://java.test:8080", token="c" * 32,
    transport=httpx.MockTransport(lambda request: httpx.Response(204)),
)


def _payload(request_id, date_str: str = "2026-11-09",
             now: str = "2026-11-09T08:00:00+07:00",
             algorithm: str = "greedy") -> dict[str, Any]:
    return {
        "request_id": str(request_id),
        "now": now,
        "algorithm": algorithm,
        "scope": {"date": date_str},
        "config": {"speed_kmh": 30.0, "window_mode": "soft"},
    }


@pytest.fixture(autouse=True)
def fresh_state(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(assign, "state", assign.AssignState())
    # callback всегда 204 (иначе /assign отвечал бы 503 про секрет).
    # Значение кладём напрямую: lifespan чужих тестов затирает app.state,
    # а monkeypatch на один ключ дважды pytest не переживает.
    app.state.callback = CallbackSettings(
        java_url="http://java.test:8080", token="c" * 32,
        transport=httpx.MockTransport(lambda request: httpx.Response(204)),
    )
    monkeypatch.setattr(assign, "callback_sleep", lambda seconds: None)


@pytest.fixture()
def java_calls(monkeypatch: pytest.MonkeyPatch) -> list[httpx.Request]:
    """Запросы callback на «Java» (204) — чтобы считать повторы доставки."""
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(204)

    monkeypatch.setattr(
        app.state, "callback",
        CallbackSettings(java_url="http://java.test:8080", token="c" * 32,
                         transport=httpx.MockTransport(handler)),
        raising=False,
    )
    return requests


def _seed(make_db, scenario_id, algorithm: str = "greedy"):
    sc = scenario()
    conn = make_db()
    load_scenario(conn, sc, scenario_id)
    request_id, token = uuid4(), uuid4()
    insert_command(
        conn, scenario_id=scenario_id, request_id=request_id, token=token,
        lease_until=future_lease(), algorithm=algorithm,
        order_versions={o.id: int(o.version) for o in sc.orders},
    )
    return conn, sc, request_id, token


class _NeverSolves:
    """Подмена OrToolsSolver: решение не найдено вовсе (last_run_failed).

    Так ведёт себя OR-Tools, когда локальный поиск не уложился в лимит: вместо
    оптимального плана — пустой маршрутный лист. Строит то же по форме решение
    без единого назначения; /assign обязан этого даже не заметить в ответе.
    """

    def __init__(self, *, time_limit_s: int) -> None:
        self.time_limit_s = time_limit_s
        self.last_run_failed = False

    def solve(self, problem: Any, matrix: Any) -> Solution:
        self.last_run_failed = True
        return Solution(algorithm=Algorithm.ORTOOLS, routes=[],
                        assignments=[])


def test_assign_ok_then_repeat_same_plan(make_db, pg_server, fresh_state,
                                         java_calls) -> None:
    scenario_id = uuid4()
    conn, sc, request_id, token = _seed(make_db, scenario_id)
    hdr = {"X-Scenario-ID": str(scenario_id), "X-Execution-Token": str(token)}

    with pool_for(pg_server, conn) as pool:
        app.state.db_pool = pool
        first = client.post("/assign", json=_payload(request_id),
                            headers=hdr)
        assert first.status_code == 200, first.text
        data = first.json()
        assert set(data) == {
            "request_id", "plan_version", "routes_written",
            "assignments_written", "unassigned", "metrics",
        }
        assert data["request_id"] == str(request_id)
        assert re.fullmatch(r"[1-9][0-9]*", data["plan_version"])
        assert data["assignments_written"] == len(sc.orders)

        second = client.post("/assign", json=_payload(request_id),
                             headers=hdr)
        assert second.status_code == 200, second.text
        assert second.json()["plan_version"] == data["plan_version"]

    assert conn.execute(
        "select count(*) from planning_run").fetchone()[0] == 1
    # Java уведомляется и на первую запись, и на повтор (apply идемпотентен)
    assert [json.loads(r.content) for r in java_calls] == [
        {"plan_version": data["plan_version"]},
        {"plan_version": data["plan_version"]},
    ]
    assert java_calls[0].headers["X-Scenario-ID"] == str(scenario_id)


def test_assign_accepts_z_and_offset_now(make_db, pg_server,
                                         fresh_state) -> None:
    for now_form in ("2026-11-09T01:00:00Z", "2026-11-09T08:00:00+07:00"):
        scenario_id = uuid4()
        conn, sc, request_id, token = _seed(make_db, scenario_id)
        hdr = {"X-Scenario-ID": str(scenario_id),
               "X-Execution-Token": str(token)}
        with pool_for(pg_server, conn) as pool:
            app.state.db_pool = pool
            response = client.post(
                "/assign", json=_payload(request_id, now=now_form),
                headers=hdr)
        assert response.status_code == 200, (now_form, response.text)


def test_assign_foreign_scenario_id_is_stale(make_db, pg_server,
                                             fresh_state) -> None:
    scenario_id = uuid4()
    conn, sc, request_id, token = _seed(make_db, scenario_id)
    # Заголовок про другой сценарий — поколение не совпадает со снимком.
    hdr = {"X-Scenario-ID": str(uuid4()), "X-Execution-Token": str(token)}

    with pool_for(pg_server, conn) as pool:
        app.state.db_pool = pool
        response = client.post("/assign", json=_payload(request_id),
                               headers=hdr)
    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "CONFLICT"
    assert error["details"] == {"stale": True}
    assert conn.execute(
        "select count(*) from planning_run").fetchone()[0] == 0


def test_assign_after_new_refusal_is_conflict(make_db, pg_server,
                                              fresh_state) -> None:
    scenario_id = uuid4()
    conn, sc, request_id, token = _seed(make_db, scenario_id)
    hdr = {"X-Scenario-ID": str(scenario_id), "X-Execution-Token": str(token)}
    # Снимок возьмём, а отказ появится перед записью — подменюм load_snapshot
    # точечно: сначала честный снимок, затем впишем отказ.
    real_load = assign.load_snapshot

    def load_then_refuse(*args: Any, **kwargs: Any):
        snapshot = real_load(*args, **kwargs)
        business_event(conn, "COURIER_REFUSED", sc.date,
                       courier_id=sc.couriers[0].id)
        return snapshot

    assign.load_snapshot = load_then_refuse  # type: ignore[method-assign]
    try:
        with pool_for(pg_server, conn) as pool:
            app.state.db_pool = pool
            response = client.post("/assign", json=_payload(request_id),
                                   headers=hdr)
    finally:
        assign.load_snapshot = real_load  # type: ignore[method-assign]
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "CONFLICT"
    assert conn.execute(
        "select count(*) from planning_run").fetchone()[0] == 0


def test_assign_ortools_without_solution_writes_greedy(
    make_db, pg_server, fresh_state, monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OR-Tools без решения: ответ 200, в БД фактический GREEDY, в логе WARNING.

    До отката на этом месте писался пустой план — все заявки получали
    NO_CAPACITY. Проверено здесь, а не в юнит-тесте, что планирование и
    planning_run, и route уходят с GREEDY, а повтор request_id всё равно
    получает сохранённый план (команда-то просила ortools).
    """
    scenario_id = uuid4()
    conn, sc, request_id, token = _seed(make_db, scenario_id,
                                        algorithm="ortools")
    hdr = {"X-Scenario-ID": str(scenario_id), "X-Execution-Token": str(token)}
    payload = _payload(request_id, algorithm="ortools")
    monkeypatch.setattr(assign, "OrToolsSolver", _NeverSolves)

    with caplog.at_level(logging.WARNING, logger="app.api.assign"):
        with pool_for(pg_server, conn) as pool:
            app.state.db_pool = pool
            first = client.post("/assign", json=payload, headers=hdr)
            repeat = client.post("/assign", json=payload, headers=hdr)

    assert first.status_code == 200, first.text
    data = first.json()
    assert data["assignments_written"] > 0  # пустой план не записан
    assert repeat.status_code == 200, repeat.text
    assert repeat.json()["plan_version"] == data["plan_version"]

    assert conn.execute(
        "select algorithm from planning_run").fetchone()[0] == "GREEDY"
    assert {row[0] for row in conn.execute(
        "select distinct algorithm from route")} == {"GREEDY"}
    expect_orders = f"заявок {len(sc.orders)})"
    records = [(r.levelname, r.getMessage()) for r in caplog.records]
    assert any(
        level == "WARNING" and str(request_id) in message
        and "не вернул решение" in message and "greedy" in message
        and expect_orders in message
        for level, message in records
    ), records

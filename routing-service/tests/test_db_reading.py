"""Чтение среза дня из настоящего PostgreSQL (маркер db, по умолчанию не
запускается). Фикстуры и хелперы — в tests/db_pg.py; контейнер postgres:18.6,
миграции Flyway из backend/ (не копируются).
"""
from __future__ import annotations

from datetime import datetime
from uuid import uuid4

import pytest

pytest.importorskip("psycopg", reason="нужен psycopg (extra db)")

from app.core.model import Algorithm
from app.db.reading import (
    SnapshotError, StoredPlan, StoredUnassigned, find_command,
    find_stored_plan, load_snapshot,
)
from app.generator.dto import scenario_to_problem
from tests.db_pg import (
    NOW, business_event, load_scenario, make_db, pg_server, scenario,
)

pytestmark = pytest.mark.db


def test_problem_matches_generator(make_db) -> None:
    sc = scenario()
    conn = make_db()
    scenario_id = uuid4()
    load_scenario(conn, sc, scenario_id)

    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    expected = scenario_to_problem(sc, NOW)

    assert snapshot.scenario_id == scenario_id
    problem = snapshot.problem
    assert problem.plan_date == expected.plan_date
    assert problem.now == expected.now
    assert problem.algorithm == Algorithm.GREEDY
    assert problem.config.speed_kmh == pytest.approx(30.0)
    key = lambda item: str(item.id)  # noqa: E731
    assert [o.model_dump() for o in sorted(problem.offices, key=key)] == [
        o.model_dump() for o in sorted(expected.offices, key=key)]
    assert [c.model_dump() for c in sorted(problem.couriers, key=key)] == [
        c.model_dump() for c in sorted(expected.couriers, key=key)]
    assert [o.model_dump() for o in sorted(problem.orders, key=key)] == [
        o.model_dump() for o in sorted(expected.orders, key=key)]
    assert problem.excluded_pairs == []
    assert snapshot.order_versions == {
        order.id: int(order.version) for order in sc.orders}


def test_windows_normalized_to_display_tz(make_db) -> None:
    """Все timestamptz среза — в +07:00, независимо от часового пояса сессии."""
    sc = scenario()
    conn = make_db()
    load_scenario(conn, sc, uuid4())
    conn.execute("set timezone = 'UTC'")

    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    assert snapshot.problem.now.utcoffset() == NOW.utcoffset()
    for order in snapshot.problem.orders:
        assert order.window_from.utcoffset() == NOW.utcoffset()
        assert order.window_to.utcoffset() == NOW.utcoffset()
    for courier in snapshot.problem.couriers:
        assert courier.shift_start.utcoffset() == NOW.utcoffset()
        assert courier.shift_end.utcoffset() == NOW.utcoffset()
        if courier.position is not None:
            assert courier.position.at.utcoffset() == NOW.utcoffset()


def test_refusals_become_excluded_pairs_and_unavailable(make_db) -> None:
    sc = scenario()
    conn = make_db()
    load_scenario(conn, sc, uuid4())

    refused_pair = (sc.orders[0].id, sc.couriers[1].id)
    refused_courier = sc.couriers[0].id
    business_event(conn, "ORDER_REFUSED", sc.date,
                   order_id=refused_pair[0], courier_id=refused_pair[1])
    business_event(conn, "COURIER_REFUSED", sc.date,
                   courier_id=refused_courier)

    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    assert snapshot.problem.excluded_pairs == [refused_pair]
    by_id = {c.id: c for c in snapshot.problem.couriers}
    assert not by_id[refused_courier].is_available
    assert all(by_id[c.id].is_available
               for c in sc.couriers if c.id != refused_courier)


def test_not_new_status_rejected(make_db) -> None:
    sc = scenario()
    conn = make_db()
    load_scenario(conn, sc, uuid4())
    bad = sc.orders[2].id
    conn.execute("update service_order set status = 'ASSIGNED' where id = %s",
                 (bad,))

    with pytest.raises(SnapshotError) as excinfo:
        load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    assert excinfo.value.code == "CONFLICT"
    assert str(bad) in str(excinfo.value)


def test_empty_day_rejected(make_db) -> None:
    sc = scenario()
    conn = make_db()
    load_scenario(conn, sc, uuid4())
    conn.execute("delete from service_order")

    with pytest.raises(SnapshotError) as excinfo:
        load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    assert excinfo.value.code == "CONFLICT"
    assert "заявк" in str(excinfo.value)


def test_no_couriers_rejected(make_db) -> None:
    sc = scenario()
    conn = make_db()
    load_scenario(conn, sc, uuid4())
    conn.execute("delete from courier")

    with pytest.raises(SnapshotError) as excinfo:
        load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    assert excinfo.value.code == "CONFLICT"
    assert "представител" in str(excinfo.value)


def _insert_plan(conn, sc, request_id):
    """Вручную вставленный план: run + один маршрут + два назначения."""
    run = conn.execute(
        """insert into planning_run (request_id, run_type, algorithm,
               plan_date, model_now, created_at, metrics)
           values (%s, 'ASSIGN', 'GREEDY', %s, %s, %s, %s::jsonb)
           returning plan_version""",
        (request_id, sc.date, NOW, NOW,
         """{"total_distance_m": 100, "violated_windows": 1,
            "unassigned_count": 1, "solve_time_ms": 50}"""),
    ).fetchone()
    plan_version = int(run[0])
    route_id = uuid4()
    conn.execute(
        """insert into route (id, courier_id, plan_date, plan_version,
               is_active, algorithm, total_distance_m, violated_windows,
               created_at)
           values (%s, %s, %s, %s, false, 'GREEDY', 100, 1, %s)""",
        (route_id, sc.couriers[0].id, sc.date, plan_version, NOW),
    )
    conn.execute(
        """insert into assignment (order_id, plan_version, courier_id,
               route_id, source_order_version, reason_code, reason_text,
               decided_by, created_at)
           values (%s, %s, %s, %s, 1, 'OPTIMIZED', 'Назначена', 'SYSTEM',
                   %s)""",
        (sc.orders[0].id, plan_version, sc.couriers[0].id, route_id, NOW),
    )
    conn.execute(
        """insert into assignment (order_id, plan_version, courier_id,
               route_id, source_order_version, reason_code, reason_text,
               decided_by, created_at)
           values (%s, %s, null, null, 1, 'NO_CAPACITY', 'Нет мест',
                   'SYSTEM', %s)""",
        (sc.orders[1].id, plan_version, NOW),
    )
    return plan_version, route_id


def test_find_stored_plan(make_db) -> None:
    sc = scenario()
    conn = make_db()
    load_scenario(conn, sc, uuid4())
    request_id = uuid4()
    plan_version, _ = _insert_plan(conn, sc, request_id)

    plan = find_stored_plan(conn, request_id)
    assert isinstance(plan, StoredPlan)
    assert plan.plan_version == plan_version
    assert plan.metrics == {"total_distance_m": 100, "violated_windows": 1,
                            "unassigned_count": 1, "solve_time_ms": 50}
    assert plan.routes_count == 1
    assert plan.assignments_count == 2
    assert plan.unassigned == [
        StoredUnassigned(order_id=sc.orders[1].id,
                         reason_code="NO_CAPACITY",
                         reason_text="Нет мест"),
    ]
    assert find_stored_plan(conn, uuid4()) is None


def test_find_command(make_db) -> None:
    sc = scenario()
    conn = make_db()
    load_scenario(conn, sc, uuid4())
    request_id = uuid4()
    token = uuid4()
    lease_until = "2026-12-11T10:00:30.123456Z"
    request_doc = {
        "resolved": {
            "calculation": {"request_id": str(request_id)},
            "order_versions": {str(order.id): "1"
                               for order in sc.orders},
        },
        "execution": {"token": str(token), "lease_until": lease_until},
    }
    from psycopg.types.json import Jsonb
    conn.execute(
        """insert into api_command (id, scenario_id, actor_id,
               idempotency_key, type, request_hash, request, status,
               created_at, updated_at)
           values (%s, %s, null, %s, 'INITIAL_PLANNING', 'hash', %s::jsonb,
                   'RUNNING', %s, %s)""",
        (uuid4(), uuid4(), uuid4(), Jsonb(request_doc), NOW, NOW),
    )

    command = find_command(conn, request_id)
    assert command is not None
    assert command.status == "RUNNING"
    assert command.token == token
    assert command.lease_until == datetime.fromisoformat(lease_until)
    assert command.order_versions == {
        order.id: 1 for order in sc.orders}
    assert find_command(conn, uuid4()) is None

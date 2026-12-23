"""Запись плана в настоящий PostgreSQL (маркер db, нужен Docker).

Проверяем контракт write_plan: запись проходит валидатор Java при обратном
чтении, повтор request_id не плодит строк, конкуренты пишут один план, а
протухшие поколение/токен/lease/версии не пишут ничего.
"""
from __future__ import annotations

import re
import threading
from datetime import datetime
from uuid import uuid4

import pytest

pytest.importorskip("psycopg", reason="нужен psycopg (extra db)")

import psycopg

from app.core.greedy import GreedySolver
from app.core.model import (
    Algorithm, Assignment, ReasonCode, Route, RouteStop, Solution, StopType,
    UNASSIGNED_REASONS,
)
from app.core.time_matrix import matrix_for
from app.db.plan_check import check_plan
from app.db.reading import load_snapshot
from app.db.writing import (
    LOCK_KEY, PlanHeaders, PlanRequest, PlanWriteError, write_plan,
)
from tests.db_pg import (
    NOW, PLAN_DATE, future_lease, insert_command, load_scenario, make_db,
    pg_server, pool_for, scenario,
)

pytestmark = pytest.mark.db


def _setup(conn, scenario_id):
    """Сценарий + команда с живой арендой; возвращает снимок и решение."""
    sc = scenario()
    load_scenario(conn, sc, scenario_id)
    request_id, token = uuid4(), uuid4()
    insert_command(
        conn, scenario_id=scenario_id, request_id=request_id, token=token,
        lease_until=future_lease(),
        order_versions={o.id: int(o.version) for o in sc.orders},
    )
    return sc, request_id, token


def _solve(snapshot):
    problem = snapshot.problem
    return GreedySolver().solve(problem, matrix_for(problem))


def _request(request_id):
    return PlanRequest(request_id, NOW, "greedy", PLAN_DATE)


def _counts(conn) -> tuple[int, int, int]:
    run = conn.execute("select count(*) from planning_run").fetchone()[0]
    route = conn.execute("select count(*) from route").fetchone()[0]
    decision = conn.execute("select count(*) from assignment").fetchone()[0]
    return int(run), int(route), int(decision)


def _rebuild_solution(conn, plan_version: int) -> tuple[Solution, datetime]:
    """Решение из строк БД — чтобы прогнать правила Java на прочитанном."""
    run = conn.execute(
        "select algorithm, model_now, metrics from planning_run "
        "where plan_version = %s",
        (plan_version,),
    ).fetchone()
    algorithm = Algorithm(str(run[0]).lower())
    routes: list[Route] = []
    for route_id, courier_id, plan_date in conn.execute(
        "select id, courier_id, plan_date from route "
        "where plan_version = %s order by courier_id",
        (plan_version,),
    ).fetchall():
        stops = [
            RouteStop(
                sequence=seq, type=StopType(type_name), order_id=order_id,
                office_id=office_id, arrival_eta=arrival,
                departure_eta=departure, distance_from_prev_m=dist,
                window_violation_s=violation,
            )
            for seq, type_name, order_id, office_id, arrival, departure,
            dist, violation in conn.execute(
                """select sequence, type, order_id, office_id, arrival_eta,
                          departure_eta, distance_from_prev_m,
                          window_violation_s
                   from route_stop where route_id = %s
                   order by sequence""",
                (route_id,),
            ).fetchall()
        ]
        routes.append(Route(
            id=route_id, courier_id=courier_id, plan_date=plan_date,
            algorithm=algorithm, stops=stops,
        ))
    assignments = [
        Assignment(
            order_id=order_id, courier_id=courier_id, route_id=route_id,
            reason_code=ReasonCode(reason_code), reason_text=reason_text,
        )
        for order_id, courier_id, route_id, reason_code, reason_text in
        conn.execute(
            """select order_id, courier_id, route_id, reason_code,
                      reason_text
               from assignment where plan_version = %s
               order by order_id""",
            (plan_version,),
        ).fetchall()
    ]
    solution = Solution(
        algorithm=algorithm, routes=routes, assignments=assignments,
        solve_time_ms=int(run[2]["solve_time_ms"]),
    )
    return solution, run[1]


def test_road_coordinates_follow_solution_route_ids(make_db, pg_server) -> None:
    conn = make_db()
    scenario_id = uuid4()
    sc, request_id, token = _setup(conn, scenario_id)
    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    solution = _solve(snapshot)
    lines = {r.id: [(82, 55), (82.123456, 55.03), (83, 55 + i)]
             for i, r in enumerate(solution.routes)}
    with pool_for(pg_server, conn) as pool:
        write_plan(pool, _request(request_id), PlanHeaders(scenario_id, token),
                   snapshot, solution, road_coordinates=lines)
    stored = dict(conn.execute("select courier_id, road_coordinates from route"))
    assert stored == {r.courier_id: [list(p) for p in lines[r.id]]
                      for r in solution.routes}


def test_write_then_read_back(make_db, pg_server) -> None:
    """Успешная запись; все правила Java на данных, прочитанных из БД."""
    conn = make_db()
    scenario_id = uuid4()
    sc, request_id, token = _setup(conn, scenario_id)
    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    solution = _solve(snapshot)

    with pool_for(pg_server, conn) as pool:
        result = write_plan(pool, _request(request_id),
                            PlanHeaders(scenario_id, token),
                            snapshot, solution)

    assert result.reused is False
    assert re.fullmatch(r"[1-9][0-9]*", result.plan_version)
    assert result.assignments_written == len(solution.assignments)
    assert result.routes_written == len(
        [r for r in solution.routes if r.stops])
    assert result.metrics == solution.metrics.model_dump()

    plan_version = int(result.plan_version)
    run = conn.execute(
        """select run_type, algorithm, plan_date, model_now, created_at,
                  metrics
           from planning_run where request_id = %s""",
        (request_id,),
    ).fetchone()
    assert run[0] == "ASSIGN"
    # Регистр algorithm в БД — верхний (миграция V4), request был "greedy".
    assert run[1] == "GREEDY"
    assert run[2] == PLAN_DATE
    assert run[3] == NOW  # model_now == now запроса, микросекунды в микросекунды
    assert run[4] == NOW
    assert dict(run[5]) == result.metrics

    routes = conn.execute(
        """select id, courier_id, algorithm, is_active, total_distance_m,
                  violated_windows
           from route where plan_version = %s""",
        (plan_version,),
    ).fetchall()
    assert len(routes) == result.routes_written
    assert all(r[2] == "GREEDY" and r[3] is False for r in routes)
    assert sum(r[4] for r in routes) == result.metrics["total_distance_m"]
    assert sum(r[5] for r in routes) == result.metrics["violated_windows"]

    decisions = conn.execute(
        """select order_id, courier_id, route_id, source_order_version,
                  reason_code, reason_text, decided_by, created_at
           from assignment where plan_version = %s""",
        (plan_version,),
    ).fetchall()
    assert len(decisions) == result.assignments_written
    stored_by_order = {d[0]: (d[4], d[5]) for d in decisions}
    for assignment in solution.assignments:
        stored = stored_by_order[assignment.order_id]
        # Строки причин в ответе и в БД идентичны (побитово).
        assert stored == (assignment.reason_code.value,
                          assignment.reason_text)
        row = next(d for d in decisions
                   if d[0] == assignment.order_id)
        assert row[7] == NOW
        assert row[6] == "SYSTEM"
        assert row[3] == snapshot.order_versions[assignment.order_id]
        assert (row[1] is None) == (assignment.courier_id is None)

    for item in result.unassigned:
        assert stored_by_order[item.order_id] == (item.reason_code,
                                                  item.reason_text)

    # Правила Java на прочитанном из БД: модель-now берём из planning_run.
    snapshot_again = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    rebuilt, model_now = _rebuild_solution(conn, plan_version)
    check_plan(snapshot_again, rebuilt, model_now, "greedy")


def test_repeat_request_id_writes_once(make_db, pg_server) -> None:
    conn = make_db()
    scenario_id = uuid4()
    sc, request_id, token = _setup(conn, scenario_id)
    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    solution = _solve(snapshot)

    with pool_for(pg_server, conn) as pool:
        first = write_plan(pool, _request(request_id),
                           PlanHeaders(scenario_id, token),
                           snapshot, solution)
        second = write_plan(pool, _request(request_id),
                            PlanHeaders(scenario_id, token),
                            snapshot, solution)

    assert first.reused is False and second.reused is True
    assert second.plan_version == first.plan_version
    assert second.metrics == first.metrics
    assert [(u.order_id, u.reason_code, u.reason_text)
            for u in second.unassigned] == [
        (u.order_id, u.reason_code, u.reason_text)
        for u in first.unassigned]
    assert _counts(conn) == (1, first.routes_written,
                             first.assignments_written)


def test_two_threads_same_request_id_write_one_plan(make_db,
                                                    pg_server) -> None:
    conn = make_db()
    scenario_id = uuid4()
    sc, request_id, token = _setup(conn, scenario_id)
    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    solution = _solve(snapshot)
    headers = PlanHeaders(scenario_id, token)

    results: list = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def worker(pool) -> None:
        barrier.wait()
        try:
            results.append(write_plan(pool, _request(request_id), headers,
                                      snapshot, solution))
        except BaseException as error:  # noqa: BLE001 — покажем в ассерте
            errors.append(error)

    with pool_for(pg_server, conn) as pool:
        threads = [threading.Thread(target=worker, args=(pool,))
                   for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=60)

    assert not errors, errors
    assert len(results) == 2
    assert {r.plan_version for r in results} == {results[0].plan_version}
    assert sorted(r.reused for r in results) == [False, True]
    assert conn.execute(
        "select count(*) from planning_run").fetchone()[0] == 1


def test_version_changed_after_snapshot_writes_nothing(make_db,
                                                       pg_server) -> None:
    conn = make_db()
    scenario_id = uuid4()
    sc, request_id, token = _setup(conn, scenario_id)
    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    solution = _solve(snapshot)

    conn.execute("update service_order set version = version + 1 "
                 "where id = %s", (sc.orders[0].id,))

    with pool_for(pg_server, conn) as pool, pytest.raises(
        PlanWriteError,
    ) as excinfo:
        write_plan(pool, _request(request_id),
                   PlanHeaders(scenario_id, token), snapshot, solution)
    assert excinfo.value.code == "CONFLICT"
    assert _counts(conn) == (0, 0, 0)


@pytest.mark.parametrize("kind", ["token", "lease", "scenario"])
def test_stale_guards_write_nothing(make_db, pg_server,
                                    kind: str) -> None:
    conn = make_db()
    scenario_id = uuid4()
    sc, request_id, token = _setup(conn, scenario_id)
    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    solution = _solve(snapshot)

    headers = PlanHeaders(scenario_id, token)
    if kind == "token":
        headers = PlanHeaders(scenario_id, uuid4())
    elif kind == "lease":
        conn.execute(
            """update api_command set request = jsonb_set(request,
                   '{execution,lease_until}',
                   to_jsonb((now() - interval '1 hour')::text))""",
        )
    else:
        headers = PlanHeaders(uuid4(), token)

    with pool_for(pg_server, conn) as pool, pytest.raises(
        PlanWriteError,
    ) as excinfo:
        write_plan(pool, _request(request_id), headers, snapshot, solution)
    assert excinfo.value.code == "STALE"
    assert _counts(conn) == (0, 0, 0)


def test_advisory_lock_busy_gives_unavailable(make_db, pg_server) -> None:
    """Замок Java-мутации занят другим соединением — UNAVAILABLE за 1 c."""
    conn = make_db()
    scenario_id = uuid4()
    sc, request_id, token = _setup(conn, scenario_id)
    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    solution = _solve(snapshot)
    request, headers = _request(request_id), PlanHeaders(scenario_id, token)

    info = conn.info
    blocker = psycopg.connect(host="127.0.0.1", port=pg_server["port"],
                              user="postgres",
                              password=pg_server["password"],
                              dbname=info.dbname, autocommit=True)
    blocker.execute("begin")
    blocker.execute("select pg_advisory_xact_lock(%s)", (LOCK_KEY,))
    try:
        with pool_for(pg_server, conn) as pool, pytest.raises(
            PlanWriteError,
        ) as excinfo:
            write_plan(pool, request, headers, snapshot, solution,
                       lock_timeout="1s")
        assert excinfo.value.code == "UNAVAILABLE"
        assert _counts(conn) == (0, 0, 0)
    finally:
        blocker.execute("commit")
        blocker.close()

    # Замок освободился — та же команда пишется нормально.
    with pool_for(pg_server, conn) as pool:
        result = write_plan(pool, request, headers, snapshot, solution)
    assert result.reused is False
    assert _counts(conn)[0] == 1


def test_all_orders_unassigned_writes_run_without_routes(
    make_db, pg_server,
) -> None:
    """Все представители недоступны: run и 6 отказов есть, маршрутов нет."""
    conn = make_db()
    scenario_id = uuid4()
    sc, request_id, token = _setup(conn, scenario_id)
    conn.execute("update courier set is_available = false")
    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    solution = _solve(snapshot)
    assert all(a.courier_id is None for a in solution.assignments)
    assert solution.routes == []

    with pool_for(pg_server, conn) as pool:
        result = write_plan(pool, _request(request_id),
                            PlanHeaders(scenario_id, token),
                            snapshot, solution)

    assert result.routes_written == 0
    assert result.assignments_written == len(sc.orders)
    run, routes, decisions = _counts(conn)
    assert (run, routes, decisions) == (1, 0, len(sc.orders))
    codes = {row[0] for row in conn.execute(
        "select reason_code from assignment").fetchall()}
    assert codes <= {r.value for r in UNASSIGNED_REASONS}
    assert result.metrics["unassigned_count"] == len(sc.orders)


def test_status_not_running_is_stale(make_db, pg_server) -> None:
    conn = make_db()
    scenario_id = uuid4()
    sc, request_id, token = _setup(conn, scenario_id)
    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    solution = _solve(snapshot)
    conn.execute("update api_command set status = 'SUCCEEDED'")

    with pool_for(pg_server, conn) as pool, pytest.raises(
        PlanWriteError,
    ) as excinfo:
        write_plan(pool, _request(request_id),
                   PlanHeaders(scenario_id, token), snapshot, solution)
    assert excinfo.value.code == "STALE"
    assert _counts(conn) == (0, 0, 0)


def test_new_refusal_after_snapshot_is_conflict(make_db,
                                                pg_server) -> None:
    from tests.db_pg import business_event
    conn = make_db()
    scenario_id = uuid4()
    sc, request_id, token = _setup(conn, scenario_id)
    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", 30.0)
    solution = _solve(snapshot)

    business_event(conn, "COURIER_REFUSED", sc.date,
                   courier_id=sc.couriers[0].id)

    with pool_for(pg_server, conn) as pool, pytest.raises(
        PlanWriteError,
    ) as excinfo:
        write_plan(pool, _request(request_id),
                   PlanHeaders(scenario_id, token), snapshot, solution)
    assert excinfo.value.code == "CONFLICT"
    assert _counts(conn) == (0, 0, 0)

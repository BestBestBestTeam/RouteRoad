"""Память-проверка app/db/plan_check.py по всем правилам Java Validator'а.

Базовый план — tests.factories.build_scenario: он собран той же матрицей,
что и солвер, поэтому корректен по построению (o4 — законная
WINDOW_INFEASIBLE). Каждое нарушение — одна правка копии.
"""
from __future__ import annotations

import dataclasses
from datetime import timedelta, timezone
from uuid import uuid4

import pytest

from app.core.model import (
    Algorithm, ReasonCode, Route, RouteStop, StopType,
)
from app.db.plan_check import PlanCheckError, check_plan
from app.db.reading import Snapshot
from tests.factories import MONDAY, make_courier, ts


@pytest.fixture()
def snapshot(scenario) -> Snapshot:
    return Snapshot(
        scenario_id=uuid4(),
        problem=scenario.problem,
        order_versions={o.id: o.version for o in scenario.problem.orders},
    )


def _check(snapshot: Snapshot, solution) -> None:
    check_plan(snapshot, solution, snapshot.problem.now, "greedy")


def _expect_code(snapshot: Snapshot, solution, code: str) -> None:
    with pytest.raises(PlanCheckError) as excinfo:
        _check(snapshot, solution)
    assert excinfo.value.code == code


def _routes_with(solution, index: int, updates) -> list:
    routes = list(solution.routes)
    routes[index] = routes[index].model_copy(update=updates)
    return routes


def _stops_with(route: Route, stop_index: int, updates) -> list:
    stops = list(route.stops)
    stops[stop_index] = stops[stop_index].model_copy(update=updates)
    return stops


def _assignments_with(solution, order_id, updates) -> list:
    return [
        a.model_copy(update=updates) if a.order_id == order_id else a
        for a in solution.assignments
    ]


def _problem_with(snapshot: Snapshot, updates) -> Snapshot:
    return dataclasses.replace(
        snapshot, problem=snapshot.problem.model_copy(update=updates))


def test_valid_plan_passes(snapshot, scenario) -> None:
    _check(snapshot, scenario.solution)


def test_model_now_same_instant_other_offset(snapshot, scenario) -> None:
    """Java сравнивает Instant: тот же момент в другом поясе — ок."""
    now_utc = snapshot.problem.now.astimezone(timezone.utc)
    check_plan(snapshot, scenario.solution, now_utc, "greedy")


def test_model_now_microsecond_off(snapshot, scenario) -> None:
    with pytest.raises(PlanCheckError) as excinfo:
        check_plan(snapshot, scenario.solution,
                   snapshot.problem.now + timedelta(microseconds=1), "greedy")
    assert excinfo.value.code == "MODEL_NOW"


def test_algorithm_arg_mismatch(snapshot, scenario) -> None:
    with pytest.raises(PlanCheckError) as excinfo:
        check_plan(snapshot, scenario.solution, snapshot.problem.now,
                   "ortools")
    assert excinfo.value.code == "ALGORITHM"


def test_algorithm_solution_mismatch(snapshot, scenario) -> None:
    broken = scenario.solution.model_copy(
        update={"algorithm": Algorithm.ORTOOLS})
    _expect_code(snapshot, broken, "ALGORITHM")


def test_route_plan_date_mismatch(snapshot, scenario) -> None:
    broken = scenario.solution.model_copy(update={"routes": _routes_with(
        scenario.solution, 0,
        {"plan_date": MONDAY + timedelta(days=1)})})
    _expect_code(snapshot, broken, "PLAN_DATE")


def test_metrics_out_of_int32(snapshot, scenario) -> None:
    broken = scenario.solution.model_copy(update={"solve_time_ms": -1})
    _expect_code(snapshot, broken, "METRICS")


def test_assignment_missing(snapshot, scenario) -> None:
    broken = scenario.solution.model_copy(update={"assignments": [
        a for a in scenario.solution.assignments
        if a.order_id != scenario.o1.id]})
    _expect_code(snapshot, broken, "ASSIGNMENTS_COVERAGE")


def test_assignment_duplicated(snapshot, scenario) -> None:
    broken = scenario.solution.model_copy(update={"assignments": list(
        scenario.solution.assignments) + [scenario.solution.assignments[0]]})
    _expect_code(snapshot, broken, "ASSIGNMENTS_COVERAGE")


def test_assignment_unknown_order(snapshot, scenario) -> None:
    extra = scenario.solution.assignments[0].model_copy(
        update={"order_id": uuid4()})
    broken = scenario.solution.model_copy(update={"assignments": list(
        scenario.solution.assignments) + [extra]})
    _expect_code(snapshot, broken, "ASSIGNMENTS_COVERAGE")


def test_order_versions_incomplete(snapshot, scenario) -> None:
    versions = dict(snapshot.order_versions)
    versions.pop(scenario.o1.id)
    _expect_code(dataclasses.replace(snapshot, order_versions=versions),
                 scenario.solution, "ORDER_VERSIONS")


def test_refused_pair_assigned(snapshot, scenario) -> None:
    bad = _problem_with(snapshot, {
        "excluded_pairs": [(scenario.o1.id, scenario.c1.id)]})
    _expect_code(bad, scenario.solution, "REFUSED_PAIR")


def test_assigned_courier_unavailable(snapshot, scenario) -> None:
    couriers = [
        c.model_copy(update={"is_available": False})
        if c.id == scenario.c1.id else c
        for c in snapshot.problem.couriers
    ]
    _expect_code(_problem_with(snapshot, {"couriers": couriers}),
                 scenario.solution, "COURIER_UNAVAILABLE")


def test_route_courier_shift_expired(snapshot, scenario) -> None:
    """Назначения c2 формально проходят, но смена c2 к проверке закрыта."""
    couriers = [
        c.model_copy(update={"shift_end": ts(7, 30)})
        if c.id == scenario.c2.id else c
        for c in snapshot.problem.couriers
    ]
    _expect_code(_problem_with(snapshot, {"couriers": couriers}),
                 scenario.solution, "COURIER_UNAVAILABLE")


def test_blank_reason_text(snapshot, scenario) -> None:
    broken = scenario.solution.model_copy(update={"assignments":
        _assignments_with(scenario.solution, scenario.o1.id,
                          {"reason_text": "   "})})
    _expect_code(snapshot, broken, "REASON_TEXT")


def test_unassigned_reason_not_allowed(snapshot, scenario) -> None:
    broken = scenario.solution.model_copy(update={"assignments":
        _assignments_with(scenario.solution, scenario.o4.id,
                          {"reason_code": ReasonCode.NEAREST})})
    _expect_code(snapshot, broken, "UNASSIGNED_REASON")


def test_assigned_reason_not_allowed(snapshot, scenario) -> None:
    broken = scenario.solution.model_copy(update={"assignments":
        _assignments_with(scenario.solution, scenario.o1.id,
                          {"reason_code": ReasonCode.NO_CAPACITY})})
    _expect_code(snapshot, broken, "ASSIGNED_REASON")


def test_route_unknown_courier(snapshot, scenario) -> None:
    extra = scenario.solution.routes[0].model_copy(
        update={"id": uuid4(), "courier_id": uuid4()})
    broken = scenario.solution.model_copy(update={"routes": list(
        scenario.solution.routes) + [extra]})
    _expect_code(snapshot, broken, "ROUTE_COURIER")


def test_route_courier_duplicated(snapshot, scenario) -> None:
    extra = scenario.solution.routes[0].model_copy(update={"id": uuid4()})
    broken = scenario.solution.model_copy(update={"routes": list(
        scenario.solution.routes) + [extra]})
    _expect_code(snapshot, broken, "ROUTE_COURIER")


def test_stop_sequence_gap(snapshot, scenario) -> None:
    r1 = scenario.solution.routes[0]
    broken = scenario.solution.model_copy(update={"routes": _routes_with(
        scenario.solution, 0,
        {"stops": _stops_with(r1, 1, {"sequence": 5})})})
    _expect_code(snapshot, broken, "STOP_SEQUENCE")


def test_first_stop_before_shift(snapshot, scenario) -> None:
    r1 = scenario.solution.routes[0]
    early = _stops_with(r1, 0, {"arrival_eta": ts(7, 59),
                                "departure_eta": ts(7, 59)})
    broken = scenario.solution.model_copy(
        update={"routes": _routes_with(scenario.solution, 0,
                                       {"stops": early})})
    _expect_code(snapshot, broken, "STOP_TIME_ORDER")


def test_stop_before_previous_departure(snapshot, scenario) -> None:
    r1 = scenario.solution.routes[0]
    broken = scenario.solution.model_copy(update={"routes": _routes_with(
        scenario.solution, 0,
        {"stops": _stops_with(r1, 1, {"arrival_eta": ts(7, 59)})})})
    _expect_code(snapshot, broken, "STOP_TIME_ORDER")


def test_departure_after_shift_end(snapshot, scenario) -> None:
    r2 = scenario.solution.routes[1]  # смена c2 до 11:00
    broken = scenario.solution.model_copy(update={"routes": _routes_with(
        scenario.solution, 1,
        {"stops": _stops_with(r2, 1,
                              {"departure_eta": ts(11, 30)})})})
    _expect_code(snapshot, broken, "STOP_SHIFT_END")


def test_first_stop_not_zero_distance_office(snapshot, scenario) -> None:
    r1 = scenario.solution.routes[0]
    broken = scenario.solution.model_copy(update={"routes": _routes_with(
        scenario.solution, 0,
        {"stops": _stops_with(r1, 0, {"distance_from_prev_m": 5})})})
    _expect_code(snapshot, broken, "FIRST_STOP_OFFICE")


def test_office_not_couriers(snapshot, scenario) -> None:
    r1 = scenario.solution.routes[0]
    broken = scenario.solution.model_copy(update={"routes": _routes_with(
        scenario.solution, 0,
        {"stops": _stops_with(r1, 0, {"office_id": uuid4()})})})
    _expect_code(snapshot, broken, "OFFICE_MATCH")


def test_office_stop_with_violation(snapshot, scenario) -> None:
    r1 = scenario.solution.routes[0]
    broken = scenario.solution.model_copy(update={"routes": _routes_with(
        scenario.solution, 0,
        {"stops": _stops_with(r1, 0,
                              {"window_violation_s": 3})})})
    _expect_code(snapshot, broken, "OFFICE_MATCH")


def test_assignment_route_of_other_courier(snapshot, scenario) -> None:
    broken = scenario.solution.model_copy(update={"assignments":
        _assignments_with(scenario.solution, scenario.o1.id,
                          {"route_id": scenario.r2.id})})
    _expect_code(snapshot, broken, "STOP_ASSIGNMENT_MATCH")


def test_order_in_two_routes(snapshot, scenario) -> None:
    r2 = scenario.solution.routes[1]
    extra_stop = RouteStop(
        sequence=3, type=StopType.ORDER, order_id=scenario.o1.id,
        arrival_eta=ts(10, 30), departure_eta=ts(10, 45),
        distance_from_prev_m=100,
    )
    broken = scenario.solution.model_copy(update={"routes": _routes_with(
        scenario.solution, 1, {"stops": list(r2.stops) + [extra_stop]})})
    _expect_code(snapshot, broken, "STOP_ASSIGNMENT_MATCH")


def test_departure_before_service_end(snapshot, scenario) -> None:
    """o1: окно с 9:00, обслуживание 900 с — отправление в 9:05 рано."""
    r1 = scenario.solution.routes[0]
    broken = scenario.solution.model_copy(update={"routes": _routes_with(
        scenario.solution, 0,
        {"stops": _stops_with(r1, 1,
                              {"departure_eta": ts(9, 5)})})})
    _expect_code(snapshot, broken, "STOP_SERVICE_FIT")


def test_window_violation_mismatch(snapshot, scenario) -> None:
    r1 = scenario.solution.routes[0]
    broken = scenario.solution.model_copy(update={"routes": _routes_with(
        scenario.solution, 0,
        {"stops": _stops_with(r1, 2, {"window_violation_s": 1})})})
    _expect_code(snapshot, broken, "WINDOW_VIOLATION")


def test_empty_route_rejected(snapshot, scenario) -> None:
    """model_construct в обход min_length=1: пустой маршрут ловится здесь."""
    c3 = make_courier(scenario.office, "C3")
    empty = Route.model_construct(
        id=uuid4(), courier_id=c3.id, plan_date=MONDAY,
        algorithm=Algorithm.GREEDY, stops=[],
    )
    snap = _problem_with(snapshot, {
        "couriers": list(snapshot.problem.couriers) + [c3]})
    broken = scenario.solution.model_copy(update={"routes": list(
        scenario.solution.routes) + [empty]})
    _expect_code(snap, broken, "ROUTE_EMPTY")

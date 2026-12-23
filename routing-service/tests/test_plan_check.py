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

from app.core.common import build_stops
from app.core.model import (
    Algorithm, ReasonCode, Route, RouteStop, StopType,
)
from app.core.reassign import split_frozen, solve_reassign
from app.db.plan_check import PlanCheckError, check_plan
from app.db.reading import Snapshot
from tests.factories import (
    BASE_LAT, BASE_LON, MONDAY, make_courier, make_order, ts,
)
from tests.test_reassign_core import (
    Day, auto_event, build_day, cancel_event, courier_refused_event,
    delay_event, manual_event, order_refused_event, route_of,
)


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


# --- частичный перерасчёт (run_type=REASSIGN) -------------------------------

@pytest.fixture()
def day() -> Day:
    return build_day()


def day_snapshot_of(day: Day) -> Snapshot:
    """Снимок середины дня: активный план и статусы заявок прочитаны из БД."""
    return Snapshot(
        scenario_id=uuid4(),
        problem=day.problem,
        order_versions={o.id: o.version for o in day.problem.orders},
        order_statuses=day.statuses,
        active_routes=[day.active1, day.active2],
    )


@pytest.fixture()
def day_snapshot(day: Day) -> Snapshot:
    return day_snapshot_of(day)


def _reassign(snapshot: Snapshot, solution, event, algorithm: str = "greedy",
              ) -> None:
    check_plan(snapshot, solution, snapshot.problem.now, algorithm,
               run_type="REASSIGN", event=event)


def _expect_reassign_code(snapshot: Snapshot, solution, event,
                          code: str) -> None:
    with pytest.raises(PlanCheckError) as excinfo:
        _reassign(snapshot, solution, event)
    assert excinfo.value.code == code


def _cancelled_plan(day: Day):
    event = cancel_event(day.c1.id, day.x1.id)
    return event, solve_reassign(day.problem, day.matrix, event)


def _route_replaced(solution, courier_id, stops) -> list:
    """Маршрут представителя с другими остановками, остальные как были."""
    routes = []
    for route in solution.routes:
        if route.courier_id == courier_id:
            route = route.model_copy(update={"stops": stops})
        routes.append(route)
    return routes


def _tail_stops(day: Day, orders):
    """Хвост прочитанного маршрута C1 с заданными заявками (копируем начало)."""
    frozen, _ = split_frozen(day.problem, day.active1)
    stops = build_stops(day.office, orders, day.matrix, day.problem.now,
                        day.c1.shift_end, frozen)
    assert stops is not None
    return stops


def test_reassign_plan_passes(day_snapshot, day) -> None:
    """Покрытие — зона пересчёта: у незатронутого C2 решений этого прогона нет."""
    event, solution = _cancelled_plan(day)
    _reassign(day_snapshot, solution, event)
    assert day.y1.id not in {a.order_id for a in solution.assignments}


def test_reassign_without_event_is_rejected(day_snapshot, day) -> None:
    with pytest.raises(PlanCheckError) as excinfo:
        check_plan(day_snapshot, _cancelled_plan(day)[1], day.problem.now,
                   "greedy", run_type="REASSIGN")
    assert excinfo.value.code == "EVENT_TYPE"


def test_reassign_labels_follow_request_algorithm(day_snapshot, day) -> None:
    """Метка алгоритма /reassign — алгоритм запроса, хотя вставка жадная.

    Java PartialPlanService.activate сверяет run.algorithm и route.algorithm с
    request.algorithm: решение, помеченное greedy, на запрос ortools не
    принимается, а задача, решение и маршруты, помеченные ortools, — проходят.
    """
    event, solution = _cancelled_plan(day)
    _reassign(day_snapshot, solution, event)
    with pytest.raises(PlanCheckError) as excinfo:
        _reassign(day_snapshot, solution, event, algorithm="ortools")
    assert excinfo.value.code == "ALGORITHM"

    labeled = solution.model_copy(update={
        "algorithm": Algorithm.ORTOOLS,
        "routes": [route.model_copy(update={"algorithm": Algorithm.ORTOOLS})
                   for route in solution.routes],
    })
    snap = _problem_with(day_snapshot, {"algorithm": Algorithm.ORTOOLS})
    _reassign(snap, labeled, event, algorithm="ortools")
    # Greedy-решение на ortools-задаче тоже не принимается.
    with pytest.raises(PlanCheckError) as excinfo:
        _reassign(snap, solution, event, algorithm="ortools")
    assert excinfo.value.code == "ALGORITHM"


def test_reassign_route_of_unaffected_courier(day_snapshot, day) -> None:
    """Маршрут этого прогона — только затронутым представителям."""
    event, solution = _cancelled_plan(day)
    c3 = make_courier(day.office, "C3")
    office_stop = RouteStop(
        sequence=1, type=StopType.OFFICE, office_id=day.office.id,
        arrival_eta=day.problem.now, departure_eta=day.problem.now,
        distance_from_prev_m=0, window_violation_s=0,
    )
    extra = Route(
        id=uuid4(), courier_id=c3.id, plan_date=MONDAY,
        algorithm=Algorithm.GREEDY, stops=[office_stop],
    )
    snap = _problem_with(day_snapshot, {
        "couriers": list(day.problem.couriers) + [c3]})
    broken = solution.model_copy(
        update={"routes": list(solution.routes) + [extra]})
    _expect_reassign_code(snap, broken, event, "REASSIGN_COURIERS")


def test_reassign_affected_courier_must_get_a_route(day_snapshot,
                                                   day) -> None:
    """У прежнего исполнителя остались заявки — маршрут ему обязателен.

    MANUAL_REASSIGN переносит X1 к C2: у C1 в скопированном начале O1 и в
    хвосте X2, поэтому C1 — затронутый и обязан получить маршрут.
    """
    event = manual_event(day.x1.id, day.c2.id)
    solution = solve_reassign(day.problem, day.matrix, event)
    # Убрали маршрут C1 и её решения, а X2 отдали в перестроенный маршрут C2:
    # покрытие зоны и ссылки назначений сходятся, но C1 маршрута не получил.
    target_stops = _stops_after_head(day, day.active2, day.c2,
                                     [day.y1, day.x1, day.x2])
    route = Route(id=uuid4(), courier_id=day.c2.id, plan_date=MONDAY,
                  algorithm=Algorithm.GREEDY, stops=target_stops)
    assignments = []
    for assignment in solution.assignments:
        if assignment.order_id == day.o1.id:
            continue
        update = {"courier_id": day.c2.id, "route_id": route.id}
        if assignment.order_id == day.x2.id:
            # X2 был у C1 в хвосте — решаем как FREE_WINDOW у принявшего C2.
            assignment = assignment.model_copy(
                update={"reason_code": ReasonCode.FREE_WINDOW})
        assignments.append(assignment.model_copy(update=update))
    broken = solution.model_copy(update={
        "routes": [route], "assignments": assignments})
    _expect_reassign_code(day_snapshot, broken, event, "REASSIGN_COURIERS")


def test_reassign_manual_last_order_drops_empty_source_route(day_snapshot,
                                                              day) -> None:
    """После ручной передачи последней заявки C2 маршрут ей не пишется."""
    event = manual_event(day.y1.id, day.c1.id)
    solution = solve_reassign(day.problem, day.matrix, event)
    assert day.c2.id not in {route.courier_id for route in solution.routes}
    _reassign(day_snapshot, solution, event)


def test_reassign_route_with_foreign_order(day_snapshot, day) -> None:
    """В перестроенный маршрут нельзя поставить заявку вне активного плана."""
    event, solution = _cancelled_plan(day)
    fresh = make_order("N1", ts(14), ts(15), 900,
                       BASE_LAT + 0.02, BASE_LON + 0.02)
    snap = _problem_with(day_snapshot, {
        "orders": list(day.problem.orders) + [fresh]})
    broken = solution.model_copy(update={"routes": _route_replaced(
        solution, day.c1.id, _tail_stops(day, [day.x2, fresh]))})
    _expect_reassign_code(snap, broken, event, "REASSIGN_ORDERS")


def test_reassign_frozen_prefix_must_be_copied(day_snapshot, day) -> None:
    """Убранная посещённая остановка — перестроенный маршрут не принимается."""
    event, solution = _cancelled_plan(day)
    route = route_of(solution, day.c1.id)
    kept = [stop.model_copy(update={"sequence": index})
            for index, stop in enumerate(
                (s for s in route.stops if s.order_id != day.o1.id), start=1)]
    broken = solution.model_copy(update={
        "routes": _route_replaced(solution, day.c1.id, kept),
        "assignments": [a for a in solution.assignments
                        if a.order_id != day.o1.id],
    })
    _expect_reassign_code(day_snapshot, broken, event, "FROZEN_PREFIX")


def test_reassign_cancelled_order_must_leave_route(day_snapshot,
                                                   day) -> None:
    """Отменённая заявка осталась остановкой (без решения) — всё равно ошибка."""
    event, solution = _cancelled_plan(day)
    broken = solution.model_copy(update={"routes": _route_replaced(
        solution, day.c1.id, _tail_stops(day, [day.x1, day.x2]))})
    _expect_reassign_code(day_snapshot, broken, event, "REASSIGN_EVENT")


def test_reassign_survivors_are_free_window(day_snapshot, day) -> None:
    """Уцелевшие после отмены заявки — только FREE_WINDOW."""
    event, solution = _cancelled_plan(day)
    broken = solution.model_copy(update={"assignments": _assignments_with(
        solution, day.x2.id, {"reason_code": ReasonCode.OPTIMIZED})})
    _expect_reassign_code(day_snapshot, broken, event, "REASSIGN_EVENT")


def test_reassign_moved_order_needs_dispatcher_reason(day_snapshot,
                                                     day) -> None:
    """Перенесённая вручную заявка поясняется MANUAL_DISPATCHER."""
    event = manual_event(day.y1.id, day.c1.id)
    solution = solve_reassign(day.problem, day.matrix, event)
    broken = solution.model_copy(update={"assignments": _assignments_with(
        solution, day.y1.id, {"reason_code": ReasonCode.FREE_WINDOW})})
    _expect_reassign_code(day_snapshot, broken, event, "REASSIGN_EVENT")


def test_reassign_moved_order_must_stop_at_target(day_snapshot, day) -> None:
    """MANUAL_REASSIGN: заявка стоит в маршруте целевого представителя."""
    event = manual_event(day.y1.id, day.c1.id)
    solution = solve_reassign(day.problem, day.matrix, event)
    target = route_of(solution, day.c1.id)
    # Сняли перенесённую остановку — нумерацию правим, чтобы ловился именно
    # смысл события, а не порядок остановок.
    kept = [stop.model_copy(update={"sequence": index})
            for index, stop in enumerate(
                (s for s in target.stops if s.order_id != day.y1.id), start=1)]
    assignments = [
        a.model_copy(update={"courier_id": None, "route_id": None,
                             "reason_code": ReasonCode.NO_CAPACITY})
        if a.order_id == day.y1.id else a
        for a in solution.assignments
    ]
    broken = solution.model_copy(update={
        "routes": _route_replaced(solution, day.c1.id, kept),
        "assignments": assignments,
    })
    _expect_reassign_code(day_snapshot, broken, event, "REASSIGN_EVENT")


def test_reassign_rejects_decisions_outside_zone(day_snapshot, day) -> None:
    """Чужие заявки этот прогон не решает — решение вне зоны запрещено."""
    event, solution = _cancelled_plan(day)
    stray = solution.assignments[0].model_copy(
        update={"order_id": day.y1.id})
    broken = solution.model_copy(update={
        "assignments": list(solution.assignments) + [stray]})
    _expect_reassign_code(day_snapshot, broken, event, "ASSIGNMENTS_COVERAGE")


# --- события этапа B: отказы, автоперенос, задержка -------------------------

def _stops_after_head(day: Day, active, courier, orders) -> list:
    """Копируемое начало прочитанного маршрута + заданный хвост того же дня."""
    frozen, _ = split_frozen(day.problem, active)
    stops = build_stops(day.office, orders, day.matrix, day.problem.now,
                        courier.shift_end, frozen)
    assert stops is not None
    return stops


NEW_EVENT_PLANS = [
    (lambda d: order_refused_event(d.c1.id, d.x1.id), "order_refused"),
    (lambda d: courier_refused_event(d.c1.id), "courier_refused"),
    (lambda d: courier_refused_event(d.c2.id), "courier_refused_nothing_visited"),
    (lambda d: auto_event(d.c1.id, d.x1.id), "auto_after_timeout"),
    (lambda d: auto_event(d.c1.id, d.x1.id, by_timeout=None), "auto_on_request"),
    (lambda d: delay_event(d.c1.id, 1800), "courier_delayed"),
]


@pytest.mark.parametrize("factory", [f for f, _ in NEW_EVENT_PLANS],
                         ids=[name for _, name in NEW_EVENT_PLANS])
def test_reassign_new_event_plan_passes(day: Day, factory) -> None:
    """Решение расчётчика по каждому новому событию проходит правила Java."""
    event = factory(day)
    solution = solve_reassign(day.problem, day.matrix, event)
    _reassign(day_snapshot_of(day), solution, event)


def test_copied_route_of_unavailable_courier_passes(day: Day) -> None:
    """Недоступному представителю пишем только неизменяемую часть — это ок."""
    c1 = day.c1.model_copy(update={"is_available": False})
    snapshot = _problem_with(day_snapshot_of(day),
                             {"couriers": [c1, day.c2]})
    event = courier_refused_event(c1.id)
    solution = solve_reassign(snapshot.problem, day.matrix, event)
    _reassign(snapshot, solution, event)
    assert route_of(solution, c1.id).stops == day.active1.stops[:2]


def test_assigned_stop_of_unavailable_courier_is_rejected(day: Day) -> None:
    """Маршрут недоступного обязан состоять из неизменяемой части: вернули в
    него ASSIGNED-заявку — COURIER_UNAVAILABLE."""
    c1 = day.c1.model_copy(update={"is_available": False})
    snapshot = _problem_with(day_snapshot_of(day),
                             {"couriers": [c1, day.c2]})
    event = courier_refused_event(c1.id)
    solution = solve_reassign(snapshot.problem, day.matrix, event)
    broken = solution.model_copy(update={"routes": _route_replaced(
        solution, c1.id, _stops_after_head(day, day.active1, c1, [day.x2]))})
    _expect_reassign_code(snapshot, broken, event, "COURIER_UNAVAILABLE")


def test_courier_refused_with_visited_stops_must_keep_route(day: Day) -> None:
    """У отказавшегося есть посещённые встречи — перестроенный маршрут обязателен."""
    event = courier_refused_event(day.c1.id)
    solution = solve_reassign(day.problem, day.matrix, event)
    # Сняли маршрут C1 и решение по её посещённой встрече — покрытие зоны
    # сходится, а обязательного маршрута с началом C1 прогон не записал.
    broken = solution.model_copy(update={
        "routes": [r for r in solution.routes if r.courier_id != day.c1.id],
        "assignments": [a for a in solution.assignments
                        if a.order_id != day.o1.id],
    })
    _expect_reassign_code(day_snapshot_of(day), broken, event,
                          "REASSIGN_COURIERS")


def test_courier_refused_without_visited_stops_writes_no_route(day: Day) -> None:
    """Копировать нечего — отсутствующий маршрут C2 не ошибка прогона."""
    event = courier_refused_event(day.c2.id)
    solution = solve_reassign(day.problem, day.matrix, event)
    assert day.c2.id not in {r.courier_id for r in solution.routes}
    _reassign(day_snapshot_of(day), solution, event)


def test_order_refused_moved_order_needs_refusal_reason(day: Day) -> None:
    event = order_refused_event(day.c1.id, day.x1.id)
    solution = solve_reassign(day.problem, day.matrix, event)
    broken = solution.model_copy(update={"assignments": _assignments_with(
        solution, day.x1.id, {"reason_code": ReasonCode.FREE_WINDOW})})
    _expect_reassign_code(day_snapshot_of(day), broken, event, "REASSIGN_EVENT")


def test_courier_refused_unplaced_order_must_be_deferred(day: Day) -> None:
    """Отошедшему на день без места — DEFER_NEXT_DAY, а не NO_CAPACITY."""
    event = courier_refused_event(day.c1.id)
    solution = solve_reassign(day.problem, day.matrix, event)
    broken = solution.model_copy(update={"assignments": _assignments_with(
        solution, day.x1.id, {"courier_id": None, "route_id": None,
                             "reason_code": ReasonCode.NO_CAPACITY})})
    _expect_reassign_code(day_snapshot_of(day), broken, event, "REASSIGN_EVENT")


def test_auto_reason_must_follow_by_timeout(day: Day) -> None:
    """by_timeout=true -> AUTO_AFTER_TIMEOUT; переняли с другим кодом — ошибка."""
    event = auto_event(day.c1.id, day.x1.id, by_timeout=True)
    solution = solve_reassign(day.problem, day.matrix, event)
    broken = solution.model_copy(update={"assignments": _assignments_with(
        solution, day.x1.id,
        {"reason_code": ReasonCode.REASSIGNED_AFTER_REFUSAL})})
    _expect_reassign_code(day_snapshot_of(day), broken, event, "REASSIGN_EVENT")


def test_delayed_tail_order_must_not_change(day: Day) -> None:
    """Задержка меняет времена, но не порядок заявок в хвосте."""
    event = delay_event(day.c1.id, 1800)
    solution = solve_reassign(day.problem, day.matrix, event)
    broken = solution.model_copy(update={"routes": _route_replaced(
        solution, day.c1.id, _stops_after_head(day, day.active1, day.c1,
                                               [day.x2, day.x1]))})
    _expect_reassign_code(day_snapshot_of(day), broken, event, "REASSIGN_EVENT")


def test_delayed_tail_must_actually_start_later(day: Day) -> None:
    """Хвост без сдвига на delay_s — задержка не учтена."""
    event = delay_event(day.c1.id, 7200)
    solution = solve_reassign(day.problem, day.matrix, event)
    without_delay = _stops_after_head(day, day.active1, day.c1,
                                      [day.x1, day.x2])
    broken = solution.model_copy(update={
        "routes": _route_replaced(solution, day.c1.id, without_delay)})
    _expect_reassign_code(day_snapshot_of(day), broken, event, "REASSIGN_EVENT")


def test_delayed_survivors_stay_with_the_same_courier(day: Day) -> None:
    """При задержке заявки другим не переносим: FREE_WINDOW обязателен."""
    event = delay_event(day.c1.id, 1800)
    solution = solve_reassign(day.problem, day.matrix, event)
    broken = solution.model_copy(update={"assignments": _assignments_with(
        solution, day.x1.id, {"reason_code": ReasonCode.OPTIMIZED})})
    _expect_reassign_code(day_snapshot_of(day), broken, event, "REASSIGN_EVENT")

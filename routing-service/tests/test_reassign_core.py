"""app/core/reassign.py: снятие отменённой заявки и ручное переназначение.

День собран tests.factories той же матрицей, что у солверов и валидатора, плюс
прочитанный активный план: ActiveRoute из остановок готового маршрута и статусы
заявок. Копируемое начало корректно по построению, а каждый результат
перерасчёта проходит validate_solution с покрытием по зоне пересчёта.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from itertools import product
from typing import Optional, Sequence
from uuid import UUID, uuid4

import pytest
from pydantic import ValidationError

from app.core.model import (
    ActiveRoute, Algorithm, Courier, Office, Order, Problem, Route,
    SolverConfig, StopType,
)
from app.core.reassign import (
    ReassignEvent, ReassignEventType, ReassignInfeasible,
    ReassignNotImplemented, affected_couriers, frozen_prefix_len,
    reassign_client_cancelled, reassign_manual, reassign_zone, solve_reassign,
)
from app.core.time_matrix import HaversineMatrix, TravelTimeMatrix
from app.core.validator import validate_solution
from tests.factories import (
    BASE_LAT, BASE_LON, MONDAY, build_route, make_courier, make_office,
    make_order, ts,
)
from tests.random_problems import random_problem

PLAN_VERSION = 7


@dataclass
class Day:
    """Середина дня: o1 закрыта (COMPLETED), x1/x2 у C1, y1 у C2."""

    problem: Problem
    matrix: HaversineMatrix
    office: Office
    c1: Courier
    c2: Courier
    o1: Order
    x1: Order
    x2: Order
    y1: Order
    active1: ActiveRoute
    active2: ActiveRoute
    statuses: dict[UUID, str]


def build_day() -> Day:
    """День середины: o1 закрыта, x1/x2 у C1, y1 у C2 (матрица 40 км/ч)."""
    office = make_office()
    c1 = make_courier(office, "C1")
    c2 = make_courier(office, "C2")
    o1 = make_order("O1", ts(9), ts(9, 30), 900,
                    BASE_LAT + 0.0045, BASE_LON + 0.0045)
    x1 = make_order("X1", ts(10), ts(10, 30), 900,
                    BASE_LAT + 0.0090, BASE_LON + 0.0090)
    x2 = make_order("X2", ts(11), ts(11, 30), 900,
                    BASE_LAT - 0.0090, BASE_LON + 0.0045)
    y1 = make_order("Y1", ts(10), ts(12), 900,
                    BASE_LAT + 0.0045, BASE_LON - 0.0090)
    matrix = HaversineMatrix(40.0)
    active1 = ActiveRoute(
        route_id=uuid4(), courier_id=c1.id, plan_version=PLAN_VERSION,
        stops=build_route(c1, office, [o1, x1, x2], matrix, ts(8)).stops,
    )
    active2 = ActiveRoute(
        route_id=uuid4(), courier_id=c2.id, plan_version=PLAN_VERSION,
        stops=build_route(c2, office, [y1], matrix, ts(8)).stops,
    )
    statuses = {o1.id: "COMPLETED", x1.id: "ASSIGNED", x2.id: "ASSIGNED",
                y1.id: "ASSIGNED"}
    problem = Problem(
        plan_date=MONDAY,
        now=ts(9, 30),
        algorithm=Algorithm.GREEDY,
        config=SolverConfig(speed_kmh=40.0),
        offices=[office],
        couriers=[c1, c2],
        orders=[o1, x1, x2, y1],
        active_routes=[active1, active2],
        order_statuses=statuses,
    )
    return Day(problem=problem, matrix=matrix, office=office, c1=c1, c2=c2,
               o1=o1, x1=x1, x2=x2, y1=y1, active1=active1, active2=active2,
               statuses=statuses)


@pytest.fixture()
def day() -> Day:
    return build_day()


def cancel_event(courier_id: UUID, *order_ids: UUID) -> ReassignEvent:
    return ReassignEvent(type="CLIENT_CANCELLED", courier_id=str(courier_id),
                         order_ids=[str(oid) for oid in order_ids])


def manual_event(order_id: UUID, target_id: UUID,
            courier_id: Optional[UUID] = None) -> ReassignEvent:
    return ReassignEvent(type="MANUAL_REASSIGN",
                         order_ids=[str(order_id)],
                         courier_id=str(courier_id) if courier_id else None,
                         target_courier_id=str(target_id))


def route_of(solution, courier_id: UUID) -> Route:
    return next(r for r in solution.routes if r.courier_id == courier_id)


def stopped_orders(route: Route) -> list[UUID]:
    """Заявки маршрута без офисной остановки."""
    return [stop.order_id for stop in route.stops if stop.order_id is not None]


def _assert_valid(problem: Problem, matrix: TravelTimeMatrix, solution,
                  event: ReassignEvent,
                  *, cancelled: Sequence[UUID] = ()) -> set[UUID]:
    """Решение проходит валидатор, покрытие — ровно зона пересчёта."""
    dropped = (list(event.order_ids)
               if event.type == ReassignEventType.CLIENT_CANCELLED
               else list(cancelled))
    zone = reassign_zone(problem, cancelled=dropped,
                         couriers=affected_couriers(problem, event))
    assert validate_solution(problem, solution, matrix,
                             must_cover=zone) == []
    return zone


# --- разбор активного плана -------------------------------------------------

def test_frozen_prefix_stops_at_first_rebuildable(day: Day) -> None:
    """Офис и COMPLETED копируем, дальше хвост; решают статусы, не порядок."""
    assert frozen_prefix_len(day.active1.stops, day.statuses) == 2
    assert frozen_prefix_len(day.active2.stops, day.statuses) == 1
    # Пустые статусы (/assign) — ничего не копируем.
    assert frozen_prefix_len(day.active1.stops, {}) == 0


def test_zone_covers_only_affected_couriers(day: Day) -> None:
    assert reassign_zone(day.problem, couriers={day.c1.id}) == {day.x1.id,
                                                                day.x2.id}
    assert reassign_zone(day.problem) == {day.x1.id, day.x2.id, day.y1.id}
    assert reassign_zone(day.problem, cancelled=[day.x1.id],
                         couriers={day.c1.id}) == {day.x2.id}


def test_affected_couriers_includes_current_owner(day: Day) -> None:
    assert affected_couriers(day.problem,
                             manual_event(day.y1.id, day.c1.id)) == {day.c1.id,
                                                                day.c2.id}


# --- CLIENT_CANCELLED -------------------------------------------------------

def test_client_cancelled_drops_stop_and_rebuilds_tail(day: Day) -> None:
    event = cancel_event(day.c1.id, day.x1.id)
    solution = reassign_client_cancelled(day.problem, day.matrix, event)
    _assert_valid(day.problem, day.matrix, solution, event)

    route = route_of(solution, day.c1.id)
    assert stopped_orders(route) == [day.o1.id, day.x2.id]
    assert len(solution.routes) == 1
    decided = {a.order_id: a for a in solution.assignments}
    assert set(decided) == {day.x2.id}
    assert decided[day.x2.id].courier_id == day.c1.id
    # Отменённая заявка не попала ни в остановки, ни в решения.
    assert day.x1.id not in {stop.order_id for stop in route.stops}
    assert day.x1.id not in decided


def test_client_cancelled_copies_immutable_head(day: Day) -> None:
    event = cancel_event(day.c1.id, day.x1.id)
    solution = reassign_client_cancelled(day.problem, day.matrix, event)
    route = route_of(solution, day.c1.id)
    assert route.stops[:2] == day.active1.stops[:2]


def test_client_cancelled_tail_starts_after_last_kept_stop(day: Day) -> None:
    """Старт хвоста — max(now, отъезд последней неизменяемой) и то же место."""
    event = cancel_event(day.c1.id, day.x1.id)
    solution = reassign_client_cancelled(day.problem, day.matrix, event)
    route = route_of(solution, day.c1.id)
    head = day.active1.stops[1]              # COMPLETED o1 — точка старта
    tail_stop = route.stops[2]
    travel = day.matrix.travel_time_s(day.o1, day.x2)
    assert tail_stop.arrival_eta == max(day.problem.now,
                                        head.departure_eta) \
        + timedelta(seconds=travel)
    # Расстояние считается от последней неизменяемой остановки, не от офиса.
    assert tail_stop.distance_from_prev_m == day.matrix.distance_m(day.o1,
                                                                   day.x2)


def test_client_cancelled_two_orders_at_once(day: Day) -> None:
    event = cancel_event(day.c1.id, day.x1.id, day.x2.id)
    solution = reassign_client_cancelled(day.problem, day.matrix, event)
    _assert_valid(day.problem, day.matrix, solution, event)
    route = route_of(solution, day.c1.id)
    assert [stop.type for stop in route.stops] == [StopType.OFFICE,
                                                   StopType.ORDER]
    assert solution.assignments == []


def test_client_cancelled_other_courier_route_untouched(day: Day) -> None:
    """Чужой маршрут в этом прогоне не участвует — перестраивать нечего."""
    solution = reassign_client_cancelled(day.problem, day.matrix,
                                         cancel_event(day.c1.id, day.x1.id))
    assert [route.courier_id for route in solution.routes] == [day.c1.id]


def test_client_cancelled_order_not_on_route_is_infeasible(day: Day) -> None:
    with pytest.raises(ReassignInfeasible):
        reassign_client_cancelled(day.problem, day.matrix,
                                  cancel_event(day.c1.id, day.y1.id))


def test_client_cancelled_visited_order_is_infeasible(day: Day) -> None:
    """COMPLETED-встречу отменой не снимают — она остаётся в copied-начале."""
    with pytest.raises(ReassignInfeasible):
        reassign_client_cancelled(day.problem, day.matrix,
                                  cancel_event(day.c1.id, day.o1.id))


def test_client_cancelled_en_route_order_is_dropped(day: Day) -> None:
    """Заявка в пути ещё не посещена — снимается так же, как ASSIGNED."""
    problem = day.problem.model_copy(update={
        "order_statuses": {**day.statuses, day.x1.id: "ARRIVED"}})
    solution = reassign_client_cancelled(problem, day.matrix,
                                         cancel_event(day.c1.id, day.x1.id))
    route = route_of(solution, day.c1.id)
    assert day.x1.id not in {stop.order_id for stop in route.stops}


# --- MANUAL_REASSIGN --------------------------------------------------------

def test_manual_moves_order_into_target_tail(day: Day) -> None:
    event = manual_event(day.y1.id, day.c1.id, courier_id=day.c2.id)
    solution = reassign_manual(day.problem, day.matrix, event)
    _assert_valid(day.problem, day.matrix, solution, event)

    target = route_of(solution, day.c1.id)
    source = route_of(solution, day.c2.id)
    assert day.y1.id in {stop.order_id for stop in target.stops}
    assert [stop.type for stop in source.stops] == [StopType.OFFICE]
    decision = next(a for a in solution.assignments if a.order_id == day.y1.id)
    assert decision.courier_id == day.c1.id
    assert "по решению диспетчера" in decision.reason_text


def test_manual_copies_immutable_heads_of_both_routes(day: Day) -> None:
    solution = reassign_manual(day.problem, day.matrix,
                               manual_event(day.y1.id, day.c1.id))
    target = route_of(solution, day.c1.id)
    assert target.stops[:2] == day.active1.stops[:2]
    source = route_of(solution, day.c2.id)
    assert source.stops[:1] == day.active2.stops[:1]


def test_manual_keeps_survivors_of_both_tails(day: Day) -> None:
    event = manual_event(day.x2.id, day.c2.id)
    solution = reassign_manual(day.problem, day.matrix, event)
    zone = _assert_valid(day.problem, day.matrix, solution, event)
    assert zone == {day.x1.id, day.x2.id, day.y1.id}
    decided = {a.order_id: a for a in solution.assignments}
    assert set(decided) == zone
    # Уцелевшие заявки перестроенных хвостов остаются у своих исполнителей.
    assert decided[day.x1.id].courier_id == day.c1.id
    assert decided[day.y1.id].courier_id == day.c2.id


def test_manual_target_without_active_route(day: Day) -> None:
    """Без активного маршрута целевой начинается от офиса и времени запроса."""
    problem = day.problem.model_copy(update={"active_routes": [day.active1]})
    event = manual_event(day.x2.id, day.c2.id)
    solution = reassign_manual(problem, day.matrix, event)
    _assert_valid(problem, day.matrix, solution, event)
    route = route_of(solution, day.c2.id)
    assert route.stops[0].type == StopType.OFFICE
    assert route.stops[0].arrival_eta == problem.now
    assert stopped_orders(route) == [day.x2.id]


@pytest.mark.parametrize("status", ["COMPLETED", "IN_PROGRESS", "CANCELLED",
                                    "NEW"])
def test_manual_order_status_must_be_reassignable(day: Day,
                                                  status: str) -> None:
    problem = day.problem.model_copy(update={
        "order_statuses": {**day.statuses, day.y1.id: status}})
    with pytest.raises(ReassignInfeasible):
        reassign_manual(problem, day.matrix, manual_event(day.y1.id, day.c1.id))


def test_manual_to_the_same_courier_is_infeasible(day: Day) -> None:
    with pytest.raises(ReassignInfeasible):
        reassign_manual(day.problem, day.matrix, manual_event(day.x1.id, day.c1.id))


def test_manual_forbidden_pair_is_infeasible(day: Day) -> None:
    problem = day.problem.model_copy(
        update={"excluded_pairs": {(day.y1.id, day.c1.id)}})
    with pytest.raises(ReassignInfeasible):
        reassign_manual(problem, day.matrix, manual_event(day.y1.id, day.c1.id))


def test_manual_order_absent_from_active_plan_is_infeasible(day: Day) -> None:
    """NEW-заявка дня без активного маршрута — не предмет /reassign."""
    fresh = make_order("N1", ts(14), ts(15), 900,
                       BASE_LAT + 0.02, BASE_LON + 0.02)
    problem = day.problem.model_copy(
        update={"orders": [*day.problem.orders, fresh]})
    with pytest.raises(ReassignInfeasible):
        reassign_manual(problem, day.matrix, manual_event(fresh.id, day.c1.id))


def test_manual_unknown_order_is_infeasible(day: Day) -> None:
    with pytest.raises(ReassignInfeasible):
        reassign_manual(day.problem, day.matrix, manual_event(uuid4(), day.c1.id))


def test_manual_unavailable_target_is_infeasible(day: Day) -> None:
    c2 = day.c2.model_copy(update={"is_available": False})
    problem = day.problem.model_copy(update={"couriers": [day.c1, c2]})
    with pytest.raises(ReassignInfeasible):
        reassign_manual(problem, day.matrix, manual_event(day.x1.id, c2.id))


def test_manual_target_with_finished_shift_is_infeasible(day: Day) -> None:
    c2 = day.c2.model_copy(update={"shift_end": day.problem.now})
    problem = day.problem.model_copy(update={"couriers": [day.c1, c2]})
    with pytest.raises(ReassignInfeasible):
        reassign_manual(problem, day.matrix, manual_event(day.x1.id, c2.id))


def test_manual_without_place_in_tail_is_infeasible(day: Day) -> None:
    """Дальняя заявка в оставшееся время целевого не влезает."""
    far = make_order("FAR", ts(10), ts(10, 30), 900,
                     BASE_LAT + 0.30, BASE_LON + 0.30)
    active_far = day.active1.model_copy(update={"stops": build_route(
        day.c1, day.office, [day.o1, far], day.matrix, ts(8)).stops})
    c2 = day.c2.model_copy(
        update={"shift_end": day.problem.now + timedelta(minutes=20)})
    problem = day.problem.model_copy(update={
        "orders": [*day.problem.orders, far],
        "couriers": [day.c1, c2],
        "active_routes": [active_far, day.active2],
        "order_statuses": {**day.statuses, far.id: "ASSIGNED"},
    })
    with pytest.raises(ReassignInfeasible):
        reassign_manual(problem, day.matrix, manual_event(far.id, c2.id))


def test_manual_event_without_courier_id_uses_active_plan(day: Day) -> None:
    """courier_id в событии необязателен: прежний исполнитель берётся из плана."""
    solution = reassign_manual(day.problem, day.matrix,
                               manual_event(day.y1.id, day.c1.id))
    assert {route.courier_id for route in solution.routes} == {day.c1.id,
                                                               day.c2.id}


def test_manual_event_naming_other_courier_is_infeasible(day: Day) -> None:
    with pytest.raises(ReassignInfeasible):
        reassign_manual(day.problem, day.matrix,
                        manual_event(day.y1.id, day.c1.id, courier_id=day.c1.id))


# --- разбор типа события ----------------------------------------------------

def test_solve_reassign_dispatches(day: Day) -> None:
    cancelled = solve_reassign(day.problem, day.matrix,
                               cancel_event(day.c1.id, day.x1.id))
    assert [route.courier_id for route in cancelled.routes] == [day.c1.id]
    moved = solve_reassign(day.problem, day.matrix,
                           manual_event(day.y1.id, day.c1.id))
    assert {route.courier_id for route in moved.routes} == {day.c1.id,
                                                            day.c2.id}


def test_other_event_types_are_not_implemented(day: Day) -> None:
    """Типы приняты контрактом, но расчёт их ещё не делает — не молчим."""
    events = [
        ReassignEvent(type="COURIER_REFUSED", courier_id=str(day.c1.id)),
        ReassignEvent(type="COURIER_DELAYED", courier_id=str(day.c1.id),
                      delay_s=600),
        ReassignEvent(type="ORDER_REFUSED", courier_id=str(day.c1.id),
                      order_ids=[str(day.x1.id)]),
        ReassignEvent(type="AUTO_REASSIGN_REQUEST", courier_id=str(day.c1.id),
                      order_ids=[str(day.x1.id)], by_timeout=True),
    ]
    for event in events:
        with pytest.raises(ReassignNotImplemented):
            solve_reassign(day.problem, day.matrix, event)


# --- модель события ---------------------------------------------------------

def test_event_rejects_unknown_field() -> None:
    with pytest.raises(ValidationError):
        ReassignEvent(type="CLIENT_CANCELLED", courier_id=str(uuid4()),
                      order_ids=[str(uuid4())], extra_field=1)


def test_event_rejects_unknown_type() -> None:
    with pytest.raises(ValidationError):
        ReassignEvent(type="ORDER_MOVED", courier_id=str(uuid4()))


def test_manual_event_shape() -> None:
    ok = {"type": "MANUAL_REASSIGN", "order_ids": [str(uuid4())],
          "target_courier_id": str(uuid4())}
    ReassignEvent(**ok)
    with pytest.raises(ValidationError):
        ReassignEvent(**{**ok, "order_ids": [str(uuid4()), str(uuid4())]})
    with pytest.raises(ValidationError):
        ReassignEvent(**{**ok, "target_courier_id": None})


def test_cancelled_event_needs_courier_and_orders() -> None:
    with pytest.raises(ValidationError):
        ReassignEvent(type="CLIENT_CANCELLED", order_ids=[str(uuid4())])
    with pytest.raises(ValidationError):
        ReassignEvent(type="CLIENT_CANCELLED", courier_id=str(uuid4()))


def test_delay_fields_only_for_delay_events() -> None:
    with pytest.raises(ValidationError):
        ReassignEvent(type="CLIENT_CANCELLED", courier_id=str(uuid4()),
                      order_ids=[str(uuid4())], delay_s=600)
    with pytest.raises(ValidationError):
        ReassignEvent(type="MANUAL_REASSIGN", order_ids=[str(uuid4())],
                      target_courier_id=str(uuid4()), by_timeout=True)
    with pytest.raises(ValidationError):
        ReassignEvent(type="COURIER_DELAYED", courier_id=str(uuid4()))
    ReassignEvent(type="COURIER_DELAYED", courier_id=str(uuid4()),
                  delay_s=600, by_timeout=True)
    ReassignEvent(type="AUTO_REASSIGN_REQUEST", courier_id=str(uuid4()),
                  order_ids=[str(uuid4())], delay_s=600)


def test_target_courier_only_for_manual() -> None:
    with pytest.raises(ValidationError):
        ReassignEvent(type="CLIENT_CANCELLED", courier_id=str(uuid4()),
                      order_ids=[str(uuid4())],
                      target_courier_id=str(uuid4()))


# --- случайные сценарии -----------------------------------------------------

def _mid_day_plan(problem: Problem, solution) -> tuple[Problem, dict]:
    """Решение /assign -> активный план середины дня.

    now берём по средней остановке дня: всё, что к тому моменту уже началось,
    считается посещённым (COMPLETED) и копируется, остальное — пересобираемый
    хвост. Час генератора (начало смены) не подходил: перенос к представителю,
    у которого единственная встреча вечером, отказывал бы правомерно.
    """
    arrivals = sorted(
        stop.arrival_eta for route in solution.routes for stop in route.stops
        if stop.type == StopType.ORDER
    )
    assert arrivals
    now = arrivals[len(arrivals) // 2]
    statuses: dict[UUID, str] = {order.id: "NEW" for order in problem.orders}
    active: list[ActiveRoute] = []
    for route in solution.routes:
        for stop in route.stops:
            if stop.order_id is not None:
                statuses[stop.order_id] = (
                    "COMPLETED" if stop.arrival_eta <= now else "ASSIGNED"
                )
        active.append(ActiveRoute(
            route_id=route.id, courier_id=route.courier_id,
            plan_version=PLAN_VERSION, stops=route.stops,
        ))
    return (problem.model_copy(update={
        "now": now, "active_routes": active, "order_statuses": statuses,
    }), statuses)


FAST_CASES = list(product(range(1, 4), [(8, 2), (15, 3)]))


@pytest.mark.parametrize("seed,size", FAST_CASES)
def test_generated_client_cancelled_is_valid(seed: int,
                                             size: tuple[int, int]) -> None:
    """На случайных днях отмена даёт валидное решение с покрытием по зоне."""
    from app.core.greedy import GreedySolver

    problem = random_problem(seed, *size)
    matrix = HaversineMatrix(problem.config.speed_kmh)
    solution = GreedySolver().solve(problem, matrix)
    day, statuses = _mid_day_plan(problem, solution)
    stopped = [
        (route.courier_id, stop.order_id)
        for route in solution.routes for stop in route.stops
        if stop.type == StopType.ORDER
        and statuses[stop.order_id] == "ASSIGNED"
    ]
    assert stopped
    courier_id, order_id = stopped[len(stopped) // 2]
    event = cancel_event(courier_id, order_id)
    result = solve_reassign(day, matrix, event)
    zone = _assert_valid(day, matrix, result, event)
    assert order_id not in zone
    assert [route.courier_id for route in result.routes] == [courier_id]
    assert order_id not in {a.order_id for a in result.assignments}


# Дни с широкими окнами: в тесном дне из двух представителей перестановка
# чаще всего правомерно невозможна (её выполнимость показывают тесты выше).
MANUAL_CASES = list(product(range(1, 4), [(12, 3), (15, 4)]))


@pytest.mark.parametrize("seed,size", MANUAL_CASES)
def test_generated_manual_reassign_is_valid(seed: int,
                                            size: tuple[int, int]) -> None:
    """Каждая выполнимая перестановка случайного дня проходит валидатор."""
    from app.core.greedy import GreedySolver

    problem = random_problem(seed, *size, window_width="loose")
    matrix = HaversineMatrix(problem.config.speed_kmh)
    solution = GreedySolver().solve(problem, matrix)
    day, statuses = _mid_day_plan(problem, solution)
    movable = [
        stop.order_id for route in solution.routes for stop in route.stops
        if stop.type == StopType.ORDER
        and statuses[stop.order_id] == "ASSIGNED"
    ]
    assert movable
    moved = 0
    for order_id in movable:
        for courier in day.couriers:
            event = ReassignEvent(type="MANUAL_REASSIGN",
                                  order_ids=[str(order_id)],
                                  target_courier_id=str(courier.id))
            try:
                result = solve_reassign(day, matrix, event)
            except ReassignInfeasible as exc:
                assert str(exc).strip(), "отказ без объяснения"
                continue
            zone = _assert_valid(day, matrix, result, event)
            assert order_id in zone
            # Перенесённая заявка — у целевого, а не у прежнего исполнителя.
            decision = next(a for a in result.assignments
                            if a.order_id == order_id)
            assert decision.courier_id == courier.id
            # Маршруты появляются только у затронутых представителей.
            assert {route.courier_id for route in result.routes} == \
                affected_couriers(day, event)
            moved += 1
    assert moved, "в случайном дне не нашлось выполнимой перестановки"

"""Проверка готового решения в памяти по всем правилам Java InitialPlanValidator.

Java (backend .../planning/InitialPlanValidator.java) перечитывает записанный
план из БД и сверяет его с ответом Python. write_plan вызывает check_plan ДО
вставок: если план не проходит правила здесь, он не пройдёт и там, поэтому в
БД не уходит ничего заведомо отвергнутого. Каждое правило — свой код ошибки,
чтобы в ответе было видно, какое именно отклонилось.

Порядок проверок повторяет Java: сначала идентичность прогона (now/алгоритм/
дата), затем заявки и версии, отказы, причины, маршруты и остановки, метрики.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import TYPE_CHECKING, NoReturn
from uuid import UUID

from app.core.model import (
    ASSIGNED_REASONS,
    UNASSIGNED_REASONS,
    Assignment,
    Courier,
    Office,
    Order,
    Problem,
    Route,
    Solution,
    StopType,
)

if TYPE_CHECKING:
    from app.db.reading import Snapshot

# Границы CHECK на planning_run.metrics (миграция V2).
_INT32_MAX = 2_147_483_647


class PlanCheckError(Exception):
    """План не проходит правила Java; code — стабильный код ошибки."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _fail(code: str, message: str) -> NoReturn:
    raise PlanCheckError(code, message)


def check_plan(
    snapshot: "Snapshot",
    solution: Solution,
    request_now: datetime,
    algorithm: str,
) -> None:
    """Проверяет решение против среза дня; бросает PlanCheckError.

    request_now — now из тела запроса (Java: model_now обязан равняться ему
    ровно, с микросекундами), algorithm — строка запроса ("greedy").
    """
    problem = snapshot.problem
    _check_run_identity(problem, solution, request_now, algorithm)
    _check_metrics(solution)
    _check_orders(problem, solution, snapshot.order_versions)
    _check_assignments(problem, solution)
    _check_routes(problem, solution, request_now)


def _check_run_identity(
    problem: Problem,
    solution: Solution,
    request_now: datetime,
    algorithm: str,
) -> None:
    # Правило 1 (Java): run.model_now == request.now ровно (микросекунды).
    if request_now != problem.now:
        _fail(
            "MODEL_NOW",
            f"model_now задачи {problem.now!r} не равен now запроса "
            f"{request_now!r}",
        )
    # Алгоритм запроса, задачи и решения — один и тот же.
    if algorithm != problem.algorithm.value:
        _fail(
            "ALGORITHM",
            f"алгоритм запроса {algorithm!r} не равен алгоритму задачи "
            f"{problem.algorithm.value!r}",
        )
    if solution.algorithm != problem.algorithm:
        _fail(
            "ALGORITHM",
            f"алгоритм решения {solution.algorithm.value!r} не равен "
            f"алгоритму задачи {problem.algorithm.value!r}",
        )
    # Правило: каждый маршрут на дату плана.
    for route in solution.routes:
        if route.plan_date != problem.plan_date:
            _fail(
                "PLAN_DATE",
                f"маршрут {route.id} на дату {route.plan_date}, "
                f"а план на {problem.plan_date}",
            )


def _check_metrics(solution: Solution) -> None:
    # Метрики в модели — свойства из маршрутов, разойтись не могут; следим за
    # границами CHECK jsonb-метрик (0..2^31-1, целые).
    metrics = solution.metrics.model_dump()
    for name, value in metrics.items():
        if not isinstance(value, int) or not 0 <= value <= _INT32_MAX:
            _fail(
                "METRICS",
                f"метрика {name} = {value!r} вне границ 0..{_INT32_MAX}",
            )


def _check_orders(
    problem: Problem,
    solution: Solution,
    order_versions: dict[UUID, int],
) -> None:
    # Версии снимка обязаны покрывать ровно заявки задачи: из них берётся
    # assignment.source_order_version.
    order_ids = {order.id for order in problem.orders}
    if set(order_versions) != order_ids:
        missing = order_ids - set(order_versions)
        extra = set(order_versions) - order_ids
        _fail(
            "ORDER_VERSIONS",
            f"версии снимка не совпадают с заявками (нет версий: "
            f"{sorted(map(str, missing))}, лишних версий: "
            f"{sorted(map(str, extra))})",
        )
    # Правило 3: ровно одно решение по каждой заявке, ничего лишнего.
    decided: dict[UUID, int] = {}
    for assignment in solution.assignments:
        decided[assignment.order_id] = decided.get(assignment.order_id, 0) + 1
    wrong = sorted(
        str(oid) for oid in order_ids if decided.get(oid, 0) != 1
    )
    if wrong:
        _fail(
            "ASSIGNMENTS_COVERAGE",
            f"не по одному решению на заявку (заявки: {wrong}, "
            f"всего решений {len(solution.assignments)})",
        )
    unknown = sorted(
        str(a.order_id) for a in solution.assignments
        if a.order_id not in order_ids
    )
    if unknown:
        _fail(
            "ASSIGNMENTS_COVERAGE",
            f"решения по заявкам вне среза: {unknown}",
        )


def _check_assignments(problem: Problem, solution: Solution) -> None:
    couriers = {courier.id: courier for courier in problem.couriers}
    routes = {route.id: route for route in solution.routes}
    excluded = set(problem.excluded_pairs)
    for assignment in solution.assignments:
        _check_reason(assignment)
        if assignment.courier_id is None:
            continue
        # Правило 5: пару с ORDER_REFUSED назначать нельзя.
        if (assignment.order_id, assignment.courier_id) in excluded:
            _fail(
                "REFUSED_PAIR",
                f"заявка {assignment.order_id} назначена представителю "
                f"{assignment.courier_id} после отказа по этой паре",
            )
        courier = couriers.get(assignment.courier_id)
        if courier is None:
            _fail(
                "ROUTE_COURIER",
                f"назначение ссылкиется на неизвестного представителя "
                f"{assignment.courier_id}",
            )
        if not courier.is_available:
            _fail(
                "COURIER_UNAVAILABLE",
                f"представитель {courier.id} недоступен, но получил заявку",
            )
        # Правило 13: назначение ссылается на маршрут своего представителя.
        route = routes.get(assignment.route_id)  # type: ignore[arg-type]
        if route is None or route.courier_id != assignment.courier_id:
            _fail(
                "STOP_ASSIGNMENT_MATCH",
                f"назначение заявки {assignment.order_id} ссылается на "
                f"маршрут {assignment.route_id}, а не на маршрут своего "
                f"представителя",
            )
    # Правила 7/8 проверены в _check_reason; множества unassigned со строками
    # ответа сверяет write_plan (в БД уходят те же reason_code/reason_text).


def _check_reason(assignment: Assignment) -> None:
    # Правило 6: reason_text непустой (не только пробелы).
    if not assignment.reason_text.strip():
        _fail(
            "REASON_TEXT",
            f"у решения по заявке {assignment.order_id} пустой reason_text",
        )
    if assignment.courier_id is None:
        # Правило 7: неназначенная — только NO_CAPACITY/WINDOW_INFEASIBLE/
        # DEFER_NEXT_DAY.
        if assignment.reason_code not in UNASSIGNED_REASONS:
            _fail(
                "UNASSIGNED_REASON",
                f"неназначенная заявка {assignment.order_id} с причиной "
                f"{assignment.reason_code.value}",
            )
    else:
        # Правило 8: назначенная — только NEAREST/FREE_WINDOW/OPTIMIZED (...).
        if assignment.reason_code not in ASSIGNED_REASONS:
            _fail(
                "ASSIGNED_REASON",
                f"назначенная заявка {assignment.order_id} с причиной "
                f"{assignment.reason_code.value}",
            )


def _check_routes(
    problem: Problem, solution: Solution, request_now: datetime
) -> None:
    couriers = {courier.id: courier for courier in problem.couriers}
    offices = {office.id: office for office in problem.offices}
    orders = {order.id: order for order in problem.orders}
    seen_couriers: set[UUID] = set()
    seen_stop_orders: set[UUID] = set()
    for route in solution.routes:
        # Правило: пустые маршруты не пишем (в модели min_length=1, но
        # конструкция в обход валидатора сюда тоже попадает).
        if not route.stops:
            _fail("ROUTE_EMPTY", f"маршрут {route.id} без остановок")
        courier = couriers.get(route.courier_id)
        if courier is None:
            _fail(
                "ROUTE_COURIER",
                f"маршрут {route.id} на неизвестного представителя",
            )
        # Правило 9: один маршрут на представителя в прогоне.
        if route.courier_id in seen_couriers:
            _fail(
                "ROUTE_COURIER",
                f"представитель {route.courier_id} более чем в одном "
                f"маршруте прогона",
            )
        seen_couriers.add(route.courier_id)
        # Правила 6/9 Java: представитель доступен и смена ещё идёт.
        if not courier.is_available:
            _fail(
                "COURIER_UNAVAILABLE",
                f"маршрут {route.id} у недоступного представителя",
            )
        if courier.shift_end <= request_now:
            _fail(
                "COURIER_UNAVAILABLE",
                f"смена представителя {courier.id} закончилась к "
                f"{request_now}",
            )
        _check_route_stops(route, courier, offices, orders, problem,
                           seen_stop_orders)


def _check_route_stops(
    route: Route,
    courier: Courier,
    offices: dict[UUID, Office],
    orders: dict[UUID, Order],
    problem: Problem,
    seen_stop_orders: set[UUID],
) -> None:
    # Правило 11: нумерация 1..n без разрывов.
    for expected, stop in enumerate(route.stops, start=1):
        if stop.sequence != expected:
            _fail(
                "STOP_SEQUENCE",
                f"маршрут {route.id}: остановка #{stop.sequence} стоит на "
                f"месте {expected}",
            )
    # Правила 12: первая остановка — офис представителя, расстояние 0.
    first = route.stops[0]
    if first.type != StopType.OFFICE or first.distance_from_prev_m != 0:
        _fail(
            "FIRST_STOP_OFFICE",
            f"маршрут {route.id}: первая остановка не офис нулевого "
            f"расстояния",
        )
    if first.office_id != courier.office_id or first.office_id not in offices:
        _fail(
            "OFFICE_MATCH",
            f"маршрут {route.id}: офис {first.office_id} не офис "
            f"представителя {courier.id}",
        )
    # Правило 12: у офисной остановки нарушения окна нет.
    if first.window_violation_s != 0:
        _fail(
            "OFFICE_MATCH",
            f"маршрут {route.id}: у офисной остановки нарушение окна "
            f"{first.window_violation_s}",
        )
    # Правила 11/13/14: время по цепочке, окна, уникальность заявок.
    earliest_start = max(problem.now, courier.shift_start)
    previous_departure = first.departure_eta
    for index, stop in enumerate(route.stops):
        if index == 0:
            if stop.arrival_eta < earliest_start:
                _fail(
                    "STOP_TIME_ORDER",
                    f"маршрут {route.id}: старт {stop.arrival_eta} раньше "
                    f"начала смены/сейчас {earliest_start}",
                )
            continue
        if stop.arrival_eta < previous_departure:
            _fail(
                "STOP_TIME_ORDER",
                f"маршрут {route.id}: остановка #{stop.sequence} в "
                f"{stop.arrival_eta} раньше отправления предыдущей "
                f"({previous_departure})",
            )
        if stop.departure_eta > courier.shift_end:
            _fail(
                "STOP_SHIFT_END",
                f"маршрут {route.id}: отправление {stop.departure_eta} "
                f"после конца смены {courier.shift_end}",
            )
        previous_departure = stop.departure_eta
        if stop.type == StopType.OFFICE:
            continue
        order = orders.get(stop.order_id)  # type: ignore[arg-type]
        if order is None:
            _fail(
                "STOP_ASSIGNMENT_MATCH",
                f"маршрут {route.id}: остановка #{stop.sequence} на "
                f"неизвестную заявку",
            )
        # Правило 13: заявка не может быть в двух маршрутах.
        if order.id in seen_stop_orders:
            _fail(
                "STOP_ASSIGNMENT_MATCH",
                f"заявка {order.id} в нескольких маршрутах",
            )
        seen_stop_orders.add(order.id)
        # Правило 14: встреча стартует не раньше max(приезд, window_from) и
        # длится не меньше service_duration_s.
        meeting_start = max(stop.arrival_eta, order.window_from)
        min_departure = meeting_start + timedelta(
            seconds=order.service_duration_s)
        if stop.departure_eta < min_departure:
            _fail(
                "STOP_SERVICE_FIT",
                f"заявка {order.id}: отправление {stop.departure_eta} "
                f"раньше конца обслуживания {meeting_start}",
            )
        # Правило 14: нарушение окна пересчитывается из stop'а.
        violation = int(
            max((meeting_start - order.window_to).total_seconds(), 0)
        )
        if stop.window_violation_s != violation:
            _fail(
                "WINDOW_VIOLATION",
                f"заявка {order.id}: нарушение окна "
                f"{stop.window_violation_s}, ожидается {violation}",
            )

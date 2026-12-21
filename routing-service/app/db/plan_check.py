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
    FROZEN_STATUSES,
    REASSIGNABLE_STATUSES,
    UNASSIGNED_REASONS,
    ActiveRoute,
    Algorithm,
    Assignment,
    Courier,
    Office,
    Order,
    Problem,
    ReasonCode,
    Route,
    Solution,
    StopType,
)
from app.core.reassign import (
    ReassignEvent, ReassignEventType, active_route_for, event_day_left,
    event_excluded_pairs, frozen_prefix_len, moved_from_event_courier,
    reassign_expected_couriers, reassign_zone, run_couriers, split_frozen,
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
    *,
    run_type: str = "ASSIGN",
    event: ReassignEvent | None = None,
) -> None:
    """Проверяет решение против среза дня; бросает PlanCheckError.

    request_now — now из тела запроса (Java: model_now обязан равняться ему
    ровно, с микросекундами), algorithm — строка запроса ("greedy").

    run_type="REASSIGN" переключает правила на частичный перерасчёт: покрытие
    по зоне пересчёта, представители только затронутые, неизменяемое начало
    маршрута совпадает с прочитанным, событие согласно типу.
    """
    problem = snapshot.problem
    reassign = run_type == "REASSIGN"
    if reassign and event is None:
        _fail("EVENT_TYPE", "перераспределение без события")
    cancelled: list[UUID] = []
    zone = None
    if reassign and event is not None:
        cancelled = (list(event.order_ids)
                     if event.type == ReassignEventType.CLIENT_CANCELLED else [])
        # Зона — по всем, чей маршрут прогон переписал: названным событием и
        # тем, кто принял перенесённую заявку.
        zone = reassign_zone(problem, cancelled=cancelled,
                             couriers=run_couriers(problem, event,
                                                   solution.assignments))
    _check_run_identity(problem, solution, request_now, algorithm, reassign)
    _check_metrics(solution)
    _check_orders(problem, solution, snapshot.order_versions, zone)
    _check_assignments(problem, solution,
                       excluded=(set(problem.excluded_pairs)
                                 | (event_excluded_pairs(problem, event)
                                    if event is not None else set())))
    _check_routes(problem, solution, request_now, reassign)
    if reassign and event is not None:
        _check_reassign(problem, solution, event, zone or set())


def _check_run_identity(
    problem: Problem,
    solution: Solution,
    request_now: datetime,
    algorithm: str,
    reassign: bool = False,
) -> None:
    # Правило 1 (Java): run.model_now == request.now ровно (микросекунды).
    if request_now != problem.now:
        _fail(
            "MODEL_NOW",
            f"model_now задачи {problem.now!r} не равен now запроса "
            f"{request_now!r}",
        )
    if reassign:
        # Перерасчёт считается жадной вставкой, но метку алгоритма Java
        # сверяет с request.algorithm (PartialPlanService.activate): задача,
        # решение и маршруты помечены алгоритмом запроса.
        try:
            want = Algorithm(algorithm)
        except ValueError:
            _fail("ALGORITHM", f"неизвестный алгоритм запроса {algorithm!r}")
        for label, value in (("задачи", problem.algorithm),
                             ("решения", solution.algorithm)):
            if value != want:
                _fail(
                    "ALGORITHM",
                    f"алгоритм {label} {value.value!r} не равен алгоритму "
                    f"запроса {want.value!r}",
                )
        for route in solution.routes:
            if route.algorithm != want:
                _fail(
                    "ALGORITHM",
                    f"маршрут {route.id} помечен алгоритмом "
                    f"{route.algorithm.value!r}, ждём {want.value!r}",
                )
    else:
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
    zone: set[UUID] | None = None,
) -> None:
    # Версии снимка обязаны покрывать ровно заявки задачи: из них берётся
    # assignment.source_order_version. Для /reassign заявок дня больше, чем
    # решений, — проверяем зону пересчёта.
    order_ids = {order.id for order in problem.orders}
    frozen_on_routes: set[UUID] = set()
    if zone is not None:
        # Java требует решение на каждую ORDER-остановку записанного маршрута,
        # включая скопированное начало (COMPLETED/IN_PROGRESS).
        for route in solution.routes:
            for stop in route.stops:
                if stop.type == StopType.ORDER \
                        and stop.order_id is not None \
                        and problem.order_statuses.get(stop.order_id) \
                        in FROZEN_STATUSES:
                    frozen_on_routes.add(stop.order_id)
    covered = order_ids if zone is None else zone | frozen_on_routes
    missing = covered - set(order_versions)
    if missing or (zone is None and set(order_versions) != order_ids):
        extra = set() if zone is not None else set(order_versions) - order_ids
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
        str(oid) for oid in covered if decided.get(oid, 0) != 1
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
    if zone is not None:
        # Решений вне зоны и скопированного начала нет: чужие маршруты этим
        # прогоном не решаются.
        outside = sorted(
            str(a.order_id) for a in solution.assignments
            if a.order_id not in covered
        )
        if outside:
            _fail(
                "ASSIGNMENTS_COVERAGE",
                f"решения по заявкам вне зоны пересчёта: {outside}",
            )


def _check_assignments(
    problem: Problem, solution: Solution,
    excluded: set[tuple[UUID, UUID]] | None = None,
) -> None:
    couriers = {courier.id: courier for courier in problem.couriers}
    routes = {route.id: route for route in solution.routes}
    # Отказы из business_event плюс запрет самого события: перенесённую заявку
    # нельзя вернуть тому, от кого её уводят.
    excluded_pairs = set(problem.excluded_pairs) | (excluded or set())
    for assignment in solution.assignments:
        _check_reason(assignment)
        if assignment.courier_id is None:
            continue
        # Неизменяемая часть маршрута остаётся за прежним исполнителем:
        # отказы и доступность дня к ней не применяются (как в Java).
        frozen = problem.order_statuses.get(assignment.order_id) \
            in FROZEN_STATUSES
        # Правило 5: пару с ORDER_REFUSED назначать нельзя.
        if not frozen \
                and (assignment.order_id, assignment.courier_id) in excluded_pairs:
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
        if not frozen and not courier.is_available:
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
        # Правило 8: назначенная — один из кодов назначения ASSIGNED_REASONS
        # (NEAREST/FREE_WINDOW/OPTIMIZED и три кода перераспределения).
        if assignment.reason_code not in ASSIGNED_REASONS:
            _fail(
                "ASSIGNED_REASON",
                f"назначенная заявка {assignment.order_id} с причиной "
                f"{assignment.reason_code.value}",
            )


def _check_routes(
    problem: Problem, solution: Solution, request_now: datetime,
    reassign: bool = False,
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
        # Перераспределение допускает исключение: отошедшему на день пишем
        # только неизменяемую часть — отобранное у него не отвергается.
        frozen_len = (frozen_prefix_len(route.stops, problem.order_statuses)
                      if reassign else 0)
        copied_only = reassign and frozen_len == len(route.stops)
        if not courier.is_available and not copied_only:
            _fail(
                "COURIER_UNAVAILABLE",
                f"маршрут {route.id} у недоступного представителя",
            )
        if courier.shift_end <= request_now and not copied_only:
            _fail(
                "COURIER_UNAVAILABLE",
                f"смена представителя {courier.id} закончилась к "
                f"{request_now}",
            )
        if copied_only and any(
                stop.order_id is not None
                and problem.order_statuses.get(stop.order_id)
                in REASSIGNABLE_STATUSES
                for stop in route.stops):
            _fail(
                "COURIER_UNAVAILABLE",
                f"маршрут {route.id} недоступного представителя везёт "
                f"не начатые им заявки",
            )
        _check_route_stops(route, courier, offices, orders, problem,
                           seen_stop_orders, frozen_len)


def _check_route_stops(
    route: Route,
    courier: Courier,
    offices: dict[UUID, Office],
    orders: dict[UUID, Order],
    problem: Problem,
    seen_stop_orders: set[UUID],
    frozen_len: int = 0,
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
            # Копированное начало /reassign: офис стоит во времени утра,
            # «не раньше сейчас» к нему не применяется.
            if frozen_len == 0 and stop.arrival_eta < earliest_start:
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
        # Скопированное начало /reassign: его время пришло из прочитанного
        # плана, к текущей смене оно уже не применимо.
        if index >= frozen_len and stop.departure_eta > courier.shift_end:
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


def _check_reassign(problem: Problem, solution: Solution,
                    event: ReassignEvent, zone: set[UUID]) -> None:
    """Правила частичного перерасчёта: кого трогаем, что копируем, чем поясняем.

    Правила ASSIGN (покрытие, остановки, окна) уже отработали; здесь только то,
    чего у первоначального плана нет: затронутые представители, совпадение
    копируемого начала с прочитанным активным маршрутом и смысл события.
    """
    # Обязаны перестроить — затронутых событием; вправе — и тех, кто принял
    # перенесённую заявку: их маршруты прогон переписывает целиком.
    expected = reassign_expected_couriers(problem, event)
    allowed = expected | run_couriers(problem, event, solution.assignments)
    written = {route.courier_id for route in solution.routes}
    if not written <= allowed:
        _fail(
            "REASSIGN_COURIERS",
            f"маршруты записаны представителям "
            f"{sorted(map(str, written - allowed))}, событие их не касалось",
        )
    if not expected <= written:
        _fail(
            "REASSIGN_COURIERS",
            "затронутый представитель не получил перестроенный маршрут: "
            + ", ".join(sorted(map(str, expected - written))),
        )
    # В маршрутах — только заявки активного плана и заявки события.
    planned = {
        stop.order_id for active in problem.active_routes for stop in active.stops
        if stop.order_id is not None
    } | set(event.order_ids)
    for route in solution.routes:
        for stop in route.stops:
            if stop.type == StopType.ORDER and stop.order_id not in planned:
                _fail(
                    "REASSIGN_ORDERS",
                    f"маршрут {route.id}: заявка {stop.order_id} не стоит в "
                    f"активном плане и не названа событием",
                )
    # Неизменяемое начало перестроенного маршрута обязано совпадать с тем, что
    # прочитали из активного плана, — иначе переносится посещённая встреча.
    active_by_courier: dict[UUID, ActiveRoute] = {
        active.courier_id: active for active in problem.active_routes
    }
    for route in solution.routes:
        active = active_by_courier.get(route.courier_id)
        if active is None:
            continue
        copied_stops = [stop for stop, _ in split_frozen(problem, active)[0]]
        if route.stops[:len(copied_stops)] != copied_stops:
            _fail(
                "FROZEN_PREFIX",
                f"маршрут {route.id}: начало из {len(copied_stops)} "
                f"неизменяемых остановок не совпадает с прочитанным активным "
                f"маршрутом",
            )
    cancelled = set(event.order_ids)
    if event.type == ReassignEventType.CLIENT_CANCELLED:
        left = sorted(
            str(stop.order_id) for route in solution.routes
            for stop in route.stops
            if stop.order_id in cancelled
        )
        decided = sorted(
            str(a.order_id) for a in solution.assignments
            if a.order_id in cancelled
        )
        if left or decided:
            _fail(
                "REASSIGN_EVENT",
                f"отменённые заявки остались в плане (остановки: {left}, "
                f"решения: {decided})",
            )
        for assignment in solution.assignments:
            if assignment.reason_code != ReasonCode.FREE_WINDOW:
                _fail(
                    "REASSIGN_EVENT",
                    f"заявка {assignment.order_id} после отмены помечена "
                    f"{assignment.reason_code.value}, ждём FREE_WINDOW",
                )
    if event.type == ReassignEventType.MANUAL_REASSIGN:
        order_id = event.order_ids[0]
        target = event.target_courier_id
        assert target is not None  # проверяет модель события
        stopped = any(
            route.courier_id == target
            and any(stop.order_id == order_id for stop in route.stops)
            for route in solution.routes
        )
        decision = next(
            (a for a in solution.assignments if a.order_id == order_id), None
        )
        if not stopped or decision is None or decision.courier_id != target \
                or decision.reason_code != ReasonCode.MANUAL_DISPATCHER:
            _fail(
                "REASSIGN_EVENT",
                f"заявка {order_id} не перенесена к {target} решением "
                f"диспетчера (MANUAL_DISPATCHER)",
            )
        if order_id not in zone:
            _fail(
                "REASSIGN_EVENT",
                f"переносимая заявка {order_id} вне зоны пересчёта",
            )
    if event.type in (ReassignEventType.ORDER_REFUSED,
                      ReassignEventType.COURIER_REFUSED,
                      ReassignEventType.AUTO_REASSIGN_REQUEST):
        _check_moved(problem, solution, event)
    if event.type == ReassignEventType.COURIER_DELAYED:
        _check_delayed(problem, solution, event)


def _check_moved(problem: Problem, solution: Solution,
                 event: ReassignEvent) -> None:
    """Судьба заявок, ушедших от event.courier_id: к кому и чем пояснены.

    Для COURIER_REFUSED и недоступного AUTO_REASSIGN_REQUEST это весь его
    перераспределяемый хвост (он ушёл на день), для остальных — только
    названные событием заявки.
    """
    expected_code = {
        ReassignEventType.AUTO_REASSIGN_REQUEST: (
            ReasonCode.AUTO_AFTER_TIMEOUT if event.by_timeout
            else ReasonCode.REASSIGNED_AFTER_REFUSAL),
    }.get(event.type, ReasonCode.REASSIGNED_AFTER_REFUSAL)
    unassigned_codes = (
        {ReasonCode.DEFER_NEXT_DAY} if event_day_left(problem, event)
        else {ReasonCode.NO_CAPACITY, ReasonCode.WINDOW_INFEASIBLE})
    by_order = {assignment.order_id: assignment
                for assignment in solution.assignments}
    moved = moved_from_event_courier(problem, event)
    for order_id in sorted(moved, key=str):
        on_source = any(
            route.courier_id == event.courier_id
            and any(stop.order_id == order_id for stop in route.stops)
            for route in solution.routes
        )
        if on_source:
            _fail(
                "REASSIGN_EVENT",
                f"заявка {order_id} осталась в маршруте представителя "
                f"{event.courier_id}, от которого её уводят",
            )
        decision = by_order.get(order_id)
        if decision is None:
            _fail(
                "REASSIGN_EVENT",
                f"у снятой с маршрута заявки {order_id} нет решения прогона",
            )
        if decision.courier_id is None:
            if decision.reason_code not in unassigned_codes:
                _fail(
                    "REASSIGN_EVENT",
                    f"заявка {order_id} без места помечена "
                    f"{decision.reason_code.value}, ждём "
                    f"{sorted(code.value for code in unassigned_codes)}",
                )
            continue
        if decision.courier_id == event.courier_id:
            _fail(
                "REASSIGN_EVENT",
                f"заявка {order_id} вернулась представителю "
                f"{event.courier_id}, от которого её уводят",
            )
        if decision.reason_code != expected_code:
            _fail(
                "REASSIGN_EVENT",
                f"перенятая заявка {order_id} помечена "
                f"{decision.reason_code.value}, ждём {expected_code.value}",
            )


def _check_delayed(problem: Problem, solution: Solution,
                   event: ReassignEvent) -> None:
    """Задержка: исполнитель тот же, порядок хвоста прежний, старт хвоста на
    delay_s позже отъезда с последней неизменяемой остановки."""
    courier_id = event.courier_id
    active = active_route_for(problem, courier_id)  # type: ignore[arg-type]
    if active is None:
        return
    route = next(r for r in solution.routes if r.courier_id == courier_id)
    frozen, tail = split_frozen(problem, active)
    if [stop.order_id for stop in route.stops[len(frozen):]] \
            != [order.id for order in tail]:
        _fail(
            "REASSIGN_EVENT",
            "задержка переставила заявки в хвосте: ждём тот же порядок, что "
            "в прочитанном маршруте",
        )
    delay_s = event.delay_s or 0
    if frozen and len(route.stops) > len(frozen):
        first = route.stops[len(frozen)]
        latest = max(problem.now, frozen[-1][0].departure_eta)
        if first.arrival_eta < latest + timedelta(seconds=delay_s):
            _fail(
                "REASSIGN_EVENT",
                f"задержка {delay_s} с не сдвинула старт хвоста: "
                f"{first.arrival_eta} раньше {latest} + {delay_s} с",
            )
    for order in tail:
        decision = next(
            (a for a in solution.assignments if a.order_id == order.id), None
        )
        if decision is None or decision.courier_id != courier_id \
                or decision.reason_code != ReasonCode.FREE_WINDOW:
            _fail(
                "REASSIGN_EVENT",
                f"заявка {order.id} при задержке осталась без решения "
                f"прежнего представителя (FREE_WINDOW)",
            )

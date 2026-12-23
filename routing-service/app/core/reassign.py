"""Частичное перераспределение дня (POST /reassign) на тех же Solution/Route.

Правило перестроения (docs/backend-python.md, `POST /reassign`): перестроенный
маршрут пишется целиком — неизменяемая часть (офис и остановки заявок
COMPLETED и IN_PROGRESS) копируется дословно, остальное (ASSIGNED, EN_ROUTE,
ARRIVED) пересобирается; время старта хвоста — max(now, отъезд с последней
неизменяемой остановки), место старта — эта остановка. Отсюда и старт «из
середины дня» без нового типа остановки POSITION: позицией курьера считается
последняя неизменяемая остановка.

Все шесть типов события из контракта: CLIENT_CANCELLED и MANUAL_REASSIGN
(этап A), ORDER_REFUSED, COURIER_REFUSED, AUTO_REASSIGN_REQUEST и
COURIER_DELAYED (этап B). Общая для переносов между представителями часть —
`_relocate`: заявки раздаются по возрастанию window_to лучшей вставкой, а
причина «некуда» берётся та же, что у /assign (app/core.common).
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from math import ceil
from time import perf_counter
from typing import Collection, Optional, Sequence
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.common import (
    FrozenStop, available as _available,
    earliest_arrival as _earliest_arrival,
    infeasible_text as _infeasible_text,
    no_candidates_text as _no_candidates_text,
    shift_full_text as _shift_full_text, build_stops,
)
from app.core.greedy import Insert, try_insert_order
from app.core.model import (
    ActiveRoute,
    Algorithm,
    Assignment,
    Courier,
    FROZEN_STATUSES,
    Office,
    Order,
    Problem,
    REASSIGNABLE_STATUSES,
    ReasonCode,
    Route,
    RouteStop,
    Solution,
    StopType,
)
from app.core.time_matrix import SupportsLatLon, TravelTimeMatrix


class ReassignEventType(str, enum.Enum):
    """Шесть типов события из контракта."""

    CLIENT_CANCELLED = "CLIENT_CANCELLED"
    ORDER_REFUSED = "ORDER_REFUSED"
    COURIER_REFUSED = "COURIER_REFUSED"
    COURIER_DELAYED = "COURIER_DELAYED"
    AUTO_REASSIGN_REQUEST = "AUTO_REASSIGN_REQUEST"
    MANUAL_REASSIGN = "MANUAL_REASSIGN"


class ReassignInfeasible(Exception):
    """Перераспределение невозможно; ответ 422 INFEASIBLE, БД не тронута."""


class ReassignEvent(BaseModel):
    """Поле event тела /reassign; лишние поля — 400 (extra="forbid").

    delay_s сдвигает старт хвоста при COURIER_DELAYED; by_timeout говорит,
    что AUTO_REASSIGN_REQUEST запустил истёкший дедлайн, — по ней выбирается
    reason_code перенесённой заявки.
    """

    model_config = ConfigDict(extra="forbid")

    type: ReassignEventType
    courier_id: Optional[UUID] = None
    order_ids: list[UUID] = Field(default_factory=list)
    target_courier_id: Optional[UUID] = None
    delay_s: Optional[int] = Field(default=None, gt=0)
    by_timeout: Optional[bool] = None

    @model_validator(mode="after")
    def _fields_match_type(self) -> "ReassignEvent":
        kind = self.type
        if kind == ReassignEventType.MANUAL_REASSIGN:
            if len(self.order_ids) != 1 or self.target_courier_id is None:
                raise ValueError(
                    "MANUAL_REASSIGN требует ровно одну заявку и "
                    "target_courier_id"
                )
        elif kind == ReassignEventType.COURIER_REFUSED:
            if self.courier_id is None:
                raise ValueError("COURIER_REFUSED требует courier_id")
        elif kind == ReassignEventType.COURIER_DELAYED:
            if self.courier_id is None or self.delay_s is None:
                raise ValueError("COURIER_DELAYED требует courier_id и delay_s")
        elif kind in (ReassignEventType.CLIENT_CANCELLED,
                      ReassignEventType.ORDER_REFUSED,
                      ReassignEventType.AUTO_REASSIGN_REQUEST):
            if self.courier_id is None or not self.order_ids:
                raise ValueError(
                    f"{kind.value} требует courier_id и непустые order_ids"
                )
        if kind != ReassignEventType.MANUAL_REASSIGN \
                and self.target_courier_id is not None:
            raise ValueError("target_courier_id задаёт только MANUAL_REASSIGN")
        if kind not in (ReassignEventType.COURIER_DELAYED,
                        ReassignEventType.AUTO_REASSIGN_REQUEST) \
                and (self.delay_s is not None
                     or self.by_timeout is not None):
            raise ValueError("delay_s и by_timeout относятся к задержке")
        return self


# --- разбор активного плана -------------------------------------------------

def frozen_prefix_len(stops: Sequence[RouteStop],
                      order_statuses: dict[UUID, str]) -> int:
    """Длина копируемого начала маршрута: офис и посещённые/начатые встречи.

    После первой пересобираемой остановки всё считается хвостом — переносить
    встречу, вставшую за перестроенной, нельзя, а другого порядка данные не
    дают. Пустые статусы (/assign) — ноль неизменяемых остановок.
    """
    if not order_statuses:
        return 0
    count = 0
    for stop in stops:
        if stop.type == StopType.OFFICE:
            count += 1
        elif stop.order_id is not None \
                and order_statuses.get(stop.order_id) in FROZEN_STATUSES:
            count += 1
        else:
            break
    return count


def split_frozen(problem: Problem, route: ActiveRoute,
                 *, drop: Collection[UUID] = ()
                 ) -> tuple[list[FrozenStop], list[Order]]:
    """(неизменяемое начало, пересобираемый хвост) прочитанного маршрута.

    Снятые событием (drop) и заявки вне перераспределяемых статусов
    (CANCELLED, RESCHEDULED, NEW) из маршрута уходят; после снятой остановки
    хвостом считается всё остальное — сдвигать copied-остановки за удалённой
    точкой нельзя.
    """
    offices = {office.id: office for office in problem.offices}
    orders = {order.id: order for order in problem.orders}
    statuses = problem.order_statuses
    frozen: list[FrozenStop] = []
    tail: list[Order] = []
    tail_started = False
    for stop in route.stops:
        if stop.type == StopType.OFFICE and not tail_started:
            office: Optional[SupportsLatLon] = offices.get(
                stop.office_id)  # type: ignore[arg-type]
            if office is not None:
                frozen.append((stop.model_copy(), office))
            continue
        order = orders.get(stop.order_id) if stop.order_id is not None else None
        status = statuses.get(order.id) if order is not None else None
        if order is None or order.id in drop or status not in (
                FROZEN_STATUSES | REASSIGNABLE_STATUSES):
            tail_started = True  # точку снимаем — дальше только хвост
            continue
        if status in FROZEN_STATUSES and not tail_started:
            frozen.append((stop.model_copy(), order))
            continue
        tail_started = True
        tail.append(order)
    return frozen, tail


def active_route_for(problem: Problem, courier_id: UUID) -> Optional[ActiveRoute]:
    return next(
        (route for route in problem.active_routes
         if route.courier_id == courier_id),
        None,
    )


def current_owner(problem: Problem, order_id: UUID) -> Optional[UUID]:
    """Курьер, у которого заявка стоит в активном плане."""
    for route in problem.active_routes:
        if any(stop.order_id == order_id for stop in route.stops):
            return route.courier_id
    return None


def affected_couriers(problem: Problem, event: ReassignEvent) -> set[UUID]:
    """Представители, чьи маршруты перестраивает этот прогон."""
    ids: set[UUID | None] = {event.courier_id, event.target_courier_id}
    if event.type == ReassignEventType.MANUAL_REASSIGN:
        # Прежний исполнитель участвует, даже если событием не назван: его
        # маршрут перестраивается без заявки.
        ids.add(current_owner(problem, event.order_ids[0]))
    return {courier_id for courier_id in ids if courier_id is not None}


def reassign_zone(problem: Problem, *, cancelled: Collection[UUID] = (),
                  couriers: Optional[Collection[UUID]] = None) -> set[UUID]:
    """Заявки, решение по которым принимает этот прогон.

    Это пересобираемые остановки активных маршрутов затронутых представителей
    (ASSIGNED, EN_ROUTE, ARRIVED) минус снятые событием. Чужие маршруты
    прогоном не решаются, поэтому без couriers зона осталась бы по всему дню.
    """
    zone: set[UUID] = set()
    for route in problem.active_routes:
        if couriers is not None and route.courier_id not in couriers:
            continue
        for stop in route.stops:
            if stop.order_id is not None \
                    and problem.order_statuses.get(
                        stop.order_id) in REASSIGNABLE_STATUSES:
                zone.add(stop.order_id)
    return zone - set(cancelled)


def event_excluded_pairs(
        problem: Problem, event: ReassignEvent) -> set[tuple[UUID, UUID]]:
    """Пары (заявка, представитель), которые запрещает само событие.

    Отказы из business_event уже лежат в problem.excluded_pairs; здесь то,
    чего в БД ещё нет: переносимая заявка не возвращается тому, от кого её
    уводят (ORDER_REFUSED, COURIER_REFUSED, AUTO_REASSIGN_REQUEST).
    """
    courier_id = event.courier_id
    if courier_id is None or event.type not in (
            ReassignEventType.ORDER_REFUSED,
            ReassignEventType.COURIER_REFUSED,
            ReassignEventType.AUTO_REASSIGN_REQUEST):
        return set()
    return {(order_id, courier_id) for order_id in event.order_ids}


def run_couriers(problem: Problem, event: ReassignEvent,
                 assignments: Sequence[Assignment]) -> set[UUID]:
    """Чьи маршруты перестраивает прогон: названные событием плюс получившие
    чужую заявку.

    Представитель, принявший чужую заявку, тоже переписывает маршрут целиком,
    поэтому его хвост попадает в зону пересчёта — иначе его перестроенные
    остановки остались бы без решений этого прогона.
    """
    received = {
        assignment.courier_id for assignment in assignments
        if assignment.courier_id is not None
        and current_owner(problem, assignment.order_id) != assignment.courier_id
    }
    return affected_couriers(problem, event) | received


def event_day_left(problem: Problem, event: ReassignEvent) -> bool:
    """Ушёл ли event.courier_id на весь день и новых заявок не берёт.

    COURIER_REFUSED — всегда; AUTO_REASSIGN_REQUEST — только если представитель
    и правда недоступен. Таким раздаём и неназванные событием встречи его
    маршрута: оставить их за ушедшим нельзя.
    """
    courier_id = event.courier_id
    if courier_id is None:
        return False
    if event.type == ReassignEventType.COURIER_REFUSED:
        return True
    if event.type == ReassignEventType.AUTO_REASSIGN_REQUEST:
        courier = next((c for c in problem.couriers if c.id == courier_id),
                       None)
        return courier is not None and not courier.is_available
    return False


def moved_from_event_courier(problem: Problem,
                             event: ReassignEvent) -> set[UUID]:
    """Заявки, которые прогон снимает с активного маршрута event.courier_id."""
    if event.type == ReassignEventType.COURIER_DELAYED \
            or event.courier_id is None:
        return set()
    if not event_day_left(problem, event):
        return set(event.order_ids)
    active = active_route_for(problem, event.courier_id)
    if active is None:
        return set(event.order_ids)
    return {stop.order_id for stop in active.stops
            if stop.order_id is not None
            and problem.order_statuses.get(stop.order_id)
            in REASSIGNABLE_STATUSES}


def refused_keeps_route(problem: Problem, courier_id: UUID) -> bool:
    """Есть ли в неизменяемой части его маршрута посещённые или начатые встречи.

    Отказавшийся на день новых заявок не получает, но своё уже отработанное
    остаётся: если ORDER-остановок в copied-части нет, писать ему нечего —
    прежний маршрут снимает Java.
    """
    active = active_route_for(problem, courier_id)
    if active is None:
        return False
    return any(stop.type == StopType.ORDER
               for stop, _ in split_frozen(problem, active)[0])


def reassign_expected_couriers(problem: Problem,
                               event: ReassignEvent) -> set[UUID]:
    """Кому прогон обязан записать перестроенный маршрут.

    Отошедший на день обязан им быть, только если в неизменяемой части его
    маршрута есть посещённые или начатые встречи: писать нечего — не пишем.
    При ручной передаче последней заявки прежнему исполнителю тоже нечего
    писать — его прежний маршрут только деактивируется.
    """
    expected = affected_couriers(problem, event)
    courier_id = event.courier_id
    if courier_id is not None and event_day_left(problem, event) \
            and not refused_keeps_route(problem, courier_id):
        expected.discard(courier_id)
    if event.type == ReassignEventType.MANUAL_REASSIGN \
            and not manual_source_keeps_route(problem, event):
        source_id = (current_owner(problem, event.order_ids[0])
                     if event.order_ids else None)
        if source_id is not None:
            expected.discard(source_id)
    return expected


# --- расчёт -----------------------------------------------------------------

def _courier(problem: Problem, courier_id: Optional[UUID],
             what: str) -> Courier:
    courier = next((c for c in problem.couriers if c.id == courier_id), None)
    if courier is None:
        raise ReassignInfeasible(f"{what}: представителя {courier_id} нет в дне")
    return courier


def _office_of(problem: Problem, courier: Courier) -> Office:
    office = next((o for o in problem.offices if o.id == courier.office_id),
                  None)
    if office is None:
        raise ReassignInfeasible(
            f"офис {courier.office_id} представителя {courier.id} не найден"
        )
    return office


def _active_route(problem: Problem, courier_id: UUID, what: str) -> ActiveRoute:
    route = active_route_for(problem, courier_id)
    if route is None:
        raise ReassignInfeasible(f"{what}: активного маршрута нет")
    return route


def _stop_of(route: Route, order_id: UUID) -> RouteStop:
    return next(stop for stop in route.stops if stop.order_id == order_id)


def _window_tail(stop: RouteStop) -> str:
    return (
        f"окно нарушено на {ceil(stop.window_violation_s / 60)} мин"
        if stop.window_violation_s else "окно соблюдено"
    )


def _carry_assignment(order: Order, courier: Courier, route: Route, *,
                      code: ReasonCode = ReasonCode.FREE_WINDOW,
                      note: str = "заявка в перестроенном хвосте маршрута",
                      ) -> Assignment:
    """Заявка перестроенного хвоста: исполнитель прежний, место новое."""
    return Assignment(
        order_id=order.id, courier_id=courier.id, route_id=route.id,
        reason_code=code,
        reason_text=(
            f"{order.client_name} ({order.address}): {courier.name}, {note}, "
            f"{_window_tail(_stop_of(route, order.id))}"
        ),
    )


def _frozen_assignments(problem: Problem, route: Route,
                        frozen: Sequence[FrozenStop]) -> list[Assignment]:
    """Решения по ORDER-остановкам неизменяемой части маршрута.

    Java PartialPlanService требует решение на каждую ORDER-остановку
    записанного маршрута (seen == decisions.keySet()), включая посещённые и
    начатые встречи: исполнитель и маршрут у них прежние.
    """
    courier = next((c for c in problem.couriers if c.id == route.courier_id),
                   None)
    if courier is None:
        return []
    orders = {order.id: order for order in problem.orders}
    result: list[Assignment] = []
    for stop, _ in frozen:
        if stop.type != StopType.ORDER or stop.order_id is None:
            continue
        order = orders.get(stop.order_id)
        if order is None:
            continue
        result.append(_carry_assignment(
            order, courier, route,
            note="посещённая или начатая встреча, неизменяемая часть маршрута"))
    return result


def manual_source_keeps_route(problem: Problem, event: ReassignEvent) -> bool:
    """Останется ли у прежнего исполнителя хоть одна заявка после передачи.

    Если от его маршрута остаётся только офис, новый маршрут не пишем: Java
    деактивирует прежний подтверждённый маршрут, новых строк нет.
    """
    if event.type != ReassignEventType.MANUAL_REASSIGN or not event.order_ids:
        return True
    focus = event.order_ids[0]
    from_id = current_owner(problem, focus)
    if from_id is None:
        return True
    active = active_route_for(problem, from_id)
    if active is None:
        return False
    frozen, tail = split_frozen(problem, active, drop={focus})
    return any(stop.type == StopType.ORDER for stop, _ in frozen) or bool(tail)


def _defer_text(order: Order, why: str) -> str:
    """DEFER_NEXT_DAY: Python только сообщает причину, день сдвигает Java."""
    return f"{order.client_name} ({order.address}): перенос на следующий день: {why}"


def reassign_client_cancelled(problem: Problem, matrix: TravelTimeMatrix,
                              event: ReassignEvent) -> Solution:
    """Снять отменённые заявки и перестроить хвост их представителя."""
    started = perf_counter()
    courier = _courier(problem, event.courier_id, "отмена заявки")
    active = _active_route(problem, courier.id, "отмена заявки")
    on_route = {stop.order_id for stop in active.stops
                if stop.order_id is not None}
    missing = [str(oid) for oid in event.order_ids if oid not in on_route]
    if missing:
        raise ReassignInfeasible(
            "отменённых заявок нет в активном маршруте представителя: "
            + ", ".join(missing)
        )
    for order_id in event.order_ids:
        status = problem.order_statuses.get(order_id)
        if status not in REASSIGNABLE_STATUSES:
            raise ReassignInfeasible(
                f"заявка {order_id} в статусе {status}: посещённую, начатую и "
                f"снятую встречу перерасчётом не отменяют"
            )
    frozen, tail = split_frozen(problem, active, drop=set(event.order_ids))
    stops = build_stops(_office_of(problem, courier), tail, matrix,
                        problem.now, courier.shift_end, frozen)
    if stops is None:
        raise ReassignInfeasible(
            f"хвост маршрута представителя {courier.id} не помещается до "
            f"конца смены"
        )
    algorithm = problem.algorithm
    route = Route(
        id=uuid4(), courier_id=courier.id, plan_date=problem.plan_date,
        algorithm=algorithm, stops=stops,
    )
    assignments = _frozen_assignments(problem, route, frozen)
    assignments += [_carry_assignment(order, courier, route) for order in tail]
    return Solution(
        algorithm=algorithm, routes=[route], assignments=assignments,
        solve_time_ms=int((perf_counter() - started) * 1000),
    )


def reassign_manual(problem: Problem, matrix: TravelTimeMatrix,
                    event: ReassignEvent) -> Solution:
    """Поставить заявку в хвост маршрута целевого представителя."""
    started = perf_counter()
    order_id = event.order_ids[0]
    target_id = event.target_courier_id
    order = next((o for o in problem.orders if o.id == order_id), None)
    if order is None:
        raise ReassignInfeasible(f"заявки {order_id} нет в дне плана")
    status = problem.order_statuses.get(order_id)
    if status not in REASSIGNABLE_STATUSES:
        raise ReassignInfeasible(
            f"заявка в статусе {status}: начатые, завершённые и снятые "
            f"встречи не переносят"
        )
    from_id = current_owner(problem, order_id)
    if from_id is None:
        raise ReassignInfeasible(
            f"заявки {order_id} нет ни в одном активном маршруте"
        )
    if event.courier_id is not None and event.courier_id != from_id:
        raise ReassignInfeasible(
            "заявка назначена другому представителю, чем указано в событии"
        )
    if from_id == target_id:
        raise ReassignInfeasible("заявка уже в маршруте целевого представителя")
    if (order_id, target_id) in set(problem.excluded_pairs):
        raise ReassignInfeasible(
            "пара заявка/представитель запрещена отказом от заявки"
        )
    target = _courier(problem, target_id, "ручное переназначение")
    if not target.is_available or target.shift_end <= problem.now:
        raise ReassignInfeasible(
            f"представитель {target.id} недоступен к {problem.now}"
        )
    source = _courier(problem, from_id, "прежний исполнитель заявки")

    # Целевой маршрут: копируем его неизменяемое начало и вставляем заявку в
    # лучшее место хвоста. Своего активного маршрута у целевого может не быть
    # — тогда маршрут начинается от офиса.
    active_target = active_route_for(problem, target.id)
    if active_target is None:
        frozen_target: list[FrozenStop] = []
        tail_target: list[Order] = []
    else:
        frozen_target, tail_target = split_frozen(problem, active_target)
    insert = try_insert_order(
        order, target, _office_of(problem, target), tail_target, matrix,
        problem.now, frozen_target,
    )
    if insert is None:
        raise ReassignInfeasible(
            f"в хвосте маршрута представителя {target.id} нет места для "
            f"заявки до конца смены"
        )
    algorithm = problem.algorithm
    route_target = Route(
        id=uuid4(), courier_id=target.id, plan_date=problem.plan_date,
        algorithm=algorithm, stops=insert.stops,
    )

    # Прежний исполнитель остаётся без заявки; его хвост пересобирается целиком.
    active_source = _active_route(problem, source.id, "прежний исполнитель")
    frozen_source, tail_source = split_frozen(problem, active_source,
                                              drop={order_id})
    stops_source = build_stops(_office_of(problem, source), tail_source,
                               matrix, problem.now, source.shift_end,
                               frozen_source)
    if stops_source is None:
        raise ReassignInfeasible(
            f"хвост маршрута представителя {source.id} не помещается до конца "
            f"смены"
        )
    # Пустой маршрут после передачи последней заявки только деактивируется:
    # новых строк route/assignment для прежнего исполнителя не пишем.
    route_source: Optional[Route] = None
    if any(stop.type == StopType.ORDER for stop in stops_source):
        route_source = Route(
            id=uuid4(), courier_id=source.id, plan_date=problem.plan_date,
            algorithm=algorithm, stops=stops_source,
        )

    moved = _stop_of(route_target, order_id)
    assignments = _frozen_assignments(problem, route_target, frozen_target)
    assignments.append(Assignment(
        order_id=order.id, courier_id=target.id, route_id=route_target.id,
        reason_code=ReasonCode.MANUAL_DISPATCHER,
        reason_text=(
            f"{order.client_name} ({order.address}): {target.name} по решению "
            f"диспетчера, +{round(insert.extra_time_s / 60)} мин к маршруту, "
            f"{_window_tail(moved)}"
        ),
    ))
    assignments += [_carry_assignment(o, target, route_target)
                    for o in tail_target]
    routes = [route_target]
    if route_source is not None:
        routes.append(route_source)
        assignments += _frozen_assignments(problem, route_source, frozen_source)
        assignments += [_carry_assignment(o, source, route_source)
                        for o in tail_source]
    return Solution(
        algorithm=algorithm, routes=routes, assignments=assignments,
        solve_time_ms=int((perf_counter() - started) * 1000),
    )


# --- перенос заявок между представителями -----------------------------------

@dataclass
class _State:
    """Перестраиваемый маршрут одного представителя по ходу прогона.

    tail и stops обновляются на каждой вставке: заявка сдвигает последующие
    точки, поэтому хвост пересчитывается целиком (см. try_insert_order).
    """

    courier: Courier
    frozen: list[FrozenStop]
    tail: list[Order]
    stops: list[RouteStop]
    algorithm: Algorithm
    moved: set[UUID] = field(default_factory=set)
    notes: dict[UUID, str] = field(default_factory=dict)

    def route(self, plan_date: date) -> Route:
        return Route(id=uuid4(), courier_id=self.courier.id,
                     plan_date=plan_date, algorithm=self.algorithm,
                     stops=self.stops)


@dataclass(frozen=True)
class _Unplaced:
    """Заявка, которой не нашлось места в этом прогоне."""

    order: Order
    code: ReasonCode
    text: str


def _state_of(problem: Problem, matrix: TravelTimeMatrix, courier: Courier,
              *, drop: Collection[UUID] = (), delay_s: int = 0,
              ) -> Optional[_State]:
    """Состояние представителя: copied-начало из его активного маршрута и
    пересобранный хвост. None — если хвост не помещается до конца смены.

    Старт хвоста: max(now, отъезд с последней неизменяемой остановки), плюс
    delay_s для задержки представителю.
    """
    active = active_route_for(problem, courier.id)
    if active is None:
        frozen: list[FrozenStop] = []
        tail: list[Order] = []
    else:
        frozen, tail = split_frozen(problem, active, drop=drop)
    first = frozen[-1][0].departure_eta if frozen else problem.now
    start = max(problem.now, first) + timedelta(seconds=delay_s)
    stops = build_stops(_office_of(problem, courier), tail, matrix, start,
                        courier.shift_end, frozen)
    if stops is None:
        return None
    return _State(courier=courier, frozen=frozen, tail=list(tail), stops=stops,
                  algorithm=problem.algorithm)


def _subjects_on_route(problem: Problem, event: ReassignEvent,
                       active: ActiveRoute, what: str) -> list[Order]:
    """Заявки события: они стоят в активном маршруте и ещё не начаты.

    Порядок обработки — по возрастанию window_to (при равенстве по id), как у
    жадина /assign: узкие окна разбираем первыми.
    """
    on_route = {stop.order_id for stop in active.stops
                if stop.order_id is not None}
    missing = [str(oid) for oid in event.order_ids if oid not in on_route]
    if missing:
        raise ReassignInfeasible(
            f"{what}: заявок нет в активном маршруте представителя: "
            + ", ".join(missing)
        )
    orders = {order.id: order for order in problem.orders}
    subjects: list[Order] = []
    for order_id in event.order_ids:
        status = problem.order_statuses.get(order_id)
        if status not in REASSIGNABLE_STATUSES:
            raise ReassignInfeasible(
                f"{what}: заявка {order_id} в статусе {status} — начатые, "
                f"завершённые и снятые встречи не переносят"
            )
        order = orders.get(order_id)
        if order is None:
            raise ReassignInfeasible(f"{what}: заявки {order_id} нет в дне плана")
        subjects.append(order)
    return sorted(subjects, key=lambda o: (o.window_to, str(o.id)))


def _relocate(problem: Problem, matrix: TravelTimeMatrix,
              pool: dict[UUID, _State], taken: set[UUID],
              subjects: Sequence[Order], *,
              unavailable: Collection[UUID],
              excluded: Collection[tuple[UUID, UUID]],
              note: str, defer: bool) -> list[_Unplaced]:
    """Раздать заявки доступным представителям лучшей вставкой.

    Причины «некуда» — те же, что у /assign: некому назначать — NO_CAPACITY,
    никто не доезжает вовремя — WINDOW_INFEASIBLE, не влезло в смены —
    NO_CAPACITY. При defer=True (представитель отошёл на весь день) вместо
    этого DEFER_NEXT_DAY: Java сама перенесёт заявку на завтра.

    В pool и taken добавляются получившие: их маршруты прогон переписывает
    целиком, поэтому их хвосты попадают в зону пересчёта.
    """
    offices = {office.id: office for office in problem.offices}
    now = problem.now
    unplaced: list[_Unplaced] = []
    for order in subjects:
        candidates = [
            courier for courier in problem.couriers
            if _available(courier, now) and courier.id not in unavailable
            and (order.id, courier.id) not in excluded
        ]
        if not candidates:
            unplaced.append(_deferred(order, "не осталось доступных представителей")
                            if defer else
                            _Unplaced(order, ReasonCode.NO_CAPACITY,
                                      _no_candidates_text(order)))
            continue
        earliest = _earliest_arrival(order, candidates, offices, matrix, now)
        if earliest is None or earliest > order.window_to:
            unplaced.append(_deferred(order, "ближайший представитель приедет "
                                             "позже конца окна") if defer else
                            _Unplaced(order, ReasonCode.WINDOW_INFEASIBLE,
                                      _infeasible_text(order, earliest)))
            continue
        best_courier: Optional[Courier] = None
        best_insert: Optional[Insert] = None
        for courier in candidates:
            state = pool.get(courier.id) or _state_of(problem, matrix, courier)
            if state is None:
                continue  # его маршрут и так вне смены — вставлять некуда
            insert = try_insert_order(order, courier,
                                      offices[courier.office_id], state.tail,
                                      matrix, now, state.frozen)
            if insert is None:
                continue
            if best_insert is None or insert.cost_s < best_insert.cost_s:
                best_courier, best_insert = courier, insert
        if best_courier is None or best_insert is None:
            unplaced.append(_deferred(order, "не помещается ни в одну "
                                             "оставшуюся смену") if defer else
                            _Unplaced(order, ReasonCode.NO_CAPACITY,
                                      _shift_full_text(order)))
            continue
        state = pool.get(best_courier.id)
        if state is None:
            state = _state_of(problem, matrix, best_courier)
            assert state is not None  # вставка в него удалась выше
            pool[best_courier.id] = state
        state.tail.insert(best_insert.index - 1, order)
        state.stops = best_insert.stops
        state.moved.add(order.id)
        state.notes[order.id] = (
            f"{note}, +{round(best_insert.extra_time_s / 60)} мин к маршруту"
        )
        taken.add(best_courier.id)
    return unplaced


def _deferred(order: Order, why: str) -> _Unplaced:
    return _Unplaced(order, ReasonCode.DEFER_NEXT_DAY, _defer_text(order, why))


def _solution_of(problem: Problem, pool: dict[UUID, _State], taken: set[UUID],
                 unplaced: Sequence[_Unplaced], *, reason: ReasonCode,
                 started: float) -> Solution:
    """Маршруты перестроенных представителей и решения по зоне пересчёта."""
    routes: list[Route] = []
    assignments: list[Assignment] = []
    for courier_id in sorted(taken, key=str):
        state = pool[courier_id]
        route = state.route(problem.plan_date)
        routes.append(route)
        assignments.extend(_frozen_assignments(problem, route, state.frozen))
        for order in state.tail:
            assignments.append(_carry_assignment(
                order, state.courier, route,
                code=reason if order.id in state.moved else ReasonCode.FREE_WINDOW,
                note=state.notes.get(
                    order.id, "заявка в перестроенном хвосте маршрута"),
            ))
    assignments.extend(
        Assignment(order_id=item.order.id, reason_code=item.code,
                   reason_text=item.text)
        for item in sorted(unplaced, key=lambda u: str(u.order.id))
    )
    return Solution(
        algorithm=problem.algorithm, routes=routes, assignments=assignments,
        solve_time_ms=int((perf_counter() - started) * 1000),
    )


def _rest_on_route(problem: Problem, active: ActiveRoute,
                   chosen: Sequence[Order]) -> list[Order]:
    """Не названные событием перераспределяемые остановки прочитанного маршрута."""
    orders = {order.id: order for order in problem.orders}
    skip = {order.id for order in chosen}
    return sorted(
        (orders[stop.order_id] for stop in active.stops
         if stop.order_id is not None and stop.order_id not in skip
         and stop.order_id in orders
         and problem.order_statuses.get(stop.order_id)
         in REASSIGNABLE_STATUSES),
        key=lambda o: (o.window_to, str(o.id)),
    )


def _move_from(problem: Problem, matrix: TravelTimeMatrix,
               event: ReassignEvent, *, what: str, reason: ReasonCode,
               note: str, day_left: bool) -> Solution:
    """Заявки уходят от event.courier_id, его маршрут пересобирается без них.

    Общий путь ORDER_REFUSED, COURIER_REFUSED и AUTO_REASSIGN_REQUEST.
    Ушедшему на день (day_left) забираем и неназванные встречи, а пишем ему
    только неизменяемую часть — новых заявок он не берёт, и без посещённых
    встреч писать ему нечего.
    """
    started = perf_counter()
    courier = _courier(problem, event.courier_id, what)
    active = _active_route(problem, courier.id, what)
    subjects = list(_subjects_on_route(problem, event, active, what))
    if day_left:
        subjects += _rest_on_route(problem, active, subjects)
    chosen = {order.id for order in subjects}
    pool: dict[UUID, _State] = {}
    taken: set[UUID] = set()
    if day_left:
        frozen, _ = split_frozen(problem, active, drop=chosen)
        frozen_stops = [stop for stop, _ in frozen]
        if any(stop.type == StopType.ORDER for stop in frozen_stops):
            pool[courier.id] = _State(courier=courier, frozen=frozen, tail=[],
                                      stops=frozen_stops,
                                      algorithm=problem.algorithm)
            taken.add(courier.id)
    else:
        state = _state_of(problem, matrix, courier, drop=chosen)
        if state is None:
            raise ReassignInfeasible(
                f"{what}: хвост маршрута представителя {courier.id} без этих "
                f"заявок не помещается до конца смены"
            )
        pool[courier.id] = state
        taken.add(courier.id)
    unplaced = _relocate(
        problem, matrix, pool, taken, subjects,
        unavailable={courier.id} if day_left else set(),
        excluded=(set(problem.excluded_pairs)
                  | event_excluded_pairs(problem, event)
                  | {(order.id, courier.id) for order in subjects}),
        note=note, defer=day_left,
    )
    return _solution_of(problem, pool, taken, unplaced, reason=reason,
                        started=started)


def reassign_order_refused(problem: Problem, matrix: TravelTimeMatrix,
                           event: ReassignEvent) -> Solution:
    """Отказ от заявки: снять с маршрута отказавшегося и вставить другому.

    Пара (заявка, отказавшийся) запрещена; остальные его заявки остаются у
    него. Не нашлось места — NO_CAPACITY или WINDOW_INFEASIBLE, как в /assign.
    """
    return _move_from(problem, matrix, event, what="отказ от заявки",
                      reason=ReasonCode.REASSIGNED_AFTER_REFUSAL,
                      note="перенята после отказа представителя",
                      day_left=False)


def reassign_auto(problem: Problem, matrix: TravelTimeMatrix,
                  event: ReassignEvent) -> Solution:
    """AUTO_REASSIGN_REQUEST: заявки уходят от названного представителя.

    by_timeout — перераспределение запустил истёкший дедлайн (AUTO_AFTER_TIMEOUT),
    иначе это кнопка диспетчера (REASSIGNED_AFTER_REFUSAL). Если представитель
    недоступен, он ушёл на день: уходят и его неназванные встречи, а без места
    заявка уходит на завтра.
    """
    _courier(problem, event.courier_id, "автоперенос заявок")
    by_timeout = bool(event.by_timeout)
    return _move_from(
        problem, matrix, event, what="автоперенос заявок",
        reason=(ReasonCode.AUTO_AFTER_TIMEOUT if by_timeout
                else ReasonCode.REASSIGNED_AFTER_REFUSAL),
        note=("перенята автоматически: истекло 10 минут без решения"
              if by_timeout else "перенята по запросу перераспределения"),
        day_left=event_day_left(problem, event),
    )


def reassign_courier_refused(problem: Problem, matrix: TravelTimeMatrix,
                             event: ReassignEvent) -> Solution:
    """Отказ представителя на день: его заявки разбирают другие.

    Представитель считается недоступным на весь прогон независимо от
    is_available в БД (Java этот флаг пока не пишет). Его неизменяемая часть
    остаётся: если в ней есть посещённые или начатые встречи, ему пишется
    маршрут только из них, иначе маршрут не пишется вовсе. Без места заявка
    уходит на завтра (DEFER_NEXT_DAY).
    """
    return _move_from(problem, matrix, event, what="отказ представителя",
                      reason=ReasonCode.REASSIGNED_AFTER_REFUSAL,
                      note="перенята после отказа представителя",
                      day_left=True)


def reassign_courier_delayed(problem: Problem, matrix: TravelTimeMatrix,
                             event: ReassignEvent) -> Solution:
    """Задержка представителю: тот же порядок хвоста, старт хвоста на delay_s
    позже. Заявки другим при задержке не переносим.
    """
    started = perf_counter()
    courier = _courier(problem, event.courier_id, "задержка представителю")
    _active_route(problem, courier.id, "задержка представителю")
    state = _state_of(problem, matrix, courier, delay_s=event.delay_s or 0)
    if state is None:
        raise ReassignInfeasible(
            f"задержка {event.delay_s} с: хвост маршрута представителя "
            f"{courier.id} не помещается до конца смены"
        )
    return _solution_of(problem, {courier.id: state}, {courier.id}, [],
                        reason=ReasonCode.FREE_WINDOW, started=started)


def solve_reassign(problem: Problem, matrix: TravelTimeMatrix,
                   event: ReassignEvent) -> Solution:
    """Расчёт по типу события; все шесть типов контракта рассчитаны."""
    handlers = {
        ReassignEventType.CLIENT_CANCELLED: reassign_client_cancelled,
        ReassignEventType.MANUAL_REASSIGN: reassign_manual,
        ReassignEventType.ORDER_REFUSED: reassign_order_refused,
        ReassignEventType.COURIER_REFUSED: reassign_courier_refused,
        ReassignEventType.COURIER_DELAYED: reassign_courier_delayed,
        ReassignEventType.AUTO_REASSIGN_REQUEST: reassign_auto,
    }
    return handlers[event.type](problem, matrix, event)

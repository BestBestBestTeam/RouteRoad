"""Частичное перераспределение дня (POST /reassign) на тех же Solution/Route.

Правило перестроения (docs/backend-python.md, `POST /reassign`): перестроенный
маршрут пишется целиком — неизменяемая часть (офис и остановки заявок
COMPLETED и IN_PROGRESS) копируется дословно, остальное (ASSIGNED, EN_ROUTE,
ARRIVED) пересобирается; время старта хвоста — max(now, отъезд с последней
неизменяемой остановки), место старта — эта остановка. Отсюда и старт «из
середины дня» без нового типа остановки POSITION: позицией курьера считается
последняя неизменяемая остановка.

Этап A рассчитывает CLIENT_CANCELLED и MANUAL_REASSIGN; остальные типы события
приняты контрактом и возвращают ReassignNotImplemented.
"""
from __future__ import annotations

import enum
from math import ceil
from time import perf_counter
from typing import Collection, Optional, Sequence
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.core.common import FrozenStop, build_stops
from app.core.greedy import try_insert_order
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


class ReassignNotImplemented(Exception):
    """Тип события есть в контракте, но расчёт его ещё не делает (этап A)."""


class ReassignEvent(BaseModel):
    """Поле event тела /reassign; лишние поля — 400 (extra="forbid").

    delay_s и by_timeout относятся к задержке представителю
    (COURIER_DELAYED/AUTO_REASSIGN_REQUEST) и ждут ответа Java.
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


def _carry_assignment(order: Order, courier: Courier, route: Route) -> Assignment:
    """Заявка перестроенного хвоста: исполнитель прежний, место новое."""
    return Assignment(
        order_id=order.id, courier_id=courier.id, route_id=route.id,
        reason_code=ReasonCode.FREE_WINDOW,
        reason_text=(
            f"{order.client_name} ({order.address}): {courier.name}, "
            f"заявка в перестроенном хвосте маршрута, "
            f"{_window_tail(_stop_of(route, order.id))}"
        ),
    )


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
    route = Route(
        id=uuid4(), courier_id=courier.id, plan_date=problem.plan_date,
        algorithm=Algorithm.GREEDY, stops=stops,
    )
    return Solution(
        algorithm=Algorithm.GREEDY, routes=[route],
        assignments=[_carry_assignment(order, courier, route) for order in tail],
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
    route_target = Route(
        id=uuid4(), courier_id=target.id, plan_date=problem.plan_date,
        algorithm=Algorithm.GREEDY, stops=insert.stops,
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
    route_source = Route(
        id=uuid4(), courier_id=source.id, plan_date=problem.plan_date,
        algorithm=Algorithm.GREEDY, stops=stops_source,
    )

    moved = _stop_of(route_target, order_id)
    assignments = [Assignment(
        order_id=order.id, courier_id=target.id, route_id=route_target.id,
        reason_code=ReasonCode.MANUAL_DISPATCHER,
        reason_text=(
            f"{order.client_name} ({order.address}): {target.name} по решению "
            f"диспетчера, +{round(insert.extra_time_s / 60)} мин к маршруту, "
            f"{_window_tail(moved)}"
        ),
    )]
    assignments += [_carry_assignment(o, target, route_target)
                    for o in tail_target]
    assignments += [_carry_assignment(o, source, route_source)
                    for o in tail_source]
    return Solution(
        algorithm=Algorithm.GREEDY, routes=[route_target, route_source],
        assignments=assignments,
        solve_time_ms=int((perf_counter() - started) * 1000),
    )


def solve_reassign(problem: Problem, matrix: TravelTimeMatrix,
                   event: ReassignEvent) -> Solution:
    """Расчёт по типу события; неизвестные этапу A типы — ReassignNotImplemented."""
    if event.type == ReassignEventType.CLIENT_CANCELLED:
        return reassign_client_cancelled(problem, matrix, event)
    if event.type == ReassignEventType.MANUAL_REASSIGN:
        return reassign_manual(problem, matrix, event)
    raise ReassignNotImplemented(
        f"событие {event.type.value} на этом этапе не рассчитывается"
    )

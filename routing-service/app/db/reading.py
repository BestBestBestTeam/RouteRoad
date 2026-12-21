"""Чтение из общей БД: срез рабочего дня, команда планирования, сохранённый план.

Все функции читают и не пишут. Срез дня (`load_snapshot`) собирается в одной
транзакции REPEATABLE READ READ ONLY, чтобы заявки, представители и отказы
соответствовали одному моменту. Подключение должно быть без открытой
транзакции — функция управляет ею сама.
"""
from __future__ import annotations

import math
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Collection, Iterator, Sequence
from uuid import UUID

from psycopg import Connection

from app.core.common import DISPLAY_TZ
from app.core.model import (
    ActiveRoute,
    Algorithm,
    Courier,
    CourierPosition,
    Office,
    Order,
    Problem,
    RouteStop,
    SolverConfig,
    StopType,
    WindowMode,
)

# Статусы дня, которые принимает /reassign: заявка может быть в любой фазе
# жизни, пересобираются только ASSIGNED/EN_ROUTE/ARRIVED (см. app/core/reassign).
REASSIGN_STATUSES = frozenset({
    "NEW", "ASSIGNED", "UNASSIGNED", "EN_ROUTE", "ARRIVED", "IN_PROGRESS",
    "COMPLETED", "CANCELLED", "RESCHEDULED",
})


class SnapshotError(Exception):
    """Срез дня не построен; code — будущий HTTP-код ответа (400/409)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _local(value: datetime) -> datetime:
    # Все времена среза — по +07:00: date() окна не зависит от пояса сессии БД.
    return value.astimezone(DISPLAY_TZ)


@dataclass(frozen=True)
class Snapshot:
    scenario_id: UUID
    problem: Problem
    # service_order.version на момент среза — для source_order_version и
    # сверки со снимком команды.
    order_versions: dict[UUID, int] = field(default_factory=dict)
    # Множества отказов (business_event) на момент среза — write_plan сверяет,
    # что новых отказов не появилось.
    refused_pairs: set[tuple[UUID, UUID]] = field(default_factory=set)
    refused_couriers: set[UUID] = field(default_factory=set)
    # /reassign: статусы заявок и прочитанные активные маршруты дня (пусто для
    # /assign) — write_plan сверяет их под advisory lock.
    order_statuses: dict[UUID, str] = field(default_factory=dict)
    active_routes: list[ActiveRoute] = field(default_factory=list)


@dataclass(frozen=True)
class ScenarioContext:
    """Сценарий дня из singleton scenario_state: дата, id, скорость."""

    scenario_id: UUID
    service_date: date
    speed_kmh: float


@dataclass(frozen=True)
class CommandInfo:
    """Действующая команда INITIAL_PLANNING по request_id (api_command)."""

    id: UUID
    status: str
    token: UUID | None
    lease_until: datetime | None
    order_versions: dict[UUID, int]


@dataclass(frozen=True)
class StoredUnassigned:
    order_id: UUID
    reason_code: str
    reason_text: str


@dataclass(frozen=True)
class StoredPlan:
    """Идемпотентный ответ по уже сохранённому расчёту (planning_run)."""

    plan_version: int
    metrics: dict[str, int]
    routes_count: int
    assignments_count: int
    unassigned: list[StoredUnassigned]
    # Тип прогона: повтор в /assign не должен получить план /reassign.
    run_type: str = "ASSIGN"
    # Представители, получившие маршруты этого прогона (ответ /reassign).
    changed_couriers: list[UUID] = field(default_factory=list)


@contextmanager
def _read_tx(conn: Connection[Any], *, repeatable: bool) -> Iterator[None]:
    """Явная только-для-чтения транзакция; автокоммит восстанавливается."""
    saved = conn.autocommit
    conn.autocommit = True
    begin = ("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY"
             if repeatable else "BEGIN READ ONLY")
    try:
        conn.execute(begin)
        try:
            yield
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise
    finally:
        conn.autocommit = saved


def load_snapshot(conn: Connection[Any], scope_date: date, now: datetime,
                  algorithm: str, speed_kmh: float,
                  *,
                  allowed_statuses: Collection[str] = frozenset({"NEW"}),
                  active_routes: Sequence[ActiveRoute] = ()) -> Snapshot:
    """Офисы, представители, заявки дня и отказы -> Problem того же вида,
    что строит генератор.

    allowed_statuses — какие статусы заявок допустимы в срезе: /assign требует
    NEW, /reassign смотрит день целиком (REASSIGN_STATUSES). active_routes —
    прочитанные активные маршруты дня: они ложатся в Problem и нужны только
    перерасчёту.
    """
    try:
        algo = Algorithm(algorithm)
    except ValueError as invalid:
        raise SnapshotError(
            "VALIDATION_ERROR", f"неизвестный алгоритм {algorithm!r}"
        ) from invalid

    with _read_tx(conn, repeatable=True):
        rows = conn.execute(
            "select scenario_id from scenario_state").fetchall()
        if len(rows) != 1:
            raise SnapshotError(
                "CONFLICT", "в scenario_state должна быть ровно одна строка")
        scenario_id: UUID = rows[0][0]

        offices = [
            Office(id=r[0], name=r[1], lat=r[2], lon=r[3])
            for r in conn.execute(
                "select id, name, lat, lon from office order by id"
            ).fetchall()
        ]

        couriers: list[Courier] = []
        for r in conn.execute(
            """select id, name, office_id, shift_start, shift_end,
                      position_lat, position_lon, position_at, is_available
               from courier order by id"""
        ).fetchall():
            position = None
            if r[5] is not None and r[6] is not None and r[7] is not None:
                position = CourierPosition(lat=r[5], lon=r[6],
                                           at=_local(r[7]))
            couriers.append(Courier(
                id=r[0], name=r[1], office_id=r[2],
                shift_start=_local(r[3]), shift_end=_local(r[4]),
                position=position, is_available=r[8],
            ))

        orders: list[Order] = []
        order_versions: dict[UUID, int] = {}
        statuses: dict[UUID, str] = {}
        for r in conn.execute(
            """select id, client_name, address, lat, lon,
                      window_from, window_to, service_duration_s,
                      service_date, version, status
               from service_order where service_date = %s order by id""",
            (scope_date,),
        ).fetchall():
            orders.append(Order(
                id=r[0], client_name=r[1], address=r[2], lat=r[3], lon=r[4],
                window_from=_local(r[5]), window_to=_local(r[6]),
                service_duration_s=r[7],
                service_date=r[8], version=r[9],
            ))
            order_versions[r[0]] = int(r[9])
            statuses[r[0]] = r[10]

        if not orders:
            raise SnapshotError("CONFLICT", "в дне нет ни одной заявки")
        allowed = set(allowed_statuses)
        bad = sorted(f"{oid}={statuses[oid]}" for oid in statuses
                     if statuses[oid] not in allowed)
        if bad:
            word = ("не в статусе NEW" if allowed == {"NEW"}
                    else "в недопустимом статусе")
            raise SnapshotError(
                "CONFLICT",
                f"заявки {word}: {', '.join(bad[:5])}")
        if not couriers:
            raise SnapshotError("CONFLICT", "в сценарии нет представителей")

        # Отказы читаем по колонкам (не по payload), как Java:
        # ORDER_REFUSED — пара (заявка, представитель), COURIER_REFUSED —
        # представитель на день сцены (становится недоступным).
        excluded_pairs: list[tuple[UUID, UUID]] = []
        order_ids = [order.id for order in orders]
        for r in conn.execute(
            """select order_id, courier_id from business_event
               where type = 'ORDER_REFUSED'
                 and order_id = any(%s) and courier_id is not null
               order by order_id, courier_id""",
            (order_ids,),
        ).fetchall():
            excluded_pairs.append((r[0], r[1]))
        refused_courier_ids = {
            r[0] for r in conn.execute(
                """select courier_id from business_event
                   where type = 'COURIER_REFUSED' and service_date = %s
                     and courier_id is not null""",
                (scope_date,),
            ).fetchall()
        }
        for courier in couriers:
            if courier.id in refused_courier_ids:
                courier.is_available = False

        problem = Problem(
            plan_date=scope_date,
            now=now,
            algorithm=algo,
            config=SolverConfig(speed_kmh=speed_kmh,
                                window_mode=WindowMode.SOFT),
            offices=offices,
            couriers=couriers,
            orders=orders,
            excluded_pairs=excluded_pairs,
            active_routes=list(active_routes),
            order_statuses=statuses,
        )
    return Snapshot(
        scenario_id=scenario_id, problem=problem,
        order_versions=order_versions,
        refused_pairs=set(excluded_pairs),
        refused_couriers=refused_courier_ids,
        order_statuses=statuses,
        active_routes=list(active_routes),
    )


# Признак «подтверждённого» маршрута Java (ConfirmedRouteSql): активен И по его
# plan_version есть событие PLAN_ACTIVATED.
_ACTIVE_ROUTES_SQL = """
    select r.id, r.courier_id, r.plan_version, s.sequence, s.type, s.order_id,
           s.office_id, s.arrival_eta, s.departure_eta,
           s.distance_from_prev_m, s.window_violation_s
    from route r
    join route_stop s on s.route_id = r.id
    where r.plan_date = %s and r.is_active
      and exists (select 1 from business_event e
                  where e.type = 'PLAN_ACTIVATED'
                    and e.service_date = r.plan_date
                    and e.payload ->> 'plan_version' = r.plan_version::text)
    order by r.courier_id, s.sequence
"""


def read_active_routes(conn: Connection[Any],
                       scope_date: date) -> list[ActiveRoute]:
    """Подтверждённые активные маршруты дня без своей транзакции.

    Вызывается и из load_active_plan (срез для API), и из write_plan (сверка
    под advisory lock) — поэтому транзакцию открывает вызывающий код.
    """
    seen: dict[UUID, tuple[tuple[UUID, int], list[RouteStop]]] = {}
    for r in conn.execute(_ACTIVE_ROUTES_SQL, (scope_date,)).fetchall():
        route_id: UUID = r[0]
        _, stops = seen.setdefault(route_id, ((r[1], int(r[2])), []))
        stops.append(RouteStop(
            sequence=r[3], type=StopType(r[4]), order_id=r[5], office_id=r[6],
            arrival_eta=_local(r[7]), departure_eta=_local(r[8]),
            distance_from_prev_m=r[9], window_violation_s=r[10],
        ))
    return [
        ActiveRoute(route_id=route_id, courier_id=courier_id,
                    plan_version=plan_version, stops=stops)
        for route_id, ((courier_id, plan_version), stops) in seen.items()
    ]


def load_scenario_context(conn: Connection[Any]) -> ScenarioContext:
    """Дата дня и скорость из scenario_state для /reassign.

    Java ReassignmentClient.Request не передаёт scope/config: дата берётся из
    сценария, скорость — из config.speed_kmh (как InitialPlanningOperation).
    """
    with _read_tx(conn, repeatable=True):
        rows = conn.execute(
            """select scenario_id, service_date, config
               from scenario_state""").fetchall()
    if len(rows) != 1:
        raise SnapshotError(
            "CONFLICT", "в scenario_state должна быть ровно одна строка")
    scenario_id, service_date, config = rows[0]
    raw_speed = config.get("speed_kmh") if isinstance(config, dict) else None
    if (isinstance(raw_speed, bool)
            or not isinstance(raw_speed, (int, float))
            or not math.isfinite(raw_speed)
            or not 0 < raw_speed <= 120):
        raise SnapshotError(
            "VALIDATION_ERROR",
            "в scenario_state.config.speed_kmh нет числа 0 < speed <= 120")
    return ScenarioContext(scenario_id=scenario_id,
                           service_date=service_date,
                           speed_kmh=float(raw_speed))


def load_active_plan(conn: Connection[Any],
                     scope_date: date) -> list[ActiveRoute]:
    """Активные маршруты дня одним согласованным срезом (для /reassign)."""
    with _read_tx(conn, repeatable=True):
        return read_active_routes(conn, scope_date)


def find_command(conn: Connection[Any], request_id: UUID,
                 command_type: str = "INITIAL_PLANNING") -> CommandInfo | None:
    """Команда расчёта по request_id из api_command (как Java
    JpaCommandStore.findPlanningRequest); для /reassign тип — имя события
    (MANUAL_REASSIGN, COURIER_DELAYED и т. д., см. ReassignmentOperations)."""
    with _read_tx(conn, repeatable=False):
        row = conn.execute(
            """select id, status,
                      request#>>'{execution,token}',
                      request#>>'{execution,lease_until}',
                      request#>'{resolved,order_versions}'
               from api_command
               where type = %s
                 and request#>>'{resolved,calculation,request_id}' = %s""",
            (command_type, str(request_id)),
        ).fetchone()
    if row is None:
        return None
    token = UUID(row[2]) if row[2] is not None else None
    lease_until = (datetime.fromisoformat(row[3])
                   if row[3] is not None else None)
    versions: dict[UUID, int] = {}
    if row[4] is not None:
        versions = {UUID(k): int(v) for k, v in row[4].items()}
    return CommandInfo(id=row[0], status=row[1], token=token,
                       lease_until=lease_until, order_versions=versions)


def find_stored_plan(conn: Connection[Any],
                     request_id: UUID) -> StoredPlan | None:
    """Уже сохранённый расчёт по request_id — для идемпотентного ответа."""
    with _read_tx(conn, repeatable=False):
        run = conn.execute(
            "select plan_version, metrics, run_type from planning_run "
            "where request_id = %s",
            (request_id,),
        ).fetchone()
        if run is None:
            return None
        plan_version: int = int(run[0])
        # count(*) всегда возвращает строку; запасной вариант — только для
        # строгой типизации fetchone.
        routes_count = (conn.execute(
            "select count(*) from route where plan_version = %s",
            (plan_version,),
        ).fetchone() or (0,))[0]
        changed_couriers = [
            row[0] for row in conn.execute(
                """select distinct courier_id from route
                   where plan_version = %s order by courier_id""",
                (plan_version,),
            ).fetchall()
        ]
        decisions = conn.execute(
            """select order_id, courier_id, reason_code, reason_text
               from assignment where plan_version = %s order by order_id""",
            (plan_version,),
        ).fetchall()
    unassigned = [
        StoredUnassigned(order_id=r[0], reason_code=r[2], reason_text=r[3])
        for r in decisions if r[1] is None
    ]
    return StoredPlan(
        plan_version=plan_version,
        metrics=dict(run[1]),
        routes_count=int(routes_count),
        assignments_count=len(decisions),
        unassigned=unassigned,
        run_type=str(run[2]),
        changed_couriers=changed_couriers,
    )

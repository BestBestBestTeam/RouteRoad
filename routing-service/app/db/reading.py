"""Чтение из общей БД: срез рабочего дня, команда планирования, сохранённый план.

Все функции читают и не пишут. Срез дня (`load_snapshot`) собирается в одной
транзакции REPEATABLE READ READ ONLY, чтобы заявки, представители и отказы
соответствовали одному моменту. Подключение должно быть без открытой
транзакции — функция управляет ею сама.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Iterator
from uuid import UUID

from psycopg import Connection

from app.core.common import DISPLAY_TZ
from app.core.model import (
    Algorithm,
    Courier,
    CourierPosition,
    Office,
    Order,
    Problem,
    SolverConfig,
    WindowMode,
)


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
                  algorithm: str, speed_kmh: float) -> Snapshot:
    """Офисы, представители, заявки дня и отказы -> Problem того же вида,
    что строит генератор."""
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
        not_new = sorted(
            str(oid) for oid, st in statuses.items() if st != "NEW")
        if not_new:
            raise SnapshotError(
                "CONFLICT",
                f"заявки не в статусе NEW: {', '.join(not_new[:5])}")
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
        )
    return Snapshot(
        scenario_id=scenario_id, problem=problem,
        order_versions=order_versions,
        refused_pairs=set(excluded_pairs),
        refused_couriers=refused_courier_ids,
    )


def find_command(conn: Connection[Any], request_id: UUID) -> CommandInfo | None:
    """Команда INITIAL_PLANNING по request_id из api_command (как Java
    JpaCommandStore.findPlanningRequest)."""
    with _read_tx(conn, repeatable=False):
        row = conn.execute(
            """select id, status,
                      request#>>'{execution,token}',
                      request#>>'{execution,lease_until}',
                      request#>'{resolved,order_versions}'
               from api_command
               where type = 'INITIAL_PLANNING'
                 and request#>>'{resolved,calculation,request_id}' = %s""",
            (str(request_id),),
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
            "select plan_version, metrics from planning_run "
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
    )

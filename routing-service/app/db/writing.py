"""Запись плана в общую БД: одна короткая транзакция с advisory lock.

Повторяет порядок Java (PostgresScenarioMutationGuard + JPA-запись):
замок по ключу 0x524F555445524F41 на время транзакции, идемпотентность по
planning_run.request_id, затем защита поколения/команды/версий и вставки
planning_run -> route -> route_stop -> assignment с коммитом в самом конце.

Все проверки (снимок vs текущие строки БД) делаются ПОД замком: конкурентная
команда Java пишет те же таблицы только с тем же замком, поэтому между
проверкой и вставкой мир не меняется.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID, uuid4

import psycopg
import psycopg_pool
from psycopg.errors import LockNotAvailable, UniqueViolation
from psycopg.types.json import Jsonb

from app.core.model import Solution
from app.db.plan_check import check_plan
from app.db.reading import Snapshot, StoredPlan, find_stored_plan

# Тот же ключ advisory lock, что у Java (PostgresScenarioMutationGuard).
LOCK_KEY = 0x524F555445524F41

# Ключ — id маршрута в решении, до выдачи UUID строки route.
RoadCoordinates = dict[UUID, list[tuple[float, float]]]

# lock_timeout подставляется в SET LOCAL литералом (bind-параметры там
# запрещены), так что принимаем только «N s/ms».
_TIMEOUT_RE = re.compile(r"\d+(?:ms|s)")


class PlanWriteError(Exception):
    """План не записан; code — стабильный код (STALE/CONFLICT/UNAVAILABLE)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class PlanRequest:
    """Тело AssignRequest (backend-python.md): request_id и now обязательны
    для записи, now == model_now побитово."""

    request_id: UUID
    now: datetime
    algorithm: str
    plan_date: date


@dataclass(frozen=True)
class PlanHeaders:
    """Заголовки: поколение (X-Scenario-ID) и аренда (X-Execution-Token)."""

    scenario_id: UUID
    execution_token: UUID


@dataclass(frozen=True)
class UnassignedItem:
    order_id: UUID
    reason_code: str
    reason_text: str


@dataclass(frozen=True)
class PlanWriteResult:
    """Ответ write_plan: plan_version строкой, счётчики записанного, тот же
    список unassigned и метрики; reused — план был в БД до нас."""

    plan_version: str
    routes_written: int
    assignments_written: int
    unassigned: list[UnassignedItem]
    metrics: dict[str, int]
    reused: bool = False


def _stored_result(stored: StoredPlan) -> PlanWriteResult:
    return PlanWriteResult(
        plan_version=str(stored.plan_version),
        routes_written=stored.routes_count,
        assignments_written=stored.assignments_count,
        unassigned=[
            UnassignedItem(o.order_id, o.reason_code, o.reason_text)
            for o in stored.unassigned
        ],
        metrics=dict(stored.metrics),
        reused=True,
    )


def write_plan(
    pool: psycopg_pool.ConnectionPool[psycopg.Connection],
    request: PlanRequest,
    headers: PlanHeaders,
    snapshot: Snapshot,
    solution: Solution,
    lock_timeout: str = "5s",
    *,
    road_coordinates: RoadCoordinates | None = None,
) -> PlanWriteResult:
    """Пишет план; бросает PlanWriteError/PlanCheckError, ничего не записывая.

    Повтор request_id (наш или конкурента) возвращает сохранённый план с
    reused=True; занятой замок — UNAVAILABLE; устаревшие поколение, токен,
    lease или версии — STALE/CONFLICT.
    """
    if _TIMEOUT_RE.fullmatch(lock_timeout) is None:
        raise ValueError(f"некорректный lock_timeout: {lock_timeout!r}")
    # Правило 14 Java: пустых маршрутов не пишем — и в проверке, и в фильтре.
    check_plan(snapshot, solution, request.now, request.algorithm)
    try:
        with pool.connection() as conn:
            return _write_in_tx(conn, request, headers, snapshot, solution,
                                lock_timeout, road_coordinates or {})
    except LockNotAvailable as error:
        # Java держит тот же замок в своих мутациях дня — уходим на 503.
        raise PlanWriteError(
            "UNAVAILABLE",
            f"день занят (advisory lock не отдан за {lock_timeout})",
        ) from error
    except UniqueViolation as error:
        # Конкурент с тем же request_id записался первым: перечитать его.
        with pool.connection() as conn:
            stored = find_stored_plan(conn, request.request_id)
        if stored is None:
            raise PlanWriteError(
                "INTERNAL",
                "уникальность planning_run.request_id нарушена, а плана нет",
            ) from error
        return _stored_result(stored)


def _write_in_tx(
    conn: psycopg.Connection,
    request: PlanRequest,
    headers: PlanHeaders,
    snapshot: Snapshot,
    solution: Solution,
    lock_timeout: str,
    road_coordinates: RoadCoordinates,
) -> PlanWriteResult:
    conn.execute(f"SET LOCAL lock_timeout = '{lock_timeout}'")
    conn.execute("select pg_advisory_xact_lock(%s)", (LOCK_KEY,))

    run = conn.execute(
        "select plan_version, metrics from planning_run where request_id = %s",
        (request.request_id,),
    ).fetchone()
    if run is not None:
        # Идемпотентный повтор: план уже записан — отдаём его суммы, читая
        # этим же соединением (find_stored_plan открывает свою транзакцию,
        # здесь это запрещено).
        return _summarize_in_tx(conn, int(run[0]), dict(run[1]))
    return _write_new(conn, request, headers, snapshot, solution, road_coordinates)


def _summarize_in_tx(
    conn: psycopg.Connection, plan_version: int, metrics: dict[str, int]
) -> PlanWriteResult:
    # count(*) всегда возвращает строку; запасной вариант — только для
    # строгой типизации fetchone.
    routes_count = int((conn.execute(
        "select count(*) from route where plan_version = %s",
        (plan_version,),
    ).fetchone() or (0,))[0])
    assignments_count = int((conn.execute(
        "select count(*) from assignment where plan_version = %s",
        (plan_version,),
    ).fetchone() or (0,))[0])
    unassigned = [
        UnassignedItem(order_id, reason_code, reason_text)
        for order_id, reason_code, reason_text in conn.execute(
            """select order_id, reason_code, reason_text from assignment
               where plan_version = %s and courier_id is null
               order by order_id""",
            (plan_version,),
        ).fetchall()
    ]
    return PlanWriteResult(
        plan_version=str(plan_version),
        routes_written=routes_count,
        assignments_written=assignments_count,
        unassigned=unassigned,
        metrics=metrics,
        reused=True,
    )


def _write_new(
    conn: psycopg.Connection,
    request: PlanRequest,
    headers: PlanHeaders,
    snapshot: Snapshot,
    solution: Solution,
    road_coordinates: RoadCoordinates,
) -> PlanWriteResult:
    _guard_generation(conn, request, headers, snapshot)
    _guard_versions_and_refusals(conn, request, snapshot)

    metrics = solution.metrics.model_dump()
    algorithm = request.algorithm.upper()
    # RETURNING всегда отдаёт строку; страховка — только для строгой mypy.
    plan_row = conn.execute(
        """insert into planning_run (request_id, run_type, algorithm,
               plan_date, model_now, created_at, metrics)
           values (%s, 'ASSIGN', %s, %s, %s, %s, %s)
           returning plan_version""",
        (request.request_id, algorithm, request.plan_date, request.now,
         request.now, Jsonb(metrics)),
    ).fetchone()
    if plan_row is None:
        raise PlanWriteError("INTERNAL", "planning_run.insert не вернул id")
    plan_version = int(plan_row[0])

    # Пустые маршруты не пишем никогда (проверка выше это уже гарантирует).
    routes = [r for r in solution.routes if r.stops]
    route_ids = {route.id: uuid4() for route in routes}
    with conn.cursor() as cur:
        if routes:
            cur.executemany(
                """insert into route (id, courier_id, plan_date,
                       plan_version, is_active, algorithm,
                       total_distance_m, violated_windows, created_at, road_coordinates)
                   values (%s, %s, %s, %s, false, %s, %s, %s, %s, %s)""",
                [(route_ids[route.id], route.courier_id,
                  request.plan_date, plan_version, algorithm,
                  route.total_distance_m, route.violated_windows,
                  request.now, Jsonb(road_coordinates[route.id])
                  if route.id in road_coordinates else None) for route in routes],
            )
            stop_rows: list[tuple] = []
            for route in routes:
                for stop in route.stops:
                    stop_rows.append((
                        route_ids[route.id], stop.sequence,
                        stop.type.value, stop.order_id, stop.office_id,
                        stop.arrival_eta, stop.departure_eta,
                        stop.distance_from_prev_m,
                        stop.window_violation_s,
                    ))
            cur.executemany(
                """insert into route_stop (route_id, sequence, type,
                       order_id, office_id, arrival_eta, departure_eta,
                       distance_from_prev_m, window_violation_s)
                   values (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                stop_rows,
            )
        cur.executemany(
            """insert into assignment (order_id, plan_version, courier_id,
                   route_id, source_order_version, reason_code,
                   reason_text, decided_by, created_at)
               values (%s, %s, %s, %s, %s, %s, %s, 'SYSTEM', %s)""",
            [(a.order_id, plan_version, a.courier_id,
              route_ids[a.route_id] if a.route_id is not None else None,
              snapshot.order_versions[a.order_id], a.reason_code.value,
              a.reason_text, request.now)
             for a in solution.assignments],
        )

    return PlanWriteResult(
        plan_version=str(plan_version),
        routes_written=len(routes),
        assignments_written=len(solution.assignments),
        unassigned=[
            UnassignedItem(a.order_id, a.reason_code.value, a.reason_text)
            for a in solution.unassigned
        ],
        metrics=metrics,
    )


def _guard_generation(
    conn: psycopg.Connection,
    request: PlanRequest,
    headers: PlanHeaders,
    snapshot: Snapshot,
) -> None:
    """Поколение среза и живая аренда команды (иначе STALE)."""
    row = conn.execute(
        "select scenario_id from scenario_state where service_date = %s",
        (request.plan_date,),
    ).fetchone()
    if (row is None or row[0] != headers.scenario_id
            or row[0] != snapshot.scenario_id):
        raise PlanWriteError(
            "STALE",
            "сценарий дня сменился (или снимок из другого поколения)",
        )

    command = conn.execute(
        """select status,
                  (request#>>'{execution,token}')::uuid,
                  (request#>>'{execution,lease_until}')::timestamptz,
                  now(),
                  request#>'{resolved,order_versions}'
           from api_command
           where type = 'INITIAL_PLANNING'
             and request#>>'{resolved,calculation,request_id}' = %s""",
        (str(request.request_id),),
    ).fetchone()
    if command is None:
        raise PlanWriteError("STALE", "команда планирования не найдена")
    status, token, lease_until, db_now, command_versions = command
    if (status != "RUNNING" or token != headers.execution_token
            or lease_until is None or lease_until <= db_now):
        raise PlanWriteError(
            "STALE",
            f"команда больше не наша (статус {status!r}, lease "
            f"{lease_until})",
        )
    # Снимок обязан совпадать и со снимком команды (resolved.order_versions).
    if command_versions is None or {
        UUID(k): int(v) for k, v in command_versions.items()
    } != snapshot.order_versions:
        raise PlanWriteError(
            "CONFLICT",
            "версии заявок в команде не совпадают со снимком",
        )


def _guard_versions_and_refusals(
    conn: psycopg.Connection,
    request: PlanRequest,
    snapshot: Snapshot,
) -> None:
    """Версии/статусы заявок и отказы на текущий момент равны снимку."""
    problem = snapshot.problem
    current: dict[UUID, tuple[int, str]] = {}
    for order_id, version, status in conn.execute(
        """select id, version, status from service_order
           where service_date = %s""",
        (request.plan_date,),
    ).fetchall():
        current[order_id] = (int(version), status)
    if set(current) != set(snapshot.order_versions):
        raise PlanWriteError(
            "CONFLICT",
            "множество заявок дня изменилось после снимка",
        )
    moved = sorted(
        str(order_id) for order_id, version in
        snapshot.order_versions.items()
        if current[order_id][0] != version or current[order_id][1] != "NEW"
    )
    if moved:
        raise PlanWriteError(
            "CONFLICT",
            f"заявки изменились после снимка: {', '.join(moved[:5])}",
        )

    # Отказы сверяем со множествами business_event на момент среза (те же
    # запросы, что в load_snapshot): новая пара или новый COURIER_REFUSED —
    # это CONFLICT. Поле courier.is_available отказами не правится.
    order_ids = [order.id for order in problem.orders]
    refused_pairs = {
        (row[0], row[1]) for row in conn.execute(
            """select order_id, courier_id from business_event
               where type = 'ORDER_REFUSED'
                 and order_id = any(%s) and courier_id is not null""",
            (order_ids,),
        ).fetchall()
    }
    if refused_pairs != snapshot.refused_pairs:
        raise PlanWriteError(
            "CONFLICT",
            "отказы по заявкам изменились после снимка",
        )
    refused_couriers = {
        row[0] for row in conn.execute(
            """select courier_id from business_event
               where type = 'COURIER_REFUSED' and service_date = %s
                 and courier_id is not null""",
            (request.plan_date,),
        ).fetchall()
    }
    if refused_couriers != snapshot.refused_couriers:
        raise PlanWriteError(
            "CONFLICT",
            "отказы представителей изменились после снимка",
        )

"""Запись плана в общую БД: одна короткая транзакция с advisory lock.

Повторяет порядок Java (PostgresScenarioMutationGuard + JPA-запись):
замок по ключу 0x524F555445524F41 на время транзакции, идемпотентность по
planning_run.request_id, затем защита поколения/команды/версий и вставки
planning_run -> route -> route_stop -> assignment с коммитом в самом конце.

Все проверки (снимок vs текущие строки БД) делаются ПОД замком: конкурентная
команда Java пишет те же таблицы только с тем же замком, поэтому между
проверкой и вставкой мир не меняется.

Три гарантии записи, которые проверяет tests/test_assign_integration_guards.py:
 - P01 — аренда команды протухает по факту (clock_timestamp), а не по началу
   нашей транзакции, и проверяется после взятия замка;
 - P02 — повтор того же request_id обязан совпадать с resolved.calculation
   команды по логическому содержанию (для /reassign — вместе с event), иначе
   409 request_mismatch;
 - P03 — пишем только приказ активного диспетчера своего поколения сценария.
Для REASSIGN под тем же замком сверяется ещё и прочитанный активный план:
чужие маршруты и затронутые заявки обязаны остаться такими, какими их видел
снимок.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any
from uuid import UUID, uuid4

import psycopg
import psycopg_pool
from psycopg.errors import LockNotAvailable, UniqueViolation
from psycopg.types.json import Jsonb

from app.core.model import ActiveRoute, Solution
from app.core.reassign import ReassignEvent, ReassignEventType
from app.db.plan_check import check_plan
from app.db.reading import (
    Snapshot, StoredPlan, find_stored_plan, read_active_routes,
)

# Тот же ключ advisory lock, что у Java (PostgresScenarioMutationGuard).
LOCK_KEY = 0x524F555445524F41

# Роли, чей приказ мы пишем (после V4__normalize_enum_values.sql роли в
# api-сценарии хранятся заглавными): Java authorize требует DISPATCHER для
# /assign и MANUAL_REASSIGN, REPRESENTATIVE для COURIER_DELAYED.
ROLE_DISPATCHER = "DISPATCHER"
ROLE_REPRESENTATIVE = "REPRESENTATIVE"

# Ключ — id маршрута в решении, до выдачи UUID строки route.
RoadCoordinates = dict[UUID, list[tuple[float, float]]]

# lock_timeout подставляется в SET LOCAL литералом (bind-параметры там
# запрещены), так что принимаем только «N s/ms».
_TIMEOUT_RE = re.compile(r"\d+(?:ms|s)")


class PlanWriteError(Exception):
    """План не записан; code — стабильный код (STALE/CONFLICT/UNAVAILABLE),
    reason — машинная причина для details HTTP-ответа (например
    request_mismatch), если её надо передавать наружу."""

    def __init__(self, code: str, message: str,
                 reason: str | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.reason = reason


@dataclass(frozen=True)
class PlanRequest:
    """Тело AssignRequest/ReassignRequest (backend-python.md): request_id и now
    обязательны для записи, now == model_now побитово.

    speed_kmh и window_mode приходят из config тела /assign: по ним сверяется
    resolved.calculation команды Java (P02/P03). У /reassign в calculation
    только request_id, now, algorithm и event — скорость берётся из
    scenario_state и в PlanRequest не передаётся. Вызывающий код, который их
    не передаёт, получает сравнение по остальным полям — отсутствующее поле
    не считается расхождением.

    run_type/event/decided_by/command_type отличают прогон /reassign от
    /assign: в planning_run идут run_type и event_type, заявки пишутся с
    decided_by события, команда ищется по своему типу.
    """

    request_id: UUID
    now: datetime
    algorithm: str
    plan_date: date
    speed_kmh: float | None = None
    window_mode: str | None = None
    run_type: str = "ASSIGN"
    event: ReassignEvent | None = None
    decided_by: str = "SYSTEM"
    command_type: str = "INITIAL_PLANNING"
    actual_algorithm: str | None = None

    @property
    def effective_algorithm(self) -> str:
        """Чем действительно считали план: строчное значение Algorithm.

        В таком виде его ждёт check_plan (сверяет с algorithm задачи и
        решения), а в БД уходит заглавными — см. _write_in_tx. algorithm при
        этом остаётся присланным: по нему сверяется resolved.calculation
        команды (P02/P03), и повтор с тем же request_id обязан проходить эту
        сверку даже тогда, когда OR-Tools не нашёл решения и считал greedy.
        /reassign считает жадной вставкой, но в planning_run/route пишет
        algorithm запроса: Java PartialPlanService сверяет его с
        request.algorithm и требует равенства у маршрута.
        """
        return (self.actual_algorithm or self.algorithm).lower()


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
    список unassigned и метрики; reused — план был в БД до нас;
    changed_couriers — представители, получившие маршруты прогона."""

    plan_version: str
    routes_written: int
    assignments_written: int
    unassigned: list[UnassignedItem]
    metrics: dict[str, int]
    reused: bool = False
    changed_couriers: list[UUID] = field(default_factory=list)


def _event_affected_ids(event: ReassignEvent | None) -> set[UUID]:
    """Затронутые событием представители: его courier_id и target_courier_id."""
    if event is None:
        return set()
    return {courier_id
            for courier_id in (event.courier_id, event.target_courier_id)
            if courier_id is not None}


def _stored_result(stored: StoredPlan,
                   request: PlanRequest | None = None) -> PlanWriteResult:
    changed = set(stored.changed_couriers)
    if request is not None:
        changed |= _event_affected_ids(request.event)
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
        changed_couriers=sorted(changed, key=str),
    )


def _event_dict(event: ReassignEvent | None) -> dict[str, Any] | None:
    """Событие каноническим словарём: порядок order_ids не важен."""
    if event is None:
        return None
    return {
        "type": event.type.value,
        "courier_id": str(event.courier_id) if event.courier_id else None,
        "order_ids": sorted(str(oid) for oid in event.order_ids),
        "target_courier_id": (str(event.target_courier_id)
                              if event.target_courier_id else None),
        "delay_s": event.delay_s,
        # Java Event (ReassignmentClient) не передаёт by_timeout: отсутствие
        # поля и false — одно и то же.
        "by_timeout": bool(event.by_timeout),
    }


def _event_from_json(raw: object) -> dict[str, Any] | None:
    """То же для события, прочитанного из resolved.calculation команды."""
    if not isinstance(raw, dict):
        return None
    order_ids = raw.get("order_ids") or []
    return {
        "type": raw.get("type"),
        "courier_id": str(raw["courier_id"]) if raw.get("courier_id") else None,
        "order_ids": sorted(str(oid) for oid in order_ids),
        "target_courier_id": (str(raw["target_courier_id"])
                              if raw.get("target_courier_id") else None),
        "delay_s": raw.get("delay_s"),
        "by_timeout": bool(raw.get("by_timeout")),
    }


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
    # Проверяем алгоритм записи: снимок и решение построены под него (см.
    # PlanRequest.effective_algorithm), иначе check_plan не сойдётся.
    check_plan(snapshot, solution, request.now, request.effective_algorithm,
               run_type=request.run_type, event=request.event)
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
        return _stored_result(stored, request)


def ensure_replay_matches_command(conn: psycopg.Connection,
                                  request: PlanRequest) -> None:
    """P02 для случая «план уже есть, пересчитывать нечего».

    /assign и /reassign коротким путём отдают сохранённый план до всякого
    замка, поэтому сверить содержание нужно здесь, иначе тот же request_id с
    другим телом (для /reassign — с другим event) молча получил бы чужой план.

    Первым делом сравниваем resolved.calculation команды — её создал тот же
    request_id, и в ней лежит весь запрос вместе с event. Если команды нет
    (план записан без команды: так стоят некоторые тесты), сравниваем с тем,
    что мы записали сами в planning_run; config и событие там не хранятся,
    поэтому в этом случае они не проверяются.
    """
    row = conn.execute(
        """select request#>'{resolved,calculation}' from api_command
           where type = %s
             and request#>>'{resolved,calculation,request_id}' = %s""",
        (request.command_type, str(request.request_id)),
    ).fetchone()
    if row is not None:
        _guard_calculation(row[0], request, where="повтор")
        return

    run = conn.execute(
        """select algorithm, plan_date, model_now, run_type, event_type
           from planning_run where request_id = %s""",
        (request.request_id,),
    ).fetchone()
    if run is None:
        # Ни плана, ни команды: это не повтор, разбираться будет write_plan.
        return
    stored_now = run[2] if isinstance(run[2], datetime) else _as_instant(run[2])
    stored_date = run[1] if isinstance(run[1], date) else _as_date(run[1])
    stored_algorithm = str(run[0] or "").upper()
    mismatched: list[str] = []
    # В planning_run лежит алгоритм записи: /assign — фактический (GREEDY и
    # тогда, когда OR-Tools не вернул решение), /reassign — algorithm запроса.
    # По телу повтора /assign не понять, был ли откат, поэтому там записанный
    # GREEDY совместим и с greedy, и с ortools; записанный ORTOOLS требует ortools.
    want_algorithm = request.effective_algorithm.upper()
    if request.run_type == "ASSIGN" \
            and stored_algorithm == "GREEDY" and want_algorithm == "ORTOOLS":
        want_algorithm = "GREEDY"
    if stored_algorithm != want_algorithm:
        mismatched.append("algorithm")
    if str(run[3] or "ASSIGN") != request.run_type:
        mismatched.append("run_type")
    if stored_date != request.plan_date:
        mismatched.append("scope.date")
    if stored_now is None or stored_now != request.now:
        mismatched.append("now")
    stored_event = str(run[4]) if run[4] is not None else None
    want_event = request.event.type.value if request.event else None
    if stored_event != want_event:
        mismatched.append("event.type")
    if mismatched:
        raise PlanWriteError(
            "CONFLICT",
            "повтор расходится с записанным planning_run "
            f"({', '.join(mismatched)})",
            reason="request_mismatch",
        )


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
        # Идемпотентный повтор: тот же request_id обязан означать то же
        # расчётное задание, иначе это не повтор, а другой расчёт (P02).
        _compare_with_command(conn, request, where="повтор")
        # План уже записан — отдаём его суммы, читая этим же соединением
        # (find_stored_plan открывает свою транзакцию, здесь это запрещено).
        return _summarize_in_tx(conn, int(run[0]), dict(run[1]), request)
    return _write_new(conn, request, headers, snapshot, solution, road_coordinates)


def _summarize_in_tx(
    conn: psycopg.Connection, plan_version: int, metrics: dict[str, int],
    request: PlanRequest | None = None,
) -> PlanWriteResult:
    # count(*) всегда возвращает строку; запасной вариант — только для
    # строгой типизации fetchone.
    routes_count = int((conn.execute(
        "select count(*) from route where plan_version = %s",
        (plan_version,),
    ).fetchone() or (0,))[0])
    changed = {
        row[0] for row in conn.execute(
            """select distinct courier_id from route
               where plan_version = %s order by courier_id""",
            (plan_version,),
        ).fetchall()
    }
    if request is not None:
        changed |= _event_affected_ids(request.event)
    changed_couriers = sorted(changed, key=str)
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
        changed_couriers=changed_couriers,
    )


def _write_new(
    conn: psycopg.Connection,
    request: PlanRequest,
    headers: PlanHeaders,
    snapshot: Snapshot,
    solution: Solution,
    road_coordinates: RoadCoordinates,
) -> PlanWriteResult:
    _guard_command(conn, request, headers, snapshot)
    _guard_versions_and_refusals(conn, request, snapshot,
                                 _touched_order_ids(request, solution)
                                 if request.run_type == "REASSIGN" else None)
    if request.run_type == "REASSIGN":
        _guard_active_routes(conn, request, snapshot, solution)

    metrics = solution.metrics.model_dump()
    # В БД уходит алгоритм заглавными (миграция V4): /assign — фактический
    # (GREEDY, когда OR-Tools не дал решения), /reassign — algorithm запроса,
    # его Java сверяет с request.algorithm при активации.
    algorithm = request.effective_algorithm.upper()
    event_type = request.event.type.value if request.event else None
    # RETURNING всегда отдаёт строку; страховка — только для строгой mypy.
    plan_row = conn.execute(
        """insert into planning_run (request_id, run_type, event_type,
               algorithm, plan_date, model_now, created_at, metrics)
           values (%s, %s, %s, %s, %s, %s, %s, %s)
           returning plan_version""",
        (request.request_id, request.run_type, event_type, algorithm,
         request.plan_date, request.now, request.now, Jsonb(metrics)),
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
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            [(a.order_id, plan_version, a.courier_id,
              route_ids[a.route_id] if a.route_id is not None else None,
              snapshot.order_versions[a.order_id], a.reason_code.value,
              a.reason_text, request.decided_by, request.now)
             for a in solution.assignments],
        )

    changed = {route.courier_id for route in routes}
    changed |= _event_affected_ids(request.event)
    if request.event is not None \
            and request.event.type == ReassignEventType.MANUAL_REASSIGN:
        # Прежний исполнитель входит в затронутые, даже если его маршрут
        # опустел и новых строк не получил; без courier_id в событии владельца
        # берём из прочитанного активного плана.
        focus = request.event.order_ids[0]
        for active in snapshot.active_routes:
            if any(stop.order_id == focus for stop in active.stops):
                changed.add(active.courier_id)
    return PlanWriteResult(
        plan_version=str(plan_version),
        routes_written=len(routes),
        assignments_written=len(solution.assignments),
        unassigned=[
            UnassignedItem(a.order_id, a.reason_code.value, a.reason_text)
            for a in solution.unassigned
        ],
        metrics=metrics,
        changed_couriers=sorted(changed, key=str),
    )


def _touched_order_ids(request: PlanRequest, solution: Solution) -> set[UUID]:
    """Заявки, которых касается этот прогон: остановки записанных маршрутов,
    заявки с решениями и заявки события. Для /reassign именно их версии и
    статусы сверяются со снимком (заявки других курьеров меняются и дальше)."""
    touched = {stop.order_id for route in solution.routes
               for stop in route.stops if stop.order_id is not None}
    touched |= {a.order_id for a in solution.assignments}
    if request.event is not None:
        touched |= set(request.event.order_ids)
    return touched


def _as_instant(raw: object) -> datetime | None:
    """Instant из строки JSON (Java пишет now с микросекундами и смещением)."""
    if isinstance(raw, datetime):
        return raw if raw.tzinfo else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, str):
        try:
            value = datetime.fromisoformat(raw.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return None


def _as_date(raw: object) -> date | None:
    """Дата из строки JSON (scope.date)."""
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    if isinstance(raw, str):
        try:
            return date.fromisoformat(raw.strip())
        except ValueError:
            return None
    return None


def _as_float(raw: object) -> float | None:
    """Число из строки JSON (config.speed_kmh: 30 и 30.0 — одно и то же)."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    if isinstance(raw, str):
        try:
            return float(raw.strip())
        except ValueError:
            return None
    return None


def _calculation_mismatch(calc: dict[str, Any],
                          request: PlanRequest) -> list[str]:
    """Поля resolved.calculation, где команда говорит не то, что тело запроса.

    Java InitialPlanningOperation.resolve кладёт для /assign весь AssignRequest:
    request_id, now, algorithm, scope.date, config{speed_kmh, window_mode}.
    ReassignmentOperations.resolve кладёт для /reassign ReassignmentClient.Request
    без scope и config: request_id, now, algorithm, event. Сверяем смысл, а не
    написание: instant с instant (Z и +07:00 — одно время), число с числом
    (30 и 30.0 равны), дату с датой, order_ids события — как множество.
    request_id уже отфильтровал строку в WHERE.
    """
    assign = request.run_type != "REASSIGN"
    raw_scope: object = calc.get("scope")
    scope: dict[str, Any] = raw_scope if isinstance(raw_scope, dict) else {}
    raw_config: object = calc.get("config")
    config: dict[str, Any] = raw_config if isinstance(raw_config, dict) else {}
    checks: dict[str, tuple[object, object]] = {
        "algorithm": (calc.get("algorithm"), request.algorithm),
        "now": (_as_instant(calc.get("now")), request.now),
    }
    # У /reassign этих полей в calculation нет; сверяем, только если они есть.
    if assign or "scope" in calc:
        checks["scope.date"] = (_as_date(scope.get("date")), request.plan_date)
    if (assign or "config" in calc) and request.speed_kmh is not None:
        checks["config.speed_kmh"] = (_as_float(config.get("speed_kmh")),
                                      float(request.speed_kmh))
    if (assign or "config" in calc) and request.window_mode is not None:
        checks["config.window_mode"] = (config.get("window_mode"),
                                        request.window_mode)
    if request.event is not None or "event" in calc:
        checks["event"] = (_event_from_json(calc.get("event")),
                           _event_dict(request.event))
    mismatched: list[str] = []
    for field_name, (stored, want) in checks.items():
        # Отсутствовать могут только необязательные пары (event); прочее
        # отсутствие — уже расхождение.
        if stored is None and want is None:
            continue
        if stored is None or stored != want:
            mismatched.append(field_name)
    return mismatched


def _guard_calculation(calculation: object, request: PlanRequest,
                       *, where: str) -> None:
    """Логическое содержание запроса == resolved.calculation команды (P02/P03).

    Расхождение — CONFLICT с reason=request_mismatch: тот же request_id с
    другим алгоритмом, now, событием (или у /assign — днём и config) — это
    уже другой расчёт, а не повтор завершённого.
    """
    if not isinstance(calculation, dict):
        raise PlanWriteError(
            "CONFLICT",
            f"{where}: в команде нет resolved.calculation — сверить "
            f"содержание нечем",
            reason="request_mismatch",
        )
    mismatched = _calculation_mismatch(calculation, request)
    if mismatched:
        raise PlanWriteError(
            "CONFLICT",
            f"{where}: запрос расходится с resolved.calculation команды "
            f"({', '.join(mismatched)})",
            reason="request_mismatch",
        )


def _compare_with_command(conn: psycopg.Connection, request: PlanRequest,
                          *, where: str) -> None:
    """То же, что `_guard_calculation`, но calculation читается сама."""
    row = conn.execute(
        """select request#>'{resolved,calculation}' from api_command
           where type = %s
             and request#>>'{resolved,calculation,request_id}' = %s""",
        (request.command_type, str(request.request_id)),
    ).fetchone()
    _guard_calculation(None if row is None else row[0], request, where=where)


def _command_row(conn: psycopg.Connection, request_id: UUID,
                 command_type: str) -> tuple[Any, ...] | None:
    """Команда расчёта этого request_id: поколение, статус, аренда, версии
    заявок, calculation и полномочия автора — одной строкой.

    Аренду сравниваем по clock_timestamp(), а не по now(): now() отдаёт начало
    транзакции, а дождаться advisory lock мы можем и спустя минуту после
    начала — с now() протухшая за время ожидания аренда прошла бы проверку
    (P01).
    """
    return conn.execute(
        """select c.scenario_id, c.status,
                  (c.request#>>'{execution,token}')::uuid,
                  (c.request#>>'{execution,lease_until}')::timestamptz,
                  clock_timestamp(),
                  c.request#>'{resolved,order_versions}',
                  c.request#>'{resolved,calculation}',
                  u.role, u.enabled
           from api_command c
           left join app_user u on u.id = c.actor_id
           where c.type = %s
             and c.request#>>'{resolved,calculation,request_id}' = %s""",
        (command_type, str(request_id)),
    ).fetchone()


def _required_role(request: PlanRequest) -> str:
    """Роль автора команды (Java authorize): представитель — для задержки,
    диспетчер — для остальных команд."""
    if request.event is not None \
            and request.event.type == ReassignEventType.COURIER_DELAYED:
        return ROLE_REPRESENTATIVE
    return ROLE_DISPATCHER


def _guard_command(
    conn: psycopg.Connection,
    request: PlanRequest,
    headers: PlanHeaders,
    snapshot: Snapshot,
) -> None:
    """Поколение, живая аренда, содержание команды и полномочия автора.

    Всё под advisory lock и после его взятия: конкурентная команда Java пишет
    те же таблицы только с тем же замком, поэтому проверка и вставка видят
    один и тот же мир (P01).
    """
    row = conn.execute(
        "select scenario_id, service_date from scenario_state",
    ).fetchone()
    if (row is None or row[0] != headers.scenario_id
            or row[0] != snapshot.scenario_id or row[1] != request.plan_date):
        raise PlanWriteError(
            "STALE",
            "сценарий дня сменился (или снимок из другого поколения)",
        )

    command = _command_row(conn, request.request_id, request.command_type)
    if command is None:
        raise PlanWriteError(
            "STALE",
            f"команда {request.command_type} не найдена",
        )
    (cmd_scenario, status, token, lease_until, db_now, command_versions,
     calculation, role, enabled) = command
    if cmd_scenario != headers.scenario_id:
        raise PlanWriteError(
            "STALE",
            "команда относится к другому поколению сценария",
        )
    if (status != "RUNNING" or token != headers.execution_token
            or lease_until is None or lease_until <= db_now):
        raise PlanWriteError(
            "STALE",
            f"команда больше не наша (статус {status!r}, lease "
            f"{lease_until})",
        )
    # Приказ должен отдать активный пользователь нужной роли (Java authorize:
    # DISPATCHER для /assign и MANUAL_REASSIGN, REPRESENTATIVE для
    # COURIER_DELAYED; отключённый пользователь приказа не отдаёт).
    required_role = _required_role(request)
    if enabled is not True or str(role or "").upper() != required_role:
        raise PlanWriteError(
            "CONFLICT",
            f"команда приказана не активным пользователем роли "
            f"{required_role} (роль {role!r}, включён {enabled!r})",
            reason="actor_not_authorized",
        )
    # Тело запроса обязано совпадать с тем, что команда передала расчётчику.
    _guard_calculation(calculation, request, where="команда")
    # Снимок обязан совпадать со снимком команды (resolved.order_versions).
    # /assign сверяет весь день, /reassign — только заявки, которые Java
    # положила в resolved.order_versions (расписание затронутых представителей):
    # в Problem для /reassign виден весь день, поэтому идём по ключам команды.
    command_map = ({UUID(k): int(v) for k, v in command_versions.items()}
                   if command_versions is not None else None)
    if request.run_type == "REASSIGN":
        versions_match = command_map is not None and all(
            snapshot.order_versions.get(order_id) == version
            for order_id, version in command_map.items()
        )
    else:
        versions_match = command_map is not None and all(
            command_map.get(order_id) == version
            for order_id, version in snapshot.order_versions.items()
        )
    if not versions_match:
        raise PlanWriteError(
            "CONFLICT",
            "версии заявок в команде не совпадают со снимком",
        )


def _guard_active_routes(
    conn: psycopg.Connection,
    request: PlanRequest,
    snapshot: Snapshot,
    solution: Solution,
) -> None:
    """Прочитанные активные маршруты затронутых представителей не изменились.

    Снимок строился без замка, активировать или перестроить план могли между
    чтением и нашей транзакцией. Сверяем маршрут целиком (id, версия и все
    остановки): перестроение начинается именно с них.
    """
    touched = {route.courier_id for route in solution.routes}
    if request.event is not None:
        touched |= {
            courier_id
            for courier_id in (request.event.courier_id,
                               request.event.target_courier_id)
            if courier_id is not None
        }
    read = {
        active.courier_id: active for active in snapshot.active_routes
        if active.courier_id in touched
    }
    current = {
        active.courier_id: active for active in read_active_routes(
            conn, request.plan_date,
        )
        if active.courier_id in touched
    }
    changed = sorted(
        str(courier_id) for courier_id, active in read.items()
        if _route_signature(current.get(courier_id)) != _route_signature(active)
    )
    if changed:
        raise PlanWriteError(
            "CONFLICT",
            "активные маршруты изменились после снимка: "
            + ", ".join(changed[:5]),
        )


def _route_signature(active: ActiveRoute | None) -> object:
    """Сравнимый слепок маршрута: id, версия и остановки по всем полям."""
    if active is None:
        return None
    return (
        active.route_id, active.plan_version,
        tuple(
            (stop.sequence, stop.type.value, stop.order_id, stop.office_id,
             stop.arrival_eta, stop.departure_eta, stop.distance_from_prev_m,
             stop.window_violation_s)
            for stop in active.stops
        ),
    )


def _guard_versions_and_refusals(
    conn: psycopg.Connection,
    request: PlanRequest,
    snapshot: Snapshot,
    touched: set[UUID] | None = None,
) -> None:
    """Версии/статусы заявок и отказы на текущий момент равны снимку.

    touched=None (/assign): весь день обязан остаться NEW, как раньше.
    Для /reassign проверяются только затронутые прогоном заявки — их версии и
    статусы; чужие заявки меняться не боятся.
    """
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
    if touched is None:
        moved = sorted(
            str(order_id) for order_id, version in
            snapshot.order_versions.items()
            if current[order_id][0] != version or current[order_id][1] != "NEW"
        )
    else:
        moved = sorted(
            str(order_id) for order_id in touched
            if current[order_id][0] != snapshot.order_versions.get(order_id)
            or current[order_id][1] != snapshot.order_statuses.get(order_id)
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

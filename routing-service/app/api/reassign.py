"""POST /reassign: частичный перерасчёт дня по событию.

Порядок тот же, что у /assign (контракт — docs/backend-python.md в корне
репозитория, раздел `POST /reassign`): сохранённый план по request_id уходит
сразу после сверки содержания; сценарий и активные маршруты дня -> снимок ->
расчёт хвоста -> validate_solution (по зоне пересчёта) -> check_plan в режиме
REASSIGN -> write_plan. Ошибки — формат {"error": {"code", "message",
"details"}}; INFEASIBLE — 422 (перераспределение невозможно или
бессмысленно, БД не тронута). Все шесть типов события рассчитаны.

Java ReassignmentClient шлёт только request_id, now, algorithm и event:
дата дня и скорость берутся из singleton scenario_state. Перерасчёт считается
жадной вставкой, но planning_run/route помечаются algorithm запроса (его Java
сверяет при активации).
"""
from __future__ import annotations

import logging
from contextlib import nullcontext
from dataclasses import replace
from datetime import date
from typing import Iterable, Literal, Optional
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Header, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict
from psycopg_pool import ConnectionPool
import psycopg

from app.api.assign import (
    AssignState, _error, _map_error, _matrix_for, _pool_of, _schedule_callback,
)
from app.callback import CallbackSettings
from app.core.model import Problem
from app.core.reassign import (
    ReassignEvent, ReassignEventType, ReassignInfeasible, affected_couriers,
    reassign_zone, run_couriers, solve_reassign,
)
from app.core.validator import validate_solution
from app.db.plan_check import PlanCheckError, check_plan
from app.db.reading import (
    REASSIGN_STATUSES, SnapshotError, StoredPlan, find_stored_plan,
    load_active_plan, load_scenario_context, load_snapshot,
)
from app.db.writing import (
    PlanHeaders, PlanRequest, PlanWriteError, PlanWriteResult,
    ensure_replay_matches_command, write_plan,
)
from app.osrm.client import OsrmClient, OsrmUnavailable
from app.osrm.geometry import route_coordinates
from app.osrm.matrix import osrm_matrix_enabled

router = APIRouter()
logger = logging.getLogger("app.api.reassign")

# Кто принял решение по заявкам этого прогона (assignment.decided_by).
DECIDED_BY_BY_EVENT = {
    ReassignEventType.MANUAL_REASSIGN: "DISPATCHER",
}


class InvalidSolution(Exception):
    """Решение не прошло validate_solution (500)."""


class ReassignBody(BaseModel):
    """Тело Request Java ReassignmentClient: request_id, now, algorithm, event."""

    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    now: AwareDatetime
    algorithm: Literal["greedy", "ortools"]
    event: ReassignEvent


class UnassignedOut(BaseModel):
    order_id: UUID
    reason_code: str
    reason_text: str


class MetricsOut(BaseModel):
    total_distance_m: int
    violated_windows: int
    unassigned_count: int
    solve_time_ms: int


class ReassignOut(BaseModel):
    """Ответ /reassign — ровно поля контракта, ни одним больше."""

    request_id: UUID
    plan_version: str
    changed_couriers: list[UUID]
    assignments_written: int
    unassigned: list[UnassignedOut]
    metrics: MetricsOut


state = AssignState()


def _plan_request(body: ReassignBody, plan_date: date) -> PlanRequest:
    """PlanRequest прогона /reassign.

    Дата дня приходит из scenario_state (Java её не шлёт), тип команды —
    имя типа события (ReassignmentOperations.type()). Событие и тип команды
    write_plan сверяет с resolved.calculation команды (P02/P03).
    """
    return PlanRequest(
        request_id=body.request_id,
        now=body.now,
        algorithm=body.algorithm,
        plan_date=plan_date,
        run_type="REASSIGN",
        event=body.event,
        decided_by=DECIDED_BY_BY_EVENT.get(body.event.type, "SYSTEM"),
        command_type=body.event.type.value,
    )


def _out(request_id: UUID, *, plan_version: str,
         changed_couriers: list[UUID], assignments_written: int,
         unassigned: list[tuple[UUID, str, str]],
         metrics: dict[str, int]) -> ReassignOut:
    return ReassignOut(
        request_id=request_id,
        plan_version=plan_version,
        changed_couriers=changed_couriers,
        assignments_written=assignments_written,
        unassigned=[
            UnassignedOut(order_id=oid, reason_code=code, reason_text=text)
            for oid, code, text in unassigned
        ],
        metrics=MetricsOut(**metrics),
    )


def _changed_couriers(couriers: Iterable[UUID], event: ReassignEvent) -> list[UUID]:
    """Кого прогон изменил: получивших маршруты и затронутых событием.

    Java PartialPlanService сверяет ответ ровно с affected(event): для
    MANUAL_REASSIGN это {прежний исполнитель, target}, для COURIER_DELAYED —
    {courier}; прежний исполнитель входит, даже если его маршрут опустел и
    новых строк не получил.
    """
    ids = set(couriers)
    if event.courier_id is not None:
        ids.add(event.courier_id)
    if event.target_courier_id is not None:
        ids.add(event.target_courier_id)
    return sorted(ids, key=str)


def _stored_out(request_id: UUID, stored: StoredPlan,
                event: ReassignEvent) -> ReassignOut:
    return _out(
        request_id,
        plan_version=str(stored.plan_version),
        changed_couriers=_changed_couriers(stored.changed_couriers, event),
        assignments_written=stored.assignments_count,
        unassigned=[
            (u.order_id, u.reason_code, u.reason_text)
            for u in stored.unassigned
        ],
        metrics=dict(stored.metrics),
    )


def _result_out(request_id: UUID, result: PlanWriteResult,
                event: ReassignEvent) -> ReassignOut:
    return _out(
        request_id,
        plan_version=result.plan_version,
        changed_couriers=_changed_couriers(result.changed_couriers, event),
        assignments_written=result.assignments_written,
        unassigned=[
            (u.order_id, u.reason_code, u.reason_text)
            for u in result.unassigned
        ],
        metrics=dict(result.metrics),
    )


def _compute_and_write(
    pool: ConnectionPool[psycopg.Connection],
    body: ReassignBody,
    scenario_id: UUID,
    execution_token: UUID,
) -> PlanWriteResult:
    """Сценарий и активные маршруты дня -> снимок -> перестроение -> запись."""
    with pool.connection() as conn:
        # Java не передаёт scope/config: дата дня и скорость — из scenario_state.
        ctx = load_scenario_context(conn)
        active_routes = load_active_plan(conn, ctx.service_date)
        snapshot = load_snapshot(
            conn, ctx.service_date, body.now, body.algorithm,
            ctx.speed_kmh,
            allowed_statuses=REASSIGN_STATUSES,
            active_routes=active_routes,
        )

    problem: Problem = snapshot.problem
    if body.algorithm != "greedy":
        logger.info(
            "/reassign: request_id=%s algorithm=%s запроса, перерасчёт "
            "считается жадной вставкой",
            body.request_id, body.algorithm,
        )
    with (OsrmClient.from_env()
          if osrm_matrix_enabled() else nullcontext()) as client:
        matrix = _matrix_for(problem, client)
        solution = solve_reassign(problem, matrix, body.event)

        # Покрытие проверяем по зоне пересчёта: у неизменяемых и незатронутых
        # заявок решения этого прогона нет намеренно. Маршрут переписывается
        # целым и у того, кто только принял чужую заявку, — его хвост тоже в
        # зоне.
        cancelled = (body.event.order_ids if body.event.type
                     == ReassignEventType.CLIENT_CANCELLED else [])
        zone = reassign_zone(problem, cancelled=cancelled,
                             couriers=run_couriers(problem, body.event,
                                                   solution.assignments))
        violations = validate_solution(problem, solution, matrix,
                                       must_cover=zone)
        if violations:
            logger.error(
                "validate_solution (/reassign): %d нарушений: %s",
                len(violations),
                [f"{v.code}: {v.message}" for v in violations[:10]],
            )
            raise InvalidSolution("решение не прошло validate_solution")

        check_plan(snapshot, solution, body.now, body.algorithm,
                   run_type="REASSIGN", event=body.event)
        lines = route_coordinates(problem, solution, client) if client else {}
    result = write_plan(
        pool,
        _plan_request(body, ctx.service_date),
        PlanHeaders(scenario_id=scenario_id, execution_token=execution_token),
        snapshot,
        solution,
        road_coordinates=lines,
    )
    # Затронутые событием входят в changed_couriers, даже если маршрут им не
    # писался (прежний исполнитель при опустевшем маршруте, отказавшийся).
    affected = affected_couriers(problem, body.event)
    result = replace(
        result,
        changed_couriers=sorted(
            set(result.changed_couriers) | affected, key=str),
    )
    logger.info(
        "/reassign: request_id=%s event=%s orders=%d changed_couriers=%s "
        "solve_time_ms=%s plan_version=%s routes=%d assignments=%d "
        "unassigned=%d",
        body.request_id, body.event.type.value, len(zone),
        len(result.changed_couriers), result.metrics.get("solve_time_ms"),
        result.plan_version, len(solution.routes),
        result.assignments_written, len(result.unassigned),
    )
    return result


@router.post("/reassign", response_model=ReassignOut)
def post_reassign(
    request: Request,
    background_tasks: BackgroundTasks,
    body: ReassignBody,
    x_scenario_id: UUID = Header(..., alias="X-Scenario-ID"),
    x_execution_token: UUID = Header(..., alias="X-Execution-Token"),
) -> ReassignOut | JSONResponse:
    pool = _pool_of(request)
    if pool is None:
        logger.error("пул БД не настроен (ROUTEROAD_DB_*)")
        return _error(503, "UNAVAILABLE", "база данных не подключена")

    callback = getattr(request.app.state, "callback", None) \
        or CallbackSettings.from_env()
    if not callback.ready:
        logger.error("callback не настроен: %s", callback.problem)
        return _error(
            503, "UNAVAILABLE",
            "не настроен секрет callback "
            "(ROUTEROAD_PLANNING_CALLBACK_TOKEN, не менее 32 символов)",
        )

    # а) уже записанный план — сразу ответ, но только настоящему повтору:
    # тот же request_id с другим событием — 409 request_mismatch (P02).
    try:
        with pool.connection() as conn:
            stored = find_stored_plan(conn, body.request_id)
            if stored is not None:
                ctx = load_scenario_context(conn)
                ensure_replay_matches_command(
                    conn, _plan_request(body, ctx.service_date))
    except SnapshotError as exc:
        return _map_error(exc.code, str(exc))
    except PlanWriteError as exc:
        logger.error("/reassign: request_id=%s повтор отвергнут (%s): %s",
                     body.request_id, exc.code, exc)
        return _map_error(exc.code, str(exc), exc.reason)
    except psycopg.Error:
        logger.exception("БД недоступна (поиск сохранённого плана)")
        return _error(503, "UNAVAILABLE", "база данных недоступна")
    if stored is not None:
        logger.info(
            "/reassign: request_id=%s план уже записан, plan_version=%s "
            "(расчёт не повторяем)",
            body.request_id, stored.plan_version,
        )
        _schedule_callback(callback, background_tasks,
                           str(stored.plan_version), x_scenario_id,
                           x_execution_token)
        return _stored_out(body.request_id, stored, body.event)

    refused = state.try_start(body.request_id)
    if refused is not None:
        return _error(
            503, "UNAVAILABLE",
            "такой request_id уже считается" if refused == "INFLIGHT"
            else "достигнут предел одновременных расчётов",
        )
    try:
        result = _compute_and_write(pool, body, x_scenario_id,
                                    x_execution_token)
    except ReassignInfeasible as exc:
        # Диспетчер просит невозможное: не пишем ничего, объясняем в 422.
        logger.error("/reassign: request_id=%s не выполнимо: %s",
                     body.request_id, exc)
        return _error(422, "INFEASIBLE", str(exc))
    except SnapshotError as exc:
        return _map_error(exc.code, str(exc))
    except PlanWriteError as exc:
        logger.error("write_plan отказал (%s): %s", exc.code, exc)
        return _map_error(exc.code, str(exc), exc.reason)
    except (PlanCheckError, InvalidSolution) as exc:
        logger.error("решение /reassign не прошло проверку правил: %s", exc)
        return _error(500, "INTERNAL_ERROR",
                      "решение не прошло проверку правил")
    except OsrmUnavailable as exc:
        logger.error("OSRM недоступен, перерасчёт отменён: %s", exc)
        return _error(503, "UNAVAILABLE",
                      "сервер дорог (OSRM) недоступен")
    finally:
        state.finish(body.request_id)
    _schedule_callback(callback, background_tasks, result.plan_version,
                       x_scenario_id, x_execution_token)
    return _result_out(body.request_id, result, body.event)

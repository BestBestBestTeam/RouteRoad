"""POST /assign: расчёт и запись исходного плана дня.

Порядок (контракт — docs/backend-python.md в корне репозитория, раздел
`POST /assign`): сохранённый план по request_id уходит сразу;
повтор того же request_id во время расчёта и третий параллельный расчёт —
503 UNAVAILABLE; иначе снимок -> солвер -> validate_solution -> check_plan ->
write_plan. Расчёт идёт вне транзакций и без соединения пула: соединение
берётся только на чтение снимка и на короткую запись внутри write_plan.

OR-Tools, не вернувший решение, пустой план не пишет: считаем greedy, в БД
уходит фактический algorithm=GREEDY, в лог — WARNING, ответ всё равно 200.

Ошибки — формат {"error": {"code", "message", "details"}} из app.api.main;
STALE отдаётся кодом CONFLICT с details {"stale": true} (так согласовано с
Java). Тот же request_id с другим по смыслу телом (algorithm, scope.date, now,
config) — 409 CONFLICT с details {"reason": "request_mismatch"}: сохранённый
план отдаётся только настоящему повтору. Ответ — ровно поля контракта, без
ничего лишнего.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import replace
from datetime import date, datetime
from typing import Literal, Optional
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Header, Request
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from psycopg_pool import ConnectionPool
import psycopg

from app.callback import (
    MODE_BEFORE_RESPONSE, CallbackSettings, send_plan_ready,
)
from app.core.greedy import GreedySolver
from app.core.model import Algorithm, Problem, Solution
from app.core.ortools_solver import OrToolsSolver
from app.core.time_matrix import TravelTimeMatrix, matrix_for
from app.core.validator import validate_solution
from app.db.plan_check import PlanCheckError, check_plan
from app.db.reading import (
    SnapshotError, StoredPlan, find_stored_plan, load_snapshot,
)
from app.db.writing import (
    PlanHeaders, PlanRequest, PlanWriteError, PlanWriteResult,
    ensure_replay_matches_command, write_plan,
)
from app.osrm.client import OsrmClient, OsrmUnavailable
from app.osrm.matrix import build_osrm_matrix, osrm_matrix_enabled

router = APIRouter()
logger = logging.getLogger("app.api.assign")

# Лимит OR-Tools в секундах; по умолчанию 8.
ORTOOLS_TIME_LIMIT_ENV = "ROUTEROAD_ORTOOLS_TIME_LIMIT_S"
ORTOOLS_TIME_LIMIT_DEFAULT_S = 8
# Не более двух одновременных расчётов на процесс.
MAX_PARALLEL_SOLVE = 2


class InvalidSolution(Exception):
    """Солвер выдал решение, не прошедшее validate_solution (500)."""


class ScopeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: date


class ConfigBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    speed_kmh: float = Field(gt=0, le=120)
    # Жёстких окон контракт не знает: только мягкий штраф.
    window_mode: Literal["soft"]


class AssignBody(BaseModel):
    """Тело AssignRequest: неизвестные поля — 400 (Java шлёт строго своё)."""

    model_config = ConfigDict(extra="forbid")

    request_id: UUID
    # AwareDatetime принимает и Z, и смещение (+07:00).
    now: AwareDatetime
    algorithm: Literal["greedy", "ortools"]
    scope: ScopeBody
    config: ConfigBody


class UnassignedOut(BaseModel):
    order_id: UUID
    reason_code: str
    reason_text: str


class MetricsOut(BaseModel):
    total_distance_m: int
    violated_windows: int
    unassigned_count: int
    solve_time_ms: int


class AssignOut(BaseModel):
    """Ответ /assign — ровно поля контракта, ни одним больше."""

    request_id: UUID
    plan_version: str
    routes_written: int
    assignments_written: int
    unassigned: list[UnassignedOut]
    metrics: MetricsOut


class AssignState:
    """In-flight запросы (защита от повтора во время расчёта) и семафор
    параллельных расчётов."""

    def __init__(self, max_parallel: int = MAX_PARALLEL_SOLVE) -> None:
        self._lock = threading.Lock()
        self._inflight: set[UUID] = set()
        self._semaphore = threading.Semaphore(max_parallel)

    def try_start(self, request_id: UUID) -> Optional[str]:
        """None — расчёт можно начинать; иначе причина отказа."""
        with self._lock:
            if request_id in self._inflight:
                return "INFLIGHT"
            if not self._semaphore.acquire(blocking=False):
                return "BUSY"
            self._inflight.add(request_id)
            return None

    def finish(self, request_id: UUID) -> None:
        with self._lock:
            self._inflight.discard(request_id)
            self._semaphore.release()


state = AssignState()

# Пауза между попытками callback; в тестах подменяется на no-op.
callback_sleep = time.sleep


def _error(status_code: int, code: str, message: str,
           details: object = None) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message,
                           "details": details}},
    )


def _map_error(code: str, message: str,
               reason: str | None = None) -> JSONResponse:
    """Коды SnapshotError/PlanWriteError -> HTTP (п. 3 задания).

    reason — машинная причина из PlanWriteError (например request_mismatch):
    Java различает по ней отказ «приказ устарел» и отказ «тело не то».
    """
    if code == "CONFLICT":
        return _error(409, "CONFLICT", message,
                      {"reason": reason} if reason else None)
    if code == "STALE":
        # Java по details.stale понимает, что нужен новый снимок.
        return _error(409, "CONFLICT", message, {"stale": True})
    if code == "UNAVAILABLE":
        return _error(503, "UNAVAILABLE", message)
    if code == "VALIDATION":
        return _error(400, "VALIDATION", message)
    return _error(500, "INTERNAL_ERROR", "внутренняя ошибка сервера")


def _ortools_time_limit_s() -> int:
    raw = os.environ.get(ORTOOLS_TIME_LIMIT_ENV)
    if raw is None:
        return ORTOOLS_TIME_LIMIT_DEFAULT_S
    try:
        return max(1, int(raw))
    except ValueError:
        logger.warning("%s=%r не число; беру %d", ORTOOLS_TIME_LIMIT_ENV,
                       raw, ORTOOLS_TIME_LIMIT_DEFAULT_S)
        return ORTOOLS_TIME_LIMIT_DEFAULT_S


def _matrix_for(problem: Problem) -> TravelTimeMatrix:
    """Матрица времени и расстояний: haversine (по умолчанию) или OSRM.

    ROUTEROAD_MATRIX=osrm — таблица на все точки снимка, один раз на расчёт:
    её же получают солвер и validate_solution (check_plan матрицу не читает и
    в OSRM не ходит). OsrmMatrix строится и закрывает соединение до расчёта,
    так что сеть во время солвера не дёргается вовсе. OsrmUnavailable наружу:
    503, прямой формулой отказ OSRM не подменяется.
    """
    if not osrm_matrix_enabled():
        return matrix_for(problem)
    with OsrmClient.from_env() as client:
        matrix = build_osrm_matrix(problem, client)
    logger.info(
        "матрица osrm: %s запрос=%.2f с пар_без_пути=%d",
        matrix.snap_stats.summary(), matrix.request_time_s,
        matrix.missing_pairs,
    )
    return matrix


def _out(request_id: UUID, *, plan_version: str, routes_written: int,
         assignments_written: int,
         unassigned: list[tuple[UUID, str, str]],
         metrics: dict[str, int]) -> AssignOut:
    return AssignOut(
        request_id=request_id,
        plan_version=plan_version,
        routes_written=routes_written,
        assignments_written=assignments_written,
        unassigned=[
            UnassignedOut(order_id=oid, reason_code=code,
                          reason_text=text)
            for oid, code, text in unassigned
        ],
        metrics=MetricsOut(**metrics),
    )


def _stored_out(request_id: UUID, stored: StoredPlan) -> AssignOut:
    return _out(
        request_id,
        plan_version=str(stored.plan_version),
        routes_written=stored.routes_count,
        assignments_written=stored.assignments_count,
        unassigned=[
            (u.order_id, u.reason_code, u.reason_text)
            for u in stored.unassigned
        ],
        metrics=dict(stored.metrics),
    )


def _result_out(request_id: UUID, result: PlanWriteResult) -> AssignOut:
    return _out(
        request_id,
        plan_version=result.plan_version,
        routes_written=result.routes_written,
        assignments_written=result.assignments_written,
        unassigned=[
            (u.order_id, u.reason_code, u.reason_text)
            for u in result.unassigned
        ],
        metrics=dict(result.metrics),
    )


def _pool_of(request: Request) -> Optional[ConnectionPool[psycopg.Connection]]:
    return getattr(request.app.state, "db_pool", None)


def _schedule_callback(
    callback: CallbackSettings,
    background_tasks: BackgroundTasks,
    plan_version: str,
    scenario_id: UUID,
    execution_token: UUID,
) -> None:
    """План уже в БД (commit прошёл): после ответа — фоновой задачей,
    до ответа — синхронно, но вне любых транзакций."""
    if callback.mode == MODE_BEFORE_RESPONSE:
        send_plan_ready(callback, plan_version, scenario_id,
                        execution_token, sleep=callback_sleep)
    else:
        background_tasks.add_task(send_plan_ready, callback, plan_version,
                                  scenario_id, execution_token,
                                  sleep=callback_sleep)


def _plan_request(body: AssignBody,
                  actual_algorithm: str | None = None) -> PlanRequest:
    """PlanRequest из тела: config входит целиком — по нему сверяется
    resolved.calculation команды (P02/P03).

    actual_algorithm — чем считали на самом деле, когда просили ortools, а
    решения не было. algorithm при этом остаётся присланным: команда Java
    описывает запрос, а не наш откат, и повтор должен проходить сверку.
    """
    return PlanRequest(
        request_id=body.request_id,
        now=body.now,
        algorithm=body.algorithm,
        plan_date=body.scope.date,
        speed_kmh=body.config.speed_kmh,
        window_mode=body.config.window_mode,
        actual_algorithm=actual_algorithm,
    )


def _solve(
    body: AssignBody, problem: Problem, matrix: TravelTimeMatrix
) -> tuple[Problem, Solution, str]:
    """Решение и фактический алгоритм.

    OR-Tools без решения (last_run_failed) — это не «всем заявкам нет места», а
    «мы не успели»: решение с одним NO_CAPACITY записывать нельзя, поэтому
    добираем greedy и пишем фактический GREEDY. Ответ при этом 200: план день
    устраивает, просто не оптимальный. Снимок перекладывается под greedy —
    check_plan сверяет алгоритм задачи, решения и запроса.
    """
    algorithm = body.algorithm
    if algorithm == "ortools":
        limit_s = _ortools_time_limit_s()
        solver = OrToolsSolver(time_limit_s=limit_s)
        solution = solver.solve(problem, matrix)
        if solver.last_run_failed:
            logger.warning(
                "/assign: request_id=%s OR-Tools не вернул решение "
                "(лимит %d с, заявок %d); пересчитываем greedy",
                body.request_id, limit_s, len(problem.orders),
            )
            algorithm = "greedy"
    if algorithm == "greedy":
        problem = problem.model_copy(update={"algorithm": Algorithm.GREEDY})
        solution = GreedySolver().solve(problem, matrix)
    return problem, solution, algorithm


def _compute_and_write(
    pool: ConnectionPool[psycopg.Connection],
    body: AssignBody,
    scenario_id: UUID,
    execution_token: UUID,
) -> PlanWriteResult:
    """Снимок (соединение сразу возвращается пулу) -> расчёт -> запись."""
    with pool.connection() as conn:
        snapshot = load_snapshot(conn, body.scope.date, body.now,
                                 body.algorithm, body.config.speed_kmh)

    # Одна матрица на весь расчёт: её же видят солвер и validate_solution.
    matrix = _matrix_for(snapshot.problem)
    problem, solution, algorithm = _solve(body, snapshot.problem, matrix)
    if algorithm != snapshot.problem.algorithm.value:
        # Снимок перекладываем под фактический алгоритм — под ним и проверяем.
        snapshot = replace(snapshot, problem=problem)

    violations = validate_solution(problem, solution, matrix)
    if violations:
        # Подробности — только в лог, наружу 500 без деталей.
        logger.error(
            "validate_solution: %d нарушений: %s", len(violations),
            [f"{v.code}: {v.message}" for v in violations[:10]],
        )
        raise InvalidSolution("решение не прошло validate_solution")

    # Проверка правил Java до записи: не прошло — 500, БД не тронута.
    check_plan(snapshot, solution, body.now, algorithm)
    result = write_plan(
        pool,
        _plan_request(body, actual_algorithm=algorithm),
        PlanHeaders(scenario_id=scenario_id,
                    execution_token=execution_token),
        snapshot,
        solution,
    )
    # request_id — UUID расчёта, не секрет; заголовки и секреты в лог не идут.
    # algorithm — фактический: при откате от ortools видно, чем считали.
    logger.info(
        "/assign: request_id=%s algorithm=%s orders=%d solve_time_ms=%s "
        "plan_version=%s routes=%d assignments=%d unassigned=%d",
        body.request_id, algorithm, len(problem.orders),
        result.metrics.get("solve_time_ms"), result.plan_version,
        result.routes_written, result.assignments_written,
        len(result.unassigned),
    )
    return result


@router.post("/assign", response_model=AssignOut)
def post_assign(
    request: Request,
    background_tasks: BackgroundTasks,
    body: AssignBody,
    x_scenario_id: UUID = Header(..., alias="X-Scenario-ID"),
    x_execution_token: UUID = Header(..., alias="X-Execution-Token"),
) -> AssignOut | JSONResponse:
    pool = _pool_of(request)
    if pool is None:
        logger.error("пул БД не настроен (ROUTEROAD_DB_*)")
        return _error(503, "UNAVAILABLE", "база данных не подключена")

    # Без межсервисного секрета callback обречён — не считаем зря (503),
    # /generate-scenario при этом продолжает работать.
    callback = getattr(request.app.state, "callback", None) \
        or CallbackSettings.from_env()
    if not callback.ready:
        logger.error("callback не настроен: %s", callback.problem)
        return _error(
            503, "UNAVAILABLE",
            "не настроен секрет callback "
            "(ROUTEROAD_PLANNING_CALLBACK_TOKEN, не менее 32 символов)",
        )

    # а) уже записанный план — сразу сохранённый ответ, но только настоящему
    # повтору: тот же request_id с другим по смыслу телом — 409 (P02).
    try:
        with pool.connection() as conn:
            stored = find_stored_plan(conn, body.request_id)
            if stored is not None:
                ensure_replay_matches_command(conn, _plan_request(body))
    except PlanWriteError as exc:
        logger.error("/assign: request_id=%s повтор отвергнут (%s): %s",
                     body.request_id, exc.code, exc)
        return _map_error(exc.code, str(exc), exc.reason)
    except psycopg.Error:
        logger.exception("БД недоступна (поиск сохранённого плана)")
        return _error(503, "UNAVAILABLE", "база данных недоступна")
    if stored is not None:
        logger.info(
            "/assign: request_id=%s план уже записан, plan_version=%s "
            "(расчёт не повторяем)",
            body.request_id, stored.plan_version,
        )
        # Повторная доставка: сохранённый план уведомляется снова, apply
        # Java идемпотентен по completed_token.
        _schedule_callback(callback, background_tasks,
                           str(stored.plan_version), x_scenario_id,
                           x_execution_token)
        return _stored_out(body.request_id, stored)

    # б/в) in-flight и не более MAX_PARALLEL_SOLVE расчётов.
    refused = state.try_start(body.request_id)
    if refused is not None:
        return _error(
            503, "UNAVAILABLE",
            "такой request_id уже считается" if refused == "INFLIGHT"
            else "достигнут предел одновременных расчётов",
        )
    try:
        # г) расчёт и запись; свои ошибки маппим, прочее — общий 500.
        result = _compute_and_write(pool, body, x_scenario_id,
                                    x_execution_token)
    except SnapshotError as exc:
        return _map_error(exc.code, str(exc))
    except PlanWriteError as exc:
        logger.error("write_plan отказал (%s): %s", exc.code, exc)
        return _map_error(exc.code, str(exc), exc.reason)
    except PlanCheckError as exc:
        logger.error("check_plan отказал (%s): %s", exc.code, exc)
        return _error(500, "INTERNAL_ERROR",
                      "решение не прошло проверку правил")
    except InvalidSolution:
        return _error(500, "INTERNAL_ERROR",
                      "решение не прошло проверку правил")
    except OsrmUnavailable as exc:
        # Дороги посчитать нечем: 503 без подмены матрицы прямой формулой.
        logger.error("OSRM недоступен, расчёт отменён: %s", exc)
        return _error(503, "UNAVAILABLE",
                      "сервер дорог (OSRM) недоступен")
    finally:
        state.finish(body.request_id)
    # 3. План закоммичен и транзакция закрыта — уведомляем Java.
    _schedule_callback(callback, background_tasks, result.plan_version,
                       x_scenario_id, x_execution_token)
    return _result_out(body.request_id, result)

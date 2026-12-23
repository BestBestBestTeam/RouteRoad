"""HTTP API: POST /generate-scenario, POST /assign, POST /reassign, GET /health.

Ошибки — единым форматом {"error": {"code", "message", "details"}}
(контракт — docs/backend-python.md в корне репозитория, раздел «Ошибки»):
валидация запроса даёт 400 VALIDATION_ERROR вместо стандартного 422 FastAPI,
необработанная ошибка —
500 INTERNAL_ERROR без стека в ответе (стек только в лог сервера).

Пул БД для /assign создаётся на старте из ROUTEROAD_DB_*; без них сервис
поднимается и продолжает генерировать сценарии, а /assign отвечает
503 UNAVAILABLE.

Запуск: uvicorn app.api.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from psycopg_pool import ConnectionPool
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.assign import router as assign_router
from app.api.reassign import router as reassign_router
from app.callback import CallbackSettings
from app.db.connection import DbConfigError, DbSettings, create_pool
from app.generator.dto import (
    GeneratedScenario, ScenarioGenerationRequest, generate_scenario,
)
from app.logging_setup import configure_logging, silence_upgrade_noise

logger = logging.getLogger("app.api")

# Логи настраиваем при импорте: uvicorn импортирует это приложение до того,
# как начнёт обрабатывать запросы.
LOG_LEVEL = configure_logging()


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    # dictConfig uvicorn может пересобрать логгеры — фильтр от upgrade-шума
    # ставим заново (функция идемпотентна).
    silence_upgrade_noise()
    settings: DbSettings | None = None
    pool: ConnectionPool[psycopg.Connection] | None = None
    try:
        settings = DbSettings.from_env()
        pool = create_pool(settings)
        # База может подниматься медленнее сервиса — открываем без ожидания,
        # ошибки подключения всплывут при первом borrow в /assign.
        pool.open(wait=False)
    except DbConfigError as exc:
        logger.error("ROUTEROAD_DB_* не настроены (%s) — /assign 503", exc)
        pool = None
    app.state.db_pool = pool
    # Callback настраивается всегда (даже битый): /assign сам решит по
    # callback.ready, а /generate-scenario работает в любом случае.
    callback = CallbackSettings.from_env()
    if not callback.ready:
        logger.error("callback выключен: %s — /assign будет отвечать 503",
                     callback.problem)
    app.state.callback = callback
    # Пароль Бearer-секрета в лог не идёт: только адрес, режим и длина секрета.
    logger.info(
        "routing-service: уровень логов %s, БД %s:%s/%s (timeout пула %s с), "
        "callback %s (режим %s, секрет %d симв.)",
        logging.getLevelName(LOG_LEVEL),
        settings.host if settings else "-", settings.port if settings else "-",
        settings.dbname if settings else "-",
        settings.pool_timeout_s if settings else "-",
        callback.java_url if callback.ready else "не настроен",
        callback.mode, len(callback.token),
    )
    try:
        yield
    finally:
        if pool is not None:
            pool.close()


app = FastAPI(title="RouteRoad routing service", lifespan=_lifespan)
app.include_router(assign_router)
app.include_router(reassign_router)


def _error(
    status_code: int, code: str, message: str, details: Any = None
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message, "details": details}},
    )


@app.exception_handler(RequestValidationError)
def _on_validation_error(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    # ctx может содержать не сериализуемые объекты, берём только поля loc/msg/type.
    details = [
        {
            "loc": [str(part) for part in err["loc"]],
            "msg": str(err["msg"]),
            "type": str(err["type"]),
        }
        for err in exc.errors()
    ]
    return _error(400, "VALIDATION_ERROR", "запрос не прошёл проверку", details)


@app.exception_handler(StarletteHTTPException)
def _on_http_error(
    request: Request, exc: StarletteHTTPException
) -> JSONResponse:
    # 404 от маршрутизации и 405 (не тот метод) приходят как HTTPException.
    if exc.status_code == 404:
        return _error(404, "NOT_FOUND", "ресурс не найден")
    if 400 <= exc.status_code < 500:
        return _error(exc.status_code, "VALIDATION_ERROR", "запрос некорректен")
    return _error(exc.status_code, "INTERNAL_ERROR", "внутренняя ошибка сервера")


@app.exception_handler(Exception)
def _on_internal_error(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("необработанная ошибка в %s %s", request.method, request.url.path)
    return _error(500, "INTERNAL_ERROR", "внутренняя ошибка сервера")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/generate-scenario", response_model=GeneratedScenario)
def post_generate_scenario(
    request: ScenarioGenerationRequest,
) -> GeneratedScenario:
    return generate_scenario(request)

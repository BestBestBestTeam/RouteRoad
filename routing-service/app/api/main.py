"""HTTP API: POST /generate-scenario и GET /health.

Ошибки — единым форматом {"error": {"code", "message", "details"}}
(contract-python.md, раздел 10): валидация запроса даёт 400
VALIDATION_ERROR вместо стандартного 422 FastAPI, необработанная ошибка —
500 INTERNAL_ERROR без стека в ответе (стек только в лог сервера).

Запуск: uvicorn app.api.main:app --host 0.0.0.0 --port 8000
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.generator.dto import (
    GeneratedScenario, ScenarioGenerationRequest, generate_scenario,
)

logger = logging.getLogger("app.api")

app = FastAPI(title="RouteRoad routing service")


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

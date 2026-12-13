"""Callback POST /plans/ready на Java после записи плана.

Java (PlanReadyController -> PlanningReadyService) принимает
{"plan_version": "42"} с Bearer-секретом и заголовками X-Scenario-ID /
X-Execution-Token и отвечает 204. Применение плана идемпотентно: HTTP-ответ
/assign и callback проходят через один BusinessCommandService.apply, повтор
(тот же completed_token и версия) — no-op, поэтому повторная доставка
безопасна, а порядок не влияет на корректность.

Порядок отправки задаёт ROUTEROAD_CALLBACK_MODE:
* after_response (по умолчанию) — фоновая задача после ответа /assign;
* before_response — до ответа, но строго после commit и вне транзакции.

send_plan_ready никогда не бросает: недоступная Java не меняет ответ /assign
и не откатывает план, ошибка только логируется.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Optional
from uuid import UUID

import httpx

logger = logging.getLogger("app.callback")

JAVA_URL_ENV = "ROUTEROAD_JAVA_URL"
CALLBACK_TOKEN_ENV = "ROUTEROAD_PLANNING_CALLBACK_TOKEN"
CALLBACK_MODE_ENV = "ROUTEROAD_CALLBACK_MODE"

JAVA_URL_DEFAULT = "http://backend:8080"
# PlanReadyController: @PostMapping("/plans/ready") без префикса /api
# (это же подтверждает securityMatcher("/plans/ready") в
# PlanningCallbackSecurity).
CALLBACK_PATH = "/plans/ready"
# PlanningCallbackSecurity отказывает, если секрет короче 32 символов.
MIN_TOKEN_LEN = 32

MODE_AFTER_RESPONSE = "after_response"
MODE_BEFORE_RESPONSE = "before_response"

REQUEST_TIMEOUT_S = 5.0
MAX_ATTEMPTS = 3
# Паузы перед второй, третьей и последующими попытками.
RETRY_DELAYS_S = (0.5, 1.0, 2.0)


@dataclass(frozen=True)
class CallbackSettings:
    java_url: str
    token: str
    mode: str = MODE_AFTER_RESPONSE
    # Пусто — настройки пригодны; иначе — причина, почему callback выключен.
    problem: str = ""
    # Только для тестов (httpx.MockTransport); из окружения не берётся.
    transport: Any = field(default=None, compare=False)

    @property
    def ready(self) -> bool:
        # Проверка дублирует from_env: вручную собранные настройки (тесты)
        # не должны «пропускать» callback с коротким секретом.
        return (not self.problem
                and len(self.token) >= MIN_TOKEN_LEN
                and self.mode in (MODE_AFTER_RESPONSE, MODE_BEFORE_RESPONSE))

    @property
    def url(self) -> str:
        return self.java_url.rstrip("/") + CALLBACK_PATH

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None
                 ) -> "CallbackSettings":
        source = os.environ if env is None else env
        java_url = source.get("ROUTEROAD_JAVA_URL") or JAVA_URL_DEFAULT
        token = source.get(CALLBACK_TOKEN_ENV) or ""
        mode = source.get(CALLBACK_MODE_ENV) or MODE_AFTER_RESPONSE
        problems: list[str] = []
        if len(token) < MIN_TOKEN_LEN:
            problems.append(
                f"{CALLBACK_TOKEN_ENV} не задан или короче "
                f"{MIN_TOKEN_LEN} символов (Java с таким секретом сама "
                f"отказывается работать)"
            )
        if mode not in (MODE_AFTER_RESPONSE, MODE_BEFORE_RESPONSE):
            problems.append(
                f"{CALLBACK_MODE_ENV}={mode!r}: ожидается "
                f"{MODE_AFTER_RESPONSE} или {MODE_BEFORE_RESPONSE}"
            )
        return cls(java_url=java_url, token=token, mode=mode,
                   problem="; ".join(problems))


@dataclass(frozen=True)
class CallbackResult:
    """Итог отправки для логов и тестов."""

    ok: bool
    attempts: int
    status_code: Optional[int]  # None — ответа не было (сеть)


def _retryable(status_code: int) -> bool:
    # 401/403/409 (и прочие 4xx) повторять бессмысленно.
    return status_code == 429 or status_code >= 500


def send_plan_ready(
    settings: CallbackSettings,
    plan_version: str,
    scenario_id: UUID,
    execution_token: UUID,
    *,
    transport: Any = None,
    sleep: Callable[[float], None] = time.sleep,
) -> CallbackResult:
    """До MAX_ATTEMPTS попыток; бросать не может в принципе."""
    if not settings.ready:
        logger.error("callback не настроен: %s", settings.problem)
        return CallbackResult(ok=False, attempts=0, status_code=None)
    headers = {
        "Authorization": f"Bearer {settings.token}",
        "X-Scenario-ID": str(scenario_id),
        "X-Execution-Token": str(execution_token),
    }
    payload = {"plan_version": plan_version}
    last_status: Optional[int] = None
    client_transport = transport if transport is not None else settings.transport
    with httpx.Client(timeout=REQUEST_TIMEOUT_S,
                      transport=client_transport) as client:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                response = client.post(settings.url, json=payload,
                                       headers=headers)
                last_status = response.status_code
                if 200 <= response.status_code < 300:
                    logger.info(
                        "callback /plans/ready: план %s доставлен за %d "
                        "попыток (HTTP %d)",
                        plan_version, attempt, response.status_code,
                    )
                    return CallbackResult(ok=True, attempts=attempt,
                                          status_code=response.status_code)
                if not _retryable(response.status_code):
                    # Секрет не тот (401/403), расчёт уже погашен или чужое
                    # поколение (409) — повтор ничего не изменит.
                    logger.error(
                        "callback /plans/ready: план %s отклонён HTTP %d, "
                        "не повторяем",
                        plan_version, response.status_code,
                    )
                    return CallbackResult(ok=False, attempts=attempt,
                                          status_code=response.status_code)
                logger.warning(
                    "callback /plans/ready: попытка %d -> HTTP %d",
                    attempt, response.status_code,
                )
            except httpx.HTTPError as error:
                last_status = None
                logger.warning(
                    "callback /plans/ready: попытка %d — сбой сети (%s)",
                    attempt, type(error).__name__,
                )
            if attempt < MAX_ATTEMPTS:
                sleep(RETRY_DELAYS_S[min(attempt - 1,
                                         len(RETRY_DELAYS_S) - 1)])
    logger.error(
        "callback /plans/ready: план %s не доставлен за %d попыток "
        "(последний статус %s); Java доведёт сама по HTTP-ответу /assign",
        plan_version, MAX_ATTEMPTS, last_status,
    )
    return CallbackResult(ok=False, attempts=MAX_ATTEMPTS,
                          status_code=last_status)

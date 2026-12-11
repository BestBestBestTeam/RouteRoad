"""app/callback.py: настройки из окружения и доставка /plans/ready.

Сеть подменяется httpx.MockTransport, паузы — фиктивной sleep; реальных
задержек в тесте нет.
"""
from __future__ import annotations

import json
import logging
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest

from app.callback import JAVA_URL_DEFAULT, CallbackSettings, send_plan_ready

TOKEN = "t" * 40


def settings(**overrides: Any) -> CallbackSettings:
    base: dict[str, Any] = {
        "java_url": "http://java.test:8080",
        "token": TOKEN,
        "mode": "after_response",
        "problem": "",
    }
    base.update(overrides)
    return CallbackSettings(**base)


def scripted_transport(script: list[Any]
                       ) -> tuple[httpx.MockTransport, list[httpx.Request]]:
    """script — ответы по порядку (int — код ответа, исключение — бросить);
    после исчерпания повторяется последний элемент."""
    requests: list[httpx.Request] = []
    counter = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        item = script[min(counter["n"], len(script) - 1)]
        counter["n"] += 1
        if isinstance(item, BaseException):
            raise item
        return httpx.Response(item)

    return httpx.MockTransport(handler), requests


def deliver(script: list[Any], *, scenario_id: UUID | None = None,
            token: UUID | None = None,
            st: CallbackSettings | None = None,
            ) -> tuple[Any, list[httpx.Request], list[float]]:
    """Один send_plan_ready с подменой сети и пауз."""
    sleeps: list[float] = []
    transport, requests = scripted_transport(script)
    result = send_plan_ready(
        st or settings(), "42", scenario_id or uuid4(), token or uuid4(),
        transport=transport, sleep=lambda s: sleeps.append(s),
    )
    return result, requests, sleeps


def test_from_env_defaults() -> None:
    st = CallbackSettings.from_env({})
    assert st.java_url == JAVA_URL_DEFAULT
    assert st.mode == "after_response"
    assert not st.ready  # секрета нет
    assert "32" in st.problem


def test_from_env_complete() -> None:
    st = CallbackSettings.from_env({
        "ROUTEROAD_JAVA_URL": "http://java:9090/",
        "ROUTEROAD_PLANNING_CALLBACK_TOKEN": TOKEN,
        "ROUTEROAD_CALLBACK_MODE": "before_response",
    })
    assert st.ready
    assert st.url == "http://java:9090/plans/ready"
    assert st.mode == "before_response"


def test_from_env_short_token() -> None:
    st = CallbackSettings.from_env(
        {"ROUTEROAD_PLANNING_CALLBACK_TOKEN": "korotkiy"})
    assert not st.ready
    assert "32" in st.problem


def test_from_env_bad_mode() -> None:
    st = CallbackSettings.from_env({
        "ROUTEROAD_PLANNING_CALLBACK_TOKEN": TOKEN,
        "ROUTEROAD_CALLBACK_MODE": "never",
    })
    assert not st.ready
    assert "MODE" in st.problem.upper()


def test_success_sends_contract_request() -> None:
    scenario_id, token = uuid4(), uuid4()
    result, requests, sleeps = deliver([204], scenario_id=scenario_id,
                                       token=token)
    assert (result.ok, result.attempts, result.status_code) == (True, 1, 204)
    assert sleeps == []
    request = requests[0]
    assert request.method == "POST"
    assert request.url.path == "/plans/ready"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request.headers["X-Scenario-ID"] == str(scenario_id)
    assert request.headers["X-Execution-Token"] == str(token)
    assert json.loads(request.content) == {"plan_version": "42"}


def test_any_2xx_is_success() -> None:
    result, _, _ = deliver([200])
    assert result.ok and result.attempts == 1


def test_retry_on_5xx_then_success() -> None:
    result, requests, sleeps = deliver([503, 204])
    assert result.ok and result.attempts == 2
    assert len(requests) == 2
    assert sleeps == [0.5]


def test_retry_on_429() -> None:
    result, requests, _ = deliver([429, 204])
    assert result.ok and result.attempts == 2


@pytest.mark.parametrize("code", [401, 403, 409])
def test_no_retry_on_auth_and_conflict(code: int) -> None:
    result, requests, sleeps = deliver([code])
    assert not result.ok
    assert result.status_code == code
    assert len(requests) == 1
    assert sleeps == []


def test_exhausts_five_hundred() -> None:
    result, requests, sleeps = deliver([500])
    assert not result.ok
    assert result.attempts == 3
    assert result.status_code == 500
    assert len(requests) == 3
    assert sleeps == [0.5, 1.0]


def test_network_error_retried_and_exhausted() -> None:
    result, requests, sleeps = deliver([httpx.ConnectError("net puti")])
    assert not result.ok
    assert result.status_code is None
    assert result.attempts == 3
    assert len(requests) == 3
    assert sleeps == [0.5, 1.0]


def test_unconfigured_never_touches_network() -> None:
    broken = settings(problem="sekreta net")
    result, requests, _ = deliver([204], st=broken)
    assert not result.ok
    assert result.attempts == 0
    assert requests == []


def test_success_logs_info(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.INFO, logger="app.callback"):
        result, _, _ = deliver([503, 204])
    assert result.ok
    messages = [(r.levelname, r.getMessage()) for r in caplog.records]
    assert any(
        level == "INFO" and "план 42" in message
        and "за 2 попыток" in message and "204" in message
        for level, message in messages
    ), messages


def test_secret_never_reaches_logs(caplog: pytest.LogCaptureFixture) -> None:
    """Ни при успехе, ни при отказе секрет не должен попасть в лог."""
    with caplog.at_level(logging.DEBUG, logger="app.callback"):
        deliver([204])
        deliver([500])
        deliver([httpx.ConnectError("net puti")])
    assert TOKEN not in caplog.text

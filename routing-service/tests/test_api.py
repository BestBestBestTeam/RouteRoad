"""HTTP API: успешная генерация, детерминизм по seed, формат ошибок, /health."""
from __future__ import annotations

import logging
from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.api.main as api
from app.generator.dto import GeneratedScenario

client = TestClient(api.app)

BODY: dict[str, Any] = {
    "date": "2026-11-09",
    "seed": 1,
    "config": {
        "n_orders": 6, "n_couriers": 3, "window_width": "medium",
        "n_offices": 2,
    },
}


def config_body(**config: Any) -> dict[str, Any]:
    return {**BODY, "config": {**BODY["config"], **config}}


def assert_error(response: Any, status: int, code: str) -> dict[str, Any]:
    assert response.status_code == status
    error = response.json()["error"]
    assert set(error) == {"code", "message", "details"}
    assert error["code"] == code
    assert error["message"]
    return error


def test_generate_scenario_ok() -> None:
    response = client.post("/generate-scenario", json=BODY)
    assert response.status_code == 200
    data = response.json()
    scenario = GeneratedScenario.model_validate(data)
    assert len(scenario.offices) == 2
    assert len(scenario.couriers) == 3
    assert len(scenario.orders) == 6
    # Контракт в JSON: Long строкой, время с зоной +07:00, статус NEW.
    order = data["orders"][0]
    assert order["version"] == "1"
    assert order["status"] == "NEW"
    assert order["window_from"].endswith("+07:00")
    assert data["date"] == "2026-11-09"


def test_same_seed_same_scenario() -> None:
    first = client.post("/generate-scenario", json=BODY).content
    second = client.post("/generate-scenario", json=BODY).content
    assert first == second
    other = client.post("/generate-scenario", json={**BODY, "seed": 2}).content
    assert other != first


@pytest.mark.parametrize("body", [
    config_body(window_width="wide"),
    config_body(n_orders=0),
    config_body(speed_kmh=0),
    {},
])
def test_validation_error_400(body: dict[str, Any]) -> None:
    error = assert_error(client.post("/generate-scenario", json=body),
                         400, "VALIDATION_ERROR")
    assert error["details"]


def test_default_config_ok() -> None:
    response = client.post("/generate-scenario", json={**BODY, "config": {}})
    assert response.status_code == 200
    assert response.json()["config"]["n_orders"] == 20


def test_health() -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


@pytest.mark.parametrize(("method", "path", "status", "code"), [
    ("get", "/nope", 404, "NOT_FOUND"),
    ("get", "/generate-scenario", 405, "VALIDATION_ERROR"),
])
def test_http_errors_in_contract_format(
    method: str, path: str, status: int, code: str
) -> None:
    error = assert_error(getattr(client, method)(path), status, code)
    assert error["details"] is None


def test_unhandled_error_500_without_stack(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(request: Any) -> GeneratedScenario:
        raise RuntimeError("тайна сервера")

    monkeypatch.setattr(api, "generate_scenario", boom)
    # raise_server_exceptions=False — иначе TestClient сам бросит ошибку вместо 500.
    with TestClient(api.app, raise_server_exceptions=False) as failing:
        response = failing.post("/generate-scenario", json=BODY)
    error = assert_error(response, 500, "INTERNAL_ERROR")
    assert error["details"] is None
    # Стек и текст исключения в ответ не попадают.
    assert "Traceback" not in response.text
    assert "RuntimeError" not in response.text
    assert "тайна сервера" not in response.text


class _NoopPool:
    """Пул для теста запуска: настоящих соединений не открываем."""

    timeout = 5.0

    def open(self, wait: bool = True) -> None:
        pass

    def close(self) -> None:
        pass


def test_startup_line_keeps_secrets_out(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
) -> None:
    """Строка запуска: адрес БД, timeout пула и длина секрета — да;
    сами пароль и Bearer-секрет — нет."""
    monkeypatch.setenv("ROUTEROAD_DB_USER", "rr")
    monkeypatch.setenv("ROUTEROAD_DB_PASSWORD", "parol-123456")
    monkeypatch.setenv("ROUTEROAD_DB_POOL_TIMEOUT_S", "3")
    monkeypatch.setenv("ROUTEROAD_PLANNING_CALLBACK_TOKEN", "s" * 40)
    monkeypatch.setattr(api, "create_pool",
                        lambda settings: _NoopPool())  # type: ignore[arg-type]
    saved = getattr(api.app.state, "db_pool", None)
    with caplog.at_level(logging.INFO, logger="app.api"):
        with TestClient(api.app):
            pass
    api.app.state.db_pool = saved
    text = caplog.text
    assert "timeout пула 3.0 с" in text
    assert "секрет 40 симв." in text
    assert "parol-123456" not in text
    assert "s" * 40 not in text

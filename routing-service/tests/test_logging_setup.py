"""app/logging_setup.py: уровень из окружения, вывод записей app.*, фильтр
upgrade-шума uvicorn."""
from __future__ import annotations

import logging
from typing import Iterator

import pytest

from app.logging_setup import (
    DEFAULT_LEVEL, HANDLER_MARKER, LOG_LEVEL_ENV, UPGRADE_NOISE,
    UpgradeNoiseFilter, configure_logging, level_from_env,
    silence_upgrade_noise,
)


def our_handlers() -> list[logging.Handler]:
    return [h for h in logging.getLogger().handlers
            if getattr(h, HANDLER_MARKER, False)]


@pytest.fixture()
def clean_logging() -> Iterator[None]:
    """Гасит наши настройки логирования до и после теста, чтобы не травить
    остальные тесты общим корневым логгером."""
    root = logging.getLogger()
    app_logger = logging.getLogger("app")
    uvicorn_logger = logging.getLogger("uvicorn.error")
    saved_app_level = app_logger.level
    saved_filters = list(uvicorn_logger.filters)

    def drop_ours() -> None:
        for handler in our_handlers():
            root.removeHandler(handler)
            handler.close()
        for noise in [f for f in uvicorn_logger.filters
                      if isinstance(f, UpgradeNoiseFilter)]:
            uvicorn_logger.removeFilter(noise)

    drop_ours()
    yield
    drop_ours()
    app_logger.setLevel(saved_app_level)
    for noise in list(uvicorn_logger.filters):
        uvicorn_logger.removeFilter(noise)
    for saved in saved_filters:
        uvicorn_logger.addFilter(saved)


def test_default_level_is_info() -> None:
    assert level_from_env({}) == logging.INFO
    assert DEFAULT_LEVEL == "INFO"


def test_level_from_env_override() -> None:
    assert level_from_env({LOG_LEVEL_ENV: "debug"}) == logging.DEBUG
    assert level_from_env({LOG_LEVEL_ENV: " WARNING "}) == logging.WARNING


def test_level_from_env_bad_value_falls_back(capsys) -> None:
    assert level_from_env({LOG_LEVEL_ENV: "grom"}) == logging.INFO
    assert LOG_LEVEL_ENV in capsys.readouterr().err


def test_info_record_from_app_logger_is_captured(
    clean_logging, caplog: pytest.LogCaptureFixture,
) -> None:
    configure_logging({})
    with caplog.at_level(logging.INFO, logger="app.callback"):
        logging.getLogger("app.callback").info(
            "callback /plans/ready: план 42 доставлен за 1 попыток (HTTP 204)")
    messages = [(r.levelname, r.getMessage()) for r in caplog.records]
    assert any(
        level == "INFO" and "доставлен за 1 попыток" in message
        and "план 42" in message
        for level, message in messages
    ), messages


def test_upgrade_noise_is_filtered(
    clean_logging, caplog: pytest.LogCaptureFixture,
) -> None:
    configure_logging({})
    errors = logging.getLogger("uvicorn.error")
    with caplog.at_level(logging.INFO, logger="uvicorn.error"):
        for noisy in UPGRADE_NOISE:
            errors.warning(noisy)
        errors.warning("Something else important")
    text = caplog.text
    for noisy in UPGRADE_NOISE:
        assert noisy not in text
    assert "Something else important" in text


def test_configure_logging_is_idempotent(clean_logging) -> None:
    configure_logging({})
    configure_logging({})
    assert len(our_handlers()) == 1


def test_handler_level_follows_env(clean_logging) -> None:
    configure_logging({LOG_LEVEL_ENV: "WARNING"})
    handler = our_handlers()[0]
    assert handler.level == logging.WARNING
    assert logging.getLogger("app").level == logging.WARNING
    silence_upgrade_noise()
    assert any(isinstance(f, UpgradeNoiseFilter)
               for f in logging.getLogger("uvicorn.error").filters)

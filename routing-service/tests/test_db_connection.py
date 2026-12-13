"""app/db/connection.py: настройки из окружения, включая таймаут пула
(ROUTEROAD_DB_POOL_TIMEOUT_S)."""
from __future__ import annotations

import pytest

from app.db.connection import (
    POOL_TIMEOUT_DEFAULT_S, POOL_TIMEOUT_ENV, DbConfigError, DbSettings,
    create_pool,
)

BASE = {
    "ROUTEROAD_DB_USER": "rr",
    "ROUTEROAD_DB_PASSWORD": "secret",
}


def settings_from(**overrides: str) -> DbSettings:
    env = {**BASE, **overrides}
    return DbSettings.from_env(env)


def test_pool_timeout_default() -> None:
    assert POOL_TIMEOUT_DEFAULT_S == 5.0
    assert settings_from().pool_timeout_s == 5.0


def test_pool_timeout_from_env() -> None:
    assert settings_from(**{POOL_TIMEOUT_ENV: "1.5"}).pool_timeout_s == 1.5
    assert settings_from(**{POOL_TIMEOUT_ENV: "12"}).pool_timeout_s == 12.0


@pytest.mark.parametrize("value", ["abc", "5s", "-1", "0"])
def test_pool_timeout_bad_value(value: str) -> None:
    with pytest.raises(DbConfigError) as info:
        settings_from(**{POOL_TIMEOUT_ENV: value})
    assert POOL_TIMEOUT_ENV in str(info.value)


def test_create_pool_uses_settings_timeout() -> None:
    pool = create_pool(settings_from())
    try:
        assert pool.timeout == POOL_TIMEOUT_DEFAULT_S
    finally:
        pool.close()


def test_create_pool_timeout_override() -> None:
    pool = create_pool(settings_from(**{POOL_TIMEOUT_ENV: "9"}), timeout_s=2)
    try:
        assert pool.timeout == 2.0
    finally:
        pool.close()

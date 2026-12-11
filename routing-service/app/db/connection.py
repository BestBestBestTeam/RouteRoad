"""Настройки подключения к PostgreSQL из окружения и пул соединений.

Имена переменных согласованы с Java (backend/src/main/resources/application.yml
и compose.yaml): хост по умолчанию как у сервиса postgres в compose, БД
routeroad, порт 5432; пользователь и пароль обязательны — в compose они тоже
задаются без значения по умолчанию.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Mapping

import psycopg
from psycopg import conninfo as pg_conninfo
from psycopg_pool import ConnectionPool


class DbConfigError(Exception):
    """Переменные окружения ROUTEROAD_DB_* заданы неверно."""


@dataclass(frozen=True)
class DbSettings:
    host: str
    port: int
    dbname: str
    user: str
    password: str

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "DbSettings":
        """Значения по умолчанию — как в compose.yaml (main)."""
        source = os.environ if env is None else env
        host = source.get("ROUTEROAD_DB_HOST") or "postgres"
        port_text = source.get("ROUTEROAD_DB_PORT") or "5432"
        dbname = source.get("ROUTEROAD_DB_NAME") or "routeroad"
        user = source.get("ROUTEROAD_DB_USER") or ""
        password = source.get("ROUTEROAD_DB_PASSWORD") or ""
        if not user or not password:
            raise DbConfigError(
                "не заданы ROUTEROAD_DB_USER / ROUTEROAD_DB_PASSWORD"
            )
        try:
            port = int(port_text)
        except ValueError as invalid:
            raise DbConfigError(
                f"ROUTEROAD_DB_PORT должен быть числом, получено {port_text!r}"
            ) from invalid
        return cls(host=host, port=port, dbname=dbname, user=user,
                   password=password)

    def conninfo(self) -> str:
        return pg_conninfo.make_conninfo(
            host=self.host,
            port=self.port,
            dbname=self.dbname,
            user=self.user,
            password=self.password,
        )


def connect(settings: DbSettings) -> psycopg.Connection:
    """Одно соединение (тесты, однократные операции)."""
    return psycopg.connect(settings.conninfo())


def create_pool(settings: DbSettings, min_size: int = 1,
                max_size: int = 4) -> ConnectionPool[psycopg.Connection]:
    """Пул для сервера; соединения открываются лениво при первом borrow."""
    pool: ConnectionPool[psycopg.Connection] = ConnectionPool(
        conninfo=settings.conninfo(),
        min_size=min_size,
        max_size=max_size,
        open=False,
    )
    return pool

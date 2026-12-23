"""Общие фикстуры настоящего PostgreSQL для db-тестов (test_db_*, importable).

Поднимается контейнер postgres:18.6 (образ как в compose.yaml main), база —
своя на тест, миграции Flyway читаются из backend/src/main/resources/
db/migration и накатываются по порядку версий (файлы не копируются).
Фикстуры pg_server/make_db импортируются в тестовые модули, хелперы — как
обычные функции.
"""
from __future__ import annotations

import itertools
import re
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import UUID, uuid4

import pytest

pytest.importorskip("psycopg", reason="нужен psycopg (extra db)")

import psycopg
import psycopg_pool
from psycopg.types.json import Jsonb

from app.generator.dto import (
    ScenarioConfig, ScenarioGenerationRequest, generate_scenario,
)

IMAGE = "postgres:18.6"
TZ = timezone(timedelta(hours=7))  # Новосибирск
PLAN_DATE = date(2026, 11, 9)
NOW = datetime(2026, 11, 9, 8, 0, tzinfo=TZ)
# tests/ -> routing-service/ -> корень репозитория
MIGRATIONS_DIR = (Path(__file__).resolve().parents[2]
                  / "backend" / "src" / "main" / "resources"
                  / "db" / "migration")


def _migration_files() -> list[Path]:
    if not MIGRATIONS_DIR.is_dir():
        pytest.skip(f"нет каталога миграций {MIGRATIONS_DIR}")
    files = list(MIGRATIONS_DIR.glob("V*__*.sql"))
    return sorted(files, key=lambda p: int(re.match(r"V(\d+)__", p.name).group(1)))


@pytest.fixture(scope="module")
def pg_server() -> Iterator[dict[str, Any]]:
    if shutil.which("docker") is None:
        pytest.skip("нужен Docker")
    probe = subprocess.run(["docker", "info"], capture_output=True)
    if probe.returncode != 0:
        pytest.skip("Docker не запущен (нужен Docker Desktop)")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    password = "routeroad-test"
    name = f"routeroad-dbtest-{port}"
    subprocess.run(
        ["docker", "run", "-d", "--name", name,
         "-e", f"POSTGRES_PASSWORD={password}",
         "-p", f"127.0.0.1:{port}:5432", IMAGE],
        check=True, capture_output=True,
    )
    try:
        deadline = time.monotonic() + 120
        last_error: Exception | None = None
        while time.monotonic() < deadline:
            try:
                conn = psycopg.connect(host="127.0.0.1", port=port,
                                       user="postgres", password=password,
                                       dbname="postgres", autocommit=True)
                conn.close()
                break
            except Exception as error:  # postgres ещё поднимается
                last_error = error
                time.sleep(1)
        else:
            raise RuntimeError(f"postgres не поднялся: {last_error}")
        yield {"port": port, "password": password}
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


_counter = itertools.count(1)


@pytest.fixture()
def make_db(pg_server: dict[str, Any]):
    """Фабрика: новая база с накатанными миграциями (по порядку версий)."""
    open_connections: list[psycopg.Connection] = []

    def _make() -> psycopg.Connection:
        dbname = f"rrtest_{next(_counter)}"
        admin = psycopg.connect(host="127.0.0.1", port=pg_server["port"],
                                user="postgres",
                                password=pg_server["password"],
                                dbname="postgres", autocommit=True)
        admin.execute(f'create database "{dbname}"')
        admin.close()
        conn = psycopg.connect(host="127.0.0.1", port=pg_server["port"],
                               user="postgres",
                               password=pg_server["password"],
                               dbname=dbname, autocommit=True)
        for path in _migration_files():
            conn.execute(path.read_text(encoding="utf-8"))
        open_connections.append(conn)
        return conn

    yield _make
    for conn in open_connections:
        conn.close()


def scenario():
    """Один и тот же детерминированный сценарий: 6 заявок, 3 представителя."""
    request = ScenarioGenerationRequest(
        date=PLAN_DATE, seed=11,
        config=ScenarioConfig(n_orders=6, n_couriers=3,
                              window_width="tight", n_offices=1,
                              speed_kmh=30.0),
    )
    return generate_scenario(request)


def load_scenario(conn: psycopg.Connection, scenario, scenario_id: UUID,
                  ) -> None:
    """Сценарий генератора -> таблицы Java; номера заявок придумываем."""
    for office in scenario.offices:
        conn.execute(
            "insert into office (id, name, address, lat, lon) "
            "values (%s, %s, %s, %s, %s)",
            (office.id, office.name, office.address, office.lat,
             office.lon),
        )
    for courier in scenario.couriers:
        position = courier.position
        conn.execute(
            """insert into courier (id, name, office_id, shift_start,
                   shift_end, position_lat, position_lon, position_at,
                   is_available)
               values (%s, %s, %s, %s, %s, %s, %s, %s, %s)""",
            (courier.id, courier.name, courier.office_id,
             courier.shift_start, courier.shift_end,
             position.lat if position else None,
             position.lon if position else None,
             position.at if position else None,
             courier.is_available),
        )
    for index, order in enumerate(scenario.orders, start=1):
        conn.execute(
            """insert into service_order (id, client_name, lat, lon,
                   window_from, window_to, service_duration_s, status,
                   service_date, version, number, address, district,
                   product)
               values (%s, %s, %s, %s, %s, %s, %s, 'NEW', %s, %s, %s, %s,
                       %s, %s)""",
            (order.id, order.client_name, order.lat, order.lon,
             order.window_from, order.window_to,
             order.service_duration_s, order.service_date, order.version,
             f"NO-{index:04d}", order.address, order.district,
             order.product),
        )
    config = scenario.config
    conn.execute(
        """insert into scenario_state (scenario_id, seed, config,
               service_date, model_anchor_at, real_anchor_at, speed,
               revision)
           values (%s, %s, %s::jsonb, %s, %s, %s, %s, 0)""",
        (scenario_id, scenario.seed, Jsonb({
            "n_orders": config.n_orders,
            "n_couriers": config.n_couriers,
            "window_width": config.window_width,
            "n_offices": config.n_offices,
            "speed_kmh": config.speed_kmh,
            "point_source": config.point_source,
        }), scenario.date, NOW, datetime.now(timezone.utc), config.speed_kmh),
    )


def business_event(conn: psycopg.Connection, type_name: str,
                   service_date: date, *, order_id: UUID | None = None,
                   courier_id: UUID | None = None,
                   payload: dict[str, Any] | None = None,
                   actor_id: UUID | None = None) -> None:
    """Событие бизнес-журнала. PLAN_ACTIVATED требует activation_seq — для
    него есть activate_plan."""
    columns = ("id, type, service_date, order_id, courier_id, actor_id, "
               "occurred_at, created_at, reason, payload")
    values = ("%s, %s, %s, %s, %s, %s, %s, %s, 'тест', %s::jsonb")
    if type_name == "PLAN_ACTIVATED":
        columns += ", activation_seq"
        values += ", nextval('business_event_activation_seq')"
    conn.execute(
        f"insert into business_event ({columns}) values ({values})",
        (uuid4(), type_name, service_date, order_id, courier_id, actor_id,
         datetime.now(timezone.utc), datetime.now(timezone.utc),
         Jsonb(payload or {})),
    )


def future_lease() -> datetime:
    """lease_until по часам БД: на час вперёд от реального сейчас."""
    return datetime.now(timezone.utc) + timedelta(hours=1)


def insert_command(
    conn: psycopg.Connection, *, scenario_id: UUID, request_id: UUID,
    token: UUID, lease_until: datetime, order_versions: dict[UUID, int],
    status: str = "RUNNING", algorithm: str = "greedy", now: datetime = NOW,
    plan_date: date = PLAN_DATE, speed_kmh: float = 30.0,
    window_mode: str = "soft", role: str = "DISPATCHER", enabled: bool = True,
    actor_id: UUID | None = None, courier_id: UUID | None = None,
    command_type: str = "INITIAL_PLANNING",
    event: dict[str, Any] | None = None,
) -> UUID:
    """Команда как пишет Java: снимок и полномочия в request jsonb.

    resolved.calculation — весь запрос (InitialPlanningOperation.resolve), а
    автор — активный пользователь с ролью DISPATCHER (то же требует Java в
    authorize). Writer сверяет с этим тело запроса, поколение сценария и
    полномочия автора (P02/P03), поэтому фикстура обязана нести и расчёт, и
    автора: команда без них отдала бы тестам то, что в реальности отказало бы.

    Значения по умолчанию совпадают с телом, которое шлют db-тесты (greedy,
    NOW, PLAN_DATE, 30.0, soft) — повтор того же запроса проходит сверку, а
    намеренно ломают её сами тесты. Для /reassign command_type — имя типа
    события (ReassignmentOperations.type()), а calculation, как у Java-main,
    состоит только из request_id, now, algorithm и event — без scope/config.

    Актор создаётся сам (роль, включённость и courier_id — из параметров;
    CHECK app_user_role_courier_check требует courier_id у REPRESENTATIVE и
    NULL у DISPATCHER); если передан actor_id, считается, что пользователя
    создал вызывающий код.
    """
    if actor_id is None:
        actor_id = uuid4()
        conn.execute(
            """insert into app_user (id, login, password_hash, name, role,
                   courier_id, enabled)
               values (%s, %s, 'test-only-hash', 'Test actor', %s, %s, %s)""",
            (actor_id, f"actor-{actor_id}", role, courier_id, enabled),
        )
    calculation: dict[str, Any] = {
        "request_id": str(request_id),
        "now": now.isoformat(),
        "algorithm": algorithm,
    }
    if command_type == "INITIAL_PLANNING":
        calculation["scope"] = {"date": str(plan_date)}
        calculation["config"] = {"speed_kmh": speed_kmh,
                                 "window_mode": window_mode}
    if event is not None:
        calculation["event"] = event
    request_doc = {
        "resolved": {
            "calculation": calculation,
            "calculation_attempt": 1,
            "order_versions": {str(oid): str(version)
                               for oid, version in order_versions.items()},
        },
        "execution": {
            "token": str(token),
            "lease_until": lease_until.astimezone(timezone.utc).isoformat(),
        },
    }
    conn.execute(
        """insert into api_command (id, scenario_id, actor_id,
               idempotency_key, type, request_hash, request, status,
               created_at, updated_at)
           values (%s, %s, %s, %s, %s, 'hash', %s::jsonb, %s, %s, %s)""",
        (uuid4(), scenario_id, actor_id, uuid4(), command_type,
         Jsonb(request_doc), status,
         datetime.now(timezone.utc), datetime.now(timezone.utc)),
    )
    return actor_id


def set_order_status(conn: psycopg.Connection, order_id: UUID,
                     status: str) -> None:
    """Статус заявки как после действий Java: статус, версия не трогаем."""
    conn.execute("update service_order set status = %s where id = %s",
                 (status, order_id))


def activate_plan(conn: psycopg.Connection, plan_version: int,
                  service_date: date = PLAN_DATE) -> None:
    """План подтверждён Java: маршруты активны, есть событие PLAN_ACTIVATED
    с payload.plan_version — только при нём считаем их активными."""
    conn.execute("update route set is_active = true where plan_version = %s",
                 (plan_version,))
    business_event(conn, "PLAN_ACTIVATED", service_date,
                   payload={"plan_version": str(plan_version)})


@contextmanager
def pool_for(pg_server: dict[str, Any],
             conn: psycopg.Connection) -> Iterator[psycopg_pool.ConnectionPool]:
    """Пул к той же базе, что у conn (параметры берём из соединения)."""
    pool = psycopg_pool.ConnectionPool(
        f"host=127.0.0.1 port={pg_server['port']} dbname={conn.info.dbname} "
        f"user=postgres password={pg_server['password']}",
        min_size=1, max_size=4, open=False,
    )
    pool.open(wait=True, timeout=10.0)
    try:
        yield pool
    finally:
        pool.close()

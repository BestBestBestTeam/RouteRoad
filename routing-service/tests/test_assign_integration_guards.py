"""Регрессии P01–P03 для совместного запуска с Java.

Известные дефекты явно помечены strict xfail: зелёный основной набор не означает,
что эти гарантии реализованы. Для воспроизведения: pytest -m db --runxfail
tests/test_assign_integration_guards.py. Каждая БД создаётся fixture в отдельном
временном PostgreSQL-контейнере; постоянный routeroad не используется.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, timezone
import time
from uuid import uuid4

import httpx
import pytest

pytest.importorskip("psycopg", reason="нужен psycopg (extra db)")
import psycopg
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from app.api.main import app
from app.callback import CallbackSettings
from app.core.greedy import GreedySolver
from app.core.time_matrix import matrix_for
from app.db.reading import load_snapshot
from app.db.writing import LOCK_KEY, PlanHeaders, PlanRequest, PlanWriteError, write_plan
from tests.db_pg import (
    NOW, PLAN_DATE, future_lease, insert_command, load_scenario,
    make_db, pg_server, pool_for, scenario,
)

pytestmark = pytest.mark.db


def prepared(make_db):
    conn = make_db()
    generation, request_id, token, actor = uuid4(), uuid4(), uuid4(), uuid4()
    data = scenario()
    load_scenario(conn, data, generation)
    insert_command(conn, scenario_id=generation, request_id=request_id,
                   token=token, lease_until=future_lease(),
                   order_versions={o.id: int(o.version) for o in data.orders})
    calculation = {
        "request_id": str(request_id), "now": NOW.isoformat(),
        "algorithm": "greedy", "scope": {"date": str(PLAN_DATE)},
        "config": {"speed_kmh": 30.0, "window_mode": "soft"},
    }
    conn.execute("""insert into app_user(id,login,password_hash,name,role,enabled)
                 values (%s,'guard-dispatcher','test-only-hash','Guard dispatcher','DISPATCHER',true)""", (actor,))
    conn.execute("""update api_command set actor_id=%s,
                 request=jsonb_set(request,'{resolved,calculation}',%s)""",
                 (actor, Jsonb(calculation)))
    snapshot = load_snapshot(conn, PLAN_DATE, NOW, "greedy", 30.0)
    solution = GreedySolver().solve(snapshot.problem, matrix_for(snapshot.problem))
    return conn, generation, request_id, token, actor, snapshot, solution, calculation


@pytest.mark.xfail(strict=True, raises=pytest.fail.Exception, reason="P01: now() фиксирует начало транзакции до ожидания advisory lock")
def test_lease_must_still_be_valid_after_waiting_for_barrier(make_db, pg_server):
    conn, generation, request_id, token, _, snapshot, solution, _ = prepared(make_db)
    request = PlanRequest(request_id, NOW, "greedy", PLAN_DATE)
    headers = PlanHeaders(generation, token)
    with pool_for(pg_server, conn) as pool:
        blocker = psycopg.connect(conn.info.dsn, password=pg_server["password"], autocommit=True)
        blocker.execute("begin")
        blocker.execute("select pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        deadline = conn.execute("select clock_timestamp()+interval '2 seconds'").fetchone()[0]
        conn.execute("""update api_command set request=jsonb_set(request,
                     '{execution,lease_until}',to_jsonb(%s::text))""", (deadline.isoformat(),))
        with ThreadPoolExecutor(max_workers=1) as executor:
            pending = executor.submit(write_plan, pool, request, headers, snapshot, solution)
            try:
                for _ in range(100):
                    if conn.execute("""select exists(select 1 from pg_locks
                                    where locktype='advisory' and not granted)""").fetchone()[0]:
                        break
                    time.sleep(.01)
                else:
                    pytest.fail("writer не начал ждать барьер")
                while conn.execute("select clock_timestamp()").fetchone()[0] <= deadline + timedelta(milliseconds=100):
                    time.sleep(.05)
            finally:
                blocker.execute("commit")
                blocker.close()
            with pytest.raises(PlanWriteError) as rejected:
                pending.result(timeout=10)
            assert rejected.value.code in ("STALE", "CONFLICT")
    assert conn.execute("select count(*) from planning_run").fetchone()[0] == 0


@pytest.mark.xfail(strict=True, raises=AssertionError, reason="P02: сохранённый request_id не сравнивает полное логическое содержание")
def test_completed_result_replay_compares_semantic_calculation(make_db, pg_server, monkeypatch):
    conn, generation, request_id, token, _, snapshot, solution, calculation = prepared(make_db)
    with pool_for(pg_server, conn) as pool:
        saved = write_plan(pool, PlanRequest(request_id, NOW, "greedy", PLAN_DATE),
                           PlanHeaders(generation, token), snapshot, solution)
        # Повтор завершённой операции разрешён; действующая RUNNING-аренда ему не нужна.
        conn.execute("""update api_command set status='SUCCEEDED',result=%s,
                     request=jsonb_set(request #- '{execution,token}' #- '{execution,lease_until}',
                     '{execution,completed_token}',to_jsonb(%s::text))""",
                     (Jsonb({"plan_version": saved.plan_version}), str(token)))
        monkeypatch.setattr(app.state, "db_pool", pool, raising=False)
        monkeypatch.setattr(app.state, "callback", CallbackSettings(
            java_url="http://java.test", token="c" * 32,
            transport=httpx.MockTransport(lambda request: httpx.Response(204))), raising=False)
        client = TestClient(app)
        headers = {"X-Scenario-ID": str(generation), "X-Execution-Token": str(token)}
        equivalent = {**calculation, "now": NOW.astimezone(timezone.utc).isoformat(),
                      "config": {"speed_kmh": 30, "window_mode": "soft"}}
        replay = client.post("/assign", json=equivalent, headers=headers)
        assert replay.status_code == 200
        assert replay.json()["plan_version"] == saved.plan_version
        changed = {**equivalent, "config": {"speed_kmh": 5, "window_mode": "soft"}}
        assert client.post("/assign", json=changed, headers=headers).status_code == 409
    assert conn.execute("select count(*) from planning_run").fetchone()[0] == 1


@pytest.mark.parametrize("fault", ["scenario", "calculation", "disabled_actor", "representative_actor"])
@pytest.mark.xfail(strict=True, raises=pytest.fail.Exception, reason="P03: writer не проверяет поколение/полный запрос/полномочия автора Java-команды")
def test_writer_requires_matching_authorized_java_command(make_db, pg_server, fault):
    conn, generation, request_id, token, actor, snapshot, solution, calculation = prepared(make_db)
    if fault == "scenario":
        conn.execute("update api_command set scenario_id=%s", (uuid4(),))
    elif fault == "calculation":
        changed = {**calculation, "algorithm": "ortools"}
        conn.execute("update api_command set request=jsonb_set(request,'{resolved,calculation}',%s)", (Jsonb(changed),))
    elif fault == "disabled_actor":
        conn.execute("update app_user set enabled=false where id=%s", (actor,))
    else:
        courier = snapshot.problem.couriers[0].id
        conn.execute("update app_user set role='REPRESENTATIVE',courier_id=%s where id=%s", (courier, actor))
    with pool_for(pg_server, conn) as pool, pytest.raises(PlanWriteError) as rejected:
        write_plan(pool, PlanRequest(request_id, NOW, "greedy", PLAN_DATE),
                   PlanHeaders(generation, token), snapshot, solution)
    assert rejected.value.code in ("STALE", "CONFLICT")
    assert conn.execute("select count(*) from planning_run").fetchone()[0] == 0

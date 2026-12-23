"""Частичный перерасчёт в настоящем PostgreSQL (маркер db, нужен Docker).

Java в этих тестах играет фикстура: пишет начальный план, активирует его
(is_active + PLAN_ACTIVATED), переводит заявки в состояние середины дня и
заводит команду типа события (MANUAL_REASSIGN, COURIER_DELAYED и т. д.) с
токеном и арендой. Дальше работает только
расчётчик: записанный план при обратном чтении проходит check_plan в режиме
REASSIGN, повтор request_id не плодит план, повтор с другим событием —
CONFLICT/request_mismatch, а правка затронутого маршрута или затронутой заявки
между снимком и записью отказывает.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable
from uuid import UUID, uuid4

import pytest

pytest.importorskip("psycopg", reason="нужен psycopg (extra db)")

from app.core.model import FROZEN_STATUSES
from app.core.reassign import (
    ReassignEvent, ReassignInfeasible, affected_couriers, reassign_zone,
    run_couriers, solve_reassign,
)
from app.generator.dto import (
    ScenarioConfig, ScenarioGenerationRequest, generate_scenario,
)
from app.core.time_matrix import matrix_for
from app.db.plan_check import check_plan
from app.db.reading import (
    REASSIGN_STATUSES, Snapshot, find_stored_plan, load_active_plan,
    load_snapshot,
)
from app.db.writing import (
    PlanHeaders, PlanRequest, PlanWriteError, ensure_replay_matches_command,
    write_plan,
)
from tests.db_pg import (
    NOW, PLAN_DATE, activate_plan, business_event, future_lease,
    insert_command, load_scenario, make_db, pg_server, pool_for,
    set_order_status,
)
from tests.test_db_writing import _rebuild_solution, _solve

pytestmark = pytest.mark.db

# Середина дня: начальный план считался в 08:00, перераспрос — в 11:00.
MID_NOW = NOW + timedelta(hours=3)
SPEED_KMH = 30.0
FROZEN_STOPS = 2  # офис + первая (COMPLETED) встреча маршрута
# День, где жадина разложила заявки между двумя представителями (по 3 заявки):
# у перерасчёта появляется и «другой» маршрут (его трогать нельзя), и
# выполнимая ручная перестановка. Seed подбирался по срезу load_snapshot
# (представители и заявки — по id, как в БД).
REASSIGN_SEED = 5


def _day_scenario():
    return generate_scenario(ScenarioGenerationRequest(
        date=PLAN_DATE, seed=REASSIGN_SEED,
        config=ScenarioConfig(n_orders=6, n_couriers=3, window_width="loose",
                              n_offices=1, speed_kmh=SPEED_KMH),
    ))


def _order_versions(conn) -> dict[UUID, int]:
    return {row[0]: int(row[1]) for row in conn.execute(
        "select id, version from service_order where service_date = %s",
        (PLAN_DATE,),
    ).fetchall()}


@dataclass
class Prepared:
    """Снимок середины дня под событие + команда типа события."""

    snapshot: Snapshot
    by_courier: dict[UUID, list[UUID]]
    event: ReassignEvent
    request_id: UUID
    token: UUID
    scenario_id: UUID
    initial_version: int


def _event_dict(event: ReassignEvent) -> dict:
    """Событие телом запроса — так Java кладёт его в resolved.calculation.

    Поля обязаны совпадать со словарём writer'а (app/db/writing.py), иначе
    сверка P02 отвергнет команду из фикстуры.
    """
    return {
        "type": event.type.value,
        "courier_id": str(event.courier_id) if event.courier_id else None,
        "order_ids": [str(oid) for oid in event.order_ids],
        "target_courier_id": (str(event.target_courier_id)
                              if event.target_courier_id else None),
        "delay_s": event.delay_s,
        "by_timeout": event.by_timeout,
    }


def _activate_initial_plan(conn, pool) -> tuple[int, dict[UUID, list[UUID]]]:
    """Начальный план записан, активирован, заявки — в середине дня.

    Возвращает (plan_version, {курьер: заявки маршрута по порядку}): у каждого
    маршрута первая встреча COMPLETED, остальные ASSIGNED.
    """
    sc = _day_scenario()
    generation = uuid4()
    load_scenario(conn, sc, generation)
    request_id, token = uuid4(), uuid4()
    insert_command(
        conn, scenario_id=generation, request_id=request_id, token=token,
        lease_until=future_lease(),
        order_versions={o.id: int(o.version) for o in sc.orders},
    )
    snapshot = load_snapshot(conn, sc.date, NOW, "greedy", SPEED_KMH)
    result = write_plan(pool, PlanRequest(request_id, NOW, "greedy", PLAN_DATE,
                                          speed_kmh=SPEED_KMH,
                                          window_mode="soft"),
                        PlanHeaders(generation, token), snapshot,
                        _solve(snapshot))
    plan_version = int(result.plan_version)
    activate_plan(conn, plan_version, sc.date)

    by_courier: dict[UUID, list[UUID]] = {}
    for courier_id, order_id in conn.execute(
        """select a.courier_id, a.order_id
           from assignment a
           join route r on r.id = a.route_id
           join route_stop s on s.route_id = r.id and s.order_id = a.order_id
           where a.plan_version = %s and a.courier_id is not null
           order by a.courier_id, s.sequence""",
        (plan_version,),
    ).fetchall():
        by_courier.setdefault(courier_id, []).append(order_id)
    assert len(by_courier) >= 2, (
        f"в дне seed={REASSIGN_SEED} маршруты у {len(by_courier)} "
        f"представителей — нечего проверять про чужой маршрут"
    )
    for orders in by_courier.values():
        for index, order_id in enumerate(orders):
            set_order_status(conn, order_id,
                             "COMPLETED" if index == 0 else "ASSIGNED")
    return plan_version, by_courier


def _snapshot(conn, algorithm: str = "greedy") -> Snapshot:
    """Снимок дня целиком плюс прочитанные активные маршруты."""
    active = load_active_plan(conn, PLAN_DATE)
    assert active, "активный план дня не прочитался"
    return load_snapshot(
        conn, PLAN_DATE, MID_NOW, algorithm, SPEED_KMH,
        allowed_statuses=REASSIGN_STATUSES, active_routes=active,
    )


def _cancel_candidate(by_courier: dict[UUID, list[UUID]]) -> ReassignEvent:
    """Снимаем последнюю ASSIGNED-встречу самого загруженного представителя."""
    courier_id = max(by_courier, key=lambda cid: len(by_courier[cid]))
    return ReassignEvent(type="CLIENT_CANCELLED", courier_id=str(courier_id),
                         order_ids=[str(by_courier[courier_id][-1])])


def _manual_candidate(snapshot: Snapshot,
                      by_courier: dict[UUID, list[UUID]]) -> ReassignEvent:
    """Первая выполнимая перестановка: заявка одного — целевой другого."""
    for source_id, orders in sorted(by_courier.items(), key=lambda kv: str(kv[0])):
        for order_id in orders[1:]:
            for target_id in sorted(by_courier, key=str):
                if target_id == source_id:
                    continue
                event = ReassignEvent(
                    type="MANUAL_REASSIGN", order_ids=[str(order_id)],
                    courier_id=str(source_id), target_courier_id=str(target_id),
                )
                try:
                    solve_reassign(snapshot.problem,
                                   matrix_for(snapshot.problem), event)
                except ReassignInfeasible:
                    continue
                return event
    pytest.skip("в тестовом дне нет выполнимой ручной перестановки")


def _prepare(conn, pool, pick: Callable[[Snapshot, dict], ReassignEvent], *,
             algorithm: str = "greedy",
             lease_until: datetime | None = None,
             journal: Callable[[object, ReassignEvent], None]
             | None = None) -> Prepared:
    """День середины + команда того же поколения под это событие.

    Тип команды — имя типа события (ReassignmentOperations.type()), роль
    автора — как в Java authorize: REPRESENTATIVE для COURIER_DELAYED,
    DISPATCHER для остальных. Command-type выборки события и снимок под тот же
    algorithm, что шлёт Java.

    journal — что Java успела записать в бизнес-журнал до нашего среза (отказ
    от заявки, отказ представителя). Вызывается ДО load_snapshot: по записям
    отказа снимок и кладёт пары в excluded_pairs либо снимает представителя с
    дня, поэтому событие отказа выбирают по by_courier, без снимка.
    """
    initial_version, by_courier = _activate_initial_plan(conn, pool)
    event: ReassignEvent | None = None
    if journal is not None:
        event = pick(None, by_courier)
        journal(conn, event)
    snapshot = _snapshot(conn, algorithm)
    if event is None:
        event = pick(snapshot, by_courier)
    scenario_id = conn.execute(
        "select scenario_id from scenario_state").fetchone()[0]
    request_id, token = uuid4(), uuid4()
    role = ("REPRESENTATIVE" if event.type.value == "COURIER_DELAYED"
            else "DISPATCHER")
    insert_command(
        conn, scenario_id=scenario_id, request_id=request_id, token=token,
        lease_until=lease_until or future_lease(),
        order_versions=_order_versions(conn),
        now=MID_NOW, speed_kmh=SPEED_KMH, algorithm=algorithm,
        role=role,
        courier_id=event.courier_id if role == "REPRESENTATIVE" else None,
        command_type=event.type.value, event=_event_dict(event),
    )
    return Prepared(snapshot, by_courier, event, request_id, token,
                    scenario_id, initial_version)


def _request(request_id: UUID, event: ReassignEvent,
             algorithm: str = "greedy") -> PlanRequest:
    decided_by = ("DISPATCHER" if event.type.value == "MANUAL_REASSIGN"
                  else "SYSTEM")
    return PlanRequest(request_id, MID_NOW, algorithm, PLAN_DATE,
                       run_type="REASSIGN", event=event,
                       decided_by=decided_by,
                       command_type=event.type.value)


def _solution(prepared: Prepared):
    problem = prepared.snapshot.problem
    return solve_reassign(problem, matrix_for(problem), prepared.event)


def _headers(prepared: Prepared) -> PlanHeaders:
    return PlanHeaders(prepared.scenario_id, prepared.token)


def _reassign_runs(conn) -> int:
    return int(conn.execute(
        "select count(*) from planning_run where run_type = 'REASSIGN'"
    ).fetchone()[0])


def _stop_rows(conn, plan_version: int, courier_id: UUID) -> list[tuple]:
    return conn.execute(
        """select s.sequence, s.type, s.order_id, s.office_id, s.arrival_eta,
                  s.departure_eta, s.distance_from_prev_m, s.window_violation_s
           from route_stop s join route r on r.id = s.route_id
           where r.plan_version = %s and r.courier_id = %s
           order by s.sequence""",
        (plan_version, courier_id),
    ).fetchall()


# --- запись и обратное чтение ----------------------------------------------

def test_client_cancelled_plan_passes_rules_on_read_back(
        make_db, pg_server) -> None:
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool,
                            lambda snap, by: _cancel_candidate(by))
        event = prepared.event
        result = write_plan(pool, _request(prepared.request_id, event),
                            _headers(prepared), prepared.snapshot,
                            _solution(prepared))
        assert result.reused is False
        new_version = int(result.plan_version)
        assert new_version > prepared.initial_version

        # Сняли ровно одну заявку: её нет ни в остановках, ни в решениях.
        cancelled = event.order_ids[0]
        stopped = conn.execute(
            """select count(*) from route_stop s
               join route r on r.id = s.route_id
               where r.plan_version = %s and s.order_id = %s""",
            (new_version, cancelled),
        ).fetchone()[0]
        decided = conn.execute(
            """select count(*) from assignment
               where plan_version = %s and order_id = %s""",
            (new_version, cancelled),
        ).fetchone()[0]
        assert (stopped, decided) == (0, 0)

        # Посещённая встреча скопированного начала тоже решена прогоном:
        # Java PartialPlanService требует решение на каждую ORDER-остановку
        # записанного маршрута.
        frozen_order = prepared.by_courier[event.courier_id][0]
        frozen_row = conn.execute(
            """select courier_id, reason_code from assignment
               where plan_version = %s and order_id = %s""",
            (new_version, frozen_order),
        ).fetchone()
        assert frozen_row is not None
        assert frozen_row[0] == event.courier_id
        assert str(frozen_row[1]) == "FREE_WINDOW"

        # Правила Java на том, что реально легло в БД.
        rebuilt, model_now = _rebuild_solution(conn, new_version)
        check_plan(prepared.snapshot, rebuilt, model_now, "greedy",
                   run_type="REASSIGN", event=event)
        # Новые маршруты — только затронутым представителям.
        written = {row[0] for row in conn.execute(
            "select courier_id from route where plan_version = %s",
            (new_version,),
        ).fetchall()}
        assert written == affected_couriers(prepared.snapshot.problem, event)
        # Чужой представитель этого прогона не касался.
        other = next(cid for cid in prepared.by_courier if cid not in written)
        assert conn.execute(
            """select count(*) from route where plan_version = %s
               and courier_id = %s""",
            (new_version, other),
        ).fetchone()[0] == 0


def test_manual_reassign_writes_dispatcher_decisions_and_request_algorithm(
        make_db, pg_server) -> None:
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        # Java кладёт в команду тело запроса как есть — и algorithm=ortools.
        prepared = _prepare(conn, pool, _manual_candidate,
                            algorithm="ortools")
        event = prepared.event
        # Расчёт жадный, но метка прогона и маршрутов — algorithm запроса:
        # Java PartialPlanService сверяет её с request.algorithm.
        result = write_plan(pool,
                            _request(prepared.request_id, event, "ortools"),
                            _headers(prepared), prepared.snapshot,
                            _solution(prepared))
        new_version = int(result.plan_version)
        run = conn.execute(
            """select run_type, event_type, algorithm from planning_run
               where plan_version = %s""",
            (new_version,),
        ).fetchone()
        assert [str(part) for part in run] == ["REASSIGN", "MANUAL_REASSIGN",
                                               "ORTOOLS"]
        route_algorithms = {str(row[0]) for row in conn.execute(
            "select algorithm from route where plan_version = %s",
            (new_version,),
        ).fetchall()}
        assert route_algorithms == {"ORTOOLS"}
        moved = event.order_ids[0]
        row = conn.execute(
            """select courier_id, reason_code, decided_by from assignment
               where plan_version = %s and order_id = %s""",
            (new_version, moved),
        ).fetchone()
        assert row[0] == event.target_courier_id
        assert str(row[1]) == "MANUAL_DISPATCHER"
        assert str(row[2]) == "DISPATCHER"
        # Прогон диспетчера: и перестроенные хвосты решены диспетчером.
        others = {str(part[0]) for part in conn.execute(
            """select decided_by from assignment
               where plan_version = %s and order_id <> %s""",
            (new_version, moved),
        ).fetchall()}
        assert others == {"DISPATCHER"}
        rebuilt, model_now = _rebuild_solution(conn, new_version)
        check_plan(prepared.snapshot, rebuilt, model_now, "ortools",
                   run_type="REASSIGN", event=event)


def test_client_cancelled_run_is_decided_by_system(make_db,
                                                   pg_server) -> None:
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool,
                            lambda snap, by: _cancel_candidate(by))
        result = write_plan(pool, _request(prepared.request_id, prepared.event),
                            _headers(prepared), prepared.snapshot,
                            _solution(prepared))
        decided = {str(part[0]) for part in conn.execute(
            "select distinct decided_by from assignment where plan_version = %s",
            (int(result.plan_version),),
        ).fetchall()}
        assert decided == {"SYSTEM"}
        assert _status_of_run(conn, int(result.plan_version))[1] == \
            "CLIENT_CANCELLED"


def _status_of_run(conn, plan_version: int) -> tuple[str, str, str]:
    row = conn.execute(
        """select run_type, event_type, algorithm from planning_run
           where plan_version = %s""",
        (plan_version,),
    ).fetchone()
    return str(row[0]), str(row[1]), str(row[2])


def test_frozen_prefix_is_written_verbatim(make_db, pg_server) -> None:
    """Неизменяемое начало нового маршрута = строки прочитанного плана."""
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool,
                            lambda snap, by: _cancel_candidate(by))
        event = prepared.event
        courier_id = event.courier_id
        result = write_plan(pool, _request(prepared.request_id, event),
                            _headers(prepared), prepared.snapshot,
                            _solution(prepared))
        new_rows = _stop_rows(conn, int(result.plan_version), courier_id)
        old_rows = _stop_rows(conn, prepared.initial_version, courier_id)
        assert new_rows[:FROZEN_STOPS] == old_rows[:FROZEN_STOPS]
        # Снятая заявка убрана, остальной хвост пересобран целиком.
        assert len(new_rows) == len(old_rows) - 1
        assert new_rows[FROZEN_STOPS:] != old_rows[FROZEN_STOPS:-1]


def test_zone_orders_are_the_only_decisions(make_db, pg_server) -> None:
    """Решения прогона — зона пересчёта и неизменяемое начало, чужие молчат."""
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool,
                            lambda snap, by: _cancel_candidate(by))
        event = prepared.event
        solution = _solution(prepared)
        result = write_plan(pool, _request(prepared.request_id, event),
                            _headers(prepared), prepared.snapshot, solution)
        zone = reassign_zone(prepared.snapshot.problem,
                             cancelled=event.order_ids,
                             couriers=affected_couriers(
                                 prepared.snapshot.problem, event))
        # ORDER-остановки скопированного начала (первая встреча COMPLETED)
        # тоже получают решения прогона — как требует Java.
        frozen = _frozen_on_routes(prepared, solution)
        decided = {row[0] for row in conn.execute(
            "select order_id from assignment where plan_version = %s",
            (int(result.plan_version),),
        ).fetchall()}
        assert decided == zone | frozen
        assert int(result.assignments_written) == len(zone | frozen)


def test_changed_couriers_are_affected_ones(make_db, pg_server) -> None:
    """changed_couriers в ответе и в сохранённом плане — затронутые."""
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool, _manual_candidate)
        event = prepared.event
        expected = affected_couriers(prepared.snapshot.problem, event)
        result = write_plan(pool, _request(prepared.request_id, event),
                            _headers(prepared), prepared.snapshot,
                            _solution(prepared))
        assert sorted(result.changed_couriers) == sorted(expected)
        stored = find_stored_plan(conn, prepared.request_id)
        assert stored is not None
        assert stored.run_type == "REASSIGN"
        assert sorted(stored.changed_couriers) == sorted(expected)


# --- повтор request_id ------------------------------------------------------

def test_repeat_request_id_writes_one_plan(make_db, pg_server) -> None:
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool,
                            lambda snap, by: _cancel_candidate(by))
        request = _request(prepared.request_id, prepared.event)
        solution = _solution(prepared)
        first = write_plan(pool, request, _headers(prepared), prepared.snapshot,
                           solution)
        before = conn.execute(
            "select count(*) from planning_run").fetchone()[0]
        second = write_plan(pool, request, _headers(prepared), prepared.snapshot,
                            solution)
        after = conn.execute(
            "select count(*) from planning_run").fetchone()[0]
        assert second.reused is True
        assert second.plan_version == first.plan_version
        assert after == before
        assert _reassign_runs(conn) == 1
        # Короткий путь API сверяет событие до всякого замка.
        ensure_replay_matches_command(conn, request)


def test_repeat_with_other_event_is_conflict(make_db, pg_server) -> None:
    """Тот же request_id с другим событием — другой расчёт, а не повтор."""
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool,
                            lambda snap, by: _cancel_candidate(by))
        event = prepared.event
        write_plan(pool, _request(prepared.request_id, event),
                   _headers(prepared), prepared.snapshot, _solution(prepared))
        # Другая заявка того же представителя — другое событие.
        courier_id = event.courier_id
        others = by_courier_rest(prepared, event)
        if not others:
            pytest.skip("у представителя не осталось второй ASSIGNED-заявки")
        other = ReassignEvent(type="CLIENT_CANCELLED",
                              courier_id=str(courier_id),
                              order_ids=[str(others[0])])
        problem = prepared.snapshot.problem
        with pytest.raises(PlanWriteError) as rejected:
            write_plan(pool, _request(prepared.request_id, other),
                       _headers(prepared), prepared.snapshot,
                       solve_reassign(problem, matrix_for(problem), other))
        assert rejected.value.code == "CONFLICT"
        assert rejected.value.reason == "request_mismatch"
        assert _reassign_runs(conn) == 1


def by_courier_rest(prepared: Prepared, event: ReassignEvent) -> list[UUID]:
    """ASSIGNED-заявки того же представителя, кроме снятой событием."""
    courier_id = event.courier_id
    return [oid for oid in prepared.by_courier[courier_id][1:]
            if oid not in set(event.order_ids)]


# --- отказ, если день ушёл вперёд -------------------------------------------

def test_active_route_change_after_snapshot_is_conflict(
        make_db, pg_server) -> None:
    """Сдвинули остановку затронутого маршрута между чтением и записью."""
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool,
                            lambda snap, by: _cancel_candidate(by))
        conn.execute(
            """update route_stop s set departure_eta = s.departure_eta
                                             + interval '5 minutes'
               from route r
               where s.route_id = r.id and r.plan_version = %s
                 and r.courier_id = %s and s.sequence > 1""",
            (prepared.initial_version, prepared.event.courier_id),
        )
        with pytest.raises(PlanWriteError) as rejected:
            write_plan(pool, _request(prepared.request_id, prepared.event),
                       _headers(prepared), prepared.snapshot,
                       _solution(prepared))
        assert rejected.value.code == "CONFLICT"
        assert "активные маршруты" in str(rejected.value)
        assert _reassign_runs(conn) == 0


def test_other_courier_route_change_does_not_block(make_db,
                                                  pg_server) -> None:
    """Чужой маршрут перерасчёт не трогает — его правка не мешает записи."""
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool,
                            lambda snap, by: _cancel_candidate(by))
        affected = affected_couriers(prepared.snapshot.problem, prepared.event)
        other = next(cid for cid in prepared.by_courier if cid not in affected)
        conn.execute(
            """update route_stop s set departure_eta = s.departure_eta
                                             + interval '5 minutes'
               from route r
               where s.route_id = r.id and r.plan_version = %s
                 and r.courier_id = %s and s.sequence > 1""",
            (prepared.initial_version, other),
        )
        result = write_plan(pool, _request(prepared.request_id, prepared.event),
                            _headers(prepared), prepared.snapshot,
                            _solution(prepared))
        assert int(result.plan_version) > prepared.initial_version


def test_touched_order_version_change_refuses(make_db, pg_server) -> None:
    """Версия затронутой заявки ушла вперёд между снимком и записью."""
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool,
                            lambda snap, by: _cancel_candidate(by))
        survivor = _survivor(prepared)
        conn.execute("update service_order set version = version + 1 "
                     "where id = %s", (survivor,))
        with pytest.raises(PlanWriteError) as rejected:
            write_plan(pool, _request(prepared.request_id, prepared.event),
                       _headers(prepared), prepared.snapshot,
                       _solution(prepared))
        assert rejected.value.code in ("STALE", "CONFLICT")
        assert _reassign_runs(conn) == 0


def test_touched_order_status_change_refuses(make_db, pg_server) -> None:
    """Java успела снять заявку — наш снимок по ней устарел."""
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool,
                            lambda snap, by: _cancel_candidate(by))
        survivor = _survivor(prepared)
        set_order_status(conn, survivor, "CANCELLED")
        business_event(conn, "STATUS_CHANGED", PLAN_DATE, order_id=survivor)
        with pytest.raises(PlanWriteError) as rejected:
            write_plan(pool, _request(prepared.request_id, prepared.event),
                       _headers(prepared), prepared.snapshot,
                       _solution(prepared))
        assert rejected.value.code in ("STALE", "CONFLICT")
        assert _reassign_runs(conn) == 0


def _survivor(prepared: Prepared) -> UUID:
    """Оставшаяся в зоне пересчёта заявка (её решения касаются этого прогона)."""
    zone = reassign_zone(prepared.snapshot.problem,
                         cancelled=prepared.event.order_ids,
                         couriers=affected_couriers(prepared.snapshot.problem,
                                                    prepared.event))
    assert zone
    return min(zone, key=str)


# --- события этапа B: отказы, автоперенос, задержка -------------------------

def _busiest(by_courier: dict[UUID, list[UUID]]) -> UUID:
    return max(by_courier, key=lambda cid: (len(by_courier[cid]), str(cid)))


def _courier_refused_candidate(snapshot, by_courier) -> ReassignEvent:
    """Отказ самого загруженного представителя на весь день."""
    return ReassignEvent(type="COURIER_REFUSED",
                         courier_id=str(_busiest(by_courier)))


def _order_refused_candidate(snapshot, by_courier) -> ReassignEvent:
    courier_id = _busiest(by_courier)
    return ReassignEvent(
        type="ORDER_REFUSED", courier_id=str(courier_id),
        order_ids=[str(by_courier[courier_id][-1])])


def _auto_candidate(snapshot, by_courier) -> ReassignEvent:
    courier_id = _busiest(by_courier)
    return ReassignEvent(
        type="AUTO_REASSIGN_REQUEST", courier_id=str(courier_id),
        order_ids=[str(by_courier[courier_id][-1])], by_timeout=True)


def _delay_candidate(snapshot, by_courier) -> ReassignEvent:
    return ReassignEvent(type="COURIER_DELAYED",
                         courier_id=str(_busiest(by_courier)), delay_s=300)


def _journal_courier_refused(conn, event: ReassignEvent) -> None:
    """Java записала отказ представителя: снимок снимает его с дня."""
    business_event(conn, "COURIER_REFUSED", PLAN_DATE,
                   courier_id=event.courier_id)


def _journal_order_refused(conn, event: ReassignEvent) -> None:
    """Java записала отказ от заявки: снимок запретит эту пару."""
    business_event(conn, "ORDER_REFUSED", PLAN_DATE,
                   order_id=event.order_ids[0], courier_id=event.courier_id)


def _frozen_on_routes(prepared: Prepared, solution) -> set[UUID]:
    """ORDER-остановки скопированного начала записанных маршрутов."""
    statuses = prepared.snapshot.problem.order_statuses
    return {stop.order_id for route in solution.routes for stop in route.stops
            if stop.order_id is not None
            and statuses.get(stop.order_id) in FROZEN_STATUSES}


def _decision_rows(conn, plan_version: int,
                   order_ids: list[UUID]) -> list[tuple[UUID, UUID | None,
                                                        str]]:
    return [(row[0], row[1], str(row[2])) for row in conn.execute(
        """select order_id, courier_id, reason_code from assignment
           where plan_version = %s and order_id = any(%s)
           order by order_id""",
        (plan_version, order_ids),
    ).fetchall()]


def test_courier_refused_keeps_head_and_moves_his_orders(
        make_db, pg_server) -> None:
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool, _courier_refused_candidate,
                            journal=_journal_courier_refused)
        event = prepared.event
        problem = prepared.snapshot.problem
        refused = next(c for c in problem.couriers
                       if c.id == event.courier_id)
        assert refused.is_available is False, "отказ из журнала не дошёл до снимка"

        solution = _solution(prepared)
        result = write_plan(pool, _request(prepared.request_id, event),
                            _headers(prepared), prepared.snapshot, solution)
        new_version = int(result.plan_version)

        # Его новый маршрут — ровно неизменяемое начало прочитанного.
        new_rows = _stop_rows(conn, new_version, event.courier_id)
        old_rows = _stop_rows(conn, prepared.initial_version, event.courier_id)
        assert new_rows == old_rows[:FROZEN_STOPS]

        # Все его ASSIGNED-заявки решены этим прогоном и ни одна не вернулась
        # к нему: переняты другим или перенесены на завтра.
        his = prepared.by_courier[event.courier_id][1:]
        rows = _decision_rows(conn, new_version, his)
        assert [row[0] for row in rows] == sorted(his, key=str)
        for _, courier_id, code in rows:
            assert courier_id != event.courier_id
            if courier_id is None:
                assert code == "DEFER_NEXT_DAY"
            else:
                assert code == "REASSIGNED_AFTER_REFUSAL"

        # Решения прогона — зона пересчёта (отказавшийся + получившие) и
        # скопированные начала перестроенных маршрутов.
        zone = reassign_zone(problem, couriers=run_couriers(
            problem, event, solution.assignments))
        frozen = _frozen_on_routes(prepared, solution)
        decided = {row[0] for row in conn.execute(
            "select order_id from assignment where plan_version = %s",
            (new_version,),
        ).fetchall()}
        assert decided == zone | frozen

        # Отказавшийся — в changed_couriers: его маршрут прогон переписал.
        assert event.courier_id in result.changed_couriers
        rebuilt, model_now = _rebuild_solution(conn, new_version)
        check_plan(prepared.snapshot, rebuilt, model_now, "greedy",
                   run_type="REASSIGN", event=event)


def test_courier_refused_route_change_after_snapshot_is_conflict(
        make_db, pg_server) -> None:
    """Java перестроила маршрут отказавшегося между снимком и записью."""
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool, _courier_refused_candidate,
                            journal=_journal_courier_refused)
        conn.execute(
            """update route_stop s set departure_eta = s.departure_eta
                                             + interval '5 minutes'
               from route r
               where s.route_id = r.id and r.plan_version = %s
                 and r.courier_id = %s and s.sequence > 1""",
            (prepared.initial_version, prepared.event.courier_id),
        )
        with pytest.raises(PlanWriteError) as rejected:
            write_plan(pool, _request(prepared.request_id, prepared.event),
                       _headers(prepared), prepared.snapshot,
                       _solution(prepared))
        assert rejected.value.code == "CONFLICT"
        assert "активные маршруты" in str(rejected.value)
        assert _reassign_runs(conn) == 0


def test_other_courier_route_change_does_not_block_auto(
        make_db, pg_server) -> None:
    """Маршрут представителя, которого прогон не коснулся, править можно.

    Отказ на день может перестроить маршруты и получателям, а автоперенос
    одной заявки — только источнику и одному принявшему: третий представитель
    остаётся незатронутым, его правка записи не мешает.
    """
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool, _auto_candidate)
        event = prepared.event
        solution = _solution(prepared)
        affected = (affected_couriers(prepared.snapshot.problem, event)
                    | {route.courier_id for route in solution.routes})
        untouched = next(cid for cid in prepared.by_courier
                         if cid not in affected)
        conn.execute(
            """update route_stop s set departure_eta = s.departure_eta
                                             + interval '5 minutes'
               from route r
               where s.route_id = r.id and r.plan_version = %s
                 and r.courier_id = %s and s.sequence > 1""",
            (prepared.initial_version, untouched),
        )
        result = write_plan(pool, _request(prepared.request_id, event),
                            _headers(prepared), prepared.snapshot, solution)
        assert int(result.plan_version) > prepared.initial_version


def test_order_refused_pair_from_journal_never_assigned(
        make_db, pg_server) -> None:
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool, _order_refused_candidate,
                            journal=_journal_order_refused)
        event = prepared.event
        refused_order = event.order_ids[0]
        assert (refused_order, event.courier_id) in (
            prepared.snapshot.problem.excluded_pairs)

        result = write_plan(pool, _request(prepared.request_id, event),
                            _headers(prepared), prepared.snapshot,
                            _solution(prepared))
        new_version = int(result.plan_version)
        moved = _decision_rows(conn, new_version, [refused_order])[0]
        assert moved[1] != event.courier_id
        assert moved[2] in ("REASSIGNED_AFTER_REFUSAL", "NO_CAPACITY",
                            "WINDOW_INFEASIBLE")
        # Остальные заявки отказавшегося остались у него.
        rest = prepared.by_courier[event.courier_id][1:-1]
        if rest:
            for _, courier_id, code in _decision_rows(conn, new_version, rest):
                assert courier_id == event.courier_id
                assert code == "FREE_WINDOW"
        rebuilt, model_now = _rebuild_solution(conn, new_version)
        check_plan(prepared.snapshot, rebuilt, model_now, "greedy",
                   run_type="REASSIGN", event=event)


def test_auto_reassign_after_timeout_is_system_decision(
        make_db, pg_server) -> None:
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool, _auto_candidate)
        event = prepared.event
        result = write_plan(pool, _request(prepared.request_id, event),
                            _headers(prepared), prepared.snapshot,
                            _solution(prepared))
        new_version = int(result.plan_version)
        assert _status_of_run(conn, new_version) == (
            "REASSIGN", "AUTO_REASSIGN_REQUEST", "GREEDY")
        moved = _decision_rows(conn, new_version, event.order_ids)[0]
        if moved[1] is None:
            assert moved[2] in ("NO_CAPACITY", "WINDOW_INFEASIBLE")
        else:
            assert moved[1] != event.courier_id
            assert moved[2] == "AUTO_AFTER_TIMEOUT"
        decided_by = {str(part[0]) for part in conn.execute(
            """select distinct decided_by from assignment
               where plan_version = %s""",
            (new_version,),
        ).fetchall()}
        assert decided_by == {"SYSTEM"}
        rebuilt, model_now = _rebuild_solution(conn, new_version)
        check_plan(prepared.snapshot, rebuilt, model_now, "greedy",
                   run_type="REASSIGN", event=event)


def test_courier_delayed_shifts_his_tail_only(make_db, pg_server) -> None:
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool, _delay_candidate)
        event = prepared.event
        result = write_plan(pool, _request(prepared.request_id, event),
                            _headers(prepared), prepared.snapshot,
                            _solution(prepared))
        new_version = int(result.plan_version)
        written = {row[0] for row in conn.execute(
            "select courier_id from route where plan_version = %s",
            (new_version,),
        ).fetchall()}
        assert written == {event.courier_id}

        new_rows = _stop_rows(conn, new_version, event.courier_id)
        old_rows = _stop_rows(conn, prepared.initial_version, event.courier_id)
        assert new_rows[:FROZEN_STOPS] == old_rows[:FROZEN_STOPS]
        # Порядок заявок тот же, времена хвоста сдвинуты не меньше задержки.
        assert [row[2] for row in new_rows] == [row[2] for row in old_rows]
        assert new_rows[FROZEN_STOPS][4] >= MID_NOW + timedelta(
            seconds=event.delay_s or 0)
        assert new_rows[FROZEN_STOPS][4] > old_rows[FROZEN_STOPS][4]
        rebuilt, model_now = _rebuild_solution(conn, new_version)
        check_plan(prepared.snapshot, rebuilt, model_now, "greedy",
                   run_type="REASSIGN", event=event)


def test_repeat_with_other_event_type_is_conflict(make_db,
                                                 pg_server) -> None:
    """Тот же request_id с событием другого типа — не повтор, а другой расчёт."""
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool, _courier_refused_candidate,
                            journal=_journal_courier_refused)
        write_plan(pool, _request(prepared.request_id, prepared.event),
                   _headers(prepared), prepared.snapshot, _solution(prepared))
        other = ReassignEvent(
            type="ORDER_REFUSED", courier_id=str(prepared.event.courier_id),
            order_ids=[str(prepared.by_courier[prepared.event.courier_id][-1])])
        with pytest.raises(PlanWriteError) as rejected:
            write_plan(pool, _request(prepared.request_id, other),
                       _headers(prepared), prepared.snapshot,
                       _solution(prepared))
        assert rejected.value.code == "CONFLICT"
        assert rejected.value.reason == "request_mismatch"
        assert _reassign_runs(conn) == 1


# --- команда типа события (P03, P01) ----------------------------------------

def test_reassign_without_command_refuses(make_db, pg_server) -> None:
    """Нет команды нужного типа с живой арендой — не пишем (P03)."""
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(conn, pool,
                            lambda snap, by: _cancel_candidate(by))
        # Тот же день и событие, но команда заведена под другим request_id.
        with pytest.raises(PlanWriteError) as rejected:
            write_plan(pool, _request(uuid4(), prepared.event),
                       _headers(prepared), prepared.snapshot,
                       _solution(prepared))
        assert rejected.value.code in ("STALE", "CONFLICT")
        assert _reassign_runs(conn) == 0


def test_initial_planning_command_is_not_a_reassign_permission(
        make_db, pg_server) -> None:
    """Команда INITIAL_PLANNING с тем же request_id право на /reassign не даёт."""
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        initial_version, by_courier = _activate_initial_plan(conn, pool)
        snapshot = _snapshot(conn)
        event = _cancel_candidate(by_courier)
        scenario_id = conn.execute(
            "select scenario_id from scenario_state").fetchone()[0]
        request_id, token = uuid4(), uuid4()
        insert_command(
            conn, scenario_id=scenario_id, request_id=request_id, token=token,
            lease_until=future_lease(),
            order_versions=_order_versions(conn),
            now=MID_NOW, speed_kmh=SPEED_KMH, command_type="INITIAL_PLANNING",
            event=_event_dict(event),
        )
        with pytest.raises(PlanWriteError) as rejected:
            write_plan(pool, _request(request_id, event),
                       PlanHeaders(scenario_id, token), snapshot,
                       solve_reassign(snapshot.problem,
                                      matrix_for(snapshot.problem), event))
        assert rejected.value.code in ("STALE", "CONFLICT")
        assert initial_version > 0


def test_expired_lease_refuses_reassign(make_db, pg_server) -> None:
    """Аренда команды истекла — STALE (P01 работает и для /reassign)."""
    conn = make_db()
    with pool_for(pg_server, conn) as pool:
        prepared = _prepare(
            conn, pool, lambda snap, by: _cancel_candidate(by),
            lease_until=datetime.now(NOW.tzinfo) - timedelta(minutes=5),
        )
        with pytest.raises(PlanWriteError) as rejected:
            write_plan(pool, _request(prepared.request_id, prepared.event),
                       _headers(prepared), prepared.snapshot,
                       _solution(prepared))
        assert rejected.value.code in ("STALE", "CONFLICT")
        assert _reassign_runs(conn) == 0

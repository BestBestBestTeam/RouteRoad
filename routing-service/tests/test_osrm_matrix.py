"""app/osrm/matrix.py: округление, null-пары, привязки, точки вне таблицы.

Таблица подставляется готовая — сеть в этих тестах не нужна.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Optional, Sequence

import pytest

from app.osrm.client import OsrmTable
from app.osrm.matrix import (
    MISSING_ROUTE_DISTANCE_M, MISSING_ROUTE_TIME_S, OsrmMatrix,
    UnknownPointError, build_osrm_matrix, matrix_kind, osrm_matrix_enabled,
    problem_points,
)
from tests.factories import build_scenario


@dataclass(frozen=True)
class Point:
    lat: float
    lon: float


POINTS = [Point(55.030, 82.920), Point(55.033, 82.979), Point(55.100, 83.020)]


def make_table(points: Sequence[Point],
               durations: Optional[Sequence[Sequence[Optional[float]]]] = None,
               distances: Optional[Sequence[Sequence[Optional[float]]]] = None,
               snap: Optional[Sequence[float]] = None) -> OsrmTable:
    """Квадратная таблица по индексам точек (по умолчанию — индекс*10)."""
    n = len(points)
    # Как у OSRM: дорога точки до себя — ноль.
    if durations is None:
        durations = [[0.0 if i == j else float(10 * i + j) for j in range(n)]
                     for i in range(n)]
    if distances is None:
        distances = [[0.0 if i == j else float(1000 * i + j) for j in range(n)]
                     for i in range(n)]
    return OsrmTable(
        durations=[list(row) for row in durations],
        distances=[list(row) for row in distances],
        snap_m=list(snap) if snap is not None else [10.0] * n,
        request_time_s=0.42,
    )


def test_duration_rounds_up_distance_to_metres() -> None:
    table = make_table(
        POINTS,
        durations=[[0, 492.6, 1475.2], [412.2, 0, 1286.8], [1444.0, 1254.4, 0]],
        distances=[[0, 6783.6, 12361.8], [4636.6, 0, 8847.5],
                   [11663.2, 8898.4, 0]],
    )
    matrix = OsrmMatrix(POINTS, table)
    a, b, c = POINTS
    assert matrix.travel_time_s(a, b) == 493
    assert matrix.travel_time_s(b, a) == 413
    assert matrix.distance_m(a, b) == 6784
    assert matrix.distance_m(b, a) == 4637
    assert matrix.travel_time_s(a, c) == 1476
    assert matrix.distance_m(a, c) == 12362


def test_zero_time_between_points_is_not_an_error() -> None:
    """Обе точки привязались к одному узлу дороги: 0 с и 0 м — нормально."""
    matrix = OsrmMatrix(POINTS, make_table(
        POINTS,
        durations=[[0, 0, 100], [0, 0, 100], [100, 100, 0]],
        distances=[[0, 0, 900], [0, 0, 900], [900, 900, 0]],
    ))
    assert matrix.travel_time_s(POINTS[0], POINTS[1]) == 0
    assert matrix.distance_m(POINTS[0], POINTS[1]) == 0


def test_matrix_is_asymmetric() -> None:
    matrix = OsrmMatrix(POINTS, make_table(POINTS))
    a, b = POINTS[0], POINTS[2]
    assert matrix.travel_time_s(a, b) != matrix.travel_time_s(b, a)
    assert matrix.distance_m(a, b) != matrix.distance_m(b, a)


def test_diagonal_is_zero() -> None:
    matrix = OsrmMatrix(POINTS, make_table(POINTS))
    for point in POINTS:
        assert matrix.travel_time_s(point, point) == 0
        assert matrix.distance_m(point, point) == 0


def test_null_pair_becomes_big_and_warns(
        caplog: pytest.LogCaptureFixture) -> None:
    durations: list[list[Optional[float]]] = [[0, None, 10], [12, 0, 14],
                                              [16, 18, 0]]
    distances: list[list[Optional[float]]] = [[0, None, 30], [32, 0, 34],
                                              [36, 38, 0]]
    with caplog.at_level(logging.WARNING, logger="app.osrm.matrix"):
        matrix = OsrmMatrix(POINTS, make_table(POINTS, durations, distances))
    a, b = POINTS[0], POINTS[1]
    assert matrix.travel_time_s(a, b) == MISSING_ROUTE_TIME_S
    assert matrix.distance_m(a, b) == MISSING_ROUTE_DISTANCE_M
    assert "нет пути" in caplog.text
    assert matrix.missing_pairs == 1


def test_point_outside_table_is_programmer_error() -> None:
    matrix = OsrmMatrix(POINTS, make_table(POINTS))
    other = Point(54.9, 82.9)
    with pytest.raises(UnknownPointError):
        matrix.travel_time_s(POINTS[0], other)
    with pytest.raises(UnknownPointError):
        matrix.distance_m(other, POINTS[0])


def test_lookup_uses_six_decimal_coordinates() -> None:
    matrix = OsrmMatrix(POINTS, make_table(POINTS))
    # Тот же город с лишними битами после 6-го знака — та же точка таблицы.
    almost = Point(55.0300000001, 82.9200000002)
    assert matrix.travel_time_s(almost, POINTS[1]) == matrix.travel_time_s(
        POINTS[0], POINTS[1])


def test_snap_stats_counts() -> None:
    matrix = OsrmMatrix(POINTS, make_table(
        POINTS, snap=[12.0, 150.0, 400.0]))
    stats = matrix.snap_stats
    assert (stats.points, stats.max_m, stats.over_100_m,
            stats.over_300_m) == (3, 400.0, 2, 1)
    assert "привязка_макс=400.0м" in stats.summary()
    assert matrix.request_time_s == 0.42
    assert matrix.point_count == 3


def test_problem_points_are_offices_and_orders_unique() -> None:
    scenario = build_scenario()
    problem = scenario.problem
    points = problem_points(problem)
    keys = {(round(p.lat, 6), round(p.lon, 6)) for p in points}
    assert len(keys) == len(points)
    assert keys == {(round(o.lat, 6), round(o.lon, 6))
                    for o in [*problem.offices, *problem.orders]}


def test_build_osrm_matrix_asks_once_for_all_points() -> None:
    asked: list[Sequence[Any]] = []

    class FakeClient:
        def table(self, points: Sequence[Any]) -> OsrmTable:
            asked.append(list(points))
            return make_table(points)  # type: ignore[arg-type]

    scenario = build_scenario()
    matrix = build_osrm_matrix(scenario.problem, FakeClient())  # type: ignore
    assert len(asked) == 1
    assert len(asked[0]) == matrix.point_count
    assert len(asked[0]) == len(problem_points(scenario.problem))


def test_matrix_needs_table_or_client() -> None:
    with pytest.raises(ValueError):
        OsrmMatrix(POINTS)


def test_table_of_other_size_is_error() -> None:
    with pytest.raises(ValueError):
        OsrmMatrix(POINTS, make_table(POINTS[:2]))


def test_matrix_kind_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ROUTEROAD_MATRIX", raising=False)
    assert matrix_kind() == "haversine"
    assert osrm_matrix_enabled() is False

    monkeypatch.setenv("ROUTEROAD_MATRIX", "OSRM")
    assert matrix_kind() == "osrm"
    assert osrm_matrix_enabled() is True

    monkeypatch.setenv("ROUTEROAD_MATRIX", "straight")
    assert osrm_matrix_enabled() is False


def test_unknown_matrix_kind_falls_back_with_warning(
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("ROUTEROAD_MATRIX", "roads")
    with caplog.at_level(logging.WARNING, logger="app.osrm.matrix"):
        assert matrix_kind() == "haversine"
    assert "неизвестен" in caplog.text

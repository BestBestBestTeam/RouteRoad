"""Greedy и OR-Tools на OsrmMatrix с подставной таблицей: validate_solution чист.

Таблица намеренно асимметрична (обратная дорога короче прямой на 10%), как на
настоящих улицах: солверы и валидатор обязаны жить с этим, не предполагая
симметрии. Сети в тесте нет — таблица готова до расчёта.
"""
from __future__ import annotations

from typing import Optional, Sequence

from app.core.greedy import GreedySolver
from app.core.model import Problem
from app.core.ortools_solver import OrToolsSolver
from app.core.time_matrix import HaversineMatrix, SupportsLatLon, haversine_m
from app.core.validator import validate_solution
from app.osrm.client import OsrmTable
from app.osrm.matrix import OsrmMatrix, problem_points
from tests.factories import build_scenario

# Огибающая дорог и скорость: 1,35 к прямой в среднем по городу.
DETOUR = 1.35
ASIMMETRY = 0.10
SPEED_M_S = 8.0


def osrm_like_table(points: Sequence[SupportsLatLon]) -> OsrmTable:
    """Таблица «как от OSRM»: объезд 1,35, обратная дорога короче на 10%."""
    n = len(points)
    durations: list[list[Optional[float]]] = []
    distances: list[list[Optional[float]]] = []
    for i, point_a in enumerate(points):
        row_d: list[Optional[float]] = []
        row_m: list[Optional[float]] = []
        for j, point_b in enumerate(points):
            if i == j:
                row_d.append(0.0)
                row_m.append(0.0)
                continue
            factor = DETOUR + (ASIMMETRY if j > i else 0.0)
            metres = haversine_m(point_a, point_b) * factor
            row_m.append(metres)
            row_d.append(metres / SPEED_M_S)
        durations.append(row_d)
        distances.append(row_m)
    return OsrmTable(durations=durations, distances=distances,
                     snap_m=[25.0] * n, request_time_s=0.5)


def osrm_matrix_for(problem: Problem) -> OsrmMatrix:
    points = problem_points(problem)
    return OsrmMatrix(points, osrm_like_table(points))


def test_greedy_solution_passes_validator() -> None:
    problem = build_scenario().problem
    matrix = osrm_matrix_for(problem)
    solution = GreedySolver().solve(problem, matrix)
    assert validate_solution(problem, solution, matrix) == []
    assert solution.metrics.total_distance_m > 0


def test_ortools_solution_passes_validator() -> None:
    problem = build_scenario().problem
    matrix = osrm_matrix_for(problem)
    solution = OrToolsSolver(time_limit_s=3).solve(problem, matrix)
    assert validate_solution(problem, solution, matrix) == []
    assert solution.metrics.total_distance_m > 0


def test_osrm_plan_differs_from_haversine_plan() -> None:
    """Раз матрица другая, планы обязаны разойтись — иначе OSRM не участвует."""
    problem = build_scenario().problem
    osrm_metrics = GreedySolver().solve(
        problem, osrm_matrix_for(problem)).metrics
    haversine_metrics = GreedySolver().solve(
        problem, HaversineMatrix(problem.config.speed_kmh)).metrics
    assert osrm_metrics.total_distance_m != haversine_metrics.total_distance_m


def test_asymmetric_matrix_does_not_break_validation() -> None:
    """Проверка на асимметрии: обратная пара отличается, нарушений нет."""
    problem = build_scenario().problem
    points = problem_points(problem)
    matrix = osrm_matrix_for(problem)
    pairs = [(a, b) for i, a in enumerate(points)
             for j, b in enumerate(points) if i < j]
    assert any(matrix.distance_m(a, b) != matrix.distance_m(b, a)
               for a, b in pairs), "таблица должна быть несимметричной"
    solution = GreedySolver().solve(problem, matrix)
    assert validate_solution(problem, solution, matrix) == []

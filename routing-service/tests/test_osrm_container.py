"""Интеграция с настоящим контейнером OSRM (маркер osrm, по умолчанию не идёт).

Поднять граф и сервер (см. README, раздел «OSRM»):

    routing-service/scripts/osrm_prepare.ps1     # или .sh
    docker compose --profile osrm up -d --wait osrm
    ROUTEROAD_OSRM_URL=http://localhost:5000 pytest -m osrm   # адрес по умолчанию и так localhost

Сценарий 20 заявок x 4 курьера из генератора: greedy и OR-Tools на OsrmMatrix
проходят validate_solution без нарушений. Если OSRM не отвечает — пропуск, а не
ошибка: обычные `pytest -q` контейнер не требуют.
"""
from __future__ import annotations

import os
from datetime import date

import pytest

from app.core.greedy import GreedySolver
from app.core.model import Problem
from app.core.ortools_solver import OrToolsSolver
from app.core.validator import validate_solution
from app.generator.scenario import generate_problem
from app.osrm.client import OSRM_URL_ENV, OsrmClient, OsrmUnavailable
from app.osrm.geometry import route_coordinates
from app.osrm.matrix import OsrmMatrix, build_osrm_matrix, problem_points

pytestmark = pytest.mark.osrm

PLAN_DATE = date(2026, 11, 9)
SEED = 7
N_ORDERS, N_COURIERS = 20, 4
# Снаружи контейнер слушает localhost:5000 (compose), внутри — osrm:5000.
LOCAL_OSRM_URL = "http://localhost:5000"
SNAP_LIMIT_M = 3000.0  # за пределами здравого смысла привязки — граф не тот


def scenario() -> Problem:
    return generate_problem(SEED, N_ORDERS, N_COURIERS, PLAN_DATE)


@pytest.fixture(scope="module")
def osrm_problem_and_matrix() -> tuple[Problem, OsrmMatrix]:
    problem = scenario()
    url = os.environ.get(OSRM_URL_ENV, LOCAL_OSRM_URL)
    try:
        with OsrmClient(url, timeout_s=15.0) as client:
            matrix = build_osrm_matrix(problem, client)
    except OsrmUnavailable as exc:
        pytest.skip(f"OSRM недоступен по {url}: {exc}")
    return problem, matrix


def test_matrix_covers_scenario_points(
        osrm_problem_and_matrix: tuple[Problem, OsrmMatrix]) -> None:
    problem, matrix = osrm_problem_and_matrix
    assert matrix.point_count == len(problem_points(problem))
    assert matrix.snap_stats.points == matrix.point_count
    assert matrix.request_time_s > 0.0
    assert matrix.snap_stats.max_m < SNAP_LIMIT_M, (
        f"худшая привязка {matrix.snap_stats.max_m:.0f} м — точки снимка вне "
        f"вырезки?")
    assert matrix.missing_pairs == 0, "внутри вырезки Новосибирск связный"


def test_real_roads_are_asymmetric(
        osrm_problem_and_matrix: tuple[Problem, OsrmMatrix]) -> None:
    """Асимметрия настоящая: хотя бы одна пара едет туда и обратно иначе."""
    problem, matrix = osrm_problem_and_matrix
    points = problem_points(problem)
    differs = [
        (a, b) for i, a in enumerate(points) for j, b in enumerate(points)
        if i < j and (matrix.distance_m(a, b) != matrix.distance_m(b, a)
                      or matrix.travel_time_s(a, b) != matrix.travel_time_s(b, a))
    ]
    assert differs, (
        "все пары симметричны: похоже, OSRM считает прямые, а не дороги")


def test_greedy_on_real_matrix_passes_validator(
        osrm_problem_and_matrix: tuple[Problem, OsrmMatrix]) -> None:
    problem, matrix = osrm_problem_and_matrix
    solution = GreedySolver().solve(problem, matrix)
    violations = validate_solution(problem, solution, matrix)
    assert [f"{v.code}: {v.message}" for v in violations] == []
    assert solution.metrics.total_distance_m > 0
    with OsrmClient(os.environ.get(OSRM_URL_ENV, LOCAL_OSRM_URL)) as client:
        lines = route_coordinates(problem, solution, client)
    for route in solution.routes:
        assert len(lines[route.id]) > len(route.stops)
        lon, lat = lines[route.id][0]
        assert 82 < lon < 84 and 54 < lat < 56


def test_ortools_on_real_matrix_passes_validator(
        osrm_problem_and_matrix: tuple[Problem, OsrmMatrix]) -> None:
    problem, matrix = osrm_problem_and_matrix
    solution = OrToolsSolver(time_limit_s=8).solve(problem, matrix)
    violations = validate_solution(problem, solution, matrix)
    assert [f"{v.code}: {v.message}" for v in violations] == []
    assert solution.metrics.total_distance_m > 0



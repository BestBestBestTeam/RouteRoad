"""Генератор сценариев: детерминизм по seed, размеры, радиус, уникальность id,
валидность результатов для greedy."""
from __future__ import annotations

from datetime import date, timedelta
from uuid import UUID

import pytest

from app.core.greedy import GreedySolver
from app.core.model import Problem
from app.core.time_matrix import HaversineMatrix
from app.core.validator import validate_solution
from app.generator.scenario import (
    CENTER_LAT, CENTER_LON, RADIUS_KM, WIDTH_MIN, distance_km, generate_problem,
)

PLAN_DATE = date(2026, 11, 9)


def gen(seed: int = 1, n_orders: int = 10, n_couriers: int = 3,
        width: str = "medium", n_offices: int = 1) -> Problem:
    return generate_problem(seed, n_orders, n_couriers, PLAN_DATE, width,
                            n_offices)


def test_same_seed_same_result() -> None:
    a = gen(seed=7, n_orders=20, n_couriers=4, n_offices=2)
    b = gen(seed=7, n_orders=20, n_couriers=4, n_offices=2)
    assert a.model_dump_json() == b.model_dump_json()


def test_different_seeds_differ() -> None:
    assert gen(seed=1).model_dump_json() != gen(seed=2).model_dump_json()


@pytest.mark.parametrize("width", ["tight", "medium", "loose"])
def test_sizes_widths_and_radius(width: str) -> None:
    problem = gen(seed=3, n_orders=15, n_couriers=5, width=width, n_offices=2)
    assert len(problem.offices) == 2
    assert len(problem.couriers) == 5
    assert len(problem.orders) == 15
    for order in problem.orders:
        assert order.window_to - order.window_from == timedelta(
            minutes=WIDTH_MIN[width]
        )
        # Встречи 15-60 минут кратно 5; начало окна не позже 17:00;
        # window_to не позже 20:00.
        assert order.service_duration_s % 300 == 0
        assert 900 <= order.service_duration_s <= 3600
        assert order.window_from.hour <= 17
        assert order.window_to.hour <= 20
        assert distance_km(CENTER_LAT, CENTER_LON, order.lat, order.lon) <= RADIUS_KM
    for office in problem.offices:
        assert distance_km(CENTER_LAT, CENTER_LON, office.lat, office.lon) <= RADIUS_KM
    for courier in problem.couriers:
        assert courier.shift_start.hour == 9
        assert 12 <= courier.shift_end.hour <= 18


def test_ids_unique() -> None:
    problem = gen(seed=9, n_orders=30, n_couriers=6, n_offices=3)
    ids = ([o.id for o in problem.offices] + [c.id for c in problem.couriers]
           + [o.id for o in problem.orders])
    assert len(set(ids)) == len(ids)
    assert all(isinstance(i, UUID) for i in ids)


def test_courier_names_unique() -> None:
    few = gen(seed=4, n_couriers=5)
    assert len({c.name for c in few.couriers}) == 5
    # Больше представителей, чем имён: повторам добавляется номер.
    many = gen(seed=4, n_orders=5, n_couriers=25)
    names = [c.name for c in many.couriers]
    assert len(set(names)) == 25
    assert any(name.endswith(" 2") for name in names)


def test_address_not_empty() -> None:
    problem = gen(seed=11, n_orders=25)
    assert all(order.address.strip() for order in problem.orders)


@pytest.mark.parametrize("n_orders,n_couriers", [(10, 3), (30, 5), (60, 8)])
def test_greedy_passes_validator(n_orders: int, n_couriers: int) -> None:
    problem = gen(seed=5, n_orders=n_orders, n_couriers=n_couriers)
    matrix = HaversineMatrix(problem.config.speed_kmh)
    solution = GreedySolver().solve(problem, matrix)
    assert validate_solution(problem, solution, matrix) == []


def test_unknown_window_width_fails_clearly() -> None:
    with pytest.raises(ValueError, match="window_width"):
        generate_problem(1, 5, 2, PLAN_DATE, "wide")

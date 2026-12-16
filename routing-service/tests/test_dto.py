"""DTO генератора: JSON по контракту, детерминизм по seed, ссылки целы,
обратное преобразование в Problem."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.core.greedy import GreedySolver
from app.core.time_matrix import HaversineMatrix
from app.core.validator import validate_solution
from app.generator.dto import (
    DISTRICT_CENTERS, PRODUCTS, GeneratedScenario, ScenarioGenerationRequest,
    generate_scenario, scenario_to_problem,
)
from app.generator.scenario import TZ

PLAN_DATE = date(2026, 11, 9)

# Поля service_order кроме number (его присваивает Java) —
# docs/backend-frontend.md в корне репозитория, 1.2.
ORDER_FIELDS = {
    "id", "client_name", "address", "district", "product", "lat", "lon",
    "window_from", "window_to", "service_duration_s", "status",
    "service_date", "version",
}


def make_request(seed: int = 1,
                 config: dict[str, Any] | None = None) -> ScenarioGenerationRequest:
    return ScenarioGenerationRequest(date=PLAN_DATE, seed=seed, config=config or {})


def gen(seed: int = 1, **config: Any) -> GeneratedScenario:
    return generate_scenario(make_request(seed=seed, config=config))


def test_scenario_json_matches_contract() -> None:
    data = json.loads(gen(seed=2, n_orders=4, n_couriers=2, n_offices=2)
                      .model_dump_json())
    assert set(data) == {"date", "seed", "config", "offices", "couriers", "orders"}
    assert data["date"] == "2026-11-09"
    assert data["seed"] == 2
    assert set(data["config"]) == {
        "n_orders", "n_couriers", "window_width", "n_offices", "speed_kmh",
        "point_source",  # источник точек: roads (по умолчанию) или random
    }
    assert set(data["offices"][0]) == {"id", "name", "address", "lat", "lon"}
    assert set(data["couriers"][0]) == {
        "id", "name", "office_id", "shift_start", "shift_end", "position",
        "is_available",
    }
    assert len(data["offices"]) == 2
    assert len(data["couriers"]) == 2
    assert len(data["orders"]) == 4
    for courier in data["couriers"]:
        assert courier["position"] is None
        assert courier["is_available"] is True
        assert courier["shift_start"].endswith("+07:00")
        assert courier["shift_end"].endswith("+07:00")
    for order in data["orders"]:
        assert set(order) == ORDER_FIELDS
        assert order["status"] == "NEW"
        # Long по контракту — десятичной строкой.
        assert order["version"] == "1"
        assert order["address"].strip()
        assert order["window_from"].endswith("+07:00")
        assert order["window_to"].endswith("+07:00")
        assert order["service_date"] == "2026-11-09"


def test_same_seed_same_scenario() -> None:
    kwargs: dict[str, Any] = dict(n_orders=12, n_couriers=4, n_offices=2)
    a = gen(seed=7, **kwargs).model_dump_json()
    b = gen(seed=7, **kwargs).model_dump_json()
    assert a == b
    assert a != gen(seed=8, **kwargs).model_dump_json()


def test_json_round_trip() -> None:
    original = gen(seed=3, n_orders=8, n_couriers=3)
    restored = GeneratedScenario.model_validate_json(original.model_dump_json())
    assert restored.model_dump_json() == original.model_dump_json()


def test_ids_unique_and_references_valid() -> None:
    data = gen(seed=5, n_orders=15, n_couriers=5, n_offices=3)
    office_ids = {o.id for o in data.offices}
    all_ids = ([o.id for o in data.offices] + [c.id for c in data.couriers]
               + [o.id for o in data.orders])
    assert len(set(all_ids)) == len(all_ids)
    assert len(office_ids) == 3
    assert all(isinstance(i, UUID) for i in all_ids)
    for courier in data.couriers:
        assert courier.office_id in office_ids


def test_addresses_and_lists() -> None:
    data = gen(seed=6, n_orders=12)
    assert all(o.address.strip() for o in data.orders)
    assert all(o.address.strip() for o in data.offices)
    assert all(o.district in DISTRICT_CENTERS for o in data.orders)
    assert all(o.product in PRODUCTS for o in data.orders)


def test_scenario_to_problem() -> None:
    original = gen(seed=4, n_orders=10, n_couriers=3, n_offices=2)
    problem = scenario_to_problem(original)
    assert len(problem.offices) == 2
    assert len(problem.couriers) == 3
    assert len(problem.orders) == 10
    assert problem.plan_date == PLAN_DATE
    assert problem.now.utcoffset() == timedelta(hours=7)
    # Обратное преобразование теряет только district и product.
    for order, source in zip(problem.orders, original.orders):
        assert order.id == source.id
        assert order.address == source.address
        assert order.version == 1
    # now по умолчанию 08:00, явный now из параметра.
    assert problem.now.hour == 8
    shifted = datetime(2026, 11, 9, 10, 30, tzinfo=TZ)
    assert scenario_to_problem(original, now=shifted).now == shifted
    # Детерминизм: JSON-круг DTO ничего в задаче не меняет.
    restored = GeneratedScenario.model_validate_json(original.model_dump_json())
    assert scenario_to_problem(restored).model_dump_json() == (
        problem.model_dump_json()
    )
    # Ядро принимает преобразованную задачу.
    matrix = HaversineMatrix(problem.config.speed_kmh)
    solution = GreedySolver().solve(problem, matrix)
    assert validate_solution(problem, solution, matrix) == []


def test_config_defaults() -> None:
    request = ScenarioGenerationRequest(date=PLAN_DATE, seed=1)
    assert request.config.n_orders == 20
    assert request.config.n_couriers == 5
    assert request.config.window_width == "medium"
    assert request.config.n_offices == 1
    assert request.config.speed_kmh == 30.0
    assert gen(seed=10).config.window_width == "medium"


def test_speed_reaches_config_json_and_problem() -> None:
    data = gen(seed=11, n_orders=4, speed_kmh=45.0)
    assert data.config.speed_kmh == 45.0
    raw = json.loads(data.model_dump_json())
    assert raw["config"]["speed_kmh"] == 45.0
    # Скорость из config доходит до задачи и матрицы времени.
    problem = scenario_to_problem(data)
    assert problem.config.speed_kmh == 45.0
    matrix = HaversineMatrix(problem.config.speed_kmh)
    solution = GreedySolver().solve(problem, matrix)
    assert validate_solution(problem, solution, matrix) == []


@pytest.mark.parametrize("speed", [0, -5, 500])
def test_invalid_speed_rejected(speed: float) -> None:
    with pytest.raises(ValidationError):
        make_request(config={"speed_kmh": speed})


@pytest.mark.parametrize("config", [
    {"n_orders": 0},
    {"n_couriers": -1},
    {"n_offices": 0},
    {"window_width": "wide"},
    {"n_orders": 10_000},
])
def test_invalid_config_rejected(config: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        make_request(config=config)

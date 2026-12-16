"""Пула точек на дорогах и режим point_source=roads в генераторе.

Пул — данные (app/generator/data/road_points.json), поэтому проверяется и сам
файл: размер, заголовок, радиус, уникальность, непустая улица. Режим random
сверяется с сохранённым снимком сценария 20x4 seed 1: старые прогоны должны
воспроизводиться байт в байт.
"""
from __future__ import annotations

import importlib.util
import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app.core.greedy import GreedySolver
from app.core.ortools_solver import OrToolsSolver
from app.core.time_matrix import HaversineMatrix
from app.core.validator import validate_solution
from app.generator import scenario
from app.generator.dto import (
    DISTRICT_CENTERS, ScenarioGenerationRequest, generate_scenario,
)
from app.generator.scenario import (
    CENTER_LAT, CENTER_LON, OFFICE_RADIUS_KM, POINT_SOURCE_RANDOM,
    POINT_SOURCE_ROADS, RADIUS_KM, ROAD_POINTS_FILE, distance_km,
    generate_problem, road_pool,
)

PLAN_DATE = date(2026, 11, 9)
SNAPSHOT = Path(__file__).resolve().parent / "data" / "scenario_20x4_seed1_random.json"
# Ортодоксально маленький лимит: здесь важен не оптимум, а чистый валидатор.
TEST_TIME_LIMIT_S = 3


def gen(seed: int = 1, n_orders: int = 10, n_couriers: int = 3,
        n_offices: int = 1, source: str = POINT_SOURCE_ROADS) -> Any:
    return generate_problem(seed, n_orders, n_couriers, PLAN_DATE, "medium",
                            n_offices, point_source=source)


def coords(points: list[Any]) -> set[tuple[float, float]]:
    return {(p.lat, p.lon) for p in points}


def scenario_json(source: str, **config: Any) -> dict[str, Any]:
    request = ScenarioGenerationRequest(
        date=PLAN_DATE, seed=config.pop("seed", 1),
        config={"n_orders": 20, "n_couriers": 4, "point_source": source,
                **config},
    )
    return json.loads(generate_scenario(request).model_dump_json())


# --- пул как данные ---


def test_pool_not_empty_and_points_in_radius() -> None:
    pool, office_indices = road_pool()
    assert len(pool) >= 500, "пул подозрительно маленький"
    assert 10 <= len(office_indices), "пула офисов подозрительно мало"
    for point in pool:
        assert distance_km(CENTER_LAT, CENTER_LON, point.lat, point.lon) \
            <= RADIUS_KM + 1e-6
    for index in office_indices:
        point = pool[index]
        assert distance_km(CENTER_LAT, CENTER_LON, point.lat, point.lon) \
            <= OFFICE_RADIUS_KM + 1e-6


def test_pool_points_unique_and_have_street() -> None:
    pool, _ = road_pool()
    keys = [(round(p.lat, 5), round(p.lon, 5)) for p in pool]
    assert len(set(keys)) == len(keys), "в пуле дубли координат"
    assert all(p.street.strip() for p in pool), "точка пула без названия улицы"


def build_script() -> Any:
    """Модуль scripts/build_road_points.py, чтобы сверить константы сборки пула."""
    path = (Path(__file__).resolve().parents[1]
            / "scripts" / "build_road_points.py")
    spec = importlib.util.spec_from_file_location("build_road_points", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_pool_file_size_and_header() -> None:
    text = ROAD_POINTS_FILE.read_text(encoding="utf-8")
    assert len(text.encode("utf-8")) <= 1024 * 1024, "пул больше 1 МиБ"
    header = json.loads(text)["header"]
    # Seed построения зафиксирован в скрипте и записан в заголовок пула.
    assert header["build_seed"] == build_script().BUILD_SEED
    assert header["built_at"]
    assert "osrm-backend" in str(header["osrm_image"])
    assert header["frame"]["center_lat"] == CENTER_LAT
    assert header["frame"]["center_lon"] == CENTER_LON
    assert header["frame"]["cutoff_km"] == RADIUS_KM
    assert header["point_count"] == len(road_pool()[0])


def test_pool_read_once_and_cached() -> None:
    """Файл читается один раз: второй вызов отдаёт тот же список в памяти."""
    assert road_pool()[0] is road_pool()[0]
    assert road_pool()[1] is road_pool()[1]


def test_missing_pool_explains_how_to_build_it(monkeypatch: pytest.MonkeyPatch,
                                               tmp_path: Path) -> None:
    monkeypatch.setattr(scenario, "ROAD_POINTS_FILE", tmp_path / "нет-такого.json")
    monkeypatch.setattr(scenario, "_road_points", None)
    monkeypatch.setattr(scenario, "_office_indices", None)
    with pytest.raises(FileNotFoundError, match="build_road_points"):
        road_pool()


# --- режим roads ---


def test_default_point_source_is_roads() -> None:
    assert gen(source=POINT_SOURCE_ROADS).model_dump_json() \
        == gen().model_dump_json()


def test_orders_come_from_pool_without_repeats() -> None:
    pool, _ = road_pool()
    problem = gen(seed=3, n_orders=40, n_couriers=5, n_offices=2)
    assert coords(problem.orders) <= coords(pool)
    # Пула хватает — точки заявок без повторов.
    assert len(coords(problem.orders)) == len(problem.orders)
    assert len(coords(problem.offices)) == len(problem.offices)


def test_offices_come_from_pool_near_center() -> None:
    pool, office_indices = road_pool()
    problem = gen(seed=5, n_offices=3)
    near = {pool[i] for i in office_indices}
    for office in problem.offices:
        assert (office.lat, office.lon) in {(p.lat, p.lon) for p in near}
        assert distance_km(CENTER_LAT, CENTER_LON, office.lat, office.lon) \
            <= OFFICE_RADIUS_KM + 1e-6


def test_order_address_is_pool_street_and_house() -> None:
    pool, _ = road_pool()
    by_coord = {(p.lat, p.lon): p.street for p in pool}
    problem = gen(seed=7, n_orders=25)
    for order in problem.orders:
        street = by_coord[(order.lat, order.lon)]
        prefix, _, house = order.address.rpartition(", ")
        assert prefix == street
        assert 1 <= int(house) <= 120


def test_roads_district_still_from_coordinates() -> None:
    districts = {o["district"] for o in scenario_json(POINT_SOURCE_ROADS)["orders"]}
    assert districts <= set(DISTRICT_CENTERS)
    assert districts, "у заявок не определён район"


def test_unknown_point_source_fails_clearly() -> None:
    with pytest.raises(ValueError, match="point_source"):
        gen(source="highway")


def test_roads_deterministic_by_seed() -> None:
    first = gen(seed=11, n_orders=30, n_couriers=6, n_offices=2)
    second = gen(seed=11, n_orders=30, n_couriers=6, n_offices=2)
    assert first.model_dump_json() == second.model_dump_json()
    assert gen(seed=12).model_dump_json() != first.model_dump_json()


def test_roads_scenario_deterministic() -> None:
    assert scenario_json(POINT_SOURCE_ROADS) == scenario_json(POINT_SOURCE_ROADS)


# --- режим random: прежнее поведение ---


def test_random_deterministic_by_seed() -> None:
    assert gen(seed=11, source=POINT_SOURCE_RANDOM).model_dump_json() \
        == gen(seed=11, source=POINT_SOURCE_RANDOM).model_dump_json()


def test_random_mode_reproduces_saved_snapshot() -> None:
    """Снимок 20x4 seed 1 сохранён ДО перехода на roads: старый прогон
    воспроизводится полностью, включая id, окна и адреса."""
    saved = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    now = scenario_json(POINT_SOURCE_RANDOM)
    assert {k: v for k, v in now.items() if k != "config"} \
        == {k: v for k, v in saved.items() if k != "config"}
    # В config добавился point_source — остальное прежние значения.
    assert now["config"] == {**saved["config"], "point_source": "random"}


def test_roads_and_random_give_different_points() -> None:
    roads = gen(seed=1, n_orders=20, source=POINT_SOURCE_ROADS)
    old = gen(seed=1, n_orders=20, source=POINT_SOURCE_RANDOM)
    assert coords(roads.orders).isdisjoint(coords(old.orders))


# --- солверы на roads-сценариях ---


@pytest.mark.parametrize("n_orders,n_couriers", [(20, 4), (60, 8)])
def test_greedy_on_roads_passes_validator(n_orders: int, n_couriers: int) -> None:
    problem = gen(seed=5, n_orders=n_orders, n_couriers=n_couriers)
    matrix = HaversineMatrix(problem.config.speed_kmh)
    solution = GreedySolver().solve(problem, matrix)
    assert validate_solution(problem, solution, matrix) == []


def test_ortools_on_roads_passes_validator() -> None:
    n_orders, n_couriers = 20, 4
    problem = gen(seed=5, n_orders=n_orders, n_couriers=n_couriers)
    matrix = HaversineMatrix(problem.config.speed_kmh)
    solution = OrToolsSolver(time_limit_s=TEST_TIME_LIMIT_S).solve(problem, matrix)
    assert validate_solution(problem, solution, matrix) == []

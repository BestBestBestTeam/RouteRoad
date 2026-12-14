"""Синтетический сценарий дня для Новосибирска: один seed — один результат.

Вся случайность из random.Random(seed), UUID детерминированы от seed.
Два источника точек (point_source):
  roads  — точки заявок и офисов берутся из пула app/generator/data/
           road_points.json: они лежат на реальной дорожной сети
           (координаты привязаны к дороге, адрес — настоящая улица), поэтому
           матрица OSRM по ним честная; пул собирается один раз скриптом
           scripts/build_road_points.py, генератор в OSRM не ходит;
  random — прежнее поведение: нормальное распределение вокруг центра с
           обрезкой по радиусу и синтетическими улицами из STREETS.
Имена и адреса синтетические, без реальных людей.
"""
from __future__ import annotations

import json
import random
from datetime import date, datetime, timedelta, timezone
from math import cos, radians, sqrt
from pathlib import Path
from typing import NamedTuple
from uuid import UUID

from app.core.model import (
    Algorithm, Courier, Office, Order, Problem, SolverConfig,
)

TZ = timezone(timedelta(hours=7))  # Новосибирск, +07:00
CENTER_LAT, CENTER_LON = 55.030, 82.920
RADIUS_KM = 12.0
OFFICE_SIGMA_KM = 3.0   # офисы — в паре километров от центра (режим random)
OFFICE_RADIUS_KM = 3.0  # офисы в режиме roads: точки не дальше этого радиуса
HOUSE_MIN, HOUSE_MAX = 1, 120
POINT_SOURCE_ROADS = "roads"
POINT_SOURCE_RANDOM = "random"
POINT_SOURCES = (POINT_SOURCE_ROADS, POINT_SOURCE_RANDOM)
ROAD_POINTS_FILE = (Path(__file__).resolve().parent
                    / "data" / "road_points.json")
WIDTH_MIN = {"tight": 30, "medium": 120, "loose": 240}
SHIFT_START_HOUR, SHIFT_END_HOUR, DAY_END_HOUR = 9, 18, 20

# Синтетические персонажи: список фиксирован, реальных людей в нём нет.
PERSON_NAMES = [
    "Алексей Иванов", "Мария Смирнова", "Дмитрий Кузнецов", "Анна Попова",
    "Сергей Соколов", "Екатерина Лебедева", "Иван Козлов", "Ольга Новикова",
    "Павел Морозов", "Наталья Волкова", "Роман Алексеев", "Юлия Фёдорова",
    "Кирилл Яковлев", "Дарья Ильина", "Максим Громов", "Светлана Титова",
    "Никита Барсуков", "Полина Зайцева", "Артём Медведев", "Ксения Гусева",
]
# Улицы Новосибирска (названия — не персональные данные).
STREETS = [
    "Красный проспект", "ул. Ленина", "ул. Советская", "ул. Кирова",
    "ул. Чехова", "ул. Пушкина", "ул. Гоголя", "ул. Ломоносова",
    "ул. Кутузова", "ул. Титова", "ул. Большевистская", "ул. Семафорная",
    "Красный путь", "ул. Станиславского", "ул. Немировича-Данченко",
    "ул. Ипподромская",
]


def distance_km(lat_a: float, lon_a: float, lat_b: float, lon_b: float) -> float:
    """Расстояние по равнопромежуточной аппроксимации: та же формула в
    генераторе (обрезка по радиусу) и в тестах (проверка радиуса)."""
    x = (lon_b - lon_a) * cos(radians((lat_a + lat_b) / 2))
    y = lat_b - lat_a
    return 111.195 * sqrt(x * x + y * y)


def _uuid(rng: random.Random) -> UUID:
    return UUID(int=rng.getrandbits(128), version=4)


class RoadPoint(NamedTuple):
    """Точка пула: координаты на дороге и название улицы."""

    lat: float
    lon: float
    street: str


# Пул читается с диска один раз на процесс: в OSRM генератор не ходит.
_road_points: list[RoadPoint] | None = None
_office_indices: list[int] | None = None


def road_pool() -> tuple[list[RoadPoint], list[int]]:
    """Пула точек: (все точки, индексы точек не дальше OFFICE_RADIUS_KM)."""
    global _road_points, _office_indices
    if _road_points is None or _office_indices is None:
        if not ROAD_POINTS_FILE.is_file():
            raise FileNotFoundError(
                f"нет пула точек на дорогах {ROAD_POINTS_FILE}; соберите его "
                f"командой python scripts/build_road_points.py (нужен "
                f"работающий OSRM) либо передайте "
                f"point_source={POINT_SOURCE_RANDOM!r}"
            )
        body = json.loads(ROAD_POINTS_FILE.read_text(encoding="utf-8"))
        _road_points = [
            RoadPoint(float(p["lat"]), float(p["lon"]), str(p["street"]))
            for p in body["points"]
        ]
        _office_indices = [
            i for i, point in enumerate(_road_points)
            if distance_km(CENTER_LAT, CENTER_LON, point.lat, point.lon)
            <= OFFICE_RADIUS_KM
        ]
        if not _road_points or not _office_indices:
            raise ValueError(
                f"пул {ROAD_POINTS_FILE.name} пуст: точек "
                f"{len(_road_points)}, точек в радиусе "
                f"{OFFICE_RADIUS_KM} км — {len(_office_indices)}"
            )
    return _road_points, _office_indices


def _pool_indices(rng: random.Random, pool_size: int, need: int) -> list[int]:
    """Индексы точек пула через rng: sample без повторов, если пула хватает,
    иначе randrange с повторами (заявок больше, чем точек)."""
    if pool_size >= need:
        return rng.sample(range(pool_size), need)
    return [rng.randrange(pool_size) for _ in range(need)]


def _point(rng: random.Random, sigma_km: float) -> tuple[float, float]:
    """Точка около центра: нормально вокруг центра, отсев за RADIUS_KM."""
    sigma_lat = sigma_km / 111.195
    sigma_lon = sigma_km / (111.195 * cos(radians(CENTER_LAT)))
    while True:
        lat = CENTER_LAT + rng.gauss(0.0, sigma_lat)
        lon = CENTER_LON + rng.gauss(0.0, sigma_lon)
        if distance_km(CENTER_LAT, CENTER_LON, lat, lon) <= RADIUS_KM:
            return lat, lon


def _address_from(rng: random.Random, point: RoadPoint | None) -> str:
    """Адрес заявки: улица из пула (roads) или из STREETS (random) плюс номер
    дома 1-120. Обе ветки делают ровно два обращения к rng, чтобы порядок
    случайности в режиме random не зависел от того, как устроен адрес."""
    street = point.street if point is not None else rng.choice(STREETS)
    return f"{street}, {rng.randint(HOUSE_MIN, HOUSE_MAX)}"


def _names(rng: random.Random, n: int) -> list[str]:
    """Имена представителей без повторов: сначала все имена, дальше с номером
    («Алексей Иванов 2»), если представителей больше, чем имён."""
    names: list[str] = []
    round_no = 1
    while len(names) < n:
        for name in rng.sample(PERSON_NAMES, len(PERSON_NAMES)):
            names.append(name if round_no == 1 else f"{name} {round_no}")
        round_no += 1
    return names[:n]


def generate_problem(
    seed: int,
    n_orders: int,
    n_couriers: int,
    plan_date: date,
    window_width: str = "medium",
    n_offices: int = 1,
    speed_kmh: float = 30.0,
    point_source: str = POINT_SOURCE_ROADS,
) -> Problem:
    """Смены 09:00-18:00 (у ~20% короче), now = 08:00, окна выбранной
    ширины (window_to не позже 20:00), встречи 15-60 минут кратно 5.

    point_source=roads — точки заявок и офисов из пула на дорогах (адрес
    заявки = улица из пула + дом 1-120), point_source=random — прежние
    случайные координаты и улицы из STREETS."""
    rng = random.Random(seed)
    if window_width not in WIDTH_MIN:
        raise ValueError(
            f"window_width must be one of {sorted(WIDTH_MIN)}, got {window_width!r}"
        )
    if point_source not in POINT_SOURCES:
        raise ValueError(
            f"point_source must be one of {list(POINT_SOURCES)}, "
            f"got {point_source!r}"
        )
    width = WIDTH_MIN[window_width]
    roads = point_source == POINT_SOURCE_ROADS
    pool, office_indices = road_pool() if roads else ([], [])

    def ts(hour: int, minute: int = 0) -> datetime:
        return datetime(plan_date.year, plan_date.month, plan_date.day,
                        hour, minute, tzinfo=TZ)

    # Офисы: в roads — точки пула не дальше OFFICE_RADIUS_KM от центра.
    office_picks = (_pool_indices(rng, len(office_indices), n_offices)
                    if roads else [])
    offices = []
    for i in range(n_offices):
        if roads:
            office_point = pool[office_indices[office_picks[i]]]
            lat, lon = office_point.lat, office_point.lon
        else:
            lat, lon = _point(rng, OFFICE_SIGMA_KM)  # офисы — в паре км от центра
        offices.append(Office(
            id=_uuid(rng), name=f"Офис {i + 1}", lat=lat, lon=lon,
        ))
    courier_names = _names(rng, n_couriers)
    couriers = []
    for i in range(n_couriers):
        # ~20% представителей работают укороченную смену.
        end = (ts(SHIFT_END_HOUR) if rng.random() >= 0.2
               else ts(rng.randrange(12, SHIFT_END_HOUR)))
        couriers.append(Courier(
            id=_uuid(rng), name=courier_names[i],
            office_id=offices[i % n_offices].id,
            shift_start=ts(SHIFT_START_HOUR), shift_end=end,
        ))
    order_picks = _pool_indices(rng, len(pool), n_orders) if roads else []
    orders = []
    for k in range(n_orders):
        point: RoadPoint | None = pool[order_picks[k]] if roads else None
        if point is not None:
            lat, lon = point.lat, point.lon
        else:
            lat, lon = _point(rng, RADIUS_KM / 2.0)
        # Начало окна — не позже 17:00 (заявки не начинаются после конца
        # смен) и не позже 20:00 минус ширина (window_to ≤ 20:00).
        last_start = min(17 * 60, DAY_END_HOUR * 60 - width)
        start_min = rng.randrange(SHIFT_START_HOUR * 60, last_start + 1)
        window_from = ts(0) + timedelta(minutes=start_min)
        orders.append(Order(
            id=_uuid(rng), client_name=rng.choice(PERSON_NAMES),
            address=_address_from(rng, point), lat=lat, lon=lon,
            window_from=window_from,
            window_to=window_from + timedelta(minutes=width),
            service_duration_s=rng.randrange(15, 61, 5) * 60,
            service_date=plan_date, version=1,
        ))
    return Problem(
        plan_date=plan_date, now=ts(8), algorithm=Algorithm.GREEDY,
        config=SolverConfig(speed_kmh=speed_kmh), offices=offices,
        couriers=couriers, orders=orders,
    )

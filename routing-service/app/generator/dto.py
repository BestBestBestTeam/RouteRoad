"""DTO генератора: контракт Java ↔ Python (docs/backend-frontend.md в корне
репозитория: 1.2-1.4 и внутренний вызов `POST /generate-scenario`).

Номер number заявка получает от Java, здесь его нет. Версии — Long: в JSON
десятичной строкой ("1"), внутри модели int. Офисы и представители —
поля сущностей office и courier из контракта.
"""
from __future__ import annotations

import random
from datetime import date, datetime, time
from typing import Literal, Optional
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field

from app.core.model import (
    Algorithm, Courier, CourierPosition, LongVersion, Office, Order, Problem,
    SolverConfig,
)
from app.generator.scenario import STREETS, TZ, distance_km, generate_problem

# Приблизительные центры районов Новосибирска: район заявки — ближайший центр.
DISTRICT_CENTERS: dict[str, tuple[float, float]] = {
    "Центральный": (55.026, 82.922),
    "Железнодорожный": (55.045, 82.964),
    "Заельцовский": (55.062, 82.943),
    "Калининский": (55.094, 82.976),
    "Советский": (55.108, 82.940),
    "Октябрьский": (54.987, 82.929),
    "Дзержинский": (55.033, 82.863),
    "Первомайский": (54.977, 82.854),
    "Кировский": (54.946, 82.876),
    "Ленинский": (54.906, 82.834),
}
# Продукты: короткий условный список без реальных тарифов.
PRODUCTS = ["Дебетовая карта", "Кредитная карта", "Накопительный счёт"]


class ScenarioConfig(BaseModel):
    """Параметры поколения: задаёт Java, значения по умолчанию — здесь."""

    n_orders: int = Field(default=20, ge=1, le=200)
    n_couriers: int = Field(default=5, ge=1, le=50)
    window_width: Literal["tight", "medium", "loose"] = "medium"
    n_offices: int = Field(default=1, ge=1, le=10)
    speed_kmh: float = Field(default=30.0, gt=0, le=120)
    # roads — точки заявок и офисов на реальных дорогах (пул из
    # app/generator/data/road_points.json), random — прежние случайные точки.
    point_source: Literal["roads", "random"] = "roads"


class ScenarioGenerationRequest(BaseModel):
    date: date
    seed: int
    config: ScenarioConfig = Field(default_factory=ScenarioConfig)


class GeneratedOffice(BaseModel):
    id: UUID
    name: str
    address: str = Field(min_length=1)
    lat: float
    lon: float


class GeneratedCourier(BaseModel):
    id: UUID
    name: str
    office_id: UUID
    shift_start: AwareDatetime
    shift_end: AwareDatetime
    position: Optional[CourierPosition] = None
    is_available: bool = True


class GeneratedOrder(BaseModel):
    """Поля service_order кроме number (номер присваивает Java)."""

    id: UUID
    client_name: str
    address: str = Field(min_length=1)
    district: str
    product: str
    lat: float
    lon: float
    window_from: AwareDatetime
    window_to: AwareDatetime
    service_duration_s: int = Field(gt=0)
    status: Literal["NEW"] = "NEW"
    service_date: date
    version: LongVersion = 1


class GeneratedScenario(BaseModel):
    date: date
    seed: int
    config: ScenarioConfig
    offices: list[GeneratedOffice]
    couriers: list[GeneratedCourier]
    orders: list[GeneratedOrder]


def _district(lat: float, lon: float) -> str:
    """Район — ближайший центр; производно от координат, без случайности."""
    return min(
        DISTRICT_CENTERS,
        key=lambda name: distance_km(lat, lon, *DISTRICT_CENTERS[name]),
    )


def generate_scenario(request: ScenarioGenerationRequest) -> GeneratedScenario:
    """Генератор поверх generate_problem: district — ближайший центр района,
    product — из короткого списка по id заявки. Всё определяется seed."""
    cfg = request.config
    problem = generate_problem(
        request.seed, cfg.n_orders, cfg.n_couriers, request.date,
        cfg.window_width, cfg.n_offices, speed_kmh=cfg.speed_kmh,
        point_source=cfg.point_source,
    )
    # Адреса офисов ядро не хранит; отдельный поток случайности на том же seed.
    addresses = random.Random(f"{request.seed}:office-addresses")
    offices = [
        GeneratedOffice(
            id=office.id, name=office.name, lat=office.lat, lon=office.lon,
            address=f"{addresses.choice(STREETS)}, "
                    f"{addresses.randint(1, 120)}",
        )
        for office in problem.offices
    ]
    couriers = [
        GeneratedCourier(
            id=courier.id, name=courier.name, office_id=courier.office_id,
            shift_start=courier.shift_start, shift_end=courier.shift_end,
        )
        for courier in problem.couriers
    ]
    orders = [
        GeneratedOrder(
            id=order.id, client_name=order.client_name, address=order.address,
            district=_district(order.lat, order.lon),
            product=PRODUCTS[order.id.int % len(PRODUCTS)],
            lat=order.lat, lon=order.lon,
            window_from=order.window_from, window_to=order.window_to,
            service_duration_s=order.service_duration_s,
            service_date=order.service_date, version=order.version,
        )
        for order in problem.orders
    ]
    return GeneratedScenario(
        date=request.date, seed=request.seed, config=cfg,
        offices=offices, couriers=couriers, orders=orders,
    )


def scenario_to_problem(
    scenario: GeneratedScenario, now: datetime | None = None
) -> Problem:
    """Обратное преобразование для расчёта. district и product ядру не нужны;
    now по умолчанию — 08:00 того же дня, что закладывает генератор."""
    offices = [
        Office(id=o.id, name=o.name, lat=o.lat, lon=o.lon)
        for o in scenario.offices
    ]
    couriers = [
        Courier(
            id=c.id, name=c.name, office_id=c.office_id,
            shift_start=c.shift_start, shift_end=c.shift_end,
            position=c.position, is_available=c.is_available,
        )
        for c in scenario.couriers
    ]
    orders = [
        Order(
            id=o.id, client_name=o.client_name, address=o.address,
            lat=o.lat, lon=o.lon, window_from=o.window_from,
            window_to=o.window_to,
            service_duration_s=o.service_duration_s,
            service_date=o.service_date, version=o.version,
        )
        for o in scenario.orders
    ]
    return Problem(
        plan_date=scenario.date,
        now=now if now is not None else datetime.combine(
            scenario.date, time(8), tzinfo=TZ),
        algorithm=Algorithm.GREEDY,
        config=SolverConfig(speed_kmh=scenario.config.speed_kmh),
        offices=offices, couriers=couriers, orders=orders,
    )

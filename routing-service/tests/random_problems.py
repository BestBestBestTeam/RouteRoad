"""Тонкая обёртка: генератор переехал в app/generator/scenario.py."""
from __future__ import annotations

from datetime import date

from app.generator.scenario import generate_problem

PLAN_DATE = date(2026, 11, 9)


def random_problem(
    seed: int, n_orders: int, n_couriers: int, window_width: str = "medium"
):
    return generate_problem(seed, n_orders, n_couriers, PLAN_DATE, window_width,
                            speed_kmh=40.0)

"""OsrmMatrix — TravelTimeMatrix по готовой таблице OSRM (app/core/time_matrix).

Один экземпляр на задачу: таблица на все точки снимка (офисы и заявки)
запрашивается один раз и дальше только читается из словаря, поэтому солвер,
validate_solution и check_plan видят одни и те же числа, а в OSRM никто лишнего
не просит. Ключ пары — координаты с округлением до 6 знаков (~0,1 м), так что
вызывать можно любым объектом с lat/lon.

Время округляется вверх до целых секунд (ETA никогда не оптимистичнее дороги),
расстояние — до целых метров. Null (пути нет) — MISSING_ROUTE_TIME_S секунд и
MISSING_ROUTE_DISTANCE_M метров плюс предупреждение в лог: солвер посчитает
такую поездку заведомо плохой, но расчёт не упадёт. Нулевое время между двумя
точками (обе привязались к одному узлу дороги) — не ошибка.

Матрица асимметрична: дороги туда и обратно разные, симметрию никто не
предполагает. Точки, которой нет в таблице, — UnknownPointError: это ошибка
программиста, а не данные снимка.
"""
from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass
from typing import TYPE_CHECKING, Optional, Sequence

from app.core.time_matrix import SupportsLatLon
from app.osrm.client import OsrmClient, OsrmTable, PointKey, point_key

if TYPE_CHECKING:
    from app.core.model import Problem

logger = logging.getLogger("app.osrm.matrix")

MISSING_ROUTE_TIME_S = 21_600        # 6 часов: заведомо хуже любой поездки дня
MISSING_ROUTE_DISTANCE_M = 500_000   # 500 км: то же для расстояния
SNAP_LIMIT_M = 100.0
SNAP_LIMIT_FAR_M = 300.0

MATRIX_ENV = "ROUTEROAD_MATRIX"
MATRIX_HAVERSINE = "haversine"
MATRIX_OSRM = "osrm"


class UnknownPointError(KeyError):
    """Точки нет среди тех, на которых строилась таблица."""


@dataclass(frozen=True)
class SnapStats:
    """Насколько точки задачи далеко от дорог (привязка OSRM)."""

    points: int
    max_m: float
    over_100_m: int
    over_300_m: int

    def summary(self) -> str:
        return (f"точек={self.points} привязка_макс={self.max_m:.1f}м "
                f">100м={self.over_100_m} >300м={self.over_300_m}")


class OsrmMatrix:
    """Время и расстояние по таблице OSRM; интерфейс TravelTimeMatrix."""

    def __init__(self, points: Sequence[SupportsLatLon],
                 table: Optional[OsrmTable] = None, *,
                 client: Optional[OsrmClient] = None) -> None:
        if table is None:
            if client is None:
                raise ValueError("нужна готовая таблица или клиент OSRM")
            table = client.table(points)
        if len(table.durations) != len(points):
            raise ValueError(
                f"таблица на {len(table.durations)} точек, а точек {len(points)}")
        keys = [point_key(point) for point in points]
        self._point_count = len(points)
        self._request_time_s = table.request_time_s
        self._snap_stats = _snap_stats(table.snap_m)
        self._missing = table.missing_pairs()
        self._entries: dict[tuple[PointKey, PointKey], tuple[int, int]] = {}
        for i, key_a in enumerate(keys):
            for j, key_b in enumerate(keys):
                self._entries[(key_a, key_b)] = self._entry(
                    key_a, key_b, table.durations[i][j], table.distances[i][j])

    def travel_time_s(self, a: SupportsLatLon, b: SupportsLatLon) -> int:
        return self._lookup(a, b)[0]

    def distance_m(self, a: SupportsLatLon, b: SupportsLatLon) -> int:
        return self._lookup(a, b)[1]

    @property
    def point_count(self) -> int:
        """Сколько точек лежит в таблице (пар — квадрат этого числа)."""
        return self._point_count

    @property
    def snap_stats(self) -> SnapStats:
        return self._snap_stats

    @property
    def request_time_s(self) -> float:
        """Суммарное время ответов OSRM (таблица собирается один раз)."""
        return self._request_time_s

    @property
    def missing_pairs(self) -> int:
        """Сколько пар вернули null (см. WARNING в логе)."""
        return self._missing

    def _entry(self, key_a: PointKey, key_b: PointKey,
               duration_s: Optional[float],
               distance_m: Optional[float]) -> tuple[int, int]:
        if duration_s is None or distance_m is None:
            logger.warning(
                "OSRM: нет пути между (%.6f, %.6f) и (%.6f, %.6f) — беру %d с "
                "и %d м", key_a[1], key_a[0], key_b[1], key_b[0],
                MISSING_ROUTE_TIME_S, MISSING_ROUTE_DISTANCE_M,
            )
            return (MISSING_ROUTE_TIME_S, MISSING_ROUTE_DISTANCE_M)
        # Вверх: ETA не имеет права быть оптимистичнее дороги.
        return (math.ceil(duration_s), int(round(distance_m)))

    def _lookup(self, a: SupportsLatLon, b: SupportsLatLon) -> tuple[int, int]:
        try:
            return self._entries[(point_key(a), point_key(b))]
        except KeyError:
            raise UnknownPointError(
                f"пары ({a.lat!r}, {a.lon!r}) -> ({b.lat!r}, {b.lon!r}) нет в "
                f"таблице: матрица строится по точкам снимка до расчёта") from None


def _snap_stats(snap_m: Sequence[float]) -> SnapStats:
    return SnapStats(
        points=len(snap_m),
        max_m=max(snap_m) if snap_m else 0.0,
        over_100_m=sum(1 for value in snap_m if value > SNAP_LIMIT_M),
        over_300_m=sum(1 for value in snap_m if value > SNAP_LIMIT_FAR_M),
    )


def problem_points(problem: "Problem") -> list[SupportsLatLon]:
    """Точки снимка: офисы и заявки. Совпавшие координаты — один раз."""
    unique: dict[PointKey, SupportsLatLon] = {}
    for point in [*problem.offices, *problem.orders]:
        unique.setdefault(point_key(point), point)
    return list(unique.values())


def build_osrm_matrix(problem: "Problem",
                      client: Optional[OsrmClient] = None, *,
                      table: Optional[OsrmTable] = None) -> OsrmMatrix:
    """Матрица по снимку: точки берутся из задачи, таблица — один запрос."""
    return OsrmMatrix(problem_points(problem), table, client=client)


def matrix_kind() -> str:
    """ROUTEROAD_MATRIX: haversine (по умолчанию) или osrm."""
    raw = (os.environ.get(MATRIX_ENV) or MATRIX_HAVERSINE).strip().lower()
    if raw in (MATRIX_HAVERSINE, MATRIX_OSRM):
        return raw
    # Как с остальными переменными окружения: ругаемся в лог и работаем по
    # умолчанию — опечатка в конфиге не должна ронять сервис на первом запросе.
    logger.warning("%s=%r неизвестен; беру %s", MATRIX_ENV, raw,
                   MATRIX_HAVERSINE)
    return MATRIX_HAVERSINE


def osrm_matrix_enabled() -> bool:
    """Нужно ли считать время и расстояния по дорогам OSRM."""
    return matrix_kind() == MATRIX_OSRM

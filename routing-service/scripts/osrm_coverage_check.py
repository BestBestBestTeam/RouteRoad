"""Покрытие вырезки OSRM точками генератора: null-пары, дорога/прямая, привязки.

Только читает: ничего не пишет, генератор и приложение не меняет. Нужен
поднятый контейнер OSRM (граф по Новосибирску, см. README, раздел «OSRM»):

    docker compose --profile osrm up -d osrm
    python scripts/osrm_coverage_check.py                      # точки на дорогах
    python scripts/osrm_coverage_check.py --point-source random  # старые прогоны

Флаг `--point-source` (или переменная POINT_SOURCE) выбирает режим генератора:
roads — точки заявок из пула на дорогах (по умолчанию), random — прежние
случайные координаты; сравнение этих двух режимов и есть смысл проверки.

По seed 1..30 и размеру 60 заявок x 8 курьеров берёт все точки сценария (офисы
и заявки) и одним запросом /table (annotations=duration,distance) получает
матрицу 61x61 — это меньше лимита --max-table-size 500. Адрес OSRM: OSRM_URL
(по умолчанию http://localhost:5000), таймаут запроса OSRM_TIMEOUT_S.

Пара — упорядоченная (i, j), i != j: дороги туда и обратно различаются, поэтому
обратная пара считается отдельно. Привязки считаются по точкам сценариев ( точка
с совпавшими координатами в сценарии одна, округление до 6 знаков). Пара
относится к сектору более далёкой от центра точки — так виднее края вырезки.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from dataclasses import dataclass, field
from datetime import date
from math import atan2, cos, degrees, floor, radians
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # пакет app рядом

import httpx

from app.core.time_matrix import haversine_m
from app.generator.scenario import (
    CENTER_LAT, CENTER_LON, POINT_SOURCE_RANDOM, POINT_SOURCE_ROADS,
    distance_km, generate_problem,
)

SEEDS = range(1, 31)
N_ORDERS, N_COURIERS, N_OFFICES = 60, 8, 1
WINDOW_WIDTH = "medium"
PLAN_DATE = date(2026, 11, 9)
OSRM_URL = os.environ.get("OSRM_URL", "http://localhost:5000").rstrip("/")
TIMEOUT_S = float(os.environ.get("OSRM_TIMEOUT_S", "60"))
COORD_PRECISION = 6  # то же округление координат, что в кэше точек
SECTORS = ("С", "СВ", "В", "ЮВ", "Ю", "ЮЗ", "З", "СЗ")
SNAP_LIMIT_M = 100.0
SNAP_LIMIT_2_M = 300.0
# Режим генератора по умолчанию: точки заявок на реальных дорогах.
POINT_SOURCE = os.environ.get("POINT_SOURCE", POINT_SOURCE_ROADS)


@dataclass(frozen=True)
class Point:
    """Точка сценария: haversine_m из app.core.time_matrix берёт lat/lon."""

    lat: float
    lon: float


@dataclass
class Stats:
    n_points: int = 0
    n_pairs: int = 0
    n_null_duration: int = 0
    n_null_distance: int = 0
    ratios: list[float] = field(default_factory=list)
    worst: list[tuple[float, int, Point, Point, float, float]] = field(
        default_factory=list)
    snaps: list[tuple[float, float, float, float]] = field(default_factory=list)
    sector_ratios: dict[str, list[float]] = field(
        default_factory=lambda: {s: [] for s in SECTORS})
    sector_snaps: dict[str, list[float]] = field(
        default_factory=lambda: {s: [] for s in SECTORS})
    speeds_kmh: list[float] = field(default_factory=list)


def points_of(problem: Any) -> list[Point]:
    """Уникальные точки сценария: сначала офисы, потом заявки."""
    seen: dict[tuple[float, float], Point] = {}
    for obj in [*problem.offices, *problem.orders]:  # Order — сам точка (LatLng)
        key = (round(obj.lat, COORD_PRECISION), round(obj.lon, COORD_PRECISION))
        seen.setdefault(key, Point(lat=key[0], lon=key[1]))
    return list(seen.values())


def fetch_table(client: httpx.Client, pts: list[Point]) -> dict[str, Any]:
    """Один /table на сценарий: все точки и источниками, и получателями."""
    coords = ";".join(f"{p.lon:.6f},{p.lat:.6f}" for p in pts)
    url = f"{OSRM_URL}/table/v1/driving/{coords}"
    response = client.get(url, params={"annotations": "duration,distance"})
    response.raise_for_status()
    payload = response.json()
    if payload.get("code") != "Ok":
        raise RuntimeError(f"OSRM вернул code={payload.get('code')!r}: {payload}")
    if len(payload["sources"]) != len(pts) or len(payload["durations"]) != len(pts):
        raise RuntimeError("OSRM вернул матрицу меньшего размера, чем точек")
    return payload


def percentile(values: list[float], p: float) -> float:
    """Перцентиль линейной интерполяцией между соседними значениями."""
    if not values:
        return float("nan")
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (len(ordered) - 1) * p / 100.0
    low = floor(pos)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (ordered[high] - ordered[low]) * (pos - low)


def median(values: list[float]) -> float:
    return percentile(values, 50.0)


def sector_of(point: Point) -> str:
    """Сектор от центра города: 8 секторов по азимуту на точку."""
    east = radians(point.lon - CENTER_LON) * cos(radians(point.lat))
    north = radians(point.lat - CENTER_LAT)
    azimuth = degrees(atan2(east, north)) % 360.0
    return SECTORS[int(((azimuth + 22.5) % 360.0) // 45.0)]


def center_km(point: Point) -> float:
    return distance_km(CENTER_LAT, CENTER_LON, point.lat, point.lon)


def share(count: int, total: int) -> str:
    return f"{count} ({100.0 * count / total:.3f}%)" if total else "0 (нет данных)"


def snap_share(stats: Stats, limit_m: float) -> str:
    over = sum(1 for snap, *_ in stats.snaps if snap > limit_m)
    return share(over, len(stats.snaps))


def collect(seed: int, client: httpx.Client, stats: Stats,
            point_source: str) -> int:
    """Один сценарий: генератор, /table и накопление статистики."""
    problem = generate_problem(
        seed, N_ORDERS, N_COURIERS, PLAN_DATE,
        window_width=WINDOW_WIDTH, n_offices=N_OFFICES,
        point_source=point_source)
    pts = points_of(problem)
    payload = fetch_table(client, pts)

    for point, source in zip(pts, payload["sources"]):
        snap_m = float(source["distance"])
        stats.snaps.append((snap_m, point.lat, point.lon, center_km(point)))
        stats.sector_snaps[sector_of(point)].append(snap_m)

    for i, row in enumerate(payload["durations"]):
        for j, duration in enumerate(row):
            if i == j:
                continue
            distance = payload["distances"][i][j]
            stats.n_pairs += 1
            if duration is None:
                stats.n_null_duration += 1
            if distance is None:
                stats.n_null_distance += 1
            if duration is None or distance is None:
                continue
            straight_m = haversine_m(pts[i], pts[j])
            if straight_m <= 0.0:
                continue
            ratio = float(distance) / straight_m
            stats.ratios.append(ratio)
            stats.worst.append((ratio, seed, pts[i], pts[j],
                                float(distance), straight_m))
            farther = pts[i] if center_km(pts[i]) >= center_km(pts[j]) else pts[j]
            stats.sector_ratios[sector_of(farther)].append(ratio)
            if duration > 0:
                stats.speeds_kmh.append(straight_m / float(duration) * 3.6)
    stats.n_points += len(pts)
    return len(pts)


def print_nulls(stats: Stats) -> None:
    print("а) нет пути (null) по упорядоченным парам i != j:")
    print(f"   пар всего:             {stats.n_pairs}")
    print(f"   duration = null:       {share(stats.n_null_duration, stats.n_pairs)}")
    print(f"   distance = null:       {share(stats.n_null_distance, stats.n_pairs)}")


def print_ratios(stats: Stats) -> None:
    print("б) дорога / прямая (distance OSRM / haversine) по парам с обоими числами:")
    print(f"   пар в статистике:      {len(stats.ratios)}")
    print(f"   медиана:               {median(stats.ratios):.3f}")
    print(f"   90-й перцентиль:       {percentile(stats.ratios, 90.0):.3f}")
    print(f"   99-й перцентиль:       {percentile(stats.ratios, 99.0):.3f}")
    print(f"   максимум:              {max(stats.ratios):.3f}")
    print("   10 худших пар (seed, координаты обеих точек, отношение, метры):")
    for ratio, seed, a, b, road_m, straight_m in sorted(
            stats.worst, key=lambda row: row[0], reverse=True)[:10]:
        print(f"     seed {seed:>2}  ({a.lat:.6f}, {a.lon:.6f}) -> "
              f"({b.lat:.6f}, {b.lon:.6f})  x{ratio:.3f}  "
              f"дорога {road_m:.0f} м / прямая {straight_m:.0f} м")


def print_snaps(stats: Stats) -> None:
    print("в) привязка точек к дороге (distance из sources в /table):")
    print(f"   точек:                 {len(stats.snaps)}")
    for limit_m in (SNAP_LIMIT_M, SNAP_LIMIT_2_M):
        print(f"   дальше {limit_m:.0f} м:        {snap_share(stats, limit_m)}")
    print(f"   максимум:              {max(snap for snap, *_ in stats.snaps):.1f} м")
    print("   10 худших точек (координаты, привязка, расстояние от центра):")
    for snap_m, lat, lon, km in sorted(stats.snaps, reverse=True)[:10]:
        print(f"     ({lat:.6f}, {lon:.6f})  {snap_m:.1f} м  {km:.2f} км от центра")


def print_sectors(stats: Stats) -> None:
    print("г) по направлению от центра (пара — в сектор более далёкой точки):")
    print("   сектор   точек (привязка>100 м)      пар   медиана дорога/прямая")
    for sector in SECTORS:
        snaps = stats.sector_snaps[sector]
        ratios = stats.sector_ratios[sector]
        over = sum(1 for snap in snaps if snap > SNAP_LIMIT_M)
        snaps_s = (f"{len(snaps)} ({100.0 * over / len(snaps):.1f}%)"
                   if snaps else "0")
        median_s = f"{median(ratios):.3f}" if ratios else "нет данных"
        print(f"   {sector:<7}{snaps_s:>18}   {len(ratios):>6}   {median_s:>10}")


def print_speeds(stats: Stats) -> None:
    print("д) средняя скорость по парам (прямое расстояние / время OSRM), км/ч:")
    print(f"   пар в статистике:      {len(stats.speeds_kmh)}")
    print(f"   медиана:               {median(stats.speeds_kmh):.1f}")
    print(f"   90-й перцентиль:       {percentile(stats.speeds_kmh, 90.0):.1f}")


def print_verdict(stats: Stats, elapsed_s: float) -> None:
    print("вердикт (только числа):")
    print(f"   сценариев / точек / упорядоченных пар: "
          f"{len(list(SEEDS))} / {stats.n_points} / {stats.n_pairs}")
    print(f"   null duration / null distance:         "
          f"{stats.n_null_duration} / {stats.n_null_distance}")
    print(f"   дорога/прямая медиана p90 p99 max:     "
          f"{median(stats.ratios):.3f} / {percentile(stats.ratios, 90.0):.3f} / "
          f"{percentile(stats.ratios, 99.0):.3f} / {max(stats.ratios):.3f}")
    snaps = stats.snaps
    over_100 = 100.0 * sum(1 for s, *_ in snaps if s > SNAP_LIMIT_M) / len(snaps)
    over_300 = 100.0 * sum(1 for s, *_ in snaps if s > SNAP_LIMIT_2_M) / len(snaps)
    print(f"   привязка >100 м / >300 м / max, м:     "
          f"{over_100:.2f}% / {over_300:.2f}% / {max(s for s, *_ in snaps):.1f}")
    print(f"   скорость медиана / p90, км/ч:          "
          f"{median(stats.speeds_kmh):.1f} / {percentile(stats.speeds_kmh, 90.0):.1f}")
    print(f"   время прогона:                         {elapsed_s:.1f} с")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Покрытие вырезки OSRM точками генератора")
    parser.add_argument("--point-source", choices=(POINT_SOURCE_ROADS,
                                                   POINT_SOURCE_RANDOM),
                        default=POINT_SOURCE,
                        help="источник точек генератора (по умолчанию "
                             f"{POINT_SOURCE_ROADS})")
    args = parser.parse_args()

    stats = Stats()
    started = time.monotonic()
    print(f"OSRM: {OSRM_URL}, seeds {min(SEEDS)}..{max(SEEDS)}, "
          f"{N_ORDERS} заявок x {N_COURIERS} курьеров, офисов {N_OFFICES}, "
          f"окна {WINDOW_WIDTH}, точки: {args.point_source}")
    try:
        with httpx.Client(timeout=TIMEOUT_S) as client:
            for seed in SEEDS:
                collect(seed, client, stats, args.point_source)
                print(f"  seed {seed:>2}: точек накоплено {stats.n_points}, "
                      f"пар {stats.n_pairs}")
    except httpx.HTTPError as exc:
        print(f"OSRM недоступен ({type(exc).__name__}): {exc}\n"
              f"подними контейнер: docker compose --profile osrm up -d osrm")
        return 1
    if not stats.ratios or not stats.snaps:
        print("нет данных: матрицы вернулись пустыми")
        return 1

    print()
    print_nulls(stats)
    print()
    print_ratios(stats)
    print()
    print_snaps(stats)
    print()
    print_sectors(stats)
    print()
    print_speeds(stats)
    print()
    print_verdict(stats, time.monotonic() - started)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

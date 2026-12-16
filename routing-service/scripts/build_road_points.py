"""Пула точек на дорогах для генератора: app/generator/data/road_points.json.

Запускается ОДИН РАЗ вручную, нужен работающий OSRM:

    docker compose --profile osrm up -d osrm
    python scripts/build_road_points.py

Что происходит:
  1. 20 000 кандидатов — то же нормальное распределение вокруг центра
     (55.030, 82.920) с тем же sigma и тем же отсевом за 12 км, что и у заявок
     в generate_problem (берём _point прямо из генератора, чтобы не разъезжалось);
  2. привязка каждой кандидата через OSRM /nearest: остаются только точки
     с привязкой не дальше SNAP_MAX_M и с непустым названием улицы; в пул
     попадает КООРДИНАТА ПРИВЯЗАННОЙ точки (на дороге), а не кандидат;
  3. дубликаты убираются по координатам с округлением до DEDUPE_PRECISION знаков;
  4. точки вне основной связной сети отсекаются: /table с опорной точкой
     (привязанный центр) должен давать время в обе стороны, не null;
  5. файл не больше MAX_FILE_BYTES — если не влезает, точки берутся равномерной
     выборкой с шагом k по отсортированному списку.

Генератор в OSRM не ходит: он только читает готовый JSON.

Переменные: ROUTEROAD_OSRM_URL (по умолчанию http://localhost:5000).
Аргументы: --limit N (только N кандидатов, для пробы), --osrm-url URL.
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import sys
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.generator.scenario import (  # noqa: E402
    CENTER_LAT, CENTER_LON, RADIUS_KM, _point, distance_km,
)

# --- параметры построения (фиксированы, чтобы пул был воспроизводим) ---
BUILD_SEED = 20_261_215          # seed построения пула
N_CANDIDATES = 20_000            # кандидатов из распределения
SNAP_MAX_M = 30.0                # привязка к дороге не дальше, метров
NAME_REQUIRED = True             # без названия улицы точка не попадает в пул
DEDUPE_PRECISION = 5             # округление координат при снятии дублей
OFFICE_RADIUS_KM = 3.0           # отметка «офисных» точек, только для отчёта
MAX_FILE_BYTES = 1024 * 1024     # потолок размера файла пула
NEAREST_WORKERS = 6              # параллельно /nearest, без перегрузки OSRM
TABLE_BATCH = 400                # точек в одном /table (плюс опорная = 401 <= 500)
OSRM_URL_DEFAULT = "http://localhost:5000"
OSRM_URL_ENV = "ROUTEROAD_OSRM_URL"
TIMEOUT_S = 20.0

SERVICE_ROOT = Path(__file__).resolve().parents[2]
COMPOSE_FILE = SERVICE_ROOT / "compose.yaml"
OUTPUT_FILE = (Path(__file__).resolve().parents[1]
               / "app" / "generator" / "data" / "road_points.json")

_print_lock = threading.Lock()


def log(stage: str, started: float, **stats: Any) -> None:
    """Одна строка отчёта: этап, сколько занял, счётчики."""
    tail = " ".join(f"{k}={v}" for k, v in stats.items())
    with _print_lock:
        print(f"{stage}: {time.monotonic() - started:6.1f} с {tail}", flush=True)


def osrm_image() -> str:
    """Образ OSRM из compose.yaml (дайджест), чтобы в пуле было видно, чем собрано."""
    try:
        text = COMPOSE_FILE.read_text(encoding="utf-8")
    except OSError as missing:
        return f"не прочитан {COMPOSE_FILE.name}: {missing}"
    match = re.search(r"image:\s*(\S*osrm-backend\S*)", text)
    return match.group(1) if match else "osrm-backend не найден в compose.yaml"


def candidates(limit: int) -> list[tuple[float, float]]:
    """Кандидаты — те же параметры, что у заявок в generate_problem."""
    rng = random.Random(BUILD_SEED)
    return [_point(rng, RADIUS_KM / 2.0) for _ in range(limit)]


class Osrm:
    """Тонкий клиент /nearest и /table поверх одного httpx.Client."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.client = httpx.Client(
            timeout=TIMEOUT_S,
            limits=httpx.Limits(max_connections=NEAREST_WORKERS * 2),
        )
        self.failed = 0
        self.retried = 0

    def get(self, path: str, params: dict[str, str] | None = None) -> dict[str, Any]:
        url = f"{self.base_url}{path}"
        response = self.client.get(url, params=params)
        response.raise_for_status()
        payload = response.json()
        if payload.get("code") != "Ok":
            raise RuntimeError(f"OSRM вернул {payload.get('code')}: {url}")
        return payload

    def get_retry(self, path: str, params: dict[str, str] | None = None,
                  attempts: int = 3) -> dict[str, Any]:
        """/nearest под нагрузкой у osrm-routed иногда отбивает соединение —
        повторяем запрос, иначе пул зависел бы от сетевого шума."""
        last: Exception | None = None
        for attempt in range(attempts):
            try:
                if attempt:
                    self.retried += 1
                    time.sleep(0.2 * attempt)
                return self.get(path, params)
            except (httpx.HTTPError, RuntimeError) as error:
                last = error
        raise last if last else RuntimeError("пустой ответ OSRM")

    def nearest(self, lat: float, lon: float) -> dict[str, Any] | None:
        """Привязка точки: координата на дороге, расстояние привязки, название улицы."""
        try:
            payload = self.get_retry(f"/nearest/v1/driving/{lon:.6f},{lat:.6f}")
        except (httpx.HTTPError, RuntimeError) as error:
            self.failed += 1
            print(f"  /nearest не удался после 3 попыток: "
                  f"{type(error).__name__}: {error}", file=sys.stderr)
            return None
        waypoints = payload.get("waypoints") or []
        if not waypoints:
            return None
        snap = waypoints[0]
        snap_lon, snap_lat = snap["location"]
        return {
            "lat": snap_lat, "lon": snap_lon,
            "snap_m": float(snap["distance"]),
            "street": (snap.get("name") or "").strip(),
        }

    def reachable(self, ref: tuple[float, float],
                  points: list[tuple[float, float]]) -> list[bool]:
        """True, если до точки и обратно от опорной есть путь (не null в /table)."""
        ok = [False] * len(points)
        for start in range(0, len(points), TABLE_BATCH):
            block = points[start:start + TABLE_BATCH]
            coords = ";".join(
                [f"{ref[1]:.6f},{ref[0]:.6f}"]
                + [f"{p[1]:.6f},{p[0]:.6f}" for p in block]
            )
            dest_idx = ";".join(str(i + 1) for i in range(len(block)))
            there = self.get_retry(
                f"/table/v1/driving/{coords}",
                {"sources": "0", "destinations": dest_idx,
                 "annotations": "duration"},
            )
            back = self.get_retry(
                f"/table/v1/driving/{coords}",
                {"sources": dest_idx, "destinations": "0",
                 "annotations": "duration"},
            )
            for j in range(len(block)):
                to_point = there["durations"][0][j]
                from_point = back["durations"][j][0]
                ok[start + j] = to_point is not None and from_point is not None
        return ok


def snap_all(osrm: Osrm, pool_in: list[tuple[float, float]]) -> list[dict[str, Any]]:
    """Привязка кандидатов параллельно, с прогрессом раз в 2000 точек."""
    done = 0

    def one(point: tuple[float, float]) -> dict[str, Any] | None:
        nonlocal done
        result = osrm.nearest(*point)
        with _print_lock:
            done += 1
            if done % 2000 == 0:
                print(f"  /nearest: {done}/{len(pool_in)}", file=sys.stderr,
                      flush=True)
        return result

    with ThreadPoolExecutor(max_workers=NEAREST_WORKERS) as pool:
        return [r for r in pool.map(one, pool_in) if r is not None]


def dedupe(points: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Первая точка на округлённые координаты, порядок кандидатов сохранён."""
    seen: set[tuple[float, float]] = set()
    unique: list[dict[str, Any]] = []
    for point in points:
        key = (round(point["lat"], DEDUPE_PRECISION),
               round(point["lon"], DEDUPE_PRECISION))
        if key in seen:
            continue
        seen.add(key)
        unique.append(point)
    return unique


def subsample(points: list[dict[str, Any]],
              stats: dict[str, Any]) -> tuple[list[dict[str, Any]], int]:
    """Равномерная выборка с шагом k, пока файл влезает в MAX_FILE_BYTES."""
    step = 1
    while True:
        chosen = points[::step]
        size = payload_bytes(chosen, header_for(chosen, step, stats))
        if size <= MAX_FILE_BYTES:
            return chosen, step
        step += 1


def header_for(points: list[dict[str, Any]], step: int,
               stats: dict[str, Any]) -> dict[str, Any]:
    return {
        "built_at": date.today().isoformat(),
        "build_seed": BUILD_SEED,
        "n_candidates": N_CANDIDATES,
        "osrm_image": osrm_image(),
        "snap_max_m": SNAP_MAX_M,
        "dedupe_precision": DEDUPE_PRECISION,
        "frame": {
            "center_lat": CENTER_LAT, "center_lon": CENTER_LON,
            "cutoff_km": RADIUS_KM, "sigma_km": RADIUS_KM / 2.0,
        },
        "point_count": len(points),
        "subsample_step": step,
        # Счётчики этапа сборки: по ним видно, из чего получился пул.
        "build_stats": stats,
    }


def payload_bytes(points: list[dict[str, Any]], header: dict[str, Any]) -> int:
    return len(render(points, header).encode("utf-8"))


def render(points: list[dict[str, Any]], header: dict[str, Any]) -> str:
    body = {"header": header, "points": [
        {"lat": round(p["lat"], 6), "lon": round(p["lon"], 6), "street": p["street"]}
        for p in points
    ]}
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"))


def report_distribution(points: list[dict[str, Any]]) -> None:
    """Распределение точек по удалению от центра и топ улиц."""
    buckets: Counter[int] = Counter()
    for point in points:
        km = distance_km(CENTER_LAT, CENTER_LON, point["lat"], point["lon"])
        buckets[min(int(km // 2) * 2, 12)] += 1
    total = len(points) or 1
    print("\nудаление от центра:")
    for edge in sorted(buckets):
        share = buckets[edge] / total * 100
        bar = "#" * int(round(share / 2))
        print(f"  {edge:>2}-{edge + 2:>2} км: {buckets[edge]:>6} "
              f"({share:5.1f}%) {bar}")
    streets = Counter(p["street"] for p in points)
    print(f"уникальных улиц: {len(streets)}, топ-5: "
          + ", ".join(f"{name} ({n})" for name, n in streets.most_common(5)))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--limit", type=int, default=N_CANDIDATES,
                        help=f"число кандидатов (по умолчанию {N_CANDIDATES})")
    parser.add_argument("--osrm-url", default=os.environ.get(OSRM_URL_ENV,
                                                             OSRM_URL_DEFAULT))
    parser.add_argument("--out", default=str(OUTPUT_FILE))
    args = parser.parse_args()

    print(f"OSRM: {args.osrm_url}")
    osrm = Osrm(args.osrm_url)
    try:
        osrm.get(f"/table/v1/driving/{CENTER_LON:.6f},{CENTER_LAT:.6f}"
                 f";{CENTER_LON + 0.01:.6f},{CENTER_LAT:.6f}"
                 "?annotations=duration")
    except (httpx.HTTPError, RuntimeError) as error:
        print(f"OSRM не отвечает: {type(error).__name__}: {error}\n"
              f"поднимите: docker compose --profile osrm up -d osrm")
        return 2

    stats: dict[str, Any] = {}

    started = time.monotonic()
    points_in = candidates(args.limit)
    stats["candidates"] = len(points_in)
    log("кандидаты", started, точек=len(points_in), seed=BUILD_SEED)

    started = time.monotonic()
    snapped = snap_all(osrm, points_in)
    near = [s for s in snapped if s["snap_m"] <= SNAP_MAX_M]
    named = ([s for s in near if s["street"]] if NAME_REQUIRED else near)
    stats.update(
        nearest_answered=len(snapped), nearest_failed=osrm.failed,
        nearest_retried=osrm.retried,
        snap_within_max=len(near), with_street=len(named),
    )
    log("/nearest", started, ответов=len(snapped), сбоев=osrm.failed,
        повторов=osrm.retried,
        **{f"привязка<={SNAP_MAX_M:.0f}м": len(near), "с улицей": len(named)})

    # Привязка сдвигает точку на дорогу и может чуть вывести её за рамку —
    # рамка кандидатов должна остаться рамкой пула.
    started = time.monotonic()
    inside = [s for s in named
              if distance_km(CENTER_LAT, CENTER_LON, s["lat"], s["lon"])
              <= RADIUS_KM]
    stats["inside_frame"] = len(inside)
    stats["outside_frame_dropped"] = len(named) - len(inside)
    log("рамка", started, точек=len(inside), за_рамкой=len(named) - len(inside))

    started = time.monotonic()
    unique = dedupe(inside)
    stats["unique"] = len(unique)
    stats["duplicates_dropped"] = len(inside) - len(unique)
    log("дубликаты", started, точек=len(unique),
        убрано=len(inside) - len(unique))

    started = time.monotonic()
    ref_snap = osrm.nearest(CENTER_LAT, CENTER_LON)
    if ref_snap is None:
        print("не удалось привязать опорную точку (центр)")
        return 2
    ref = (ref_snap["lat"], ref_snap["lon"])
    print(f"опорная точка: центр -> {ref[0]:.6f},{ref[1]:.6f} "
          f"привязка {ref_snap['snap_m']:.1f} м «{ref_snap['street']}»")
    pairs = [(p["lat"], p["lon"]) for p in unique]
    flags = osrm.reachable(ref, pairs)
    connected = [point for point, flag in zip(unique, flags) if flag]
    stats["connected"] = len(connected)
    stats["disconnected_dropped"] = len(unique) - len(connected)
    log("связность /table", started, точек=len(connected),
        отсеяно=len(unique) - len(connected))

    connected.sort(key=lambda p: (p["lat"], p["lon"]))
    chosen, step = subsample(connected, stats)
    stats["streets"] = len({p["street"] for p in chosen})
    header = header_for(chosen, step, stats)
    text = render(chosen, header)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    try:
        shown = out.relative_to(SERVICE_ROOT)
    except ValueError:      # --out вне репозитория: показываем как есть
        shown = out
    print(f"\nфайл: {shown}  "
          f"точек={len(chosen)}  размер={len(text.encode('utf-8'))} Б "
          f"({len(text.encode('utf-8')) / 1024:.1f} КиБ)"
          + (f"  равномерная выборка шагом {step}" if step > 1 else ""))
    report_distribution(chosen)
    office_pool = [
        p for p in chosen
        if distance_km(CENTER_LAT, CENTER_LON, p["lat"], p["lon"])
        <= OFFICE_RADIUS_KM
    ]
    print(f"точек не дальше {OFFICE_RADIUS_KM:.0f} км (пул офисов): "
          f"{len(office_pool)}")
    if osrm.failed:
        print(f"сбоев запросов за прогон: {osrm.failed}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

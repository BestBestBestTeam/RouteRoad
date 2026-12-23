"""Бенчмарк greedy и ortools на сетке случайных сценариев генератора.

Запуск: python -m benchmarks.run
    [--sizes 10x3,30x5,...] [--widths tight,medium,loose]
    [--seeds tuning,eval | число | диапазон a-b]
    [--time-limit 5] [--ortools-repeats 3] [--jobs N] [--resume]
    [--summary-only] [--out benchmarks/results] [--quick]
    [--matrix haversine|osrm] [--osrm-url http://localhost:5000]
    [--osrm-concurrency 4] [--point-source roads|random]

Задача одного процесса — один сценарий целиком (оба алгоритма и все повторы
ortools): матрица строится один раз на сценарий и переиспользуется, иначе на
100x10 ушло бы по таблице на каждый повтор. Из процесса в родителя уезжают
только строки метрик, решения через границу процесса не ходят. Каждое решение
обязательно проходит validate_solution в процессе работника на ТОЙ ЖЕ матрице,
на которой считалось; нарушения и падение процесса останавливают бенчмарк с
указанием конкретного прогона. Каждая готовая строка сразу пишется на диск,
--resume пропускает уже посчитанные прогоны, --summary-only пересобирает
summary.md из готового runs.csv. Выводов, кто лучше, нет — только цифры.
Повторы ortools нужны из-за недетерминированного GLS.

Матрица osrm строится тем же app.osrm.matrix, что и в app/api/assign.py (один
экземпляр OsrmMatrix на сценарий). OSRM один на всех, поэтому при --matrix osrm
число процессов урезается до --osrm-concurrency: работник держит не более одной
таблицы одновременно (OsrmClient шлёт блоки 500x500 последовательно), значит
столько же запросов к OSRM бывает в полёте не больше.

matrix и point_source — колонки runs.csv и части ключа прогона: прогоны на
разных матрицах и на разных точках не смешиваются ни в --resume, ни в сводке, а
старый CSV без этих колонок отклоняется с просьбой пересчитать.
"""
from __future__ import annotations

import argparse
import csv
import os
import statistics
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from dataclasses import dataclass
from datetime import date
from math import ceil
from pathlib import Path
from time import perf_counter
from typing import Any, Callable

from app.core.greedy import GreedySolver
from app.core.model import Problem, ReasonCode, Route, Solution, StopType
from app.core.ortools_solver import OrToolsSolver
from app.core.time_matrix import HaversineMatrix, TravelTimeMatrix
from app.core.validator import validate_solution
from app.generator.scenario import (
    POINT_SOURCE_RANDOM, POINT_SOURCE_ROADS, generate_problem,
)
from app.osrm.client import OSRM_URL_ENV, OsrmClient, OsrmUnavailable
from app.osrm.matrix import (
    MATRIX_HAVERSINE, MATRIX_OSRM, build_osrm_matrix,
)

PLAN_DATE = date(2026, 11, 9)
SEED_SETS: dict[str, list[int]] = {
    "tuning": list(range(1, 11)),
    "eval": list(range(101, 131)),
}
WIDTHS = ("tight", "medium", "loose")
MATRICES = (MATRIX_HAVERSINE, MATRIX_OSRM)
POINT_SOURCES = (POINT_SOURCE_ROADS, POINT_SOURCE_RANDOM)
DEFAULT_SIZES = [(10, 3), (30, 5), (60, 8), (100, 10)]
BIG_SIZE = (100, 10)
BIG_TIME_LIMIT_S = 20.0
# Бенчмарк запускают с хоста, где контейнер OSRM слушает localhost:5000
# (в сервисе дефолт другой — http://osrm:5000, из сети compose).
LOCAL_OSRM_URL = "http://localhost:5000"
# Сколько процессов имеют право строить таблицы OSRM одновременно: работник
# держит одну таблицу в полёте, поэтому это и потолок одновременных запросов.
OSRM_CONCURRENCY_DEFAULT = 4
# Таблица 100x10 (~12 тысяч пар) на медленном графе отвечает дольше сервисного
# таймаута, для офлайн-прогона он щедрее.
OSRM_TABLE_TIMEOUT_S = 30.0

META_FIELDS = [
    "seed_set", "seed", "n_orders", "n_couriers", "window_width",
    "matrix", "point_source", "algorithm", "time_limit_s", "repeat",
]
METRIC_FIELDS = [
    "assigned_count", "unassigned_count", "unassigned_no_capacity",
    "unassigned_window_infeasible", "total_distance_m", "violated_windows",
    "total_violation_s", "max_violation_s", "violation_p90_s",
    "solve_time_ms", "total_route_duration_s", "routes_count",
    "couriers_used", "load_imbalance_s",
]
CSV_FIELDS = META_FIELDS + METRIC_FIELDS
_INT_FIELDS = (["seed", "n_orders", "n_couriers", "repeat"] + METRIC_FIELDS)


class BenchmarkError(Exception):
    """Ошибка одного прогона: в сообщении сценарий, алгоритм и повтор."""


@dataclass(frozen=True)
class Job:
    """Один прогон: (сценарий, матрица, точки, алгоритм, повтор)."""

    seed_set: str
    seed: int
    n_orders: int
    n_couriers: int
    window_width: str
    algorithm: str
    time_limit_s: float
    repeat: int
    matrix: str = MATRIX_HAVERSINE
    point_source: str = POINT_SOURCE_ROADS

    def scenario_key(self) -> tuple[str, int, int, int, str, str, str]:
        """Ключ сценария: на нём держатся матрица и задача одного процесса."""
        return (self.seed_set, self.seed, self.n_orders, self.n_couriers,
                self.window_width, self.matrix, self.point_source)

    def key(self) -> tuple[int, int, str, str, str, int, str, int, float]:
        return (self.n_orders, self.n_couriers, self.window_width,
                self.matrix, self.point_source, self.seed,
                self.algorithm, self.repeat, self.time_limit_s)

    def describe(self) -> str:
        return (f"размер {self.n_orders}x{self.n_couriers}, "
                f"ширина {self.window_width}, seed {self.seed} "
                f"({self.seed_set}), матрица {self.matrix}, "
                f"точки {self.point_source}, {self.algorithm}, "
                f"повтор {self.repeat}, лимит {self.time_limit_s:g} c")

    def to_meta(self) -> dict[str, Any]:
        return {
            "seed_set": self.seed_set, "seed": self.seed,
            "n_orders": self.n_orders, "n_couriers": self.n_couriers,
            "window_width": self.window_width, "matrix": self.matrix,
            "point_source": self.point_source,
            "algorithm": self.algorithm,
            "time_limit_s": self.time_limit_s, "repeat": self.repeat,
        }


@dataclass(frozen=True)
class ScenarioGroup:
    """Задача одного процесса: все прогоны одного сценария.

    Сценарий = (seed, размер, ширина, матрица, точки): задача и матрица
    строятся один раз и уходят в greedy, во все повторы ortools и в
    validate_solution. Иначе на osrm каждая таблица запрашивалась бы по числу
    прогонов.
    """

    seed_set: str
    seed: int
    n_orders: int
    n_couriers: int
    window_width: str
    matrix: str
    point_source: str
    jobs: tuple[Job, ...]
    # Адрес OSRM едет вместе с группой: в процесс работника он уходит только
    # так (никакого окружения, которое могла не унаследовать spawn-ветка).
    osrm_url: str = LOCAL_OSRM_URL

    @classmethod
    def from_job(cls, job: Job, osrm_url: str = LOCAL_OSRM_URL) -> "ScenarioGroup":
        return cls(job.seed_set, job.seed, job.n_orders, job.n_couriers,
                   job.window_width, job.matrix, job.point_source, (job,),
                   osrm_url)

    def describe(self) -> str:
        return (f"размер {self.n_orders}x{self.n_couriers}, "
                f"ширина {self.window_width}, seed {self.seed} "
                f"({self.seed_set}), матрица {self.matrix}, "
                f"точки {self.point_source}, прогонов {len(self.jobs)}")


@dataclass
class Config:
    sizes: list[tuple[int, int]]
    widths: list[str]
    seeds: list[tuple[str, int]]  # (имя набора или "custom", seed)
    time_limit_s: float
    ortools_repeats: int
    out: Path
    jobs: int = 1
    resume: bool = False
    matrix: str = MATRIX_HAVERSINE
    point_source: str = POINT_SOURCE_ROADS
    osrm_url: str = LOCAL_OSRM_URL
    osrm_concurrency: int = OSRM_CONCURRENCY_DEFAULT


def _p90(values: list[int]) -> int:
    """Выборка без нарушений — 0; иначе 90-й перцентиль ближайшим рангом."""
    if not values:
        return 0
    ordered = sorted(values)
    return ordered[ceil(0.9 * len(ordered)) - 1]


def _route_duration_s(route: Route) -> int:
    """От прибытия в офис (старт дня) до отъезда с последней остановки."""
    return int((route.stops[-1].departure_eta
                - route.stops[0].arrival_eta).total_seconds())


def run_metrics(solution: Solution, solve_time_ms: int) -> dict[str, int]:
    violations = [
        stop.window_violation_s
        for route in solution.routes
        for stop in route.stops
        if stop.window_violation_s > 0
    ]
    durations = [
        _route_duration_s(route)
        for route in solution.routes
        if any(stop.type == StopType.ORDER for stop in route.stops)
    ]
    unassigned = [a for a in solution.assignments if a.courier_id is None]
    return {
        "assigned_count": len(solution.assignments) - len(unassigned),
        "unassigned_count": len(unassigned),
        "unassigned_no_capacity": sum(
            1 for a in unassigned if a.reason_code == ReasonCode.NO_CAPACITY),
        "unassigned_window_infeasible": sum(
            1 for a in unassigned
            if a.reason_code == ReasonCode.WINDOW_INFEASIBLE),
        "total_distance_m": solution.metrics.total_distance_m,
        "violated_windows": len(violations),
        "total_violation_s": sum(violations),
        "max_violation_s": max(violations, default=0),
        "violation_p90_s": _p90(violations),
        "solve_time_ms": solve_time_ms,
        "total_route_duration_s": sum(durations),
        "routes_count": len(solution.routes),
        "couriers_used": len(durations),
        "load_imbalance_s": (max(durations) - min(durations)
                             if len(durations) >= 2 else 0),
    }


@dataclass(frozen=True)
class ProbePoint:
    """Точка для проверки живости OSRM: протокол просит только lat/lon."""

    lat: float
    lon: float


def osrm_client(url: str) -> OsrmClient:
    """Клиент OSRM для офлайн-прогона (адрес — из --osrm-url)."""
    return OsrmClient(url, timeout_s=OSRM_TABLE_TIMEOUT_S)


def probe_osrm(url: str) -> None:
    """Жив ли OSRM — две точки одним запросом, до того как сетка стартует.

    Бросает OsrmUnavailable; вызывающий код решает: бенчмарк выходит с
    объяснением, тест мини-прогона на этом же пропуске.
    """
    with osrm_client(url) as client:
        client.table([ProbePoint(55.0300, 82.9200), ProbePoint(55.0400, 82.9300)])


def build_matrix(problem: Problem, matrix_kind: str,
                 osrm_url: str) -> TravelTimeMatrix:
    """Матрица времени и расстояний так же, как в app/api/assign.py.

    haversine — прямая формула; osrm — app.osrm.matrix.build_osrm_matrix по
    точкам задачи (тот же путь, что `_matrix_for` в /assign): один экземпляр на
    сценарий уходит обоим алгоритмам, всем повторам ortools и
    validate_solution. Соединение с OSRM закрывается сразу после таблицы.
    """
    if matrix_kind == MATRIX_HAVERSINE:
        return HaversineMatrix(problem.config.speed_kmh)
    if matrix_kind != MATRIX_OSRM:
        raise SystemExit(f"неизвестная матрица: {matrix_kind!r}, "
                         f"допустимо {list(MATRICES)}")
    with osrm_client(osrm_url) as client:
        return build_osrm_matrix(problem, client)


def solve_and_measure(problem: Problem, matrix: TravelTimeMatrix,
                      job: Job) -> dict[str, Any]:
    """Один прогон на готовой задаче и матрице: решение, валидатор, метрики."""
    solver: GreedySolver | OrToolsSolver
    if job.algorithm == "greedy":
        solver = GreedySolver()
    else:
        solver = OrToolsSolver(time_limit_s=max(1, round(job.time_limit_s)))
    started = perf_counter()
    solution = solver.solve(problem, matrix)
    solve_ms = max(1, int((perf_counter() - started) * 1000))
    if isinstance(solver, OrToolsSolver) and solver.last_run_failed:
        raise BenchmarkError(f"OR-Tools не вернул решение: {job.describe()}")
    # Матрица та же, что у солвера: правила Java проверяются по тем же парам.
    errors = validate_solution(problem, solution, matrix)
    if errors:
        details = "; ".join(e.message for e in errors[:3])
        raise BenchmarkError(
            f"нарушения валидатора у {job.describe()}: {details}")
    return {**job.to_meta(), **run_metrics(solution, solve_ms)}


def run_group(group: ScenarioGroup) -> list[dict[str, Any]]:
    """Все прогоны сценария в одном процессе: задача и матрица — по разу.

    В родителя уезжают только строки CSV — метрики считаются здесь, решения
    через границу процесса не передаются. OsrmUnavailable отсюда уходит как
    есть: он пересылается в процесс родителя и останавливает бенчмарк с
    внятным текстом, а не как гибель процесса.
    """
    problem: Problem = generate_problem(
        group.seed, group.n_orders, group.n_couriers, PLAN_DATE,
        group.window_width, point_source=group.point_source,
    )
    matrix = build_matrix(problem, group.matrix, group.osrm_url)
    return [solve_and_measure(problem, matrix, job) for job in group.jobs]


def run_job(job: Job) -> dict[str, Any]:
    """Один прогон с нуля (ручная работа и тесты): общий код — в run_group."""
    return run_group(ScenarioGroup.from_job(job))[0]


def build_jobs(cfg: Config) -> list[Job]:
    """Список прогонов. Для (100,10) ortools идёт и с обычным лимитом,
    и с 20 с."""
    jobs: list[Job] = []
    for seed_set, seed in cfg.seeds:
        for width in cfg.widths:
            for orders, couriers in cfg.sizes:
                jobs.append(Job(seed_set, seed, orders, couriers, width,
                                "greedy", 0.0, 0,
                                cfg.matrix, cfg.point_source))
                for repeat in range(cfg.ortools_repeats):
                    jobs.append(Job(seed_set, seed, orders, couriers, width,
                                    "ortools", cfg.time_limit_s, repeat,
                                    cfg.matrix, cfg.point_source))
                    if (orders, couriers) == BIG_SIZE:
                        jobs.append(Job(seed_set, seed, orders, couriers,
                                        width, "ortools",
                                        BIG_TIME_LIMIT_S, repeat,
                                        cfg.matrix, cfg.point_source))
    return jobs


def group_jobs(cfg: Config, jobs: list[Job]) -> list[ScenarioGroup]:
    """Прогоны, сгруппированные по сценарию (порядок первого появления).

    Единица работы процесса — группа: задача и матрица строятся один раз на
    сценарий и уходят всем прогонам сценария.
    """
    order: list[tuple[Any, ...]] = []
    by_key: dict[tuple[Any, ...], list[Job]] = defaultdict(list)
    for job in jobs:
        key = job.scenario_key()
        if key not in by_key:
            order.append(key)
        by_key[key].append(job)
    groups: list[ScenarioGroup] = []
    for key in order:
        first = by_key[key][0]
        groups.append(ScenarioGroup(
            seed_set=first.seed_set, seed=first.seed,
            n_orders=first.n_orders, n_couriers=first.n_couriers,
            window_width=first.window_width, matrix=first.matrix,
            point_source=first.point_source, jobs=tuple(by_key[key]),
            osrm_url=cfg.osrm_url,
        ))
    return groups


def row_key(row: dict[str, Any]) -> tuple[int, int, str, str, str, int, str,
                                          int, float]:
    """Ключ строки runs.csv для возобновления: размер, ширина, матрица, точки,
    seed, алгоритм, повтор, лимит."""
    return (row["n_orders"], row["n_couriers"], row["window_width"],
            row["matrix"], row["point_source"], row["seed"],
            row["algorithm"], row["repeat"], row["time_limit_s"])


def read_rows(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with open(path, encoding="utf-8") as handle:
        reader = csv.DictReader(handle)
        # Старый CSV без новых колонок: продолжать нельзя — нужен пересчёт.
        missing = [f for f in CSV_FIELDS
                   if f not in (reader.fieldnames or [])]
        if missing:
            raise SystemExit(
                f"{path}: нет колонок {missing} — формат устарел, "
                f"пересчитай прогон без --resume")
        for raw in reader:
            row: dict[str, Any] = dict(raw)
            for field in _INT_FIELDS:
                row[field] = int(raw[field])
            row["time_limit_s"] = float(raw["time_limit_s"])
            rows.append(row)
    return rows


def effective_workers(cfg: Config) -> int:
    """Сколько процессов запускать.

    Один работник держит не более одной таблицы OSRM в полёте (блоки 500x500 у
    OsrmClient идут последовательно), поэтому при --matrix osrm процессы и есть
    одновременные запросы: их ограничиваем --osrm-concurrency, а не сами
    запросы. Для haversine ограничения не нужно — сети нет.
    """
    if cfg.matrix == MATRIX_OSRM:
        return min(cfg.jobs, cfg.osrm_concurrency)
    return cfg.jobs


def _fmt_eta(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} c"
    if seconds < 5400:
        return f"{seconds / 60:.0f} мин"
    return f"{seconds / 3600:.1f} ч"


def run_benchmark(cfg: Config,
                  log: Callable[[str], None] = print) -> list[dict[str, Any]]:
    """Прогон сетки с дозаписью runs.csv и прогрессом; в конце summary.md.

    При нарушениях валидатора или гибели процесса — остановка с указанием
    прогона; готовые строки при этом уже на диске.
    """
    if cfg.jobs < 1:
        raise SystemExit("--jobs должен быть >= 1")
    if cfg.osrm_concurrency < 1:
        raise SystemExit("--osrm-concurrency должен быть >= 1")
    if cfg.matrix not in MATRICES:
        raise SystemExit(f"--matrix должен быть одним из {list(MATRICES)}, "
                         f"получено {cfg.matrix!r}")
    if cfg.point_source not in POINT_SOURCES:
        raise SystemExit(f"--point-source должен быть одним из "
                         f"{list(POINT_SOURCES)}, получено "
                         f"{cfg.point_source!r}")
    cfg.out.mkdir(parents=True, exist_ok=True)
    csv_path = cfg.out / "runs.csv"
    jobs = build_jobs(cfg)

    # OSRM проверяем до сетки: падать через час прогонов из-за поднятого
    # контейнера — потерянного часа не вернуть.
    if cfg.matrix == MATRIX_OSRM:
        log(f"матрица osrm: проверяю {cfg.osrm_url}")
        try:
            probe_osrm(cfg.osrm_url)
        except OsrmUnavailable as exc:
            raise SystemExit(
                f"OSRM недоступен по {cfg.osrm_url}: {exc}; поднимите "
                f"docker compose --profile osrm up -d osrm или считайте "
                f"матрицу --matrix {MATRIX_HAVERSINE}") from None

    rows: list[dict[str, Any]] = []
    done_keys: set[Any] = set()
    if cfg.resume and csv_path.exists():
        rows = read_rows(csv_path)
        done_keys = {row_key(row) for row in rows}
    pending = [job for job in jobs if job.key() not in done_keys]
    base = len(jobs) - len(pending)
    workers = effective_workers(cfg)
    if workers < cfg.jobs:
        log(f"matrix={MATRIX_OSRM}: урезаю процессы {cfg.jobs} -> {workers} "
            f"(--osrm-concurrency), больше запросов к OSRM одновременно не "
            f"будет")
    groups = group_jobs(cfg, pending)
    log(f"прогонов всего: {len(jobs)}, уже готово: {base}, "
        f"к запуску: {len(pending)}, сценариев: {len(groups)}, "
        f"процессов: {workers}, матрица: {cfg.matrix}, "
        f"точки: {cfg.point_source}")
    if not cfg.resume and csv_path.exists():
        log(f"ВНИМАНИЕ: перезаписываю {csv_path} "
            f"(для продолжения запускайте с --resume)")

    append = cfg.resume and csv_path.exists()
    total, finished = len(jobs), base
    started_all = perf_counter()
    with open(csv_path, "a" if append else "w", newline="",
              encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        if not append:
            writer.writeheader()
            handle.flush()

        def record(row: dict[str, Any]) -> None:
            nonlocal finished
            writer.writerow(row)
            handle.flush()
            os.fsync(handle.fileno())  # строка на диске до следующего прогона
            rows.append(row)
            finished += 1
            message = (f"[{finished}/{total}] готово: {row['algorithm']} "
                       f"{row['n_orders']}x{row['n_couriers']} "
                       f"{row['window_width']} seed {row['seed']} "
                       f"({row['matrix']}/{row['point_source']})")
            done_now, left = finished - base, total - finished
            if done_now and left:
                eta = (perf_counter() - started_all) / done_now * left
                message += f", осталось ~{_fmt_eta(eta)}"
            log(message)

        def stop_if_osrm_down(exc: OsrmUnavailable) -> None:
            raise SystemExit(
                f"остановка: OSRM недоступен по {cfg.osrm_url} посреди "
                f"прогона: {exc}; готовые строки уже на диске — "
                f"продолжайте с --resume") from None

        if workers == 1:
            for group in groups:
                try:
                    group_rows = run_group(group)
                except BenchmarkError as exc:
                    raise SystemExit(f"остановка: {exc}") from None
                except OsrmUnavailable as exc:
                    stop_if_osrm_down(exc)
                for row in group_rows:
                    record(row)
        else:
            pool = ProcessPoolExecutor(max_workers=workers)
            try:
                futures = {pool.submit(run_group, group): group
                           for group in groups}
                for future in as_completed(futures):
                    try:
                        group_rows = future.result()
                    except BenchmarkError as exc:
                        raise SystemExit(f"остановка: {exc}") from None
                    except OsrmUnavailable as exc:
                        stop_if_osrm_down(exc)
                    except BrokenProcessPool as exc:
                        group = futures[future]
                        raise SystemExit(
                            f"остановка: процесс умер на сценарии: "
                            f"{group.describe()}") from None
                    for row in group_rows:
                        record(row)
            except BaseException:
                pool.shutdown(wait=False, cancel_futures=True)
                raise
            pool.shutdown()

    write_summary(rows, cfg.out / "summary.md")
    return rows


# ---------- сводка (строится из строк runs.csv) ----------

def _avg(values: list[float]) -> float:
    return statistics.fmean(values) if values else 0.0


def _group_stats(runs: list[dict[str, Any]]) -> dict[str, str]:
    per_assigned_min = [
        r["total_route_duration_s"] / r["assigned_count"] / 60
        for r in runs if r["assigned_count"] > 0
    ]
    avg_min = [
        r["total_violation_s"] / r["violated_windows"] / 60
        for r in runs if r["violated_windows"] > 0
    ]
    solve = [float(r["solve_time_ms"]) for r in runs]
    solve_cell = f"{_avg(solve):.0f}"
    if runs[0]["algorithm"] == "ortools" and len(runs) > 1:
        # Размах по прогонам (seed и повторам) внутри группы.
        solve_cell = f"{_avg(solve):.0f} ({min(solve):.0f}–{max(solve):.0f})"
    return {
        "assigned": f"{_avg([r['assigned_count'] for r in runs]):.1f}",
        "unassigned": f"{_avg([r['unassigned_count'] for r in runs]):.1f}",
        "unassigned_no_capacity":
            f"{_avg([r['unassigned_no_capacity'] for r in runs]):.1f}",
        "unassigned_window_infeasible":
            f"{_avg([r['unassigned_window_infeasible'] for r in runs]):.1f}",
        "distance_per_assigned_km": f"{_km_per_assigned(runs):.2f}",
        "violated_windows": f"{_avg([r['violated_windows'] for r in runs]):.1f}",
        "total_violation_s":
            f"{_avg([r['total_violation_s'] for r in runs]):.0f}",
        "violation_avg_min": f"{_avg(avg_min):.1f}",
        "violation_p90_s": f"{_avg([r['violation_p90_s'] for r in runs]):.0f}",
        "max_violation_s": str(max(r["max_violation_s"] for r in runs)),
        "couriers_used": f"{_avg([r['couriers_used'] for r in runs]):.1f}",
        "load_imbalance_s":
            f"{_avg([r['load_imbalance_s'] for r in runs]):.0f}",
        "route_duration_per_assigned_min": f"{_avg(per_assigned_min):.1f}",
        "solve_time_ms": solve_cell,
    }


def _table(headers: list[str], rows: list[list[str]]) -> list[str]:
    lines = ["| " + " | ".join(headers) + " |",
             "|" + "|".join(["---"] * len(headers)) + "|"]
    lines.extend("| " + " | ".join(row) + " |" for row in rows)
    return lines


def _scenario_key(row: dict[str, Any]) -> tuple[Any, ...]:
    """Сценарий для парных сравнений: матрица и точки — часть ключа, иначе
    пары greedy/ortools сложились бы из прогонов разных режимов."""
    return (row["seed_set"], row["seed"], row["n_orders"], row["n_couriers"],
            row["window_width"], row["matrix"], row["point_source"])


def _km_per_assigned(runs: list[dict[str, Any]]) -> float:
    """Среднее расстояние на одну назначенную заявку, км."""
    return _avg([
        r["total_distance_m"] / r["assigned_count"] / 1000
        for r in runs if r["assigned_count"] > 0
    ])


def _matrix_effect_lines(rows: list[dict[str, Any]]) -> list[str]:
    """Блок «Влияние матрицы»: haversine против osrm на тех же сценариях.

    Группа сравнения — (seed_set, размер, ширина, точки, алгоритм, лимит):
    матрица в ней единственное, что различается. Нужны прогоны обоих режимов;
    если второй не запускали, группа в сводку не попадает. Δ = osrm − haversine,
    то есть что добавляет учёта дорог.
    """
    lines = ["", "## Влияние матрицы", "",
             "Один и тот же сценарий (seed_set, размер, ширина, point_source) и "
             "алгоритм на двух матрицах; средние по группе прогонов. Сравнение "
             "появляется, только если запускали и `--matrix haversine`, и "
             "`--matrix osrm`. Δ = osrm − haversine.", ""]
    by_group: dict[tuple[Any, ...], dict[str, list[dict[str, Any]]]] = (
        defaultdict(lambda: defaultdict(list)))
    for row in rows:
        key = (row["seed_set"], row["n_orders"], row["n_couriers"],
               row["window_width"], row["point_source"], row["algorithm"],
               row["time_limit_s"])
        by_group[key][row["matrix"]].append(row)
    pair_rows: list[list[str]] = []
    for key, by_matrix in sorted(by_group.items()):
        seed_set, n_orders, n_couriers, width, points, algorithm, limit = key
        haversine = by_matrix.get(MATRIX_HAVERSINE)
        osrm = by_matrix.get(MATRIX_OSRM)
        if not haversine or not osrm:
            continue
        cells = [seed_set, f"{n_orders}x{n_couriers}", width, points,
                 algorithm, f"{limit:g}", str(len(haversine)), str(len(osrm))]
        for value in (
            lambda runs: _avg([r["assigned_count"] for r in runs]),
            _km_per_assigned,
            lambda runs: _avg([r["violated_windows"] for r in runs]),
            lambda runs: _avg([r["total_violation_s"] for r in runs]),
        ):
            h_value = value(haversine)
            o_value = value(osrm)
            cells.extend([f"{h_value:.2f}", f"{o_value:.2f}",
                          f"{o_value - h_value:+.2f}"])
        pair_rows.append(cells)
    if not pair_rows:
        lines.append("Нет пар: нужны прогоны обеих матриц на одних "
                     "сценариях — запустите бенчмарк и с --matrix haversine, "
                     "и с --matrix osrm (в один runs.csv, через --resume).")
        return lines
    lines.extend(_table(
        ["seed_set", "размер", "ширина", "point_source", "алгоритм",
         "time_limit_s", "прогонов haversine", "прогонов osrm",
         "assigned haversine", "assigned osrm", "assigned Δ",
         "distance_per_assigned_km haversine", "distance_per_assigned_km osrm",
         "distance_per_assigned_km Δ", "violated_windows haversine",
         "violated_windows osrm", "violated_windows Δ",
         "total_violation_s haversine", "total_violation_s osrm",
         "total_violation_s Δ"],
        pair_rows))
    return lines


def summary_lines(rows: list[dict[str, Any]]) -> list[str]:
    lines = ["# Сводка бенчмарка", ""]
    lines.append(f"Строк прогонов: {len(rows)}. Средние по группе "
                 "(размер, ширина, матрица, точки, алгоритм, лимит); для ortools "
                 "solve_time_ms — среднее и мин–макс по прогонам группы "
                 "(несколько seed и повторов). time_limit_s = 0 у greedy "
                 "(лимита нет).")
    lines.append("")
    lines.append("## Средние по группам")
    lines.append("")
    headers = ["seed_set", "размер", "ширина", "matrix", "point_source",
               "алгоритм", "time_limit_s",
               "assigned", "unassigned", "unassigned_no_capacity",
               "unassigned_window_infeasible", "distance_per_assigned_km",
               "violated_windows", "total_violation_s", "violation_avg_min",
               "violation_p90_s", "max_violation_s", "couriers_used",
               "load_imbalance_s", "route_duration_per_assigned_min",
               "solve_time_ms"]
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[(row["seed_set"], row["n_orders"], row["n_couriers"],
                row["window_width"], row["matrix"], row["point_source"],
                row["algorithm"], row["time_limit_s"])].append(row)
    group_rows = []
    for key, runs in sorted(groups.items()):
        (seed_set, n_orders, n_couriers, width, matrix, points, algorithm,
         limit) = key
        stats = _group_stats(runs)
        group_rows.append(
            [seed_set, f"{n_orders}x{n_couriers}", width, matrix, points,
             algorithm, f"{limit:g}"] + [stats[h] for h in headers[7:]])
    lines.extend(_table(headers, group_rows))
    lines.extend(_matrix_effect_lines(rows))

    # Greedy один на сценарий, ortools — список прогонов на (сценарий, лимит).
    greedies: dict[tuple[Any, ...], dict[str, Any]] = {}
    ortools_groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        if row["algorithm"] == "greedy":
            greedies[_scenario_key(row)] = row
        else:
            ortools_groups[_scenario_key(row)
                           + (row["time_limit_s"],)].append(row)

    # Пара greedy/ortools по каждому сценарию: результат 0 — ничья,
    # 1 — greedy, 2 — ortools; критерии идут по порядку.
    criteria = ("unassigned_count", "total_violation_s", "total_distance_m")

    def _duel(greedy: dict[str, Any],
              ortools_runs: list[dict[str, Any]]) -> int:
        for field in criteria:
            g_value = float(greedy[field])
            o_value = _avg([float(r[field]) for r in ortools_runs])
            if g_value < o_value:
                return 1
            if o_value < g_value:
                return 2
        return 0

    lines.extend(["", "## Победы по сценариям", "",
                  "В каждом сценарии greedy и ortools (среднее по повторам) "
                  "сравниваются по порядку: меньше неназначенных, затем "
                  "total_violation_s, затем total_distance_m. Сценарии разных "
                  "матриц и разных наборов точек не смешиваются.", ""])
    tallies: dict[tuple[Any, ...], list[int]] = defaultdict(lambda: [0, 0, 0])
    for key, ortools_runs in ortools_groups.items():
        scenario_key, limit = key[:-1], key[-1]
        greedy = greedies.get(scenario_key)
        if greedy is None:
            continue
        seed_set, _seed, n_orders, n_couriers, width, matrix, points = (
            scenario_key)
        tallies[(seed_set, f"{n_orders}x{n_couriers}", width, matrix, points,
                 limit)][_duel(greedy, ortools_runs)] += 1
    if tallies:
        lines.extend(_table(
            ["seed_set", "размер", "ширина", "matrix", "point_source",
             "time_limit_s", "побед greedy", "ничьих", "побед ortools"],
            [[seed_set, size, width, matrix, points, f"{limit:g}",
              str(counts[1]), str(counts[0]), str(counts[2])]
             for (seed_set, size, width, matrix, points, limit), counts
             in sorted(tallies.items())]))
    else:
        lines.append("Нет пар для сравнения.")

    lines.extend(["", "## Честное сравнение расстояния", "",
                  "Только сценарии, где оба алгоритма назначили одинаковое "
                  "число заявок (у всех повторов ortools тоже). Расстояние "
                  "на одну назначенную заявку, км; разница = ortools − greedy.",
                  ""])
    fair: dict[tuple[Any, ...], list[tuple[float, float]]] = defaultdict(list)
    for key, ortools_runs in ortools_groups.items():
        scenario_key, limit = key[:-1], key[-1]
        greedy = greedies.get(scenario_key)
        if greedy is None:
            continue
        n_assigned = greedy["assigned_count"]
        if n_assigned == 0:
            continue
        if any(r["assigned_count"] != n_assigned for r in ortools_runs):
            continue
        km_greedy = greedy["total_distance_m"] / n_assigned / 1000
        km_ortools = _avg([
            r["total_distance_m"] / r["assigned_count"] / 1000
            for r in ortools_runs
        ])
        seed_set, _seed, n_orders, n_couriers, width, matrix, points = (
            scenario_key)
        fair[(seed_set, f"{n_orders}x{n_couriers}", width, matrix, points,
              limit)].append((km_greedy, km_ortools))
    fair_rows = []
    for (seed_set, size, width, matrix, points, limit), pairs in sorted(
            fair.items()):
        # km_*_value выше по функции — float на один сценарий, здесь — списки
        # по группе сценариев, поэтому имена разные.
        km_g = [k for k, _ in pairs]
        km_o = [k for _, k in pairs]
        fair_rows.append([
            seed_set, size, width, matrix, points, f"{limit:g}",
            str(len(pairs)),
            f"{_avg(km_g):.2f}", f"{_avg(km_o):.2f}",
            f"{_avg(km_o) - _avg(km_g):+.2f}",
        ])
    if fair_rows:
        lines.extend(_table(
            ["seed_set", "размер", "ширина", "matrix", "point_source",
             "time_limit_s", "сценариев",
             "greedy км/заявку", "ortools км/заявку", "ortools − greedy"],
            fair_rows))
    else:
        lines.append("Нет сопоставимых сценариев.")

    lines.extend(["", "## Худшие сценарии", "",
                  "Топ-5 по суммарному нарушению окон (total_violation_s); "
                  "у ortools — худший повтор сценария. Матрица и набор точек — "
                  "часть сценария.", ""])
    for algorithm in ("greedy", "ortools"):
        worst: dict[tuple[Any, ...], int] = {}
        for row in rows:
            if row["algorithm"] != algorithm:
                continue
            key = _scenario_key(row)
            worst[key] = max(worst.get(key, 0), row["total_violation_s"])
        top = sorted(worst.items(), key=lambda item: -item[1])[:5]
        lines.append(f"### {algorithm}")
        lines.append("")
        lines.extend(_table(
            ["seed_set", "размер", "ширина", "matrix", "point_source", "seed",
             "total_violation_s"],
            [[seed_set, f"{n_orders}x{n_couriers}", width, matrix, points,
              str(seed), str(value)]
             for (seed_set, seed, n_orders, n_couriers, width, matrix, points),
              value in top]))
    return lines


def write_summary(rows: list[dict[str, Any]], path: Path) -> None:
    path.write_text("\n".join(summary_lines(rows)) + "\n", encoding="utf-8")


def summary_only(out_dir: Path, log: Callable[[str], None] = print) -> None:
    """Сводка из готового runs.csv без прогона."""
    csv_path = out_dir / "runs.csv"
    if not csv_path.exists():
        raise SystemExit(f"{csv_path} не найден — пересобирать нечего")
    rows = read_rows(csv_path)
    write_summary(rows, out_dir / "summary.md")
    log(f"записано: {out_dir / 'summary.md'} из {len(rows)} строк")


# ---------- CLI ----------

def parse_sizes(text: str) -> list[tuple[int, int]]:
    sizes = []
    for part in text.split(","):
        orders, couriers = part.strip().replace(":", "x").split("x")
        sizes.append((int(orders), int(couriers)))
    return sizes


def parse_seeds(text: str) -> list[tuple[str, int]]:
    """Токены: tuning, eval, число, диапазон a-b. Один seed один раз (первое
    вхождение); явно названные наборы сохраняют имя, остальные — "custom"."""
    pairs: list[tuple[str, int]] = []
    for part in text.split(","):
        token = part.strip()
        if token in SEED_SETS:
            pairs.extend((token, seed) for seed in SEED_SETS[token])
        elif "-" in token:
            low, high = (int(x) for x in token.split("-", 1))
            pairs.extend(("custom", seed) for seed in range(low, high + 1))
        else:
            pairs.append(("custom", int(token)))
    seen: set[int] = set()
    unique: list[tuple[str, int]] = []
    for label, seed in pairs:
        if seed not in seen:
            seen.add(seed)
            unique.append((label, seed))
    return unique


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m benchmarks.run",
        description="Бенчмарк greedy и ortools; runs.csv и summary.md в --out.")
    parser.add_argument("--sizes", type=str, default=None,
                        help="пары n_orders x n_couriers, например 10x3,30x5")
    parser.add_argument("--widths", type=str, default=None,
                        help="подмножество tight,medium,loose")
    parser.add_argument("--seeds", type=str, default=None,
                        help="tuning, eval, число или диапазон a-b")
    parser.add_argument("--time-limit", type=float, default=5.0,
                        help="лимит OR-Tools, секунд")
    parser.add_argument("--ortools-repeats", type=int, default=3,
                        help="повторов ortools на сценарий (GLS недетерминирован)")
    parser.add_argument("--jobs", type=int, default=1,
                        help="процессов параллельно (по умолчанию 1)")
    parser.add_argument("--matrix", type=str, default=MATRIX_HAVERSINE,
                        choices=list(MATRICES),
                        help="чем считать время и расстояния (по умолчанию "
                             f"{MATRIX_HAVERSINE})")
    parser.add_argument("--osrm-url", type=str, default=None,
                        help=f"адрес OSRM для --matrix {MATRIX_OSRM} "
                             f"(по умолчанию {OSRM_URL_ENV} или "
                             f"{LOCAL_OSRM_URL})")
    parser.add_argument("--osrm-concurrency", type=int,
                        default=OSRM_CONCURRENCY_DEFAULT,
                        help=f"сколько процессов строят таблицы {MATRIX_OSRM} "
                             f"(потолок одновременных запросов к OSRM; по "
                             f"умолчанию {OSRM_CONCURRENCY_DEFAULT})")
    parser.add_argument("--point-source", type=str,
                        default=POINT_SOURCE_ROADS,
                        choices=list(POINT_SOURCES),
                        help="точки заявок и офисов: roads — на дорогах, "
                             "random — случайные координаты")
    parser.add_argument("--resume", action="store_true",
                        help="пропустить прогоны, уже есть в runs.csv")
    parser.add_argument("--summary-only", action="store_true",
                        help="пересобрать summary.md из runs.csv без прогона")
    parser.add_argument("--out", type=Path, default=Path("benchmarks/results"))
    parser.add_argument("--quick", action="store_true",
                        help="размер 10x3, 2 seed, все ширины, лимит 1 с, 1 повтор")
    return parser.parse_args(argv)


def matrix_kwargs(args: argparse.Namespace) -> dict[str, Any]:
    """Матрица, точки и адрес OSRM — одинаковы для --quick и полной сетки.

    Адрес: явный --osrm-url важнее окружения (в compose сервис ходит в
    http://osrm:5000, а бенчмарк с хоста — в localhost:5000).
    """
    return {
        "matrix": args.matrix,
        "point_source": args.point_source,
        "osrm_url": (args.osrm_url or os.environ.get(OSRM_URL_ENV)
                     or LOCAL_OSRM_URL),
        "osrm_concurrency": args.osrm_concurrency,
    }


def config_from_args(args: argparse.Namespace) -> Config:
    if args.osrm_concurrency < 1:
        raise SystemExit("--osrm-concurrency должен быть >= 1")
    if args.quick:
        return Config(
            sizes=[(10, 3)], widths=list(WIDTHS),
            seeds=[("tuning", 1), ("tuning", 2)],
            time_limit_s=1.0, ortools_repeats=1, out=args.out,
            jobs=args.jobs, resume=args.resume,
            **matrix_kwargs(args),
        )
    widths = ([w.strip() for w in args.widths.split(",")]
              if args.widths else list(WIDTHS))
    bad = [w for w in widths if w not in WIDTHS]
    if bad:
        raise SystemExit(f"неизвестная ширина окон: {bad}, "
                         f"допустимо: {list(WIDTHS)}")
    if args.ortools_repeats < 1:
        raise SystemExit("--ortools-repeats должен быть >= 1")
    if args.jobs < 1:
        raise SystemExit("--jobs должен быть >= 1")
    return Config(
        sizes=(parse_sizes(args.sizes) if args.sizes
               else list(DEFAULT_SIZES)),
        widths=widths,
        seeds=(parse_seeds(args.seeds) if args.seeds
               else [(label, seed) for label in ("tuning", "eval")
                     for seed in SEED_SETS[label]]),
        time_limit_s=args.time_limit,
        ortools_repeats=args.ortools_repeats,
        out=args.out,
        jobs=args.jobs,
        resume=args.resume,
        **matrix_kwargs(args),
    )


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    if args.summary_only:
        summary_only(args.out)
        return
    cfg = config_from_args(args)
    rows = run_benchmark(cfg)
    print(f"записано: {cfg.out / 'runs.csv'} ({len(rows)} строк)")
    print(f"записано: {cfg.out / 'summary.md'}")


if __name__ == "__main__":
    main()

"""Бенчмарк greedy и ortools на сетке случайных сценариев генератора.

Запуск: python -m benchmarks.run
    [--sizes 10x3,30x5,...] [--widths tight,medium,loose]
    [--seeds tuning,eval | число | диапазон a-b]
    [--time-limit 5] [--ortools-repeats 3] [--jobs N] [--resume]
    [--summary-only] [--out benchmarks/results] [--quick]

Задача одного процесса — один прогон (сценарий, алгоритм, повтор); из процесса
в родителя возвращается только строка метрик, решения через границу процесса не
ходят. Каждое решение обязательно проходит validate_solution в процессе
работника; нарушения и падение процесса останавливают бенчмарк с указанием
конкретного прогона. Каждая готовая строка сразу пишется на диск, --resume
пропускает уже посчитанные прогоны, --summary-only пересобирает summary.md из
готового runs.csv. Выводов, кто лучше, нет — только цифры. Повторы ortools
нужны из-за недетерминированного GLS.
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
from app.core.time_matrix import HaversineMatrix
from app.core.validator import validate_solution
from app.generator.scenario import generate_problem

PLAN_DATE = date(2026, 11, 9)
SEED_SETS: dict[str, list[int]] = {
    "tuning": list(range(1, 11)),
    "eval": list(range(101, 131)),
}
WIDTHS = ("tight", "medium", "loose")
DEFAULT_SIZES = [(10, 3), (30, 5), (60, 8), (100, 10)]
BIG_SIZE = (100, 10)
BIG_TIME_LIMIT_S = 20.0

META_FIELDS = [
    "seed_set", "seed", "n_orders", "n_couriers", "window_width",
    "algorithm", "time_limit_s", "repeat",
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
    """Один прогон: (сценарий, алгоритм, повтор)."""

    seed_set: str
    seed: int
    n_orders: int
    n_couriers: int
    window_width: str
    algorithm: str
    time_limit_s: float
    repeat: int

    def key(self) -> tuple[int, int, str, int, str, int, float]:
        return (self.n_orders, self.n_couriers, self.window_width, self.seed,
                self.algorithm, self.repeat, self.time_limit_s)

    def describe(self) -> str:
        return (f"размер {self.n_orders}x{self.n_couriers}, "
                f"ширина {self.window_width}, seed {self.seed} "
                f"({self.seed_set}), {self.algorithm}, повтор {self.repeat}, "
                f"лимит {self.time_limit_s:g} c")

    def to_meta(self) -> dict[str, Any]:
        return {
            "seed_set": self.seed_set, "seed": self.seed,
            "n_orders": self.n_orders, "n_couriers": self.n_couriers,
            "window_width": self.window_width, "algorithm": self.algorithm,
            "time_limit_s": self.time_limit_s, "repeat": self.repeat,
        }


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


def run_job(job: Job) -> dict[str, Any]:
    """Прогон в процессе работника: задача, решение, валидатор, метрики.

    В родителя уезжает только строка CSV — метрики считаются здесь,
    решения через границу процесса не передаются.
    """
    problem: Problem = generate_problem(
        job.seed, job.n_orders, job.n_couriers, PLAN_DATE, job.window_width
    )
    matrix = HaversineMatrix(problem.config.speed_kmh)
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
    errors = validate_solution(problem, solution, matrix)
    if errors:
        details = "; ".join(e.message for e in errors[:3])
        raise BenchmarkError(
            f"нарушения валидатора у {job.describe()}: {details}")
    return {**job.to_meta(), **run_metrics(solution, solve_ms)}


def build_jobs(cfg: Config) -> list[Job]:
    """Список прогонов. Для (100,10) ortools идёт и с обычным лимитом,
    и с 20 с."""
    jobs: list[Job] = []
    for seed_set, seed in cfg.seeds:
        for width in cfg.widths:
            for orders, couriers in cfg.sizes:
                jobs.append(Job(seed_set, seed, orders, couriers, width,
                                "greedy", 0.0, 0))
                for repeat in range(cfg.ortools_repeats):
                    jobs.append(Job(seed_set, seed, orders, couriers, width,
                                    "ortools", cfg.time_limit_s, repeat))
                    if (orders, couriers) == BIG_SIZE:
                        jobs.append(Job(seed_set, seed, orders, couriers,
                                        width, "ortools",
                                        BIG_TIME_LIMIT_S, repeat))
    return jobs


def row_key(row: dict[str, Any]) -> tuple[int, int, str, int, str, int, float]:
    """Ключ строки runs.csv для возобновления: размер, ширина, seed,
    алгоритм, повтор, лимит."""
    return (row["n_orders"], row["n_couriers"], row["window_width"],
            row["seed"], row["algorithm"], row["repeat"],
            row["time_limit_s"])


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
    cfg.out.mkdir(parents=True, exist_ok=True)
    csv_path = cfg.out / "runs.csv"
    jobs = build_jobs(cfg)

    rows: list[dict[str, Any]] = []
    done_keys: set[Any] = set()
    if cfg.resume and csv_path.exists():
        rows = read_rows(csv_path)
        done_keys = {row_key(row) for row in rows}
    pending = [job for job in jobs if job.key() not in done_keys]
    base = len(jobs) - len(pending)
    log(f"прогонов всего: {len(jobs)}, уже готово: {base}, "
        f"к запуску: {len(pending)}, процессов: {cfg.jobs}")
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
                       f"{row['window_width']} seed {row['seed']}")
            done_now, left = finished - base, total - finished
            if done_now and left:
                eta = (perf_counter() - started_all) / done_now * left
                message += f", осталось ~{_fmt_eta(eta)}"
            log(message)

        if cfg.jobs == 1:
            for job in pending:
                try:
                    row = run_job(job)
                except BenchmarkError as exc:
                    raise SystemExit(f"остановка: {exc}") from None
                record(row)
        else:
            pool = ProcessPoolExecutor(max_workers=cfg.jobs)
            try:
                futures = {pool.submit(run_job, job): job for job in pending}
                for future in as_completed(futures):
                    try:
                        row = future.result()
                    except BenchmarkError as exc:
                        raise SystemExit(f"остановка: {exc}") from None
                    except BrokenProcessPool as exc:
                        job = futures[future]
                        raise SystemExit(
                            f"остановка: процесс умер на прогоне: "
                            f"{job.describe()}") from None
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
    per_order_km = [
        r["total_distance_m"] / r["assigned_count"] / 1000
        for r in runs if r["assigned_count"] > 0
    ]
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
        "distance_per_assigned_km": f"{_avg(per_order_km):.2f}",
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
    return (row["seed_set"], row["seed"], row["n_orders"], row["n_couriers"],
            row["window_width"])


def summary_lines(rows: list[dict[str, Any]]) -> list[str]:
    lines = ["# Сводка бенчмарка", ""]
    lines.append(f"Строк прогонов: {len(rows)}. Средние по группе "
                 "(размер, ширина, алгоритм, лимит); для ortools solve_time_ms — "
                 "среднее и мин–макс по прогонам группы (несколько seed и "
                 "повторов). time_limit_s = 0 у greedy (лимита нет).")
    lines.append("")
    lines.append("## Средние по группам")
    lines.append("")
    headers = ["seed_set", "размер", "ширина", "алгоритм", "time_limit_s",
               "assigned", "unassigned", "unassigned_no_capacity",
               "unassigned_window_infeasible", "distance_per_assigned_km",
               "violated_windows", "total_violation_s", "violation_avg_min",
               "violation_p90_s", "max_violation_s", "couriers_used",
               "load_imbalance_s", "route_duration_per_assigned_min",
               "solve_time_ms"]
    groups: dict[tuple[Any, ...], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[(row["seed_set"], row["n_orders"], row["n_couriers"],
                row["window_width"], row["algorithm"],
                row["time_limit_s"])].append(row)
    group_rows = []
    for key, runs in sorted(groups.items()):
        seed_set, n_orders, n_couriers, width, algorithm, limit = key
        stats = _group_stats(runs)
        group_rows.append(
            [seed_set, f"{n_orders}x{n_couriers}", width, algorithm, f"{limit:g}"]
            + [stats[h] for h in headers[5:]])
    lines.extend(_table(headers, group_rows))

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
                  "total_violation_s, затем total_distance_m.", ""])
    tallies: dict[tuple[Any, ...], list[int]] = defaultdict(lambda: [0, 0, 0])
    for key, ortools_runs in ortools_groups.items():
        scenario_key, limit = key[:-1], key[-1]
        greedy = greedies.get(scenario_key)
        if greedy is None:
            continue
        seed_set, _seed, n_orders, n_couriers, width = scenario_key
        tallies[(seed_set, f"{n_orders}x{n_couriers}", width, limit)][
            _duel(greedy, ortools_runs)] += 1
    if tallies:
        lines.extend(_table(
            ["seed_set", "размер", "ширина", "time_limit_s",
             "побед greedy", "ничьих", "побед ortools"],
            [[seed_set, size, width, f"{limit:g}",
              str(counts[1]), str(counts[0]), str(counts[2])]
             for (seed_set, size, width, limit), counts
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
        seed_set, _seed, n_orders, n_couriers, width = scenario_key
        fair[(seed_set, f"{n_orders}x{n_couriers}", width, limit)].append(
            (km_greedy, km_ortools))
    fair_rows = []
    for (seed_set, size, width, limit), pairs in sorted(fair.items()):
        km_greedy = [k for k, _ in pairs]
        km_ortools = [k for _, k in pairs]
        fair_rows.append([
            seed_set, size, width, f"{limit:g}", str(len(pairs)),
            f"{_avg(km_greedy):.2f}", f"{_avg(km_ortools):.2f}",
            f"{_avg(km_ortools) - _avg(km_greedy):+.2f}",
        ])
    if fair_rows:
        lines.extend(_table(
            ["seed_set", "размер", "ширина", "time_limit_s", "сценариев",
             "greedy км/заявку", "ortools км/заявку", "ortools − greedy"],
            fair_rows))
    else:
        lines.append("Нет сопоставимых сценариев.")

    lines.extend(["", "## Худшие сценарии", "",
                  "Топ-5 по суммарному нарушению окон (total_violation_s); "
                  "у ortools — худший повтор сценария.", ""])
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
            ["seed_set", "размер", "ширина", "seed", "total_violation_s"],
            [[seed_set, f"{n_orders}x{n_couriers}", width, str(seed), str(value)]
             for (seed_set, seed, n_orders, n_couriers, width), value in top]))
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
    parser.add_argument("--resume", action="store_true",
                        help="пропустить прогоны, уже есть в runs.csv")
    parser.add_argument("--summary-only", action="store_true",
                        help="пересобрать summary.md из runs.csv без прогона")
    parser.add_argument("--out", type=Path, default=Path("benchmarks/results"))
    parser.add_argument("--quick", action="store_true",
                        help="размер 10x3, 2 seed, все ширины, лимит 1 с, 1 повтор")
    return parser.parse_args(argv)


def config_from_args(args: argparse.Namespace) -> Config:
    if args.quick:
        return Config(
            sizes=[(10, 3)], widths=list(WIDTHS),
            seeds=[("tuning", 1), ("tuning", 2)],
            time_limit_s=1.0, ortools_repeats=1, out=args.out,
            jobs=args.jobs, resume=args.resume,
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

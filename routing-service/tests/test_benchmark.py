"""Мини-прогон бенчмарка: --jobs 2, CSV по строке на алгоритм, метрики
согласованы с ядром, --resume не дублирует, --summary-only даёт ту же сводку,
matrix/point_source — колонки и ключи группировки; графики — четыре PNG
только по eval. Прогон на --matrix osrm пропускается, если OSRM не отвечает."""
from __future__ import annotations

import csv
import os
from pathlib import Path

import pytest

from app.core.greedy import GreedySolver
from app.core.time_matrix import HaversineMatrix
from app.core.validator import validate_solution
from app.generator.scenario import POINT_SOURCE_ROADS, generate_problem
from app.osrm.client import OSRM_URL_ENV, OsrmUnavailable
from app.osrm.matrix import MATRIX_HAVERSINE, MATRIX_OSRM
from benchmarks.plot import PLOT_FILENAMES, plot_benchmark, select_eval_rows
from benchmarks.run import (
    CSV_FIELDS, LOCAL_OSRM_URL, Config, Job, PLAN_DATE, build_jobs,
    effective_workers, group_jobs, probe_osrm, read_rows, run_benchmark,
    run_job, summary_only,
)


@pytest.fixture(scope="module")
def osrm_url() -> str:
    """Адрес живого OSRM или пропуск: без контейнера прогон на osrm не
    выполняется, но и не валит обычный pytest -q."""
    url = os.environ.get(OSRM_URL_ENV, LOCAL_OSRM_URL)
    try:
        probe_osrm(url)
    except OsrmUnavailable as exc:
        pytest.skip(f"OSRM недоступен по {url}: {exc}")
    return url


def make_cfg(out: Path, jobs: int = 2, resume: bool = False,
             matrix: str = MATRIX_HAVERSINE,
             point_source: str = POINT_SOURCE_ROADS) -> Config:
    return Config(
        sizes=[(10, 3)], widths=["medium"], seeds=[("tuning", 1)],
        time_limit_s=1.0, ortools_repeats=1, out=out,
        jobs=jobs, resume=resume, matrix=matrix, point_source=point_source,
    )


def test_mini_benchmark_jobs_resume_summary(tmp_path: Path) -> None:
    run_benchmark(make_cfg(tmp_path, jobs=2), log=lambda message: None)
    rows = read_rows(tmp_path / "runs.csv")
    assert len(rows) == 2  # по одному прогону на алгоритм
    assert {r["algorithm"] for r in rows} == {"greedy", "ortools"}
    assert set(rows[0]) == set(CSV_FIELDS)
    for row in rows:
        assert row["assigned_count"] + row["unassigned_count"] == 10
        assert row["solve_time_ms"] >= 1
        # Новые колонки: прогон помнит, чем считалась матрица и откуда точки.
        assert row["matrix"] == MATRIX_HAVERSINE
        assert row["point_source"] == POINT_SOURCE_ROADS
        # Новые колонки: целые, не больше числа неназначенных.
        for field in ("unassigned_no_capacity",
                      "unassigned_window_infeasible"):
            assert isinstance(row[field], int)
            assert 0 <= row[field] <= row["unassigned_count"]

    summary_first = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "## Средние по группам" in summary_first
    assert "| matrix | point_source |" in summary_first  # новые колонки сводки
    assert "## Влияние матрицы" in summary_first
    # Один режим матрицы — сравнения нет, но блок объясняет, что запускать.
    assert "нужны прогоны обеих матриц" in summary_first
    assert "## Победы по сценариям" in summary_first
    assert "## Честное сравнение расстояния" in summary_first
    assert "## Худшие сценарии" in summary_first
    assert "route_duration_per_assigned_min" in summary_first
    assert "побед greedy" in summary_first  # шапка таблицы побед

    # --resume: все прогоны уже посчитаны, дубликатов нет.
    run_benchmark(make_cfg(tmp_path, jobs=2, resume=True),
                  log=lambda message: None)
    assert len(read_rows(tmp_path / "runs.csv")) == 2

    # --summary-only: сводка из CSV совпадает с построенной после прогона.
    (tmp_path / "summary.md").unlink()
    summary_only(tmp_path, log=lambda message: None)
    assert (tmp_path / "summary.md").read_text(encoding="utf-8") == (
        summary_first
    )


def test_run_job_metrics_match_core() -> None:
    job = Job(
        seed_set="tuning", seed=1, n_orders=10, n_couriers=3,
        window_width="medium", algorithm="greedy", time_limit_s=0.0,
        repeat=0,
    )
    row = run_job(job)  # валидатор выполняется внутри run_job
    assert set(row) == set(CSV_FIELDS)

    # Greedy детерминирован: метрики прогона совпадают с прямым пересчётом.
    problem = generate_problem(1, 10, 3, PLAN_DATE, "medium")
    matrix = HaversineMatrix(problem.config.speed_kmh)
    solution = GreedySolver().solve(problem, matrix)
    assert validate_solution(problem, solution, matrix) == []
    assert row["total_distance_m"] == solution.metrics.total_distance_m
    assert row["violated_windows"] == solution.metrics.violated_windows
    assert row["unassigned_count"] == solution.metrics.unassigned_count


def test_old_csv_without_new_columns_requires_recount(
    tmp_path: Path,
) -> None:
    # Старый runs.csv — шапка бенчмарка до matrix/point_source: продолжить
    # нельзя, прогоны разных режимов нельзя отличить (ни в --resume, ни в
    # сводке), поэтому просим пересчитать.
    old_fields = [f for f in CSV_FIELDS if f not in ("matrix", "point_source")]
    assert len(old_fields) == len(CSV_FIELDS) - 2
    with open(tmp_path / "runs.csv", "w", newline="",
              encoding="utf-8") as handle:
        csv.DictWriter(handle, fieldnames=old_fields).writeheader()
    with pytest.raises(SystemExit) as excinfo:
        read_rows(tmp_path / "runs.csv")
    message = str(excinfo.value)
    assert "matrix" in message and "point_source" in message
    assert "пересчитай" in message


def test_group_jobs_one_matrix_build_per_scenario() -> None:
    """Единица процесса — сценарий: все прогоны сценария в одной группе,
    значит задача и матрица строятся для них один раз."""
    cfg = make_cfg(Path("unused"), jobs=1)
    cfg.ortools_repeats = 3
    jobs = build_jobs(cfg)
    assert len(jobs) == 4  # greedy + 3 повтора ortools
    groups = group_jobs(cfg, jobs)
    assert len(groups) == 1
    group = groups[0]
    assert isinstance(group.jobs, tuple) and len(group.jobs) == len(jobs)
    assert {job.scenario_key() for job in group.jobs} == {
        jobs[0].scenario_key()}
    assert group.osrm_url == cfg.osrm_url
    # Другая матрица или другие точки — уже другой сценарий.
    other = [
        Job(cfg.seeds[0][0], cfg.seeds[0][1], 10, 3, "medium", "greedy", 0.0,
            0, MATRIX_OSRM, POINT_SOURCE_ROADS),
        Job(cfg.seeds[0][0], cfg.seeds[0][1], 10, 3, "medium", "greedy", 0.0,
            0, MATRIX_HAVERSINE, "random"),
    ]
    assert len(group_jobs(cfg, jobs + other)) == 3


def test_osrm_concurrency_limits_workers() -> None:
    """При --matrix osrm процессов не больше --osrm-concurrency: один работник
    = не больше одной таблицы в полёте, значит и запросов к OSRM столько же."""
    haversine = make_cfg(Path("unused"), jobs=8)
    haversine.osrm_concurrency = 4
    assert effective_workers(haversine) == 8  # сети нет — нечего ограничивать
    osrm = make_cfg(Path("unused"), jobs=8, matrix=MATRIX_OSRM)
    osrm.osrm_concurrency = 4
    assert effective_workers(osrm) == 4
    assert effective_workers(make_cfg(
        Path("unused"), jobs=2, matrix=MATRIX_OSRM)) == 2


def test_mini_benchmark_osrm_matrix_and_effect_block(
    tmp_path: Path, osrm_url: str
) -> None:
    """Мини-прогон на osrm (пропускается, если OSRM недоступен): колонки
    матрицы в CSV, а после haversine + osrm в сводке есть «Влияние матрицы».

    Матрица берётся тем же app.osrm.matrix, что и в /assign, и решения
    проходят validate_solution на ней же — это и проверяет отсутствие
    нарушений внутри run_benchmark.
    """
    run_benchmark(make_cfg(tmp_path, jobs=1), log=lambda message: None)
    cfg = make_cfg(tmp_path, jobs=1, resume=True, matrix=MATRIX_OSRM)
    cfg.osrm_url = osrm_url
    run_benchmark(cfg, log=lambda message: None)

    rows = read_rows(tmp_path / "runs.csv")
    assert len(rows) == 4  # 2 haversine + 2 osrm, --resume не дублирует
    assert {(r["matrix"], r["point_source"]) for r in rows} == {
        (MATRIX_HAVERSINE, POINT_SOURCE_ROADS),
        (MATRIX_OSRM, POINT_SOURCE_ROADS),
    }
    # Тот же сценарий на двух матрицах отличается расстоянием: osrm считает
    # дороги, haversine — прямую.
    by_matrix = {r["matrix"]: r for r in rows if r["algorithm"] == "greedy"}
    assert (by_matrix[MATRIX_OSRM]["total_distance_m"]
            > by_matrix[MATRIX_HAVERSINE]["total_distance_m"])

    summary = (tmp_path / "summary.md").read_text(encoding="utf-8")
    block = summary.split("## Влияние матрицы", 1)[1].split("##", 1)[0]
    for column in ("assigned Δ", "distance_per_assigned_km Δ",
                   "violated_windows Δ", "total_violation_s Δ"):
        assert column in block
    assert f"| tuning | 10x3 | medium | {POINT_SOURCE_ROADS} |" in block


def _plot_row(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {field: 0 for field in CSV_FIELDS}
    row.update({
        "seed_set": "eval", "seed": 101, "n_orders": 10, "n_couriers": 3,
        "window_width": "medium", "matrix": MATRIX_HAVERSINE,
        "point_source": POINT_SOURCE_ROADS, "algorithm": "greedy",
        "time_limit_s": 0.0, "repeat": 0,
        "assigned_count": 8, "unassigned_count": 2,
        "total_distance_m": 4000, "total_violation_s": 30,
        "solve_time_ms": 5,
    })
    row.update(overrides)
    return row


def _write_rows(path: Path, rows: list[dict[str, object]]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        writer.writerows(rows)


def test_plot_writes_four_png_for_eval_only(tmp_path: Path) -> None:
    """Графики строятся по eval и выбранной матрице; tuning и osrm не в них."""
    rows: list[dict[str, object]] = []
    for seed in (101, 102):
        rows.append(_plot_row(seed=seed))
        rows.append(_plot_row(seed=seed, algorithm="ortools",
                              time_limit_s=5.0, solve_time_ms=1500 + seed,
                              assigned_count=9, unassigned_count=1,
                              total_distance_m=4500))
        rows.append(_plot_row(seed=seed, window_width="tight",
                              algorithm="ortools", time_limit_s=5.0,
                              solve_time_ms=1600, total_violation_s=120))
        rows.append(_plot_row(seed=seed, n_orders=30, n_couriers=5,
                              assigned_count=20, unassigned_count=10,
                              total_distance_m=20000))
    rows.append(_plot_row(seed=1, seed_set="tuning"))
    rows.append(_plot_row(seed=102, matrix=MATRIX_OSRM))
    _write_rows(tmp_path / "runs.csv", rows)

    selected = select_eval_rows(read_rows(tmp_path / "runs.csv"),
                                MATRIX_HAVERSINE, POINT_SOURCE_ROADS)
    assert len(selected) == 8
    assert {r["seed_set"] for r in selected} == {"eval"}

    written = plot_benchmark(tmp_path, log=lambda message: None)
    assert sorted(p.name for p in written) == sorted(PLOT_FILENAMES)
    for path in written:
        assert path.exists()
        assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_plot_requires_csv_and_eval_rows(tmp_path: Path) -> None:
    with pytest.raises(SystemExit) as excinfo:
        plot_benchmark(tmp_path, log=lambda message: None)
    assert "не найден" in str(excinfo.value)

    _write_rows(tmp_path / "runs.csv", [_plot_row(seed=1,
                                                  seed_set="tuning")])
    with pytest.raises(SystemExit) as excinfo:
        plot_benchmark(tmp_path, log=lambda message: None)
    message = str(excinfo.value)
    assert "eval" in message and MATRIX_HAVERSINE in message

"""Мини-прогон бенчмарка: --jobs 2, CSV по строке на алгоритм, метрики
согласованы с ядром, --resume не дублирует, --summary-only даёт ту же сводку."""
from __future__ import annotations

import csv
from pathlib import Path

import pytest

from app.core.greedy import GreedySolver
from app.core.time_matrix import HaversineMatrix
from app.core.validator import validate_solution
from app.generator.scenario import generate_problem
from benchmarks.run import (
    CSV_FIELDS, Config, Job, PLAN_DATE, read_rows, run_benchmark, run_job,
    summary_only,
)


def make_cfg(out: Path, jobs: int = 2, resume: bool = False) -> Config:
    return Config(
        sizes=[(10, 3)], widths=["medium"], seeds=[("tuning", 1)],
        time_limit_s=1.0, ortools_repeats=1, out=out,
        jobs=jobs, resume=resume,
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
        # Новые колонки: целые, не больше числа неназначенных.
        for field in ("unassigned_no_capacity",
                      "unassigned_window_infeasible"):
            assert isinstance(row[field], int)
            assert 0 <= row[field] <= row["unassigned_count"]

    summary_first = (tmp_path / "summary.md").read_text(encoding="utf-8")
    assert "## Средние по группам" in summary_first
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
    # Старый runs.csv: нет колонок-причин неназначенных.
    old_fields = [f for f in CSV_FIELDS if not f.startswith(
        "unassigned_no_capacity") and not f.startswith(
        "unassigned_window_infeasible")]
    with open(tmp_path / "runs.csv", "w", newline="",
              encoding="utf-8") as handle:
        csv.DictWriter(handle, fieldnames=old_fields).writeheader()
    with pytest.raises(SystemExit) as excinfo:
        read_rows(tmp_path / "runs.csv")
    assert "пересчитай" in str(excinfo.value)

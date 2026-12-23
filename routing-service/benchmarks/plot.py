"""Графики бенчмарка из runs.csv: только набор eval.

Четыре PNG в --out (по умолчанию benchmarks/results): доля назначенных по
размеру, расстояние на назначенную заявку по размеру, суммарное нарушение
окон по ширине окон, время расчёта по размеру (лог. шкала). Линия — среднее
по seed, полоса — min–max по seed; внутри seed — среднее по ширине окна и
повторам OR-Tools.
"""
from __future__ import annotations

import argparse
import statistics
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from benchmarks.run import (
    MATRICES, MATRIX_HAVERSINE, POINT_SOURCES, POINT_SOURCE_ROADS, WIDTHS,
    read_rows,
)

EVAL_SEED_SET = "eval"
PLOT_FILENAMES = (
    "assigned_share_by_size.png",
    "distance_per_assigned_by_size.png",
    "violation_by_window_width.png",
    "solve_time_by_size.png",
)
# Слоты категориальной палитры по порядку: соседние пары различимы при
# дальтонизме, восьмёрка — потолок числа серий.
SERIES_COLORS = ("#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac",
                 "#008a17", "#6a4ce2", "#ec4647")
SURFACE = "#ffffff"
INK_PRIMARY = "#191919"
INK_SECONDARY = "#666666"
GRID_COLOR = "#e7e7e7"
AXIS_COLOR = "#c2c2c2"
BAND_ALPHA = 0.12


@dataclass(frozen=True)
class PlotSeries:
    """Серия графика: алгоритм и лимит времени расчёта."""

    algorithm: str
    time_limit_s: float

    def label(self) -> str:
        if self.algorithm == "greedy":
            return "greedy"
        return f"{self.algorithm}, лимит {self.time_limit_s:g} с"


@dataclass(frozen=True)
class PlotSpec:
    """Один график: метрика, ось X и подписи."""

    filename: str
    title: str
    ylabel: str
    xlabel: str
    metric: Callable[[dict[str, Any]], float | None]
    x_of: Callable[[dict[str, Any]], Any]
    x_keys: list[Any]
    x_labels: list[str]
    log_y: bool = False
    ylim: tuple[float, float] | None = None
    footer_note: str = ""


def _assigned_share(row: dict[str, Any]) -> float | None:
    total = row["assigned_count"] + row["unassigned_count"]
    if total <= 0:
        return None
    return 100.0 * row["assigned_count"] / total


def _km_per_assigned(row: dict[str, Any]) -> float | None:
    if row["assigned_count"] <= 0:
        return None
    return row["total_distance_m"] / row["assigned_count"] / 1000


def _total_violation(row: dict[str, Any]) -> float | None:
    return float(row["total_violation_s"])


def _solve_time(row: dict[str, Any]) -> float | None:
    return float(row["solve_time_ms"])


def _size_of(row: dict[str, Any]) -> tuple[int, int]:
    return (row["n_orders"], row["n_couriers"])


def _width_of(row: dict[str, Any]) -> str:
    return str(row["window_width"])


def _series_of(row: dict[str, Any]) -> tuple[str, float]:
    return (row["algorithm"], float(row["time_limit_s"]))


def select_eval_rows(
    rows: list[dict[str, Any]],
    matrix: str = MATRIX_HAVERSINE,
    point_source: str = POINT_SOURCE_ROADS,
) -> list[dict[str, Any]]:
    """Только eval и выбранные матрица и точки: tuning в графики не идёт."""
    return [row for row in rows
            if row["seed_set"] == EVAL_SEED_SET
            and row["matrix"] == matrix
            and row["point_source"] == point_source]


def _seed_stats(
    runs: list[dict[str, Any]],
    metric: Callable[[dict[str, Any]], float | None],
) -> tuple[float, float, float] | None:
    """Среднее, min и max по seed; None, если метрики нет ни у одного."""
    by_seed: dict[int, list[float]] = defaultdict(list)
    for row in runs:
        value = metric(row)
        if value is not None:
            by_seed[row["seed"]].append(value)
    if not by_seed:
        return None
    per_seed = [statistics.fmean(values) for values in by_seed.values()]
    return (statistics.fmean(per_seed), min(per_seed), max(per_seed))


def _stats(
    rows: list[dict[str, Any]],
    metric: Callable[[dict[str, Any]], float | None],
    x_of: Callable[[dict[str, Any]], Any],
    x_keys: list[Any],
) -> dict[tuple[tuple[str, float], Any], tuple[float, float, float]]:
    buckets: dict[tuple[tuple[str, float], Any], list[dict[str, Any]]] = (
        defaultdict(list))
    for row in rows:
        buckets[(_series_of(row), x_of(row))].append(row)
    stats: dict[tuple[tuple[str, float], Any], tuple[float, float, float]] = {}
    for (series_key, x_key), runs in buckets.items():
        if x_key not in x_keys:
            continue
        value = _seed_stats(runs, metric)
        if value is not None:
            stats[(series_key, x_key)] = value
    return stats


def _ordered_series(rows: list[dict[str, Any]]) -> list[PlotSeries]:
    keys = sorted({_series_of(row) for row in rows},
                  key=lambda key: (key[0] != "greedy", key[0], key[1]))
    if len(keys) > len(SERIES_COLORS):
        raise SystemExit(
            f"серий {len(keys)}, а слотов палитры {len(SERIES_COLORS)} — "
            "оставь в runs.csv один лимит OR-Tools или один режим матрицы")
    return [PlotSeries(algorithm, limit) for algorithm, limit in keys]


def _ordered_sizes(rows: list[dict[str, Any]]) -> list[tuple[int, int]]:
    return sorted({_size_of(row) for row in rows})


def _ordered_widths(rows: list[dict[str, Any]]) -> list[str]:
    present = {_width_of(row) for row in rows}
    known = [width for width in WIDTHS if width in present]
    return known + sorted(present - set(known))


def _series_counter(series: list[PlotSeries]) -> dict[tuple[str, float], int]:
    return {(item.algorithm, item.time_limit_s): index
            for index, item in enumerate(series)}


def _draw(
    spec: PlotSpec,
    series: list[PlotSeries],
    stats: dict[tuple[tuple[str, float], Any], tuple[float, float, float]],
    out_path: Path,
    footer: str,
    log: Callable[[str], None],
) -> None:
    positions = np.arange(len(spec.x_keys), dtype=float)
    fig, ax = plt.subplots(figsize=(7.5, 4.6), dpi=150)
    fig.patch.set_facecolor(SURFACE)
    ax.set_facecolor(SURFACE)
    for index, group in enumerate(series):
        color = SERIES_COLORS[index]
        means = np.full(len(spec.x_keys), np.nan)
        lows = np.full(len(spec.x_keys), np.nan)
        highs = np.full(len(spec.x_keys), np.nan)
        for pos, x_key in enumerate(spec.x_keys):
            stat = stats.get(((group.algorithm, group.time_limit_s), x_key))
            if stat is not None:
                means[pos], lows[pos], highs[pos] = stat
        valid = ~np.isnan(means)
        ax.fill_between(positions, lows, highs, where=valid, color=color,
                        alpha=BAND_ALPHA, linewidth=0, zorder=2)
        ax.plot(positions, means, color=color, linewidth=2, marker="o",
                markersize=5.5, markeredgecolor=SURFACE, markeredgewidth=1,
                solid_capstyle="round", solid_joinstyle="round",
                label=group.label(), zorder=3)

    if spec.log_y:
        ax.set_yscale("log")
    if spec.ylim is not None:
        ax.set_ylim(*spec.ylim)
    elif not spec.log_y:
        ax.set_ylim(bottom=0)

    ax.set_xticks(positions)
    ax.set_xticklabels(spec.x_labels)
    ax.set_xlim(-0.3, max(len(spec.x_keys) - 1, 0) + 0.3)
    ax.grid(axis="y", color=GRID_COLOR, linewidth=1, linestyle="-", zorder=0)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(AXIS_COLOR)
        ax.spines[side].set_linewidth(1)
    ax.tick_params(colors=INK_SECONDARY, labelsize=9)
    ax.set_xlabel(spec.xlabel, color=INK_SECONDARY, fontsize=10)
    ax.set_ylabel(spec.ylabel, color=INK_SECONDARY, fontsize=10)
    ax.set_title(spec.title, loc="left", color=INK_PRIMARY, fontsize=12,
                 pad=10)
    if len(series) > 1:
        ax.legend(frameon=False, fontsize=9, loc="best",
                  labelcolor=INK_SECONDARY)
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    fig.text(0.01, 0.02, footer, fontsize=8, color=INK_SECONDARY)
    fig.savefig(out_path, facecolor=SURFACE)
    plt.close(fig)
    log(f"записано: {out_path}")


def plot_benchmark(
    out_dir: Path,
    matrix: str = MATRIX_HAVERSINE,
    point_source: str = POINT_SOURCE_ROADS,
    log: Callable[[str], None] = print,
) -> list[Path]:
    """Четыре PNG из out_dir/runs.csv; возвращает пути записанных файлов."""
    csv_path = out_dir / "runs.csv"
    if not csv_path.exists():
        raise SystemExit(f"{csv_path} не найден — сначала прогон бенчмарка")
    rows = select_eval_rows(read_rows(csv_path), matrix, point_source)
    if not rows:
        raise SystemExit(
            f"{csv_path}: нет строк eval для matrix={matrix}, "
            f"точки={point_source} — запусти бенчмарк с --seeds eval и "
            "этими --matrix/--point-source")
    series = _ordered_series(rows)
    sizes = _ordered_sizes(rows)
    widths = _ordered_widths(rows)
    size_labels = [f"{orders}×{couriers}" for orders, couriers in sizes]
    base_footer = (
        f"eval · matrix={matrix} · точки={point_source} · "
        "линия — среднее, полоса — min–max по seed")
    if len(series) > 1:
        footer_prefix = base_footer
    else:
        footer_prefix = f"серия: {series[0].label()} · {base_footer}"

    specs = [
        PlotSpec(
            filename=PLOT_FILENAMES[0],
            title="Доля назначенных заявок по размеру",
            ylabel="назначено, %",
            xlabel="размер (заявок × курьеров)",
            metric=_assigned_share,
            x_of=_size_of,
            x_keys=sizes,
            x_labels=size_labels,
            ylim=(0.0, 100.0),
        ),
        PlotSpec(
            filename=PLOT_FILENAMES[1],
            title="Расстояние на назначенную заявку по размеру",
            ylabel="км на назначенную заявку",
            xlabel="размер (заявок × курьеров)",
            metric=_km_per_assigned,
            x_of=_size_of,
            x_keys=sizes,
            x_labels=size_labels,
        ),
        PlotSpec(
            filename=PLOT_FILENAMES[2],
            title="Суммарное нарушение окон по ширине окон",
            ylabel="total_violation_s, с",
            xlabel="ширина окон",
            metric=_total_violation,
            x_of=_width_of,
            x_keys=widths,
            x_labels=widths,
            footer_note="значение — среднее по размеру",
        ),
        PlotSpec(
            filename=PLOT_FILENAMES[3],
            title="Время расчёта по размеру",
            ylabel="время расчёта, мс (лог. шкала)",
            xlabel="размер (заявок × курьеров)",
            metric=_solve_time,
            x_of=_size_of,
            x_keys=sizes,
            x_labels=size_labels,
            log_y=True,
        ),
    ]

    written: list[Path] = []
    for spec in specs:
        stats = _stats(rows, spec.metric, spec.x_of, spec.x_keys)
        footer = footer_prefix
        if spec.footer_note:
            footer = f"{footer} · {spec.footer_note}"
        out_path = out_dir / spec.filename
        _draw(spec, series, stats, out_path, footer, log)
        written.append(out_path)
    return written


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m benchmarks.plot",
        description="Графики бенчмарка из runs.csv: только набор eval, "
                    "PNG в --out.")
    parser.add_argument("--out", type=Path, default=Path("benchmarks/results"))
    parser.add_argument("--matrix", type=str, default=MATRIX_HAVERSINE,
                        choices=list(MATRICES),
                        help="матрица прогонов для графиков "
                             f"(по умолчанию {MATRIX_HAVERSINE})")
    parser.add_argument("--point-source", type=str,
                        default=POINT_SOURCE_ROADS,
                        choices=list(POINT_SOURCES),
                        help="точки заявок и офисов для графиков "
                             f"(по умолчанию {POINT_SOURCE_ROADS})")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    plot_benchmark(args.out, args.matrix, args.point_source)


if __name__ == "__main__":
    main()

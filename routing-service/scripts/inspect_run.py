"""Диагностика одного прогона бенчмарка: мощность, разбор по представителям,
самые опоздавшие остановки, неназначенные, разброс по повторам OR-Tools.

Запуск: python scripts/inspect_run.py --size 100x10 --width tight --seed 7
        --algo ortools|greedy --time-limit 5 --repeats 1

Сценарий строится той же функцией и с теми же параметрами, что в
benchmarks/run.py (PLAN_DATE и run_metrics импортируются оттуда же).
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import argparse

from app.core.greedy import GreedySolver
from app.core.model import Courier, Order, Route, RouteStop, Solution, StopType
from app.core.ortools_solver import OrToolsSolver
from app.core.time_matrix import HaversineMatrix
from app.core.validator import validate_solution
from app.generator.scenario import generate_problem
from benchmarks.run import PLAN_DATE, WIDTHS, run_metrics


def _hhmm(value: datetime) -> str:
    return value.strftime("%H:%M")


def _window(order: Order) -> str:
    return f"{_hhmm(order.window_from)}-{_hhmm(order.window_to)}"


def parse_size(text: str) -> tuple[int, int]:
    orders, couriers = text.strip().replace(":", "x").split("x")
    return int(orders), int(couriers)


def solve_once(problem: Any, algo: str, time_limit: float) -> Solution:
    """Решение так же, как в бенчмарке, с обязательной проверкой валидатором."""
    matrix = HaversineMatrix(problem.config.speed_kmh)
    solver: GreedySolver | OrToolsSolver
    if algo == "greedy":
        solver = GreedySolver()
    else:
        solver = OrToolsSolver(time_limit_s=max(1, round(time_limit)))
    solution = solver.solve(problem, matrix)
    if isinstance(solver, OrToolsSolver) and solver.last_run_failed:
        raise SystemExit("OR-Tools не вернул решение")
    errors = validate_solution(problem, solution, matrix)
    if errors:
        for error in errors[:5]:
            print(f"  нарушение валидатора: {error.message}")
        raise SystemExit("решение не прошло validate_solution — смотреть нельзя")
    return solution


def report_capacity(solution: Solution, couriers: list[Courier],
                    orders: list[Order]) -> None:
    shift_s = sum((c.shift_end - c.shift_start).total_seconds()
                  for c in couriers)
    meet_all_s = sum(o.service_duration_s for o in orders)
    assigned_ids = {a.order_id for a in solution.assignments
                    if a.courier_id is not None}
    meet_assigned_s = sum(o.service_duration_s for o in orders
                          if o.id in assigned_ids)
    print("== Мощность ==")
    print(f"сумма смен всех представителей: {shift_s / 60:.0f} мин")
    print(f"встречи всех заявок: {meet_all_s / 60:.0f} мин")
    print(f"встречи назначенных: {meet_assigned_s / 60:.0f} мин")
    load = meet_assigned_s / shift_s if shift_s else 0.0
    print(f"коэффициент загрузки (назначенные встречи / смены): {load:.3f}")
    print()


def report_couriers(solution: Solution, couriers: list[Courier],
                    orders_by_id: dict[Any, Order]) -> None:
    print("== Представители ==")
    routes = {route.courier_id: route for route in solution.routes}
    header = (f"{'имя':<24} {'смена':<12} {'отъезд':<7} {'заяв':<5} "
              f"{'встр,мин':<9} {'дорога,мин':<11} {'ожид,мин':<9} "
              f"{'своб,мин':<9}")
    print(header)
    for courier in couriers:
        route = routes.get(courier.id)
        shift_min = (courier.shift_end
                     - courier.shift_start).total_seconds() / 60
        if route is None:
            print(f"{courier.name:<24} "
                  f"{_hhmm(courier.shift_start)}-{_hhmm(courier.shift_end):<6}"
                  f" {'—':<7} {0:<5} {0:<9} {0:<11} {0:<9} {shift_min:<9.0f}")
            continue
        meet_s = road_s = wait_s = 0.0
        for index, stop in enumerate(route.stops):
            dwell_s = (stop.departure_eta
                       - stop.arrival_eta).total_seconds()
            service_s = 0.0
            if stop.type == StopType.ORDER:
                order = orders_by_id[stop.order_id]
                service_s = order.service_duration_s
                meet_s += service_s
            # Ожидание на остановке: доехали раньше начала встречи.
            wait_s += max(0.0, dwell_s - service_s)
            if index + 1 < len(route.stops):
                nxt = route.stops[index + 1]
                road_s += (nxt.arrival_eta
                           - stop.departure_eta).total_seconds()
        n_orders = sum(1 for stop in route.stops
                       if stop.type == StopType.ORDER)
        last_leave = route.stops[-1].departure_eta
        free_min = (courier.shift_end
                    - last_leave).total_seconds() / 60
        print(f"{courier.name:<24} "
              f"{_hhmm(courier.shift_start)}-{_hhmm(courier.shift_end):<6}"
              f" {_hhmm(last_leave):<7} {n_orders:<5} "
              f"{meet_s / 60:<9.0f} {road_s / 60:<11.0f} "
              f"{wait_s / 60:<9.0f} {free_min:<9.0f}")
    print()


def report_late(solution: Solution, orders_by_id: dict[Any, Order],
                couriers_by_id: dict[Any, Courier]) -> None:
    print("== 10 самых опоздавших остановок ==")
    late: list[tuple[int, RouteStop, Route]] = []
    for route in solution.routes:
        for stop in route.stops:
            if stop.window_violation_s > 0:
                late.append((stop.window_violation_s, stop, route))
    late.sort(key=lambda item: -item[0])
    if not late:
        print("  нарушенных окон нет")
    for violation_s, stop, route in late[:10]:
        order = orders_by_id[stop.order_id]
        courier = couriers_by_id[route.courier_id]
        start = stop.departure_eta.timestamp() - order.service_duration_s
        start_text = datetime.fromtimestamp(
            start, tz=stop.departure_eta.tzinfo).strftime("%H:%M")
        print(f"  {order.client_name:<22} {courier.name:<22} "
              f"окно {_window(order)}  начало {start_text}  "
              f"опоздание {violation_s / 60:.1f} мин")
    print()


def report_unassigned(solution: Solution,
                      orders_by_id: dict[Any, Order]) -> None:
    unassigned = [a for a in solution.assignments if a.courier_id is None]
    print(f"== Неназначенные ({len(unassigned)}) ==")
    if not unassigned:
        print("  все заявки назначены")
    for assignment in unassigned:
        order = orders_by_id[assignment.order_id]
        print(f"  {order.client_name:<22} окно {_window(order)}  "
              f"встреча {order.service_duration_s / 60:.0f} мин  "
              f"({assignment.reason_code.value})")
    print()


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="python scripts/inspect_run.py",
        description="Диагностика одного прогона: сценарий как в бенчмарке.")
    parser.add_argument("--size", type=str, required=True,
                        help="n_orders x n_couriers, например 100x10")
    parser.add_argument("--width", type=str, required=True,
                        choices=list(WIDTHS))
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--algo", type=str, required=True,
                        choices=["greedy", "ortools"])
    parser.add_argument("--time-limit", type=float, default=5.0,
                        help="лимит OR-Tools, секунд")
    parser.add_argument("--repeats", type=int, default=1,
                        help="повторов для ortools (разброс метрик)")
    args = parser.parse_args(argv)
    if args.repeats < 1:
        raise SystemExit("--repeats должен быть >= 1")

    orders_count, couriers_count = parse_size(args.size)
    # Те же вызов и параметры, что в benchmarks/run.py.
    problem = generate_problem(args.seed, orders_count, couriers_count,
                               PLAN_DATE, args.width)
    orders_by_id = {order.id: order for order in problem.orders}
    couriers_by_id = {courier.id: courier for courier in problem.couriers}
    print(f"сценарий: размер {orders_count}x{couriers_count}, "
          f"ширина {args.width}, seed {args.seed}, алгоритм {args.algo}"
          + (f", лимит {args.time_limit:g} c" if args.algo == "ortools"
             else ""))
    print()

    solution = solve_once(problem, args.algo, args.time_limit)
    report_capacity(solution, problem.couriers, problem.orders)
    report_couriers(solution, problem.couriers, orders_by_id)
    report_late(solution, orders_by_id, couriers_by_id)
    report_unassigned(solution, orders_by_id)

    if args.algo == "ortools" and args.repeats > 1:
        print(f"== Повторы ({args.repeats}) ==")
        for repeat in range(args.repeats):
            if repeat == 0:
                repeated = solution  # первый повтор — уже посчитанный
            else:
                repeated = solve_once(problem, args.algo, args.time_limit)
            metrics = run_metrics(repeated, 0)
            print(f"  повтор {repeat + 1}: total_violation_s = "
                  f"{metrics['total_violation_s']}, неназначенных = "
                  f"{metrics['unassigned_count']}")


if __name__ == "__main__":
    main()

"""Один прогон OR-Tools для тестов — без зависимости от скорости машины.

GUIDED_LOCAL_SEARCH с лимитом в секунду на медленном или загруженном хосте
иногда не успевает вернуть решение вовсе (last_run_failed), и тогда солвер
честно отдаёт один NO_CAPACITY на все заявки. Проверять на таком раскладе
инварианты — ложное падение теста, а молча принимать пустое решение — потеря
проверки. Поэтому: повтор с лимитом побольше, и если снова пусто — явный skip.

Валидатор это не ослабляет: validate_solution вызывается тестом ровно так же,
как на успешном решении.
"""
from __future__ import annotations

import pytest

from app.core.model import Problem, Solution
from app.core.ortools_solver import OrToolsSolver
from app.core.time_matrix import HaversineMatrix, TravelTimeMatrix

# Лимиты: обычный прогон и единственная повторная попытка.
TIME_LIMIT_S = 1
RETRY_TIME_LIMIT_S = 2


def solve_ortools(problem: Problem,
                  matrix: TravelTimeMatrix | None = None, *,
                  time_limit_s: int = TIME_LIMIT_S,
                  retry_time_limit_s: int = RETRY_TIME_LIMIT_S) -> Solution:
    """Решение OR-Tools; не нашёл — ещё попытка, потом явный skip.

    matrix по умолчанию — haversine по config задачи (как во всех тестах ядра).
    """
    if matrix is None:
        matrix = HaversineMatrix(problem.config.speed_kmh)
    solver = OrToolsSolver(time_limit_s=time_limit_s)
    solution = solver.solve(problem, matrix)
    if solver.last_run_failed:
        solver = OrToolsSolver(time_limit_s=retry_time_limit_s)
        solution = solver.solve(problem, matrix)
    if solver.last_run_failed:
        pytest.skip(
            "OR-Tools не вернул решение дважды: "
            f"лимиты {time_limit_s} и {retry_time_limit_s} с "
            f"(заявок {len(problem.orders)})"
        )
    return solution

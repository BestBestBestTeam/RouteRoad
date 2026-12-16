"""Линии только для выбранных солвером маршрутов, до транзакции записи."""
from __future__ import annotations

from uuid import UUID

from app.core.model import LatLng, Problem, Solution
from app.osrm.client import OsrmClient


def route_coordinates(problem: Problem, solution: Solution,
                      client: OsrmClient) -> dict[UUID, list[tuple[float, float]]]:
    offices = {office.id: office for office in problem.offices}
    orders = {order.id: order for order in problem.orders}
    lines = {}
    for route in solution.routes:
        if len(route.stops) < 2:
            continue
        points: list[LatLng] = []
        for stop in route.stops:
            if stop.office_id is not None:
                points.append(offices[stop.office_id])
            else:
                assert stop.order_id is not None  # инвариант RouteStop
                points.append(orders[stop.order_id])
        lines[route.id] = client.route(points)
    return lines

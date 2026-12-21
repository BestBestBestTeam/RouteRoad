"""app/osrm/client.py: форма запроса /table, блоки, повторы, OsrmUnavailable.

Сеть — httpx.MockTransport, который отвечает так же, как osrm-routed v5.26:
sources/destinations с привязками и матрицы строк «источник x получатель».
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Callable, Optional

import httpx
import pytest

from app.osrm.client import (
    MAX_TABLE_LOCATIONS, OsrmClient, OsrmUnavailable, table_blocks,
)


@dataclass(frozen=True)
class Point:
    lat: float
    lon: float


def points(n: int) -> list[Point]:
    return [Point(55.03 + i * 0.001, 82.92 + i * 0.001) for i in range(n)]


def indices(query: httpx.QueryParams, name: str, total: int) -> list[int]:
    """sources/destinations из query string; без параметра — все координаты."""
    raw = query.get(name)
    if raw is None:
        return list(range(total))
    return [int(part) for part in raw.split(";")]


def osrm_payload(sources: list[int], destinations: list[int], *,
                 duration: Optional[Callable[[int, int], Any]] = None,
                 distance: Optional[Callable[[int, int], Any]] = None,
                 snap: float = 12.5) -> dict[str, Any]:
    """Тело ответа как у OSRM: значения от глобальных индексов точек."""
    duration = duration or (lambda a, b: 10.0 * a + b)
    distance = distance or (lambda a, b: 1000.0 * a + b)

    def entry(value: Callable[[int, int], Any], a: int, b: int) -> Any:
        return value(sources[a], destinations[b])

    def meta() -> list[dict[str, Any]]:
        return [{"distance": snap, "name": "", "location": [82.92, 55.03]}
                for _ in sources]

    def meta_dest() -> list[dict[str, Any]]:
        return [{"distance": snap, "name": "", "location": [82.92, 55.03]}
                for _ in destinations]

    return {
        "code": "Ok",
        "sources": meta(),
        "destinations": meta_dest(),
        "durations": [[entry(duration, a, b) for b in range(len(destinations))]
                      for a in range(len(sources))],
        "distances": [[entry(distance, a, b) for b in range(len(destinations))]
                      for a in range(len(sources))],
    }


def osrm_response(sources: list[int], destinations: list[int], **kwargs: Any
                  ) -> httpx.Response:
    return httpx.Response(200, json=osrm_payload(sources, destinations,
                                                 **kwargs))


def client_answering(handler: Callable[[httpx.Request], httpx.Response],
                     captured: list[httpx.Request], **kwargs: Any
                     ) -> OsrmClient:
    """Клиент поверх MockTransport: каждый запрос записывается в captured."""

    def recording(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return handler(request)

    transport = httpx.MockTransport(recording)
    return OsrmClient("http://osrm.test",
                      client=httpx.Client(transport=transport), **kwargs)


def requested_coords(request: httpx.Request) -> list[tuple[float, float]]:
    """Координаты из пути /table/v1/driving/lon,lat;lon,lat."""
    path = request.url.path.split("/driving/")[1]
    result = []
    for part in path.split(";"):
        lon, lat = part.split(",")
        result.append((float(lon), float(lat)))
    return result


def lon_of(index: int) -> float:
    return round(82.92 + index * 0.001, 6)


def test_route_keeps_intermediate_vertices_and_overlaps_long_blocks() -> None:
    calls: list[httpx.Request] = []
    bend = (82.923456, 55.031234)

    def answer(request: httpx.Request) -> httpx.Response:
        coords = requested_coords(request)
        return httpx.Response(200, json={"code": "Ok", "routes": [{"geometry": {
            "type": "LineString", "coordinates": [coords[0], bend, *coords[1:]]
        }}]})

    line = client_answering(answer, calls).route(points(101))
    assert len(calls) == 2
    assert calls[0].url.path.startswith("/route/v1/driving/82.920000,55.030000;")
    assert calls[0].url.params["overview"] == "full"
    assert calls[0].url.params["geometries"] == "geojson"
    assert calls[0].url.params["continue_straight"] == "false"
    assert requested_coords(calls[0])[-1] == requested_coords(calls[1])[0]
    assert len(line) == 103
    assert line[1] == line[-2] == bend
    assert line[-1] == (83.02, 55.13)


@pytest.mark.parametrize("geometry", [
    None, {"type": "Point", "coordinates": [[82, 55], [83, 55]]},
    {"type": "LineString", "coordinates": [[82, 55]]},
    {"type": "LineString", "coordinates": [[82, 55], [83, 91]]},
    {"type": "LineString", "coordinates": [[82, 55], ["83", 55]]},
])
def test_route_rejects_bad_geometry(geometry: Any) -> None:
    response = httpx.Response(200, json={
        "code": "Ok", "routes": [{"geometry": geometry}]})
    with pytest.raises(OsrmUnavailable):
        client_answering(lambda _: response, []).route(points(2))


def global_indices(request: httpx.Request) -> tuple[list[int], list[int]]:
    """Глобальные номера точек запроса: сервер-двойник считает значения по ним.

    Индексы в параметрах sources/destinations указывают в список координат этого
    запроса, поэтому номера точек восстанавливаем по долготе координаты — так
    проверка ловит и перепутанные блоки, и неверные индексы.
    """
    coords = requested_coords(request)
    numbers = [round((lon - 82.92) / 0.001) for lon, _ in coords]
    sources = indices(request.url.params, "sources", len(coords))
    destinations = indices(request.url.params, "destinations", len(coords))
    return ([numbers[i] for i in sources], [numbers[i] for i in destinations])


def osrm_table_handler(request: httpx.Request) -> httpx.Response:
    """Ответ сервера с лимитом как в compose: обычная таблица <= 500 точек."""
    coords = request.url.path.split("/driving/")[1].split(";")
    if "sources" not in request.url.params and len(coords) > MAX_TABLE_LOCATIONS:
        return httpx.Response(
            400, json={"code": "TooBig", "message": "Too many table coordinates"})
    sources, destinations = global_indices(request)
    return osrm_response(sources, destinations)


def url_coords(sources: list[int], destinations: list[int]) -> int:
    """Сколько координат уйдёт в URL: в обычной таблице — один раз."""
    if sources == destinations:
        return len(sources)
    return len(sources) + len(destinations)


def test_plain_table_one_request() -> None:
    captured: list[httpx.Request] = []
    client = client_answering(osrm_table_handler, captured)
    table = client.table(points(3))

    assert len(captured) == 1
    request = captured[0]
    assert request.url.path.startswith("/table/v1/driving/")
    assert requested_coords(request) == [(round(p.lon, 6), round(p.lat, 6))
                                         for p in points(3)]
    assert request.url.params["annotations"] == "duration,distance"
    assert "sources" not in request.url.params
    # Значения заведены по индексам: строка — источник, столбец — получатель.
    assert table.durations[1][2] == 10.0 * 1 + 2
    assert table.distances[2][0] == 1000.0 * 2 + 0
    assert table.snap_m == [12.5, 12.5, 12.5]
    assert table.request_time_s >= 0.0
    client.close()


def test_snap_is_max_of_sources_and_destinations() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        coords = request.url.path.split("/driving/")[1].split(";")
        indexes = list(range(len(coords)))
        payload = osrm_payload(indexes, indexes, snap=40.0)
        payload["sources"][1] = {"distance": 250.0, "name": "",
                                 "location": [82.92, 55.03]}
        payload["destinations"][1] = {"distance": 180.0, "name": "",
                                      "location": [82.92, 55.03]}
        return httpx.Response(200, json=payload)

    captured: list[httpx.Request] = []
    table = client_answering(handler, captured).table(points(3))
    assert table.snap_m == [40.0, 250.0, 40.0]


def test_blocks_cover_every_pair_over_limit() -> None:
    captured: list[httpx.Request] = []
    client = client_answering(osrm_table_handler, captured)
    table = client.table(points(600))

    assert len(captured) == 9, "600 точек = 3 блока x 3 блока"
    for request in captured:
        coords = requested_coords(request)
        assert len(coords) <= MAX_TABLE_LOCATIONS
    # Ответы значениями от глобальных индексов: так видно, что блоки разложены
    # по своим местам, а не склеены подряд.
    assert all(table.durations[i][j] == 10.0 * i + j
               for i in range(0, 600, 97) for j in range(0, 600, 101))
    assert table.distances[599][0] == 1000.0 * 599
    client.close()


def test_table_blocks_stay_under_limit() -> None:
    for n in (1, 3, 500, 501, 600, 1100):
        blocks = table_blocks(n)
        assert max(url_coords(s, d) for s, d in blocks) <= MAX_TABLE_LOCATIONS
        covered = {(s, d) for sources, dests in blocks for s in sources
                   for d in dests}
        assert covered == {(i, j) for i in range(n) for j in range(n)}
    assert len(table_blocks(500)) == 1


def test_null_pair_stays_none() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        coords = request.url.path.split("/driving/")[1].split(";")
        indexes = list(range(len(coords)))
        return osrm_response(
            indexes, indexes,
            duration=lambda a, b: None if (a, b) == (0, 2) else 60.0,
            distance=lambda a, b: None if (a, b) == (0, 2) else 500.0,
        )

    captured: list[httpx.Request] = []
    table = client_answering(handler, captured).table(points(3))
    assert table.durations[0][2] is None
    assert table.distances[0][2] is None
    assert table.durations[2][0] == 60.0
    assert table.missing_pairs() == 1


def test_network_errors_retried_then_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    captured: list[httpx.Request] = []
    client = client_answering(handler, captured)
    with pytest.raises(OsrmUnavailable):
        client.table(points(2))
    assert len(captured) == 3, "первый запрос плюс два повтора"
    client.close()


def test_transient_network_error_recovers() -> None:
    answers = [httpx.ConnectError("reset"), None]

    def handler(request: httpx.Request) -> httpx.Response:
        answer = answers.pop(0) if answers else None
        if answer is not None:
            raise answer
        return osrm_table_handler(request)

    captured: list[httpx.Request] = []
    table = client_answering(handler, captured).table(points(2))
    assert len(captured) == 2
    assert table.durations[0][1] == 1.0


def test_http_error_is_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"code": "TooBig", "message": "Too many table coordinates"})

    captured: list[httpx.Request] = []
    client = client_answering(handler, captured)
    with pytest.raises(OsrmUnavailable) as excinfo:
        client.table(points(2))
    assert "TooBig" in str(excinfo.value)
    assert len(captured) == 1, "ошибку сервера не повторяем"
    client.close()


def test_code_not_ok_is_unavailable() -> None:
    captured: list[httpx.Request] = []
    client = client_answering(
        lambda request: httpx.Response(200, json={"code": "NoTable"}), captured)
    with pytest.raises(OsrmUnavailable) as excinfo:
        client.table(points(2))
    assert "NoTable" in str(excinfo.value)
    client.close()


def test_answer_of_wrong_shape_is_unavailable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        coords = request.url.path.split("/driving/")[1].split(";")
        indexes = list(range(len(coords)))
        payload = osrm_payload(indexes, indexes)
        payload["sources"] = payload["sources"][:1]  # сервер ответил короче
        return httpx.Response(200, json=payload)

    captured: list[httpx.Request] = []
    client = client_answering(handler, captured)
    with pytest.raises(OsrmUnavailable):
        client.table(points(3))
    client.close()


def test_answer_not_json_is_unavailable() -> None:
    captured: list[httpx.Request] = []
    client = client_answering(
        lambda request: httpx.Response(200, text="<html>прокси</html>"), captured)
    with pytest.raises(OsrmUnavailable):
        client.table(points(2))
    client.close()


def test_from_env_reads_url_and_timeout(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ROUTEROAD_OSRM_URL", "http://osrm.internal:5000/")
    monkeypatch.setenv("ROUTEROAD_OSRM_TIMEOUT_S", "2.5")
    client = OsrmClient.from_env()
    assert client.base_url == "http://osrm.internal:5000"
    assert client.timeout_s == 2.5


def test_bad_timeout_falls_back_with_warning(
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture) -> None:
    monkeypatch.setenv("ROUTEROAD_OSRM_TIMEOUT_S", "много")
    with caplog.at_level(logging.WARNING, logger="app.osrm.client"):
        client = OsrmClient.from_env()
    assert client.timeout_s == 10.0
    assert "не число" in caplog.text


def test_defaults_from_env_without_variables(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("ROUTEROAD_OSRM_URL", raising=False)
    monkeypatch.delenv("ROUTEROAD_OSRM_TIMEOUT_S", raising=False)
    client = OsrmClient.from_env()
    assert client.base_url == "http://osrm:5000"
    assert client.timeout_s == 10.0


def test_no_points_is_programmer_error() -> None:
    captured: list[httpx.Request] = []
    client = client_answering(osrm_table_handler, captured)
    with pytest.raises(ValueError):
        client.table([])
    assert captured == []

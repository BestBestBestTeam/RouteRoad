"""HTTP-клиент OSRM: матрица /table и геометрия /route по реальным дорогам.

Один вызов table() — одна таблица «все против всех» для списка точек: пока
точек не больше MAX_TABLE_LOCATIONS, это один запрос, больше — блоки
sources/destinations (сервер запущен с --max-table-size 500: 500 точек одним
обычным /table проходят, 501 — HTTP 400 TooBig, проверено на контейнере).

Числа из OSRM сюда не округляются — этим занимается OsrmMatrix: клиент честно
возвращает секунды и метры, а None (пути нет) остаётся None.

OSRM недоступен, отвечает не 2xx или code != "Ok" — OsrmUnavailable. Подменять
такой отказ прямой формулой нельзя (решение команды), поэтому /assign отвечает
503. Сетевые ошибки и таймауты повторяются MAX_RETRIES раз.
"""
from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Optional, Sequence

import httpx
from pydantic import BaseModel, Field, ValidationError

from app.core.time_matrix import SupportsLatLon

logger = logging.getLogger("app.osrm.client")

OSRM_URL_ENV = "ROUTEROAD_OSRM_URL"
OSRM_URL_DEFAULT = "http://osrm:5000"
OSRM_TIMEOUT_ENV = "ROUTEROAD_OSRM_TIMEOUT_S"
OSRM_TIMEOUT_DEFAULT_S = 10.0
# Совпадает с --max-table-size 500 в compose.yaml.
MAX_TABLE_LOCATIONS = 500
# Отдельный лимит osrm-routed для /route.
MAX_ROUTE_LOCATIONS = 100
# В блочном запросе источников + получателей не больше лимита: запрос не должен
# выглядеть как «обычная» таблица из большего числа точек, чем разрешает сервер.
BLOCK_SIDE = MAX_TABLE_LOCATIONS // 2
MAX_RETRIES = 2
# Округление координат до 6 знаков (~0,1 м): тот же ключ, что в OsrmMatrix.
COORD_PRECISION = 6

PointKey = tuple[float, float]


class OsrmUnavailable(Exception):
    """OSRM недоступен или вернул некорректный результат."""


class _LineString(BaseModel):
    type: Literal["LineString"]
    coordinates: list[tuple[
        Annotated[float, Field(strict=True, ge=-180, le=180)],
        Annotated[float, Field(strict=True, ge=-90, le=90)],
    ]] = Field(min_length=2)


def point_key(point: SupportsLatLon) -> PointKey:
    """Ключ точки — пара координат, округлённая до 6 знаков."""
    return (round(point.lat, COORD_PRECISION), round(point.lon, COORD_PRECISION))


@dataclass
class OsrmTable:
    """Таблица пар по индексам точек плюс привязка каждой точки к дороге.

    durations — секунды, distances — метры; None — пути между точками нет.
    snap_m[i] — на сколько метров i-я точка отстоит от ближайшей дороги (из
    sources/destinations ответа OSRM); request_time_s — сумма времени ответов.
    """

    durations: list[list[Optional[float]]]
    distances: list[list[Optional[float]]]
    snap_m: list[float]
    request_time_s: float

    def missing_pairs(self) -> int:
        """Сколько пар i != j вернули null хотя бы в одной аннотации."""
        count = 0
        for i, row in enumerate(self.durations):
            for j, duration in enumerate(row):
                if i == j:
                    continue
                if duration is None or self.distances[i][j] is None:
                    count += 1
        return count


def table_blocks(n: int) -> list[tuple[list[int], list[int]]]:
    """Индексы источников и получателей по запросам для n точек."""
    if n <= MAX_TABLE_LOCATIONS:
        return [(list(range(n)), list(range(n)))]
    sides = [list(range(start, min(start + BLOCK_SIDE, n)))
             for start in range(0, n, BLOCK_SIDE)]
    return [(sources, destinations)
            for sources in sides for destinations in sides]


def _timeout_from_env() -> float:
    raw = os.environ.get(OSRM_TIMEOUT_ENV)
    if raw is None:
        return OSRM_TIMEOUT_DEFAULT_S
    try:
        value = float(raw)
    except ValueError:
        logger.warning("%s=%r не число; беру %.1f с", OSRM_TIMEOUT_ENV, raw,
                       OSRM_TIMEOUT_DEFAULT_S)
        return OSRM_TIMEOUT_DEFAULT_S
    if value <= 0:
        logger.warning("%s=%r не положительное; беру %.1f с", OSRM_TIMEOUT_ENV,
                       raw, OSRM_TIMEOUT_DEFAULT_S)
        return OSRM_TIMEOUT_DEFAULT_S
    return value


class OsrmClient:
    """Один httpx.Client на расчёт; закрывается вместе с ним."""

    def __init__(self, base_url: str = OSRM_URL_DEFAULT, *,
                 timeout_s: float = OSRM_TIMEOUT_DEFAULT_S,
                 client: Optional[httpx.Client] = None,
                 max_retries: int = MAX_RETRIES) -> None:
        if timeout_s <= 0:
            raise ValueError("timeout_s должен быть положительным")
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.max_retries = max(0, max_retries)
        self._client = client
        self._owns_client = client is None

    @classmethod
    def from_env(cls) -> "OsrmClient":
        """Адрес и таймаут из окружения (compose задаёт http://osrm:5000)."""
        return cls(os.environ.get(OSRM_URL_ENV, OSRM_URL_DEFAULT),
                   timeout_s=_timeout_from_env())

    def table(self, points: Sequence[SupportsLatLon]) -> OsrmTable:
        """Матрица «все против всех» для точек в переданном порядке."""
        pts = list(points)
        if not pts:
            raise ValueError("нужна хотя бы одна точка")
        n = len(pts)
        durations: list[list[Optional[float]]] = [[None] * n for _ in range(n)]
        distances: list[list[Optional[float]]] = [[None] * n for _ in range(n)]
        snap_m = [0.0] * n
        elapsed_s = 0.0
        for sources, destinations in table_blocks(n):
            started = time.monotonic()
            payload = self._request(pts, sources, destinations)
            elapsed_s += time.monotonic() - started
            self._merge(payload, sources, destinations, durations, distances,
                        snap_m)
        return OsrmTable(durations=durations, distances=distances,
                         snap_m=snap_m, request_time_s=elapsed_s)

    def route(self, points: Sequence[SupportsLatLon]) -> list[tuple[float, float]]:
        """Полная линия [lon, lat] через остановки в порядке решения."""
        if len(points) < 2:
            raise ValueError("для линии нужны минимум две остановки")
        # У соседних запросов одна общая остановка. Разворот на ней разрешён,
        # как и при независимом расчёте переездов в /table.
        result: list[tuple[float, float]] = []
        for start in range(0, len(points) - 1, MAX_ROUTE_LOCATIONS - 1):
            block = points[start:start + MAX_ROUTE_LOCATIONS]
            path = "/route/v1/driving/" + ";".join(
                f"{p.lon:.6f},{p.lat:.6f}" for p in block)
            payload = self._json(self._get(path, {
                "geometries": "geojson", "overview": "full",
                "continue_straight": "false",
            }))
            try:
                geometry = payload["routes"][0]["geometry"]
                line = _LineString.model_validate(geometry).coordinates
            except (KeyError, IndexError, TypeError, ValidationError) as exc:
                raise OsrmUnavailable("OSRM не вернул линию маршрута") from exc
            if result and result[-1] != line[0]:
                raise OsrmUnavailable("разрыв между участками маршрута OSRM")
            result.extend(line[1:] if result else line)
        return result

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    def __enter__(self) -> "OsrmClient":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # --- внутреннее -------------------------------------------------------

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=self.timeout_s)
        return self._client

    def _request(self, pts: list[SupportsLatLon], sources: list[int],
                 destinations: list[int]) -> dict[str, Any]:
        """Один /table: блок координат плюс, если блоки не совпадают, индексы."""
        # Обычная таблица (источники и получатели — один и тот же список):
        # координаты в URL один раз и без параметров sources/destinations.
        # Блочный запрос: блок источников плюс блок получателей, индексы ниже
        # указывают серверу, где источники, а где получатели.
        if sources == destinations:
            coords = [pts[i] for i in sources]
        else:
            coords = [pts[i] for i in sources] + [pts[i] for i in destinations]
        path = "/table/v1/driving/" + ";".join(
            f"{p.lon:.6f},{p.lat:.6f}" for p in coords)
        params: dict[str, str] = {"annotations": "duration,distance"}
        if sources != destinations:
            params["sources"] = ";".join(str(i) for i in range(len(sources)))
            params["destinations"] = ";".join(
                str(len(sources) + i) for i in range(len(destinations)))
        payload = self._json(self._get(path, params))
        if len(payload.get("sources", [])) != len(sources) or \
                len(payload.get("destinations", [])) != len(destinations):
            raise OsrmUnavailable(
                f"OSRM вернул {len(payload.get('sources', []))} источников и "
                f"{len(payload.get('destinations', []))} получателей вместо "
                f"{len(sources)} и {len(destinations)}")
        return payload

    def _get(self, path: str, params: dict[str, str]) -> httpx.Response:
        url = f"{self.base_url}{path}"
        attempts = self.max_retries + 1
        last_error: Optional[BaseException] = None
        for attempt in range(1, attempts + 1):
            try:
                response = self._http().get(url, params=params)
            except httpx.TransportError as exc:
                # Сетевой сбой и таймаут — временные: пробуем ещё раз.
                last_error = exc
                logger.warning("OSRM: запрос не прошёл (попытка %d/%d): %s",
                               attempt, attempts, exc)
                continue
            if response.status_code >= 400:
                raise OsrmUnavailable(
                    f"OSRM ответил HTTP {response.status_code}: "
                    f"{response.text[:200]}")
            return response
        raise OsrmUnavailable(
            f"OSRM не отвечает в {self.base_url} после {attempts} попыток: "
            f"{last_error}") from last_error

    @staticmethod
    def _json(response: httpx.Response) -> dict[str, Any]:
        try:
            payload: dict[str, Any] = response.json()
        except ValueError as exc:
            raise OsrmUnavailable(
                f"OSRM прислал не JSON: {response.text[:200]}") from exc
        if not isinstance(payload, dict):
            raise OsrmUnavailable("OSRM вернул неожиданный формат ответа")
        if payload.get("code") != "Ok":
            raise OsrmUnavailable(
                f"OSRM вернул code={payload.get('code')!r}: "
                f"{str(payload)[:200]}")
        return payload

    @staticmethod
    def _merge(payload: dict[str, Any], sources: list[int],
               destinations: list[int],
               durations: list[list[Optional[float]]],
               distances: list[list[Optional[float]]],
               snap_m: list[float]) -> None:
        """Строки ответа раскладываются в общую таблицу по исходным индексам."""
        for a, source in enumerate(payload["sources"]):
            index = sources[a]
            snap_m[index] = max(snap_m[index], float(source["distance"]))
        for b, destination in enumerate(payload["destinations"]):
            index = destinations[b]
            snap_m[index] = max(snap_m[index], float(destination["distance"]))
        for a, i in enumerate(sources):
            for b, j in enumerate(destinations):
                durations[i][j] = _as_float(payload["durations"][a][b])
                distances[i][j] = _as_float(payload["distances"][a][b])


def _as_float(value: Any) -> Optional[float]:
    return None if value is None else float(value)

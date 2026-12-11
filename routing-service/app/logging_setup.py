"""Настройка логов приложения.

Уровень берётся из ROUTEROAD_LOG_LEVEL (по умолчанию INFO), формат — время,
уровень, имя логгера, вывод в stderr (uvicorn пишет свои строки туда же).

Хендлер ставится на корневой логгер, а уровень — на логгер "app": записи app.*
доходят до корневого хендлера по наследованию и печатаются один раз (логгеры
uvicorn настроены своим dictConfig с propagate=False), а caplog в тестах видит
их как обычно. Сторонние библиотеки при этом молчат: их уровень ограничивает
корневой логгер (WARNING по умолчанию).

Отдельно глушится шум «Unsupported upgrade request»: Java отдаёт на Python
HTTP/2-аппгрейд (Upgrade: h2c), и uvicorn на каждый такой запрос пишет два
WARNING, потому что websocket-реализация не установлена. Флаг --ws none в
установленном uvicorn есть в WS_PROTOCOLS, но не показан в --help и на этот шум
не влияет (проверено на живом сервере), поэтому filter вешается на логгер
uvicorn.error — остальные его предупреждения остаются видны.
"""
from __future__ import annotations

import logging
import os
import sys
from typing import Mapping

LOG_LEVEL_ENV = "ROUTEROAD_LOG_LEVEL"
DEFAULT_LEVEL = "INFO"
FORMAT = "%(asctime)s %(levelname)-8s %(name)s: %(message)s"
UVICORN_ERROR_LOGGER = "uvicorn.error"
# Строки, которые uvicorn пишет на каждый клиентский Upgrade-заголовок.
UPGRADE_NOISE = (
    "Unsupported upgrade request.",
    "No supported WebSocket library detected.",
)
# Пометка на нашем хендлере, чтобы не добавлять его дважды и отличить от
# хендлеров pytest/uvicorn.
HANDLER_MARKER = "_routeroad_stderr"


class UpgradeNoiseFilter(logging.Filter):
    """Убирает из логов предупреждения про upgrade от uvicorn."""

    def filter(self, record: logging.LogRecord) -> bool:
        message = str(record.getMessage())
        return not message.startswith(UPGRADE_NOISE)


_noise_filter = UpgradeNoiseFilter()


def level_from_env(env: Mapping[str, str] | None = None) -> int:
    """Числовой уровень из ROUTEROAD_LOG_LEVEL; неверное имя — возврат к INFO."""
    source = os.environ if env is None else env
    raw = (source.get(LOG_LEVEL_ENV) or DEFAULT_LEVEL).strip().upper()
    value = logging.getLevelName(raw)
    if not isinstance(value, int):
        sys.stderr.write(
            "%s=%r не уровень; беру %s\n" % (LOG_LEVEL_ENV, raw, DEFAULT_LEVEL)
        )
        return int(logging.getLevelName(DEFAULT_LEVEL))
    return int(value)


def silence_upgrade_noise() -> None:
    logger = logging.getLogger(UVICORN_ERROR_LOGGER)
    if not any(isinstance(f, UpgradeNoiseFilter) for f in logger.filters):
        logger.addFilter(_noise_filter)


def configure_logging(env: Mapping[str, str] | None = None) -> int:
    """Идемпотентно настраивает логи; возвращает выбранный уровень."""
    level = level_from_env(env)
    root = logging.getLogger()
    if not any(getattr(h, HANDLER_MARKER, False) for h in root.handlers):
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(logging.Formatter(FORMAT))
        handler.setLevel(level)
        setattr(handler, HANDLER_MARKER, True)
        root.addHandler(handler)
    logging.getLogger("app").setLevel(level)
    silence_upgrade_noise()
    return level

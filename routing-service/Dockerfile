# Образ API-сервиса: пакет с extras api и db, запуск uvicorn не от root.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1

WORKDIR /srv/routing-service

# Всё нужное для установки пакета: метаданные и код.
COPY pyproject.toml README.md ./
COPY app ./app

RUN pip install --no-cache-dir .[api,db]

# Сервер работает от непривилегированного пользователя.
RUN useradd --create-home --shell /usr/sbin/nologin appuser
USER appuser

EXPOSE 8000

# Пакет установлен в site-packages, cwd для импорта app не важен.
#
# Флаг --ws none сюда не добавляем. В --help uvicorn 0.56 (версия в образе)
# такого значения нет: --ws принимает auto|websockets|websockets-sansio|wsproto,
# а none проходит только потому, что есть во внутреннем словаре WS_PROTOCOLS.
# На живой проверке с --ws none шум не исчез: Java шлёт на Python HTTP/2-апгрейд
# (Upgrade: h2c), и uvicorn пишет «Unsupported upgrade request.» при любом
# выбранном ws-протоколе, а «No supported WebSocket library detected.» — потому
# что websocket-библиотеки в образе нет. Глушит эти две строки фильтр из
# app/logging_setup.py (silence_upgrade_noise), который ставится при импорте
# приложения; остальные предупреждения uvicorn.error по-прежнему видны.
CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8000"]

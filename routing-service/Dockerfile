# Образ API-сервиса: пакет с extras api, запуск uvicorn не от root.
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
CMD ["uvicorn", "app.api.main:app", "--host", "0.0.0.0", "--port", "8000"]

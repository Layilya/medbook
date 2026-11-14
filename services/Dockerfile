# Один Dockerfile для всех Python-сервисов: docker compose передаёт имя сервиса через SERVICE.
FROM python:3.12-slim

ARG SERVICE
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/libs \
    SERVICE_NAME=${SERVICE}-service

WORKDIR /app

COPY libs/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

COPY libs/medbook_common /app/libs/medbook_common
COPY db /app/db
COPY services/${SERVICE}/app /app/app

# Не запускаем приложение от root
RUN useradd --system --uid 10001 --no-create-home appuser
USER 10001

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]

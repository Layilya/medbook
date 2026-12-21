FROM python:3.12-slim
WORKDIR /app
COPY infra/ops /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN mkdir -p /state /collector-state && chown 10001:10001 /state
USER 10001

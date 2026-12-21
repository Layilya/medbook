"""Наблюдаемость HTTP: request_id, access-лог, метрики Prometheus (4 золотых сигнала), /health, /metrics."""
import logging
import socket
import time
import uuid
from typing import Awaitable, Callable, Optional

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Gauge, Histogram, generate_latest

from .logs import SERVICE_NAME, log_event, request_id_ctx

# Traffic + Errors
REQUESTS = Counter(
    "http_requests_total", "Количество HTTP-запросов", ["service", "method", "route", "status"]
)
# Latency
LATENCY = Histogram(
    "http_request_duration_seconds",
    "Длительность обработки HTTP-запросов",
    ["service", "method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5),
)
# Saturation (упрощённо: сколько запросов обрабатывается одновременно)
IN_PROGRESS = Gauge("http_requests_in_progress", "Запросы в обработке", ["service"])

SKIP_PATHS = {"/metrics", "/health"}
access_log = logging.getLogger("access")
app_log = logging.getLogger("app")


def setup_observability(
    app: FastAPI, health_check: Optional[Callable[[], Awaitable[dict]]] = None
) -> None:
    @app.middleware("http")
    async def observability(request: Request, call_next):
        rid = request.headers.get("x-request-id") or uuid.uuid4().hex
        token = request_id_ctx.set(rid)
        start = time.perf_counter()
        status = 500
        IN_PROGRESS.labels(SERVICE_NAME).inc()
        try:
            response = await call_next(request)
            status = response.status_code
        except Exception:
            app_log.exception("unhandled error")
            response = JSONResponse(
                {"detail": "Внутренняя ошибка сервиса", "request_id": rid}, status_code=500
            )
        finally:
            IN_PROGRESS.labels(SERVICE_NAME).dec()
            duration = time.perf_counter() - start
            route = getattr(request.scope.get("route"), "path", "unmatched")
            if request.url.path not in SKIP_PATHS:
                REQUESTS.labels(SERVICE_NAME, request.method, route, str(status)).inc()
                LATENCY.labels(SERVICE_NAME, request.method, route).observe(duration)
                log_event(
                    access_log,
                    logging.INFO,
                    "request",
                    method=request.method,
                    path=request.url.path,
                    route=route,
                    status=status,
                    duration_ms=round(duration * 1000, 1),
                    user_id=request.headers.get("x-user-id"),
                )
            request_id_ctx.reset(token)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Instance-ID"] = socket.gethostname()
        return response

    @app.get("/hello")
    async def hello():
        """Микросервис-заглушка (hello-world) из минимального сценария этапа 2."""
        return {"message": "Hello, world!", "service": SERVICE_NAME}

    @app.get("/health", include_in_schema=False)
    async def health():
        details: dict = {}
        if health_check is not None:
            try:
                details = await health_check()
            except Exception as exc:  # зависимость, без которой сервис не работает, недоступна
                return JSONResponse(
                    {"status": "fail", "service": SERVICE_NAME, "error": str(exc)}, status_code=503
                )
        return {"status": "ok", "service": SERVICE_NAME, **details}

    @app.get("/metrics", include_in_schema=False)
    async def metrics():
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

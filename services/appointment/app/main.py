"""appointment-service: расписание врачей (слоты) и записи пациентов.

Владелец инварианта «на один слот — не более одной активной записи».
* Запись на приём — ACID-транзакция в appointment_db (UPDATE ... WHERE status='free').
* POST /appointments идемпотентен по заголовку Idempotency-Key.
* События (appointment.created / appointment.cancelled) пишутся в таблицу outbox в той же
  транзакции и публикуются в RabbitMQ фоновым процессом (Transactional Outbox) — событие не
  теряется, даже если брокер был недоступен в момент записи.
* Свободные слоты кэшируются в Redis, кэш инвалидируется при записи/отмене.
"""
import asyncio
import datetime as dt
import hashlib
import json
import logging
import os
import uuid
from contextlib import asynccontextmanager
from typing import Optional
from zoneinfo import ZoneInfo

import aio_pika
import asyncpg
import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Response
from fastapi.responses import JSONResponse
from prometheus_client import Counter, Gauge
from pydantic import BaseModel, Field, model_validator

from medbook_common import mq
from medbook_common.cache import Cache
from medbook_common.db import create_pool, load_schema, ping, row_to_dict, run_migrations
from medbook_common.logs import log_event, request_id_ctx, setup_logging
from medbook_common.security import User, current_user, require_roles
from medbook_common.web import setup_observability

setup_logging()
log = logging.getLogger("appointment")

TZ = ZoneInfo(os.getenv("TZ_NAME", "Europe/Moscow"))
CATALOG_URL = os.getenv("CATALOG_URL", "http://catalog-service:8000")
SLOTS_CACHE_TTL = int(os.getenv("SLOTS_CACHE_TTL_SECONDS", "30"))
MAX_SLOTS_PER_REQUEST = 48

BOOKINGS = Counter("appointments_booking_total", "Результаты попыток записи", ["result"])
OUTBOX_PENDING = Gauge("outbox_pending_events", "Неопубликованные события в outbox")
OUTBOX_PUBLISHED = Counter("outbox_published_total", "Опубликованные события")

SCHEMA = load_schema("appointment")  # SQL-файл db/appointment.sql


# ---------------------------------------------------------------- Outbox relay
async def outbox_relay(app: FastAPI) -> None:
    """Публикует события из outbox в RabbitMQ. FOR UPDATE SKIP LOCKED позволяет нескольким
    репликам сервиса работать параллельно без двойной отправки одного и того же события."""
    connection = None
    exchange = None
    delay = 1.0
    while True:
        try:
            if exchange is None:
                connection = await mq.connect()
                channel = await connection.channel(publisher_confirms=True)
                exchange, _ = await mq.declare_topology(channel)
                app.state.broker_connected = True
                log.info("outbox relay connected to broker")
            async with app.state.pool.acquire() as conn:
                async with conn.transaction():
                    rows = await conn.fetch(
                        "SELECT id, event_id, event_type, payload, request_id FROM outbox "
                        "WHERE published_at IS NULL ORDER BY id LIMIT 50 FOR UPDATE SKIP LOCKED"
                    )
                    for row in rows:
                        body = {"event_id": str(row["event_id"]), "event_type": row["event_type"], **row["payload"]}
                        message = aio_pika.Message(
                            body=json.dumps(body, ensure_ascii=False).encode(),
                            content_type="application/json",
                            delivery_mode=aio_pika.DeliveryMode.PERSISTENT,  # переживёт рестарт брокера
                            message_id=str(row["event_id"]),
                            type=row["event_type"],
                            headers={"x-request-id": row["request_id"] or "-"},
                        )
                        # publisher confirms: ждём подтверждения от брокера
                        await exchange.publish(message, routing_key=row["event_type"], timeout=5)
                        await conn.execute("UPDATE outbox SET published_at = now() WHERE id = $1", row["id"])
                        OUTBOX_PUBLISHED.inc()
                pending = await conn.fetchval("SELECT count(*) FROM outbox WHERE published_at IS NULL")
            OUTBOX_PENDING.set(pending)
            if rows:
                log_event(log, logging.INFO, "outbox events published", count=len(rows))
            delay = 1.0
            await asyncio.sleep(0.5 if rows else 1.0)
        except asyncio.CancelledError:
            if connection is not None:
                await connection.close()
            raise
        except Exception as exc:
            app.state.broker_connected = False
            log_event(log, logging.WARNING, "outbox relay error, will retry", error=str(exc))
            if connection is not None:
                try:
                    await connection.close()
                except Exception:
                    pass
            connection, exchange = None, None
            await asyncio.sleep(delay)
            delay = min(delay * 2, 10.0)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = await create_pool()
    app.state.cache = Cache()
    app.state.http = httpx.AsyncClient(timeout=httpx.Timeout(2.0))
    app.state.broker_connected = False
    await run_migrations(app.state.pool, SCHEMA, lock_key=3001)
    relay = asyncio.create_task(outbox_relay(app))
    yield
    relay.cancel()
    try:
        await relay
    except asyncio.CancelledError:
        pass
    await app.state.http.aclose()
    await app.state.cache.close()
    await app.state.pool.close()


app = FastAPI(title="MedBook · appointment-service", lifespan=lifespan)


async def health() -> dict:
    result = await ping(app.state.pool)
    result["cache"] = await app.state.cache.status()
    result["broker"] = "ok" if app.state.broker_connected else "down"
    return result


setup_observability(app, health_check=health)


# ---------------------------------------------------------------- helpers
def slots_cache_key(doctor_id: int, day: dt.date) -> str:
    return f"slots:{doctor_id}:{day.isoformat()}"


async def invalidate_slots(doctor_id: int, starts_at: dt.datetime) -> None:
    await app.state.cache.delete(slots_cache_key(doctor_id, starts_at.astimezone(TZ).date()))


def serialize(row) -> dict:
    return row_to_dict(row, tz=TZ)


async def add_outbox(conn: asyncpg.Connection, event_type: str, appt) -> None:
    payload = {
        "occurred_at": dt.datetime.now(TZ).isoformat(),
        "appointment_id": appt["id"],
        "patient_id": appt["patient_id"],
        "patient_email": appt["patient_email"],
        "doctor_id": appt["doctor_id"],
        "doctor_name": appt["doctor_name"],
        "clinic": appt["clinic"],
        "starts_at": appt["starts_at"].astimezone(TZ).isoformat(),
    }
    await conn.execute(
        "INSERT INTO outbox (event_id, event_type, payload, request_id) VALUES ($1, $2, $3, $4)",
        uuid.uuid4(), event_type, payload, request_id_ctx.get(),
    )


async def fetch_doctor(doctor_id: int) -> Optional[dict]:
    """Синхронный вызов catalog-service: таймаут 2с + 3 попытки с экспоненциальной паузой.
    GET идемпотентен, поэтому повторять безопасно."""
    last_error = ""
    for attempt in range(3):
        try:
            resp = await app.state.http.get(
                f"{CATALOG_URL}/internal/doctors/{doctor_id}",
                headers={"X-Request-ID": request_id_ctx.get()},
            )
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return resp.json()
        except (httpx.TransportError, httpx.HTTPStatusError) as exc:
            last_error = str(exc)
            await asyncio.sleep(0.2 * 2**attempt)
    log_event(log, logging.ERROR, "catalog-service unavailable", error=last_error)
    raise HTTPException(503, "Каталог врачей временно недоступен, попробуйте позже")


# ---------------------------------------------------------------- slots
class SlotsIn(BaseModel):
    doctor_id: int
    date: dt.date
    start_time: dt.time = Field(description="Начало приёма, местное время (например 09:00)")
    end_time: dt.time = Field(description="Окончание приёма, местное время (например 13:00)")
    duration_min: int = Field(default=30, ge=5, le=240)

    @model_validator(mode="after")
    def check_interval(self):
        if self.end_time <= self.start_time:
            raise ValueError("end_time должен быть позже start_time")
        return self


@app.post("/appointments/slots", status_code=201)
async def create_slots(body: SlotsIn, admin: User = Depends(require_roles("admin"))):
    doctor = await fetch_doctor(body.doctor_id)
    if doctor is None or not doctor.get("is_active", True):
        raise HTTPException(404, "Врач не найден")
    start = dt.datetime.combine(body.date, body.start_time, tzinfo=TZ)
    end = dt.datetime.combine(body.date, body.end_time, tzinfo=TZ)
    step = dt.timedelta(minutes=body.duration_min)
    times = []
    while start + step <= end and len(times) < MAX_SLOTS_PER_REQUEST:
        times.append(start)
        start += step
    created = 0
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            for starts_at in times:
                inserted = await conn.fetchval(
                    "INSERT INTO slots (doctor_id, doctor_name, clinic, starts_at, duration_min) "
                    "VALUES ($1, $2, $3, $4, $5) ON CONFLICT (doctor_id, starts_at) DO NOTHING RETURNING id",
                    body.doctor_id, doctor["full_name"], doctor.get("clinic"), starts_at, body.duration_min,
                )
                created += inserted is not None
    await app.state.cache.delete(slots_cache_key(body.doctor_id, body.date))
    log_event(log, logging.INFO, "slots created", doctor_id=body.doctor_id, created=created, admin_id=admin.id)
    return {"doctor_id": body.doctor_id, "date": body.date.isoformat(), "created": created, "requested": len(times)}


@app.get("/appointments/slots")
async def list_free_slots(response: Response, doctor_id: int, date: dt.date):
    """Публичная «витрина» свободных слотов. Может отставать от БД на TTL кэша —
    окончательное решение всё равно принимает транзакция записи (источник истины — БД)."""
    key = slots_cache_key(doctor_id, date)
    data = await app.state.cache.get_json(key)
    if data is not None:
        response.headers["X-Cache"] = "HIT"
        return data
    day_start = dt.datetime.combine(date, dt.time.min, tzinfo=TZ)
    rows = await app.state.pool.fetch(
        "SELECT id, doctor_id, doctor_name, clinic, starts_at, duration_min FROM slots "
        "WHERE doctor_id = $1 AND starts_at >= $2 AND starts_at < $3 "
        "AND status = 'free' AND starts_at > now() ORDER BY starts_at",
        doctor_id, day_start, day_start + dt.timedelta(days=1),
    )
    data = [serialize(r) for r in rows]
    await app.state.cache.set_json(key, data, SLOTS_CACHE_TTL)
    response.headers["X-Cache"] = "MISS"
    return data


@app.delete("/appointments/slots/{slot_id}")
async def delete_slot(slot_id: int, admin: User = Depends(require_roles("admin"))):
    """Администратор удаляет свободный слот (SQL DELETE). Занятый слот или слот с историей
    записей удалить нельзя — иначе потеряется связь с записями пациентов."""
    try:
        row = await app.state.pool.fetchrow(
            "DELETE FROM slots WHERE id = $1 AND status = 'free' RETURNING id, doctor_id, starts_at", slot_id
        )
    except asyncpg.ForeignKeyViolationError:
        raise HTTPException(409, "У слота есть история записей, удалить нельзя")
    if row is None:
        exists = await app.state.pool.fetchval("SELECT status FROM slots WHERE id = $1", slot_id)
        if exists is None:
            raise HTTPException(404, "Слот не найден")
        raise HTTPException(409, "Слот занят, удалить нельзя")
    await invalidate_slots(row["doctor_id"], row["starts_at"])
    log_event(log, logging.INFO, "slot deleted", slot_id=slot_id, admin_id=admin.id)
    return {"deleted": slot_id}


# ---------------------------------------------------------------- appointments
class BookingIn(BaseModel):
    slot_id: int
    comment: Optional[str] = Field(default=None, max_length=500)


async def _book(conn: asyncpg.Connection, user: User, body: BookingIn):
    """Проверка и фиксация — одна атомарная операция: UPDATE с условием status='free'.
    Параллельная транзакция заблокируется на строке и после коммита первой получит 0 строк."""
    slot = await conn.fetchrow(
        "UPDATE slots SET status = 'booked' WHERE id = $1 AND status = 'free' AND starts_at > now() "
        "RETURNING id, doctor_id, doctor_name, clinic, starts_at",
        body.slot_id,
    )
    if slot is None:
        existing = await conn.fetchrow("SELECT status, starts_at FROM slots WHERE id = $1", body.slot_id)
        if existing is None:
            return 404, {"detail": "Слот не найден"}, None
        if existing["starts_at"] <= dt.datetime.now(dt.timezone.utc):
            return 422, {"detail": "Нельзя записаться на прошедшее время"}, None
        return 409, {"detail": "Слот уже занят"}, None
    appt = await conn.fetchrow(
        "INSERT INTO appointments (slot_id, patient_id, patient_email, doctor_id, doctor_name, clinic, starts_at, comment) "
        "VALUES ($1, $2, $3, $4, $5, $6, $7, $8) RETURNING *",
        slot["id"], user.id, user.email, slot["doctor_id"], slot["doctor_name"],
        slot["clinic"], slot["starts_at"], body.comment,
    )
    await add_outbox(conn, "appointment.created", appt)  # в той же транзакции!
    return 201, serialize(appt), slot


@app.post("/appointments", status_code=201)
async def book_appointment(
    body: BookingIn,
    user: User = Depends(require_roles("patient")),
    idempotency_key: Optional[str] = Header(default=None, alias="Idempotency-Key"),
):
    if not idempotency_key or not (8 <= len(idempotency_key) <= 100):
        raise HTTPException(400, "Нужен заголовок Idempotency-Key (8–100 символов), например UUID")
    request_hash = hashlib.sha256(json.dumps(body.model_dump(), sort_keys=True).encode()).hexdigest()

    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            # Если параллельно идёт запрос с тем же ключом, INSERT подождёт его коммита
            first_time = await conn.fetchval(
                "INSERT INTO idempotency_keys (patient_id, key, request_hash) VALUES ($1, $2, $3) "
                "ON CONFLICT DO NOTHING RETURNING 1",
                user.id, idempotency_key, request_hash,
            )
            if not first_time:
                saved = await conn.fetchrow(
                    "SELECT request_hash, response_status, response_body FROM idempotency_keys "
                    "WHERE patient_id = $1 AND key = $2",
                    user.id, idempotency_key,
                )
                if saved["request_hash"] != request_hash:
                    raise HTTPException(422, "Idempotency-Key уже использован с другими данными")
                if saved["response_status"] is None:
                    raise HTTPException(409, "Запрос с этим ключом ещё обрабатывается")
                BOOKINGS.labels("replayed").inc()
                log_event(log, logging.INFO, "idempotent replay", key=idempotency_key)
                return JSONResponse(
                    saved["response_body"],
                    status_code=saved["response_status"],
                    headers={"Idempotent-Replayed": "true"},
                )
            status, response_body, slot = await _book(conn, user, body)
            await conn.execute(
                "UPDATE idempotency_keys SET response_status = $3, response_body = $4 "
                "WHERE patient_id = $1 AND key = $2",
                user.id, idempotency_key, status, response_body,
            )

    result = {201: "created", 404: "not_found", 409: "conflict", 422: "past"}.get(status, "other")
    BOOKINGS.labels(result).inc()
    if slot is not None:
        await invalidate_slots(slot["doctor_id"], slot["starts_at"])
        log_event(log, logging.INFO, "appointment booked",
                  appointment_id=response_body["id"], slot_id=body.slot_id, patient_id=user.id)
    else:
        log_event(log, logging.INFO, "booking rejected", slot_id=body.slot_id, status=status)
    return JSONResponse(response_body, status_code=status)


@app.get("/appointments/me")
async def my_appointments(user: User = Depends(current_user)):
    rows = await app.state.pool.fetch(
        "SELECT * FROM appointments WHERE patient_id = $1 ORDER BY starts_at DESC LIMIT 100", user.id
    )
    return [serialize(r) for r in rows]


@app.get("/appointments/{appointment_id}")
async def get_appointment(appointment_id: int, user: User = Depends(current_user)):
    row = await app.state.pool.fetchrow("SELECT * FROM appointments WHERE id = $1", appointment_id)
    # Контекстная авторизация: чужую запись видит только администратор.
    # Отвечаем 404, а не 403, чтобы не раскрывать существование чужих записей (защита от IDOR).
    if row is None or (user.role != "admin" and row["patient_id"] != user.id):
        raise HTTPException(404, "Запись не найдена")
    return serialize(row)


@app.post("/appointments/{appointment_id}/cancel")
async def cancel_appointment(appointment_id: int, user: User = Depends(current_user)):
    """Отмена — компенсирующее действие: запись -> cancelled, слот -> free, событие в outbox.
    Повторная отмена ничего не меняет (идемпотентно)."""
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            appt = await conn.fetchrow("SELECT * FROM appointments WHERE id = $1 FOR UPDATE", appointment_id)
            if appt is None or (user.role != "admin" and appt["patient_id"] != user.id):
                raise HTTPException(404, "Запись не найдена")
            if appt["status"] == "cancelled":
                return serialize(appt)
            if appt["starts_at"] <= dt.datetime.now(dt.timezone.utc):
                raise HTTPException(409, "Нельзя отменить прошедший приём")
            appt = await conn.fetchrow(
                "UPDATE appointments SET status = 'cancelled', cancelled_at = now() WHERE id = $1 RETURNING *",
                appointment_id,
            )
            await conn.execute("UPDATE slots SET status = 'free' WHERE id = $1", appt["slot_id"])
            await add_outbox(conn, "appointment.cancelled", appt)
    await invalidate_slots(appt["doctor_id"], appt["starts_at"])
    log_event(log, logging.INFO, "appointment cancelled", appointment_id=appointment_id, by_user=user.id)
    return serialize(appt)

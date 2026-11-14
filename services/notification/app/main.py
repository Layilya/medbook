"""notification-service: асинхронные уведомления пациентам.

Подписан на события appointment.* из RabbitMQ. Отправка email/SMS эмулируется (пишется в лог
и в notification_db). Обработка идемпотентна по event_id: повторная доставка того же
сообщения не создаёт второе уведомление. Сообщения, которые не удалось обработать за
3 попытки, уходят в DLQ (notification.appointments.dlq).
"""
import asyncio
import datetime as dt
import json
import logging
import uuid
from contextlib import asynccontextmanager

import aio_pika
from fastapi import Depends, FastAPI
from prometheus_client import Counter

from medbook_common import mq
from medbook_common.db import create_pool, load_schema, ping, row_to_dict, run_migrations
from medbook_common.logs import log_event, request_id_ctx, setup_logging
from medbook_common.security import User, current_user
from medbook_common.web import setup_observability

setup_logging()
log = logging.getLogger("notification")

MESSAGES = Counter("notification_messages_total", "Обработанные сообщения", ["result"])

SCHEMA = load_schema("notification")  # SQL-файл db/notification.sql

TEMPLATES = {
    "appointment.created": "Вы записаны к врачу {doctor} ({clinic}) на {when}. Номер записи: {id}.",
    "appointment.cancelled": "Запись №{id} к врачу {doctor} на {when} отменена.",
}


def render(event_type: str, event: dict) -> str:
    when = dt.datetime.fromisoformat(event["starts_at"]).strftime("%d.%m.%Y %H:%M")
    return TEMPLATES[event_type].format(
        doctor=event["doctor_name"], clinic=event.get("clinic") or "клиника", when=when, id=event["appointment_id"]
    )


async def process_event(event_id: uuid.UUID, event_type: str, event: dict) -> None:
    text = render(event_type, event)
    inserted = await app.state.pool.fetchval(
        "INSERT INTO notifications (event_id, event_type, patient_id, recipient, message) "
        "VALUES ($1, $2, $3, $4, $5) ON CONFLICT (event_id) DO NOTHING RETURNING id",
        event_id, event_type, event["patient_id"], event["patient_email"], text,
    )
    if inserted is None:
        MESSAGES.labels("duplicate").inc()
        log_event(log, logging.INFO, "duplicate event skipped", event_id=str(event_id))
        return
    # Эмуляция отправки (в реальной системе — SMTP / SMS-шлюз)
    MESSAGES.labels("processed").inc()
    log_event(log, logging.INFO, "notification sent (emulated)",
              event_id=str(event_id), event_type=event_type, channel="email", patient_id=event["patient_id"])


async def handle_message(message: aio_pika.abc.AbstractIncomingMessage) -> None:
    token = request_id_ctx.set(str((message.headers or {}).get("x-request-id", "-")))
    try:
        try:
            event = json.loads(message.body)
            event_id = uuid.UUID(event["event_id"])
            event_type = event["event_type"]
        except (ValueError, KeyError, TypeError) as exc:
            # «Ядовитое» сообщение: повторять бессмысленно — сразу в DLQ
            MESSAGES.labels("dead_lettered").inc()
            log_event(log, logging.ERROR, "malformed message -> DLQ", error=str(exc))
            await message.reject(requeue=False)
            return
        if event_type not in TEMPLATES:
            MESSAGES.labels("ignored").inc()
            await message.ack()
            return
        for attempt in range(1, 4):
            try:
                await process_event(event_id, event_type, event)
                await message.ack()
                return
            except Exception as exc:
                log_event(log, logging.WARNING, "processing failed", attempt=attempt, error=str(exc))
                await asyncio.sleep(0.5 * attempt)
        MESSAGES.labels("dead_lettered").inc()
        log_event(log, logging.ERROR, "giving up -> DLQ", event_id=str(event_id))
        await message.reject(requeue=False)
    finally:
        request_id_ctx.reset(token)


async def consume_forever(app: FastAPI) -> None:
    while True:
        connection = None
        try:
            connection = await mq.connect()
            app.state.mq_connection = connection
            channel = await connection.channel()
            await channel.set_qos(prefetch_count=10)
            _, queue = await mq.declare_topology(channel)
            await queue.consume(handle_message)
            log.info("consumer started")
            # Следим за соединением: если узел кластера упал (heartbeat не пришёл),
            # переподключаемся к другому узлу и заново подписываемся на очередь.
            check_channel = await connection.channel()
            while not connection.is_closed:
                await asyncio.sleep(3)
                if not await mq.is_alive(check_channel):
                    break
            log_event(log, logging.WARNING, "broker connection lost, switching node")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log_event(log, logging.WARNING, "consumer error, retrying", error=str(exc))
            await asyncio.sleep(2)
        finally:
            if connection is not None and not connection.is_closed:
                try:
                    await connection.close()
                except Exception:
                    pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = await create_pool()
    app.state.mq_connection = None
    await run_migrations(app.state.pool, SCHEMA, lock_key=4001)
    consumer = asyncio.create_task(consume_forever(app))
    yield
    consumer.cancel()
    try:
        await consumer
    except asyncio.CancelledError:
        pass
    if app.state.mq_connection is not None and not app.state.mq_connection.is_closed:
        try:
            await app.state.mq_connection.close()
        except Exception:
            pass
    await app.state.pool.close()


app = FastAPI(title="MedBook · notification-service", lifespan=lifespan)


async def health() -> dict:
    result = await ping(app.state.pool)
    conn = app.state.mq_connection
    result["broker"] = "ok" if conn is not None and not conn.is_closed else "down"
    return result


setup_observability(app, health_check=health)


@app.get("/notifications/me")
async def my_notifications(user: User = Depends(current_user)):
    rows = await app.state.pool.fetch(
        "SELECT id, event_type, channel, message, created_at FROM notifications "
        "WHERE patient_id = $1 ORDER BY created_at DESC LIMIT 50",
        user.id,
    )
    return [row_to_dict(r) for r in rows]

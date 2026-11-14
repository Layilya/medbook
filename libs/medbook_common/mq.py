"""RabbitMQ: подключение к кластеру и общая топология (exchange событий, очередь уведомлений, DLQ).

Брокер — кластер из 3 узлов. Очереди quorum: каждое сообщение реплицируется на все узлы
(протокол Raft), у очереди есть лидер (master) и последователи (standby). При падении
лидера оставшиеся узлы выбирают нового, а клиенты переподключаются к живому узлу.
"""
import asyncio
import itertools
import random
import logging
import os
from typing import List, Optional

import aio_pika

from .logs import log_event

log = logging.getLogger("mq")

EVENTS_EXCHANGE = "medbook.events"       # topic: appointment.created, appointment.cancelled
DEAD_LETTER_EXCHANGE = "medbook.dlx"
NOTIFY_QUEUE = "notification.appointments"
NOTIFY_DLQ = NOTIFY_QUEUE + ".dlq"        # сообщения, которые не удалось обработать
HEARTBEAT_SECONDS = 5                     # быстро замечаем «молча» умерший узел


def _urls() -> List[str]:
    raw = os.getenv("RABBITMQ_URLS") or os.environ["RABBITMQ_URL"]
    urls = []
    for u in (x.strip() for x in raw.split(",")):
        if u:
            urls.append(u + ("&" if "?" in u else "?") + f"heartbeat={HEARTBEAT_SECONDS}")
    return urls


_URLS: Optional[List[str]] = None
_cycle = None


async def connect(attempts: int = 1) -> aio_pika.abc.AbstractConnection:
    """Подключается к первому живому узлу кластера. Каждый следующий вызов начинает
    со следующего узла, поэтому после падения узла клиент уходит на другой."""
    global _URLS, _cycle
    if _URLS is None:
        _URLS = _urls()
        # каждый процесс начинает со случайного узла — клиенты распределяются по кластеру
        offset = random.randrange(len(_URLS))
        _cycle = itertools.cycle([(offset + i) % len(_URLS) for i in range(len(_URLS))])
    last_exc: Exception = RuntimeError("no attempts")
    delay = 1.0
    for attempt in range(1, attempts + 1):
        start = next(_cycle)
        for i in range(len(_URLS)):
            url = _URLS[(start + i) % len(_URLS)]
            host = url.split("@")[-1].split("/")[0]
            try:
                conn = await aio_pika.connect(url, timeout=5)
                log_event(log, logging.INFO, "connected to broker node", node=host)
                return conn
            except Exception as exc:
                last_exc = exc
                log_event(log, logging.WARNING, "broker node unavailable", node=host, error=str(exc))
        if attempt < attempts:
            await asyncio.sleep(delay)
            delay = min(delay * 2, 5.0)
    raise last_exc


async def is_alive(channel: aio_pika.abc.AbstractChannel, timeout: float = 3.0) -> bool:
    """Активная проверка узла: лёгкий запрос к брокеру с таймаутом. Нужна потому, что при
    аварийном падении узла (kill) TCP-соединение не закрывается, а «зависает»."""
    try:
        await asyncio.wait_for(channel.declare_queue(NOTIFY_QUEUE, passive=True), timeout)
        return True
    except Exception:
        return False


async def declare_topology(channel: aio_pika.abc.AbstractChannel):
    """Идемпотентное объявление. Вызывается и издателем, и потребителем, чтобы события
    не терялись, даже если потребитель ещё не стартовал."""
    events = await channel.declare_exchange(EVENTS_EXCHANGE, aio_pika.ExchangeType.TOPIC, durable=True)
    dlx = await channel.declare_exchange(DEAD_LETTER_EXCHANGE, aio_pika.ExchangeType.DIRECT, durable=True)
    dlq = await channel.declare_queue(NOTIFY_DLQ, durable=True, arguments={"x-queue-type": "quorum"})
    await dlq.bind(dlx, routing_key=NOTIFY_QUEUE)
    queue = await channel.declare_queue(
        NOTIFY_QUEUE,
        durable=True,
        arguments={
            "x-queue-type": "quorum",                 # реплика на каждом узле кластера
            "x-dead-letter-exchange": DEAD_LETTER_EXCHANGE,
            "x-dead-letter-routing-key": NOTIFY_QUEUE,
        },
    )
    await queue.bind(events, routing_key="appointment.*")
    return events, queue

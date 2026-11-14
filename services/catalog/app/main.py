"""catalog-service: специальности, клиники, врачи.

Read-heavy сервис: чтение через Redis (cache-aside), запись — в PostgreSQL с инвалидацией кэша.
Источник истины — catalog_db. Если Redis недоступен, сервис продолжает работать через БД.
"""
import logging
import os
from contextlib import asynccontextmanager
from typing import Optional

import asyncpg
from fastapi import Depends, FastAPI, HTTPException, Response
from pydantic import BaseModel, Field

from medbook_common.cache import Cache
from medbook_common.db import create_pool, load_schema, ping, row_to_dict, run_migrations
from medbook_common.logs import log_event, setup_logging
from medbook_common.security import User, require_roles
from medbook_common.web import setup_observability

setup_logging()
log = logging.getLogger("catalog")

CACHE_TTL = int(os.getenv("CACHE_TTL_SECONDS", "60"))
DICT_TTL = 300  # справочники меняются редко

SCHEMA = load_schema("catalog")  # SQL-файл db/catalog.sql

SEED_SPECIALTIES = ["Терапевт", "Кардиолог", "Невролог", "Офтальмолог", "Стоматолог", "Педиатр"]
SEED_CLINICS = [
    ("Клиника «Здоровье» на Тверской", "Москва, ул. Тверская, 10"),
    ("Клиника «Здоровье» на Арбате", "Москва, ул. Арбат, 25"),
]
SEED_DOCTORS = [
    ("Иванова Анна Сергеевна", "Терапевт", 0, 12),
    ("Петров Дмитрий Олегович", "Кардиолог", 0, 18),
    ("Смирнова Елена Викторовна", "Невролог", 1, 9),
    ("Кузнецов Артём Игоревич", "Офтальмолог", 1, 6),
    ("Соколова Мария Андреевна", "Педиатр", 0, 15),
    ("Волков Павел Николаевич", "Терапевт", 1, 4),
]


async def seed(conn: asyncpg.Connection) -> None:
    if await conn.fetchval("SELECT count(*) FROM doctors") > 0:
        return
    for name in SEED_SPECIALTIES:
        await conn.execute("INSERT INTO specialties (name) VALUES ($1) ON CONFLICT DO NOTHING", name)
    for name, address in SEED_CLINICS:
        await conn.execute(
            "INSERT INTO clinics (name, address) VALUES ($1, $2) ON CONFLICT DO NOTHING", name, address
        )
    clinic_ids = [r["id"] for r in await conn.fetch("SELECT id FROM clinics ORDER BY id")]
    for full_name, specialty, clinic_idx, exp in SEED_DOCTORS:
        await conn.execute(
            "INSERT INTO doctors (full_name, specialty_id, clinic_id, experience_years) "
            "VALUES ($1, (SELECT id FROM specialties WHERE name = $2), $3, $4)",
            full_name, specialty, clinic_ids[clinic_idx], exp,
        )
    log.info("seed data inserted")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = await create_pool()
    app.state.cache = Cache()
    await run_migrations(app.state.pool, SCHEMA, lock_key=2001, seed=seed)
    yield
    await app.state.cache.close()
    await app.state.pool.close()


app = FastAPI(title="MedBook · catalog-service", lifespan=lifespan)


async def health() -> dict:
    result = await ping(app.state.pool)
    result["cache"] = await app.state.cache.status()  # кэш не критичен: down -> деградация, а не отказ
    return result


setup_observability(app, health_check=health)

DOCTOR_SELECT = """
SELECT d.id, d.full_name, d.experience_years, d.is_active,
       s.id AS specialty_id, s.name AS specialty,
       c.id AS clinic_id, c.name AS clinic, c.address AS clinic_address
FROM doctors d
JOIN specialties s ON s.id = d.specialty_id
JOIN clinics c ON c.id = d.clinic_id
"""


async def cached(response: Response, key: str, ttl: int, loader):
    """Cache-aside: кэш -> (промах) БД -> запись в кэш."""
    data = await app.state.cache.get_json(key)
    if data is not None:
        response.headers["X-Cache"] = "HIT"
        return data
    data = await loader()
    await app.state.cache.set_json(key, data, ttl)
    response.headers["X-Cache"] = "MISS"
    return data


async def load_doctor(doctor_id: int) -> Optional[dict]:
    row = await app.state.pool.fetchrow(DOCTOR_SELECT + " WHERE d.id = $1", doctor_id)
    return row_to_dict(row) if row else None


async def invalidate_doctors(doctor_id: Optional[int] = None) -> None:
    await app.state.cache.delete_prefix("catalog:doctors:")
    if doctor_id is not None:
        await app.state.cache.delete(f"catalog:doctor:{doctor_id}")


# ---------- Публичное чтение ----------
@app.get("/catalog/specialties")
async def list_specialties(response: Response):
    async def load():
        rows = await app.state.pool.fetch("SELECT id, name FROM specialties ORDER BY name")
        return [row_to_dict(r) for r in rows]

    return await cached(response, "catalog:specialties", DICT_TTL, load)


@app.get("/catalog/clinics")
async def list_clinics(response: Response):
    async def load():
        rows = await app.state.pool.fetch("SELECT id, name, address FROM clinics ORDER BY name")
        return [row_to_dict(r) for r in rows]

    return await cached(response, "catalog:clinics", DICT_TTL, load)


@app.get("/catalog/doctors")
async def list_doctors(
    response: Response, specialty_id: Optional[int] = None, clinic_id: Optional[int] = None
):
    key = f"catalog:doctors:s={specialty_id or '*'}:c={clinic_id or '*'}"

    async def load():
        rows = await app.state.pool.fetch(
            DOCTOR_SELECT
            + " WHERE d.is_active AND ($1::int IS NULL OR d.specialty_id = $1)"
            + " AND ($2::int IS NULL OR d.clinic_id = $2) ORDER BY d.full_name",
            specialty_id,
            clinic_id,
        )
        return [row_to_dict(r) for r in rows]

    return await cached(response, key, CACHE_TTL, load)


@app.get("/catalog/doctors/{doctor_id}")
async def get_doctor(doctor_id: int, response: Response):
    data = await app.state.cache.get_json(f"catalog:doctor:{doctor_id}")
    if data is not None:
        response.headers["X-Cache"] = "HIT"
        return data
    data = await load_doctor(doctor_id)
    if data is None:
        raise HTTPException(404, "Врач не найден")
    await app.state.cache.set_json(f"catalog:doctor:{doctor_id}", data, CACHE_TTL)
    response.headers["X-Cache"] = "MISS"
    return data


# ---------- Запись (только администратор) ----------
class DoctorIn(BaseModel):
    full_name: str = Field(min_length=3, max_length=200)
    specialty_id: int
    clinic_id: int
    experience_years: int = Field(default=0, ge=0, le=70)


class DoctorPatch(BaseModel):
    full_name: Optional[str] = Field(default=None, min_length=3, max_length=200)
    specialty_id: Optional[int] = None
    clinic_id: Optional[int] = None
    experience_years: Optional[int] = Field(default=None, ge=0, le=70)
    is_active: Optional[bool] = None


@app.post("/catalog/doctors", status_code=201)
async def create_doctor(body: DoctorIn, admin: User = Depends(require_roles("admin"))):
    try:
        doctor_id = await app.state.pool.fetchval(
            "INSERT INTO doctors (full_name, specialty_id, clinic_id, experience_years) "
            "VALUES ($1, $2, $3, $4) RETURNING id",
            body.full_name, body.specialty_id, body.clinic_id, body.experience_years,
        )
    except asyncpg.ForeignKeyViolationError:
        raise HTTPException(422, "Неизвестная специальность или клиника")
    await invalidate_doctors()
    log_event(log, logging.INFO, "doctor created", doctor_id=doctor_id, admin_id=admin.id)
    return await load_doctor(doctor_id)


@app.patch("/catalog/doctors/{doctor_id}")
async def update_doctor(doctor_id: int, body: DoctorPatch, admin: User = Depends(require_roles("admin"))):
    try:
        updated = await app.state.pool.fetchval(
            "UPDATE doctors SET full_name = COALESCE($2, full_name), "
            "specialty_id = COALESCE($3, specialty_id), clinic_id = COALESCE($4, clinic_id), "
            "experience_years = COALESCE($5, experience_years), is_active = COALESCE($6, is_active), "
            "updated_at = now() WHERE id = $1 RETURNING id",
            doctor_id, body.full_name, body.specialty_id, body.clinic_id,
            body.experience_years, body.is_active,
        )
    except asyncpg.ForeignKeyViolationError:
        raise HTTPException(422, "Неизвестная специальность или клиника")
    if updated is None:
        raise HTTPException(404, "Врач не найден")
    # Сначала пишем в БД (источник истины), потом инвалидируем кэш
    await invalidate_doctors(doctor_id)
    log_event(log, logging.INFO, "doctor updated", doctor_id=doctor_id, admin_id=admin.id)
    return await load_doctor(doctor_id)


# ---------- Внутренний API (не публикуется через gateway) ----------
@app.get("/internal/doctors/{doctor_id}", include_in_schema=False)
async def internal_get_doctor(doctor_id: int):
    data = await load_doctor(doctor_id)
    if data is None:
        raise HTTPException(404, "Врач не найден")
    return data

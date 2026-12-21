"""auth-service: регистрация, вход, выпуск и проверка JWT.

Владеет данными пользователей (auth_db). Используется API Gateway для проверки токена
(nginx auth_request -> GET /auth/verify).
"""
import asyncio
import hashlib
import hmac
import logging
import os
import secrets
import time
from urllib.parse import quote
from contextlib import asynccontextmanager
from typing import Optional, Literal

import asyncpg
import jwt
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field

from medbook_common.db import create_pool, load_schema, ping, row_to_dict, run_migrations
from medbook_common.logs import log_event, setup_logging
from medbook_common.security import User, current_user, require_roles
from medbook_common.web import setup_observability

setup_logging()
log = logging.getLogger("auth")

JWT_SECRET = os.environ["JWT_SECRET"]
JWT_TTL = int(os.getenv("JWT_TTL_MINUTES", "60")) * 60
JWT_ISSUER = "medbook-auth"
PBKDF2_ITERATIONS = 210_000

SCHEMA = load_schema("auth")  # SQL-файл db/auth.sql


# --- Пароли: PBKDF2-HMAC-SHA256 с солью (пароли в открытом виде не храним) ---
def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, iterations, salt_hex, hash_hex = stored.split("$")
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt_hex), int(iterations))
    except ValueError:
        return False
    return hmac.compare_digest(digest.hex(), hash_hex)


# Хэш-«пустышка»: для несуществующего email тоже считаем PBKDF2, чтобы по времени ответа
# нельзя было понять, зарегистрирован ли пользователь.
DUMMY_HASH = hash_password(secrets.token_hex(16))


async def seed_admin(conn: asyncpg.Connection) -> None:
    email, password = os.getenv("ADMIN_EMAIL"), os.getenv("ADMIN_PASSWORD")
    if email and password:
        await conn.execute(
            "INSERT INTO users (email, password_hash, full_name, role) "
            "VALUES ($1, $2, 'Администратор', 'admin') ON CONFLICT (email) DO NOTHING",
            email.lower(),
            hash_password(password),
        )


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.pool = await create_pool()
    await run_migrations(app.state.pool, SCHEMA, lock_key=1001, seed=seed_admin)
    yield
    await app.state.pool.close()


app = FastAPI(title="MedBook · auth-service", lifespan=lifespan)
setup_observability(app, health_check=lambda: ping(app.state.pool))

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class RegisterIn(BaseModel):
    email: str = Field(pattern=EMAIL_PATTERN, max_length=254)
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(min_length=2, max_length=200)
    phone: Optional[str] = Field(default=None, pattern=r"^\+?[0-9\-\s()]{7,20}$")


class LoginIn(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=128)


@app.post("/auth/register", status_code=201)
async def register(body: RegisterIn):
    password_hash = await asyncio.to_thread(hash_password, body.password)
    try:
        row = await app.state.pool.fetchrow(
            "INSERT INTO users (email, password_hash, full_name, phone) VALUES ($1, $2, $3, $4) "
            "RETURNING id, email, full_name, phone, role, created_at",
            body.email.lower(),
            password_hash,
            body.full_name.strip(),
            body.phone,
        )
    except asyncpg.UniqueViolationError:
        raise HTTPException(409, "Пользователь с таким email уже существует")
    log_event(log, logging.INFO, "user registered", user_id=row["id"])
    return row_to_dict(row)


@app.post("/auth/login")
async def login(body: LoginIn):
    row = await app.state.pool.fetchrow(
        "SELECT id, email, password_hash, role FROM users WHERE email = $1", body.email.lower()
    )
    stored = row["password_hash"] if row else DUMMY_HASH
    valid = await asyncio.to_thread(verify_password, body.password, stored)
    if row is None or not valid:
        log_event(log, logging.WARNING, "login failed", user_id=row["id"] if row else None)
        raise HTTPException(401, "Неверный email или пароль")
    now = int(time.time())
    token = jwt.encode(
        {
            "sub": str(row["id"]),
            "role": row["role"],
            "email": row["email"],
            "iat": now,
            "exp": now + JWT_TTL,
            "iss": JWT_ISSUER,
        },
        JWT_SECRET,
        algorithm="HS256",
    )
    log_event(log, logging.INFO, "login ok", user_id=row["id"])
    return {"access_token": token, "token_type": "bearer", "expires_in": JWT_TTL}


@app.get("/auth/verify", include_in_schema=False)
async def verify(request: Request):
    """Вызывается только gateway (nginx auth_request). Нет токена -> аноним (200),
    есть, но невалидный -> 401. Наружу этот путь не публикуется."""
    header = request.headers.get("authorization")
    if not header:
        return Response(status_code=200, headers={"X-User-Role": "anonymous"})
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "Неверный формат Authorization")
    try:
        claims = jwt.decode(
            token,
            JWT_SECRET,
            algorithms=["HS256"],  # явно фиксируем алгоритм (защита от alg=none / подмены)
            issuer=JWT_ISSUER,
            options={"require": ["exp", "sub", "iss"]},
        )
    except jwt.PyJWTError as exc:
        log_event(log, logging.INFO, "token rejected", reason=type(exc).__name__)
        raise HTTPException(401, "Токен недействителен или истёк")
    try:
        uid = int(claims["sub"])
    except (ValueError, TypeError):
        raise HTTPException(401, "Неверный субъект")
    row = await app.state.pool.fetchrow("SELECT id, role, email FROM users WHERE id=$1", uid)
    if row is None:
        raise HTTPException(401, "Пользователь не найден")
    return Response(
        status_code=200,
        headers={
            "X-User-Id": str(row["id"]),
            "X-User-Role": row["role"],
            "X-User-Email": quote(row["email"], safe=""),
        },
    )


@app.get("/auth/me")
async def me(user: User = Depends(current_user)):
    row = await app.state.pool.fetchrow(
        "SELECT id, email, full_name, phone, role, created_at FROM users WHERE id = $1", user.id
    )
    if row is None:
        raise HTTPException(404, "Пользователь не найден")
    return row_to_dict(row)

class CreateUserIn(RegisterIn):
    role: Literal["patient", "admin"] = "patient"

class RoleIn(BaseModel):
    role: Literal["patient", "admin"]

@app.get("/auth/admin/users")
async def admin_users(admin: User = Depends(require_roles("admin"))):
    rows = await app.state.pool.fetch(
        "SELECT id, email, full_name, role, created_at FROM users ORDER BY id DESC LIMIT 200"
    )
    return [row_to_dict(r) for r in rows]

@app.post("/auth/admin/users", status_code=201)
async def admin_create(body: CreateUserIn, admin: User = Depends(require_roles("admin"))):
    hashed = await asyncio.to_thread(hash_password, body.password)
    try:
        row = await app.state.pool.fetchrow(
            "INSERT INTO users(email,password_hash,full_name,phone,role) VALUES($1,$2,$3,$4,$5) "
            "RETURNING id,email,full_name,role", body.email.lower(), hashed, body.full_name, body.phone, body.role
        )
    except asyncpg.UniqueViolationError:
        raise HTTPException(409, "Пользователь уже существует")
    log_event(log, logging.INFO, "admin created user", actor_id=admin.id, target_id=row["id"])
    return row_to_dict(row)

@app.patch("/auth/admin/users/{user_id}/role")
async def admin_role(user_id: int, body: RoleIn, admin: User = Depends(require_roles("admin"))):
    if user_id == admin.id:
        raise HTTPException(403, "Нельзя менять собственную роль")
    async with app.state.pool.acquire() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(1002)")
            # Recheck actor under lock, in case another administrator changed their role.
            if await conn.fetchval("SELECT role FROM users WHERE id=$1", admin.id) != "admin":
                raise HTTPException(403, "Недостаточно прав")
            row = await conn.fetchrow(
                "UPDATE users SET role=$1 WHERE id=$2 RETURNING id,email,full_name,role", body.role, user_id
            )
            if row is None:
                raise HTTPException(404, "Пользователь не найден")
    log_event(log, logging.WARNING, "role changed", actor_id=admin.id, target_id=user_id, role=body.role)
    return row_to_dict(row)

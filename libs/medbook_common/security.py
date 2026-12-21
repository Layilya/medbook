"""Авторизация внутри сервисов.

Аутентификацию (проверку JWT) делает API Gateway через auth-service и передаёт
пользователя в заголовках X-User-Id / X-User-Role / X-User-Email. Клиентские значения
этих заголовков gateway затирает, а сами сервисы доступны только из внутренней сети.

Сервисы выполняют авторизацию: грубую (роль) и контекстную (например, «это ваша запись?»).
"""
import os
import hmac
from urllib.parse import unquote
from dataclasses import dataclass
from typing import Optional

from fastapi import Depends, Header, HTTPException


@dataclass
class User:
    id: int
    role: str
    email: str


async def optional_user(
    x_user_id: Optional[str] = Header(default=None),
    x_user_role: Optional[str] = Header(default=None),
    x_user_email: Optional[str] = Header(default=None),
    x_gateway_token: Optional[str] = Header(default=None),
) -> Optional[User]:
    secret = os.environ.get("GATEWAY_SHARED_SECRET", "")
    if not secret or not x_gateway_token or not hmac.compare_digest(x_gateway_token, secret):
        return None
    if not x_user_id or not x_user_role or x_user_role == "anonymous":
        return None
    try:
        uid = int(x_user_id)
    except ValueError:
        return None
    return User(id=uid, role=x_user_role, email=unquote(x_user_email or ""))


async def current_user(user: Optional[User] = Depends(optional_user)) -> User:
    if user is None:
        raise HTTPException(401, "Требуется авторизация", headers={"WWW-Authenticate": "Bearer"})
    return user


def require_roles(*roles: str):
    async def dependency(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, "Недостаточно прав")
        return user

    return dependency

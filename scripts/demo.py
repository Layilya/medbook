#!/usr/bin/env python3
"""Сценарий демонстрации MedBook для коллоквиума (только стандартная библиотека Python).

    python scripts/demo.py                  # основной сценарий
    python scripts/demo.py --rate-limit     # + проверка rate limiting (после неё ~1 мин логин недоступен)
    python scripts/demo.py --base https://localhost:8443
"""
import argparse
import concurrent.futures
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
import ssl
from common import ROOT, env_file

BASE = "https://localhost:8443"
ADMIN_EMAIL = os.getenv("ADMIN_EMAIL", env_file().get("ADMIN_EMAIL", "admin@medbook.local"))
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", env_file().get("ADMIN_PASSWORD", ""))

GREEN, RED, CYAN, DIM, RESET = "\033[32m", "\033[31m", "\033[36m", "\033[2m", "\033[0m"
if os.name == "nt" and not os.getenv("WT_SESSION"):
    GREEN = RED = CYAN = DIM = RESET = ""


def call(method, path, body=None, token=None, headers=None):
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=20, context=ssl.create_default_context(cafile=str(ROOT / "certs/public/ca.crt")) if BASE.startswith("https:") else None) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None), resp.headers
    except urllib.error.HTTPError as err:
        raw = err.read()
        try:
            payload = json.loads(raw) if raw else None
        except ValueError:
            payload = raw.decode(errors="replace")
        return err.code, payload, err.headers


def step(title):
    print(f"\n{CYAN}▶ {title}{RESET}")


def check(cond, msg):
    print(f"  {GREEN + '✔' if cond else RED + '✘'} {msg}{RESET}")
    if not cond:
        check.failed += 1


check.failed = 0


def show(data, limit=300):
    text = json.dumps(data, ensure_ascii=False)
    print(f"  {DIM}{text[:limit]}{'…' if len(text) > limit else ''}{RESET}")


def wait_gateway():
    for _ in range(60):
        try:
            status, _, _ = call("GET", "/healthz")
            if status == 200:
                return
        except OSError:
            pass
        time.sleep(2)
    sys.exit("Gateway недоступен. Запустите: docker compose up -d --build")


def register_and_login(name):
    email = f"{name}-{uuid.uuid4().hex[:6]}@example.com"
    status, user, _ = call("POST", "/auth/register",
                           {"email": email, "password": "Patient123", "full_name": name.capitalize() + " Тестовый"})
    assert status == 201, (status, user)
    status, tok, _ = call("POST", "/auth/login", {"email": email, "password": "Patient123"})
    assert status == 200, (status, tok)
    return user, tok["access_token"]


def main():
    global BASE
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=BASE)
    parser.add_argument("--rate-limit", action="store_true")
    args = parser.parse_args()
    BASE = args.base.rstrip("/")
    wait_gateway()

    step("0. Микросервис-заглушка hello-world")
    status, body, _ = call("GET", "/hello")
    check(status == 200 and body.get("message") == "Hello, world!", f"{status} {body}")

    step("1. Каталог (публично) + кэш Redis: первый запрос MISS, второй HIT")
    s1, doctors, h1 = call("GET", "/catalog/doctors")
    s2, _, h2 = call("GET", "/catalog/doctors")
    check(s1 == 200 and len(doctors) > 0, f"врачей в каталоге: {len(doctors)}")
    print(f"  X-Cache: {h1.get('X-Cache')} -> {h2.get('X-Cache')}  (X-Request-ID: {h2.get('X-Request-ID')})")
    check(h2.get("X-Cache") == "HIT", "повторный запрос отдан из кэша")
    doctor = doctors[0]
    print(f"  Врач для демо: {doctor['full_name']} ({doctor['specialty']}, {doctor['clinic']})")

    step("2. Администратор входит и создаёт расписание на завтра")
    status, tok, _ = call("POST", "/auth/login", {"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    check(status == 200, "вход администратора, получен JWT")
    admin = tok["access_token"]
    # Create a distinct demonstration doctor so a repeat run is independent.
    status, demo_doctor, _ = call("POST", "/catalog/doctors", {
        "full_name": "Демонстрационный врач " + uuid.uuid4().hex[:8],
        "specialty_id": doctor["specialty_id"], "clinic_id": doctor["clinic_id"], "experience_years": 5
    }, token=admin)
    assert status == 201, (status, demo_doctor)
    doctor = demo_doctor
    day = (dt.date.today() + dt.timedelta(days=1)).isoformat()
    status, res, _ = call("POST", "/appointments/slots",
                          {"doctor_id": doctor["id"], "date": day, "start_time": "09:00",
                           "end_time": "12:00", "duration_min": 30}, token=admin)
    check(status == 201, f"слоты созданы: {res}")

    step("3. Пациенты регистрируются (пароль хранится как PBKDF2-хэш)")
    alice, alice_tok = register_and_login("alice")
    bob, bob_tok = register_and_login("bob")
    check(True, f"alice id={alice['id']}, bob id={bob['id']}")

    step("4. Свободные слоты (кэшируются в Redis на 30 с)")
    status, slots, h = call("GET", f"/appointments/slots?doctor_id={doctor['id']}&date={day}")
    check(status == 200 and len(slots) >= 2, f"свободных слотов: {len(slots)} (X-Cache: {h.get('X-Cache')})")
    slot = slots[0]
    print(f"  Выбран слот #{slot['id']} на {slot['starts_at']}")

    step("5. Запись без токена -> 401 (аутентификация на API Gateway)")
    status, body, _ = call("POST", "/appointments", {"slot_id": slot["id"]}, headers={"Idempotency-Key": str(uuid.uuid4())})
    check(status == 401, f"{status} {body}")

    step("6. Подделка заголовков X-User-* без токена -> gateway их затирает")
    status, body, _ = call("POST", "/catalog/doctors",
                           {"full_name": "Хакер Хакерович", "specialty_id": 1, "clinic_id": 1},
                           headers={"X-User-Id": "1", "X-User-Role": "admin"})
    check(status == 401, f"{status} {body}")

    step("7. Невалидный JWT -> 401")
    status, body, _ = call("GET", "/appointments/me", token="eyJhbGciOiJub25lIn0.e30.")
    check(status == 401, f"{status} {body}")

    step("8. Пациент без прав администратора -> 403")
    status, body, _ = call("POST", "/appointments/slots",
                           {"doctor_id": doctor["id"], "date": day, "start_time": "13:00", "end_time": "14:00"},
                           token=alice_tok)
    check(status == 403, f"{status} {body}")

    step("9. Alice записывается (Idempotency-Key) -> 201")
    key = str(uuid.uuid4())
    status, appt, _ = call("POST", "/appointments", {"slot_id": slot["id"], "comment": "Плановый осмотр"},
                           token=alice_tok, headers={"Idempotency-Key": key})
    check(status == 201, f"запись #{appt.get('id')} создана")
    show(appt)

    step("10. Повтор того же запроса (двойной клик / ретрай) -> тот же ответ, без второй записи")
    status2, appt2, h = call("POST", "/appointments", {"slot_id": slot["id"], "comment": "Плановый осмотр"},
                             token=alice_tok, headers={"Idempotency-Key": key})
    check(status2 == 201 and appt2.get("id") == appt.get("id") and h.get("Idempotent-Replayed") == "true",
          f"Idempotent-Replayed: {h.get('Idempotent-Replayed')}, id тот же: {appt2.get('id')}")

    step("11. Bob пытается занять тот же слот -> 409 (инвариант: один слот = одна запись)")
    status, body, _ = call("POST", "/appointments", {"slot_id": slot["id"]}, token=bob_tok,
                           headers={"Idempotency-Key": str(uuid.uuid4())})
    check(status == 409, f"{status} {body}")

    step("12. Гонка: 10 параллельных попыток занять один слот -> ровно одна успешная")
    race_slot = slots[1]

    def attempt(i):
        token = alice_tok if i % 2 == 0 else bob_tok
        return call("POST", "/appointments", {"slot_id": race_slot["id"]}, token=token,
                    headers={"Idempotency-Key": str(uuid.uuid4())})[0]

    with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(attempt, range(10)))
    check(results.count(201) == 1, f"результаты: 201×{results.count(201)}, 409×{results.count(409)}")

    step("13. Bob пытается посмотреть запись Alice -> 404 (контекстная авторизация, защита от IDOR)")
    status, body, _ = call("GET", f"/appointments/{appt['id']}", token=bob_tok)
    check(status == 404, f"{status} {body}")

    step("14. Асинхронное уведомление через RabbitMQ (outbox -> брокер -> notification-service)")
    notes = []
    for _ in range(10):
        time.sleep(1)
        _, notes, _ = call("GET", "/notifications/me", token=alice_tok)
        if notes:
            break
    check(len(notes) >= 1, f"уведомлений у Alice: {len(notes)}")
    if notes:
        print(f"  «{notes[0]['message']}»")

    step("15. Отмена записи (компенсация: слот снова свободен, событие appointment.cancelled)")
    status, body, _ = call("POST", f"/appointments/{appt['id']}/cancel", token=alice_tok)
    check(status == 200 and body["status"] == "cancelled", f"статус: {body.get('status')}")
    _, slots_after, _ = call("GET", f"/appointments/slots?doctor_id={doctor['id']}&date={day}")
    check(any(s["id"] == slot["id"] for s in slots_after), "слот снова в списке свободных")

    step("16. Администратор удаляет свободный слот (SQL DELETE)")
    status, res, _ = call("POST", "/appointments/slots",
                          {"doctor_id": doctor["id"], "date": day, "start_time": "17:00",
                           "end_time": "17:30", "duration_min": 30}, token=admin)
    _, slots_now, _ = call("GET", f"/appointments/slots?doctor_id={doctor['id']}&date={day}")
    extra = next((s for s in slots_now if s["starts_at"][11:16] == "17:00"), None)
    if extra is None:
        check(False, "не найден слот 17:00 для удаления")
    else:
        status, body, _ = call("DELETE", f"/appointments/slots/{extra['id']}", token=admin)
        _, slots_after_del, _ = call("GET", f"/appointments/slots?doctor_id={doctor['id']}&date={day}")
        check(status == 200 and all(s["id"] != extra["id"] for s in slots_after_del),
              f"слот #{extra['id']} удалён: {status} {body}")

    if args.rate_limit:
        step("17. Rate limiting на /auth/login (защита от перебора паролей)")
        codes = [call("POST", "/auth/login", {"email": "x@example.com", "password": "wrong-password"})[0]
                 for _ in range(25)]
        check(429 in codes, f"401×{codes.count(401)}, 429×{codes.count(429)}")

    print()
    if check.failed:
        print(f"{RED}Провалено проверок: {check.failed}{RESET}")
        sys.exit(1)
    print(f"{GREEN}Все проверки пройдены{RESET}")


if __name__ == "__main__":
    main()

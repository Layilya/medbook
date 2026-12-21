#!/usr/bin/env python3
"""One-time setup: generate secrets, build the TLS helper, create the local CA."""
import os
import secrets
from common import ROOT, run, compose, env_file

def main():
    run("docker","version")
    run("docker","compose","version")
    env = ROOT / ".env"
    keys = {"POSTGRES_PASSWORD","REPLICATION_PASSWORD","BACKUP_DB_PASSWORD","AUTH_DB_PASSWORD",
            "CATALOG_DB_PASSWORD","APPOINTMENT_DB_PASSWORD","NOTIFICATION_DB_PASSWORD",
            "REDIS_PASSWORD","RABBITMQ_PASSWORD","RABBITMQ_COOKIE","JWT_SECRET","ADMIN_PASSWORD",
            "GRAFANA_PASSWORD","MONITOR_DB_PASSWORD","GATEWAY_SHARED_SECRET"}
    existing = env_file()
    if not env.exists():
        lines = []
        for line in (ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
            if line.split("=",1)[0] in keys:
                k = line.split("=",1)[0]
                line = k + "=" + secrets.token_hex(32 if k in {"JWT_SECRET","GATEWAY_SHARED_SECRET"} else 16)
            lines.append(line)
        env.write_text("\n".join(lines)+"\n", encoding="utf-8")
        try: env.chmod(0o600)
        except OSError: pass
        print("Created local .env with random secrets.")
    else:
        missing = keys - set(existing)
        if missing:
            with env.open("a",encoding="utf-8") as f:
                for k in sorted(missing):
                    f.write("\n" + k + "=" + secrets.token_hex(32) + "\n")
        print("Existing .env preserved. For an old database use a fresh stand; passwords are not rotated automatically.")
    (ROOT / "metrics").mkdir(exist_ok=True)
    (ROOT / "certs/public").mkdir(parents=True,exist_ok=True)
    (ROOT / "certs/private").mkdir(parents=True,exist_ok=True)
    compose("--profile","tools","build","tls","waf")
    compose("--profile","tools","run","--rm","--no-deps","tls","init")
    compose("--profile","tools","run","--rm","--no-deps","tls","verify")
    compose("--profile","monitoring","--profile","security","config","--quiet")
    print("Ready. Start with: docker compose --profile monitoring --profile security up -d --build")
    print("Admin and Grafana password: open local .env (do not share it).")

if __name__ == "__main__":
    main()

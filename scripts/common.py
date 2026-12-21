"""Shared helpers for Windows PowerShell, macOS and Linux."""
import json
import os
import pathlib
import ssl
import subprocess
import urllib.error
import urllib.request
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASE = "https://localhost:8443"

def env_file():
    path = ROOT / ".env"
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            k,v = line.split("=", 1)
            values[k.strip()] = v.strip().strip('"').strip("'")
    return values

def run(*args, capture=False, check=True, env=None):
    process = subprocess.run(list(args), cwd=ROOT, check=check, text=True, encoding="utf-8", errors="replace",
                             stdout=subprocess.PIPE if capture else None,
                             stderr=subprocess.PIPE if capture else None,
                             env=env)
    if capture and process.returncode:
        print(process.stderr)
    return process.stdout.strip() if capture else process.returncode

def compose(*args, capture=False, check=True, env=None):
    return run("docker", "compose", *args, capture=capture, check=check, env=env)

def http(method, path, body=None, token=None, headers=None, base=BASE, timeout=30):
    target = base.rstrip("/") + path
    req = urllib.request.Request(target, data=json.dumps(body).encode("utf-8") if body is not None else None,
                                 method=method, headers={"Content-Type":"application/json"})
    for k,v in (headers or {}).items():
        req.add_header(k,v)
    if token: req.add_header("Authorization", "Bearer " + token)
    context = ssl.create_default_context(cafile=str(ROOT / "certs/public/ca.crt")) if target.startswith("https:") else None
    try:
        resp = urllib.request.urlopen(req, timeout=timeout, context=context)
    except urllib.error.HTTPError as ex:
        resp = ex
    with resp:
        data = resp.read()
        try:
            data = json.loads(data)
        except (ValueError, UnicodeDecodeError):
            data = data.decode("utf-8", "replace")
        return resp.status, data, resp.headers

def require(cond, message):
    if not cond:
        raise RuntimeError(message)
    print("OK:", message)

def retry(fn, seconds=90):
    end = time.monotonic() + seconds
    while True:
        try:
            result = fn()
            if result: return result
        except (OSError, RuntimeError, subprocess.SubprocessError, KeyError) as e:
            last = str(e)
        if time.monotonic() >= end:
            raise RuntimeError("Timeout waiting for condition; " + locals().get("last","no result"))
        time.sleep(2)

def admin_token():
    values = env_file()
    status, data, _ = http("POST","/auth/login",{"email":values["ADMIN_EMAIL"],"password":values["ADMIN_PASSWORD"]})
    require(status == 200, f"admin login HTTP {status}")
    return data["access_token"]

def ids(service):
    return compose("ps", "-q", service, capture=True).splitlines()

def containers(service):
    return compose("ps", "-a", "-q", service, capture=True).splitlines()

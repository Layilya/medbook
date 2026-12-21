"""Collect Compose containers' stdout/stderr via Docker API, forward to Logstash.
Only GET requests; cursor on volume; no raw Docker credentials in log events.
The socket mount is highly privileged despite :ro; only enable on local lab.
"""
import datetime
import hashlib
import http.client
import json
import os
import pathlib
import socket
import struct
import time
import urllib.parse
import urllib.request

PROJECT = os.getenv("COMPOSE_PROJECT", "medbook-final")
TARGET = "http://logstash:8080"
STATE = pathlib.Path("/collector-state/cursors.json")

class DockerConnection(http.client.HTTPConnection):
    def __init__(self):
        super().__init__("localhost", timeout=15)
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect("/var/run/docker.sock")

def get(path):
    conn = DockerConnection()
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        data = resp.read()
        if resp.status >= 400:
            raise OSError("Docker API: " + str(resp.status))
        return data
    finally:
        conn.close()

def docker_lines(data):
    # Non-TTY docker logs use an 8-byte multiplex header. Compose services have tty=false.
    pos = 0
    while pos + 8 <= len(data):
        size = struct.unpack(">I", data[pos+4:pos+8])[0]
        if pos + 8 + size > len(data):
            break
        for line in data[pos+8:pos+8+size].decode("utf-8", "replace").splitlines():
            if line:
                yield line
        pos += 8 + size

def send(event):
    req = urllib.request.Request(TARGET, data=json.dumps(event).encode(), headers={"Content-Type":"application/json"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        if resp.status >= 300:
            raise OSError("Logstash: " + str(resp.status))

def main():
    try:
        cursors = json.loads(STATE.read_text())
    except (OSError, ValueError):
        cursors = {}
    while True:
        try:
            filters = json.dumps({"label": [f"com.docker.compose.project={PROJECT}"]})
            containers = json.loads(get("/containers/json?all=1&filters=" + urllib.parse.quote(filters)))
            for c in containers:
                cid = c["Id"]
                name = c["Labels"].get("com.docker.compose.service", "unknown")
                if name in ("tls", "loadtest", "acl-allowed", "acl-denied"):
                    continue
                prev = cursors.get(cid, "")
                # Docker's since accepts epoch seconds. Filter sub-second duplicates locally.
                epoch = int(datetime.datetime.fromisoformat(prev.replace("Z","+00:00")).timestamp()) if prev else 0
                args = urllib.parse.urlencode({"stdout":1,"stderr":1,"timestamps":1,"since":epoch})
                try:
                    for raw in docker_lines(get(f"/containers/{cid}/logs?{args}")):
                        stamp, sep, msg = raw.partition(" ")
                        if not sep or stamp <= prev:
                            continue
                        event = {"container_service":name,"container_id":cid[:12],"event_id":hashlib.sha256((cid+raw).encode()).hexdigest(),"docker_time":stamp,"message":msg[:20000]}
                        try:
                            fields = json.loads(msg)
                            if isinstance(fields, dict):
                                # Whitelist fields: no login body, token, phone or email.
                                event.update({k:v for k,v in fields.items() if k in {"service","level","msg","event","status","path","method","request_id","remote_addr","duration_ms","rate_limited","logger"} and isinstance(v,(str,int,float,bool))})
                                if "msg" in event:
                                    event["message"] = event["msg"]
                        except ValueError:
                            pass
                        send(event)
                        cursors[cid] = stamp
                    if cid in cursors:
                        tmp = STATE.with_suffix(".tmp")
                        tmp.write_text(json.dumps(cursors))
                        tmp.replace(STATE)
                except (OSError, ValueError) as e:
                    print(f"collector: {name}: {type(e).__name__}: {e}")
        except (OSError, ValueError) as e:
            print(f"collector: {type(e).__name__}: {e}")
        time.sleep(3)

if __name__ == "__main__":
    main()

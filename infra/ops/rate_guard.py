"""Exact rolling 60s IP-based limits, in a single threaded-process lab WAF."""
import collections
import http.server
import json
import os
import threading
import time
import posixpath
import urllib.parse

MAX_REQUESTS = int(os.getenv("WAF_REQUESTS_PER_MINUTE", "1200"))
AUTH_LIMIT = 10
WINDOW = 60.0
MAX_KEYS = 20000

class RollingLimiter:
    def __init__(self):
        self.buckets = {}
        self.lock = threading.Lock()
        self.last_cleanup = 0

    def admit(self, ip, scope, limit, now=None):
        now = time.monotonic() if now is None else now
        with self.lock:
            if now - self.last_cleanup >= WINDOW:
                self.buckets = {k: v for k, v in self.buckets.items() if v and v[-1] > now - WINDOW}
                self.last_cleanup = now
            key = (ip, scope)
            if key not in self.buckets and len(self.buckets) >= MAX_KEYS:
                return False
            q = self.buckets.setdefault(key, collections.deque())
            while q and q[0] <= now - WINDOW:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True

limiter = RollingLimiter()
class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/health":
            self.send_response(200); self.end_headers(); return
        if self.path != "/check":
            self.send_response(404); self.end_headers(); return
        ip = self.headers.get("X-Client-IP")
        path = posixpath.normpath("/" + urllib.parse.unquote(self.headers.get("X-Original-URI", "").split("?", 1)[0]).lstrip("/"))
        if not ip:
            self.send_response(403); self.end_headers(); return
        ok = limiter.admit(ip, "global", MAX_REQUESTS)
        if ok and path in ("/waf-check", "/auth/login"):
            ok = limiter.admit(ip, path, AUTH_LIMIT)
        self.send_response(204 if ok else 403)
        if not ok:
            self.send_header("X-Rate-Limited", "1")
            print(json.dumps({"service":"rate-guard","event":"rate_limit","level":"WARNING","remote_addr":ip,"path":path}))
        self.end_headers()
    def log_message(self, *_):
        pass
if __name__ == "__main__":
    print(json.dumps({"service":"rate-guard","global_limit":MAX_REQUESTS,"window":60}))
    http.server.ThreadingHTTPServer(("0.0.0.0",8080), Handler).serve_forever()

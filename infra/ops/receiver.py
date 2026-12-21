"""Local webhook receiver: persistent critical and warning notifications."""
import datetime
import http.server
import json
import sqlite3

DB = "/state/notifications.db"
def connection():
    db = sqlite3.connect(DB, timeout=10)
    db.execute("CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, created TEXT NOT NULL, payload TEXT NOT NULL)")
    return db

class Handler(http.server.BaseHTTPRequestHandler):
    def respond(self, code, payload):
        data = json.dumps(payload, ensure_ascii=False, indent=2).encode()
        self.send_response(code)
        self.send_header("Content-Type","application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers(); self.wfile.write(data)
    def do_GET(self):
        if self.path == "/health":
            self.respond(200, {"ok":True}); return
        if self.path != "/alerts":
            self.respond(404, {"detail":"not found"}); return
        with connection() as db:
            rows = db.execute("SELECT created,payload FROM events ORDER BY id DESC LIMIT 100").fetchall()
        self.respond(200, [{"received_at":r[0],"event":json.loads(r[1])} for r in rows])
    def do_POST(self):
        if self.path not in ("/security", "/technical"):
            self.respond(404, {"detail":"not found"}); return
        try:
            n = int(self.headers.get("Content-Length","0"))
            if not 0 < n <= 1024*1024: raise ValueError()
            data = json.loads(self.rfile.read(n))
        except (ValueError, json.JSONDecodeError):
            self.respond(400,{"detail":"invalid JSON"}); return
        with connection() as db:
            db.execute("INSERT INTO events(created,payload) VALUES(?,?)",(datetime.datetime.now(datetime.timezone.utc).isoformat(),json.dumps(data,ensure_ascii=False)))
        print(json.dumps({"service":"alert-receiver","msg":"notification delivered","source":self.path}))
        self.respond(200, {"accepted":True})
    def log_message(self, *_): pass

if __name__ == "__main__":
    http.server.ThreadingHTTPServer(("0.0.0.0",8080), Handler).serve_forever()

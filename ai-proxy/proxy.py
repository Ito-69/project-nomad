#!/usr/bin/env python3
# NOMAD AI proxy: embeddings → локалната nomad_ollama, всичко останало (чат) → CHAT_URL.
# NOMAD поддържа само един AI адрес (ai.remoteOllamaUrl), затова разделянето става тук.
import http.client
import json
import os
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CHAT_URL = os.environ.get("CHAT_URL", "").rstrip("/")
if not CHAT_URL:
    sys.exit("[nomad-ai-proxy] CHAT_URL не е зададен (NOMAD_AI_CHAT_URL в .env)")
EMBED_URL = os.environ.get("EMBED_URL", "http://nomad_ollama:11434")
# Модели с това в името се пращат към EMBED_URL
EMBED_MATCH = os.environ.get("EMBED_MATCH", "embed")
PORT = int(os.environ.get("PORT", "8080"))
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
       "te", "trailers", "transfer-encoding", "upgrade", "host", "content-length"}
# Тези ги слага самият BaseHTTPRequestHandler – иначе излизат дублирани
RESP_SKIP = HOP | {"date", "server"}
CONNECT_TIMEOUT = 10
READ_TIMEOUT = 900


def log(msg):
    print(f"[nomad-ai-proxy] {msg}", file=sys.stderr, flush=True)


def fetch_json(base, path, timeout=5):
    u = urllib.parse.urlsplit(base)
    c = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=timeout)
    try:
        c.request("GET", path)
        r = c.getresponse()
        body = r.read()
        return json.loads(body) if r.status == 200 else None
    finally:
        c.close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    # Освобождава нишката на "заспали" keep-alive връзки
    timeout = 300

    def _read_body(self):
        # Тяло по Content-Length или Transfer-Encoding: chunked (иначе остатъкът разсинхронизира keep-alive)
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            parts = []
            while True:
                line = self.rfile.readline(65537)
                size = int(line.split(b";", 1)[0].strip() or b"0", 16)
                if size == 0:
                    # trailers до празен ред
                    while self.rfile.readline(65537) not in (b"\r\n", b"\n", b""):
                        pass
                    break
                parts.append(self.rfile.read(size))
                self.rfile.readline(65537)  # CRLF след парчето
            return b"".join(parts)
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else None

    def log_message(self, fmt, *args):
        pass

    def _send(self, status, data, ctype="application/json"):
        body = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _models(self):
        # Обединен списък: чат моделите от .50 + embedding моделите от Ollama
        data, ok = [], False
        for base, only_embed in ((CHAT_URL, False), (EMBED_URL, True)):
            try:
                j = fetch_json(base, "/v1/models")
            except Exception as e:
                log(f"/v1/models от {base} неуспешно: {e}")
                continue
            if not j:
                continue
            ok = True
            for m in j.get("data", []):
                is_embed = EMBED_MATCH in m.get("id", "").lower()
                if is_embed == only_embed:
                    data.append(m)
        if not ok:
            return self._send(502, {"error": {"message": "no AI backend reachable"}})
        self._send(200, {"object": "list", "data": data})

    def _proxy(self, method):
        try:
            body = self._read_body()
        except ValueError:
            self.close_connection = True
            return self._send(400, {"error": {"message": "bad request body"}})
        target = CHAT_URL
        model = ""
        if body and "json" in (self.headers.get("Content-Type") or ""):
            try:
                model = str(json.loads(body).get("model", ""))
            except Exception:
                pass
        path = self.path.split("?")[0]
        if EMBED_MATCH in model.lower() or path in ("/v1/embeddings", "/api/embed", "/api/embeddings"):
            target = EMBED_URL
        # Защита: embedding моделът в nomad_ollama не се трие/тегли през NOMAD
        if target == EMBED_URL and (method == "DELETE" or path in ("/api/delete", "/api/pull")):
            log(f"блокиран {method} {path} model='{model}'")
            return self._send(403, {"error": {"message": "blocked by nomad-ai-proxy"}})
        u = urllib.parse.urlsplit(target)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        if body is not None:
            headers["Content-Length"] = str(len(body))
        # Кратък connect timeout (недостъпен .50 не държи заявката минути), дълъг read timeout
        conn = http.client.HTTPConnection(u.hostname, u.port or 80, timeout=CONNECT_TIMEOUT)
        try:
            conn.connect()
            conn.sock.settimeout(READ_TIMEOUT)
            conn.request(method, self.path, body=body, headers=headers)
            r = conn.getresponse()
        except Exception as e:
            conn.close()
            log(f"{method} {self.path} → {target}: {e}")
            return self._send(502, {"error": {"message": f"backend {target} unreachable: {e}"}})
        log(f"{method} {path} model='{model}' → {target} {r.status}")
        try:
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() not in RESP_SKIP:
                    self.send_header(k, v)
            # 204/304 нямат тяло – chunked терминатор тук разсинхронизира keep-alive
            if r.status in (204, 304):
                self.end_headers()
                return
            # Стрийминг (SSE/NDJSON) – препращаме на парчета
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            while True:
                chunk = r.read1(65536)
                if not chunk:
                    break
                self.wfile.write(f"{len(chunk):X}\r\n".encode() + chunk + b"\r\n")
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            log(f"клиентът прекъсна {path}")
            self.close_connection = True
        except Exception as e:
            # upstream умря/timeout по средата: без "0\r\n\r\n", за да види клиентът прекъснат отговор
            log(f"upstream грешка при {path}: {e!r}")
            self.close_connection = True
        finally:
            conn.close()

    def do_GET(self):
        if self.path.split("?")[0] == "/v1/models":
            return self._models()
        if self.path == "/proxy-health":
            return self._send(200, {"status": "ok"})
        self._proxy("GET")

    def do_POST(self):
        self._proxy("POST")

    def do_DELETE(self):
        self._proxy("DELETE")


if __name__ == "__main__":
    log(f"слуша на :{PORT}; чат → {CHAT_URL}; embeddings → {EMBED_URL}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

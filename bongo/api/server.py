"""Authenticated local API for the explicit BONGO service registry."""
from __future__ import annotations

import hmac
import json
import os
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlparse

from bongo import create_runtime

runtime = create_runtime()
_sessions: dict[str, tuple[str, float]] = {}
_sessions_lock = threading.RLock()
MAX_BODY_BYTES = 1_000_000
SESSION_TTL = max(300, min(int(os.getenv("BONGO_SESSION_TTL_SECONDS", "28800")), 86400))
ALLOWED_ORIGINS = {
    item.strip()
    for item in os.getenv(
        "BONGO_ALLOWED_ORIGINS",
        "http://127.0.0.1:8093,http://localhost:8093",
    ).split(",")
    if item.strip()
}


def json_bytes(data):
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


class BongoHandler(BaseHTTPRequestHandler):
    server_version = "BongoAPI/2"

    def send_json(self, data, status=200):
        body = json_bytes(data)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        origin = self.headers.get("Origin", "")
        if origin in ALLOWED_ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            self.send_json({"ok": False, "error": "invalid_content_length"}, 400)
            return None
        if length < 0 or length > MAX_BODY_BYTES:
            self.send_json({"ok": False, "error": "request_body_too_large"}, 413)
            return None
        raw = self.rfile.read(length)
        try:
            data = json.loads(raw or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            self.send_json({"ok": False, "error": "invalid_json"}, 400)
            return None
        if not isinstance(data, dict):
            self.send_json({"ok": False, "error": "json_object_required"}, 400)
            return None
        return data

    def _session_user(self):
        header = self.headers.get("Authorization", "")
        if not header.startswith("Bearer "):
            return None
        token = header[7:].strip()
        if not token:
            return None
        now = time.time()
        with _sessions_lock:
            session = _sessions.get(token)
            if not session:
                return None
            name, expires_at = session
            if expires_at <= now:
                _sessions.pop(token, None)
                return None
        return {"name": name}

    def do_OPTIONS(self):
        origin = self.headers.get("Origin", "")
        if origin and origin not in ALLOWED_ORIGINS:
            self.send_json({"ok": False, "error": "origin_not_allowed"}, 403)
            return
        self.send_response(204)
        if origin:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/":
            self.send_json({
                "name": "BONGO",
                "status": "online",
                "services": runtime.registry.count(),
                "capabilities": sum(
                    len(runtime.integration.capabilities.get(service.name))
                    for service in runtime.registry.list()
                ),
            })
            return
        if parsed.path == "/health":
            self.send_json(runtime.status())
            return
        if parsed.path == "/services":
            self.send_json({
                "services": [
                    {
                        "name": service.name,
                        "category": service.category,
                        "description": service.description,
                        "input_schema": service.input_schema,
                    }
                    for service in runtime.registry.list()
                ]
            })
            return
        if parsed.path == "/discover":
            query = parse_qs(parsed.query).get("q", [""])[0][:120]
            self.send_json({
                "query": query,
                "results": runtime.integration.find(query) if query else [],
            })
            return
        if parsed.path.startswith("/service/"):
            name = unquote(parsed.path[len("/service/"):])
            service = runtime.registry.get(name)
            if not service:
                self.send_json({"ok": False, "error": "service_not_found"}, 404)
                return
            self.send_json({
                "ok": True,
                "service": service.name,
                "description": service.description,
                "input_schema": service.input_schema,
                "execution": "POST only",
            })
            return
        self.send_json({"ok": False, "error": "not_found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        data = self._read_json()
        if data is None:
            return

        if parsed.path == "/auth/login":
            expected = os.getenv("BONGO_API_TOKEN", "")
            supplied = str(data.get("api_token", ""))
            if len(expected) < 32:
                self.send_json({"ok": False, "error": "api_auth_not_configured"}, 503)
                return
            if not hmac.compare_digest(supplied, expected):
                self.send_json({"ok": False, "error": "invalid_credentials"}, 401)
                return
            token = secrets.token_urlsafe(32)
            with _sessions_lock:
                _sessions[token] = ("operator", time.time() + SESSION_TTL)
            self.send_json({
                "ok": True,
                "token": token,
                "user": {"name": "operator"},
                "expires_in": SESSION_TTL,
            })
            return

        if parsed.path == "/auth/me":
            user = self._session_user()
            if not user:
                self.send_json({"ok": False, "authenticated": False}, 401)
                return
            self.send_json({"ok": True, "authenticated": True, "user": user})
            return

        if parsed.path == "/auth/logout":
            header = self.headers.get("Authorization", "")
            token = header[7:].strip() if header.startswith("Bearer ") else ""
            with _sessions_lock:
                _sessions.pop(token, None)
            self.send_json({"ok": True})
            return

        if parsed.path.startswith("/service/"):
            user = self._session_user()
            if not user:
                self.send_json({"ok": False, "error": "authentication_required"}, 401)
                return
            name = unquote(parsed.path[len("/service/"):])
            try:
                result = runtime.integration.execute(name, **data)
            except KeyError:
                self.send_json({"ok": False, "error": "service_not_found"}, 404)
                return
            except (TypeError, ValueError) as exc:
                self.send_json({"ok": False, "error": str(exc)[:240]}, 400)
                return
            self.send_json({"ok": True, "service": name, "result": result})
            return

        self.send_json({"ok": False, "error": "not_found"}, 404)

    def log_message(self, format, *args):
        return


def run(host="127.0.0.1", port=8092):
    if host not in {"127.0.0.1", "localhost", "::1"} and len(os.getenv("BONGO_API_TOKEN", "")) < 32:
        raise RuntimeError("BONGO_API_TOKEN must be at least 32 characters for non-loopback binding")
    server = ThreadingHTTPServer((host, port), BongoHandler)
    server.daemon_threads = True
    print(f"BONGO API: http://{host}:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    run()

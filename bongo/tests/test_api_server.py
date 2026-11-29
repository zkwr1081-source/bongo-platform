from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

from bongo.api.server import BongoHandler


def _request(url, *, method="GET", payload=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    body = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_api_requires_secret_and_executes_only_authenticated_post(monkeypatch):
    monkeypatch.setenv("BONGO_API_TOKEN", "a" * 48)
    server = ThreadingHTTPServer(("127.0.0.1", 0), BongoHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        status, metadata = _request(base + "/service/text.word_count")
        assert status == 200
        assert metadata["execution"] == "POST only"

        status, denied = _request(
            base + "/service/text.word_count",
            method="POST",
            payload={"text": "hello"},
        )
        assert status == 401
        assert denied["error"] == "authentication_required"

        status, denied = _request(
            base + "/auth/login",
            method="POST",
            payload={"api_token": "wrong"},
        )
        assert status == 401

        status, login = _request(
            base + "/auth/login",
            method="POST",
            payload={"api_token": "a" * 48},
        )
        assert status == 200
        assert login["ok"] is True
        token = login["token"]

        status, result = _request(
            base + "/service/text.word_count",
            method="POST",
            payload={"text": "one two"},
            token=token,
        )
        assert status == 200
        assert result["result"]["words"] == 2

        status, invalid = _request(
            base + "/service/text.word_count",
            method="POST",
            payload={"unexpected": "field"},
            token=token,
        )
        assert status == 400
        assert "unknown_fields" in invalid["error"]

        status, logout = _request(
            base + "/auth/logout",
            method="POST",
            payload={},
            token=token,
        )
        assert status == 200
        assert logout["ok"] is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

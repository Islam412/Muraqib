from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

import app.providers as prov


class _Handler(BaseHTTPRequestHandler):
    seen: list[dict] = []

    def log_message(self, *args):  # keep test output clean
        pass

    def _send(self, payload: dict, status: int = 200) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        if self.path.endswith("/models"):
            self._send({"object": "list", "data": [{"id": "deepseek-flash"}]})
        else:
            self._send({"error": "not found"}, 404)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        _Handler.seen.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(raw)})
        content = json.dumps({"name_en": "DeepSeek Product", "desc_ar": "وصف", "desc_en": "Desc"})
        self._send({"choices": [{"message": {"content": content}}]})


def _reset_provider_state() -> None:
    prov._circuits.clear()
    prov._model_overrides.clear()
    prov._health_cache.clear()


@pytest.fixture()
def fake_deepseek(monkeypatch):
    _Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    monkeypatch.setenv("DEEPSEEK_API_KEY", "test-deepseek-key")
    monkeypatch.setenv("DEEPSEEK_BASE_URL", base)
    _reset_provider_state()
    try:
        yield base
    finally:
        server.shutdown()
        server.server_close()
        _reset_provider_state()


def test_deepseek_is_detected_for_text_and_vision(fake_deepseek):
    assert prov.has_llm() is True
    assert prov.has_vision_llm() is True


def test_deepseek_calls_endpoint_with_key_and_disabled_thinking(fake_deepseek):
    res = prov.llm_generate("system prompt", {"product": "x"})

    assert res["ai"] == "ok"
    assert res["provider"] == "deepseek"
    call = _Handler.seen[-1]
    assert call["path"].endswith("/chat/completions")
    assert call["body"]["model"] == "deepseek-flash"
    assert call["body"]["thinking"] == {"type": "disabled"}
    assert call["body"]["response_format"] == {"type": "json_object"}
    assert call["headers"]["Authorization"] == "Bearer test-deepseek-key"


def test_deepseek_thinking_can_be_enabled(fake_deepseek, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_THINKING", "1")

    prov.llm_generate("system prompt", {"product": "x"})

    assert _Handler.seen[-1]["body"]["thinking"] == {"type": "enabled"}


def test_deepseek_legacy_model_aliases_are_normalised(fake_deepseek, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_MODEL", "deepseek-flash-v1")

    prov.llm_generate("system prompt", {"product": "x"})

    assert _Handler.seen[-1]["body"]["model"] == "deepseek-flash"

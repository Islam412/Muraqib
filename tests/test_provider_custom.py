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
            self._send({"data": [{"id": "fake-model"}]})
        else:
            self._send({"error": "not found"}, 404)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        _Handler.seen.append({"path": self.path, "headers": dict(self.headers), "body": json.loads(raw)})
        content = json.dumps(
            {"name_en": "Test Product", "desc_ar": "وصف قصير", "desc_en": "Short description"}
        )
        self._send({"choices": [{"message": {"content": content}}]})


def _reset_provider_state() -> None:
    prov._circuits.clear()
    prov._model_overrides.clear()
    prov._health_cache.clear()


@pytest.fixture()
def fake_llm(monkeypatch):
    _Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv("CUSTOM_LLM_BASE_URL", f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setenv("CUSTOM_LLM_MODEL", "fake-model")
    _reset_provider_state()
    try:
        yield f"http://127.0.0.1:{server.server_port}/v1"
    finally:
        server.shutdown()
        server.server_close()
        _reset_provider_state()


def test_custom_provider_is_detected_as_text_only(fake_llm):
    assert prov.has_llm() is True
    assert prov.has_vision_llm() is False  # vision requires explicit opt-in


def test_custom_provider_calls_endpoint_and_parses_json(fake_llm):
    res = prov.llm_generate("system prompt", {"product": "x"})

    assert res["ai"] == "ok"
    assert res["provider"] == "custom"
    assert res["name_en"] == "Test Product"
    assert res["desc_ar"] == "وصف قصير"

    call = _Handler.seen[-1]
    assert call["path"].endswith("/chat/completions")
    assert call["body"]["model"] == "fake-model"
    assert call["body"]["response_format"] == {"type": "json_object"}
    assert "Authorization" not in call["headers"]  # local servers need no key


def test_custom_provider_sends_bearer_key_when_set(fake_llm, monkeypatch):
    monkeypatch.setenv("CUSTOM_LLM_API_KEY", "test-key")

    res = prov.llm_generate("system prompt", {"product": "x"})

    assert res["ai"] == "ok"
    assert _Handler.seen[-1]["headers"]["Authorization"] == "Bearer test-key"


def test_custom_json_mode_can_be_disabled(fake_llm, monkeypatch):
    monkeypatch.setenv("CUSTOM_LLM_JSON_MODE", "0")

    prov.llm_generate("system prompt", {"product": "x"})

    assert "response_format" not in _Handler.seen[-1]["body"]


def test_custom_vision_requires_explicit_opt_in(fake_llm, monkeypatch):
    monkeypatch.setenv("CUSTOM_LLM_VISION", "1")

    assert prov.has_vision_llm() is True


def test_no_custom_config_skips_provider():
    assert prov.has_llm() is False
    assert prov.llm_generate("system prompt", {"product": "x"})["ai"] == "skipped"

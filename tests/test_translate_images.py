from __future__ import annotations

from io import BytesIO
from pathlib import Path

from PIL import Image

import app.free_translate as ft
import app.link_import as li


def _png(w: int, h: int, mode: str = "RGB") -> bytes:
    color = (10, 20, 30) if mode == "RGB" else (0, 0, 0, 0)
    buf = BytesIO()
    Image.new(mode, (w, h), color).save(buf, format="PNG")
    return buf.getvalue()


# --------------------------------------------------------------------------- #
# Translation: layered providers (deep-translator added between HTTP backends)
# --------------------------------------------------------------------------- #
def test_language_helpers():
    assert ft._norm_lang("English") == "en"
    assert ft._norm_lang("ar-EG") == "ar"
    assert ft._dt_lang("ar") == "arabic"
    assert ft._dt_lang("en") == "english"


def test_translate_falls_to_deep_translator(monkeypatch):
    monkeypatch.setattr(ft, "_google", lambda *a: None)
    monkeypatch.setattr(ft, "_dt_mymemory", lambda *a: "ترجمة")
    monkeypatch.setattr(ft, "_mymemory", lambda *a: (_ for _ in ()).throw(AssertionError("unreached")))
    ft._cache.clear()
    ft._failures = 0
    ft._cooldown_until = 0.0
    assert ft.translate_text("brand new term", "en", "ar") == "ترجمة"


def test_translate_all_providers_fail(monkeypatch):
    for name in ("_google", "_dt_mymemory", "_mymemory", "_dt_google"):
        monkeypatch.setattr(ft, name, lambda *a: None)
    ft._cache.clear()
    ft._failures = 0
    ft._cooldown_until = 0.0
    assert ft.translate_text("nothing will translate this", "en", "ar") is None


def test_translate_cache_short_circuits(monkeypatch):
    monkeypatch.setattr(ft, "_google", lambda *a: "مرحبا")
    ft._cache.clear()
    ft._failures = 0
    ft._cooldown_until = 0.0
    assert ft.translate_text("cache me", "en", "ar") == "مرحبا"
    monkeypatch.setattr(ft, "_google", lambda *a: None)
    assert ft.translate_text("cache me", "en", "ar") == "مرحبا"


def test_health_reports_deep_translator():
    h = ft.health()
    assert "deep_translator" in h
    assert "providers" in h and h["providers"]


def test_long_text_chunks_respect_size_and_boundaries():
    text = ("First sentence is here. " * 30) + "\n\n" + ("Sentence two. " * 30)
    chunks = ft._chunks(text, 120)
    assert chunks
    assert all(len(c) <= 120 for c in chunks)
    assert "First sentence is here." in chunks[0]

    oversized = "x" * 300
    hard = ft._chunks(oversized, 100)
    assert [len(c) for c in hard] == [100, 100, 100]


def test_translate_long_text_joins_chunks(monkeypatch):
    calls: list[str] = []

    def fake(text: str, source: str, target: str, timeout=None):
        calls.append(text)
        return "AR:" + text

    monkeypatch.setattr(ft, "translate_text", fake)
    text = "One sentence. " * 60
    out = ft.translate_long_text(text, "en", "ar", max_chars=120)
    assert out is not None
    assert out.count("AR:") == len(calls) > 1


def test_translate_long_text_fails_when_a_chunk_fails(monkeypatch):
    monkeypatch.setattr(ft, "translate_text", lambda *a, **k: None)
    assert ft.translate_long_text("Some. " * 100, "en", "ar", max_chars=80) is None


def test_translate_short_text_uses_single_call(monkeypatch):
    monkeypatch.setattr(ft, "translate_text", lambda text, *a, **k: "OK:" + text)
    assert ft.translate_long_text("tiny", "en", "ar", max_chars=450) == "OK:tiny"


# --------------------------------------------------------------------------- #
# Images: weserv proxy fallback + Pillow processing
# --------------------------------------------------------------------------- #
def test_process_downscales_and_converts(monkeypatch):
    monkeypatch.delenv("LINK_IMAGE_MAX_DIM", raising=False)
    monkeypatch.delenv("LINK_IMAGE_PROCESS", raising=False)
    proc, ext = li._process_image_bytes(_png(2500, 500), ".png")
    assert proc and ext == ".jpg"
    assert max(Image.open(BytesIO(proc)).size) <= 1600


def test_process_keeps_alpha_png():
    proc, ext = li._process_image_bytes(_png(50, 50, "RGBA"), ".png")
    assert proc and ext == ".png"
    assert Image.open(BytesIO(proc)).mode in ("RGBA", "LA")


def test_process_rejects_non_image():
    proc, _ = li._process_image_bytes(b"not an image" * 100, ".jpg")
    assert proc is None


def test_process_disabled(monkeypatch):
    monkeypatch.setenv("LINK_IMAGE_PROCESS", "0")
    raw = _png(100, 100)
    proc, ext = li._process_image_bytes(raw, ".png")
    assert proc == raw and ext == ".png"


def test_proxy_url_default_and_off(monkeypatch):
    monkeypatch.delenv("LINK_IMAGE_PROXY", raising=False)
    url = li._proxy_url("https://f.nooncdn.com/a/b.jpg")
    assert url.startswith("https://images.weserv.nl/?url=")
    assert "f.nooncdn.com" in url
    monkeypatch.setenv("LINK_IMAGE_PROXY", "off")
    assert li._proxy_url("https://x/y.jpg") == "https://x/y.jpg"


def test_download_uses_proxy_fallback(monkeypatch, tmp_path):
    payload = _png(300, 300)

    class FakeResp:
        def __init__(self, content: bytes, content_type: str):
            self.content = content
            self.headers = {"content-type": content_type}

    monkeypatch.delenv("LINK_IMAGE_PROXY", raising=False)

    def fake_fetch(url: str, timeout: float | None = None):
        if url.startswith("https://images.weserv.nl/"):
            return FakeResp(payload, "image/png")
        raise RuntimeError("host blocked")

    monkeypatch.setattr(li, "_fetch", fake_fetch)
    out = li.download_images(["https://blocked.example/a.png"], tmp_path / "imgs", "SKU1")
    assert len(out) == 1
    assert Path(out[0]["path"]).exists()

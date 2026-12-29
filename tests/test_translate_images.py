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


# --------------------------------------------------------------------------- #
# Image hygiene: placeholder/SVG filtering + SKU naming order
# --------------------------------------------------------------------------- #
def test_placeholder_and_svg_url_filters():
    placeholder = "https://f.nooncdn.com/s/app/com/noon/images/media-placeholder.svg"
    assert li._is_placeholder_image_url(placeholder)
    assert li._is_placeholder_image_url("https://cdn.test/img/placeholder.png")
    assert li._is_placeholder_image_url("https://cdn.test/img/no-image.jpg")
    assert li._is_placeholder_image_url("https://cdn.test/img/icon.SVG?x=1")
    assert li._is_placeholder_image_url("data:image/png;base64,AAAA")
    assert li._is_placeholder_image_url("")
    assert not li._is_placeholder_image_url("https://f.nooncdn.com/p/x.jpg")

    raw = "https://a.test/1.jpg\nhttps://a.test/2.jpg | https://a.test/3.jpg"
    assert li._split_image_cell(raw) == [
        "https://a.test/1.jpg",
        "https://a.test/2.jpg",
        "https://a.test/3.jpg",
    ]
    cleaned = li._clean_image_urls([
        placeholder,
        "https://a.test/2.jpg",
        "https://a.test/1.jpg",
        "https://a.test/2.jpg",
        "not-a-url",
    ])
    assert cleaned == ["https://a.test/2.jpg", "https://a.test/1.jpg"]


def test_process_rejects_svg_and_tiny_placeholder():
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="22" height="22"></svg>'
    assert li._process_image_bytes(svg, ".svg")[0] is None
    assert li._process_image_bytes(_png(22, 22), ".png")[0] is None
    proc, ext = li._process_image_bytes(_png(120, 120), ".png")
    assert proc and ext == ".jpg"


def test_download_images_skips_placeholders_and_names_sku_sequence(monkeypatch, tmp_path):
    payload = _png(200, 200)

    class FakeResp:
        content = payload
        headers = {"content-type": "image/png"}

    monkeypatch.setattr(li, "_fetch", lambda url, timeout=None: FakeResp())
    urls = [
        "https://f.nooncdn.com/s/app/com/noon/images/media-placeholder.svg",
        "https://cdn.test/img/main.jpg",
        "https://cdn.test/img/placeholder.png",
        "https://cdn.test/img/second.jpg",
        "https://cdn.test/img/third.jpg",
    ]
    out = li.download_images(urls, tmp_path / "imgs", "ABC-1")
    assert [o["name"] for o in out] == ["ABC-1.jpg", "ABC-1_1.jpg", "ABC-1_2.jpg"]
    assert [o["url"] for o in out] == [
        "https://cdn.test/img/main.jpg",
        "https://cdn.test/img/second.jpg",
        "https://cdn.test/img/third.jpg",
    ]
    assert all(Path(o["path"]).exists() for o in out)


def test_build_images_zip_and_rows_skip_legacy_placeholder(tmp_db, tmp_path, monkeypatch):
    import zipfile

    import app.main as main

    monkeypatch.setattr(li, "LINK_JOBS_DIR", tmp_path / "jobs")
    monkeypatch.setattr(li, "LINK_UPLOADS_DIR", tmp_path / "uploads")
    upload = tmp_path / "links.xlsx"
    upload.write_bytes(b"x")
    created = li.create_link_job(upload)
    job_id = int(created["job_id"])
    job_dir = tmp_path / "jobs" / created["dir"]
    img_dir = job_dir / "images" / "SKU-9"
    img_dir.mkdir(parents=True, exist_ok=True)
    placeholder_file = img_dir / "placeholder.png"
    placeholder_file.write_bytes(b"placeholder")
    names = []
    for raw in ("a.jpg", "b.jpg", "c.jpg"):
        (img_dir / raw).write_bytes(b"img-" + raw.encode())
        names.append(raw)
    downloaded = [
        {
            "url": "https://f.nooncdn.com/s/app/com/noon/images/media-placeholder.svg",
            "path": str(placeholder_file),
            "name": "placeholder.png",
        },
    ]
    for raw in names:
        downloaded.append({"url": f"https://cdn.test/{raw}", "path": str(img_dir / raw), "name": raw})
    result = {
        "sku": "SKU-9",
        "scraped_images": [
            "https://f.nooncdn.com/s/app/com/noon/images/media-placeholder.svg",
            "https://cdn.test/a.jpg",
        ],
        "downloaded_images": downloaded,
    }
    conn = tmp_db.get_conn()
    tmp_db.link_row_upsert(conn, job_id, 1, "SKU-9", "https://shop.test/p/9", None, result, "ok")
    conn.commit()
    conn.close()

    api = main.get_link_job_rows(job_id, 0, 10)
    row_api = api["rows"][0]
    assert row_api["image_count"] == 3
    assert row_api["image_url"].endswith("a.jpg")

    zip_path = li.build_images_zip(job_id)
    with zipfile.ZipFile(zip_path) as zf:
        assert zf.namelist() == ["SKU-9.jpg", "SKU-9_1.jpg", "SKU-9_2.jpg"]

    from app import lyvo_template

    assert lyvo_template._main_image(result) == "https://cdn.test/a.jpg"
    assert lyvo_template._main_image({
        "scraped_images": ["https://f.nooncdn.com/s/app/com/noon/images/media-placeholder.svg"],
        "downloaded_images": [{"url": "https://cdn.test/placeholder.png"}],
    }) == ""


def test_prepare_link_row_prefers_page_images_over_sheet_placeholder(monkeypatch, tmp_path):
    from app import free_translate

    downloaded_calls: list[list[str]] = []

    def fake_scrape(url):
        return {
            "url_type": "product_page",
            "domain": "shop.test",
            "product_id": "x",
            "scraped_name": "Page Product",
            "scraped_description": "Page description",
            "scraped_price": 10.0,
            "currency": "EGP",
            "scraped_images": [
                "https://cdn.test/p1.jpg",
                "https://cdn.test/p2.jpg",
                "https://cdn.test/placeholder.png",
            ],
            "extraction_source": "jsonld",
        }

    def fake_download(urls, img_dir, sku):
        downloaded_calls.append(list(urls))
        img_dir.mkdir(parents=True, exist_ok=True)
        return []

    monkeypatch.setattr(li, "scrape_product_page", fake_scrape)
    monkeypatch.setattr(li, "download_images", fake_download)
    monkeypatch.setattr(li, "_translate_name", lambda name: {"name_en": "Page Product", "name_ar": "اسم"})
    monkeypatch.setattr(free_translate, "translate_long_text", lambda text, src, dst: "وصف" if dst == "ar" else "desc")

    placeholder = "https://f.nooncdn.com/s/app/com/noon/images/media-placeholder.svg"
    row = {
        "row_index": 1,
        "sku": "SKU-1",
        "source_name": "Sheet Name",
        "source_price": 50.0,
        "source_url": "https://shop.test/products/x",
        "image_url": placeholder,
        "image_urls": [placeholder],
    }
    prep = li._prepare_link_row(tmp_path, row, use_ai=False)
    assert prep["ok"] is True
    assert prep["scraped_images"] == ["https://cdn.test/p1.jpg", "https://cdn.test/p2.jpg"]
    assert downloaded_calls == [["https://cdn.test/p1.jpg", "https://cdn.test/p2.jpg"]]


def test_prepare_link_row_uses_sheet_image_only_when_page_has_none(monkeypatch, tmp_path):
    from app import free_translate

    downloaded_calls: list[list[str]] = []

    def fake_scrape(url):
        return {
            "url_type": "product_page",
            "domain": "shop.test",
            "product_id": "x",
            "scraped_name": "Page Product",
            "scraped_description": "Page description",
            "scraped_price": 10.0,
            "currency": "EGP",
            "scraped_images": [],
            "extraction_source": "jsonld",
        }

    def fake_download(urls, img_dir, sku):
        downloaded_calls.append(list(urls))
        img_dir.mkdir(parents=True, exist_ok=True)
        return []

    monkeypatch.setattr(li, "scrape_product_page", fake_scrape)
    monkeypatch.setattr(li, "download_images", fake_download)
    monkeypatch.setattr(li, "_translate_name", lambda name: {"name_en": "Page Product", "name_ar": "اسم"})
    monkeypatch.setattr(free_translate, "translate_long_text", lambda text, src, dst: "وصف" if dst == "ar" else "desc")

    row = {
        "row_index": 1,
        "sku": "SKU-2",
        "source_name": "Sheet Name",
        "source_price": 50.0,
        "source_url": "https://shop.test/products/x",
        "image_url": "https://cdn.sheet.test/sheet.jpg",
        "image_urls": ["https://cdn.sheet.test/sheet.jpg"],
    }
    prep = li._prepare_link_row(tmp_path, row, use_ai=True)
    assert prep["ok"] is True
    assert prep["scraped_images"] == ["https://cdn.sheet.test/sheet.jpg"]
    assert downloaded_calls == [["https://cdn.sheet.test/sheet.jpg"]]

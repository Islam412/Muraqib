from __future__ import annotations

import app.link_import as li


def test_noon_url_detection():
    assert li._is_noon_url("https://www.noon.com/egypt-ar/x/N39168154A/p/")
    assert li._is_noon_url("https://noon.com/u/en/x/N1234567A/p/")
    assert not li._is_noon_url("https://www.amazon.eg/dp/B0XXXXXXXX")


def test_noon_sku_extraction_handles_common_url_shapes():
    assert li._noon_sku_from_url("https://www.noon.com/egypt-ar/writing-tablet/N39168154A/p/?o=abc") == "N39168154A"
    assert li._noon_sku_from_url("https://www.noon.com/p/N30517603A") == "N30517603A"
    assert li._noon_sku_from_url("https://www.noon.com/x?sku=n18305082a") == "N18305082A"
    assert li._noon_sku_from_url("https://www.noon.com/egypt-ar/slug/N47298277A/p") == "N47298277A"


def test_strip_html_keeps_text_and_linebreaks():
    assert li._strip_html("<p>Hello <b>world</b></p><br/>Next") == "Hello world\nNext"
    assert li._strip_html("   ") is None
    assert li._strip_html(None) is None


def test_noon_specs_text_formats_facts_only():
    specs = [{"name": "Color", "value": "Blue"}, {"name": "Age", "value": "3+"}, {"name": "Empty"}]
    assert li._noon_specs_text(specs) == "Color: Blue; Age: 3+"
    assert li._noon_specs_text(None) is None


class _FakeResponse:
    status_code = 200

    def json(self):
        return {
            "product": {
                "product_title": "Test Product",
                "brand": {"name": "TestBrand"},
                "image_urls": ["https://f.nooncdn.com/p/x.jpg", "p/y.jpg"],
                "long_description": "<p>Hello <b>world</b></p>",
                "specifications": [{"name": "Color", "value": "Blue"}],
                "variants": [{"offers": [{"sale_price": 12.5, "currency": "EGP"}]}],
            }
        }


class _FakeClient:
    def get(self, *args, **kwargs):
        return _FakeResponse()


def test_scrape_noon_api_maps_product_fields(monkeypatch):
    monkeypatch.setattr(li, "_get_client", lambda: _FakeClient())
    out = li._scrape_noon_api("https://www.noon.com/egypt-ar/x/N39168154A/p/")
    assert out is not None
    assert out["name"] == "Test Product"
    assert out["brand"] == "TestBrand"
    assert out["price"] is None
    assert out["currency"] is None
    assert out["extraction_source"] == "noon_api"
    assert out["images"] and out["images"][0].startswith("https://f.nooncdn.com/")
    assert "Hello world" in out["description"]
    assert "Color: Blue" in out["description"]


def test_scrape_noon_api_returns_none_for_other_hosts():
    assert li._scrape_noon_api("https://www.amazon.eg/dp/B0XXXXXXXX") is None


class _FakeUaeResponse:
    status_code = 200

    def json(self):
        return {
            "meta": {"title": "Test Product | Best Price UAE | Dubai, Abu Dhabi"},
            "product": {
                "product_title": "Test Product",
                "variants": [{"offers": [{"offer_code": "o1", "price": 17}, {"offer_code": "o2", "price": 95}]}],
            },
        }


def test_noon_api_never_returns_price(monkeypatch):
    monkeypatch.setattr(li, "_get_client", lambda: _FakeClientUae())
    out = li._scrape_noon_api("https://www.noon.com/egypt-ar/x/N39168154A/p/?o=a76a222303c8127a")
    assert out is not None
    assert out["name"] == "Test Product"
    assert out["price"] is None
    assert out["currency"] is None


class _FakeClientUae:
    def get(self, *args, **kwargs):
        return _FakeUaeResponse()


class _FakeMultiOfferResponse:
    status_code = 200

    def json(self):
        return {
            "product": {
                "product_title": "Test Product",
                "variants": [{"offers": [
                    {"offer_code": "first", "price": 17, "currency": "EGP"},
                    {"offer_code": "selected", "price": 95, "currency": "EGP"},
                ]}],
            }
        }


def test_noon_api_ignores_offers_even_when_currency_matches(monkeypatch):
    monkeypatch.setattr(li, "_get_client", lambda: _FakeClientMultiOffer())
    out = li._scrape_noon_api("https://www.noon.com/egypt-ar/x/N39168154A/p/?o=selected")
    assert out["price"] is None
    assert out["currency"] is None


class _FakeClientMultiOffer:
    def get(self, *args, **kwargs):
        return _FakeMultiOfferResponse()


def test_finalize_keeps_source_price_on_currency_mismatch():
    prep = {
        "ok": True, "row_index": 1, "sku": "SKU1",
        "source_url": "https://www.noon.com/egypt-ar/x/N39168154A/p/?o=a76a222303c8127a",
        "source_price": 953.0, "source_name": "منتج",
        "scraped": {"scraped_price": None, "warning": "noon_api_currency_mismatch:AED_vs_EGP", "currency": None},
        "scraped_images": [], "downloaded": [],
    }
    res, status, _ = li._finalize_link_row(prep, {})
    assert status == "ok"
    assert res["price"] == 953.0
    assert res["page_price"] is None
    assert "noon_api_currency_mismatch:AED_vs_EGP" in (res.get("notes") or "")


def _fake_noon_html(price=95.0, currency="EGP", warning=None):
    html = (
        f'<meta property="product:price:amount" content="{price}">'
        f'<meta property="product:price:currency" content="{currency}">'
        if price is not None else ""
    )
    info = {"price": price, "currency": currency, "source": "meta" if price else None, "warning": warning}
    return lambda url, timeout=None: (html, info)


def test_scrape_product_page_noon_caches_page_price(tmp_db, monkeypatch):
    monkeypatch.setattr(li, "_get_client", lambda: _FakeClient())
    monkeypatch.setattr(li, "_noon_html_page", _fake_noon_html())
    url = "https://www.noon.com/egypt-ar/x/N39168154A/p/"
    scraped = li.scrape_product_page(url)
    assert scraped["scraped_price"] == 95.0
    assert scraped["currency"] == "EGP"
    assert scraped["extraction_source"] == "noon_api+html"
    cached = li.scrape_product_page(url)
    assert cached["scraped_price"] == 95.0
    assert cached["cache"] == "hit"


def test_scrape_product_page_noon_never_uses_api_price_when_html_fails(tmp_db, monkeypatch):
    monkeypatch.setattr(li, "_get_client", lambda: _FakeClient())
    monkeypatch.setattr(li, "_noon_html_page", _fake_noon_html(price=None, currency=None, warning="html_fetch_failed:ReadTimeout"))
    url = "https://www.noon.com/egypt-ar/x/N39168154A/p/"
    scraped = li.scrape_product_page(url)
    assert scraped["scraped_name"] == "Test Product"
    assert scraped["scraped_price"] is None
    assert scraped["currency"] is None
    assert scraped["warning"] == "html_fetch_failed:ReadTimeout"


def test_ai_extract_only_sends_image_when_requested(monkeypatch):
    seen: dict = {}

    def fake_llm(system, payload, image_path=None, purpose=None):
        seen["image_path"] = image_path
        return {"ai": "ok", "name_en": "X"}

    monkeypatch.setattr(li, "llm_generate", fake_llm)
    monkeypatch.setattr(li, "has_vision_llm", lambda: True)

    li._ai_extract_or_translate({"sku": "X"}, {"scraped_name": "N"}, r"C:\tmp\x.jpg", include_image=False)
    assert seen["image_path"] is None

    li._ai_extract_or_translate({"sku": "X"}, {"scraped_name": "N"}, r"C:\tmp\x.jpg", include_image=True)
    assert seen["image_path"] == r"C:\tmp\x.jpg"


def test_page_price_is_exported_as_its_own_column(tmp_db, tmp_path, monkeypatch):
    from openpyxl import load_workbook

    monkeypatch.setattr(li, "_job_dir", lambda job_id: tmp_path)
    conn = tmp_db.get_conn()
    job_id = tmp_db.link_job_create(conn, "links.xlsx", str(tmp_path / "links.xlsx"))
    prep = {
        "ok": True,
        "row_index": 1,
        "sku": "SKU1",
        "source_url": "https://www.noon.com/egypt-ar/x/N39168154A/p/",
        "source_name": "منتج تجريبي",
        "source_price": 99.0,
        "scraped": {
            "url_type": "product_url",
            "domain": "www.noon.com",
            "scraped_name": "Test Product",
            "scraped_price": 12.5,
            "currency": "EGP",
            "extraction_source": "noon_api",
        },
        "scraped_images": [],
        "downloaded": [],
        "name_ar": "منتج تجريبي",
        "name_en": "Test Product",
    }
    result, status, _ = li._finalize_link_row(prep, {})
    assert status == "ok"
    assert result["source_price"] == 99.0
    assert result["price"] == 12.5
    assert result["page_price"] == 12.5
    tmp_db.link_row_upsert(conn, job_id, 1, "SKU1", prep["source_url"], None, result, status)
    conn.commit()
    conn.close()

    out = li._write_outputs(job_id)
    wb = load_workbook(out["xlsx"], read_only=True)
    ws = wb["Results"]
    rows = list(ws.values)
    headers = list(rows[0])
    values = dict(zip(headers, rows[1]))
    assert "price" in headers and "page_price" in headers
    assert values["source_price"] == 99.0
    assert values["price"] == 12.5
    assert values["page_price"] == 12.5
    wb.close()


def test_link_job_rows_api_exposes_page_price(tmp_db, monkeypatch):
    import app.main as main

    monkeypatch.setattr(main, "get_link_job", lambda jid: {"id": jid, "rows": [{
        "row_index": 1, "sku": "SKU1", "source_url": "https://www.noon.com/x/N1/p/",
        "status": "ok", "result": {"source_price": 99.0, "price": 12.5, "page_price": 12.5},
    }]})
    data = main.get_link_job_rows(1, 0, 10)
    assert data["rows"][0]["price"] == 12.5
    assert data["rows"][0]["page_price"] == 12.5


def test_html_price_prefers_selected_offer_and_currency():
    html = (
        '<script id="__NEXT_DATA__" type="application/json">'
        + __import__("json").dumps({
            "props": {"pageProps": {"offers": [
                {"offer_code": "a76a222303c8127a", "price": 95, "currency": "EGP"},
                {"offer_code": "other", "price": 17, "currency": "EGP"},
            ]}}
        })
        + "</script>"
    )
    out = li._html_price(html, "https://www.noon.com/egypt-ar/x/N39168154A/p/?o=a76a222303c8127a")
    assert out["price"] == 95
    assert out["currency"] == "EGP"
    assert out["source"] == "next_data"


def test_html_price_rejects_wrong_currency_on_noon_egypt():
    html = '<script type="application/ld+json">{"@type":"Product","offers":{"price":"17","priceCurrency":"AED"}}</script>'
    out = li._html_price(html, "https://www.noon.com/egypt-ar/x/N39168154A/p/")
    assert out["price"] is None
    assert out["warning"] == "html_price_currency_mismatch:AED_vs_EGP"


def test_html_price_falls_back_to_meta():
    html = '<meta property="product:price:amount" content="95"><meta property="product:price:currency" content="EGP">'
    out = li._html_price(html, "https://example.com/product")
    assert out["price"] == 95
    assert out["currency"] == "EGP"
    assert out["source"] == "meta"


def test_scrape_noon_takes_egypt_price_from_html_not_api(tmp_db, monkeypatch):
    url = "https://www.noon.com/egypt-ar/x/N39168154A/p/?o=a76a222303c8127a"
    monkeypatch.setattr(li, "_get_client", lambda: _FakeClientUae())
    monkeypatch.setattr(li, "_noon_html_page", _fake_noon_html())
    scraped = li.scrape_product_page(url)
    assert scraped["scraped_price"] == 95
    assert scraped["currency"] == "EGP"
    assert scraped["extraction_source"] == "noon_api+html"
    assert scraped.get("warning") is None


def test_text_page_price_from_reader_output():
    text = "تابلت للكتابة\nجنيه 95.00\n"  # reader-proxy markdown from Noon Egypt
    assert li._text_page_price(text) == (95.0, "EGP")
    out = li._html_price(text, "https://www.noon.com/egypt-ar/x/N39168154A/p/")
    assert out["price"] == 95.0
    assert out["currency"] == "EGP"
    assert out["source"] == "page_text"
    aed = li._html_price("درهم 17.00", "https://www.noon.com/egypt-ar/x/N39168154A/p/")
    assert aed["price"] is None
    assert aed["warning"] == "html_price_currency_mismatch:AED_vs_EGP"


def test_reader_proxy_fallback_when_direct_html_times_out(tmp_db, monkeypatch):
    import httpx

    url = "https://www.noon.com/egypt-ar/writing-tablet/N39168154A/p/?o=a76a222303c8127a"
    markdown = "تابلت للكتابة\nجنيه 95.00\n"

    class _Resp:
        text = markdown

    def _fetch(u, timeout=None):
        if str(u).startswith("https://r.jina.ai/"):
            assert str(u).endswith(url)
            return _Resp()
        raise httpx.ReadTimeout("direct noon html timed out")

    monkeypatch.setattr(li, "_host_state", {})
    monkeypatch.setattr(li, "_fetch", _fetch)
    monkeypatch.setattr(li, "_scrape_noon_api", lambda u: {
        "name": "Writing Tablet", "description": "8.5 LCD", "images": [],
        "price": None, "currency": None, "product_id": "N39168154A", "extraction_source": "noon_api",
    })
    scraped = li.scrape_product_page(url)
    assert scraped["scraped_price"] == 95.0
    assert scraped["currency"] == "EGP"
    assert scraped["extraction_source"] == "noon_api+html"
    assert scraped.get("warning") is None


def test_reader_proxy_can_be_disabled(monkeypatch):
    monkeypatch.setenv("LINK_HTML_PROXY", "off")
    assert li._html_proxy() is None


def test_fast_path_noon_price_comes_from_page_not_api(tmp_db, tmp_path, monkeypatch):
    url = "https://www.noon.com/egypt-ar/x/N39168154A/p/?o=a76a222303c8127a"
    monkeypatch.setattr(li, "_scrape_noon_api", lambda u: {
        "name": "API Name", "description": "API desc", "images": ["https://cdn/1.jpg"],
        "price": 17.0, "currency": "AED", "product_id": "N39168154A", "extraction_source": "noon_api",
    })
    monkeypatch.setattr(li, "_noon_html_page", _fake_noon_html(price=95.0, currency="EGP"))
    monkeypatch.setattr(li, "download_images", lambda *a, **k: [])
    row = {"row_index": 1, "sku": "N39168154A", "source_url": url, "image_url": "https://cdn/1.jpg",
           "source_name": "منتج", "source_price": 953.0}
    prep = li._prepare_link_row(tmp_path, row, use_ai=False)
    assert prep["ok"] is True
    assert prep["scraped"]["scraped_price"] == 95.0
    assert prep["scraped"]["currency"] == "EGP"
    res, _, _ = li._finalize_link_row(prep, {})
    assert res["price"] == 95.0
    assert res["page_price"] == 95.0
    assert res["currency"] == "EGP"


def test_fast_path_never_uses_api_price_when_page_fails(tmp_db, tmp_path, monkeypatch):
    url = "https://www.noon.com/egypt-ar/x/N39168154A/p/"
    monkeypatch.setattr(li, "_scrape_noon_api", lambda u: {
        "name": "API Name", "description": "API desc", "images": [], "price": 17.0, "currency": "AED",
        "product_id": "N39168154A", "extraction_source": "noon_api",
    })
    monkeypatch.setattr(li, "_noon_html_page", _fake_noon_html(price=None, currency=None, warning="html_fetch_failed:ReadTimeout"))
    monkeypatch.setattr(li, "download_images", lambda *a, **k: [])
    row = {"row_index": 1, "sku": "N39168154A", "source_url": url, "image_url": "https://cdn/1.jpg",
           "source_name": "منتج", "source_price": 953.0}
    prep = li._prepare_link_row(tmp_path, row, use_ai=False)
    assert prep["ok"] is True
    assert prep["scraped"].get("scraped_price") is None
    res, _, _ = li._finalize_link_row(prep, {})
    assert res["page_price"] is None
    assert res["price"] == 953.0
    assert res["price"] != 17.0

def test_ai_extract_requests_and_parses_marketing_fields(monkeypatch):
    seen = {}

    def fake_llm(system, payload, image_path=None, purpose=None):
        seen["schema"] = (payload.get("output_schema") or {})
        return {
            "ai": "ok", "provider": "deepseek",
            "name_ar": "اسم", "name_en": "Name",
            "desc_ar": "وصف", "desc_en": "Desc",
            "marketing_name_ar": "عنوان ترويجي", "marketing_name_en": "Promo Title",
            "marketing_desc_ar": "وصف ترويجي", "marketing_desc_en": "Promo desc",
        }

    monkeypatch.setattr(li, "llm_generate", fake_llm)
    out = li._ai_extract_or_translate({"sku": "X"}, {"scraped_name": "N"}, None, include_image=False)
    for key in ("marketing_name_ar", "marketing_name_en", "marketing_desc_ar", "marketing_desc_en"):
        assert key in seen["schema"]
        assert out[key]
    assert out["marketing_name_en"] == "Promo Title"


def test_ai_batch_parses_marketing_fields(monkeypatch):
    seen = {}

    def fake_llm(system, payload, image_path=None, purpose=None):
        seen["schema"] = payload.get("output_schema") or {}
        return {
            "ai": "ok", "provider": "deepseek",
            "results": [{
                "row_index": 1, "name_ar": "اسم", "name_en": "Name", "desc_ar": "وصف", "desc_en": "Desc",
                "marketing_name_ar": "عنوان", "marketing_name_en": "Title",
                "marketing_desc_ar": "وصف تسويقي", "marketing_desc_en": "Marketing desc",
            }],
        }

    monkeypatch.setattr(li, "llm_generate", fake_llm)
    resp = li._ai_extract_batch([{"row_index": 1, "sku": "X", "source_name": "N"}])
    got = resp["results"][1]
    assert got["marketing_name_ar"] == "عنوان"
    assert got["marketing_name_en"] == "Title"
    assert got["marketing_desc_ar"] == "وصف تسويقي"
    assert got["marketing_desc_en"] == "Marketing desc"
    schema_blob = str(seen["schema"])
    for key in ("marketing_name_ar", "marketing_name_en", "marketing_desc_ar", "marketing_desc_en"):
        assert key in schema_blob


def test_marketing_fields_flow_to_excel_and_rows_api(tmp_db, tmp_path, monkeypatch):
    from openpyxl import load_workbook
    import app.main as main

    monkeypatch.setattr(li, "_job_dir", lambda job_id: tmp_path)
    conn = tmp_db.get_conn()
    job_id = tmp_db.link_job_create(conn, "links.xlsx", str(tmp_path / "links.xlsx"))
    prep = {
        "ok": True, "row_index": 1, "sku": "SKU1",
        "source_url": "https://www.noon.com/egypt-ar/x/N39168154A/p/",
        "source_name": "Test", "source_price": 99.0,
        "scraped": {"url_type": "product_url", "domain": "www.noon.com", "scraped_name": "Test",
                    "scraped_price": 12.5, "currency": "EGP", "extraction_source": "noon_api"},
        "scraped_images": [], "downloaded": [], "name_ar": "منتج", "name_en": "Test",
        "ai_needed": True,
    }
    ai_out = {
        "ai": "ok", "provider": "deepseek",
        "marketing_name_ar": "عنوان ترويجي", "marketing_name_en": "Promo Title",
        "marketing_desc_ar": "وصف ترويجي", "marketing_desc_en": "Promo description",
    }
    result, status, _ = li._finalize_link_row(prep, ai_out)
    assert status == "ok"
    for key in ("marketing_name_ar", "marketing_name_en", "marketing_desc_ar", "marketing_desc_en"):
        assert result[key] == ai_out[key]
    tmp_db.link_row_upsert(conn, job_id, 1, "SKU1", prep["source_url"], None, result, status)
    conn.commit()
    conn.close()

    out = li._write_outputs(job_id)
    wb = load_workbook(out["xlsx"], read_only=True)
    rows = list(wb["Results"].values)
    headers = list(rows[0])
    values = dict(zip(headers, rows[1]))
    wb.close()
    assert values["marketing_name_ar"] == "عنوان ترويجي"
    assert values["marketing_name_en"] == "Promo Title"
    assert values["marketing_desc_ar"] == "وصف ترويجي"
    assert values["marketing_desc_en"] == "Promo description"

    monkeypatch.setattr(main, "get_link_job", lambda jid: {"id": jid, "rows": [{
        "row_index": 1, "sku": "SKU1", "source_url": prep["source_url"],
        "status": "ok", "result": result,
    }]})
    data = main.get_link_job_rows(job_id, 0, 10)
    assert data["rows"][0]["marketing_name_en"] == "Promo Title"
    assert data["rows"][0]["marketing_desc_ar"] == "وصف ترويجي"

def test_noon_html_uses_playwright_fallback_when_reader_blocked(tmp_db, monkeypatch):
    import httpx

    from app import link_import as li

    url = "https://www.noon.com/egypt-ar/writing-tablet/N39168154A/p/?o=a76a222303c8127a"
    html = (
        "<html><head>"
        "<meta property=\"og:title\" content=\"Writing Tablet\" />"
        "<meta property=\"product:price:amount\" content=\"95.00\" />"
        "<meta property=\"product:price:currency\" content=\"EGP\" />"
        "</head><body></body></html>"
    )
    calls = {"pw": 0}

    def _fetch(u, timeout=None):
        raise httpx.ReadTimeout("direct and reader timeout")

    def _fake_pw(u):
        calls["pw"] += 1
        assert u == url
        return html, {"error": None, "status": 200, "channel": "chrome"}

    monkeypatch.setattr(li, "_host_state", {})
    monkeypatch.setattr(li, "_fetch", _fetch)
    monkeypatch.setattr(li, "_playwright_fetch_html", _fake_pw)
    monkeypatch.setattr(li, "_scrape_noon_api", lambda u: {
        "name": "API Name", "description": "API desc", "images": [],
        "price": None, "currency": None, "product_id": "N39168154A",
    })
    scraped = li.scrape_product_page(url)
    assert calls["pw"] == 1
    assert scraped["scraped_price"] == 95.0
    assert scraped["currency"] == "EGP"
    assert scraped["extraction_source"] == "noon_api+html"
    assert scraped["scraped_name"] == "Writing Tablet"
    assert scraped.get("warning") is None


def test_noon_html_reports_playwright_failure_without_caching(tmp_db, monkeypatch):
    import httpx

    from app import link_import as li

    url = "https://www.noon.com/egypt-ar/writing-tablet/N39168154A/p/"
    calls = {"pw": 0}

    def _fetch(u, timeout=None):
        raise httpx.ReadTimeout("no direct html")

    def _fake_pw(u):
        calls["pw"] += 1
        return "", {"error": "TimeoutError"}

    monkeypatch.setattr(li, "_host_state", {})
    monkeypatch.setattr(li, "_fetch", _fetch)
    monkeypatch.setattr(li, "_playwright_fetch_html", _fake_pw)
    monkeypatch.setattr(li, "_scrape_noon_api", lambda u: {
        "name": "API Name", "description": "API desc", "images": [],
        "price": None, "currency": None, "product_id": "N39168154A",
    })
    scraped = li.scrape_product_page(url)
    assert calls["pw"] == 1
    assert scraped["scraped_price"] is None
    assert scraped["extraction_source"] == "noon_api"
    warning = scraped.get("warning") or ""
    assert "html_fetch_failed:ReadTimeout" in warning
    assert "playwright_failed:TimeoutError" in warning
    # Failed scrape is never cached, so a retry will try Playwright again.
    scraped2 = li.scrape_product_page(url)
    assert calls["pw"] == 2
    assert scraped2["scraped_price"] is None


def test_finalize_sale_price_stock_quantity_and_excel_rows(tmp_db, tmp_path, monkeypatch):
    from openpyxl import load_workbook
    import app.main as main

    monkeypatch.setattr(li, "_job_dir", lambda job_id: tmp_path)
    conn = tmp_db.get_conn()
    job_id = tmp_db.link_job_create(conn, "links.xlsx", str(tmp_path / "links.xlsx"))

    # Discounted page price: price = original, sale_price = effective, page_price = effective.
    prep_discount = {
        "ok": True, "row_index": 1, "sku": "SKU1",
        "source_url": "https://shop.test/products/scrub",
        "source_name": "Scrub", "source_price": 90.0,
        "scraped": {
            "url_type": "product_url", "domain": "shop.test",
            "scraped_name": "Scrub", "scraped_price": 120.0,
            "scraped_original_price": 150.0,
            "scraped_stock_status": "instock", "scraped_quantity": 7,
            "currency": "EGP", "extraction_source": "jsonld",
        },
        "scraped_images": [], "downloaded": [], "name_ar": "سكراب", "name_en": "Scrub",
    }
    res1, st1, _ = li._finalize_link_row(prep_discount, {})
    assert st1 == "ok"
    assert res1["price"] == 150.0
    assert res1["sale_price"] == 120.0
    assert res1["page_price"] == 120.0
    assert res1["quantity"] == 7
    assert res1["stock_status"] == "instock"

    # No discount: price == page_price, sale_price empty; stock defaults to instock.
    prep_plain = {
        "ok": True, "row_index": 2, "sku": "SKU2",
        "source_url": "https://shop.test/products/plain",
        "source_name": "Plain", "source_price": 90.0,
        "scraped": {
            "url_type": "product_url", "domain": "shop.test",
            "scraped_name": "Plain", "scraped_price": 80.0,
            "currency": "EGP", "extraction_source": "jsonld",
        },
        "scraped_images": [], "downloaded": [], "name_ar": "عادي", "name_en": "Plain",
    }
    res2, st2, _ = li._finalize_link_row(prep_plain, {})
    assert st2 == "ok"
    assert res2["price"] == 80.0 and res2["page_price"] == 80.0
    assert res2["sale_price"] is None
    assert res2["quantity"] is None
    assert res2["stock_status"] == "instock"

    # No page price: fallback to sheet price/sale_price/quantity/stock.
    prep_sheet = {
        "ok": True, "row_index": 3, "sku": "SKU3",
        "source_url": "https://shop.test/products/sheet",
        "source_name": "Sheet", "source_price": 200.0,
        "source_sale_price": 100.0, "source_quantity": 5,
        "source_stock_status": "out_of_stock",
        "scraped": {"url_type": "product_url", "domain": "shop.test",
                    "scraped_name": "Sheet", "error": "fetch_failed:ReadTimeout"},
        "scraped_images": [], "downloaded": [], "name_ar": "شيت", "name_en": "Sheet",
    }
    res3, st3, _ = li._finalize_link_row(prep_sheet, {})
    assert st3 == "ok"
    assert res3["price"] == 200.0 and res3["sale_price"] == 100.0
    assert res3["page_price"] is None
    assert res3["quantity"] == 5 and res3["stock_status"] == "outofstock"

    # Failed row (no name/image): stock stays empty.
    prep_err = {"ok": True, "row_index": 4, "sku": "SKU4", "source_url": "",
                "scraped": {"error": "missing_url"}, "scraped_images": [], "downloaded": []}
    res4, st4, _ = li._finalize_link_row(prep_err, {})
    assert st4 == "error" and res4["stock_status"] is None

    for res, st, ri, sku in [
        (res1, st1, 1, "SKU1"), (res2, st2, 2, "SKU2"),
        (res3, st3, 3, "SKU3"), (res4, st4, 4, "SKU4"),
    ]:
        tmp_db.link_row_upsert(conn, job_id, ri, sku, prep_discount["source_url"], None, res, st)
    conn.commit()
    conn.close()

    out = li._write_outputs(job_id)
    wb = load_workbook(out["xlsx"], read_only=True)
    rows = list(wb["Results"].values)
    headers = list(rows[0])
    wb.close()
    for col in ("price", "sale_price", "page_price", "quantity", "stock_status"):
        assert col in headers
    by_sku = {r[headers.index("sku")]: dict(zip(headers, r)) for r in rows[1:]}
    assert by_sku["SKU1"]["price"] == 150.0
    assert by_sku["SKU1"]["sale_price"] == 120.0
    assert by_sku["SKU1"]["quantity"] == 7
    assert by_sku["SKU1"]["stock_status"] == "instock"
    assert by_sku["SKU2"]["sale_price"] in (None, "")
    assert by_sku["SKU3"]["stock_status"] == "outofstock"

    monkeypatch.setattr(main, "get_link_job", lambda jid: {"id": jid, "rows": [{
        "row_index": 1, "sku": "SKU1", "source_url": "https://shop.test/products/scrub",
        "status": "ok", "result": res1,
    }]})
    data = main.get_link_job_rows(job_id, 0, 10)
    row = data["rows"][0]
    assert row["sale_price"] == 120.0
    assert row["quantity"] == 7
    assert row["stock_status"] == "instock"


def test_read_link_rows_detects_sale_quantity_and_stock_columns(tmp_path):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["SKU", "Product Name", "Price", "Sale Price", "Quantity", "Stock Status", "Product URL"])
    ws.append(["A1", "Thing", 200, 150, 4, "out of stock", "https://shop.test/products/a"])
    ws.append(["A2", "Other", 90, None, None, "in_stock", "https://shop.test/products/b"])
    path = tmp_path / "sale.xlsx"
    wb.save(path)

    parsed = li.read_link_rows(path)
    rows = parsed["items"]
    assert len(rows) == 2
    assert rows[0]["source_price"] == 200.0
    assert rows[0]["source_sale_price"] == 150.0
    assert rows[0]["source_quantity"] == 4
    assert rows[0]["source_stock_status"] == "outofstock"
    assert rows[1]["source_price"] == 90.0
    assert rows[1]["source_sale_price"] is None
    assert rows[1]["source_quantity"] is None
    assert rows[1]["source_stock_status"] == "instock"


def test_browser_fetch_can_be_disabled(monkeypatch):
    from app import browser_fetch as bf

    monkeypatch.setenv("LINK_PLAYWRIGHT", "0")
    html, info = bf.fetch_html("https://www.noon.com/egypt-ar/x/N39168154A/p/")
    assert html == ""
    assert info["error"] == "disabled"

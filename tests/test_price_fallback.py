from __future__ import annotations


def test_text_page_price_formats_currencies_and_arabic_digits():
    from app import link_import as li

    assert li._text_page_price("1,250.00 EGP") == (1250.0, "EGP")
    assert li._text_page_price("٢٥٠ جنيه") == (250.0, "EGP")
    assert li._text_page_price("250.00 L.E") == (250.0, "EGP")
    assert li._text_page_price("Price: <span>95.00</span> <span>جنيه</span>") == (95.0, "EGP")
    # "sale" ends with "le" but is not a currency token.
    assert li._text_page_price("sale 95.00") == (None, None)
    assert li._text_page_price("250.00 KWD") == (250.0, "KWD")


def test_html_price_reads_og_meta_microdata_jsonld_and_state_json():
    from app import link_import as li

    og = '<meta property="og:price:amount" content="320"><meta property="og:price:currency" content="EGP">'
    out = li._html_price(og, "https://shop.test/p/1")
    assert out["price"] == 320.0 and out["currency"] == "EGP" and out["source"] == "meta"

    micro = '<meta itemprop="price" content="450.5"><meta itemprop="priceCurrency" content="SAR">'
    out = li._html_price(micro, "https://shop.test/p/2")
    assert out["price"] == 450.5 and out["currency"] == "SAR" and out["source"] == "microdata"

    ld = (
        '<script type="application/ld+json">'
        '{"@type":"Product","name":"X","offers":{"@type":"AggregateOffer","lowPrice":"180.00","priceCurrency":"EGP"}}'
        "</script>"
    )
    out = li._html_price(ld, "https://shop.test/p/3")
    assert out["price"] == 180.0 and out["source"] == "jsonld"

    ld2 = (
        '<script type="application/ld+json">'
        '{"@type":"Product","name":"X","offers":[{"@type":"Offer","priceCurrency":"EGP"},'
        '{"@type":"Offer","price":"75.5","priceCurrency":"EGP"}]}'
        "</script>"
    )
    out = li._html_price(ld2, "https://shop.test/p/4")
    assert out["price"] == 75.5 and out["source"] == "jsonld"

    state = (
        '<script id="__INITIAL_STATE__" type="application/json">'
        '{"product":{"sku":"A1","product_name":"Thing","images":["https://cdn.test/a.jpg"],'
        '"sale_price":123.0,"currency":"EGP"}}'
        "</script>"
    )
    out = li._html_price(state, "https://shop.test/p/5")
    assert out["price"] == 123.0 and out["currency"] == "EGP" and out["source"] == "state_json"


def test_host_circuit_cooldown_recovers_after_time(monkeypatch):
    from app import link_import as li

    clock = [1000.0]
    monkeypatch.setattr(li.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(li, "_host_state", {})
    monkeypatch.setenv("LINK_HOST_FAILURES", "2")
    monkeypatch.setenv("LINK_HOST_COOLDOWN", "30")

    li._note_host_result("shop.test", False)
    assert not li._host_is_blocked("shop.test")
    li._note_host_result("shop.test", False)
    assert li._host_is_blocked("shop.test")

    clock[0] += 29
    assert li._host_is_blocked("shop.test")
    clock[0] += 2
    assert not li._host_is_blocked("shop.test")

    # A success resets the failure counter and any block.
    li._note_host_result("shop.test", False)
    li._note_host_result("shop.test", False)
    assert li._host_is_blocked("shop.test")
    li._note_host_result("shop.test", True)
    assert not li._host_is_blocked("shop.test")


def test_scrape_generic_uses_playwright_when_price_is_js_rendered(tmp_db, monkeypatch):
    from app import link_import as li

    calls = {"fetch": 0, "pw": 0}

    class _Resp:
        text = (
            "<html><head>"
            '<meta property="og:title" content="Cool Product">'
            '<meta property="og:image" content="https://cdn.test/p.jpg">'
            "</head><body><h1>Cool Product</h1></body></html>"
        )

    def fake_fetch(url, timeout=None):
        calls["fetch"] += 1
        return _Resp()

    def fake_pw(url):
        calls["pw"] += 1
        return (
            '<html><head><meta property="product:price:amount" content="250">'
            '<meta property="product:price:currency" content="EGP"></head></html>',
            {"error": None},
        )

    monkeypatch.setattr(li, "_fetch", fake_fetch)
    monkeypatch.setattr(li, "_playwright_fetch_html", fake_pw)
    monkeypatch.setattr(li, "_host_state", {})

    url = "https://shop.test/products/cool"
    scraped = li.scrape_product_page(url)
    assert scraped["scraped_price"] == 250.0
    assert scraped["currency"] == "EGP"
    assert scraped["scraped_name"] == "Cool Product"
    assert scraped["scraped_images"] == ["https://cdn.test/p.jpg"]
    assert "playwright" in scraped["extraction_source"]
    assert scraped.get("warning") in (None, "")
    assert calls["pw"] == 1

    # Price was found -> result is cached and reused.
    again = li.scrape_product_page(url)
    assert again.get("cache") == "hit"
    assert again["scraped_price"] == 250.0
    assert calls["fetch"] == 1 and calls["pw"] == 1


def test_scrape_missing_price_is_not_cached_and_reports_warning(tmp_db, monkeypatch):
    from app import link_import as li

    calls = {"fetch": 0}

    class _Resp:
        text = '<html><head><meta property="og:title" content="No Price Product"></head></html>'

    def fake_fetch(url, timeout=None):
        calls["fetch"] += 1
        return _Resp()

    monkeypatch.setattr(li, "_fetch", fake_fetch)
    monkeypatch.setattr(li, "_playwright_fetch_html", lambda url: ("", {"error": "disabled"}))
    monkeypatch.setattr(li, "_host_state", {})

    url = "https://shop.test/products/no-price"
    first = li.scrape_product_page(url)
    assert first["scraped_price"] is None
    assert first["warning"] == "price_not_found"
    assert first.get("cache") != "hit"

    second = li.scrape_product_page(url)
    assert second["scraped_price"] is None
    assert calls["fetch"] == 2


def test_scrape_blocked_host_tries_reader_proxy_for_price(tmp_db, monkeypatch):
    from app import link_import as li

    def fail_fetch(url, timeout=None):
        raise AssertionError("direct fetch must be skipped while the host is blocked")

    monkeypatch.setattr(li, "_fetch", fail_fetch)
    monkeypatch.setattr(li, "_host_is_blocked", lambda host: True)
    monkeypatch.setattr(
        li,
        "_reader_proxy_page",
        lambda url, timeout=None: ("Product page\n250.00 EGP\n", {"price": 250.0, "currency": "EGP", "source": "page_text", "warning": None}),
    )
    monkeypatch.setattr(li, "_playwright_fetch_html", lambda url: ("", {"error": "disabled"}))

    scraped = li.scrape_product_page("https://blocked.test/products/x")
    assert scraped["scraped_price"] == 250.0
    assert scraped["currency"] == "EGP"
    assert scraped["extraction_source"] == "reader_proxy"

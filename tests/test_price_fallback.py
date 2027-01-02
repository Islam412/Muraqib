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


def test_html_price_extracts_original_price_stock_and_quantity():
    from app import link_import as li

    # JSON-LD: listPrice / sale price, availability and inventoryLevel.
    ld = (
        '<script type="application/ld+json">'
        '{"@type":"Product","name":"Scrub","offers":[{"@type":"Offer","price":"120.00",'
        '"priceCurrency":"EGP","priceSpecification":[{"@type":"UnitPriceSpecification",'
        '"priceType":"https://schema.org/ListPrice","price":"150.00"},'
        '{"@type":"UnitPriceSpecification","priceType":"https://schema.org/SalePrice","price":"120.00"}],'
        '"availability":"https://schema.org/InStock","inventoryLevel":{"@type":"QuantitativeValue","value":7}}]}'
        "</script>"
    )
    out = li._html_price(ld, "https://shop.test/p/1")
    assert out["price"] == 120.0 and out["original_price"] == 150.0
    assert out["stock_status"] == "instock" and out["quantity"] == 7

    ld_oos = (
        '<script type="application/ld+json">'
        '{"@type":"Product","name":"Scrub","offers":{"@type":"Offer","price":"90","priceCurrency":"EGP",'
        '"availability":"https://schema.org/OutOfStock"}}'
        "</script>"
    )
    out = li._html_price(ld_oos, "https://shop.test/p/2")
    assert out["price"] == 90.0 and out["original_price"] is None
    assert out["stock_status"] == "outofstock"

    # Meta tags: product:price is original, product:sale_price is effective.
    meta = (
        '<meta property="product:price:amount" content="150">'
        '<meta property="product:sale_price:amount" content="120">'
        '<meta property="product:price:currency" content="EGP">'
        '<meta property="product:availability" content="in stock">'
    )
    out = li._html_price(meta, "https://shop.test/p/3")
    assert out["price"] == 120.0 and out["original_price"] == 150.0
    assert out["stock_status"] == "instock"

    meta2 = (
        '<meta property="og:price:amount" content="120">'
        '<meta property="og:price:currency" content="EGP">'
        '<meta property="og:price:original_price:amount" content="150">'
        '<meta property="product:availability" content="out of stock">'
    )
    out = li._html_price(meta2, "https://shop.test/p/4")
    assert out["price"] == 120.0 and out["original_price"] == 150.0
    assert out["stock_status"] == "outofstock"

    # Microdata availability.
    micro = (
        '<meta itemprop="price" content="450.5">'
        '<meta itemprop="priceCurrency" content="SAR">'
        '<link itemprop="availability" href="https://schema.org/OutOfStock">'
    )
    out = li._html_price(micro, "https://shop.test/p/5")
    assert out["price"] == 450.5 and out["stock_status"] == "outofstock"

    # State JSON: sale price + original compare-at + stock + quantity.
    state = (
        '<script id="__INITIAL_STATE__" type="application/json">'
        '{"product":{"sku":"A1","product_name":"Thing","images":["https://cdn.test/a.jpg"],'
        '"price":200.0,"sale_price":123.0,"compare_at_price":200.0,"currency":"EGP",'
        '"stock_status":"in_stock","quantity":3}}'
        "</script>"
    )
    out = li._html_price(state, "https://shop.test/p/6")
    assert out["price"] == 123.0 and out["original_price"] == 200.0
    assert out["stock_status"] == "instock" and out["quantity"] == 3


def test_shopify_variants_extract_compare_at_stock_and_quantity():
    from app import link_import as li

    variants = [
        {
            "price": "120.00", "compare_at_price": "150.00", "available": False,
            "inventory_management": "shopify", "inventory_quantity": 0,
        },
        {
            "price": "130.00", "compare_at_price": "160.00", "available": True,
            "inventory_management": "shopify", "inventory_quantity": 4,
        },
        {
            "price": "140.00", "compare_at_price": None, "available": True,
            "inventory_management": None, "inventory_quantity": 9,
        },
    ]
    out = li._shopify_pricing_from_variants(variants, cents=False)
    # Cheapest available variant is chosen (130), its compare-at is 160.
    assert out["price"] == 130.0 and out["original_price"] == 160.0
    assert out["stock_status"] == "instock" and out["quantity"] == 4

    all_out = [
        {"price": "50", "available": False, "inventory_management": "shopify", "inventory_quantity": 0},
    ]
    out = li._shopify_pricing_from_variants(all_out, cents=False)
    assert out["price"] == 50.0 and out["original_price"] is None
    assert out["stock_status"] == "outofstock" and out["quantity"] == 0

    # Cents variant payload (.js endpoint) divides compare_at_price too.
    cents = [{"price": 12000, "compare_at_price": 15000, "available": True}]
    out = li._shopify_pricing_from_variants(cents, cents=True)
    assert out["price"] == 120.0 and out["original_price"] == 150.0


def test_meta_content_is_linear_on_large_html_with_missing_property():
    import time

    from app import link_import as li

    # Regression: attribute-order fallback regexes used to backtrack across the
    # whole document when a requested meta property was absent (hanging a scrape
    # worker for minutes and starving the API event loop on large pages).
    filler = "<div>" + ('text "quoted" more ' * 12000) + "</div>"
    html = (
        '<meta property="og:title" content="Item">'
        '<meta property="og:price:amount" content="325.00">'
        '<meta property="og:price:currency" content="EGP">'
        + filler
    )
    started = time.perf_counter()
    assert li._meta_content(html, "product:price:amount") is None
    assert li._meta_content(html, "og:price:amount") == "325.00"
    assert li._meta_content(html, "og:price:currency") == "EGP"
    out = li._html_price(html, "https://shop.test/products/p")
    assert out["price"] == 325.0 and out["currency"] == "EGP" and out["source"] == "meta"
    assert time.perf_counter() - started < 1.5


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


def test_stale_reader_proxy_cache_without_identity_is_refreshed(tmp_db, monkeypatch):
    from app import db
    from app import link_import as li

    url = "https://stale.test/products/old-scrub"
    cache_key = "scrape:" + li.sha256_bytes(url.encode("utf-8"))
    conn = db.get_conn()
    db.cache_set(conn, cache_key, "scrape", {
        "source_url": url,
        "extracted_price": 3000.0,
        "scraped_price": 3000.0,
        "currency": "EGP",
        "extraction_source": "reader_proxy",
    })
    conn.commit()
    conn.close()

    assert li._is_failed_scrape({"scraped_price": 3000.0, "extraction_source": "reader_proxy"})
    assert not li._is_failed_scrape({
        "scraped_name": "Old Scrub",
        "scraped_price": 700.0,
        "extraction_source": "playwright",
    })

    html = (
        "<html><head>"
        "<title>Old Scrub</title>"
        '<meta property="og:title" content="Old Scrub">'
        '<meta property="og:description" content="Fresh description">'
        '<meta property="og:price:amount" content="700.00">'
        '<meta property="og:price:currency" content="EGP">'
        "</head></html>"
    )

    class _Resp:
        text = html

    monkeypatch.setattr(li, "_fetch", lambda url, timeout=None, headers=None: _Resp())
    monkeypatch.setattr(li, "_host_state", {})

    scraped = li.scrape_product_page(url)
    assert scraped.get("cache") != "hit"
    assert scraped["scraped_name"] == "Old Scrub"
    assert scraped["scraped_description"] == "Fresh description"
    assert scraped["scraped_price"] == 700.0


def test_scrape_uses_playwright_when_direct_request_is_rate_limited(tmp_db, monkeypatch):
    import httpx
    from app import link_import as li

    calls = {"fetch": 0, "reader": 0, "pw": 0}

    def fake_fetch(url, timeout=None, headers=None):
        calls["fetch"] += 1
        req = httpx.Request("GET", url)
        resp = httpx.Response(429, request=req, headers={"retry-after": "60"})
        raise httpx.HTTPStatusError("429 Too Many Requests", request=req, response=resp)

    def fake_reader(url, timeout=None, **kwargs):
        calls["reader"] += 1
        return "", {"price": None, "currency": None, "source": None, "warning": "reader_fetch_failed:HTTPStatusError"}

    pw_html = (
        "<html><head>"
        '<script>Shopify.currency = {"active":"EGP"};</script>'
        '<meta property="og:title" content="White Classic Scrub">'
        '<meta property="og:description" content="Comfortable scrub for doctors and nurses.">'
        '<meta property="og:image" content="https://cdn.test/white.png">'
        '<meta property="og:price:amount" content="700.00">'
        '<meta property="og:price:currency" content="EGP">'
        "</head><body></body></html>"
    )

    def fake_pw(url):
        calls["pw"] += 1
        return pw_html, {"error": None, "status": 200, "channel": "chrome"}

    monkeypatch.setattr(li, "_fetch", fake_fetch)
    monkeypatch.setattr(li, "_reader_proxy_page", fake_reader)
    monkeypatch.setattr(li, "_playwright_fetch_html", fake_pw)
    monkeypatch.setattr(li, "_host_state", {})

    url = "https://apex.test/products/white-classic-scrub"
    scraped = li.scrape_product_page(url)
    assert scraped.get("error") is None
    assert scraped["scraped_name"] == "White Classic Scrub"
    assert scraped["scraped_description"] == "Comfortable scrub for doctors and nurses."
    assert scraped["scraped_images"] == ["https://cdn.test/white.png"]
    assert scraped["scraped_price"] == 700.0
    assert scraped["currency"] == "EGP"
    assert scraped["extraction_source"] == "playwright"
    assert scraped.get("warning") in (None, "")
    assert calls == {"fetch": 1, "reader": 1, "pw": 1}


def test_scrape_shopify_product_json_fills_missing_fields(tmp_db, monkeypatch):
    import json

    import httpx
    from app import link_import as li

    calls: list[str] = []

    class _Resp:
        def __init__(self, text: str):
            self.text = text

    def fake_fetch(url, timeout=None, headers=None):
        calls.append(url)
        if url.endswith("/products/worker-scrub.json"):
            return _Resp(json.dumps({
                "product": {
                    "title": "Worker Scrub",
                    "body_html": "<p>Durable <b>scrub</b> top</p>",
                    "vendor": "Acme",
                    "variants": [
                        {"price": "32.50", "sku": "WS-1", "available": True},
                        {"price": "40.00", "sku": "WS-2", "available": False},
                    ],
                    "images": [
                        {"src": "https://cdn.shop.test/ws-a.jpg"},
                        {"src": "https://cdn.shop.test/ws-b.jpg"},
                    ],
                }
            }))
        if url.endswith("/products/worker-scrub.js"):
            req = httpx.Request("GET", url)
            resp = httpx.Response(404, request=req)
            raise httpx.HTTPStatusError("404", request=req, response=resp)
        return _Resp('<html><head><script>{"currency":"EGP"}</script></head><body></body></html>')

    monkeypatch.setattr(li, "_fetch", fake_fetch)
    monkeypatch.setattr(li, "_playwright_fetch_html", lambda url: ("", {"error": "disabled"}))
    monkeypatch.setattr(li, "_host_state", {})

    scraped = li.scrape_product_page("https://shopjson.test/products/worker-scrub")
    assert scraped.get("error") is None
    assert scraped["scraped_name"] == "Worker Scrub"
    assert scraped["scraped_description"] == "Durable scrub top"
    assert scraped["brand"] == "Acme"
    assert scraped["scraped_price"] == 32.5
    assert scraped["currency"] == "EGP"
    assert scraped["scraped_images"] == [
        "https://cdn.shop.test/ws-a.jpg",
        "https://cdn.shop.test/ws-b.jpg",
    ]
    assert "shopify.json" in scraped["extraction_source"]
    assert calls == [
        "https://shopjson.test/products/worker-scrub",
        "https://shopjson.test/products/worker-scrub.json",
    ]

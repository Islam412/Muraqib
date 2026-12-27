from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest
from fastapi import HTTPException
from openpyxl import load_workbook

from app import website_import as wi


def _http_status_error(code: int, url: str = "https://site.test/") -> httpx.HTTPStatusError:
    req = httpx.Request("GET", url)
    resp = httpx.Response(code, request=req)
    return httpx.HTTPStatusError(f"error {code}", request=req, response=resp)


def test_normalize_site_url_and_product_url_heuristics():
    assert wi.normalize_site_url("example.com") == "https://example.com/"
    assert wi.normalize_site_url("  https://Shop.Example.com/en/  ") == "https://shop.example.com/en"
    with pytest.raises(ValueError):
        wi.normalize_site_url("")
    with pytest.raises(ValueError):
        wi.normalize_site_url("not a url")

    assert wi._looks_product_url("https://s.test/products/red-shoe")
    assert wi._looks_product_url("https://s.test/en/products/red-shoe")
    assert wi._looks_product_url("https://s.test/product/widget-a")
    assert wi._looks_product_url("https://s.test/collections/all/products/widget-a")
    assert wi._looks_product_url("https://s.test/item/123")
    assert wi._looks_product_url("https://s.test/shop/p/abc")
    assert wi._looks_product_url("https://s.test/old-product.html")
    assert not wi._looks_product_url("https://s.test/cart")
    assert not wi._looks_product_url("https://s.test/pages/about")
    assert not wi._looks_product_url("https://s.test/products")
    assert not wi._looks_product_url("https://s.test/products/red-shoe.jpg")
    assert wi._looks_listing_url("https://s.test/collections/all")
    assert wi._looks_listing_url("https://s.test/collections/all?page=2")
    assert wi._looks_listing_url("https://s.test/shop")
    assert wi._looks_listing_url("https://s.test/")
    assert not wi._looks_listing_url("https://s.test/products/red-shoe")


def test_discover_shopify_paginates_and_fills_currency(monkeypatch):
    homepage = (
        '<html><head><script>'
        'var Shopify = {}; Shopify.currency = {"active":"EGP","rate":"1.0"};'
        '</script><link href="https://cdn.shopify.com/x.css"></head><body></body></html>'
    )
    page1 = [
        {
            "handle": f"item-{i:03d}",
            "title": f"Item {i}",
            "variants": [{"price": "12.50", "sku": f"SKU-{i}", "featured_image": {"src": f"https://cdn.shop.test/{i}.jpg"}}],
            "images": [{"src": f"https://cdn.shop.test/{i}.jpg"}],
        }
        for i in range(250)
    ]
    page2 = [{
        "handle": "item-250",
        "title": "Item 250",
        "variants": [{"price": "99", "sku": "SKU-250"}],
        "images": [],
    }]
    calls = []

    def fake_json(url, timeout=None):
        calls.append(url)
        m = re.search(r"page=(\d+)", url)
        page = int(m.group(1)) if m else 1
        return {"products": page1 if page == 1 else (page2 if page == 2 else [])}

    monkeypatch.setattr(wi, "_http_text", lambda url, timeout=None: homepage)
    monkeypatch.setattr(wi, "_http_json", fake_json)

    res = wi.discover_products("https://shop.test/", limit=0, max_products=500)
    assert res["platform"] == "shopify"
    assert res["currency"] == "EGP"
    assert res["total"] == 251
    assert res["truncated"] is False
    assert res["capped"] is False
    assert res["sources"] == ["shopify_products_json"]
    assert res["products"][0]["url"] == "https://shop.test/products/item-000"
    assert res["products"][0]["name"] == "Item 0"
    assert res["products"][0]["price"] == 12.5
    assert res["products"][0]["currency"] == "EGP"
    assert res["products"][0]["image"] == "https://cdn.shop.test/0.jpg"
    assert res["products"][-1]["url"] == "https://shop.test/products/item-250"
    assert any("products.json?limit=250&page=1" in u for u in calls)
    assert any("products.json?limit=250&page=2" in u for u in calls)

    res_limited = wi.discover_products("https://shop.test/", limit=5, max_products=500)
    assert len(res_limited["products"]) == 5
    assert res_limited["truncated"] is True
    assert res_limited["total"] == 251


def test_discover_shopify_retries_429(monkeypatch):
    homepage = '<html><head><script>Shopify.currency = {"active":"USD"};</script></head></html>'
    calls = {"n": 0}

    def fake_json(url, timeout=None):
        if "products.json" in url:
            calls["n"] += 1
            if calls["n"] == 1:
                raise _http_status_error(429, url)
            return {
                "products": [{
                    "handle": "only-one",
                    "title": "Only One",
                    "variants": [{"price": "10", "sku": "ONE"}],
                    "images": [],
                }]
            }
        raise AssertionError(url)

    monkeypatch.setattr(wi, "_http_text", lambda url, timeout=None: homepage)
    monkeypatch.setattr(wi, "_http_json", fake_json)
    monkeypatch.setattr(wi.time, "sleep", lambda s: None)

    res = wi.discover_products("https://shop.test/", limit=0, max_products=10)
    assert calls["n"] == 2
    assert res["platform"] == "shopify"
    assert res["total"] == 1
    assert res["products"][0]["url"] == "https://shop.test/products/only-one"


def test_discover_woocommerce_store_api(monkeypatch):
    homepage = '<html><head><link href="/wp-content/plugins/woocommerce/x.css"></head></html>'

    def fake_json(url, timeout=None):
        if "products.json" in url:
            raise _http_status_error(404, url)
        if "/wp-json/wc/store/v1/products" in url:
            return [{
                "id": 77,
                "name": "Woo Widget",
                "permalink": "https://woo.test/product/woo-widget/",
                "sku": "WOO-77",
                "prices": {"price": "19900", "currency_code": "USD", "currency_minor_unit": 2},
                "images": [{"src": "https://woo.test/img/widget.jpg"}],
            }]
        raise AssertionError(url)

    monkeypatch.setattr(wi, "_http_text", lambda url, timeout=None: homepage)
    monkeypatch.setattr(wi, "_http_json", fake_json)

    res = wi.discover_products("https://woo.test/", limit=0, max_products=50)
    assert res["platform"] == "woocommerce"
    assert res["sources"] == ["woo_store_api"]
    assert res["total"] == 1
    p = res["products"][0]
    assert p["url"] == "https://woo.test/product/woo-widget"
    assert p["name"] == "Woo Widget"
    assert p["price"] == 199.0
    assert p["currency"] == "USD"
    assert p["image"] == "https://woo.test/img/widget.jpg"


def test_discover_sitemap_with_index_and_filters(monkeypatch):
    homepage = '<html><head><meta property="product:price:currency" content="USD"></head><body></body></html>'

    def fake_text(url, timeout=None):
        if url.rstrip("/") == "https://site.test" or url == "https://site.test/":
            return homepage
        if url.endswith("/robots.txt"):
            return "User-agent: *\nSitemap: https://site.test/sitemap.xml\n"
        if url.endswith("/sitemap.xml") and "product" not in url and "pages" not in url:
            return (
                '<?xml version="1.0"?><sitemapindex>'
                '<sitemap><loc>https://site.test/product-sitemap.xml</loc></sitemap>'
                '<sitemap><loc>https://site.test/pages-sitemap.xml</loc></sitemap>'
                '</sitemapindex>'
            )
        if url.endswith("/product-sitemap.xml"):
            return (
                '<?xml version="1.0"?><urlset>'
                '<url><loc>https://site.test/product/red-shoe/</loc></url>'
                '<url><loc>https://site.test/product/blue-hat/</loc></url>'
                '<url><loc>https://site.test/about/</loc></url>'
                '</urlset>'
            )
        if url.endswith("/pages-sitemap.xml"):
            return (
                '<?xml version="1.0"?><urlset>'
                '<url><loc>https://site.test/about</loc></url>'
                '<url><loc>https://site.test/cart</loc></url>'
                '</urlset>'
            )
        return ""

    def fake_json(url, timeout=None):
        raise _http_status_error(404, url)

    monkeypatch.setattr(wi, "_http_text", fake_text)
    monkeypatch.setattr(wi, "_http_json", fake_json)

    res = wi.discover_products("https://site.test/", limit=0, max_products=50)
    assert res["sources"] == ["sitemap"]
    urls = [p["url"] for p in res["products"]]
    assert urls == [
        "https://site.test/product/red-shoe",
        "https://site.test/product/blue-hat",
    ]
    assert all(p["currency"] == "USD" for p in res["products"])
    assert all(p["source"] == "sitemap" for p in res["products"])


def test_discover_generic_crawl_follows_listing_and_dedups(monkeypatch):
    homepage = (
        '<html><head><meta property="product:price:currency" content="USD"></head><body>'
        '<a href="/products/widget-a"><img src="/img/a.jpg" />Widget A</a>'
        '<a href="/products/widget-a?utm_source=feed">Widget A again</a>'
        '<a href="/collections/all">All products</a>'
        '<a href="/cart">Cart</a>'
        '<a href="/pages/about">About</a>'
        '</body></html>'
    )
    category = (
        '<html><body>'
        '<a href="/product/widget-b">Widget B</a>'
        '<a href="/products/widget-a">Widget A</a>'
        '</body></html>'
    )
    calls = []

    def fake_text(url, timeout=None):
        calls.append(url)
        if url == "https://plain.test/":
            return homepage
        if url == "https://plain.test/collections/all":
            return category
        return ""

    def fake_json(url, timeout=None):
        raise _http_status_error(404, url)

    monkeypatch.setattr(wi, "_http_text", fake_text)
    monkeypatch.setattr(wi, "_http_json", fake_json)

    res = wi.discover_products("https://plain.test/", limit=0, max_products=50)
    assert res["platform"] == "generic"
    assert res["sources"] == ["generic_crawl"]
    assert res["currency"] == "USD"
    urls = [p["url"] for p in res["products"]]
    assert urls == ["https://plain.test/products/widget-a", "https://plain.test/product/widget-b"]
    by_url = {p["url"]: p for p in res["products"]}
    assert by_url["https://plain.test/products/widget-a"]["name"] == "Widget A"
    assert by_url["https://plain.test/products/widget-a"]["image"] == "https://plain.test/img/a.jpg"
    assert by_url["https://plain.test/product/widget-b"]["name"] == "Widget B"
    assert any("collections/all" in u for u in calls)


def test_create_website_job_builds_synthetic_excel_and_metadata(tmp_db, tmp_path, monkeypatch):
    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)
    products = [
        {"url": "https://shop.test/products/red-shoe", "name": "Red Shoe", "price": 25.0, "currency": "USD", "sku": "RED-1"},
        {"url": "https://shop.test/products/blue-hat", "name": "Blue Hat", "price": 10.0, "currency": "USD"},
        {"url": "https://shop.test/products/red-shoe", "name": "Red Shoe dup", "price": 25.0, "currency": "USD"},
        {"url": "https://shop.test/products/green-bag", "name": "Green Bag", "price": 30.0, "currency": "USD"},
    ]

    out = wi.create_website_job("https://shop.test/", products=products, platform="shopify", limit=2, use_ai=False)
    assert out["job_type"] == "website"
    assert out["site_url"] == "https://shop.test/"
    assert out["platform"] == "shopify"
    assert out["discovered_total"] == 3
    assert out["total_rows"] == 2
    assert out["truncated"] is True

    job = wi.li.get_link_job(out["job_id"])
    assert job["summary"]["job_type"] == "website"
    assert job["summary"]["site_url"] == "https://shop.test/"
    assert job["summary"]["platform"] == "shopify"
    assert job["summary"]["use_ai"] is False
    assert job["summary"]["selected_total"] == 2
    assert job["summary"]["discovered_total"] == 3
    xlsx = Path(job["input_path"])
    assert xlsx.exists()
    assert xlsx.name == f"website_{out['job_id']}_links.xlsx"
    assert xlsx.parent.name == job["summary"]["dir"]
    wb = load_workbook(xlsx, read_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    assert rows[0] == ("SKU", "Product URL", "Name", "Price", "Currency")
    assert len(rows) == 3
    assert rows[1][1] == "https://shop.test/products/red-shoe"
    assert rows[1][2] == "Red Shoe"
    assert rows[1][3] == 25.0
    assert rows[1][4] == "USD"
    assert rows[2][1] == "https://shop.test/products/blue-hat"


def test_create_website_job_discovers_when_no_selection(tmp_db, tmp_path, monkeypatch):
    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(
        wi,
        "discover_products",
        lambda url, limit=0: {
            "url": "https://auto.test/",
            "platform": "generic",
            "products": [{"url": "https://auto.test/products/a", "name": "A"}],
            "total": 1,
            "warnings": ["warn-x"],
        },
    )
    out = wi.create_website_job("auto.test")
    assert out["discovered_total"] == 1
    assert out["total_rows"] == 1
    assert out["platform"] == "generic"
    assert "warn-x" in out["warnings"]
    assert out["truncated"] is False
    with pytest.raises(ValueError):
        wi.create_website_job(None)


def test_create_website_job_rejects_missing_or_invalid_site(tmp_db, monkeypatch):
    monkeypatch.setattr(wi, "discover_products", lambda url, limit=0: {"products": [], "warnings": []})
    with pytest.raises(ValueError, match="invalid_url"):
        wi.create_website_job("not a url")
    with pytest.raises(ValueError, match="no_products_found"):
        wi.create_website_job("https://empty.test/")


def test_website_job_end_to_end_without_ai_and_full_retry(tmp_db, tmp_path, monkeypatch):
    from app import free_translate
    from app import link_import as li
    import app.main as main

    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)

    scrape_calls = []

    def fake_scrape(url):
        scrape_calls.append(url)
        if "red-shirt" in url:
            return {
                "url_type": "product_page",
                "domain": "shop.test",
                "product_id": "red-shirt",
                "scraped_name": "Red Shirt",
                "scraped_description": "Nice red shirt",
                "scraped_price": 25.5,
                "currency": "USD",
                "brand": "Acme",
                "scraped_images": ["https://cdn.shop.test/red.jpg"],
                "extraction_source": "html",
            }
        return {
            "url_type": "product_page",
            "domain": "shop.test",
            "product_id": "blue-hat",
            "scraped_name": "Blue Hat",
            "scraped_description": "Nice blue hat",
            "scraped_price": 12.0,
            "currency": "USD",
            "brand": "Acme",
            "scraped_images": ["https://cdn.shop.test/blue.jpg"],
            "extraction_source": "html",
        }

    def fake_download(urls, img_dir, sku):
        img_dir.mkdir(parents=True, exist_ok=True)
        out = []
        for i, u in enumerate(urls):
            p = img_dir / f"{sku}_{i + 1}.jpg"
            p.write_bytes(b"\xff\xd8\xff\xd9")
            out.append({"url": u, "path": str(p), "name": p.name})
        return out

    monkeypatch.setattr(li, "scrape_product_page", fake_scrape)
    monkeypatch.setattr(li, "download_images", fake_download)
    monkeypatch.setattr(li, "_translate_name", lambda name: {"name_en": "English Name", "name_ar": "اسم المنتج"})
    monkeypatch.setattr(free_translate, "translate_long_text", lambda text, src, dst: "وصف عربي" if dst == "ar" else "English desc")
    monkeypatch.setattr(li, "_ai_extract_batch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI called")))
    monkeypatch.setattr(li, "_ai_extract_or_translate", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI called")))

    created = wi.create_website_job(
        "https://shop.test/",
        products=[
            {"url": "https://shop.test/products/red-shirt", "name": "Red Shirt", "price": 20.0, "currency": "USD"},
            {"url": "https://shop.test/products/blue-hat", "name": "Blue Hat", "price": 10.0, "currency": "USD"},
        ],
        platform="shopify",
        use_ai=False,
    )
    job_id = created["job_id"]
    result = wi.run_website_job(job_id)
    assert result["status"] == "done"
    assert result["ok"] == 2
    assert result["errors"] == 0
    assert result["ai_requests"] == 0
    assert result["ai_rows"] == 0
    assert len(scrape_calls) == 2

    job = li.get_link_job(job_id)
    summary = job["summary"]
    assert summary["job_type"] == "website"
    assert summary["site_url"] == "https://shop.test/"
    assert summary["platform"] == "shopify"
    assert summary["use_ai"] is False
    assert summary["ai_requests"] == 0
    assert summary["failed_items_total"] == 0
    assert Path(summary["output_xlsx"]).exists()
    xlsx = Path(summary["output_xlsx"])
    wb = load_workbook(xlsx, read_only=True)
    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    headers = list(rows[0])
    by_url = {dict(zip(headers, r))["source_url"]: dict(zip(headers, r)) for r in rows[1:]}
    red = by_url["https://shop.test/products/red-shirt"]
    assert red["name_ar"] == "اسم المنتج"
    assert red["name_en"] == "Red Shirt"
    assert red["desc_ar"] == "وصف عربي"
    assert red["desc_en"] == "Nice red shirt"
    assert red["price"] == 25.5
    assert red["page_price"] == 25.5
    assert red["source_price"] == 20.0
    assert red["currency"] == "USD"
    assert red["ai_provider"] is None
    assert red["status"] == "ok"

    rows_api = main.get_link_job_rows(job_id, 0, 10)
    assert rows_api["total"] == 2
    api_by_url = {r["source_url"]: r for r in rows_api["rows"]}
    red_api = api_by_url["https://shop.test/products/red-shirt"]
    assert red_api["name_ar"] == "اسم المنتج"
    assert red_api["price"] == 25.5
    assert red_api["page_price"] == 25.5
    assert red_api["failures"] == []
    assert red_api["retryable"] is False

    # Full retry preserves website metadata and reruns from the synthetic links Excel.
    retry_res = li.retry_link_job(job_id, full=True)
    assert retry_res["status"] == "done"
    assert retry_res["scope"] == "full"
    assert len(scrape_calls) == 4
    job2 = li.get_link_job(job_id)
    assert job2["summary"]["job_type"] == "website"
    assert job2["summary"]["site_url"] == "https://shop.test/"
    assert job2["summary"]["platform"] == "shopify"
    assert job2["summary"]["retry_count"] == 1
    assert main.get_link_job_rows(job_id, 0, 10)["total"] == 2


def test_website_api_endpoints_and_job_listing(tmp_db, tmp_path, monkeypatch):
    import app.main as main

    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)

    # Discovery endpoint delegates to discover_products.
    seen = {}

    def fake_discover(url, limit=0, max_products=None):
        seen["args"] = (url, limit, max_products)
        return {"url": "https://x.test/", "platform": "shopify", "products": [{"url": "https://x.test/products/a"}], "total": 1, "warnings": []}

    monkeypatch.setattr(main, "discover_website_products", fake_discover)
    res = main.website_import_discover({"url": "https://x.test/", "limit": "5", "max_products": 20})
    assert seen["args"] == ("https://x.test/", 5, 20)
    assert res["total"] == 1
    with pytest.raises(HTTPException) as e:
        main.website_import_discover({"url": "  "})
    assert e.value.status_code == 400

    monkeypatch.setattr(main, "discover_website_products", lambda *a, **k: (_ for _ in ()).throw(ValueError("no_products_found")))
    with pytest.raises(HTTPException) as e2:
        main.website_import_discover({"url": "https://empty.test/"})
    assert e2.value.status_code == 400

    # Create endpoint queues the background runner.
    class FakeBackground:
        def __init__(self):
            self.tasks = []

        def add_task(self, fn, *args, **kwargs):
            self.tasks.append((fn, args, kwargs))

    created = wi.create_website_job(
        "https://x.test/",
        products=[{"url": "https://x.test/products/a", "name": "A"}],
        platform="shopify",
    )
    bg = FakeBackground()
    # Use the real endpoint with URL discovery monkeypatched to return our known job is
    # unnecessary; instead verify direct dispatch of the creator output shape.
    monkeypatch.setattr(main, "create_website_import_job", lambda *a, **k: dict(created))
    resp = main.create_website_import_job_api(bg, {"url": "https://x.test/", "limit": 0, "use_ai": False})
    assert resp["job_id"] == created["job_id"]
    assert resp["status"] == "queued"
    assert len(bg.tasks) == 1
    assert bg.tasks[0][0] is main.run_website_job
    assert bg.tasks[0][1] == (created["job_id"], None)

    # A normal link job must not leak into the website jobs list.
    conn = tmp_db.get_conn()
    regular_id = tmp_db.link_job_create(conn, "links.xlsx", str(tmp_path / "links.xlsx"), {"total_rows": 1})
    conn.commit()
    conn.close()
    listing = main.list_website_import_jobs_api(limit=50)
    ids = [j["id"] for j in listing["jobs"]]
    assert created["job_id"] in ids
    assert regular_id not in ids
    entry = next(j for j in listing["jobs"] if j["id"] == created["job_id"])
    assert entry["site_url"] == "https://x.test/"
    assert entry["platform"] == "shopify"
    assert entry["summary"]["job_type"] == "website"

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
            "body_html": f"<p>Item {i} desc</p>",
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
    assert res["products"][0]["description"] == "Item 0 desc"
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
                "description": "<p>Woo Widget desc</p>",
                "short_description": "<p>Short</p>",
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
    assert p["description"] == "Woo Widget desc"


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
    assert "description" in by_url["https://plain.test/products/widget-a"]
    assert wi._is_generic_anchor_text("خصم 35 %")
    assert wi._is_generic_anchor_text("عرض على المنتج")
    assert any("collections/all" in u for u in calls)


def test_create_website_job_builds_synthetic_excel_and_metadata(tmp_db, tmp_path, monkeypatch):
    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)
    products = [
        {"url": "https://shop.test/products/red-shoe", "name": "Red Shoe", "price": 25.0, "currency": "USD", "sku": "RED-1", "image": "https://cdn.shop.test/red.jpg", "description": "Comfy red shoe"},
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
    assert out["website_mode"] == "fallback"
    assert out["discovered_only"] is False

    job = wi.li.get_link_job(out["job_id"])
    assert job["summary"]["job_type"] == "website"
    assert job["summary"]["site_url"] == "https://shop.test/"
    assert job["summary"]["platform"] == "shopify"
    assert job["summary"]["use_ai"] is False
    assert job["summary"]["website_mode"] == "fallback"
    assert job["summary"]["discovered_only"] is False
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
    assert rows[0] == (
        "SKU", "Product URL", "Name", "Price", "Sale Price", "Currency",
        "Quantity", "Stock Status", "Image", "Description",
    )
    assert len(rows) == 3
    assert rows[1][1] == "https://shop.test/products/red-shoe"
    assert rows[1][2] == "Red Shoe"
    assert rows[1][3] == 25.0
    assert rows[1][4] is None
    assert rows[1][5] == "USD"
    assert rows[1][8] == "https://cdn.shop.test/red.jpg"
    assert rows[1][9] == "Comfy red shoe"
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


def test_website_direct_mode_uses_discovery_and_translates_without_scraping(tmp_db, tmp_path, monkeypatch):
    from app import free_translate
    from app import link_import as li
    import app.main as main

    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)

    def fail_scrape(url):
        raise AssertionError(f"direct mode should not scrape product pages: {url}")

    downloaded = []

    def fake_download(urls, img_dir, sku):
        downloaded.append((sku, list(urls)))
        img_dir.mkdir(parents=True, exist_ok=True)
        out = []
        for i, u in enumerate(urls):
            p = img_dir / f"{sku}_{i + 1}.jpg"
            p.write_bytes(b"\xff\xd8\xff\xd9")
            out.append({"url": u, "path": str(p), "name": p.name})
        return out

    name_calls = []

    def fake_translate_name(name):
        name_calls.append(name)
        return {"name_en": "English Name", "name_ar": "اسم المنتج"}

    desc_calls = []

    def fake_translate_long(text, src, dst):
        desc_calls.append((text, src, dst))
        return "Lovely red description" if dst == "en" else "وصف عربي"

    monkeypatch.setattr(li, "scrape_product_page", fail_scrape)
    monkeypatch.setattr(li, "download_images", fake_download)
    monkeypatch.setattr(li, "_translate_name", fake_translate_name)
    monkeypatch.setattr(free_translate, "translate_long_text", fake_translate_long)
    monkeypatch.setattr(li, "_ai_extract_batch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI called")))
    monkeypatch.setattr(li, "_ai_extract_or_translate", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI called")))

    created = wi.create_website_job(
        "https://shop.test/",
        products=[{
            "url": "https://shop.test/products/red-shirt",
            "name": "Red Shirt",
            "description": "وصف أحمر رائع",
            "price": 20.0,
            "currency": "USD",
            "image": "https://cdn.shop.test/red.jpg",
        }],
        platform="shopify",
        discovered_only=True,
        use_ai=False,
    )
    assert created["website_mode"] == "discovered"
    assert created["discovered_only"] is True
    job_id = created["job_id"]
    assert li.get_link_job(job_id)["summary"]["website_mode"] == "discovered"

    result = wi.run_website_job(job_id)
    assert result["status"] == "done"
    assert result["ok"] == 1
    assert result["errors"] == 0
    assert result["ai_requests"] == 0
    assert downloaded == [("RED-SHIRT", ["https://cdn.shop.test/red.jpg"])]
    assert desc_calls == [("وصف أحمر رائع", "ar", "en")]
    assert name_calls == ["Red Shirt"]

    job = li.get_link_job(job_id)
    summary = job["summary"]
    assert summary["website_mode"] == "discovered"
    assert summary["failed_items_total"] == 0
    row = job["rows"][0]
    res = row["result"]
    assert row["status"] == "ok"
    assert res["name_en"] == "Red Shirt"
    assert res["name_ar"] == "اسم المنتج"
    assert res["desc_ar"] == "وصف أحمر رائع"
    assert res["desc_en"] == "Lovely red description"
    assert res["price"] == 20.0
    assert res["source_price"] == 20.0
    assert res["page_price"] == 20.0
    assert res["currency"] == "USD"
    assert res["extraction_source"] == "discovered"
    assert res["downloaded_images"][0]["url"] == "https://cdn.shop.test/red.jpg"
    rows_api = main.get_link_job_rows(job_id, 0, 10)
    assert rows_api["rows"][0]["desc_ar"] == "وصف أحمر رائع"
    assert rows_api["rows"][0]["desc_en"] == "Lovely red description"
    assert rows_api["rows"][0]["failures"] == []

    # Full retry keeps the direct-discovery mode and still avoids page scraping.
    retry_res = li.retry_link_job(job_id, full=True)
    assert retry_res["status"] == "done"
    again = li.get_link_job(job_id)
    assert again["summary"]["website_mode"] == "discovered"
    assert again["summary"]["retry_count"] == 1
    assert again["rows"][0]["result"]["desc_en"] == "Lovely red description"


def test_website_direct_mode_enriches_missing_description_from_page(tmp_db, tmp_path, monkeypatch):
    from app import free_translate
    from app import link_import as li

    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)

    scrape_calls = []

    def fake_scrape(url):
        scrape_calls.append(url)
        return {
            "url_type": "product_page",
            "domain": "shop.test",
            "product_id": "blue-hat",
            "scraped_name": "Page Name Should Not Win",
            "scraped_description": "Soft blue hat",
            "scraped_price": 99.0,
            "currency": "EUR",
            "brand": "Acme",
            "scraped_images": ["https://page.test/blue-main.jpg"],
            "extraction_source": "jsonld/next/meta",
        }

    downloaded = []

    def fake_download(urls, img_dir, sku):
        downloaded.append(list(urls))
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
    monkeypatch.setattr(free_translate, "translate_long_text", lambda text, src, dst: "قبعة زرقاء ناعمة" if dst == "ar" else "English desc")
    monkeypatch.setattr(li, "_ai_extract_batch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI called")))
    monkeypatch.setattr(li, "_ai_extract_or_translate", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI called")))

    created = wi.create_website_job(
        "https://shop.test/",
        products=[{
            "url": "https://shop.test/products/blue-hat",
            "name": "Blue Hat",
            "price": 10.0,
            "currency": "USD",
            "image": "https://cdn.shop.test/blue.jpg",
        }],
        platform="shopify",
        discovered_only=True,
        use_ai=False,
    )
    job_id = created["job_id"]
    result = wi.run_website_job(job_id)
    assert result["status"] == "done"
    assert scrape_calls == ["https://shop.test/products/blue-hat"]
    assert downloaded == [["https://cdn.shop.test/blue.jpg"]]

    job = li.get_link_job(job_id)
    res = job["rows"][0]["result"]
    # Discovered name/price/image win; only the missing description is enriched.
    assert res["name_en"] == "Blue Hat"
    assert res["name_ar"] == "اسم المنتج"
    assert res["desc_en"] == "Soft blue hat"
    assert res["desc_ar"] == "قبعة زرقاء ناعمة"
    assert res["price"] == 10.0
    assert res["page_price"] == 10.0
    assert res["currency"] == "USD"
    assert res["brand"] == "Acme"
    assert res["extraction_source"] == "discovered+jsonld/next/meta"
    assert res["downloaded_images"][0]["url"] == "https://cdn.shop.test/blue.jpg"
    assert job["summary"]["failed_items_total"] == 0


def test_website_fallback_scrapes_page_and_fills_gaps_from_discovery(tmp_db, tmp_path, monkeypatch):
    from app import free_translate
    from app import link_import as li

    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)

    scraped_urls = []

    def fake_scrape(url):
        scraped_urls.append(url)
        if "red-shirt" in url:
            return {
                "url_type": "product_page",
                "domain": "shop.test",
                "product_id": "red-shirt",
                "error": "fetch_failed:ReadTimeout",
            }
        return {
            "url_type": "product_page",
            "domain": "shop.test",
            "product_id": "blue-hat",
            "scraped_name": "Page Blue Hat",
            "scraped_price": 18.0,
            "currency": "USD",
            "scraped_images": [],
            "extraction_source": "html",
        }

    downloaded = []

    def fake_download(urls, img_dir, sku):
        downloaded.append((sku, list(urls)))
        img_dir.mkdir(parents=True, exist_ok=True)
        out = []
        for i, u in enumerate(urls):
            p = img_dir / f"{sku}_{i + 1}.jpg"
            p.write_bytes(b"\xff\xd8\xff\xd9")
            out.append({"url": u, "path": str(p), "name": p.name})
        return out

    desc_calls = []

    def fake_translate_long(text, src, dst):
        desc_calls.append((text, src, dst))
        return "English desc" if dst == "en" else "وصف عربي"

    monkeypatch.setattr(li, "scrape_product_page", fake_scrape)
    monkeypatch.setattr(li, "download_images", fake_download)
    monkeypatch.setattr(li, "_translate_name", lambda name: {"name_en": "English Name", "name_ar": "اسم المنتج"})
    monkeypatch.setattr(free_translate, "translate_long_text", fake_translate_long)
    monkeypatch.setattr(li, "_ai_extract_batch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI called")))
    monkeypatch.setattr(li, "_ai_extract_or_translate", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI called")))

    created = wi.create_website_job(
        "https://shop.test/",
        products=[
            {
                "url": "https://shop.test/products/red-shirt",
                "name": "Discovered Red Shirt",
                "description": "Discovery red description",
                "price": 15.0,
                "currency": "USD",
                "image": "https://cdn.shop.test/red.jpg",
            },
            {
                "url": "https://shop.test/products/blue-hat",
                "name": "Discovered Blue Hat",
                "description": "Discovery blue description",
                "price": 12.0,
                "currency": "USD",
                "image": "https://cdn.shop.test/blue.jpg",
            },
        ],
        platform="shopify",
        use_ai=False,
    )
    assert created["website_mode"] == "fallback"
    job_id = created["job_id"]
    result = wi.run_website_job(job_id)
    assert result["status"] == "done"
    assert result["ok"] == 2
    assert result["errors"] == 0
    assert sorted(scraped_urls) == [
        "https://shop.test/products/blue-hat",
        "https://shop.test/products/red-shirt",
    ]
    assert sorted(downloaded) == [
        ("BLUE-HAT", ["https://cdn.shop.test/blue.jpg"]),
        ("RED-SHIRT", ["https://cdn.shop.test/red.jpg"]),
    ]

    job = li.get_link_job(job_id)
    # Only the failed page price remains open for retry; discovery supplied the rest.
    assert job["summary"]["failed_items_total"] == 1
    assert job["summary"]["failed_prices"] == 1
    assert job["summary"]["failed_translations"] == 0
    assert job["summary"]["failed_images"] == 0
    by_url = {r["result"]["source_url"]: r["result"] for r in job["rows"]}

    red = by_url["https://shop.test/products/red-shirt"]
    assert red["name_en"] == "Discovered Red Shirt"
    assert red["desc_en"] == "Discovery red description"
    assert red["desc_ar"] == "وصف عربي"
    assert red["price"] == 15.0
    assert red["page_price"] is None
    assert red["extraction_source"] == "discovered_fallback"
    assert red["downloaded_images"][0]["url"] == "https://cdn.shop.test/red.jpg"
    assert "scrape_warning:fetch_failed:ReadTimeout" in (red.get("notes") or "")

    blue = by_url["https://shop.test/products/blue-hat"]
    # Page values win where the page has them; discovery fills desc/image/name gaps.
    assert blue["name_en"] == "Page Blue Hat"
    assert blue["desc_en"] == "Discovery blue description"
    assert blue["desc_ar"] == "وصف عربي"
    assert blue["price"] == 18.0
    assert blue["page_price"] == 18.0
    assert blue["source_price"] == 12.0
    assert blue["extraction_source"] == "html+discovered_fallback"
    assert blue["downloaded_images"][0]["url"] == "https://cdn.shop.test/blue.jpg"


def test_export_discovered_products_excel_and_endpoint(tmp_db, monkeypatch):
    import asyncio
    from io import BytesIO

    import app.main as main

    products = [
        {
            "url": "https://site.test/product/red-shoe/",
            "name": "Red Shoe",
            "price": 25.0,
            "currency": "usd",
            "image": "https://site.test/img/red.jpg",
            "description": "Comfy",
        },
        "https://site.test/product/blue-hat/",
        {"url": "not a url", "name": "skip"},
        {"url": "https://site.test/product/red-shoe/", "name": "Red Shoe dup"},
    ]
    data = wi.export_discovered_products(products)
    wb = load_workbook(BytesIO(data), read_only=True)
    try:
        ws = wb["Products"]
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()
    assert rows[0] == (
        "SKU", "Product URL", "Name", "Price", "Sale Price", "Currency",
        "Quantity", "Stock Status", "Image", "Description",
    )
    assert len(rows) == 4  # header + 3 valid items (invalid URL skipped)
    assert rows[1][1] == "https://site.test/product/red-shoe"
    assert rows[1][2] == "Red Shoe"
    assert rows[1][3] == 25.0
    assert rows[1][5] == "USD"
    assert rows[1][8] == "https://site.test/img/red.jpg"
    assert rows[1][9] == "Comfy"
    assert rows[1][0]
    assert rows[2][1] == "https://site.test/product/blue-hat"
    assert rows[3][0] == f"{rows[1][0]}-2"

    for bad_body in ({}, {"products": []}, {"products": "nope"}):
        with pytest.raises(HTTPException) as e:
            main.website_import_export_api(bad_body)
        assert e.value.status_code == 400

    resp = main.website_import_export_api({"url": "https://site.test/", "products": products[:2]})
    assert resp.media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert "discovered_products.xlsx" in resp.headers["content-disposition"]

    async def _collect():
        chunks = []
        async for chunk in resp.body_iterator:
            chunks.append(chunk)
        return b"".join(chunks)

    raw = asyncio.run(_collect())
    wb2 = load_workbook(BytesIO(raw), read_only=True)
    try:
        ws2 = wb2["Products"]
        rows2 = list(ws2.iter_rows(values_only=True))
    finally:
        wb2.close()
    assert rows2[0][0] == "SKU" and len(rows2) == 3


def test_export_discovered_products_lyvo_template_and_endpoint(tmp_db, monkeypatch):
    import asyncio
    from io import BytesIO

    import app.main as main
    from app import lyvo_template

    def collect(resp):
        async def _run():
            chunks = []
            async for chunk in resp.body_iterator:
                chunks.append(chunk)
            return b"".join(chunks)

        return asyncio.run(_run())

    products = [
        {
            "url": "https://site.test/product/red-shoe/",
            "name": "Red Shoe",
            "price": 25,
            "currency": "USD",
            "image": "https://site.test/img/red.jpg",
            "description": "Comfy",
        },
        "https://site.test/product/blue-hat/",
        {
            "url": "https://site.test/product/ar-item/",
            "name": "منتج عربي",
            "description": "وصف عربي",
            "price": "1,234.5",
        },
        {"url": "not a url", "name": "skip"},
    ]
    raw = wi.export_discovered_products(products, template="lyvo")
    wb = load_workbook(BytesIO(raw), read_only=True)
    try:
        ws = wb["Worksheet"]
        rows = list(ws.iter_rows(values_only=True))
    finally:
        wb.close()
    assert rows[0] == tuple(lyvo_template.LYVO_HEADERS)
    assert len(rows) == 4  # header + 3 valid products (invalid URL skipped)
    idx = {h: i for i, h in enumerate(rows[0])}
    first = rows[1]
    assert not first[idx["productid"]]
    assert first[idx["sku"]] == "RED-SHOE"
    assert first[idx["name_en"]] == "Red Shoe"
    assert not first[idx["name_ar"]]
    assert first[idx["description_en"]] == "Comfy"
    assert first[idx["item_type"]] == "product"
    assert first[idx["productavail"]] == "Active"
    assert first[idx["quantity"]] == "10"
    assert first[idx["price"]] == "25.00"
    assert first[idx["sale_price"]] == "0.00"
    assert first[idx["has_sale"]] == "0"
    assert first[idx["quantavailtype"]] == "limit"
    assert first[idx["lastquantityadded"]] == "10"
    assert first[idx["MainImageLink"]] == "https://site.test/img/red.jpg"
    assert first[idx["productsitelink"]] == "https://site.test/product/red-shoe"
    second = rows[2]
    assert second[idx["sku"]] == "BLUE-HAT"
    assert not second[idx["name_en"]]
    assert not second[idx["price"]]
    assert second[idx["productsitelink"]] == "https://site.test/product/blue-hat"
    third = rows[3]
    assert third[idx["name_ar"]] == "منتج عربي"
    assert third[idx["description_ar"]] == "وصف عربي"
    assert third[idx["price"]] == "1234.50"
    assert not second[idx["productid"]]
    assert not third[idx["productid"]]

    resp = main.website_import_export_api({
        "url": "https://site.test/",
        "template": "lyvo",
        "products": products[:2],
    })
    assert resp.media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert "discovered_products_lyvo.xlsx" in resp.headers["content-disposition"]
    wb2 = load_workbook(BytesIO(collect(resp)), read_only=True)
    try:
        rows2 = list(wb2["Worksheet"].iter_rows(values_only=True))
    finally:
        wb2.close()
    assert rows2[0] == tuple(lyvo_template.LYVO_HEADERS)
    assert len(rows2) == 3

    # The standard export remains unchanged.
    plain = main.website_import_export_api({"url": "https://site.test/", "products": products[:1]})
    assert "discovered_products.xlsx" in plain.headers["content-disposition"]


def test_link_job_export_lyvo_template_endpoint(tmp_db, monkeypatch):
    import asyncio
    from io import BytesIO

    import app.main as main
    from app import lyvo_template

    job = {
        "rows": [
            {
                "row_index": 1,
                "sku": "SKU-1",
                "source_url": "https://shop.test/p/1",
                "status": "ok",
                "result": {
                    "sku": "SKU-1",
                    "name_en": "Name EN",
                    "name_ar": "اسم",
                    "desc_en": "Desc EN",
                    "desc_ar": "وصف",
                    "marketing_desc_en": "Marketing EN",
                    "marketing_desc_ar": "تسويق",
                    "price": 95.0,
                    "page_price": 95.0,
                    "source_price": 953.0,
                    "scraped_images": ["https://cdn.test/a.jpg"],
                    "downloaded_images": [{"url": "https://cdn.test/a.jpg"}],
                },
            },
            {
                "row_index": 2,
                "sku": "SKU-2",
                "source_url": "https://shop.test/p/2",
                "status": "ok",
                "result": {
                    "sku": "SKU-2",
                    "name_en": "Only EN",
                    "price": None,
                    "page_price": None,
                    "source_price": 12.5,
                    "scraped_images": [],
                    "downloaded_images": [{"url": "https://cdn.test/b.jpg"}],
                },
            },
            {"row_index": 3, "sku": "", "source_url": "", "status": "error", "result": {}},
        ]
    }
    monkeypatch.setattr(main, "get_link_job", lambda jid: job if int(jid) == 77 else None)
    resp = main.export_link_job(77, template="lyvo")
    assert resp.media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert "link_import_77_lyvo.xlsx" in resp.headers["content-disposition"]

    async def _collect():
        chunks = []
        async for chunk in resp.body_iterator:
            chunks.append(chunk)
        return b"".join(chunks)

    wb = load_workbook(BytesIO(asyncio.run(_collect())), read_only=True)
    try:
        rows = list(wb["Worksheet"].iter_rows(values_only=True))
    finally:
        wb.close()
    assert rows[0] == tuple(lyvo_template.LYVO_HEADERS)
    assert len(rows) == 3  # header + 2 non-empty rows
    idx = {h: i for i, h in enumerate(rows[0])}
    first, second = rows[1], rows[2]
    assert first[idx["sku"]] == "SKU-1"
    assert first[idx["name_en"]] == "Name EN"
    assert first[idx["name_ar"]] == "اسم"
    assert first[idx["description_en"]] == "Desc EN"
    assert first[idx["description_ar"]] == "وصف"
    assert first[idx["short_description_en"]] == "Marketing EN"
    assert first[idx["short_description_ar"]] == "تسويق"
    assert first[idx["price"]] == "95.00"
    assert first[idx["MainImageLink"]] == "https://cdn.test/a.jpg"
    assert first[idx["productsitelink"]] == "https://shop.test/p/1"
    assert not first[idx["productid"]]
    assert second[idx["sku"]] == "SKU-2"
    assert second[idx["price"]] == "12.50"
    assert not second[idx["description_en"]]
    assert second[idx["MainImageLink"]] == "https://cdn.test/b.jpg"
    assert not second[idx["productid"]]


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
    captured = {}

    def fake_create(*a, **k):
        captured.clear()
        captured.update(k)
        return dict(created)

    monkeypatch.setattr(main, "create_website_import_job", fake_create)
    resp = main.create_website_import_job_api(
        bg,
        {"url": "https://x.test/", "limit": 0, "use_ai": False, "website_mode": "discovered"},
    )
    assert resp["job_id"] == created["job_id"]
    assert resp["status"] == "queued"
    assert captured["discovered_only"] is True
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


def test_discovery_collects_all_images_for_shopify_woo_and_generic(monkeypatch):
    def fake_shopify(url, timeout=None):
        return {
            "products": [{
                "handle": "combo",
                "title": "Combo",
                "body_html": "<p>Combo desc</p>",
                "variants": [{
                    "price": "20",
                    "sku": "COMBO-1",
                    "featured_image": {"src": "https://cdn.shop.test/combo-extra.jpg"},
                }],
                "images": [
                    {"src": "https://cdn.shop.test/combo-a.jpg"},
                    {"src": "https://cdn.shop.test/placeholder.svg"},
                    {"src": "https://cdn.shop.test/combo-b.jpg"},
                    {"src": "https://cdn.shop.test/combo-a.jpg"},
                ],
            }]
        }

    monkeypatch.setattr(wi, "_http_json", fake_shopify)
    items, _sources = wi._discover_shopify("https://shop.test/", "https://shop.test", 10, [])
    assert len(items) == 1
    assert items[0]["image"] == "https://cdn.shop.test/combo-a.jpg"
    assert items[0]["images"] == [
        "https://cdn.shop.test/combo-a.jpg",
        "https://cdn.shop.test/combo-b.jpg",
        "https://cdn.shop.test/combo-extra.jpg",
    ]

    def fake_woo(url, timeout=None):
        return [{
            "id": 5,
            "name": "Woo Multi",
            "permalink": "https://woo.test/product/woo-multi/",
            "sku": "WOO-5",
            "prices": {"price": "1250", "currency_code": "USD", "currency_minor_unit": 2},
            "images": [
                {"src": "https://woo.test/img/1.jpg"},
                {"src": "https://woo.test/img/no-image.png"},
                {"src": "https://woo.test/img/2.jpg"},
                {"src": "https://woo.test/img/3.jpg"},
            ],
            "description": "<p>Woo desc</p>",
        }]

    monkeypatch.setattr(wi, "_http_json", fake_woo)
    items, _sources = wi._discover_woocommerce("https://woo.test", 10, [])
    assert len(items) == 1
    assert items[0]["image"] == "https://woo.test/img/1.jpg"
    assert items[0]["images"] == [
        "https://woo.test/img/1.jpg",
        "https://woo.test/img/2.jpg",
        "https://woo.test/img/3.jpg",
    ]

    html = (
        '<html><body><a href="/products/multi">'
        '<img data-src="/img/a.jpg" src="/img/placeholder.svg">'
        '<img src="/img/b.jpg">'
        'Multi Product</a></body></html>'
    )
    links = wi._extract_page_links(html, "https://plain.test/")
    by_url = {u: (name, img) for u, name, img in links}
    assert by_url["https://plain.test/products/multi"][1] == (
        "https://plain.test/img/a.jpg\nhttps://plain.test/img/b.jpg"
    )


def test_website_job_excel_keeps_all_images_and_read_link_rows_parses_them(
    tmp_db, tmp_path, monkeypatch
):
    from app import link_import as li

    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(li, "LINK_UPLOADS_DIR", tmp_path / "uploads")

    created = wi.create_website_job(
        "https://shop.test/",
        products=[{
            "url": "https://shop.test/products/multi",
            "name": "Multi",
            "price": 15,
            "currency": "USD",
            "images": [
                "https://cdn.shop.test/a.jpg",
                "https://cdn.shop.test/placeholder.svg",
                "https://cdn.shop.test/b.jpg",
            ],
        }],
        platform="shopify",
    )
    job = li.get_link_job(created["job_id"])
    xlsx = Path(job["input_path"])
    wb = load_workbook(xlsx, read_only=True)
    try:
        rows = list(wb.active.iter_rows(values_only=True))
    finally:
        wb.close()
    assert rows[1][8] == "https://cdn.shop.test/a.jpg\nhttps://cdn.shop.test/b.jpg"

    parsed = li.read_link_rows(xlsx)
    item = parsed["items"][0]
    assert item["image_url"] == "https://cdn.shop.test/a.jpg"
    assert item["image_urls"] == [
        "https://cdn.shop.test/a.jpg",
        "https://cdn.shop.test/b.jpg",
    ]


def test_website_direct_mode_downloads_all_discovered_images(tmp_db, tmp_path, monkeypatch):
    from app import free_translate
    from app import link_import as li

    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)

    monkeypatch.setattr(
        li,
        "scrape_product_page",
        lambda url: (_ for _ in ()).throw(AssertionError(f"unexpected scrape: {url}")),
    )
    downloaded: list[tuple[str, list[str]]] = []

    def fake_download(urls, img_dir, sku):
        downloaded.append((sku, list(urls)))
        img_dir.mkdir(parents=True, exist_ok=True)
        out = []
        for i, u in enumerate(urls):
            p = img_dir / (f"{sku}.jpg" if i == 0 else f"{sku}_{i}.jpg")
            p.write_bytes(b"\xff\xd8\xff\xd9")
            out.append({"url": u, "path": str(p), "name": p.name})
        return out

    monkeypatch.setattr(li, "download_images", fake_download)
    monkeypatch.setattr(li, "_translate_name", lambda name: {"name_en": "Multi", "name_ar": "متعدد"})
    monkeypatch.setattr(
        free_translate,
        "translate_long_text",
        lambda text, src, dst: "وصف" if dst == "ar" else "English desc",
    )
    monkeypatch.setattr(li, "_ai_extract_batch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI")))
    monkeypatch.setattr(li, "_ai_extract_or_translate", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI")))

    urls = [
        "https://cdn.shop.test/a.jpg",
        "https://cdn.shop.test/b.jpg",
        "https://cdn.shop.test/c.jpg",
    ]
    created = wi.create_website_job(
        "https://shop.test/",
        products=[{
            "url": "https://shop.test/products/multi",
            "name": "Multi",
            "description": "Multi description",
            "price": 20.0,
            "currency": "USD",
            "images": urls,
        }],
        platform="shopify",
        discovered_only=True,
        use_ai=False,
    )
    result = wi.run_website_job(created["job_id"])
    assert result["status"] == "done"
    assert result["ok"] == 1
    assert downloaded == [("MULTI", urls)]
    job = li.get_link_job(created["job_id"])
    res = job["rows"][0]["result"]
    assert res["scraped_images"] == urls
    assert [it["url"] for it in res["downloaded_images"]] == urls
    assert [it["name"] for it in res["downloaded_images"]] == [
        "MULTI.jpg",
        "MULTI_1.jpg",
        "MULTI_2.jpg",
    ]


def test_website_fallback_merges_page_and_all_discovered_images(tmp_db, tmp_path, monkeypatch):
    from app import free_translate
    from app import link_import as li

    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)

    def fake_scrape(url):
        return {
            "url_type": "product_page",
            "domain": "shop.test",
            "product_id": "multi",
            "scraped_name": "Page Multi",
            "scraped_description": "Page desc",
            "scraped_price": 99.0,
            "currency": "USD",
            "scraped_images": ["https://page.test/main.jpg"],
            "extraction_source": "jsonld",
        }

    downloaded: list[list[str]] = []

    def fake_download(urls, img_dir, sku):
        downloaded.append(list(urls))
        img_dir.mkdir(parents=True, exist_ok=True)
        out = []
        for i, u in enumerate(urls):
            p = img_dir / (f"{sku}.jpg" if i == 0 else f"{sku}_{i}.jpg")
            p.write_bytes(b"\xff\xd8\xff\xd9")
            out.append({"url": u, "path": str(p), "name": p.name})
        return out

    monkeypatch.setattr(li, "scrape_product_page", fake_scrape)
    monkeypatch.setattr(li, "download_images", fake_download)
    monkeypatch.setattr(li, "_translate_name", lambda name: {"name_en": "Page Multi", "name_ar": "متعدد"})
    monkeypatch.setattr(
        free_translate,
        "translate_long_text",
        lambda text, src, dst: "وصف" if dst == "ar" else "English desc",
    )
    monkeypatch.setattr(li, "_ai_extract_batch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI")))
    monkeypatch.setattr(li, "_ai_extract_or_translate", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI")))

    disc = ["https://cdn.shop.test/a.jpg", "https://cdn.shop.test/b.jpg"]
    created = wi.create_website_job(
        "https://shop.test/",
        products=[{
            "url": "https://shop.test/products/multi",
            "name": "Multi",
            "description": "Multi description",
            "price": 20.0,
            "currency": "USD",
            "images": disc,
        }],
        platform="shopify",
        use_ai=False,
    )
    result = wi.run_website_job(created["job_id"])
    assert result["status"] == "done"
    expected = ["https://page.test/main.jpg"] + disc
    assert downloaded == [expected]
    job = li.get_link_job(created["job_id"])
    res = job["rows"][0]["result"]
    assert res["scraped_images"] == expected
    assert [it["url"] for it in res["downloaded_images"]] == expected


def test_load_json_text_accepts_pre_wrapper_and_code_fence():
    from app import link_import as li
    from html import escape

    payload = '{"products":[{"handle":"a","title":"A"}]}'
    wrapped = "<html><body><pre>" + escape(payload) + "</pre></body></html>"
    assert li._load_json_text(wrapped)["products"][0]["handle"] == "a"
    assert li._load_json_text("```json\n" + payload + "\n```")["products"][0]["title"] == "A"
    assert li._load_json_text("not json") is None


def test_discover_shopify_falls_back_to_browser_when_products_json_rate_limited(monkeypatch):
    from html import escape
    import json

    from app import link_import as li

    homepage = '<html><head><script>Shopify.currency = {"active":"EGP"};</script></head></html>'
    products = {
        "products": [
            {
                "handle": "white-scrub",
                "title": "White Scrub",
                "body_html": "<p>Comfortable <b>white</b> scrub.</p>",
                "variants": [
                    {"price": "900.00", "sku": "W-2", "available": False},
                    {"price": "700.00", "sku": "W-1", "available": True},
                ],
                "images": [
                    {"src": "https://cdn.shop.test/white-a.jpg"},
                    {"src": "https://cdn.shop.test/white-b.jpg"},
                ],
            },
            {
                "handle": "blue-shirt",
                "title": "Blue Shirt",
                "body_html": "<p>Under shirt</p>",
                "variants": [{"price": "500.00", "sku": "B-1", "available": True}],
                "images": [{"src": "https://cdn.shop.test/blue.jpg"}],
            },
        ]
    }
    wrapped = "<html><body><pre>" + escape(json.dumps(products)) + "</pre></body></html>"
    direct_calls = {"n": 0}
    browser_calls: list[str] = []
    reader_calls: list[str] = []

    def fake_json(url, timeout=None):
        direct_calls["n"] += 1
        raise _http_status_error(429, url)

    def fake_playwright_text(url, timeout_ms=None):
        browser_calls.append(url)
        return wrapped, {"error": None, "status": 200}

    monkeypatch.setattr(wi, "_http_text", lambda url, timeout=None: homepage)
    monkeypatch.setattr(wi, "_http_json", fake_json)
    monkeypatch.setattr(wi.time, "sleep", lambda s: None)
    monkeypatch.setattr(li, "_reader_proxy_json", lambda url, timeout=None: (reader_calls.append(url), None)[1])
    monkeypatch.setattr(li, "_playwright_fetch_text", fake_playwright_text)

    res = wi.discover_products("https://apex.test/", limit=0, max_products=10)
    assert res["platform"] == "shopify"
    assert res["currency"] == "EGP"
    assert res["sources"] == ["shopify_products_json"]
    assert res["total"] == 2
    assert direct_calls["n"] == 2  # initial 429 + one retry, then browser fallback
    assert any("products.json?limit=250&page=1" in u for u in browser_calls)
    assert any("products.json?limit=250&page=1" in u for u in reader_calls)

    first = res["products"][0]
    assert first["url"] == "https://apex.test/products/white-scrub"
    assert first["name"] == "White Scrub"
    assert first["description"] == "Comfortable white scrub."
    assert first["price"] == 700.0
    assert first["currency"] == "EGP"
    assert first["image"] == "https://cdn.shop.test/white-a.jpg"
    assert first["images"] == [
        "https://cdn.shop.test/white-a.jpg",
        "https://cdn.shop.test/white-b.jpg",
    ]


def test_discover_sitemap_reads_image_title_and_loc(monkeypatch):
    xml = (
        '<?xml version="1.0"?>'
        '<urlset xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">'
        "<url>"
        "<loc>https://site.test/products/white-scrub</loc>"
        "<image:image>"
        "<image:loc>https://cdn.site.test/white-a.jpg</image:loc>"
        "<image:title>White Scrub</image:title>"
        "</image:image>"
        "<image:image>"
        "<image:loc>https://cdn.site.test/white-b.jpg</image:loc>"
        "<image:title>White Scrub</image:title>"
        "</image:image>"
        "</url>"
        "</urlset>"
    )

    def fake_text(url, timeout=None):
        if url.endswith("/sitemap_products_1.xml"):
            return xml
        return ""

    monkeypatch.setattr(wi, "_http_text", fake_text)
    products, sources = wi._discover_sitemap("https://site.test/", "https://site.test", 50, [])
    assert sources == ["sitemap"]
    assert len(products) == 1
    p = products[0]
    assert p["url"] == "https://site.test/products/white-scrub"
    assert p["name"] == "White Scrub"
    assert p["image"] == "https://cdn.site.test/white-a.jpg"
    assert p["images"] == [
        "https://cdn.site.test/white-a.jpg",
        "https://cdn.site.test/white-b.jpg",
    ]


def test_website_fallback_uses_discovery_when_host_blocked_and_metadata_complete(
    tmp_db, tmp_path, monkeypatch
):
    from app import free_translate
    from app import link_import as li

    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(li, "_host_is_blocked", lambda host: True)

    def fail_scrape(url):
        raise AssertionError(f"blocked host with complete discovery should not scrape: {url}")

    def fake_download(urls, img_dir, sku):
        img_dir.mkdir(parents=True, exist_ok=True)
        out = []
        for i, u in enumerate(urls):
            p = img_dir / (f"{sku}.jpg" if i == 0 else f"{sku}_{i}.jpg")
            p.write_bytes(b"\xff\xd8\xff\xd9")
            out.append({"url": u, "path": str(p), "name": p.name})
        return out

    monkeypatch.setattr(li, "scrape_product_page", fail_scrape)
    monkeypatch.setattr(li, "download_images", fake_download)
    monkeypatch.setattr(li, "_translate_name", lambda name: {"name_en": "White Scrub", "name_ar": "سكراب أبيض"})
    monkeypatch.setattr(
        free_translate,
        "translate_long_text",
        lambda text, src, dst: "وصف" if dst == "ar" else "English description",
    )
    monkeypatch.setattr(li, "_ai_extract_batch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI")))
    monkeypatch.setattr(li, "_ai_extract_or_translate", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI")))

    created = wi.create_website_job(
        "https://blocked.test/",
        products=[{
            "url": "https://blocked.test/products/white-scrub",
            "name": "White Scrub",
            "description": "Comfortable scrub.",
            "price": 40.0,
            "currency": "EGP",
            "image": "https://cdn.blocked.test/white.jpg",
        }],
        platform="shopify",
        use_ai=False,
    )
    result = wi.run_website_job(created["job_id"])
    assert result["status"] == "done"
    assert result["ok"] == 1
    assert result["errors"] == 0
    job = li.get_link_job(created["job_id"])
    res = job["rows"][0]["result"]
    assert res["name_en"] == "White Scrub"
    assert res["name_ar"] == "سكراب أبيض"
    assert res["desc_en"] == "Comfortable scrub."
    assert res["desc_ar"] == "وصف"
    assert res["price"] == 40.0
    assert res["page_price"] == 40.0
    assert res["currency"] == "EGP"
    assert res["extraction_source"] == "discovered_fallback"
    assert res["downloaded_images"][0]["url"] == "https://cdn.blocked.test/white.jpg"


def test_website_fallback_complete_discovery_skips_slow_page_fallbacks(
    tmp_db, tmp_path, monkeypatch
):
    from app import free_translate
    from app import link_import as li

    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(li, "_host_state", {})

    monkeypatch.setattr(li, "_fetch", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("blocked")))
    monkeypatch.setattr(
        li,
        "_reader_proxy_page",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("reader proxy should not run")),
    )
    monkeypatch.setattr(
        li,
        "_playwright_fetch_html",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("playwright should not run")),
    )
    monkeypatch.setattr(
        li,
        "_fetch_shopify_product_fields",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("shopify fallback should not run")),
    )

    def fake_download(urls, img_dir, sku):
        img_dir.mkdir(parents=True, exist_ok=True)
        out = []
        for i, u in enumerate(urls):
            p = img_dir / (f"{sku}.jpg" if i == 0 else f"{sku}_{i}.jpg")
            p.write_bytes(b"\xff\xd8\xff\xd9")
            out.append({"url": u, "path": str(p), "name": p.name})
        return out

    monkeypatch.setattr(li, "download_images", fake_download)
    monkeypatch.setattr(li, "_translate_name", lambda name: {"name_en": "Red Scrub", "name_ar": "سكراب أحمر"})
    monkeypatch.setattr(
        free_translate,
        "translate_long_text",
        lambda text, src, dst: "وصف" if dst == "ar" else "English description",
    )
    monkeypatch.setattr(li, "_ai_extract_batch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI")))
    monkeypatch.setattr(li, "_ai_extract_or_translate", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI")))

    created = wi.create_website_job(
        "https://blocked.test/",
        products=[{
            "url": "https://blocked.test/products/red-scrub",
            "name": "Red Scrub",
            "description": "Full discovery description.",
            "price": 55.0,
            "currency": "EGP",
            "image": "https://cdn.blocked.test/red.jpg",
        }],
        platform="shopify",
        use_ai=False,
    )
    result = wi.run_website_job(created["job_id"])
    assert result["status"] == "done"
    assert result["ok"] == 1
    job = li.get_link_job(created["job_id"])
    res = job["rows"][0]["result"]
    assert res["name_en"] == "Red Scrub"
    assert res["desc_en"] == "Full discovery description."
    assert res["desc_ar"] == "وصف"
    assert res["price"] == 55.0
    assert res["page_price"] == 55.0
    assert res["currency"] == "EGP"
    assert res["extraction_source"] == "discovered_fallback"
    assert res["downloaded_images"][0]["url"] == "https://cdn.blocked.test/red.jpg"
    assert job["summary"]["failed_items_total"] == 0

def test_discover_shopify_and_woo_expose_sale_stock_and_quantity(monkeypatch):
    shop_products = {
        "products": [{
            "handle": "scrub-set",
            "title": "Scrub Set",
            "body_html": "<p>Comfy</p>",
            "variants": [
                {"price": "120.00", "compare_at_price": "150.00", "sku": "SS-1", "available": True,
                 "inventory_management": "shopify", "inventory_quantity": 6},
                {"price": "140.00", "compare_at_price": None, "sku": "SS-2", "available": True,
                 "inventory_management": None},
            ],
            "images": [{"src": "https://cdn.shop.test/ss.jpg"}],
        }]
    }
    woo_products = [{
        "name": "Woo Shirt",
        "permalink": "https://shop.test/product/woo-shirt/",
        "prices": {"price": "8000", "regular_price": "10000", "sale_price": "8000",
                   "currency_code": "EGP", "currency_minor_unit": 2},
        "stock_status": "instock",
        "stock_quantity": 3,
        "images": [{"src": "https://cdn.shop.test/woo.jpg"}],
    }]

    def fake_json(url, timeout=None):
        if "products.json" in url:
            return shop_products if "page=1" in url else {"products": []}
        if "wc/store" in url:
            return woo_products if "page=1" in url else []
        return []

    monkeypatch.setattr(wi, "_http_json", fake_json)
    shop, _ = wi._discover_shopify("https://shop.test/", "https://shop.test", 10, [])
    assert len(shop) == 1
    sp = shop[0]
    assert sp["price"] == 150.0 and sp["sale_price"] == 120.0
    assert sp["stock_status"] == "instock" and sp["quantity"] == 6
    assert sp["currency"] is None

    woo, _ = wi._discover_woocommerce("https://shop.test", 10, [])
    assert len(woo) == 1
    wp = woo[0]
    assert wp["price"] == 100.0 and wp["sale_price"] == 80.0
    assert wp["stock_status"] == "instock" and wp["quantity"] == 3
    assert wp["currency"] == "EGP"


def test_website_direct_mode_carries_sale_price_stock_and_quantity(tmp_db, tmp_path, monkeypatch):
    from app import free_translate
    from app import link_import as li
    import app.main as main

    jobs_dir = tmp_path / "jobs"
    monkeypatch.setattr(li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(wi.li, "LINK_JOBS_DIR", jobs_dir)
    monkeypatch.setattr(li, "scrape_product_page", lambda url: (_ for _ in ()).throw(AssertionError("no scrape")))

    def fake_download(urls, img_dir, sku):
        img_dir.mkdir(parents=True, exist_ok=True)
        p = img_dir / f"{sku}_1.jpg"
        p.write_bytes(b"\xff\xd8\xff\xd9")
        return [{"url": u, "path": str(p), "name": p.name} for u in urls]

    monkeypatch.setattr(li, "download_images", fake_download)
    monkeypatch.setattr(li, "_translate_name", lambda name: {"name_en": "English Name", "name_ar": "اسم المنتج"})
    monkeypatch.setattr(free_translate, "translate_long_text", lambda text, src, dst: "English desc" if dst == "en" else "وصف عربي")
    monkeypatch.setattr(li, "_ai_extract_batch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI called")))
    monkeypatch.setattr(li, "_ai_extract_or_translate", lambda *a, **k: (_ for _ in ()).throw(AssertionError("AI called")))

    created = wi.create_website_job(
        "https://shop.test/",
        products=[{
            "url": "https://shop.test/products/scrub-set",
            "name": "Scrub Set",
            "description": "Comfy scrub set",
            "price": 150.0,
            "sale_price": 120.0,
            "quantity": 6,
            "stock_status": "instock",
            "currency": "EGP",
            "image": "https://cdn.shop.test/ss.jpg",
        }],
        platform="shopify",
        discovered_only=True,
        use_ai=False,
    )
    result = wi.run_website_job(created["job_id"])
    assert result["status"] == "done" and result["ok"] == 1
    res = li.get_link_job(created["job_id"])["rows"][0]["result"]
    assert res["price"] == 150.0
    assert res["sale_price"] == 120.0
    assert res["page_price"] == 120.0
    assert res["quantity"] == 6
    assert res["stock_status"] == "instock"
    rows_api = main.get_link_job_rows(created["job_id"], 0, 10)
    assert rows_api["rows"][0]["sale_price"] == 120.0
    assert rows_api["rows"][0]["quantity"] == 6
    assert rows_api["rows"][0]["stock_status"] == "instock"

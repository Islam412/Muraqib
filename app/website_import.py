from __future__ import annotations

import json
import os
import re
import time
from html import unescape
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote, urlencode, urljoin, urlparse, urlunparse

import httpx
from bs4 import BeautifulSoup
from openpyxl import Workbook

from . import link_import as li
from .db import get_conn, init_db, link_job_create, link_job_update, q, utc_now
from .utils import normalize_sku, parse_price

# Website Import: discover product URLs on an arbitrary site (platform JSON APIs
# first, then sitemap, then a bounded HTML crawl) and feed them into the existing
# Link Import pipeline as a synthetic links Excel file. The original input is a
# URL only; every derived file lives inside the job directory.

_SKIP_EXTS = (
    ".jpg", ".jpeg", ".png", ".webp", ".gif", ".svg", ".ico", ".css", ".js",
    ".pdf", ".zip", ".rar", ".xml", ".json", ".txt", ".mp4", ".mp3", ".woff",
    ".woff2", ".ttf", ".eot",
)
_NON_PRODUCT_SEGMENTS = {
    "cart", "checkout", "account", "accounts", "login", "logout", "register",
    "signup", "search", "wishlist", "compare", "policies", "policy", "privacy",
    "terms", "refund", "returns", "shipping", "contact", "contact-us", "about",
    "about-us", "faq", "blog", "blogs", "news", "pages", "page", "wp-admin",
    "wp-login", "feed", "sitemap", "reviews", "tags", "authors",
}
_LISTING_SEGMENTS = {
    "collections", "collection", "category", "categories", "catalog",
    "shop", "store", "products", "product", "all", "all-products", "shop-all",
    "brands", "departments", "sale", "offers", "new", "new-arrivals",
    "best-sellers", "product-category", "product-categories",
}
_TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "yclid", "msclkid", "mc_cid", "mc_eid",
}


def _cfg_int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        v = int(float(os.environ.get(name, default)))
    except Exception:
        v = default
    return max(lo, min(hi, v))


def _timeout() -> float:
    return float(max(2.0, min(60.0, li._cfg_num("WEBSITE_HTTP_TIMEOUT", 12.0, 2.0))))


def _max_products() -> int:
    return _cfg_int("WEBSITE_MAX_PRODUCTS", 2000, 1, 10000)


def _max_listing_pages() -> int:
    return _cfg_int("WEBSITE_MAX_PAGES", 25, 1, 200)


def _max_sitemap_files() -> int:
    return _cfg_int("WEBSITE_MAX_SITEMAPS", 20, 1, 100)


def _http_text(url: str, timeout: float | None = None) -> str:
    resp = li._fetch(url, timeout=timeout or _timeout())
    return resp.text or ""


def _http_json(url: str, timeout: float | None = None) -> Any:
    resp = li._fetch(url, timeout=timeout or _timeout())
    return resp.json()


def _http_json_fallback(url: str, timeout: float | None = None) -> Any:
    """Fetch JSON when direct HTTP is blocked (429/403): reader proxy, then browser."""
    try:
        data = li._reader_proxy_json(url, timeout=timeout)
        if data is not None:
            return data
    except Exception:
        pass
    text, info = li._playwright_fetch_text(url)
    if not text:
        err = str((info or {}).get("error") or "browser_fetch_failed")
        raise RuntimeError(f"browser_fetch_failed:{err}")
    data = li._load_json_text(text)
    if data is None:
        raise ValueError("invalid_json")
    return data


# ---------------------------------------------------------------------------
# URL helpers
# ---------------------------------------------------------------------------

def normalize_site_url(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s:
        raise ValueError("url_required")
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", s):
        s = "https://" + s
    p = urlparse(s)
    if p.scheme.lower() not in ("http", "https") or not p.netloc:
        raise ValueError("invalid_url")
    host = p.hostname or ""
    if not host or ("." not in host and host != "localhost"):
        raise ValueError("invalid_url")
    path = p.path or "/"
    if path != "/":
        path = path.rstrip("/")
    return urlunparse((p.scheme.lower(), p.netloc.lower(), path, "", p.query, ""))


def _origin(url: str) -> str:
    p = urlparse(url)
    return f"{p.scheme}://{p.netloc}".lower()


def _host_key(url: str) -> str:
    host = (urlparse(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def _same_site(url: str, base_url: str) -> bool:
    try:
        return _host_key(url) == _host_key(base_url)
    except Exception:
        return False


def _clean_url(url: str) -> str:
    try:
        p = urlparse(str(url or "").strip())
    except Exception:
        return ""
    if p.scheme.lower() not in ("http", "https") or not p.netloc:
        return ""
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if k.lower() not in _TRACKING_PARAMS and not k.lower().startswith("utm_")]
    path = p.path or "/"
    if path != "/":
        path = path.rstrip("/")
    return urlunparse((p.scheme.lower(), p.netloc.lower(), path, "", urlencode(query), ""))


def _canon_page(url: str) -> str:
    """Canonical key for page crawling (keeps pagination query params)."""
    cleaned = _clean_url(url)
    return cleaned or str(url or "").strip().lower()


def _path_segments(url: str) -> list[str]:
    try:
        path = (urlparse(url).path or "").lower()
    except Exception:
        return []
    return [seg for seg in path.split("/") if seg]


def _has_skip_ext(url: str) -> bool:
    path = (urlparse(url).path or "").lower()
    return any(path.endswith(ext) for ext in _SKIP_EXTS)


def _looks_product_url(url: str) -> bool:
    p = urlparse(url)
    path = (p.path or "").lower().rstrip("/")
    if not path or path == "/" or _has_skip_ext(url):
        return False
    segs = [s for s in path.split("/") if s]
    if not segs:
        return False
    if any(s in _NON_PRODUCT_SEGMENTS for s in segs):
        return False
    # /products/<slug>, /collections/<x>/products/<slug>, /product/<slug>,
    # with optional locale prefix (/en/products/<slug>).
    marker_idx = [i for i, s in enumerate(segs) if s in ("product", "products")]
    if marker_idx and max(marker_idx) < len(segs) - 1:
        return True
    if any(s in ("item", "items", "dp", "p", "goods", "sku") for s in segs[:-1]):
        return True
    if p.query and re.search(r"(?:^|&)(?:product_id|product|item_id|sku|pid)=", p.query, re.I):
        return True
    if path.endswith((".html", ".htm")) and len(segs) >= 1:
        return True
    return False


def _looks_listing_url(url: str) -> bool:
    p = urlparse(url)
    path = (p.path or "").lower().rstrip("/")
    if path in ("", "/"):
        return True
    if _has_skip_ext(url):
        return False
    if _looks_product_url(url):
        return False
    segs = [s for s in path.split("/") if s]
    if not segs:
        return True
    if re.search(r"/(?:page|p)/\d+$", path):
        return True
    if p.query and re.search(r"(?:^|&)(?:page|paged|product-page|pg)=\d+", p.query, re.I):
        return True
    if segs[-1] in _LISTING_SEGMENTS:
        return True
    if any(s in ("collections", "collection", "category", "categories", "catalog", "product-category") for s in segs):
        return True
    if any(s in ("shop", "store") for s in segs) and len(segs) <= 2:
        return True
    return False


def _derive_sku(url: str, index: int, explicit_sku: str | None = None) -> str:
    if explicit_sku:
        raw = str(explicit_sku).strip()
    else:
        segs = _path_segments(url)
        raw = ""
        for s in reversed(segs):
            if s not in _LISTING_SEGMENTS and s not in _NON_PRODUCT_SEGMENTS:
                raw = unquote(s)
                break
        if raw.lower().endswith((".html", ".htm")):
            raw = raw.rsplit(".", 1)[0]
    raw = re.sub(r"[^A-Za-z0-9._-]+", "-", raw).strip("-._")
    raw = normalize_sku(raw[:60]) or ""
    return raw or f"WEB_{index:04d}"


def _unique_sku(base: str, used: set[str]) -> str:
    cand = base
    n = 2
    while cand in used:
        cand = f"{base}-{n}"[:64]
        n += 1
    used.add(cand)
    return cand


# ---------------------------------------------------------------------------
# HTML / feed helpers
# ---------------------------------------------------------------------------

def _detect_platform_from_html(html: str) -> str | None:
    h = (html or "")[:300000].lower()
    if not h:
        return None
    if "cdn.shopify.com" in h or "shopify.theme" in h or ".myshopify.com" in h:
        return "shopify"
    if "woocommerce" in h or "/wp-content/plugins/woocommerce" in h:
        return "woocommerce"
    if "bigcommerce" in h:
        return "bigcommerce"
    if "salla.sa" in h or "salla.store" in h:
        return "salla"
    if "zid.store" in h:
        return "zid"
    if "wp-content" in h and "wordpress" in h:
        return "wordpress"
    return None


def _detect_currency_from_html(html: str) -> str | None:
    if not html:
        return None
    patterns = (
        r'Shopify\.currency\s*=\s*\{[^}]*"active"\s*:\s*"([A-Za-z]{3})"',
        r'property=["\'](?:og:price:currency|product:price:currency)["\'][^>]*content=["\']([A-Za-z]{3})["\']',
        r'content=["\']([A-Za-z]{3})["\'][^>]*property=["\'](?:og:price:currency|product:price:currency)["\']',
        r'"currency(?:_code|Code)?"\s*:\s*"([A-Za-z]{3})"',
    )
    for pat in patterns:
        m = re.search(pat, html, re.I | re.S)
        if m:
            return m.group(1).upper()
    return None


def _extract_page_links(html: str, page_url: str) -> list[tuple[str, str, str | None]]:
    out: list[tuple[str, str, str | None]] = []
    if not html:
        return out
    soup = None
    try:
        soup = BeautifulSoup(html, "html.parser")
    except Exception:
        soup = None
    if soup is not None:
        for a in soup.find_all("a", href=True):
            raw = (a.get("href") or "").strip()
            if not raw or raw.startswith(("#", "javascript:", "mailto:", "tel:", "data:")):
                continue
            try:
                absu = urljoin(page_url, raw)
            except Exception:
                continue
            p = urlparse(absu)
            if p.scheme.lower() not in ("http", "https") or not p.netloc:
                continue
            text = re.sub(r"\s+", " ", a.get_text(" ", strip=True) or "")[:200]
            img_urls: list[str] = []
            for img in a.find_all("img"):
                for attr in ("src", "data-src", "data-lazy-src", "data-original", "srcset"):
                    val = img.get(attr)
                    if not val:
                        continue
                    if attr == "srcset":
                        val = str(val).split(",")[0].strip().split(" ")[0]
                    try:
                        resolved = urljoin(page_url, str(val).strip())
                    except Exception:
                        resolved = ""
                    if resolved and resolved not in img_urls and not li._is_placeholder_image_url(resolved):
                        img_urls.append(resolved)
                        break
                    # Placeholder/lazy src: keep checking data-src etc.
            out.append((absu, text, "\n".join(img_urls) if img_urls else None))
    # JSON-LD Product / ItemList URLs are often not visible in anchors.
    try:
        blocks = li._extract_jsonld(html)
    except Exception:
        blocks = []
    stack: list[Any] = list(blocks)
    seen = 0
    while stack and seen < 5000:
        cur = stack.pop()
        seen += 1
        if isinstance(cur, dict):
            types = cur.get("@type")
            types = types if isinstance(types, list) else [types]
            low_types = {str(x).lower() for x in types if x}
            if low_types & {"product", "listitem", "itemlist"}:
                u = cur.get("url") or cur.get("item") or (cur.get("@id") if "product" in low_types else None)
                if isinstance(u, dict):
                    u = u.get("url") or u.get("@id")
                if isinstance(u, str) and u.startswith("http"):
                    name = cur.get("name")
                    out.append((u, str(name or "")[:200], None))
            for v in cur.values():
                if isinstance(v, (dict, list)):
                    stack.append(v)
        elif isinstance(cur, list):
            stack.extend([x for x in cur if isinstance(x, (dict, list))])
    return out


def _xml_locs(xml_text: str) -> tuple[list[str], bool]:
    """Return (locs, is_sitemap_index) from a sitemap XML document."""
    if not xml_text:
        return [], False
    low = xml_text.lower()
    is_index = "<sitemapindex" in low
    locs: list[str] = []
    try:
        import xml.etree.ElementTree as ET

        root = ET.fromstring(xml_text.strip().encode("utf-8", errors="ignore"))
        for el in root.iter():
            tag = str(el.tag or "")
            if tag.rsplit("}", 1)[-1].lower() == "loc" and el.text:
                val = unescape(el.text.strip())
                if val:
                    locs.append(val)
    except Exception:
        for m in re.finditer(r"<loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</loc>", xml_text, re.I | re.S):
            val = unescape(m.group(1).strip())
            if val:
                locs.append(val)
    return list(dict.fromkeys(locs)), is_index


def _local_xml_tag(tag: Any) -> str:
    return str(tag or "").rsplit("}", 1)[-1].lower()


def _xml_url_entries(xml_text: str) -> list[dict[str, Any]]:
    """Parse a urlset sitemap into {loc, images, title} entries.

    Image sitemaps (e.g. Shopify product sitemaps) carry the product image and
    title inside each <url> block; those give useful preview metadata even when
    the store's products.json endpoint is rate-limited.
    """
    entries: list[dict[str, Any]] = []
    if not xml_text:
        return entries
    try:
        import xml.etree.ElementTree as ET

        root = ET.fromstring(xml_text.strip().encode("utf-8", errors="ignore"))
        for el in root.iter():
            if _local_xml_tag(el.tag) != "url":
                continue
            loc = ""
            title = ""
            images: list[str] = []
            for child in list(el):
                tag = _local_xml_tag(child.tag)
                if tag == "loc":
                    val = unescape((child.text or "").strip())
                    if val and not loc:
                        loc = val
                elif tag == "image":
                    img_loc = ""
                    img_title = ""
                    for sub in list(child):
                        stag = _local_xml_tag(sub.tag)
                        text = unescape((sub.text or "").strip())
                        if stag == "loc" and text:
                            img_loc = text
                        elif stag == "title" and text:
                            img_title = text
                    if img_loc:
                        images.append(img_loc)
                    if img_title and not title:
                        title = img_title
                elif tag == "title" and not title:
                    val = unescape((child.text or "").strip())
                    if val:
                        title = val
            if loc:
                entries.append({"loc": loc, "images": images, "title": title})
    except Exception:
        for m in re.finditer(r"<url\b[^>]*>(.*?)</url>", xml_text, re.S | re.I):
            block = m.group(1)
            lm = re.search(
                r"<(?:[A-Za-z0-9_]+:)?loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</(?:[A-Za-z0-9_]+:)?loc>",
                block,
                re.S | re.I,
            )
            if not lm:
                continue
            loc = unescape(lm.group(1).strip())
            images = [
                unescape(x.strip())
                for x in re.findall(
                    r"<image:loc>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</image:loc>", block, re.S | re.I
                )
            ]
            tm = re.search(
                r"<image:title>\s*(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?\s*</image:title>", block, re.S | re.I
            )
            title = unescape(tm.group(1).strip()) if tm else ""
            if loc:
                entries.append({"loc": loc, "images": images, "title": title})
    return entries


# ---------------------------------------------------------------------------
# Discovery sources
# ---------------------------------------------------------------------------

def _normalize_product_item(
    url: str,
    *,
    name: Any = None,
    price: Any = None,
    sale_price: Any = None,
    quantity: Any = None,
    stock_status: Any = None,
    currency: Any = None,
    image: Any = None,
    images: Any = None,
    sku: Any = None,
    description: Any = None,
    source: str | None = None,
) -> dict[str, Any] | None:
    clean = _clean_url(url)
    if not clean:
        return None
    cur = str(currency or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", cur):
        cur = None
    raw_images: list[Any] = []
    if images is not None:
        raw_images.append(images)
    if image is not None:
        raw_images.append(image)
    all_images = li._clean_image_urls(raw_images, limit=li._max_images())
    img = all_images[0] if all_images else None
    desc = li._clean_text(description)
    p = parse_price(price)
    sp = parse_price(sale_price)
    if p is not None and sp is not None and sp < p:
        item_price, item_sale = p, sp
    elif p is not None:
        item_price, item_sale = p, None
    else:
        item_price, item_sale = sp, None
    return {
        "url": clean,
        "name": li._clean_text(name),
        "price": item_price,
        "sale_price": item_sale,
        "currency": cur,
        "quantity": li._normalize_quantity(quantity),
        "stock_status": li._normalize_stock_status(stock_status),
        "image": img,
        "images": all_images,
        "description": desc,
        "sku": str(sku or "").strip() or None,
        "source": source,
    }


def _discover_shopify(site_url: str, base: str, cap: int, warnings: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    entry_path = (urlparse(site_url).path or "").rstrip("/")
    roots = []
    if entry_path and entry_path != "/":
        roots.append(base + entry_path)
    roots.append(base)
    products: list[dict[str, Any]] = []
    seen: set[str] = set()
    sources: list[str] = []
    errors: list[str] = []
    max_pages = min(80, max(1, (cap + 249) // 250))
    for root in dict.fromkeys(roots):
        if len(products) >= cap:
            break
        page = 1
        root_ok = False
        while page <= max_pages and len(products) < cap:
            url = f"{root}/products.json?limit=250&page={page}"
            data = None
            for attempt in range(2):
                try:
                    data = _http_json(url)
                    break
                except httpx.HTTPStatusError as e:
                    code = e.response.status_code if e.response is not None else 0
                    if code == 429 and attempt == 0:
                        time.sleep(1.0)
                        continue
                    if code in (429, 403):
                        try:
                            fb = _http_json_fallback(url)
                            if isinstance(fb, dict) and isinstance(fb.get("products"), list):
                                data = fb
                                break
                        except Exception:
                            pass
                    errors.append(f"shopify_products_json:{code or type(e).__name__}")
                    break
                except Exception as e:
                    if isinstance(e, httpx.RequestError):
                        try:
                            fb = _http_json_fallback(url)
                            if isinstance(fb, dict) and isinstance(fb.get("products"), list):
                                data = fb
                                break
                        except Exception:
                            pass
                    errors.append(f"shopify_products_json:{type(e).__name__}")
                    break
            if not isinstance(data, dict) or not isinstance(data.get("products"), list):
                break
            prods = data.get("products") or []
            if not prods:
                break
            root_ok = True
            if "shopify_products_json" not in sources:
                sources.append("shopify_products_json")
            for p in prods:
                if not isinstance(p, dict):
                    continue
                handle = str(p.get("handle") or "").strip().strip("/")
                if not handle:
                    continue
                prod_path = f"{urlparse(root).path.rstrip('/')}/products/{handle}" if urlparse(root).path else f"/products/{handle}"
                prod_url = base + prod_path
                variants = p.get("variants") or []
                v0 = variants[0] if variants and isinstance(variants[0], dict) else {}
                images = p.get("images") or []
                shop_images: list[Any] = []
                for im in images if isinstance(images, list) else []:
                    if isinstance(im, dict) and im.get("src"):
                        shop_images.append(im.get("src"))
                    elif isinstance(im, str) and im.strip():
                        shop_images.append(im)
                featured = v0.get("featured_image")
                if isinstance(featured, dict) and featured.get("src"):
                    shop_images.append(featured.get("src"))
                pricing = li._shopify_pricing_from_variants(variants, cents=False)
                picked_effective = pricing.get("price")
                if picked_effective is None:
                    picked_effective = li._shopify_raw_price(v0.get("price"), cents=False)
                picked_original = pricing.get("original_price")
                if picked_original is not None and picked_effective is not None and picked_original > picked_effective:
                    item_price, item_sale = picked_original, picked_effective
                else:
                    item_price, item_sale = picked_effective, None
                stock = pricing.get("stock_status")
                if stock is None and isinstance(p.get("available"), bool):
                    stock = li.STOCK_INSTOCK if p.get("available") else li.STOCK_OUTOFSTOCK
                item = _normalize_product_item(
                    prod_url,
                    name=p.get("title"),
                    price=item_price,
                    sale_price=item_sale,
                    quantity=pricing.get("quantity"),
                    stock_status=stock,
                    images=shop_images,
                    sku=v0.get("sku") or handle,
                    description=li._strip_html(p.get("body_html")),
                    source="shopify_products_json",
                )
                if item and item["url"] not in seen:
                    seen.add(item["url"])
                    products.append(item)
                    if len(products) >= cap:
                        break
            if len(prods) < 250:
                break
            page += 1
        if root_ok:
            break
    if not products and errors:
        warnings.append(errors[-1])
    return products, sources


def _discover_woocommerce(base: str, cap: int, warnings: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    products: list[dict[str, Any]] = []
    seen: set[str] = set()
    sources: list[str] = []
    errors: list[str] = []
    max_pages = min(60, max(1, (cap + 99) // 100))
    page = 1
    while page <= max_pages and len(products) < cap:
        url = f"{base}/wp-json/wc/store/v1/products?per_page=100&page={page}"
        try:
            data = _http_json(url)
        except Exception as e:
            code = ""
            if isinstance(e, httpx.HTTPStatusError) and e.response is not None:
                code = str(e.response.status_code)
            errors.append(f"woo_store_api:{code or type(e).__name__}")
            break
        if not isinstance(data, list) or not data:
            if page == 1:
                errors.append("woo_store_api:empty")
            break
        sources.append("woo_store_api") if "woo_store_api" not in sources else None
        for it in data:
            if not isinstance(it, dict):
                continue
            link = it.get("permalink") or it.get("link")
            prices = it.get("prices") if isinstance(it.get("prices"), dict) else {}
            minor = 2
            try:
                minor = int(prices.get("currency_minor_unit", 2) or 0)
            except Exception:
                minor = 2
            cur = prices.get("currency_code") or prices.get("currency")

            def _woo_amount(raw: Any) -> float | None:
                val = parse_price(raw)
                if val is not None and minor > 0 and "." not in str(raw or ""):
                    val = val / (10 ** minor)
                return val

            current = _woo_amount(prices.get("price"))
            regular = _woo_amount(prices.get("regular_price"))
            sale = _woo_amount(prices.get("sale_price"))
            if regular is not None and current is not None and current < regular:
                item_price, item_sale = regular, current
            elif regular is not None and sale is not None and sale < regular:
                item_price, item_sale = regular, sale
            elif current is not None:
                item_price, item_sale = current, None
            elif regular is not None:
                item_price, item_sale = regular, None
            else:
                item_price, item_sale = sale, None
            stock = li._normalize_stock_status(it.get("stock_status"))
            if stock is None and "is_in_stock" in it:
                stock = li._normalize_stock_status(it.get("is_in_stock"))
            if stock is None and isinstance(it.get("stock_availability"), dict):
                cls = str(it["stock_availability"].get("class") or "").lower()
                if "out" in cls or "sold" in cls:
                    stock = li.STOCK_OUTOFSTOCK
                elif "in" in cls:
                    stock = li.STOCK_INSTOCK
            woo_qty = li._normalize_quantity(it.get("stock_quantity"))
            images = it.get("images") or []
            woo_images: list[Any] = []
            if isinstance(images, list):
                for im in images:
                    if isinstance(im, dict):
                        src = im.get("src") or im.get("thumbnail")
                        if src:
                            woo_images.append(src)
                    elif isinstance(im, str) and im.strip():
                        woo_images.append(im)
            item = _normalize_product_item(
                link,
                name=it.get("name"),
                price=item_price,
                sale_price=item_sale,
                quantity=woo_qty,
                stock_status=stock,
                currency=cur,
                images=woo_images,
                sku=it.get("sku") or it.get("id"),
                description=li._strip_html(it.get("description") or it.get("short_description")),
                source="woo_store_api",
            )
            if item and item["url"] not in seen:
                seen.add(item["url"])
                products.append(item)
                if len(products) >= cap:
                    break
        if len(data) < 100:
            break
        page += 1
    if not products and errors:
        warnings.append(errors[-1])
    return products, sources


def _find_sitemaps(base: str) -> list[str]:
    found: list[str] = []
    try:
        robots = _http_text(base + "/robots.txt")
        for m in re.finditer(r"(?im)^\s*sitemap\s*:\s*(\S+)", robots or ""):
            found.append(urljoin(base + "/", m.group(1).strip()))
    except Exception:
        pass
    for path in (
        "/sitemap.xml", "/sitemap_index.xml", "/sitemap-index.xml",
        "/sitemap_products_1.xml", "/product-sitemap.xml",
    ):
        found.append(base + path)
    return list(dict.fromkeys(found))


def _discover_sitemap(site_url: str, base: str, cap: int, warnings: list[str]) -> tuple[list[dict[str, Any]], list[str]]:
    products: list[dict[str, Any]] = []
    seen: set[str] = set()
    sources: list[str] = []
    queue = _find_sitemaps(base)
    visited: set[str] = set()
    fetched = 0
    entry_path = (urlparse(site_url).path or "").rstrip("/")
    collected: list[tuple[str, bool, str, list[str]]] = []  # (loc, product_sm, title, images)
    while queue and fetched < _max_sitemap_files():
        sm_url = _clean_url(queue.pop(0))
        if not sm_url or sm_url in visited:
            continue
        visited.add(sm_url)
        try:
            text = _http_text(sm_url)
        except Exception:
            continue
        if "<" not in text[:2000].lower():
            continue
        fetched += 1
        locs, is_index = _xml_locs(text)
        if is_index:
            for child in locs:
                if child not in visited and len(queue) < _max_sitemap_files() * 2:
                    queue.append(child)
            continue
        is_product_sm = "product" in urlparse(sm_url).path.lower()
        if "sitemap" not in urlparse(sm_url).path.lower() and not is_product_sm:
            continue
        entries = _xml_url_entries(text)
        if not entries:
            entries = [{"loc": loc, "title": "", "images": []} for loc in locs]
        for ent in entries:
            loc = str(ent.get("loc") or "")
            if loc and _same_site(loc, base):
                collected.append((loc, is_product_sm, str(ent.get("title") or ""), list(ent.get("images") or [])))
        if len(collected) >= cap * 4:
            break
    # Prefer locale-prefixed URLs when the user entered a locale path.
    if entry_path and entry_path != "/":
        prefixed = [x for x in collected if (urlparse(x[0]).path or "").lower().startswith(entry_path.lower() + "/")]
        if prefixed:
            collected = prefixed
    for loc, from_product_sm, title, images in collected:
        clean = _clean_url(loc)
        if not clean or clean in seen:
            continue
        ok = _looks_product_url(clean)
        if not ok and from_product_sm and not _has_skip_ext(clean):
            segs = _path_segments(clean)
            ok = bool(segs) and not any(s in _NON_PRODUCT_SEGMENTS for s in segs) and not _looks_listing_url(clean)
        if not ok:
            continue
        seen.add(clean)
        clean_title = li._clean_text(title)
        if clean_title and _is_generic_anchor_text(clean_title):
            clean_title = None
        item = _normalize_product_item(
            clean,
            name=clean_title,
            images=images or None,
            source="sitemap",
        )
        if item:
            products.append(item)
            if len(products) >= cap:
                break
    if products:
        sources.append("sitemap")
    return products, sources


def _is_generic_anchor_text(text: str) -> bool:
    t = (text or "").strip().lower()
    if not t or len(t) < 2:
        return True
    generic = {
        "view", "view product", "view details", "shop now", "read more", "details",
        "more", "next", "prev", "previous", "add to cart", "buy now", "عرض",
        "عرض المنتج", "التفاصيل", "المزيد", "التالي", "السابق", "أضف للسلة",
    }
    if t in generic:
        return True
    # Discount/badge labels are not product names.
    if re.fullmatch(r"(?:خصم|تخفيض|discount|save)\s*\d+\s*%?", t):
        return True
    if t.startswith("عرض على"):
        return True
    return False


def _discover_generic(
    site_url: str,
    base: str,
    cap: int,
    warnings: list[str],
    page_cache: dict[str, str],
) -> tuple[list[dict[str, Any]], list[str]]:
    products: list[dict[str, Any]] = []
    seen: set[str] = set()
    seen_pages: set[str] = set()
    queue: list[str] = [site_url]
    max_pages = _max_listing_pages()
    fetched = 0
    errors: list[str] = []
    while queue and fetched < max_pages and len(products) < cap:
        page_url = queue.pop(0)
        key = _canon_page(page_url)
        if not key or key in seen_pages:
            continue
        seen_pages.add(key)
        text = page_cache.get(key) or page_cache.get(page_url)
        if not text:
            try:
                text = _http_text(page_url)
                page_cache[key] = text
                page_cache[page_url] = text
            except Exception as e:
                errors.append(f"crawl:{type(e).__name__}")
                continue
        if not text:
            continue
        fetched += 1
        if not page_cache.get("__platform__"):
            page_cache["__platform__"] = _detect_platform_from_html(text) or ""
        if not page_cache.get("__currency__"):
            page_cache["__currency__"] = _detect_currency_from_html(text) or ""
        for absu, anchor_text, img_url in _extract_page_links(text, page_url):
            if not _same_site(absu, base):
                continue
            clean = _clean_url(absu)
            if not clean:
                continue
            if _looks_product_url(clean):
                if clean in seen:
                    continue
                name = None if _is_generic_anchor_text(anchor_text) else anchor_text[:200]
                item = _normalize_product_item(
                    clean,
                    name=name,
                    image=img_url,
                    source="generic_crawl",
                )
                if item:
                    seen.add(clean)
                    products.append(item)
                    if len(products) >= cap:
                        break
            elif _looks_listing_url(clean):
                ckey = _canon_page(clean)
                if ckey and ckey not in seen_pages and ckey not in {_canon_page(x) for x in queue}:
                    if len(queue) < 300:
                        queue.append(clean)
    if not products and errors:
        warnings.append(errors[-1])
    return products, (["generic_crawl"] if products else [])


def _platform_from_page_cache(page_cache: dict[str, str]) -> str | None:
    val = page_cache.get("__platform__")
    return val or None


def _currency_from_page_cache(page_cache: dict[str, str]) -> str | None:
    val = page_cache.get("__currency__")
    return val or None


def discover_products(
    site_url: Any,
    limit: int = 0,
    max_products: int | None = None,
) -> dict[str, Any]:
    """Discover product URLs + basic listing metadata for a site (no AI)."""
    started = time.perf_counter()
    normalized = normalize_site_url(site_url)
    base = _origin(normalized)
    cap = int(max_products) if max_products else _max_products()
    cap = max(1, min(cap, 10000))
    warnings: list[str] = []
    sources: list[str] = []
    all_products: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    capped = False

    def _add(items: list[dict[str, Any]], source: str | None = None) -> None:
        nonlocal capped
        for it in items:
            if not it or not it.get("url"):
                continue
            if it["url"] in seen_urls:
                continue
            if len(all_products) >= cap:
                capped = True
                return
            if source and not it.get("source"):
                it["source"] = source
            seen_urls.add(it["url"])
            all_products.append(it)

    # Fetch homepage once for platform/currency hints and HTML fallback.
    page_cache: dict[str, str] = {}
    homepage_candidates = [normalized]
    if normalized != base + "/":
        homepage_candidates.append(base + "/")
    homepage_html = ""
    for cand in homepage_candidates:
        key = _canon_page(cand)
        text = page_cache.get(key)
        if not text:
            try:
                text = _http_text(cand)
                page_cache[key] = text
                page_cache[cand] = text
            except Exception:
                text = ""
        if text:
            homepage_html = text
            break
    platform_hint = _detect_platform_from_html(homepage_html) if homepage_html else None
    currency_hint = _detect_currency_from_html(homepage_html) if homepage_html else None

    platform: str | None = None
    api_complete = False

    # 1) Shopify public catalog JSON (complete catalog, paginated).
    shopify_products, shopify_sources = _discover_shopify(normalized, base, cap, warnings)
    if shopify_products:
        _add(shopify_products)
        for s in shopify_sources:
            if s not in sources:
                sources.append(s)
        platform = "shopify"
        api_complete = len(shopify_products) >= len(all_products) and not capped

    # 2) WooCommerce Store API.
    if not all_products:
        woo_products, woo_sources = _discover_woocommerce(base, cap, warnings)
        if woo_products:
            _add(woo_products)
            for s in woo_sources:
                if s not in sources:
                    sources.append(s)
            platform = "woocommerce"
            api_complete = not capped

    # 3) Sitemaps (robots.txt + common paths; sitemap index recursion).
    if not api_complete and (not all_products or (len(all_products) < cap and not sources)):
        sitemap_products, sitemap_sources = _discover_sitemap(normalized, base, cap, warnings)
        if sitemap_products:
            _add(sitemap_products)
            for s in sitemap_sources:
                if s not in sources:
                    sources.append(s)

    # 4) Bounded HTML crawl fallback (also enriches platform/currency hints).
    if not api_complete and not all_products and len(all_products) < cap:
        crawl_products, crawl_sources = _discover_generic(normalized, base, cap, warnings, page_cache)
        if crawl_products:
            _add(crawl_products)
            for s in crawl_sources:
                if s not in sources:
                    sources.append(s)

    if platform is None:
        platform = _platform_from_page_cache(page_cache) or platform_hint or "generic"
    if currency_hint is None:
        currency_hint = _currency_from_page_cache(page_cache)
    if currency_hint:
        for it in all_products:
            if not it.get("currency"):
                it["currency"] = currency_hint

    if capped:
        warnings.append(f"max_products_cap_reached:{cap}")
    total = len(all_products)
    lim = int(limit) if limit and int(limit) > 0 else 0
    returned = all_products[:lim] if lim else all_products
    # Useful metadata for the UI; avoid leaking the internal cache keys.
    clean_warnings = list(dict.fromkeys(warnings))
    return {
        "url": normalized,
        "base_url": base,
        "platform": platform,
        "currency": currency_hint,
        "total": total,
        "returned": len(returned),
        "truncated": len(returned) < total,
        "capped": capped,
        "products": returned,
        "sources": sources,
        "warnings": clean_warnings,
        "duration_ms": int((time.perf_counter() - started) * 1000),
    }


# ---------------------------------------------------------------------------
# Job creation + processing (reuses the Link Import pipeline)
# ---------------------------------------------------------------------------

def _coerce_item(raw: Any, idx: int) -> dict[str, Any] | None:
    if isinstance(raw, str):
        return _normalize_product_item(raw, source="selected")
    if not isinstance(raw, dict):
        return None
    url = raw.get("url") or raw.get("source_url") or raw.get("link")
    item = _normalize_product_item(
        url,
        name=raw.get("name") or raw.get("title") or raw.get("source_name"),
        price=raw.get("price"),
        sale_price=raw.get("sale_price"),
        quantity=raw.get("quantity"),
        stock_status=raw.get("stock_status"),
        currency=raw.get("currency"),
        image=raw.get("image") or raw.get("image_url"),
        images=raw.get("images"),
        sku=raw.get("sku"),
        description=raw.get("description") or raw.get("desc") or raw.get("body_html"),
        source=str(raw.get("source") or "selected"),
    )
    if item:
        item["_index"] = idx
    return item


def _write_products_sheet(ws, items: list[dict[str, Any]]) -> int:
    ws.title = "Products"
    ws.append([
        "SKU", "Product URL", "Name", "Price", "Sale Price", "Currency",
        "Quantity", "Stock Status", "Image", "Description",
    ])
    used: set[str] = set()
    count = 0
    for idx, item in enumerate(items, start=1):
        sku = _unique_sku(_derive_sku(item.get("url") or "", idx, item.get("sku")), used)
        item["sku"] = sku
        img_list = item.get("images")
        if not isinstance(img_list, list) or not img_list:
            img_list = [item.get("image")] if item.get("image") else []
        ws.append([
            sku,
            item.get("url"),
            item.get("name") or "",
            item.get("price") if item.get("price") is not None else "",
            item.get("sale_price") if item.get("sale_price") is not None else "",
            item.get("currency") or "",
            item.get("quantity") if item.get("quantity") is not None else "",
            item.get("stock_status") or "",
            "\n".join(str(u) for u in img_list if u),
            item.get("description") or "",
        ])
        count += 1
    for col in ws.columns:
        letter = col[0].column_letter
        max_len = 12
        for cell in col[:300]:
            val = "" if cell.value is None else str(cell.value)
            max_len = min(70, max(max_len, len(val)))
        ws.column_dimensions[letter].width = max_len
    return count


def _build_synthetic_excel(dest: Path, items: list[dict[str, Any]]) -> int:
    wb = Workbook()
    ws = wb.active
    _write_products_sheet(ws, items)
    dest.parent.mkdir(parents=True, exist_ok=True)
    wb.save(dest)
    return len(items)


def export_discovered_products(
    products: list[Any],
    site_url: str | None = None,
    template: str = "standard",
) -> bytes:
    """Build an Excel workbook for discovered (sitemap/API/preview) products.

    ``template="standard"`` uses the same columns as the synthetic import sheet
    so the exported file can be inspected directly or re-uploaded to Link Import
    later. ``template="lyvo"`` writes the LYVO "Products" template layout.
    """
    from io import BytesIO

    items: list[dict[str, Any]] = []
    for idx, raw in enumerate(products or [], start=1):
        item = _coerce_item(raw, idx)
        if item:
            items.append(item)
    used: set[str] = set()
    for idx, item in enumerate(items, start=1):
        item["sku"] = _unique_sku(_derive_sku(item.get("url") or "", idx, item.get("sku")), used)
    if str(template or "standard").strip().lower() in ("lyvo", "lyvo_template"):
        from .lyvo_template import discovered_items_to_lyvo_rows, lyvo_excel_bytes

        return lyvo_excel_bytes(discovered_items_to_lyvo_rows(items))
    wb = Workbook()
    ws = wb.active
    _write_products_sheet(ws, items)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def create_website_job(
    site_url: Any = None,
    *,
    limit: int = 0,
    use_ai: bool = False,
    discovered_only: bool = False,
    product_urls: list[Any] | None = None,
    products: list[Any] | None = None,
    platform: str | None = None,
) -> dict[str, Any]:
    """Create a website import job and its synthetic links Excel (source links only).

    No AI call is made here; the normal background worker runs with use_ai=False
    unless explicitly requested. The original site is never modified.
    """
    started = time.perf_counter()
    warnings: list[str] = []
    discovery: dict[str, Any] | None = None
    items: list[dict[str, Any]] = []

    raw_items: list[Any] = list(products or [])
    if not raw_items and product_urls:
        raw_items = list(product_urls)

    norm_site = ""
    if site_url:
        try:
            norm_site = normalize_site_url(site_url)
        except ValueError:
            if not raw_items:
                raise

    if raw_items:
        if not norm_site and raw_items:
            first_url = raw_items[0].get("url") if isinstance(raw_items[0], dict) else raw_items[0]
            try:
                norm_site = normalize_site_url(first_url)
            except ValueError:
                raise ValueError("invalid_url")
        seen: set[str] = set()
        for i, raw in enumerate(raw_items):
            it = _coerce_item(raw, i)
            if not it or it["url"] in seen:
                continue
            seen.add(it["url"])
            items.append(it)
        platform_name = str(platform or "").strip().lower()[:40] or "selected"
        discovered_total = len(items)
    else:
        if not norm_site:
            raise ValueError("url_required")
        discovery = discover_products(norm_site, limit=0)
        warnings = list(discovery.get("warnings") or [])
        platform_name = str(platform or discovery.get("platform") or "generic").strip().lower()[:40]
        source_items = discovery.get("products") or []
        discovered_total = len(source_items)
        items = [dict(x) for x in source_items]

    lim = int(limit) if limit and int(limit) > 0 else 0
    if lim:
        items = items[:lim]
    if not items:
        raise ValueError("no_products_found")

    base = _origin(norm_site)
    host = (urlparse(norm_site).hostname or norm_site).lower()
    init_db()
    conn = get_conn()
    try:
        job_id = link_job_create(
            conn,
            f"{host} (website import)",
            "",
            {
                "job_type": "website",
                "site_url": norm_site,
                "base_url": base,
                "platform": platform_name,
                "use_ai": bool(use_ai),
                "website_mode": "discovered" if discovered_only else "fallback",
                "discovered_only": bool(discovered_only),
                "limit": lim or None,
                "discovered_total": discovered_total,
                "selected_total": len(items),
                "phase": "uploaded",
                "warnings": warnings,
            },
        )
        conn.commit()
        dir_name = li._allocate_job_dir(int(job_id))
        job_dir = li.LINK_JOBS_DIR / dir_name
        job_dir.mkdir(parents=True, exist_ok=True)
        xlsx_path = job_dir / f"website_{job_id}_links.xlsx"
        count = _build_synthetic_excel(xlsx_path, items)
        conn.execute("UPDATE link_jobs SET input_path=? WHERE id=?", (str(xlsx_path), int(job_id)))
        link_job_update(
            conn,
            int(job_id),
            summary={
                "dir": dir_name,
                "phase": "uploaded",
                "total_rows": count,
                "input_file": xlsx_path.name,
                "created_at": utc_now(),
            },
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "job_id": int(job_id),
        "status": "pending",
        "job_type": "website",
        "site_url": norm_site,
        "platform": platform_name,
        "website_mode": "discovered" if discovered_only else "fallback",
        "discovered_only": bool(discovered_only),
        "total_rows": count,
        "discovered_total": discovered_total,
        "truncated": bool(lim and discovered_total > len(items)),
        "warnings": warnings,
        "duration_ms": int((time.perf_counter() - started) * 1000),
        "products_preview": items[:20],
    }


def run_website_job(job_id: int, progress_cb=None) -> dict[str, Any]:
    """Run the shared Link Import pipeline for a website job (no AI by default)."""
    init_db()
    job = li.get_link_job(int(job_id))
    if not job:
        raise ValueError("job_not_found")
    summary = job.get("summary") or {}
    site_url = summary.get("site_url") or ""
    if site_url:
        li._reset_host_circuit(site_url)
        base = _origin(site_url) if "://" in site_url else ""
        if base:
            li._reset_host_circuit(base)
    use_ai = bool(summary.get("use_ai"))
    return li.run_link_job(int(job_id), limit=None, use_ai=use_ai, progress_cb=progress_cb)


def list_website_jobs(limit: int = 200) -> list[dict[str, Any]]:
    init_db()
    conn = get_conn()
    try:
        rows = q(conn, "SELECT * FROM link_jobs ORDER BY id DESC LIMIT ?", (max(1, min(int(limit), 2000)) * 4,))
    finally:
        conn.close()
    out: list[dict[str, Any]] = []
    for r in rows:
        summary = {}
        try:
            import json

            summary = json.loads(r.get("summary_json") or "{}")
        except Exception:
            summary = {}
        if summary.get("job_type") != "website":
            continue
        out.append({
            "id": r.get("id"),
            "status": r.get("status"),
            "input_name": r.get("input_name"),
            "created_at": r.get("created_at"),
            "site_url": summary.get("site_url"),
            "platform": summary.get("platform"),
            "summary": summary,
        })
        if len(out) >= max(1, min(int(limit), 2000)):
            break
    return out

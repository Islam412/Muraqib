from __future__ import annotations

import os
import re
from io import BytesIO
from typing import Any

from openpyxl import Workbook

# Column order of the LYVO "Products" export workbook (sheet "Worksheet").
# Keep this list in sync with the template; it is the single source of truth
# for both the discovered-products export and the link/website job export.
LYVO_HEADERS = [
    "productid", "sku", "name_en", "name_ar", "name_chin",
    "description_en", "description_ar", "description_chin",
    "short_description_en", "short_description_ar",
    "item_type", "productavail", "quantity", "price", "sale_price", "has_sale",
    "barcode", "measurement_unit", "minimumproductquant", "maximumproductquant",
    "maximumproductquantityperday", "orderedquantity", "productcashbackvalue",
    "productindex", "deliverydatetext", "quantavailtype", "productshippingfees",
    "cost_price", "vendorname", "vendorphone", "vendorproviderid", "productcanrate",
    "isrequiredsubscription", "is_unify_variants_quantity", "prodaffpercentprofit",
    "lastquantityadded", "tags", "refcollectionid", "collectionname",
    "MainImageLink", "productsitelink",
]

_AR_RE = re.compile(r"[\u0600-\u06FF]")


def _env_str(name: str, default: str) -> str:
    val = os.environ.get(name)
    if val is None or not str(val).strip():
        return default
    return str(val).strip()


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _fmt_price(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).strip().replace(",", "")
    if not text:
        return ""
    try:
        return f"{float(text):.2f}"
    except Exception:
        return text


def _text_lang(text: str) -> str:
    return "ar" if _AR_RE.search(text or "") else "en"


def _make_row(
    *,
    sku: Any = "",
    name_en: Any = "",
    name_ar: Any = "",
    description_en: Any = "",
    description_ar: Any = "",
    short_description_en: Any = "",
    short_description_ar: Any = "",
    price: Any = None,
    image: Any = "",
    source_url: Any = "",
    productid: Any = "",
) -> dict[str, str]:
    qty = _env_str("LYVO_QUANTITY", "10")
    return {
        "productid": _text(productid),
        "sku": _text(sku),
        "name_en": _text(name_en),
        "name_ar": _text(name_ar),
        "name_chin": _env_str("LYVO_NAME_CHIN", ""),
        "description_en": _text(description_en),
        "description_ar": _text(description_ar),
        "description_chin": _env_str("LYVO_DESCRIPTION_CHIN", ""),
        "short_description_en": _text(short_description_en),
        "short_description_ar": _text(short_description_ar),
        "item_type": _env_str("LYVO_ITEM_TYPE", "product"),
        "productavail": _env_str("LYVO_PRODUCT_AVAIL", "Active"),
        "quantity": qty,
        "price": _fmt_price(price),
        "sale_price": _env_str("LYVO_SALE_PRICE", "0.00"),
        "has_sale": _env_str("LYVO_HAS_SALE", "0"),
        "barcode": _env_str("LYVO_BARCODE", ""),
        "measurement_unit": _env_str("LYVO_MEASUREMENT_UNIT", ""),
        "minimumproductquant": _env_str("LYVO_MIN_QTY", "0"),
        "maximumproductquant": _env_str("LYVO_MAX_QTY", "30"),
        "maximumproductquantityperday": _env_str("LYVO_MAX_QTY_PER_DAY", "10000"),
        "orderedquantity": _env_str("LYVO_ORDERED_QTY", "0"),
        "productcashbackvalue": _env_str("LYVO_CASHBACK_VALUE", "0"),
        "productindex": _env_str("LYVO_PRODUCT_INDEX", "0"),
        "deliverydatetext": _env_str("LYVO_DELIVERY_DATE_TEXT", ""),
        "quantavailtype": _env_str("LYVO_QUANT_AVAIL_TYPE", "limit"),
        "productshippingfees": _env_str("LYVO_SHIPPING_FEES", ""),
        "cost_price": _env_str("LYVO_COST_PRICE", ""),
        "vendorname": _env_str("LYVO_VENDOR_NAME", ""),
        "vendorphone": _env_str("LYVO_VENDOR_PHONE", ""),
        "vendorproviderid": _env_str("LYVO_VENDOR_PROVIDER_ID", ""),
        "productcanrate": _env_str("LYVO_PRODUCT_CAN_RATE", ""),
        "isrequiredsubscription": _env_str("LYVO_REQUIRED_SUBSCRIPTION", ""),
        "is_unify_variants_quantity": _env_str("LYVO_UNIFY_VARIANTS_QTY", ""),
        "prodaffpercentprofit": _env_str("LYVO_AFF_PERCENT_PROFIT", ""),
        "lastquantityadded": qty,
        "tags": _env_str("LYVO_TAGS", ""),
        "refcollectionid": _env_str("LYVO_COLLECTION_ID", ""),
        "collectionname": _env_str("LYVO_COLLECTION_NAME", ""),
        "MainImageLink": _text(image),
        "productsitelink": _text(source_url),
    }


def _main_image(result: dict[str, Any]) -> str:
    from .link_import import _is_placeholder_image_url

    for img in result.get("scraped_images") or []:
        if isinstance(img, str) and img.startswith("http") and not _is_placeholder_image_url(img):
            return img
        if isinstance(img, dict) and img.get("url") and not _is_placeholder_image_url(img["url"]):
            return str(img["url"])
    for item in result.get("downloaded_images") or []:
        if isinstance(item, str) and item.startswith("http") and not _is_placeholder_image_url(item):
            return item
        if isinstance(item, dict) and item.get("url") and not _is_placeholder_image_url(item["url"]):
            return str(item["url"])
    return ""


def link_job_to_lyvo_rows(job: dict[str, Any]) -> list[dict[str, str]]:
    """Map a stored link/website job into LYVO template rows."""
    rows: list[dict[str, str]] = []
    for row in job.get("rows") or []:
        res = row.get("result") or {}
        sku = row.get("sku") or res.get("sku") or ""
        name_en = res.get("name_en") or res.get("scraped_name") or res.get("source_name") or ""
        name_ar = res.get("name_ar") or ""
        base_desc_en = res.get("desc_en") or res.get("scraped_description") or ""
        base_desc_ar = res.get("desc_ar") or ""
        m_desc_en = res.get("marketing_desc_en") or ""
        m_desc_ar = res.get("marketing_desc_ar") or ""
        desc_en = base_desc_en or m_desc_en
        desc_ar = base_desc_ar or m_desc_ar
        short_desc_en = m_desc_en if (base_desc_en and m_desc_en) else ""
        short_desc_ar = m_desc_ar if (base_desc_ar and m_desc_ar) else ""
        price = res.get("price")
        if price is None:
            price = res.get("page_price")
        if price is None:
            price = res.get("source_price")
        url = row.get("source_url") or res.get("source_url") or ""
        if not any((_text(sku), _text(name_en), _text(name_ar), _text(url))):
            continue
        rows.append(_make_row(
            sku=sku,
            name_en=name_en,
            name_ar=name_ar,
            description_en=desc_en,
            description_ar=desc_ar,
            short_description_en=short_desc_en,
            short_description_ar=short_desc_ar,
            price=price,
            image=_main_image(res),
            source_url=url,
        ))
    return rows


def discovered_items_to_lyvo_rows(items: list[dict[str, Any]]) -> list[dict[str, str]]:
    """Map normalized discovered items (Site preview / export) to LYVO rows."""
    rows: list[dict[str, str]] = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        name = _text(item.get("name"))
        desc = _text(item.get("description"))
        name_en = name if name and _text_lang(name) == "en" else ""
        name_ar = name if name and _text_lang(name) == "ar" else ""
        desc_en = desc if desc and _text_lang(desc) == "en" else ""
        desc_ar = desc if desc and _text_lang(desc) == "ar" else ""
        rows.append(_make_row(
            sku=item.get("sku") or "",
            name_en=name_en,
            name_ar=name_ar,
            description_en=desc_en,
            description_ar=desc_ar,
            price=item.get("price"),
            image=item.get("image") or "",
            source_url=item.get("url") or "",
        ))
    return rows


def _blank_product_ids(rows: list[dict[str, str]]) -> None:
    """Keep `productid` empty in the export (no generation)."""
    for row in rows:
        row["productid"] = ""


def build_lyvo_workbook(rows: list[dict[str, str]]) -> Workbook:
    rows = [dict(r) for r in (rows or [])]
    _blank_product_ids(rows)
    wb = Workbook()
    ws = wb.active
    ws.title = "Worksheet"
    ws.append(LYVO_HEADERS)
    for row in rows:
        ws.append([row.get(h, "") for h in LYVO_HEADERS])
    return wb


def lyvo_excel_bytes(rows: list[dict[str, str]]) -> bytes:
    wb = build_lyvo_workbook(rows)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def link_job_lyvo_bytes(job: dict[str, Any]) -> bytes:
    return lyvo_excel_bytes(link_job_to_lyvo_rows(job))

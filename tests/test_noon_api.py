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
    assert out["price"] == 12.5
    assert out["currency"] == "EGP"
    assert out["extraction_source"] == "noon_api"
    assert out["images"] and out["images"][0].startswith("https://f.nooncdn.com/")
    assert "Hello world" in out["description"]
    assert "Color: Blue" in out["description"]


def test_scrape_noon_api_returns_none_for_other_hosts():
    assert li._scrape_noon_api("https://www.amazon.eg/dp/B0XXXXXXXX") is None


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

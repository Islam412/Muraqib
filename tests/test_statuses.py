from __future__ import annotations

from app.findings import TAXONOMY, normalize_finding, product_status, validate_type


def test_statuses():
    assert product_status([]) == "OK"
    assert product_status([], ["vision_no_key"]) == "Not checked"
    assert product_status([{"severity": "high", "status": "open"}]) == "Fix"
    assert product_status([{"severity": "medium", "status": "open"}]) == "Needs review"
    assert product_status([{"severity": "low", "status": "open"}]) == "Needs review"


def test_rejected_findings_do_not_affect_status():
    assert product_status([{"severity": "high", "status": "rejected"}]) == "OK"


def test_unknown_types_fall_back_to_other():
    assert validate_type("NOT_A_TYPE") == "OTHER"
    assert validate_type("IMG_MISSING") == "IMG_MISSING"


def test_normalize_drops_empty_evidence_and_ids():
    assert normalize_finding({}) == {}
    f = normalize_finding({"type": "BOGUS", "severity": "URGENT", "description": "x", "confidence": 2})
    assert f["type"] == "OTHER"
    assert f["severity"] == "medium"  # unknown severity normalizes
    assert f["confidence"] == 1.0


def test_service_reuses_taxonomy_single_source():
    import app.service as service

    assert service.TAXONOMY is TAXONOMY
    assert "OTHER" in TAXONOMY

from __future__ import annotations

from app.db import add_finding, get_conn, q, q1


def test_rejected_pattern_lowers_confidence(tmp_db, scabali):
    import app.service as service

    xlsx, images = scabali
    batch_id = service.create_batch(xlsx, images)
    service.analyze_batch(batch_id, use_ai=False, do_price=False)

    conn = get_conn()
    row = q1(
        conn,
        "SELECT id, sku, field, type, confidence FROM findings "
        "WHERE batch_id=? AND status='open' AND source='rule' AND confidence IS NOT NULL "
        "ORDER BY id LIMIT 1",
        (batch_id,),
    )
    conn.close()
    assert row, "expected at least one rule finding"
    before = float(row["confidence"])
    service.update_finding(row["id"], status="rejected")

    service.analyze_batch(batch_id, use_ai=False, do_price=False)
    conn = get_conn()
    again = q1(
        conn,
        "SELECT confidence, status FROM findings WHERE batch_id=? AND sku=? AND field=? AND type=? ORDER BY id DESC LIMIT 1",
        (batch_id, row["sku"], row["field"], row["type"]),
    )
    conn.close()
    assert again is not None
    assert float(again["confidence"]) < before, (before, again["confidence"])
    assert again["status"] == "rejected", "reviewer decisions must be preserved"


def test_feedback_summary_reports_patterns(tmp_db, scabali):
    import app.service as service

    xlsx, images = scabali
    batch_id = service.create_batch(xlsx, images)
    service.analyze_batch(batch_id, use_ai=False, do_price=False)
    conn = get_conn()
    row = q1(conn, "SELECT id FROM findings WHERE batch_id=? AND status='open' ORDER BY id LIMIT 1", (batch_id,))
    conn.close()
    service.update_finding(row["id"], status="accepted")
    service.analyze_batch(batch_id, use_ai=False, do_price=False)
    data = service.get_batch_summary(batch_id)
    feedback = data["summary"].get("feedback") or {}
    assert feedback.get("patterns", 0) >= 1
    assert feedback.get("accepted_examples", 0) >= 1


def test_other_patterns_are_aggregated(tmp_db, scabali):
    import app.service as service

    xlsx, images = scabali
    batch_id = service.create_batch(xlsx, images)
    conn = get_conn()
    products = q(conn, "SELECT id, sku FROM products WHERE batch_id=? ORDER BY id LIMIT 2", (batch_id,))
    for p in products:
        add_finding(conn, batch_id, p["id"], p["sku"], "description", "OTHER", "low",
                    "Generic template description", evidence="same wording", confidence=0.9)
    conn.commit()
    summary = service.get_batch_summary(batch_id)
    conn.close()
    patterns = {p["description"]: p["count"] for p in summary["other_patterns"]}
    assert patterns.get("Generic template description") == 2

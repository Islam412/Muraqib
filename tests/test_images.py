from __future__ import annotations

from pathlib import Path

from app.detectors import orphans
from app.ingest import images_for_product, index_images

ROOT = Path(__file__).resolve().parents[1]
IMAGES = ROOT / "tests" / "fixtures" / "scabali_images"


def test_suffix_images_group_with_base_sku(tmp_path):
    for name in ("ABC1001.jpeg", "ABC1001_1.jpeg", "ABC1001_2.jpeg", "ABC1002.png"):
        (tmp_path / name).write_bytes(b"x")
    index = index_images(sorted(tmp_path.glob("*")))
    assert "ABC1001" in index["by_sku"]
    assert len(index["by_sku"]["ABC1001"]["images"]) == 3
    product = {"sku": "ABC1001", "name_en": "Test"}
    other = {"sku": "ABC1002", "name_en": "Other"}
    assert len(images_for_product(product, index)) == 3
    assert orphans(index, [product, other]) == []


def test_scabali_image_gate():
    index = index_images(sorted(IMAGES.glob("*")))
    assert len(index["by_sku"]) == 23
    assert all(it["sku"] for it in index["items"])


def test_orphans_are_reported(tmp_path):
    (tmp_path / "ZZZ9999.jpeg").write_bytes(b"x")
    index = index_images(sorted(tmp_path.glob("*")))
    found = orphans(index, [{"sku": "ABC1001", "name_en": "Test"}])
    assert len(found) == 1
    assert found[0]["type"] == "IMG_ORPHAN"
    assert found[0]["sku"] == "ZZZ9999"

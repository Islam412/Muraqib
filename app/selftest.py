from __future__ import annotations

import csv
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

from openpyxl import load_workbook

from . import db, evaluate, service
from .ingest import index_images, read_excel

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
SCABALI = FIX / "Scabali_Store.xlsx"
SCABALI_IMAGES = FIX / "scabali_images"
COSMO = ROOT / "data" / "uploads" / "incoming" / "1115d03a332746758b511ccee814ef07" / "Cosmo1155.xlsx"
GOLDEN = ROOT / "tests" / "golden" / "golden_scabali.csv"

KEYS = (
    "GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY",
    "OPENAI_API_KEY", "SERPER_API_KEY", "TAVILY_API_KEY", "SERPAPI_KEY",
)

results: list[tuple[bool, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    results.append((bool(ok), name, detail))
    mark = "PASS" if ok else "FAIL"
    print(f"[{mark}] {name}" + (f" — {detail}" if detail else ""))


def open_findings(data: dict) -> list[dict]:
    return [f for f in data.get("findings") or [] if f.get("status") != "rejected"]


def sheet_values(path: Path, title: str | None = None) -> list[list]:
    wb = load_workbook(path, data_only=False)
    ws = wb[title] if title else wb[wb.sheetnames[0]]
    return [list(row) for row in ws.iter_rows(values_only=True)]


def main() -> int:
    if not SCABALI.exists() or not SCABALI_IMAGES.exists():
        print("Scabali fixtures are missing")
        return 1
    if not COSMO.exists():
        print("Cosmo workbook is missing")
        return 1

    saved = {k: os.environ.pop(k) for k in KEYS if k in os.environ}
    tmp = tempfile.TemporaryDirectory(prefix="muraqib_selftest_")
    tmp_path = Path(tmp.name)
    original_golden = evaluate.GOLDEN_DIR
    try:
        db.DB_PATH = tmp_path / "selftest.sqlite"
        db.init_db()
        service.EXPORTS = tmp_path / "exports"
        evaluate.GOLDEN_DIR = tmp_path / "golden"

        images = sorted(p for p in SCABALI_IMAGES.iterdir() if p.is_file())
        batch_id = service.create_batch(SCABALI, images)
        data = service.get_batch_summary(batch_id)
        products = data["products"]

        check("Scabali ingests all 28 products", len(products) == 28, f"{len(products)} products")
        check("Arabic name populated for all products", all(p.get("name_ar") for p in products),
              f"{sum(1 for p in products if p.get('name_ar'))}/28")
        check("Image references linked", sum(1 for p in products if p.get("image_files")) == 23,
              f"{sum(1 for p in products if p.get('image_files'))}/28")
        check("No orphan image findings", data["counts"]["by_type"].get("IMG_ORPHAN", 0) == 0)
        check("Prices resolved as numbers", all(p.get("price") is None or isinstance(p.get("price"), (int, float)) for p in products))

        # _1 / _2 suffix grouping.
        imgs_tmp = tmp_path / "suffix"
        imgs_tmp.mkdir()
        base_name = images[0].name
        stem, suffix = Path(base_name).stem, Path(base_name).suffix
        shutil.copyfile(images[0], imgs_tmp / base_name)
        shutil.copyfile(images[0], imgs_tmp / f"{stem}_1{suffix}")
        grouped = index_images([imgs_tmp / base_name, imgs_tmp / f"{stem}_1{suffix}"])
        by_sku = grouped.get("by_sku") or {}
        suffix_ok = any(len(v.get("images", [])) == 2 for v in by_sku.values()) and not any(k.endswith("_1") for k in by_sku)
        check("Suffix images grouped under base SKU", suffix_ok, f"groups={len(by_sku)}")

        analysis = service.analyze_batch(batch_id, use_ai=True, do_price=True)
        data = service.get_batch_summary(batch_id)
        findings = open_findings(data)
        not_checked = data.get("not_checked") or {}

        reasons = {r for vals in not_checked.values() for r in vals}
        check("Missing keys route to Not checked", "text_ai_no_key" in reasons or "vision_no_key" in reasons,
              ", ".join(sorted(reasons)) or "none")
        check("No fake 'unverified' from missing keys",
              not any(f.get("type") == "UNVERIFIED_BRAND" for f in findings))
        batch_skip = data.get("batch_not_checked") or []
        check("Not-checked reasons reported", bool(batch_skip) or data["counts"]["statuses"].get("Not checked", 0) > 0,
              ", ".join(batch_skip) or f"{data['counts']['statuses'].get('Not checked', 0)} products")
        raw_markers = ("Traceback", "API key", "Exception", "gsk_", "AIza")
        check("Findings contain no raw provider/error text",
              not any(any(m in (f.get("description") or "") or m in (f.get("evidence") or "") for m in raw_markers) for f in findings))
        check("Every finding has evidence and confidence",
              all(f.get("evidence") and f.get("confidence") is not None for f in findings),
              f"{len(findings)} findings")

        csv_path = service.export_findings_csv(batch_id)
        xlsx_path = service.export_batch_excel(batch_id)
        with csv_path.open(encoding="utf-8-sig", newline="") as fh:
            csv_rows = list(csv.DictReader(fh))
        wb = load_workbook(xlsx_path)
        issues = list(wb["Issues"].iter_rows(min_row=2, values_only=True))
        check("CSV and Excel match findings count", len(csv_rows) == len(findings) == len(issues),
              f"csv={len(csv_rows)} issues={len(issues)} findings={len(findings)}")
        check("CSV is UTF-8 BOM", csv_path.read_bytes()[:3] == b"\xef\xbb\xbf")

        source_sheets = load_workbook(SCABALI)
        src = [list(r) for r in source_sheets[source_sheets.sheetnames[0]].iter_rows(values_only=True)]
        out = [list(r) for r in wb[source_sheets.sheetnames[0]].iter_rows(values_only=True)]
        check("Original sheet left untouched", src == out, f"{len(src)}x{len(src[0]) if src else 0}")

        golden_saved = evaluate.save_golden(batch_id, name="selftest")
        check("Golden file saved", golden_saved.exists() and golden_saved.stat().st_size > 0, golden_saved.name)

        evaluate.GOLDEN_DIR = ROOT / "tests" / "golden"
        if GOLDEN.exists():
            report = evaluate.evaluate_batch(batch_id, GOLDEN.name)
            check("Golden recall >= 0.8", report["recall"] >= 0.8,
                  f"recall={report['recall']} precision={report['precision']} tp/fp/fn={report['tp']}/{report['fp']}/{report['fn']}")
        else:
            check("Golden recall >= 0.8", False, "golden file missing")

        # Cosmo: header at row 500, data from 501; must process without regressions.
        parsed = read_excel(COSMO)
        check("Cosmo header row detected", parsed.get("header_row") == 500, f"header_row={parsed.get('header_row')}")
        cosmo_id = service.create_batch(COSMO, [])
        service.analyze_batch(cosmo_id, use_ai=False, do_price=False)
        cosmo_data = service.get_batch_summary(cosmo_id)
        check("Cosmo ingests 655 products", len(cosmo_data["products"]) == 655, f"{len(cosmo_data['products'])} products")
        check("Cosmo products have SKUs", all(p.get("sku") for p in cosmo_data["products"]))

        static = ROOT / "app" / "static"
        html = (static / "index.html").read_text(encoding="utf-8")
        js = (static / "app.js").read_text(encoding="utf-8")
        i18n = (static / "i18n.js").read_text(encoding="utf-8")
        css = (static / "styles.css").read_text(encoding="utf-8")
        ui_ok = all([
            "Amiri" in html, 'data-theme="light"' in html, 'dir="rtl"' in html,
            "page-upload" in html and "page-progress" in html and "page-results" in html,
            "page-review" in html and "page-evaluate" in html and "page-settings" in html,
            "EventSource" in js, "/events" in js, "mappingGrid" in js, "renderProgress" in js,
            "/api/types" in js, "renderInsights" in js, "lowConfidenceList" in html and "otherPatternsList" in html,
            "export-mini" in js, "/products/" in js and "/export" in js,
            "exportAllProductsBtn" in html,
            "jar" not in i18n and "ar:" in i18n and "en:" in i18n,
            "--primary" in css and "[data-theme=\"dark\"]" in css,
            "#0066cc" in css and "--parchment" in css and "Amiri" in css,
        ])
        check("UI has upload/progress/results/review/evaluate/settings + i18n + dark + RTL + Amiri", ui_ok)

        design = ROOT / "DESIGN.md"
        config = ROOT / "opencode.json"
        config_ok = False
        if config.exists():
            try:
                cfg = json.loads(config.read_text(encoding="utf-8"))
                config_ok = cfg.get("mcp", {}).get("getdesign", {}).get("type") == "remote"
            except Exception:
                config_ok = False
        check("Design doc + getdesign MCP configured",
              design.exists() and "getdesign" in design.read_text(encoding="utf-8") and config_ok)

        leaked = []
        env_path = ROOT / ".env"
        if env_path.exists():
            for line in env_path.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    key, value = line.split("=", 1)
                    if value.strip() and key.endswith("_KEY"):
                        leaked.append(f".env:{key}")
        patterns = ("AQ.Ab8RN6", "gsk_", "AIzaSy")
        for path in ROOT.rglob("*"):
            if not path.is_file() or ".venv" in path.parts or "data" in path.parts or ".git" in path.parts:
                continue
            if path.suffix.lower() not in {".py", ".js", ".html", ".css", ".md", ".txt", ".json", ".yml", ".yaml", ".example"}:
                continue
            if path.name in (".env.example", "selftest.py"):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            if any(p in text for p in patterns):
                leaked.append(str(path.relative_to(ROOT)))
        check("No API keys written to files", not leaked, ", ".join(leaked))

        failed = [r for r in results if not r[0]]
        print()
        print(f"{len(results) - len(failed)}/{len(results)} checks passed")
        if failed:
            print("FAILED: " + "; ".join(name for _, name, _ in failed))
            return 1
        print("ACCEPTANCE CHECKLIST: PASS")
        return 0
    except Exception as exc:  # noqa: BLE001 - selftest must report failures, not tracebacks
        print(f"[FAIL] selftest crashed — {type(exc).__name__}: {exc}")
        return 1
    finally:
        evaluate.GOLDEN_DIR = original_golden
        tmp.cleanup()
        os.environ.update(saved)


if __name__ == "__main__":
    sys.exit(main())

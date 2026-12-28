from __future__ import annotations

import asyncio
from io import BytesIO

import pytest
from fastapi import HTTPException, UploadFile
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from app import template_transfer as tt


def _source_bytes(*, header_row: int = 2, data_rows=None, title: str = "Source data") -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Data"
    if header_row > 1:
        ws.cell(row=1, column=1, value=title)
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=4)
    headers = ["SKU", "Product Name", "Price", "Ignored"]
    for col, value in enumerate(headers, start=1):
        ws.cell(row=header_row, column=col, value=value)
    rows = data_rows if data_rows is not None else [
        ["00123", "Red Shoe", 25.5, "x"],
        [None, None, None, None],
        ["A-2", "Blue Hat", 10, "y"],
    ]
    for offset, row in enumerate(rows, start=1):
        for col, value in enumerate(row, start=1):
            ws.cell(row=header_row + offset, column=col, value=value)
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _template_bytes(*, header_row: int = 3, with_pattern: bool = True, with_old_rows: bool = True) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.title = "Worksheet"
    if header_row > 1:
        ws.cell(row=1, column=1, value="LYVO template")
        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=6)
        ws.cell(row=1, column=1).font = Font(bold=True, size=16)
    headers = ["sku", "title", "cost", "qty", "total", "fixed"]
    for col, value in enumerate(headers, start=1):
        cell = ws.cell(row=header_row, column=col, value=value)
        cell.font = Font(bold=True)
        cell.fill = PatternFill("solid", fgColor="DDDDDD")
    ws.column_dimensions["B"].width = 35
    if with_pattern:
        p = header_row + 1
        ws.cell(row=p, column=4, value=10)
        ws.cell(row=p, column=5, value=f"=C{p}*D{p}")
        ws.cell(row=p, column=6, value="fixed")
        ws.cell(row=p, column=3).fill = PatternFill("solid", fgColor="FFFF00")
        ws.cell(row=p, column=3).number_format = "0.00"
        ws.row_dimensions[p].height = 24
    if with_old_rows:
        ws.cell(row=header_row + 7, column=1, value="old-sku")
        ws.cell(row=header_row + 7, column=2, value="old title")
    other = wb.create_sheet("Other")
    other["A1"] = "keep me"
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()


MAPPING = [
    {"target": 1, "source": 1},
    {"target": 2, "source": 2},
    {"target": 3, "source": 3},
]


def _collect(resp) -> bytes:
    async def _run():
        chunks = []
        async for chunk in resp.body_iterator:
            chunks.append(chunk)
        return b"".join(chunks)

    return asyncio.run(_run())


def test_inspect_finds_sheets_headers_and_sample_rows():
    src = _source_bytes(header_row=2)
    tpl = _template_bytes(header_row=3)
    info = tt.inspect_transfer(src, "source.xlsx", tpl, "template.xlsx")
    s = info["source"]
    t = info["template"]
    assert s["sheets"] == ["Data"]
    assert s["sheet"] == "Data"
    assert s["suggested_header_row"] == 2
    assert s["header_row"] == 2
    assert [c["header"] for c in s["columns"]] == ["SKU", "Product Name", "Price", "Ignored"]
    assert s["columns"][0]["letter"] == "A"
    assert s["sample_rows"][1][:3] == ["SKU", "Product Name", "Price"]
    assert t["sheet"] == "Worksheet"
    assert t["suggested_header_row"] == 3
    assert t["header_row"] == 3
    assert [c["header"] for c in t["columns"]] == ["sku", "title", "cost", "qty", "total", "fixed"]
    assert t["sheets"] == ["Worksheet", "Other"]

    # Explicit sheet/header overrides are honored.
    info2 = tt.inspect_transfer(
        src, "source.xlsx", tpl, "template.xlsx",
        source_sheet="Data", source_header_row=2,
        template_sheet="Other", template_header_row=1,
    )
    assert info2["template"]["sheet"] == "Other"
    assert info2["template"]["columns"][0]["header"] == "keep me"


def test_inspect_validation_errors():
    src = _source_bytes()
    tpl = _template_bytes()
    with pytest.raises(tt.TemplateTransferError) as e:
        tt.inspect_transfer(src, "source.xls", tpl, "template.xlsx")
    assert str(e.value) == "unsupported_file"
    with pytest.raises(tt.TemplateTransferError) as e:
        tt.inspect_transfer(b"", "source.xlsx", tpl, "template.xlsx")
    assert str(e.value) == "empty_file"
    with pytest.raises(tt.TemplateTransferError) as e:
        tt.inspect_transfer(b"not a zip", "source.xlsx", tpl, "template.xlsx")
    assert str(e.value) == "invalid_workbook"
    with pytest.raises(tt.TemplateTransferError) as e:
        tt.inspect_transfer(src, "source.xlsx", tpl, "template.xlsx", source_sheet="Missing")
    assert str(e.value) == "sheet_not_found"
    with pytest.raises(tt.TemplateTransferError) as e:
        tt.inspect_transfer(src, "source.xlsx", tpl, "template.xlsx", source_header_row="abc")
    assert str(e.value) == "invalid_header_row"
    with pytest.raises(tt.TemplateTransferError) as e:
        tt.inspect_transfer(src, "source.xlsx", tpl, "template.xlsx", source_header_row=0)
    assert str(e.value) == "invalid_header_row"


def test_preview_transfers_rows_and_fills_template_defaults():
    src = _source_bytes(header_row=2)
    tpl = _template_bytes(header_row=3)
    prev = tt.preview_transfer(
        src, "source.xlsx", tpl, "template.xlsx",
        source_header_row=2, template_header_row=3, mapping=MAPPING,
    )
    assert prev["source"]["sheet"] == "Data"
    assert prev["template"]["sheet"] == "Worksheet"
    assert prev["source_rows"] == 2
    assert prev["mapped_columns"] == 3
    assert prev["template_columns"] == 6
    assert prev["warnings"] == []
    assert len(prev["rows"]) == 2
    assert prev["rows"][0] == ["00123", "Red Shoe", 25.5, 10, "=C4*D4", "fixed"]
    assert prev["rows"][1] == ["A-2", "Blue Hat", 10, 10, "=C5*D5", "fixed"]
    assert prev["headers"] == ["sku", "title", "cost", "qty", "total", "fixed"]

    # Mapping accepts a JSON string and a dict; one source can feed multiple targets.
    prev2 = tt.preview_transfer(
        src, "source.xlsx", tpl, "template.xlsx",
        source_header_row=2, template_header_row=3,
        mapping='{"1": 1, "2": 2, "3": 3, "6": "2"}',
    )
    assert prev2["rows"][0][5] == "Red Shoe"
    assert prev2["rows"][1][5] == "Blue Hat"


def test_preview_empty_source_reports_warning():
    src = _source_bytes(header_row=1, data_rows=[])
    tpl = _template_bytes()
    prev = tt.preview_transfer(
        src, "source.xlsx", tpl, "template.xlsx",
        source_header_row=1, template_header_row=3, mapping=MAPPING,
    )
    assert prev["source_rows"] == 0
    assert prev["rows"] == []
    assert "source_empty" in prev["warnings"]


def test_export_preserves_template_layout_formulas_and_values():
    src = _source_bytes(header_row=2)
    tpl = _template_bytes(header_row=3, with_pattern=True, with_old_rows=True)
    data, meta = tt.export_transfer(
        src, "source.xlsx", tpl, "template.xlsx",
        source_header_row=2, template_header_row=3, mapping=MAPPING,
    )
    assert meta["rows_written"] == 2
    assert meta["skipped_empty"] == 1
    assert meta["mapped_columns"] == 3
    assert meta["template_sheet"] == "Worksheet"

    wb = load_workbook(BytesIO(data), data_only=False)
    try:
        assert wb.sheetnames == ["Worksheet", "Other"]
        ws = wb["Worksheet"]
        # Title + merged range, header styles, column widths, extra sheet.
        assert ws["A1"].value == "LYVO template"
        assert "A1:F1" in [str(r) for r in ws.merged_cells.ranges]
        assert ws["A1"].font.bold is True
        assert ws["A3"].font.bold is True
        assert ws["A3"].fill.fgColor.rgb.endswith("DDDDDD")
        assert ws.column_dimensions["B"].width == 35
        assert wb["Other"]["A1"].value == "keep me"

        # Header row kept, data starts directly under it.
        assert [ws.cell(row=3, column=c).value for c in range(1, 7)] == [
            "sku", "title", "cost", "qty", "total", "fixed"
        ]
        # Leading-zero SKU stays a string.
        assert ws["A4"].value == "00123"
        assert isinstance(ws["A4"].value, str)
        assert [ws.cell(row=4, column=c).value for c in range(1, 7)] == [
            "00123", "Red Shoe", 25.5, 10, "=C4*D4", "fixed"
        ]
        assert [ws.cell(row=5, column=c).value for c in range(1, 7)] == [
            "A-2", "Blue Hat", 10, 10, "=C5*D5", "fixed"
        ]
        # Styles from the pattern row copied to every output row.
        assert ws["C4"].fill.fgColor.rgb.endswith("FFFF00")
        assert ws["C5"].fill.fgColor.rgb.endswith("FFFF00")
        assert ws["C4"].number_format == "0.00"
        assert ws["C5"].number_format == "0.00"
        assert ws.row_dimensions[4].height == 24
        assert ws.row_dimensions[5].height == 24
        # Old rows below the data were removed/cleared.
        for r in range(6, 12):
            assert ws.cell(row=r, column=1).value is None
            assert ws.cell(row=r, column=2).value is None
    finally:
        wb.close()


def test_export_works_without_pattern_row_and_with_custom_header_row():
    src = _source_bytes(header_row=1, data_rows=[
        ["S-1", "One", 5, ""],
        ["S-2", "Two", 6, ""],
        ["S-3", "Three", 7, ""],
    ])
    tpl = _template_bytes(header_row=1, with_pattern=False, with_old_rows=False)
    data, meta = tt.export_transfer(
        src, "source.xlsx", tpl, "template.xlsx",
        source_header_row=1, template_header_row=1, mapping=MAPPING,
    )
    assert meta["rows_written"] == 3
    wb = load_workbook(BytesIO(data), data_only=False)
    try:
        ws = wb["Worksheet"]
        assert [ws.cell(row=r, column=1).value for r in range(2, 5)] == ["S-1", "S-2", "S-3"]
        assert [ws.cell(row=r, column=3).value for r in range(2, 5)] == [5, 6, 7]
        assert ws["A1"].value == "sku"
        assert ws["A1"].font.bold is True
        # Unmapped columns stay empty when the template has no pattern row.
        assert ws.cell(row=2, column=4).value is None
        assert ws.cell(row=2, column=5).value is None
        assert ws.cell(row=2, column=6).value is None
    finally:
        wb.close()


def test_export_validation_errors():
    src = _source_bytes()
    tpl = _template_bytes()
    with pytest.raises(tt.TemplateTransferError) as e:
        tt.export_transfer(src, "source.xlsx", tpl, "template.xlsx", source_header_row=2, template_header_row=3, mapping=[])
    assert str(e.value) == "no_mapping"
    with pytest.raises(tt.TemplateTransferError) as e:
        tt.export_transfer(src, "source.xlsx", tpl, "template.xlsx", source_header_row=2, template_header_row=3,
                           mapping=[{"target": 99, "source": 1}])
    assert str(e.value) == "invalid_mapping"
    with pytest.raises(tt.TemplateTransferError) as e:
        tt.export_transfer(src, "source.xlsx", tpl, "template.xlsx", source_header_row=2, template_header_row=3,
                           mapping=[{"target": 1, "source": 1}, {"target": 1, "source": 2}])
    assert str(e.value) == "invalid_mapping"
    with pytest.raises(tt.TemplateTransferError) as e:
        tt.export_transfer(src, "source.xlsx", tpl, "template.xlsx", source_header_row=2, template_header_row=3,
                           mapping=[{"target": 1, "source": 99}])
    assert str(e.value) == "invalid_mapping"
    with pytest.raises(tt.TemplateTransferError) as e:
        tt.export_transfer(src, "source.xlsx", tpl, "template.xlsx", source_header_row=2, template_header_row=3,
                           mapping="not json")
    assert str(e.value) == "invalid_mapping"

    empty_src = _source_bytes(header_row=1, data_rows=[])
    with pytest.raises(tt.TemplateTransferError) as e:
        tt.export_transfer(empty_src, "source.xlsx", tpl, "template.xlsx", source_header_row=1, template_header_row=3, mapping=MAPPING)
    assert str(e.value) == "no_source_rows"

    with pytest.raises(tt.TemplateTransferError) as e:
        tt.export_transfer(src, "source.xlsx", tpl, "template.xlsx", source_sheet="Nope", source_header_row=2,
                           template_header_row=3, mapping=MAPPING)
    assert str(e.value) == "sheet_not_found"


def test_presets_roundtrip_and_api(tmp_db):
    import app.main as main

    assert main.template_transfer_presets_list_api() == {"presets": []}
    entries = [
        {"target_header": "sku", "target_index": 1, "source_header": "SKU", "source_index": 1},
        {"target_header": "title", "target_index": 2, "source_header": "Product Name", "source_index": 2},
    ]
    saved = main.template_transfer_presets_save_api({
        "name": "LYVO",
        "template_headers": ["sku", "title"],
        "entries": entries,
    })
    assert saved["id"] > 0
    assert saved["name"] == "LYVO"
    assert len(saved["entries"]) == 2

    # Same name (case-insensitive) updates the existing preset.
    updated = main.template_transfer_presets_save_api({
        "name": "lyvo",
        "template_headers": ["sku", "title"],
        "entries": entries[:1],
    })
    assert updated["id"] == saved["id"]
    assert len(updated["entries"]) == 1
    listed = main.template_transfer_presets_list_api()["presets"]
    assert len(listed) == 1
    assert listed[0]["name"] == "lyvo"

    second = main.template_transfer_presets_save_api({
        "name": "Other template",
        "entries": entries,
    })
    assert second["id"] != saved["id"]
    assert len(main.template_transfer_presets_list_api()["presets"]) == 2

    assert main.template_transfer_presets_delete_api(saved["id"]) == {"deleted": saved["id"]}
    with pytest.raises(HTTPException) as e:
        main.template_transfer_presets_delete_api(saved["id"])
    assert e.value.status_code == 404

    with pytest.raises(HTTPException) as e:
        main.template_transfer_presets_save_api({"name": "", "entries": entries})
    assert e.value.status_code == 400 and e.value.detail == "preset_name_required"
    with pytest.raises(HTTPException) as e:
        main.template_transfer_presets_save_api({"name": "X", "entries": []})
    assert e.value.status_code == 400 and e.value.detail == "no_mapping"


def test_template_transfer_api_endpoints(tmp_db):
    import app.main as main

    src = _source_bytes(header_row=2)
    tpl = _template_bytes(header_row=3)

    def upload(name: str, data: bytes) -> UploadFile:
        return UploadFile(BytesIO(data), filename=name)

    info = asyncio.run(main.template_transfer_inspect_api(
        source_file=upload("source.xlsx", src),
        template_file=upload("template.xlsx", tpl),
        source_sheet="",
        source_header_row="",
        template_sheet="",
        template_header_row="",
    ))
    assert info["source"]["sheet"] == "Data"
    assert info["template"]["header_row"] == 3

    prev = asyncio.run(main.template_transfer_preview_api(
        source_file=upload("source.xlsx", src),
        template_file=upload("template.xlsx", tpl),
        source_sheet="Data",
        template_sheet="Worksheet",
        source_header_row="2",
        template_header_row="3",
        mapping='[{"target":1,"source":1},{"target":2,"source":2},{"target":3,"source":3}]',
        preview_limit=15,
    ))
    assert prev["source_rows"] == 2
    assert prev["rows"][0][:3] == ["00123", "Red Shoe", 25.5]

    resp = asyncio.run(main.template_transfer_export_api(
        source_file=upload("source.xlsx", src),
        template_file=upload("template.xlsx", tpl),
        source_sheet="Data",
        template_sheet="Worksheet",
        source_header_row="2",
        template_header_row="3",
        mapping='[{"target":1,"source":1},{"target":2,"source":2},{"target":3,"source":3}]',
    ))
    assert resp.media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert "template_transfer.xlsx" in resp.headers["content-disposition"]
    wb = load_workbook(BytesIO(_collect(resp)), data_only=False)
    try:
        ws = wb["Worksheet"]
        assert ws["A4"].value == "00123"
        assert ws["B5"].value == "Blue Hat"
        assert ws["E5"].value == "=C5*D5"
    finally:
        wb.close()

    with pytest.raises(HTTPException) as e:
        asyncio.run(main.template_transfer_inspect_api(
            source_file=upload("source.xls", src),
            template_file=upload("template.xlsx", tpl),
            source_sheet="", source_header_row="", template_sheet="", template_header_row="",
        ))
    assert e.value.status_code == 400 and e.value.detail == "unsupported_file"

    with pytest.raises(HTTPException) as e:
        asyncio.run(main.template_transfer_preview_api(
            source_file=upload("source.xlsx", src),
            template_file=upload("template.xlsx", tpl),
            source_sheet="Data",
            template_sheet="Worksheet",
            source_header_row="2",
            template_header_row="3",
            mapping="[]",
            preview_limit=15,
        ))
    assert e.value.status_code == 400 and e.value.detail == "no_mapping"

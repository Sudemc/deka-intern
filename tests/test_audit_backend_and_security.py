"""Regression tests for Backend API, Security, SQLite Store, PDF Renderer, Excel Report, and Frontend safety."""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import MagicMock, patch
import openpyxl
import pytest
from starlette.testclient import TestClient

from bom_enricher.comparison import load_rulebook
from bom_enricher.component_store import ComponentStore
from bom_enricher.datasheet_analyzer import (
    DatasheetAnalysisResult,
    PropertyMapping,
    generate_datasheet_excel_report,
)
from bom_enricher.web import app


@pytest.fixture(scope="module")
def rulebook():
    return load_rulebook(Path("data/rules.xlsx"))


def test_component_store_security_like_escape_fuzzy_delete_and_verify(tmp_path: Path, rulebook):
    store = ComponentStore(tmp_path / "sec.db")
    store.upsert(
        part_number="39-28-1023",
        material_type="CON",
        specs={"mounting": "TH", "pitch": "4.2mm", "pin_number": "2 pin", "manufacturer": "Molex"},
        erp_code="CONTAEA30220007-MO",
        suggested_description="TH Molex 2 pin",
        rich_description="TH Molex 2 pin",
        confidence=1.0,
        source="verified_human",
        is_verified=True,
        notes="Initial note",
    )

    # 1. Parenthetical wrapper delete MUST NOT delete the inner Golden Record!
    assert store.delete("CUST-001 (39281023)") is False
    assert store.get("39-28-1023") is not None

    # 2. Upsert with parenthetical wrapper MUST NOT corrupt existing compact_pn
    store.upsert(
        part_number="CUST-001 (39281023)",
        material_type="CON",
        specs={"mounting": "TH"},
        erp_code="WRONG",
        suggested_description="Wrong",
        rich_description="Wrong",
        confidence=0.9,
        source="pdf_analysis",
        is_verified=False,
    )
    assert store.get("39281023") is not None
    assert store.get("39-28-1023").erp_code == "CONTAEA30220007-MO"

    # 3. LIKE wildcard '%' in search must be escaped (searching '1%' must not match '39-28-1023')
    assert store.search("1%") == []

    # 4. verify_and_save must recompute manufacturer_code when manufacturer changes, clear notes, and include sort_no
    verified = store.verify_and_save(
        part_number="RC0603FR-0710KL",
        material_type="RES",
        specs={
            "mounting": "SMD",
            "package": "0603",
            "resistance_str": "10k",
            "tolerance": "1%",
            "wattage": "1/10W",
            "manufacturer": "Samsung",
            "composition": "Thick Film",
            "special_def": "General",
            "manufacturer_code": "YG",  # stale old code!
        },
        rulebook=rulebook,
        notes="First note",
    )
    assert verified["erp_code"].endswith("-SS"), f"Stale manufacturer_code was not updated: {verified['erp_code']}"
    assert all("sort_no" in p for p in verified["properties"])

    # Clearing notes to "" must persist ""
    verified_cleared = store.verify_and_save(
        part_number="RC0603FR-0710KL",
        material_type="RES",
        specs=verified["specs"],
        rulebook=rulebook,
        notes="",
    )
    assert verified_cleared["notes"] == ""


def test_excel_report_sanitizes_formulas_and_control_chars(tmp_path: Path):
    analysis = DatasheetAnalysisResult(
        filename="=CMD|' /C calc'!A0.pdf",
        part_number="+HYPERLINK(\"http://evil\")\x0c\x00",
        material_type="RES",
        material_type_name="Direnç (RES)",
        inferred_mounting="SMD",
        confidence=0.95,
        suggested_description="-40°C ~ +125°C\x07",
        rich_description="@SUM(A1:A2)",
        suggested_erp_code="RESSS21002FC8GN-YG",
        page_count=1,
        analyzed_pages=[1],
        properties=[
            PropertyMapping(
                attribute_name="Resistance",
                sort_no=30,
                extracted_value="=1+1\x0c",
                matched_erp_value="10k,",
                erp_code="1002",
                prefix="",
                status="TAM EŞLEŞTİ",
            )
        ],
        summary_text="Test",
        error=None,
    )
    out = tmp_path / "safe_report.xlsx"
    generate_datasheet_excel_report([analysis], out)
    wb = openpyxl.load_workbook(out, data_only=False)
    try:
        ws1 = wb.worksheets[0]
        row2 = [cell.value for cell in ws1[2]]
        # No cell may start with raw formula trigger '=' / '+' / '-' / '@'
        for val in row2:
            if isinstance(val, str):
                assert not val.startswith(("=", "+", "-", "@")), f"Unsanitized Excel formula cell: {val!r}"
                assert "\x0c" not in val and "\x00" not in val and "\x07" not in val
    finally:
        wb.close()


def test_web_api_validation_and_security(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DEKA_COMPONENT_DB", str(tmp_path / "api_sec.db"))
    client = TestClient(app)

    # 1. Invalid magic bytes renamed to .pdf MUST be rejected with 400
    r_fake_pdf = client.post(
        "/api/datasheet-analyze",
        files=[("datasheet_files", ("fake.pdf", b"NOT A REAL PDF FILE", "application/pdf"))],
    )
    assert r_fake_pdf.status_code == 400

    # 2. 0-byte PDF upload MUST return 400
    r_empty_pdf = client.post(
        "/api/datasheet-analyze",
        files=[("datasheet_files", ("empty.pdf", b"", "application/pdf"))],
    )
    assert r_empty_pdf.status_code == 400

    # 3. Non-dict part_numbers_json MUST return 400 (not 422/500 AttributeError)
    r_bad_json = client.post(
        "/api/datasheet-analyze",
        data={"part_number": "RC0603FR-0710KL", "part_numbers_json": "[]"},
    )
    assert r_bad_json.status_code == 400

    # 4. Batch MPN comma split MUST split JEDEC '1N4148W' AND preserve parenthetical 'TLP293(BL-TPL,E)'
    with patch("bom_enricher.providers.PublicDistributorWebResolver.lookup_part", return_value=None):
        r_jedec = client.post(
            "/api/datasheet-analyze",
            data={"part_number": "RC0603FR-0710KL, 1N4148W"},
        )
        assert r_jedec.status_code == 200
        assert r_jedec.json()["count"] == 2
        pns = [a["part_number"] for a in r_jedec.json()["analyses"]]
        assert "1N4148W" in pns

        r_paren = client.post(
            "/api/datasheet-analyze",
            data={"part_number": "TLP293(BL-TPL,E)"},
        )
        assert r_paren.status_code == 200
        assert r_paren.json()["count"] == 1

    # 5. POST /api/components/verify with null / int specs MUST NOT crash 500, and BİLİNMİYOR must return 400
    r_verify_types = client.post(
        "/api/components/verify",
        json={"part_number": "TEST-TYPE-1", "material_type": "RES", "specs": {"mounting": None, "package": 603}},
    )
    assert r_verify_types.status_code == 400
    assert "eksik" in r_verify_types.json()["detail"]
    valid = client.post("/api/components/verify", json={
        "part_number": "TEST-TYPE-1", "material_type": "RES",
        "specs": {"mounting": "SMD", "package": "0603", "resistance_str": "10k",
                  "manufacturer": "Samsung", "tolerance": "1%", "wattage": "1/10W",
                  "composition": "Thick Film", "special_def": "General", "extra": 603, "empty": None},
    })
    assert valid.status_code == 200
    assert valid.json()["component"]["specs"]["extra"] == "603"
    assert "empty" not in valid.json()["component"]["specs"]

    r_verify_unknown = client.post(
        "/api/components/verify",
        json={"part_number": "TEST-UNK", "material_type": "bilinmiyor", "specs": {}},
    )
    assert r_verify_unknown.status_code == 400

    # 6. Query-param DELETE /api/components?part_number=... handles slashes cleanly & returns 404 on miss
    client.post(
        "/api/components/verify",
        json={"part_number": "LM358/NOPB", "material_type": "AMP",
              "specs": {"mounting": "SMD", "package": "SOIC-8", "manufacturer": "Texas Instruments"}},
    )
    r_del_q = client.delete("/api/components", params={"part_number": "LM358/NOPB"})
    assert r_del_q.status_code == 200
    assert r_del_q.json()["deleted"] is True

    r_del_miss = client.delete("/api/components", params={"part_number": "DOES-NOT-EXIST"})
    assert r_del_miss.status_code == 404

    # 7. GET /api/system/status reports public_web_resolver and security headers exist
    r_status = client.get("/api/system/status")
    assert r_status.status_code == 200
    assert r_status.headers.get("x-content-type-options") == "nosniff"
    assert r_status.json()["distributor_apis"]["public_web"]["configured"] is True

    # 8. Windows drive-letter path traversal in /api/compare MUST NOT write outside temp dir
    evil_wb = io.BytesIO()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Part Number", "Description", "Reference", "Qty"])
    ws.append(["RC0603FR-0710KL", "10K", "R1", 1])
    wb.save(evil_wb)
    wb_bytes = evil_wb.getvalue()

    erp_wb = io.BytesIO()
    wb2 = openpyxl.Workbook()
    ws2 = wb2.active
    ws2.append(["Part Number", "Description", "Reference", "Qty", "Mounting"])
    ws2.append(["RC0603FR-0710KL", "10K", "R1", 1, "SMD"])
    wb2.save(erp_wb)
    erp_bytes = erp_wb.getvalue()

    r_trav = client.post(
        "/api/compare",
        files=[
            ("customer_files", ("C:/evil_sub/bom.xlsx", wb_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
            ("customer_files", ("bom.xlsx", wb_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
            ("erp_file", ("erp.xlsx", erp_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
        ],
    )
    assert r_trav.status_code == 200
    assert not Path("C:/_evil_sub_bom.xlsx").exists()

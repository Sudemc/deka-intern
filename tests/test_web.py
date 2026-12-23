import asyncio

import httpx
from openpyxl import Workbook, load_workbook
import pytest
from starlette.testclient import TestClient

from bom_enricher.web import analyze_single_datasheet, app

_skip_datasheet = pytest.mark.skipif(
    analyze_single_datasheet is None,
    reason="Datasheet analyzer module is not installed on the portal-bom-comparison branch",
)


@pytest.fixture
def client():
    return TestClient(app)


def _request(method, url, **kwargs):
    async def send():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            return await client.request(method, url, **kwargs)

    return asyncio.run(send())


def _workbook_bytes(*args):
    import io
    if len(args) == 3:
        sheet_name, headers, rows = args
        wb = Workbook()
        ws = wb.active
        ws.title = sheet_name
        ws.append(headers)
        for row in rows:
            ws.append(row)
        buf = io.BytesIO()
        wb.save(buf)
        wb.close()
        return buf.getvalue()
    elif len(args) == 5:
        tmp_path, filename, sheet_name, headers, rows = args
        path = tmp_path / filename
        workbook = Workbook()
        sheet = workbook.active
        sheet.title = sheet_name
        sheet.append(headers)
        for row in rows:
            sheet.append(row)
        workbook.save(path)
        workbook.close()
        return path.read_bytes()
    raise ValueError(f"Unexpected number of arguments to _workbook_bytes: {len(args)}")


def _files(tmp_path):
    return {
        "customer_file": (
            "BOM_Malzeme_Listesi.xlsx",
            _workbook_bytes(tmp_path, "customer.xlsx", "BOM", ["Part Number", "Value"], [["C-1", "1uF 50V"]]),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        "erp_file": (
            "Kitap1.xlsx",
            _workbook_bytes(tmp_path, "erp.xlsx", "ERP", ["Part Number", "Description", "TH/SMD"], [["C-1", "1uF 25V", "S"]]),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
        "rules_file": (
            "Malzeme_Tipleri.xlsx",
            _workbook_bytes(
                tmp_path,
                "rules.xlsx",
                "BİRLEŞTİRİLMİŞ",
                ["MALZEME TİPİ", "ÖZELLİK (ATTRIBUTE)", "ÖZELLİK AÇIKLAMASI", "VALUE", "VALUE AÇIKLAMASI", "LANGU", "SIRALAMA (SORTNO)", "PREFIX", "SUFFIX"],
                [
                    ["CAP", 1, "Mounting", "S", "SMD", "T", 0, "CAP", None],
                    ["CAP", 1, "Mounting", "T", "TH", "T", 0, "CAP", None],
                    ["CAP", 105, "Package Capacitor", "S3", "0805 Package,", "T", 10, None, None],
                    ["CAP", 16, "Value Capacitors", "A1", "1uF,", "T", 20, None, None],
                    ["CAP", 10, "Voltage", "B9", "25V,", "T", 30, None, None],
                    ["CAP", 10, "Voltage", "C7", "50V,", "T", 30, None, None],
                ],
            ),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ),
    }


def test_web_serves_comparison_interface_and_health_endpoint():
    page = _request("GET", "/")
    health = _request("GET", "/api/health")

    assert page.status_code == 200
    assert "Müşteri BOM dosyası" in page.text
    assert "ERP malzeme dosyası" in page.text
    assert "dış API kullanılmadı" in page.text
    assert health.json() == {"status": "ok", "service": "bom-comparison"}


def test_web_compares_three_files_and_returns_report_download(tmp_path):
    response = _request("POST", "/api/compare", files=_files(tmp_path))

    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["row_count"] == 1
    assert payload["issue_count"] == 1
    assert "Açıklama Çelişkisi" in payload["rows"][0]["Hata/Uyarı Durumu"]
    downloaded = _request("GET", payload["download_url"])
    assert downloaded.status_code == 200
    assert downloaded.content.startswith(b"PK")
    output = tmp_path / "downloaded.xlsx"
    output.write_bytes(downloaded.content)
    workbook = load_workbook(output, read_only=True, data_only=True)
    try:
        assert workbook.sheetnames == ["Karşılaştırma Raporu"]
        assert workbook.active.max_row == 2
    finally:
        workbook.close()


def test_web_rejects_non_xlsx_upload(tmp_path):
    files = _files(tmp_path)
    files["customer_file"] = ("parts.txt", b"part,description", "text/plain")

    response = _request("POST", "/api/compare", files=files)

    assert response.status_code == 400
    assert ".xlsx" in response.json()["detail"]


def test_web_reports_malformed_xlsx_without_server_error(tmp_path):
    files = _files(tmp_path)
    files["rules_file"] = ("rules.xlsx", b"not an Excel workbook", "application/octet-stream")

    response = _request("POST", "/api/compare", files=files)

    assert response.status_code == 422


def test_web_compares_two_files_using_embedded_default_rules(tmp_path):
    files = _files(tmp_path)
    del files["rules_file"]  # Only customer and ERP uploaded

    response = _request("POST", "/api/compare", files=files)

    assert response.status_code == 200, response.text
    payload = response.json()
    assert "download_url" in payload
    assert payload["total_part_count"] >= 1


def test_web_compares_multiple_customer_files(tmp_path):
    bytes_tr1 = _workbook_bytes(
        tmp_path, "TR1.xlsx", "BOM",
        ["Part Number", "Value", "Part", "Qty"],
        [["AC0603KRX7R9BB104", "100nF 50V", "C1, C2, C3, C4", 4]],
    )
    bytes_st1 = _workbook_bytes(
        tmp_path, "ST1.xlsx", "BOM",
        ["Part Number", "Value", "Part", "Qty"],
        [["AC0603KRX7R9BB104", "100nF 50V", "C5, C6", 2]],
    )
    bytes_erp = _workbook_bytes(
        tmp_path, "erp.xlsx", "ERP",
        ["Part Number", "Description", "Part", "Qty", "TH/SMD"],
        [["AC0603KRX7R9BB104", "100nF 50V", "TR1_C1, TR1_C2, TR1_C3, TR1_C4, ST1_C5, ST1_C6", 6, "SMD"]],
    )

    mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    multipart = [
        ("customer_files", ("TR1.xlsx", bytes_tr1, mime)),
        ("customer_files", ("ST1.xlsx", bytes_st1, mime)),
        ("erp_file", ("erp.xlsx", bytes_erp, mime)),
    ]

    response = _request("POST", "/api/compare", files=multipart)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["total_part_count"] == 1
    assert str(payload["rows"][0]["Müşteri Qty"]) == "6"
    assert str(payload["rows"][0]["ERP Qty"]) == "6"
    assert payload["clean_count"] == 1


@_skip_datasheet
def test_web_datasheet_analyze_with_rules_upload(tmp_path):
    from reportlab.lib.pagesizes import letter
    from reportlab.pdfgen import canvas as rl_canvas
    import io

    # Create synthetic PDF
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=letter)
    c.drawString(100, 750, "SAMSUNG ELECTRONICS MULTILAYER CAPACITOR")
    c.drawString(100, 730, "Part Number: CL21B104KBCNNNC")
    c.drawString(100, 710, "SMD 0805 100nF 50V X7R 10%")
    c.save()
    pdf_bytes = buf.getvalue()

    rules_bytes = _files(tmp_path)["rules_file"][1]

    multipart = [
        ("datasheet_files", ("CL21B104KBCNNNC.pdf", pdf_bytes, "application/pdf")),
        ("rules_file", ("Malzeme_Tipleri.xlsx", rules_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
    ]

    response = _request("POST", "/api/datasheet-analyze", files=multipart)
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["count"] == 1
    analysis = data["analyses"][0]
    assert analysis["part_number"] == "CL21B104KBCNNNC"
    assert analysis["material_type"] == "CAP"
    assert analysis["inferred_mounting"] == "SMD"
    assert "0805 Package" in analysis["suggested_description"]

    # Download report
    downloaded = _request("GET", data["download_url"])
    assert downloaded.status_code == 200
    assert downloaded.content.startswith(b"PK")


@_skip_datasheet
def test_web_datasheet_analyze_rejects_non_pdf(tmp_path):
    rules_bytes = _files(tmp_path)["rules_file"][1]
    multipart = [
        ("datasheet_files", ("document.txt", b"plain text", "text/plain")),
        ("rules_file", ("Malzeme_Tipleri.xlsx", rules_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
    ]
    response = _request("POST", "/api/datasheet-analyze", files=multipart)
    assert response.status_code == 400
    assert "PDF" in response.json()["detail"]


@_skip_datasheet
def test_datasheet_analyze_api_returns_analysis_method(client):
    from reportlab.pdfgen import canvas
    import io
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(100, 750, "Test Resistor 10k 0805")
    c.save()
    pdf_bytes = buf.getvalue()

    response = client.post(
        "/api/datasheet-analyze",
        files={"file": ("test.pdf", pdf_bytes, "application/pdf")},
        data={"part_number": "RC0805FR-0710KL", "material_type": "RES"}
    )
    assert response.status_code == 200
    data = response.json()
    assert "analysis_method" in data
    assert data["material_type"] == "RES"


@_skip_datasheet
def test_datasheet_analyze_api_works_with_missing_default_rules(client, monkeypatch, tmp_path):
    from reportlab.pdfgen import canvas
    import io
    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(100, 750, "Test Resistor 10k 0805")
    c.save()
    pdf_bytes = buf.getvalue()

    monkeypatch.setattr("bom_enricher.web.DEFAULT_RULES_PATH", tmp_path / "nonexistent_rules.xlsx")

    response = client.post(
        "/api/datasheet-analyze",
        files={"file": ("test.pdf", pdf_bytes, "application/pdf")},
        data={"part_number": "   RC0805FR-0710KL   ", "material_type": "   "}
    )
    assert response.status_code == 200
    data = response.json()
    assert "analysis_method" in data
    assert data["analysis_method"] == "fast_path"
    assert data["material_type"] == "RES"
 
 
def test_web_compares_dnp_items_and_returns_info_count(tmp_path):
    cust_bytes = _workbook_bytes(
        tmp_path, "cust_dnp.xlsx", "BOM",
        ["Parça", "FULL", "MIKTAR", "DTSIS KODU", "ÜRETİCİ KODU", "REFERANS", "DEĞER", "KILIF", "MontajTipi"],
        [
            [1, "+", 2, "H0101", "MBR0540", "D13,D15", "MBR0540", "SOD123", "SMD"],
            [2, "DNP", 1, None, None, "ANT1", "GPS ANTENNA", "DUMMY", "MECH"],
        ]
    )
    erp_bytes = _workbook_bytes(
        tmp_path, "erp_dnp.xlsx", "ERP",
        ["Part Number", "Description", "Part", "Qty"],
        [["H0101", "MBR0540", "D13, D15", 2]]
    )
    files = {
        "customer_file": ("cust_dnp.xlsx", cust_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
        "erp_file": ("erp_dnp.xlsx", erp_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    }
    response = _request("POST", "/api/compare", files=files)
    assert response.status_code == 200
    data = response.json()
    assert data["row_count"] == 2
    assert data["clean_count"] == 1
    assert data["info_count"] == 1
    assert data["warning_count"] == 0
    assert data["error_count"] == 0


def test_llm_health_endpoint(client):
    from unittest.mock import MagicMock, patch

    # Test online
    with patch("bom_enricher.web.VisionLLMClient") as mock_vlm_cls:
        mock_instance = MagicMock()
        mock_instance.is_available.return_value = True
        mock_vlm_cls.return_value = mock_instance

        resp = client.get("/api/health/llm")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "online"
        assert data["text_model"] == "llama3.2:3b"
        assert data["vision_model"] == "moondream:latest"
        assert data["host"] == "http://127.0.0.1:11434"

    # Test offline
    with patch("bom_enricher.web.VisionLLMClient") as mock_vlm_cls:
        mock_instance = MagicMock()
        mock_instance.is_available.return_value = False
        mock_vlm_cls.return_value = mock_instance

        resp = client.get("/api/health/llm")
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "offline"
        assert data["text_model"] == "llama3.2:3b"
        assert data["vision_model"] == "moondream:latest"
        assert data["host"] == "http://127.0.0.1:11434"


@_skip_datasheet
def test_datasheet_analyze_includes_llm_arbitration_trace(client):
    from reportlab.pdfgen import canvas
    import io

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(100, 750, "Header Connector Male 2.54mm 10-pin")
    c.save()
    pdf_bytes = buf.getvalue()

    response = client.post(
        "/api/datasheet-analyze",
        files={"file": ("connector.pdf", pdf_bytes, "application/pdf")},
        data={"part_number": "CONN-HEADER-10P", "material_type": "CON"},
    )
    assert response.status_code == 200
    data = response.json()
    assert "analyses" in data
    assert len(data["analyses"]) >= 1
    item = data["analyses"][0]
    assert "llm_status" in item
    assert "llm_trace" in item
    assert "llm_specs" in item
    assert "regex_specs" in item
    assert isinstance(item["llm_trace"], list)
    assert isinstance(item["llm_specs"], dict)
    assert isinstance(item["regex_specs"], dict)


def test_index_html_contains_llm_accordion_template():
    page = _request("GET", "/")
    assert page.status_code == 200
    assert "llm-trace-accordion" in page.text
    assert "Yapay Zeka (LLM) & Karar Geçmişi" in page.text
    assert "llm-trace-summary" in page.text
    assert "LLM Aktif (Doğrulandı)" not in page.text
    assert "LLM kullanıldı" in page.text
    assert "LLM kullanılmadı" in page.text
    assert "⏱️ Zaman Aşımı" in page.text
    assert "🟡 Ollama Kapalı (Deterministik Mod)" in page.text
    assert "(Tıklayarak inceleyin)" in page.text
    assert "llm-trace-content" in page.text
    assert "llm-table" in page.text
    assert "Regex Değeri" in page.text
    assert "LLM Değeri" in page.text
    assert "Nihai Değer" in page.text
    assert "Kaynak" in page.text
    assert "Açıklama" in page.text
    assert "Regex Parametreleri" in page.text
    assert "LLM Parametreleri" in page.text


def test_index_html_renders_reference_columns_and_metric_filters():
    page = _request("GET", "/")
    assert page.status_code == 200
    assert "Kaynak Kart / BOM" in page.text
    assert "Müşteri Referans" in page.text
    assert "ERP Referans" in page.text
    assert 'data-status-filter="ALL"' in page.text
    assert 'data-status-filter="HATA"' in page.text
    assert 'data-status-filter="UYARI"' in page.text
    assert 'data-status-filter="INFO"' in page.text
    assert 'data-status-filter="UYGUN"' in page.text
    assert 'onclick="removePdf(' not in page.text
    assert 'onclick="copyText(' not in page.text



def test_web_handles_csv_upload_and_corrupted_zip_without_500():
    client = TestClient(app)
    csv_cust = b"Part Number,Description,Reference,Qty\nRC0402FR-0710KL,10K,R1,1\n"
    erp_bytes = _workbook_bytes("ERP", ["Part Number", "Description", "Reference", "Qty", "Mounting"], [
        ["RC0402FR-0710KL", "10K SMD", "R1", 1, "SMD"],
    ])
    resp = client.post(
        "/api/compare",
        files=[
            ("customer_files", ("cust.csv", csv_cust, "text/csv")),
            ("erp_file", ("erp.xlsx", erp_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
        ],
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["clean_count"] == 1


@_skip_datasheet
def test_web_datasheet_analyze_rejects_oversized_pdf(monkeypatch):
    import bom_enricher.web as web_mod
    monkeypatch.setattr(web_mod, "_MAX_UPLOAD_BYTES", 100)
    client = TestClient(app)
    resp = client.post(
        "/api/datasheet-analyze",
        files=[("pdf_files", ("big.pdf", b"%PDF-1.4 " + b"0" * 200, "application/pdf"))],
    )
    assert resp.status_code == 413


def test_web_rejects_ole2_encrypted_or_legacy_file():
    client = TestClient(app)
    ole2_bytes = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100
    erp_bytes = _workbook_bytes("ERP", ["Part Number", "Description", "Reference", "Qty", "Mounting"], [
        ["RC0402FR-0710KL", "10K SMD", "R1", 1, "SMD"],
    ])
    resp = client.post(
        "/api/compare",
        files=[
            ("customer_files", ("legacy.xlsx", ole2_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
            ("erp_file", ("erp.xlsx", erp_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
        ],
    )
    assert resp.status_code == 422
    assert "eski Excel (.xls)" in resp.json()["detail"] or "şifre" in resp.json()["detail"]


def test_web_preserves_subfolder_prefix_on_duplicate_filenames():
    client = TestClient(app)
    cust1 = _workbook_bytes("BOM", ["Part Number", "Value", "Part", "Qty"], [
        ["RC0402FR-0710KL", "10K", "C1, C2", 2]
    ])
    cust2 = _workbook_bytes("BOM", ["Part Number", "Value", "Part", "Qty"], [
        ["RC0402FR-0710KL", "10K", "C3, C4", 2]
    ])
    erp_bytes = _workbook_bytes("ERP", ["Part Number", "Description", "Part", "Qty", "TH/SMD"], [
        ["RC0402FR-0710KL", "10K", "SUB1_C1, SUB1_C2, SUB2_C3, SUB2_C4", 4, "SMD"]
    ])
    resp = client.post(
        "/api/compare",
        files=[
            ("customer_files", ("sub1/BOM.xlsx", cust1, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
            ("customer_files", ("sub2/BOM.xlsx", cust2, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
            ("erp_file", ("erp.xlsx", erp_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
        ],
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total_part_count"] == 1
    assert data["clean_count"] == 1


def test_datasheet_analyze_mpn_only_without_pdf(tmp_path, monkeypatch):
    monkeypatch.setenv("DEKA_COMPONENT_DB", str(tmp_path / "mpn_only.db"))
    client = TestClient(app)

    # 1. Single MPN without PDF upload
    resp = client.post(
        "/api/datasheet-analyze",
        data={"part_number": "RC0805FR-0710KL"},
    )
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["total_count"] == 1
    item = payload["analyses"][0]
    assert item["part_number"] == "RC0805FR-0710KL"
    assert item["material_type"] == "RES"
    assert item["erp_code"].startswith("RES")
    assert payload["report_download_url"].startswith("/api/datasheet-report/")

    # 2. Batch MPNs (newline/comma separated) without PDF upload
    resp_batch = client.post(
        "/api/datasheet-analyze",
        data={"part_number": "RC0805FR-0710KL\nCL21B104KBCNNNC"},
    )
    assert resp_batch.status_code == 200
    batch_data = resp_batch.json()
    assert batch_data["total_count"] == 2
    assert batch_data["analyses"][0]["material_type"] == "RES"
    assert batch_data["analyses"][1]["material_type"] == "CAP"


def test_component_library_verify_list_delete_and_system_status(tmp_path, monkeypatch):
    monkeypatch.setenv("DEKA_COMPONENT_DB", str(tmp_path / "library_api.db"))
    client = TestClient(app)

    # 1. System status check
    status_resp = client.get("/api/system/status")
    assert status_resp.status_code == 200
    st_data = status_resp.json()
    assert "memory_db" in st_data
    assert st_data["memory_db"]["total_count"] == 0

    # 2. Verify & save a component to memory
    verify_resp = client.post(
        "/api/components/verify",
        json={
            "part_number": "90325-0004",
            "material_type": "CON",
            "specs": {
                "mounting": "TH",
                "type_connector": "Wire to Board Konnektör",
                "pin_type": "Erkek",
                "pitch": "1.27mm",
                "pin_number": "4 pin",
                "angle": "180°(Dik)",
                "manufacturer": "Molex",
            },
            "serial_counter": "0315",
            "notes": "Test onaylı kayıt",
        },
    )
    assert verify_resp.status_code == 200
    v_data = verify_resp.json()
    assert v_data["component"]["erp_code"] == "CONTADAO0420315-MO"
    assert v_data["component"]["is_verified"] is True
    assert v_data["stats"]["verified_count"] == 1

    # 3. Querying /api/datasheet-analyze for 90325-0004 now returns the Golden Record from memory_cache
    analyze_resp = client.post(
        "/api/datasheet-analyze",
        data={"part_number": "90325-0004"},
    )
    assert analyze_resp.status_code == 200
    a_item = analyze_resp.json()["analyses"][0]
    assert a_item["analysis_method"] == "memory_cache"
    assert a_item["erp_status"] == "Onaylı"
    assert a_item["erp_complete"] is True
    assert a_item["is_verified"] is True
    assert a_item["erp_code"] == "CONTADAO0420315-MO"

    # 4. List/search components
    list_resp = client.get("/api/components?q=90325")
    assert list_resp.status_code == 200
    items = list_resp.json()["items"]
    assert len(items) == 1
    assert items[0]["part_number"] == "90325-0004"

    # 5. Delete component
    del_resp = client.delete("/api/components/90325-0004")
    assert del_resp.status_code == 200
    assert del_resp.json()["deleted"] is True
    assert del_resp.json()["stats"]["total_count"] == 0







def test_index_html_renders_v3_dual_mode_and_memory_library():
    page = _request("GET", "/")
    assert page.status_code == 200
    assert 'id="system-status-bar"' in page.text
    assert 'id="ds-mpn-input"' in page.text
    assert 'id="component-library-section"' in page.text
    assert "Golden Record" in page.text
    assert "btn-save-golden" in page.text
    assert "btn-lib-analyze" in page.text
    assert "ds-batch-table" in page.text
    assert "Hızlı Örnekler:" not in page.text
    assert "RC0805FR-0710KL" not in page.text
    assert "CL21B104KBCNNNC" not in page.text

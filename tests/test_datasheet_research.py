"""Regression coverage for bounded, manufacturer-backed Gemini research."""

import io
import json
from unittest.mock import MagicMock, patch

import pytest
import httpx
from reportlab.pdfgen.canvas import Canvas

from bom_enricher.component_store import ComponentStore
from bom_enricher.datasheet_analyzer import analyze_part_number, get_default_rulebook
from bom_enricher.providers import CloudLLMClient
from bom_enricher import datasheet_research


def pdf_for(part_number="ZXQ9000", value="10k"):
    output = io.BytesIO()
    canvas = Canvas(output)
    canvas.drawString(50, 780, f"Part Number: {part_number}")
    canvas.drawString(50, 760, f"Chip Resistor {value} Resistance")
    canvas.drawString(50, 740, "Package 0603")
    canvas.save()
    return output.getvalue()


def gemini_response(payload, *, grounded=False):
    candidate = {"content": {"parts": [{"text": payload}]}, "finishReason": "STOP"}
    if grounded:
        candidate["groundingMetadata"] = {
            "webSearchQueries": ["ZXQ9000 datasheet"],
            "groundingChunks": [{"web": {"uri": payload.splitlines()[0] if payload.startswith("https://") else "https://example.invalid/"}}],
        }
    response = MagicMock()
    response.json.return_value = {"candidates": [candidate], "usageMetadata": {"promptTokenCount": 100}}
    return response


def evidence_response(part_number="ZXQ9000", value="10k", quote="Chip Resistor 10k Resistance"):
    return gemini_response(json.dumps({
        "part_number": part_number, "material_type": "RES",
        "specs": {
            "resistance_str": {"value": value, "page": 1, "quote": quote},
            "package": {"value": "0603", "page": 1, "quote": "Package 0603"},
        },
    }))


@pytest.fixture
def client():
    return CloudLLMClient(provider="gemini", api_key="mock-key", model="gemini-2.5-flash-lite")


def test_search_then_verify_pdf_and_reuse_partial_cache(tmp_path, client):
    store = ComponentStore(tmp_path / "research.db")
    search = gemini_response("https://www.ti.com/lit/test.pdf", grounded=True)
    with patch("httpx.post", side_effect=[search, evidence_response()]) as post, patch(
        "bom_enricher.datasheet_research.download_official_pdf", return_value=(pdf_for(), "https://www.ti.com/lit/test.pdf")
    ) as download:
        first = client.research_part_number("ZXQ9000", store=store)
        second = client.research_part_number("ZXQ9000", store=ComponentStore(store.db_path))
    assert first["status"] == "verified"
    assert second["cached"] is True
    assert first["specs"] == second["specs"] == {"resistance_str": "10k", "package": "0603"}
    assert first["evidence"]["resistance_str"]["page"] == 1
    assert first["usage"]["api_requests"] == 2
    assert first["usage"]["input_tokens"] == 200
    assert post.call_count == 2
    assert post.call_args_list[0].kwargs["json"]["tools"] == [{"google_search": {}}]
    assert "tools" not in post.call_args_list[1].kwargs["json"]
    assert download.call_count == 1


def test_existing_official_pdf_skips_search(tmp_path, client):
    store = ComponentStore(tmp_path / "research.db")
    with patch("httpx.post", return_value=evidence_response()) as post, patch(
        "bom_enricher.datasheet_research.download_official_pdf", return_value=(pdf_for(), "https://www.ti.com/lit/test.pdf")
    ):
        result = client.research_part_number("ZXQ9000", store=store,
                                           datasheet_url="https://www.ti.com/lit/test.pdf")
    assert result["status"] == "verified"
    assert post.call_count == 1
    assert "tools" not in post.call_args.kwargs["json"]


def test_pdf_download_blocks_redirect_to_untrusted_host():
    seen = []
    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://evil.test/part.pdf"})

    original = httpx.Client
    with patch.object(datasheet_research, "_public_host", return_value=True), patch(
        "httpx.Client", side_effect=lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs)
    ):
        assert datasheet_research.download_official_pdf("https://www.ti.com/product/ZXQ9000") is None
    assert seen == ["https://www.ti.com/product/ZXQ9000"]


def test_product_page_pdf_link_is_followed_within_manufacturer():
    pdf = pdf_for()
    seen = []
    def handler(request):
        seen.append(str(request.url))
        if request.url.path == "/product/ZXQ9000":
            return httpx.Response(200, headers={"Content-Type": "text/html"},
                                  text='<a href="/lit/ZXQ9000.pdf">Datasheet</a>')
        return httpx.Response(200, headers={"Content-Type": "application/pdf"}, content=pdf)

    original = httpx.Client
    with patch.object(datasheet_research, "_public_host", return_value=True), patch(
        "httpx.Client", side_effect=lambda **kwargs: original(transport=httpx.MockTransport(handler), **kwargs)
    ):
        assert datasheet_research.download_official_pdf("https://www.ti.com/product/ZXQ9000") == (
            pdf, "https://www.ti.com/lit/ZXQ9000.pdf")
    assert seen == ["https://www.ti.com/product/ZXQ9000", "https://www.ti.com/lit/ZXQ9000.pdf"]


@pytest.mark.parametrize("url", ["https://ti.com.evil.test/a.pdf", "http://127.0.0.1/a.pdf",
                                  "https://ti.com@evil.test/a.pdf", "https://www.ti.com:8080/a.pdf"])
def test_untrusted_pdf_url_is_not_downloaded(tmp_path, client, url):
    store = ComponentStore(tmp_path / "research.db")
    with patch("httpx.post", return_value=gemini_response(url, grounded=True)) as post, patch(
        "bom_enricher.datasheet_research.download_official_pdf"
    ) as download:
        result = client.research_part_number("ZXQ9000", store=store)
    assert result["status"] == "not_found"
    assert post.call_count == 1
    download.assert_not_called()


def test_wrong_document_and_missing_grounding_stop_before_extraction(tmp_path, client):
    store = ComponentStore(tmp_path / "research.db")
    with patch("httpx.post", return_value=gemini_response("https://www.ti.com/lit/test.pdf", grounded=True)) as post, patch(
        "bom_enricher.datasheet_research.download_official_pdf", return_value=(pdf_for("ZXQ90001"), "https://www.ti.com/lit/test.pdf")
    ):
        result = client.research_part_number("ZXQ9000", store=store)
    assert result["status"] == "not_found"
    assert post.call_count == 1
    with patch("httpx.post", return_value=gemini_response("https://www.ti.com/lit/test.pdf")) as post, patch(
        "bom_enricher.datasheet_research.download_official_pdf"
    ) as download:
        result = client.research_part_number("ZXQ9002", store=store)
    assert result["status"] == "not_found"
    download.assert_not_called()


def test_known_manufacturer_rejects_other_brand_pdf(tmp_path, client):
    store = ComponentStore(tmp_path / "research.db")
    with patch("httpx.post", return_value=gemini_response("https://www.st.com/test.pdf", grounded=True)), patch(
        "bom_enricher.datasheet_research.download_official_pdf"
    ) as download:
        result = client.research_part_number("ZXQ9000", store=store, manufacturer_hint="Texas Instruments")
    assert result["status"] == "not_found"
    download.assert_not_called()


def test_same_mpn_from_multiple_manufacturers_requires_selection(tmp_path, client):
    store = ComponentStore(tmp_path / "research.db")
    search = gemini_response("https://www.ti.com/test.pdf\nhttps://www.st.com/test.pdf", grounded=True)
    with patch("httpx.post", return_value=search) as post, patch(
        "bom_enricher.datasheet_research.download_official_pdf",
        side_effect=lambda url: (pdf_for(), url)
    ):
        result = client.research_part_number("ZXQ9000", store=store)
    assert result["status"] == "ambiguous_manufacturer"
    assert set(result["manufacturers"]) == {"Texas Instruments", "STMicroelectronics"}
    assert post.call_count == 1


def test_fabricated_field_is_rejected(tmp_path, client):
    store = ComponentStore(tmp_path / "research.db")
    with patch("httpx.post", return_value=evidence_response(value="47k", quote="Chip Resistor 47k Resistance")), patch(
        "bom_enricher.datasheet_research.download_official_pdf", return_value=(pdf_for(), "https://www.ti.com/lit/test.pdf")
    ):
        result = client.research_part_number("ZXQ9000", store=store,
                                           datasheet_url="https://www.ti.com/lit/test.pdf")
    assert result["specs"] == {"package": "0603"}
    assert "resistance_str" not in result["evidence"]


def test_quote_for_another_variant_is_rejected(tmp_path, client):
    output = io.BytesIO()
    canvas = Canvas(output)
    canvas.drawString(50, 780, "Part Number: ZXQ9000 10k")
    canvas.drawString(50, 760, "Part Number: ZXQ9001 47k")
    canvas.save()
    store = ComponentStore(tmp_path / "research.db")
    with patch("httpx.post", return_value=evidence_response(value="47k", quote="47k")), patch(
        "bom_enricher.datasheet_research.download_official_pdf", return_value=(output.getvalue(), "https://www.ti.com/lit/test.pdf")
    ):
        result = client.research_part_number("ZXQ9000", store=store,
                                           datasheet_url="https://www.ti.com/lit/test.pdf")
    assert result["status"] == "no_evidence"


def test_research_dedup_reserves_one_attempt_across_workers(tmp_path):
    first = ComponentStore(tmp_path / "research.db")
    second = ComponentStore(first.db_path)
    attempt, cached = first.reserve_research("key", 50)
    assert attempt is not None and cached is None
    assert second.reserve_research("key", 50, force_refresh=True) == (None, {"status": "in_progress"})
    first.finish_research(attempt, {"status": "not_found"})
    assert second.reserve_research("key", 50)[1]["cached"] is True


def test_waterfall_research_result_preserves_provenance(tmp_path, client):
    store = ComponentStore(tmp_path / "research.db")
    empty = MagicMock()
    empty.is_configured.return_value = False
    empty.lookup_part.return_value = None
    result = {"status": "verified", "part_number": "ZXQ9000", "material_type": "RES",
              "model": "gemini-3.1-flash-lite", "manufacturer": "Texas Instruments",
              "confidence": 0.9, "datasheet_url": "https://www.ti.com/lit/test.pdf",
              "specs": {"resistance_str": "10k", "package": "0603"},
              "evidence": {"resistance_str": {"value": "10k", "page": 1, "quote": "Resistance 10k"}}}
    with patch.object(client, "research_part_number", return_value=result):
        actual = analyze_part_number("ZXQ9000", rulebook=get_default_rulebook(), store=store,
                                    digikey_provider=empty, mouser_provider=empty, jlcpcb_provider=empty,
                                    public_web_resolver=empty, cloud_client=client)
    assert actual["resolution_source"] == "gemini_datasheet"
    assert actual["datasheet_url"] == result["datasheet_url"]
    assert actual["datasheet_research"]["evidence"] == result["evidence"]
    assert not actual["is_verified"]


def test_research_evidence_reaches_json_and_excel(tmp_path, monkeypatch):
    from openpyxl import load_workbook
    from bom_enricher.datasheet_analyzer import analyze_single_datasheet, generate_datasheet_excel_report

    monkeypatch.setenv("GEMINI_API_KEY", "mock")
    monkeypatch.setenv("DEKA_ENABLE_JLCPCB_API", "0")
    store = ComponentStore(tmp_path / "research.db")
    with patch("bom_enricher.providers.PublicDistributorWebResolver.lookup_part", return_value=None), patch(
        "httpx.post", side_effect=[gemini_response("https://www.ti.com/test.pdf", grounded=True), evidence_response()]
    ), patch("bom_enricher.datasheet_research.download_official_pdf",
             return_value=(pdf_for(), "https://www.ti.com/test.pdf")):
        result = analyze_single_datasheet("ZXQ9000.pdf", b"", get_default_rulebook(),
                                          part_number_override="ZXQ9000", store=store, use_cache=True)
    assert result.to_dict()["datasheet_research"]["status"] == "verified"
    assert not result.to_dict()["erp_complete"]
    report = tmp_path / "report.xlsx"
    generate_datasheet_excel_report([result], report)
    workbook = load_workbook(report)
    try:
        rows = list(workbook["Üretici Datasheet Kanıtları"].values)
        assert any(row[0] == "ZXQ9000" and row[4] == "resistance_str" and row[6] == 1 for row in rows[1:])
    finally:
        workbook.close()


def test_daily_limit_and_negative_cache_prevent_duplicate_paid_calls(tmp_path, client, monkeypatch):
    monkeypatch.setenv("DEKA_GEMINI_RESEARCH_DAILY_LIMIT", "1")
    store = ComponentStore(tmp_path / "research.db")
    with patch("httpx.post", return_value=gemini_response("no results", grounded=True)) as post:
        assert client.research_part_number("ZXQ9000", store=store)["status"] == "not_found"
        assert client.research_part_number("ZXQ9000", store=store)["cached"] is True
        assert client.research_part_number("ZXQ9001", store=store)["status"] == "budget_limit"
    assert post.call_count == 1


def test_quota_failure_prevents_bulk_retry_on_other_parts(tmp_path, client):
    store = ComponentStore(tmp_path / "research.db")
    response = httpx.Response(429, request=httpx.Request("POST", "https://generativelanguage.googleapis.com"))
    with patch("httpx.post", return_value=response) as post:
        assert client.research_part_number("ZXQ9000", store=store)["status"] == "quota_exhausted"
        second = client.research_part_number("ZXQ9001", store=store, force_refresh=True)
        assert second["status"] == "quota_exhausted"
    assert post.call_count == 1


def test_waterfall_uses_research_and_does_not_fall_back_to_ungrounded_model(tmp_path, client, monkeypatch):
    monkeypatch.setenv("DEKA_GEMINI_RESEARCH_ENABLED", "1")
    store = ComponentStore(tmp_path / "research.db")
    empty = MagicMock()
    empty.is_configured.return_value = False
    empty.lookup_part.return_value = None
    with patch.object(client, "research_part_number", return_value={"status": "not_found"}) as research, patch.object(
        client, "resolve_part_number"
    ) as ungrounded:
        result = analyze_part_number("ZXQ9000", rulebook=get_default_rulebook(), store=store,
                                     digikey_provider=empty, mouser_provider=empty,
                                     jlcpcb_provider=empty, public_web_resolver=empty, cloud_client=client,
                                     vision_client=empty)
    assert research.call_count == 1
    ungrounded.assert_not_called()
    assert result["datasheet_research"]["status"] == "not_found"

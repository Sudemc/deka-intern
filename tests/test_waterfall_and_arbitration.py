"""Unit tests for the 4-Tier Waterfall Resolution Engine, Smart Text Window, Vision Triggering on non-empty PDFs, and Rulebook-grounded LLM Arbitration."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from bom_enricher.comparison import load_rulebook
from bom_enricher.component_store import ComponentStore
from bom_enricher.datasheet_analyzer import (
    analyze_datasheet,
    analyze_part_number,
    select_relevant_text_window,
)


@pytest.fixture(scope="module")
def rulebook():
    return load_rulebook(Path("data/rules.xlsx"))


def test_select_relevant_text_window_captures_late_pages_with_target_pn():
    # Create a 12,000-char text where the first 6,000 chars are generic marketing/legal text
    # and the target PN + electrical specs are at character 8,500.
    filler = "General marketing overview and legal disclaimer text. " * 120  # ~6,480 chars
    target_section = (
        "\n--- PAGE 5 ---\n"
        "ORDERING INFORMATION & ELECTRICAL SPECIFICATIONS\n"
        "Part Number: CUSTOM-9988-12P\n"
        "Pitch: 2.54mm, Number of Contacts: 12 pin, Mounting: Through Hole\n"
    )
    tail = "Packaging tape and reel dimensions. " * 80
    full_text = filler + target_section + tail
    assert len(full_text) > 9000

    window = select_relevant_text_window(full_text, target_pn="CUSTOM-9988-12P", max_chars=4500)
    assert len(window) <= 4500
    assert "CUSTOM-9988-12P" in window
    assert "Pitch: 2.54mm" in window


def test_vision_llm_triggers_when_pdf_has_cover_text_but_critical_specs_are_in_drawing(rulebook):
    """Fix for Root Cause #1: PDF has cover text (is_text_empty=False), but critical specs (pitch/pins)
    are inside a CAD drawing image. Vision LLM must be triggered!"""
    from reportlab.pdfgen import canvas
    import io

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    # Page 1 has cover text, so clean_text is NOT empty, but has NO pitch or pin count in text
    c.drawString(100, 750, "DEGSON TERMINAL BLOCK SERIES CATALOG")
    c.drawString(100, 730, "High reliability industrial connector series. See drawing for dimensions.")
    c.showPage()
    c.save()
    pdf_bytes = buf.getvalue()

    mock_client = MagicMock()
    mock_client.is_available.return_value = True
    mock_client.last_status = "success"
    # Text LLM returns empty specs because the text has no pitch/pin count
    mock_client.extract_specs_from_text.return_value = {
        "material_type": "CON",
        "confidence": 0.80,
        "specs": {},
    }
    # Vision LLM reads the rendered CAD drawing and finds the exact specs
    mock_client.extract_specs_from_images.return_value = {
        "material_type": "CON",
        "confidence": 0.94,
        "manufacturer": "Degson",
        "specs": {
            "mounting": "TH",
            "type_connector": "PCB Klemens",
            "pitch": "5.08mm",
            "pin_number": "4 pin",
            "angle": "180°(Dik)",
        },
    }

    res = analyze_datasheet(
        pdf_bytes,
        part_number="UNKNOWN-DEGSON-DRAWING-PN",
        rulebook=rulebook,
        client=mock_client,
    )
    mock_client.extract_specs_from_images.assert_called_once()
    assert res["analysis_method"] == "hybrid_vision"
    assert res["material_type"] == "CON"
    assert res["specs"]["pitch"] == "5.08mm"
    assert res["specs"]["pin_number"] == "4 pin"


def test_llm_arbitration_overrides_unmatched_regex_value_when_llm_matches_rulebook(rulebook):
    """Fix for Root Cause #3: If regex extracted an invalid/unmatched value (BULUNAMADI in rules.xlsx)
    and LLM extracted a valid value that matches rules.xlsx, LLM wins."""
    from reportlab.pdfgen import canvas
    import io

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.drawString(100, 750, "SPECIAL SURFACE MOUNT RECTIFIER DIODE")
    c.save()
    pdf_bytes = buf.getvalue()

    mock_client = MagicMock()
    mock_client.is_available.return_value = True
    mock_client.last_status = "success"
    mock_client.extract_specs_from_text.return_value = {
        "material_type": "DIO",
        "confidence": 0.95,
        "manufacturer": "Panjit",
        "specs": {
            "mounting": "SMD",
            "package": "SOD123",
            "type_diode": "Schottky",
            "voltage": "20V",
            "current": "500mA",
        },
    }

    # Simulate regex extracting an invalid package 'INVALIDPKG999' and missing current
    with patch(
        "bom_enricher.datasheet_analyzer.extract_component_specs",
        return_value={"mounting": "SMD", "package": "INVALIDPKG999", "type_diode": "Schottky", "voltage": "20V"},
    ):
        res = analyze_datasheet(
            pdf_bytes,
            part_number="CUSTOM-DIO-01",
            rulebook=rulebook,
            client=mock_client,
        )
        assert res["specs"]["package"] == "SOD123"
        assert res["specs"]["current"] == "500mA"
        assert any(
            t["attribute"] == "package" and t["source"] == "llm_override" and t["final_val"] == "SOD123"
            for t in res["llm_trace"]
        )


def test_waterfall_tier1_memory_cache_resolves_instantly(tmp_path: Path, rulebook):
    store = ComponentStore(tmp_path / "tier1.db")
    store.verify_and_save(
        part_number="MEM-TEST-001",
        material_type="RES",
        specs={
            "mounting": "SMD",
            "package": "0805",
            "resistance_str": "10k",
            "tolerance": "1%",
            "wattage": "1/8W",
            "composition": "Thick Film",
            "special_def": "General",
            "manufacturer": "Yageo",
        },
        rulebook=rulebook,
        notes="Onaylı test kaydı",
    )

    res = analyze_part_number("MEM-TEST-001", rulebook=rulebook, store=store)
    assert res["analysis_method"] == "memory_cache"
    assert res["is_verified"] is True
    assert res["material_type"] == "RES"
    assert res["specs"]["resistance_str"] == "10k"
    assert res["erp_code"].startswith("RES")
    assert res["erp_code"].endswith("-YG")


def test_waterfall_tier2_mpn_decoder_and_auto_cache(tmp_path: Path, rulebook):
    store = ComponentStore(tmp_path / "tier2.db")
    assert store.get("RC0805FR-0710KL") is None

    # Default mode runs Distributor APIs automatically on every search (falling back to fast_path if offline)
    res = analyze_part_number("RC0805FR-0710KL", rulebook=rulebook, store=store)
    assert res["analysis_method"] in ("distributor_api", "fast_path")
    assert res["material_type"] == "RES"
    assert res["specs"]["resistance_str"] == "10k"
    assert res["erp_code"].startswith("RES")

    # Verify API-verified result was automatically cached in ComponentStore for future lookups
    if res["analysis_method"] == "distributor_api":
        cached = store.get("RC0805FR-0710KL")
        assert cached is not None
        assert cached.material_type == "RES"
        assert cached.erp_code == res["erp_code"]

    # Explicit offline mode (api_first=False) resolves purely via Tier 2 fast_path
    offline_store = ComponentStore(tmp_path / "tier2_offline.db")
    res_offline = analyze_part_number("RC0805FR-0710KL", rulebook=rulebook, store=offline_store, api_first=False)
    assert res_offline["analysis_method"] == "fast_path"
    assert res_offline["material_type"] == "RES"
    assert res_offline["specs"]["resistance_str"] == "10k"


def test_waterfall_tier3_distributor_api_fallback(tmp_path: Path, rulebook):
    store = ComponentStore(tmp_path / "tier3.db")

    fake_dk = MagicMock()
    fake_dk.is_configured.return_value = True
    fake_dk.lookup_part.return_value = {
        "source": "digikey_api",
        "part_number": "CUSTOM-OPA-9999",
        "material_type": "AMP",
        "confidence": 0.96,
        "manufacturer": "Texas Instruments",
        "description": "IC OPAMP GP 2 CIRCUIT 8SOIC",
        "category": "Operational Amplifiers",
        "datasheet_url": "https://example.com/custom_opa.pdf",
        "specs": {
            "mounting": "SMD",
            "package": "SOIC-8",
            "manufacturer": "Texas Instruments",
        },
    }

    res = analyze_part_number(
        "CUSTOM-OPA-9999",
        rulebook=rulebook,
        store=store,
        digikey_provider=fake_dk,
    )
    assert res["analysis_method"] == "distributor_api"
    assert res["material_type"] == "AMP"
    assert res["specs"]["package"] == "SOIC-8"
    assert res["specs"]["mounting"] == "SMD"

    # Also cached in store
    cached = store.get("CUSTOM-OPA-9999")
    assert cached is not None
    assert cached.source == "digikey_api"


def test_waterfall_tier3_public_web_resolver_fallback(tmp_path: Path, rulebook):
    store = ComponentStore(tmp_path / "tier3_web.db")

    fake_web = MagicMock()
    fake_web.is_configured.return_value = True
    fake_web.lookup_part.return_value = {
        "source": "public_distributor_web",
        "part_number": "UNCACHED-SENS-777",
        "material_type": "ICC",
        "confidence": 0.94,
        "manufacturer": "Maxim",
        "description": "Digital temperature sensor 1-Wire interface",
        "category": "Sensor IC",
        "datasheet_url": "https://example.com/sensor.pdf",
        "specs": {
            "mounting": "SMD",
            "package": "SOIC-8",
            "manufacturer": "Maxim",
        },
    }

    # With NO digikey or mouser keys, waterfall automatically falls back to public web resolver
    res = analyze_part_number(
        "UNCACHED-SENS-777",
        rulebook=rulebook,
        store=store,
        public_web_resolver=fake_web,
    )
    assert res["analysis_method"] == "distributor_api"
    assert res["resolution_source"] == "public_distributor_web"
    assert res["material_type"] == "ICC"
    assert res["specs"]["package"] == "SOIC-8"
    assert res["specs"]["mounting"] == "SMD"

    # The snippet leaves the ERP value slot unresolved and cannot be reused as complete.
    assert any(p.status == "BULUNAMADI" for p in res["_mappings"])
    assert store.get("UNCACHED-SENS-777") is None


def test_waterfall_tier2_decodes_transceiver_and_sensor_deterministically(rulebook):
    # MAX1487EESA should be decoded directly in Tier 2
    res_max = analyze_part_number("MAX1487EESA", rulebook=rulebook)
    assert res_max["material_type"] == "ICC"
    assert res_max["specs"]["mounting"] == "SMD"
    assert res_max["specs"]["package"] == "SOIC-8"
    assert res_max["erp_code"] != ""

    # DS18B20 should be decoded directly in Tier 2
    res_ds = analyze_part_number("DS18B20", rulebook=rulebook)
    assert res_ds["material_type"] == "ICC"
    assert res_ds["specs"]["value_pn"] == "DS18B20"


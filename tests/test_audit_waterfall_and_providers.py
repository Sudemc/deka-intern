"""Regression tests for 4-Tier Waterfall, Providers, Public Web Resolver, Cloud/Local AI & Cache Protection."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest

from bom_enricher.comparison import load_rulebook
from bom_enricher.component_store import ComponentStore
from bom_enricher.datasheet_analyzer import (
    analyze_datasheet,
    analyze_part_number,
    is_critical_spec_missing,
)
from bom_enricher.providers import (
    CloudLLMClient,
    DigiKeyProvider,
    JLCPCBCatalogProvider,
    MouserProvider,
    PublicDistributorWebResolver,
    normalize_distributor_parameters,
)
from bom_enricher.vision_client import VisionLLMClient


@pytest.fixture(scope="module")
def rulebook():
    return load_rulebook(Path("data/rules.xlsx"))


@pytest.mark.parametrize("candidate", ["LM358DR", "LM358DBVR", "LM358+"])
def test_identity_mouser_rejects_different_orderable_part(candidate):
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"SearchResults": {"Parts": [{
        "ManufacturerPartNumber": candidate, "Manufacturer": "Texas Instruments",
        "Description": "Operational Amplifier SOIC-8",
    }]}}
    with patch("httpx.post", return_value=resp):
        assert MouserProvider(api_key="test").lookup_part("LM358") is None


def test_identity_jlc_rejects_generic_prefix():
    items = [{"componentModelEn": "LM358DR", "componentBrandEn": "Texas Instruments"}]
    assert JLCPCBCatalogProvider._select_best_candidate(items, "LM358") is None


def test_identity_web_uses_only_matching_results():
    html = (
        '<a class="result__title" href="https://example.com/other.pdf">SMBJ15A2 SMA 75V</a>'
        '<a class="result__snippet">Unrelated TVS diode</a>'
        '<a class="result__title" href="https://example.com/right.pdf">SMBJ15A TVS Diode</a>'
        '<a class="result__snippet">Vishay 15V DO-214AA</a>'
    )
    with patch("httpx.post", return_value=MagicMock(status_code=200, text=html)):
        result = PublicDistributorWebResolver().lookup_part("SMBJ15A")
    assert result["datasheet_url"] == "https://example.com/right.pdf"
    assert "75V" not in result["description"]


def test_integrity_llm_cannot_assign_internal_erp_fields():
    client = CloudLLMClient(provider="gemini", api_key="test")
    response = ('{"part_number":"ZXQ9000","material_type":"TRF","confidence":0.99,'
                '"specs":{"serial_counter":"00042","manufacturer_code":"TK","type_transformer":"Choke Coil"}}')
    with patch.object(client, "_call_gemini", return_value=response):
        result = client.resolve_part_number("ZXQ9000")
    assert result["specs"] == {"type_transformer": "Choke Coil"}


def test_integrity_llm_partial_result_not_cached_or_inflated(tmp_path, rulebook):
    store = ComponentStore(tmp_path / "partial.db")
    distributor = MagicMock()
    distributor.lookup_part.return_value = {
        "source": "jlcpcb_api", "part_number": "ZXQ9000", "material_type": "RES",
        "confidence": 0.99, "specs": {"package": "0603"},
    }
    cloud = MagicMock(provider="gemini", model="test")
    cloud.resolve_part_number.return_value = {
        "part_number": "ZXQ9000", "material_type": "RES", "confidence": 0.60,
        "specs": {"resistance_str": "10k"},
    }
    result = analyze_part_number(
        "ZXQ9000", store=store, rulebook=rulebook, jlcpcb_provider=distributor,
        public_web_resolver=MagicMock(lookup_part=MagicMock(return_value=None)), cloud_client=cloud,
    )
    assert result["specs"]["resistance_str"] == "10k"
    assert result["confidence"] <= 0.60
    assert store.get("ZXQ9000") is None


def test_integrity_incomplete_api_result_not_cached(tmp_path, rulebook):
    store = ComponentStore(tmp_path / "partial.db")
    distributor = MagicMock()
    distributor.lookup_part.return_value = {
        "source": "jlcpcb_api", "part_number": "ZXQ9000", "material_type": "RES",
        "confidence": 0.99, "specs": {"package": "0603", "resistance_str": "10k"},
    }
    result = analyze_part_number("ZXQ9000", store=store, rulebook=rulebook, jlcpcb_provider=distributor)
    assert result["suggested_erp_code"]
    assert store.get("ZXQ9000") is None


def test_identity_cloud_rejects_different_part_number():
    client = CloudLLMClient(provider="gemini", api_key="test")
    response = '{"part_number":"OTHER123","material_type":"RES","confidence":0.99,"specs":{"resistance_str":"10k"}}'
    with patch.object(client, "_call_gemini", return_value=response):
        assert client.resolve_part_number("ZXQ9000") is None


@pytest.mark.parametrize("source", ["distributor", "cloud", "local"])
def test_identity_wrong_product_cannot_enter_cache(source, tmp_path, rulebook):
    store = ComponentStore(tmp_path / "lookup.db")
    wrong = dict(part_number="OTHER123", material_type="RES", confidence=0.99,
                 specs={"resistance_str": "10k", "package": "0603"})
    distributor = MagicMock()
    distributor.lookup_part.return_value = wrong if source == "distributor" else None
    cloud = MagicMock(provider="gemini", model="test")
    cloud.resolve_part_number.return_value = wrong if source == "cloud" else None
    local = MagicMock()
    local.resolve_part_number.return_value = wrong if source == "local" else None
    result = analyze_part_number(
        "ZXQ9000", store=store, rulebook=rulebook, jlcpcb_provider=distributor,
        public_web_resolver=MagicMock(lookup_part=MagicMock(return_value=None)),
        cloud_client=cloud, vision_client=local,
    )
    assert not result["suggested_erp_code"]
    assert "resistance_str" not in result["specs"]
    assert store.get("ZXQ9000") is None


def test_normalize_distributor_parameters_megaohm_dielectric_and_angle():
    # 10 MOhms MUST become 10M, NEVER 10mR (10^9x bug!)
    res_specs = normalize_distributor_parameters(
        {"Resistance": "10 MOhms", "Tolerance": "±1%", "Power (Watts)": "0.1W, 1/10W", "Package / Case": "0603"},
        category_text="Chip Resistor - Surface Mount",
        description_text="RES 10M OHM 1% 1/10W 0603",
        manufacturer_name="Yageo",
        part_number="RC0603FR-0710ML",
    )
    assert res_specs["resistance_str"] == "10M"
    assert res_specs.get("wattage") in ("1/10W", "0.1W")

    # 10 mOhms (lowercase m) MUST become 10mR
    mres_specs = normalize_distributor_parameters(
        {"Resistance": "10 mOhms", "Package / Case": "1206"},
        category_text="Chip Resistor",
        description_text="RES 0.01 OHM 1% 1206",
        manufacturer_name="Vishay",
        part_number="WSL1206R0100FEA",
    )
    assert mres_specs["resistance_str"] == "10mR"

    # Temperature Coefficient X7R must populate special_def for DEKA ERP mapper
    cap_specs = normalize_distributor_parameters(
        {
            "Capacitance": "100 nF",
            "Voltage - Rated": "50V",
            "Temperature Coefficient": "X7R",
            "Package / Case": "0603 (1608 Metric)",
            "Mounting Type": "Surface Mount, MLCC",
        },
        category_text="Ceramic Capacitors",
        description_text="CAP CER 0.1UF 50V X7R 0603",
        manufacturer_name="Murata",
        part_number="TEST-CAP-1",
    )
    assert cap_specs.get("special_def") == "X7R"

    # Connector mixed-case values & Mounting Type right angle (fixing leading-space typo & .lower())
    con_specs = normalize_distributor_parameters(
        {
            "Contact Type": "Female Socket",
            "Mounting Type": "Through Hole, Right Angle",
            "Number of Positions": "6",
            "Pitch - Mating": "2.54mm",
        },
        category_text="Connectors",
        description_text="CONN 6POS",
        manufacturer_name="Molex",
        part_number="TEST-CON-1",
    )
    assert con_specs.get("pin_type") == "Dişi"
    assert con_specs.get("angle") == "90°(Yatık)"


def test_public_web_resolver_html_entities_ddg_202_redirect_and_brands():
    resolver = PublicDistributorWebResolver()

    # 1. HTTP 202 anti-bot challenge MUST be rejected (return None)
    resp_202 = MagicMock(status_code=202, text="<html><script src='anomaly.js'></script></html>")
    with patch("httpx.post", return_value=resp_202):
        assert resolver.lookup_part("CUSTOM-PART-202") is None

    # 2. Unrelated snippets lacking the queried MPN MUST be rejected
    resp_unrelated = MagicMock(
        status_code=200,
        text='<a class="result__title">Unrelated Resistor Guide</a><a class="result__snippet">Some random 10k resistor 0603</a>',
    )
    with patch("httpx.post", return_value=resp_unrelated):
        assert resolver.lookup_part("ZZZ-NONEXISTENT-9999") is None

    # 3. Valid HTML with entities, DDG uddg redirect, and brand accuracy (no 'Diodes' noun hijack, no AVX->Bourns, no TE->Molex)
    html_body = (
        '<div class="result">'
        '<a class="result__title" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fwww.vishay.com%2Fdocs%2Fsmbj15a.pdf&amp;rut=abc">'
        '<b>SMBJ15A</b> TVS Diodes &amp; Protection - Vishay Intertechnology</a>'
        '<a class="result__snippet">SMBJ15A Surface Mount TVS Diodes 15V 600W DO-214AA (SMB) from Vishay&#x27;s portfolio</a>'
        '</div>'
    )
    resp_ok = MagicMock(status_code=200, text=html_body)
    with patch("httpx.post", return_value=resp_ok):
        res = resolver.lookup_part("SMBJ15A")
        assert res is not None
        assert res["manufacturer"] == "Vishay"  # MUST NOT be hijacked to 'Diodes Incorporated' by noun 'Diodes'!
        assert res["datasheet_url"] == "https://www.vishay.com/docs/smbj15a.pdf"
        assert "&#x27;" not in res["description"]
        assert "&amp;" not in res["description"]


def test_cloud_llm_gemini_skips_thought_parts_and_uses_header():
    client = CloudLLMClient(provider="gemini", api_key="secret-gemini-key", model="gemini-2.5-flash")
    fake_resp = MagicMock(status_code=200)
    fake_resp.raise_for_status.return_value = None
    fake_resp.json.return_value = {
        "candidates": [
            {
                "content": {
                    "parts": [
                        {"thought": True, "text": "Let me think carefully about this MOSFET..."},
                        {"text": '{"material_type": "FET", "confidence": 0.94, "manufacturer": "Infineon", "specs": {"mounting": "TH", "package": "TO-220", "fet_channel": "N Channel"}}'},
                    ]
                }
            }
        ]
    }
    with patch("httpx.post", return_value=fake_resp) as mock_post:
        res = client.resolve_part_number("IRFZ44N")
        assert res is not None
        assert res["material_type"] == "FET"
        assert res["specs"]["mounting"] == "TH"
        # API key must be sent in header, NOT URL query string
        call_url = mock_post.call_args[0][0]
        call_headers = mock_post.call_args[1]["headers"]
        assert "secret-gemini-key" not in call_url
        assert call_headers.get("x-goog-api-key") == "secret-gemini-key"


def test_vision_client_mounting_normalization_does_not_match_with_as_th(rulebook):
    from bom_enricher.datasheet_analyzer import map_specs_to_erp

    vc = VisionLLMClient()
    parsed = vc._normalize_parsed_response(
        {"material_type": "CON", "specs": {"mounting": "Panel mount with bracket", "pin_number": "4"}},
        "TEST-CON",
    )
    assert parsed["specs"].get("mounting") != "TH"
    # Missing confidence must NOT default to 0.85 auto-cache threshold
    assert parsed["confidence"] < 0.85
    # Bare numeric pin_number ("4") from LLM MUST still match '4 pin' in map_specs_to_erp
    mappings, _, _ = map_specs_to_erp(rulebook, "CON", {"mounting": "TH", "pin_number": parsed["specs"]["pin_number"]})
    pin_prop = next(m for m in mappings if "pinnumber" in m.attribute_name.lower().replace(" ", ""))
    assert pin_prop.status == "TAM EŞLEŞTİ"


def test_tier2_does_not_shortcircuit_and_tier3_falls_through_to_tier4(tmp_path: Path, rulebook):
    # Echo fields like value_pn alone MUST NOT satisfy completeness
    assert is_critical_spec_missing("ICS", {"value_pn": "UNKNOWN-ICS-1", "mounting": "SMD"}, is_text_empty=False) is True
    assert is_critical_spec_missing("CON", {"pitch": "2.54mm"}, is_text_empty=False, strict=True) is True  # missing pin_number!

    store = ComponentStore(tmp_path / "wf.db")
    # Tier 3 returns partial specs (missing package/manufacturer) -> MUST fall through to Tier 4 Cloud LLM!
    fake_dk = MagicMock()
    fake_dk.is_configured.return_value = True
    fake_dk.lookup_part.return_value = {
        "source": "digikey_api",
        "part_number": "CUSTOM-SPECIAL-IC-888",
        "material_type": "AMP",
        "confidence": 0.92,
        "manufacturer": "",
        "description": "Precision Op-Amp",
        "category": "Op-Amps",
        "datasheet_url": "https://example.com/special.pdf",
        "specs": {"mounting": "SMD"},  # missing package!
    }
    fake_web = MagicMock()
    fake_web.lookup_part.return_value = None

    fake_cloud = MagicMock()
    fake_cloud.provider = "gemini"
    fake_cloud.model = "gemini-2.5-flash"
    fake_cloud.is_available.return_value = True
    fake_cloud.resolve_part_number.return_value = {
        "material_type": "AMP",
        "confidence": 0.93,
        "manufacturer": "Texas Instruments",
        "specs": {"mounting": "SMD", "package": "SOIC-8", "manufacturer": "Texas Instruments"},
    }

    res = analyze_part_number(
        "CUSTOM-SPECIAL-IC-888",
        rulebook=rulebook,
        store=store,
        digikey_provider=fake_dk,
        public_web_resolver=fake_web,
        cloud_client=fake_cloud,
    )
    assert fake_cloud.resolve_part_number.called
    assert res["specs"]["package"] == "SOIC-8"
    assert res["datasheet_url"] == "https://example.com/special.pdf"

    # Re-reading from Tier 1 cache MUST preserve datasheet_url!
    res_cached = analyze_part_number("CUSTOM-SPECIAL-IC-888", rulebook=rulebook, store=store)
    assert res_cached["analysis_method"] == "memory_cache"
    assert res_cached["datasheet_url"] == "https://example.com/special.pdf"


def test_material_type_override_never_poisons_cache_or_leaks_old_erp_code(tmp_path: Path, rulebook):
    store = ComponentStore(tmp_path / "override.db")
    # Save verified RES record
    store.upsert(
        part_number="RC0603FR-0710KL",
        material_type="RES",
        specs={"mounting": "SMD", "package": "0603", "resistance_str": "10k", "tolerance": "1%", "manufacturer": "Yageo"},
        erp_code="RESSS21002FC8GN-YG",
        suggested_description="SMD 0603 Package, 10k",
        rich_description="SMD 0603 10k",
        confidence=1.0,
        source="verified_human",
        is_verified=True,
    )
    # Querying with material_type_override="CAP" must NOT return RES ERP code stamped is_verified=True
    overridden = analyze_part_number(
        "RC0603FR-0710KL",
        material_type_override="CAP",
        rulebook=rulebook,
        store=store,
    )
    assert overridden["material_type"] == "CAP"
    assert not str(overridden.get("erp_code", "")).startswith("RES")
    assert overridden["is_verified"] is False

    # Override on cache miss must NOT save overridden type into SQLite store
    analyze_part_number(
        "CRCW080510K0FKEA",
        material_type_override="CAP",
        rulebook=rulebook,
        store=store,
        public_web_resolver=MagicMock(lookup_part=MagicMock(return_value=None)),
    )
    assert store.get("CRCW080510K0FKEA") is None


def test_pdf_analysis_uses_cloud_llm_when_configured(rulebook, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
    fake_cloud_res = {
        "material_type": "CON",
        "confidence": 0.94,
        "manufacturer": "Molex",
        "specs": {
            "mounting": "TH",
            "pin_number": "4 pin",
            "pitch": "2.54mm",
            "pin_type": "Erkek",
            "angle": "180°(Dik)",
        },
    }
    with patch("bom_enricher.providers.CloudLLMClient.extract_specs_from_text", return_value=fake_cloud_res) as mock_text:
        with patch("bom_enricher.datasheet_analyzer.extract_pdf_data", return_value=("Connector Datasheet Custom PN-X123", 1, [1])):
            res = analyze_datasheet(b"%PDF-1.4 dummy", part_number="PN-X123", rulebook=rulebook)
            assert mock_text.called
            assert res["material_type"] == "CON"
            assert res["specs"]["mounting"] == "TH"
            assert res["specs"]["pin_number"] == "4 pin"

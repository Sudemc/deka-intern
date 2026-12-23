"""TDD tests for API-First resolution across all searches (JLCPCB/LCSC + DigiKey + Mouser -> LLM fallback)."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch
import pytest
from starlette.testclient import TestClient

from bom_enricher.comparison import load_rulebook
from bom_enricher.component_store import ComponentStore
from bom_enricher.datasheet_analyzer import analyze_part_number
from bom_enricher.web import app


@pytest.fixture(scope="module")
def rulebook():
    return load_rulebook(Path("data/rules.xlsx"))


def test_jlcpcb_catalog_provider_parses_exact_match_and_attributes(rulebook):
    from bom_enricher.providers import JLCPCBCatalogProvider

    provider = JLCPCBCatalogProvider()
    assert provider.is_configured() is True

    fake_resp = MagicMock(status_code=200)
    fake_resp.json.return_value = {
        "code": 200,
        "data": {
            "componentPageInfo": {
                "total": 2,
                "list": [
                    {
                        "componentModelEn": "XL358D",
                        "componentBrandEn": "XINLUDA",
                        "componentTypeEn": "Operational Amplifier",
                        "secondSortName": "Amplifiers/Comparators",
                        "componentSpecificationEn": "SOP-8",
                        "describe": "Operational Amplifier",
                        "dataManualUrl": "",
                        "stockCount": 5000,
                        "attributes": [],
                    },
                    {
                        "componentModelEn": "LM358DR",
                        "componentBrandEn": "Texas Instruments",
                        "componentTypeEn": "Operational Amplifier",
                        "secondSortName": "Amplifiers/Comparators",
                        "componentSpecificationEn": "SOIC-8",
                        "describe": "3V~32V SOIC-8 Operational Amplifier ROHS",
                        "dataManualUrl": "https://www.lcsc.com/datasheet/LM358DR.pdf",
                        "stockCount": 2500,
                        "attributes": [
                            {"attribute_name_en": "Operating Temperature", "attribute_value_name": "0℃~+70℃"},
                            {"attribute_name_en": "Output Current", "attribute_value_name": "20mA"},
                            {"attribute_name_en": "Single supply", "attribute_value_name": "3V~32V"},
                        ],
                    },
                ],
            }
        },
    }

    with patch("httpx.post", return_value=fake_resp):
        res = provider.lookup_part("LM358DR", rulebook=rulebook)

    assert res is not None
    assert res["source"] == "jlcpcb_api"
    assert res["material_type"] == "AMP"
    assert res["manufacturer"] == "Texas Instruments"
    assert res["specs"]["package"] == "SOIC-8"
    assert res["specs"]["mounting"] == "SMD"
    assert res["datasheet_url"] == "https://www.lcsc.com/datasheet/LM358DR.pdf"


def test_jlcpcb_catalog_provider_normalizes_plugin_th_power_mw_and_mosfet_channel(rulebook):
    from bom_enricher.providers import JLCPCBCatalogProvider

    provider = JLCPCBCatalogProvider()

    # 1. Through-hole MOSFET (TO-220, N-Channel, 60V, 50A)
    mosfet_resp = MagicMock(status_code=200)
    mosfet_resp.json.return_value = {
        "code": 200,
        "data": {
            "componentPageInfo": {
                "list": [
                    {
                        "componentModelEn": "IRFZ44N",
                        "componentBrandEn": "Infineon Technologies",
                        "componentTypeEn": "MOSFETs",
                        "secondSortName": "Transistors/Thyristors",
                        "componentSpecificationEn": "TO-220",
                        "describe": "60V 50A N-Channel TO-220 MOSFETs ROHS",
                        "dataManualUrl": "https://www.lcsc.com/datasheet/IRFZ44N.pdf",
                        "stockCount": 1000,
                        "attributes": [
                            {"attribute_name_en": "Drain to Source Voltage", "attribute_value_name": "60V"},
                            {"attribute_name_en": "Current - Continuous Drain(Id)", "attribute_value_name": "50A"},
                        ],
                    }
                ]
            }
        },
    }
    with patch("httpx.post", return_value=mosfet_resp):
        res_fet = provider.lookup_part("IRFZ44N", rulebook=rulebook)
    assert res_fet is not None
    assert res_fet["material_type"] == "FET"
    assert res_fet["specs"]["mounting"] == "TH"
    assert res_fet["specs"]["package"] == "TO-220"
    assert res_fet["specs"]["fet_channel"] == "N Channel"
    assert res_fet["specs"]["voltage"] == "60V"
    assert res_fet["specs"]["current"] == "50A"

    # 2. Resistor with Power(Watts) in mW (125mW -> 1/8W)
    res_resp = MagicMock(status_code=200)
    res_resp.json.return_value = {
        "code": 200,
        "data": {
            "componentPageInfo": {
                "list": [
                    {
                        "componentModelEn": "RC0805FR-0710KL",
                        "componentBrandEn": "YAGEO",
                        "componentTypeEn": "Chip Resistor - Surface Mount",
                        "secondSortName": "Resistors",
                        "componentSpecificationEn": "0805",
                        "describe": "10kΩ 125mW ±1% 0805 Chip Resistor",
                        "dataManualUrl": "https://www.lcsc.com/datasheet/RC0805.pdf",
                        "stockCount": 9000,
                        "attributes": [
                            {"attribute_name_en": "Resistance", "attribute_value_name": "10kΩ"},
                            {"attribute_name_en": "Power(Watts)", "attribute_value_name": "125mW"},
                            {"attribute_name_en": "Tolerance", "attribute_value_name": "±1%"},
                            {"attribute_name_en": "Type", "attribute_value_name": "Thick Film Resistor"},
                        ],
                    }
                ]
            }
        },
    }
    with patch("httpx.post", return_value=res_resp):
        res_r = provider.lookup_part("RC0805FR-0710KL", rulebook=rulebook)
    assert res_r is not None
    assert res_r["material_type"] == "RES"
    assert res_r["specs"]["resistance_str"] == "10k"
    assert res_r["specs"]["wattage"] == "1/8W"
    assert res_r["specs"]["package"] == "0805"


def test_api_always_runs_automatically_even_when_mpn_decoder_matches(tmp_path: Path, rulebook):
    store = ComponentStore(tmp_path / "api_first.db")
    fake_jlc = MagicMock()
    fake_jlc.is_configured.return_value = True
    fake_jlc.lookup_part.return_value = {
        "source": "jlcpcb_api",
        "part_number": "STM32F407VGT6",
        "material_type": "MCU",
        "confidence": 0.95,
        "manufacturer": "STMicroelectronics",
        "description": "ARM Cortex-M4 168MHz 1MB LQFP-100",
        "category": "Microcontrollers (MCU/MPU/SOC)",
        "datasheet_url": "https://www.lcsc.com/datasheet/STM32F407VGT6.pdf",
        "specs": {
            "mounting": "SMD",
            "package": "LQFP-100",
            "manufacturer": "STMicroelectronics",
        },
    }
    fake_web = MagicMock()
    fake_web.lookup_part.return_value = None

    # Even though Tier 2 MPN decoder knows STM32F407VGT6, API MUST run automatically!
    res = analyze_part_number(
        "STM32F407VGT6",
        rulebook=rulebook,
        store=store,
        jlcpcb_provider=fake_jlc,
        public_web_resolver=fake_web,
    )
    assert fake_jlc.lookup_part.called
    assert res["analysis_method"] == "distributor_api"
    assert res["resolution_source"] == "jlcpcb_api"
    assert res["datasheet_url"] == "https://www.lcsc.com/datasheet/STM32F407VGT6.pdf"
    assert res["suggested_erp_code"] == "MCUSZA3S64-ST"


def test_when_apis_miss_falls_back_to_cloud_llm_then_local_ollama(tmp_path: Path, rulebook):
    store = ComponentStore(tmp_path / "llm_fb.db")
    fake_jlc = MagicMock()
    fake_jlc.is_configured.return_value = True
    fake_jlc.lookup_part.return_value = None
    fake_web = MagicMock()
    fake_web.lookup_part.return_value = None

    fake_cloud = MagicMock()
    fake_cloud.is_available.return_value = False

    fake_ollama = MagicMock()
    fake_ollama.is_available.return_value = True
    fake_ollama.resolve_part_number.return_value = {
        "material_type": "ICR",
        "confidence": 0.90,
        "manufacturer": "Texas Instruments",
        "specs": {
            "mounting": "SMD",
            "package": "SOT-23-5",
            "type_regulator": "Linear Regulator",
            "regulator_voltage": "3.3V",
            "regulator_current": "300mA",
            "manufacturer": "Texas Instruments",
        },
    }

    res = analyze_part_number(
        "TPS7A0533PDBVR-CUSTOM",
        rulebook=rulebook,
        store=store,
        jlcpcb_provider=fake_jlc,
        public_web_resolver=fake_web,
        cloud_client=fake_cloud,
        vision_client=fake_ollama,
    )
    assert fake_jlc.lookup_part.called
    assert fake_ollama.resolve_part_number.called
    assert res["material_type"] == "ICR"
    assert res["specs"]["package"] == "SOT-23-5"
    assert res["analysis_method"] == "hybrid_llm"


def test_stale_unverified_mpn_decoder_cache_does_not_block_live_api(tmp_path: Path, rulebook):
    store = ComponentStore(tmp_path / "stale_cache.db")
    # Seed a broken unverified cache entry (like old RC0805FR-0710KL -> '—')
    store.upsert(
        part_number="RC0805FR-0710KL",
        material_type="RES",
        specs={"mounting": "SMD"},
        erp_code="—",
        suggested_description="—",
        rich_description="—",
        confidence=0.90,
        source="pdf_analysis",
        is_verified=False,
    )

    fake_jlc = MagicMock()
    fake_jlc.is_configured.return_value = True
    fake_jlc.lookup_part.return_value = {
        "source": "jlcpcb_api",
        "part_number": "RC0805FR-0710KL",
        "material_type": "RES",
        "confidence": 0.96,
        "manufacturer": "Yageo",
        "description": "10k 1% 1/8W 0805",
        "category": "Chip Resistor",
        "datasheet_url": "https://www.lcsc.com/datasheet/RC0805.pdf",
        "specs": {
            "mounting": "SMD",
            "package": "0805",
            "resistance_str": "10k",
            "tolerance": "1%",
            "wattage": "1/8W",
            "manufacturer": "Yageo",
        },
    }
    res = analyze_part_number(
        "RC0805FR-0710KL",
        rulebook=rulebook,
        store=store,
        jlcpcb_provider=fake_jlc,
        public_web_resolver=MagicMock(lookup_part=MagicMock(return_value=None)),
    )
    assert fake_jlc.lookup_part.called
    assert res["suggested_erp_code"] == "RESSS31002FD8GN-YG"
    assert res["datasheet_url"] == "https://www.lcsc.com/datasheet/RC0805.pdf"


def test_system_status_reports_jlcpcb_api_active(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DEKA_COMPONENT_DB", str(tmp_path / "st.db"))
    client = TestClient(app)
    r = client.get("/api/system/status")
    assert r.status_code == 200
    assert r.json()["distributor_apis"]["jlcpcb"]["configured"] is True


def test_bcx5416e6327htsa1_transistor_resolution_with_packaging_suffix_relaxation(tmp_path: Path, rulebook):
    from bom_enricher.mpn_decoder import decode_universal_mpn
    from bom_enricher.providers import JLCPCBCatalogProvider, generate_mpn_search_variants

    # 1. Query search variants must generate relaxed Infineon OPN codes & gain hyphenation
    variants = generate_mpn_search_variants("BCX5416E6327HTSA1")
    assert "BCX5416E6327HTSA1" in variants
    assert "BCX54-16E6327" in variants
    assert "BCX54-16" in variants

    # 2. Tier 2: Deterministic MPN decoder decodes BCX54 transistor family
    dec = decode_universal_mpn("BCX5416E6327HTSA1")
    assert dec.get("material_type") == "TRA"
    assert dec["specs"]["tra_type"] == "NPN"
    assert dec["specs"]["package"] == "SOT-89"
    assert dec["specs"]["mounting"] == "SMD"

    # 3. Tier 3: JLCPCB Catalog Provider suffix relaxation finds the exact part
    provider = JLCPCBCatalogProvider()
    fake_empty_resp = MagicMock(status_code=200)
    fake_empty_resp.json.return_value = {"code": 200, "data": {"componentPageInfo": {"list": []}}}

    fake_infineon_resp = MagicMock(status_code=200)
    fake_infineon_resp.json.return_value = {
        "code": 200,
        "data": {
            "componentPageInfo": {
                "list": [
                    {
                        "componentModelEn": "BCX54-16E6327",
                        "componentBrandEn": "Infineon Technologies",
                        "componentTypeEn": "Bipolar (BJT)",
                        "secondSortName": "Transistors/Thyristors",
                        "componentSpecificationEn": "SOT-89-4",
                        "describe": "1 NPN 100 100MHz 100nA 1A 2W 45V 500mV 5V NPN SOT-89-4 Bipolar (BJT) ROHS",
                        "dataManualUrl": "https://wmsc.lcsc.com/wmsc/upload/file/pdf/v2/lcsc/2401291325_Infineon-Technologies-BCX54-16E6327_C3196238.pdf",
                        "stockCount": 0,
                        "attributes": [
                            {"attribute_name_en": "Collector - Emitter Voltage VCEO", "attribute_value_name": "45V"},
                            {"attribute_name_en": "Current - Collector(Ic)", "attribute_value_name": "1A"},
                            {"attribute_name_en": "Pd - Power Dissipation", "attribute_value_name": "2W"},
                            {"attribute_name_en": "type", "attribute_value_name": "NPN"},
                            {"attribute_name_en": "DC Current Gain", "attribute_value_name": "100"},
                        ],
                    }
                ]
            }
        },
    }

    # Simulate: 1st raw query returns 0 hits, 2nd relaxed query 'BCX54-16E6327' returns Infineon part
    with patch("httpx.post", side_effect=[fake_empty_resp, fake_infineon_resp]):
        res_jlc = provider.lookup_part("BCX5416E6327HTSA1", rulebook=rulebook)

    assert res_jlc is not None
    assert res_jlc["source"] == "jlcpcb_api"
    assert res_jlc["material_type"] == "TRA"
    assert res_jlc["manufacturer"] in ("Infineon", "Infineon Technologies")
    assert res_jlc["specs"]["tra_type"] == "NPN"
    assert res_jlc["specs"]["package"] == "SOT-89"
    assert res_jlc["specs"]["mounting"] == "SMD"

    # 4. End-to-End Waterfall: analyze_part_number maps to DEKA ERP code
    store = ComponentStore(tmp_path / "bcx_test.db")
    fake_jlc = MagicMock()
    fake_jlc.is_configured.return_value = True
    fake_jlc.lookup_part.return_value = res_jlc

    full = analyze_part_number(
        "BCX5416E6327HTSA1",
        rulebook=rulebook,
        store=store,
        jlcpcb_provider=fake_jlc,
        public_web_resolver=MagicMock(lookup_part=MagicMock(return_value=None)),
    )
    assert full["material_type"] == "TRA"
    assert full["suggested_erp_code"] == "TRASSD1C30-IN"
    assert "BCX54-16" in full["suggested_description"]
    assert "Infineon" in full["suggested_description"]


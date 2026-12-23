"""Regression tests for ICC resolution, Non-Standard 00 padding, type_interface, and customer-wrapped PNs."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock

import pytest

from bom_enricher.component_store import ComponentStore
from bom_enricher.datasheet_analyzer import (
    analyze_datasheet,
    analyze_part_number,
    get_default_rulebook,
    map_specs_to_erp,
)
from bom_enricher.providers import extract_icc_type_interface, extract_inline_brand_hint


@pytest.fixture(scope="module")
def rulebook():
    rb = get_default_rulebook()
    assert rb is not None
    return rb


def test_esp32_wroom_32e_full_erp_and_non_standard_padding(rulebook):
    """ESP32-WROOM-32E with custom SMD,18x25.5mm package must map to ICCS000MA19-ES."""
    specs = {
        "mounting": "SMD",
        "package": "SMD,18x25.5mm",
        "type_interface": "Blue+Wifi Trans. Module",
        "value_pn": "ESP32-WROOM-32E",
        "manufacturer": "Espressif",
    }
    mappings, desc, code = map_specs_to_erp(rulebook, "ICC", specs)
    assert code == "ICCS000MA19-ES"
    assert desc == "SMD Non-Standard, Blue+Wifi Trans. Module, ESP32-WROOM-32E, Espressif Sys."
    pkg_m = next(m for m in mappings if m.attribute_name == "Package")
    assert pkg_m.erp_code == "00"
    assert "Non-Standard" in pkg_m.matched_erp_value


def test_turkish_dotted_i_and_customer_wrapped_pns(rulebook):
    """Turkish dotted İ and customer-wrapped MPNs must unwrap cleanly and preserve customer Q."""
    assert extract_inline_brand_hint("GENTEK (SHT40-AD1B-R2)", rulebook) == ("SHT40-AD1B-R2", "GENTEK")
    assert extract_inline_brand_hint("EATRON (74AHCT1G125GW-Q100)", rulebook) == ("74AHCT1G125GW-Q100", "EATRON")
    assert extract_inline_brand_hint("TRUWATT (CBU-IPEX)", rulebook) == ("CBU-IPEX", "TRUWATT")
    assert extract_inline_brand_hint("CR-HM-002-0026 (STKNX)", rulebook) == ("STKNX", "CORE")
    assert extract_inline_brand_hint("TUYA-WBR3", rulebook) == ("WBR3", "Tuya")

    res_devkit = analyze_datasheet(
        b"",
        text="SMD Non-Standard, Blue+Wifi Trans. Module, ESP32-DevKitC-32E, Espressif Sys.",
        part_number="ESP32-DEVKİTC-32E",
        rulebook=rulebook,
    )
    assert res_devkit["suggested_erp_code"] == "ICCS000MC02-ES"

    res_truwatt = analyze_datasheet(
        b"",
        text="SMD Non-Standard, Blue+Wifi Trans. Module, 2.4GHz, BK7231N, CBU-IPEX, TRUWATT (YTL)",
        part_number="TRUWATT (CBU-IPEX)",
        rulebook=rulebook,
    )
    assert res_truwatt["suggested_erp_code"] == "ICCS000MC71-TRU"


def test_icc_rulebook_authority_and_cc1101_not_capacitor(rulebook):
    """Exact DEKA ICC parts must not be overridden by generic AMP/ICL/ICM/CAP prefixes."""
    for erp, desc, pn in (
        ("ICCSA71BA80-TI", "SMD SC-70-6, Amplifiers, INA214AIDCKR, Texas Ins.", "INA214AIDCKR"),
        ("ICCSC01FB12-ETR", "SMD TSSOP-5, Bus Buffer, 74AHCT1G125GW-Q100, EATRON (Nexperia)", "EATRON (74AHCT1G125GW-Q100)"),
        ("ICCSI02GB09-WI", "SMD SOIC-8, Memory, Flash-Nor, IC, 32Mbit, SPI, W25Q32JVSNIM, Winbond", "W25Q32JVSNIM"),
        ("ICCSU60CA00-TI", "SMD QFN-20, RF Transciever, CC1101, TXRX Only, ISM<1GHZ, Texas Ins.", "CC1101RGPR"),
        ("ICCSZD31PA68-ST", "SMD VFQFPN24, KNX Transceiver, STKNXTR, 6.8V to 32V, ST Microelectronics", "STKNXTR"),
        ("ICCSZD31PA67-COR", "SMD VFQFPN24, KNX Transceiver, STKNX, CORE (STMicroelectronics)", "CR-HM-002-0026 (STKNX)"),
        ("ICCSIF0SA21-FT", "SMD SSOP-28, USB to Serial UART, FT232R, FTDI", "FT232RL"),
        ("ICCSZF90CA99-GEN", "SMD LGA, RF Transciever, LTE Cat 1 module, EG912UGLAC-I05-SNNSA, GENTEK (Quectel)", "GENTEK (EG912UGLAC-I05-SNNSA)"),
        ("ICCSZK0ZA98-GEN", "SMD TSSOP-8, Real-Time Clock (RTC) PCF85263ATT/AJ, GENTEK (NXP)", "GENTEK (PCF85263ATT/AJ)"),
        ("ICCSIN0ZC58-GEN", "SMD MSOP-8, Real-Time Clock (RTC), External Oscilattor, 1.2-5.5V, 500nA, BM8563EMA, GENTEK (GATEMODE)", "GENTEK (BM8563EMA)"),
    ):
        res = analyze_datasheet(b"", text=desc, part_number=pn, rulebook=rulebook)
        assert res["material_type"] == "ICC", f"{pn} misclassified as {res['material_type']}"
        assert res["suggested_erp_code"] == erp, f"{pn}: expected {erp}, got {res['suggested_erp_code']}"


def test_icc_type_interface_extraction_from_distributor_categories(rulebook):
    """Distributor categories (plural/compound) must map cleanly to DEKA ICC Attr 86."""
    assert (
        extract_icc_type_interface(
            "32KB SPI LQFP-48 Ethernet Controllers ROHS",
            category="Ethernet Controllers - Interface",
            part_number="W5500",
            rulebook=rulebook,
        )
        == "Ethernet Controller"
    )
    assert (
        extract_icc_type_interface(
            "PHY Transceiver RMII QFN-24 Ethernet Transceivers",
            category="Ethernet Transceivers - Interface",
            part_number="LAN8720A-CP-TR",
            rulebook=rulebook,
        )
        == "IC Transciever"
    )
    assert (
        extract_icc_type_interface(
            "2.4GHz Bluetooth4.2 ESP32-DOWD-V3 SMD,19.2x18mm WiFi Modules",
            category="WiFi Modules - IoT/Communication Modules",
            part_number="ESP32-WROOM-32UE-N8",
            rulebook=rulebook,
        )
        == "Blue+Wifi Trans. Module"
    )


def test_stale_unverified_icc_cache_without_type_interface_refreshes(tmp_path: Path, rulebook):
    """An unverified cached ICC record missing type_interface must not block fresh resolution."""
    store = ComponentStore(tmp_path / "stale_icc.db")
    store.upsert(
        part_number="ESP32-WROOM-32E",
        material_type="ICC",
        specs={"mounting": "SMD", "package": "SMD,18x25.5mm", "manufacturer": "Espressif", "value_pn": "ESP32-WROOM-32E"},
        erp_code="ICCSA19-ES",
        suggested_description="SMD ESP32-WROOM-32E, Espressif Sys.",
        rich_description="",
        confidence=0.96,
        source="cloud_llm_gemini",
        is_verified=False,
    )

    fake_jlc = MagicMock()
    fake_jlc.is_configured.return_value = True
    fake_jlc.lookup_part.return_value = {
        "source": "jlcpcb_api",
        "part_number": "ESP32-WROOM-32E",
        "material_type": "ICC",
        "confidence": 0.96,
        "manufacturer": "Espressif",
        "category": "WiFi Modules",
        "description": "2.4GHz WiFi + Bluetooth BLE Module SMD,18x25.5mm",
        "specs": {"mounting": "SMD", "package": "SMD,18x25.5mm", "manufacturer": "Espressif"},
    }

    res = analyze_part_number(
        "ESP32-WROOM-32E",
        rulebook=rulebook,
        store=store,
        digikey_provider=MagicMock(is_configured=MagicMock(return_value=False)),
        mouser_provider=MagicMock(is_configured=MagicMock(return_value=False)),
        jlcpcb_provider=fake_jlc,
        public_web_resolver=MagicMock(is_configured=MagicMock(return_value=False)),
        cloud_client=MagicMock(is_available=MagicMock(return_value=False)),
    )
    assert res["suggested_erp_code"] == "ICCS000MA19-ES"
    assert res["suggested_description"] == "SMD Non-Standard, Blue+Wifi Trans. Module, ESP32-WROOM-32E, Espressif Sys."
    refreshed = store.get("ESP32-WROOM-32E")
    assert refreshed is not None
    assert refreshed.erp_code == "ICCS000MA19-ES"
    assert refreshed.specs.get("type_interface") == "Blue+Wifi Trans. Module"

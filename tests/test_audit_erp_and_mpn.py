"""Regression tests for MPN decoding, classification, spec extraction, and DEKA ERP mapping audit findings."""

from __future__ import annotations

from pathlib import Path
import pytest

from bom_enricher.comparison import RuleBook, RuleEntry, load_rulebook
from bom_enricher.datasheet_analyzer import (
    analyze_datasheet,
    build_rich_description,
    classify_material_type,
    decode_manufacturer_pn,
    extract_component_specs,
    map_specs_to_erp,
    _lookup_pn_in_rulebook,
)
from bom_enricher.mpn_decoder import decode_universal_mpn, resolve_ic_package_and_mounting


@pytest.fixture(scope="module")
def rulebook() -> RuleBook:
    return load_rulebook(Path("data/rules.xlsx"))


def test_package_matching_never_maps_sot23_to_sot23_8(rulebook: RuleBook):
    # SOT-23 must match SOT23 (SA), NEVER SOT-23-8 (C4)
    mappings, desc, code = map_specs_to_erp(
        rulebook,
        "FET",
        {"mounting": "SMD", "package": "SOT-23", "fet_channel": "N Channel", "manufacturer": "Alpha & Omega"},
    )
    pkg_prop = next(m for m in mappings if "package" in m.attribute_name.lower())
    assert "SOT-23-8" not in pkg_prop.matched_erp_value
    assert pkg_prop.erp_code == "SA"
    assert pkg_prop.status == "TAM EŞLEŞTİ"

    # SOT-323 must match SOT323 (SC), NEVER SOT-323-6L (ZD5)
    mappings_323, _, _ = map_specs_to_erp(
        rulebook,
        "DIO",
        {"mounting": "SMD", "package": "SOT-323", "type_diode": "Schottky", "manufacturer": "Nexperia"},
    )
    pkg_323 = next(m for m in mappings_323 if "package" in m.attribute_name.lower())
    assert "SOT-323-6L" not in pkg_323.matched_erp_value
    assert pkg_323.erp_code == "SC"


def test_enum_matching_fet_channel_and_transistor_type_exact(rulebook: RuleBook):
    # P Channel MOSFET must NOT match N-P Channel ('3')
    m_fet, _, _ = map_specs_to_erp(
        rulebook,
        "FET",
        {"mounting": "SMD", "package": "SOT-23", "fet_channel": "P Channel", "manufacturer": "Alpha & Omega"},
    )
    ch_prop = next(m for m in m_fet if "channel" in m.attribute_name.lower())
    assert ch_prop.erp_code == "2"
    assert "N-P" not in ch_prop.matched_erp_value

    # NPN and PNP BJT must NOT match NPN/PNP ('4')
    for bjt_type, expected_code in [("NPN", "1"), ("PNP", "2")]:
        m_tra, _, _ = map_specs_to_erp(
            rulebook,
            "TRA",
            {"mounting": "SMD", "package": "SOT-23", "tra_type": bjt_type, "manufacturer": "Nexperia"},
        )
        t_prop = next(m for m in m_tra if "transistor" in m.attribute_name.lower() or "type" in m.attribute_name.lower())
        assert t_prop.erp_code == expected_code, f"{bjt_type} got {t_prop.matched_erp_value} ({t_prop.erp_code})"
        assert "NPN/PNP" not in t_prop.matched_erp_value


def test_resistor_value_exact_and_numeric_matching_no_substring_corruption(rulebook: RuleBook):
    cases = [
        ("0R", "R000"),
        ("1R", "1R00"),
        ("2R", "2R00"),
        ("5R", "5R00"),
        ("20R", "20R0"),
        ("1k", "1001"),
        ("2k", "2001"),
        ("20k", "2002"),
        ("2M", "2004"),
        ("2.2M", "2204"),
        ("4.7M", "4704"),
    ]
    for r_str, expected_code in cases:
        mappings, _, _ = map_specs_to_erp(
            rulebook,
            "RES",
            {"mounting": "SMD", "package": "0603", "resistance_str": r_str, "tolerance": "1%", "wattage": "1/10W"},
        )
        val_prop = next(m for m in mappings if "value" in m.attribute_name.lower())
        assert val_prop.erp_code == expected_code, (
            f"Resistance {r_str} mapped to {val_prop.matched_erp_value} ({val_prop.erp_code}) instead of {expected_code}"
        )


def test_physical_quantities_numeric_matching_no_substring_corruption(rulebook: RuleBook):
    # Wattage: 2W must NOT match 1/2W; 10W must NOT match 1/10W
    for watt, forbidden in [("2W", "1/2W"), ("3W", "1/3W"), ("10W", "1/10W")]:
        m_w, _, _ = map_specs_to_erp(rulebook, "RES", {"mounting": "TH", "wattage": watt})
        w_prop = next(m for m in m_w if "watt" in m.attribute_name.lower())
        assert forbidden not in w_prop.matched_erp_value, f"{watt} wrongly matched {w_prop.matched_erp_value}"

    # Fuse current: 3A != 6.3A, 0.5A == 500mA ('25')
    m_f3, _, _ = map_specs_to_erp(rulebook, "FUS", {"mounting": "SMD", "fuse_current": "3A"})
    f3 = next(m for m in m_f3 if "current" in m.attribute_name.lower())
    assert "6.3A" not in f3.matched_erp_value

    m_f05, _, _ = map_specs_to_erp(rulebook, "FUS", {"mounting": "SMD", "fuse_current": "0.5A"})
    f05 = next(m for m in m_f05 if "current" in m.attribute_name.lower())
    assert f05.status == "TAM EŞLEŞTİ"
    assert "500mA" in f05.matched_erp_value

    # Varistor AC voltage: 20VAC != 320VAC
    m_v, _, _ = map_specs_to_erp(rulebook, "VAR", {"mounting": "TH", "voltage_ac": "20VAC"})
    v_prop = next(m for m in m_v if "voltage" in m.attribute_name.lower())
    assert "320VAC" not in v_prop.matched_erp_value

    # Regulator voltage: 3V != 3.3V, 1V != 1.1V
    m_r3, _, _ = map_specs_to_erp(rulebook, "ICR", {"mounting": "SMD", "regulator_voltage": "3V"})
    r3 = next(m for m in m_r3 if "voltage" in m.attribute_name.lower())
    assert "3.3V" not in r3.matched_erp_value

    # Relay contact current: 2A != 12A
    m_rel, _, _ = map_specs_to_erp(rulebook, "REL", {"mounting": "TH", "relay_contact_current": "2A"})
    rc = next(m for m in m_rel if "current" in m.attribute_name.lower())
    assert "12A" not in rc.matched_erp_value


def test_ic_package_no_blind_soic8_and_accurate_packages():
    # Unknown IC must NOT hallucinate SOIC-8
    pkg, mnt = resolve_ic_package_and_mounting("MYSTERY-IC-9999")
    assert pkg == ""
    assert mnt == ""

    # TPS54302DDCR -> SOT-23-6 SMD (TI DDC package)
    tps = decode_manufacturer_pn("TPS54302DDCR")
    assert tps.get("package") == "SOT-23-6"
    assert tps.get("mounting") == "SMD"

    # DS18B20 -> TO-92 TH; DS18B20Z -> SOIC-8 SMD; DS18B20U -> MSOP-8 SMD
    ds_th = decode_universal_mpn("DS18B20")
    assert ds_th["package"] == "TO-92"
    assert ds_th["mounting"] == "TH"
    ds_soic = decode_universal_mpn("DS18B20Z+")
    assert ds_soic["package"] == "SOIC-8"
    assert ds_soic["mounting"] == "SMD"

    # AMS1117-3.3 -> SOT-223 SMD, 3.3V, 1A (not shadowed by blind SOIC-8!)
    ams = decode_manufacturer_pn("AMS1117-3.3")
    assert ams["material_type"] == "ICR"
    assert ams["package"] == "SOT-223"
    assert ams.get("regulator_voltage") == "3.3V"
    assert ams.get("regulator_current") == "1A"

    # LM7805CT -> TO-220 TH, 5V
    lm78 = decode_manufacturer_pn("LM7805CT")
    assert lm78["material_type"] == "ICR"
    assert lm78["package"] == "TO-220"
    assert lm78["mounting"] == "TH"
    assert lm78.get("regulator_voltage") == "5V"

    # STM32F407VGT6 -> LQFP-100 SMD
    stm = decode_manufacturer_pn("STM32F407VGT6")
    assert stm["material_type"] == "MCU"
    assert stm["package"] == "LQFP-100"
    assert stm["mounting"] == "SMD"

    # MP1484EN -> SOIC-8 SMD (not DIP-8 TH!)
    mp = decode_universal_mpn("MP1484EN")
    assert mp["package"] == "SOIC-8"
    assert mp["mounting"] == "SMD"
    assert mp["manufacturer"] in ("MPS", "Monolithic")

    # CH340G -> SOIC-16 SMD, WCH
    ch = decode_universal_mpn("CH340G")
    assert ch["package"] == "SOIC-16"
    assert ch["manufacturer"] == "WCH"


def test_esp32_classified_as_icc_and_not_soic8(rulebook: RuleBook):
    mat, _, _ = classify_material_type("", "ESP32-WROOM-32D", rulebook=rulebook)
    assert mat == "ICC"
    res = analyze_datasheet(b"", part_number="ESP32-WROOM-32D", rulebook=rulebook)
    assert res["material_type"] == "ICC"
    assert res["specs"].get("package") != "SOIC-8"


def test_manufacturer_codes_align_with_deka_rulebook(rulebook: RuleBook):
    # Taiyo Yuden must NOT map to TY ('Tray')
    ty = decode_universal_mpn("UMK107B7104KA-TR")
    assert ty.get("manufacturer_code") != "TY"
    mappings, _, code = map_specs_to_erp(rulebook, "CAP", ty)
    mfr_prop = next(m for m in mappings if m.attribute_name.strip().upper() == "Q")
    assert "Tray" not in mfr_prop.matched_erp_value
    assert mfr_prop.erp_code == "ZY5"

    # TDK must map to TK ('TDK,'), NOT TD ('Top Diode')
    tdk = decode_universal_mpn("C2012X7R1H104K125AA")
    m_tdk, _, _ = map_specs_to_erp(rulebook, "CAP", tdk)
    q_tdk = next(m for m in m_tdk if m.attribute_name.strip().upper() == "Q")
    assert q_tdk.erp_code == "TK"
    assert "Top Diode" not in q_tdk.matched_erp_value

    # Bare word "core" in datasheet text must NOT hijack manufacturer to CORE
    specs = extract_component_specs("MCU", "32-bit Arm Cortex-M4 core microcontroller, 168 MHz", "UNKNOWN-MCU-1", rulebook=rulebook)
    assert specs.get("manufacturer") != "CORE"


def test_cover_title_patterns_do_not_misclassify_ic_body_mentions():
    # LM358 cover mentioning external resistors must stay AMP, not RES
    mat1, _, _ = classify_material_type(
        "--- PAGE 1 ---\nLM358 Dual Operational Amplifier\nFeatures:\n- Works with standard fixed resistors and ceramic chip capacitors\n--- PAGE 2 ---",
        "LM358DR",
    )
    assert mat1 == "AMP"

    # TPS54302 cover mentioning ceramic chip capacitor / inductor in Features must stay ICS
    mat2, _, _ = classify_material_type(
        "--- PAGE 1 ---\nTPS54302 4.5-V to 28-V Input, 3-A Output Synchronous Step-Down Converter\nApplications:\nRequires external inductor and ceramic chip capacitor\n--- PAGE 2 ---",
        "TPS54302DDCR",
    )
    assert mat2 == "ICS"

    # ESP32-WROOM-32D cover mentioning 40 MHz crystal must stay ICC, not CRY
    mat3, _, _ = classify_material_type(
        "--- PAGE 1 ---\nESP32-WROOM-32D Wi-Fi + Bluetooth + BLE MCU Module\nIntegrated 40 MHz crystal and 4 MB SPI flash\n--- PAGE 2 ---",
        "ESP32-WROOM-32D",
    )
    assert mat3 == "ICC"


def test_lookup_pn_in_rulebook_respects_custom_rulebook():
    custom_rb = RuleBook(
        entries=(
            RuleEntry(
                material_type="MCU",
                attribute_code="3",
                attribute_name="Value Microcontroller",
                value="Z99",
                value_description="CUSTOMMCU9999,",
                language="EN",
                sort_order="30",
                prefix="",
                suffix="",
            ),
        ),
        by_type_attribute={},
        manufacturers=(),
    )
    hit = _lookup_pn_in_rulebook("CUSTOMMCU9999", rulebook=custom_rb)
    assert hit == ("MCU", "CUSTOMMCU9999")


def test_spec_extractor_and_tolerance_fixes(rulebook: RuleBook):
    # FUS regex must capture only current value (group 1), not 'RATEDCURRENT:500MA'
    fus_specs = extract_component_specs("FUS", "SMD Fuse Rated Current: 500mA 63V", "FUSE-TEST", rulebook=rulebook)
    assert fus_specs.get("fuse_current") == "500mA"

    # Decimal tolerance 0.5% must NOT be truncated to '%0'
    res_specs = extract_component_specs("RES", "Precision Resistor 10k ±0.5% 0603", "TEST-RES-1", rulebook=rulebook)
    assert res_specs.get("tolerance") in ("%0.5", "0.5%")

    # Vishay 0-ohm jumper Z tolerance must be Jumper, NOT capacitor +80/-20%
    jumper = decode_universal_mpn("CRCW04020000Z0ED")
    assert jumper["resistance_str"] == "0R"
    assert jumper["tolerance"] == "Jumper"

    # pF tolerance (±0.25pF) must match rulebook
    m_pf, _, _ = map_specs_to_erp(
        rulebook,
        "CAP",
        {"mounting": "SMD", "package": "0402", "capacitance_str": "10pF", "voltage": "50V", "tolerance": "±0.25pF", "special_def": "C0G"},
    )
    tol_prop = next(m for m in m_pf if "tolerance" in m.attribute_name.lower())
    assert tol_prop.status == "TAM EŞLEŞTİ"

    # DIO text mentioning 'Marking code M3' must NOT hijack voltage/current to M3 (200V 1A)
    dio_specs = extract_component_specs(
        "DIO",
        "Schottky Barrier Diode 40V 3A SMB. Package Marking code M3.",
        "SS34",
        rulebook=rulebook,
    )
    assert dio_specs.get("voltage") == "40V"
    assert dio_specs.get("current") == "3A"

    # Universal Semantic Matcher must NOT pollute ICC Type Interface with 'ICC' or REL with '12V'
    m_icc, _, _ = map_specs_to_erp(
        rulebook,
        "ICC",
        {"material_type": "ICC", "mounting": "SMD", "package": "SOIC-16", "value_pn": "MAX3232", "manufacturer": "Maxim"},
    )
    type_icc = [m for m in m_icc if "type interface" in m.attribute_name.lower()]
    for prop in type_icc:
        assert prop.extracted_value != "ICC"

    # Whitespace in material_type_override must be stripped
    res_ws = analyze_datasheet(b"", part_number="ESP32-WROOM-32D", material_type_override=" icc ", rulebook=rulebook)
    assert res_ws["material_type"] == "ICC"
    assert not res_ws["erp_code"].startswith("ICC ICC")


def test_integrity_mlcc_template_preserves_hidden_slots(rulebook):
    from bom_enricher.canonical_rules import build_dictionary_gap_report

    mappings, _, code = map_specs_to_erp(rulebook, "CAP", {
        "mounting": "SMD", "package": "0603", "capacitance_str": "100nF",
        "tolerance": "10%", "special_def": "X7R", "voltage": "50V", "manufacturer": "QXFabricator",
    })
    _, template = build_dictionary_gap_report("CAP", mappings, code)
    assert template == "CAPSS21003C7K000GA-[YENİ_Q]"


@pytest.mark.parametrize("stored_code, expected", [
    ("TRFSD00007-WU", "TRFSD00007-WU"),
    ("TRFSD00007-TK", "TRFSD000XX-WU"),
    ("TRFSD123456-WU", "TRFSD000XX-WU"),
])
def test_integrity_legacy_counter_round_trip(tmp_path, rulebook, stored_code, expected):
    from bom_enricher.component_store import ComponentStore
    from bom_enricher.datasheet_analyzer import analyze_part_number

    store = ComponentStore(tmp_path / "cache.db")
    store.upsert(part_number="744231091", material_type="TRF", source="jlcpcb_api", confidence=0.98,
                 specs={"mounting": "SMD", "manufacturer": "Wurth", "type_transformer": "Choke Coil"},
                 erp_code=stored_code, suggested_description="", rich_description="")
    result = analyze_part_number("744231091", store=store, rulebook=rulebook)
    assert result["erp_code"] == expected
    assert not result["is_verified"]
    assert analyze_part_number("744231091", store=store, rulebook=rulebook, serial_counter="9")["erp_code"] == "TRFSD00009-WU"
    assert store.get("744231091").erp_code == stored_code


@pytest.mark.parametrize("mat, specs", [
    ("RES", {}), ("RES", {"package": "0603"}), ("INVALID", {"package": "0603"}),
    ("RES", {"package": "0603", "resistance_str": "10k"}),
    ("RES", {"resistance_str": "10k", "package": "0603", "manufacturer": "UnknownBrandXYZ"}),
    ("TRF", {"mounting": "SMD", "manufacturer": "Wurth", "type_transformer": "Choke Coil"}),
])
def test_integrity_incomplete_record_cannot_be_verified(tmp_path, rulebook, mat, specs):
    from bom_enricher.component_store import ComponentStore

    store = ComponentStore(tmp_path / "cache.db")
    with pytest.raises(ValueError):
        store.verify_and_save(part_number="TEST-888", material_type=mat, specs=specs, rulebook=rulebook)
    assert store.get("TEST-888") is None


def test_integrity_excel_never_labels_unknown_or_placeholder_as_success(tmp_path, rulebook):
    from openpyxl import load_workbook
    from bom_enricher.datasheet_analyzer import analyze_single_datasheet, generate_datasheet_excel_report

    records = [analyze_single_datasheet(pn + ".pdf", b"", rulebook, pn) for pn in ("ZZXQ554433", "744231091")]
    path = tmp_path / "report.xlsx"
    generate_datasheet_excel_report(records, path)
    wb = load_workbook(path)
    try:
        sheet = wb.worksheets[0]
        assert "bulunamadı" in sheet["N2"].value.lower()
        assert "sayaç" in sheet["N3"].value.lower()
    finally:
        wb.close()


def test_integrity_approved_connector_keeps_dictionary_default_pitch(tmp_path, rulebook):
    from bom_enricher.component_store import ComponentStore
    from bom_enricher.datasheet_analyzer import analyze_part_number

    store = ComponentStore(tmp_path / "connector.db")
    store.upsert(part_number="TEST-6PIN", material_type="CON", source="verified_human",
                 is_verified=True, confidence=1.0, erp_code="CONSAG0B00621037-AM", suggested_description="",
                 specs={"type_connector": "Board to Board Konnektör", "mounting": "SMD", "angle": "180°(Dik)",
                        "manufacturer": "Amphenol ICC", "manufacturer_code": "AM", "pin_number": "6 pin",
                        "pin_type": "Dişi", "serial_counter": "1037"})
    result = analyze_part_number("TEST-6PIN", store=store, rulebook=rulebook)
    assert result["analysis_method"] == "memory_cache"
    assert result["is_verified"]
    assert result["erp_code"] == "CONSAG0B00621037-AM"
    override = analyze_part_number("TEST-6PIN", store=store, rulebook=rulebook, serial_counter="1111")
    assert not override["is_verified"]


def test_integrity_manual_counter_does_not_create_auto_cache(tmp_path, rulebook):
    from unittest.mock import MagicMock
    from bom_enricher.component_store import ComponentStore
    from bom_enricher.datasheet_analyzer import analyze_part_number

    store = ComponentStore(tmp_path / "counter.db")
    distributor = MagicMock()
    distributor.lookup_part.return_value = {
        "source": "jlcpcb_api", "part_number": "744231091", "material_type": "TRF",
        "confidence": 0.98,
        "specs": {"mounting": "SMD", "manufacturer": "Wurth", "type_transformer": "Choke Coil"},
    }
    result = analyze_part_number("744231091", store=store, rulebook=rulebook,
                                 jlcpcb_provider=distributor, serial_counter="00042")
    assert result["erp_code"] == "TRFSD00042-WU"
    assert store.get("744231091") is None

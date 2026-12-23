"""Cross-type tests for canonical_overrides.json, schema-driven electronic types (ICM/ICD/ICB/ICL/FLT/ENC/SPK/LED-CCT),
and the explicit dictionary_gaps / suggested_erp_template contract for new Canias values."""

from __future__ import annotations

import pytest

from bom_enricher.canonical_rules import (
    build_dictionary_gap_report,
    get_canonical_mfr_aliases,
    get_serial_counter_value,
    load_canonical_overrides,
    recover_blank_rule_value,
)
from bom_enricher.datasheet_analyzer import (
    CORE_ATTRIBUTES_BY_TYPE,
    CRITICAL_SPECS_BY_MATERIAL_TYPE,
    analyze_datasheet,
    analyze_single_datasheet,
    extract_component_specs,
    get_default_rulebook,
    map_specs_to_erp,
)


@pytest.fixture(scope="module")
def rulebook():
    rb = get_default_rulebook()
    assert rb is not None
    return rb


def test_canonical_overrides_loaded_and_covers_key_disambiguations():
    cfg = load_canonical_overrides()
    aliases = get_canonical_mfr_aliases()
    assert aliases["hiliwei tech"] == "HIT"
    assert aliases["nanjing mengya"] == "NA"
    assert aliases["liteon"] == "LO"
    assert aliases["maxim"] == "MM"
    assert aliases["honeywell"] == "HW"
    assert aliases["melexis"] == "MLX"
    assert recover_blank_rule_value("q", "Nanjing Mengya") == "NA"
    assert get_serial_counter_value("LDR", "6") == "006"
    assert get_serial_counter_value("LDR", None) == "0XX"
    assert get_serial_counter_value("TRF", "7") == "00007"
    assert get_serial_counter_value("TRF", None) == "000XX"
    assert "ICS" in cfg["package_prefer_2char_types"]


def test_all_active_electronic_types_registered_in_core_and_critical():
    required = {
        "RES", "CAP", "IND", "FER", "POT", "TER", "VAR", "FUS", "CRY", "LDR",
        "DIO", "FET", "TRA", "TRI", "SCR", "LED", "OPT",
        "AMP", "ICR", "ICS", "ICC", "MCU", "ICL", "ICM", "ICD", "ICB",
        "FLT", "TRF", "CON", "REL", "SWT", "BUZ", "DSP", "ANT", "BAH", "ADP", "MIC", "SPK", "ENC",
    }
    assert required.issubset(CORE_ATTRIBUTES_BY_TYPE.keys())
    assert required.issubset(CRITICAL_SPECS_BY_MATERIAL_TYPE.keys())


def test_icm_icd_icb_icl_flt_enc_spk_led_cct_schema_mapping(rulebook):
    # ICM: Memory with Size Memory (128Mb -> A7) + Value Memory (W25Q128JVSIM -> A08)
    icm_specs = extract_component_specs("ICM", "SMD SOIC-8, 128Mbit SPI Flash Memory, W25Q128JVSIM, Winbond", "W25Q128JVSIM", rulebook=rulebook)
    assert icm_specs["size_memory"] == "128Mb"
    _, _, icm_code = map_specs_to_erp(rulebook, "ICM", icm_specs)
    assert icm_code == "ICMSI0A7A08-WI"

    # ICD: LED Driver (Led Sürücü -> 3, AL8860Q -> A9)
    icd_specs = extract_component_specs("ICD", "SMD SOT-23-5, LED Driver, AL8860Q, Diodes", "AL8860Q", rulebook=rulebook)
    assert icd_specs["type_driver"] == "Led Sürücü"
    _, _, icd_code = map_specs_to_erp(rulebook, "ICD", icd_specs)
    assert icd_code == "ICDSSB3A9-DI"

    # ICB: Battery Charger (Battery Chargers -> 3, BQ24080DRCR -> A4)
    icb_specs = extract_component_specs("ICB", "SMD VSON-10, Battery Charger IC, BQ24080DRCR, Texas Ins.", "BQ24080DRCR", rulebook=rulebook)
    assert icb_specs["type_battery_ic"] == "Battery Chargers"
    icb_maps, _, _ = map_specs_to_erp(rulebook, "ICB", icb_specs)
    assert any(m.erp_code == "3" and "Batarya" in m.attribute_name for m in icb_maps)
    assert any(m.erp_code == "A4" and m.attribute_name.startswith("Value") for m in icb_maps)

    # ENC: Rotary Encoder (18 pulses -> B, serial counter)
    enc_specs = extract_component_specs("ENC", "TH Rotary Encoder, 18 pulses, 360 degree, Bourns", "PEC11R", rulebook=rulebook)
    enc_specs["serial_counter"] = "000001"
    enc_maps, _, _ = map_specs_to_erp(rulebook, "ENC", enc_specs)
    assert any(m.erp_code == "B" and "Encoder" in m.attribute_name for m in enc_maps)

    # SPK: Speaker (8 Ohm -> 1, 80dB -> 5, 15x3.5mm -> 1)
    spk_specs = extract_component_specs("SPK", "TH Speaker, 8 Ohm, 80dB, 15x3.5mm", "SPK-15", rulebook=rulebook)
    spk_maps, _, _ = map_specs_to_erp(rulebook, "SPK", spk_specs)
    codes = {m.attribute_name.strip(): m.erp_code for m in spk_maps}
    assert codes["Impedance Speaker"] == "1"
    assert codes["Sound Level Speaker"] == "5"
    assert codes["Size Speaker"] == "1"

    # LED: Serial Led Number holds real Kelvin color temp (4000K -> J) instead of bogus 0000XX
    led_specs = extract_component_specs("LED", "SMD 2835 Package, Neutral White LED, 4000K, Everlight", "2835-4000K", rulebook=rulebook)
    assert led_specs["color_temp"] == "4000K"
    led_maps, _, _ = map_specs_to_erp(rulebook, "LED", led_specs)
    cct_m = next(m for m in led_maps if m.attribute_name.strip() == "Serial Led Number")
    assert cct_m.erp_code == "J"
    assert cct_m.status == "TAM EŞLEŞTİ"


def test_dictionary_gap_report_and_template_contract(rulebook):
    """Unregistered Value or Q in rules.xlsx keeps suggested_erp_code intact and emits explicit template + gaps."""
    # Case 1: New SCR Value not yet in rules.xlsx (BT151S-500R,118)
    mappings, _, code = map_specs_to_erp(
        rulebook,
        "SCR",
        {"mounting": "SMD", "package": "DPAK", "value_pn": "BT151S-500R,118", "manufacturer": "NXP"},
    )
    assert code == "SCRSSM-NX"
    gaps, tmpl = build_dictionary_gap_report("SCR", mappings, code)
    assert tmpl == "SCRSSM[YENİ_DEĞER]-NX"
    assert len(gaps) == 1
    assert gaps[0]["placeholder"] == "[YENİ_DEĞER]"
    assert "BT151S-500R,118" in gaps[0]["reason"]

    # Case 2: Unregistered Q manufacturer code on TRF
    mappings_q, _, code_q = map_specs_to_erp(
        rulebook,
        "TRF",
        {"mounting": "SMD", "type_transformer": "Isolation Transformer", "serial_counter": "00082", "manufacturer": "UnknownNewVendorXYZ"},
    )
    gaps_q, tmpl_q = build_dictionary_gap_report("TRF", mappings_q, code_q)
    assert tmpl_q == "TRFSB00082-[YENİ_Q]"
    assert len(gaps_q) == 1
    assert gaps_q[0]["placeholder"] == "[YENİ_Q]"

    # Case 3: End-to-end analyze_single_datasheet serializes dictionary_gaps & suggested_erp_template via to_dict()
    res_obj = analyze_single_datasheet(
        "BT151S-500R,118.pdf",
        b"",
        rulebook,
        part_number_override="BT151S-500R,118",
        material_type_override="SCR",
        use_cache=False,
    )
    d = res_obj.to_dict()
    assert "dictionary_gaps" in d
    assert "suggested_erp_template" in d
    assert "[YENİ_DEĞER]" in d["suggested_erp_template"]

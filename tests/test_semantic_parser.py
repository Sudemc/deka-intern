"""Tests for semantic electrical component specification parser and comparison engine."""

from decimal import Decimal
import pytest

from bom_enricher.semantic_parser import (
    ElectricalSpecs,
    MultiElectricalSpecs,
    compare_descriptions,
    parse_specs,
    parse_specs_set,
)
from bom_enricher.comparison import split_multi_code
from bom_enricher.excel_io import is_valid_part_number


def test_multi_spec_extraction_ferrite_bead():
    text = "220 Ohms @ 100 MHz 1 Power Line Ferrite Bead 0805 (2012 Metric) 2A 45mOhm"
    specs = parse_specs_set(text)

    assert isinstance(specs, MultiElectricalSpecs)
    assert Decimal("220") in specs.resistances
    assert Decimal("0.045") in specs.resistances
    assert "0805" in specs.packages


def test_multi_spec_extraction_tantalum_cap():
    text = "10 \u00b5F Molded Tantalum Capacitors 16 V 1210 (3225 Metric) 800mOhm @ 100kHz"
    specs = parse_specs_set(text)

    assert isinstance(specs, MultiElectricalSpecs)
    assert Decimal("1e-5") in specs.capacitances
    assert Decimal("16") in specs.voltages
    assert "1210" in specs.packages
    assert Decimal("0.8") in specs.resistances


def test_backward_compatible_parse_specs():
    text = "100nF 50V 0805"
    legacy_specs = parse_specs(text)

    assert isinstance(legacy_specs, ElectricalSpecs)
    assert legacy_specs.capacitance_farad == Decimal("1e-7")
    assert legacy_specs.voltage_volt == Decimal("50")
    assert legacy_specs.package == "0805"


def test_ferrite_bead_multi_value_compatibility():
    cust = "220 Ohms @ 100 MHz 1 Power Line Ferrite Bead 0805 (2012 Metric) 2A 45mOhm"
    erp = "SMD 0805 Package, F.Bead: 220R, 2A, 45mOhm, Murata"

    issues = compare_descriptions(cust, erp)
    assert issues == [], f"Expected no contradiction but got: {issues}"


def test_tantalum_cap_compatibility():
    cust = "10 \u00b5F Molded Tantalum Capacitors 16 V 1210 (3225 Metric) 800mOhm @ 100kHz"
    erp = "10uF 16V 1210"

    issues = compare_descriptions(cust, erp)
    assert issues == [], f"Expected no contradiction but got: {issues}"


def test_genuine_resistance_mismatch_flagged():
    cust = "Resistor 100R 0805"
    erp = "Resistor 10k 0805"

    issues = compare_descriptions(cust, erp, mpn_matched=False)
    assert any("Direnç farklı" in issue for issue in issues)

    # Even with mpn_matched=True, severe contradiction (100R vs 10k) MUST still be flagged
    issues_shielded = compare_descriptions(cust, erp, mpn_matched=True)
    assert any("Direnç farklı" in issue for issue in issues_shielded)


def test_mpn_matched_shield_voltage_clamp_ratings():
    cust = "TVS Diode 5V Standoff"
    erp = "TVS Diode 9.2V Clamping"

    issues_unmatched = compare_descriptions(cust, erp, mpn_matched=False)
    assert any("Voltaj farklı" in issue for issue in issues_unmatched)

    issues_matched = compare_descriptions(cust, erp, mpn_matched=True)
    assert issues_matched == [], f"Expected shield to suppress clamp voltage variation, got: {issues_matched}"


def test_mpn_matched_shield_tolerance_variation():
    cust = "Resistor 10k 1%"
    erp = "Resistor 10k 5%"

    issues_unmatched = compare_descriptions(cust, erp, mpn_matched=False)
    assert any("Tolerans farklı" in issue for issue in issues_unmatched)

    issues_matched = compare_descriptions(cust, erp, mpn_matched=True)
    assert issues_matched == [], f"Expected shield to suppress tolerance difference, got: {issues_matched}"


def test_zero_ohm_resistor_comparison():
    # 0R vs 0R should be fully compatible
    issues_same = compare_descriptions("Resistor 0R 0805", "Resistor 0R 0805")
    assert issues_same == []

    # 0R vs 10R should flag a contradiction without DivisionByZero
    issues_diff = compare_descriptions("Resistor 0R 0805", "Resistor 10R 0805")
    assert any("Direnç farklı" in issue for issue in issues_diff)
    assert any("0R vs değerli direnç farkı" in issue for issue in issues_diff)


def test_exposed_helper_functions():
    assert callable(split_multi_code)
    assert callable(is_valid_part_number)
    codes = split_multi_code("RC0603FR-0710KL / BLM21PG221SN1D")
    assert "RC0603FR-0710KL" in codes
    assert "BLM21PG221SN1D" in codes
    assert is_valid_part_number("RC0603FR-0710KL") is True
    assert is_valid_part_number("SEE NOTE") is False


def test_jedec_diodes_and_cap_rcodes_do_not_parse_as_inductance():
    from bom_enricher.semantic_parser import parse_specs_set, compare_descriptions
    s_diode = parse_specs_set("1N4148")
    assert not s_diode.capacitances
    assert not s_diode.inductances
    s_cap = parse_specs_set("4u7 16V 0603")
    assert s_cap.capacitances and not s_cap.inductances
    assert compare_descriptions("1N4148", "1N4007 Rectifier Diode", mpn_matched=False) == []


def test_megaohm_vs_milliohm_and_resistor_arrays():
    from decimal import Decimal
    from bom_enricher.semantic_parser import parse_specs_set
    assert Decimal("10000000") in parse_specs_set("10M").resistances
    assert Decimal("10000000") in parse_specs_set("10MOhm").resistances
    assert Decimal("0.01") in parse_specs_set("10mOhm").resistances
    assert Decimal("10000") in parse_specs_set("4x10K 0603").resistances


def test_cross_category_color_polarity_frequency_and_mpn_matched_value_conflicts():
    from bom_enricher.semantic_parser import compare_descriptions
    assert compare_descriptions("100nF", "RES SMD 100R 1% 0402", mpn_matched=False)
    assert compare_descriptions("Red LED 0603", "Yellow LED 0603", mpn_matched=False)
    assert compare_descriptions("NPN SOT-23", "PNP SOT-23", mpn_matched=False)
    assert compare_descriptions("8MHz", "16MHz Crystal", mpn_matched=False)
    assert compare_descriptions("4.7K 0603", "SMD 0603, 10k, %1, Yageo", mpn_matched=True)
    assert compare_descriptions("100nF 0402", "SMD 0805 Package, 100nF", mpn_matched=True)


def test_pure_inductor_vs_capacitor_triggers_material_type_conflict():
    from bom_enricher.semantic_parser import compare_descriptions
    issues = compare_descriptions("100nF", "10uH Inductor", mpn_matched=False)
    assert issues == ["Açıklama Çelişkisi (Malzeme Tipi farklı: Müşteri Kapasitör, ERP Endüktans)"]



def test_mohms_plural_parsed_as_megohm():
    cust = '1 MOhms ±0.1% 0.1W, 1/10W Chip Resistor 0603 (1608 Metric) Thin Film'
    erp = 'SMD 0603 Package, 1M, %0.1, 1/10W, Thin Film, General, Yageo'
    issues = compare_descriptions(cust, erp, mpn_matched=True)
    assert issues == []


def test_minimum_voltage_specification_satisfied_by_higher_erp_voltage():
    from bom_enricher.semantic_parser import compare_descriptions
    # Customer asks for minimum 35V ("35V ve üzeri olmalı"), ERP provides 50V -> Valid, 0 issues
    issues_35v = compare_descriptions("47uF - 35V ve üzeri olmalı", "SMD Aluminium Elec., 47uF, 50V", mpn_matched=True)
    assert issues_35v == []

    # Customer asks for minimum 200V ("200V üzeri olmalı."), ERP provides 630V -> Valid, 0 issues
    issues_200v = compare_descriptions("1210B473K631NT 47nF - 200V üzeri olmalı.", "SMD 1210 Package, 47nF, 630V", mpn_matched=True)
    assert issues_200v == []


def test_osram_led_color_prefix_inference_and_non_led_guards():
    from bom_enricher.semantic_parser import compare_descriptions, parse_specs_set

    assert "YELLOW" in parse_specs_set("LED LY.G6SP.02 (8D5F-G3R3-56) AECQ").colors
    assert "AMBER" in parse_specs_set("LED LA.G6SP.02 (8E5F-G3R3-24) AECQ").colors
    assert "AMBER" in parse_specs_set("LED LA.A67F (AABB-3A4B-24) AECQ").colors
    assert "RED" in parse_specs_set("LED LS-G6SP AECQ").colors

    # Non-LED components must NOT trigger false color extraction
    assert not parse_specs_set("Inductor LB2012T100K 10uH").colors
    assert not parse_specs_set("RES LR1206 0.1R 1%").colors
    assert not parse_specs_set("IC Audio Amp LA4425").colors
    assert not parse_specs_set("OPAMP LM2903BYDT SOIC-8").colors

    # Explicit color word takes precedence over Osram prefix
    assert parse_specs_set("Amber LED LS-G6SP").colors == frozenset({"AMBER"})

    issues = compare_descriptions(
        "LED LY.G6SP.02 (8D5F-G3R3-56) AECQ",
        "SMD 6-SMD, Amber, BIN: 5F, Q65113A6948, AEC-Q102, Osram",
        mpn_matched=False,
    )
    assert any("Renk farklı" in i for i in issues), f"Expected color conflict, got: {issues}"


    # But if ERP provides LOWER voltage (e.g. 25V < 35V), it MUST still trigger contradiction
    issues_lower = compare_descriptions("47uF - 35V ve üzeri olmalı", "SMD Aluminium Elec., 47uF, 25V", mpn_matched=True)
    assert any("Voltaj farklı" in iss for iss in issues_lower)


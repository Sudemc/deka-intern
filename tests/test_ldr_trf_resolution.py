"""Regression tests for LDR and TRF ERP resolution, common-mode choke classification, and serial formatting."""

from __future__ import annotations

import pytest

from bom_enricher.datasheet_analyzer import (
    classify_material_type,
    extract_component_specs,
    get_default_rulebook,
    map_specs_to_erp,
)
from bom_enricher.providers import _classify_distributor_category, extract_inline_brand_hint


@pytest.fixture(scope="module")
def rulebook():
    rb = get_default_rulebook()
    assert rb is not None
    return rb


@pytest.mark.parametrize(
    "expected_erp,mat_type,desc,mpn,serial_no",
    [
        # LDR (3-digit serial, Radial=TR, pitch before lead-length clause, Senba=SE / Excelitas=EX)
        ("LDRTTR6006-SE", "LDR", "TH Radial, 3mm, Bacak Uzunluğu : 32mm, Senba", "GL5537-1", "006"),
        ("LDRTTRG001-EX", "LDR", "TH Radial, 5mm, Bacak Uzunluğu: 4mm, Excelitas", "GL5537-1 HJP", "001"),
        ("LDRTTRG002-SE", "LDR", "TH Radial, 5mm, Bacak Uzunluğu: 4mm, Senba", "GL5537-1-4MM", "002"),
        # TRF Common-Mode Chokes (SMD & TH, 5-digit serial, Type=D)
        ("TRFSD00007-WU", "TRF", "SMD Choke Coil, 2 Line Common Mode, 50V, 370mA, Wurth", "744231091", "00007"),
        ("TRFSD00025-TK", "TRF", "SMD Choke Coil, 51 uH, AEC-Q200, Tdk", "ACT45B-510-2P-TL003", "00025"),
        ("TRFSD00026-Z6", "TRF", "SMD Choke Coil, 1.3uH, 1A, ALKOR (Würt)", "Y05 0001990(744235801)", "00026"),
        ("TRFSD00055-MPL", "TRF", "SMD Choke Coil, 2 Line Common Mode, 51uH, 3.5 kOhms, 230mA, M-Plustec (Bourns)", "M-PLUSTEC(SRF4530A-510YH)", "00055"),
        ("TRFSD00062-ENV", "TRF", "SMD Choke Coil, Common Mode, 400mA, 4.7mH, 7.1x6.0, Enervon", "HM00700000300 (B82793C)", "00062"),
        ("TRFSD00063-ENV", "TRF", "SMD Choke Coil, Common Mode, 400mA, 4.7mH, 9.2x6.0, Enervon", "HM00700000200", "00063"),
        ("TRFTD00001-MT", "TRF", "TH Choke Coil, 10mH, 700mA, 2LN, Murata", "PLA10AS1030R7R2B", "00001"),
        ("TRFTD00057-YNG", "TRF", "TH Choke Coil, 2 Line Common Mode, 1mH, 250V, 20A, Yongatek (Wurth)", "YONGATEK(7448042001)", "00057"),
        # TRF Isolation, Power, Current Sense, Standard, SMPS, Flyback (including Nanjing Mengya NA & EPT-2642A)
        ("TRFSB00083-PLS", "TRF", "SMD Isolation and Data Interface Transformer, 1:1 Transmitter, 1:1 Receiver, Pulse", "H1102NL", "00083"),
        ("TRFSE00068-WU", "TRF", "SMD Power Transformer, 24V, H5.5mm, L9.45x W8.5mm, Wurth", "750319697", "00068"),
        ("TRFTA00003-AE", "TRF", "TH Standard Transformer, 9/220VAC, 0.35W, Aslan Elektronik", "ASL090109", "00003"),
        ("TRFTA00042-DK", "TRF", "TH Transformer, EP4259, Belta Trafo 2103 - 22434AA", "EP4259_DUMMY_TRAFO", "00042"),
        ("TRFTC00005-KC", "TRF", "TH SMPS Transformer, E16-5, 1,55mH, 6W, 2x12V VDE, Kaschke", "063932-001", "00005"),
        ("TRFTC00013-NA", "TRF", "TH SMPS Transformer, (EE13L-24V/7V), Nanjing Mengya", "EPT-2642A", "00013"),
        ("TRFTC00056-NEF", "TRF", "TH SMPS Transformer, EF1310, 5+5, NEFAŞ", "NEFAŞ(EF1310)", "00056"),
        ("TRFTE00037-WU", "TRF", "TH Power Transformer, 12V/230V, Wurth", "BV302S12018-WURTH", "00037"),
        ("TRFTE00066-ZTL", "TRF", "TH Power Transformer, 12V/230V, Zettler", "BV302S12018", "00066"),
        ("TRFTF00038-TLM", "TRF", "TH Current Sense Transformer, 50A, 49.3Ohm, 50/60Hz, TALEMA", "AC1050", "00038"),
        ("TRFTF00073-TRU", "TRF", "TH Current Sense Transformer, ZMCT123, 5A, 2.5mA, TRUWATT (ZEMING)", "TRUWATT (ZMCT123)", "00073"),
        ("TRFTH00052-NA", "TRF", "TH Transformer, PQ2020(6+8PIN), 36W, Nanjing Mengya", "PQ2020-36W", "00052"),
    ],
)
def test_ldr_trf_ground_truth_exact_erp(rulebook, expected_erp, mat_type, desc, mpn, serial_no):
    pred_mt, _, _ = classify_material_type(desc, mpn, rulebook=rulebook)
    assert pred_mt == mat_type
    specs = extract_component_specs(pred_mt, desc, mpn, rulebook=rulebook)
    specs["serial_counter"] = serial_no
    _, _, code = map_specs_to_erp(rulebook, pred_mt, specs)
    assert code == expected_erp


def test_ldr_and_trf_default_serial_widths(rulebook):
    """LDR uses 3-digit counter (0XX) and TRF uses 5-digit counter (000XX)."""
    _, _, ldr_code = map_specs_to_erp(
        rulebook,
        "LDR",
        {"mounting": "TH", "package": "Radial", "pitch": "5mm", "manufacturer": "Senba"},
    )
    assert ldr_code == "LDRTTRG0XX-SE"

    _, _, trf_code = map_specs_to_erp(
        rulebook,
        "TRF",
        {"mounting": "SMD", "type_transformer": "Choke Coil", "manufacturer": "Wurth"},
    )
    assert trf_code == "TRFSD000XX-WU"


def test_common_mode_choke_distributor_category_and_ind_guard(rulebook):
    """Common Mode Filters/Chokes map to TRF while single-line Choke Coil Inductance stays IND."""
    assert _classify_distributor_category("Common Mode Filters", "Inductors, Coils, Chokes", "") == "TRF"
    assert _classify_distributor_category("Pulse Transformers(LAN)", "Inductors, Coils, Chokes", "") == "TRF"
    assert _classify_distributor_category("Current Sense Transformers", "Inductors, Coils, Chokes", "") == "TRF"
    assert _classify_distributor_category("Power Inductors", "Inductors, Coils, Chokes", "") == "IND"

    # Existing IND contract: single-line power choke coil inductance remains IND
    mt_ind, _, _ = classify_material_type("Choke Coil Inductance 22 uH\nDC Resistance 0.05 ohm", "CUSTOM-IND-999", rulebook=rulebook)
    assert mt_ind == "IND"


def test_inline_brand_hint_trf_wrappers():
    """Customer/brand wrappers for NEFAŞ, -WURTH suffix, and Enervon HM007 codes unwrap cleanly."""
    assert extract_inline_brand_hint("NEFAŞ(EF1310)") == ("EF1310", "NEFAŞ")
    assert extract_inline_brand_hint("BV302S12018-WURTH") == ("BV302S12018", "Wurth")
    assert extract_inline_brand_hint("HM00700000300 (B82793C)") == ("B82793C", "Enervon")
    assert extract_inline_brand_hint("HM00700000200") == ("HM00700000200", "Enervon")

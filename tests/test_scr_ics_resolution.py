"""Regression tests for SCR and ICS ERP resolution, package priority, and manufacturer disambiguation."""

from __future__ import annotations

import pytest

from bom_enricher.datasheet_analyzer import (
    classify_material_type,
    extract_component_specs,
    get_default_rulebook,
    map_specs_to_erp,
)
from bom_enricher.providers import _normalize_mfr_name, extract_inline_brand_hint


@pytest.fixture(scope="module")
def rulebook():
    rb = get_default_rulebook()
    assert rb is not None
    return rb


@pytest.mark.parametrize(
    "expected_erp,mat_type,desc,mpn",
    [
        # SCR: 2-digit zero-padded Value Thyristors (0 -> 00, 1 -> 01) + TO-220AB (TC)
        ("SCRTTC00-ST", "SCR", "TH TO-220AB, TYN612M, 600V, 12A, St", "TYN612MRG"),
        ("SCRTTC01-WN", "SCR", "TH TO-220AB, BT151-500R, 500V, 12A, WeEn Semi", "BT151-500R,127"),
        # ICS: Package priority over MPN guesses, duplicate 6-WDFN (V1), SOT23-6 (SI) vs SOT-23-6 (ZG)
        ("ICSSM5G5-ALD", "ICS", "SMD FC2QFN-16, Camera Power Protector, 1.2A, MAX25088AFEB/VY+T, AEC-Q100, Analog Devices", "MAX25088AFEB/VY+T"),
        ("ICSSM6G6-TI", "ICS", "SMD SOT563-6, Buck Converters, 1A, 2.5V-5.5V, TPS62A01, Texas Ins.", "TPS62A01"),
        ("ICSSSBL6-TRU", "ICS", "SMD SOT23-5, TL081HIDBVR, J-FET, Amplifier, 1 Circuit, Push-Pull, TRUWATT (TEXAS)", "TRUWATT (TL081HIDBVR)"),
        ("ICSSSIG8-TGG", "ICS", "SMD SOT23-6, Buck Converter, 1A, 2.5V-5.5V, TPS62A01PDDCR, Togg (Texas Ins.)", "TOGG (TPS62A01PDDCR)"),
        ("ICSSZGL3-GEN", "ICS", "SMD SOT-23-6, Power Management (PMIC), DC/DC Switching Regulators, LMR51403XDBVR, GENTEK (Texas Ins)", "GENTEK (LMR51403XDBVR)"),
        ("ICSSSKL7-HIT", "ICS", "SMD SOP-8, Power Management, HLW8032, Hiliwei Tech", "HLW8032"),
        ("ICSSSMA4-ON", "ICS", "SMD DPAK, MC7805BDTRKG, 1A, 5V, On Semi", "MC7805BDTRKGXX"),
        ("ICSSV1E0-TI", "ICS", "SMD 6-WDFN, Boost Switching Regulator, 1.8V, 800mA, TPS61099DRVR, Texas Ins.", "TPS61099DRVR"),
        ("ICSSV1G3-TGG", "ICS", "SMD 6-WDFN, Boost Switching Regulator, 500mA, TPS61240TDRVRQ1, AEC-Q100, Togg (Texas Inst)", "TOGG (TPS61240TDRVRQ1)"),
        ("ICSSXDA9-AOV", "ICS", "SMD QFN-36, TC78B009, ANOVA (Toshiba)", "560719-001 (TC78B009FTG,EL)"),
        ("ICSSYGD2-DI", "ICS", "SMD TSSOP-14, 74LVC126AT14-13, 5.5V, Diodes", "74LVC126AT14-13"),
        ("ICSSYGK5-TI", "ICS", "SMD TSSOP-14, Voltage Level Translator, Bidirectional, 4 Channel, 24Mbps, TXS0104EPWR, Texas Ins.", "TXS0104EPWR"),
        ("ICSSYGK7-TI", "ICS", "SMD TSSOP-14, Voltage Level Translator, Bidirectional, 100Mbps, TXB0104PWR, Texas Ins.", "TXB0104PWR"),
        ("ICSTD2E2-ON", "ICS", "TH DIP8, (PMIC) Buck-Boost Switching Regulator, 5V, 1 Output, 500mA, LM2574N-5G, On Semi", "LM2574N-5G"),
        ("ICSTTGA2-ON", "ICS", "TH TO-220F-6L, FSL176, Flyback, 650V, 67kHz, 90W, On Semi", "FSL176MRTUDTU"),
        ("ICSTZB5C1-MC", "ICS", "TH TO220-5, LM2576-12WT, 12V, 3A, Microchip", "LM2576-12WT"),
    ],
)
def test_scr_ics_ground_truth_exact_erp(rulebook, expected_erp, mat_type, desc, mpn):
    pred_mt, _, _ = classify_material_type(desc, mpn, rulebook=rulebook)
    assert pred_mt == mat_type
    specs = extract_component_specs(pred_mt, desc, mpn, rulebook=rulebook)
    _, _, code = map_specs_to_erp(rulebook, pred_mt, specs)
    assert code == expected_erp


def test_icc_6wdfn_preserves_ze1_while_ics_uses_v1(rulebook):
    """Ensure ICS 2-char package tie-breaker (V1) never regresses ICC 6-WDFN (ZE1)."""
    _, _, icc_code = map_specs_to_erp(
        rulebook,
        "ICC",
        {
            "mounting": "SMD",
            "package": "6-WDFN",
            "type_interface": "Humidity Sensor",
            "value_pn": "HDC1080DMBR",
            "manufacturer": "Texas Ins.",
        },
    )
    assert icc_code == "ICCSZE10HA89-TI"


def test_anova_560_wrapper_and_analog_maxim_normalization():
    """ANOVA 560xxx stock codes unwrap cleanly; Maxim/Analog Devices normalizes to Analog Devices while pure Maxim stays Maxim."""
    assert extract_inline_brand_hint("560719-001 (TC78B009FTG,EL)") == ("TC78B009FTG,EL", "ANOVA")
    assert _normalize_mfr_name("Maxim Integrated / Analog Devices") == "Analog Devices"
    assert _normalize_mfr_name("Maxim Integrated") == "Maxim"

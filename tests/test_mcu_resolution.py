"""Regression tests for MCU ERP resolution, Microchip/STM32/Renesas/Nuvoton decoding, and package aliases."""

from __future__ import annotations

import pytest

from bom_enricher.datasheet_analyzer import (
    analyze_datasheet,
    get_default_rulebook,
    map_specs_to_erp,
)


@pytest.fixture(scope="module")
def rulebook():
    rb = get_default_rulebook()
    assert rb is not None
    return rb


def test_mcu_package_aliases_and_mounting(rulebook):
    """UFQFPN-32 -> 32-UFQFN (ZL2), SPDIP-28/PDIP-8 -> DIP28/DIP8, MAPBGA-289 -> 289-LFBGA (B17)."""
    _, _, c_ufq = map_specs_to_erp(
        rulebook,
        "MCU",
        {"mounting": "SMD", "package": "UFQFPN-32", "value_pn": "STM32U031K8U6", "manufacturer": "KLEPSAN"},
    )
    assert c_ufq == "MCUSZL2S58-KLP"

    _, _, c_bga = map_specs_to_erp(
        rulebook,
        "MCU",
        {"mounting": "SMD", "package": "MAPBGA-289", "value_pn": "MIMXRT1176CVM8A", "manufacturer": "NXP"},
    )
    assert c_bga == "MCUSB17S42-NX"

    _, _, c_spdip = map_specs_to_erp(
        rulebook,
        "MCU",
        {"mounting": "TH", "package": "SPDIP-28", "value_pn": "PIC18F2520-I/SP", "manufacturer": "Microchip"},
    )
    assert c_spdip == "MCUTZG8S50-MC"

    _, _, c_pdip = map_specs_to_erp(
        rulebook,
        "MCU",
        {"mounting": "TH", "package": "PDIP-8", "value_pn": "PIC12C508A-04I/P", "manufacturer": "Microchip"},
    )
    assert c_pdip == "MCUTD2P00-MC"


def test_mcu_ground_truth_root_cause_cases(rulebook):
    """Verify PIC /P-/SP-/OT-/SO, Holtek HT, Atmel AT, ALKOR ALT1, parenthetical/wildcard/# rules, and Feka 4E32."""
    cases = [
        ("MCUSA14S34-ST", "SMD TFBGA-265, STM32H753XIH6, 32-Bit Single-Core 480MHz 2MB, ST Microelectronics", "STM32H753XIH6"),
        ("MCUSI0A00-AT", "SMD SOIC-8, ATTINY13A, 8Bit, 1KB, Flash, Atmel", "ATTINY13A-SSUR"),
        ("MCUSI5P08-MC", "SMD SOIC-28, PIC16F1933, Microchip", "PIC16F1933T-I/SO"),
        ("MCUSI6P04-MC", "SMD SOIC-18, PIC16F627A, Microchip", "PIC16F627A-I/SO"),
        ("MCUSIDH02-HT", "SMD SSOP-20, HT66F004, Holtek", "HT66F004"),
        ("MCUSIIS08-Z8", "SMD TSSOP-20, STM8AF6223, ALKOR ALT1(ST)", "Y05 0002066(STM8AF6223PDAX)"),
        ("MCUSL2F00-A2", "SMD LQFP-48 A31G213CLN, ABOV", "A31G213CL(N/2N)"),
        ("MCUSL2R00-RN", "SMD LQFP48 UPD78F0513A, Renesas", "RENUPD78F0513A"),
        ("MCUSL2S05-NU", "SMD LQFP-48, NUC029xGE, 32-Bit, 256KB Flash, Nuvoton", "NUC029LGE"),
        ("MCUSL3S09-NU", "MCU 32BIT ARM M23 128KB FLASH 16KB RAM LQFP64, M254SE3AE, Nuvoton", "M254SE3AE"),
        ("MCUSSAS13-FK", "SMD SOT23, PIC10F320T, Feka (Microchip)", "4E32000017(PIC10F320T-E/OT)"),
        ("MCUSSAS13-MC", "SMD SOT23, PIC10F320T, Microchip", "PIC10F320T-E/OT"),
        ("MCUSU0A03-MC", "SMD TQFP-32, ATTINY828, 8-Bit, 20MHz, Microchip", "ATTINY828-AU(R)"),
        ("MCUSY3S11-FK", "SMD LQFP-32 S9S12ZVL, Feka (NXP)", "4E92000002(S9S12ZVL32AMLC(R))"),
        ("MCUSZL2S58-ST", "SMD 32-UFQFN, ARM Cortex-M0+, 32Bit, 56MHz, 64KB, STM32U031K8U6, ST Microelectronics", "STM32U031K8U6"),
        ("MCUTD2P00-MC", "TH DIP8, PIC12C508A-04I/P, Microchip", "PIC12C508A-04I/P"),
        ("MCUTD3P05-MC", "TH DIP14, PIC16C505-04, Microchip", "PIC16C505-04/P"),
        ("MCUTZG8S50-MC", "TH DIP28, PIC18F2520-I/SP, 8Bit, 40MHz, 32KB Flash, I2C, SPI, Microchip", "PIC18F2520-I/SP"),
    ]
    for exp_erp, desc, pn in cases:
        res = analyze_datasheet(b"", text=desc, part_number=pn, rulebook=rulebook)
        assert res["material_type"] == "MCU", f"{pn}: got {res['material_type']}"
        assert res["suggested_erp_code"] == exp_erp, f"{pn}: expected {exp_erp}, got {res['suggested_erp_code']}"

"""Test suite for Universal Electronics MPN Decoder across all major component categories."""

import pytest
from bom_enricher.mpn_decoder import decode_universal_mpn


def test_decode_capacitors_universal():
    # 1. KEMET MLCC (C0805C104K5RACTU)
    kemet = decode_universal_mpn("C0805C104K5RACTU")
    assert kemet["material_type"] == "CAP"
    assert kemet["package"] == "0805"
    assert kemet["capacitance_str"] == "100nF"
    assert kemet["voltage"] == "50V"
    assert kemet["tolerance"] == "%10"
    assert kemet["special_def"] == "X7R"
    assert kemet["manufacturer"] == "Kemet"

    # 2. Murata MLCC (GRM21BR71H104KA01L)
    murata = decode_universal_mpn("GRM21BR71H104KA01L")
    assert murata["material_type"] == "CAP"
    assert murata["package"] == "0805"
    assert murata["capacitance_str"] == "100nF"
    assert murata["voltage"] == "50V"
    assert murata["special_def"] == "X7R"
    assert murata["manufacturer"] == "Murata"

    # 3. TDK MLCC (C2012X7R1H104K125AA)
    tdk = decode_universal_mpn("C2012X7R1H104K125AA")
    assert tdk["material_type"] == "CAP"
    assert tdk["package"] == "0805"  # 2012 metric is 0805 imperial
    assert tdk["capacitance_str"] == "100nF"
    assert tdk["voltage"] == "50V"
    assert tdk["special_def"] == "X7R"
    assert tdk["manufacturer"] == "TDK"

    # 4. AVX / Kyocera MLCC (08055C104KAT2A)
    avx = decode_universal_mpn("08055C104KAT2A")
    assert avx["material_type"] == "CAP"
    assert avx["package"] == "0805"
    assert avx["capacitance_str"] == "100nF"
    assert avx["voltage"] == "50V"
    assert avx["special_def"] == "X7R"
    assert avx["manufacturer"] == "KYOCERA AVX"

    # 5. Taiyo Yuden MLCC (UMK107B7104KA-TR)
    ty = decode_universal_mpn("UMK107B7104KA-TR")
    assert ty["material_type"] == "CAP"
    assert ty["package"] == "0603"  # 107 metric is 0603 imperial
    assert ty["capacitance_str"] == "100nF"
    assert ty["voltage"] == "50V"
    assert ty["special_def"] == "X7R"
    assert ty["manufacturer"] == "Taiyo Yuden"

    # 6. Tantalum (TAJA106K016RNJ)
    tan = decode_universal_mpn("TAJA106K016RNJ")
    assert tan["material_type"] == "CAP"
    assert tan["mounting"] == "SMD"
    assert tan["capacitance_str"] == "10uF"
    assert tan["voltage"] == "16V"


def test_decode_resistors_universal():
    # 1. Vishay Dale (CRCW080510K0FKEA)
    vishay = decode_universal_mpn("CRCW080510K0FKEA")
    assert vishay["material_type"] == "RES"
    assert vishay["package"] == "0805"
    assert vishay["resistance_str"] == "10k"
    assert vishay["tolerance"] == "%1"
    assert vishay["wattage"] == "1/8W"
    assert vishay["manufacturer"] == "Vishay"

    # 2. Panasonic (ERJ-6GEYJ103V)
    pan = decode_universal_mpn("ERJ-6GEYJ103V")
    assert pan["material_type"] == "RES"
    assert pan["package"] == "0805"
    assert pan["resistance_str"] == "10k"
    assert pan["tolerance"] == "%5"
    assert pan["manufacturer"] == "Panasonic"

    # 3. KOA Speer (RK73H2ATTD1002F)
    koa = decode_universal_mpn("RK73H2ATTD1002F")
    assert koa["material_type"] == "RES"
    assert koa["package"] == "0805"
    assert koa["resistance_str"] == "10k"
    assert koa["tolerance"] == "%1"
    assert koa["manufacturer"] == "KOA Speer"

    # 4. Bourns (CR0805-FX-1002ELF)
    bourns = decode_universal_mpn("CR0805-FX-1002ELF")
    assert bourns["material_type"] == "RES"
    assert bourns["package"] == "0805"
    assert bourns["resistance_str"] == "10k"
    assert bourns["tolerance"] == "%1"
    assert bourns["manufacturer"] == "Bourns"


def test_decode_inductors_and_ferrites_universal():
    # Bourns Power Inductor
    ind = decode_universal_mpn("SRR1260-100M")
    assert ind["material_type"] == "IND"
    assert ind["mounting"] == "SMD"
    assert ind["inductance_str"] == "10uH"
    assert ind["manufacturer"] == "Bourns"

    # Murata Chip Inductor
    mur_ind = decode_universal_mpn("LQH32CN100K23L")
    assert mur_ind["material_type"] == "IND"
    assert mur_ind["inductance_str"] == "10uH"
    assert mur_ind["manufacturer"] == "Murata"

    # Murata Ferrite Bead
    fer = decode_universal_mpn("BLM18PG121SN1D")
    assert fer["material_type"] == "FER"
    assert fer["package"] == "0603"
    assert fer["manufacturer"] == "Murata"


def test_decode_ics_and_semiconductors_universal():
    # 1. Interface IC (MAX3232CSE)
    rs232 = decode_universal_mpn("MAX3232CSE")
    assert rs232["material_type"] == "ICC"
    assert rs232["package"] == "SOIC-16"
    assert rs232["mounting"] == "SMD"
    assert rs232["value_pn"] == "MAX3232"
    assert rs232["manufacturer"] == "Maxim"

    # 2. RS-485 Interface (SN65HVD230DR)
    can_ic = decode_universal_mpn("SN65HVD230DR")
    assert can_ic["material_type"] == "ICC"
    assert can_ic["package"] == "SOIC-8"
    assert can_ic["mounting"] == "SMD"
    assert can_ic["manufacturer"] == "TI"

    # 3. USB-UART Interface (FT232RL)
    ftdi = decode_universal_mpn("FT232RL")
    assert ftdi["material_type"] == "ICC"
    assert ftdi["package"] == "SSOP-28"
    assert ftdi["manufacturer"] == "FTDI"

    # 4. Op-Amp (LM358DR)
    amp = decode_universal_mpn("LM358DR")
    assert amp["material_type"] == "AMP"
    assert amp["package"] == "SOIC-8"
    assert amp["mounting"] == "SMD"
    assert amp["manufacturer"] == "TI"

    # 5. Op-Amp TH (LM324N)
    amp_th = decode_universal_mpn("LM324N")
    assert amp_th["material_type"] == "AMP"
    assert amp_th["package"] == "DIP-14"
    assert amp_th["mounting"] == "TH"

    # 6. SMPS Step-Down (TPS54331DDA)
    smps = decode_universal_mpn("TPS54331DDA")
    assert smps["material_type"] == "ICS"
    assert smps["package"] == "SOIC-8"
    assert smps["mounting"] == "SMD"
    assert smps["manufacturer"] == "TI"

    # 7. SMPS Regulator (LM2596S-5.0)
    smps_to = decode_universal_mpn("LM2596S-5.0")
    assert smps_to["material_type"] == "ICS"
    assert smps_to["package"] == "TO-263"
    assert smps_to["mounting"] == "SMD"

    # 8. Memory EEPROM (AT24C04D-SSHM-T)
    eeprom = decode_universal_mpn("AT24C04D-SSHM-T")
    assert eeprom["material_type"] == "ICM"
    assert eeprom["package"] == "SOIC-8"
    assert eeprom["mounting"] == "SMD"
    assert eeprom["manufacturer"] == "Microchip"

    # 9. SPI Flash (W25Q128JVSIM)
    flash = decode_universal_mpn("W25Q128JVSIM")
    assert flash["material_type"] == "ICM"
    assert flash["package"] == "SOIC-8"
    assert flash["manufacturer"] == "Winbond"

    # 10. Logic IC (74HC595D)
    logic = decode_universal_mpn("74HC595D")
    assert logic["material_type"] == "ICL"
    assert logic["package"] == "SOIC-16"
    assert logic["mounting"] == "SMD"
    assert logic["manufacturer"] == "Nexperia"

    # 11. Microcontroller (STM32G030F6P6)
    mcu = decode_universal_mpn("STM32G030F6P6")
    assert mcu["material_type"] == "MCU"
    assert mcu["package"] == "TSSOP-20"
    assert mcu["mounting"] == "SMD"
    assert mcu["manufacturer"] == "ST"


def test_decode_protection_relays_and_electromechanical():
    # 1. Relay (G5Q-14 DC12)
    rel = decode_universal_mpn("G5Q-14 DC12")
    assert rel["material_type"] == "REL"
    assert rel["mounting"] == "TH"
    assert rel["relay_coil_voltage"] == "12V"
    assert rel["manufacturer"] == "Omron"

    # 2. Relay (HF32F-G/012-HS)
    hf = decode_universal_mpn("HF32F-G/012-HS")
    assert hf["material_type"] == "REL"
    assert hf["relay_coil_voltage"] == "12V"
    assert hf["manufacturer"] == "Hongfa"

    # 3. Fuse (0451002.MRL)
    fuse = decode_universal_mpn("0451002.MRL")
    assert fuse["material_type"] == "FUS"
    assert fuse["mounting"] == "SMD"
    assert fuse["fuse_current"] == "2A"
    assert fuse["manufacturer"] == "Littelfuse"

    # 4. Varistor (V275LA10P)
    var = decode_universal_mpn("V275LA10P")
    assert var["material_type"] == "VAR"
    assert var["mounting"] == "TH"
    assert var["voltage_ac"] == "275VAC"
    assert var["manufacturer"] == "Littelfuse"

    # 5. Thermistor (NCP18XH103F03RB)
    ntc = decode_universal_mpn("NCP18XH103F03RB")
    assert ntc["material_type"] == "TER"
    assert ntc["package"] == "0603"
    assert ntc["resistance_str"] == "10k"
    assert ntc["manufacturer"] == "Murata"

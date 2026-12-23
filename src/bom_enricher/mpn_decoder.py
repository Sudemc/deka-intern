"""Universal Electronics Manufacturer Part Number (MPN) Decoding Engine.

Provides zero-network, deterministic parameter and packaging extraction across
all major electronic component categories and top global manufacturers:
- Capacitors (KEMET, Murata, TDK, AVX/Kyocera, Taiyo Yuden, Walsin, Samsung, Yageo, Tantalum, Elec)
- Resistors (Vishay Dale, Panasonic, KOA Speer, Bourns, Yageo, Royal Ohm, Samsung)
- Inductors & Ferrite Beads (Bourns, Murata, Coilcraft, Wurth, Taiyo Yuden)
- Semiconductors & Diodes (Zener, Schottky, TVS, Fast Switching, Bridge, Transistors, FETs, Triacs)
- Integrated Circuits (Regulators, SMPS, MCUs, Op-Amps, Interfaces, Memory, Logic, Drivers)
- Electromechanical & Protection (Relays, Fuses, Varistors, Thermistors, Switches, Crystals, Buzzers)
"""

from __future__ import annotations

import re
from typing import Any


def _parse_eia_cap_pf(cap_code: str) -> tuple[int, str]:
    """Parse a 3-digit EIA capacitance code (e.g. 104 -> 100,000 pF -> 100nF)."""
    if len(cap_code) == 3 and cap_code[:2].isdigit() and cap_code[2].isdigit():
        base = int(cap_code[:2])
        multiplier = int(cap_code[2])
        pf_val = base * (10 ** multiplier)
        if pf_val >= 1_000_000:
            u_val = pf_val / 1_000_000
            val_str = f"{int(u_val) if u_val.is_integer() else u_val}uF"
        elif pf_val >= 1_000:
            n_val = pf_val / 1_000
            val_str = f"{int(n_val) if n_val.is_integer() else n_val}nF"
        else:
            val_str = f"{pf_val}pF"
        return pf_val, val_str
    return 0, ""


def _parse_eia_res_ohms(res_code: str) -> str:
    """Parse standard 3-digit, 4-digit, or R-notation resistance codes."""
    code = res_code.strip().upper()
    if code in ("0", "00", "000", "0000", "0R", "0R0", "0R00"):
        return "0R"

    # R notation (e.g. 10R0 -> 10R, 4R7 -> 4.7R, 0R05 -> 0.05R, 10K0 -> 10k, 1M00 -> 1M)
    if "R" in code:
        parts = code.split("R")
        if len(parts) == 2:
            left, right = parts
            if not left and right and right.isdigit():
                return f"0.{right}R"
            if left and not right and left.isdigit():
                return f"{left}R"
            if left and right and left.isdigit() and right.isdigit():
                val = float(f"{left}.{right}")
                return f"{int(val) if val.is_integer() else val}R"
    elif "K" in code:
        parts = code.split("K")
        if len(parts) == 2:
            left, right = parts
            if (not left or left.isdigit()) and (not right or right.isdigit()):
                val = float(f"{left or 0}.{right or 0}")
                return f"{int(val) if val.is_integer() else val}k"
    elif "M" in code:
        parts = code.split("M")
        if len(parts) == 2:
            left, right = parts
            if (not left or left.isdigit()) and (not right or right.isdigit()):
                val = float(f"{left or 0}.{right or 0}")
                return f"{int(val) if val.is_integer() else val}M"

    # 4-digit code (e.g. 1002 -> 100 * 10^2 = 10,000 ohms = 10k)
    if len(code) == 4 and code.isdigit():
        base = int(code[:3])
        mult = int(code[3])
        r_val = base * (10 ** mult)
        if r_val >= 1_000_000:
            m_val = r_val / 1_000_000
            return f"{int(m_val) if m_val.is_integer() else m_val}M"
        if r_val >= 1_000:
            k_val = r_val / 1_000
            return f"{int(k_val) if k_val.is_integer() else k_val}k"
        return f"{r_val}R"

    # 3-digit code (e.g. 103 -> 10 * 10^3 = 10k, 472 -> 4.7k)
    if len(code) == 3 and code.isdigit():
        base = int(code[:2])
        mult = int(code[2])
        r_val = base * (10 ** mult)
        if r_val >= 1_000_000:
            m_val = r_val / 1_000_000
            return f"{int(m_val) if m_val.is_integer() else m_val}M"
        if r_val >= 1_000:
            k_val = r_val / 1_000
            return f"{int(k_val) if k_val.is_integer() else k_val}k"
        return f"{r_val}R"

    return ""


# Separate metric-to-imperial maps to avoid 0603 metric (0201 imperial) vs 0603 imperial collision
METRIC_4_TO_IMPERIAL = {
    "0603": "0201",
    "1005": "0402",
    "1608": "0603",
    "2012": "0805",
    "3216": "1206",
    "3225": "1210",
    "4532": "1812",
    "5025": "2010",
    "5750": "2220",
    "6332": "2512",
}

MURATA_SIZE_TO_IMPERIAL = {
    "03": "0201",
    "15": "0402",
    "18": "0603",
    "21": "0805",
    "31": "1206",
    "32": "1210",
    "43": "1812",
    "55": "2220",
}

TY_SIZE_TO_IMPERIAL = {
    "063": "0201",
    "105": "0402",
    "107": "0603",
    "212": "0805",
    "316": "1206",
    "325": "1210",
}

# Backwards-compatible unified alias map
METRIC_TO_IMPERIAL = {
    **METRIC_4_TO_IMPERIAL,
    **MURATA_SIZE_TO_IMPERIAL,
    **TY_SIZE_TO_IMPERIAL,
    "0402": "0402",
    "0805": "0805",
    "1206": "1206",
    "1210": "1210",
    "1812": "1812",
    "2010": "2010",
    "2512": "2512",
}

CAP_TOL_MAP = {
    "B": "±0.1pF",
    "C": "±0.25pF",
    "D": "±0.5pF",
    "F": "%1",
    "G": "%2",
    "J": "%5",
    "K": "%10",
    "M": "%20",
    "Z": "+80/-20%",
}

RES_TOL_MAP = {
    "B": "%0.1",
    "C": "%0.25",
    "D": "%0.5",
    "F": "%1",
    "G": "%2",
    "J": "%5",
    "K": "%10",
    "M": "%20",
    "Z": "Jumper",
}

# Legacy alias preserved for any external imports
TOL_MAP = CAP_TOL_MAP

RES_WATTAGE_BY_PKG = {
    "0201": "1/20W",
    "0402": "1/16W",
    "0603": "1/10W",
    "0805": "1/8W",
    "1206": "1/4W",
    "1210": "1/2W",
    "2010": "1/2W",
    "2512": "1W",
}


def _apply_0402_deka_cap_format(pkg: str, pf_val: int, c_str: str) -> str:
    """Normalize 0402 MLCC capacitance strings to DEKA ERP dictionary convention."""
    if pkg == "0402":
        if pf_val == 10_000:
            return "10000pF"
        if pf_val == 1_000:
            return "1000pF"
        if pf_val == 100_000:
            return "0.1uF"
    return c_str


def decode_passives(pn: str) -> dict[str, Any]:
    """Decode Capacitors, Resistors, Inductors, Ferrites, Thermistors, Varistors, Fuses."""
    specs: dict[str, Any] = {}

    # ─────────────────────────────────────────────────────────────────────────────
    # 1. CAPACITORS
    # ─────────────────────────────────────────────────────────────────────────────

    # 1a. KEMET MLCC: e.g. C0805C104K5RACTU, C0603C104M4RACTU, C1206C105K3RACTU
    m_kemet = re.match(r"^C(0201|0402|0603|0805|1206|1210|1812|2220)C(\d{3})([A-Z])([0-9A-Z])([A-Z])", pn)
    if m_kemet:
        pkg, c_code, tol_code, v_code, diel_code = m_kemet.groups()
        v_map = {"9": "6.3V", "8": "10V", "4": "16V", "3": "25V", "5": "50V", "1": "100V", "2": "200V", "A": "250V"}
        d_map = {"R": "X7R", "G": "C0G", "P": "X5R", "V": "Y5V", "Z": "X7S"}
        pf_val, c_str = _parse_eia_cap_pf(c_code)
        c_str = _apply_0402_deka_cap_format(pkg, pf_val, c_str)
        specs.update({
            "material_type": "CAP",
            "mounting": "SMD",
            "package": pkg,
            "capacitance_pf": pf_val,
            "capacitance_str": c_str,
            "manufacturer": "Kemet",
            "manufacturer_code": "KM",
        })
        if v_code in v_map:
            specs["voltage"] = v_map[v_code]
        if tol_code in CAP_TOL_MAP:
            specs["tolerance"] = CAP_TOL_MAP[tol_code]
        if diel_code in d_map:
            specs["special_def"] = d_map[diel_code]
            specs["temperature"] = "-55°C~+125°C" if diel_code in ("R", "G", "Z") else "-55°C~+85°C"
        return specs

    # 1b. Murata MLCC: e.g. GRM21BR71H104KA01L, GRT155R61C105KE01D, GRM155R71C103KA01D
    m_murata = re.match(r"^(GRM|GRT|GCM|GRJ|GC3|GMD)(\d{2})[A-Z0-9]*?(R[67]|5C|C8|F5)([0-2][A-Z])(\d{3})([A-Z])", pn)
    if m_murata:
        prefix, sz_code, diel_code, v_code, c_code, tol_code = m_murata.groups()
        v_map = {"0G": "4V", "0J": "6.3V", "1A": "10V", "1C": "16V", "1E": "25V", "1V": "35V", "1H": "50V", "1J": "63V", "2A": "100V", "2E": "250V"}
        d_map = {"R7": "X7R", "R6": "X5R", "5C": "C0G", "C8": "X6S", "F5": "Y5V"}
        pf_val, c_str = _parse_eia_cap_pf(c_code)
        pkg = MURATA_SIZE_TO_IMPERIAL.get(sz_code, "")
        c_str = _apply_0402_deka_cap_format(pkg, pf_val, c_str)
        specs.update({
            "material_type": "CAP",
            "mounting": "SMD",
            "capacitance_pf": pf_val,
            "capacitance_str": c_str,
            "manufacturer": "Murata",
            "manufacturer_code": "MT",
        })
        if pkg:
            specs["package"] = pkg
        if v_code in v_map:
            specs["voltage"] = v_map[v_code]
        if tol_code in CAP_TOL_MAP:
            specs["tolerance"] = CAP_TOL_MAP[tol_code]
        if diel_code in d_map:
            specs["special_def"] = d_map[diel_code]
            specs["temperature"] = "-55°C~+125°C" if diel_code in ("R7", "5C") else "-55°C~+85°C"
        if prefix in ("GRT", "GCM"):
            specs["special_def_2"] = "Automotive"
        return specs

    # 1c. TDK MLCC: e.g. C2012X7R1H104K125AA, C1608X5R1A105M080AC, C0603C0G1H100D
    m_tdk = re.match(r"^C(\d{4})(X7R|X5R|X7S|X6S|X8R|C0G|NP0|Y5V)(0G|0J|1A|1C|1E|1V|1H|1J|2A|2E)(\d{3})([A-Z])", pn)
    if m_tdk:
        sz_code, diel_code, v_code, c_code, tol_code = m_tdk.groups()
        v_map = {"0G": "4V", "0J": "6.3V", "1A": "10V", "1C": "16V", "1E": "25V", "1V": "35V", "1H": "50V", "1J": "63V", "2A": "100V", "2E": "250V"}
        pf_val, c_str = _parse_eia_cap_pf(c_code)
        pkg = METRIC_4_TO_IMPERIAL.get(sz_code, "")
        c_str = _apply_0402_deka_cap_format(pkg, pf_val, c_str)
        diel_norm = "C0G" if diel_code == "NP0" else diel_code
        specs.update({
            "material_type": "CAP",
            "mounting": "SMD",
            "capacitance_pf": pf_val,
            "capacitance_str": c_str,
            "special_def": diel_norm,
            "temperature": "-55°C~+125°C" if diel_norm in ("X7R", "X7S", "C0G") else "-55°C~+85°C",
            "manufacturer": "TDK",
            "manufacturer_code": "TK",
        })
        if pkg:
            specs["package"] = pkg
        if v_code in v_map:
            specs["voltage"] = v_map[v_code]
        if tol_code in CAP_TOL_MAP:
            specs["tolerance"] = CAP_TOL_MAP[tol_code]
        return specs

    # 1d. AVX / Kyocera MLCC: e.g. 08055C104KAT2A, 06035C103K4Z4A, 04025C102KAT2A
    m_avx = re.match(r"^(0402|0603|0805|1206|1210)([0-9A-Z])([CAZD])(\d{3})([A-Z])", pn)
    if m_avx:
        pkg, v_code, d_code, c_code, tol_code = m_avx.groups()
        v_map = {"4": "4V", "6": "6.3V", "Z": "10V", "Y": "16V", "3": "25V", "D": "35V", "5": "50V", "1": "100V", "2": "200V"}
        d_map = {"C": "X7R", "A": "C0G", "D": "X5R", "Z": "X7R"}
        pf_val, c_str = _parse_eia_cap_pf(c_code)
        c_str = _apply_0402_deka_cap_format(pkg, pf_val, c_str)
        specs.update({
            "material_type": "CAP",
            "mounting": "SMD",
            "package": pkg,
            "capacitance_pf": pf_val,
            "capacitance_str": c_str,
            "manufacturer": "KYOCERA AVX",
            "manufacturer_code": "AV",
        })
        if v_code in v_map:
            specs["voltage"] = v_map[v_code]
        if tol_code in CAP_TOL_MAP:
            specs["tolerance"] = CAP_TOL_MAP[tol_code]
        if d_code in d_map:
            specs["special_def"] = d_map[d_code]
            specs["temperature"] = "-55°C~+125°C" if d_code in ("C", "A", "Z") else "-55°C~+85°C"
        return specs

    # 1e. Taiyo Yuden MLCC: e.g. UMK107B7104KA-TR, TMK212B7105KG-T, JMK107BJ106MA-T
    m_ty = re.match(r"^([AJTEMLU])MK(\d{3})([A-Z0-9]{2})(\d{3})([A-Z])", pn)
    if m_ty:
        v_letter, sz_code, diel_code, c_code, tol_code = m_ty.groups()
        v_map = {"A": "4V", "J": "6.3V", "L": "10V", "E": "16V", "T": "25V", "U": "50V"}
        pf_val, c_str = _parse_eia_cap_pf(c_code)
        pkg = TY_SIZE_TO_IMPERIAL.get(sz_code, "")
        c_str = _apply_0402_deka_cap_format(pkg, pf_val, c_str)
        diel_norm = "C0G" if diel_code == "CG" else ("X7R" if "B7" in diel_code else "X5R")
        specs.update({
            "material_type": "CAP",
            "mounting": "SMD",
            "capacitance_pf": pf_val,
            "capacitance_str": c_str,
            "special_def": diel_norm,
            "temperature": "-55°C~+125°C" if diel_norm in ("X7R", "C0G") else "-55°C~+85°C",
            "manufacturer": "Taiyo Yuden",
            "manufacturer_code": "ZY5",
        })
        if pkg:
            specs["package"] = pkg
        if v_letter in v_map:
            specs["voltage"] = v_map[v_letter]
        if tol_code in CAP_TOL_MAP:
            specs["tolerance"] = CAP_TOL_MAP[tol_code]
        return specs

    # 1f. Tantalum Capacitors: e.g. TAJA106K016RNJ, T491A106K016AT
    m_tan = re.match(r"^(?:TAJ|T491)([A-E])(\d{3})([A-Z])(\d{3})", pn)
    if m_tan:
        case_let, c_code, tol_code, v_code = m_tan.groups()
        pf_val, c_str = _parse_eia_cap_pf(c_code)
        tan_v_special = {"002": "2.5V", "004": "4V", "006": "6.3V"}
        v_str = tan_v_special.get(v_code) or (f"{int(v_code)}V" if v_code.isdigit() and int(v_code) > 0 else "")
        specs.update({
            "material_type": "CAP",
            "mounting": "SMD",
            "package": f"Tantal {case_let}",
            "capacitance_pf": pf_val,
            "capacitance_str": c_str,
            "special_def": "Tantalum",
            "manufacturer": "AVX" if pn.startswith("TAJ") else "Kemet",
            "manufacturer_code": "AV" if pn.startswith("TAJ") else "KM",
        })
        if v_str:
            specs["voltage"] = v_str
        if tol_code in CAP_TOL_MAP:
            specs["tolerance"] = CAP_TOL_MAP[tol_code]
        return specs

    # 1g. SMD Aluminium Electrolytic: e.g. EEE-FK1V100R (10uF 35V), EEE-FT1V101AP (100uF 35V)
    m_elec = re.match(r"^EEE-[A-Z]{2}(1[A-Z]|0J|2[A-Z])(\d{3}|R\d{2}|\dR\d)", pn)
    if m_elec:
        v_code, c_code = m_elec.groups()
        v_map = {"0J": "6.3V", "1A": "10V", "1C": "16V", "1E": "25V", "1V": "35V", "1H": "50V", "1J": "63V", "2A": "100V"}
        specs.update({
            "material_type": "CAP",
            "mounting": "SMD",
            "special_def": "Aluminium Elec.",
            "manufacturer": "Panasonic",
            "manufacturer_code": "PS",
        })
        if v_code in v_map:
            specs["voltage"] = v_map[v_code]
        if len(c_code) == 3 and c_code.isdigit():
            uf_val = int(c_code[:2]) * (10 ** int(c_code[2]))
            specs["capacitance_str"] = f"{uf_val}uF"
            specs["capacitance_pf"] = uf_val * 1_000_000
        elif "R" in c_code:
            uf_f = float(c_code.replace("R", "."))
            specs["capacitance_str"] = f"{int(uf_f) if uf_f.is_integer() else uf_f}uF"
        return specs

    # 1h. Chang TH Aluminium Electrolytic: e.g. KM1H100MC110B25CV0, KS1C221ME070B25CV0, LD2G2R2ME110B25CV0
    m_chang = re.match(
        r"^(KM|KS|LD|CD|RG|VT|WL|WH|GR|GS)(0J|1A|1C|1E|1V|1H|1J|1K|2A|2C|2D|2E|2G|2W)(\d{3}|\dR\d|R\d{2})([KM])([BCEFGHJK])(\d{3})B(\d{2})C[A-Z0-9]*$",
        pn,
    )
    if m_chang:
        ser, v_cd, c_cd, tol_c, dia_cd, h_cd, pitch_cd = m_chang.groups()
        ch_v_map = {"0J": 6.3, "1A": 10, "1C": 16, "1E": 25, "1V": 35, "1H": 50, "1J": 63, "1K": 80, "2A": 100, "2C": 160, "2D": 200, "2E": 250, "2G": 400, "2W": 450}
        ch_dia_map = {"B": 4, "C": 5, "E": 6.3, "F": 8, "G": 10, "H": 12.5, "J": 16, "K": 18}
        v_num = ch_v_map[v_cd]
        v_str = f"{int(v_num) if float(v_num).is_integer() else v_num}V"
        if "R" in c_cd:
            uf_val = float(c_cd.replace("R", ".") if not c_cd.startswith("R") else f"0{c_cd.replace('R', '.')}")
        else:
            uf_val = int(c_cd[:2]) * (10 ** int(c_cd[2]))
        c_str = f"{int(uf_val)}uF" if float(uf_val).is_integer() else f"{uf_val:g}uF"
        dia_val = ch_dia_map[dia_cd]
        h_val = int(h_cd) / 10.0
        p_val = int(pitch_cd) / 10.0
        dia_s = f"{int(dia_val)}" if float(dia_val).is_integer() else f"{dia_val:g}"
        h_s = f"{int(h_val)}" if h_val.is_integer() else f"{h_val:g}"
        p_s = f"{int(p_val)}mm" if p_val.is_integer() else f"{p_val:g}mm"
        if ser == "LD":
            load_life = "6000h" if (v_num >= 160 or dia_val <= 6.3) else "8000h"
            sp_def = "Low ESR" if load_life == "8000h" else "Aluminium Elec."
        else:
            load_life = "1000h"
            sp_def = "KS Series" if ser == "KS" else "Aluminium Elec."
        specs.update({
            "material_type": "CAP",
            "mounting": "TH",
            "package": "Radial",
            "capacitance_str": c_str,
            "voltage": v_str,
            "tolerance": "10%" if tol_c == "K" else "20%",
            "temperature": "+105°C",
            "load_life": load_life,
            "pitch": p_s,
            "size_cap": f"R{dia_s}x{h_s}mm",
            "special_def": sp_def,
            "manufacturer": "Chang",
            "manufacturer_code": "CH",
        })
        return specs

    # 1i. Faratronics MKP X2 Film Capacitor: e.g. C42Q2334K6SA605, C42Q2104K4SC400
    m_fara = re.match(r"^C42([PQ])(\d)(\d{3})([JKM])([469B])[A-Z0-9]{3,6}$", pn)
    if m_fara:
        v_cd, _diel, c_cd, tol_c, p_cd = m_fara.groups()
        pf_val, c_str = _parse_eia_cap_pf(c_cd)
        pitch_map_f = {"4": "10mm", "6": "15mm", "9": "22.5mm", "B": "27.5mm"}
        tol_map_f = {"J": "5%", "K": "10%", "M": "20%"}
        specs.update({
            "material_type": "CAP",
            "mounting": "TH",
            "package": "Box",
            "capacitance_pf": pf_val,
            "capacitance_str": c_str,
            "voltage": "305V" if v_cd == "Q" else "275V",
            "tolerance": tol_map_f.get(tol_c, "10%"),
            "temperature": "-40°C~+110°C",
            "pitch": pitch_map_f[p_cd],
            "special_def": "X2, MKP",
            "manufacturer": "Faratronics",
            "manufacturer_code": "FR",
        })
        return specs

    # 1j. KLS High-Voltage Ceramic Disc: e.g. L-KLS10-HV16-2KV-Y5P-472K-P7.5-S
    m_kls = re.match(
        r"^L-KLS\d+-HV\d*-(\d+(?:\.\d+)?)(K?V)-([A-Z0-9]+)-(\d{3})([JKLM])-P(\d+(?:\.\d+)?)(?:-[A-Z0-9]+)?$",
        pn,
    )
    if m_kls:
        v_num, v_unit, diel_s, c_cd, tol_c, p_num = m_kls.groups()
        pf_val, c_str = _parse_eia_cap_pf(c_cd)
        tol_map_k = {"J": "5%", "K": "10%", "L": "15%", "M": "20%"}
        specs.update({
            "material_type": "CAP",
            "mounting": "TH",
            "package": "Ceramic Disc",
            "capacitance_pf": pf_val,
            "capacitance_str": c_str,
            "voltage": f"{v_num}{'kV' if v_unit == 'KV' else 'V'}",
            "tolerance": tol_map_k.get(tol_c, "10%"),
            "pitch": f"{p_num}mm",
            "special_def": diel_s,
            "manufacturer": "Kls",
            "manufacturer_code": "KL",
        })
        return specs

    # 1k. Topmay Safety Ceramic Disc: e.g. TMCC02-102M250VP7.5A
    m_tm = re.match(r"^TMCC(\d{2})-(\d{3})([JKLM])(\d{2,4}V)P(\d+(?:\.\d+)?)[A-Z0-9]*$", pn)
    if m_tm:
        _ser, c_cd, tol_c, v_str, p_num = m_tm.groups()
        pf_val, c_str = _parse_eia_cap_pf(c_cd)
        tol_map_t = {"J": "5%", "K": "10%", "L": "15%", "M": "20%"}
        specs.update({
            "material_type": "CAP",
            "mounting": "TH",
            "package": "Radial Disc",
            "capacitance_pf": pf_val,
            "capacitance_str": c_str,
            "voltage": v_str,
            "tolerance": tol_map_t.get(tol_c, "20%"),
            "temperature": "-25°C~+85°C",
            "pitch": f"{p_num}mm",
            "special_def": "Y1, X1",
            "manufacturer": "Topmay",
            "manufacturer_code": "TM",
        })
        return specs

    # ─────────────────────────────────────────────────────────────────────────────
    # 2. RESISTORS
    # ─────────────────────────────────────────────────────────────────────────────

    # 2a. Vishay Dale Resistor: e.g. CRCW080510K0FKEA, CRCW0603100RFKEA, CRCW04020000Z0ED
    m_vishay = re.match(r"^CRCW(0201|0402|0603|0805|1206|1210|2010|2512)(\d{3,4}|[0-9R]{3,4}|[0-9K]{3,4}|[0-9M]{3,4})([BCDFGJKMZ])", pn)
    if m_vishay:
        pkg, val_code, tol_code = m_vishay.groups()
        r_str = _parse_eia_res_ohms(val_code)
        specs.update({
            "material_type": "RES",
            "mounting": "SMD",
            "package": pkg,
            "resistance_str": r_str or val_code,
            "composition": "Thick Film",
            "special_def": "General",
            "manufacturer": "Vishay",
            "manufacturer_code": "VH",
        })
        if tol_code in RES_TOL_MAP:
            specs["tolerance"] = RES_TOL_MAP[tol_code]
        if pkg in RES_WATTAGE_BY_PKG:
            specs["wattage"] = RES_WATTAGE_BY_PKG[pkg]
        return specs

    # 2b. Panasonic Resistor: e.g. ERJ-6GEYJ103V, ERJ-3EKF1332V, ERJ-2RKF1002X
    m_pan = re.match(r"^ERJ-?([1-8]|14)[A-Z0-9]*?([BCDFGJKMZ])(\d{3,4}|[0-9R]+)[VX]?$", pn)
    if m_pan:
        sz_num, tol_code, val_code = m_pan.groups()
        sz_map = {"1": "0201", "2": "0402", "3": "0603", "6": "0805", "8": "1206", "14": "1210"}
        pkg = sz_map.get(sz_num, "")
        is_auto = bool(re.match(r"^ERJ-?(?:1GE|2GE|2RK|3EK|3GE|6EN|6GE|8EN|8GE|14N)", pn))
        specs.update({
            "material_type": "RES",
            "mounting": "SMD",
            "resistance_str": _parse_eia_res_ohms(val_code) or val_code,
            "composition": "Thick Film",
            "special_def": "Automotive AEC-Q200" if is_auto else "General",
            "manufacturer": "Panasonic",
            "manufacturer_code": "PS",
        })
        if pkg:
            specs["package"] = pkg
            if pkg in RES_WATTAGE_BY_PKG:
                specs["wattage"] = RES_WATTAGE_BY_PKG[pkg]
        if tol_code in RES_TOL_MAP:
            specs["tolerance"] = RES_TOL_MAP[tol_code]
        return specs

    # 2c. KOA Speer Resistor: e.g. RK73H2ATTD1002F, RK73H1ETTP1001F
    m_koa = re.match(r"^RK73[A-Z0-9]*?(1H|1E|1J|2A|2B|2E|2H|3A)[A-Z]*?(\d{3,4}|[0-9R]+)([BCDFGJKMZ])$", pn)
    if m_koa:
        sz_code, val_code, tol_code = m_koa.groups()
        sz_map = {"1H": "0201", "1E": "0402", "1J": "0603", "2A": "0805", "2B": "1206", "2E": "1210", "2H": "2010", "3A": "2512"}
        pkg = sz_map.get(sz_code, "")
        specs.update({
            "material_type": "RES",
            "mounting": "SMD",
            "resistance_str": _parse_eia_res_ohms(val_code) or val_code,
            "composition": "Thick Film",
            "manufacturer": "KOA Speer",
            "manufacturer_code": "KP",
        })
        if pkg:
            specs["package"] = pkg
            if pkg in RES_WATTAGE_BY_PKG:
                specs["wattage"] = RES_WATTAGE_BY_PKG[pkg]
        if tol_code in RES_TOL_MAP:
            specs["tolerance"] = RES_TOL_MAP[tol_code]
        return specs

    # 2d. Bourns Resistor: e.g. CR0805-FX-1002ELF, CR0603-JW-103ELF
    m_bourns_res = re.match(r"^CR(0201|0402|0603|0805|1206|1210|2010|2512)-([A-Z]+)-(\d{3,4}|[0-9R]+)", pn)
    if m_bourns_res:
        pkg, tol_tag, val_code = m_bourns_res.groups()
        specs.update({
            "material_type": "RES",
            "mounting": "SMD",
            "package": pkg,
            "resistance_str": _parse_eia_res_ohms(val_code) or val_code,
            "tolerance": "%1" if tol_tag.startswith("F") else ("%5" if tol_tag.startswith("J") else ""),
            "composition": "Thick Film",
            "manufacturer": "Bourns",
            "manufacturer_code": "BO",
        })
        if not specs["tolerance"]:
            specs.pop("tolerance")
        if pkg in RES_WATTAGE_BY_PKG:
            specs["wattage"] = RES_WATTAGE_BY_PKG[pkg]
        return specs

    # 2e. Royal Ohm TH Axial Resistors (Wirewound KNP, Metal Oxide MOR, Metal Film MF0, Carbon CFR): e.g. KNP03UJ0220A19
    m_ro_th = re.match(
        r"^(KNP|MOR|MF0|CFR)(0[12357]|S[235]|W[24])([A-Z])([BCDFGJKM])(\d{4}|[0-9R]{3,4})[A-Z0-9]*$",
        pn,
    )
    if m_ro_th:
        ser_r, w_cd, _shape, tol_c, val_cd = m_ro_th.groups()
        comp_map_ro = {"KNP": "Wirewound", "MOR": "Metal Oxide", "MF0": "Metal Film", "CFR": "Carbon Film"}
        w_map_ro = {"01": "1W", "02": "2W", "03": "3W", "05": "5W", "07": "7W", "S2": "2W", "S3": "3W", "S5": "5W", "W2": "1/2W", "W4": "1/4W"}
        tol_map_ro = {"F": "1%", "G": "2%", "J": "5%", "K": "10%", "D": "0.5%", "B": "0.1%", "C": "0.25%"}
        specs.update({
            "material_type": "RES",
            "mounting": "TH",
            "package": "Axial",
            "resistance_str": _parse_eia_res_ohms(val_cd) or val_cd,
            "wattage": w_map_ro.get(w_cd, ""),
            "tolerance": tol_map_ro.get(tol_c, "5%"),
            "composition": comp_map_ro.get(ser_r, "Wirewound"),
            "special_def": "General",
            "manufacturer": "Royal Ohm",
            "manufacturer_code": "RO",
        })
        return specs

    # ─────────────────────────────────────────────────────────────────────────────
    # 3. INDUCTORS & FERRITE BEADS
    # ─────────────────────────────────────────────────────────────────────────────
    # Core Master TH Radial Drum Inductor: e.g. RC7.8*5.5R-102K
    m_rc_ind = re.match(r"^RC(\d+(?:\.\d+)?)[*X](\d+(?:\.\d+)?)R?-(\d{3}|[0-9R]+)([JKLM])?$", pn)
    if m_rc_ind:
        dia_s, h_s, ind_cd, tol_c = m_rc_ind.groups()
        if "R" in ind_cd:
            u_val = float(ind_cd.replace("R", ".") if not ind_cd.startswith("R") else f"0{ind_cd.replace('R', '.')}")
        elif len(ind_cd) == 3 and ind_cd.isdigit():
            u_val = int(ind_cd[:2]) * (10 ** int(ind_cd[2]))
        else:
            u_val = float(ind_cd)
        if u_val >= 1000:
            mh_val = u_val / 1000.0
            ind_str = f"{int(mh_val)}mH" if mh_val.is_integer() else f"{mh_val:g}mH"
        else:
            ind_str = f"{int(u_val)}uH" if float(u_val).is_integer() else f"{u_val:g}uH"
        _tol_map_rc = {"J": "5%", "K": "10%", "L": "15%", "M": "20%"}
        specs.update({
            "material_type": "IND",
            "mounting": "TH",
            "package": "Radial",
            "inductance_str": ind_str,
            "size_inductor": f"R{dia_s}x{h_s}mm",
            "pitch": "5mm" if float(dia_s) >= 6.0 else "2.5mm",
            "manufacturer": "Core Master",
            "manufacturer_code": "CO",
        })
        if tol_c and tol_c in _tol_map_rc:
            specs["tolerance"] = _tol_map_rc[tol_c]
        return specs

    # Bourns Power Inductors: e.g. SRR1260-100M, SRR1260-471K, SRR1280-470M, SRP5030T-100M, SDR0604-100ML
    m_bourns_ind = re.match(r"^(SRR|SDR|SRP|SRN|SRU)(\d{4})([A-Z]{0,2})[-_](\d{2,3}|[0-9R]+)([A-Z])", pn)
    if m_bourns_ind:
        fam, sz_code, var_flags, ind_code, tol_code = m_bourns_ind.groups()
        if "R" in ind_code:
            u_str = f"{ind_code.replace('R', '.')}uH"
        elif len(ind_code) == 3 and ind_code.isdigit():
            base = int(ind_code[:2])
            mult = int(ind_code[2])
            val = base * (10 ** mult)
            u_str = f"{val}uH"
        else:
            u_str = f"{ind_code}uH"
        _bourns_size_map = {
            "SRR1260": "12.5x12.5x6.0mm",
            "SRR1280": "12.5x12.5x8.0mm",
            "SRR1210": "12x12x10mm",
            "SRR1050": "10x10x5mm",
            "SRR0745": "7.3x7.3x4.5mm",
            "SRR0604": "6x6x4mm",
            "SDR0604": "6x6x4mm",
            "SRP5030": "5.7x5.2x3.0mm",
            "SRP4020": "4.8x4.2x2.0mm",
            "SRP7030": "7.3x6.6x3.0mm",
            "SRP1265": "13.5x12.5x6.5mm",
            "SRN6045": "6x6x4.5mm",
            "SRN4018": "4x4x1.8mm",
            "SRN3015": "3x3x1.5mm",
        }
        series_key = f"{fam}{sz_code}"
        size_dim = _bourns_size_map.get(series_key, "")
        if not size_dim and len(sz_code) == 4 and sz_code.isdigit():
            d_raw, h_raw = int(sz_code[:2]), int(sz_code[2:])
            d_mm = d_raw / 10.0 if d_raw >= 20 else float(d_raw)
            h_mm = h_raw / 10.0 if h_raw >= 10 else float(h_raw)
            d_s = f"{int(d_mm)}" if d_mm.is_integer() else f"{d_mm:g}"
            h_s = f"{int(h_mm)}" if h_mm.is_integer() else f"{h_mm:g}"
            size_dim = f"{d_s}x{d_s}x{h_s}mm"
        _ind_tol_map = {"J": "5%", "K": "10%", "M": "20%", "N": "30%", "Y": "30%"}
        specs.update({
            "material_type": "IND",
            "mounting": "SMD",
            "inductance_str": u_str,
            "manufacturer": "Bourns",
            "manufacturer_code": "BO",
        })
        if size_dim:
            specs["size_inductor"] = size_dim
        if tol_code in _ind_tol_map:
            specs["tolerance"] = _ind_tol_map[tol_code]
        if "A" in var_flags:
            specs["special_def"] = "Automotive"
        return specs

    # Würth Elektronik Molded Power Inductors:
    # 784383... (WE-MAIA AEC-Q200 Automotive), 744383... (WE-MAPI Industrial)
    # Format: 784383 <2-digit size code> <3-digit value in 0.1uH units> (e.g. 78438357100 -> 4030 = 4.1x4.1x3.1mm, 10uH, Automotive)
    m_wurth_maia = re.match(r"^(784383|744383)(\d{2})(\d{3})$", pn)
    if m_wurth_maia:
        prefix_w, sz_w, val_w = m_wurth_maia.groups()
        _wurth_maia_sizes = {
            "23": "2.5x2.0x1.2mm",
            "34": "3.0x3.0x1.2mm",
            "35": "3.0x3.0x1.5mm",
            "36": "3.0x3.0x2.0mm",
            "56": "4.1x4.1x2.1mm",
            "57": "4.1x4.1x3.1mm",
            "66": "6.0x6.0x3.1mm",
        }
        uh_val = int(val_w) / 10.0
        u_str = f"{int(uh_val)}uH" if uh_val.is_integer() else f"{uh_val:g}uH"
        specs.update({
            "material_type": "IND",
            "mounting": "SMD",
            "inductance_str": u_str,
            "tolerance": "20%",
            "manufacturer": "Wurth",
            "manufacturer_code": "WU",
        })
        if sz_w in _wurth_maia_sizes:
            specs["size_inductor"] = _wurth_maia_sizes[sz_w]
        if prefix_w.startswith("784"):
            specs["special_def"] = "Automotive"
        return specs

    # Pulse / Chilisin Molded Power Inductors (BMRA / BMRB / BMRD / BWSA series)
    # Example: BMRA000606306R8MA1 -> 0630 = 7.3x6.6x3.0mm, 6R8 = 6.8uH, M = 20%, Pulse (Chilisin)
    m_bmra = re.match(r"^(BMR[ABD]|BMRI|BWSA)(\d{2})(\d{2})(\d{2})(\d{2})(\d+R\d+|R\d+|\d{3})([JKMN])([A-Z0-9]*)$", pn)
    if m_bmra:
        _, _, x_code, _y_code, h_code, ind_code_raw, tol_code, _tail = m_bmra.groups()
        _chilisin_xy_map = {
            "04": (4.45, 4.06),
            "05": (5.5, 5.3),
            "06": (7.3, 6.6),
            "08": (8.5, 8.0),
            "10": (11.0, 10.0),
            "12": (13.5, 12.6),
        }
        if "R" in ind_code_raw:
            u_val = float(ind_code_raw.replace("R", ".") if not ind_code_raw.startswith("R") else f"0{ind_code_raw.replace('R', '.')}")
        elif len(ind_code_raw) == 3 and ind_code_raw.isdigit():
            u_val = int(ind_code_raw[:2]) * (10 ** int(ind_code_raw[2]))
        else:
            u_val = 0.0
        u_str = f"{int(u_val)}uH" if float(u_val).is_integer() else f"{u_val:g}uH"
        _ind_tol_map = {"J": "5%", "K": "10%", "M": "20%", "N": "30%"}
        specs.update({
            "material_type": "IND",
            "mounting": "SMD",
            "inductance_str": u_str,
            "manufacturer": "Pulse",
            "manufacturer_code": "PLS",
        })
        if tol_code in _ind_tol_map:
            specs["tolerance"] = _ind_tol_map[tol_code]
        if x_code in _chilisin_xy_map and h_code.isdigit():
            lx, wx = _chilisin_xy_map[x_code]
            hx = int(h_code) / 10.0
            lx_s = f"{int(lx)}" if float(lx).is_integer() else f"{lx:g}"
            wx_s = f"{int(wx)}" if float(wx).is_integer() else f"{wx:g}"
            hx_s = f"{int(hx)}" if float(hx).is_integer() else f"{hx:.1f}"
            specs["size_inductor"] = f"{lx_s}x{wx_s}x{hx_s}mm"
        return specs

    # Würth Elektronik WE-LHMI Shielded Power Inductors: 744373 <2-digit size> <3-digit 0.1uH value>
    # Example: 74437349068 -> 49 (7.3x6.6x3.8mm), 6.8uH, Wurth
    m_wurth_lhmi = re.match(r"^744373(\d{2})(\d{3})$", pn)
    if m_wurth_lhmi:
        sz_l, val_l = m_wurth_lhmi.groups()
        _lhmi_sizes = {
            "21": "4.1x4.1x1.0mm",
            "22": "4.1x4.1x1.3mm",
            "23": "4.1x4.1x1.6mm",
            "24": "4.1x4.1x1.9mm",
            "34": "5.4x5.2x2.8mm",
            "35": "5.4x5.2x3.8mm",
            "36": "5.4x5.2x4.8mm",
            "46": "7.3x6.6x2.8mm",
            "49": "7.3x6.6x3.8mm",
            "48": "7.3x6.6x4.8mm",
            "56": "8.4x8.0x3.8mm",
            "58": "8.4x8.0x4.8mm",
            "68": "11.0x10.0x3.8mm",
            "77": "11.0x10.0x4.8mm",
            "96": "13.5x12.6x6.2mm",
        }
        uh_v = int(val_l) / 10.0
        u_s = f"{int(uh_v)}uH" if uh_v.is_integer() else f"{uh_v:g}uH"
        specs.update({
            "material_type": "IND",
            "mounting": "SMD",
            "inductance_str": u_s,
            "tolerance": "20%",
            "manufacturer": "Wurth",
            "manufacturer_code": "WU",
        })
        if sz_l in _lhmi_sizes:
            specs["size_inductor"] = _lhmi_sizes[sz_l]
        return specs

    # Sunlord SWPA / WPN Wire-Wound SMD Power Inductors: e.g. SWPA4030S100MT, SWPA6045S4R7MT
    m_swpa = re.match(r"^SWPA(\d{2})(\d{2})S(\d+R\d+|R\d+|\d{3})([JKMN])[A-Z0-9]*$", pn)
    if m_swpa:
        d_sw, h_sw, v_sw, tol_sw = m_swpa.groups()
        if "R" in v_sw:
            uh_s = float(v_sw.replace("R", ".") if not v_sw.startswith("R") else f"0{v_sw.replace('R', '.')}")
        else:
            uh_s = int(v_sw[:2]) * (10 ** int(v_sw[2]))
        u_s = f"{int(uh_s)}uH" if float(uh_s).is_integer() else f"{uh_s:g}uH"
        d_mm = int(d_sw) / 10.0
        h_mm = int(h_sw) / 10.0
        d_str = f"{int(d_mm)}" if float(d_mm).is_integer() else f"{d_mm:g}"
        h_str = f"{int(h_mm)}" if float(h_mm).is_integer() else f"{h_mm:g}"
        _ind_tol_map = {"J": "5%", "K": "10%", "M": "20%", "N": "30%"}
        specs.update({
            "material_type": "IND",
            "mounting": "SMD",
            "inductance_str": u_s,
            "size_inductor": f"{d_str}x{d_str}x{h_str}mm",
            "manufacturer": "Sunlord",
            "manufacturer_code": "SLD",
        })
        if tol_sw in _ind_tol_map:
            specs["tolerance"] = _ind_tol_map[tol_sw]
        return specs

    # TDK SLF / VLS Power Inductors: e.g. SLF12575T-101M1R2-PF, VLS4012ET-100M
    m_tdk_ind = re.match(r"^(SLF|VLS)(\d{2,3})(\d{2})[A-Z]*-(\d+R\d+|R\d+|\d{3})([JKMN])(?:(\d+R\d+|R\d+|\d+))?", pn)
    if m_tdk_ind:
        fam_t, d_t, h_t, v_t, tol_t, i_t = m_tdk_ind.groups()
        d_mm = int(d_t) / 10.0 if len(d_t) == 3 or int(d_t) >= 20 else float(d_t)
        h_mm = int(h_t) / 10.0
        d_s = f"{int(d_mm)}" if float(d_mm).is_integer() else f"{d_mm:g}"
        h_s = f"{int(h_mm)}" if float(h_mm).is_integer() else f"{h_mm:g}"
        if "R" in v_t:
            uh_t = float(v_t.replace("R", ".") if not v_t.startswith("R") else f"0{v_t.replace('R', '.')}")
        else:
            uh_t = int(v_t[:2]) * (10 ** int(v_t[2]))
        u_s = f"{int(uh_t)}uH" if float(uh_t).is_integer() else f"{uh_t:g}uH"
        _ind_tol_map = {"J": "5%", "K": "10%", "M": "20%", "N": "30%"}
        specs.update({
            "material_type": "IND",
            "mounting": "SMD",
            "inductance_str": u_s,
            "size_inductor": f"{d_s}x{d_s}x{h_s}mm",
            "manufacturer": "TDK",
            "manufacturer_code": "TK",
        })
        if tol_t in _ind_tol_map:
            specs["tolerance"] = _ind_tol_map[tol_t]
        if i_t and "R" in i_t:
            i_num = float(i_t.replace("R", ".") if not i_t.startswith("R") else f"0{i_t.replace('R', '.')}")
            specs["current"] = f"{i_num:g}A"
        return specs

    # Vishay IHLP Low-Profile Molded Power Inductors: e.g. IHLP2525CZER6R8M01
    m_ihlp = re.match(r"^IHLP(\d{2})(\d{2})([A-Z]{2})(?:ER|EB|EL)?(\d+R\d+|R\d+|\d{3})([JKMN])[A-Z0-9]*$", pn)
    if m_ihlp:
        fp_a, _fp_b, h_code_v, v_ihlp, tol_ihlp = m_ihlp.groups()
        _ihlp_xy = {
            "12": "3.3x3.3",
            "16": "4.06x4.45",
            "20": "5.49x5.18",
            "25": "6.86x6.47",
            "32": "8.64x8.18",
            "40": "10.92x10.16",
            "50": "13.46x12.9",
            "67": "17.78x17.15",
        }
        _ihlp_h = {"AB": "1.2", "AH": "1.8", "BD": "2.4", "CZ": "3", "DZ": "4", "EZ": "5", "GZ": "7"}
        if "R" in v_ihlp:
            uh_v = float(v_ihlp.replace("R", ".") if not v_ihlp.startswith("R") else f"0{v_ihlp.replace('R', '.')}")
        else:
            uh_v = int(v_ihlp[:2]) * (10 ** int(v_ihlp[2]))
        u_s = f"{int(uh_v)}uH" if float(uh_v).is_integer() else f"{uh_v:g}uH"
        _ind_tol_map = {"J": "5%", "K": "10%", "M": "20%", "N": "30%"}
        specs.update({
            "material_type": "IND",
            "mounting": "SMD",
            "inductance_str": u_s,
            "manufacturer": "Vishay",
            "manufacturer_code": "VH",
        })
        if tol_ihlp in _ind_tol_map:
            specs["tolerance"] = _ind_tol_map[tol_ihlp]
        if fp_a in _ihlp_xy and h_code_v in _ihlp_h:
            specs["size_inductor"] = f"{_ihlp_xy[fp_a]}x{_ihlp_h[h_code_v]}mm"
        return specs

    # CENKER Molded Power Inductors: e.g. CKCS5040-4.7uH/M, CKCS5040-470uH/M, CKCS4020-2R2M
    # Require either 'uH' unit or tolerance code (M/K/N/J) so partial prefixes like 'CKCS5040-4' aren't misdecoded as 4uH.
    m_ckcs = re.match(
        r"^CKCS(\d{2})(\d{2})[-_](\d+(?:\.\d+)?|\d+R\d+|R\d+|\d+)(UH)?(?:[/\-_]?([JKLMN]))?(?:[/\-_].*)?$",
        pn,
    )
    if m_ckcs and (m_ckcs.group(4) or m_ckcs.group(5)):
        w_code, h_code, val_code, unit_uh, tol_c = m_ckcs.groups()
        w_mm = int(w_code) / 10.0
        h_mm = int(h_code) / 10.0
        w_s = f"{int(w_mm)}" if w_mm.is_integer() else f"{w_mm:g}"
        h_s = f"{int(h_mm)}" if h_mm.is_integer() else f"{h_mm:g}"
        if "R" in val_code:
            uh_val = float(val_code.replace("R", ".") if not val_code.startswith("R") else f"0{val_code.replace('R', '.')}")
        elif "." in val_code or unit_uh:
            uh_val = float(val_code)
        elif len(val_code) == 3 and val_code.isdigit():
            uh_val = int(val_code[:2]) * (10 ** int(val_code[2]))
        else:
            uh_val = float(val_code)
        u_s = f"{int(uh_val)}uH" if float(uh_val).is_integer() else f"{uh_val:g}uH"
        dim_str = f"{w_s}x{w_s}x{h_s}mm"
        h_str = f"H{h_s}mm"
        _ckcs_tol_map = {"J": "5%", "K": "10%", "L": "15%", "M": "20%", "N": "30%"}
        core: dict[str, Any] = {
            "material_type": "IND",
            "confidence": 0.90,
            "mounting": "SMD",
            "inductance_str": u_s,
            "dimensions": dim_str,
            "size_inductor": dim_str,
            "height": h_str,
            "special_def": "Molded",
            "manufacturer": "Cenker",
        }
        if tol_c and tol_c in _ckcs_tol_map:
            core["tolerance"] = _ckcs_tol_map[tol_c]
        specs.update(core)
        specs["specs"] = dict(specs)
        return specs

    # Murata Inductor: e.g. LQH32CN100K23L, LQH43MN101K03L
    m_mur_ind = re.match(r"^LQH(\d{2})[A-Z0-9]*?(\d{2,3}|[0-9R]+)([A-Z])", pn)
    if m_mur_ind:
        sz, ind_code, _ = m_mur_ind.groups()
        if "R" in ind_code:
            u_str = f"{ind_code.replace('R', '.')}uH"
        elif len(ind_code) == 3 and ind_code.isdigit():
            base = int(ind_code[:2])
            mult = int(ind_code[2])
            val = base * (10 ** mult)
            u_str = f"{val}uH"
        else:
            u_str = f"{ind_code}uH"
        pkg = MURATA_SIZE_TO_IMPERIAL.get(sz, "")
        specs.update({
            "material_type": "IND",
            "mounting": "SMD",
            "inductance_str": u_str,
            "manufacturer": "Murata",
            "manufacturer_code": "MT",
        })
        if pkg:
            specs["package"] = pkg
        return specs

    # Murata Ferrite Bead: e.g. BLM18PG121SN1D, BLM15AX102SN1D
    m_fer = re.match(r"^BLM(\d{2})[A-Z]{2}(\d{3})[A-Z0-9]*", pn)
    if m_fer:
        sz, imp_code = m_fer.groups()
        pkg = MURATA_SIZE_TO_IMPERIAL.get(sz, "")
        imp_val = int(imp_code[:2]) * (10 ** int(imp_code[2]))
        specs.update({
            "material_type": "FER",
            "mounting": "SMD",
            "impedance": f"{imp_val}R",
            "manufacturer": "Murata",
            "manufacturer_code": "MT",
        })
        if pkg:
            specs["package"] = pkg
        return specs

    # ─────────────────────────────────────────────────────────────────────────────
    # 4. PROTECTION & SENSORS (Varistors, Thermistors, Fuses)
    # ─────────────────────────────────────────────────────────────────────────────
    # Littelfuse Nano2 / Surface Mount Fuse: e.g. 0451002.MRL (2A), 0451.500MRL (500mA)
    m_fus = re.match(r"^(045[12])([0-9\.]+)", pn)
    if m_fus:
        _, cur_tag = m_fus.groups()
        c_clean = cur_tag.rstrip(".")
        try:
            cur_num = float(c_clean)
        except ValueError:
            cur_num = 0.0
        if cur_num >= 50:
            cur_num /= 1000.0
        if cur_num > 0:
            if cur_num < 1.0:
                ma = cur_num * 1000.0
                cur_s = f"{int(round(ma))}mA"
            else:
                cur_s = f"{int(cur_num)}A" if cur_num.is_integer() else f"{cur_num:g}A"
        else:
            cur_s = ""
        specs.update({
            "material_type": "FUS",
            "mounting": "SMD",
            "package": "2410",
            "type_fuse": "Fuses",
            "manufacturer": "Littelfuse",
            "manufacturer_code": "LT",
        })
        if cur_s:
            specs["fuse_current"] = cur_s
        return specs

    # Bel Fuse SMD PTC Resettable Fuse: e.g. 0ZCM0050FF2G (0603, 500mA), 0ZCH0100FF2G (1206, 1A)
    m_belfuse = re.match(r"^0ZC([MFGHKJ])(\d{4})[A-Z0-9]*$", pn)
    if m_belfuse:
        sz_let, cur_digits = m_belfuse.groups()
        pkg_map_bf = {"M": "0603", "K": "0805", "H": "1206", "G": "1210", "F": "1812", "J": "2018"}
        amps = int(cur_digits) / 100.0
        cur_s = f"{int(round(amps * 1000))}mA" if amps < 1.0 else (f"{int(amps)}A" if amps.is_integer() else f"{amps:g}A")
        specs.update({
            "material_type": "FUS",
            "mounting": "SMD",
            "package": pkg_map_bf.get(sz_let, "0603"),
            "type_fuse": "Resettable Fuse",
            "fuse_current": cur_s,
            "manufacturer": "Bel Fuse",
        })
        return specs

    # Littelfuse Varistor: e.g. V275LA10P (10mm/14mm), V275LA20AP (14mm), V275LA40AP (20mm)
    m_var_lf = re.match(r"^V(\d{2,3})LA(\d+)", pn)
    if m_var_lf:
        v_ac, rating_code = m_var_lf.groups()
        # Littelfuse LA series disc diameters by energy/model code
        la_size_map = {
            "1": "7mm", "2": "7mm", "4": "7mm",
            "5": "10mm", "7": "10mm", "10": "10mm",
            "15": "14mm", "20": "14mm",
            "40": "20mm",
        }
        specs.update({
            "material_type": "VAR",
            "mounting": "TH",
            "voltage_ac": f"{v_ac}VAC",
            "manufacturer": "Littelfuse",
            "manufacturer_code": "LT",
        })
        if rating_code in la_size_map:
            specs["varistor_size"] = la_size_map[rating_code]
        return specs

    # Epcos / TDK SIOV Leaded Varistor: e.g. B72207S0271K111 -> 7mm, 275VAC, Epcos
    m_ep_var = re.match(r"^B722(05|07|10|14|20)[A-Z]0?(\d{3})([JKLM])[A-Z0-9]*$", pn)
    if m_ep_var:
        sz_mm, v_code, _tol_v = m_ep_var.groups()
        siov_vac_map = {
            "111": "115VAC", "131": "130VAC", "141": "140VAC", "151": "150VAC",
            "171": "175VAC", "231": "230VAC", "251": "250VAC", "271": "275VAC",
            "301": "300VAC", "321": "320VAC", "351": "350VAC", "381": "385VAC",
            "421": "420VAC", "461": "460VAC", "511": "510VAC", "551": "550VAC",
            "621": "625VAC", "681": "680VAC",
        }
        v_ac_str = siov_vac_map.get(v_code) or f"{int(v_code[:2]) * (10 ** int(v_code[2]))}VAC"
        specs.update({
            "material_type": "VAR",
            "mounting": "TH",
            "package": "DISC",
            "voltage_ac": v_ac_str,
            "varistor_size": f"{int(sz_mm)}mm",
            "manufacturer": "Epcos",
            "manufacturer_code": "EP",
        })
        return specs

    # Murata NTC Thermistor: e.g. NCP18XH103F03RB, NCP15XH103F03RC
    m_ntc = re.match(r"^NC[PR](\d{2})[A-Z0-9]+?(\d{3})([A-Z])", pn)
    if m_ntc:
        sz, r_code, tol_code = m_ntc.groups()
        pkg = MURATA_SIZE_TO_IMPERIAL.get(sz, "")
        r_str = _parse_eia_res_ohms(r_code)
        specs.update({
            "material_type": "TER",
            "mounting": "SMD",
            "type_thermistor": "NTC",
            "manufacturer": "Murata",
            "manufacturer_code": "MT",
        })
        if pkg:
            specs["package"] = pkg
        if r_str:
            specs["resistance_str"] = r_str
        if tol_code in RES_TOL_MAP:
            specs["tolerance"] = RES_TOL_MAP[tol_code]
        return specs

    return specs


def resolve_ic_package_and_mounting(pn: str, family: str = "") -> tuple[str, str]:
    """Universal resolver for IC physical package and TH/SMD mounting from unambiguous MPN suffixes.

    Returns ("", "") when no unambiguous package encoding is present (never fabricates SOIC-8).
    """
    p_up = (pn or "").strip().upper()
    if not p_up:
        return "", ""

    # 1. Espressif RF/MCU Modules (WROOM, WROVER, MINI, SOLO, DEVKIT) — SMD Module, NOT SOIC-8
    if re.search(r"ESP(?:32|8266|8684)[-_](?:WROOM|WROVER|S[23]|C[236]|H2)?[-_]?(?:WROOM|WROVER|MINI|SOLO|PICO)", p_up):
        return "", "SMD"

    # 2. STM32 exact pin-count & package grammar: e.g. STM32F407VGT6 -> LQFP-100, STM32G030F6P6 -> TSSOP-20, STM32H753XIH6 -> TFBGA-265
    m_stm32 = re.match(r"^STM32[A-Z]\d[A-Z0-9]{2}([FGKCTRVZIX])[0-9A-Z]([TUHYP])\d?", p_up)
    if m_stm32:
        pin_let, pkg_let = m_stm32.groups()
        stm_pins = {"F": 20, "G": 28, "K": 32, "T": 36, "C": 48, "R": 64, "V": 100, "Z": 144, "I": 176, "X": 265}
        stm_pkgs = {"T": "LQFP", "U": "UFQFPN", "H": "TFBGA" if pin_let == "X" else "BGA", "Y": "WLCSP", "P": "TSSOP"}
        pins = stm_pins.get(pin_let)
        p_name = stm_pkgs.get(pkg_let)
        if pins and p_name:
            return f"{p_name}-{pins}", "SMD"

    # 3. Specific well-known exact IC packages
    if re.match(r"^CH340G\b", p_up):
        return "SOIC-16", "SMD"
    if re.match(r"^CH340C\b", p_up):
        return "SOIC-16", "SMD"
    if re.match(r"^CH340E\b", p_up):
        return "MSOP-10", "SMD"
    if re.match(r"^CP2102\b", p_up):
        return "QFN-28", "SMD"
    if re.match(r"^MP14\d{2}EN", p_up):
        return "SOIC-8", "SMD"
    if re.match(r"^XL40\d{2}", p_up):
        return "TO-263-5", "SMD"
    if re.match(r"^HT73\d{2}", p_up):
        return "SOT-89", "SMD"
    if re.match(r"^RP2040\b", p_up):
        return "QFN-56", "SMD"
    if re.match(r"^ESP8266EX\b", p_up):
        return "QFN-32", "SMD"

    # 4. ATMEGA / ATTINY packages
    if p_up.startswith(("ATMEGA", "ATTINY")):
        p_base = re.sub(r"(?:\(R\)|R|T)$", "", p_up)
        if p_base.endswith("-PU") or p_base.endswith("PU"):
            return ("DIP-28" if any(k in p_base for k in ("328", "168", "88")) else "DIP-8"), "TH"
        if p_base.endswith("-AU") or p_base.endswith("AU"):
            return ("TQFP-32" if any(k in p_base for k in ("328", "168", "88", "828")) else "TQFP-44"), "SMD"
        if p_base.endswith("-MU") or p_base.endswith("MU"):
            return "VQFN-32", "SMD"
        if p_base.endswith("-SSU") or p_base.endswith("SSU"):
            return "SOIC-8", "SMD"

    # 4b. Microchip PIC unambiguous package suffixes (never guess SOIC-8 for /SO which is 18- or 28-pin!)
    if p_up.startswith("PIC"):
        if re.search(r"/SP\b", p_up):
            return "DIP-28", "TH"
        if re.search(r"/P\b", p_up):
            if p_up.startswith("PIC12"):
                return "DIP-8", "TH"
            if any(k in p_up for k in ("505", "676", "1503")):
                return "DIP-14", "TH"
            if any(k in p_up for k in ("627", "F54")):
                return "DIP-18", "TH"
            if any(k in p_up for k in ("877", "452", "4550")):
                return "DIP-40", "TH"
            return "DIP-8", "TH"
        if re.search(r"/OT\b", p_up):
            return "SOT-23", "SMD"
        if re.search(r"/SN", p_up):
            return "SOIC-8", "SMD"
        if re.search(r"/SL\b", p_up):
            return "SOIC-14", "SMD"
        if re.search(r"/PH\b", p_up):
            return "TQFP-144", "SMD"
        if re.search(r"/(?:SO|SS|PT|ML|MV)\b", p_up):
            return "", "SMD"

    # 5. TI unambiguous package suffixes (DDC=SOT-23-6, DBZ=SOT-23-3, DBV=SOT-23-5, DCK=SC-70, RGT=QFN-16, RGE=QFN-24)
    if re.search(r"DDC[RT]?$", p_up):
        return "SOT-23-6", "SMD"
    if re.search(r"DBZ[RT]?$", p_up):
        return "SOT-23-3", "SMD"
    if re.search(r"DBV[RT]?$", p_up):
        return "SOT-23-5", "SMD"
    if re.search(r"DCK[RT]?$", p_up):
        return "SC-70-6", "SMD"
    if re.search(r"RGT[RT]?$", p_up):
        return "QFN-16", "SMD"
    if re.search(r"RGE[RT]?$", p_up):
        return "QFN-24", "SMD"
    if re.search(r"QFN-?(\d+)$", p_up):
        m_q = re.search(r"QFN-?(\d+)$", p_up)
        return f"QFN-{m_q.group(1)}", "SMD"

    # 6. Explicit TO-92 (/TO suffix like MCP1700-3302E/TO)
    if re.search(r"(?:/TO|-TO92|TO-?92)$", p_up):
        return "TO-92", "TH"

    # 7. TO-220 TH (LM7805CT, LM2596T-5.0, TIP, BTA)
    if re.search(r"(?:-220|TO-?220|CT$|CV$|T-(?:3\.3|5\.0|12|ADJ))$", p_up) and any(
        k in p_up for k in ("2596", "2576", "78", "79", "TIP", "BTA", "BTB", "IRF")
    ):
        return "TO-220", "TH"

    # 8. TO-263 / D2PAK SMD
    if re.search(r"(?:S-(?:5\.0|3\.3|12|ADJ)|-263|D2T)$", p_up) and any(k in p_up for k in ("2596", "2576", "78", "79")):
        return "TO-263", "SMD"

    # 9. TO-252 / DPAK SMD
    if re.search(r"(?:-252|DPAK|BDTRKG|DT)$", p_up):
        return "TO-252", "SMD"

    # 10. SOT-223 (AMS1117 / LM1117 / LD1117 unless explicit TO-252/TO-220)
    if re.search(r"(?:SOT-?223)", p_up) or (
        "1117" in p_up and not re.search(r"(?:DT|DPAK|252|220|TO-?92)", p_up)
    ):
        return "SOT-223", "SMD"

    # 11. Explicit SOT-23 variants
    m_sot = re.search(r"SOT-?23(?:-([356]))?$", p_up)
    if m_sot:
        return (f"SOT-23-{m_sot.group(1)}" if m_sot.group(1) else "SOT-23"), "SMD"

    # 12. SSOP-28 (FT232RL, /SS)
    if re.search(r"(?:RL|SSOP|/SS)$", p_up) and "232" in p_up:
        return "SSOP-28", "SMD"

    # 13. TSSOP
    if re.search(r"(?:PW|PWR|PWTR|TSSOP)$", p_up):
        if "595" in p_up or "238" in p_up or "138" in p_up or "164" in p_up or "165" in p_up:
            return "TSSOP-16", "SMD"
        if "324" in p_up or "339" in p_up or "074" in p_up or "084" in p_up:
            return "TSSOP-14", "SMD"
        if "030F" in p_up or "F6P" in p_up:
            return "TSSOP-20", "SMD"
        return "TSSOP-8", "SMD"

    # 14. QFP / TQFP / LQFP
    if re.search(r"(?:/PT|TQFP|LQFP)", p_up):
        m_pins = re.search(r"(?:TQFP|LQFP)-?(\d+)", p_up)
        if m_pins:
            return f"LQFP-{m_pins.group(1)}", "SMD"
        return "TQFP-44", "SMD"

    # 15. TH DIP Packages
    if re.search(r"^CD40\d+BE$", p_up):
        if any(k in p_up for k in ("4051", "4052", "4053", "4017", "4040", "4060", "4094")):
            return "DIP-16", "TH"
        return "DIP-14", "TH"
    if (
        re.search(r"(?:-I/P|-E/P|/P|[0-9][NP]|CPA|EPA|CPE|EPE|\.P|DIP-?\d*)$", p_up)
        and not re.search(r"(?:SN|SO|DR|DT|PW|PWR|DDA|EN)$", p_up)
    ):
        if "877" in p_up or "452" in p_up or "4550" in p_up:
            return "DIP-40", "TH"
        if "324" in p_up or "339" in p_up or "074" in p_up or "084" in p_up:
            return "DIP-14", "TH"
        if "595" in p_up or "2803" in p_up or "2003" in p_up or "3232" in p_up or "232" in p_up:
            return "DIP-16", "TH"
        return "DIP-8", "TH"

    # 16. SOIC-16 / SOIC-14 / SOIC-8 (only on explicit SOIC suffixes, never bare fallback!)
    if re.search(r"(?:CSE|ESE|SOIC-?16|595D|3232|16D)(?:\+|TR|T)?$", p_up):
        return "SOIC-16", "SMD"
    if re.search(r"(?:324D|339D|074D|084D|04D|00D|08D|14D)(?:R|T)?$", p_up):
        return "SOIC-14", "SMD"
    if re.search(r"(?:DR|DDA|DTR|SO|SN|SSHM|SIM|SIQ|/SO|CSA|ESA|EESA|EEPA)(?:\+|TR|T|-T)?$", p_up):
        if p_up.endswith("EEPA"):
            return "DIP-8", "TH"
        if "324" in p_up or "339" in p_up or "074" in p_up or "084" in p_up:
            return "SOIC-14", "SMD"
        return "SOIC-8", "SMD"
    # Specific family trailing 'D' for standard TI/Nexperia SOIC parts (e.g. LM358D, NE555D, 74HC04D)
    if re.match(r"^(?:LM358|LM393|LM2904|LM2903|NE555|NE5532|TL072|TL082|OPA\d+|SN65HVD\d+|MCP\d+)D$", p_up):
        return "SOIC-8", "SMD"
    if re.match(r"^(?:74HC|74HCT|74AHC|74LVC|CD40|HEF40)\d+D$", p_up):
        if any(k in p_up for k in ("595", "138", "139", "164", "165", "238", "4051", "4052", "4053")):
            return "SOIC-16", "SMD"
        return "SOIC-14", "SMD"

    return "", ""


def _infer_regulator_electricals(p_up: str) -> tuple[str, str]:
    """Extract standard output voltage and current from linear regulator MPNs."""
    v_out = ""
    i_out = ""

    # Explicit suffix voltage: e.g. AMS1117-3.3, LD1117S50, LM1117IMPX-3.3, MCP1700-3302E/TO
    m_v = re.search(r"[-_](1\.2|1\.5|1\.8|2\.5|2\.85|3\.0|3\.3|5\.0|5|9|12|15|18|24|ADJ)\b", p_up)
    if m_v:
        raw_v = m_v.group(1)
        if raw_v == "ADJ":
            v_out = "Adjustable"
        elif raw_v == "5.0":
            v_out = "5V"
        elif raw_v == "3.0":
            v_out = "3V"
        else:
            v_out = f"{raw_v}V"
    elif re.match(r"^(?:LM|MC|L)7[89](L?)(\d{2})", p_up):
        m78 = re.match(r"^(?:LM|MC|L)7[89](L?)(\d{2})", p_up)
        is_low, digits = m78.groups()
        v_map_78 = {"05": "5V", "06": "6V", "08": "8V", "09": "9V", "12": "12V", "15": "15V", "18": "18V", "24": "24V", "33": "3.3V"}
        v_out = v_map_78.get(digits, "")
        i_out = "100mA" if is_low == "L" else "1A"
    elif re.match(r"^HT73(\d{2})", p_up):
        d = re.match(r"^HT73(\d{2})", p_up).group(1)
        v_out = {"33": "3.3V", "30": "3V", "50": "5V", "18": "1.8V", "25": "2.5V"}.get(d, "")
        i_out = "250mA"
    elif re.match(r"^MCP170\d-(\d{2})", p_up):
        d = re.match(r"^MCP170\d-(\d{2})", p_up).group(1)
        v_out = {"33": "3.3V", "30": "3V", "50": "5V", "18": "1.8V", "25": "2.5V", "12": "1.2V"}.get(d, "")
        i_out = "250mA"
    elif re.match(r"^TL431", p_up):
        v_out = "2.5V"
        i_out = "100mA"

    if not i_out and "1117" in p_up:
        i_out = "1A"

    return v_out, i_out


def decode_ics(pn: str) -> dict[str, Any]:
    """Universal Integrated Circuit decoder across all major IC categories."""
    specs: dict[str, Any] = {}
    p_up = pn.upper()

    # 1. Interface, Communication, Wireless Modules & Sensor ICs (ICC)
    if re.match(
        r"^(?:MAX3232|MAX232|MAX1487|MAX481|MAX483|MAX485|MAX487|MAX488|MAX489|MAX490|MAX491|"
        r"ST3485|SP3485|SN65HVD|SN75176|MCP2551|FT232|CP210|CH340|ADM2483|ADM3251|ADM3485|ADM485|"
        r"DS18B20|DS18S20|ESP32|ESP8266|ESP8684)",
        p_up,
    ):
        if "DS18B20" in p_up or "DS18S20" in p_up:
            # Maxim/ADI: DS18B20(+) / -PAR = TO-92 (TH), DS18B20Z = SOIC-8 (SMD), DS18B20U = MSOP-8 (SMD)
            base_pn = "DS18B20" if "DS18B20" in p_up else "DS18S20"
            if re.match(r"^DS18[BS]20Z", p_up):
                pkg, mnt = "SOIC-8", "SMD"
            elif re.match(r"^DS18[BS]20U", p_up):
                pkg, mnt = "MSOP-8", "SMD"
            else:
                pkg, mnt = "TO-92", "TH"
            mfr = "Maxim"
        elif p_up.startswith(("ESP32", "ESP8266", "ESP8684")):
            pkg, mnt = resolve_ic_package_and_mounting(pn, family="ICC")
            mfr = "Espressif"
            base_pn = p_up
        else:
            pkg, mnt = resolve_ic_package_and_mounting(pn, family="ICC")
            if p_up.startswith("MAX"):
                mfr = "Maxim"
            elif p_up.startswith(("SN65", "SN75")):
                mfr = "TI"
            elif p_up.startswith("FT"):
                mfr = "FTDI"
            elif p_up.startswith("ST"):
                mfr = "ST"
            elif p_up.startswith("MCP"):
                mfr = "Microchip"
            elif p_up.startswith("ADM"):
                mfr = "Analog Devices"
            elif p_up.startswith("CH340"):
                mfr = "WCH"
            elif p_up.startswith("SP3485"):
                mfr = "MaxLinear"
            else:
                mfr = "Silicon Labs"
            if p_up.startswith("FT232R") and not p_up.startswith("FT232RN"):
                base_pn = "FT232R"
            else:
                base_pn = re.sub(r"[-_]?(?:CSE|ESE|CPA|EPA|CSA|ESA|EESA|EEPA|DR|RL|R|T|\+)$", "", p_up)
        specs.update({
            "material_type": "ICC",
            "value_pn": base_pn,
            "manufacturer": mfr,
        })
        if "DS18B20" in p_up or "DS18S20" in p_up:
            specs["type_interface"] = "Temperature Sensor"
        elif p_up.startswith(("ESP32", "ESP8266", "ESP8684")):
            specs["type_interface"] = "Blue+Wifi Trans. Module"
        elif p_up.startswith(("ST3485", "SP3485", "SN75176", "ADM3485", "ADM485", "MAX1487", "MAX481", "MAX483", "MAX485", "MAX487", "MAX488", "MAX489", "MAX490", "MAX491")):
            specs["type_interface"] = "RS485 Transceiver"
        elif p_up.startswith(("MCP2551", "SN65HVD23")):
            specs["type_interface"] = "CAN Transceiver"
        elif p_up.startswith(("CH340", "FT232")):
            specs["type_interface"] = "USB to Serial UART"
        elif p_up.startswith("CP210"):
            specs["type_interface"] = "USB to UART"
        elif p_up.startswith(("MAX3232", "MAX232", "SN65HVD")):
            specs["type_interface"] = "IC Transciever"
        elif p_up.startswith(("ADM2483", "ADM3251")):
            specs["type_interface"] = "Digital Isolators"
        if mnt:
            specs["mounting"] = mnt
        if pkg:
            specs["package"] = pkg
        return specs

    # 2. Operational Amplifiers & Comparators (AMP)
    if re.match(r"^(?:LM358|LM324|LM2904|LM2902|LM393|LM339|TLV\d+|OPA\d+|MCP60\d+|AD8\d+|INA\d+|OP07|NE5532)", p_up):
        pkg, mnt = resolve_ic_package_and_mounting(pn, family="AMP")
        mfr = "Microchip" if p_up.startswith("MCP") else (
            "Analog Devices" if p_up.startswith("AD") else "TI"
        )
        base_pn = re.sub(r"[-_]?(?:DR|DT|D|N|P|PW|PWR|PA|I/SN|E/SN|DBVR|DBVT|DCKR)$", "", p_up)
        specs.update({
            "material_type": "AMP",
            "value_pn": base_pn,
            "manufacturer": mfr,
        })
        if mnt:
            specs["mounting"] = mnt
        if pkg:
            specs["package"] = pkg
        return specs

    # 3. SMPS & Switching Regulators (ICS)
    if re.match(r"^(?:TPS54\d+|TPS6\d+|LM2596|LM2576|VIPER\d+|LNK\d+|TNY\d+|TOP\d+|MC34063|XL40\d+|MP14\d+|MP23\d+|SY8\d+)", p_up):
        pkg, mnt = resolve_ic_package_and_mounting(pn, family="ICS")
        if p_up.startswith(("LNK", "TNY", "TOP")):
            mfr = "Power Integrations"
        elif p_up.startswith("VIPER"):
            mfr = "ST"
        elif p_up.startswith(("MP14", "MP23")):
            mfr = "MPS"
        elif p_up.startswith("XL40"):
            mfr = "XLSEMI"
        elif p_up.startswith("SY8"):
            mfr = "Silergy"
        else:
            mfr = "TI"
        base_pn = re.sub(r"[-_]?(?:DDCR|DDCT|DDC|RGTR|RGT|DDA|DR|S|DT|D|N|P|ADJ|EN|E1)$", "", p_up)
        specs.update({
            "material_type": "ICS",
            "value_pn": base_pn,
            "manufacturer": mfr,
        })
        if mnt:
            specs["mounting"] = mnt
        if pkg:
            specs["package"] = pkg
        return specs

    # 4. Voltage Regulators & Linear LDOs (ICR)
    if re.match(r"^(?:AMS1117|LM1117|LD1117|NCP1117|MC78\d+|LM78\d+|L78\d+|LM79\d+|MC79\d+|L79\d+|TL431|MCP170\d|HT73\d+|LP29\d+|TPS7\d+)", p_up):
        pkg, mnt = resolve_ic_package_and_mounting(pn, family="ICR")
        if not pkg and re.match(r"^(?:MC78|MC79)\d{2}[A-Z]?DT(?:RKG|G|R)", p_up):
            pkg, mnt = "DPAK", "SMD"
        if p_up.startswith("AMS"):
            mfr = "AMS"
        elif p_up.startswith(("LD", "L78", "L79")):
            mfr = "ST"
        elif p_up.startswith(("MC78", "MC79", "NCP")):
            mfr = "On Semi"
        elif p_up.startswith("MCP"):
            mfr = "Microchip"
        elif p_up.startswith("HT"):
            mfr = "Holtek"
        else:
            mfr = "TI"
        v_out, i_out = _infer_regulator_electricals(p_up)
        specs.update({
            "material_type": "ICR",
            "type_regulator": "Voltage Reference" if p_up.startswith("TL431") else "Linear Regulator",
            "value_pn": p_up,
            "manufacturer": mfr,
        })
        if mnt:
            specs["mounting"] = mnt
        if pkg:
            specs["package"] = pkg
        if v_out:
            specs["regulator_voltage"] = v_out
        if i_out:
            specs["regulator_current"] = i_out
        return specs

    # 5. Microcontrollers (MCU — note ESP32/ESP8266 live in ICC per DEKA rules.xlsx)
    if re.match(r"^(?:STM32|STM8|PIC(?:1[0268]|24|32)|DSPIC|ATMEGA|ATTINY|RP2040|NRF52)", p_up):
        pkg, mnt = resolve_ic_package_and_mounting(pn, family="MCU")
        if p_up.startswith("STM"):
            mfr = "ST"
        elif p_up.startswith(("PIC", "AT", "DSPIC")):
            mfr = "Microchip"
        elif p_up.startswith("NRF"):
            mfr = "Nordic"
        else:
            mfr = "Raspberry Pi"
        specs.update({
            "material_type": "MCU",
            "value_pn": p_up,
            "manufacturer": mfr,
        })
        if mnt:
            specs["mounting"] = mnt
        if pkg:
            specs["package"] = pkg
        return specs

    # 6. Memory (EEPROM & SPI Flash — ICM)
    if re.match(r"^(?:24LC\d+|AT24C\d+|M24C\d+|W25Q\d+|W25X\d+|AT25\d+|MX25\d+|93LC\d+)", p_up):
        pkg, mnt = resolve_ic_package_and_mounting(pn, family="ICM")
        mfr = "Winbond" if p_up.startswith("W25") else (
            "ST" if p_up.startswith("M24") else (
                "Macronix" if p_up.startswith("MX") else "Microchip"
            )
        )
        base_pn = re.sub(r"[-_]?(?:SSHM|JVSIM|JVSSIQ|I/SN|E/SN|T|TR)$", "", p_up)
        specs.update({
            "material_type": "ICM",
            "value_pn": base_pn,
            "manufacturer": mfr,
        })
        if mnt:
            specs["mounting"] = mnt
        if pkg:
            specs["package"] = pkg
        return specs

    # 7. Logic & Timer ICs (ICL)
    if re.match(r"^(?:74HC|74HCT|74AHC|74LVC|CD40\d+|HEF40\d+|SN74|NE555|LM555|TLC555|SA555)", p_up):
        pkg, mnt = resolve_ic_package_and_mounting(pn, family="ICL")
        mfr = (
            "TI"
            if p_up.startswith(("CD40", "SN74", "NE555", "LM555", "TLC555", "SA555"))
            else ("Diodes" if re.search(r"T\d{1,2}-(?:7|13)$", p_up) else "Nexperia")
        )
        base_pn = re.sub(r"[-_]?(?:DR|D|PWR|PW|N|P|BE|BT)$", "", p_up)
        specs.update({
            "material_type": "ICL",
            "value_pn": base_pn,
            "manufacturer": mfr,
        })
        if mnt:
            specs["mounting"] = mnt
        if pkg:
            specs["package"] = pkg
        return specs

    return specs


def decode_electromechanical(pn: str) -> dict[str, Any]:
    """Universal Relays, Switches, Buzzers, Crystals, Displays, Adapters, Antennas."""
    specs: dict[str, Any] = {}
    p_up = pn.upper()

    # 0. Abracon Crystals: e.g. ABM8-8.000MHZ-B2-T, ABM3-16.000MHZ-D2Y-T, ABLS-12.000MHZ-B4-T
    m_abr = re.match(r"^(ABM8|ABM3|ABM7|ABLS|ABMM)[A-Z0-9]*[-_](\d+(?:\.\d+)?)\s*(MHZ|KHZ)", p_up)
    if m_abr:
        fam_c, freq_num, freq_u = m_abr.groups()
        f_val = float(freq_num)
        f_clean = f"{int(f_val)}" if f_val.is_integer() else f"{f_val:g}"
        u_clean = "MHz" if freq_u == "MHZ" else "kHz"
        pkg_c = "HC-49S" if fam_c == "ABLS" else ("3.2x2.5mm" if fam_c == "ABM8" else "5.0x3.2mm")
        specs.update({
            "material_type": "CRY",
            "mounting": "SMD",
            "frequency_str": f"{f_clean}{u_clean}",
            "package": pkg_c,
            "manufacturer": "Abracon",
        })
        return specs

    # 1. Relays (Omron G5V, G5Q, G2R, G6K, G5LE; Hongfa HF; Songle SRD; TE RT)
    if re.match(r"^(?:G5V|G5Q|G5LE|G5NB|G2R|G6K|G6B|G6D|HF32|HF46|HF115|SRD-|RT314)", p_up):
        mfr = "Omron" if p_up.startswith("G") else (
            "Hongfa" if p_up.startswith("HF") else (
                "TE Connectivity" if p_up.startswith("RT") else "Songle"
            )
        )
        # Extract explicit coil voltage without blind 5V default
        v_coil = ""
        m_v = re.search(r"(?:DC|[-/])0?(5|6|9|12|24|48)(?:\b|V|VDC|[-/])", p_up)
        if m_v:
            v_coil = f"{int(m_v.group(1))}V"
        mnt = "SMD" if (p_up.startswith("G6K-2F") or "SMD" in p_up or "SMT" in p_up) else "TH"
        specs.update({
            "material_type": "REL",
            "mounting": mnt,
            "manufacturer": mfr,
        })
        if v_coil:
            specs["relay_coil_voltage"] = v_coil
        return specs

    # 2. Tactile & DIP Switches (Omron B3F/B3FS/B3U, Alps SK, C&K KSC, E-Switch TL)
    if re.match(r"^(?:B3F|B3S|B3U|B3W|KSC|KSA|TL\d{4}|SKH|DIP-?\d)", p_up):
        specs.update({
            "material_type": "SWT",
            "type_switch": "DIP Switch" if p_up.startswith("DIP") else "Tactile Switch",
        })
        if p_up.startswith(("B3F", "B3S", "B3U", "B3W")):
            specs["manufacturer"] = "Omron"
        elif p_up.startswith(("KSC", "KSA")):
            specs["manufacturer"] = "C&K"
        elif p_up.startswith("SKH"):
            specs["manufacturer"] = "Alps"
        if "SMD" in p_up or "SMT" in p_up or "B3FS" in p_up or "B3U" in p_up:
            specs["mounting"] = "SMD"
        elif "TH" in p_up or "THT" in p_up or "B3F-" in p_up or "DIP" in p_up:
            specs["mounting"] = "TH"
        return specs

    return specs


def decode_discrete_semiconductors(pn: str) -> dict[str, Any]:
    """Universal decoder for discrete semiconductors (BJT Transistors, MOSFETs, Diodes)."""
    clean_pn = (pn or "").strip().upper()
    if not clean_pn or len(clean_pn) < 3:
        return {}

    # Strip distributor / tape packaging suffixes to get base part
    clean = re.sub(
        r"[-_]?(?:HTSA\d+|XTSA\d+|HTMA\d+|XTMA\d+)$",
        "",
        clean_pn,
        flags=re.I,
    )
    clean = re.sub(r"[-_]?(?:E\d{4}|H\d{4})$", "", clean, flags=re.I)
    clean = re.sub(
        r"(?:[-_]?(?:TR|REEL|TAPE|TRPBF|PBF|NOPB|LF|E3|GE3|G3|G4|T1G|T3G|TA|TC|ROHS)|[,/](?:115|215|125|135|T1|T3|SN|SL|SO))$",
        "",
        clean,
        flags=re.I,
    )
    clean = re.sub(r"-(?:7|13)(?:-F)?$", "", clean, flags=re.I)

    specs: dict[str, Any] = {}

    # ─────────────────────────────────────────────────────────────────────────────
    # 1. BIPOLAR TRANSISTORS (TRA)
    # ─────────────────────────────────────────────────────────────────────────────

    # 1a. Pro Electron Medium Power SOT-89: BCX51..BCX56
    m_bcx = re.match(r"^(BCX5[1-6])(?:[-_]?(10|16))?$", clean)
    if m_bcx:
        fam, gain = m_bcx.group(1), m_bcx.group(2)
        is_pnp = fam in ("BCX51", "BCX52", "BCX53")
        v_map = {"BCX51": "45V", "BCX54": "45V", "BCX52": "60V", "BCX55": "60V", "BCX53": "80V", "BCX56": "80V"}
        val_pn = f"{fam}-{gain}" if gain else fam
        specs.update({
            "material_type": "TRA",
            "material_type_name": "Transistör",
            "confidence": 0.95,
            "mounting": "SMD",
            "package": "SOT-89",
            "tra_type": "PNP" if is_pnp else "NPN",
            "value_pn": val_pn,
            "value_tra": val_pn,
            "voltage": v_map.get(fam, "45V"),
            "current": "1A",
            "wattage": "1W",
        })
        if any(k in clean_pn for k in ("HTSA", "E6327", "XTSA", "H6327")):
            specs["manufacturer"] = "Infineon"
            specs["manufacturer_code"] = "IN"
        elif any(k in clean_pn for k in (",115", ",215", "115", "215")):
            specs["manufacturer"] = "Nexperia"
            specs["manufacturer_code"] = "NP"
        specs["specs"] = dict(specs)
        return specs

    # 1b. Pro Electron Medium Power SOT-223: BCP51..BCP56
    m_bcp = re.match(r"^(BCP5[1-6])(?:[-_]?(10|16))?$", clean)
    if m_bcp:
        fam, gain = m_bcp.group(1), m_bcp.group(2)
        is_pnp = fam in ("BCP51", "BCP52", "BCP53")
        v_map = {"BCP51": "45V", "BCP54": "45V", "BCP52": "60V", "BCP55": "60V", "BCP53": "80V", "BCP56": "80V"}
        val_pn = f"{fam}-{gain}" if gain else fam
        specs.update({
            "material_type": "TRA",
            "material_type_name": "Transistör",
            "confidence": 0.95,
            "mounting": "SMD",
            "package": "SOT-223",
            "tra_type": "PNP" if is_pnp else "NPN",
            "value_pn": val_pn,
            "value_tra": val_pn,
            "voltage": v_map.get(fam, "45V"),
            "current": "1A",
            "wattage": "1.5W",
        })
        specs["specs"] = dict(specs)
        return specs

    # 1c. Pro Electron General Purpose SOT-23: BC846..BC850 (NPN) and BC856..BC860 (PNP)
    m_bc84x = re.match(r"^(BC8[45][6-9]|BC8[56]0)(W?)(?:[-_]?([ABC]))?$", clean)
    if m_bc84x:
        fam, is_w, gain = m_bc84x.groups()
        is_pnp = fam in ("BC856", "BC857", "BC858", "BC859", "BC860")
        v_map = {
            "BC846": "65V", "BC856": "65V",
            "BC847": "45V", "BC857": "45V",
            "BC848": "30V", "BC858": "30V",
            "BC849": "30V", "BC859": "30V",
            "BC850": "45V", "BC860": "45V",
        }
        val_pn = f"{fam}{is_w}{gain}" if gain else f"{fam}{is_w}"
        specs.update({
            "material_type": "TRA",
            "material_type_name": "Transistör",
            "confidence": 0.95,
            "mounting": "SMD",
            "package": "SOT-323" if is_w else "SOT-23",
            "tra_type": "PNP" if is_pnp else "NPN",
            "value_pn": val_pn,
            "value_tra": val_pn,
            "voltage": v_map.get(fam, "45V"),
            "current": "100mA",
            "wattage": "250mW",
        })
        specs["specs"] = dict(specs)
        return specs

    # 1d. High current SOT-23: BC817 (NPN), BC807 (PNP)
    m_bc817 = re.match(r"^(BC8[01][78])(W?)(?:[-_]?(16|25|40))?$", clean)
    if m_bc817:
        fam, is_w, gain = m_bc817.groups()
        is_pnp = fam in ("BC807", "BC808")
        val_pn = f"{fam}-{gain}" if gain else fam
        specs.update({
            "material_type": "TRA",
            "material_type_name": "Transistör",
            "confidence": 0.95,
            "mounting": "SMD",
            "package": "SOT-323" if is_w else "SOT-23",
            "tra_type": "PNP" if is_pnp else "NPN",
            "value_pn": val_pn,
            "value_tra": val_pn,
            "voltage": "45V" if fam in ("BC807", "BC817") else "25V",
            "current": "500mA",
            "wattage": "300mW",
        })
        specs["specs"] = dict(specs)
        return specs

    # 1e. Standard JEDEC Small Signal (MMBT3904, MMBT3906, MMBT2222, MMBT4401, MMBT4403, 2N3904, 2N3906, 2N2222)
    m_jedec_tra = re.match(r"^(MMBT|2N|P2N)(2222A?|3904|3906|4401|4403|5551|5401)(L?)$", clean)
    if m_jedec_tra:
        pfx, num, _ = m_jedec_tra.groups()
        is_smd = pfx.startswith("MMBT")
        is_pnp = num.startswith(("3906", "4403", "2907", "5401"))
        v_map = {"2222": "40V", "2222A": "40V", "3904": "40V", "3906": "40V", "4401": "40V", "4403": "40V", "5551": "160V", "5401": "150V"}
        i_map = {"2222": "800mA", "2222A": "800mA", "3904": "200mA", "3906": "200mA", "4401": "600mA", "4403": "600mA", "5551": "600mA", "5401": "600mA"}
        val_pn = f"{pfx}{num}"
        specs.update({
            "material_type": "TRA",
            "material_type_name": "Transistör",
            "confidence": 0.95,
            "mounting": "SMD" if is_smd else "TH",
            "package": "SOT-23" if is_smd else "TO-92",
            "tra_type": "PNP" if is_pnp else "NPN",
            "value_pn": val_pn,
            "value_tra": val_pn,
            "voltage": v_map.get(num, "40V"),
            "current": i_map.get(num, "200mA"),
            "wattage": "350mW" if is_smd else "625mW",
        })
        specs["specs"] = dict(specs)
        return specs

    # ─────────────────────────────────────────────────────────────────────────────
    # 2. FIELD-EFFECT TRANSISTORS (FET / MOSFET)
    # ─────────────────────────────────────────────────────────────────────────────

    # 2a. Small signal SOT-23 MOSFETs: 2N7002, BSS138, BSS84, SI2300..SI2302, AO3400..AO3401
    m_fet_sot23 = re.match(r"^(2N7002[A-Z]?|BSS138|BSS84|SI230[012][A-Z]*|AO340[01][A-Z]*|BS170)$", clean)
    if m_fet_sot23:
        core = m_fet_sot23.group(1)
        is_th = core == "BS170"
        is_pch = core.startswith("BSS84") or "2301" in core or "3401" in core
        v_val = "60V" if core.startswith("2N7002") or core == "BS170" else ("50V" if core.startswith("BSS") else ("20V" if core.startswith("SI23") else "30V"))
        specs.update({
            "material_type": "FET",
            "material_type_name": "MOSFET",
            "confidence": 0.95,
            "mounting": "TH" if is_th else "SMD",
            "package": "TO-92" if is_th else "SOT-23",
            "fet_channel": "P Channel" if is_pch else "N Channel",
            "value_pn": core,
            "value_fet": core,
            "voltage": v_val,
        })
        specs["specs"] = dict(specs)
        return specs

    # 2b. Power MOSFETs (IRFZ44N, IRF3205, IRF540N, IRF9540N)
    m_power_fet = re.match(r"^(IRF[ZBPS]?\d{3,4}[A-Z]*)$", clean)
    if m_power_fet:
        core = m_power_fet.group(1)
        is_pch = "9540" in core or "9640" in core or "9Z" in core
        specs.update({
            "material_type": "FET",
            "material_type_name": "MOSFET",
            "confidence": 0.95,
            "mounting": "TH",
            "package": "TO-220",
            "fet_channel": "P Channel" if is_pch else "N Channel",
            "value_pn": core,
            "value_fet": core,
        })
        specs["specs"] = dict(specs)
        return specs

    # ─────────────────────────────────────────────────────────────────────────────
    # 3. DIODES (DIO)
    # ─────────────────────────────────────────────────────────────────────────────

    # 3a. Fast Switching Diodes: 1N4148, LL4148, BAS16, BAV99, BAW56, BAV70
    m_sw_dio = re.match(r"^(1N4148[A-Z]*|LL4148|BAS16|BAV99|BAW56|BAV70)$", clean)
    if m_sw_dio:
        core = m_sw_dio.group(1)
        if core in ("BAS16", "BAV99", "BAW56", "BAV70"):
            pkg, mnt = "SOT-23", "SMD"
        elif core.startswith("1N4148W"):
            pkg, mnt = "SOD-123", "SMD"
        elif core == "LL4148":
            pkg, mnt = "SOD-80", "SMD"
        else:
            pkg, mnt = "DO-35", "TH"
        specs.update({
            "material_type": "DIO",
            "material_type_name": "Diyot",
            "type_diode": "Switching",
            "confidence": 0.95,
            "mounting": mnt,
            "package": pkg,
            "value_pn": core,
            "value_dio": core,
            "voltage": "100V",
            "current": "150mA",
        })
        specs["specs"] = dict(specs)
        return specs

    # 3b. Schottky Diodes: BAT54 series, 1N5817..1N5819, SS14..SS34
    m_schottky = re.match(r"^(BAT54[ACSW]?|1N581[789]|SS[1235][246])$", clean)
    if m_schottky:
        core = m_schottky.group(1)
        if core.startswith("BAT54"):
            pkg, mnt = ("SOT-323", "SMD") if "W" in core else ("SOT-23", "SMD")
            v_val, i_val = "30V", "200mA"
        elif core.startswith("SS1"):
            pkg, mnt, v_val, i_val = "SMA", "SMD", "40V", "1A"
        elif core.startswith("SS2"):
            pkg, mnt, v_val, i_val = "SMB", "SMD", "40V", "2A"
        elif core.startswith("SS3"):
            pkg, mnt, v_val, i_val = "SMC", "SMD", "40V", "3A"
        else:
            pkg, mnt = "DO-41", "TH"
            v_val = {"1N5817": "20V", "1N5818": "30V", "1N5819": "40V"}.get(core, "40V")
            i_val = "1A"
        specs.update({
            "material_type": "DIO",
            "material_type_name": "Diyot",
            "type_diode": "Schottky",
            "confidence": 0.95,
            "mounting": mnt,
            "package": pkg,
            "value_pn": core,
            "value_dio": core,
            "voltage": v_val,
            "current": i_val,
        })
        specs["specs"] = dict(specs)
        return specs

    # 3c. Standard Rectifier Diodes: 1N4001..1N4007, M1..M7, S1A..S1M
    m_rect = re.match(r"^(1N400[1-7]|M[1-7]|S1[A-M])$", clean)
    if m_rect:
        core = m_rect.group(1)
        is_th = core.startswith("1N400")
        v_map_rect = {
            "1N4001": "50V", "M1": "50V", "S1A": "50V",
            "1N4002": "100V", "M2": "100V", "S1B": "100V",
            "1N4004": "400V", "M4": "400V", "S1G": "400V",
            "1N4007": "1000V", "M7": "1000V", "S1M": "1000V",
        }
        specs.update({
            "material_type": "DIO",
            "material_type_name": "Diyot",
            "type_diode": "Rectifier",
            "confidence": 0.95,
            "mounting": "TH" if is_th else "SMD",
            "package": "DO-41" if is_th else "SMA",
            "value_pn": core,
            "value_dio": core,
            "voltage": v_map_rect.get(core, "1000V"),
            "current": "1A",
        })
        specs["specs"] = dict(specs)
        return specs

    return {}


def decode_universal_mpn(part_number: str) -> dict[str, Any]:
    """Master entry point for universal electronic component part number decoding."""
    clean_pn = (part_number or "").strip()
    if not clean_pn:
        return {}

    p_up = clean_pn.upper()
    # Canonicalize parenthetical BOM alternates (e.g. '0805W(S)8J...' -> '0805W8J...', '0805(S/W)...T(5/D)E' -> '0805S...T5E')
    p_up = re.sub(r"\(([A-Z0-9]+)(?:/[A-Z0-9]+)+\)", r"\1", p_up)
    p_up = re.sub(r"(?<=[A-Z])\(([A-Z])\)", "", p_up)
    p_up = re.sub(r"\(([A-Z0-9]+)\)", r"\1", p_up)
    res = decode_passives(p_up)
    if res:
        return res
    res = decode_discrete_semiconductors(p_up)
    if res:
        return res
    res = decode_ics(p_up)
    if res:
        return res
    res = decode_electromechanical(p_up)
    if res:
        return res
    return {}

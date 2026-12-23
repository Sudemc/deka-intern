"""TDD regression tests covering systemic root causes found in the 60-item real-world BOM audit."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch
import httpx
import pytest

from bom_enricher.comparison import load_rulebook
from bom_enricher.component_store import ComponentStore
from bom_enricher.datasheet_analyzer import (
    analyze_part_number,
    build_rich_description,
    decode_manufacturer_pn,
    extract_component_specs,
)
from bom_enricher.mpn_decoder import decode_universal_mpn
from bom_enricher.providers import (
    CloudLLMClient,
    JLCPCBCatalogProvider,
    _normalize_mfr_name,
    expand_mpn_parentheses,
    extract_inline_brand_hint,
    normalize_distributor_parameters,
)


@pytest.fixture(scope="module")
def rulebook():
    return load_rulebook(Path("data/rules.xlsx"))


def _make_offline_cloud() -> MagicMock:
    m = MagicMock()
    m.is_available.return_value = False
    return m


def _make_empty_jlc() -> MagicMock:
    m = MagicMock()
    m.is_configured.return_value = True
    m.lookup_part.return_value = None
    return m


def _make_empty_web() -> MagicMock:
    m = MagicMock()
    m.lookup_part.return_value = None
    return m


def test_parenthetical_mpn_expansion_and_royal_ohm_decoders(tmp_path: Path, rulebook):
    assert "CL10B104KB8NNNC" in expand_mpn_parentheses("CL10B104KB8NNN(C/D)")
    assert "0805W8J0225T5E" in expand_mpn_parentheses("0805W(S)8J0225T5E")
    assert "0805S8F3301T5E" in expand_mpn_parentheses("0805(S/W)8F3301T(5/D)E")

    for pn, exp_res, exp_tol in [
        ("0805W(S)8J0225T5E", "2.2M", "5%"),
        ("0805(S/W)8F3301T(5/D)E", "3.3k", "1%"),
        ("0805(S/W)8J0103T(5/D)E", "10k", "5%"),
    ]:
        res = analyze_part_number(
            pn,
            rulebook=rulebook,
            store=ComponentStore(tmp_path / f"{abs(hash(pn))}.db"),
            jlcpcb_provider=_make_empty_jlc(),
            public_web_resolver=_make_empty_web(),
            cloud_client=_make_offline_cloud(),
        )
        assert res["material_type"] == "RES"
        assert res["specs"].get("resistance_str") == exp_res
        assert res["specs"].get("tolerance") == exp_tol
        assert res["specs"].get("package") == "0805"
        assert res["specs"].get("wattage") == "1/8W"
        assert res["specs"].get("manufacturer") == "Royal Ohm"


def test_jlcpcb_skips_placeholders_and_lack_of_specs_in_level_a(rulebook):
    m54123_items = [
        {
            "componentCode": "C111111",
            "componentModelEn": "M54123LG",
            "componentBrandEn": "JLCPCB Assembly",
            "componentTypeEn": "New Arrivals",
            "componentSpecificationEn": "SOP-8-150mil",
            "describe": "SOP-8-150mil New Arrivals ROHS",
            "stockCount": 0,
            "attributes": [],
        },
        {
            "componentCode": "C222222",
            "componentModelEn": "M54123LG-S08-R",
            "componentBrandEn": "UTC(Unisonic Tech)",
            "componentTypeEn": "Leakage Protection ICs",
            "componentSpecificationEn": "SOIC-8",
            "describe": "-20℃~+80℃ 2ms 400uA~530uA 6.1mV SOIC-8 Leakage Protection ICs ROHS",
            "stockCount": 1200,
            "attributes": [
                {"attribute_name_en": "Operating Temperature", "attribute_value_name": "-20℃~+80℃"},
            ],
        },
    ]
    mmsz_items = [
        {
            "componentCode": "C333333",
            "componentModelEn": "MMSZ4689-HE3 A-08",
            "componentBrandEn": "Vishay Intertech",
            "componentTypeEn": "Lack of specifications",
            "componentSpecificationEn": "SOD-123",
            "describe": "SOD-123 Lack of specifications ROHS",
            "stockCount": 0,
            "attributes": [],
        }
    ]

    def fake_post(url, json=None, **kwargs):
        kw = (json or {}).get("keyword", "")
        resp = MagicMock()
        resp.status_code = 200
        if "M54123" in kw:
            resp.json.return_value = {"code": 200, "data": {"componentPageInfo": {"list": m54123_items}}}
        else:
            resp.json.return_value = {"code": 200, "data": {"componentPageInfo": {"list": mmsz_items}}}
        return resp

    prov = JLCPCBCatalogProvider()
    with patch("httpx.post", side_effect=fake_post):
        res_m54 = prov.lookup_part("M54123LG", rulebook=rulebook)
        res_mmsz = prov.lookup_part("MMSZ4689-HE3_A-08", rulebook=rulebook)

    assert res_m54 is not None
    assert res_m54["material_type"] == "ICS"
    assert res_m54["manufacturer"] == "UTC"
    assert res_m54.get("is_catalog") is True
    assert "M54123LG-S08-R" in res_m54["detected_part_numbers"]
    assert res_mmsz is None


def test_inline_brand_hints_and_diode_optocoupler_fixes(tmp_path: Path, rulebook):
    assert extract_inline_brand_hint("BC817-40 MDD", rulebook) == ("BC817-40", "MDD")
    assert extract_inline_brand_hint("MB10S-HT", rulebook) == ("MB10S", "Hottech")
    assert extract_inline_brand_hint("MOC3063-LT", rulebook) == ("MOC3063", "Liteon")

    # BC817-40 MDD must keep MDD even if JLCPCB returns another brand
    fake_jlc_bc = MagicMock()
    fake_jlc_bc.is_configured.return_value = True
    fake_jlc_bc.lookup_part.return_value = {
        "source": "jlcpcb_api",
        "part_number": "BC817-40",
        "material_type": "TRA",
        "confidence": 0.94,
        "manufacturer": "Yangjie",
        "specs": {"mounting": "SMD", "package": "SOT-23", "tra_type": "NPN", "voltage": "45V", "current": "500mA", "manufacturer": "Yangjie"},
    }
    res_bc = analyze_part_number(
        "BC817-40 MDD",
        rulebook=rulebook,
        store=ComponentStore(tmp_path / "bc.db"),
        jlcpcb_provider=fake_jlc_bc,
        public_web_resolver=_make_empty_web(),
        cloud_client=_make_offline_cloud(),
    )
    assert res_bc["material_type"] == "TRA"
    assert res_bc["specs"]["manufacturer"] == "MDD"
    assert res_bc["suggested_erp_code"].endswith("-DD")

    # MB10S-HT
    res_mb = analyze_part_number(
        "MB10S-HT",
        rulebook=rulebook,
        store=ComponentStore(tmp_path / "mb.db"),
        jlcpcb_provider=_make_empty_jlc(),
        public_web_resolver=_make_empty_web(),
        cloud_client=_make_offline_cloud(),
    )
    assert res_mb["material_type"] == "DIO"
    assert res_mb["specs"]["type_diode"] == "Bridge"
    assert res_mb["specs"]["voltage"] == "1000V"
    assert res_mb["specs"]["manufacturer"] == "Hottech"
    assert res_mb["suggested_erp_code"].endswith("-HO")

    # ES1J-HT -> 600V Standard/Fast Recovery, Hottech (NOT 400V Vishay!)
    res_es = analyze_part_number(
        "ES1J-HT",
        rulebook=rulebook,
        store=ComponentStore(tmp_path / "es.db"),
        jlcpcb_provider=_make_empty_jlc(),
        public_web_resolver=_make_empty_web(),
        cloud_client=_make_offline_cloud(),
    )
    assert res_es["material_type"] == "DIO"
    assert res_es["specs"]["package"] == "SMA"
    assert res_es["specs"]["voltage"] == "600V"
    assert res_es["specs"]["current"] == "1A"
    assert res_es["specs"]["manufacturer"] == "Hottech"
    assert res_es["suggested_erp_code"].endswith("-HO")

    # MOC3063-LT -> TH DIP-6 Liteon (NOT SMD-6 ON Semiconductor!)
    res_moc = analyze_part_number(
        "MOC3063-LT",
        rulebook=rulebook,
        store=ComponentStore(tmp_path / "moc.db"),
        jlcpcb_provider=_make_empty_jlc(),
        public_web_resolver=_make_empty_web(),
        cloud_client=_make_offline_cloud(),
    )
    assert res_moc["material_type"] == "OPT"
    assert res_moc["specs"]["mounting"] == "TH"
    assert res_moc["specs"]["package"] == "DIP-6"
    assert res_moc["specs"]["manufacturer"] == "Liteon"
    assert res_moc["suggested_erp_code"].endswith("-LO")
    assert "Triac & SCR Output Optocouplers" in res_moc["rich_description"]


def test_samsung_x5r_temperature_panasonic_erj_automotive_and_vishay_mmsz(tmp_path: Path, rulebook):
    # CL21A226MAYNNNE -> A = X5R -> -55°C~+85°C (never +125°C)
    d_cl = decode_manufacturer_pn("CL21A226MAYNNNE", rulebook)
    assert d_cl["special_def"] == "X5R"
    assert d_cl["temperature"] == "-55°C~+85°C"

    fake_jlc_cl = MagicMock()
    fake_jlc_cl.is_configured.return_value = True
    fake_jlc_cl.lookup_part.return_value = {
        "source": "jlcpcb_api",
        "part_number": "CL21A226MAYNNNE",
        "material_type": "CAP",
        "confidence": 0.94,
        "manufacturer": "Samsung",
        "specs": {"mounting": "SMD", "package": "0805", "capacitance_str": "22uF", "voltage": "25V", "tolerance": "20%", "special_def": "X5R", "manufacturer": "Samsung"},
    }
    res_cl = analyze_part_number(
        "CL21A226MAYNNNE",
        rulebook=rulebook,
        store=ComponentStore(tmp_path / "cl.db"),
        jlcpcb_provider=fake_jlc_cl,
        public_web_resolver=_make_empty_web(),
        cloud_client=_make_offline_cloud(),
    )
    assert res_cl["specs"]["special_def"] == "X5R"
    assert res_cl["specs"]["temperature"] == "-55°C~+85°C"

    # ERJ-3EKF1332V -> Automotive AEC-Q200
    d_erj = decode_universal_mpn("ERJ-3EKF1332V")
    assert d_erj["special_def"] == "Automotive AEC-Q200"
    assert d_erj["resistance_str"] == "13.3k"
    assert d_erj["manufacturer"] == "Panasonic"

    # MMSZ4689-HE3_A-08 -> 5.1V, 500mW, Automotive AEC-Q101, Vishay (no 250mA)
    res_mmsz = analyze_part_number(
        "MMSZ4689-HE3_A-08",
        rulebook=rulebook,
        store=ComponentStore(tmp_path / "mmsz.db"),
        jlcpcb_provider=_make_empty_jlc(),
        public_web_resolver=_make_empty_web(),
        cloud_client=_make_offline_cloud(),
    )
    assert res_mmsz["material_type"] == "DIO"
    assert res_mmsz["specs"]["voltage"] == "5.1V"
    assert res_mmsz["specs"].get("wattage") == "500mW"
    assert not res_mmsz["specs"].get("current")
    assert res_mmsz["specs"]["manufacturer"] == "Vishay"
    assert "Automotive AEC-Q101" in res_mmsz["rich_description"]
    assert "500mW" in res_mmsz["rich_description"]


def test_chang_faratronics_kls_topmay_royalohm_coremaster_epcos_ttaf_and_dummy(tmp_path: Path, rulebook):
    cases = [
        ("KM1H100MC110B25CV0", "CAP", {"capacitance_str": "10uF", "voltage": "50V", "load_life": "1000h", "pitch": "2.5mm", "size_cap": "R5x11mm", "manufacturer": "Chang"}),
        ("KS1C221ME070B25CV0", "CAP", {"capacitance_str": "220uF", "voltage": "16V", "load_life": "1000h", "pitch": "2.5mm", "size_cap": "R6.3x7mm", "manufacturer": "Chang"}),
        ("LD2G2R2ME110B25CV0", "CAP", {"capacitance_str": "2.2uF", "voltage": "400V", "load_life": "6000h", "pitch": "2.5mm", "size_cap": "R6.3x11mm", "manufacturer": "Chang"}),
        ("LD1V221MF115B50CV0", "CAP", {"capacitance_str": "220uF", "voltage": "35V", "load_life": "8000h", "pitch": "5mm", "size_cap": "R8x11.5mm", "manufacturer": "Chang"}),
        ("C42Q2334K6SA605", "CAP", {"capacitance_str": "330nF", "voltage": "305V", "pitch": "15mm", "manufacturer": "Faratronics"}),
        ("C42Q2104K4SC400", "CAP", {"capacitance_str": "100nF", "voltage": "305V", "pitch": "10mm", "manufacturer": "Faratronics"}),
        ("L-KLS10-HV16-2KV-Y5P-472K-P7.5-S", "CAP", {"capacitance_str": "4.7nF", "voltage": "2kV", "pitch": "7.5mm", "special_def": "Y5P", "manufacturer": "Kls"}),
        ("TMCC02-102M250VP7.5A", "CAP", {"capacitance_str": "1nF", "voltage": "250V", "tolerance": "20%", "pitch": "7.5mm", "manufacturer": "Topmay"}),
        ("KNP03UJ0220A19", "RES", {"mounting": "TH", "package": "Axial", "resistance_str": "22R", "wattage": "3W", "composition": "Wirewound", "manufacturer": "Royal Ohm"}),
        ("RC7.8*5.5R-102K", "IND", {"mounting": "TH", "package": "Radial", "inductance_str": "1mH", "size_inductor": "R7.8x5.5mm", "pitch": "5mm", "manufacturer": "Core Master"}),
        ("B72207S0271K111", "VAR", {"mounting": "TH", "voltage_ac": "275VAC", "varistor_size": "7mm", "manufacturer": "Epcos"}),
        ("2317-03SL", "CON", {"mounting": "TH", "pitch": "2.5mm", "pin_number": "3 pin", "pin_type": "Erkek", "angle": "180°(Dik)", "manufacturer": "Ttaf"}),
        ("2317-02SL", "CON", {"pin_number": "2 pin", "manufacturer": "Ttaf"}),
        ("2317-04SL", "CON", {"pin_number": "4 pin", "manufacturer": "Ttaf"}),
    ]
    for pn, exp_mat, exp_specs in cases:
        res = analyze_part_number(
            pn,
            rulebook=rulebook,
            store=ComponentStore(tmp_path / f"case_{abs(hash(pn))}.db"),
            jlcpcb_provider=_make_empty_jlc(),
            public_web_resolver=_make_empty_web(),
            cloud_client=_make_offline_cloud(),
        )
        assert res["material_type"] == exp_mat, f"{pn}: got {res['material_type']}"
        for k, v in exp_specs.items():
            assert res["specs"].get(k) == v, f"{pn} spec {k}: expected {v!r}, got {res['specs'].get(k)!r}"
        assert res["suggested_erp_code"], f"{pn} missing ERP code"

    # Epcos must NOT be overwritten by TDK from JLCPCB
    fake_jlc_ep = MagicMock()
    fake_jlc_ep.is_configured.return_value = True
    fake_jlc_ep.lookup_part.return_value = {
        "source": "jlcpcb_api",
        "part_number": "B72207S0271K111",
        "material_type": "VAR",
        "confidence": 0.94,
        "manufacturer": "TDK",
        "specs": {"mounting": "TH", "voltage_ac": "275VAC", "varistor_size": "7mm", "manufacturer": "TDK"},
    }
    res_ep = analyze_part_number(
        "B72207S0271K111",
        rulebook=rulebook,
        store=ComponentStore(tmp_path / "epcos.db"),
        jlcpcb_provider=fake_jlc_ep,
        public_web_resolver=_make_empty_web(),
        cloud_client=_make_offline_cloud(),
    )
    assert res_ep["specs"]["manufacturer"] == "Epcos"
    assert res_ep["suggested_erp_code"].endswith("-EP")

    # Dummy materials must short-circuit without hitting APIs/LLM or DB
    for pn, expected_desc in [
        ("REL-NONE/PN(DUMMY)", "REL - None Part Number / Dummy Materials"),
        ("22-PCB-NONE/PN(DUMMY)SİLİNECEK", "PCB - None Part Number / Dummy Materials"),
    ]:
        mock_jlc = _make_empty_jlc()
        mock_cloud = _make_offline_cloud()
        store = ComponentStore(tmp_path / f"dummy_{abs(hash(pn))}.db")
        res_dummy = analyze_part_number(
            pn,
            rulebook=rulebook,
            store=store,
            jlcpcb_provider=mock_jlc,
            public_web_resolver=_make_empty_web(),
            cloud_client=mock_cloud,
        )
        assert res_dummy["rich_description"] == expected_desc
        assert not mock_jlc.lookup_part.called
        assert not mock_cloud.resolve_part_number.called
        assert store.get(pn) is None


def test_mcu_core_frequency_fuse_plugin_normalization_and_cloud_retry(rulebook):
    assert _normalize_mfr_name("Lite-On") == "Liteon"
    assert _normalize_mfr_name("UTC(Unisonic Tech)") == "UTC"
    assert _normalize_mfr_name("MDD(Microdiode Semiconductor)") == "MDD"
    assert _normalize_mfr_name("UNI-ROYAL(Uniohm)") == "Royal Ohm"

    mcu_specs = normalize_distributor_parameters(
        {"Package / Case": "TSSOP-20", "Core Size": "32 Bit", "CPU Maximum Speed": "24MHz", "Voltage - Supply": "1.7V~5.5V"},
        category_text="Microcontrollers (MCU/MPU/SOC)",
        manufacturer_name="PUYA",
        part_number="PY32F002BF15P6TR",
        rulebook=rulebook,
    )
    assert mcu_specs.get("core_bits") == "32-bit"
    assert mcu_specs.get("frequency_str") == "24MHz"
    assert mcu_specs.get("manufacturer") == "Puya"
    rich_mcu = build_rich_description("MCU", {**mcu_specs, "value_pn": "PY32F002B"})
    assert "32-bit" in rich_mcu and "24MHz" in rich_mcu and "Puya" in rich_mcu

    fus_specs = normalize_distributor_parameters(
        {"Package / Case": "Plugin,P=5.08mm", "Current Rating": "2A", "Voltage Rating": "250V"},
        category_text="Fuses",
        manufacturer_name="Conquer",
        part_number="MST2A250V",
        rulebook=rulebook,
    )
    assert fus_specs.get("package") == "Radial"
    assert fus_specs.get("mounting") == "TH"

    # CloudLLMClient retries once on HTTP 429 before failing/moving on
    client = CloudLLMClient(api_key="dummy-key", provider="gemini", model="gemini-flash-lite-latest")
    req = httpx.Request("POST", "https://example.com")
    resp_429 = httpx.Response(429, request=req)
    with patch.object(
        client,
        "_call_gemini",
        side_effect=[
            httpx.HTTPStatusError("429", request=req, response=resp_429),
            '{"material_type":"CON","confidence":0.9,"manufacturer":"Ttaf","specs":{"mounting":"TH"}}',
        ],
    ) as mock_call, patch("time.sleep"):
        out = client.resolve_part_number("2317-03SL")
    assert out is not None
    assert out["material_type"] == "CON"
    assert mock_call.call_count == 2

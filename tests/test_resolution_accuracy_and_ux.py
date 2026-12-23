"""TDD regression tests for MPN accuracy, ERP mapping, description completeness, llm_status, and simplified UI."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock
import pytest
from starlette.testclient import TestClient

from bom_enricher.comparison import load_rulebook
from bom_enricher.component_store import ComponentStore
from bom_enricher.datasheet_analyzer import (
    analyze_part_number,
    build_rich_description,
    extract_component_specs,
    map_specs_to_erp,
)
from bom_enricher.mpn_decoder import decode_universal_mpn
from bom_enricher.providers import normalize_distributor_parameters
from bom_enricher.web import app


@pytest.fixture(scope="module")
def rulebook():
    return load_rulebook(Path("data/rules.xlsx"))


def test_wurth_78438357100_inductor_resolves_size_automotive_and_full_description(tmp_path: Path, rulebook):
    # 1. Tier 2 deterministic decoder knows Wurth WE-MAIA Automotive 4030 (4.1x4.1x3.1mm)
    dec = decode_universal_mpn("78438357100")
    assert dec.get("material_type") == "IND"
    assert dec.get("mounting") == "SMD"
    assert dec.get("inductance_str") == "10uH"
    assert dec.get("size_inductor") == "4.1x4.1x3.1mm"
    assert dec.get("special_def") == "Automotive"
    assert dec.get("manufacturer") == "Wurth"

    # 2. Even when JLCPCB returns inferior 2D '4.1x4.1mm' and 'Consumer grade', 3D size + Automotive MUST survive
    #    AND JLCPCB's current (3.05A), tolerance (20%), DCR (100.8mΩ) MUST appear in rich_description!
    fake_jlc = MagicMock()
    fake_jlc.is_configured.return_value = True
    fake_jlc.lookup_part.return_value = {
        "source": "jlcpcb_api",
        "part_number": "78438357100",
        "material_type": "IND",
        "confidence": 0.94,
        "manufacturer": "Wurth Elektronik",
        "description": "100.8mΩ 10uH 3.05A 5.95A ±20% SMD,4.1x4.1mm Power Inductors ROHS",
        "category": "Power Inductors - Inductors, Coils, Chokes",
        "datasheet_url": "https://www.we-online.com/components/products/datasheet/78438357100.pdf",
        "specs": normalize_distributor_parameters(
            {
                "Package / Case": "SMD,4.1x4.1mm",
                "Inductance": "10uH",
                "Tolerance": "±20%",
                "Current Rating": "3.05A",
                "Current - Saturation(Isat)": "5.95A",
                "DC Resistance(DCR)": "100.8mΩ",
                "Application Grade": "Consumer grade",
            },
            category_text="Power Inductors - Inductors, Coils, Chokes",
            description_text="100.8mΩ 10uH 3.05A 5.95A ±20% SMD,4.1x4.1mm Power Inductors ROHS",
            manufacturer_name="Wurth Elektronik",
            part_number="78438357100",
            rulebook=rulebook,
        ),
    }
    store = ComponentStore(tmp_path / "wurth.db")
    res = analyze_part_number(
        "78438357100",
        rulebook=rulebook,
        store=store,
        jlcpcb_provider=fake_jlc,
        public_web_resolver=MagicMock(lookup_part=MagicMock(return_value=None)),
    )
    assert res["material_type"] == "IND"
    assert res["suggested_erp_code"] == "INDS0A831-WU"
    assert "SMD" in res["suggested_description"]
    assert "10uH" in res["suggested_description"]
    assert "4.1x4.1x3.1mm" in res["suggested_description"]
    assert "Wurth" in res["suggested_description"]
    # Rich description MUST include SMD, 10uH, 4.1x4.1x3.1mm, Automotive, 3.05A, 100.8mΩ, Wurth
    rich = res["rich_description"]
    for expected in ("SMD", "10uH", "4.1x4.1x3.1mm", "Automotive", "3.05A", "Wurth"):
        assert expected in rich, f"Missing '{expected}' in rich_description: {rich}"


def test_bourns_srr1260_471k_decodes_real_size_and_includes_current_in_description(tmp_path: Path, rulebook):
    # 1. Tier 2 MUST decode physical dimensions, NOT series name 'SRR1260'
    dec = decode_universal_mpn("SRR1260-471K")
    assert dec.get("material_type") == "IND"
    assert dec.get("inductance_str") == "470uH"
    assert dec.get("size_inductor") != "SRR1260"
    assert "12" in str(dec.get("size_inductor", ""))
    assert dec.get("tolerance") in ("10%", "%10")

    # 2. Full API resolution must match 12x12mm in rules.xlsx AND include 950mA, 10%, 820mΩ in rich_description
    fake_jlc = MagicMock()
    fake_jlc.is_configured.return_value = True
    fake_jlc.lookup_part.return_value = {
        "source": "jlcpcb_api",
        "part_number": "SRR1260-471K",
        "material_type": "IND",
        "confidence": 0.94,
        "manufacturer": "Bourns",
        "description": "470uH 820mΩ 900mA 950mA ±10% SMD,12.5x12.5mm Power Inductors ROHS",
        "category": "Power Inductors - Inductors, Coils, Chokes",
        "datasheet_url": "https://example.com/srr1260.pdf",
        "specs": normalize_distributor_parameters(
            {
                "Package / Case": "SMD,12.5x12.5mm",
                "Inductance": "470uH",
                "Tolerance": "±10%",
                "Current Rating": "950mA",
                "Current - Saturation(Isat)": "900mA",
                "DC Resistance(DCR)": "820mΩ",
            },
            category_text="Power Inductors - Inductors, Coils, Chokes",
            description_text="470uH 820mΩ 900mA 950mA ±10% SMD,12.5x12.5mm Power Inductors ROHS",
            manufacturer_name="BOURNS",
            part_number="SRR1260-471K",
            rulebook=rulebook,
        ),
    }
    store = ComponentStore(tmp_path / "srr.db")
    res = analyze_part_number(
        "SRR1260-471K",
        rulebook=rulebook,
        store=store,
        jlcpcb_provider=fake_jlc,
        public_web_resolver=MagicMock(lookup_part=MagicMock(return_value=None)),
    )
    size_prop = next(p for p in res["properties"] if "size" in p["attribute_name"].lower())
    assert size_prop["status"] in ("TAM EŞLEŞTİ", "YAKIN EŞLEŞTİ"), f"Size Inductor failed: {size_prop}"
    assert size_prop["erp_code"] == "51"
    rich = res["rich_description"]
    for expected in ("SMD", "470uH", "950mA", "10%", "820mΩ", "Bourns"):
        assert expected in rich, f"Missing '{expected}' in rich_description: {rich}"


def test_inductor_2d_footprint_matches_3d_rulebook_size_inductor(rulebook):
    # Pure 2D footprint '4.1x4.1mm' (without Wurth decoder) MUST match unique 3D rule '4.1x4.1x3.1mm,' ('31')
    mappings, desc, code = map_specs_to_erp(
        rulebook,
        "IND",
        {"mounting": "SMD", "inductance_str": "10uH", "size_inductor": "4.1x4.1mm", "manufacturer": "Wurth"},
    )
    size_prop = next(m for m in mappings if "size" in m.attribute_name.lower())
    assert size_prop.erp_code == "31"
    assert "4.1x4.1x3.1mm" in desc
    assert code == "INDS0A831-WU"


def test_mlcc_ceramic_cap_not_misclassified_as_electrolytic_by_electronics_url(rulebook):
    # datasheet_url containing 'Murata-Electronics' has substring 'elec' — MUST NOT trigger is_electrolytic!
    mappings, desc, code = map_specs_to_erp(
        rulebook,
        "CAP",
        {
            "mounting": "SMD",
            "package": "0603",
            "capacitance_str": "100nF",
            "voltage": "50V",
            "tolerance": "10%",
            "temperature": "-55°C~+125°C",
            "special_def": "X7R",
            "special_def_2": "Automotive",
            "manufacturer": "Murata",
            "datasheet_url": "https://wmsc.lcsc.com/wmsc/upload/file/pdf/v2/lcsc/2304140030_Murata-Electronics-GCM188R71H104KA57D_C85864.pdf",
        },
    )
    assert code == "CAPSS21003C7KA000GB-MT", f"Expected X7R+Automotive codes GB, got {code}"
    assert "X7R" in desc
    assert "Automotive" in desc


def test_distributor_th_packages_override_smd_default_and_clean_specs(rulebook):
    # 1. IRLZ44NPBF TO-220AB MUST be TH + TO-220 (never SMD!)
    fet_specs = normalize_distributor_parameters(
        {
            "Package / Case": "TO-220AB",
            "Drain to Source Voltage": "55V",
            "Current - Continuous Drain(Id)": "47A",
            "RDS(on)": "25mΩ@5V",
            "Pd - Power Dissipation": "110W",
            "Type": "N-Channel",
        },
        category_text="MOSFETs",
        description_text="55V 47A N-Channel TO-220AB MOSFETs ROHS",
        manufacturer_name="Infineon Technologies",
        part_number="IRLZ44NPBF",
        rulebook=rulebook,
    )
    assert fet_specs.get("package") == "TO-220"
    assert fet_specs.get("mounting") == "TH"
    assert fet_specs.get("rds_on") == "25mΩ@5V"
    fet_rich = build_rich_description("FET", fet_specs)
    assert "25mΩ" in fet_rich
    assert "110W" in fet_rich

    # 2. PC817X1NSZ9F DIP-4 MUST be TH (never SMD!)
    opt_specs = normalize_distributor_parameters(
        {
            "Package / Case": "DIP-4",
            "Isolation Voltage(Vrms)": "5kV",
            "Output Current": "50mA",
        },
        category_text="Transistor, Photovoltaic Output Optoisolators",
        description_text="5kV 50mA DIP-4 Optoisolators ROHS",
        manufacturer_name="Sharp Microelectronics",
        part_number="PC817X1NSZ9F",
        rulebook=rulebook,
    )
    assert opt_specs.get("package") == "DIP-4"
    assert opt_specs.get("mounting") == "TH"
    assert opt_specs.get("isolation_voltage") == "5kV"
    opt_rich = build_rich_description("OPT", opt_specs)
    assert "5kV" in opt_rich

    # 3. AMS1117-3.3 temperature '@(Tj)' stripped so rules.xlsx Temperature matches!
    icr_specs = normalize_distributor_parameters(
        {
            "Package / Case": "SOT-223",
            "Output Voltage": "3.3V",
            "Output Current": "1A",
            "Operating Temperature": "-20℃~+125℃@(Tj)",
        },
        category_text="Voltage Regulators - Linear, Low Drop Out (LDO) Regulators",
        description_text="3.3V 1A SOT-223 LDO",
        manufacturer_name="AMS",
        part_number="AMS1117-3.3",
        rulebook=rulebook,
    )
    assert icr_specs.get("temperature") == "-20°C~+125°C"
    m_icr, _, _ = map_specs_to_erp(rulebook, "ICR", icr_specs)
    temp_prop = next(m for m in m_icr if "temperature" in m.attribute_name.lower())
    assert temp_prop.status == "TAM EŞLEŞTİ"

    # 4. LM2596S-5.0 SMPS IC MUST NOT receive bogus connector 'angle'
    ics_specs = normalize_distributor_parameters(
        {
            "Package / Case": "TO-263-5",
            "Output Voltage": "5V",
            "Output Current": "3A",
            "Operating Temperature": "-40℃~+125℃",
        },
        category_text="DC-DC Converters",
        description_text="Straight 5V 3A TO-263-5 Switching Regulator",
        manufacturer_name="Texas Instruments",
        part_number="LM2596S-5.0",
        rulebook=rulebook,
    )
    assert "angle" not in ics_specs

    # 5. EEUFR1E471 Leaded Electrolytic Cap extracts TH, Radial, 6000h, 5mm, R10x12.5mm
    ecap_specs = normalize_distributor_parameters(
        {
            "Package / Case": "Plugin,D10xL12.5mm",
            "Capacitance": "470uF",
            "Voltage Rating": "25V",
            "Tolerance": "±20%",
            "Lifetime": "6000hrs@105℃",
            "Pin Spacing": "5mm",
            "Diameter": "10mm",
            "Height - Seated (Max)": "12.5mm",
            "Operating Temperature": "-40℃~+105℃",
        },
        category_text="Aluminum Electrolytic Capacitors - Leaded",
        description_text="-40℃~+105℃ 10mm 12.5mm 25V 470uF 5mm 6000hrs@105℃ ±20% 插件,D10xL12.5mm Aluminum Electrolytic",
        manufacturer_name="PANASONIC",
        part_number="EEUFR1E471",
        rulebook=rulebook,
    )
    assert ecap_specs.get("mounting") == "TH"
    assert ecap_specs.get("load_life") == "6000h"
    assert ecap_specs.get("pitch") == "5mm"
    assert ecap_specs.get("size_cap") == "R10x12.5mm"
    assert "6000h" in build_rich_description("CAP", ecap_specs)

    # 6. BLM18PG121SN1D SMD Ferrite Bead MUST include impedance in rich_description and MUST NOT say 'Axial,'
    fer_specs = normalize_distributor_parameters(
        {
            "Package / Case": "0603",
            "Impedance @ Frequency": "120Ω@100MHz",
            "Current Rating": "2A",
            "DC Resistance(DCR)": "50mΩ",
        },
        category_text="Ferrite Beads",
        description_text="120Ω@100MHz 2A 50mΩ 0603 Ferrite Beads ROHS",
        manufacturer_name="Murata Electronics",
        part_number="BLM18PG121SN1D",
        rulebook=rulebook,
    )
    assert "120" in str(fer_specs.get("impedance", ""))
    fer_rich = build_rich_description("FER", fer_specs)
    assert "120" in fer_rich
    assert "2A" in fer_rich
    _, fer_erp_desc, _ = map_specs_to_erp(rulebook, "FER", fer_specs)
    assert "Axial" not in fer_erp_desc


def test_unknown_part_564752_001_never_reports_standby_rule_engine_sufficient(tmp_path: Path, rulebook):
    store = ComponentStore(tmp_path / "unk.db")
    fake_jlc = MagicMock()
    fake_jlc.is_configured.return_value = True
    fake_jlc.lookup_part.return_value = None
    fake_web = MagicMock()
    fake_web.lookup_part.return_value = None
    fake_cloud = MagicMock()
    fake_cloud.is_available.return_value = False
    fake_ollama = MagicMock()
    fake_ollama.is_available.return_value = False

    res = analyze_part_number(
        "564752-001",
        rulebook=rulebook,
        store=store,
        jlcpcb_provider=fake_jlc,
        public_web_resolver=fake_web,
        cloud_client=fake_cloud,
        vision_client=fake_ollama,
    )
    assert res["material_type"] == "BİLİNMİYOR"
    assert res["llm_status"] == "offline", f"Unknown part wrongly reported llm_status={res['llm_status']!r}"

    # When LLM IS available but times out -> llm_status MUST be 'timeout' (never 'standby'!)
    fake_ollama_to = MagicMock()
    fake_ollama_to.is_available.return_value = True
    fake_ollama_to.resolve_part_number.return_value = None
    fake_ollama_to.last_status = "timeout"
    res_to = analyze_part_number(
        "564752-001",
        rulebook=rulebook,
        store=store,
        jlcpcb_provider=fake_jlc,
        public_web_resolver=fake_web,
        cloud_client=fake_cloud,
        vision_client=fake_ollama_to,
    )
    assert res_to["llm_status"] == "timeout"


def test_inductor_pdf_variant_row_does_not_leak_cable_length(rulebook):
    # A Bourns inductor catalog table row has bare numbers '470', '10', '820' — MUST NOT become cable_length='470mm'!
    sample_text = "BOURNS SRR1260 Series Shielded Power Inductors\nSRR1260-471K 470 10 0.95 0.90 820\n"
    specs = extract_component_specs("IND", sample_text, "SRR1260-471K", rulebook=rulebook)
    assert "cable_length" not in specs


def test_ui_simplified_no_quick_samples_and_compact_batch_table():
    client = TestClient(app)
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text
    # Quick sample demo buttons must be removed per user request
    assert "Hızlı Örnekler:" not in html
    assert 'data-sample="RC0805FR-0710KL"' not in html
    assert 'data-sample="CL21B104KBCNNNC"' not in html
    assert 'data-sample="90325-0004"' not in html
    assert 'data-sample="STM32F103C8T6"' not in html
    # Compact batch table & master-detail view for multi-code searches must exist
    assert "ds-batch-table" in html
    assert "ds-detail-panel" in html or "batch-detail-row" in html
    # API key saving UI must NOT be exposed in the interface
    assert 'id="btn-open-settings"' not in html
    assert 'id="settings-modal-backdrop"' not in html


def test_vision_client_filters_hallucinated_unknown_and_echoed_mpn():
    from unittest.mock import MagicMock, patch
    from bom_enricher.vision_client import VisionLLMClient

    client = VisionLLMClient()
    norm = client._normalize_parsed_response(
        {
            "material_type": "RES",
            "confidence": 0.9,
            "manufacturer": "Deka",
            "specs": {
                "mounting": "SMD",
                "package": "564752-001",
                "resistance_str": "BİLİNMİYOR",
            },
        },
        clean_pn="564752-001",
    )
    assert norm["manufacturer"] is None
    assert "package" not in norm["specs"]
    assert "resistance_str" not in norm["specs"]

    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.raise_for_status.return_value = None
    fake_resp.json.return_value = {
        "message": {
            "content": '{"material_type":"RES","confidence":0.9,"manufacturer":"Deka","specs":{"mounting":"SMD","package":"564752-001"}}'
        }
    }
    with patch.object(client, "is_available", return_value=True), \
         patch.object(client, "_resolve_text_model", return_value="llama3.2:3b"), \
         patch("httpx.post", return_value=fake_resp):
        resolved = client.resolve_part_number("564752-001")
    assert resolved is None
    assert client.last_status == "unrecognized"


def test_pulse_chilisin_bmra_inductor_decodes_3d_height_and_maps_pulse_erp(tmp_path: Path, rulebook):
    from bom_enricher.datasheet_analyzer import decode_manufacturer_pn
    from bom_enricher.providers import normalize_distributor_parameters

    pn = "BMRA000606306R8MA1"
    decoded = decode_manufacturer_pn(pn, rulebook=rulebook)
    assert decoded["material_type"] == "IND"
    assert decoded["mounting"] == "SMD"
    assert decoded["inductance_str"] == "6.8uH"
    assert decoded["tolerance"] == "20%"
    assert decoded["size_inductor"] == "7.3x6.6x3mm"
    assert decoded["manufacturer"] == "Pulse"
    assert decoded["manufacturer_code"] == "PLS"

    store = ComponentStore(tmp_path / "bmra.db")
    fake_jlc = MagicMock()
    fake_jlc.is_configured.return_value = True
    fake_jlc.lookup_part.return_value = {
        "source": "jlcpcb_api",
        "part_number": pn,
        "material_type": "IND",
        "confidence": 0.94,
        "manufacturer": "Chilisin Elec",
        "description": "4.5A 6.8uH 60mΩ 8A Consumer grade Magnetic Shielded Inductor ±20% SMD,7.3x6.6mm Molding Power Inductors ROHS",
        "category": "Molding Power Inductors - Inductors, Coils, Chokes",
        "datasheet_url": "https://example.com/bmra.pdf",
        "specs": normalize_distributor_parameters(
            {
                "Package / Case": "SMD,7.3x6.6mm",
                "Current - Saturation(Isat)": "8A",
                "Inductance": "6.8uH",
                "Current Rating": "4.5A",
                "Tolerance": "±20%",
                "DC Resistance(DCR)": "60mΩ",
            },
            category_text="Molding Power Inductors",
            description_text="4.5A 6.8uH 60mΩ 8A SMD,7.3x6.6mm",
            manufacturer_name="Chilisin Elec",
            part_number=pn,
            rulebook=rulebook,
        ),
    }

    res = analyze_part_number(
        pn,
        rulebook=rulebook,
        store=store,
        jlcpcb_provider=fake_jlc,
    )
    assert res["material_type"] == "IND"
    assert res["suggested_erp_code"] == "INDS0B952-PLS"
    assert not res["suggested_description"].endswith(",")
    assert "Pulse" in res["suggested_description"]
    rich = res["rich_description"]
    for tok in ("6.8uH", "4.5A", "60mΩ", "7.3x6.6", "H3mm", "Pulse"):
        assert tok in rich, f"Expected '{tok}' in rich_description: {rich}"


def test_tier3_incomplete_erp_or_specs_triggers_cloud_llm_enrichment(tmp_path: Path, rulebook):
    from bom_enricher.providers import normalize_distributor_parameters

    store = ComponentStore(tmp_path / "enrich.db")
    # Tier 3 returns IND with 2D size only (missing height/current/dcr) -> MUST engage Cloud LLM to enrich!
    fake_jlc = MagicMock()
    fake_jlc.is_configured.return_value = True
    fake_jlc.lookup_part.return_value = {
        "source": "jlcpcb_api",
        "part_number": "CUSTOM-IND-7366-6R8",
        "material_type": "IND",
        "confidence": 0.92,
        "manufacturer": "Unknown Vendor",
        "description": "6.8uH Molded Power Inductor 7.3x6.6mm",
        "category": "Power Inductors",
        "datasheet_url": "",
        "specs": normalize_distributor_parameters(
            {"Package / Case": "SMD,7.3x6.6mm", "Inductance": "6.8uH"},
            category_text="Power Inductors",
            description_text="6.8uH Molded Power Inductor",
            manufacturer_name="Unknown Vendor",
            part_number="CUSTOM-IND-7366-6R8",
            rulebook=rulebook,
        ),
    }
    fake_web = MagicMock()
    fake_web.lookup_part.return_value = None

    fake_cloud = MagicMock()
    fake_cloud.provider = "gemini"
    fake_cloud.model = "gemini-flash-lite-latest"
    fake_cloud.is_available.return_value = True
    fake_cloud.resolve_part_number.return_value = {
        "material_type": "IND",
        "confidence": 0.90,
        "manufacturer": "Pulse",
        "specs": {
            "mounting": "SMD",
            "inductance_str": "6.8uH",
            "size_inductor": "7.3x6.6x3.0mm",
            "current": "4.5A",
            "dcr": "60mΩ",
            "isat": "8A",
        },
    }

    res = analyze_part_number(
        "CUSTOM-IND-7366-6R8",
        rulebook=rulebook,
        store=store,
        jlcpcb_provider=fake_jlc,
        public_web_resolver=fake_web,
        cloud_client=fake_cloud,
    )
    assert fake_cloud.resolve_part_number.called
    assert res["llm_status"] == "active"
    assert res["specs"]["current"] == "4.5A"
    assert res["specs"]["dcr"] == "60mΩ"
    assert res["specs"]["size_inductor"] == "7.3x6.6x3.0mm"
    assert "Pulse" in res["suggested_description"]
    assert res["suggested_erp_code"] == "INDS0B952-PLS"


def test_cloud_llm_prompt_and_aliases_support_inductor_dcr_isat_and_height():
    from unittest.mock import patch
    from bom_enricher.providers import CloudLLMClient
    from bom_enricher.vision_client import VisionLLMClient

    vc = VisionLLMClient()
    parsed = vc._normalize_parsed_response(
        {
            "material_type": "IND",
            "confidence": 0.9,
            "manufacturer": "Chilisin Elec",
            "specs": {
                "mounting": "SMD",
                "inductance": "6.8uH",
                "dc_resistance": "60mOhm",
                "saturation_current": "8A",
                "i_rms": "4.5A",
                "size_inductor": "7.3x6.6x3.0mm",
            },
        },
        clean_pn="BMRA000606306R8MA1",
    )
    assert parsed["specs"]["inductance_str"] == "6.8uH"
    assert parsed["specs"]["dcr"] == "60mOhm"
    assert parsed["specs"]["isat"] == "8A"
    assert parsed["specs"]["current"] == "4.5A"

    cc = CloudLLMClient(provider="gemini", api_key="test-key", model="gemini-flash-lite-latest")
    with patch.object(cc, "_execute_prompt", return_value=None) as mock_exec:
        cc.resolve_part_number("BMRA000606306R8MA1")
        prompt_sent = mock_exec.call_args[0][0]
    for field in ("size_inductor", "dcr", "isat", "rds_on", "esr", "load_life"):
        assert field in prompt_sent, f"Missing '{field}' in CloudLLMClient prompt"


def test_jlcpcb_category_word_boundary_led_not_misclassified_as_scr(rulebook):
    from unittest.mock import patch
    from bom_enricher.providers import JLCPCBCatalogProvider
    from bom_enricher.datasheet_analyzer import build_rich_description

    prov = JLCPCBCatalogProvider()
    fake_resp = MagicMock(status_code=200)
    fake_resp.json.return_value = {
        "code": 200,
        "data": {
            "componentPageInfo": {
                "list": [
                    {
                        "componentModelEn": "KT-0603R",
                        "componentBrandEn": "Hubei KENTO Elec",
                        "componentTypeEn": "LED Indication - Discrete",
                        "secondSortName": "Optoelectronics",
                        "componentSpecificationEn": "0603",
                        "describe": "Discrete Diode Red Water Clear 0603 LED Indication - Discrete ROHS",
                        "dataManualUrl": "https://example.com/kt0603r.pdf",
                        "stockCount": 5000,
                        "attributes": [
                            {"attribute_name_en": "Illumination Color", "attribute_value_name": "Red"},
                            {"attribute_name_en": "Wavelength - Dominant", "attribute_value_name": "615nm~630nm"},
                            {"attribute_name_en": "Voltage - Forward(Vf)", "attribute_value_name": "1.8V~2.4V"},
                            {"attribute_name_en": "Test Current", "attribute_value_name": "20mA"},
                            {"attribute_name_en": "Power(Watts)", "attribute_value_name": "40mW"},
                        ],
                    }
                ]
            }
        },
    }
    with patch("httpx.post", return_value=fake_resp):
        res = prov.lookup_part("KT-0603R", rulebook=rulebook)
    assert res is not None
    assert res["material_type"] == "LED", f"Misclassified LED as {res['material_type']}"
    assert res["specs"]["led_color"] == "Red"
    assert res["specs"]["wavelength"] == "615nm~630nm"
    assert res["specs"]["current"] == "20mA"
    rich = build_rich_description("LED", res["specs"])
    for tok in ("LED", "Red", "615nm~630nm", "0603", "20mA"):
        assert tok in rich, f"Missing '{tok}' in LED rich_description: {rich}"

    from bom_enricher.datasheet_analyzer import map_specs_to_erp

    mappings_led, desc_led, code_led = map_specs_to_erp(rulebook, "LED", res["specs"])
    color_prop = next(m for m in mappings_led if "color" in m.attribute_name.lower())
    assert color_prop.matched_erp_value.strip().rstrip(",") == "Red"
    assert color_prop.erp_code == "3"

    # Plural category 'Optoisolators' with 'Transistor, Photovoltaic Output Optoisolators' MUST map to OPT (not TRA)
    from bom_enricher.providers import _classify_distributor_category
    assert _classify_distributor_category("Transistor, Photovoltaic Output Optoisolators", "Optoisolators", "") == "OPT"


def test_inductor_decoders_wurth_lhmi_sunlord_tdk_vishay_and_no_trailing_comma(rulebook):
    from bom_enricher.datasheet_analyzer import decode_manufacturer_pn, map_specs_to_erp

    # 1. Wurth WE-LHMI 74437349068
    w = decode_manufacturer_pn("74437349068", rulebook=rulebook)
    assert w["material_type"] == "IND"
    assert w["inductance_str"] == "6.8uH"
    assert w["size_inductor"] == "7.3x6.6x3.8mm"
    assert w["manufacturer"] == "Wurth"

    # 2. Sunlord SWPA4030S100MT
    s = decode_manufacturer_pn("SWPA4030S100MT", rulebook=rulebook)
    assert s["material_type"] == "IND"
    assert s["inductance_str"] == "10uH"
    assert s["size_inductor"] == "4x4x3mm"
    assert s["manufacturer"] == "Sunlord"

    # 3. TDK SLF12575T-101M1R2-PF (plus trailing comma strip on 'TDK,')
    t = decode_manufacturer_pn("SLF12575T-101M1R2-PF", rulebook=rulebook)
    assert t["material_type"] == "IND"
    assert t["inductance_str"] == "100uH"
    assert t["size_inductor"] == "12.5x12.5x7.5mm"
    assert t["manufacturer"] == "TDK"

    # Non-EIA 4-digit molded size in 'package' (e.g. '4030', '1275') must NOT create bogus Package: SÖZLÜKTE YOK
    mappings, desc, code = map_specs_to_erp(
        rulebook,
        "IND",
        {"mounting": "SMD", "inductance_str": "100uH", "size_inductor": "12.5x12.5x7.5mm", "package": "1275", "manufacturer": "TDK"},
    )
    assert code == "INDS0B351-TK"
    assert not desc.endswith(","), f"Dangling trailing comma in desc: {desc!r}"
    assert not any(m.attribute_name == "Package" and m.status == "SÖZLÜKTE YOK" for m in mappings)

    # 4. Vishay IHLP2525CZER6R8M01
    v = decode_manufacturer_pn("IHLP2525CZER6R8M01", rulebook=rulebook)
    assert v["material_type"] == "IND"
    assert v["inductance_str"] == "6.8uH"
    assert v["size_inductor"] == "6.86x6.47x3mm"
    assert v["manufacturer"] == "Vishay"


def test_relay_coil_fallback_and_non_electrolytic_cap_load_life_guard(rulebook):
    from unittest.mock import patch
    from bom_enricher.datasheet_analyzer import map_specs_to_erp
    from bom_enricher.providers import JLCPCBCatalogProvider

    # 1. Relay REL maps voltage -> Relay Coil Voltage and current -> Relay Contact Current
    mappings_rel, desc_rel, code_rel = map_specs_to_erp(
        rulebook,
        "REL",
        {"mounting": "TH", "voltage": "5V", "current": "3A", "relay_contact_type": "SPDT", "manufacturer": "Omron"},
    )
    coil_prop = next(m for m in mappings_rel if "coil" in m.attribute_name.lower())
    assert coil_prop.status == "TAM EŞLEŞTİ"
    assert coil_prop.erp_code == "0"

    # 2. Tantalum SMD Capacitor with placeholder '--' brand in JLCPCB must preserve AVX & skip Load Life BULUNAMADI
    fake_resp = MagicMock(status_code=200)
    fake_resp.json.return_value = {
        "code": 200,
        "data": {
            "componentPageInfo": {
                "list": [
                    {
                        "componentModelEn": "TAJC106K016RNJ",
                        "componentBrandEn": "--",
                        "componentTypeEn": "Tantalum Capacitors",
                        "secondSortName": "Capacitors",
                        "componentSpecificationEn": "CASE-C-6032-28(mm)",
                        "describe": "10uF 16V ±10% CASE-C Tantalum Capacitors",
                        "dataManualUrl": "",
                        "stockCount": 1000,
                        "attributes": [
                            {"attribute_name_en": "Capacitance", "attribute_value_name": "10uF"},
                            {"attribute_name_en": "Voltage Rating", "attribute_value_name": "16V"},
                            {"attribute_name_en": "Tolerance", "attribute_value_name": "±10%"},
                        ],
                    }
                ]
            }
        },
    }
    prov = JLCPCBCatalogProvider()
    with patch("httpx.post", return_value=fake_resp):
        jlc_tant = prov.lookup_part("TAJC106K016RNJ", rulebook=rulebook)
    assert jlc_tant["manufacturer"] == "AVX"
    mappings_tant, _, _ = map_specs_to_erp(rulebook, "CAP", jlc_tant["specs"])
    assert not any("loadlife" in m.attribute_name.lower().replace(" ", "") and m.status == "BULUNAMADI" for m in mappings_tant)

    # 3. 9000h Electrolytic Load Life matches nearest dictionary entry (8000h/10000h) cleanly
    mappings_elec, _, _ = map_specs_to_erp(
        rulebook,
        "CAP",
        {"mounting": "TH", "capacitance_str": "470uF", "voltage": "25V", "load_life": "9000h", "special_def": "Aluminum Electrolytic", "manufacturer": "Panasonic"},
    )
    ll_prop = next(m for m in mappings_elec if "loadlife" in m.attribute_name.lower().replace(" ", ""))
    assert ll_prop.status in ("TAM EŞLEŞTİ", "YAKIN EŞLEŞTİ")


def test_tier3_complete_mcu_does_not_waste_cloud_llm_for_mpn_dictionary(tmp_path: Path, rulebook):
    from bom_enricher.providers import normalize_distributor_parameters

    store = ComponentStore(tmp_path / "mcu_no_llm.db")
    fake_jlc = MagicMock()
    fake_jlc.is_configured.return_value = True
    fake_jlc.lookup_part.return_value = {
        "source": "jlcpcb_api",
        "part_number": "STM32F103C8T6",
        "material_type": "MCU",
        "confidence": 0.94,
        "manufacturer": "STMicroelectronics",
        "description": "ARM Cortex-M3 72MHz 64KB LQFP-48",
        "category": "Microcontrollers (MCU/MPU/SOC)",
        "datasheet_url": "https://example.com/stm32.pdf",
        "specs": normalize_distributor_parameters(
            {"Package / Case": "LQFP-48(7x7)", "Voltage - Supply": "2V~3.6V"},
            category_text="Microcontrollers",
            description_text="ARM Cortex-M3 72MHz 64KB LQFP-48",
            manufacturer_name="STMicroelectronics",
            part_number="STM32F103C8T6",
            rulebook=rulebook,
        ),
    }
    fake_cloud = MagicMock()
    fake_cloud.is_available.return_value = True

    res = analyze_part_number(
        "STM32F103C8T6",
        rulebook=rulebook,
        store=store,
        jlcpcb_provider=fake_jlc,
        cloud_client=fake_cloud,
    )
    assert res["suggested_erp_code"] == "MCUSL2-ST"
    assert not fake_cloud.resolve_part_number.called


def test_jlcpcb_series_prefix_ckcs5040_returns_catalog_and_variants_without_hallucinating(
    tmp_path: Path, rulebook
):
    from unittest.mock import patch
    from bom_enricher.providers import JLCPCBCatalogProvider

    ckcs_items = [
        {
            "componentCode": "C181412",
            "componentModelEn": "CKCS5040-4.7uH/M",
            "componentBrandEn": "CENKER",
            "componentTypeEn": "Power Inductors",
            "componentSpecificationEn": "SMD,5x5mm",
            "describe": "4.7uH ±20% 2.3A 48mΩ SMD,5x5mm Power Inductors ROHS",
            "dataManualUrl": "https://example.com/ckcs5040.pdf",
            "stockCount": 12000,
            "attributes": [
                {"attribute_name_en": "Inductance", "attribute_value_name": "4.7uH"},
                {"attribute_name_en": "Tolerance", "attribute_value_name": "±20%"},
                {"attribute_name_en": "Current Rating", "attribute_value_name": "2.3A"},
                {"attribute_name_en": "DC Resistance (DCR)", "attribute_value_name": "48mΩ"},
            ],
        },
        {
            "componentCode": "C181415",
            "componentModelEn": "CKCS5040-10uH/M",
            "componentBrandEn": "CENKER",
            "componentTypeEn": "Power Inductors",
            "componentSpecificationEn": "SMD,5x5mm",
            "describe": "10uH ±20% 1.6A 95mΩ SMD,5x5mm Power Inductors ROHS",
            "dataManualUrl": "https://example.com/ckcs5040.pdf",
            "stockCount": 8000,
            "attributes": [
                {"attribute_name_en": "Inductance", "attribute_value_name": "10uH"},
                {"attribute_name_en": "Tolerance", "attribute_value_name": "±20%"},
            ],
        },
    ]

    def make_resp(items):
        resp = MagicMock()
        resp.status_code = 200
        resp.json.return_value = {"code": 200, "data": {"componentPageInfo": {"list": items}}}
        return resp

    prov = JLCPCBCatalogProvider()
    with patch("httpx.post", return_value=make_resp(ckcs_items)):
        series_res = prov.lookup_part("CKCS5040", rulebook=rulebook)
        series_hyphen_res = prov.lookup_part("CKCS5040-4", rulebook=rulebook)

    assert series_res is not None
    assert series_res.get("is_catalog") is True
    assert series_res["material_type"] == "IND"
    assert series_res["manufacturer"] == "Cenker"
    assert "CKCS5040-4.7uH/M" in (series_res.get("detected_part_numbers") or [])
    assert series_res["specs"].get("mounting") == "SMD"

    assert series_hyphen_res is not None
    assert series_hyphen_res.get("is_catalog") is True
    assert series_hyphen_res["material_type"] == "IND"
    assert series_hyphen_res["specs"].get("dimensions") == "5x5x4mm"

    # Exact MPN decoding for CENKER CKCS series
    decoded = decode_universal_mpn("CKCS5040-4.7uH/M")
    assert decoded["material_type"] == "IND"
    assert decoded["manufacturer"] == "Cenker"
    assert decoded["specs"]["inductance_str"] == "4.7uH"
    assert decoded["specs"]["dimensions"] == "5x5x4mm"
    assert decoded["specs"]["height"] == "H4mm"
    assert decoded["specs"]["tolerance"] == "20%"

    # analyze_part_number must NOT call Cloud LLM to hallucinate and must NOT pollute SQLite cache
    store = ComponentStore(tmp_path / "ckcs_series.db")
    fake_jlc = MagicMock()
    fake_jlc.is_configured.return_value = True
    fake_jlc.lookup_part.return_value = series_res
    fake_cloud = MagicMock()
    fake_cloud.is_available.return_value = True

    res = analyze_part_number(
        "CKCS5040",
        rulebook=rulebook,
        store=store,
        jlcpcb_provider=fake_jlc,
        cloud_client=fake_cloud,
    )
    assert res["is_catalog"] is True
    assert res["material_type"] == "IND"
    assert "CKCS5040-4.7uH/M" in (res.get("detected_part_numbers") or [])
    assert not fake_cloud.resolve_part_number.called
    assert store.get("CKCS5040") is None


def test_jlcpcb_sibling_family_kp523202_provides_context_for_cloud_llm(tmp_path: Path, rulebook):
    from unittest.mock import patch
    from bom_enricher.providers import JLCPCBCatalogProvider

    sibling_items = [
        {
            "componentCode": "C999999",
            "componentModelEn": "KP523201A",
            "componentBrandEn": "JLCPCB Assembly",
            "componentTypeEn": "SMT",
            "componentSpecificationEn": "",
            "describe": "Placeholder",
            "stockCount": 0,
            "attributes": [],
        },
        {
            "componentCode": "C5142310",
            "componentModelEn": "KP523208ALGA",
            "componentBrandEn": "Kiwi Instruments",
            "componentTypeEn": "DC-DC Converters",
            "componentSpecificationEn": "TSOT-23-6",
            "describe": "4.5V~17V 3A 600kHz Step-Down Switching Regulator TSOT-23-6 ROHS",
            "dataManualUrl": "https://example.com/kp523208.pdf",
            "stockCount": 25000,
            "attributes": [
                {"attribute_name_en": "Operating Temperature", "attribute_value_name": "-40℃~+125℃"},
                {"attribute_name_en": "Output Current", "attribute_value_name": "3A"},
                {"attribute_name_en": "Input Voltage", "attribute_value_name": "4.5V~17V"},
            ],
        },
        {
            "componentCode": "C5142311",
            "componentModelEn": "KP523201ALGA",
            "componentBrandEn": "Kiwi Instruments",
            "componentTypeEn": "DC-DC Converters",
            "componentSpecificationEn": "TSOT-23-6",
            "describe": "4.5V~17V 1.5A Switching Regulator TSOT-23-6 ROHS",
            "dataManualUrl": "https://example.com/kp523201.pdf",
            "stockCount": 14000,
            "attributes": [
                {"attribute_name_en": "Operating Temperature", "attribute_value_name": "-40℃~+125℃"},
            ],
        },
    ]

    def fake_post(url, json=None, **kwargs):
        kw = (json or {}).get("keyword", "")
        resp = MagicMock()
        resp.status_code = 200
        if kw == "KP5232":
            resp.json.return_value = {"code": 200, "data": {"componentPageInfo": {"list": sibling_items}}}
        else:
            resp.json.return_value = {"code": 200, "data": {"componentPageInfo": {"list": []}}}
        return resp

    prov = JLCPCBCatalogProvider()
    with patch("httpx.post", side_effect=fake_post):
        sib_res = prov.lookup_part("KP523202", rulebook=rulebook)
        numeric_res = prov.lookup_part("564752-001", rulebook=rulebook)

    assert numeric_res is None
    assert sib_res is not None
    assert sib_res.get("is_sibling_family") is True
    assert "Kiwi Instruments" in (sib_res.get("family_context") or "")
    assert "KP523208ALGA" in (sib_res.get("detected_part_numbers") or [])
    assert "KP523201A" not in (sib_res.get("detected_part_numbers") or [])

    store = ComponentStore(tmp_path / "kp_sibling.db")
    fake_jlc = MagicMock()
    fake_jlc.is_configured.return_value = True
    fake_jlc.lookup_part.return_value = sib_res

    fake_cloud = MagicMock()
    fake_cloud.is_available.return_value = True
    fake_cloud.resolve_part_number.return_value = {
        "material_type": "ICR",
        "confidence": 0.90,
        "manufacturer": "Kiwi Instruments",
        "specs": {
            "mounting": "SMD",
            "package": "TSOT-23-6",
            "current": "3A",
            "supply_voltage": "4.5V~17V",
            "temperature": "-40°C~+125°C",
            "type_regulator": "Switching Regulator",
        },
    }

    res = analyze_part_number(
        "KP523202",
        rulebook=rulebook,
        store=store,
        jlcpcb_provider=fake_jlc,
        cloud_client=fake_cloud,
    )
    assert fake_cloud.resolve_part_number.called
    call_kwargs = fake_cloud.resolve_part_number.call_args.kwargs
    assert "Kiwi Instruments" in (call_kwargs.get("context_hint") or "")
    assert res["material_type"] == "ICR"
    assert res["confidence"] <= 0.84
    assert "SS2" in res["suggested_erp_code"]
    assert "KP523208ALGA" in (res.get("detected_part_numbers") or [])
    assert res["is_sibling_family"] is True


def test_sibling_result_cannot_be_reported_as_complete():
    from bom_enricher.datasheet_analyzer import DatasheetAnalysisResult

    result = DatasheetAnalysisResult(
        filename="KP523202.pdf",
        part_number="KP523202",
        material_type="ICR",
        material_type_name="Regulator",
        inferred_mounting="SMD",
        confidence=0.84,
        suggested_description="Regulator",
        suggested_erp_code="ICRSS2A",
        raw_specs={"package": "SOT-23", "type_regulator": "Switching Regulator"},
        is_sibling_family=True,
    ).to_dict()
    assert not result["erp_complete"]
    assert result["is_sibling_family"]
    assert "varyant" in result["erp_status"].lower()


def test_vision_client_normalizes_unicode_celsius_temperature():
    from bom_enricher.providers import CloudLLMClient

    client = CloudLLMClient(api_key="dummy-key")
    normalized = client._parser._normalize_parsed_response(
        {
            "material_type": "ICR",
            "confidence": 0.85,
            "manufacturer": "Kiwi Instruments",
            "specs": {
                "package": "TSOT-23-6",
                "temperature": "-40℃~+125℃ @(Tj)",
            },
        },
        "KP523202",
    )
    assert normalized["specs"]["temperature"] == "-40°C~+125°C"


def test_ui_detected_mpn_chip_triggers_mpn_analysis_when_no_pdf():
    client = TestClient(app)
    resp = client.get("/")
    assert resp.status_code == 200
    html = resp.text
    assert "runMpnOnlyAnalysis(mpn)" in html
    assert "Seri / Aile Ürünü Tespit Edildi" in html


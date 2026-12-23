"""Unit tests for the persistent SQLite ComponentStore (Verified Component Library & Cache)."""

from __future__ import annotations

from pathlib import Path
import pytest

from bom_enricher.component_store import ComponentStore, StoredComponent, normalize_mpn
from bom_enricher.comparison import load_rulebook


@pytest.fixture(scope="module")
def rulebook():
    return load_rulebook(Path("data/rules.xlsx"))


def test_normalize_mpn_handles_whitespace_case_and_wrappers():
    norm, compact = normalize_mpn("  rc0805fr-0710kl  ")
    assert norm == "RC0805FR-0710KL"
    assert compact == "RC0805FR0710KL"

    norm2, compact2 = normalize_mpn("39-28-1023")
    assert norm2 == "39-28-1023"
    assert compact2 == "39281023"


def test_identity_significant_punctuation_is_preserved(tmp_path):
    store = ComponentStore(tmp_path / "parts.db")
    for pn in ("LM358+", "LM358"):
        store.upsert(part_number=pn, material_type="AMP", specs={}, erp_code=pn,
                     suggested_description="", rich_description="", source="digikey_api", confidence=0.94)
    assert store.stats()["total_count"] == 2
    assert store.get("LM358+").erp_code == "LM358+"
    assert not store.delete("LM358/")
    assert store.get("LM358/") is None


def test_component_store_crud_and_compact_lookup(tmp_path: Path):
    db_path = tmp_path / "test_components.db"
    store = ComponentStore(db_path)

    assert store.get("39-28-1023") is None
    assert store.stats()["total_count"] == 0

    saved = store.upsert(
        part_number="39-28-1023",
        material_type="CON",
        specs={
            "mounting": "TH",
            "type_connector": "Wire to Board Kilitli Konnektör",
            "pin_type": "Erkek",
            "pitch": "4.2mm",
            "pin_number": "2 pin",
            "angle": "180°(Dik)",
            "manufacturer": "Molex",
        },
        erp_code="CONTAEA30220007-MO",
        suggested_description="TH Wire to Board Kilitli Konnektör, Erkek, 4.2mm, 2 pin, 180°(Dik), Molex",
        rich_description="TH Wire to Board Kilitli Konnektör, Erkek, 4.2mm, 2 pin, 180°(Dik), Molex",
        confidence=0.98,
        source="mpn_decoder",
        is_verified=False,
    )
    assert isinstance(saved, StoredComponent)
    assert saved.part_number == "39-28-1023"
    assert saved.erp_code == "CONTAEA30220007-MO"
    assert saved.is_verified is False

    # 1. Exact lookup (case-insensitive)
    found_exact = store.get("39-28-1023")
    assert found_exact is not None
    assert found_exact.erp_code == "CONTAEA30220007-MO"
    assert found_exact.specs["pitch"] == "4.2mm"

    # 2. Compact lookup without dashes ("39281023" matches "39-28-1023")
    found_compact = store.get("39281023")
    assert found_compact is not None
    assert found_compact.part_number == "39-28-1023"
    assert found_compact.erp_code == "CONTAEA30220007-MO"

    # 3. Parenthetical wrapper lookup ("CUST-001 (39281023)")
    found_wrapped = store.get("CUST-001 (39281023)")
    assert found_wrapped is not None
    assert found_wrapped.erp_code == "CONTAEA30220007-MO"

    # 4. Stats check
    st = store.stats()
    assert st["total_count"] == 1
    assert st["verified_count"] == 0
    assert st["auto_cached_count"] == 1

    # 5. Delete check
    assert store.delete("39281023") is True
    assert store.get("39-28-1023") is None
    assert store.delete("39281023") is False


def test_component_store_golden_record_guard_prevents_auto_overwrite(tmp_path: Path):
    db_path = tmp_path / "golden_guard.db"
    store = ComponentStore(db_path)

    # First, save a human-verified Golden Record
    store.upsert(
        part_number="SS0520",
        material_type="DIO",
        specs={"mounting": "SMD", "package": "SOD123", "voltage": "20V", "current": "500mA", "manufacturer": "Panjit"},
        erp_code="DIOSZ41S1000-PA",
        suggested_description="SMD SOD123, Schottky, 20V, 500mA, Panjit",
        rich_description="SMD SOD123, Schottky, 20V, 500mA,, SS0520,  Panjit",
        confidence=1.0,
        source="verified_human",
        is_verified=True,
        notes="AR-GE onaylı diyot",
    )

    # Attempt an automatic (unverified) upsert with wrong specs -> MUST NOT overwrite Golden Record
    after_auto = store.upsert(
        part_number="SS0520",
        material_type="CAP",
        specs={"mounting": "TH"},
        erp_code="CAPWRONG-00",
        suggested_description="Wrong auto",
        rich_description="Wrong auto",
        confidence=0.60,
        source="pdf_analysis",
        is_verified=False,
    )
    assert after_auto.material_type == "DIO"
    assert after_auto.erp_code == "DIOSZ41S1000-PA"
    assert after_auto.is_verified is True
    assert after_auto.source == "verified_human"

    # Explicit human verification update SHOULD overwrite
    after_human = store.upsert(
        part_number="SS0520",
        material_type="DIO",
        specs={"mounting": "SMD", "package": "SOD123", "voltage": "20V", "current": "500mA", "manufacturer": "Panjit"},
        erp_code="DIOSZ41S1001-PA",
        suggested_description="Updated by engineer",
        rich_description="Updated by engineer",
        confidence=1.0,
        source="verified_human",
        is_verified=True,
    )
    assert after_human.erp_code == "DIOSZ41S1001-PA"


def test_component_store_verify_and_save_computes_erp_code(tmp_path: Path, rulebook):
    db_path = tmp_path / "verify_erp.db"
    store = ComponentStore(db_path)

    verified_result = store.verify_and_save(
        part_number="CUSTOM-CONN-4P",
        material_type="CON",
        specs={
            "mounting": "TH",
            "type_connector": "Wire to Board Konnektör",
            "pin_type": "Erkek",
            "pitch": "1.27mm",
            "pin_number": "4 pin",
            "angle": "180°(Dik)",
            "manufacturer": "Molex",
        },
        rulebook=rulebook,
        serial_counter="0315",
        notes="Kullanıcı tarafından onaylandı",
    )

    assert verified_result["part_number"] == "CUSTOM-CONN-4P"
    assert verified_result["material_type"] == "CON"
    assert verified_result["erp_code"] == "CONTADAO0420315-MO"
    assert verified_result["is_verified"] is True
    assert verified_result["source"] == "verified_human"
    assert len(verified_result["properties"]) > 0

    stored = store.get("CUSTOM-CONN-4P")
    assert stored is not None
    assert stored.is_verified is True
    assert stored.erp_code == "CONTADAO0420315-MO"


def test_component_store_search_and_filtering(tmp_path: Path):
    db_path = tmp_path / "search_test.db"
    store = ComponentStore(db_path)

    store.upsert(
        part_number="RC0805FR-0710KL",
        material_type="RES",
        specs={"resistance_str": "10k", "package": "0805", "manufacturer": "Yageo"},
        erp_code="RESSM210K0F00-YG",
        suggested_description="SMD 0805 10k 1% Yageo",
        rich_description="SMD 0805 10k 1% Yageo",
        confidence=1.0,
        source="verified_human",
        is_verified=True,
    )
    store.upsert(
        part_number="CL21B104KBCNNNC",
        material_type="CAP",
        specs={"capacitance_str": "100nF", "package": "0805", "manufacturer": "Samsung"},
        erp_code="CAPSS12009B2KA000GA-SS",
        suggested_description="SMD 0805 100nF Samsung",
        rich_description="SMD 0805 100nF Samsung",
        confidence=0.95,
        source="mpn_decoder",
        is_verified=False,
    )

    all_items = store.search()
    assert len(all_items) == 2
    # Verified items come first
    assert all_items[0].part_number == "RC0805FR-0710KL"

    verified_items = store.search(verified_only=True)
    assert len(verified_items) == 1
    assert verified_items[0].part_number == "RC0805FR-0710KL"

    cap_items = store.search(material_type="CAP")
    assert len(cap_items) == 1
    assert cap_items[0].part_number == "CL21B104KBCNNNC"

    query_items = store.search(query="Samsung")
    assert len(query_items) == 1
    assert query_items[0].part_number == "CL21B104KBCNNNC"


def test_mpn_only_hyphens_and_semiconductors(tmp_path):
    """Ensure hyphenated connectors (e.g. 90325-0004) and semiconductors/ICs resolve without PDF."""
    from bom_enricher.datasheet_analyzer import analyze_part_number

    store = ComponentStore(db_path=tmp_path / "test_mpn.db")

    # 1. Molex Picoflex 90325-0004 (must NOT be misclassified as TTAF)
    res_con = analyze_part_number("90325-0004", store=store)
    assert res_con["material_type"] == "CON"
    assert res_con["suggested_erp_code"] == "CONTADAO0420000XX-MO"
    assert "Molex" in res_con["rich_description"]
    assert "1.27mm" in res_con["rich_description"]
    assert "4 pin" in res_con["rich_description"]

    # 2. Semiconductor & IC part numbers resolved via decoder + rulebook reverse-lookup
    res_dio = analyze_part_number("1N4148W", store=store)
    assert res_dio["material_type"] == "DIO"
    assert res_dio["suggested_erp_code"].startswith("DIOS")

    res_tra = analyze_part_number("BC847B", store=store)
    assert res_tra["material_type"] == "TRA"
    assert res_tra["suggested_erp_code"].startswith("TRAS")

    res_mcu = analyze_part_number("STM32F103C8T6", store=store)
    assert res_mcu["material_type"] == "MCU"
    assert res_mcu["suggested_erp_code"] == "MCUSL2-ST"

    res_icr = analyze_part_number("AMS1117-3.3", store=store)
    assert res_icr["material_type"] == "ICR"
    assert res_icr["suggested_erp_code"].startswith("ICRS")

    res_tri = analyze_part_number("BTA08-600TWRG", store=store)
    assert res_tri["material_type"] == "TRI"
    assert res_tri["suggested_erp_code"] == "TRITZA9A6-ST"

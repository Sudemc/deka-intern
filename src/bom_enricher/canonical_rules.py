"""Canonical DEKA ERP rules overrides loader and dictionary-gap reporter.

Centralizes manufacturer disambiguations, blank Excel cell recoveries (e.g. 'NA'),
serial-counter widths, zero-padding rules, and clear 'new dictionary entry needed'
diagnostics outside data/rules.xlsx so future Excel exports preserve all fixes.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

_DEFAULT_OVERRIDES_PATH = Path(__file__).resolve().parents[2] / "data" / "canonical_overrides.json"

_FALLBACK_OVERRIDES: dict[str, Any] = {
    "manufacturer_code_aliases": {},
    "blank_value_recoveries": {"q": {"nanjing mengya": "NA"}},
    "package_prefer_2char_types": ["ICS"],
    "rulebook_package_priority_types": [
        "ICC", "MCU", "ICS", "SCR", "TRI", "OPT", "ICL", "ICM", "ICD", "ICB", "AMP", "FLT",
    ],
    "serial_counter_formats": {
        "ADP": {"width": 3, "default": "011"},
        "CRY": {"width": 3, "default": "0000XX"},
        "LDR": {"width": 3, "default": "0XX"},
        "BAH": {"width": 5, "default": "000XX"},
        "TRF": {"width": 5, "default": "000XX"},
        "ANT": {"width": 6, "default": "0000XX"},
    },
    "zero_pad_attributes": {
        "CON": {"pinnumber": 2},
        "ADP": {"voltageadapterinput": 2, "currentadapteroutput": 2},
        "BUZ": {"buzzerfrequency": 2, "soundlevelbuzzer": 2, "buzzersize": 2},
        "DSP": {"specialdefinitiondisplay": 2},
        "SCR": {"valuethyristors": 2},
    },
    "lookup_value_types": [
        "DIO", "FET", "TRA", "MCU", "ICC", "ICS", "ICL", "ICM", "ICD", "ICB", "OPT", "TRI", "SCR",
    ],
}


@lru_cache(maxsize=1)
def load_canonical_overrides(path: Path | None = None) -> dict[str, Any]:
    target = path or _DEFAULT_OVERRIDES_PATH
    try:
        if target.exists():
            data = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                merged = dict(_FALLBACK_OVERRIDES)
                merged.update(data)
                return merged
    except Exception:
        pass
    return dict(_FALLBACK_OVERRIDES)


def get_canonical_mfr_aliases() -> dict[str, str]:
    return dict(load_canonical_overrides().get("manufacturer_code_aliases") or {})


def recover_blank_rule_value(attr_norm: str, value_description: str) -> str:
    """Recover literal codes dropped as blank/None in rules.xlsx (e.g. 'NA' for Nanjing Mengya)."""
    table = (load_canonical_overrides().get("blank_value_recoveries") or {}).get(attr_norm)
    if not isinstance(table, dict):
        return ""
    desc_cf = (value_description or "").strip().casefold()
    for needle, code in table.items():
        if needle.casefold() in desc_cf:
            return str(code)
    return ""


def get_serial_counter_value(material_type: str, raw_counter: Any) -> str:
    """Format an explicit or default DEKA ERP internal serial counter per material type."""
    fmts = load_canonical_overrides().get("serial_counter_formats") or {}
    spec = fmts.get(material_type) or {}
    if not raw_counter:
        return str(spec.get("default") or "0000XX")
    s_val = str(raw_counter).strip()
    width = spec.get("width")
    if width and s_val.isdigit():
        return f"{int(s_val):0{int(width)}d}"
    return s_val


def apply_zero_pad(material_type: str, attr_norm: str, raw_code_val: str) -> str:
    """Apply canonical fixed-width zero-padding for numeric DEKA ERP slots."""
    zp = (load_canonical_overrides().get("zero_pad_attributes") or {}).get(material_type) or {}
    width = zp.get(attr_norm)
    if not width and material_type == "SCR" and "value" in attr_norm:
        width = zp.get("valuethyristors")
    if width and raw_code_val.isdigit() and len(raw_code_val) < int(width):
        return raw_code_val.zfill(int(width))
    return raw_code_val


def build_dictionary_gap_report(
    material_type: str,
    mappings: list[Any],
    suggested_erp_code: str,
) -> tuple[list[dict[str, str]], str]:
    """Identify missing rules.xlsx dictionary entries and build an explicit ERP template code.

    Preserves `suggested_erp_code` unchanged for backward compatibility while giving
    callers and the web UI an explicit `dictionary_gaps` list and `suggested_erp_template`
    (e.g. `SCRSSM[YENİ_DEĞER]-NX` or `TRFSB00082-[YENİ_Q]`) whenever a real extracted value
    is not yet defined in `rules.xlsx`.
    """
    if not mappings:
        return [], suggested_erp_code

    lookup_types = set(load_canonical_overrides().get("lookup_value_types") or ())
    gaps: list[dict[str, str]] = []
    template_tokens: list[str] = []
    insertions: list[tuple[int, str]] = []

    for m in mappings:
        status = getattr(m, "status", "")
        attr_name = getattr(m, "attribute_name", "")
        attr_norm = attr_name.lower().replace(" ", "").replace("-", "").replace("_", "")
        extracted = str(getattr(m, "extracted_value", "") or "").strip()
        erp_code = str(getattr(m, "erp_code", "") or "").strip()
        prefix = str(getattr(m, "prefix", "") or "")

        if status == "SÖZLÜKTE YOK":
            is_q = attr_norm == "q"
            is_val = "value" in attr_norm
            is_pkg = "package" in attr_norm
            if is_q:
                slot = "-[YENİ_Q]"
                reason = f"Üretici/müşteri '{extracted}' için DEKA ERP sözlüğü (Malzeme_Tipleri / rules.xlsx) Q tablosunda kod tanımlı değil."
            elif is_val and material_type in lookup_types:
                slot = "[YENİ_DEĞER]"
                reason = f"'{extracted}' için DEKA ERP sözlüğü '{attr_name}' tablosunda yeni değer kodu açılmalı."
            elif is_pkg:
                slot = "[YENİ_KILIF]"
                reason = f"Kılıf '{extracted}' DEKA ERP sözlüğü '{attr_name}' tablosunda tanımlı değil."
            else:
                slot = f"[YENİ_{attr_name.upper().replace(' ', '_')}]"
                reason = f"'{extracted}' değeri DEKA ERP sözlüğü '{attr_name}' tablosunda tanımlı değil."
            gaps.append({
                "attribute_name": attr_name,
                "extracted_value": extracted,
                "placeholder": slot.lstrip("-"),
                "reason": reason,
            })
            template_tokens.append(slot)
            offset = getattr(m, "code_offset", None)
            if offset is not None:
                insertions.append((offset, slot))
        elif erp_code and erp_code != "—":
            template_tokens.append(prefix + erp_code)

    if not gaps:
        return [], suggested_erp_code

    if suggested_erp_code and len(insertions) == len(gaps):
        template = suggested_erp_code
        for offset, slot in reversed(insertions):
            template = template[:offset] + slot + template[offset:]
        return gaps, template

    first_tok = template_tokens[0] if template_tokens else ""
    if first_tok.startswith(material_type):
        template_code = "".join(template_tokens).strip()
    else:
        template_code = (material_type + "".join(template_tokens)).strip() if template_tokens else suggested_erp_code

    return gaps, template_code

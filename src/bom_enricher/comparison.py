"""Excel-to-Excel BOM comparison and ERP rule validation."""

from __future__ import annotations

from collections import OrderedDict, defaultdict
from dataclasses import dataclass, field, replace
from pathlib import Path
import re
from threading import Lock
import unicodedata

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .excel_io import (
    _EXACT_DNP_WORDS,
    _auto_layout,
    _select_customer_sheet,
    clean_part_number,
    expand_ref_range,
    find_customer_bom_sheets,
    format_qty_value,
    is_dnp_row,
    parse_numeric_qty,
    read_customer_bom,
    split_references,
    validate_reference_tokens,
)
from .semantic_parser import compare_descriptions, extract_led_colors, normalize_code_key, normalize_mounting


OUTPUT_HEADERS = (
    "Durum",
    "Müşteri Part Number",
    "ERP Part Number",
    "Müşteri Qty",
    "ERP Qty",
    "Müşteri Value",
    "ERP Description",
    "Müşteri TH/SMD",
    "ERP TH/SMD",
    "Kaynak Kart / BOM",
    "Müşteri Referans",
    "ERP Referans",
    "Hata/Uyarı Durumu",
)
_MAX_SHEET_SCAN_ROWS = 30


def _classify_severity(issues: list[str]) -> str:
    """Classify issues into 'HATA' (red), 'UYARI' (yellow), or 'UYGUN' (normal)."""
    if not issues:
        return "UYGUN"
    error_keywords = (
        "Miktar Uyuşmazlığı",
        "Referans sayısı uyumsuz",
        "Sistemde Yok",
        "Montaj Tipi Çelişkisi",
        "Voltaj farklı",
        "Kılıf/Paket farklı",
        "yinelenen Part Number",
        "TH/SMD ile Description",
        "Kart Ön Eki",
        "LED ve Renkler",
        "Renk farklı",
        "Kritik Değer",
    )
    for issue in issues:
        if any(tag in issue for tag in ("Montaj Dışı", "ERP'ye Girilmez", "ERP Sarf Malzemesi", "Ham PCB Kalemi", "Dummy", "Kutu Montajı", "Mekanik Aksesuar")):
            continue
        if any(keyword in issue for keyword in error_keywords):
            return "HATA"
    return "UYARI"


@dataclass(frozen=True)
class PartRecord:
    part_number: str
    description: str
    mounting: str = ""
    reference: str = ""
    material_type: str = ""
    qty: str = ""
    manufacturer: str = ""
    package: str = ""
    duplicate: bool = False
    source_file: str = ""
    source_sheet: str = ""
    source_project: str = ""
    source_breakdown: str = ""
    unmapped_prefix: bool = False
    all_codes: tuple[str, ...] = ()
    code_labels: dict[str, str] = field(default_factory=dict)
    status: str = ""
    source_row: int = 0
    row_errors: tuple[str, ...] = ()



@dataclass(frozen=True)
class ComparisonResult:
    rows: list[dict[str, str]]
    total_part_count: int


@dataclass(frozen=True)
class RuleEntry:
    """One complete rule row, including type, ordering, language and code affixes."""

    material_type: str
    attribute_code: str
    attribute_name: str
    value: str
    value_description: str
    language: str
    sort_order: str
    prefix: str
    suffix: str


@dataclass(frozen=True)
class RuleBook:
    """The source dictionary indexed by material type and attribute name."""

    entries: tuple[RuleEntry, ...] = ()
    by_type_attribute: dict[str, dict[str, tuple[RuleEntry, ...]]] = field(default_factory=dict)
    by_attribute: dict[str, tuple[RuleEntry, ...]] = field(default_factory=dict)
    manufacturers: tuple[tuple[str, str, str], ...] = ()

    @property
    def material_types(self) -> set[str]:
        return set(self.by_type_attribute)



def _is_product_code_token(token: str) -> bool:
    """Return True if *token* looks like a standalone product code (not a short word like MDD)."""
    stripped = re.sub(r"[^A-Za-z0-9]", "", token)
    return len(stripped) >= 4 and any(c.isdigit() for c in stripped)


def expand_parentheses_variants(code: str) -> list[str]:
    """Expand slash packaging variants inside parentheses.

    For example:
    - 'CL10B104KB8NNN(C/D)' -> ['CL10B104KB8NNN(C/D)', 'CL10B104KB8NNNC', 'CL10B104KB8NNND']
    - '0805(S/W)8F1002T(5/D)E' -> ['0805(S/W)8F1002T(5/D)E', '0805S8F1002T5E', ...]
    """
    match = re.search(r"\(([A-Za-z0-9]+(?:/[A-Za-z0-9]+)+)\)", code)
    if not match:
        return [code]
    options = match.group(1).split("/")
    prefix = code[: match.start()]
    suffix = code[match.end() :]
    results: list[str] = []
    for opt in options:
        variant = f"{prefix}{opt}{suffix}"
        results.extend(expand_parentheses_variants(variant))
    return list(dict.fromkeys([code] + results))


def _tokenize_multi_code(s: str) -> list[str]:
    """Split multi-code cell while preserving parentheses and packaging commas."""
    chars: list[str] = []
    paren_depth = 0
    bracket_depth = 0
    i = 0
    n = len(s)
    while i < n:
        c = s[i]
        if c in "([":
            if c == "(":
                paren_depth += 1
            elif c == "[":
                bracket_depth += 1
            chars.append(c)
            i += 1
        elif c in ")]":
            if c == ")" and paren_depth > 0:
                paren_depth -= 1
            elif c == "]" and bracket_depth > 0:
                bracket_depth -= 1
            chars.append(c)
            i += 1
        elif paren_depth > 0 or bracket_depth > 0:
            chars.append(c)
            i += 1
        else:
            if c in ";|\n\r":
                chars.append(" ")
                i += 1
            elif c == ",":
                # Check for packaging suffix like ',115' or ',118'
                m = re.match(r"^,\d{2,4}(?=[,\s;|\/]|$)", s[i:])
                if m:
                    chars.append(c)
                    i += 1
                else:
                    chars.append(" ")
                    i += 1
            elif c == "/" and i > 0 and s[i - 1].isspace() and (i + 1 < n and s[i + 1].isspace()):
                chars.append(" ")
                i += 1
            else:
                chars.append(c)
                i += 1
    return "".join(chars).split()


def _split_multi_code(raw: str) -> list[str]:
    """Split an ERP Part Number cell that contains space/comma/slash separated alternative codes.

    Returns a list of individual code strings including packaging variants.
    If the cell holds only a single code (e.g. 'BAV99 MDD', 'TE 2324 DPN'),
    it returns the full code (plus any parentheses variants).
    """
    if raw is None:
        return []
    s_raw = str(raw).strip()
    if not s_raw:
        return []

    cleaned_raw = re.sub(r"(?i)\s+BIN(?:\s*TABLE\d*|\s*:\s*[A-Za-z0-9_\-]+|\s+[A-Za-z0-9_\-]+)?.*$", "", s_raw)
    cleaned_raw = re.sub(r"\s+-\s+(?:Right-Angle|Vertical|Horizontal|Dik|Yatık|SMD|TH).*$", "", cleaned_raw, flags=re.IGNORECASE).strip()
    if not cleaned_raw:
        return []

    tokens = _tokenize_multi_code(cleaned_raw)
    results: list[str] = []

    # 1. Process each token in natural left-to-right order
    for t in tokens:
        m = re.match(r"^([A-Za-z0-9._/+()\-*#]+)\((.+)\)$", t)
        if m:
            outer = m.group(1).strip()
            inner = m.group(2).strip()
            results.extend(expand_parentheses_variants(t))
            if _is_product_code_token(outer):
                results.extend(expand_parentheses_variants(outer))
            if _is_product_code_token(inner):
                results.extend(expand_parentheses_variants(inner))
        else:
            t_clean = t.strip("()[]")
            target = t_clean if _is_product_code_token(t_clean) else (t if _is_product_code_token(t) else "")
            if target:
                results.extend(expand_parentheses_variants(target))
                # Packaging suffix like ',115' or ',118'
                if re.search(r",\d{2,4}$", target):
                    base_pkg = re.sub(r",\d{2,4}$", "", target)
                    if _is_product_code_token(base_pkg):
                        results.extend(expand_parentheses_variants(base_pkg))
                # Linear Tech / ADI packaging suffix '#TRPBF'
                if re.search(r"#[A-Za-z0-9_\-]+$", target):
                    base_hash = re.sub(r"#[A-Za-z0-9_\-]+$", "", target)
                    if _is_product_code_token(base_hash):
                        results.extend(expand_parentheses_variants(base_hash))

    # 2. Extract parenthetical or bracketed codes (e.g. 'DELTA-V (IXTT140P10T)' or '[4E22000001]')
    for m in re.finditer(r"[\(\[]([^()\[\]]+)[\)\]]", cleaned_raw):
        inner = m.group(1).strip()
        if _is_product_code_token(inner):
            results.extend(expand_parentheses_variants(inner))
            if re.search(r",\d{2,4}$", inner):
                base_inner = re.sub(r",\d{2,4}$", "", inner)
                if _is_product_code_token(base_inner):
                    results.extend(expand_parentheses_variants(base_inner))
            if re.search(r"#[A-Za-z0-9_\-]+$", inner):
                base_inner = re.sub(r"#[A-Za-z0-9_\-]+$", "", inner)
                if _is_product_code_token(base_inner):
                    results.extend(expand_parentheses_variants(base_inner))

    if results:
        if cleaned_raw not in results:
            results.append(cleaned_raw)
        return list(dict.fromkeys(results))

    return expand_parentheses_variants(cleaned_raw)


split_multi_code = _split_multi_code


def _normalize_ref_token(token: str) -> str:
    """Normalize delimiter in designator token like TR1.C1 or TR1-C1 to TR1_C1."""
    tok = token.strip().upper()
    if len(expand_ref_range(tok)) > 1:
        return tok
    parts = re.split(r"[_\.\-]", tok, maxsplit=1)
    if len(parts) == 2 and 2 <= len(parts[0]) <= 10 and re.match(r"^[A-Z]+\d+", parts[1]):
        return f"{parts[0]}_{parts[1]}"
    return tok


def _normalize_ref_string(s: str) -> str:
    if not s:
        return ""
    cleaned = re.sub(r"\b([A-Za-z0-9]+_)\s+([A-Za-z0-9]+)\b", r"\1\2", s)
    tokens = split_references(cleaned)
    return ", ".join(_normalize_ref_token(t) for t in tokens if t.strip())


def _split_refs(s: str) -> set[str]:
    """Split reference designators into normalized uppercase tokens, expanding ranges."""
    if not s:
        return set()
    cleaned = re.sub(r"\b([A-Za-z0-9]+_)\s+([A-Za-z0-9]+)\b", r"\1\2", s)
    return {_normalize_ref_token(t) for t in split_references(cleaned) if t.strip()}


def _ref_base_component(ref: str) -> tuple[str, str, str]:
    """Return (board_prefix, base_ref, comp_type) from a designator token."""
    norm = _normalize_ref_token(ref)
    if "_" in norm:
        rparts = norm.rsplit("_", 1)
        if re.match(r"^[A-Z]+\d+[A-Z]?$", rparts[1]):
            prefix, base = rparts[0], rparts[1]
        else:
            prefix, base = norm.split("_", 1)
    else:
        prefix, base = "", norm
    base = base.strip().upper()
    match = re.match(r"^([A-Z]+)\d+", base)
    comp_type = match.group(1) if match else (base[:1] if base else "")
    return prefix.strip().upper(), base, comp_type


_PAIRABLE_COMP_TYPES = {
    "C", "R", "L", "D", "Q", "U", "J", "S", "F",
    "LED", "LD", "SW", "FB", "IC", "CN", "CON", "P",
    "X", "Y", "T", "TR", "K", "RL", "B", "BT", "VR",
    "RV", "ZD", "DZ", "TP", "JP", "TH", "MOV", "LS", "BZ",
}


def _find_ref_near_misses(c_refs: set[str], e_refs: set[str]) -> list[tuple[str, str, str]]:
    """Identify pairs of customer and ERP reference tokens that differ only by index or prefix."""
    near_misses: list[tuple[str, str, str]] = []
    e_pool = set(e_refs)
    is_single_ref = len(c_refs) == 1
    for c in sorted(c_refs):
        cp, cb, ct = _ref_base_component(c)
        m_c = re.match(r"^([A-Za-z]+)(\d+.*)$", cb)
        best_match = None
        best_score = 0
        for e in sorted(e_pool):
            ep, eb, et = _ref_base_component(e)
            m_e = re.match(r"^([A-Za-z]+)(\d+.*)$", eb)
            if is_single_ref:
                if cp != ep:
                    continue
                m_c_num = re.match(r"^([A-Za-z]+)(\d+)", cb)
                m_e_num = re.match(r"^([A-Za-z]+)(\d+)", eb)
                if not (m_c_num and m_e_num and m_c_num.group(1) == m_e_num.group(1)):
                    continue
                try:
                    idx_diff = abs(int(m_c_num.group(2)) - int(m_e_num.group(2)))
                    if idx_diff > 2:
                        continue
                except ValueError:
                    continue

            # Case 1: Same board prefix and same component type (e.g. T2R_LED1 vs T2R_LED2)
            if cp == ep and ct == et and ct:
                if cp:
                    score = 100
                    if m_c and m_e and m_c.group(1) == m_e.group(1):
                        score += 50
                    if score > best_score:
                        best_score = score
                        best_match = (e, "kart ön eki ve malzeme tipi aynı, dizgi indeksi farklı")
                else:
                    if m_c and m_e and m_c.group(1) == m_e.group(1):
                        score = 50
                        if score > best_score:
                            best_score = score
                            best_match = (e, "malzeme tipi aynı, dizgi indeksi farklı")
            # Case 2: Same base ref, different prefix (e.g. T2L_LED1 vs T2R_LED1)
            elif not is_single_ref and cb == eb and cb and cp != ep:
                score = 40
                if score > best_score:
                    best_score = score
                    best_match = (e, "dizgi no aynı, kart ön eki farklı")

        if best_match and best_score >= 40:
            matched_e, reason = best_match
            e_pool.remove(matched_e)
            near_misses.append((c, matched_e, reason))
    return near_misses


def _should_pair_refs(crefs: set[str], erefs: set[str]) -> bool:
    """Determine whether two sets of reference designators should be paired."""
    if not crefs or not erefs:
        return False
    if crefs == erefs:
        return True
    overlap = crefs & erefs
    if overlap:
        c_types = {_ref_base_component(r)[2] for r in crefs if r}
        e_types = {_ref_base_component(r)[2] for r in erefs if r}
        if len(c_types) == 1 and c_types == e_types and list(c_types)[0] in _PAIRABLE_COMP_TYPES:
            if crefs.issubset(erefs) or erefs.issubset(crefs):
                return True
            if len(overlap) / min(len(crefs), len(erefs)) >= 0.5:
                return True

    # Check prefix-stripped base references
    c_bases = {_ref_base_component(r)[1] for r in crefs if r}
    e_bases = {_ref_base_component(r)[1] for r in erefs if r}
    if c_bases and e_bases and c_bases == e_bases:
        c_types = {_ref_base_component(r)[2] for r in crefs if r}
        e_types = {_ref_base_component(r)[2] for r in erefs if r}
        if len(c_types) == 1 and c_types == e_types and list(c_types)[0] in _PAIRABLE_COMP_TYPES:
            return True

    return False


_GENERIC_SHEET_NAMES = {
    "bom", "ebom", "sheet", "sheet1", "sheet2", "sheet3",
    "sayfa", "sayfa1", "sayfa2", "sayfa3", "data", "table",
    "malzemelistesi", "componentlist", "partslist", "partlist",
}

_LR_SUFFIX_PAIRS: tuple[tuple[str, str], ...] = (
    ("_LH", "_RH"), ("-LH", "-RH"), ("LH", "RH"),
    ("_LEFT", "_RIGHT"), ("-LEFT", "-RIGHT"), ("LEFT", "RIGHT"),
    ("_SOL", "_SAG"), ("_SOL", "_SAĞ"), ("-SOL", "-SAG"), ("-SOL", "-SAĞ"),
    ("_L", "_R"), ("-L", "-R"), ("L", "R"),
)

_LR_PREFIX_PAIRS: tuple[tuple[str, str], ...] = (
    ("LH_", "RH_"), ("LH-", "RH-"),
    ("LEFT_", "RIGHT_"), ("LEFT-", "RIGHT-"),
    ("SOL_", "SAG_"), ("SOL_", "SAĞ_"),
    ("L_", "R_"), ("L-", "R-"),
)

_SUFFIX_LR_REF_RE = re.compile(
    r"^([A-Z]+\d+[A-Z]?)([_\-])(LH|RH|LEFT|RIGHT|SOL|SAG|SAĞ|L|R)$",
    re.IGNORECASE,
)

_SUFFIX_SIDE_CANON: dict[str, tuple[str, str]] = {
    "L": ("L", "R"), "R": ("L", "R"),
    "LH": ("LH", "RH"), "RH": ("LH", "RH"),
    "LEFT": ("LEFT", "RIGHT"), "RIGHT": ("LEFT", "RIGHT"),
    "SOL": ("SOL", "SAG"), "SAG": ("SOL", "SAG"), "SAĞ": ("SOL", "SAĞ"),
}

_AUTOMOTIVE_WORD_SPLIT_RE = re.compile(
    r"(?i)(FOG|STOP|TAIL|TURN|REV|MAIN|LAMP|UPPER|LOWER|REAR|FRONT|LEFT|RIGHT|DRL|BRAKE|SIDE|POS)"
)


def _lr_pair_base(p_left: str, p_right: str) -> str | None:
    """Return shared board stem if *p_left* and *p_right* form a structural L/R prefix pair."""
    pl = p_left.upper()
    pr = p_right.upper()
    if pl == pr:
        return None
    if (pl, pr) in {("L", "R"), ("LH", "RH"), ("LEFT", "RIGHT"), ("SOL", "SAG"), ("SOL", "SAĞ")}:
        return ""
    for l_suf, r_suf in _LR_SUFFIX_PAIRS:
        if pl.endswith(l_suf) and pr.endswith(r_suf):
            stem_l = pl[: -len(l_suf)]
            stem_r = pr[: -len(r_suf)]
            if stem_l and stem_l == stem_r:
                return stem_l.rstrip("_-")
    for l_pre, r_pre in _LR_PREFIX_PAIRS:
        if pl.startswith(l_pre) and pr.startswith(r_pre):
            stem_l = pl[len(l_pre) :]
            stem_r = pr[len(r_pre) :]
            if stem_l and stem_l == stem_r:
                return stem_l.lstrip("_-")
    return None


def _extract_erp_prefixes(erp_records: list[PartRecord]) -> tuple[set[str], dict[str, set[str]]]:
    """Extract board prefixes (e.g. TR1, ST1L, L/R) and their base references from ERP."""
    refs_by_prefix: dict[str, set[str]] = defaultdict(set)
    pfx_record_count: dict[str, int] = defaultdict(int)
    single_lr_refs: dict[str, set[str]] = defaultdict(set)
    row_pfx_bases: list[dict[str, set[str]]] = []

    for rec in erp_records:
        seen_in_rec: set[str] = set()
        cur_row: dict[str, set[str]] = defaultdict(set)
        for ref in _split_refs(rec.reference):
            if "_" in ref:
                rparts = ref.rsplit("_", 1)
                if re.match(r"^[A-Z]+\d+", rparts[1].strip().upper()):
                    prefix = rparts[0].strip().upper()
                    base = rparts[1].strip().upper()
                else:
                    parts = ref.split("_", 1)
                    prefix = parts[0].strip().upper()
                    base = parts[1].strip().upper()
                if not re.match(r"^[A-Z]+\d+", base):
                    continue
                # A PCB board/sub-panel prefix is normally >= 2 chars (single letters like J, C, R, D
                # are schematic component class identifiers, e.g. J_LCD1, D_LED1), except bare L/R pairs.
                if 2 <= len(prefix) <= 10:
                    refs_by_prefix[prefix].add(base)
                    seen_in_rec.add(prefix)
                    cur_row[prefix].add(base)
                elif prefix in {"L", "R"}:
                    single_lr_refs[prefix].add(base)
                    cur_row[prefix].add(base)
        for pfx in seen_in_rec:
            pfx_record_count[pfx] += 1
        if cur_row:
            row_pfx_bases.append(cur_row)

    # Genuine board prefixes appear across multiple designators or records (at least 2)
    valid_prefixes = {
        pfx
        for pfx, bases in refs_by_prefix.items()
        if len(bases) >= 2 or pfx_record_count[pfx] >= 2
    }

    # Include 1-component symmetric L/R prefix pairs that mirror each other in the same ERP row
    all_multi = sorted(refs_by_prefix)
    for pl in all_multi:
        for pr in all_multi:
            if pl == pr or (pl in valid_prefixes and pr in valid_prefixes):
                continue
            if _lr_pair_base(pl, pr) is None:
                continue
            if any(
                pl in row_map and pr in row_map and (row_map[pl] & row_map[pr])
                for row_map in row_pfx_bases
            ):
                valid_prefixes.add(pl)
                valid_prefixes.add(pr)

    # Include bare single-letter L/R prefixes only when both L and R exist as a verified mirror pair
    if "L" in single_lr_refs and "R" in single_lr_refs:
        l_bases, r_bases = single_lr_refs["L"], single_lr_refs["R"]
        shared = l_bases & r_bases
        if shared and len(shared) / max(len(l_bases), len(r_bases)) >= 0.5:
            refs_by_prefix["L"] = l_bases
            refs_by_prefix["R"] = r_bases
            valid_prefixes.add("L")
            valid_prefixes.add("R")

    return valid_prefixes, {pfx: refs_by_prefix[pfx] for pfx in valid_prefixes}


def _detect_erp_lr_pairs(
    erp_records: list[PartRecord],
    erp_prefixes: set[str],
    erp_refs_by_prefix: dict[str, set[str]],
) -> dict[str, tuple[str, str]]:
    """Discover symmetric Left/Right prefix pairs verified against actual ERP ref/row mirroring."""
    if len(erp_prefixes) < 2:
        return {}

    # Pre-collect per-row prefix counts and component types for same-row mirror verification
    row_pfx_info: list[dict[str, tuple[int, set[str]]]] = []
    for rec in erp_records:
        counts: dict[str, int] = defaultdict(int)
        types: dict[str, set[str]] = defaultdict(set)
        for ref in _split_refs(rec.reference):
            pfx, _, ctype = _ref_base_component(ref)
            if pfx in erp_prefixes:
                counts[pfx] += 1
                if ctype:
                    types[pfx].add(ctype)
        if counts:
            row_pfx_info.append({p: (counts[p], types[p]) for p in counts})

    lr_pairs: dict[str, tuple[str, str]] = {}
    used: set[str] = set()
    sorted_pfxs = sorted(erp_prefixes)
    for pl in sorted_pfxs:
        if pl in used:
            continue
        for pr in sorted_pfxs:
            if pr in used or pr == pl:
                continue
            base = _lr_pair_base(pl, pr)
            if base is None:
                continue
            bases_l = erp_refs_by_prefix.get(pl, set())
            bases_r = erp_refs_by_prefix.get(pr, set())
            if not bases_l or not bases_r:
                continue

            # Verification 1: Base designator mirroring (e.g. ST1L_B1 <-> ST1R_B1)
            ref_sym = len(bases_l & bases_r) / max(len(bases_l), len(bases_r))
            verified = ref_sym >= 0.5

            # Verification 2: Same-row co-occurrence with balanced counts (handles ERP typos like ST3L_C1 / ST3R_C2)
            if not verified and row_pfx_info:
                total_rows = 0
                balanced_both = 0
                for info in row_pfx_info:
                    has_l, has_r = pl in info, pr in info
                    if not (has_l or has_r):
                        continue
                    total_rows += 1
                    if has_l and has_r:
                        cnt_l, t_l = info[pl]
                        cnt_r, t_r = info[pr]
                        if (not t_l or not t_r or (t_l & t_r)) and abs(cnt_l - cnt_r) <= max(1, int(0.25 * max(cnt_l, cnt_r))):
                            balanced_both += 1
                size_ratio = min(len(bases_l), len(bases_r)) / max(len(bases_l), len(bases_r))
                if total_rows > 0 and (balanced_both / total_rows) >= 0.8 and size_ratio >= 0.75:
                    verified = True

            if verified and base not in lr_pairs:
                lr_pairs[base] = (pl, pr)
                used.add(pl)
                used.add(pr)
                break
    return lr_pairs


def _detect_erp_suffix_lr_pattern(
    erp_records: list[PartRecord],
) -> tuple[str, str, str, set[str]] | None:
    """Detect suffix L/R designators in ERP (e.g. R1_L/R1_R, C1-L/C1-R, R1_LH/R1_RH)."""
    total_refs = 0
    pattern_sides: dict[tuple[str, str, str], dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for rec in erp_records:
        for ref in _split_refs(rec.reference):
            total_refs += 1
            m = _SUFFIX_LR_REF_RE.match(ref)
            if not m:
                continue
            base, delim, side_raw = m.group(1).upper(), m.group(2), m.group(3).upper()
            pair = _SUFFIX_SIDE_CANON.get(side_raw)
            if not pair:
                continue
            pattern_sides[(delim, pair[0], pair[1])][base].add(side_raw)

    if total_refs == 0 or not pattern_sides:
        return None

    best_key = None
    best_paired = 0
    for key, by_base in pattern_sides.items():
        _, l_tag, r_tag = key
        paired = sum(1 for sides in by_base.values() if l_tag in sides and r_tag in sides)
        if paired > best_paired:
            best_paired = paired
            best_key = key

    if best_key and best_paired > 0 and (best_paired * 2) / total_refs >= 0.5:
        delim, l_tag, r_tag = best_key
        return delim, l_tag, r_tag, set(pattern_sides[best_key].keys())
    return None


def _extract_erp_code_refs(
    erp_records: list[PartRecord],
    erp_prefixes: set[str],
) -> dict[str, set[tuple[str, str]]]:
    """Build per-prefix sets of (normalized_part_number, base_ref) pairs from ERP records."""
    code_refs: dict[str, set[tuple[str, str]]] = defaultdict(set)
    for rec in erp_records:
        raw_codes = list(rec.all_codes)
        if rec.part_number:
            raw_codes.append(rec.part_number)
            raw_codes.extend(_split_multi_code(rec.part_number))
        norm_codes = {_normalize_code(c) for c in raw_codes if c and _normalize_code(c)}
        if not norm_codes:
            continue
        for ref in _split_refs(rec.reference):
            pfx, base, _ = _ref_base_component(ref)
            if pfx in erp_prefixes and base:
                for nc in norm_codes:
                    code_refs[pfx].add((nc, base))
    return code_refs


def _detect_explicit_side(
    texts: list[str],
    lr_pairs: dict[str, tuple[str, str]],
) -> str | None:
    """Return 'L' or 'R' only when sheet/project/file names explicitly declare a single side."""
    left_prefixes = {pl.upper() for pl, _ in lr_pairs.values()}
    right_prefixes = {pr.upper() for _, pr in lr_pairs.values()}
    has_left = False
    has_right = False
    for text in texts:
        if not text:
            continue
        for tok in re.split(r"[\s_\-\./&]+", text.strip()):
            u = tok.upper()
            if not u:
                continue
            if u in {"LEFT", "LH", "SOL", "L"} or u in left_prefixes:
                has_left = True
            elif u in {"RIGHT", "RH", "SAG", "SAĞ", "R"} or u in right_prefixes:
                has_right = True
    if has_left and not has_right:
        return "L"
    if has_right and not has_left:
        return "R"
    return None


def _match_text_to_board_keys(
    text: str,
    unit_keys: set[str],
    erp_prefixes: set[str],
) -> list[str]:
    """Match a sheet name, project title, or filename stem to candidate ERP board keys."""
    if not text or not text.strip():
        return []
    all_keys = {k for k in (unit_keys | erp_prefixes) if k}
    if not all_keys:
        return []

    norm_text = re.sub(r"[^A-Za-z0-9]", "", text.upper())
    # 1. Exact full match (prefer explicit single-side prefix over base stem if exact)
    for k in sorted(erp_prefixes, key=len, reverse=True):
        if norm_text == re.sub(r"[^A-Za-z0-9]", "", k.upper()):
            return [k]
    for k in sorted(unit_keys, key=len, reverse=True):
        if k and norm_text == re.sub(r"[^A-Za-z0-9]", "", k.upper()):
            return [k]

    cleaned = re.sub(
        r"(?i)\b(?:PCB|ASSY|BOARD|DEVRE|KART|PANEL|SHEET|SAYFA|BOM|EBOM|E-BOM|REV\d*)\b",
        " ",
        text,
    ).strip()

    matches: list[str] = []
    # 2. Per-token exact and camelCase/keyword acronym matching (right-to-left)
    raw_tokens = [t.strip() for t in re.split(r"[\s_\-\.&/]+", cleaned) if t.strip()]
    for tok in reversed(raw_tokens):
        tok_u = tok.upper()
        if tok_u in all_keys and tok_u not in matches:
            matches.append(tok_u)
            continue
        camel_acro = "".join(c for c in tok if c.isupper() or c.isdigit()).upper()
        if len(camel_acro) >= 2 and camel_acro in all_keys and camel_acro not in matches:
            matches.append(camel_acro)
            continue
        spaced_tok = _AUTOMOTIVE_WORD_SPLIT_RE.sub(r" \1 ", tok)
        spaced_tok = re.sub(r"([A-Za-z])(\d)", r"\1 \2", spaced_tok)
        sub_toks = [t.upper() for t in spaced_tok.split() if t]
        if sub_toks:
            tok_acro = "".join(t if t.isdigit() else t[0] for t in sub_toks)
            if len(tok_acro) >= 2 and tok_acro in all_keys and tok_acro not in matches:
                matches.append(tok_acro)
                continue
        for k in sorted(all_keys, key=len, reverse=True):
            if len(k) >= 2 and tok_u.startswith(k):
                rest = tok_u[len(k) :]
                if not rest or (not rest[0].isalpha() and not (k[-1].isdigit() and rest[0].isdigit())):
                    if k not in matches:
                        matches.append(k)
                        break

    if matches:
        return matches

    # 3. Full & trailing multi-word phrase acronyms (longest phrase first so 'STOP TAIL 1' -> ST1 beats 'TAIL 1' -> T1)
    spaced = _AUTOMOTIVE_WORD_SPLIT_RE.sub(r" \1 ", cleaned)
    spaced = re.sub(r"([A-Za-z])(\d)", r"\1 \2", spaced)
    phrase_tokens = [t.strip().upper() for t in re.split(r"[\s_\-\.&/]+", spaced) if t.strip()]
    if phrase_tokens:
        for start in range(len(phrase_tokens)):
            sub_acro = "".join(t if t.isdigit() else t[0] for t in phrase_tokens[start:])
            if len(sub_acro) >= 2 and sub_acro in all_keys:
                return [sub_acro]
        raw_upper = "".join(c for c in cleaned if c.isupper() or c.isdigit()).upper()
        if len(raw_upper) >= 2 and raw_upper in all_keys:
            return [raw_upper]

    # 4. Starts-with match on normalized text with alphanumeric boundary check
    for k in sorted(all_keys, key=len, reverse=True):
        norm_k = re.sub(r"[^A-Za-z0-9]", "", k.upper())
        if len(norm_k) >= 2 and norm_text.startswith(norm_k):
            rest = norm_text[len(norm_k) :]
            if not rest or (not rest[0].isalpha() and not (norm_k[-1].isdigit() and rest[0].isdigit())):
                return [k]

    return []


def _format_resolved_unit(
    key_match: str,
    lr_pairs: dict[str, tuple[str, str]],
    explicit_side: str | None,
) -> str:
    """Resolve a matched board key into either 'p_L+p_R' or a single side prefix."""
    if key_match in lr_pairs:
        pl, pr = lr_pairs[key_match]
        if explicit_side == "L":
            return pl
        if explicit_side == "R":
            return pr
        return f"{pl}+{pr}"
    return key_match


def _resolve_by_name_hints(
    hints: tuple[str, ...],
    unit_keys: set[str],
    erp_prefixes: set[str],
    lr_pairs: dict[str, tuple[str, str]],
    explicit_side: str | None,
    record_refs: set[str],
    record_code_refs: set[tuple[str, str]],
    unit_signature_fn,
) -> str | None:
    """Resolve board unit from ordered text hints (sheet, project metadata, filename)."""
    for hint in hints:
        candidates = _match_text_to_board_keys(hint, unit_keys, erp_prefixes)
        if not candidates:
            continue
        # If a hint explicitly mentions BOTH sides of an L/R pair (e.g. LH_RH, ST1L_ST1R), collapse to the pair.
        cand_set = set(candidates)
        collapsed: list[str] = []
        consumed_sides: set[str] = set()
        for bkey, (pl, pr) in lr_pairs.items():
            if pl in cand_set and pr in cand_set:
                collapsed.append(bkey)
                consumed_sides.add(pl)
                consumed_sides.add(pr)
        for c in candidates:
            if c not in consumed_sides and c not in collapsed:
                collapsed.append(c)
        if len(collapsed) == 1:
            return _format_resolved_unit(collapsed[0], lr_pairs, explicit_side)
        best_cand = collapsed[0]
        best_sc = -1.0
        for cand in collapsed:
            u_refs, u_codes = unit_signature_fn(cand)
            sc = _score_sheet_to_unit(record_refs, record_code_refs, u_refs, u_codes)
            if sc is not None and sc > best_sc:
                best_sc = sc
                best_cand = cand
        return _format_resolved_unit(best_cand, lr_pairs, explicit_side)
    return None


def _score_sheet_to_unit(
    cust_refs: set[str],
    cust_code_refs: set[tuple[str, str]],
    unit_refs: set[str],
    unit_code_refs: set[tuple[str, str]],
    *,
    allow_single_ref_exact: bool = False,
) -> float | None:
    """Compute content similarity score between a customer sheet and an ERP board unit."""
    if not cust_refs or not unit_refs:
        return None
    ref_overlap = len(cust_refs & unit_refs)
    if ref_overlap == 0:
        return None

    ref_jaccard = ref_overlap / len(cust_refs | unit_refs)
    ref_recall_c = ref_overlap / len(cust_refs)
    ref_recall_u = ref_overlap / len(unit_refs)

    code_overlap = len(cust_code_refs & unit_code_refs) if (cust_code_refs and unit_code_refs) else 0
    code_jaccard = (
        code_overlap / len(cust_code_refs | unit_code_refs)
        if (cust_code_refs and unit_code_refs and code_overlap > 0)
        else 0.0
    )
    code_recall_c = code_overlap / len(cust_code_refs) if cust_code_refs else 0.0
    code_recall_u = code_overlap / len(unit_code_refs) if unit_code_refs else 0.0

    eligible = False
    if ref_overlap >= 2:
        if code_overlap >= 2 and (code_jaccard >= 0.35 or (code_recall_c >= 0.5 and code_recall_u >= 0.5)):
            eligible = True
        elif ref_jaccard >= 0.5:
            eligible = True
        elif ref_overlap >= 3 and (ref_recall_c >= 0.25 or ref_recall_u >= 0.4):
            eligible = True
    elif allow_single_ref_exact and ref_overlap == 1 and cust_refs == unit_refs:
        eligible = True

    if not eligible:
        return None

    return (
        code_jaccard * 3.0
        + ref_jaccard * 2.0
        + (code_recall_c + code_recall_u) * 0.5
        + (ref_recall_c + ref_recall_u) * 0.25
    )


def _resolve_record_prefix(
    source_sheet: str,
    source_file: str,
    record_refs: set[str],
    erp_prefixes: set[str],
    erp_refs_by_prefix: dict[str, set[str]],
    *,
    source_project: str = "",
    record_code_refs: set[tuple[str, str]] | None = None,
    erp_code_refs_by_prefix: dict[str, set[tuple[str, str]]] | None = None,
    lr_pairs: dict[str, tuple[str, str]] | None = None,
) -> str | None:
    """Determine the ERP board prefix (or L+R pair 'PL+PR') corresponding to a customer sheet/file."""
    if not erp_prefixes:
        return None

    active_lr = lr_pairs if lr_pairs is not None else _detect_erp_lr_pairs([], erp_prefixes, erp_refs_by_prefix)
    paired_members = {p for pair in active_lr.values() for p in pair}
    unit_keys = set(active_lr.keys()) | (erp_prefixes - paired_members)

    norm_sheet = re.sub(r"[^a-z0-9]", "", (source_sheet or "").casefold())
    sheet_hint = "" if norm_sheet in _GENERIC_SHEET_NAMES else (source_sheet or "")
    file_stem = Path(source_file).stem if source_file else ""
    explicit_side = _detect_explicit_side([sheet_hint, source_project, file_stem], active_lr)

    def _unit_refs(ukey: str) -> tuple[set[str], set[tuple[str, str]]]:
        if ukey in active_lr:
            pl, pr = active_lr[ukey]
            u_refs = erp_refs_by_prefix.get(pl, set()) | erp_refs_by_prefix.get(pr, set())
            u_codes = (
                (erp_code_refs_by_prefix.get(pl, set()) | erp_code_refs_by_prefix.get(pr, set()))
                if erp_code_refs_by_prefix
                else set()
            )
            return u_refs, u_codes
        u_refs = erp_refs_by_prefix.get(ukey, set())
        u_codes = erp_code_refs_by_prefix.get(ukey, set()) if erp_code_refs_by_prefix else set()
        return u_refs, u_codes

    # 1. Name / metadata tiers: non-generic sheet name -> in-sheet project name -> filename stem
    matched_by_name = _resolve_by_name_hints(
        (sheet_hint, source_project, file_stem),
        unit_keys,
        erp_prefixes,
        active_lr,
        explicit_side,
        record_refs,
        record_code_refs or set(),
        _unit_refs,
    )
    if matched_by_name:
        return matched_by_name

    # 2. Content-based matching fallback (MPN+RefDes Jaccard & RefDes Jaccard across L/R units)
    if record_refs:
        allow_single = len(unit_keys) == 1
        best_unit = None
        best_score = -1.0
        for ukey in sorted(unit_keys):
            u_refs, u_codes = _unit_refs(ukey)
            sc = _score_sheet_to_unit(
                record_refs,
                record_code_refs or set(),
                u_refs,
                u_codes,
                allow_single_ref_exact=allow_single,
            )
            if sc is not None and sc > best_score:
                best_score = sc
                best_unit = ukey
        if best_unit is not None:
            return _format_resolved_unit(best_unit, active_lr, explicit_side)

    return None


def _qualify_customer_references(
    customer_records: list[PartRecord],
    erp_prefixes: set[str],
    erp_refs_by_prefix: dict[str, set[str]],
    erp_records: list[PartRecord] | None = None,
) -> list[PartRecord]:
    """Qualify customer RefDes with ERP board prefixes or symmetric L/R pairs."""
    # Case A: No board prefixes in ERP — check for suffix L/R designators (e.g. R1_L, R1_R)
    if not erp_prefixes:
        if not erp_records:
            return customer_records
        suffix_lr = _detect_erp_suffix_lr_pattern(erp_records)
        if not suffix_lr:
            return customer_records
        delim, l_tag, r_tag, erp_bases = suffix_lr
        sheet_meta: dict[tuple[str, str], tuple[set[str], str]] = {}
        for rec in customer_records:
            key = (rec.source_file, rec.source_sheet)
            refs_acc, proj = sheet_meta.get(key, (set(), rec.source_project))
            for ref in _split_refs(rec.reference):
                if not _SUFFIX_LR_REF_RE.match(ref):
                    refs_acc.add(ref)
            sheet_meta[key] = (refs_acc, proj or rec.source_project)

        expand_keys: set[tuple[str, str]] = set()
        for key, (refs_acc, proj) in sheet_meta.items():
            if not refs_acc:
                continue
            norm_s = re.sub(r"[^a-z0-9]", "", key[1].casefold())
            s_hint = "" if norm_s in _GENERIC_SHEET_NAMES else key[1]
            if _detect_explicit_side([s_hint, proj, Path(key[0]).stem if key[0] else ""], {}):
                continue
            overlap = len(refs_acc & erp_bases)
            if overlap >= 2 or (overlap == 1 and refs_acc == erp_bases):
                expand_keys.add(key)

        if not expand_keys:
            return customer_records

        updated_suffix: list[PartRecord] = []
        for rec in customer_records:
            key = (rec.source_file, rec.source_sheet)
            if key not in expand_keys or not rec.reference.strip():
                updated_suffix.append(rec)
                continue
            rec_refs = _split_refs(rec.reference)
            bare_tokens = sorted(r for r in rec_refs if not _SUFFIX_LR_REF_RE.match(r))
            already_tagged = sorted(r for r in rec_refs if _SUFFIX_LR_REF_RE.match(r))
            if bare_tokens:
                expanded = (
                    [f"{t}{delim}{l_tag}" for t in bare_tokens]
                    + [f"{t}{delim}{r_tag}" for t in bare_tokens]
                    + already_tagged
                )
                new_qty = rec.qty
                if rec.qty:
                    parsed_q = parse_numeric_qty(rec.qty)
                    if parsed_q is not None:
                        new_qty = format_qty_value(parsed_q * 2)
                else:
                    new_qty = str(len(expanded))
                updated_suffix.append(replace(rec, reference=", ".join(expanded), qty=new_qty))
            else:
                updated_suffix.append(rec)
        return updated_suffix

    # Case B: ERP has board prefixes — detect symmetric L/R pairs and content signatures
    lr_pairs = _detect_erp_lr_pairs(erp_records or [], erp_prefixes, erp_refs_by_prefix)
    erp_code_refs = _extract_erp_code_refs(erp_records or [], erp_prefixes) if erp_records else {}
    paired_members = {p for pair in lr_pairs.values() for p in pair}
    unit_keys = set(lr_pairs.keys()) | (erp_prefixes - paired_members)

    sheet_refs: dict[tuple[str, str], set[str]] = defaultdict(set)
    sheet_unprefixed_refs: dict[tuple[str, str], set[str]] = defaultdict(set)
    sheet_code_refs: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    sheet_project: dict[tuple[str, str], str] = {}
    sheet_existing_prefixes: dict[tuple[str, str], set[str]] = defaultdict(set)

    for rec in customer_records:
        key = (rec.source_file, rec.source_sheet)
        if rec.source_project and not sheet_project.get(key):
            sheet_project[key] = rec.source_project
        raw_codes = list(rec.all_codes)
        if rec.part_number:
            raw_codes.append(rec.part_number)
        norm_codes = {_normalize_code(c) for c in raw_codes if c and _normalize_code(c)}
        for ref in _split_refs(rec.reference):
            pfx, base, _ = _ref_base_component(ref)
            if pfx in erp_prefixes:
                sheet_existing_prefixes[key].add(pfx)
            elif "_" not in ref:
                sheet_unprefixed_refs[key].add(base)
            if base:
                sheet_refs[key].add(base)
                for nc in norm_codes:
                    sheet_code_refs[key].add((nc, base))

    def _unit_signature(ukey: str) -> tuple[set[str], set[tuple[str, str]]]:
        if ukey in lr_pairs:
            pl, pr = lr_pairs[ukey]
            return (
                erp_refs_by_prefix.get(pl, set()) | erp_refs_by_prefix.get(pr, set()),
                erp_code_refs.get(pl, set()) | erp_code_refs.get(pr, set()),
            )
        return erp_refs_by_prefix.get(ukey, set()), erp_code_refs.get(ukey, set())

    resolved_prefixes: dict[tuple[str, str], str] = {}
    unresolved_keys: list[tuple[str, str]] = []

    # Step 1: Resolve sheets via existing ERP prefixes, sheet name, project metadata, or filename stem
    for key, refs in sheet_refs.items():
        src_file, src_sheet = key
        proj = sheet_project.get(key, "")
        norm_s = re.sub(r"[^a-z0-9]", "", (src_sheet or "").casefold())
        s_hint = "" if norm_s in _GENERIC_SHEET_NAMES else (src_sheet or "")
        file_stem = Path(src_file).stem if src_file else ""
        explicit_side = _detect_explicit_side([s_hint, proj, file_stem], lr_pairs)

        # If all refs in this sheet already carry ERP prefixes (e.g. ST1L_B1), preserve them
        existing_pfxs = sheet_existing_prefixes.get(key, set())
        if existing_pfxs and not sheet_unprefixed_refs.get(key):
            if len(existing_pfxs) == 1:
                resolved_prefixes[key] = next(iter(existing_pfxs))
                continue
            for pl, pr in lr_pairs.values():
                if existing_pfxs == {pl, pr}:
                    resolved_prefixes[key] = f"{pl}+{pr}"
                    break
            if key in resolved_prefixes:
                continue

        matched_unit = _resolve_by_name_hints(
            (s_hint, proj, file_stem),
            unit_keys,
            erp_prefixes,
            lr_pairs,
            explicit_side,
            refs,
            sheet_code_refs.get(key, set()),
            _unit_signature,
        )

        if matched_unit:
            resolved_prefixes[key] = matched_unit
        else:
            unresolved_keys.append(key)

    # Step 2: Global best-first content-based assignment for unresolved sheets (opaque filenames / generic sheets)
    if unresolved_keys:
        claimed_units: set[str] = set()
        for val in resolved_prefixes.values():
            if "+" in val:
                pl, pr = val.split("+", 1)
                for bkey, pair in lr_pairs.items():
                    if pair == (pl, pr):
                        claimed_units.add(bkey)
            elif val in unit_keys:
                claimed_units.add(val)

        allow_single_exact = len(unit_keys) == 1 and len(sheet_refs) == 1
        scored_candidates: list[tuple[float, tuple[str, str], str]] = []
        for key in unresolved_keys:
            c_refs = sheet_refs[key]
            c_codes = sheet_code_refs.get(key, set())
            for ukey in sorted(unit_keys):
                u_refs, u_codes = _unit_signature(ukey)
                sc = _score_sheet_to_unit(
                    c_refs, c_codes, u_refs, u_codes, allow_single_ref_exact=allow_single_exact
                )
                if sc is not None:
                    scored_candidates.append((sc, key, ukey))

        scored_candidates.sort(key=lambda item: item[0], reverse=True)
        assigned_sheets: set[tuple[str, str]] = set()
        # First pass: unique 1-to-1 assignment to unclaimed units
        for sc, key, ukey in scored_candidates:
            if key in assigned_sheets or ukey in claimed_units:
                continue
            src_file, src_sheet = key
            norm_s = re.sub(r"[^a-z0-9]", "", (src_sheet or "").casefold())
            s_hint = "" if norm_s in _GENERIC_SHEET_NAMES else (src_sheet or "")
            explicit_side = _detect_explicit_side(
                [s_hint, sheet_project.get(key, ""), Path(src_file).stem if src_file else ""],
                lr_pairs,
            )
            resolved_prefixes[key] = _format_resolved_unit(ukey, lr_pairs, explicit_side)
            assigned_sheets.add(key)
            claimed_units.add(ukey)

        # Second pass: remaining sheets (e.g. duplicate side files or split BOMs for an already-claimed unit)
        for sc, key, ukey in scored_candidates:
            if key in assigned_sheets:
                continue
            src_file, src_sheet = key
            norm_s = re.sub(r"[^a-z0-9]", "", (src_sheet or "").casefold())
            s_hint = "" if norm_s in _GENERIC_SHEET_NAMES else (src_sheet or "")
            explicit_side = _detect_explicit_side(
                [s_hint, sheet_project.get(key, ""), Path(src_file).stem if src_file else ""],
                lr_pairs,
            )
            resolved_prefixes[key] = _format_resolved_unit(ukey, lr_pairs, explicit_side)
            assigned_sheets.add(key)

    # Step 3: Anti-quadrupling safeguard — if 2 opaque sheets with overlapping unprefixed refs map to
    # the same L/R pair (e.g. separate Left and Right files without L/R filenames), split them to (p_L, p_R).
    pair_to_keys: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for key, val in resolved_prefixes.items():
        if "+" in val and sheet_unprefixed_refs.get(key):
            pair_to_keys[val].append(key)
    for pair_str, keys in pair_to_keys.items():
        if len(keys) == 2:
            r1 = sheet_unprefixed_refs[keys[0]]
            r2 = sheet_unprefixed_refs[keys[1]]
            if r1 and r2 and (len(r1 & r2) / min(len(r1), len(r2))) >= 0.5:
                pl, pr = pair_str.split("+", 1)
                resolved_prefixes[keys[0]] = pl
                resolved_prefixes[keys[1]] = pr

    satellite_pairs: dict[tuple[str, str], tuple[str, str]] = {}
    for key, pfx in resolved_prefixes.items():
        if "+" in pfx:
            parts = pfx.split("+", 1)
            satellite_pairs[key] = (parts[0], parts[1])

    unmapped_keys = {key for key in sheet_refs if key not in resolved_prefixes and key not in satellite_pairs}

    updated: list[PartRecord] = []
    for rec in customer_records:
        key = (rec.source_file, rec.source_sheet)
        rec_refs = _split_refs(rec.reference)
        already_qualified = bool(
            rec_refs and any(
                any(r.upper().startswith(f"{pfx.upper()}_") for pfx in erp_prefixes)
                for r in rec_refs
            )
        )

        if key in satellite_pairs:
            l_pfx, r_pfx = satellite_pairs[key]
            clean_tokens = sorted(r for r in rec_refs if "_" not in r)
            prefixed_tokens = sorted(r for r in rec_refs if "_" in r)
            if clean_tokens and prefixed_tokens:
                exp_from_clean = {f"{l_pfx}_{t}".upper() for t in clean_tokens} | {f"{r_pfx}_{t}".upper() for t in clean_tokens}
                if exp_from_clean == {p.upper() for p in prefixed_tokens}:
                    clean_tokens = []
            if clean_tokens:
                expanded = [f"{l_pfx}_{t}" for t in clean_tokens] + [f"{r_pfx}_{t}" for t in clean_tokens] + prefixed_tokens
                new_ref = ", ".join(expanded)
                new_qty = rec.qty
                if rec.qty:
                    parsed_q = parse_numeric_qty(rec.qty)
                    if parsed_q is not None:
                        new_qty = format_qty_value(parsed_q * 2)
                else:
                    new_qty = str(len(expanded))
                updated.append(replace(rec, reference=new_ref, qty=new_qty, unmapped_prefix=False))
                continue

        pfx = resolved_prefixes.get(key)
        is_unmapped = bool(unmapped_keys and key in unmapped_keys and not already_qualified)
        if not rec.reference.strip():
            updated.append(replace(rec, reference="", unmapped_prefix=is_unmapped))
            continue

        clean_ref = re.sub(r"\b([A-Za-z0-9]+_)\s+([A-Za-z0-9]+)\b", r"\1\2", rec.reference)
        ref_tokens = split_references(clean_ref)
        if ref_tokens:
            new_tokens: list[str] = []
            for token in ref_tokens:
                stripped = _normalize_ref_token(token)
                if (
                    pfx
                    and "+" not in pfx
                    and re.match(r"^[A-Z]+\d+", stripped)
                    and not stripped.startswith(f"{pfx}_")
                    and not any(stripped.startswith(f"{ep}_") for ep in erp_prefixes)
                    and "_" not in stripped
                ):
                    new_tokens.append(f"{pfx}_{stripped}")
                else:
                    new_tokens.append(stripped)
            new_ref = ", ".join(new_tokens)
        else:
            new_ref = _normalize_ref_string(rec.reference)

        updated.append(replace(rec, reference=new_ref, unmapped_prefix=is_unmapped if not pfx else False))
    return updated


def _check_certain_non_assembly(record: PartRecord) -> tuple[bool, str]:
    """Determine with certainty if an item should not be entered in the PCB assembly ERP BOM.

    Returns (True, reason) only when there is unequivocal evidence that the item
    is not intended for board assembly (e.g. explicit DNP/NP, Fiducial optical marks,
    or dummy mechanical accessories without product codes).
    """
    is_dnp, dnp_reason = is_dnp_row(
        record.part_number,
        record.description,
        record.mounting,
        record.status,
        record.reference,
        record.qty,
    )
    if is_dnp:
        return True, dnp_reason

    status_upper = (record.status or "").strip().upper()
    val_upper = (record.description or "").strip().upper()
    ref_upper = (record.reference or "").strip().upper()
    pkg_upper = (record.package or "").strip().upper()
    mount_upper = (record.mounting or "").strip().upper()
    has_code = bool((record.part_number or "").strip()) or bool(record.all_codes)

    # 1. Explicit DNP / NP / NM marker in status column (e.g. FULL column = DNP / NP / Process = NM)
    dnp_statuses = {
        "DNP", "NP", "N.P.", "D.N.P.", "DO NOT POPULATE", "NOT POPULATED",
        "NO POP", "DİZİLMEYECEK", "DİZİLMEZ", "DIZILMEYECEK", "DIZILMEZ", "MONTAJ YOK",
        "MONTAJ DIŞI", "MONTAJ DISI", "NM", "N.M.", "NOT MOUNTED", "NOT MOUNT",
    }
    if status_upper in dnp_statuses:
        return True, f"Montaj Dışı / Dizilmez ({record.status.strip()})"

    # 2. Fiducial optical camera alignment markers (PCB copper features, not components)
    if (
        ref_upper.startswith("FL_STD")
        or ref_upper.startswith("FID")
        or val_upper == "FIDUCIAL"
        or pkg_upper.startswith("FL_STD")
    ):
        return True, "Fiducial / Optik Hizalama İşareti (Fiziksel parça değildir)"


    # 3. Explicit DNP / NP in Description/Value or Mounting without any product code
    if not has_code:
        if (
            val_upper in dnp_statuses
            or mount_upper in {"DNP", "NP"}
            or any(tag in val_upper for tag in ("(DNP)", "[DNP]", "(NP)", "[NP]", "NOT POPULATED", "DO NOT POPULATE"))
        ):
            return True, "DNP / Monte Edilmeyecek Parça (ERP'ye girilmedi)"

    # 4. Box-build mechanical accessories, screens, batteries, bare daughterboards, chassis parts
    # (Items that do not go through SMT pick-and-place and reflow oven)
    pn_upper = (record.part_number or "").strip().upper()
    is_mech_ref = (
        ref_upper.startswith("BATT")
        or ref_upper.startswith("BAT")
        or ref_upper.startswith("BT")
        or ref_upper.startswith("DISPLAY")
        or ref_upper.startswith("TCH_SCRN")
        or ref_upper.startswith("LCD")
        or ref_upper.startswith("OLED")
        or ref_upper.startswith("TFT")
        or ref_upper.startswith("LS")
        or ref_upper.startswith("BUZZER")
        or ref_upper.startswith("SPEAKER")
        or ref_upper == "PCB"
        or ref_upper.endswith("_PCB")
    )
    is_mech_val = any(k in val_upper for k in (
        "COIN CELL", "CR1220", "CR2032", "BATTERY",
        "TOUCH_SCREEN", "TOUCHSCREEN", "DGHT PCB", "SUB PCB",
        "DAUGHTER BOARD", "DAUGHTERBOARD", "BARE PCB",
        "WIRE HARNESS", "STANDOFF", "SPACER", "SCREW", "NUT", "WASHER",
        "HEAT SINK", "HEATSINK", "GPS ANTENNA"
    )) or any(k in pn_upper for k in ("CR1220", "CR2032"))
    is_mech_mount = mount_upper in {"MECH", "MECHANICAL"} or pkg_upper in {"DUMMY", "DGHT PCB"}

    if is_mech_ref or is_mech_val or is_mech_mount:
        detail = (record.description or record.package or record.part_number or record.reference).strip()
        return True, f"Kutu Montajı / Mekanik Aksesuar (SMT Dışı): Bu parça ({detail}) SMT dizgi makinesine girmez; son montaj (box-build / mekanik aksesuar) malzemesidir. ERP SMT reçetesinde bulunmaması normaldir."

    return False, ""


def _check_erp_consumable_or_pcb(record: PartRecord) -> tuple[bool, str]:
    """Check if an ERP record is an SMT consumable, bare PCB, or dummy component."""
    ref_upper = (record.reference or "").strip().upper()
    val_upper = (record.description or "").strip().upper()
    pn_upper = (record.part_number or "").strip().upper()
    combined = f"{ref_upper} {val_upper} {pn_upper}"

    # Solder paste / production consumables
    if any(k in combined for k in ("KREM LEHIM", "KREMLEHIM", "SOLDER PASTE", "LEHIM", "M705", "FLUX", "TINER", "THINNER", "SERIT", "TAPE", "SARF")):
        return True, "Sarf Malzeme (Krem Lehim / SMT Üretim Sarfı)"

    # Bare PCB
    if any(k in combined for k in ("BARE PCB", "HAM PCB", "PCB ODAK", "FR4", "D047-", "D047", "BASKI DEVRE", "BASKI KART")) or ref_upper == "PCB":
        return True, "Ham PCB Kalemi (Müşteri spesifikasyon dokümanında tanımlı çıplak devre kartı)"

    # Dummy items
    if "DUMMY" in combined or "NONE/PN" in combined or "DOLGU" in combined:
        return True, "Dummy / Dolgu Kalemi (ERP üretim reçetesi yer tutucu malzeme)"

    return False, ""


def _reconcile_cross_component_references(report: list[dict[str, str]]) -> None:
    """Identify and reconcile ERP rows that merged references from missing customer components."""
    donor_entries: list[dict[str, object]] = []
    for r in report:
        e_ref_str = r.get("ERP Referans") or ""
        c_ref_str = r.get("Müşteri Referans") or ""
        if not e_ref_str:
            continue
        e_refs = _split_refs(e_ref_str)
        c_refs = _split_refs(c_ref_str)
        excess = e_refs - c_refs
        if excess:
            donor_entries.append({
                "row": r,
                "available_excess": set(excess),
                "e_pn": r.get("Part Number") or r.get("ERP Part Number") or "ERP Malzemesi",
            })

    if not donor_entries:
        return

    # Find customer rows with missing references
    receiver_entries: list[dict[str, object]] = []
    for r in report:
        c_ref_str = r.get("Müşteri Referans") or ""
        e_ref_str = r.get("ERP Referans") or ""
        if not c_ref_str:
            continue
        c_refs = _split_refs(c_ref_str)
        e_refs = _split_refs(e_ref_str)
        missing = c_refs - e_refs
        if missing:
            receiver_entries.append({
                "row": r,
                "missing_refs": set(missing),
                "c_pn": r.get("Part Number") or r.get("Müşteri Part Number") or "Müşteri Malzemesi",
                "is_missing_in_erp": not bool(r.get("ERP Part Number")),
            })

    # Prioritize rows completely missing in ERP, then by number of missing refs descending
    receiver_entries.sort(key=lambda x: (not x["is_missing_in_erp"], -len(x["missing_refs"])))

    for rec in receiver_entries:
        missing = rec["missing_refs"]
        best_donor = None
        best_overlap: set[str] = set()
        best_near_misses: list[tuple[str, str, str]] = []
        best_score = 0.0

        for donor in donor_entries:
            avail = donor["available_excess"]
            if not avail:
                continue
            overlap = missing & avail
            unmatched_c = missing - overlap
            unmatched_e = avail - overlap
            nm = _find_ref_near_misses(unmatched_c, unmatched_e)
            total_matched = len(overlap) + len(nm)

            # Require significant match: at least 2 refs, or 1 ref if total missing is 1
            if total_matched >= 2 or (total_matched >= 1 and total_matched == len(missing)):
                score = total_matched * 100 + (total_matched / max(len(missing), 1)) * 10
                if score > best_score:
                    best_score = score
                    best_donor = donor
                    best_overlap = overlap
                    best_near_misses = nm

        if best_donor and best_score > 0:
            consumed_e = best_overlap | {e for _, e, _ in best_near_misses}
            best_donor["available_excess"] -= consumed_e

            d_pn = str(best_donor["e_pn"])
            r_pn = str(rec["c_pn"])

            all_matched_c = sorted(best_overlap | {c for c, _, _ in best_near_misses})
            if len(all_matched_c) <= 12:
                sample_c = ", ".join(all_matched_c)
            else:
                sample_c = ", ".join(all_matched_c[:8]) + f" (+{len(all_matched_c)-8} adet)"

            donor_note = (
                f"Çapraz Referans Tespiti: ERP reçetesinde fazla görünen {len(consumed_e)} adet referans "
                f"({sample_c}), müşteri listesindeki '{r_pn}' malzemesine aittir."
            )
            rec_note = (
                f"Çapraz Referans Tespiti: Müşteri listesindeki bu malzemenin dizgi referansları "
                f"({sample_c}), ERP reçetesinde '{d_pn}' malzemesi altına yazılmıştır."
            )

            typo_note = ""
            if best_near_misses:
                typo_pairs = ", ".join(f"{c} (Müşteri) vs {e} (ERP)" for c, e, _ in best_near_misses)
                typo_note = f"Dizgi/İndeks Yazım Farkı: {typo_pairs} (ERP reçetesine sehven farklı girilmiş)."

            # Update donor row (preserve Clean Cell Rule for UYGUN rows)
            d_row = best_donor["row"]
            if d_row.get("Durum") != "UYGUN":
                d_issues = [d_row["Hata/Uyarı Durumu"]] if d_row.get("Hata/Uyarı Durumu") else []
                d_issues.append(donor_note)
                if typo_note:
                    d_issues.append(typo_note)
                d_row["Hata/Uyarı Durumu"] = "; ".join(dict.fromkeys(d_issues))

            # Update receiver row (preserve Clean Cell Rule for UYGUN rows)
            r_row = rec["row"]
            if r_row.get("Durum") != "UYGUN":
                r_issues = [r_row["Hata/Uyarı Durumu"]] if r_row.get("Hata/Uyarı Durumu") else []
                r_issues.append(rec_note)
                if typo_note:
                    r_issues.append(typo_note)
                r_row["Hata/Uyarı Durumu"] = "; ".join(dict.fromkeys(r_issues))


def _record_led_colors(rec: PartRecord) -> frozenset[str]:
    """Infer LED colors for a record from its description first, then part number when LED."""
    desc_colors = extract_led_colors(rec.description)
    if desc_colors:
        return desc_colors
    ref_types = {_ref_base_component(r)[2] for r in _split_refs(rec.reference) if r} if rec.reference else set()
    is_led = (
        bool(ref_types & {"LED", "LD"})
        or "led" in (rec.material_type or "").casefold()
        or "led" in (rec.description or "").casefold()
    )
    if not is_led:
        return frozenset()
    pn_text = " ".join(c for c in (rec.part_number, *rec.all_codes) if c)
    return extract_led_colors(pn_text, assume_led=True)


def _specs_compatible(rec1: PartRecord, rec2: PartRecord) -> bool:
    """Check if two part records have compatible specs for split aggregation."""
    # 1. Component type compatibility from references
    if rec1.reference and rec2.reference:
        t1 = {_ref_base_component(r)[2] for r in _split_refs(rec1.reference) if r}
        t2 = {_ref_base_component(r)[2] for r in _split_refs(rec2.reference) if r}
        if t1 and t2 and not (t1 & t2):
            return False

    # 2. Mounting compatibility
    if rec1.mounting and rec2.mounting:
        m1 = normalize_mounting(rec1.mounting)
        m2 = normalize_mounting(rec2.mounting)
        if m1 and m2 and m1 != m2:
            return False

    # 2b. LED color compatibility (prevents merging distinct colors like Osram LA Amber vs LY Yellow)
    col1 = _record_led_colors(rec1)
    col2 = _record_led_colors(rec2)
    if col1 and col2 and not (col1 & col2):
        return False

    # 3. Description compatibility via semantic parser
    if rec1.description and rec2.description:
        issues = compare_descriptions(rec1.description, rec2.description, mpn_matched=True)
        contradictions = [
            i for i in issues
            if any(k in i.lower() for k in ("uyumsuz", "fark", "çelişki", "celiski", "different", "mismatch"))
        ]
        return len(contradictions) == 0

    # If at least one description is missing, require common part number prefix or same component type
    p1 = _normalize_code(rec1.part_number)
    p2 = _normalize_code(rec2.part_number)
    if p1 and p2:
        prefix_len = 0
        for c1, c2 in zip(p1, p2):
            if c1 == c2:
                prefix_len += 1
            else:
                break
        if prefix_len >= 5:
            return True

    if rec1.reference and rec2.reference:
        t1 = {_ref_base_component(r)[2] for r in _split_refs(rec1.reference) if r}
        t2 = {_ref_base_component(r)[2] for r in _split_refs(rec2.reference) if r}
        if t1 and t2 and (t1 & t2):
            return True

    return False


def _remove_erp_siblings(
    e_rec: PartRecord,
    unmatched_erp: dict[str, PartRecord],
    sibling_groups: list[dict[str, object]],
) -> None:
    """When an ERP code matches, immediately mark its sibling group as matched and remove clones."""
    norm_e = _normalize_code(e_rec.part_number)
    for group in sibling_groups:
        if norm_e in group["all"]:
            group["matched"] = True
            for sc in group["all"]:
                unmatched_erp.pop(sc, None)
                unmatched_erp.pop(f"{sc}__NM", None)
            for k in list(unmatched_erp.keys()):
                rec = unmatched_erp[k]
                if _normalize_code(rec.part_number) in group["all"] and (
                    rec.source_row == e_rec.source_row
                    or rec.reference == e_rec.reference
                ):
                    del unmatched_erp[k]


def _reconcile_split_rows(
    c_matched: PartRecord,
    e_matched: PartRecord,
    unmatched_cust: dict[str, PartRecord],
    unmatched_erp: dict[str, PartRecord],
    sibling_groups: list[dict[str, object]],
) -> tuple[PartRecord, PartRecord]:
    """Support bidirectional row splits (both c_q < e_q and e_q < c_q) when specs and refs align."""
    if not (c_matched.qty and e_matched.qty and c_matched.reference and e_matched.reference):
        return c_matched, e_matched

    try:
        c_q = parse_numeric_qty(c_matched.qty)
        e_q = parse_numeric_qty(e_matched.qty)
        if c_q is None or e_q is None:
            return c_matched, e_matched

        # Case 1: Customer multi-row split (c_q < e_q)
        if c_q < e_q:
            erefs = _split_refs(e_matched.reference)
            crefs = _split_refs(c_matched.reference)
            missing_refs = erefs - crefs
            for other_ck, other_c in list(unmatched_cust.items()):
                if other_ck.endswith("__NM") or not other_c.reference:
                    continue
                o_refs = _split_refs(other_c.reference)
                if o_refs and o_refs.issubset(missing_refs):
                    e_codes = set(e_matched.all_codes) | set(_split_multi_code(e_matched.part_number))
                    e_codes_norm = {_normalize_code(c) for c in e_codes if c}
                    o_codes = set(other_c.all_codes) | ({other_c.part_number} if other_c.part_number else set())
                    o_codes_norm = {_normalize_code(c) for c in o_codes if c}
                    code_match = bool(e_codes_norm & o_codes_norm)
                    specs_match = _specs_compatible(c_matched, other_c) and _specs_compatible(e_matched, other_c)
                    if code_match or specs_match:
                        merged_refs = sorted(crefs | o_refs)
                        other_q = parse_numeric_qty(other_c.qty) if other_c.qty else None
                        new_c_q = c_q + (other_q if other_q is not None else float(len(o_refs)))
                        c_matched = PartRecord(
                            part_number=f"{c_matched.part_number} / {other_c.part_number}" if other_c.part_number and other_c.part_number != c_matched.part_number else c_matched.part_number,
                            description=c_matched.description,
                            mounting=c_matched.mounting,
                            reference=", ".join(merged_refs),
                            material_type=c_matched.material_type,
                            qty=format_qty_value(new_c_q),
                            package=c_matched.package,
                            manufacturer=f"{c_matched.manufacturer} / {other_c.manufacturer}" if other_c.manufacturer and other_c.manufacturer != c_matched.manufacturer else c_matched.manufacturer,
                            duplicate=c_matched.duplicate,
                            source_file=c_matched.source_file,
                            source_sheet=f"{c_matched.source_sheet}, {other_c.source_sheet}" if other_c.source_sheet != c_matched.source_sheet else c_matched.source_sheet,
                            source_breakdown=f"{c_matched.source_breakdown}; {other_c.source_breakdown}" if other_c.source_breakdown else c_matched.source_breakdown,
                            unmapped_prefix=c_matched.unmapped_prefix,
                            all_codes=tuple(dict.fromkeys(c_matched.all_codes + other_c.all_codes)),
                            code_labels={**c_matched.code_labels, **other_c.code_labels},
                            status=c_matched.status,
                            source_row=c_matched.source_row,
                            row_errors=c_matched.row_errors + other_c.row_errors,
                        )
                        crefs = set(merged_refs)
                        missing_refs = erefs - crefs
                        c_q = new_c_q
                        unmatched_cust.pop(other_ck, None)
                        if not missing_refs or c_q >= e_q:
                            break

        # Case 2: ERP multi-row split (e_q < c_q)
        elif e_q < c_q:
            crefs = _split_refs(c_matched.reference)
            erefs = _split_refs(e_matched.reference)
            missing_refs = crefs - erefs
            for other_ek, other_e in list(unmatched_erp.items()):
                if not other_e.reference:
                    continue
                oe_refs = _split_refs(other_e.reference)
                if oe_refs and oe_refs.issubset(missing_refs):
                    c_codes = set(c_matched.all_codes) | set(_split_multi_code(c_matched.part_number))
                    c_codes_norm = {_normalize_code(c) for c in c_codes if c}
                    oe_codes = set(other_e.all_codes) | ({other_e.part_number} if other_e.part_number else set())
                    oe_codes_norm = {_normalize_code(c) for c in oe_codes if c}
                    code_match = bool(c_codes_norm & oe_codes_norm)
                    specs_match = _specs_compatible(c_matched, other_e) and _specs_compatible(e_matched, other_e)
                    if code_match or specs_match:
                        merged_refs = sorted(erefs | oe_refs)
                        other_q = parse_numeric_qty(other_e.qty) if other_e.qty else None
                        new_e_q = e_q + (other_q if other_q is not None else float(len(oe_refs)))
                        e_matched = PartRecord(
                            part_number=f"{e_matched.part_number} / {other_e.part_number}" if other_e.part_number and other_e.part_number != e_matched.part_number else e_matched.part_number,
                            description=e_matched.description,
                            mounting=e_matched.mounting,
                            reference=", ".join(merged_refs),
                            material_type=e_matched.material_type,
                            qty=format_qty_value(new_e_q),
                            package=e_matched.package,
                            manufacturer=f"{e_matched.manufacturer} / {other_e.manufacturer}" if other_e.manufacturer and other_e.manufacturer != e_matched.manufacturer else e_matched.manufacturer,
                            duplicate=e_matched.duplicate,
                            source_file=e_matched.source_file,
                            source_sheet=f"{e_matched.source_sheet}, {other_e.source_sheet}" if other_e.source_sheet != e_matched.source_sheet else e_matched.source_sheet,
                            source_breakdown=f"{e_matched.source_breakdown}; {other_e.source_breakdown}" if other_e.source_breakdown else e_matched.source_breakdown,
                            unmapped_prefix=e_matched.unmapped_prefix,
                            all_codes=tuple(dict.fromkeys(e_matched.all_codes + other_e.all_codes)),
                            code_labels={**e_matched.code_labels, **other_e.code_labels},
                            status=e_matched.status,
                            source_row=e_matched.source_row,
                            row_errors=e_matched.row_errors + other_e.row_errors,
                        )
                        erefs = set(merged_refs)
                        missing_refs = crefs - erefs
                        e_q = new_e_q
                        unmatched_erp.pop(other_ek, None)
                        _remove_erp_siblings(other_e, unmatched_erp, sibling_groups)
                        if not missing_refs or e_q >= c_q:
                            break
    except (ValueError, TypeError):
        pass

    return c_matched, e_matched


def compare_workbooks(
    customer_path: Path | list[Path] | str | list[str],
    erp_path: Path | str,
    rules_path: Path | str | None = None,
    output_path: Path | str | None = None,
) -> ComparisonResult:
    """Compare customer/ERP rows by MPN and RefDes, saving only rows requiring review."""
    rules = load_rulebook(Path(rules_path)) if rules_path else None
    customer = load_records(customer_path, kind="customer")
    erp_raw = load_records(erp_path, kind="erp")

    erp_prefixes, erp_refs_by_prefix = _extract_erp_prefixes(erp_raw)
    customer = _qualify_customer_references(
        customer, erp_prefixes, erp_refs_by_prefix, erp_records=erp_raw
    )

    # ── ERP çoklu Part Number genişletme ──
    # ERP hücresinde boşlukla ayrılmış birden fazla alternatif üretici kodu
    # varsa (ör. "CL21B104KBCNNNC 885012207098 CC0805KRX7R9BB104") her kodu
    # ayrı PartRecord olarak genişlet.  Aynı hücreden gelen kardeş kodları
    # izle: eğer birisi müşteri tarafında eşleşirse diğerlerini raporlama.
    erp: list[PartRecord] = []
    sibling_groups: list[dict[str, object]] = []   # her grup: primary kod ve grubun tüm normalized kodları
    for rec in erp_raw:
        codes = _split_multi_code(rec.part_number)
        norm_ref = _normalize_ref_string(rec.reference)
        cleaned_first = clean_part_number(rec.part_number)
        if cleaned_first and cleaned_first not in codes:
            codes.append(cleaned_first)
        for extra in rec.all_codes:
            cleaned_extra = clean_part_number(extra)
            if cleaned_extra and cleaned_extra not in codes:
                codes.append(cleaned_extra)
        if len(codes) > 1:
            group: set[str] = set()
            for code in codes:
                erp.append(PartRecord(
                    part_number=code,
                    description=rec.description,
                    mounting=rec.mounting,
                    reference=norm_ref,
                    material_type=rec.material_type,
                    qty=rec.qty,
                    manufacturer=rec.manufacturer,
                    package=rec.package,
                    duplicate=rec.duplicate,
                    source_file=rec.source_file,
                    source_sheet=rec.source_sheet,
                    all_codes=tuple(codes),
                    code_labels=rec.code_labels,
                    status=rec.status,
                    source_row=rec.source_row,
                    row_errors=rec.row_errors,
                ))
                group.add(_normalize_code(code))
            sibling_groups.append({
                "primary": _normalize_code(codes[0]),
                "all": group,
            })
        else:
            erp.append(PartRecord(
                part_number=cleaned_first or rec.part_number,
                description=rec.description,
                mounting=rec.mounting,
                reference=norm_ref,
                material_type=rec.material_type,
                qty=rec.qty,
                manufacturer=rec.manufacturer,
                package=rec.package,
                duplicate=rec.duplicate,
                source_file=rec.source_file,
                source_sheet=rec.source_sheet,
                all_codes=rec.all_codes or tuple(codes),
                code_labels=rec.code_labels,
                status=rec.status,
                source_row=rec.source_row,
                row_errors=rec.row_errors,
            ))

    customer_by_code = _unique_records(customer, kind="customer")
    erp_by_code = _unique_records(erp, kind="erp")

    # ── Üç Aşamalı Eşleme (Three-Pass Matching) ──
    # Aşama 1: Normalized Part Number üzerinden birincil eşleme
    matched_pairs: list[tuple[PartRecord | None, PartRecord | None]] = []
    unmatched_cust: dict[str, PartRecord] = dict(customer_by_code)
    unmatched_erp: dict[str, PartRecord] = dict(erp_by_code)

    active_cust_keys = [k for k in unmatched_cust.keys() if not k.endswith("__NM")]
    for ck in active_cust_keys:
        if ck.startswith("__NO_CODE_"):
            continue
        c_rec = unmatched_cust.get(ck)
        if not c_rec:
            continue
        cand_keys = [ek for ek in unmatched_erp if ek == ck or ek.startswith(f"{ck}__sub_")]
        if not cand_keys:
            for alt_code in c_rec.all_codes:
                alt_norm = _normalize_code(alt_code)
                sub_cands = [ek for ek in unmatched_erp if ek == alt_norm or ek.startswith(f"{alt_norm}__sub_")]
                if sub_cands:
                    cand_keys = sub_cands
                    break

        if cand_keys:
            best_ek = cand_keys[0]
            if len(cand_keys) > 1 and c_rec.reference:
                crefs = _split_refs(c_rec.reference)
                for ek_cand in cand_keys:
                    erefs = _split_refs(unmatched_erp[ek_cand].reference)
                    if crefs == erefs:
                        best_ek = ek_cand
                        break
            c_matched = unmatched_cust.pop(ck)
            e_matched = unmatched_erp.pop(best_ek)
            _remove_erp_siblings(e_matched, unmatched_erp, sibling_groups)
            c_matched, e_matched = _reconcile_split_rows(
                c_matched, e_matched, unmatched_cust, unmatched_erp, sibling_groups
            )

            # Check if this ERP record aggregates an active customer row and an NM customer row
            nm_candidate_keys = [f"{ck}__NM"] + [
                f"{_normalize_code(ac)}__NM" for ac in c_matched.all_codes if ac
            ]
            matched_nm_key = next((k for k in dict.fromkeys(nm_candidate_keys) if k in unmatched_cust), None)
            if matched_nm_key and c_matched.reference and e_matched.reference:
                c_nm = unmatched_cust[matched_nm_key]
                crefs = _split_refs(c_matched.reference)
                nm_refs = _split_refs(c_nm.reference)
                erefs = _split_refs(e_matched.reference)
                if crefs and nm_refs and crefs.issubset(erefs) and nm_refs.issubset(erefs) and not (crefs & nm_refs):
                    unmatched_cust.pop(matched_nm_key)
                    e_active = PartRecord(
                        part_number=e_matched.part_number,
                        description=e_matched.description,
                        mounting=e_matched.mounting,
                        reference=", ".join(sorted(crefs)),
                        material_type=e_matched.material_type,
                        qty=str(len(crefs)),
                        manufacturer=e_matched.manufacturer,
                        package=e_matched.package,
                        duplicate=e_matched.duplicate,
                        source_file=e_matched.source_file,
                        source_sheet=e_matched.source_sheet,
                        source_breakdown=e_matched.source_breakdown,
                        unmapped_prefix=e_matched.unmapped_prefix,
                        all_codes=e_matched.all_codes,
                        code_labels=e_matched.code_labels,
                        status=e_matched.status,
                        source_row=e_matched.source_row,
                        row_errors=e_matched.row_errors,
                    )
                    remaining_erefs = erefs - crefs
                    e_nm = PartRecord(
                        part_number=e_matched.part_number,
                        description=e_matched.description,
                        mounting=e_matched.mounting,
                        reference=", ".join(sorted(remaining_erefs)),
                        material_type=e_matched.material_type,
                        qty=str(len(remaining_erefs)),
                        manufacturer=e_matched.manufacturer,
                        package=e_matched.package,
                        duplicate=e_matched.duplicate,
                        source_file=e_matched.source_file,
                        source_sheet=e_matched.source_sheet,
                        source_breakdown=e_matched.source_breakdown,
                        unmapped_prefix=e_matched.unmapped_prefix,
                        all_codes=e_matched.all_codes,
                        code_labels=e_matched.code_labels,
                        status=e_matched.status,
                        source_row=e_matched.source_row,
                        row_errors=e_matched.row_errors,
                    )
                    matched_pairs.append((c_matched, e_active))
                    matched_pairs.append((c_nm, e_nm))
                    continue

            matched_pairs.append((c_matched, e_matched))
            continue

    # Aşama 2: RefDes eşleme (Part Number farklı fakat devre pozisyonu aynı olanlar)
    # Önce tam eşleşenler (exact match crefs == erefs), ardından kısmi örtüşenler
    for pass_mode in ("exact", "fuzzy"):
        for ck in list(unmatched_cust.keys()):
            if ck.endswith("__NM") and pass_mode != "exact":
                continue
            c_rec = unmatched_cust.get(ck)
            if not c_rec:
                continue
            crefs = _split_refs(c_rec.reference)
            if not crefs:
                continue
            for ek in list(unmatched_erp.keys()):
                e_rec = unmatched_erp.get(ek)
                if not e_rec:
                    continue
                erefs = _split_refs(e_rec.reference)
                if not erefs:
                    continue
                match = False
                if pass_mode == "exact" and crefs == erefs:
                    match = True
                elif pass_mode == "fuzzy" and _should_pair_refs(crefs, erefs):
                    match = True

                if match:
                    c_matched = unmatched_cust.pop(ck)
                    e_matched = unmatched_erp.pop(ek)
                    _remove_erp_siblings(e_matched, unmatched_erp, sibling_groups)
                    c_matched, e_matched = _reconcile_split_rows(
                        c_matched, e_matched, unmatched_cust, unmatched_erp, sibling_groups
                    )
                    matched_pairs.append((c_matched, e_matched))
                    break

    # Aşama 3: Açıklama (Description) ile Eşleme
    # Eğer ERP'deki bir parça müşteri tarafında kod veya RefDes ile bulunamadıysa,
    # fakat müşteri listesinde Part Number'ı boş olan bir satırın açıklaması ERP açıklamasıyla
    # birebir aynıysa (veya normalize edilmiş hali uyuşuyorsa) bunları eşleştir:
    for ek in list(unmatched_erp.keys()):
        e_rec = unmatched_erp.get(ek)
        if not e_rec or not e_rec.description.strip():
            continue
        e_desc_norm = _normalize_description(e_rec.description)
        for ck in list(unmatched_cust.keys()):
            if ck.endswith("__NM"):
                continue
            c_rec = unmatched_cust.get(ck)
            if not c_rec:
                continue
            if not c_rec.part_number.strip() and c_rec.description.strip():
                c_desc_norm = _normalize_description(c_rec.description)
                if c_desc_norm == e_desc_norm:
                    matched_pairs.append((c_rec, e_rec))
                    del unmatched_cust[ck]
                    del unmatched_erp[ek]
                    break

    # ── Kardeş kod filtreleme ──
    # Çoklu Part Number hücresinden gelen alternatif kodlardan biri müşteri
    # tarafında eşleşmişse, eşleşmeyen kardeş kodları rapordan çıkar.
    matched_erp_normalized_codes = {
        _normalize_code(e.part_number)
        for c, e in matched_pairs
        if e is not None
    }
    filtered_unmatched_erp: list[PartRecord] = []
    for ek, e_rec in unmatched_erp.items():
        code_norm = _normalize_code(e_rec.part_number)
        skip = False
        for group in sibling_groups:
            if code_norm in group["all"]:
                if group.get("matched") or (group["all"] & matched_erp_normalized_codes):
                    skip = True
                elif code_norm != group["primary"]:
                    skip = True
                break
        if not skip:
            filtered_unmatched_erp.append(e_rec)

    # Eşleşmeyen yalnız-müşteri ve yalnız-ERP kayıtları
    for c_rec in unmatched_cust.values():
        matched_pairs.append((c_rec, None))
    for e_rec in filtered_unmatched_erp:
        matched_pairs.append((None, e_rec))

    # Sabit ve tutarlı sıralama
    matched_pairs.sort(key=lambda pair: ((pair[0] or pair[1]).part_number.upper() if (pair[0] or pair[1]) else ""))

    report: list[dict[str, str]] = []
    for customer_record, erp_record in matched_pairs:
        c_pn = customer_record.part_number.strip() if customer_record else ""
        e_pn = erp_record.part_number.strip() if erp_record else ""

        pn_matches = False
        if customer_record and erp_record and (e_pn or c_pn):
            c_all = {c_pn} | set(customer_record.all_codes)
            e_all = {e_pn} | set(erp_record.all_codes)
            c_norms = {_normalize_code(c) for c in c_all if c}
            e_norms = {_normalize_code(c) for c in e_all if c}
            if c_norms & e_norms:
                pn_matches = True
            elif c_pn and e_pn and _normalize_code(c_pn) == _normalize_code(e_pn):
                pn_matches = True

        # Part Number gösterimi
        if customer_record and erp_record:
            if pn_matches:
                display_code = c_pn or e_pn
            elif c_pn and e_pn and _normalize_code(c_pn) != _normalize_code(e_pn):
                display_code = f"{c_pn} / {e_pn}"
            else:
                display_code = c_pn or e_pn
        elif customer_record:
            display_code = c_pn or customer_record.reference or "(Part Number Yok)"
        else:
            display_code = e_pn

        customer_value = customer_record.description if customer_record else ""
        erp_description = erp_record.description if erp_record else ""
        customer_qty = customer_record.qty if customer_record else ""
        erp_qty = erp_record.qty if erp_record else ""
        customer_mounting = customer_record.mounting if customer_record else ""
        erp_mounting = erp_record.mounting if erp_record else ""

        # ERP veya müşteride montaj sütunu boşsa açıklamadan (TH / SMD) otomatik tespit et:
        if not erp_mounting and erp_description:
            inferred_erp = normalize_mounting(erp_description)
            if inferred_erp:
                erp_mounting = inferred_erp

        if not customer_mounting and customer_value:
            inferred_cust = normalize_mounting(customer_value)
            if inferred_cust:
                customer_mounting = inferred_cust
        issues: list[str] = []

        if customer_record and customer_record.row_errors:
            issues.extend(customer_record.row_errors)
        if erp_record and erp_record.row_errors:
            issues.extend(erp_record.row_errors)

        if customer_record and customer_record.reference:
            ref_warnings = validate_reference_tokens(customer_record.reference)
            for w in ref_warnings:
                issues.append(f"Referans Uyarısı: {w}")

        if customer_record is None:
            is_consumable, cons_reason = _check_erp_consumable_or_pcb(erp_record)
            if is_consumable:
                issues.append(f"Montaj Dışı / ERP Sarf Malzemesi: {cons_reason}")
            else:
                desc_detail = f", Değer: {erp_record.description}" if erp_record.description else ""
                ref_detail = f", Referans: {erp_record.reference}" if erp_record.reference else ""
                issues.append(f"Müşteri Listesinde Yok (Sistemde Yok: müşteri dosyasında bulunamadı): ERP reçetesinde tanımlı bu kalem (Parça Kodu: {e_pn or 'Belirtilmemiş'}{desc_detail}{ref_detail}) müşteri dosyasında bulunamadı.")
        elif erp_record is None:
            is_non_erp, non_erp_reason = _check_certain_non_assembly(customer_record)
            if is_non_erp:
                issues.append(f"Montaj Dışı / ERP'ye Girilmez: {non_erp_reason}")
            else:
                desc_detail = f", Değer: {customer_record.description}" if customer_record.description else ""
                ref_detail = f", Referans: {customer_record.reference}" if customer_record.reference else ""
                issues.append(
                    f"ERP'de Eksik Kalem (Sistemde Yok: ERP dosyasında bulunamadı): Müşteri listesindeki bu malzeme (Parça Kodu: {c_pn or 'Belirtilmemiş'}{desc_detail}{ref_detail}) ERP listesine hiç girilmemiştir. SMT dizgide bu referanslar boş kalacaktır."
                )
                if not c_pn:
                    issues.append("Part Number eksik (Müşteri dosyasında Part Number belirtilmemiş)")

        if customer_record and customer_record.duplicate:
            issues.append("Müşteri dosyasında yinelenen Part Number")
        if erp_record and erp_record.duplicate:
            issues.append("ERP dosyasında yinelenen Part Number")
        if customer_record and customer_record.unmapped_prefix:
            src = customer_record.source_file or "Müşteri dosyası"
            issues.append(f"Önek Eşleşemedi: ERP kart öneki tespit edilemedi ({src})")

        # Part Number eksik uyarısı (müşteri ve ERP eşleşti ama müşteri part number boş)
        if customer_record and erp_record and not c_pn and not customer_record.all_codes:
            issues.append("Part Number eksik (Müşteri dosyasında Part Number belirtilmemiş)")

        pn_diff_note = ""
        if customer_record and erp_record and c_pn and e_pn and not pn_matches:
            pn_diff_note = f"Part Number farklı (Müşteri: {c_pn}, ERP: {e_pn})"

        if customer_record and erp_record:
            if "NM" in (customer_record.status or "").upper():
                issues.append("Montaj Dışı (Process: NM): Müşteri listesinde bu parça 'Process: NM' (Dizilmez) olarak tanımlıdır. SMT dizgide dizilmemelidir.")

            # 1. Qty (Miktar) Kıyaslaması
            if customer_qty and erp_qty:
                c_num = parse_numeric_qty(customer_qty)
                e_num = parse_numeric_qty(erp_qty)
                if c_num is not None and e_num is not None:
                    if abs(c_num - e_num) > 1e-6:
                        issues.append(f"Miktar Uyuşmazlığı (Müşteri: {customer_qty}, ERP: {erp_qty})")
                else:
                    if customer_qty.strip() != erp_qty.strip():
                        issues.append(f"Miktar Uyuşmazlığı (Müşteri: {customer_qty}, ERP: {erp_qty})")

            # 2. Müşteri Qty vs Referans Adedi
            has_cust_ref_err = any("Müşteri Qty ile Referans sayısı uyumsuz" in err for err in (customer_record.row_errors if customer_record else ()))
            if not has_cust_ref_err and customer_record and customer_record.reference and customer_qty:
                c_split = _split_refs(customer_record.reference)
                ref_tokens = [r.strip() for r in re.split(r"[,;|\s/]+", customer_record.reference) if r.strip()]
                valid_refs = [
                    r for r in ref_tokens
                    if re.match(r"^(?:[A-Za-z0-9]+_)?[A-Za-z][A-Za-z0-9_]*$", r)
                ]
                ref_count = len(c_split) if c_split else len(valid_refs)
                if ref_count > 0:
                    try:
                        c_qty_val = parse_numeric_qty(customer_qty)
                        if c_qty_val is not None and c_qty_val.is_integer():
                            if c_qty_val != ref_count and c_qty_val != len(valid_refs) and c_qty_val != len(ref_tokens):
                                prefix = f"Satır {customer_record.source_row}: " if customer_record.source_row else ""
                                issues.append(
                                    f"{prefix}Müşteri Qty ile Referans sayısı uyumsuz (Qty: {customer_qty}, Ref: {ref_count})"
                                )
                    except (ValueError, TypeError):
                        pass

            # 2b. ERP Qty vs Referans Adedi
            has_erp_ref_err = any("ERP Qty ile Referans sayısı uyumsuz" in err for err in (erp_record.row_errors if erp_record else ()))
            if not has_erp_ref_err and erp_record and erp_record.reference and erp_qty:
                e_split = _split_refs(erp_record.reference)
                e_ref_tokens = [r.strip() for r in re.split(r"[,;|\s/]+", erp_record.reference) if r.strip()]
                valid_e_refs = [
                    r for r in e_ref_tokens
                    if re.match(r"^(?:[A-Za-z0-9]+_)?[A-Za-z][A-Za-z0-9_]*$", r)
                ]
                e_ref_count = len(e_split) if e_split else len(valid_e_refs)
                if e_ref_count > 0:
                    try:
                        e_qty_val = parse_numeric_qty(erp_qty)
                        if e_qty_val is not None and e_qty_val.is_integer():
                            if e_qty_val != e_ref_count and e_qty_val != len(valid_e_refs) and e_qty_val != len(e_ref_tokens):
                                prefix = f"Satır {erp_record.source_row}: " if erp_record.source_row else ""
                                issues.append(
                                    f"{prefix}ERP Qty ile Referans sayısı uyumsuz (ERP Qty: {erp_qty}, ERP Ref: {e_ref_count} adet)"
                                )
                    except (ValueError, TypeError):
                        pass

            # 3. Dizgi/Referans Farkı (Müşteri vs ERP)
            c_refs = _split_refs(customer_record.reference)
            e_refs = _split_refs(erp_record.reference)
            if c_refs and e_refs and c_refs != e_refs:
                c_only = sorted(c_refs - e_refs)
                e_only = sorted(e_refs - c_refs)
                c_bases = {_ref_base_component(r)[1]: _ref_base_component(r)[0] for r in c_only if _ref_base_component(r)[1]}
                e_bases = {_ref_base_component(r)[1]: _ref_base_component(r)[0] for r in e_only if _ref_base_component(r)[1]}
                prefix_mismatches = [
                    f"{c_bases[b]}_{b} (Müşteri) vs {e_bases[b]}_{b} (ERP)"
                    for b in c_bases if b in e_bases and c_bases[b] != e_bases[b]
                ]
                if prefix_mismatches:
                    issues.append(
                        f"Kart Ön Eki / Referans Uyuşmazlığı: {', '.join(prefix_mismatches)}"
                    )
                else:
                    diff_parts = []
                    if c_only:
                        c_sample = ", ".join(c_only[:8]) + (f" (+{len(c_only)-8} adet)" if len(c_only) > 8 else "")
                        diff_parts.append(f"Müşteride Farklı/Fazla: {c_sample}")
                    if e_only:
                        e_sample = ", ".join(e_only[:8]) + (f" (+{len(e_only)-8} adet)" if len(e_only) > 8 else "")
                        diff_parts.append(f"ERP'de Farklı/Fazla: {e_sample}")
                    diff_summary = f"Fark: {' | '.join(diff_parts)}; " if diff_parts else ""
                    c_disp = customer_record.reference if len(c_refs) <= 10 else f"{', '.join(sorted(c_refs)[:5])}... (Toplam {len(c_refs)} adet)"
                    e_disp = erp_record.reference if len(e_refs) <= 10 else f"{', '.join(sorted(e_refs)[:5])}... (Toplam {len(e_refs)} adet)"
                    issues.append(
                        f"Dizgi/Referans farkı ({diff_summary}Müşteri: {c_disp}, ERP: {e_disp})"
                    )
                    intra_nm = _find_ref_near_misses(set(c_only), set(e_only))
                    if intra_nm:
                        intra_typos = ", ".join(f"{c} (Müşteri) vs {e} (ERP)" for c, e, _ in intra_nm)
                        issues.append(f"Dizgi/İndeks Yazım Farkı: {intra_typos}")

            # 4. Müşteri Montaj vs ERP Montaj
            if customer_mounting and erp_mounting:
                c_mount = normalize_mounting(customer_mounting)
                e_mount = normalize_mounting(erp_mounting)
                if c_mount and e_mount and c_mount != e_mount:
                    issues.append(f"Montaj Tipi Çelişkisi (Müşteri: {customer_mounting}, ERP: {erp_mounting})")

            # 5. Semantik Açıklama ve Teknik Değer Kıyaslaması
            desc_issues = compare_descriptions(customer_value, erp_description, mpn_matched=pn_matches)
            issues.extend(desc_issues)
            if not pn_matches and not any("Renk farklı" in i for i in desc_issues):
                c_cols = _record_led_colors(customer_record)
                e_cols = _record_led_colors(erp_record)
                if c_cols and e_cols and not (c_cols & e_cols):
                    issues.append(
                        f"Açıklama Çelişkisi (Renk farklı: Müşteri {next(iter(sorted(c_cols)))}, ERP {next(iter(sorted(e_cols)))})"
                    )

        if erp_record:
            if customer_record and customer_record.material_type and erp_record.material_type:
                if _normalize_label(customer_record.material_type) != _normalize_label(erp_record.material_type):
                    issues.append("Müşteri ve ERP malzeme tipi çelişkisi")
            validation_record = PartRecord(
                part_number=erp_record.part_number,
                description=erp_record.description,
                mounting=erp_record.mounting,
                reference=erp_record.reference or (customer_record.reference if customer_record else ""),
                material_type=erp_record.material_type or (customer_record.material_type if customer_record else ""),
                qty=erp_record.qty,
                package=erp_record.package or (customer_record.package if customer_record else ""),
                manufacturer=erp_record.manufacturer or (customer_record.manufacturer if customer_record else ""),
            )
            issues.extend(validate_erp_rules(validation_record, rules) if rules else [])

        if issues and pn_diff_note:
            issues.insert(0, pn_diff_note)

        durum = _classify_severity(issues)
        if durum == "UYGUN":
            issue_str = ""
        else:
            issue_str = "; ".join(dict.fromkeys(issues))

        if customer_record:
            if len(customer_record.all_codes) > 1:
                codes_list = list(customer_record.all_codes)
                if e_pn and any(_normalize_code(c) == _normalize_code(e_pn) for c in codes_list):
                    matched_c = next(c for c in codes_list if _normalize_code(c) == _normalize_code(e_pn))
                    other_codes = [c for c in codes_list if c != matched_c]
                    customer_pn = f"{matched_c} [{' / '.join(other_codes)}]"
                else:
                    customer_pn = " / ".join(codes_list)
            else:
                customer_pn = c_pn
        else:
            customer_pn = ""
        erp_pn = e_pn
        source_label = (
            (customer_record.source_breakdown or customer_record.source_file)
            if customer_record
            else ""
        )
        cust_reference = customer_record.reference if customer_record else ""
        erp_reference = erp_record.reference if erp_record else ""

        report.append({
            "Durum": durum,
            "Müşteri Part Number": customer_pn,
            "ERP Part Number": erp_pn,
            "Part Number": display_code,
            "Müşteri Qty": customer_qty,
            "ERP Qty": erp_qty,
            "Müşteri Value": customer_value,
            "ERP Description": erp_description,
            "Müşteri TH/SMD": customer_mounting,
            "ERP TH/SMD": erp_mounting,
            "Kaynak Kart / BOM": source_label,
            "Müşteri Referans": cust_reference,
            "ERP Referans": erp_reference,
            "Hata/Uyarı Durumu": issue_str,
        })

    _reconcile_cross_component_references(report)

    if output_path:
        write_comparison_report(report, output_path)
    return ComparisonResult(report, len(matched_pairs))


def read_bom_workbook(path: Path | list[Path] | str | list[str], kind: str = "customer") -> list[PartRecord]:
    """Load customer or ERP rows using unified data profiling for column detection."""
    if kind not in {"customer", "erp"}:
        raise ValueError("kind must be 'customer' or 'erp'.")
    if kind == "customer":
        paths = [Path(p) for p in path] if isinstance(path, (list, tuple)) else [Path(path)]
        all_records: list[PartRecord] = []
        for file_path in paths:
            bom_sheets = find_customer_bom_sheets(file_path)
            for sheet in bom_sheets:
                customer_rows = read_customer_bom(file_path, sheet_name=sheet)
                for row in customer_rows:
                    code = row.part_number
                    candidates = list(dict.fromkeys(
                        candidate.value.strip()
                        for candidate in row.product_code_candidates
                        if candidate.value.strip()
                    ))
                    code_labels: dict[str, str] = {}
                    for candidate in row.product_code_candidates:
                        val = candidate.value.strip()
                        if val and val not in code_labels:
                            code_labels[val] = candidate.source_column

                    if not code:
                        if len(candidates) == 1:
                            code = candidates[0]
                        elif len(candidates) > 1:
                            mpn_cand = next(
                                (c for c in candidates if any(k in code_labels.get(c, "").lower() for k in ("üretici", "uretici", "mfr", "manufacturer", "mpn"))),
                                None
                            )
                            code = mpn_cand or candidates[0]

                    all_codes_list = [code] if code else []
                    for c in candidates:
                        if c not in all_codes_list:
                            all_codes_list.append(c)

                    for c in list(all_codes_list):
                        for sub_c in _split_multi_code(c):
                            if sub_c not in all_codes_list:
                                all_codes_list.append(sub_c)

                    all_codes = tuple(clean_part_number(c) for c in all_codes_list if clean_part_number(c))

                    if code:
                        code = clean_part_number(code)
                        qty_val = _cell_text(row.qty).strip()
                        if qty_val.lower() == "nan":
                            qty_val = ""
                        if not qty_val and row.part:
                            refs = _split_refs(row.part)
                            if refs:
                                qty_val = str(len(refs))
                        row_stat = row.status
                        is_dnp, _ = is_dnp_row(code, row.value, row.mounting, row.status, row.part, qty_val)
                        if is_dnp and (not row_stat or row_stat.upper() not in _EXACT_DNP_WORDS):
                            row_stat = "DNP"
                        all_records.append(PartRecord(
                            part_number=code,
                            description=row.value,
                            reference=row.part,
                            mounting=row.mounting,
                            qty=qty_val,
                            manufacturer=row.manufacturer,
                            package=row.package,
                            source_file=file_path.name,
                            source_sheet=sheet,
                            source_project=row.source_project,
                            all_codes=all_codes,
                            code_labels=code_labels,
                            status=row_stat,
                            material_type=row.material_type,
                            source_row=row.source_row,
                        ))
                    else:
                        qty_str = _cell_text(row.qty).strip()
                        if qty_str.lower() == "nan":
                            qty_val = ""
                        if not qty_str and row.part:
                            refs = _split_refs(row.part)
                            if refs:
                                qty_str = str(len(refs))
                        has_qty = bool(qty_str) and any(c.isdigit() for c in qty_str)
                        ref_str = (row.part or "").strip()
                        circuit_ref_pattern = r"^(?:R|C|L|D|Q|U|IC|J|CN|P|TP|SW|F|FB|T|LED|BT|Y|X|K|VR|ZD|TR|TH|MOV|TS|BRK|ANT|DISPLAY)\d+"
                        has_ref = bool(ref_str and (re.match(circuit_ref_pattern, ref_str, re.IGNORECASE) or bool(split_references(ref_str))))
                        val_str = (row.value or "").strip()
                        has_qty_val = bool(has_qty and len(val_str) > 3)
                        if has_ref or has_qty_val:
                            row_stat = row.status
                            is_dnp, _ = is_dnp_row("", row.value, row.mounting, row.status, row.part, qty_str)
                            if is_dnp and (not row_stat or row_stat.upper() not in _EXACT_DNP_WORDS):
                                row_stat = "DNP"
                            all_records.append(PartRecord(
                                part_number="",
                                description=row.value,
                                reference=row.part,
                                mounting=row.mounting,
                                qty=qty_str,
                                manufacturer=row.manufacturer,
                                package=row.package,
                                source_file=file_path.name,
                                source_sheet=sheet,
                                source_project=row.source_project,
                                status=row_stat,
                                material_type=row.material_type,
                                source_row=row.source_row,
                            ))
        if not all_records:
            first_name = paths[0].name if paths else "Müşteri dosyası"
            raise ValueError(f"{first_name}: ürün kodu veya malzeme satırı bulunamadı.")

        # Cross-sheet internal stock code to MPN resolution
        # If a row's part_number was filled from an internal stock code (e.g. 4E12000022),
        # but other rows in the customer files with the same internal stock code have a real MPN,
        # adopt that MPN so rows of the same component across sheets group seamlessly.
        internal_to_mpn: dict[str, str] = {}
        for r in all_records:
            if r.part_number and not r.part_number.startswith("4E"):
                for c in r.all_codes:
                    if c.startswith("4E") and c not in internal_to_mpn:
                        internal_to_mpn[c] = r.part_number
        if internal_to_mpn:
            all_records = [
                replace(r, part_number=internal_to_mpn[r.part_number])
                if r.part_number in internal_to_mpn
                else r
                for r in all_records
            ]

        return all_records

    # kind == "erp"
    erp_paths = [Path(p) for p in path] if isinstance(path, (list, tuple)) else [Path(path)]
    records: list[PartRecord] = []
    for erp_path in erp_paths:
        bom_sheets = find_customer_bom_sheets(erp_path)
        if not bom_sheets:
            bom_sheets = [_select_customer_sheet(erp_path)]
        for sheet in bom_sheets:
            erp_rows = read_customer_bom(erp_path, sheet_name=sheet, is_erp=True)
            for row in erp_rows:
                code = row.part_number
                candidates = list(dict.fromkeys(
                    candidate.value.strip()
                    for candidate in row.product_code_candidates
                    if candidate.value.strip()
                ))
                code_labels: dict[str, str] = {}
                for candidate in row.product_code_candidates:
                    val = candidate.value.strip()
                    if val and val not in code_labels:
                        code_labels[val] = candidate.source_column

                if not code:
                    if len(candidates) == 1:
                        code = candidates[0]
                    elif len(candidates) > 1:
                        mpn_cand = next(
                            (c for c in candidates if any(k in code_labels.get(c, "").lower() for k in ("üretici", "uretici", "mfr", "manufacturer", "mpn"))),
                            None
                        )
                        code = mpn_cand or candidates[0]

                all_codes_list = [code] if code else []
                for c in candidates:
                    if c not in all_codes_list:
                        all_codes_list.append(c)

                for c in list(all_codes_list):
                    for sub_c in _split_multi_code(c):
                        if sub_c not in all_codes_list:
                            all_codes_list.append(sub_c)

                all_codes = tuple(clean_part_number(c) for c in all_codes_list if clean_part_number(c))
                if code:
                    code = clean_part_number(code)

                if not code and not all_codes:
                    continue

                qty_str = _cell_text(row.qty).strip()
                if qty_str.lower() == "nan":
                    qty_str = ""

                records.append(PartRecord(
                    part_number=code or (all_codes[0] if all_codes else ""),
                    description=row.value,
                    mounting=row.mounting,
                    reference=row.part,
                    material_type=row.material_type,
                    qty=qty_str,
                    package=row.package,
                    manufacturer=row.manufacturer,
                    source_file=erp_path.name,
                    source_sheet=sheet,
                    all_codes=all_codes,
                    code_labels=code_labels,
                    status=row.status,
                    source_row=row.source_row,
                ))

    if not records:
        first_name = erp_paths[0].name if erp_paths else "ERP dosyası"
        raise ValueError(f"{first_name}: başlık bulundu ancak ürün kodu içeren satır yok.")
    return records


def load_records(path: Path | list[Path] | str | list[str], kind: str) -> list[PartRecord]:
    return read_bom_workbook(path, kind=kind)


KNOWN_MANUFACTURERS: tuple[tuple[str, str, str], ...] = (
    ("samsung", "Samsung", "SS"),
    ("yageo", "Yageo", "YG"),
    ("murata", "Murata", "MT"),
    ("tdk", "TDK", "TK"),
    ("kemet", "Kemet", "KM"),
    ("royal ohm", "Royal Ohm", "RO"),
    ("royal", "Royal Ohm", "RO"),
    ("vishay", "Vishay", "VH"),
    ("panasonic", "Panasonic", "PS"),
    ("avx", "AVX", "AV"),
    ("bourns", "Bourns", "BO"),
    ("diodes inc.", "Diodes", "DI"),
    ("diodes inc", "Diodes", "DI"),
    ("diodes incorporated", "Diodes", "DI"),
    ("mdd", "MDD", "DD"),
    ("stmicroelectronics", "ST", "ST"),
    ("stmicro", "ST", "ST"),
    ("texas instruments", "TI", "TI"),
    ("on semiconductor", "On Semi", "ON"),
    ("onsemi", "On Semi", "ON"),
    ("infineon", "Infineon", "IN"),
    ("microchip", "Microchip", "MC"),
    ("nexperia", "Nexperia", "NP"),
    ("littelfuse", "Littelfuse", "LT"),
    ("rohm", "Rohm", "ROH"),
    ("taiyo yuden", "Taiyo Yuden", "ZY5"),
    ("taiyo", "Taiyo Yuden", "ZY5"),
    ("wch", "WCH", "WC"),
    ("monolithic power", "MPS", "MPS"),
    ("mps", "MPS", "MPS"),
    ("xlsemi", "XLSEMI", "XLS"),
    ("wuerth", "Wurth", "WU"),
    ("würth", "Wurth", "WU"),
    ("kls", "Kls", "KL"),
    ("molex", "Molex", "MO"),
    ("phoenix contact", "Phoenix", "PNX"),
    ("ttaf", "Ttaf", "TT"),
    ("jst", "JST", "JST"),
    ("amphenol", "Amphenol", "AM"),
    ("te connectivity", "TE Connectivity", "TC"),
    ("tyco electronics", "TE Connectivity", "TC"),
    ("tyco", "TE Connectivity", "TC"),
    ("fusheng", "FUET", "FT"),
    ("fuet", "FUET", "FT"),
    ("huaneng", "Huaneng", "HUA"),
    ("huawha", "Huaneng", "HUA"),
    ("hottech", "Hottech", "HO"),
    ("cui devices", "Same Sky", "SKY"),
    ("same sky", "Same Sky", "SKY"),
    ("cui", "Same Sky", "SKY"),
    ("yixinzy", "YIXINZY", "YIX"),
    ("epcos", "Epcos", "EP"),
    ("multicomp pro", "Multicomp Pro", "MCP"),
    ("multicomp", "Multicomp Pro", "MCP"),
    ("amtek", "Amtek", "AH"),
    ("wago", "Wago", "WA"),
    ("harting", "Harting", "HR"),
    ("hirose", "Hirose", "HIR"),
    ("samtec", "Samtec", "ZZ3"),
    ("raltron", "Raltron", "RA"),
    ("foryard", "Foryard", "FO"),
    ("panjit semiconductor", "Panjit", "PA"),
    ("panjit", "Panjit", "PA"),
    ("ezurio", "Ezurio", "EZU"),
    ("laird connectivity", "Ezurio", "EZU"),
    ("laird", "Ezurio", "EZU"),
    ("pulse electronics", "Pulse", "PLS"),
    ("pulse", "Pulse", "PLS"),
    ("chilisin electronics", "Pulse", "PLS"),
    ("chilisin elec", "Pulse", "PLS"),
    ("chilisin", "Pulse", "PLS"),
    ("sunlord", "Sunlord", "SLD"),
    ("shenzhen sunlord", "Sunlord", "SLD"),
    ("abracon", "Abracon", "ARC"),
    ("winbond", "Winbond", "WI"),
    ("silergy", "Silergy", "SLR"),
    ("3peak", "3PEAK", "PEA"),
    ("runic technology", "Runic Technology", "Z02"),
    ("runic", "Runic Technology", "Z02"),
    ("yangjie", "Yangjie", "YNJ"),
    ("omron", "Omron", "OM"),
    ("hongfa", "Hongfa", "HG"),
    ("song chuan", "Song Chuan", "SO"),
    ("simsukian", "SIMSUKIAN", "SMK"),
    ("connfly", "Connfly", "CF"),
    ("eemb", "Eemb", "EM"),
    ("stocko", "Stocko", "SC"),
    ("gaosong", "Gaosong", "GA"),
    ("hirose electric", "Hirose Electric", "HRE"),
    ("gct", "GCT", "ZZ6"),
    ("xunpu", "XUNPU", "XUN"),
    ("iriso", "IRISO", "IR"),
    ("tianli", "Tianli", "TL"),
    ("oupiin", "Oupiin", "OP"),
    ("on shore", "On Shore", "MIK"),
    ("ismak", "İsmak", "ISM"),
    ("i\u0307smak", "İsmak", "ISM"),
    ("core", "CORE", "COR"),
    ("dtsis", "DTSİS", "DTS"),
    ("dts", "DTSİS", "DTS"),
    ("mikrodev", "Mikrodev", "MIK"),
    ("enervon", "Enervon", "ENV"),
    ("isipark", "Isipark", "ISP"),
)

_CORPORATE_SUFFIX_RE = re.compile(
    r"\b(?:Inc\.?|Co\.?,\s*Ltd\.?|Co\.?\s*Ltd\.?|Ltd\.?|Corp\.?|Corporation|Cor\.?|Electronics?|Elec\.?|Elektronik|Semiconductor|Semi|Technologies|Technology|Connectors?|Components?|LLC|GmbH|ALT\s*\d+|ALT\d+)\b",
    flags=re.IGNORECASE,
)

_DISALLOWED_MFR_TERMS = {
    "diode", "diodes", "resistor", "resistors", "capacitor", "capacitors",
    "connector", "connectors", "inductor", "inductors", "relay", "relays",
    "switch", "switches", "fuse", "fuses", "transformer", "transformers",
    "taiwan", "china", "japan", "korea", "germany", "usa", "turkey", "europe", "asia",
    "on", "it", "at", "in", "to", "by", "of", "or", "as", "is", "an", "am",
    "if", "so", "no", "we", "the", "and", "top",
}


def _clean_mfr_term(term: str) -> str:
    cleaned = re.sub(r"[\s,.-]+$", "", term).strip()
    cleaned = re.sub(r"^[\s,.-]+", "", cleaned).strip()
    return re.sub(r"\s+", " ", cleaned)


def _build_manufacturer_registry(parsed: list[RuleEntry]) -> tuple[tuple[str, str, str], ...]:
    """Build dynamic universal manufacturer registry from rules.xlsx merged with curated aliases.

    Returns tuple of (search_term, display_name, erp_code) sorted by search_term length descending.
    """
    registry: dict[str, tuple[str, str, str]] = {}

    # 1. Curated aliases from KNOWN_MANUFACTURERS take precedence
    for kw, name, code in KNOWN_MANUFACTURERS:
        term_clean = kw.lower().strip()
        if term_clean and term_clean not in registry:
            registry[term_clean] = (term_clean, name, code)

    # 2. Extract dynamic entries from rules.xlsx
    for entry in parsed:
        if entry.attribute_name in ("Q", "Manufacturer") and entry.value and entry.value_description:
            code = entry.value.strip()
            raw_desc = entry.value_description.strip().rstrip(",").strip()
            if not code or not raw_desc:
                continue

            display_name = re.sub(r"\s+", " ", raw_desc)
            raw_lower = _clean_mfr_term(display_name.lower())
            no_parens = re.sub(r"\([^)]*\)", "", display_name).strip()
            stripped = _CORPORATE_SUFFIX_RE.sub("", no_parens).strip()
            stripped_lower = _clean_mfr_term(stripped.lower())

            for term in (raw_lower, stripped_lower):
                if not term or len(term) < 3:
                    continue
                if term in _DISALLOWED_MFR_TERMS:
                    continue
                if code.upper() == "DI" and term in ("diode", "diodes"):
                    continue
                if term not in registry:
                    registry[term] = (term, display_name, code)
                elif "alt" in registry[term][1].lower() and "alt" not in display_name.lower():
                    registry[term] = (term, display_name, code)

    # Sort manufacturer match entries by search term length descending
    return tuple(sorted(registry.values(), key=lambda item: len(item[0]), reverse=True))


_RULEBOOK_CACHE: OrderedDict[tuple[str, int, int], RuleBook] = OrderedDict()
_RULEBOOK_CACHE_LOCK = Lock()
_MAX_RULEBOOK_CACHE_ENTRIES = 8


def load_rulebook(path: Path | str, *, use_cache: bool = True) -> RuleBook:
    """Read every populated rule field from the combined materials dictionary."""
    p = Path(path)
    cache_key: tuple[str, int, int] | None = None
    if use_cache:
        try:
            st = p.stat()
            cache_key = (str(p.resolve()), st.st_mtime_ns, st.st_size)
            with _RULEBOOK_CACHE_LOCK:
                if cache_key in _RULEBOOK_CACHE:
                    _RULEBOOK_CACHE.move_to_end(cache_key)
                    return _RULEBOOK_CACHE[cache_key]
        except OSError:
            cache_key = None

    with pd.ExcelFile(p) as workbook:
        sheet = _find_rules_sheet(workbook.sheet_names)
        raw = pd.read_excel(workbook, sheet_name=sheet, header=None, dtype=object)
    header_index: int | None = None
    required_columns = {
        "material_type": {"malzemetipi"},
        "attribute_code": {"ozellikattribute", "attribute"},
        "attribute_name": {"ozellikaciklamasi", "attributeaciklamasi"},
        "value": {"value"},
        "value_description": {"valueaciklamasi"},
        "language": {"langu", "language"},
        "sort_order": {"siralamasortno", "sortno"},
        "prefix": {"prefix"},
        "suffix": {"suffix"},
    }
    column_indexes: dict[str, int] = {}
    # Sözlükte başlık satırı sabit satırda olmayabileceği için ilk bölüm taranır.
    for row_index in range(min(_MAX_SHEET_SCAN_ROWS, len(raw))):
        row = [_header_key(value) for value in raw.iloc[row_index].tolist()]
        detected = {
            field: next((i for i, name in enumerate(row) if name in aliases), None)
            for field, aliases in required_columns.items()
        }
        if all(index is not None for index in detected.values()):
            header_index = row_index
            column_indexes = {field: int(index) for field, index in detected.items()}
            break
    if header_index is None:
        raise ValueError(
            f"Kurallar dosyasının '{sheet}' sayfasında 9 kural sütununun tamamı bulunamadı."
        )

    parsed: list[RuleEntry] = []
    for row_tuple in raw.iloc[header_index + 1:].itertuples(index=False, name=None):
        values = {field: _cell_text(row_tuple[index]) for field, index in column_indexes.items()}
        if not any(values.values()):
            continue
        parsed.append(RuleEntry(**values))

    grouped: dict[str, dict[str, list[RuleEntry]]] = defaultdict(lambda: defaultdict(list))
    by_attribute: dict[str, list[RuleEntry]] = defaultdict(list)
    for entry in parsed:
        if entry.material_type and entry.attribute_name:
            attribute = _normalize_attribute(entry.attribute_name)
            grouped[_normalize_label(entry.material_type)][attribute].append(entry)
            by_attribute[attribute].append(entry)
    indexed = {
        material_type: {
            attribute: tuple(entries)
            for attribute, entries in attributes.items()
        }
        for material_type, attributes in grouped.items()
    }
    all_attributes = {name: tuple(entries) for name, entries in by_attribute.items()}
    rb = RuleBook(tuple(parsed), indexed, all_attributes, _build_manufacturer_registry(parsed))
    if use_cache and cache_key is not None:
        with _RULEBOOK_CACHE_LOCK:
            _RULEBOOK_CACHE[cache_key] = rb
            _RULEBOOK_CACHE.move_to_end(cache_key)
            while len(_RULEBOOK_CACHE) > _MAX_RULEBOOK_CACHE_ENTRIES:
                _RULEBOOK_CACHE.popitem(last=False)
    return rb


def validate_erp_rules(record: PartRecord, rulebook: RuleBook) -> list[str]:
    """Validate ERP mounting and recognized rule values for the inferred material type."""
    issues: list[str] = []
    material_type = _infer_material_type(record, rulebook)
    if material_type is None:
        issues.append("Malzeme tipi belirlenemedi; tipe bağlı sözlük kuralları doğrulanamadı")
        return issues

    rules = rulebook.by_type_attribute[material_type]
    mounting_entries = rules.get("mounting", ())
    declared = _resolve_rule_entry(record.mounting, mounting_entries)
    description_mount = _resolve_rule_entry(record.description, mounting_entries)
    if record.mounting.strip() and declared is None:
        issues.append(f"ERP TH/SMD değeri {material_type} sözlüğünde tanınmıyor")
    if declared and description_mount and _normalize_label(declared) != _normalize_label(description_mount):
        issues.append("TH/SMD ile Description montaj tipi çelişkisi")
    issues.extend(_validate_description_values(record.description, rules, rulebook, material_type))
    return issues


def write_comparison_report(rows: list[dict[str, str]], output_path: Path) -> None:
    """Write comparison report containing all components with severity-based coloring."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Karşılaştırma Raporu"
    sheet.append(OUTPUT_HEADERS)
    for cell in sheet[1]:
        cell.fill = PatternFill("solid", fgColor="173B32")
        cell.font = Font(color="FFFFFF", bold=True)
        cell.alignment = Alignment(vertical="center", wrap_text=True)

    red_fill = PatternFill("solid", fgColor="FCE8E6")     # Yanlış bilgi / hata için açık kırmızı
    yellow_fill = PatternFill("solid", fgColor="FFF2CC")  # Standart uyarı için açık sarı
    blue_fill = PatternFill("solid", fgColor="D9E1F2")    # Normalde girilmemesi gereken / montaj dışı satırlar için açık mavi

    for row in rows:
        sheet.append([row.get(header, "") for header in OUTPUT_HEADERS])
        current_row = sheet[sheet.max_row]
        durum = row.get("Durum", "UYGUN")
        issues_text = row.get("Hata/Uyarı Durumu", "")
        row_fill = None
        if durum == "HATA":
            row_fill = red_fill
        elif durum == "UYARI":
            if any(k in issues_text for k in ("Montaj Dışı", "ERP'ye Girilmez", "ERP Sarf Malzemesi", "Ham PCB", "Dummy")):
                row_fill = blue_fill
            else:
                row_fill = yellow_fill

        for cell in current_row:
            if row_fill:
                cell.fill = row_fill
            cell.alignment = Alignment(vertical="top", wrap_text=True)

    widths = (12, 28, 28, 14, 14, 32, 32, 16, 16, 32, 28, 28, 44)
    for index, width in enumerate(widths, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions
    sheet.row_dimensions[1].height = 28
    destination = Path(output_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    workbook.save(destination)
    workbook.close()


def _unique_records(records: list[PartRecord], kind: str = "customer") -> dict[str, PartRecord]:
    grouped: dict[str, list[PartRecord]] = defaultdict(list)
    no_code_count = 0
    dnp_statuses = {
        "NM", "N.M.", "NOT MOUNTED", "DNP", "NO POPULATE", "NC", "DO NOT POPULATE",
        "PROCESS: NM", "PROCESS:NM", "PROSES: NM", "PROSES:NM",
    }
    for record in records:
        is_dnp, _ = is_dnp_row(
            record.part_number,
            record.description,
            record.mounting,
            record.status,
            record.reference,
            record.qty,
        )
        stat_upper = (record.status or "").strip().upper()
        is_nm = (
            is_dnp
            or stat_upper in dnp_statuses
            or "NOT MOUNTED" in stat_upper
            or bool(re.search(r"\bNM\b", stat_upper))
        )
        if is_nm and (not record.status or (stat_upper not in dnp_statuses and not bool(re.search(r"\bNM\b", stat_upper)))):
            record = replace(record, status="DNP")

        if not record.part_number.strip():
            no_code_count += 1
            grouped[f"__NO_CODE_{no_code_count}__"].append(record)
        else:
            norm = _normalize_code(record.part_number)
            if is_nm:
                grouped[f"{norm}__NM"].append(record)
            else:
                grouped[norm].append(record)
    result: dict[str, PartRecord] = {}
    for normalized, group in grouped.items():
        descriptions = list(dict.fromkeys(item.description for item in group if item.description))
        mountings = list(dict.fromkeys(item.mounting for item in group if item.mounting))
        references = list(dict.fromkeys(item.reference for item in group if item.reference))
        material_types = list(dict.fromkeys(item.material_type for item in group if item.material_type))
        packages = list(dict.fromkeys(item.package for item in group if item.package))
        manufacturers = list(dict.fromkeys(item.manufacturer for item in group if item.manufacturer))

        # Per-row pre-validation: check Qty == len(refs) before grouping
        group_row_errors: list[str] = []
        for item in group:
            if item.row_errors:
                for err in item.row_errors:
                    if err not in group_row_errors:
                        group_row_errors.append(err)
            if _check_certain_non_assembly(item)[0]:
                continue
            if item.reference and item.qty:
                ref_tokens = [r.strip() for r in re.split(r"[,;|\s/]+", item.reference) if r.strip()]
                valid_refs = [
                    r for r in ref_tokens
                    if re.match(r"^(?:[A-Za-z0-9]+_)?[A-Za-z][A-Za-z0-9_]*$", r)
                ]
                refs = _split_refs(item.reference)
                ref_count = len(refs) if refs else len(valid_refs)
                if ref_count > 0:
                    try:
                        q_num = parse_numeric_qty(item.qty)
                        if q_num is not None and q_num.is_integer():
                            if q_num != ref_count and q_num != len(valid_refs) and q_num != len(ref_tokens):
                                q_disp = format_qty_value(q_num)
                                prefix = f"Satır {item.source_row}: " if item.source_row else ""
                                if kind == "customer":
                                    err_msg = f"{prefix}Müşteri Qty ile Referans sayısı uyumsuz (Qty: {q_disp}, Ref: {ref_count})"
                                else:
                                    err_msg = f"{prefix}ERP Qty ile Referans sayısı uyumsuz (ERP Qty: {q_disp}, ERP Ref: {ref_count} adet)"
                                if err_msg not in group_row_errors:
                                    group_row_errors.append(err_msg)
                    except (ValueError, TypeError):
                        pass

        total_qty = 0.0
        has_numeric_qty = False
        non_numeric_qtys = []
        for item in group:
            if item.qty:
                pq = parse_numeric_qty(item.qty)
                if pq is not None:
                    has_numeric_qty = True
                    total_qty += pq
                else:
                    non_numeric_qtys.append(item.qty)
        if has_numeric_qty:
            qty_str = format_qty_value(total_qty)
        elif non_numeric_qtys:
            qty_str = ", ".join(non_numeric_qtys)
        else:
            qty_str = ""

        is_duplicate = False
        if not normalized.startswith("__NO_CODE_") and not normalized.endswith("__NM") and len(group) > 1:
            has_any_ref = any(bool(item.reference.strip()) for item in group)
            if not has_any_ref:
                sources = {(item.source_file, item.source_sheet) for item in group}
                is_duplicate = len(sources) < len(group)
            else:
                all_refs = [_split_refs(item.reference) for item in group if item.reference]
                for i, ra in enumerate(all_refs):
                    for rb in all_refs[i + 1 :]:
                        if ra and rb and (ra & rb):
                            is_duplicate = True
                            break
                    if is_duplicate:
                        break

        # Source breakdown and combined references
        def _fmt_q(qty: object) -> str:
            if qty is None:
                return "1"
            qs = str(qty).strip()
            if not qs:
                return "1"
            pq = parse_numeric_qty(qs)
            if pq is not None:
                return format_qty_value(pq)
            return qs

        sources_map: dict[str, list[PartRecord]] = defaultdict(list)
        for item in group:
            src_label = f"{item.source_file} ({item.source_sheet})" if item.source_sheet else (item.source_file or "")
            sources_map[src_label].append(item)

        if len(sources_map) <= 1:
            # Single source file/sheet (or no file)
            if len(group) > 1 and any(item.source_row for item in group):
                source_breakdown = " + ".join(
                    f"Satır {item.source_row} ({_fmt_q(item.qty)} adet)"
                    if item.source_row else f"({_fmt_q(item.qty)} adet)"
                    for item in group
                )
            elif len(sources_map) == 1 and list(sources_map.keys())[0]:
                source_breakdown = list(sources_map.keys())[0]
            else:
                source_breakdown = ""
        else:
            # Multiple source files/sheets
            parts: list[str] = []
            for src, items in sources_map.items():
                if len(items) > 1 and any(it.source_row for it in items):
                    sub = " + ".join(
                        f"Satır {it.source_row} ({_fmt_q(it.qty)} adet)"
                        if it.source_row else f"({_fmt_q(it.qty)} adet)"
                        for it in items
                    )
                    parts.append(f"{src}: {sub}")
                else:
                    tot = 0.0
                    for it in items:
                        pq = parse_numeric_qty(it.qty) if it.qty else None
                        tot += pq if pq is not None else 1.0
                    parts.append(f"{src}: {format_qty_value(tot)} adet")
            source_breakdown = ", ".join(parts)

        all_refs_list: list[str] = []
        for item in group:
            for r in sorted(_split_refs(item.reference)):
                if r and r not in all_refs_list:
                    all_refs_list.append(r)
        combined_ref = ", ".join(all_refs_list) if all_refs_list else " | ".join(references)

        is_unmapped = any(item.unmapped_prefix for item in group)

        merged_all_codes = tuple(dict.fromkeys(c for item in group for c in item.all_codes if c))
        merged_code_labels = {k: v for item in group for k, v in item.code_labels.items()}
        merged_status = " | ".join(dict.fromkeys(item.status for item in group if item.status))

        result[normalized] = PartRecord(
            part_number=group[0].part_number,
            description=" | ".join(descriptions),
            mounting=" | ".join(mountings),
            reference=combined_ref,
            material_type=material_types[0] if len(material_types) == 1 else "",
            qty=qty_str,
            manufacturer=" | ".join(manufacturers),
            package=" | ".join(packages),
            duplicate=is_duplicate,
            source_file=", ".join(dict.fromkeys(item.source_file for item in group if item.source_file)),
            source_sheet=", ".join(dict.fromkeys(item.source_sheet for item in group if item.source_sheet)),
            source_breakdown=source_breakdown,
            unmapped_prefix=is_unmapped,
            all_codes=merged_all_codes,
            code_labels=merged_code_labels,
            status=merged_status,
            source_row=group[0].source_row,
            row_errors=tuple(group_row_errors),
        )
    return result


def _read_table_with_detected_header(path: Path, sheet_name: str | None) -> tuple[pd.DataFrame, dict[str, str]]:
    with pd.ExcelFile(path) as book:
        selected_sheet = sheet_name or _select_customer_sheet(path)
        sheet, header_row, raw_headers, detected, code_columns = _auto_layout(path, selected_sheet)
        frame = pd.read_excel(book, sheet_name=sheet, header=header_row, dtype=object)
        resolved: dict[str, str] = {}
        for role, col_idx in detected.items():
            if isinstance(col_idx, int) and col_idx < len(frame.columns):
                resolved[role] = str(frame.columns[col_idx])
        return frame, resolved


def _find_rules_sheet(sheet_names: list[str]) -> str:
    for name in sheet_names:
        if _header_key(name) == "birlestirilmis":
            return name
    for name in sheet_names:
        if "birlestirilmis" in _header_key(name):
            return name
    raise ValueError("Kurallar dosyasında 'BİRLEŞTİRİLMİŞ' sayfası bulunamadı.")


def _find_column(headers: dict[str, str], role: str) -> str | None:
    return headers.get(role)


def _header_field(header: str) -> str | None:
    key = _header_key(header)
    if key in {
        "partnumber", "manufacturerpartnumber", "mpn", "productcode", "urunkodu",
        "malzemekodu", "stokkodu", "ureticiparcakodu", "ureticikodu", "ordercode",
        "orderingcode", "sipariskodu", "tedarikcikodu", "libref", "libraryreference",
        "pn", "mfrpn", "mfrpartno", "mfrpartnumber", "partno", "itemcode", "catalogno",
        "kod", "code", "bilesenkodu", "partcode", "parcakodu", "malzemeno", "urunno",
    }:
        return "part_number"
    if key in {
        "part", "parts", "reference", "references", "ref", "refs", "refdes",
        "designator", "designators", "parca", "referans", "referanslar", "devreelemani",
        "sematikreferans", "locations", "location", "position", "positions", "eleman", "etiket",
        "dizgiyeri",
    }:
        return "reference"
    if key in {"malzemetipi", "materialtype", "componenttype", "parttype"}:
        return "material_type"
    if key in {
        "value", "customerdescription", "musterivalue", "deger", "val", "comment", "comments",
        "device", "tanim", "stokadi", "malzemeadi", "elemandegeri", "partname", "devicedescription",
    }:
        return "value"
    if key in {
        "description", "erpdescription", "aciklama", "aciklama1", "urunaciklamasi",
        "desc", "spec", "specification", "details",
    }:
        return "description"
    if key in {"thsmd", "mounting", "mountingtype", "montajtipi", "montaj", "montajsekli", "dizgitipi"}:
        return "mounting"
    if key in {
        "qty", "quantity", "adet", "miktar", "sayi", "count", "totalqty", "birimadet",
        "toplamadet", "parcaadedi", "amount", "pcs", "pieces", "sayisi", "adedi", "qtyboard",
    }:
        return "qty"
    if key in {
        "package", "footprint", "pcbfootprint", "packagecase", "case", "kilif", "paket",
        "size", "kasa", "boy", "govde",
    }:
        return "package"
    if key in {"manufacturer", "manufacture", "maker", "brand", "uretici", "marka", "vendor", "supplier"}:
        return "manufacturer"
    if key in {
        "status", "durum", "fitted", "placement", "variant", "dnp", "np", "dnpnp",
        "montajdurumu", "dizgidurumu", "dizim", "dizimdurumu", "populate", "population",
    }:
        return "status"
    return None


def _header_key(value: object) -> str:
    text = _cell_text(value).replace("ı", "i").replace("İ", "i").casefold()
    text = unicodedata.normalize("NFKD", text)
    return "".join(char for char in text if char.isalnum())


def _normalize_code(value: str) -> str:
    return normalize_code_key(value)


def _normalize_description(value: str) -> str:
    return " ".join(value.split()).casefold()


def _normalize_label(value: str) -> str:
    text = value.replace("ı", "i").replace("İ", "i").casefold()
    normalized = unicodedata.normalize("NFKD", text)
    return "".join(character for character in normalized if character.isalnum())


def _normalize_attribute(value: str) -> str:
    label = _normalize_label(value)
    if label == "mounting":
        return "mounting"
    if label.startswith("package"):
        return "package"
    if label.startswith("valu"):
        return "value"
    if label.startswith("serial"):
        return "serial"
    return label


def _cell_text(value: object) -> str:
    if value is None or pd.isna(value):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _resolve_rule_entry(text: str, entries: tuple[RuleEntry, ...]) -> str | None:
    """Resolve a display value or value code using only the selected type's rules."""
    normalized = _normalize_description(text).strip(" ,;:/")
    if not normalized:
        return None
    matches: list[RuleEntry] = []
    for entry in entries:
        for alias in (entry.value, entry.value_description):
            candidate = _normalize_description(alias).strip(" ,;:/")
            if candidate and normalized == candidate:
                matches.append(entry)
                break
    if len(matches) != 1:
        # Description alanı uzun metin olduğunda yalnız açıkça bulunan sözlük
        # açıklamasını kabul et; kısa kodları metin içinde arama.
        matches = [
            entry for entry in entries
            if entry.value_description
            and len(_normalize_description(entry.value_description).strip(" ,;:/")) >= 2
            and _contains_phrase(text, _entry_text(entry))
        ]
    if not matches:
        return None
    descriptions = list(dict.fromkeys(entry.value_description for entry in matches if entry.value_description))
    return descriptions[0] if len(descriptions) == 1 else None


def _entry_text(entry: RuleEntry) -> str:
    description = entry.value_description.strip().strip(" ,;:/")
    if _normalize_attribute(entry.attribute_name) == "tolerance":
        try:
            numeric_value = float(description)
        except ValueError:
            numeric_value = None
        if numeric_value is not None and 0 < numeric_value < 1:
            description = f"{numeric_value * 100:g}%"
    return description


def _contains_phrase(text: str, phrase: str) -> bool:
    """Match a normalized phrase without allowing it inside a larger word/value."""
    normalized_text = _normalize_description(text)
    normalized_phrase = _normalize_description(phrase).strip(" ,;:/")
    if not normalized_phrase:
        return False
    start = 0
    while (position := normalized_text.find(normalized_phrase, start)) >= 0:
        end = position + len(normalized_phrase)
        left_ok = position == 0 or not (normalized_text[position - 1].isalnum() or normalized_text[position - 1] in "-_")
        right_ok = end == len(normalized_text) or not (normalized_text[end].isalnum() or normalized_text[end] in "-_")
        if left_ok and right_ok:
            return True
        start = position + 1
    return False


def _infer_material_type(record: PartRecord, rulebook: RuleBook | None) -> str | None:
    by_type = rulebook.by_type_attribute if rulebook is not None else None

    # Part/Ref designator prefixes give a deterministic class for common BOM items.
    reference_map = {
        "c": "cap", "r": "res", "l": "ind", "d": "dio", "fb": "fer",
        "f": "fus", "j": "con", "led": "led", "sw": "swt", "x": "cry",
        "y": "cry", "ls": "spk", "spk": "spk", "bz": "buz", "mic": "mic",
        "pcb": "pcb", "vr": "var", "rv": "var", "var": "var",
        "ds": "dsp", "dsp": "dsp", "rt": "res", "ts": "spr",
        "q": "tra", "ld": "led", "s": "swt",
        "cbl": "cbl", "cable": "cbl",
        "rp": "res", "tft": "dsp", "spc": "mknk", "bant": "sarf",
        "p": "con", "rl": "rel", "k": "rel", "hs": "con", "mk": "sarf",
        "br": "dio", "csn": "cap", "rsn": "res",
    }

    explicit = _normalize_label(record.material_type)
    if explicit and (explicit in by_type if by_type is not None else True):
        return explicit

    ref_clean = _normalize_label(record.reference)
    if ref_clean and (ref_clean in by_type if by_type is not None else ref_clean in reference_map.values()):
        return ref_clean

    desc_clean = record.description.casefold()
    ref_lower = record.reference.casefold()

    if "lehim" in ref_lower or "lehim" in desc_clean:
        if by_type is None or "sarf" in by_type:
            return "sarf"

    if "stm32" in desc_clean or "stm32" in record.part_number.casefold():
        if by_type is None or "mcu" in by_type:
            return "mcu"

    if "voltage regulator" in desc_clean or "regulator" in desc_clean:
        if by_type is None or "icr" in by_type:
            return "icr"

    if "humidity sensor" in desc_clean or "shtc3" in desc_clean:
        if by_type is None or "isl" in by_type:
            return "isl"

    if "makaron" in desc_clean or "makaron" in ref_lower:
        if by_type is None or "sarf" in by_type:
            return "sarf"

    if "display board" in desc_clean or "displayboard" in desc_clean or "display board" in ref_lower:
        if by_type is not None and "ymml" in by_type:
            return "ymml"
        if by_type is None or "pcb" in by_type:
            return "pcb"

    if "coil:" in desc_clean or "relay" in desc_clean or "röle" in desc_clean or "role" in desc_clean:
        if by_type is None or "rel" in by_type:
            return "rel"

    if "opto" in desc_clean or "ltv-" in desc_clean or "isp817" in desc_clean or "pc817" in desc_clean:
        if by_type is None or "opt" in by_type:
            return "opt"

    if "konnektör" in desc_clean or "connector" in desc_clean or "terminal block" in desc_clean or "modular jack" in desc_clean:
        if by_type is None or "con" in by_type:
            return "con"

    if "ac/dc converter" in desc_clean or "ac/dc" in desc_clean or "tny" in desc_clean or "tny" in record.part_number.casefold():
        if by_type is None or "icr" in by_type:
            return "icr"

    if "bridge" in desc_clean or "köprü" in desc_clean or "sdip-4l" in desc_clean:
        if by_type is None or "dio" in by_type:
            return "dio"

    inferred: set[str] = set()
    for segment in re.split(r"[,;|]", record.reference.upper()):
        seg_clean = segment.strip()
        if not seg_clean:
            continue
        _, base_ref, comp_type = _ref_base_component(seg_clean)
        if not comp_type and not base_ref:
            continue
        ct = comp_type.casefold() if comp_type else ""
        candidate = reference_map.get(ct)
        if not candidate and base_ref:
            candidate = reference_map.get(base_ref.casefold())
        if not candidate and ct:
            if ct.startswith("r") and not ct.startswith(("rl", "rv", "rp", "rt")):
                candidate = "res"
            elif ct.startswith("c") and not ct.startswith(("cbl", "csn")):
                candidate = "cap"
            elif ct.startswith("d") or ct.startswith("br") or ct.startswith("zd"):
                candidate = "dio"
            elif ct.startswith("l"):
                candidate = "ind"
            elif ct.startswith("j") or ct.startswith("p"):
                candidate = "con"
        if candidate and (by_type is None or candidate in by_type):
            inferred.add(candidate)
    if len(inferred) == 1:
        return next(iter(inferred))

    if rulebook is None:
        return None

    # Ambiguous reference designators (for example Q3) are resolved only by a
    # unique type-specific Value/Type term present in the ERP description.
    scores: dict[str, int] = defaultdict(int)
    for material_type, attributes in rulebook.by_type_attribute.items():
        for attribute, entries in attributes.items():
            if attribute not in {"value", "type"}:
                continue
            for entry in entries:
                phrase = _entry_text(entry)
                if len(phrase) >= 3 and (
                    _contains_phrase(record.description, phrase)
                    or _contains_phrase(record.part_number, phrase)
                ):
                    scores[material_type] += len(phrase)
    if not scores:
        return None
    best_score = max(scores.values())
    winners = [material_type for material_type, score in scores.items() if score == best_score]
    return winners[0] if len(winners) == 1 else None


def _validate_description_values(
    description: str,
    typed_rules: dict[str, tuple[RuleEntry, ...]],
    rulebook: RuleBook,
    material_type: str,
) -> list[str]:
    """Flag recognized dictionary terms that are not allowed for this material type."""
    findings: list[str] = []
    matched_for_order: list[tuple[int, float, str]] = []
    valid_type_phrases = {
        _normalize_description(_entry_text(entry))
        for entries in typed_rules.values()
        for entry in entries
        if _entry_text(entry)
    }

    # Only validate attributes that this material type defines (excluding mounting and manufacturer Q)
    for attribute, allowed in typed_rules.items():
        if attribute in {"mounting", "q"}:
            continue
        all_entries = rulebook.by_attribute.get(attribute, ())
        detected = [
            entry for entry in all_entries
            if len(_entry_text(entry)) >= 3 and _contains_phrase(description, _entry_text(entry))
        ]
        if not detected:
            continue
        allowed_phrases = {_normalize_description(_entry_text(entry)) for entry in allowed}
        invalid = [
            entry for entry in detected
            if _normalize_description(_entry_text(entry)) not in allowed_phrases
        ]
        if invalid:
            invalid = [
                entry for entry in invalid
                if _normalize_description(_entry_text(entry)) not in valid_type_phrases
            ]
        if invalid:
            example = invalid[0]
            sample = list(dict.fromkeys(_entry_text(entry) for entry in invalid))[:3]
            findings.append(
                f"Description sözlük uyumsuzluğu ({material_type}/"
                f"{example.attribute_name}, attribute {example.attribute_code}): "
                + ", ".join(sample)
            )

    # Sıralama kontrolü: yalnızca bu malzeme tipinin kendi attribute'ları
    for attribute, entries in typed_rules.items():
        if attribute == "mounting":
            continue
        for entry in entries:
            phrase = _entry_text(entry)
            if len(phrase) < 3 or not _contains_phrase(description, phrase):
                continue
            try:
                sort_order = float(entry.sort_order)
            except ValueError:
                continue
            position = _normalize_description(description).find(_normalize_description(phrase))
            if position >= 0:
                matched_for_order.append((position, sort_order, attribute))

    matched_for_order.sort()
    sort_orders = [item[1] for item in matched_for_order]
    if any(later < earlier for earlier, later in zip(sort_orders, sort_orders[1:])):
        findings.append("Description içindeki özellik sırası sözlük SORTNO sırasıyla uyuşmuyor")
    return findings

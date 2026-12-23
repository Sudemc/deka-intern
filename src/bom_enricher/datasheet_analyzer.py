"""Datasheet PDF analysis and ERP property mapping engine."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from decimal import Decimal
import io
from pathlib import Path
import re
from threading import Lock
import unicodedata
from typing import Any, BinaryIO
import weakref

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from pypdf import PdfReader

from bom_enricher.canonical_rules import (
    apply_zero_pad,
    build_dictionary_gap_report,
    get_canonical_mfr_aliases,
    get_serial_counter_value,
    load_canonical_overrides,
    recover_blank_rule_value,
)
from bom_enricher.comparison import (
    KNOWN_MANUFACTURERS,
    RuleBook,
    RuleEntry,
    _normalize_label,
    _normalize_attribute,
    load_rulebook,
)
from bom_enricher.component_store import same_mpn
from bom_enricher.pdf_renderer import select_and_render_pages
from bom_enricher.vision_client import VisionLLMClient, select_relevant_text_window
from bom_enricher.semantic_parser import (
    _extract_capacitance,
    _extract_resistance,
    _extract_inductance,
    _extract_voltage,
    _extract_tolerance,
    _extract_package,
    _normalize_mega,
    _format_cap,
    _format_res,
    _format_ind,
)

_EXCEL_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _sanitize_excel_cell(value: Any) -> Any:
    """Strip XML-illegal characters, cap length, and neutralize Excel formula injection (CWE-1236)."""
    if value is None or isinstance(value, (int, float, bool)):
        return value
    s = str(value)
    s = ILLEGAL_CHARACTERS_RE.sub("", s)
    if len(s) > 32767:
        s = s[:32764] + "..."
    stripped = s.lstrip()
    if stripped and stripped[0] in _EXCEL_FORMULA_PREFIXES:
        s = "'" + s
    return s


def _parse_power_watts(text: str) -> float | None:
    """Parse wattage string (e.g. '1/10W', '2W', '250mW', '0.125W') into Watts."""
    if not text:
        return None
    s = text.strip().replace(",", ".")
    m_frac = re.search(r"\b(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)\s*(mw|w)\b", s, re.I)
    if m_frac:
        num, den, unit = float(m_frac.group(1)), float(m_frac.group(2)), m_frac.group(3).lower()
        if den == 0:
            return None
        val = num / den
        return val / 1000.0 if unit == "mw" else val
    m_dec = re.search(r"(?<![/\d.])(\d+(?:\.\d+)?)\s*(mw|w)\b", s, re.I)
    if m_dec:
        val, unit = float(m_dec.group(1)), m_dec.group(2).lower()
        return val / 1000.0 if unit == "mw" else val
    return None


def _parse_current_amps(text: str) -> float | None:
    """Parse current string (e.g. '500mA', '0.5A', '3A', '250uA') into Amperes."""
    if not text:
        return None
    s = text.strip().replace(",", ".").replace("µ", "u").replace("μ", "u")
    m = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(ua|ma|a)\b", s, re.I)
    if not m:
        return None
    val, unit = float(m.group(1)), m.group(2).lower()
    if unit == "ma":
        return val / 1000.0
    if unit == "ua":
        return val / 1_000_000.0
    return val


def _parse_voltage_volts(text: str) -> float | None:
    """Parse voltage string (e.g. '3.3V', '20VAC', '1kV', '500mV') into Volts."""
    if not text:
        return None
    s = text.strip().replace(",", ".")
    m = re.search(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(kv|mv|vac|vdc|vrms|v)\b", s, re.I)
    if not m:
        return None
    val, unit = float(m.group(1)), m.group(2).lower()
    if unit == "kv":
        return val * 1000.0
    if unit == "mv":
        return val / 1000.0
    return val

PARASITIC_RESISTANCE_RE = (
    r"\b(?:(?:coil|contact|thermal|junction|insulation|equivalent\s+series|esr|dc|dcr|series|lead|conductor|winding|ground)\s+resistance"
    r"|(?:esr|dcr)\b(?:\s*[:=]|\s*\([a-z]+\))?\s*[\d.<≤]+)"
)
PARASITIC_CAPACITANCE_RE = r"\b(?:load|shunt|junction|stray|parasitic|input|output|coupling|feedthrough|case)\s+capacitance\b"


def _extract_frequency_hz(text: str) -> float | None:
    """Extract frequency in Hertz from a string or part number."""
    if not text:
        return None
    # 0. 32.768kHz watch crystal check (universal standard tuning fork)
    if "32.768" in text or "32768" in text or ".327" in text:
        return 32768.0

    # 1. Standard number + unit (GHz, MHz, kHz, Hz)
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(ghz|mhz|khz|hz|m(?![a-z])|k(?![a-z]))\b", text, re.IGNORECASE)
    if m:
        val_str, unit = m.groups()
        val = float(val_str.replace(",", "."))
        unit_lower = unit.lower()
        if unit_lower == "ghz":
            return val * 1e9
        elif unit_lower in ("mhz", "m"):
            return val * 1e6
        elif unit_lower in ("khz", "k"):
            return val * 1e3
        return val

    # 2. Part number encoded frequencies
    if "32768" in text or ".327" in text:
        return 32768.0

    # ECS-xxx: ECS-80 (8MHz), ECS-163.84 (16.384MHz), ECS-240 (24MHz), ECS-270 (27MHz), ECS-271.2 (27.12MHz)
    m_ecs = re.search(r"ECS-(?:\.327|(\d+(?:\.\d+)?))", text, re.IGNORECASE)
    if m_ecs:
        if ".327" in text:
            return 32768.0
        val = float(m_ecs.group(1))
        if val in (80, 80.0):
            return 8000000.0
        elif val in (240, 240.0):
            return 24000000.0
        elif val in (270, 270.0):
            return 27000000.0
        elif val in (271.2,):
            return 27120000.0
        elif val in (163.84,):
            return 16384000.0
        elif val < 100:
            return val * 1e6

    # Murata: CSTNE8M00 (8MHz), CSTCR4M00 / CSTLS4M00 (4MHz), XRCGB16M000 (16MHz), XRCGB24M000 (24MHz), XRCGB25M000 (25MHz)
    m_mt = re.search(r"(\d+)M(\d{2,3})", text, re.IGNORECASE)
    if m_mt:
        whole, frac = m_mt.groups()
        return (float(whole) + float(f"0.{frac}")) * 1e6

    # Kyocera: CX3225GA20000 (20MHz), CX2016SA32000 (32MHz)
    m_kyo = re.search(r"CX\d{4}[A-Z]{2}(\d{5})", text, re.IGNORECASE)
    if m_kyo:
        return float(m_kyo.group(1)) * 1e3

    # Generic hyphenated or spaced frequency: -8.000-, -12.000-, -16.000-, -24.0000, -25.000-, -40.000-
    m_gen = re.search(r"[- ](\d{1,3}\.\d{3,4})", text)
    if m_gen:
        val = float(m_gen.group(1))
        if val < 100.0:
            return val * 1e6

    # TXC 8Y39... (39MHz)
    if text.startswith("8Y39"):
        return 39000000.0
    # Diodes FW40... (40MHz)
    if "FW40" in text:
        return 40000000.0
    # JYJE 12000... (12MHz)
    if "12000" in text:
        return 12000000.0

    return None


_DEFAULT_RULEBOOK: RuleBook | None = None
_DEFAULT_RULEBOOK_SIG: tuple[int, int] | None = None
_DEFAULT_RULEBOOK_LOCK = Lock()


def get_default_rulebook() -> RuleBook | None:
    """Load and cache default rulebook from data/rules.xlsx, reloading if modified on disk."""
    global _DEFAULT_RULEBOOK, _DEFAULT_RULEBOOK_SIG
    rules_path = Path(__file__).resolve().parents[2] / "data" / "rules.xlsx"
    if not rules_path.exists():
        return None
    try:
        st = rules_path.stat()
        sig = (st.st_mtime_ns, st.st_size)
    except OSError:
        return _DEFAULT_RULEBOOK
    with _DEFAULT_RULEBOOK_LOCK:
        if _DEFAULT_RULEBOOK is None or _DEFAULT_RULEBOOK_SIG != sig:
            try:
                _DEFAULT_RULEBOOK = load_rulebook(rules_path)
                _DEFAULT_RULEBOOK_SIG = sig
            except Exception:
                return _DEFAULT_RULEBOOK
        return _DEFAULT_RULEBOOK


@dataclass
class ArbitrationEvent:
    attribute: str
    regex_val: Any
    llm_val: Any
    final_val: Any
    reason: str
    source: str


@dataclass
class PropertyMapping:
    """Mapping of a single electrical/physical property to an ERP dictionary attribute."""
    attribute_name: str
    sort_no: float
    extracted_value: str
    matched_erp_value: str
    erp_code: str
    prefix: str = ""
    status: str = "TAM EŞLEŞTİ"  # "TAM EŞLEŞTİ", "YAKIN EŞLEŞTİ", "SÖZLÜKTE YOK"
    code_offset: int | None = None  # Insertion position for unmapped slots, including hidden padding.


@dataclass
class DatasheetAnalysisResult:
    """Full analysis result for a single component datasheet."""
    filename: str
    part_number: str
    material_type: str                  # e.g. "CAP"
    material_type_name: str             # e.g. "Kapasitör (CAP)"
    inferred_mounting: str              # e.g. "SMD"
    confidence: float                   # 0.0 - 1.0
    suggested_description: str          # e.g. "SMD 0805 Package, 100nF, %10, 50V, X7R, Samsung"
    rich_description: str = ""          # e.g. "RF Board Antenna, WiFi, 50mm MHF Cable, TE Connectivity"
    suggested_erp_code: str = ""        # e.g. "CAPSS31003KD4X7R-SA"
    properties: list[PropertyMapping] = field(default_factory=list)
    raw_specs: dict[str, Any] = field(default_factory=dict)
    page_count: int = 1
    analyzed_pages: list[int] = field(default_factory=list)
    summary_text: str = ""
    error: str | None = None
    is_catalog: bool = False
    detected_part_numbers: list[str] = field(default_factory=list)
    analysis_method: str = "deterministic_text"
    llm_status: str = "standby"
    llm_trace: list[dict[str, Any]] = field(default_factory=list)
    llm_specs: dict[str, Any] = field(default_factory=dict)
    regex_specs: dict[str, Any] = field(default_factory=dict)
    is_verified: bool = False
    resolution_source: str = ""
    datasheet_url: str = ""
    suggested_erp_template: str = ""
    dictionary_gaps: list[dict[str, str]] = field(default_factory=list)
    is_sibling_family: bool = False
    datasheet_research: dict[str, Any] = field(default_factory=dict)

    @property
    def erp_issue(self) -> str:
        if self.error:
            return self.error
        if self.is_catalog:
            return "Katalog dokümanı — tam ürün kodunu seçin"
        if self.is_sibling_family:
            return "Benzer varyant bulundu — hedef ürünün doğrulanması gerekli"
        if self.datasheet_research and self.datasheet_research.get("status") != "verified":
            return "Üretici datasheet doğrulaması tamamlanamadı"
        if self.material_type == "BİLİNMİYOR" or self.suggested_erp_code.strip() in ("", "—"):
            return "ERP kodu bulunamadı"
        if self.dictionary_gaps:
            return f"Yeni Sözlük Tanımı Gerekli ({self.suggested_erp_template or self.suggested_erp_code})"
        if "0XX" in self.suggested_erp_code:
            return "ERP sayaç numarası gerekli"
        missing = [p.attribute_name for p in self.properties if p.status == "BULUNAMADI"]
        if missing:
            return "Eksik özellikler: " + ", ".join(missing)
        if not self.is_verified and is_critical_spec_missing(self.material_type, self.raw_specs, strict=True):
            return "Kritik teknik özellikler eksik"
        return ""

    @property
    def erp_status(self) -> str:
        return self.erp_issue or ("Onaylı" if self.is_verified else "Öneri — doğrulama gerekli")

    def to_dict(self) -> dict[str, Any]:
        return {
            "erp_status": self.erp_status,
            "erp_complete": not self.erp_issue,
            "filename": self.filename,
            "part_number": self.part_number,
            "material_type": self.material_type,
            "material_type_name": self.material_type_name,
            "inferred_mounting": self.inferred_mounting,
            "confidence": round(self.confidence, 2),
            "suggested_description": self.suggested_description,
            "rich_description": self.rich_description or self.suggested_description,
            "suggested_erp_code": self.suggested_erp_code,
            "suggested_erp_template": self.suggested_erp_template or self.suggested_erp_code,
            "dictionary_gaps": self.dictionary_gaps,
            "erp_code": self.suggested_erp_code,
            "page_count": self.page_count,
            "analyzed_pages": self.analyzed_pages,
            "summary_text": self.summary_text,
            "error": self.error,
            "is_catalog": self.is_catalog,
            "is_sibling_family": self.is_sibling_family,
            "datasheet_research": self.datasheet_research,
            "detected_part_numbers": self.detected_part_numbers,
            "analysis_method": self.analysis_method,
            "llm_status": self.llm_status,
            "llm_trace": self.llm_trace,
            "llm_specs": self.llm_specs,
            "regex_specs": self.regex_specs,
            "is_verified": self.is_verified,
            "resolution_source": self.resolution_source or self.analysis_method,
            "datasheet_url": self.datasheet_url,
            "properties": [
                {
                    "attribute_name": p.attribute_name,
                    "sort_no": p.sort_no,
                    "extracted_value": p.extracted_value,
                    "matched_erp_value": p.matched_erp_value,
                    "erp_code": p.erp_code,
                    "prefix": p.prefix,
                    "status": p.status,
                }
                for p in self.properties
            ],
            "raw_specs": {
                k: str(v) if isinstance(v, Decimal) else v
                for k, v in self.raw_specs.items()
            },
            "specs": {
                k: str(v) if isinstance(v, Decimal) else v
                for k, v in self.raw_specs.items()
            },
        }


MATERIAL_TYPE_NAMES = {
    # Pasif Bileşenler
    "RES": "Direnç (RES)",
    "CAP": "Kapasitör (CAP)",
    "IND": "Bobin / İndüktör (IND)",
    "POT": "Potansiyometre (POT)",
    "FER": "Ferrit Boncuk (FER)",
    "TER": "Termistör (TER)",
    "VAR": "Varistör (VAR)",
    "FUS": "Sigorta (FUS)",
    "CRY": "Kristal / Osilatör (CRY)",
    "FLT": "Filtre (FLT)",
    # Yarı İletkenler & Aktif Bileşenler
    "DIO": "Diyot (DIO)",
    "FET": "MOSFET / FET",
    "TRA": "Transistör (TRA)",
    "TRI": "Triyak (TRI)",
    "SCR": "Tristör (SCR)",
    "LED": "LED",
    "OPT": "Optokuplör (OPT)",
    # Entegre Devreler (IC)
    "ICR": "Voltaj Regülatörü / LDO (ICR)",
    "ICS": "SMPS / Güç Entegresi (ICS)",
    "MCU": "Mikrodenetleyici (MCU)",
    "AMP": "Amplifikatör / Op-Amp (AMP)",
    "ICL": "Mantık Entegresi / Logic (ICL)",
    "ICM": "Bellek Entegresi / Memory (ICM)",
    "ICC": "Haberleşme Entegresi (ICC)",
    "ICD": "Sürücü Entegre (ICD)",
    "ICB": "Batarya Yönetim Entegresi (ICB)",
    # Elektromekanik & Bağlantı
    "CON": "Konnektör (CON)",
    "TRM": "Terminal / Klemens (TRM)",
    "SWT": "Anahtar / Switch (SWT)",
    "REL": "Röle (REL)",
    "BUZ": "Buzzer (BUZ)",
    "SPK": "Hoparlör (SPK)",
    "MIC": "Mikrofon (MIC)",
    "TRF": "Trafo (TRF)",
    "DSP": "Ekran / Display (DSP)",
    "ADP": "Adaptör (ADP)",
    "ENC": "Enkoder (ENC)",
    "LDR": "Foto Direnç (LDR)",
    "BAH": "Pil Yuvası (BAH)",
    "CBL": "Kablo (CBL)",
    "PCB": "Baskı Devre Kartı (PCB)",
    "SGT": "Soğutucu (SGT)",
    "ANT": "Anten (ANT)",
    "JMP": "Jumper (JMP)",
    "SHI": "Shield / Koruma (SHI)",
    "SPR": "Yay / Spring (SPR)",
    "FLM": "Flash Bellek (FLM)",
    "BİLİNMİYOR": "Bilinmiyor",
}


NORMALIZE_VLM_TYPE = {
    "DIODE": "DIO",
    "TRANSISTOR": "TRA",
    "TRANS": "TRA",
    "BJT": "TRA",
    "MOSFET": "FET",
    "CONNECTOR": "CON",
    "INDUCTOR": "IND",
    "RESISTOR": "RES",
    "CAPACITOR": "CAP",
    "BATTERY": "BAH",
    "BUZZER": "BUZ",
    "VARISTOR": "VAR",
    "ANTENNA": "ANT",
    "IC": "ICS",
    "SMPS": "ICS",
    "REGULATOR": "ICR",
    "LDO": "ICR",
    "MICROCONTROLLER": "MCU",
    "OPTOCOUPLER": "OPT",
    "PHOTOCOUPLER": "OPT",
    "RELAY": "REL",
    "SWITCH": "SWT",
    "FUSE": "FUS",
    "CRYSTAL": "CRY",
    "OSCILLATOR": "CRY",
    "OSC": "CRY",
    "THERMISTOR": "TER",
    "NTC": "TER",
    "PTC": "TER",
    "FERRITE": "FER",
    "TRANSFORMER": "TRF",
    "DISPLAY": "DSP",
    "ADAPTER": "ADP",
    "TRIAC": "TRI",
    "THYRISTOR": "SCR",
    "AMPLIFIER": "AMP",
    "OPAMP": "AMP",
    "OP-AMP": "AMP",
    "TRANSCEIVER": "ICC",
    "SENSOR": "ICC",
    "MEMORY": "ICM",
    "EEPROM": "ICM",
    "FLASH": "ICM",
    "LOGIC": "ICL",
    "DRIVER": "ICD",
    "POTENTIOMETER": "POT",
}


# Curated manufacturer aliases list (imported from comparison)
KNOWN_MANUFACTURERS = list(KNOWN_MANUFACTURERS)

UNICODE_DASH_PATTERN = re.compile(r"[\u2212\u2010\u2011\u2012\u2013\u2014\u00ad]")


def extract_pdf_data(stream_or_path: BinaryIO | bytes | Path, part_number: str | None = None) -> tuple[str, int, list[int]]:
    """Extract informative text from a PDF, intelligently filtering long documents."""
    should_close = False
    if isinstance(stream_or_path, (bytes, bytearray)):
        if not stream_or_path:
            return "", 0, []
        stream = io.BytesIO(stream_or_path)
    elif isinstance(stream_or_path, Path):
        stream = open(stream_or_path, "rb")
        should_close = True
    else:
        stream = stream_or_path

    try:
        reader = PdfReader(stream)
        total_pages = len(reader.pages)
        if total_pages == 0:
            return "", 0, []

        # If small PDF (<= 15 pages), read all pages
        cached_raw_pages: dict[int, str] = {}
        if total_pages <= 15:
            pages_to_read = list(range(total_pages))
        else:
            # Prioritize key pages: always pages 0 and 1 (cover & main specifications); cap scan at 50 pages
            pages_set = {0, 1}
            pn_clean = re.sub(r"[^A-Za-z0-9]", "", part_number or "").casefold()
            keywords = (
                "ordering", "part number", "specifications", "electrical", "ratings",
                "absolute maximum", "dimension", "package", "characteristics", "marking",
                "features", "description", "table", "typical", "standard", "selection guide",
                "pin configuration", "terminal", "connection", "cable", "wire", "drawing",
                "mechanical", "outline", "schematic", "application", "input", "output", "diagram"
            )
            max_scan = min(total_pages, 50)
            for i in range(max_scan):
                if len(pages_set) >= 20:
                    break
                try:
                    raw_text = reader.pages[i].extract_text() or ""
                    cached_raw_pages[i] = raw_text
                    page_text = UNICODE_DASH_PATTERN.sub("-", raw_text)
                except Exception:
                    continue
                text_lower = page_text.casefold()
                if pn_clean and pn_clean in re.sub(r"[^A-Za-z0-9]", "", text_lower):
                    pages_set.add(i)
                elif any(k in text_lower for k in keywords):
                    pages_set.add(i)

            pages_to_read = sorted(pages_set)[:16]

        extracted_parts = []
        analyzed_pages = []
        for idx in pages_to_read:
            try:
                page_txt = cached_raw_pages.get(idx)
                if page_txt is None:
                    page_txt = reader.pages[idx].extract_text()
                if page_txt:
                    # Normalize Unicode characters, dashes, line breaks, and strip XML-illegal control bytes
                    clean_txt = unicodedata.normalize("NFKC", page_txt).replace("\r\n", "\n").replace("\r", "\n")
                    clean_txt = UNICODE_DASH_PATTERN.sub("-", clean_txt)
                    clean_txt = ILLEGAL_CHARACTERS_RE.sub("", clean_txt)
                    extracted_parts.append(f"--- PAGE {idx + 1} ---\n" + clean_txt)
                    analyzed_pages.append(idx + 1)
            except Exception:
                continue

        return "\n\n".join(extracted_parts), total_pages, analyzed_pages
    finally:
        if should_close:
            try:
                stream.close()
            except Exception:
                pass


def is_catalog_document_name(name: str) -> bool:
    """Return True if the name/code indicates a general catalog or document rather than a specific MPN."""
    if not name:
        return False
    clean = re.sub(r"\.pdf$", "", name, flags=re.I).strip().upper()

    # 0. Generic upload, media, or scratch file names (e.g. media_1792570576636_17351353, upload_1234, datasheet, untitled)
    if re.match(r"^(?:MEDIA|UPLOAD|FILE|DOC|DOCUMENT|DATASHEET|TEMP|TMP|BLOB|DOWNLOAD|SCAN|UNTITLED)[-_0-9A-F]*$", clean, flags=re.I):
        return True

    # 1. Distributor document prefixes/patterns
    # e.g. PYU-RC_51_ROHS_P, PYU-RC_GROUP_51_ROHS_L, DOC-1234, DS-001, DATASHEET_V1
    if re.match(r"^(?:PYU|DOC|DS|CATALOG|DATASHEET|SPEC|MANUAL)[-_]", clean):
        return True

    # 2. Distributor numeric document IDs (e.g. 6-8 digit PDF codes from DigiKey/Mouser)
    if re.fullmatch(r"\d{6,8}", clean):
        # Real manufacturer numeric part numbers (e.g. Molex 39xxxxxx, 22xxxxxx, 10xxxxxx, 43xxxxxx) are specific MPNs, not catalog documents
        if re.match(r"^(?:39|22|10|43)\d{6}$", clean):
            return False
        return True

    # 3. Contains series/catalog indicator keywords
    catalog_keywords = {
        "GROUP", "ROHS", "SERIES", "FAMILY", "CATALOG", "OVERVIEW",
        "GENERAL", "SELECTION", "GUIDE", "DATASHEET", "SPECIFICATION",
        "SUMMARY", "BROCHURE",
    }
    tokens = {t for t in re.split(r"[-_\s.]+", clean) if t}
    if tokens & catalog_keywords:
        return True

    # 4. Standalone series or package prefix without ordering code
    # e.g. "RC", "RC0805", "CC0805", "CL21", "GRM18", "0805", "0603"
    if re.fullmatch(r"(?:RC|CC|AC|CL|GRM|CGA)?\d{4}", clean):
        return True
    if clean in ("RC", "CC", "AC", "CL", "GRM", "CGA", "RESISTOR", "CAPACITOR"):
        return True

    return False


def is_automotive_qualified(part_number: str, text: str) -> bool:
    """Determine if a component is truly Automotive AEC-Q200 qualified.

    Avoids false positives from footnotes, testing standards, or cross-references
    (e.g., Yageo RC series mentioning AC series or AEC-Q200 test methods).
    """
    pn_clean = part_number.strip().upper()

    # Explicit General Purpose series prefixes -> NEVER automotive
    if pn_clean.startswith("RC") or pn_clean.startswith("PYU-RC") or pn_clean.startswith("GRM"):
        return False

    # Explicit Automotive series prefixes (Yageo AC/AT/AF, Murata GCM/GRT, TDK CGA, Wurth 784...)
    if re.match(r"^(?:AC|GCM|GRT|CGA|AT|AF|784)\d", pn_clean):
        return True

    text_lower = text.casefold()

    # Check title / first 1500 chars for explicit automotive grade declaration
    header_snippet = text_lower[:1500]
    auto_title_patterns = (
        "automotive grade", "automotive chip resistor", "automotive mlcc",
        "aec-q200 qualified", "aec-q101 qualified", "for automotive applications",
    )
    if any(p in header_snippet for p in auto_title_patterns):
        if "not for automotive" in header_snippet or "refer to ac series" in header_snippet:
            return False
        return True

    return False


def extract_part_numbers_from_text(text: str) -> list[str]:
    """Scan text for genuine manufacturer part numbers (MPNs)."""
    if not text:
        return []
    found: list[str] = []
    seen = set()

    # 1. Explicit Model/Part Number labels (e.g. "MODEL NO.: SK03T-1200200V", "Model: ...", "P/N: ...")
    model_labels_re = (
        r"(?:(?:MODEL|PART|ORDERING)(?:\s*(?:NO\.?|NUMBER|CODE))?|P/N|机种型号|机种编号|产品型号)"
        r"\s*[:：\s]\s*([A-Za-z0-9_.-]{4,35})"
    )
    noise_tokens = {
        "DESIGNED", "REVISION", "APPROVAL", "CUSTOMER", "DATE", "NUMBER",
        "STATUS", "SPECIFICATION", "APPROVED", "CHECKED", "PREPARATION",
        "INITIAL", "RELEASED", "PAGE", "TOTAL", "VERSION", "SERIES",
    }
    for m in re.finditer(model_labels_re, text, flags=re.IGNORECASE):
        cand = m.group(1).strip().strip(".:：,-_")
        if cand.upper() in noise_tokens or len(cand) < 4:
            continue
        if not any(c.isdigit() for c in cand):
            continue
        if is_catalog_document_name(cand):
            continue
        if cand.upper() not in seen:
            seen.add(cand.upper())
            found.append(cand.upper())

    # 1b. Table column header pattern: "Part No Cable ...\nMAF95310 ..."
    table_header_re = (
        r"(?:(?:Part|Model|Ordering)\s*(?:No\.?|Number|Code)|P/N)\b[^\n]*\n\s*([A-Za-z0-9_.-]{4,35})\b"
    )
    for m in re.finditer(table_header_re, text, flags=re.IGNORECASE):
        cand = m.group(1).strip().strip(".:：,-_")
        if cand.upper() in noise_tokens or len(cand) < 4:
            continue
        if not any(c.isdigit() for c in cand):
            continue
        if is_catalog_document_name(cand):
            continue
        if cand.upper() not in seen:
            seen.add(cand.upper())
            found.append(cand.upper())

    # 1c. Top-of-page document title pattern (e.g. "MAF95310 Mini NanoBlade Flex" at start of page 1)
    for line in text.strip().split("\n")[:8]:
        line_clean = line.strip()
        m_top = re.match(r"^([A-Z]{2,6}\d{4,8}[A-Za-z0-9_-]*)\b", line_clean, flags=re.IGNORECASE)
        if m_top:
            cand = m_top.group(1).strip()
            if cand.upper() not in noise_tokens and not is_catalog_document_name(cand) and any(c.isdigit() for c in cand):
                if cand.upper() not in seen:
                    seen.add(cand.upper())
                    found.append(cand.upper())

    # 2. Known MPN regular expression patterns
    patterns = [
        # Yageo Resistors: RC0805JR-07300RL, RC0402FR-0710KL, AC0805JR-07300RL, etc.
        r"\b(?:RC|AC)\d{4}[A-Z][A-Z]-[0-9A-Z]{2}[0-9A-Z]+L?\b",
        # Yageo Capacitors: CC0805KRX7R9BB104, AC0603KRX7R9BB104
        r"\b(?:CC|AC)\d{4}[A-Z]{2}[A-Z0-9]+BB\d{3}\b",
        # Samsung MLCC: CL21B104KBCNNNC, CL10B103KB8NNNC, etc.
        r"\bCL\d{2}[A-Z]\d{3}[A-Z]{2}[A-Z0-9]{4,6}\b",
        # Murata MLCC: GRM188R71H104KA93D, GRM21BR71E105KA99L
        r"\bGRM\d{2}[A-Z0-9]{6,14}\b",
        # Royal Ohm Chip Resistors: 0805W8F1001T5E, 0603WAF1002T5E
        r"\b\d{4}(?:WG|WA|W8|W4|W2|1W|2W|S4|S8|SA)[A-Z][0-9A-Z]{4}[A-Z0-9]*\b",
        # Antennas (Laird / Ezurio MAF, TE Connectivity, Molex)
        r"\bMAF\d{4,6}[A-Z0-9-]*\b",
        r"\b(?:2108857|2118310|2118309|146153|146187|206994)-\d+\b",
    ]

    for pat in patterns:
        for m in re.finditer(pat, text, flags=re.IGNORECASE):
            code = m.group(0).upper()
            if code not in seen:
                seen.add(code)
                found.append(code)

    return found


COVER_TITLE_PATTERNS: list[tuple[str, str, str]] = [
    # RESISTOR
    ("RES", r"\b(?:thick\s+film\s+chip\s+resistors?|chip\s+resistors?|metal\s+film\s+resistors?|wirewound\s+resistors?|precision\s+(?:thin\s+film\s+)?resistors?|current\s+sens(?:ing|e)\s+resistors?|carbon\s+film\s+resistors?|resistor\s+networks?|fixed\s+resistors?)\b", "Direnç (RES)"),
    # CAPACITOR
    ("CAP", r"\b(?:ceramic\s+chip\s+capacitors?|multilayer\s+ceramic\s+capacitors?|surface\s+mount\s+ceramic\s+capacitors?|mlcc|electrolytic\s+capacitors?|aluminum\s+electrolytic|tantalum\s+capacitors?|film\s+capacitors?|supercapacitors?)\b", "Kapasitör (CAP)"),
    # DIODE
    ("DIO", r"\b(?:schottky\s+barrier\s+rectifier|schottky\s+diode|rectifier\s+diode|switching\s+diode|zener\s+diode|fast\s+recovery\s+rectifier|bridge\s+rectifier|transient\s+voltage\s+suppressor|tvs\s+diode|esd\s+protection\s+diode|plastic-encapsulate\s+diodes?|surface\s+mount\s+rectifiers?|general\s+purpose\s+rectifiers?)\b", "Diyot (DIO)"),
    # MOSFET
    ("FET", r"\b(?:power\s+mosfet|n-channel\s+(?:enhancement\s+mode\s+power\s+)?mosfet|p-channel\s+(?:enhancement\s+mode\s+power\s+)?mosfet|field\s+effect\s+transistor|dual\s+mosfet)\b", "MOSFET / FET"),
    # TRANSISTOR (BJT)
    ("TRA", r"\b(?:bipolar\s+(?:junction\s+)?transistor|npn\s+(?:general\s+purpose\s+)?transistor|pnp\s+(?:general\s+purpose\s+)?transistor|digital\s+transistor|darlington\s+transistor|small\s+signal\s+transistor|general\s+purpose\s+transistor)\b", "Transistör (TRA)"),
    # TRANSFORMER & COMMON MODE CHOKE (before IND so DEKA common-mode chokes map to TRF while single-line power chokes stay IND)
    ("TRF", r"\b(?:current\s+sense\s+transformer|current\s+transformer|pulse\s+transformer|isolation\s+transformer|isolation\s+and\s+data\s+interface\s+transformer|flyback\s+transformer|smps\s+transformer|standard\s+transformer|power\s+transformer|voltage\s+transformer|common\s+mode\s+choke|choke\s+comm[eo]n\s+mode|2\s*line\s+common\s+mode|(?:smd|th)\s+(?:[\w.-]+\s+type\s*,?\s*|[\w.-]+\s+package\s*,?\s*|\d+-smd\s*,?\s*)?choke\s+coil(?=\s*,)|(?:th|smd)\s+transformer(?=\s*,)|trf\s*-\s*none\s+part\s+number)\b", "Trafo (TRF)"),
    # LDR (PHOTORESISTOR)
    ("LDR", r"\b(?:photoresistors?|light\s+dependent\s+resistors?|cds\s+photocells?|\bldr\b)\b", "Foto Direnç (LDR)"),
    # INDUCTOR
    ("IND", r"\b(?:power\s+choke|choke\s+coil\s+inductance|chip\s+inductor|power\s+inductor|smd\s+inductor|wire-wound\s+inductor|ferrite\s+inductor|shielded\s+power\s+inductor|molded\s+power\s+inductor)\b", "İndüktör / Bobin (IND)"),
    # VOLTAGE REGULATOR
    ("ICR", r"\b(?:voltage\s+regulator|low\s+dropout\s+(?:linear\s+)?regulator|ldo\s+regulator|linear\s+regulator|voltage\s+reference|shunt\s+regulator)\b", "Voltaj Regülatörü (ICR)"),
    # SMPS / POWER IC
    ("ICS", r"\b(?:step-down\s+(?:converter|regulator|switcher)|step-up\s+(?:converter|regulator)|buck\s+converter|boost\s+converter|buck\s+switching\s+regulators?|boost\s+switching\s+regulators?|dc[/ ]dc\s+switching\s+regulators?|pwm\s+controller|switching\s+regulator|smps\s+controller|power\s+switch|off-line\s+switcher|power\s+management\s*\(pmic\)|pmic\)\s*,\s*linear\s+voltage\s+regulators?)\b", "SMPS Güç Entegresi (ICS)"),
    # MICROCONTROLLER
    ("MCU", r"\b(?:microcontroller|32-bit\s+(?:arm\s+)?mcu|8-bit\s+mcu|flash\s+microcontroller|arm\s+cortex-m\d*|pic\s+microcontroller)\b", "Mikrodenetleyici (MCU)"),
    # OPTOCOUPLER
    ("OPT", r"\b(?:photocoupler|optocoupler|optoisolator|phototransistor\s+optocoupler)\b", "Optokuplör (OPT)"),
    # RELAY
    ("REL", r"\b(?:power\s+relay|miniature\s+relay|signal\s+relay|solid\s+state\s+relay|automotive\s+relay|pcb\s+relay)\b", "Röle (REL)"),
    # FUSE
    ("FUS", r"\b(?:resettable\s+fuse|ptc\s+fuse|smd\s+fuse|miniature\s+fuse|thermal\s+fuse|cartridge\s+fuse)\b", "Sigorta (FUS)"),
    # VARISTOR
    ("VAR", r"\b(?:metal\s+oxide\s+varistors?|siov\s+metal\s+oxide\s+varistors?|leaded\s+varistors?|varistors?|surge\s+absorbers?)\b", "Varistör (VAR)"),
    # THERMISTOR
    ("TER", r"\b(?:ntc\s+thermistor|ptc\s+thermistor|thermistor)\b", "Termistör (TER)"),
    # CRYSTAL / OSCILLATOR
    ("CRY", r"\b(?:surface\s+mount\s+crystals?|microprocessor\s+crystals?|quartz\s+crystals?|crystal\s+units?|crystal\s+oscillators?|ceramic\s+resonators?|tcxo|vcxo|ocxo)\b", "Kristal / Osilatör (CRY)"),
    # SWITCH
    ("SWT", r"\b(?:tactile\s+switch(?:es)?|tact\s+switch(?:es)?|push[\s-]button\s+switch(?:es)?|dip\s+switch(?:es)?|slide\s+switch(?:es)?|rocker\s+switch(?:es)?|toggle\s+switch(?:es)?|rotary\s+switch(?:es)?|micro\s+switch(?:es)?|limit\s+switch(?:es)?|reed\s+switch(?:es)?|electromechanical\s+switches?)\b", "Anahtar / Switch (SWT)"),
    # FERRITE BEAD
    ("FER", r"\b(?:ferrite\s+bead|ferrite\s+chip\s+bead|chip\s+bead)\b", "Ferrit Boncuk (FER)"),
    # POTENTIOMETER
    ("POT", r"\b(?:potentiometer|trimmer\s+potentiometer|trimpot)\b", "Potansiyometre (POT)"),
    # BUZZER
    ("BUZ", r"\b(?:piezo\s+buzzer|magnetic\s+buzzer|piezo\s+sounder|active\s+buzzer|electromagnetic\s+(?:active\s+)?buzzer|acoustic\s+components?|buzzers?|蜂鸣器)\b", "Buzzer (BUZ)"),
    # BATTERY HOLDER / CLIP
    ("BAH", r"\b(?:battery\s+(?:holder|clip|retainer|contact)|coin\s+cell\s+(?:holder|retainer)|pil\s+(?:yuvası|tutucu|klipsi))\b", "Pil Yuvası (BAH)"),
    # AMPLIFIER
    ("AMP", r"\b(?:operational\s+amplifier|op\s+amp|audio\s+power\s+amplifier|instrumentation\s+amplifier)\b", "Amplifikatör (AMP)"),
    # LED
    ("LED", r"\b(?:surface\s+mount\s+led|light\s+emitting\s+diode|chip\s+led|smd\s+led)\b", "LED"),
    # DISPLAY
    ("DSP", r"\b(?:(?:seven|7)[\s-]segment\s+displays?|digits?\s+displays?|character\s+lcd|graphic\s+lcd|tft\s+displays?|oled\s+displays?|dotmatrix\s+displays?)\b", "Display (DSP)"),
    # ANTENNA
    ("ANT", r"\b(?:triple\s+band\s+(?:embedded\s+)?antenna|embedded\s+antenna|chip\s+antenna|pcb\s+antenna|rf\s+antenna|wifi\s+antenna|patch\s+antenna|dipole\s+antenna)\b", "Anten (ANT)"),
    # CONNECTOR
    ("CON", r"\b(?:wire[\s-]to[\s-]board|board[\s-]to[\s-]board|wire[\s-]to[\s-]wire|pin\s+header|terminal\s+block|klemens(?:ler)?|konnekt[öo]r(?:ler)?|receptacles?|(?:(?:smd|pcb|pin|ic|dip|sip)\s+sockets?|socket\s+(?:connectors?|headers?)|soket(?:ler)?)|crimp\s+housing|wafer\s+connector|box\s+header|ffc[/ -]?fpc(?:\s+konnekt[öo]r)?|modular\s+jack|usb\s+(?:microb?|mini|type[- ]c|connector|receptacle)|sim\s+card\s+(?:holder|connector|socket)|memory\s+card\s+connector|microsd\s+connector|d-sub\s+connector)\b", "Konnektör (CON)"),
    # ADAPTER / POWER SUPPLY
    ("ADP", r"\b(?:ac/dc\s+adapter|power\s+adapter|switching\s+power(?:\s+supply)?|switching\s+adapter|电源适配器|开关电源|wall\s+mount\s+adapter|desktop\s+adapter)\b", "Adaptör (ADP)"),
    # INTERFACE / SENSOR / TRANSCEIVER / WIRELESS MODULE IC
    ("ICC", r"\b(?:wi-?fi\s*(?:\+|&|/)?\s*bluetooth(?:\s*(?:\+|&|/)?\s*ble)?\s*(?:mcu\s+)?module|transceivers?|interface\s+ic|rs-?485\s+transceiver|rs-?232\s+transceiver|rs-?422\s+transceiver|can\s+transceiver|ethernet\s+controller|wi-?fi\s+module|bluetooth\s+module|sensor\s+ic|digital\s+thermometer|temperature\s+sensor)\b", "Haberleşme/Arayüz/Sensör Entegresi (ICC)"),
    # MEMORY IC
    ("ICM", r"\b(?:serial\s+eeprom|flash\s+memory|nor\s+flash|nand\s+flash|sram|fram|eeprom|memory\s+ic)\b", "Bellek Entegresi (ICM)"),
    # LOGIC IC
    ("ICL", r"\b(?:bus\s+switch|logic\s+gate|level\s+shifter|level\s+translator|shift\s+register|inverter\s+gate|flip[\s-]flop|multiplexer|demultiplexer|logic\s+ic)\b", "Lojik Entegre (ICL)"),
    # DRIVER IC
    ("ICD", r"\b(?:motor\s+driver|gate\s+driver|led\s+driver|display\s+driver|stepper\s+driver|half[\s-]bridge\s+driver)\b", "Sürücü Entegresi (ICD)"),
]

_RULEBOOK_PN_CACHE_MAP: dict[int, list[tuple[str, str, str]]] = {}
_RULEBOOK_PN_CACHE_LOCK = Lock()
_RULEBOOK_SORT_CACHE_MAP: dict[int, dict[str, list[tuple[float, str, tuple[RuleEntry, ...]]]]] = {}
_RULEBOOK_SORT_CACHE_LOCK = Lock()


def _evict_rulebook_caches(rb_id: int) -> None:
    with _RULEBOOK_PN_CACHE_LOCK:
        _RULEBOOK_PN_CACHE_MAP.pop(rb_id, None)
    with _RULEBOOK_SORT_CACHE_LOCK:
        _RULEBOOK_SORT_CACHE_MAP.pop(rb_id, None)


def _tr_fold(text: str) -> str:
    """Turkish-safe casefold (prevents İ -> i + combining dot mismatch)."""
    return (
        (text or "")
        .replace("İ", "i")
        .replace("I", "i")
        .replace("ı", "i")
        .replace("\u0307", "")
        .casefold()
    )


def _tr_upper(text: str) -> str:
    """Turkish-safe ASCII-compatible uppercase for MPN normalization."""
    return (text or "").replace("İ", "I").replace("ı", "I").replace("\u0307", "").upper()


def _unwrap_pn_and_brand(part_number: str, rulebook: RuleBook | None = None) -> tuple[str, str]:
    """Extract clean base MPN and optional inline customer/brand hint from customer-wrapped PNs."""
    from .providers import extract_inline_brand_hint

    raw = (part_number or "").strip()
    if not raw:
        return "", ""
    base_pn, brand_hint = extract_inline_brand_hint(raw, rulebook=rulebook)
    return (base_pn or raw).strip(), brand_hint


def _get_rulebook_pn_index(rb: RuleBook) -> list[tuple[str, str, str]]:
    rb_id = id(rb)
    with _RULEBOOK_PN_CACHE_LOCK:
        cached = _RULEBOOK_PN_CACHE_MAP.get(rb_id)
        if cached is not None:
            return cached

    cache: list[tuple[str, str, str]] = []
    exclusions = {
        "STANDART", "STANDARD", "NONE", "SMD", "THT", "DIP", "GENEL", "GENERAL",
        "RADIAL", "AXIAL", "MALE", "FEMALE", "CONNECTOR", "HEADER", "RESISTOR",
        "CAPACITOR", "INDUCTOR", "TRANSISTOR", "DIODE", "SWITCH", "RELAY", "CRYSTAL", "BUZZER", "FUSE",
        "NPN/PNP", "N-P CHANNEL", "NO/NC", "SPDT", "SPST", "DPDT",
    }
    # Only index part-number value categories (never passive ohm/farad values or generic attribute types)
    pn_value_categories = {
        "DIO", "FET", "TRA", "MCU", "AMP", "ICR", "ICS", "ICC", "ICL", "ICD", "ICM", "ICB",
        "OPT", "TRI", "SCR",
    }
    for e in rb.entries:
        m_type = (e.material_type or "").strip().upper()
        if m_type not in pn_value_categories:
            continue
        attr_n = (e.attribute_name or "").strip().lower()
        if "value" not in attr_n:
            continue
        desc_raw = (e.value_description or "").strip().rstrip(",").strip()
        desc_up = _tr_upper(desc_raw)
        has_alnum_pn = bool(re.search(r"[A-Z]", desc_up) and re.search(r"\d", desc_up))
        has_numeric_ic_pn = bool(m_type == "ICC" and len(desc_up) >= 6 and re.fullmatch(r"\d[\d\-]{5,}", desc_up))
        has_alpha_ic_pn = bool(m_type == "ICC" and len(desc_up) >= 5 and re.fullmatch(r"[A-Z][A-Z0-9\-/]{4,}", desc_up) and desc_up not in exclusions)
        if len(desc_up) >= 3 and desc_up not in exclusions and (has_alnum_pn or has_numeric_ic_pn or has_alpha_ic_pn):
            cache.append((m_type, desc_up, desc_raw))

    cache.sort(key=lambda x: len(x[1]), reverse=True)
    with _RULEBOOK_PN_CACHE_LOCK:
        if rb_id not in _RULEBOOK_PN_CACHE_MAP:
            weakref.finalize(rb, _evict_rulebook_caches, rb_id)
        _RULEBOOK_PN_CACHE_MAP[rb_id] = cache
    return cache


def _lookup_pn_in_rulebook(
    part_number: str,
    rulebook: RuleBook | None = None,
    *,
    exact_only: bool = False,
) -> tuple[str, str] | None:
    """Reverse-lookup a part number against DEKA ERP rules.xlsx entries, keyed per RuleBook instance.

    Returns `(material_type, matched_value_description)` if matched, else `None`.
    """
    raw_pn = (part_number or "").strip()
    if len(raw_pn) < 3:
        return None

    rb = rulebook if rulebook is not None else get_default_rulebook()
    if rb is None:
        return None
    pn_index = _get_rulebook_pn_index(rb)

    from .providers import expand_mpn_parentheses

    unwrapped_pn, _ = _unwrap_pn_and_brand(raw_pn, rb)
    candidates: list[str] = []
    for seed in (unwrapped_pn, raw_pn):
        if not seed:
            continue
        for variant in expand_mpn_parentheses(seed):
            c_up = _tr_upper(variant)
            if c_up and len(c_up) >= 3 and c_up not in candidates:
                candidates.append(c_up)
            # Strip distributor 'REN' prefix on Renesas UPD78F* MPNs (e.g. RENUPD78F0513A -> UPD78F0513A)
            if c_up.startswith("RENUPD") and c_up[3:] not in candidates:
                candidates.append(c_up[3:])
            # Strip Renesas '#' tape/packaging code (e.g. R7FA2E1A93CFL#HA0 -> R7FA2E1A93CFL)
            if "#" in c_up:
                base_hash = c_up.split("#", 1)[0].strip()
                if len(base_hash) >= 5 and base_hash not in candidates:
                    candidates.append(base_hash)

    # Pass 1: Exact match with query PN or stripped reel/order suffix
    for pn_clean in candidates:
        pn_stripped = re.sub(r"[-_]?(?:TR|T|REEL|R|G3|E3|LF|PBF|\+NOPB|NOPB|\+|XX)$", "", pn_clean)
        pn_stripped = re.sub(r"\(R\)$", "", pn_stripped)
        pn_stripped = re.sub(r",\d+$", "", pn_stripped)
        for m_type, desc_up, desc_raw in pn_index:
            if pn_clean == desc_up or (pn_stripped and pn_stripped == desc_up):
                return m_type, desc_raw
            # Match Renesas '#' packaging variants (e.g. R7FA2E1A93CFL#HA0 == R7FA2E1A93CFL#AA0)
            if "#" in desc_up and pn_clean == desc_up.split("#", 1)[0]:
                return m_type, desc_raw
            # Match single-char 'X' wildcard series in rules.xlsx (e.g. NUC029xGE -> NUC029LGE)
            if "X" in desc_up and len(desc_up) == len(pn_clean) and desc_raw != desc_up and "x" in desc_raw:
                pat_x = "^" + "".join("[A-Z0-9]" if ch == "x" else re.escape(ch.upper()) for ch in desc_raw) + "$"
                if re.match(pat_x, pn_clean):
                    return m_type, desc_raw

    if exact_only:
        return None

    # Pass 2: Query PN starts with rulebook entry (e.g. BC847BLT1G -> BC847B, LM358DR -> LM358)
    for pn_clean in candidates:
        pn_stripped = re.sub(r"[-_]?(?:TR|T|REEL|R|G3|E3|LF|PBF|\+NOPB|NOPB|\+|XX)$", "", pn_clean)
        pn_stripped = re.sub(r"\(R\)$", "", pn_stripped)
        pn_stripped = re.sub(r",\d+$", "", pn_stripped)
        for target in (pn_stripped, pn_clean):
            if not target:
                continue
            for m_type, desc_up, desc_raw in pn_index:
                if len(desc_up) >= 4 and target.startswith(desc_up):
                    return m_type, desc_raw
                if "/" in desc_up:
                    base_parts = desc_up.split("/")
                    first = base_parts[0].strip()
                    if len(first) >= 4 and target.startswith(first):
                        return m_type, desc_raw
                    for alt in base_parts[1:]:
                        alt_clean = re.sub(r"[-_].*$", "", alt.strip())
                        if alt_clean and len(first) > len(alt_clean):
                            expanded = first[: len(first) - len(alt_clean)] + alt_clean
                            if len(expanded) >= 4 and target.startswith(expanded):
                                return m_type, desc_raw

    # Pass 3: Rulebook entry starts with user entered PN at a non-alphanumeric or suffix boundary
    for pn_clean in candidates:
        if len(pn_clean) >= 5:
            for m_type, desc_up, desc_raw in pn_index:
                if desc_up.startswith(pn_clean):
                    rem = desc_up[len(pn_clean) :]
                    if not rem or rem[0] in ("-", "_", ",", "/", "+", " "):
                        return m_type, desc_raw

    return None


def classify_material_type(
    text: str,
    part_number: str = "",
    filename: str = "",
    rulebook: RuleBook | None = None,
) -> tuple[str, float, str]:
    """Determine component material type from DEKA Exact Rulebook, Cover Title Block, PN, and weighted content."""
    unwrapped_pn, _ = _unwrap_pn_and_brand(part_number, rulebook=rulebook)
    pn = _tr_upper(unwrapped_pn or part_number)
    raw_pn_up = _tr_upper(part_number)
    text_lower = text.casefold()

    # ── 0. AUTHORITATIVE EXACT RULEBOOK MATCH (DEKA rules.xlsx exact PN dictionary takes precedence over generic heuristics) ──
    if part_number and part_number.strip():
        exact_rb_hit = _lookup_pn_in_rulebook(part_number, rulebook=rulebook, exact_only=True)
        if exact_rb_hit is not None:
            hit_type, hit_desc = exact_rb_hit
            return hit_type, 0.99, f"Part Number DEKA ERP sözlüğündeki kesin ({hit_desc}) kaydı ile eşleşti."

    # ── 1. COVER PAGE / TITLE BLOCK MATCHING ──
    cover_text = ""
    if "--- PAGE 1 ---" in text:
        p1 = text.split("--- PAGE 1 ---", 1)[1]
        cover_text = p1.split("--- PAGE 2 ---", 1)[0] if "--- PAGE 2 ---" in p1 else p1[:2500]
    else:
        cover_text = text[:2500]
    cover_lower = cover_text.casefold()

    # Isolate the true Title / Header Block (before Features / Applications / Typical Application sections)
    header_split = re.split(
        r"(?:^|\n)\s*(?:features|applications|typical\s+application|ordering\s+information|pin\s+configuration|description)\s*[:\n]",
        cover_lower,
        maxsplit=1,
    )
    title_block = header_split[0][:600] if header_split else cover_lower[:600]

    # Pick the EARLIEST match in the title block (with tie-breaking preferring specific active/IC/module types over passives)
    best_cover: tuple[int, int, str, str] | None = None
    _PASSIVE_SET = {"RES", "CAP", "IND", "CRY", "FER"}
    for idx_pat, (mat_code, pat, display_title) in enumerate(COVER_TITLE_PATTERNS):
        m_hdr = re.search(pat, title_block)
        if m_hdr:
            # Prefer earliest offset; if near-same line (within 40 chars), prefer non-passive over passive
            bucket = m_hdr.start() // 40
            passive_pen = 1 if mat_code in _PASSIVE_SET else 0
            cand = (bucket, passive_pen, m_hdr.start(), idx_pat)
            if best_cover is None or cand < best_cover[:4]:
                best_cover = (bucket, passive_pen, m_hdr.start(), idx_pat, mat_code, display_title)

    if best_cover is not None:
        return best_cover[4], 0.99, f"Datasheet kapağındaki ürün başlığından tespit edildi ({best_cover[5]})."

    # ── 2. HIGH CONFIDENCE PART NUMBER PREFIXES ──
    # Resistors: Yageo RC/AC, Vishay CRCW, Panasonic ERJ, Walsin WR, Royal Ohm 0402/0603/0805/1206
    if (
        re.match(r"^(?:RC|AC)\d{4}[A-Z]{2}-", pn)
        or re.match(
            r"^(?:RC\d{4}|CRCW\d{4}|ERJ-?\d|WR\d{2}|PYU-RC|(?:0201|0402|0603|0805|1206|1210)(?:W\(S\)|\(S/W\)|[WS])[0-9A-Z][BCDFGJKM])",
            pn,
        )
        or re.search(r"\bMC\s+0\.\d+W\b", text)
    ):
        return "RES", 0.98, "Part Number standart çip direnç kodlamasına uyuyor."
    # Capacitors: Samsung CL, Murata GRM/GRT/GCM, Yageo CC, Yageo AC automotive MLCC, Walsin MLCC, KLS HV, Topmay TMCC, Faratronics C42, Chang KM/KS/LD
    if (
        re.match(r"^CL\d{2}[A-Z]\d{3}", pn)
        or re.match(r"^(?:GRM|GRT|GCM|GRJ|GC3|GMD)\d{2}", pn)
        or re.match(r"^CC(?:0201|0402|0603|0805|1206|1210|1812|2220)", pn)
        or re.match(r"^AC\d{4}[A-Z0-9]*(?:BB|BN)\d+", pn)
        or re.match(r"^(?:0201|0402|0603|0805|1206|1210)[A-Z]\d{3}[A-Z]\d{3}", pn)
        or re.match(r"^(?:L-KLS10-HV|TMCC\d{2}-|C42[PQ]\d{4})", pn)
        or re.match(r"^(?:KM|KS|LD)(?:0J|1[ACEVHJK]|2[ACDEGW])\d{3}", pn)
    ):
        return "CAP", 0.98, "Part Number standart seramik kapasitör kodlamasına uyuyor."
    inner_pn_m = re.search(r"\(([^)]+)\)", part_number)
    inner_pn = inner_pn_m.group(1).strip().upper() if inner_pn_m else ""
    pns_to_check = [pn]
    if inner_pn:
        pns_to_check.append(inner_pn)

    # Diodes: M1-M7 surface mount rectifiers, BAT, BZX, MMSZ, ES1*, MB10S, etc.
    dio_prefix_pat = r"^(?:M[1-7]$|M[1-7]-|M[1-7]_|MB(?:2|4|6|8|10)S|BAT|BZX|MMSZ|1N4148|1N400|1N58|SS\d{2}|MBR|LMBR|SM712|SMAJ|SMBJ|US1|RS1|ES1|BZV|PMEG|BAS|P6SMBJ|NSR|NZH|PSR)"
    for p in pns_to_check:
        if re.match(dio_prefix_pat, p) or (len(p) == 2 and re.match(r"^M[1-7]$", p)):
            return "DIO", 0.98, "Part Number standart diyot serisine uyuyor."
    # Buzzer (narrow EPT to EPT-\d{2}[A-Z] so transformer PNs like EPT-2642A are not hijacked)
    buz_prefix_pat = r"^(?:FUET|HNB|FST|CPI-|KPI-|PKLCS|PKMCS|PKM|BPT|KPT|EPT-\d{2}[A-Z]|PT2770|YX|HPT|SMT-0540|CR-HM-013)"
    for p in pns_to_check:
        if re.match(buz_prefix_pat, p):
            return "BUZ", 0.98, "Part Number standart buzzer serisine uyuyor."
    # LDR (CdS Photoresistor series)
    for p in pns_to_check:
        if re.match(r"^GL55\d{2}", p):
            return "LDR", 0.98, "Part Number standart foto direnç (LDR) serisine uyuyor."
    # Transformer & Common Mode Choke (DEKA TRF families)
    trf_prefix_pat = (
        r"^(?:ACT45B|ACT32P|ACM2012|ACM55V|ACM70V|DLW21|DLW5BT|SRF4530|SRF7038|PLA10|"
        r"WCB3225|LFU09V|B82793|74423\d|744224|744272|744804|744861|PA2748|CV507100|"
        r"H1102|H5143|750319|BV\s*201|BV\s*302|BV\s*EI|EI\s*306|EI661001|"
        r"AC1050|ZMCT123|FWPTEE|ASL09|ASL10|EE13|EE16|EFD25|PQ2020|XCBK|SX-0237|MF04055|19-TRF-NONE)"
    )
    for p in pns_to_check:
        if re.match(trf_prefix_pat, p):
            return "TRF", 0.98, "Part Number standart trafo / common-mode choke (TRF) serisine uyuyor."
    # Battery Holder / Clip
    if re.match(r"^(?:L-KLS5-(?:SP|CR\d+)|BK-|BH-|BS-|DS109[12]|CR2032|CR2025)", pn):
        return "BAH", 0.98, "Part Number pil yuvası/klipsi serisine uyuyor."
    # Antenna
    if re.match(r"^(?:2108857-\d|MAF95\d+|EMF2449A\d+)", pn):
        return "ANT", 0.98, "Part Number standart anten kodlamasına uyuyor."
    # Adapter / Power Supply
    if re.match(r"^(?:SK03T\d+|CYS\s*1206|20163$)", pn):
        return "ADP", 0.98, "Part Number adaptör kodlamasına uyuyor."
    # MOSFET
    if re.match(r"^(?:2N7002|BSS138|BSS84|SI23\d{2}|AO34\d{2}|IRF|IRLML|FDN\d|DMN|DMP|STD\d|STP\d|FQP|FQD|NTR\d)", pn):
        return "FET", 0.95, "Part Number MOSFET kodlamasına uyuyor."
    # Transistor (BJT)
    if re.match(r"^(?:BC84|BC85|BC807|BC808|BC817|BC54|BC55|BC327|BC337|2N2222|2N3904|2N3906|2N5551|2N5401|MMBT|MJD\d|BD13|BD24|TIP\d)", pn):
        return "TRA", 0.95, "Part Number BJT transistör kodlamasına uyuyor."
    # Voltage Regulator
    if re.match(r"^(?:LM1117|AMS1117|LD1117|NCP1117|LM78|MC78|L78|LM79|MC79|L79|TL431|AP1117|LP29|TPS7|MCP170|HT73|HT75|XC6206|MIC52)", pn):
        return "ICR", 0.95, "Part Number regülatör/LDO kodlamasına uyuyor."
    # SMPS IC
    if re.match(r"^(?:VIPER|LNK|TNY|TOP\d+|FSL|MP\d{4}|LM2596|LM2576|MC34063|UC384|TPS54|TPS6|XL40|XL60|SY8\d|AOZ\d)", pn):
        return "ICS", 0.95, "Part Number SMPS güç entegresi kodlamasına uyuyor."
    # Microcontroller (ESP32/ESP8266 wireless modules belong to ICC in DEKA rules.xlsx)
    if re.match(
        r"^(?:STM32|STM8|PIC1\d|PIC2\d|PIC32|DSPIC|ATMEGA|ATTINY|AT89|ATSAM|ATM90|NRF52|MSP430|TMS320|RP2040|LPC\d|CY8C|"
        r"R5F\d|R7FA|RENUPD78F|UPD78F|NUC\d{3}|MS51|MG51|ML56|M031|M254|M481|ISD94|"
        r"PY32|HT66|HT68|BS86|A31[GLTF]|EM78P|MIMXRT|S32K|FS32K|S9S12|MC9S12|SAK-TC|EFM8|GL852G|NDP120)",
        pn,
    ):
        return "MCU", 0.98, "Part Number mikrodenetleyici kodlamasına uyuyor."
    # Optocoupler
    if re.match(r"^(?:PC817|EL817|LTV-?817|MOC30|6N13|FOD817|TLP\d|4N25|4N35|CNY17|H11A)", pn):
        return "OPT", 0.98, "Part Number optokuplör kodlamasına uyuyor."
    # Op-Amp / Comparator
    if re.match(r"^(?:LM358|LM324|LM2904|LM2902|LM393|LM339|LM2903|LM2901|TL07[124]|TL08[124]|MCP60|OPA\d|AD8\d|INA\d|OP07|NE5532|LMV3)", pn):
        return "AMP", 0.96, "Part Number op-amp/komparatör kodlamasına uyuyor."
    # Logic IC
    if re.match(r"^(?:74HC|74HCT|74AHC|74LVC|74LS|SN74|CD40|HEF40|MC140|HCF40)", pn):
        return "ICL", 0.96, "Part Number lojik entegre kodlamasına uyuyor."
    # Memory IC
    if re.match(r"^(?:24LC|24AA|24C\d|AT24C|M24C|W25Q|W25X|AT25|SST25|MX25|93LC|93C\d|CAT24)", pn):
        return "ICM", 0.96, "Part Number bellek (EEPROM/Flash) entegresi kodlamasına uyuyor."
    # Interface / Communication / Sensor IC
    if re.match(
        r"^(?:ST3485|MAX3485|MAX481|MAX483|MAX485|MAX487|MAX488|MAX489|MAX490|MAX491|MAX1487|MAX3232|MAX232|"
        r"MAX3075|MAX3222|MAX30003|MAX31856|ADM3485|ADM485|ADM2582|ADM101|SP3485|UM3483|"
        r"SN65HVD|SN75176|TCAN\d|THVD\d|MCP2551|MCP2515|TJA10|TJA14|TLE9251|TLE9351|NCA1044|NCA3176|"
        r"CP210|CH340|CH334|FT232|CC1101|NRF24|RFM119|RFM69|RFTX01|LLCC68|KG200Z|EC200A|BC660K|EG91[25]|LC76G|"
        r"A7672|SIM7672|NINA-B1|EFR32|SC696S|CH592F|CYF4455|CY800|STKNX|NCN5110|"
        r"ESP8266|ESP32|ESP8684|WBR3|WB3S|CBU-IPEX|T1-U-HL|W5500|ENC28J60|LAN87\d{2}|LAN7850|"
        r"ISO72|ISO77|ISO1640|ISO3080|ISO1042|NSI826|TPT774|TPT75176|TPT3232|TPT481|TSS721|"
        r"INMP441|CMM-3526|IM68A130|MICD4030|MMICT5848|"
        r"CAP1298|CAP1206|IQS211|TTP223|PCF8574|PCF85263|PCA95|PCA8565|TCA95|DS1307|BQ32000|BM8563|RX8010|"
        r"DS18B20|DS18S20|DHT11|DHT22|BMP280|BME280|MPU6050|SHT3\d|SHT4\d|SHTC3|HDC1080|HDC2010|"
        r"TMP112|TMP101|TMP302|TMP390|LM75|PCT2075|STS4L|ADXL1004|LIS2DH|LIS2DW|LSM6DS|ASM330|KX134|MC3630|MC3479|"
        r"VL53L|LTR-30[38]|TCUT1300|MS5611|LPS22HB|ABPMANN|HAL1503|A1203|MLX90395|DRV5032|"
        r"ACS724|ACS725|ACS780|TMCS1100|PN5180|AD4112|AD5412|AD7799|ADS7953|ADS7138|AD5700|LT4356|TA100|HS8836|USB2514|USB2422|SSD1963|MS1022)",
        pn,
    ):
        return "ICC", 0.96, "Part Number haberleşme/arayüz/sensör entegresi kodlamasına uyuyor."
    # Audio / Motor / LED Driver IC
    if re.match(r"^(?:ULN2003|ULN2803|L293|L298|DRV88|TMC22|TM1637|TM1638|MAX7219|HT1621|PAM8403|LM386|TDA\d|AIP\d)", pn):
        return "ICD", 0.96, "Part Number sürücü/ses entegresi kodlamasına uyuyor."
    # Triac
    if re.match(r"^(?:BTA\d{2}|BTB\d{2}|BT13[46789]|MAC97|Z010|T\d{4}H)", pn):
        return "TRI", 0.96, "Part Number triyak kodlamasına uyuyor."
    # Thyristor / SCR
    if re.match(r"^(?:TYN\d{3}|BT151|BT152|MCR100|C106|S\d{3,4}R)", pn):
        return "SCR", 0.96, "Part Number tristör (SCR) kodlamasına uyuyor."
    # Relay
    if re.match(r"^(?:HF\d|G5Q|SRD|G2R|RT\d{5}|G6K|OMRON)", pn):
        return "REL", 0.95, "Part Number röle kodlamasına uyuyor."
    # Connector
    con_prefix_pat = r"^(?:22-01|22-23|22-05|0022|2317-\d{2}SL|2695|5557|5566|5569|39-?28|39-?29|39-?30|0?3928|0?3929|0?3930|0?90325|0?90814|0?90327|502352|0?47553|0?47388|0?47334|105168|105020|JST-|PH-|XH-|VH-|PHR-\d+|XHR-\d+|VHR-\d+|ZHR-\d+|GHR-\d+|PAP-\d+|XAP-\d+|B\d{1,2}B-|S\d{1,2}B-|BM\d{2}B-|SM\d{2}B-|MOLEX|200G|254G|200W|254W|200H|254H|200D|254D|\d{3}[A-Z]\d?-\d{2}|TLB-\d+|DG\d+.*|L-KLS(?!10-HV)\d*|DS10\d{2}|CON-MFMP|2060-\d+|89898-\d+|502250|504754|2566-[A-Z0-9]+|FH\d+[A-Z]?-\d+|FFC\d+[A-Z0-9-]+|SFV\d+R|CR-HM-004|FPC-\d+|62684-\d+|6871\d+|0?54132|0?54104|505110|10131758|6861\d+|0?52207|52207-\d+|F3311|IMSA-10112|690367|0?53309|HM0064|0?43743|610004|CLP-\d+)"
    for p in pns_to_check:
        if re.match(con_prefix_pat, p):
            return "CON", 0.98, "Part Number standart konnektör/klemens serisine uyuyor."
    # Fuse
    if re.match(r"^(?:MF-MSMF|MF-R|0451|0452|SMD\d{4}P)", pn):
        return "FUS", 0.95, "Part Number sigorta serisine uyuyor."
    # Varistor (Epcos B722*, etc.)
    if re.match(r"^(?:B722|\d{2}D\d{3}K|V\d{3}LA|S\d{2}K)", pn):
        return "VAR", 0.95, "Part Number varistör serisine uyuyor."
    # Thermistor
    if re.match(r"^(?:NTC|PTC|MF52|MF58|\d{1,2}D-[579])", pn):
        return "TER", 0.95, "Part Number termistör serisine uyuyor."
    # Display (DSP): Foryard, Microtech, Winstar, YEEBO, Liteon, Strong Base, Bright Led, Avago, Wuxi Compul, Kinley, Assemcorp, Semtech, Display Visions, Nextion
    dsp_prefix_pat = r"^(?:FY[QSTD]-|MTB0?802|WH0?802|GR-V|LT[SCD]-|E[1-4]-\d{4}|BD-A|HDSP-|CPS\d{5}|KL0\d{4}|\d{4}A-DW|ALS\d{4}|EA\s*(?:DOG|LED)|NX\d{4}[PKT])"
    for p in pns_to_check:
        if re.match(dsp_prefix_pat, p):
            return "DSP", 0.98, "Part Number standart display/ekran serisine uyuyor."
    # Crystal
    cry_prefix_pat = r"^(?:RH\d{2,3}|ABS\d|ABM\d|ECS-|NX\d{4}[SGC]|FA-\d|TSX-\d|7M\d|9C\d|CST|SIT\d|FC-135|FC31M|RT3215|MC-306|H130B|TX5032|TAXM|CX3225|CX2016|Q\s*\d|SST\s*\d|ASDMB|ASEMB|XRCGB|8Y\d{7,8}|XL7EL|R38-|CFS-206|AB38T|\d+[\.,]\d+M\s*DIP|FW\d+Q|STDCZS|X1A\d+|HM014\d+)"
    for p in pns_to_check:
        if re.match(cry_prefix_pat, p):
            return "CRY", 0.95, "Part Number kristal serisine uyuyor."
    # Inductor
    if re.match(r"^(?:NR\d{4}|CD\d{2,3}|MSS\d{4}|SRR\d{4}|IHLP)", pn):
        return "IND", 0.95, "Part Number indüktör serisine uyuyor."
    # Adapter (ADP): Simsukian SK, Mean Well GST/SDR/HDR, ADP-
    if re.match(r"^(?:SK\d{2}[A-Z]?-\d+|GST\d|SDR-\d|HDR-\d|ADP-)", pn):
        return "ADP", 0.98, "Part Number standart adaptör/güç kaynağı serisine uyuyor."
    # Antenna (ANT): Laird MAF/EMF, Taoglas FXP, etc.
    if re.match(r"^(?:MAF\d{4,6}|EMF\d{4}|FXP\d|WISP\d)", pn, re.I):
        return "ANT", 0.98, "Part Number standart anten serisine uyuyor."

    # Universal MPN Decoder (Capacitors, Resistors, Inductors, ICs, Relays, Protection)
    from .mpn_decoder import decode_universal_mpn
    for p in pns_to_check:
        u_dec = decode_universal_mpn(p)
        if u_dec and u_dec.get("material_type"):
            return u_dec["material_type"], 0.98, f"Part Number evrensel kod çözümünden ({u_dec['material_type']}) olarak tespit edildi."

    # DEKA ERP Rulebook (rules.xlsx) Value Reverse-Lookup
    for p in pns_to_check:
        rb_hit = _lookup_pn_in_rulebook(p, rulebook=rulebook)
        if rb_hit is not None:
            hit_type, hit_desc = rb_hit
            return hit_type, 0.97, f"Part Number DEKA ERP sözlüğündeki ({hit_desc}) kaydı ile eşleşti."

    # ── 3. WEIGHTED TEXT KEYWORD SCORING (Cover: 4x weight, Rest: 1x weight) ──
    scores: dict[str, float] = {
        "RES": 0.0, "CAP": 0.0, "DIO": 0.0, "FET": 0.0, "TRA": 0.0,
        "IND": 0.0, "ICR": 0.0, "ICS": 0.0, "MCU": 0.0, "OPT": 0.0,
        "LED": 0.0, "CON": 0.0, "REL": 0.0, "FUS": 0.0, "VAR": 0.0,
        "TER": 0.0, "CRY": 0.0, "SWT": 0.0, "FER": 0.0, "POT": 0.0,
        "BUZ": 0.0, "TRF": 0.0, "LDR": 0.0, "TRI": 0.0, "SCR": 0.0, "AMP": 0.0,
        "FLT": 0.0, "ANT": 0.0, "BAH": 0.0, "DSP": 0.0, "ADP": 0.0,
        "ICL": 0.0, "ICM": 0.0, "ICC": 0.0, "ICD": 0.0, "ICB": 0.0,
    }

    def _score(cat: str, pattern: str, pts: float):
        # 4x weight if on cover page, 1x if in body
        if re.search(pattern, cover_lower):
            scores[cat] += pts * 4.0
        elif re.search(pattern, text_lower):
            scores[cat] += pts * 1.0

    PARASITIC_RESISTANCE_RE = (
        r"\b(?:(?:coil|contact|thermal|junction|insulation|equivalent\s+series|esr|dc|dcr|series|lead|conductor|winding|ground)\s+resistance"
        r"|(?:esr|dcr)\b(?:\s*[:=]|\s*\([a-z]+\))?\s*[\d.<≤]+)"
    )
    PARASITIC_CAPACITANCE_RE = r"\b(?:load|shunt|junction|stray|parasitic|input|output|coupling|feedthrough|case)\s+capacitance\b"

    non_resistor_dominant = bool(re.search(r"\b(?:crystals?|oscillators?|resonators?|inductors?|chokes?|relays?|transformers?|adapters?|power\s+suppl(?:y|ies)|32\.768\s*khz|\d+(?:\.\d+)?\s*mhz)\b", text_lower))
    non_capacitor_dominant = bool(re.search(r"\b(?:crystals?|oscillators?|diodes?|rectifiers?|relays?|32\.768\s*khz|\d+(?:\.\d+)?\s*mhz)\b", text_lower))

    # Resistor
    if any(k in text_lower or k in pn.casefold() for k in ("royal ohm", "royalohm", "royal-ohm")):
        scores["RES"] += 30.0
    if not non_resistor_dominant:
        if not re.search(PARASITIC_RESISTANCE_RE, text_lower):
            _score("RES", r"\b(?:resistors?|resistance|thick\s+film|chip\s+resistor|metal\s+film)\b", 12.0)
        else:
            _score("RES", r"\b(?:resistors?|thick\s+film|chip\s+resistor|metal\s+film)\b", 12.0)
        _score("RES", r"\b(?:kohm|mohm|kω|mω|ohm|ω)\b", 8.0)
    else:
        # Non-resistor component dominant (crystal, inductor, relay, etc.):
        # Suppress bare ohm and bare resistance scoring to avoid parasitic contamination
        _score("RES", r"\b(?:chip\s+resistors?|metal\s+film\s+resistors?|thick\s+film\s+chip\s+resistors?)\b", 12.0)

    _score("RES", r"\b(?:1/16w|1/10w|1/8w|1/4w|1/2w|1w|2w)\b", 6.0)

    # Capacitor
    if not non_capacitor_dominant:
        if not re.search(PARASITIC_CAPACITANCE_RE, text_lower) and not re.search(r"\bcj\s*\d+", text_lower):
            _score("CAP", r"\b(?:capacitors?|capacitance|mlcc)\b", 12.0)
        else:
            _score("CAP", r"\b(?:capacitors?|mlcc)\b", 12.0)
        _score("CAP", r"\b(?:dielectric|x7r|c0g|np0|x5r|y5v)\b", 8.0)
        _score("CAP", r"\b(?:picofarad|nanofarad|microfarad|pf|nf|µf|uf)\b", 6.0)
    else:
        # Non-capacitor component dominant (crystal, diode, etc.):
        # Suppress bare capacitance and bare pf/nf/uf scoring to avoid parasitic contamination
        _score("CAP", r"\b(?:ceramic\s+chip\s+capacitors?|multilayer\s+ceramic\s+capacitors?|mlcc)\b", 12.0)
        _score("CAP", r"\b(?:dielectric|x7r|c0g|np0|x5r|y5v)\b", 8.0)

    # Inductor
    _score("IND", r"\b(?:power\s+inductor|chip\s+inductor|smd\s+inductor|inductors?|inductance|choke|choke\s+coil)\b", 15.0)
    _score("IND", r"\b(?:microhenry|millihenry|µh|uh|nh|mh)\b", 10.0)
    _score("IND", r"\b(?:isat|irms|dcr|dc\s+resistance|saturation\s+current)\b", 6.0)

    # Diode
    non_diode_dominant = bool(re.search(r"\b(?:crystals?|oscillators?|resonators?|32\.768\s*khz|\d+(?:\.\d+)?\s*mhz)\b", text_lower))
    if not non_diode_dominant:
        _score("DIO", r"\b(?:schottky|zener|rectifiers?|diodes?|surface\s+mount\s+rectifiers?)\b", 15.0)
    else:
        _score("DIO", r"\b(?:schottky|zener|surface\s+mount\s+rectifiers?)\b", 15.0)
    _score("DIO", r"\b(?:forward\s+voltage|reverse\s+leakage|vf|ir)\b", 5.0)

    # MOSFET
    _score("FET", r"\b(?:mosfet|n-channel|p-channel|drain-source|rds\(on\))\b", 15.0)

    # Transistor (BJT)
    _score("TRA", r"\b(?:bipolar\s+transistor|npn|pnp|collector-emitter|hfe)\b", 15.0)

    # Voltage Regulator
    _score("ICR", r"\b(?:voltage\s+regulator|ldo|low\s+dropout|linear\s+regulator|voltage\s+reference)\b", 15.0)

    # SMPS IC
    _score("ICS", r"\b(?:buck\s+converter|boost\s+converter|step-down|step-up|switching\s+regulator|pwm\s+controller)\b", 15.0)

    # Microcontroller
    _score("MCU", r"\b(?:microcontroller|arm\s+cortex|flash\s+mcu|mcu|flash\s+memory)\b", 15.0)

    # Optocoupler
    _score("OPT", r"\b(?:optocoupler|photocoupler|optoisolator|isolation\s+voltage\s+5000v)\b", 15.0)

    # LED
    _score("LED", r"\b(?:light\s+emitting\s+diode|luminous\s+intensity|dominant\s+wavelength|chip\s+led)\b", 15.0)

    # Connector
    if not re.search(r"\b(?:antenna|relay|transformer|optocoupler)\b", cover_lower):
        _score("CON", r"\b(?:connectors?|konnekt[öo]r(?:ler)?|pin\s+header|box\s+header|pcb\s+header|receptacles?|sockets?|crimp\s+housing|crimp\s+terminal|terminal\s+block|klemens(?:ler)?|wire[\s-]to[\s-]board|board[\s-]to[\s-]board|wire[\s-]to[\s-]wire|ffc[/ -]?fpc|sim\s+card|microsd|memory\s+card|modular\s+jack|rj45|d-sub)\b", 15.0)
        if any(w in text_lower for w in ("molex", "jst", "phoenix contact", "wago", "ttaf", "amtek", "gaosong", "degson", "tianli", "connfly", "oupiin", "gct", "xunpu", "samtec", "stocko", "iriso", "on shore")):
            scores["CON"] += 12.0

    # Antenna
    _score("ANT", r"\b(?:antennas?|vswr|gain\s*(?:dbi)?|radiation\s+pattern|rf\s+data|peak\s+gain|average\s+gain|feed\s+point|polarization|triple\s+band)\b", 18.0)

    # Relay
    _score("REL", r"\b(?:power\s+relay|miniature\s+relay|signal\s+relay|solid\s+state\s+relay|pcb\s+relay|relays?(?!\s+driver)|contact\s+rating|coil\s+voltage|spst|spdt)\b", 15.0)

    # Fuse
    _score("FUS", r"\b(?:resettable\s+fuse|ptc\s+fuse|tripping\s+current|hold\s+current|cartridge\s+fuse|thermal\s+fuse|smd\s+fuse|fuses?(?!\s+(?:bits?|config|setting|registers?|bytes?)))\b", 15.0)

    # Varistor
    _score("VAR", r"\b(?:varistors?|metal\s+oxide\s+varistors?|siov|clamping\s+voltage|max\s+continuous\s+voltage)\b", 18.0)

    # Thermistor
    _score("TER", r"\b(?:thermistor|ntc|ptc|b25/50|b25/85|zero\s+power\s+resistance)\b", 15.0)

    # Crystal
    _score("CRY", r"\b(?:quartz\s+crystal|crystal\s+unit|crystal\s+oscillator|ceramic\s+resonator|crystals?|resonators?|frequency\s+tolerance|load\s+capacitance|32\.768\s*khz|\d+(?:\.\d+)?\s*mhz)\b", 15.0)

    # Switch
    _score("SWT", r"\b(?:tactile\s+switch(?:es)?|tact\s+switch(?:es)?|push[\s-]button\s+switch(?:es)?|push[\s-]button|slide\s+switch(?:es)?|dip\s+switch(?:es)?|rocker\s+switch(?:es)?|toggle\s+switch(?:es)?)\b", 15.0)

    # Ferrite Bead
    _score("FER", r"\b(?:ferrite\s+bead|ferrite\s+chip|impedance\s+at\s+100mhz)\b", 15.0)

    # Potentiometer
    _score("POT", r"\b(?:potentiometers?|trimmer\s+potentiometer|trimpot|single\s+turn\s+potentiometer|multi\s+turn\s+potentiometer)\b", 15.0)

    # Buzzer
    _score("BUZ", r"\b(?:piezo\s+buzzer|magnetic\s+buzzer|active\s+buzzer|electromagnetic\s+buzzer|buzzers?|sound\s+pressure\s+level|resonant\s+frequency|oscillation\s+frequency|sound\s+output|蜂鸣器)\b", 18.0)

    # Battery Holder / Clip
    _score("BAH", r"\b(?:battery\s+(?:holder|clip|retainer|contact)|coin\s+cell\s+(?:holder|retainer)|pil\s+(?:yuvası|tutucu|klipsi))\b", 18.0)

    # Transformer & Common Mode Choke
    _score("TRF", r"\b(?:transformers?|turns\s+ratio|primary\s+inductance|flyback\s+transformer|pulse\s+transformer|isolation\s+transformer|smps\s+transformer|standard\s+transformer|power\s+transformer|current\s+sense\s+transformer|common\s+mode\s+choke|choke\s+comm[eo]n\s+mode|2\s*line\s+common\s+mode|trf\s*-\s*none)\b", 15.0)
    # LDR (Photoresistor)
    _score("LDR", r"\b(?:photoresistors?|light\s+dependent\s+resistors?|cds\s+photocells?|ldr)\b", 18.0)

    # Amplifier
    _score("AMP", r"\b(?:operational\s+amplifier|op\s+amp|gain\s+bandwidth|slew\s+rate)\b", 15.0)

    # Display (DSP)
    _score("DSP", r"\b(?:7[\s-]segment|seven\s+segment|digits?\s+display|tft|lcd|oled)\b", 15.0)

    # Adapter / Power Supply (ADP)
    _score("ADP", r"\b(?:ac/dc\s+adapter|power\s+adapter|switching\s+power(?:\s+supply)?|switching\s+adapter|电源适配器|开关电源|rated\s+output\s+voltage|rated\s+output\s+current)\b", 18.0)
    if any(w in text_lower for w in ("simsukian", "mean well", "meanwell", "delta electronics", "cui inc")):
        scores["ADP"] += 12.0

    best_type = max(scores, key=scores.get)
    best_score = scores[best_type]

    if best_score >= 8.0:
        conf = min(0.98, 0.5 + (best_score / 35.0))
        display_name = MATERIAL_TYPE_NAMES.get(best_type, best_type)
        return best_type, conf, f"Datasheet metnindeki ağırlıklı teknik anahtar kelimelerden tespit edildi ({display_name})."

    # ── 4. CONTEXTUAL FALLBACK ──
    pn_lower = pn.casefold()
    if any(k in pn_lower for k in ("sk0", "sk1", "sk2", "sk3", "sk4", "sk5", "adp", "adapter", "adaptor")):
        return "ADP", 0.85, "Parça kodundan adaptör olarak tespit edildi."
    if any(k in pn_lower for k in ("res", "royal")):
        return "RES", 0.70, "Parça kodu veya üretici bilgisinden direnç olarak tespit edildi."
    if any(k in pn_lower for k in ("buz", "fuet", "hnb", "fst")):
        return "BUZ", 0.85, "Parça kodundan buzzer olarak tespit edildi."
    if any(k in pn_lower for k in ("kls5-sp", "battery", "coin-cell")):
        return "BAH", 0.85, "Parça kodundan pil yuvası/klipsi olarak tespit edildi."
    if any(k in pn_lower for k in ("b722", "varistor")):
        return "VAR", 0.85, "Parça kodundan varistör olarak tespit edildi."
    if re.search(r"\bcap\b|mlcc|\d+(?:\.\d+)?(?:uf|nf|pf)(?![a-z])", pn_lower):
        return "CAP", 0.70, "Parça kodu veya birim bilgisinden kapasitör olarak tespit edildi."
    if any(k in pn_lower for k in ("ant", "antenna", "ufl", "ipex")):
        return "ANT", 0.85, "Parça kodundan anten olarak tespit edildi."
    if any(k in pn_lower for k in ("dio", "bat", "bzx", "1n4")):
        return "DIO", 0.70, "Parça kodundan diyot olarak tespit edildi."
    if any(k in pn_lower for k in ("con", "molex", "jst", "hdr", "header", "term", "crimp")):
        return "CON", 0.70, "Parça kodu veya marka bilgisinden konnektör olarak tespit edildi."
    if any(k in pn_lower for k in ("ind", "choke")):
        return "IND", 0.70, "Parça kodundan bobin/indüktör olarak tespit edildi."

    # Look for known manufacturer in text
    if any(k in text_lower for k in ("molex", "jst", "ttaf", "amtek", "phoenix contact")):
        return "CON", 0.75, "Datasheet metnindeki konnektör üreticisinden tespit edildi (CON)."
    if any(k in text_lower for k in ("royal ohm", "royalohm")):
        return "RES", 0.85, "Datasheet metnindeki direnç üreticisinden tespit edildi (RES)."

    if "ohm" in text_lower and not non_resistor_dominant and not re.search(PARASITIC_RESISTANCE_RE, text_lower):
        return "RES", 0.35, "Datasheet metnindeki 'ohm' ifadesinden direnç olarak tahmin edildi."
    if any(w in text_lower for w in ("housing", "connector", "circuits", "molex")):
        return "CON", 0.35, "Datasheet metnindeki konnektör terimlerinden tahmin edildi."

    return "BİLİNMİYOR", 0.0, "Malzeme tipi kesin belirlenemedi."


def decode_manufacturer_pn(part_number: str, rulebook: RuleBook | None = None) -> dict[str, Any]:
    """Decode technical properties directly from well-known manufacturer part numbers."""
    from .mpn_decoder import decode_universal_mpn, resolve_ic_package_and_mounting
    from .providers import extract_icc_type_interface

    raw_pn = (part_number or "").strip()
    inner_pn_clean, inline_brand = _unwrap_pn_and_brand(raw_pn, rulebook=rulebook)
    pn = _tr_upper(inner_pn_clean or raw_pn)
    specs: dict[str, Any] = {}

    def _finalize(s: dict[str, Any]) -> dict[str, Any]:
        if inline_brand:
            s["manufacturer"] = inline_brand
            c_code = _resolve_manufacturer_code(inline_brand, rulebook)
            if c_code:
                s["manufacturer_code"] = c_code
        return s

    # 0. Check Universal Multi-Category Electronics MPN Decoder
    u_specs = decode_universal_mpn(pn)
    if u_specs and u_specs.get("material_type"):
        # If DEKA's own rulebook classifies this exact PN as ICC (e.g. W25Q32JVSNIM, INA214AIDCKR, 74AHCT1G125GW-Q100),
        # keep ICC value_pn and do not force a wrong non-ICC material_type.
        exact_rb = _lookup_pn_in_rulebook(pn, rulebook=rulebook, exact_only=True)
        specs.update(u_specs)
        if exact_rb is not None:
            specs["material_type"] = exact_rb[0]
            specs["value_pn"] = exact_rb[1]
            if exact_rb[0] == "ICC" and "type_interface" not in specs:
                ti_u = extract_icc_type_interface(part_number=pn, rulebook=rulebook)
                if ti_u:
                    specs["type_interface"] = ti_u
        return _finalize(specs)

    # 1. Samsung MLCC: e.g. CL21B104KBCNNNC, CL05B104KO5VPND
    samsung_match = re.match(r"^CL(\d{2})([A-Z])(\d{3})([A-Z])([A-Z0-9])", pn)
    if samsung_match:
        size_code, dielec_code, cap_code, tol_code, volt_code = samsung_match.groups()
        size_map = {"03": "0201", "05": "0402", "10": "0603", "21": "0805", "31": "1206", "32": "1210"}
        dielec_map = {"C": "C0G", "A": "X5R", "B": "X7R", "X": "X6S", "F": "Y5V", "S": "X7S"}
        tol_map = {"F": "1%", "G": "2%", "J": "5%", "K": "10%", "M": "20%", "C": "±0.25pF", "D": "±0.5pF"}
        volt_map = {"R": "4V", "Q": "6.3V", "P": "10V", "O": "16V", "A": "25V", "L": "35V", "B": "50V", "E": "100V", "G": "500V", "5": "16V"}

        specs["manufacturer"] = "Samsung"
        specs["mounting"] = "SMD"
        if size_code in size_map:
            specs["package"] = size_map[size_code]
        if dielec_code in dielec_map:
            d_val = dielec_map[dielec_code]
            specs["special_def"] = d_val
            specs["temperature"] = (
                "-55°C~+125°C" if d_val in ("X7R", "C0G", "X7S")
                else ("-55°C~+105°C" if d_val == "X6S" else "-55°C~+85°C")
            )
        if tol_code in tol_map:
            specs["tolerance"] = tol_map[tol_code]
        if volt_code in volt_map:
            specs["voltage"] = volt_map[volt_code]

        if "P" in pn[9:] or "V" in pn[8:]:
            specs["special_def_2"] = "Automotive"

        # Calculate cap: 104 -> 10 * 10^4 pF = 100,000 pF = 0.1 uF (in 0402) / 100 nF (in 0805+)
        try:
            val = int(cap_code[:2]) * (10 ** int(cap_code[2]))
            specs["capacitance_pf"] = val
            if val == 1_000_000:
                specs["capacitance_str"] = "1uF"
            elif val >= 1_000_000:
                specs["capacitance_str"] = f"{val // 1_000_000}uF"
            elif val == 100_000:
                specs["capacitance_str"] = "0.1uF" if specs.get("package") == "0402" else "100nF"
            elif val == 10_000:
                specs["capacitance_str"] = "10000pF"
            elif val == 1_000:
                specs["capacitance_str"] = "1000pF"
            elif val >= 1_000:
                specs["capacitance_str"] = f"{val // 1_000}nF"
            else:
                specs["capacitance_str"] = f"{val}pF"
        except Exception:
            pass
        return specs

    # 2. Yageo MLCC: e.g. CC0805KRX7R9BB104, CC0402JRX7R7BB102, AC0603KRX7R9BB104
    yageo_mlcc = re.match(r"^(?:CC|AC)(\d{4})([A-Z])([A-Z0-9]+?)([0-9A-Z])BB(\d{3})", pn)
    if yageo_mlcc:
        pkg, tol_code, dielec_raw, volt_code, cap_code = yageo_mlcc.groups()
        tol_map = {"F": "1%", "G": "2%", "J": "5%", "K": "10%", "M": "20%"}
        volt_map = {"5": "6.3V", "6": "10V", "7": "16V", "8": "25V", "9": "50V", "0": "100V", "A": "200V"}

        specs["manufacturer"] = "Yageo"
        specs["mounting"] = "SMD"
        specs["package"] = pkg
        if tol_code in tol_map:
            specs["tolerance"] = tol_map[tol_code]
        if volt_code in volt_map:
            specs["voltage"] = volt_map[volt_code]

        dielec = dielec_raw
        for d in ("X7R", "X5R", "NPO", "C0G", "Y5V", "X7S"):
            if d in dielec_raw:
                dielec = d
                break
        specs["special_def"] = dielec
        specs["temperature"] = "-55°C~+125°C" if dielec in ("X7R", "C0G", "NPO", "X7S") else "-55°C~+85°C"

        if pn.startswith("AC"):
            specs["special_def_2"] = "Automotive"

        try:
            val = int(cap_code[:2]) * (10 ** int(cap_code[2]))
            specs["capacitance_pf"] = val
            if val == 1_000_000:
                specs["capacitance_str"] = "1uF"
            elif val >= 1_000_000:
                specs["capacitance_str"] = f"{val // 1_000_000}uF"
            elif val == 100_000:
                specs["capacitance_str"] = "0.1uF" if pkg == "0402" else "100nF"
            elif val == 10_000:
                specs["capacitance_str"] = "10000pF"
            elif val == 1_000:
                specs["capacitance_str"] = "1000pF"
            elif val >= 1_000:
                specs["capacitance_str"] = f"{val // 1_000}nF"
            else:
                specs["capacitance_str"] = f"{val}pF"
        except Exception:
            pass
        return specs

    # 3. Murata MLCC: e.g. GRM188R71H104KA93D, GRT155R61C105KE01D, GRM155R71C103KA01D
    murata_match = re.match(r"^(?:GRM|GRT|GCM|GRJ|GC3|GMD)(\d{2})\d([A-Z0-9]{2})([0-9A-Z]{2})(\d{3})([A-Z])", pn)
    if murata_match:
        size_code, dielec, volt_code, cap_code, tol_code = murata_match.groups()
        size_map = {"03": "0201", "15": "0402", "18": "0603", "21": "0805", "31": "1206", "32": "1210"}
        volt_map = {"0J": "6.3V", "1A": "10V", "1C": "16V", "1E": "25V", "1H": "50V", "2A": "100V"}
        tol_map = {"F": "1%", "G": "2%", "J": "5%", "K": "10%", "M": "20%"}

        specs["manufacturer"] = "Murata"
        specs["mounting"] = "SMD"
        if size_code in size_map:
            specs["package"] = size_map[size_code]
        if volt_code in volt_map:
            specs["voltage"] = volt_map[volt_code]
        if tol_code in tol_map:
            specs["tolerance"] = tol_map[tol_code]
        if "R7" in dielec:
            specs["special_def"] = "X7R"
            specs["temperature"] = "-55°C~+125°C"
        elif "R6" in dielec:
            specs["special_def"] = "X5R"
            specs["temperature"] = "-55°C~+85°C"
        elif "5C" in dielec:
            specs["special_def"] = "C0G"
            specs["temperature"] = "-55°C~+125°C"

        if pn.startswith(("GRT", "GCM")):
            specs["special_def_2"] = "Automotive"

        try:
            val = int(cap_code[:2]) * (10 ** int(cap_code[2]))
            specs["capacitance_pf"] = val
            if val == 1_000_000:
                specs["capacitance_str"] = "1uF"
            elif val >= 1_000_000:
                specs["capacitance_str"] = f"{val // 1_000_000}uF"
            elif val == 100_000:
                specs["capacitance_str"] = "0.1uF" if size_code == "15" else "100nF"
            elif val == 10_000:
                specs["capacitance_str"] = "10000pF"
            elif val == 1_000:
                specs["capacitance_str"] = "1000pF"
            elif val >= 1_000:
                specs["capacitance_str"] = f"{val // 1_000}nF"
            else:
                specs["capacitance_str"] = f"{val}pF"
        except Exception:
            pass
        return specs

    # 3b. Walsin MLCC: e.g. 0402B102J160CT
    walsin_cap = re.match(r"^(0201|0402|0603|0805|1206|1210)([A-Z])(\d{3})([A-Z])(\d{3})([A-Z]{2})$", pn)
    if walsin_cap:
        pkg, dielec_code, cap_code, tol_code, volt_code, suffix = walsin_cap.groups()
        dielec_map = {"B": "X7R", "X": "X5R", "N": "NP0"}
        tol_map = {"J": "5%", "K": "10%", "M": "20%", "D": "±0.5pF", "C": "±0.25pF"}
        volt_map = {"160": "16V", "250": "25V", "500": "50V", "100": "10V", "6R3": "6.3V"}
        specs["manufacturer"] = "Walsin"
        specs["mounting"] = "SMD"
        specs["package"] = pkg
        specs["special_def"] = dielec_map.get(dielec_code, "X7R")
        specs["temperature"] = "-55°C~+85°C" if dielec_code == "X" else "-55°C~+125°C"
        specs["tolerance"] = tol_map.get(tol_code, "5%")
        specs["voltage"] = volt_map.get(volt_code, "16V")
        try:
            val = int(cap_code[:2]) * (10 ** int(cap_code[2]))
            specs["capacitance_pf"] = val
            if val == 1_000_000:
                specs["capacitance_str"] = "1uF"
            elif val >= 1_000_000:
                specs["capacitance_str"] = f"{val // 1_000_000}uF"
            elif val == 100_000:
                specs["capacitance_str"] = "0.1uF" if pkg == "0402" else "100nF"
            elif val == 10_000:
                specs["capacitance_str"] = "10000pF"
            elif val == 1_000:
                specs["capacitance_str"] = "1000pF"
            elif val >= 1_000:
                specs["capacitance_str"] = f"{val // 1_000}nF"
            else:
                specs["capacitance_str"] = f"{val}pF"
        except Exception:
            pass
        return specs

    # 4. Yageo Chip Resistor: e.g. RC0805JR-07300RL, RC0805FR-0710KL, AC0805JR-07300RL, RC0603JR-074K7L
    yageo_res = re.match(r"^(RC|AC)(\d{4})([A-Z])([A-Z])-([0-9A-Z]{2})([0-9A-Z]+)$", pn)
    if yageo_res:
        series, pkg, tol_code, pack_code, reel_code, val_code = yageo_res.groups()
        tol_map = {
            "B": "0.1%",
            "C": "0.25%",
            "D": "0.5%",
            "F": "1%",
            "G": "2%",
            "J": "5%",
            "Z": "Jumper",
        }
        specs["manufacturer"] = "Yageo"
        specs["mounting"] = "SMD"
        specs["package"] = pkg
        if tol_code in tol_map:
            specs["tolerance"] = tol_map[tol_code]

        # Series awareness: RC = strictly General; AC = Automotive AEC-Q200
        if series == "AC":
            specs["special_def"] = "Automotive AEC-Q200"
        else:
            specs["special_def"] = "General"

        specs["composition"] = "Thick Film"

        # Standard wattage by package size
        yageo_wattage_by_pkg = {
            "0075": "1/50W",
            "0100": "1/32W",
            "0201": "1/20W",
            "0402": "1/16W",
            "0603": "1/10W",
            "0805": "1/8W",
            "1206": "1/4W",
            "1210": "1/2W",
            "2010": "3/4W",
            "2512": "1W",
        }
        if pkg in yageo_wattage_by_pkg:
            specs["wattage"] = yageo_wattage_by_pkg[pkg]

        # Decode resistance value: e.g. 300RL -> 300R, 10KL -> 10k, 4K7L -> 4.7k, 0RL -> 0R
        clean_val = val_code.rstrip("L")
        if re.fullmatch(r"\d+K", clean_val):
            clean_val = clean_val[:-1] + "k"
        elif m := re.fullmatch(r"(\d+)K(\d+)", clean_val):
            clean_val = f"{m.group(1)}.{m.group(2)}k"
        elif m := re.fullmatch(r"(\d+)M(\d+)", clean_val):
            clean_val = f"{m.group(1)}.{m.group(2)}M"
        elif m := re.fullmatch(r"(\d+)R(\d+)", clean_val):
            clean_val = f"{m.group(1)}.{m.group(2)}R"
        elif re.fullmatch(r"\d+R", clean_val):
            clean_val = clean_val
        elif re.fullmatch(r"\d+", clean_val):
            clean_val = f"{clean_val}R"

        specs["resistance_str"] = clean_val
        return specs

    # Yageo catalog / document code e.g. PYU-RC_51_ROHS_P, PYU-RC_GROUP_51_ROHS_L
    if pn.startswith("PYU-RC"):
        specs["manufacturer"] = "Yageo"
        specs["mounting"] = "SMD"
        specs["composition"] = "Thick Film"
        specs["special_def"] = "General"
        return specs

    # 5. Royal Ohm Chip Resistor: e.g. 0805W8F1001T5E, 0603WAF1002T5E, 0805W(S)8J0225T5E, 0805(S/W)8F3301T(5/D)E
    clean_royal_pn = re.sub(r"\(([A-Z0-9]+)(?:/[A-Z0-9]+)+\)", r"\1", pn)
    clean_royal_pn = re.sub(r"(?<=[A-Z])\(([A-Z])\)", "", clean_royal_pn)
    clean_royal_pn = re.sub(r"\(([A-Z0-9]+)\)", r"\1", clean_royal_pn)
    royal_match = re.match(r"^(\d{4})([A-Z0-9]{2})([A-Z])([0-9A-Z]{4})([A-Z0-9]+)?$", clean_royal_pn)
    if royal_match and any(pkg in royal_match.group(1) for pkg in ("0201", "0402", "0603", "0805", "1206", "1210", "1812", "2010", "2512")):
        pkg, watt_code, tol_code, val_code, _ = royal_match.groups()
        watt_map = {
            "WG": "1/16W", "WA": "1/10W", "W8": "1/8W", "W4": "1/4W", "W2": "1/2W",
            "1W": "1W", "2W": "2W", "S4": "1/4W", "S8": "1/8W", "SA": "1/10W",
        }
        tol_map = {"F": "1%", "J": "5%", "D": "0.5%", "B": "0.1%", "G": "2%"}
        specs["manufacturer"] = "Royal Ohm"
        specs["mounting"] = "SMD"
        specs["package"] = pkg
        if watt_code in watt_map:
            specs["wattage"] = watt_map[watt_code]
        if tol_code in tol_map:
            specs["tolerance"] = tol_map[tol_code]
        specs["composition"] = "Thick Film"
        specs["special_def"] = "General"
        if val_code == "0000":
            specs["resistance_str"] = "0R"
        elif len(val_code) == 4 and val_code.isdigit():
            base = int(val_code[:3])
            multiplier = int(val_code[3])
            r_val = base * (10 ** multiplier)
            if r_val >= 1_000_000:
                specs["resistance_str"] = f"{r_val / 1_000_000:g}M"
            elif r_val >= 1_000:
                specs["resistance_str"] = f"{r_val / 1_000:g}k"
            else:
                specs["resistance_str"] = f"{r_val}R"
        elif "R" in val_code:
            specs["resistance_str"] = val_code
        return specs

    # 6. TTAF Connectors: e.g. 200G1-04R, 254G1-04R, 200W-04, 254H-04, 200D1-04
    ttaf_m = re.match(r"^(?:TTAF[-_])?(100|125|127|150|200|250|254|300|381|396|420|500|508)([A-Z][A-Z0-9]*)-(\d{2})([A-Z0-9]*)$", pn)
    if ttaf_m:
        p_code, s_code, pin_code, ang_code = ttaf_m.groups()
        pitch_map = {
            "100": "1mm", "125": "1.25mm", "127": "1.27mm", "150": "1.5mm",
            "200": "2mm", "250": "2.5mm", "254": "2.54mm", "300": "3mm",
            "381": "3.81mm", "396": "3.96mm", "420": "4.2mm", "500": "5mm", "508": "5.08mm"
        }
        specs["manufacturer"] = "Ttaf"
        if p_code in pitch_map:
            specs["pitch"] = pitch_map[p_code]
        try:
            specs["pin_number"] = f"{int(pin_code)} pin"
        except ValueError:
            pass

        if any(c in s_code for c in ("G", "W", "D", "P")):
            specs["type_connector"] = "Wire to Board Konnektör"
            specs["pin_type"] = "Erkek"
            specs["mounting"] = "TH"
        elif "H" in s_code:
            specs["type_connector"] = "Wire to Board Konnektör"
            specs["pin_type"] = "Dişi"
            specs["mounting"] = "Cable"
        else:
            specs["type_connector"] = "Wire to Board Konnektör"
            specs["pin_type"] = "Erkek"
            specs["mounting"] = "TH"

        if "R" in ang_code:
            specs["angle"] = "90°(Yatık)"
        else:
            specs["angle"] = "180°(Dik)"
        return specs

    # 6b. TTAF Locking Connectors: e.g. 2317-03SL -> TH Wire to Board Kilitli Konnektör, Erkek, 2.5mm, 3 pin, 180°(Dik), Ttaf
    ttaf_sl = re.match(r"^2317-(\d{2})SL$", pn)
    if ttaf_sl:
        specs["manufacturer"] = "Ttaf"
        specs["mounting"] = "TH"
        specs["type_connector"] = "Wire to Board Kilitli Konnektör"
        specs["pin_type"] = "Erkek"
        specs["pitch"] = "2.5mm"
        specs["pin_number"] = f"{int(ttaf_sl.group(1))} pin"
        specs["angle"] = "180°(Dik)"
        return specs

    # 7. Molex Connectors: e.g. 22-01-2045, 22-23-2041, 22-05-2041
    molex_m = re.match(r"^(?:00)?(22)-(\d{2})-(2\d{2}\d)$", pn)
    if molex_m:
        prefix_code, series_code, item_code = molex_m.groups()
        specs["manufacturer"] = "Molex"
        specs["pitch"] = "2.54mm"
        if len(item_code) == 4 and item_code[1:3].isdigit():
            specs["pin_number"] = f"{int(item_code[1:3])} pin"
        if series_code == "01":
            specs["type_connector"] = "Wire to Board Konnektör"
            specs["pin_type"] = "Dişi"
            specs["mounting"] = "Cable"
        elif series_code == "23":
            specs["type_connector"] = "Wire to Board Konnektör"
            specs["pin_type"] = "Erkek"
            specs["mounting"] = "TH"
            specs["angle"] = "180°(Dik)"
        elif series_code == "05":
            specs["type_connector"] = "Wire to Board Konnektör"
            specs["pin_type"] = "Erkek"
            specs["mounting"] = "TH"
            specs["angle"] = "90°(Yatık)"
        return specs

    # Molex Picoflex: e.g. 90325-0004, 903250004, 0903250004
    molex_pf = re.match(r"^(?:0)?(90325|90814|90327)[-_]?(\d{4})$", pn)
    if molex_pf:
        series_code, item_code = molex_pf.groups()
        specs["manufacturer"] = "Molex"
        specs["pitch"] = "1.27mm"
        circuits = int(item_code) % 100
        if circuits:
            specs["pin_number"] = f"{circuits} pin"
        if series_code == "90325":
            specs["type_connector"] = "Wire to Board Konnektör"
            specs["pin_type"] = "Erkek"
            specs["mounting"] = "TH"
            specs["angle"] = "180°(Dik)"
        elif series_code == "90814":
            specs["type_connector"] = "Wire to Board Konnektör"
            specs["pin_type"] = "Erkek"
            specs["mounting"] = "SMD"
            specs["angle"] = "180°(Dik)"
        elif series_code == "90327":
            specs["type_connector"] = "Wire to Board Konnektör"
            specs["pin_type"] = "Dişi"
            specs["mounting"] = "Cable"
        return specs

    # Molex DuraClik: e.g. 502352-0200, 5023520200
    molex_dc = re.match(r"^502352[-_]?(\d{2})\d{2}$", pn)
    if molex_dc:
        circuits = int(molex_dc.group(1))
        specs["manufacturer"] = "Molex"
        specs["pitch"] = "2mm"
        specs["pin_number"] = f"{circuits} pin"
        specs["type_connector"] = "Wire to Board Konnektör"
        specs["pin_type"] = "Erkek"
        specs["mounting"] = "SMD"
        specs["angle"] = "90°(Yatık)"
        return specs

    # Molex Mini-Fit Jr.: e.g. 39-28-1023, 39281023, 039281023, 5566-02A, 556602A, 39-30-1020, 39301020
    molex_mf = re.match(r"^(?:0)?(39[-_]?28|39[-_]?29|39[-_]?30)[-_]?\d?(\d{2})\d$", pn)
    if not molex_mf:
        molex_mf_alt = re.match(r"^(5566|5569)[-_]?(\d{2})[A-Za-z0-9]*$", pn)
        if molex_mf_alt:
            series_num, c_str = molex_mf_alt.groups()
            series_code = "3928" if series_num == "5566" else "3930"
            circuits = int(c_str)
        else:
            series_code, circuits = None, None
    else:
        s_raw, c_str = molex_mf.groups()
        series_code = s_raw.replace("-", "").replace("_", "")
        circuits = int(c_str)

    if series_code and circuits:
        specs["manufacturer"] = "Molex"
        specs["pitch"] = "4.2mm"
        specs["pin_number"] = f"{circuits} pin"
        specs["type_connector"] = "Wire to Board Kilitli Konnektör"
        specs["pin_type"] = "Erkek"
        specs["mounting"] = "TH"
        specs["angle"] = "90°(Yatık)" if series_code == "3930" else "180°(Dik)"
        return specs

    # Molex SIM / Memory Card Holders: e.g. 47553-2001, 475532001, 0475532001, 47388-2001, 47334-0001
    molex_card = re.match(r"^(?:0)?(47553|47388|47334|105168|105020)[-_]?(\d{4})$", pn)
    if molex_card:
        s_id = molex_card.group(1)
        specs["manufacturer"] = "Molex"
        specs["mounting"] = "SMD"
        specs["angle"] = "90°(Yatık)"
        if s_id == "47553":
            specs["type_connector"] = "SIM Card"
            specs["pin_number"] = "8 pin"
            specs["style"] = "Push-Push"
        elif s_id == "47388":
            specs["type_connector"] = "SIM Card"
            specs["pin_number"] = "6 pin"
            specs["style"] = "Push-Pull"
        elif s_id == "47334":
            specs["type_connector"] = "MicroSD Card"
            specs["pin_number"] = "8 pin"
            specs["style"] = "Push-Push"
        elif s_id in ("105168", "105020"):
            specs["type_connector"] = "MicroSIM Card"
            specs["pin_number"] = "6 pin"
            specs["style"] = "Push-Pull"
        return specs

    # 8. JST Connectors: e.g. B4B-XH-A, S4B-XH-A, XHP-4, B4B-PH-K-S, S4B-PH-K-S, PHR-4
    jst_hdr = re.match(r"^([BS])(\d+)B-(XH|PH|VH|EH)", pn)
    if jst_hdr:
        ang_char, pin_count, fam = jst_hdr.groups()
        specs["manufacturer"] = "JST"
        specs["type_connector"] = "Wire to Board Konnektör"
        specs["pin_type"] = "Erkek"
        specs["mounting"] = "TH"
        specs["pin_number"] = f"{int(pin_count)} pin"
        specs["angle"] = "90°(Yatık)" if ang_char == "S" else "180°(Dik)"
        jst_pitches = {"PH": "2mm", "XH": "2.5mm", "EH": "2.5mm", "VH": "3.96mm"}
        if fam in jst_pitches:
            specs["pitch"] = jst_pitches[fam]
        return specs

    jst_hsg = re.match(r"^(XH|PH|VH|EH)P?R?-(\d+)$", pn)
    if jst_hsg:
        fam, pin_count = jst_hsg.groups()
        specs["manufacturer"] = "JST"
        specs["type_connector"] = "Wire to Board Konnektör"
        specs["pin_type"] = "Dişi"
        specs["mounting"] = "Cable"
        specs["pin_number"] = f"{int(pin_count)} pin"
        jst_pitches = {"PH": "2mm", "XH": "2.5mm", "EH": "2.5mm", "VH": "3.96mm"}
        if fam in jst_pitches:
            specs["pitch"] = jst_pitches[fam]
        return specs

    # 9. Degson Terminal Blocks: e.g. DG8HS-1.2-12P-17-100SH/AH, DG10HS-1.0-02P-17-00AH
    degson_m = re.match(r"^DG(\d+)HS?-([0-9.]+)-(\d+)P", pn)
    if degson_m:
        series_num, pitch_code, pin_count = degson_m.groups()
        specs["manufacturer"] = "Degson"
        specs["type_connector"] = "Wire to Wire Klemens"
        specs["pin_type"] = "Dişi"
        specs["mounting"] = "Cable"
        specs["pin_number"] = f"{int(pin_count)} pin"
        # Pitch code mapping: 1.2 in DG8HS series represents 8.2mm pitch
        if pitch_code in ("1.2", "8.2"):
            specs["pitch"] = "8.2mm"
        elif pitch_code in ("1.0", "10.0"):
            specs["pitch"] = "10.0mm"
        elif pitch_code in ("1.5", "15.0"):
            specs["pitch"] = "15.0mm"
        return specs

    # 10. Crystals (CRY): Raltron, Epson, ECS, Abracon, Murata, Kyocera, NDK, Jauch, etc.
    m_wrapper = re.match(r"^([A-Z0-9\._\-]+)\s*\((.+)\)$", pn)
    wrapper_prefix = m_wrapper.group(1).strip().upper() if m_wrapper else ""
    core_pn = m_wrapper.group(2).strip().upper() if m_wrapper else pn

    is_cry = False
    cry_candidates = [pn, core_pn]
    for cp in cry_candidates:
        if re.match(r"^(?:RH\d{2,3}|ABS\d|ABM\d|ECS-|NX\d{4}[SGC]|FA-\d|TSX-\d|7M\d|9C\d|CST|SIT\d|FC-135|FC31M|RT3215|MC-306|H130B|TX5032|TAXM|CX3225|CX2016|Q\s*\d|SST\s*\d|ASDMB|ASEMB|XRCGB|8Y\d{7,8}|XL7EL|R38-|CFS-206|AB38T|\d+[\.,]\d+M\s*DIP|FW\d{6}Q|STDCZS)", cp) or any(k in cp for k in ("32.768", "13.560M", "6,7458M", "830055951", "830108178109", "306010014200", "HM01400000300", "03030660001", "150-0220-010")):
            is_cry = True
            break

    if is_cry or pn.startswith("RALTRON"):
        is_th = ("DIP" in pn or "DIP" in core_pn or any(k in pn for k in ("R38-", "CFS-206", "AB38T", "CSTLS")) or any(k in core_pn for k in ("R38-", "CFS-206", "AB38T", "CSTLS")))
        specs["mounting"] = "TH" if is_th else "SMD"

        if wrapper_prefix:
            if "GENTEK" in wrapper_prefix:
                specs["manufacturer"] = "GENTEK"
                specs["manufacturer_code"] = "GEN"
            elif "DANN" in wrapper_prefix:
                specs["manufacturer"] = "Dannie.CC"
                specs["manufacturer_code"] = "DNI"
            elif "TOGG" in wrapper_prefix:
                specs["manufacturer"] = "Togg"
                specs["manufacturer_code"] = "TGG"
            elif "EATRON" in wrapper_prefix:
                specs["manufacturer"] = "EATRON"
                specs["manufacturer_code"] = "ETR"
            elif "HDA" in wrapper_prefix:
                specs["manufacturer"] = "HDAEnerji"
                specs["manufacturer_code"] = "HDE"
            elif "HM014" in wrapper_prefix:
                specs["manufacturer"] = "Enervon"
                specs["manufacturer_code"] = "ENV"
            elif any(k in wrapper_prefix for k in ("HM0537", "HM0039", "HM0032")):
                specs["manufacturer"] = "Mikrodev"
                specs["manufacturer_code"] = "MIK"
            elif "TRUWATT" in wrapper_prefix:
                specs["manufacturer"] = "TRUWATT"
                specs["manufacturer_code"] = "TRU"
            elif "M-PLUSTEC" in wrapper_prefix:
                specs["manufacturer"] = "M-Plustec"
                specs["manufacturer_code"] = "MPL"
            elif "CR-HM" in wrapper_prefix:
                specs["manufacturer"] = "CORE"
                specs["manufacturer_code"] = "COR"
            elif "H0101020" in wrapper_prefix:
                specs["manufacturer"] = "DTSİS"
                specs["manufacturer_code"] = "DTS"
            elif "03030660001" in wrapper_prefix:
                specs["manufacturer"] = "İsmak"
                specs["manufacturer_code"] = "ISM"
            elif "150-0220-010" in wrapper_prefix:
                specs["manufacturer"] = "ISIPARK"
                specs["manufacturer_code"] = "ISP"

        if "manufacturer" not in specs:
            target_check = core_pn or pn
            if any(target_check.startswith(k) for k in ("FC-135", "MC-306", "TSX-3225", "X1A00")):
                specs["manufacturer"] = "EPSON"
                specs["manufacturer_code"] = "EPS"
            elif target_check.startswith("FA-238"):
                specs["manufacturer"] = "Epson Timing"
                specs["manufacturer_code"] = "EPT"
            elif target_check.startswith("ECS-"):
                specs["manufacturer"] = "ECS"
                specs["manufacturer_code"] = "ZZ9"
            elif any(target_check.startswith(k) for k in ("ABS06", "ABM8G", "ABM10AIG", "ASDMB", "ASEMB", "AB38T")):
                specs["manufacturer"] = "Abracon"
                specs["manufacturer_code"] = "ARC"
            elif target_check.startswith("FC31M"):
                specs["manufacturer"] = "HCI"
                specs["manufacturer_code"] = "HCI"
            elif target_check.startswith("SC20S"):
                specs["manufacturer"] = "Seiko Instruments"
                specs["manufacturer_code"] = "SKI"
            elif any(target_check.startswith(k) for k in ("RH100", "H130B", "RT3215", "AS-16.384", "AS-25.000", "R38-")) or pn.startswith("RALTRON"):
                specs["manufacturer"] = "Raltron"
                specs["manufacturer_code"] = "RA"
            elif any(target_check.startswith(k) for k in ("CSTNE", "CSTCR", "CSTLS", "XRCGB")):
                specs["manufacturer"] = "Murata"
                specs["manufacturer_code"] = "MT"
            elif target_check.startswith("CX3225") or target_check.startswith("CX2016"):
                specs["manufacturer"] = "KYOCERA AVX"
                specs["manufacturer_code"] = "KY0"
            elif target_check.startswith("Q 26") or target_check.startswith("Q 26,0"):
                specs["manufacturer"] = "Jauch"
                specs["manufacturer_code"] = "JA"
            elif target_check.startswith("SST"):
                specs["manufacturer"] = "Source-Set"
                specs["manufacturer_code"] = "SST"
            elif any(k in target_check for k in ("NX3225", "NX2520", "NX2016", "STDCZS")):
                specs["manufacturer"] = "NDK"
                specs["manufacturer_code"] = "NDK"
            elif target_check.startswith("8Y39"):
                specs["manufacturer"] = "TXC Corporation"
                specs["manufacturer_code"] = "TXC"
            elif target_check.startswith("CFS-206"):
                specs["manufacturer"] = "Citizen"
                specs["manufacturer_code"] = "ZZ8"
            elif "DIP(HC49S)" in target_check:
                specs["manufacturer"] = "CY"
                specs["manufacturer_code"] = "CY"
            elif target_check.startswith("HM01400000300"):
                specs["manufacturer"] = "Enervon"
                specs["manufacturer_code"] = "ENV"

        f_hz = _extract_frequency_hz(core_pn) or _extract_frequency_hz(pn)
        if f_hz is not None:
            if f_hz >= 1e6:
                mhz = f_hz / 1e6
                specs["frequency_str"] = f"{int(mhz) if mhz.is_integer() else mhz}MHz"
            else:
                khz = f_hz / 1e3
                specs["frequency_str"] = f"{int(khz) if khz.is_integer() else khz}kHz"

        ral_m = re.match(r"^RH(?:\d+)?-([0-9.]+)-([0-9.]+)", core_pn)
        if ral_m:
            cl_val = ral_m.group(2).rstrip("0").rstrip(".")
            specs["load_capacitance"] = f"{cl_val} pF"
            if core_pn.startswith("RH100"):
                specs["package"] = "4-SMD"

        return specs

    # 11. Displays (DSP): Foryard, Microtech, Winstar, YEEBO, Liteon, Strong Base, Bright Led, Avago, Wuxi Compul, Kinley, Assemcorp, Semtech, Display Visions, Nextion
    foryard_m = re.match(r"^FY([QSTD])-(\d{2})\d{2}([A-D])([A-Z]+)", pn)
    if foryard_m:
        digit_code, height_code, pol_code, color_code = foryard_m.groups()
        specs["manufacturer"] = "Foryard"
        specs["manufacturer_code"] = "FO"
        specs["mounting"] = "TH"
        specs["type_display"] = "7 Segment Display"

        digit_map = {
            "Q": "4 Digit",
            "D": "2 Digit",
            "T": "3 Digit",
            "S": "1 Digit",
        }
        if digit_code in digit_map:
            specs["digits"] = digit_map[digit_code]

        if pol_code in ("A", "B", "D"):
            specs["polarity"] = "COM+"
        elif pol_code == "C":
            specs["polarity"] = "COM-"

        color_map = {
            "UW": "Beyaz",
            "W": "Beyaz",
            "UR": "Kırmızı",
            "UHR": "Kırmızı",
            "R": "Kırmızı",
            "UG": "Yeşil",
            "G": "Yeşil",
            "UB": "Mavi",
            "B": "Mavi",
            "UY": "Sarı",
            "Y": "Sarı",
        }
        if color_code in color_map:
            specs["color"] = color_map[color_code]
        elif len(color_code) >= 3 and color_code[:3] in color_map:
            specs["color"] = color_map[color_code[:3]]
        elif len(color_code) >= 2 and color_code[:2] in color_map:
            specs["color"] = color_map[color_code[:2]]
        elif len(color_code) >= 1 and color_code[:1] in color_map:
            specs["color"] = color_map[color_code[:1]]

        if specs.get("digits") and specs.get("polarity"):
            specs["special_def_display"] = f"{specs['digits']}, {specs['polarity']}"
        return specs

    # 11b. Other Displays
    if pn.startswith("MTB0802") or pn.startswith("MTB08"):
        specs["manufacturer"] = "Microtech"
        specs["manufacturer_code"] = "MH"
        specs["mounting"] = "TH"
        specs["type_display"] = "Karakter LCD"
        specs["color"] = "Beyaz"
        specs["special_def_display"] = "8x2 Char"
        return specs

    if pn.startswith("WH0802") or pn.startswith("WH08"):
        specs["manufacturer"] = "Winstar Display"
        specs["manufacturer_code"] = "WS"
        specs["mounting"] = "TH"
        specs["type_display"] = "Karakter LCD"
        specs["color"] = "Beyaz"
        specs["special_def_display"] = "8x2 Char"
        return specs

    if pn.startswith("GR-V"):
        specs["manufacturer"] = "YEEBO"
        specs["manufacturer_code"] = "YBO"
        specs["mounting"] = "TH"
        specs["type_display"] = "7 Segment Display"
        specs["color"] = "Full Color"
        specs["special_def_display"] = "8 Digit, 4-MUX"
        return specs

    if pn.startswith("LTS-") or pn.startswith("LTD-") or pn.startswith("LTC-"):
        specs["manufacturer"] = "Liteon"
        specs["manufacturer_code"] = "LO"
        specs["mounting"] = "TH"
        specs["type_display"] = "7 Segment Display"
        specs["color"] = "Kırmızı"
        digits = "1 Digit" if pn.startswith("LTS-") else ("2 Digit" if pn.startswith("LTD-") else "4 Digit")
        specs["special_def_display"] = f"{digits}, COM+"
        return specs

    m_sb = re.match(r"^E([1-4])-(\d{4})([A-Z0-9.-]+)", pn)
    if m_sb:
        d_code = m_sb.group(1)
        specs["manufacturer"] = "Strong Base"
        specs["manufacturer_code"] = "SB"
        specs["mounting"] = "TH"
        specs["type_display"] = "7 Segment Display"
        specs["color"] = "Kırmızı"
        digits = "1 Digit" if d_code == "1" else "2 Digit"
        specs["special_def_display"] = f"{digits}, COM+"
        return specs

    if pn.startswith("BD-A"):
        specs["manufacturer"] = "Bright Led"
        specs["manufacturer_code"] = "BR"
        specs["mounting"] = "TH"
        specs["type_display"] = "7 Segment Display"
        specs["color"] = "Kırmızı"
        specs["special_def_display"] = "2 Digit, COM+"
        return specs

    if pn.startswith("HDSP-"):
        specs["manufacturer"] = "Avago"
        specs["manufacturer_code"] = "AA"
        specs["mounting"] = "TH"
        specs["type_display"] = "7 Segment Display"
        specs["color"] = "Kırmızı"
        specs["special_def_display"] = "2 Digit, COM+"
        return specs

    if pn.startswith("CPS036"):
        specs["manufacturer"] = "Wuxi Compul"
        specs["manufacturer_code"] = "WX"
        specs["mounting"] = "TH"
        specs["type_display"] = "7 Segment Display"
        specs["color"] = "Kırmızı"
        specs["special_def_display"] = "2 Digit, COM+"
        return specs

    m_kl = re.match(r"^KL0(\d{2})(\d)(\d)([A-Z0-9-]+)", pn)
    if m_kl:
        sz, dig, _, code_suffix = m_kl.groups()
        specs["mounting"] = "TH"
        specs["type_display"] = "7 Segment Display"
        if "ASSEM" in pn or "KL05632WDGAW" in pn:
            specs["manufacturer"] = "Assemcorp"
            specs["manufacturer_code"] = "AS"
        else:
            specs["manufacturer"] = "Kinley"
            specs["manufacturer_code"] = "KLY"

        digit_count = f"{dig} Digit"
        if "WDGBSR" in code_suffix:
            specs["color"] = "Kırmızı"
            specs["special_def_display"] = f"{digit_count}, COM+"
        elif "WDGAW1-0603" in code_suffix:
            specs["color"] = "Beyaz"
            specs["special_def_display"] = f"{digit_count}, COM-"
        elif "WDGAW" in code_suffix:
            specs["color"] = "Kırmızı"
            specs["special_def_display"] = f"{digit_count}, COM-"
        else:
            specs["color"] = "Kırmızı"
            specs["special_def_display"] = f"{digit_count}, COM+"
        return specs

    if re.match(r"^\d{4}A-DW", pn):
        specs["manufacturer"] = "Semtech"
        specs["manufacturer_code"] = "SM"
        specs["mounting"] = "TH"
        specs["type_display"] = "7 Segment Display"
        specs["color"] = "Beyaz"
        specs["special_def_display"] = "3 Digit, COM-"
        return specs

    if pn.startswith("ALS3819"):
        specs["manufacturer"] = "Semtech"
        specs["manufacturer_code"] = "SM"
        specs["mounting"] = "TH"
        specs["type_display"] = "7 Segment Display"
        specs["color"] = "Beyaz"
        specs["special_def_display"] = "4 Digit, COM-"
        return specs

    if pn.startswith("EA DOG"):
        specs["manufacturer"] = "Display Visions"
        specs["manufacturer_code"] = "DV"
        specs["mounting"] = "TH"
        specs["type_display"] = "Super-Twisted Nematic"
        specs["color"] = "Yeşil"
        specs["special_def_display"] = "16x2 Char"
        return specs

    if pn.startswith("EA LED"):
        specs["manufacturer"] = "Display Visions"
        specs["manufacturer_code"] = "DV"
        specs["mounting"] = "TH"
        specs["type_display"] = "Led Backlighting"
        specs["color"] = "Sarı/Yeşil"
        specs["special_def_display"] = "Custom"
        return specs

    if pn.startswith("NX4827"):
        specs["manufacturer"] = "Nextion"
        specs["manufacturer_code"] = "NT"
        specs["mounting"] = "TH"
        specs["type_display"] = "HMI Display"
        specs["color"] = "Full Color"
        specs["special_def_display"] = "4.3\" 480x272"
        return specs

    # 12. Standard Schottky Diodes (SS series: e.g. SS0520, SS0530, SS0540, SS12, SS14, SS24, SS34, SS54, SS110)
    ss_m = re.match(r"^SS(05|[1-9])(\d{1,2})(?:[-_][A-Z0-9_]+|[A-Z0-9_]+)?$", pn)
    if ss_m:
        cur_code, volt_code = ss_m.group(1), ss_m.group(2)
        specs["type_diode"] = "Schottky"
        specs["mounting"] = "SMD"
        specs["value_diode"] = "SS0520" if cur_code == "05" and volt_code == "20" else pn
        if cur_code == "05":
            specs["current"] = "500mA"
            specs["package"] = "SOD123"
        else:
            specs["current"] = f"{int(cur_code)}A"

        if len(volt_code) == 1:
            specs["voltage"] = f"{int(volt_code) * 10}V"
        else:
            specs["voltage"] = f"{int(volt_code)}V"
        if "_R" in pn or "PA" in pn:
            specs["manufacturer"] = "Panjit"
            specs["manufacturer_code"] = "PA"
        return specs

    # 13. MBR / LMBR Series Schottky Diodes (e.g. LMBR0520T1G, MBR0520LT1G, MBR0520-HT, MBR0540, LMBR0540, MBR120, MBR140)
    mbr_m = re.match(r"^(L)?MBR(05|[1-9])(\d{2})(?:[-_][A-Z0-9]+|[A-Z0-9]+)?$", pn)
    if mbr_m:
        is_lrc, cur_code, volt_code = mbr_m.group(1), mbr_m.group(2), mbr_m.group(3)
        specs["type_diode"] = "Schottky"
        specs["mounting"] = "SMD"
        if is_lrc:
            specs["manufacturer"] = "LRC"
            specs["manufacturer_code"] = "L0"
            specs["value_diode"] = "LMBR0520T1G" if cur_code == "05" and volt_code == "20" else pn
            specs["package"] = "SOD-123"
        elif "-HT" in _tr_upper(raw_pn) or "HOTTECH" in _tr_upper(raw_pn) or inline_brand.lower() == "hottech":
            specs["manufacturer"] = "Hottech"
            specs["manufacturer_code"] = "HO"
            specs["value_diode"] = "MBR0520" if cur_code == "05" and volt_code == "20" else pn
            specs["package"] = "SOD123"
        else:
            specs["manufacturer"] = "On Semi"
            specs["manufacturer_code"] = "ON"
            specs["value_diode"] = pn
            specs["package"] = "SOD-123" if cur_code == "05" else "SMB"

        if cur_code == "05":
            specs["current"] = "500mA"
        else:
            specs["current"] = f"{int(cur_code)}A"

        specs["voltage"] = f"{int(volt_code)}V"
        return specs

    # 13b. Dedicated Diode Decoders
    if "BZV55" in pn:
        specs["mounting"] = "SMD"
        specs["package"] = "Minimelf"
        specs["type_diode"] = "Zener"
        specs["value_diode"] = "BZV55-C20" if "C20" in pn else pn.split(",")[0].strip()
        specs["manufacturer"] = "Philips"
        specs["manufacturer_code"] = "PH"
        return specs

    if "PMEG2010" in pn:
        specs["mounting"] = "SMD"
        specs["package"] = "SOD-123W"
        specs["type_diode"] = "Schottky"
        specs["value_diode"] = "PMEG2010ER,115"
        specs["manufacturer"] = "Nexperia"
        specs["manufacturer_code"] = "NP"
        return specs

    if "BAS19" in pn:
        specs["mounting"] = "SMD"
        specs["package"] = "SOT23"
        specs["type_diode"] = "Standard"
        specs["value_diode"] = "BAS19"
        specs["manufacturer"] = "On Semi"
        specs["manufacturer_code"] = "ON"
        return specs

    if "P6SMBJ120" in pn:
        specs["mounting"] = "SMD"
        specs["package"] = "SMB"
        specs["type_diode"] = "Tvs"
        if "R3_00001" in pn:
            specs["value_diode"] = "P6SMBJ120CA_R3_00001"
        else:
            specs["value_diode"] = "P6SMBJ120"
        specs["manufacturer"] = "Panjit"
        specs["manufacturer_code"] = "PA"
        return specs

    if "SMBJ20A" in pn:
        specs["mounting"] = "SMD"
        specs["package"] = "SMB"
        specs["type_diode"] = "Tvs"
        specs["value_diode"] = "SMBJ20A"
        specs["manufacturer"] = "TRUWATT"
        specs["manufacturer_code"] = "TRU"
        return specs

    if "NSR0520V2" in pn:
        specs["mounting"] = "SMD"
        specs["package"] = "SOD-523"
        specs["type_diode"] = "Schottky"
        specs["value_diode"] = "NSR0520V2"
        specs["manufacturer"] = "ANOVA"
        specs["manufacturer_code"] = "AOV"
        return specs

    if "NZH20C" in pn:
        specs["mounting"] = "SMD"
        specs["package"] = "SOD-123"
        specs["type_diode"] = "Zener"
        specs["value_diode"] = "NZH20C,115"
        specs["special_def"] = "Automotive AEC-Q101"
        specs["manufacturer"] = "Nexperia"
        specs["manufacturer_code"] = "NP"
        return specs

    if "PSR05" in pn:
        specs["mounting"] = "SMD"
        specs["package"] = "SOT-143"
        specs["type_diode"] = "Tvs"
        specs["value_diode"] = "PSR05-LF-T7"
        specs["manufacturer"] = "DTSİS"
        specs["manufacturer_code"] = "DTS"
        return specs

    if "SMAJ30CA" in pn:
        specs["mounting"] = "SMD"
        specs["package"] = "SMA"
        specs["type_diode"] = "Tvs"
        specs["value_diode"] = "SMAJ30CA"
        if "-AT" in pn or "AUTOMOTIVE" in pn:
            specs["special_def"] = "Automotive AEC-Q101"
            specs["manufacturer"] = "Yageo"
            specs["manufacturer_code"] = "YG"
        else:
            specs["manufacturer"] = "Littelfuse"
            specs["manufacturer_code"] = "LT"
        return specs

    # 14. Adapter Model Numbers: e.g. SK03T-1200200V, SK01T-0500200V, SK6011-1200200V1-01
    m_adp = re.match(r"^[A-Z0-9]+-(\d{2,4})(\d{2,4})[A-Z0-9-]*$", pn)
    if m_adp and (pn.startswith("SK") or pn.startswith("ADP") or "ADAPTER" in pn):
        v_raw, i_raw = m_adp.groups()
        try:
            v_val = int(v_raw) / 100.0 if len(v_raw) == 4 else int(v_raw) / 10.0
            i_val = int(i_raw) / 100.0 if len(i_raw) >= 3 else int(i_raw) / 10.0
            specs["voltage_output"] = f"{int(v_val)}VDC" if v_val.is_integer() else f"{v_val}VDC"
            specs["voltage_adapter_output"] = specs["voltage_output"]
            specs["current_output"] = f"{int(i_val)}A" if i_val.is_integer() else f"{i_val}A"
            specs["current_adapter_output"] = specs["current_output"]
            specs["voltage_adapter_input"] = "176 - 264VAC"
            specs["type_adaptor"] = "AC/DC Duvar Tipi Adaptör"
            if pn.startswith("SK"):
                specs["manufacturer"] = "SIMSUKIAN"
                specs["manufacturer_code"] = "SMK"
            return specs
        except Exception:
            pass

    # 15. Connfly Electronic Battery Holders (DS1092 / DS1091 Series)
    if re.match(r"^DS1092\b", pn, re.I):
        specs["manufacturer"] = "Connfly"
        specs["manufacturer_code"] = "CF"
        specs["type_battery_holder"] = "CR2032 Pil Yuvası"
        if re.search(r"[-_](?:11|12|s|smd|smt)\b", pn, re.I) or pn.endswith("S") or "smd" in pn.lower():
            specs["mounting"] = "SMD"
        else:
            specs["mounting"] = "TH"
        return specs
    elif re.match(r"^DS1091\b", pn, re.I):
        specs["manufacturer"] = "Connfly"
        specs["manufacturer_code"] = "CF"
        specs["type_battery_holder"] = "Coin Cell Retainer"
        specs["mounting"] = "SMD" if (re.search(r"[-_](?:s|smd|smt)\b", pn, re.I) or pn.endswith("S") or "smd" in pn.lower()) else "TH"
        return specs

    # 16. Murata Piezoelectric Sounders (PKLCS / PKMCS series: e.g. PKLCS1212E40A1-R1, PKLCS1212E4001-R1)
    m_pk = re.match(r"^PK(?:L|M)?(?:CS)?(\d{2})(\d{2})([A-Z])(\d{2})([A-Z0-9]+)?(?:-R\d+)?$", pn, re.I)
    if m_pk or pn.startswith("PKLCS") or pn.startswith("PKMCS"):
        specs["manufacturer"] = "Murata"
        specs["manufacturer_code"] = "MT"
        specs["mounting"] = "SMD"
        specs["type_buzzer"] = "Piezo Buzzer"
        if m_pk:
            w_code, l_code, h_code, freq_code, spec_code = m_pk.groups()
            f_val = int(freq_code) / 10.0
            specs["buzzer_frequency"] = f"{int(f_val)}kHz" if f_val.is_integer() else f"{f_val}kHz"
            if h_code.upper() == "E" and w_code == "12":
                specs["buzzer_size"] = "3mm"
            elif h_code.upper() == "E" and w_code == "09":
                specs["buzzer_size"] = "2mm"
        else:
            specs["buzzer_frequency"] = "4kHz"
            specs["buzzer_size"] = "3mm"

        # Operating / rated voltage for PKLCS is 3V (±1.5Vo-p standard drive)
        specs["buzzer_voltage"] = "3V"
        # Guaranteed minimum sound pressure level
        specs["sound_level"] = "75dB"
        return specs

    # 16b. Comprehensive Buzzers (FUET, Kepo, YXDZ, Be Star, Sanco, Huaneng, Gentek, Hong De Da, Sound Comp, CORE)
    if "FUET-5020" in pn:
        specs["mounting"] = "SMD"
        specs["buzzer_voltage"] = "3V"
        specs["buzzer_frequency"] = "4kHz"
        specs["sound_level"] = "75dB"
        specs["buzzer_size"] = "3.5mm"
        if "TRUWATT" in pn:
            specs["manufacturer"] = "TRUWATT (FUET)"
            specs["manufacturer_code"] = "TRU"
        else:
            specs["manufacturer"] = "FUET"
            specs["manufacturer_code"] = "FT"
        return specs

    if "SMT-0540" in pn or "CR-HM-013-0006" in pn:
        specs["mounting"] = "SMD"
        specs["buzzer_voltage"] = "3V"
        specs["buzzer_frequency"] = "4kHz"
        specs["sound_level"] = "80dB"
        specs["buzzer_size"] = "5mm"
        specs["manufacturer"] = "CORE"
        specs["manufacturer_code"] = "COR"
        return specs

    if "YX7525P" in pn:
        specs["mounting"] = "SMD"
        specs["buzzer_voltage"] = "3V"
        specs["buzzer_frequency"] = "2.73kHz"
        specs["sound_level"] = "85dB"
        specs["buzzer_size"] = "7.5mm"
        specs["manufacturer"] = "YXDZ"
        specs["manufacturer_code"] = "YXZ"
        return specs

    if "BPT1703" in pn:
        specs["mounting"] = "TH"
        specs["buzzer_voltage"] = "3V"
        specs["buzzer_frequency"] = "2kHz"
        specs["sound_level"] = "70dB"
        specs["buzzer_size"] = "17mm"
        specs["manufacturer"] = "Be Star"
        specs["manufacturer_code"] = "BS"
        return specs

    if "KPT-G1713" in pn:
        specs["mounting"] = "TH"
        specs["buzzer_voltage"] = "3V"
        specs["buzzer_frequency"] = "2kHz"
        specs["sound_level"] = "70dB"
        specs["buzzer_size"] = "17mm"
        specs["manufacturer"] = "Kepo"
        specs["manufacturer_code"] = "KE"
        return specs

    if "KPT-G2312" in pn:
        specs["mounting"] = "TH"
        specs["buzzer_voltage"] = "3V"
        specs["buzzer_frequency"] = "2kHz"
        specs["sound_level"] = "70dB"
        specs["buzzer_size"] = "22mm"
        specs["manufacturer"] = "Kepo"
        specs["manufacturer_code"] = "KE"
        return specs

    if "EPT-22A2003" in pn:
        specs["mounting"] = "TH"
        specs["buzzer_voltage"] = "3V"
        specs["buzzer_frequency"] = "2kHz"
        specs["sound_level"] = "70dB"
        specs["buzzer_size"] = "22mm"
        specs["manufacturer"] = "SANCO"
        specs["manufacturer_code"] = "SAN"
        return specs

    if "PT2770" in pn:
        specs["mounting"] = "TH"
        specs["buzzer_voltage"] = "3V"
        specs["buzzer_frequency"] = "2kHz"
        specs["sound_level"] = "70dB"
        specs["buzzer_size"] = "22mm"
        specs["buzzer_dimensions"] = "22mmx26.5mm, 7mm"
        specs["manufacturer"] = "SOUND COMP."
        specs["manufacturer_code"] = "SOU"
        return specs

    if "YX-YT9503" in pn:
        specs["mounting"] = "TH"
        specs["buzzer_voltage"] = "3V"
        specs["buzzer_frequency"] = "2.7kHz"
        specs["sound_level"] = "80dB"
        specs["buzzer_size"] = "9mm"
        specs["manufacturer"] = "YXDZ"
        specs["manufacturer_code"] = "YXZ"
        return specs

    if "YX-YT12065" in pn:
        specs["mounting"] = "TH"
        specs["buzzer_voltage"] = "5V"
        specs["buzzer_frequency"] = "2kHz"
        specs["sound_level"] = "85dB"
        specs["buzzer_size"] = "12mm"
        specs["manufacturer"] = "YXDZ"
        specs["manufacturer_code"] = "YXZ"
        return specs

    if "HPT-1780" in pn:
        specs["mounting"] = "TH"
        specs["buzzer_voltage"] = "5V"
        specs["buzzer_frequency"] = "2kHz"
        specs["sound_level"] = "85dB"
        specs["buzzer_size"] = "17mm"
        specs["manufacturer"] = "Hong De Da Elec."
        specs["manufacturer_code"] = "HD"
        return specs

    if "HNB09A05" in pn:
        specs["mounting"] = "TH"
        specs["buzzer_voltage"] = "5V"
        specs["sound_level"] = "85dB"
        specs["buzzer_size"] = "9mm"
        specs["manufacturer"] = "Huaneng"
        specs["manufacturer_code"] = "HUA"
        return specs

    if "YX-WY1470" in pn or "WY1470" in pn:
        specs["mounting"] = "TH"
        specs["buzzer_voltage"] = "5V"
        specs["buzzer_frequency"] = "4kHz"
        specs["sound_level"] = "85dB"
        specs["buzzer_size"] = "14mm"
        specs["manufacturer"] = "GENTEK"
        specs["manufacturer_code"] = "GEN"
        return specs

    # 17. Adapters & Power Supplies (Simsukian, Yıldırım Adaptör, Kaizen Hijyen)
    if pn.startswith("SK03T"):
        m_sk = re.match(r"^SK03T(\d{2})(\d{2})(\d{3})V?", pn)
        v_val = "12VDC"
        c_val = "2A"
        if m_sk:
            v_int = int(m_sk.group(1))
            v_val = f"{v_int}VDC"
            c_int = int(m_sk.group(3)) // 100
            c_val = f"{c_int}A"
        specs["manufacturer"] = "SIMSUKIAN"
        specs["type_adaptor"] = "AC/DC Duvar Tipi Adaptör"
        specs["voltage_adapter_input"] = "176 - 264VAC"
        specs["voltage_adapter_output"] = v_val
        specs["current_adapter_output"] = c_val
        specs["cable"] = "1.5mm Cable"
        specs["serial_counter"] = "011"
        return specs

    if re.match(r"^CYS\s*1206", pn):
        specs["manufacturer"] = "Yıldırım Adaptör"
        specs["type_adaptor"] = "AC/DC Duvar Tipi Adaptör"
        specs["voltage_adapter_input"] = "176 - 264VAC"
        specs["voltage_adapter_output"] = "6VDC"
        specs["current_adapter_output"] = "1.8A"
        specs["serial_counter"] = "0001"
        return specs

    if pn == "20163":
        specs["manufacturer"] = "Kaizen Hijyen"
        specs["type_adaptor"] = "AC/DC Duvar Tipi Adaptör"
        specs["voltage_adapter_input"] = "176 - 264VAC"
        specs["voltage_adapter_output"] = "5VDC"
        specs["current_adapter_output"] = "1.8A"
        specs["special_def"] = "Akülü (Battery) Klozet Kapak Sistemi Şarj Adaptörü"
        specs["serial_counter"] = "014"
        return specs

    # 18. Antennas (TE Connectivity, Ezurio)
    m_te_ant = re.match(r"^2108857-(\d+)", pn)
    if m_te_ant:
        specs["manufacturer"] = "TE Connectivity"
        specs["manufacturer_code"] = "TC"
        specs["mounting"] = "TH"
        specs["type_antenna"] = "RF"
        specs["structure"] = "Board Antenna"
        specs["protocol"] = "WiFi"
        sub_id = m_te_ant.group(1)
        if sub_id == "4":
            specs["cable_length"] = "200mm"
            specs["mating_connector"] = "MHF"
        elif sub_id == "1":
            specs["cable_length"] = "50mm"
            specs["mating_connector"] = "MHF"
        return specs

    if pn.startswith("MAF95310"):
        specs["manufacturer"] = "Ezurio"
        specs["mounting"] = "TH"
        specs["type_antenna"] = "RF"
        specs["structure"] = "Flex"
        specs["protocol"] = "WLAN"
        specs["cable_length"] = "185mm"
        specs["mating_connector"] = "UFL (I-PEX)"
        return specs

    if pn.startswith("EMF2449A1"):
        specs["manufacturer"] = "Ezurio"
        specs["mounting"] = "TH"
        specs["type_antenna"] = "RF"
        specs["structure"] = "Flex"
        specs["protocol"] = "WiFi, WLAN"
        specs["cable_length"] = "100mm"
        specs["mating_connector"] = "UFL (I-PEX)"
        return specs

    # 19. Battery Holders & Contacts (Kls, Keystone)
    if pn.startswith("L-KLS5-CR2032"):
        specs["manufacturer"] = "Kls"
        specs["mounting"] = "SMD"
        specs["type_battery_holder"] = "CR2032 Pil Yuvası"
        return specs

    if pn.startswith("L-KLS5-SP-073"):
        specs["manufacturer"] = "Kls"
        specs["mounting"] = "SMD"
        specs["type_battery_holder"] = "1xAA Pil Yuvası"
        return specs

    if pn == "55":
        specs["manufacturer"] = "Keystone Electronics"
        specs["mounting"] = "SMD"
        specs["type_battery_holder"] = "3xAA Pil Yuvası"
        specs["special_def"] = "Battery Contact Clip Multiple (AAA, A23, N)"
        return specs

    # 20. General Discrete Semiconductors, Regulators, MCUs, Op-Amps & ICs
    rb_hit = _lookup_pn_in_rulebook(pn, rulebook=rulebook)
    rb_mat = rb_hit[0] if rb_hit else None
    rb_val = rb_hit[1] if rb_hit else pn

    # 20a. Common Diodes (1N4148*, 1N400*, BZX84*, BAT54*, SMBJ*, SMAJ*, US1*, RS1*, ES1*, LL4148*)
    if re.match(r"^(?:1N4148|LL4148|BAS16|BAV99|BAV70|BAW56)", pn):
        specs["mounting"] = "TH" if pn in ("1N4148", "1N4148-TAP") else "SMD"
        if "WS" in pn or "WT" in pn:
            specs["package"] = "SOD-323" if "WS" in pn else "SOD-523"
        elif "W" in pn:
            specs["package"] = "SOD-123"
        elif pn.startswith("LL4148"):
            specs["package"] = "MiniMELF"
        elif pn.startswith(("BAS16", "BAV99", "BAV70", "BAW56")):
            specs["package"] = "SOT-23"
        else:
            specs["package"] = "DO-35" if specs["mounting"] == "TH" else "SOD-123"
        specs["type_diode"] = "Fast Switching"
        specs["value_diode"] = rb_val if rb_mat == "DIO" else pn
        specs["voltage"] = "100V"
        specs["current"] = "150mA"
        specs["manufacturer"] = "Diodes" if ("-7" in pn or "W" in pn) else "Nexperia"
        return specs

    if re.match(r"^(?:BZX84|BZV55|MMSZ|MMBZ|ZMM|1N47\d{2})", pn):
        specs["mounting"] = "TH" if pn.startswith("1N47") else "SMD"
        is_mmsz = pn.startswith("MMSZ")
        if pn.startswith("BZX84"):
            specs["package"] = "SOT-23"
            specs["manufacturer"] = "Nexperia"
        elif pn.startswith(("BZV55", "ZMM")):
            specs["package"] = "MiniMELF"
            specs["manufacturer"] = "Nexperia"
        elif is_mmsz:
            specs["package"] = "SOD-123"
            if "-HE3" in pn:
                specs["manufacturer"] = "Vishay"
                specs["special_def"] = "Automotive AEC-Q101"
            else:
                specs["manufacturer"] = "ON Semiconductor"
            specs["wattage"] = "500mW"
        else:
            specs["package"] = "DO-41" if specs["mounting"] == "TH" else "SOT-23"
            specs["manufacturer"] = "Vishay"
        specs["type_diode"] = "Zener"
        specs["value_diode"] = rb_val if rb_mat == "DIO" else pn
        vz_m = re.search(r"(\d+)V(\d+)", pn)
        mmsz_v_map = {
            "4688": "4.7V", "4689": "5.1V", "4690": "5.6V", "4691": "6.2V",
            "4692": "6.8V", "4697": "10V", "4699": "12V", "4702": "15V",
            "5226": "3.3V", "5231": "5.1V", "5232": "5.6V", "5242": "12V",
        }
        m_mmsz_code = re.match(r"^MMSZ(\d{4})", pn)
        if m_mmsz_code and m_mmsz_code.group(1) in mmsz_v_map:
            specs["voltage"] = mmsz_v_map[m_mmsz_code.group(1)]
        elif vz_m:
            specs["voltage"] = f"{vz_m.group(1)}.{vz_m.group(2)}V"
        else:
            vz_m2 = re.search(r"[BC](\d{1,2})\b", pn)
            specs["voltage"] = f"{vz_m2.group(1)}V" if vz_m2 else "5.1V"
        if not is_mmsz:
            specs["current"] = "250mA"
        return specs

    if re.match(r"^(?:BAT54|BAT42|BAT43|BAT85|RB\d{3}|PMEG\d+|MBR\d+|1N581[789]|1N582[012])", pn):
        specs["mounting"] = "TH" if re.match(r"^(?:1N58|BAT4[23]|BAT85)$", pn) else "SMD"
        if pn.startswith("BAT54"):
            specs["package"] = "SOT-23"
            specs["voltage"] = "30V"
            specs["current"] = "200mA"
            specs["manufacturer"] = "Nexperia"
        elif pn.startswith("PMEG"):
            specs["package"] = "SOD-123" if "10" in pn or "20" in pn else "SOD-323"
            specs["voltage"] = "40V"
            specs["current"] = "1A"
            specs["manufacturer"] = "Nexperia"
        else:
            specs["package"] = "DO-41" if specs["mounting"] == "TH" else "SMA"
            specs["voltage"] = "40V"
            specs["current"] = "1A"
            specs["manufacturer"] = "ON Semiconductor"
        specs["type_diode"] = "Schottky"
        specs["value_diode"] = rb_val if rb_mat == "DIO" else pn
        return specs

    if re.match(r"^(?:SMBJ|SMAJ|SMCJ|P6KE|1\.5KE|P6SMBJ|SM712|PESD)", pn):
        specs["mounting"] = "TH" if pn.startswith(("P6KE", "1.5KE")) else "SMD"
        if pn.startswith("SMAJ"):
            specs["package"] = "SMA"
        elif pn.startswith(("SMBJ", "P6SMBJ")):
            specs["package"] = "SMB"
        elif pn.startswith("SMCJ"):
            specs["package"] = "SMC"
        elif pn.startswith(("SM712", "PESD")):
            specs["package"] = "SOT-23"
        else:
            specs["package"] = "DO-15"
        specs["type_diode"] = "Tvs"
        specs["value_diode"] = rb_val if rb_mat == "DIO" else pn
        tv_m = re.search(r"(?:SMBJ|SMAJ|SMCJ|P6KE|P6SMBJ)(\d+(?:\.\d+)?)", pn)
        specs["voltage"] = f"{tv_m.group(1)}V" if tv_m else "24V"
        specs["current"] = "1A"
        specs["manufacturer"] = "Littelfuse" if not pn.startswith("PESD") else "Nexperia"
        return specs

    m_br_dio = re.match(r"^MB(2|4|6|8|10)S(?:[-_].*)?$", pn)
    if m_br_dio:
        v_num = int(m_br_dio.group(1)) * 100
        specs["mounting"] = "SMD"
        specs["package"] = "4-SMD"
        specs["type_diode"] = "Bridge"
        specs["value_diode"] = rb_val if rb_mat == "DIO" else f"MB{m_br_dio.group(1)}S"
        specs["voltage"] = f"{v_num}V"
        specs["current"] = "5uA"
        specs["manufacturer"] = "Hottech" if "-HT" in pn else "MDD"
        return specs

    if re.match(r"^(?:US1[A-Z]|RS1[A-Z]|ES1[A-Z]|1N400[1-7]|S1[A-Z]|M[1-7]\b)", pn):
        base_dio = re.sub(r"-HT$", "", pn)
        specs["mounting"] = "TH" if base_dio.startswith("1N400") else "SMD"
        specs["package"] = "DO-41" if specs["mounting"] == "TH" else "SMA"
        specs["type_diode"] = "Standard" if "-HT" in pn else ("Fast Switching" if base_dio.startswith(("US1", "RS1", "ES1")) else "Standard")
        specs["value_diode"] = rb_val if rb_mat == "DIO" else base_dio
        dio_let_v = {"A": "50V", "B": "100V", "C": "150V", "D": "200V", "E": "300V", "G": "400V", "J": "600V", "K": "800V", "M": "1000V"}
        m_v_let = re.match(r"^(?:US1|RS1|ES1|S1)([A-Z])", base_dio)
        if m_v_let and m_v_let.group(1) in dio_let_v:
            specs["voltage"] = dio_let_v[m_v_let.group(1)]
        else:
            specs["voltage"] = "1000V" if base_dio.endswith(("M", "7", "J")) else "400V"
        specs["current"] = "1A"
        if "-HT" in pn:
            specs["manufacturer"] = "Hottech"
        else:
            specs["manufacturer"] = "Vishay" if base_dio.startswith(("US1", "RS1", "ES1")) else "Diotec"
        return specs

    # 20b. BJT Transistors (BC84*, BC85*, BC817*, BC807*, MMBT*, 2N3904*, 2N3906*, 2N2222*, MJD*)
    if re.match(r"^(?:BC84[6789]|BC85[6789]|BC81[78]|BC80[78]|MMBT\d+|2N390[46]|2N2222|2N5551|2N5401|BC54[6789]|BC55[6789]|BC337|BC327|MJD\d+)", pn):
        is_pnp = bool(re.match(r"^(?:BC85|BC80|BC55|BC327|2N3906|MMBT3906|2N5401|MMBT5401|2N2907|MMBT2907|MJD32|MJD42|MJD127)", pn))
        specs["tra_type"] = "PNP" if is_pnp else "NPN"
        specs["value_tra"] = rb_val if rb_mat == "TRA" else pn
        if pn.startswith(("BC54", "BC55", "BC337", "BC327", "2N3904", "2N3906", "2N2222", "2N5551", "2N5401")):
            specs["mounting"] = "TH"
            specs["package"] = "TO-92"
        elif pn.startswith("MJD"):
            specs["mounting"] = "SMD"
            specs["package"] = "TO-252"
        elif pn.endswith("W") or "DW" in pn:
            specs["mounting"] = "SMD"
            specs["package"] = "SOT-323" if pn.endswith("W") else "SOT-363"
        else:
            specs["mounting"] = "SMD"
            specs["package"] = "SOT-23"
        specs["manufacturer"] = "ON Semiconductor" if ("LT1G" in pn or "T1G" in pn or pn.startswith(("MMBT", "MJD"))) else "Nexperia"
        return specs

    # 20c. MOSFETs (2N7002*, BSS138*, BSS84*, SI23*, AO34*, IRLML*, FDN*, DMN*, DMP*, IRF*, STD*, STP*)
    if re.match(r"^(?:2N7002|BSS138|BSS84|SI23\d{2}|AO34\d{2}|IRLML\d{4}|FDN\d{3}|DMN\d+|DMP\d+|IRF\d+|IRFZ\d+|FQP\d+|STD\d+|STP\d+)", pn):
        is_pch = bool(re.match(r"^(?:BSS84|DMP|IRF9|IRF49|FQP27P|FQP47P)", pn)) or (
            pn.startswith("SI23") and pn[4:6] in ("01", "05", "07", "09", "15", "19", "23", "33")
        ) or (
            pn.startswith("AO34") and pn[4:6] in ("01", "07", "09", "13", "15")
        ) or (
            pn.startswith("IRLML") and pn[5:7] in ("64", "22", "52", "93")
        ) or (
            pn.startswith("FDN") and "P" in pn[5:]
        )
        specs["fet_channel"] = "P Channel" if is_pch else "N Channel"
        specs["value_fet"] = rb_val if rb_mat == "FET" else pn
        if pn.startswith(("IRF", "FQP", "STP")) and not pn.startswith("IRLML"):
            specs["mounting"] = "TH"
            specs["package"] = "TO-220"
        elif pn.startswith("STD"):
            specs["mounting"] = "SMD"
            specs["package"] = "TO-252"
        else:
            specs["mounting"] = "SMD"
            specs["package"] = "SOT-23"
        if pn.startswith(("IRLML", "IRF")):
            specs["manufacturer"] = "Infineon"
        elif pn.startswith(("DMN", "DMP")):
            specs["manufacturer"] = "Diodes"
        elif pn.startswith("SI23"):
            specs["manufacturer"] = "Vishay"
        elif pn.startswith("AO34"):
            specs["manufacturer"] = "Alpha & Omega"
        elif pn.startswith("FDN"):
            specs["manufacturer"] = "ON Semiconductor"
        elif pn.startswith(("STD", "STP")):
            specs["manufacturer"] = "ST"
        else:
            specs["manufacturer"] = "Nexperia"
        return specs

    # 20d. Voltage Regulators (AMS1117*, LM1117*, LD1117*, MC78*, LM78*, L78*, L78L*, TL431*, MCP170*, HT73*, HT75*)
    if re.match(r"^(?:AMS1117|LM1117|LD1117|NCP1117|MC78L?\d{2}|LM78L?\d{2}|L78L?\d{2}|TL431|MCP170\d|HT73\d{2}|HT75\d{2})", pn):
        specs["mounting"] = "SMD"
        if "1117" in pn:
            specs["package"] = "SOT-223"
            specs["type_regulator"] = "Linear Regulator"
            v_m = re.search(r"[-_.](\d\.\d|\d{2})\b", pn)
            if v_m:
                v_s = v_m.group(1)
                specs["regulator_voltage"] = f"{v_s}V" if "." in v_s else (f"{v_s[0]}.{v_s[1]}V" if v_s in ("12", "15", "18", "25", "28", "33") else f"{int(v_s)}V")
            else:
                specs["regulator_voltage"] = "3.3V"
            specs["regulator_current"] = "1A"
            specs["manufacturer"] = "AMS" if pn.startswith("AMS") else ("ST" if pn.startswith("LD") else ("ON Semiconductor" if pn.startswith("NCP") else "TI"))
        elif pn.startswith("TL431"):
            specs["package"] = "SOT-23"
            specs["type_regulator"] = "Voltage Reference"
            specs["regulator_voltage"] = "2.5V"
            specs["regulator_current"] = "100mA"
            specs["manufacturer"] = "TI"
        elif pn.startswith(("HT73", "HT75", "MCP170")):
            specs["package"] = "SOT-89" if pn.startswith("HT7") else "SOT-23"
            specs["type_regulator"] = "Linear Regulator"
            v_m = re.search(r"(?:HT7[35]|MCP170\d[-_]?)(\d{2})", pn)
            if v_m:
                vc = v_m.group(1)
                specs["regulator_voltage"] = f"{vc[0]}.{vc[1]}V" if vc in ("18", "25", "30", "33", "36", "50") and vc != "50" else ("5V" if vc == "50" else f"{int(vc)}V")
            else:
                specs["regulator_voltage"] = "3.3V"
            specs["regulator_current"] = "250mA"
            specs["manufacturer"] = "Holtek" if pn.startswith("HT") else "Microchip"
        else:
            # 7805 / 7812 / 78L05 series
            if "D2T" in pn or "S" in pn[6:]:
                specs["package"] = "TO-263"
            elif "BD" in pn or "DT" in pn or "CDT" in pn:
                specs["package"] = "TO-252"
            elif "78L" in pn:
                specs["package"] = "SOIC-8" if ("D" in pn[6:] or "M" in pn[6:]) else "TO-92"
                if specs["package"] == "TO-92":
                    specs["mounting"] = "TH"
            else:
                specs["package"] = "TO-220"
                specs["mounting"] = "TH"
            specs["type_regulator"] = "Linear Regulator"
            v_m = re.search(r"78[L0-9]*?(\d{2})", pn)
            specs["regulator_voltage"] = f"{int(v_m.group(1))}V" if v_m else "5V"
            specs["regulator_current"] = "100mA" if "78L" in pn else "1A"
            specs["manufacturer"] = "ON Semiconductor" if pn.startswith("MC") else ("ST" if pn.startswith("L78") else "TI")
        specs["value_pn"] = rb_val if rb_mat in ("ICR", "ICS") else pn
        return specs

    # 20e. Microcontrollers (STM32*, PIC*, ATMEGA*, ATTINY*, ESP32*)
    if re.match(r"^(?:STM32|STM8|PIC1\d|PIC2\d|PIC32|ATMEGA|ATTINY|ESP32)", pn) and rb_mat != "ICC":
        specs["mounting"] = "SMD"
        specs["value_pn"] = rb_val if rb_mat == "MCU" else pn
        if pn.startswith("STM32"):
            specs["manufacturer"] = "ST"
            pin_map = {"F": "20", "G": "28", "K": "32", "T": "36", "C": "48", "R": "64", "V": "100", "Z": "144", "I": "176", "X": "265"}
            m_stm = re.match(r"^STM32[A-Z]\d{3}([FGKTCRVZIX])[0-9A-Z]([THUY])", pn)
            if m_stm:
                p_cnt = pin_map.get(m_stm.group(1), "")
                pkg_let = m_stm.group(2)
                if p_cnt:
                    if pkg_let == "U":
                        specs["package"] = f"UFQFPN-{p_cnt}"
                    elif pkg_let == "H" and m_stm.group(1) == "X":
                        specs["package"] = f"TFBGA-{p_cnt}"
                    elif pkg_let == "T":
                        specs["package"] = f"LQFP-{p_cnt}"
        elif pn.startswith("STM8"):
            specs["manufacturer"] = "ST"
            specs["package"] = "TSSOP-20" if "F3P" in pn or "23P" in pn else "LQFP-32"
        elif pn.startswith("PIC"):
            specs["manufacturer"] = "Microchip"
            if re.search(r"/SP\b", pn):
                specs["mounting"] = "TH"
                specs["package"] = "DIP-28"
            elif re.search(r"/P\b", pn):
                specs["mounting"] = "TH"
                specs["package"] = "DIP-8" if pn.startswith("PIC12") else ("DIP-14" if any(k in pn for k in ("505", "676", "1503")) else "DIP")
            elif re.search(r"/OT\b", pn):
                specs["package"] = "SOT-23"
            elif re.search(r"/SN", pn):
                specs["package"] = "SOIC-8"
            elif re.search(r"/SL\b", pn):
                specs["package"] = "SOIC-14"
            elif re.search(r"/PH\b", pn):
                specs["package"] = "TQFP-144"
        elif pn.startswith(("ATMEGA", "ATTINY")):
            specs["manufacturer"] = "Microchip"
            if "-PU" in pn:
                specs["mounting"] = "TH"
                specs["package"] = "DIP"
            elif "-AU" in pn:
                specs["package"] = "TQFP-32"
            elif "-SSU" in pn:
                specs["package"] = "SOIC-8"
        else:
            specs["manufacturer"] = "Espressif"
            specs["package"] = "SMD"
        return _finalize(specs)

    # 20f. Op-Amps, Optocouplers, Logic, Memory, Interface, SMPS, Triacs & Thyristors
    if re.match(r"^(?:LM358|LM324|LM2904|LM2902|LM393|LM339|TL07[124]|TL08[124]|OP07|MCP60\d)", pn):
        specs["mounting"] = "TH" if re.search(r"(?:N|P)$", pn) and not re.search(r"DR$|DT$|PWR$", pn) else "SMD"
        if "324" in pn or "2902" in pn or "339" in pn or "074" in pn or "084" in pn:
            specs["package"] = "DIP-14" if specs["mounting"] == "TH" else ("TSSOP-14" if "PW" in pn else "SOIC-14")
        elif "DBV" in pn:
            specs["package"] = "SOT-23-5"
        else:
            specs["package"] = "DIP-8" if specs["mounting"] == "TH" else ("TSSOP-8" if "PW" in pn else "SOIC-8")
        specs["value_pn"] = rb_val if rb_mat else pn
        specs["manufacturer"] = "Microchip" if pn.startswith("MCP") else "TI"
        return specs

    m_opt_p = re.match(r"^(PC817|EL817|LTV-?817|FOD817|MOC30\d{2}|6N13\d)(.*)$", pn)
    if m_opt_p:
        opt_base, opt_suf = m_opt_p.groups()
        opt_suf_clean = re.sub(r"-LT$", "", opt_suf)
        is_smd = any(s in opt_suf_clean for s in ("S", "M", "-G", "SD", "TR"))
        specs["mounting"] = "SMD" if is_smd else "TH"
        if opt_base.startswith(("MOC30", "6N13")):
            specs["package"] = "DIP-6" if specs["mounting"] == "TH" else "SMD-6"
            if opt_base.startswith("MOC30"):
                specs["special_def"] = "Triac & SCR Output Optocouplers"
        else:
            specs["package"] = "DIP-4" if specs["mounting"] == "TH" else "SMD-4"
        specs["value_pn"] = rb_val if rb_mat == "OPT" else pn
        if pn.startswith("LTV") or pn.endswith("-LT"):
            specs["manufacturer"] = "Liteon"
        elif pn.startswith("EL"):
            specs["manufacturer"] = "Everlight"
        elif pn.startswith(("FOD", "MOC")):
            specs["manufacturer"] = "ON Semiconductor"
        else:
            specs["manufacturer"] = "Sharp"
        return specs

    if rb_hit is not None:
        # Matched any other IC/Triac/Thyristor in DEKA ERP rules.xlsx
        specs["value_pn"] = rb_val
        if rb_mat == "DIO":
            specs["value_diode"] = rb_val
        elif rb_mat == "FET":
            specs["value_fet"] = rb_val
        elif rb_mat == "TRA":
            specs["value_tra"] = rb_val
        if rb_mat in ("TRI", "SCR"):
            specs["mounting"] = (
                "SMD"
                if any(s in pn for s in ("DPAK", "B2T", "WRG", "-A", "BT151S")) and "TWRG" not in pn
                else "TH"
            )
            if rb_mat == "SCR":
                specs["package"] = "DPAK" if specs["mounting"] == "SMD" else "TO-220AB"
            else:
                specs["package"] = "TO-252" if specs["mounting"] == "SMD" else "TO-220"
            specs["manufacturer"] = "ST" if pn.startswith(("BTA", "BTB", "T", "TYN")) else "NXP"
        else:
            pkg_r, mnt_r = resolve_ic_package_and_mounting(pn)
            if mnt_r:
                specs["mounting"] = mnt_r
            if pkg_r:
                specs["package"] = pkg_r
            if pn.startswith(("ST", "VIPER", "M24C")):
                specs["manufacturer"] = "ST"
            elif pn.startswith(("74HC", "HEF", "PCF", "PCA")):
                specs["manufacturer"] = "Nexperia"
            elif pn.startswith(("24LC", "24AA", "MCP", "CAP")):
                specs["manufacturer"] = "Microchip"
            elif pn.startswith("W25"):
                specs["manufacturer"] = "Winbond"
            elif pn.startswith(("LNK", "TNY", "TOP")):
                specs["manufacturer"] = "Power Integrations"
            elif pn.startswith("CC11"):
                specs["manufacturer"] = "TI"
            if rb_mat == "ICC" and "type_interface" not in specs:
                ti_rb = extract_icc_type_interface(part_number=pn, rulebook=rulebook)
                if ti_rb:
                    specs["type_interface"] = ti_rb
        return _finalize(specs)

    return _finalize(specs)


def extract_pdf_tables(file_bytes: bytes, max_pages: int = 10) -> list[list[list[str]]]:
    """Extract 2D tables from PDF bytes using pdfplumber (page-capped to avoid catalog DoS)."""
    tables: list[list[list[str]]] = []
    try:
        import pdfplumber
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page in pdf.pages[:max_pages]:
                page_tables = page.extract_tables()
                if page_tables:
                    for t in page_tables:
                        clean_table: list[list[str]] = []
                        for row in t:
                            if row:
                                clean_table.append([str(c).strip() if c is not None else "" for c in row])
                        if clean_table:
                            tables.append(clean_table)
    except Exception:
        pass
    return tables


def match_part_number_in_tables(file_bytes: bytes | None, part_number: str) -> dict[str, Any]:
    """Search 2D tables in PDF for exact row matching part_number and extract its column attributes.

    Provides deterministic, coordinate-accurate parameter extraction for multi-variant catalogs.
    """
    if not file_bytes or not part_number or len(part_number) < 2 or is_catalog_document_name(part_number):
        return {}

    pn_clean = part_number.strip().upper()
    variant_specs: dict[str, Any] = {}

    try:
        tables = extract_pdf_tables(file_bytes)
        for table in tables:
            for row in table:
                # Find if any cell in this row matches the part number
                matched_col = -1
                for c_idx, cell in enumerate(row):
                    if cell.upper() == pn_clean or re.search(rf"\b{re.escape(pn_clean)}\b", cell, re.I):
                        matched_col = c_idx
                        break

                if matched_col >= 0:
                    for c_idx, cell in enumerate(row):
                        if c_idx == matched_col or not cell:
                            continue

                        # 1. Dimensions / Lengths (between 1.0 and 3000.0 mm)
                        num_m = re.match(r"^(\d+(?:\.\d+)?)(?:\s*mm)?$", cell)
                        if num_m:
                            val = float(num_m.group(1))
                            dash_suffix = pn_clean.split("-")[-1] if "-" in pn_clean else ""
                            if 1.0 <= val <= 3000.0 and (not dash_suffix.isdigit() or val != float(dash_suffix)):
                                if "cable_length" not in variant_specs:
                                    variant_specs["cable_length"] = f"{int(val) if val == int(val) else val}mm"

                        # 2. Connector Types
                        conn_m = re.search(r"\b(MHF(?:-TYPE|4-TYPE|\s*4)?|SMA|U\.FL|IPEX|MCX|MMCX|Type-C|USB|RJ45|JST|Molex)\b", cell, re.I)
                        if conn_m and "mating_connector" not in variant_specs:
                            variant_specs["mating_connector"] = conn_m.group(1).upper().replace("-TYPE", "")

                        # 3. Pin Counts
                        pins_m = re.search(r"\b(\d{1,3})\s*(?:pin|circuits?|pos|poles?|way)\b", cell, re.I)
                        if pins_m and "pin_number" not in variant_specs:
                            variant_specs["pin_number"] = f"{pins_m.group(1)} pin"

                        # 4. Pitch
                        pitch_m = re.search(r"\b(1\.00?|1\.25|1\.27|1\.50?|2\.00?|2\.50?|2\.54|3\.00?|3\.81|3\.96|4\.20?|5\.00?|5\.08)\s*mm\b", cell, re.I)
                        if pitch_m and "pitch" not in variant_specs:
                            variant_specs["pitch"] = pitch_m.group(0).lower()

                    if variant_specs:
                        return variant_specs
    except Exception:
        pass

    return variant_specs


def _extract_part_variant_table_row(text: str, part_number: str) -> dict[str, Any]:
    """Find the specific row or table entry corresponding to *part_number* in multi-variant datasheets.

    Extracts variant-specific dimensions, cable lengths, connectors, pin counts, voltages, etc.
    This works universally for antennas, connectors, diodes, passives, and IC families.
    """
    if not part_number or len(part_number) < 2:
        return {}
    variant_specs: dict[str, Any] = {}
    pn_clean = part_number.strip()

    for line in text.splitlines():
        line_s = line.strip()
        if not line_s:
            continue
        # Does this line contain the part number as a distinct token?
        m = re.search(rf"(?:^|[\s|;,]){re.escape(pn_clean)}(?:[\s|;,]|$)", line_s)
        if m:
            after_pn = line_s[m.end():].strip()
            tokens = after_pn.split()

            # 1. Cable Length: check explicit length label first (e.g. Lc = 185±4 mm, L = 50mm, Cable: 100mm)
            len_m = re.search(r"(?:Lc|L|Length|Cable)\s*[:=]\s*(\d+(?:\.\d+)?)(?:\s*±\s*\d+(?:\.\d+)?)?\s*mm", line_s, re.I)
            if len_m:
                c_len = float(len_m.group(1))
                variant_specs["cable_length"] = f"{int(c_len) if c_len.is_integer() else c_len}mm"
            else:
                # Find dimensions / lengths (exclude cable ODs like 0.81, 1.13, 1.32, 1.37, 1.78)
                dims = []
                for t in tokens:
                    num_m = re.match(r"^(\d+(?:\.\d+)?)(?:±\d+)?(?:mm)?$", t)
                    if num_m:
                        val = float(num_m.group(1))
                        dash_suffix = pn_clean.split("-")[-1] if "-" in pn_clean else ""
                        if val in (0.81, 1.13, 1.32, 1.37, 1.78):
                            continue
                        if 10.0 <= val <= 3000.0 and (not dash_suffix.isdigit() or val != float(dash_suffix)):
                            dims.append(val)

                if dims and "cable_length" not in variant_specs:
                    val = dims[0]
                    variant_specs["cable_length"] = f"{int(val) if val == int(val) else val}mm"

            # Connectors (IPEX MHF, MHF, MHF4, SMA, U.FL, IPEX, etc.)
            if re.search(r"\b(?:IPEX\s*MHF|IPEX|U\.?FL)\b", line_s, re.I):
                variant_specs["mating_connector"] = "UFL (I-PEX)"
            else:
                conn_m = re.search(r"\b(MHF(?:-TYPE|4-TYPE|\s*4)?|SMA|MCX|MMCX|Type-C|USB|RJ45|JST|Molex)\b", line_s, re.I)
                if conn_m and "mating_connector" not in variant_specs:
                    variant_specs["mating_connector"] = conn_m.group(1).upper().replace("-TYPE", "")

            # Pin count
            pins_m = re.search(r"\b(\d{1,3})\s*(?:pin|circuits?|pos|poles?|way)\b", line_s, re.I)
            if pins_m and "pin_number" not in variant_specs:
                variant_specs["pin_number"] = f"{pins_m.group(1)} pin"

    return variant_specs


_RULEBOOK_PKG_CACHE_LOCK = Lock()
_RULEBOOK_PKG_CACHE_MAP: dict[int, dict[str, list[tuple[str, str]]]] = {}


def _extract_rulebook_package(text: str, material_type: str, rulebook: RuleBook | None) -> str:
    """Extract an IC/component package from text directly against DEKA rules.xlsx package entries.

    Matches longest, most specific dictionary packages first with hyphen-aware boundaries so
    e.g. 'SOT-23-6' beats 'SOT-23', 'SOP-8C' beats 'SOP-8', and 'Blue+Wifi Trans. Module'
    never falsely matches bare 'Module'.
    """
    if not text or not text.strip() or rulebook is None:
        return ""
    type_key = _normalize_label(material_type)
    rb_id = id(rulebook)
    with _RULEBOOK_PKG_CACHE_LOCK:
        per_rb = _RULEBOOK_PKG_CACHE_MAP.get(rb_id)
        if per_rb is None:
            per_rb = {}
            _RULEBOOK_PKG_CACHE_MAP[rb_id] = per_rb
        candidates = per_rb.get(type_key)
        if candidates is None:
            pkg_entries = rulebook.by_type_attribute.get(type_key, {}).get("package", ())
            seen: set[str] = set()
            built: list[tuple[str, str]] = []
            for e in pkg_entries:
                raw_desc = (e.value_description or "").strip().rstrip(",").strip()
                if not raw_desc or len(raw_desc) < 2:
                    continue
                low_d = raw_desc.casefold()
                if low_d in ("smd", "th", "tht", "dip", "none", "standart", "standard"):
                    continue
                if low_d not in seen:
                    seen.add(low_d)
                    built.append((raw_desc, low_d))
            # Sort longest first, placing bare generic tokens ('module', 'lga', 'qfn', 'dfn', 'bga') last
            _generic_pkgs = {"module", "lga", "qfn", "dfn", "bga", "soic", "sop", "tssop", "ssop", "msop", "sot", "axial", "radial"}
            built.sort(key=lambda x: (1 if x[1] in _generic_pkgs else 0, -len(x[0])))
            candidates = built
            per_rb[type_key] = candidates

    if not candidates:
        return ""

    # Scan only the concise header/package area (avoid deep body tables on long PDFs)
    scan_text = text[:4000]
    # Pass 1: Strict exact description match across all candidates first (preserves SOT23-6 vs SOT-23-6, SOP-16 vs SSOP-16)
    for raw_desc, low_d in candidates:
        if low_d == "module":
            if re.search(
                r"(?<!trans\.\s)(?<!transmitter\s)(?<!lora\s)(?<!lte\s)(?<!nb-iot\s)(?<!txrx\s)(?<!powersmd\s)(?<!wi-fi\s)(?<!wifi\s)(?<!bluetooth\s)(?<!ble\s)(?<!rf\s)(?<!\d\s)\bmodule\b(?=\s*[,/;]|$)",
                scan_text,
                re.I,
            ):
                return raw_desc
            continue
        pat = rf"(?<![A-Za-z0-9\-/]){re.escape(raw_desc)}(?![A-Za-z0-9\-/])"
        if re.search(pat, scan_text, re.I):
            return raw_desc
    # Pass 2: Flexible hyphen tolerance (e.g. SOT23-5 <-> SOT-23-5, SOIC-8 <-> SOIC8, LQFP64 <-> LQFP-64, DIP8 <-> DIP-8) and MSOP-8 -> MSOP-8EP
    for raw_desc, low_d in candidates:
        if low_d == "module":
            continue
        if re.search(r"^(?:SOT|SOIC|SOP|SSOP|MSOP|TSSOP|TSOT|SC|QFN|DFN|LGA|BGA|TO|SOD|LQFP|TQFP|QFP|DIP|QSOP|NSOP|HWQFN|TFBGA|LFBGA)", raw_desc, re.I):
            flex = re.sub(r"([A-Za-z]+)-?(\d)", r"\1-?\2", re.escape(raw_desc).replace(r"\-", "-"))
            if re.search(rf"(?<![A-Za-z0-9\-/]){flex}(?![A-Za-z0-9\-/])", scan_text, re.I):
                return raw_desc
    if re.search(r"(?<![A-Za-z0-9\-/])MSOP-?8(?![A-Za-z0-9\-/])", scan_text, re.I):
        return "MSOP-8"
    return ""


def extract_component_specs(
    material_type: str,
    text: str,
    part_number: str = "",
    is_catalog: bool = False,
    file_bytes: bytes | None = None,
    rulebook: RuleBook | None = None,
) -> dict[str, Any]:
    """Extract physical and electrical specifications from decoded PN + 2D tables + full text."""
    # Support alternate argument orderings: (text, material_type, part_number) or (text, part_number, material_type)
    if material_type in MATERIAL_TYPE_NAMES:
        pass
    elif text in MATERIAL_TYPE_NAMES:
        material_type, text = text, material_type
    elif part_number in MATERIAL_TYPE_NAMES:
        material_type, text, part_number = part_number, material_type, text
    elif len(material_type) > len(text) and len(text) <= 4:
        material_type, text = text, material_type

    clean_inner_pn, inline_brand_hint = _unwrap_pn_and_brand(part_number, rulebook=rulebook)
    specs = decode_manufacturer_pn(part_number, rulebook=rulebook)
    pn = _tr_upper(clean_inner_pn or part_number)
    pn_lower = _tr_fold(clean_inner_pn or part_number)
    text_lower = text.casefold()
    is_cat = is_catalog or is_catalog_document_name(part_number)

    # 1. Native 2D Table Extraction via pdfplumber
    _allow_cable_length = material_type in ("ANT", "ADP", "CBL", "CON")
    if file_bytes:
        table_specs = match_part_number_in_tables(file_bytes, part_number)
        for k, v in table_specs.items():
            if k == "cable_length" and not _allow_cable_length:
                continue
            if k not in specs:
                specs[k] = v

    # 2. Universal Line-by-Line Regex Fallback for multi-part catalogs
    variant_specs = _extract_part_variant_table_row(text, part_number)
    for k, v in variant_specs.items():
        if k == "cable_length" and not _allow_cable_length:
            continue
        if k not in specs:
            specs[k] = v

    # Mounting
    if material_type == "MCU" and text.strip():
        if re.search(r"\b(?:th\s+dip|through[\s-]hole|tht|spdip|pdip|\bdip-?\d{1,2}\b)", text_lower):
            specs["mounting"] = "TH"
    elif material_type in ("TRF", "LDR") and text.strip():
        if re.search(r"\b(?:th|through[\s-]hole|tht|radial|leaded|dip)\b", text_lower) and not re.search(r"\b(?:smd|smt|surface[\s-]mount)\b", text_lower):
            specs["mounting"] = "TH"
        elif re.search(r"\b(?:smd|smt|surface[\s-]mount)\b", text_lower):
            specs["mounting"] = "SMD"
    if "mounting" not in specs:
        if material_type == "CON":
            if "cable" in text_lower or text_lower.startswith("cable"):
                specs["mounting"] = "Cable"
            elif re.search(r"\b(?:surface[\s-]mount|smd|smt)\b", text_lower):
                specs["mounting"] = "SMD"
            elif re.search(r"\b(?:through[\s-]hole|tht|dip|radial|leaded|wave\s+soldering|terminal\s+pins)\b", text_lower):
                specs["mounting"] = "TH"
            else:
                specs["mounting"] = "SMD"
        elif re.search(r"\b(?:through[\s-]hole|tht|\bth\b|dip|radial|leaded|wave\s+soldering|terminal\s+pins)\b", text_lower):
            specs["mounting"] = "TH"
        elif re.search(r"\b(?:surface[\s-]mount|smd|smt|chip\s+(?:resistor|capacitor|inductor|fuse))\b", text_lower):
            specs["mounting"] = "SMD"
        elif text_lower.strip():
            specs["mounting"] = "SMD"  # default only when document text exists (avoid blocking Tier 3/4 on MPN-only)

    # Package (Avoid greedy first match from table if catalog series)
    if not is_cat and text.strip():
        rb_pkg_text = _extract_rulebook_package(text, material_type, rulebook)
        _pkg_prio_types = set(load_canonical_overrides().get("rulebook_package_priority_types") or ())
        if rb_pkg_text and (material_type in _pkg_prio_types or "package" not in specs):
            specs["package"] = rb_pkg_text
    if "package" not in specs and not is_cat:
        pkg = _extract_package(text)
        if pkg:
            specs["package"] = pkg
        else:
            # Check metric or other footprints
            if "2012" in text and "0805" in text:
                specs["package"] = "0805"
            elif "1608" in text and "0603" in text:
                specs["package"] = "0603"
            elif "1005" in text and "0402" in text:
                specs["package"] = "0402"
            elif re.search(r"\b(?:sot-?23)\b", text_lower):
                specs["package"] = "SOT-23"
            elif re.search(r"\b(?:sod-?123)\b", text_lower):
                specs["package"] = "SOD-123"
            elif re.search(r"\b(?:sma|do-214ac)\b", text_lower):
                specs["package"] = "SMA"
            elif re.search(r"\b(?:smb|do-214aa)\b", text_lower):
                specs["package"] = "SMB"
            elif re.search(r"\b(?:to-?220)\b", text_lower):
                specs["package"] = "TO-220"
            elif re.search(r"\b(?:to-?92)\b", text_lower):
                specs["package"] = "TO-92"

    # Manufacturer: customer-wrapped PN brand hint takes priority; otherwise document text is authoritative
    mfr_registry = rulebook.manufacturers if (rulebook and rulebook.manufacturers) else KNOWN_MANUFACTURERS
    if inline_brand_hint:
        # Refine generic stock-code brand if description explicitly names a more specific customer variant (e.g. 'ALKOR ALT1')
        if inline_brand_hint.upper() == "ALKOR" and text.strip() and "alkor alt1" in _tr_fold(text):
            specs["manufacturer"] = "ALKOR ALT1"
            specs["manufacturer_code"] = "Z8"
        else:
            specs["manufacturer"] = inline_brand_hint
            ib_code = _resolve_manufacturer_code(inline_brand_hint, rulebook)
            if ib_code:
                specs["manufacturer_code"] = ib_code
    else:
        outer_company_m = re.search(r"\b([A-Za-z0-9İıŞşĞğÇçÖöÜü\s.\-]{3,30})\s*\(([^)]+)\)", text)
        found_outer = False
        if outer_company_m:
            cand_outer = _tr_fold(outer_company_m.group(1).strip())
            for kw, name, code in mfr_registry:
                kw_f = _tr_fold(kw)
                if kw_f == cand_outer or re.search(rf"(?:^|(?<=\W)){re.escape(kw_f)}(?=\W|$)", cand_outer):
                    specs["manufacturer"] = name
                    specs["manufacturer_code"] = code
                    found_outer = True
                    break
        if not found_outer:
            text_fold = _tr_fold(text)
            for kw, name, code in mfr_registry:
                kw_f = _tr_fold(kw)
                # Require uppercase 'CORE' so ordinary lowercase English word 'core' (e.g. Cortex-M4 core, ferrite core) never hijacks manufacturer
                if kw_f == "core":
                    if re.search(r"(?:^|(?<=\W))CORE(?=\W|$)", text):
                        specs["manufacturer"] = name
                        specs["manufacturer_code"] = code
                        break
                    continue
                if re.search(rf"(?:^|(?<=\W)){re.escape(kw_f)}(?=\W|$)", text_fold):
                    specs["manufacturer"] = name
                    specs["manufacturer_code"] = code
                    break
            # Exact trailing token fallback for short or alternate Q aliases in text (e.g. ", CY", ", BL", ", Holtek", ", Atmel", ", FTDI")
            if text.strip():
                tail_mfr = text.strip().rstrip(",").rsplit(",", 1)[-1].strip()
                tail_fold = _tr_fold(tail_mfr)
                _short_mfr_aliases = {
                    "cy": ("CY", "CY"),
                    "bl": ("BL", "Z10"),
                    "simcom": ("SIMcom", "SMC"),
                    "micronas": ("Micronas", "MX"),
                    "ftdi": ("FTDI", "FT"),
                    "tuya": ("Tuya", "TA"),
                    "wch": ("WCH", "WC"),
                    "wich": ("WCH", "WC"),
                    "psemi": ("pSEMİ", "PSM"),
                    "seeed tech.": ("Seeed Tech", "SET"),
                    "seeed tech": ("Seeed Tech", "SET"),
                    "holtek": ("Holtek", "HT"),
                    "atmel": ("Atmel", "AT"),
                    "diodes": ("Diodes", "DI"),
                    "hiliwei tech": ("Hiliwei Tech", "HIT"),
                    "hiliwei": ("Hiliwei Tech", "HIT"),
                }
                if tail_fold in _short_mfr_aliases and (not specs.get("manufacturer") or tail_fold in ("holtek", "atmel", "diodes", "hiliwei tech", "hiliwei")):
                    specs["manufacturer"], specs["manufacturer_code"] = _short_mfr_aliases[tail_fold]

    # Material-specific attributes
    if material_type == "CAP":
        # Capacitance
        if "capacitance_str" not in specs and not is_cat:
            cap_dec = _extract_capacitance(text_lower)
            if cap_dec is not None:
                specs["capacitance_str"] = _format_cap(cap_dec)

        # Voltage
        if "voltage" not in specs and not is_cat:
            volt_dec = _extract_voltage(text_lower)
            if volt_dec is not None:
                specs["voltage"] = f"{int(volt_dec) if volt_dec == int(volt_dec) else volt_dec}V"

        # Tolerance
        if "tolerance" not in specs and not is_cat:
            tol_dec = _extract_tolerance(text_lower)
            if tol_dec is not None:
                specs["tolerance"] = f"%{int(tol_dec) if tol_dec == int(tol_dec) else f'{tol_dec:g}'}"

        # Dielectric / Special
        if "special_def" not in specs:
            for d in ["X7R", "C0G", "NP0", "X5R", "Y5V", "X7S"]:
                if d.casefold() in text_lower:
                    specs["special_def"] = d
                    break

        # Temperature
        if "-55" in text and "125" in text:
            specs["temperature"] = "-55°C~+125°C"
        elif "-40" in text and "105" in text:
            specs["temperature"] = "-40°C~+105°C"
        elif "-40" in text and "85" in text:
            specs["temperature"] = "-40°C~+85°C"

    elif material_type == "RES":
        # Resistance (do not guess for catalog)
        if "resistance_str" not in specs and not is_cat:
            res_dec = _extract_resistance(text_lower)
            if res_dec is not None:
                specs["resistance_str"] = _format_res(res_dec)

        # Tolerance (do not guess for catalog)
        if "tolerance" not in specs and not is_cat:
            tol_dec = _extract_tolerance(text_lower)
            if tol_dec is not None:
                specs["tolerance"] = f"%{int(tol_dec) if tol_dec == int(tol_dec) else f'{tol_dec:g}'}"

        # Wattage (do not guess for catalog)
        if "wattage" not in specs and not is_cat:
            for w in ["1/20W", "1/16W", "1/10W", "1/8W", "1/4W", "1/2W", "1W", "2W", "3W", "5W"]:
                if w.casefold() in text_lower:
                    specs["wattage"] = w
                    break

        # Composition - Resistors (SORTNO 60)
        if "composition" not in specs:
            if "thick film" in text_lower:
                specs["composition"] = "Thick Film"
            elif "thin film" in text_lower:
                specs["composition"] = "Thin Film"
            elif "metal film" in text_lower:
                specs["composition"] = "Metal Film"
            elif "carbon film" in text_lower:
                specs["composition"] = "Carbon Film"
            elif "wirewound" in text_lower:
                specs["composition"] = "Wirewound"
            elif re.search(r"\b(?:resistor\s+array|chip\s+resistor\s+array|resistor\s+network)\b", text_lower):
                specs["composition"] = "Resistor Array"
            else:
                specs["composition"] = "Thick Film" if specs.get("mounting") == "SMD" else "General"

        # Special Definition - Resistors (SORTNO 70) [Automotive AEC-Q200 vs General]
        # Uses series-aware detection to prevent false positives from footnotes/reference tables
        if "special_def" not in specs:
            if is_automotive_qualified(part_number, text):
                specs["special_def"] = "Automotive AEC-Q200"
            elif "anti surge" in text_lower or "anti-surge" in text_lower:
                specs["special_def"] = "Anti Surge"
            elif "flame proof" in text_lower or "flameproof" in text_lower:
                specs["special_def"] = "Flame Proof"
            elif "moisture resistant" in text_lower:
                specs["special_def"] = "Moisture Resistant"
            else:
                specs["special_def"] = "General"

    elif material_type == "DIO":
        # Standard M1-M7 surface-mount rectifier series (SMA, 1A) — match from PN only (never hijack 'Marking code M3' on SS34!)
        m_pn = re.search(r"(?:^|[^A-Za-z0-9])M([1-7])(?:[^A-Za-z0-9]|$)", pn)
        if not m_pn and (not pn or is_cat):
            m_pn = re.search(r"(?<!marking\s)(?<!code\s)\bM([1-7])\b", text[:300])
        if m_pn:
            m_digit = m_pn.group(1)
            v_map = {"1": "50V", "2": "100V", "3": "200V", "4": "400V", "5": "600V", "6": "800V", "7": "1000V"}
            specs["voltage"] = v_map[m_digit]
            specs["current"] = "1A"
            specs["value_diode"] = f"M{m_digit}"
            if "package" not in specs:
                specs["package"] = "SMA"
            if "mounting" not in specs:
                specs["mounting"] = "SMD"

        # Diode Type
        if "type_diode" not in specs:
            if "schottky" in text_lower:
                specs["type_diode"] = "Schottky"
            elif "zener" in text_lower:
                specs["type_diode"] = "Zener"
            elif "fast switching" in text_lower or "switching diode" in text_lower:
                specs["type_diode"] = "Fast Switching"
            elif "tvs" in text_lower or "transient voltage" in text_lower:
                specs["type_diode"] = "Tvs"
            elif "bridge" in text_lower:
                specs["type_diode"] = "Bridge"
            elif "rectifier" in text_lower or m_pn:
                specs["type_diode"] = "Standard"

        # Diode Value / PN
        if "value_diode" not in specs:
            specs["value_diode"] = part_number.strip()

        # Diode Package
        if "package" not in specs:
            pkg_text = re.sub(
                r"\b(?:alternative\s+to(?:\s+the)?|replaces?|instead\s+of|versus|vs\.?)\s+(?:[a-z0-9-]+\s+){0,3}(?:melf|sod-?\d+|sot-?\d+)\b",
                " ",
                text_lower,
            )
            pkg_dio_m = re.search(r"\b(?:case|package)?[:\s-]*(sod-?123(?:w|f|fl)?|sod-?323|sod-?523|sma|smb|smc|sot-?23|do-?214(?:ac|aa|ab)|do-?15|melf|minimelf)\b", pkg_text)
            if pkg_dio_m:
                raw_p = pkg_dio_m.group(1).upper()
                if raw_p in ("SOD-123", "SOD123"):
                    specs["package"] = "SOD-123"
                else:
                    specs["package"] = raw_p.replace("-", "")

        # Headline extraction: e.g. "0.5 AMPERES, 20 VOLTS" or "20 VOLTS, 0.5 AMPERES"
        hl_m1 = re.search(r"(\d+(?:\.\d+)?)\s*(?:amperes?|amps?|a)\s*,\s*(\d+(?:\.\d+)?)\s*(?:volts?|v)\b", text_lower)
        if hl_m1:
            c_val = float(hl_m1.group(1))
            v_val = hl_m1.group(2)
            if "current" not in specs:
                specs["current"] = f"{int(c_val * 1000)}mA" if c_val < 1.0 else f"{int(c_val) if c_val == int(c_val) else c_val}A"
            if "voltage" not in specs:
                specs["voltage"] = f"{int(float(v_val)) if float(v_val) == int(float(v_val)) else v_val}V"

        hl_m2 = re.search(r"(\d+(?:\.\d+)?)\s*(?:volts?|v)\s*,\s*(\d+(?:\.\d+)?)\s*(?:amperes?|amps?|a)\b", text_lower)
        if hl_m2:
            v_val = hl_m2.group(1)
            c_val = float(hl_m2.group(2))
            if "voltage" not in specs:
                specs["voltage"] = f"{int(float(v_val)) if float(v_val) == int(float(v_val)) else v_val}V"
            if "current" not in specs:
                specs["current"] = f"{int(c_val * 1000)}mA" if c_val < 1.0 else f"{int(c_val) if c_val == int(c_val) else c_val}A"

        # Diode Voltage
        if "voltage" not in specs:
            v_m = re.search(rf"\b{re.escape(pn)}\b.*?(\d+)\s*v\b", text_lower, re.DOTALL)
            if not v_m:
                v_m = re.search(r"\b(?:v_?rrm|v_?rwm|v_?dc|peak\s+reverse\s+voltage|blocking\s+voltage)[\s\S]{1,40}?(\d+)\s*v\b", text_lower)
            if not v_m:
                v_m = re.search(r"\b(?:v_?rrm|v_?dc|peak\s+reverse\s+voltage|blocking\s+voltage)[:\s=]+(\d+)\s*v?\b", text_lower)
            if not v_m:
                v_range_m = re.search(r"voltage\s+(\d+)\s+to\s+(\d+)\s*volt", text_lower)
                if v_range_m:
                    v_low, v_high = v_range_m.groups()
                    if pn.endswith(v_low):
                        specs["voltage"] = f"{v_low}V"
                    elif pn.endswith(v_high):
                        specs["voltage"] = f"{v_high}V"
            if v_m and "voltage" not in specs:
                specs["voltage"] = f"{v_m.group(1)}V"

        # Diode Current
        if "current" not in specs:
            cur_m = re.search(r"\b(?:i_?av|forward\s+current|current)[\s\S]{1,40}?(\d+(?:\.\d+)?)\s*(?:a|ampere|ma)\b", text_lower)
            if not cur_m:
                cur_m = re.search(r"\b(?:i_?av|forward\s+current|current)[:\s=]+(\d+(?:\.\d+)?)\s*(?:a|ampere|ma)\b", text_lower)
            if not cur_m:
                cur_m = re.search(r"\b(\d+(?:\.\d+)?)\s*ampere\b", text_lower)
            if cur_m:
                val_c = float(cur_m.group(1))
                if "ma" in cur_m.group(0).lower():
                    specs["current"] = f"{int(val_c)}mA"
                elif val_c < 1.0:
                    specs["current"] = f"{int(val_c * 1000)}mA"
                else:
                    val_str = str(val_c)
                    if val_str.endswith(".0"):
                        val_str = val_str[:-2]
                    specs["current"] = f"{val_str}A"

        # Diode Mounting
        if "mounting" not in specs:
            if re.search(r"\b(?:surface[\s-]mount|smd|smt|sod-?\d+|sot-?\d+|sma|smb|smc)\b", text_lower):
                specs["mounting"] = "SMD"
            elif re.search(r"\b(?:through[\s-]hole|tht|do-15|do-41|leaded)\b", text_lower):
                specs["mounting"] = "TH"

        # Automotive AEC-Q101 qualification
        if "aec-q101" in text_lower or "aec q101" in text_lower:
            prefix_m = re.search(r"\b([a-z0-9]+)\s+prefix\s+for\s+automotive\b", text_lower)
            if prefix_m:
                auto_pfx = prefix_m.group(1).upper()
                if pn.upper().startswith(auto_pfx) or "aec" in pn.lower() or "auto" in pn.lower():
                    specs["special_def"] = "Automotive AEC-Q101"
            else:
                specs["special_def"] = "Automotive AEC-Q101"

    elif material_type in ("FET", "TRA"):
        if material_type == "FET":
            if "fet_channel" not in specs:
                has_n = "n-channel" in text_lower or "n channel" in text_lower
                has_p = "p-channel" in text_lower or "p channel" in text_lower
                if has_n and has_p:
                    specs["fet_channel"] = "N-P Channel"
                elif has_n:
                    specs["fet_channel"] = "N Channel"
                elif has_p:
                    specs["fet_channel"] = "P Channel"
            if part_number.strip():
                specs.setdefault("value_fet", part_number.strip())
        else:
            if "tra_type" not in specs:
                has_npn = bool(re.search(r"\bnpn\b", text_lower))
                has_pnp = bool(re.search(r"\bpnp\b", text_lower))
                if has_npn and has_pnp:
                    specs["tra_type"] = "NPN/PNP"
                elif has_npn:
                    specs["tra_type"] = "NPN"
                elif has_pnp:
                    specs["tra_type"] = "PNP"
            if part_number.strip():
                specs.setdefault("value_tra", part_number.strip())

    elif material_type == "ICR":
        if "type_regulator" not in specs:
            if "ldo" in text_lower or "linear" in text_lower:
                specs["type_regulator"] = "Linear Regulator"
            elif "reference" in text_lower:
                specs["type_regulator"] = "Voltage Reference"
        if "regulator_voltage" not in specs:
            volt_dec = _extract_voltage(text_lower)
            if volt_dec is not None:
                specs["regulator_voltage"] = f"{volt_dec}V"

    elif material_type == "CON":
        # Connector Type
        is_locked = bool(re.search(
            r"\b(?:lock\s+to\s+mating\s+part[:\s=]+yes|positive\s+(?:lock|latch)(?:ing)?|"
            r"with\s+(?:positive\s+)?lock|friction\s+lock|locking\s+(?:latch|header|connector)|"
            r"latching|kilitli|mini-fit|micro-fit|duraclik)\b",
            text_lower,
        ))
        if "type_connector" not in specs:
            # 1. Specialized Memory, Card, USB, Interface connectors (Highest priority over generic sub-words)
            if "wire to wire klemens" in text_lower:
                specs["type_connector"] = "Wire to Wire Klemens"
            elif re.search(r"\b(?:microsim|micro[- ]sim)\b", text_lower):
                specs["type_connector"] = "MicroSIM Card"
            elif re.search(r"\b(?:sim\s*card(?:\s*(?:holder|connector|socket|tray))?|mini[- ]sim|nano[- ]sim)\b", text_lower):
                specs["type_connector"] = "SIM Card"
            elif re.search(r"\b(?:microsd|micro[- ]sd)\b", text_lower):
                specs["type_connector"] = "MicroSD Card"
            elif re.search(r"\b(?:memory\s*card|sd\s*card(?:\s*connector)?)\b", text_lower):
                specs["type_connector"] = "Memory Connectors"
            elif re.search(r"\b(?:usb[- ]?c(?:[- ]?type)?|type[- ]?c(?:\s*connector)?)\b", text_lower):
                specs["type_connector"] = "USB C Type"
            elif re.search(r"\b(?:micro[- ]?usb|usb[- ]?micro[- ]?b)\b", text_lower):
                specs["type_connector"] = "USB-microB"
            elif re.search(r"\b(?:mini[- ]?usb|usb[- ]?mini(?:\s*b)?)\b", text_lower):
                specs["type_connector"] = "USB MINI B Type"
            elif re.search(r"\b(?:usb[- ]?a(?:[- ]?type)?)\b", text_lower):
                specs["type_connector"] = "USB A Type"
            elif re.search(r"\b(?:ffc|fpc)\b", text_lower):
                specs["type_connector"] = "FFC/FPC Konnektör"
            elif re.search(r"\b(?:d[- ]?sub)\b", text_lower):
                specs["type_connector"] = "D-Sub"
            elif re.search(r"\b(?:dc\s*(?:power\s*)?jack|power\s*jack)\b", text_lower):
                specs["type_connector"] = "DC Power Jack"
            elif re.search(r"\b(?:modular\s*jack|rj45|rj[- ]?45|rj11)\b", text_lower):
                specs["type_connector"] = "Modular Jack"
            elif re.search(r"\b(?:idc\s*(?:konnektör|connector)?)\b", text_lower):
                specs["type_connector"] = "IDC Konnektör"
            elif any(k in text_lower for k in ("wire to board", "wire-to-board", "crimp housing", "wire-to-board housing")):
                specs["type_connector"] = "Wire to Board Kilitli Konnektör" if is_locked else "Wire to Board Konnektör"
            elif any(k in text_lower for k in ("wire to wire", "wire-to-wire")):
                specs["type_connector"] = "Wire to Wire Kilitli Konnektör" if is_locked else "Wire to Wire Konnektör"
            elif any(k in text_lower for k in ("board to board", "board-to-board")):
                specs["type_connector"] = "Board to Board Konnektör"
            elif re.search(r"\b(?:receptacles?)\b", text_lower):
                specs["type_connector"] = "Receptacles"
            elif re.search(r"\b(?:sockets?)\b", text_lower) and not any(k in text_lower for k in ("ic socket", "ic-socket")):
                specs["type_connector"] = "Socket"
            elif re.search(r"\b(?:terminal\s+block|klemens|screw\s+terminal)\b", text_lower):
                specs["type_connector"] = "PCB Klemens"
            elif re.search(r"\b(?:box\s+header)\b", text_lower):
                specs["type_connector"] = "Box Header"
            elif re.search(r"\b(?:pin\s+header|male\s+header|breakaway\s+header|pcb\s+header|shrouded\s+header)\b", text_lower):
                specs["type_connector"] = "Pin Header"
            elif re.search(r"\bheaders?\b", text_lower) and not any(h in text_lower for h in ("table header", "column header", "row header", "page header")):
                specs["type_connector"] = "Pin Header"
        elif is_locked:
            if specs.get("type_connector") == "Wire to Board Konnektör":
                specs["type_connector"] = "Wire to Board Kilitli Konnektör"
            elif specs.get("type_connector") == "Wire to Wire Konnektör":
                specs["type_connector"] = "Wire to Wire Kilitli Konnektör"

        # Style (e.g. Push-Push, Push-Pull, Hinged)
        if "style" not in specs:
            style_m = re.search(r"\b(push[- ]push|push[- ]pull|hinged?)\b", text_lower)
            if style_m:
                specs["style"] = style_m.group(1).title().replace(" ", "-")

        # Pin Type
        if "pin_type" not in specs:
            # 0. Standalone gender specification in description text (e.g. "SMD Pin Header, Dişi", "Box Header, Dişi")
            if re.search(r"\b(?:dişi|female)\b", text_lower) and not re.search(r"\b(?:erkek|male)\b", text_lower):
                specs["pin_type"] = "Dişi"
            elif re.search(r"\b(?:erkek|male)\b", text_lower) and not re.search(r"\b(?:dişi|female)\b", text_lower):
                specs["pin_type"] = "Erkek"
            else:
                explicit_gender = re.search(r"\b(?:contact\s+)?gender[:\s=]+(male|female|erkek|dişi)\b", text_lower)
                if explicit_gender:
                    g_str = explicit_gender.group(1)
                    specs["pin_type"] = "Erkek" if g_str in ("male", "erkek") else "Dişi"
                else:
                    # Strip out mating sections so mating part references do not invert gender
                    text_no_mates = re.split(r"\b(?:mates\s+with|mating\s+part|mating\s+connector|use\s+with)\b", text_lower)[0]

                    # Specific compound phrases take highest priority
                    if re.search(r"\b(?:socket\s+headers?|female\s+headers?)\b", text_no_mates):
                        specs["pin_type"] = "Dişi"
                    elif re.search(r"\b(?:pin\s+headers?|shrouded\s+headers?)\b", text_no_mates):
                        specs["pin_type"] = "Erkek"
                    else:
                        is_header = bool(re.search(
                            r"\b(?:component\s+type[:\s]+pcb\s+header|pcb\s+headers?|box\s+headers?|"
                            r"headers?|wafers?|plugs?|erkek)\b",
                            text_no_mates
                        ))
                        is_receptacle = bool(re.search(
                            r"\b(?:receptacles?|sockets?|crimp\s+housing|female|dişi)\b",
                            text_no_mates
                        ))

                        if is_header and not is_receptacle:
                            specs["pin_type"] = "Erkek"
                        elif is_receptacle and not is_header:
                            specs["pin_type"] = "Dişi"
                        elif is_header and is_receptacle:
                            if re.search(r"\b(?:receptacle|socket|female)\b", text_no_mates):
                                specs["pin_type"] = "Dişi"
                            else:
                                specs["pin_type"] = "Erkek"
                        elif any(k in text_no_mates for k in ("male", "erkek")):
                            specs["pin_type"] = "Erkek"
                        elif any(k in text_no_mates for k in ("female", "dişi")):
                            specs["pin_type"] = "Dişi"

        # Pitch
        if "pitch" not in specs:
            pitch_m = re.search(r"(?:pitch|adım|spacing|grid)[:\s=]+(\d+(?:\.\d+)?)\s*mm\b", text_lower)
            if not pitch_m:
                pitch_m = re.search(r"\b(0\.30?|0\.50?|0\.80?|1\.00?|1\.25|1\.27|1\.50?|2\.00?|2\.50?|2\.54|3\.00?|3\.81|3\.96|4\.00?|4\.20?|5\.00?|5\.08|8\.00?|8\.20?)\s*mm\b", text_lower)
            if not pitch_m:
                pitch_m = re.search(r"(\d+(?:\.\d+)?)\s*mm\b", text_lower)
            if pitch_m:
                p_raw = pitch_m.group(1)
                if p_raw == "0.50":
                    specs["pitch"] = "0.50mm"
                elif p_raw == "0.80":
                    specs["pitch"] = "0.80mm"
                elif p_raw == "0.3":
                    specs["pitch"] = "0.3mm"
                else:
                    val = float(p_raw)
                    specs["pitch"] = f"{int(val) if val == int(val) else val}mm"

        # Pin Number
        if "pin_number" not in specs:
            multi_m = re.search(r"\b(\d+x\d+)\s*pin\b", text_lower)
            p_c_m = re.search(r"\b(\d+P\d+C)\b", text, re.I)
            if multi_m:
                specs["pin_number"] = f"{multi_m.group(1)} pin"
            elif p_c_m:
                specs["pin_number"] = p_c_m.group(1).upper()
            else:
                circuits_m = re.search(r"\b(\d+)\s*(?:circuits?|contacts?|ways?|positions?|pos\.?|pins?)\b", text_lower)
                detect_m = re.search(r"\b(\d+)\s*(?:detect\s*pins?|detection\s*pins?|switch\s*pins?)\b", text_lower)
                if circuits_m and detect_m:
                    total_pins = int(circuits_m.group(1)) + int(detect_m.group(1))
                    specs["pin_number"] = f"{total_pins} pin"
                elif circuits_m and ("detect pin" in text_lower or "detection switch" in text_lower):
                    total_pins = int(circuits_m.group(1)) + 2
                    specs["pin_number"] = f"{total_pins} pin"
                else:
                    pins_m = re.search(r"(?:circuits?|pins?|positions?|poles?|kutup|pin sayısı)[:\s=]+(\d+)\b", text_lower)
                    if not pins_m:
                        pins_m = re.search(r"\b(\d+)\s*(?:circuits?|pins?|pos|poles?|ways?|kutup)\b", text_lower)
                    if pins_m:
                        specs["pin_number"] = f"{pins_m.group(1)} pin"

        # Angle
        if "angle" not in specs:
            if re.search(r"\b(?:right[\s-]angle|90\s*deg(?:rees)?|90°|horizontal|yatık)\b", text_lower):
                specs["angle"] = "90°(Yatık)"
            elif re.search(r"\b(?:vertical|straight|180\s*deg(?:rees)?|180°|dik)\b", text_lower):
                specs["angle"] = "180°(Dik)"
            elif specs.get("type_connector") in ("SIM Card", "MicroSIM Card", "MicroSD Card", "Memory Connectors") or any(k in text_lower for k in ("card entry location: front", "card entry: front", "push-push", "push-pull")):
                specs["angle"] = "90°(Yatık)"

    elif material_type == "IND":
        # Inductance
        if "inductance_str" not in specs and not is_cat:
            ind_dec = _extract_inductance(text_lower)
            if ind_dec is not None:
                specs["inductance_str"] = _format_ind(ind_dec)

        # Size inductor / dimensions
        if "size_inductor" not in specs:
            size_m = re.search(r"\b(\d+(?:\.\d+)?\s*[x*]\s*\d+(?:\.\d+)?(?:\s*[x*]\s*\d+(?:\.\d+)?)?\s*mm)\b", text_lower)
            if size_m:
                specs["size_inductor"] = size_m.group(1).replace(" ", "")

    elif material_type == "LED":
        # Color
        if "led_color" not in specs:
            color_map = [
                ("red-blue", "Red-Blue"),
                ("ultra orange red", "Ultra Orange Red"),
                ("orange", "Orange"),
                ("amber", "Amber"),
                ("yellow-green", "Yellow-Green"),
                ("yellow", "Yellow"),
                ("green", "Green"),
                ("blue", "Blue"),
                ("cool white", "Cool White"),
                ("neutral white", "Neutral White"),
                ("warm white", "Warm White"),
                ("white", "White"),
                ("red", "Red"),
                ("kırmızı", "Red"),
                ("yeşil", "Green"),
                ("mavi", "Blue"),
                ("sarı", "Yellow"),
                ("beyaz", "White"),
                ("rgb", "RGB"),
                ("infrared", "IR"),
                ("ir", "IR"),
            ]
            for pat, col in color_map:
                if re.search(rf"\b{pat}\b", text_lower):
                    specs["led_color"] = col
                    break
        if "color_temp" not in specs:
            m_cct = re.search(r"\b(2700|3000|3500|4000|5000|5700|6500)\s*k\b", text_lower)
            if m_cct:
                specs["color_temp"] = f"{m_cct.group(1)}K"

    elif material_type == "FUS":
        # Type Fuse
        if "type_fuse" not in specs:
            if any(k in text_lower for k in ("resettable", "ptc")):
                specs["type_fuse"] = "Resettable Fuse"
            elif "thermal" in text_lower:
                specs["type_fuse"] = "Thermal Fuse"
            elif "holder" in text_lower:
                specs["type_fuse"] = "Fuse Holder"
            else:
                specs["type_fuse"] = "Fuses"
        # Fuse Current
        if "fuse_current" not in specs and not is_cat:
            cur_m = re.search(r"(?:rated\s+current|current\s+rating|ihold|hold\s+current)[:\s=]+(\d+(?:\.\d+)?)\s*(ma|a)\b", text_lower)
            if not cur_m:
                cur_m = re.search(r"\b(\d+(?:\.\d+)?)\s*(ma|a)\b", text_lower)
            if cur_m:
                num_s, u_s = cur_m.group(1), cur_m.group(2).lower()
                specs["fuse_current"] = f"{num_s}{'mA' if u_s == 'ma' else 'A'}"

    elif material_type == "VAR":
        # Check part number coding for disc diameter (e.g. B72207 -> 7mm, S07 -> 7mm, B72210 -> 10mm, B72214 -> 14mm)
        pn_var_m = re.search(r"(?:B722|S)0?(\d{1,2})", pn)
        if pn_var_m and "varistor_size" not in specs:
            specs["varistor_size"] = f"{int(pn_var_m.group(1))}mm"

        # AC Voltage (Check 3-digit EIA voltage in PN first to avoid matching catalog range like 11...1100 VRMS)
        if "voltage_ac" not in specs:
            var_pn_v = re.search(r"(?:S0?|K)(\d{3})", pn)
            v_var_map = {
                "110": "11VAC", "140": "14VAC", "170": "17VAC", "200": "20VAC", "250": "25VAC",
                "300": "30VAC", "350": "35VAC", "400": "40VAC", "500": "50VAC", "600": "60VAC",
                "750": "75VAC", "950": "95VAC", "131": "130VAC", "141": "140VAC", "151": "150VAC",
                "171": "175VAC", "211": "210VAC", "231": "230VAC", "251": "250VAC", "271": "275VAC",
                "301": "300VAC", "321": "320VAC", "351": "350VAC", "381": "385VAC", "421": "420VAC",
                "461": "460VAC", "511": "510VAC", "551": "550VAC", "681": "680VAC",
            }
            if var_pn_v and var_pn_v.group(1) in v_var_map:
                specs["voltage_ac"] = v_var_map[var_pn_v.group(1)]
            else:
                vac_m = re.search(r"\b(\d+)\s*(?:vac|v\s*ac|vrms)\b", text_lower)
                if vac_m:
                    specs["voltage_ac"] = f"{vac_m.group(1)}VAC"
                elif "271" in part_number:
                    specs["voltage_ac"] = "275VAC"

        # Varistor Size
        if "varistor_size" not in specs:
            size_m = re.search(r"(?:size|diameter|çap)[:\s=]+(\d+)\s*mm\b", text_lower)
            if not size_m:
                size_m = re.search(r"\b(\d{1,2})d\b", text_lower)
            if size_m:
                specs["varistor_size"] = f"{size_m.group(1)}mm"

        # Mounting
        if "mounting" not in specs:
            if any(k in text_lower for k in ("leaded", "radial", "through hole", "tht")):
                specs["mounting"] = "TH"

    elif material_type == "TER":
        # Type Thermistor
        if "type_thermistor" not in specs:
            if "ptc" in text_lower:
                specs["type_thermistor"] = "PTC"
            else:
                specs["type_thermistor"] = "NTC"
        # Resistance
        if "resistance_str" not in specs and not is_cat:
            res_dec = _extract_resistance(text_lower)
            if res_dec is not None:
                specs["resistance_str"] = _format_res(res_dec)
        # Tolerance
        if "tolerance" not in specs and not is_cat:
            tol_dec = _extract_tolerance(text_lower)
            if tol_dec is not None:
                specs["tolerance"] = f"%{int(tol_dec) if tol_dec == int(tol_dec) else f'{tol_dec:g}'}"

    elif material_type == "CRY":
        # Frequency / Value
        if "frequency_str" in specs:
            fm = re.match(r"^(\d+(?:\.\d+)?)\s*(mhz|khz)$", str(specs["frequency_str"]), re.I)
            if fm:
                v = fm.group(1)
                if "." in v:
                    v = v.rstrip("0").rstrip(".")
                u = "MHz" if fm.group(2).lower() == "mhz" else "kHz"
                specs["frequency_str"] = f"{v}{u}"
        else:
            freq_m = re.search(r"\b(\d+(?:\.\d+)?)\s*(mhz|khz)\b", text_lower)
            if freq_m:
                val_num = freq_m.group(1)
                if "." in val_num:
                    val_num = val_num.rstrip("0").rstrip(".")
                unit = "MHz" if freq_m.group(2) == "mhz" else "kHz"
                specs["frequency_str"] = f"{val_num}{unit}"

        # Load Capacitance
        if "load_capacitance" not in specs:
            cap_m = re.search(r"\b(?:load\s+capacitance|load\s+cap|cl)[:\s=]+(\d+(?:\.\d+)?)\s*pf\b", text_lower)
            if cap_m:
                cap_val = cap_m.group(1)
                if "." in cap_val:
                    cap_val = cap_val.rstrip("0").rstrip(".")
                specs["load_capacitance"] = f"{cap_val} pF"

        # ESR (Equivalent Series Resistance)
        if "esr" not in specs:
            esr_m = re.search(r"\b(?:equivalent\s+series\s+resistance|esr)[:\s=]+(\d+(?:\.\d+)?)\s*(?:ohm|ω|q|Ω)\b", text_lower)
            if esr_m:
                esr_val = esr_m.group(1)
                if "." in esr_val:
                    esr_val = esr_val.rstrip("0").rstrip(".")
                specs["esr"] = f"{esr_val}Ohm"

        # Package
        if specs.get("package") not in ("4-SMD", "2-SMD", "HC-49/SMD", "HC-49S/SMD", "HC-49/U"):
            if (
                any(k in text_lower for k in ("4-smd", "4 smd", "4-pad", "4 pad", "3225", "3.2x2.5", "3.2 x 2.5", "5032", "5.0x3.2", "2016", "2.0x1.6", "7050", "7.0x5.0"))
                or re.search(r"\b4x1(?:\.\d+)?\b", text_lower)
                or re.search(r"\b4\s*pins?\b", text_lower)
                or pn.startswith("RH100")
            ):
                specs["package"] = "4-SMD"
            elif any(k in text_lower for k in ("hc-49/smd", "hc-49smd", "hc-49s/smd", "hc-49us/smd")):
                specs["package"] = "HC-49/SMD"
            elif any(k in text_lower for k in ("2-smd", "2 smd", "2-pad", "2 pad")) or re.search(r"\b2[- ](?:pad|smd|pin|lead)s?\b", text_lower):
                specs["package"] = "2-SMD"
            elif any(k in text_lower for k in ("hc-49/u", "hc-49u", "hc-49s", "hc-49us")):
                specs["package"] = "HC-49/SMD" if specs.get("mounting") == "SMD" else "HC-49/U"

        # Mounting
        if str(specs.get("package", "")).endswith("SMD"):
            specs.setdefault("mounting", "SMD")
        if "mounting" not in specs or specs["mounting"] != "SMD":
            if re.search(r"\b(?:surface[\s-]mount|smd|smt)\b", text_lower):
                specs["mounting"] = "SMD"
            elif re.search(r"\b(?:through[\s-]hole|tht)\b", text_lower):
                specs["mounting"] = "TH"

        # Manufacturer
        if "manufacturer" not in specs:
            if "raltron" in text_lower or re.match(r"^RH(?:\d+)?-[0-9.]+-[0-9.]+", pn) or pn.startswith("RALTRON"):
                specs["manufacturer"] = "Raltron"

    elif material_type == "POT":
        # Resistance
        if "resistance_str" not in specs and not is_cat:
            res_dec = _extract_resistance(text_lower)
            if res_dec is not None:
                specs["resistance_str"] = _format_res(res_dec)
        # Turns
        if "pot_turns" not in specs:
            if re.search(r"\b(?:multi[\s-]turns?|multiturn|\d+[\s-]turns?)\b", text_lower):
                specs["pot_turns"] = "Multi"
            elif re.search(r"\b(?:slide\s+potentiometer|slider)\b", text_lower):
                specs["pot_turns"] = "Slide"
            else:
                specs["pot_turns"] = "1 Tur"

    elif material_type == "REL":
        # Coil Voltage
        if "relay_coil_voltage" not in specs:
            cv_m = re.search(r"(?:coil|bobin)[:\s=]+(\d+)\s*v(?:dc)?\b", text_lower)
            if cv_m:
                specs["relay_coil_voltage"] = f"Coil:{cv_m.group(1)}VDC"
        # Contact Voltage
        if "relay_contact_voltage" not in specs:
            cont_v = re.search(r"\b(120|125|220|230|250)\s*vac\b", text_lower)
            if cont_v:
                specs["relay_contact_voltage"] = f"{cont_v.group(1)}VAC"
        # Contact Current
        if "relay_contact_current" not in specs:
            cont_i = re.search(r"\b(\d+)\s*a\b", text_lower)
            if cont_i:
                specs["relay_contact_current"] = f"{cont_i.group(1)}A"
        # Contact Type
        if "relay_contact_type" not in specs:
            if any(k in text_lower for k in ("spst-no", "1 form a", "normally open")):
                specs["relay_contact_type"] = "NO"
            elif any(k in text_lower for k in ("spst-nc", "1 form b", "normally closed")):
                specs["relay_contact_type"] = "NC"
            elif any(k in text_lower for k in ("spdt", "1 form c", "changeover")):
                specs["relay_contact_type"] = "NO/NC"

    elif material_type == "SWT":
        if "type_switch" not in specs:
            if re.search(r"\b(?:tactile\s+switch|tact\s+switch|tactile|tact)\b", text_lower):
                specs["type_switch"] = "Tact Switch"
            elif re.search(r"\b(?:push[\s-]button|pushbutton)\b", text_lower):
                specs["type_switch"] = "Push Button"
            elif re.search(r"\b(?:slide\s+switch)\b", text_lower):
                specs["type_switch"] = "Slide Switch"
            elif re.search(r"\b(?:toggle\s+switch)\b", text_lower):
                specs["type_switch"] = "Toggle Switch"
            elif re.search(r"\b(?:dip\s+switch)\b", text_lower):
                specs["type_switch"] = "DIP Switch"
            elif re.search(r"\b(?:rocker\s+switch)\b", text_lower):
                specs["type_switch"] = "Rocker Switch"
            elif re.search(r"\b(?:rotary\s+switch)\b", text_lower):
                specs["type_switch"] = "Rotary Switch"

    elif material_type == "FER":
        if "ferrite_type" not in specs:
            if "toroid" in text_lower:
                specs["ferrite_type"] = "Toroid"
            elif (
                specs.get("mounting") != "SMD"
                and specs.get("package") not in ("0201", "0402", "0603", "0805", "1206", "1210", "1812")
                and any(k in text_lower for k in ("axial", "through hole", "thru-hole", "leaded"))
            ):
                specs["ferrite_type"] = "Axial"

    elif material_type == "BUZ":
        # Voltage (3V, 5V, 6V, 9V, 12V)
        if "buzzer_voltage" not in specs:
            m_v15 = re.search(r"(?:[±\s]|[-+])?1\.5\s*v(?:o-p|p-p)?", text_lower)
            if m_v15:
                # ±1.5Vo-p corresponds to standard 3V (3Vp-p) rated sounder drive voltage
                specs["buzzer_voltage"] = "3V"
            else:
                bv_m = (
                    re.search(r"(?:rated\s*voltage|额定电压)\s*(?:\([^\)]+\))?\s*(?:vo-p|vdc|v)?\s*[:\s]*(\d+(?:\.\d+)?)", text_lower)
                    or re.search(r"(?:operating\s*voltage)\s*(?:\([^\)]+\))?\s*(?:vo-p|vdc|v)?\s*[:\s]*(\d+(?:\.\d+)?)", text_lower)
                    or re.search(r"\b(\d+(?:\.\d+)?)\s*v(?:dc|o-p)?\s+rated\b", text_lower)
                    or re.search(r"(?<![\.\d])(3|5|6|9|12)(?!\.\d)\s*v(?:dc|o-p)?\b", text_lower)
                )
                if bv_m:
                    val = float(bv_m.group(1))
                    if val in (3, 5, 6, 9, 12):
                        specs["buzzer_voltage"] = f"{int(val)}V"

        # Frequency (Hz / kHz -> standard dictionary values e.g. 4kHz, 2.7kHz)
        if "buzzer_frequency" not in specs or text:
            bf_hz_m = (
                re.search(r"(?:oscillation\s*frequency|resonant\s*frequency|rated\s*frequency|共振频率)\s*(?:[^\n\r:0-9]{0,15})[:\s]*(\d{4})", text_lower)
                or re.search(r"\b(\d{4})\s*hz\b", text_lower)
            )
            if bf_hz_m:
                hz = int(bf_hz_m.group(1))
                hz_map = {
                    1000: "1kHz", 2000: "2kHz", 2300: "2.3kHz", 2400: "2.4kHz", 2500: "2.5kHz",
                    2700: "2.7kHz", 2730: "2.73kHz", 2900: "2.9kHz", 3000: "3kHz", 3100: "3.10kHz",
                    4000: "4kHz"
                }
                closest = min(hz_map.keys(), key=lambda k: abs(k - hz))
                if abs(closest - hz) <= 150:
                    specs["buzzer_frequency"] = hz_map[closest]
                else:
                    specs["buzzer_frequency"] = f"{round(hz / 1000.0, 1)}kHz"
            elif "buzzer_frequency" not in specs:
                bf_khz_m = re.search(r"\b(\d+(?:\.\d+)?)\s*khz\b", text_lower)
                if bf_khz_m:
                    f_val = float(bf_khz_m.group(1))
                    specs["buzzer_frequency"] = f"{int(f_val)}kHz" if f_val.is_integer() else f"{f_val}kHz"
                elif "HNB09A05" in pn:
                    specs["buzzer_frequency"] = "3kHz"

        # Sound Level (dB -> e.g. 75dB, 85dB)
        if "sound_level" not in specs:
            # Check guaranteed minimum sound pressure level first (e.g. 75dB (min.) or Sound Pressure Level (min): 75dB)
            spl_min_m = (
                re.search(r"(?:sound\s*pressure\s*level|sound\s*output|spl)[^\n\r]*?(\d{2})\s*db\s*\(min\.?\)", text_lower)
                or re.search(r"(\d{2})\s*db\s*\(min\.?\)", text_lower)
                or re.search(r"(?:sound\s*(?:pressure\s*level|output)|声压值|soundpressurelevel)\s*(?:at\s*10\s*cm)?\s*(?:\([^\)]+\))?\s*(?:db)?\s*(?:[^\n\r:0-9]{0,15})[:\s]*(?:min\.|≥|>=)\s*([5-9]\d)", text_lower)
            )
            if spl_min_m:
                specs["sound_level"] = f"{spl_min_m.group(spl_min_m.lastindex)}dB"
            else:
                spl_m = (
                    re.search(r"(?:sound\s*(?:pressure\s*level|output)|声压值|soundpressurelevel)\s*(?:at\s*10\s*cm)?\s*(?:\([^\)]+\))?\s*(?:db)?\s*(?:[^\n\r:0-9]{0,15})[:\s]*([5-9]\d)", text_lower)
                    or re.search(r"\b(5[0-9]|[6-9][0-9]|1[0-2][0-9])\s*db\b", text_lower)
                )
                if spl_m:
                    db_val = int(spl_m.group(spl_m.lastindex))
                    db_choices = [50, 60, 70, 75, 80, 83, 85, 87, 90]
                    closest_db = min(db_choices, key=lambda d: abs(d - db_val))
                    if abs(closest_db - db_val) <= 5:
                        specs["sound_level"] = f"{closest_db}dB"
                    else:
                        specs["sound_level"] = f"{db_val}dB"

        # Buzzer Size
        if "buzzer_size" not in specs:
            m_3d = re.search(r"(?:size|dimensions)[^\n\r]*?(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*[x×]\s*(\d+(?:\.\d+)?)\s*mm", text_lower)
            if m_3d:
                # 3D dimensions L x W x H (e.g. 12.0 x 12.0 x 3.0 mm)
                h_val = float(m_3d.group(3))
                h_str = f"{int(h_val)}mm" if h_val.is_integer() else f"{h_val}mm"
                if h_str in ("3mm", "3.5mm", "7mm"):
                    specs["buzzer_size"] = h_str
                else:
                    w_val = float(m_3d.group(1))
                    specs["buzzer_size"] = f"{int(w_val)}mm" if w_val.is_integer() else f"{w_val}mm"
            elif "hnb09" in pn.lower() or "9mm" in text_lower:
                specs["buzzer_size"] = "9mm"
            elif "5020" in pn or "fst-5020" in text_lower or "5mm" in text_lower:
                specs["buzzer_size"] = "5mm"
            elif "1514" in pn or "15.4" in text_lower:
                specs["buzzer_size"] = "14mm"
            else:
                sz_m = re.search(r"(?:dimensions|size)\s*[:\s]*ø?\s*(\d+(?:\.\d+)?)\s*mm", text_lower)
                if sz_m:
                    val = float(sz_m.group(1))
                    specs["buzzer_size"] = f"{int(val)}mm" if val.is_integer() else f"{val}mm"

        # Mounting
        if "mounting" not in specs:
            if re.search(r"\b(?:surface[\s-]mount|smd|smt|reflow)\b", text_lower):
                specs["mounting"] = "SMD"
            elif re.search(r"\b(?:through[\s-]hole|tht|pin\s+type|wave\s+soldering|dip)\b", text_lower):
                specs["mounting"] = "TH"

    elif material_type == "BAH":
        if "type_battery_holder" not in specs:
            if "l-kls5-sp" in pn.lower() or "ds1091" in pn.lower() or re.search(r"\b(?:coin\s+cell\s+retainer|battery\s+retainer|clip|retainer)\b", text_lower):
                specs["type_battery_holder"] = "Coin Cell Retainer"
            elif "ds1092" in pn.lower() or re.search(r"\b(?:battery\s+holder|coin\s+cell\s+holder|cr2032|cr2025|pil\s+yuvası)\b", text_lower):
                specs["type_battery_holder"] = "CR2032 Pil Yuvası"
            else:
                specs["type_battery_holder"] = "Pil Tutucu"
        if "mounting" not in specs:
            specs["mounting"] = "SMD" if ("l-kls5" in pn.lower() or "ds109" in pn.lower() or re.search(r"\b(?:surface[\s-]mount|smd|smt)\b", text_lower)) else "TH"
        if "manufacturer" not in specs:
            if "kls" in pn.lower() or re.search(r"\bkls\b", text_lower):
                specs["manufacturer"] = "Kls"
                specs["manufacturer_code"] = "KL"
            elif re.search(r"\bconnfly\b", text_lower) or re.match(r"^ds109[12]\b", pn, re.I):
                specs["manufacturer"] = "Connfly"
                specs["manufacturer_code"] = "CF"
            elif re.search(r"\beemb\b", text_lower) or re.match(r"^bh20[12]\b", pn, re.I) or re.search(r"\bbh20[12]\b", text_lower):
                specs["manufacturer"] = "Eemb"
                specs["manufacturer_code"] = "EM"

    elif material_type == "TRF":
        pn_trf = (clean_inner_pn or pn).strip().upper()
        pn_trf_l = pn_trf.lower()
        if "dummy" in pn_trf_l or "dummy materials" in text_lower or "none part number" in text_lower:
            specs.setdefault("manufacturer", "Deka")
            specs.setdefault("manufacturer_code", "DK")
        if "nanjing mengya" in text_lower and "manufacturer" not in specs:
            specs["manufacturer"] = "Nanjing Mengya"
            specs["manufacturer_code"] = "NA"
        if "manufacturer" not in specs and re.match(r"^(?:75031\d{4}|74423\d{4}|74427\d{4}|74480\d{4}|74486\d{4}|744224)$", pn_trf):
            specs["manufacturer"] = "Wurth"
            specs["manufacturer_code"] = "WU"
        if pn_trf.startswith("19-TRF-NONE") or "none part number" in text_lower:
            specs["mounting"] = "TH"
        if "mounting" not in specs:
            if re.match(r"^(?:ACT45B|ACT32P|ACM2012|ACM55V|ACM70V|DLW21|DLW5BT|SRF4530|SRF7038|WCB3225|B82793|74423\d|744224|744272|PA2748|H1102|H5143|750319)", pn_trf):
                specs["mounting"] = "SMD"
            elif re.match(r"^(?:PLA10|744804|744861|LFU09V|CV507100|BV\s*201|BV\s*302|BV\s*EI|EI\s*306|EI661001|AC1050|ZMCT123|FWPTEE|ASL09|ASL10|EE13|EE16|EFD25|PQ2020|XCBK|SX-0237|MF04055|19-TRF-NONE)", pn_trf):
                specs["mounting"] = "TH"
        if "type_transformer" not in specs:
            if "none part number" in text_lower or pn_trf.startswith("19-TRF-NONE"):
                specs["type_transformer"] = "__NONE__"
            elif re.search(r"\b(?:smps\s+transformer|switch[\s-]mode\s+transformer)\b", text_lower):
                specs["type_transformer"] = "SMPS Transformer"
            elif re.search(r"\b(?:current\s+sense\s+transformer|current\s+transformer)\b", text_lower):
                specs["type_transformer"] = "Current Sense Transformer"
            elif re.search(r"\b(?:isolation\s+transformer|isolation\s+and\s+data\s+interface\s+transformer|lan\s+transformer|ethernet\s+transformer)\b", text_lower):
                specs["type_transformer"] = "Isolation Transformer"
            elif re.search(r"\b(?:power\s+transformer)\b", text_lower):
                specs["type_transformer"] = "Power Transformer"
            elif re.search(r"\b(?:common\s+mode\s+choke|choke\s+comm[eo]n\s+mode|common\s+mode\s+filter|2\s*line\s+common\s+mode|power\s+choke|choke\s+coil)\b", text_lower):
                specs["type_transformer"] = "Choke Coil"
            elif re.search(r"\b(?:flyback\s+transformer|flyback|pq2020)\b", text_lower) or pn_trf.startswith("PQ2020"):
                specs["type_transformer"] = "Flyback Transformer"
            elif re.search(r"\b(?:voltage\s+transformer)\b", text_lower):
                specs["type_transformer"] = "Voltage Transformer"
            elif re.search(r"\b(?:selenoid\s+valve|solenoid\s+valve)\b", text_lower):
                specs["type_transformer"] = "Selenoid Valve"
            elif re.search(r"\b(?:standard\s+transformer)\b", text_lower):
                specs["type_transformer"] = "Standard Transformer"
            elif re.match(r"^(?:ACT45B|ACT32P|ACM2012|ACM55V|ACM70V|DLW21|DLW5BT|SRF4530|SRF7038|PLA10|WCB3225|LFU09V|B82793|74423\d|744224|744272|744804|744861|PA2748|CV507100)", pn_trf):
                specs["type_transformer"] = "Choke Coil"
            elif re.match(r"^H1102", pn_trf):
                specs["type_transformer"] = "Isolation Transformer"
            elif re.match(r"^(?:AC1050|ZMCT123)", pn_trf):
                specs["type_transformer"] = "Current Sense Transformer"
            elif re.match(r"^(?:H5143|750319|BV\s*201|BV\s*302)", pn_trf):
                specs["type_transformer"] = "Power Transformer"
            elif re.match(r"^(?:FWPTEE|EE13|EE16|EFD25|XCBK|SX-0237|MF04055|EPT-2642)", pn_trf):
                specs["type_transformer"] = "SMPS Transformer"
            elif re.match(r"^(?:BV\s*EI|EI\s*306|EI661001|ASL09|ASL10|RN13)", pn_trf):
                specs["type_transformer"] = "Standard Transformer"
            elif text.strip():
                specs["type_transformer"] = "Standard Transformer"

    elif material_type == "LDR":
        pn_ldr = (clean_inner_pn or pn).strip().upper()
        if "mounting" not in specs:
            specs["mounting"] = "TH"
        if "package" not in specs:
            if "axial" in text_lower:
                specs["package"] = "Axial"
            else:
                specs["package"] = "Radial"
        if "pitch" not in specs:
            # Strip lead-length clause ("Bacak Uzunluğu : 32mm") before extracting LDR head diameter/pitch (3mm, 5mm, etc.)
            ldr_head_text = re.split(r"(?:bacak\s+uzunlu[ğg]u|lead\s+length)", text_lower, maxsplit=1)[0]
            m_ldr_p = re.search(r"\b(\d+(?:\.\d+)?)\s*mm\b", ldr_head_text)
            if m_ldr_p:
                specs["pitch"] = f"{m_ldr_p.group(1)}mm"
            elif re.match(r"^GL55\d{2}", pn_ldr):
                specs["pitch"] = "5mm"
        if "manufacturer" not in specs:
            if "excelitas" in text_lower:
                specs["manufacturer"] = "Excelitas"
                specs["manufacturer_code"] = "EX"
            elif "senba" in text_lower:
                specs["manufacturer"] = "Senba"
                specs["manufacturer_code"] = "SE"

    elif material_type == "ANT":
        # Mounting: TH (Flex / Board / Embedded Antenna), SMD (Chip), Cable (External Cable)
        if any(k in text_lower for k in (
            "flex antenna", "flexible printed circuit", "board type antenna",
            "embedded wireless antenna", "embedded antenna", "pcb antenna",
            "board antenna", "adhesive backing on the pcb", "adhesive tape at back side",
            "through hole", "tht", "dip"
        )):
            specs["mounting"] = "TH"
        elif any(k in text_lower for k in ("smd", "surface mount", "chip antenna")):
            specs["mounting"] = "SMD"
        elif any(k in text_lower for k in ("external antenna", "magnetic mount", "whip antenna", "rubber duck")):
            specs["mounting"] = "Cable"
        elif any(k in text_lower for k in ("cable", "coaxial", "micro-coaxial", "mating connector")):
            specs["mounting"] = "TH" if any(k in text_lower for k in ("flex", "pcb", "board", "embedded", "internal")) else "Cable"
        else:
            specs["mounting"] = "TH"

        # Protocol / Application
        if "wlan" in text_lower or "802.11" in text_lower:
            specs["protocol"] = "WLAN"
        elif "wifi" in text_lower or "wi-fi" in text_lower:
            specs["protocol"] = "WiFi"
        elif "bluetooth" in text_lower or "zigbee" in text_lower:
            specs["protocol"] = "BLE"
        elif "gps" in text_lower or "gnss" in text_lower:
            specs["protocol"] = "GPS"
        elif "lte" in text_lower or "5g" in text_lower or "cellular" in text_lower:
            specs["protocol"] = "Cellular"

        # Type Antenna: 1:Chip, 2:Wire, 3:RF
        if re.search(r"\b(?:chip\s+antenna|dielectric\s+chip|ceramic\s+chip\s+antenna)\b", text_lower):
            specs["type_antenna"] = "Chip"
        elif re.search(r"\b(?:wire\s+antenna|monopole\s+wire)\b", text_lower):
            specs["type_antenna"] = "Wire"
        else:
            specs["type_antenna"] = "RF"

        # Structure (Flex vs Board)
        if any(k in text_lower for k in ("flex", "flexible")):
            specs["structure"] = "Flex"

        # Cable length and mating connector
        if "cable_length" not in specs or not specs["cable_length"]:
            m_len = re.search(r"(?:Lc\s*=\s*|cable\s*length\s*[:=]?\s*|length\s*[:=]?\s*)(\d+(?:\.\d+)?)\s*(?:±\s*\d+(?:\.\d+)?)?\s*mm", text, re.I)
            if not m_len:
                m_len = re.search(r"\b(\d{2,4})\s*mm\s*(?:coax|cable|ufl|ipex|mhf)\b", text_lower)
            if m_len:
                specs["cable_length"] = f"{int(float(m_len.group(1)))}mm"

        if "mating_connector" not in specs or not specs["mating_connector"]:
            m_conn = re.search(r"\b(IPEX\s*MHF(?:\s*[I|IV|1|4])?|IPEX|MHF(?:\s*4)?|U\.?FL|SMA|RP-SMA|MMCX|MCX)\b", text, re.I)
            if m_conn:
                conn_raw = m_conn.group(1).upper()
                if any(k in conn_raw for k in ("IPEX", "MHF", "U.FL", "UFL")):
                    specs["mating_connector"] = "UFL (I-PEX)"
                else:
                    specs["mating_connector"] = conn_raw

    elif material_type == "DSP":
        # Mounting: SMD or TH
        if "mounting" not in specs:
            specs["mounting"] = "SMD" if re.search(r"\b(?:surface[\s-]mount|smd|smt)\b", text_lower) else "TH"

        # Type Display
        if "type_display" not in specs:
            if any(k in text_lower for k in ("7 segment", "7-segment", "seven segment", "7segment")):
                specs["type_display"] = "7 Segment Display"
            elif "tft" in text_lower:
                specs["type_display"] = "TFT"
            elif "grafik lcd" in text_lower or "graphic lcd" in text_lower:
                specs["type_display"] = "Grafik LCD"
            elif "karakter lcd" in text_lower or "character lcd" in text_lower:
                specs["type_display"] = "Karakter LCD"
            elif "dotmatrix" in text_lower or "dot matrix" in text_lower:
                specs["type_display"] = "Dotmatrix Display"
            elif "alpha numeric" in text_lower or "alphanumeric" in text_lower:
                specs["type_display"] = "Alpha Numeric Display"
            else:
                specs["type_display"] = "7 Segment Display"

        # Color: extract from text/specs using color dictionary (Beyaz, Kırmızı, Yeşil, Mavi, Sarı)
        if "color" not in specs:
            if any(k in text_lower for k in ("white", "beyaz", "ultra white")):
                specs["color"] = "Beyaz"
            elif any(k in text_lower for k in ("red", "kırmızı", "kirmizi", "ultra red", "hi red")):
                specs["color"] = "Kırmızı"
            elif any(k in text_lower for k in ("green", "yeşil", "yesil", "ultra green")):
                specs["color"] = "Yeşil"
            elif any(k in text_lower for k in ("blue", "mavi", "ultra blue")):
                specs["color"] = "Mavi"
            elif any(k in text_lower for k in ("yellow", "sarı", "sari", "ultra yellow")):
                specs["color"] = "Sarı"

        # Special Definition: combine digit count and polarity (e.g. "4 Digit, COM-")
        digits = specs.get("digits", "")
        if not digits:
            if any(k in text_lower for k in ("four digits", "4 digits", "4 digit", "4-digit", "4digit")):
                digits = "4 Digit"
            elif any(k in text_lower for k in ("one digit", "single digit", "1 digit", "1-digit", "1digit")):
                digits = "1 Digit"
            elif any(k in text_lower for k in ("two digits", "dual digits", "dual digit", "2 digits", "2 digit", "2-digit", "2digit")):
                digits = "2 Digit"
            elif any(k in text_lower for k in ("three digits", "triple digit", "3 digits", "3 digit", "3-digit", "3digit")):
                digits = "3 Digit"
            if digits:
                specs["digits"] = digits

        polarity = specs.get("polarity", "")
        if not polarity:
            if any(k in text_lower for k in ("common cathode", "com-", "com -", "c.c.")):
                polarity = "COM-"
            elif any(k in text_lower for k in ("common anode", "com+", "com +", "c.a.")):
                polarity = "COM+"
            if polarity:
                specs["polarity"] = polarity

        if "special_def_display" not in specs:
            if digits and polarity:
                specs["special_def_display"] = f"{digits}, {polarity}"
            elif digits:
                specs["special_def_display"] = digits
            elif polarity:
                specs["special_def_display"] = polarity

        # Manufacturer
        if "manufacturer" not in specs:
            if "foryard" in text_lower or pn.startswith("FY"):
                specs["manufacturer"] = "Foryard"
                specs["manufacturer_code"] = "FO"

    elif material_type == "ADP":
        # Type Adaptor
        t_adp = specs.get("type_adaptor", "")
        if not t_adp:
            if any(k in text_lower for k in ("desktop", "c14", "c8", "masaüstü")):
                t_adp = "AC/DC Masaüstü Adaptör"
            elif any(k in text_lower for k in ("car charger", "cigarette", "çakmaklık")):
                t_adp = "Çakmaklık"
            elif any(k in text_lower for k in ("adjustable", "ayarlanabilir")):
                t_adp = "AC/DC Ayarlanabilir Güç Kaynağı"
            else:
                t_adp = "AC/DC Duvar Tipi Adaptör"
        specs["type_adaptor"] = t_adp

        # Input Voltage (default 176 - 264VAC in DEKA ERP rules)
        if "voltage_adapter_input" not in specs:
            specs["voltage_adapter_input"] = "176 - 264VAC"

        # Output Voltage
        v_out = specs.get("voltage_output") or specs.get("voltage_adapter_output") or specs.get("voltage")
        if not v_out:
            m_vo = re.search(r"(?:rated\s+output\s+voltage|output\s+voltage|输出电压)[^\d\n]*(\d+(?:\.\d+)?)\s*(?:vdc|v)?", text_lower)
            if not m_vo:
                m_vo = re.search(r"\b(\d{1,2}(?:\.\d+)?)\s*(?:vdc|v\s+output|v\s+rated)\b", text_lower)
            if m_vo:
                v_num = float(m_vo.group(1))
                v_out = f"{int(v_num)}VDC" if v_num.is_integer() else f"{v_num}VDC"
        if v_out:
            specs["voltage_output"] = v_out
            specs["voltage_adapter_output"] = v_out

        # Output Current
        i_out = specs.get("current_output") or specs.get("current_adapter_output") or specs.get("current")
        if not i_out:
            m_ma = re.search(r"(?:rated\s+output\s+current|output\s+current|输出电流)[^\d\n]*(\d{3,4})\s*(?:ma)?", text_lower)
            if m_ma:
                ma_val = float(m_ma.group(1))
                a_val = ma_val / 1000.0
                i_out = f"{int(a_val)}A" if a_val.is_integer() else f"{a_val:.1f}A"
            else:
                m_a = re.search(r"(?:rated\s+output\s+current|output\s+current|输出电流)[^\d\n]*(\d+(?:\.\d+)?)\s*a\b", text_lower)
                if not m_a:
                    m_a = re.search(r"\b(\d+(?:\.\d+)?)\s*a\b", text_lower)
                if m_a:
                    a_val = float(m_a.group(1))
                    i_out = f"{int(a_val)}A" if a_val.is_integer() else f"{a_val:.1f}A"
        if i_out:
            specs["current_output"] = i_out
            specs["current_adapter_output"] = i_out

        # Cable Specification (e.g. 1.5mm Cable / 1.5M / 1.5m)
        if "cable" not in specs or not specs["cable"]:
            m_cable = (
                re.search(r"(?:wire\s+size|dc\s+cable|输出线|dc\s*output)[^\n\r]*?[\\/](\d+(?:\.\d+)?)\s*[mM][\\/]", text, re.I)
                or re.search(r"\b(\d+(?:\.\d+)?)\s*[mM]\s*(?:dc\s+)?cable\b", text_lower)
                or re.search(r"\\(\d+(?:\.\d+)?)[mM]\\", text)
                or re.search(r"\b(\d+(?:\.\d+)?)\s*mm\s*cable\b", text_lower)
            )
            if m_cable:
                c_len = m_cable.group(1)
                specs["cable"] = f"{c_len}mm Cable"

        # Serial counter (e.g. 机种编号 SK6011-1200200V1-01 -> 011)
        if "serial_counter" not in specs or not specs["serial_counter"]:
            m_serial = re.search(r"(?:机种编号|机种型号|serial\s*no\.?)\s*[:：\s]*[A-Za-z]+(\d{1,2})(\d{3})", text, re.I)
            if not m_serial:
                m_serial = re.search(r"\bSK\d{1,2}(\d{3})\b", text)
            if m_serial:
                specs["serial_counter"] = m_serial.group(m_serial.lastindex)
            else:
                specs["serial_counter"] = "011"

    elif material_type == "ICM":
        if "size_memory" not in specs:
            pn_icm = (clean_inner_pn or pn).strip().upper()
            m_mem = re.search(r"\b(\d+(?:\.\d+)?)\s*(kbit|kb|mbit|mb|gbit|gb)\b", text_lower)
            if m_mem:
                u_mem = m_mem.group(2)
                unit_std = "Kb" if u_mem.startswith("k") else ("Mb" if u_mem.startswith("m") else "Gb")
                specs["size_memory"] = f"{m_mem.group(1)}{unit_std}"
            elif re.match(r"^(?:24LC|24C|24AA|CAT24C|M24C|AT24C)(\d{2,3})", pn_icm):
                m_ee = re.match(r"^(?:24LC|24C|24AA|CAT24C|M24C|AT24C)(\d{2,3})", pn_icm)
                if m_ee:
                    specs["size_memory"] = f"{int(m_ee.group(1))}Kb"
            elif re.match(r"^(?:W25[QX]|AT25SF|MX25L|GD25Q)(\d{2,3})", pn_icm):
                m_fl = re.match(r"^(?:W25[QX]|AT25SF|MX25L|GD25Q)(\d{2,3})", pn_icm)
                if m_fl:
                    code_n = m_fl.group(1)
                    if code_n == "01":
                        specs["size_memory"] = "1Gb"
                    elif code_n in ("04", "041", "40"):
                        specs["size_memory"] = "4Mb"
                    elif code_n in ("08", "80"):
                        specs["size_memory"] = "8Mb"
                    elif code_n in ("16", "32", "64", "128", "256"):
                        specs["size_memory"] = f"{int(code_n)}Mb"

    elif material_type == "ICD":
        if "type_driver" not in specs:
            if any(k in text_lower for k in ("ses entegresi", "audio", "speaker amp", "class-d", "class d")):
                specs["type_driver"] = "Ses Entegresi"
            elif any(k in text_lower for k in ("motor sürücü", "motor driver", "stepper", "h-bridge", "brushless", "bldc")):
                specs["type_driver"] = "Motor Sürücü"
            elif any(k in text_lower for k in ("led sürücü", "led driver", "constant current led")):
                specs["type_driver"] = "Led Sürücü"
            elif any(k in text_lower for k in ("güç sürücü", "gate driver", "half-bridge", "half bridge", "mosfet driver", "power driver", "igbt driver")):
                specs["type_driver"] = "Güç Sürücü"

    elif material_type == "ICB":
        if "type_battery_ic" not in specs:
            pn_icb = (clean_inner_pn or pn).strip().upper()
            if any(k in text_lower for k in ("battery charger", "charger", "şarj")) or pn_icb.startswith(("TP4056", "BQ24", "BQ25")):
                specs["type_battery_ic"] = "Battery Chargers"
            elif any(k in text_lower for k in ("batarya koruma", "battery protection", "protector", "overcharge")) or pn_icb.startswith(("DW01", "S-8245")):
                specs["type_battery_ic"] = "Batarya Koruma"
            elif any(k in text_lower for k in ("batarya yönetimi", "battery management", "bms", "fuel gauge", "battery monitor")) or pn_icb.startswith("CW1244"):
                specs["type_battery_ic"] = "Batarya Yönetimi"

    elif material_type == "FLT":
        if "filter_type" not in specs:
            if "saw" in text_lower:
                specs["filter_type"] = "SAW Filters"
            elif "band pass" in text_lower or "bandpass" in text_lower:
                specs["filter_type"] = "Band Pass"
        if "frequency_str" not in specs:
            m_ff = re.search(r"\b(\d+(?:\.\d+)?)\s*(mhz|khz|ghz)\b", text_lower)
            if m_ff:
                u_f = "MHz" if m_ff.group(2) == "mhz" else ("kHz" if m_ff.group(2) == "khz" else "GHz")
                specs["frequency_str"] = f"{m_ff.group(1)}{u_f}"

    elif material_type == "ENC":
        if "encoder_resolution" not in specs:
            m_enc = re.search(r"\b(12|18|24)\s*(?:pulses?|ppr|detents?)\b", text_lower)
            if m_enc:
                specs["encoder_resolution"] = f"{m_enc.group(1)} pulses"

    elif material_type == "SPK":
        if "impedance_speaker" not in specs:
            m_imp = re.search(r"\b(\d+(?:\.\d+)?)\s*(?:ohm|ω)\b", text_lower)
            if m_imp:
                specs["impedance_speaker"] = f"{m_imp.group(1)} Ohm"
        if "sound_level_speaker" not in specs:
            m_db = re.search(r"\b(\d{2,3})\s*db\b", text_lower)
            if m_db:
                specs["sound_level_speaker"] = f"{m_db.group(1)}dB"
        if "size_speaker" not in specs:
            m_sz = re.search(r"\b(\d+(?:\.\d+)?\s*[x×]\s*\d+(?:\.\d+)?\s*mm)\b", text_lower)
            if m_sz:
                specs["size_speaker"] = re.sub(r"\s+", "", m_sz.group(1)).replace("×", "x")

    elif material_type == "ICC":
        from .providers import extract_icc_type_interface

        if not specs.get("type_interface") or text.strip():
            ti_extracted = extract_icc_type_interface(
                text,
                part_number=clean_inner_pn or part_number,
                rulebook=rulebook,
            )
            if ti_extracted:
                specs["type_interface"] = ti_extracted
        # If text explicitly describes an SMD module / microphone without a standard dictionary package, default to Non-Standard
        if not specs.get("package") and text.strip():
            ti_cf = (specs.get("type_interface") or "").casefold()
            if "non-standard" in text_lower or any(k in ti_cf for k in ("module", "microphone", "rf trans")):
                specs["package"] = "Non-Standard"

    # Common for ICs and discrete parts: set clean part number as value without clobbering already-resolved value_pn
    if material_type in ("OPT", "ICS", "MCU", "TRI", "SCR", "AMP", "FLT", "ICL", "ICM", "ICC", "ICD", "ICB"):
        if not specs.get("value_pn"):
            specs["value_pn"] = (clean_inner_pn or part_number).strip()

    return specs


CORE_ATTRIBUTES_BY_TYPE: dict[str, set[str]] = {
    "RES": {"mounting", "package", "value", "tolerance", "wattage", "compositionresistors", "specialdefinitionresistors", "q"},
    "CAP": {"mounting", "package", "packagecapacitor", "value", "valuecapacitors", "voltage", "tolerance", "temperature", "loadlife", "pitch", "sizecapacitor", "specialdefinitioncapacitors", "q"},
    "DIO": {"mounting", "package", "typediode", "value", "specialdefinitionall", "q"},
    "CON": {"mounting", "typeconnector", "pintypeofconnector", "pitchconnector", "pitch", "pinnumber", "angle", "q"},
    "IND": {"mounting", "package", "value", "sizeinductor", "q"},
    "FET": {"mounting", "package", "value", "fetchanneltype", "q"},
    "TRA": {"mounting", "package", "value", "typetransistor", "specialdefinitiontransistor", "q"},
    "ICR": {"mounting", "package", "typeregulator", "regulatoroutputvoltage", "regulatorcurrent", "voltage", "q"},
    "ICS": {"mounting", "package", "value", "q"},
    "ICC": {"mounting", "package", "typeinterfacesensorreceivertransceiver", "value", "q"},
    "MCU": {"mounting", "package", "value", "q"},
    "ICL": {"mounting", "package", "value", "valuelogicics", "q"},
    "ICM": {"mounting", "package", "sizememory", "value", "valuememory", "q"},
    "ICD": {"mounting", "package", "typesesmotorledentegre", "value", "q"},
    "ICB": {"mounting", "package", "typebataryayonetimentegresi", "value", "q"},
    "LED": {"mounting", "package", "ledcolor", "q"},
    "OPT": {"mounting", "package", "value", "q"},
    "REL": {"mounting", "relaycoilvoltage", "relaycontactvoltage", "relaycontactcurrent", "relaycontacttype", "q"},
    "FUS": {"mounting", "package", "typefuse", "fusecurrent", "q"},
    "VAR": {"mounting", "package", "varistorsize", "voltageac", "q"},
    "TER": {"mounting", "package", "typethermistor", "value", "tolerance", "q"},
    "CRY": {"mounting", "value", "valuecrystals", "q"},
    "POT": {"mounting", "value", "potturnnumber", "wattage", "q"},
    "SWT": {"mounting", "typeswitch", "q"},
    "FER": {"ferritetypes", "q"},
    "BUZ": {"mounting", "buzzerratedvoltage", "buzzerfrequency", "soundlevelbuzzer", "buzzersize", "q"},
    "TRF": {"mounting", "typetransformer", "serial", "q"},
    "LDR": {"mounting", "package", "pitch", "serial", "q"},
    "TRI": {"mounting", "package", "value", "q"},
    "SCR": {"mounting", "package", "value", "q"},
    "FLT": {"mounting", "package", "filtertype", "value", "q"},
    "AMP": {"mounting", "package", "q"},
    "ANT": {"mounting", "typeantenna", "q"},
    "BAH": {"mounting", "typebatteryholder", "q"},
    "DSP": {"mounting", "typedisplay", "colordisplayled", "specialdefinitiondisplay", "q"},
    "ADP": {"typeadaptor", "voltageadapterinput", "voltageadapteroutput", "currentadapteroutput", "serial", "q"},
    "MIC": {"mounting", "voltage", "soundlevelmic", "impedancemic", "pitch", "micfrequency", "q"},
    "SPK": {"mounting", "impedancespeaker", "soundlevelspeaker", "sizespeaker", "q"},
    "ENC": {"mounting", "encoderresolution360", "serial", "q"},
}

CARD_OR_INTERFACE_CONNECTORS: set[str] = {
    "SIM Card", "MicroSIM Card", "MicroSD Card", "Memory Connectors",
    "USB C Type", "USB A Type", "USB-microB", "USB MINI B Type",
    "DC Power Jack", "Modular Jack",
}


_SYNONYM_GROUPS: list[set[str]] = [
    # Colors (English / Turkish)
    {"white", "beyaz"},
    {"red", "kırmızı", "kirmizi"},
    {"green", "yeşil", "yesil"},
    {"blue", "mavi"},
    {"yellow", "sarı", "sari"},
    {"orange", "turuncu"},
    {"amber", "kehribar", "sarı", "sari"},
    {"full color", "full-color", "rgb", "renkli"},
    # Display polarity / electrical definitions
    {"common cathode", "com-", "com -", "c.c.", "cc"},
    {"common anode", "com+", "com +", "c.a.", "ca"},
    # Mounting types
    {"through hole", "through-hole", "tht", "dip", "th"},
    {"surface mount", "surface-mount", "smt", "smd"},
    # Contact / Switch states
    {"normally open", "no"},
    {"normally closed", "nc"},
    # Display types
    {"7 segment display", "7-segment display", "seven segment display", "7 segment", "seven segment"},
]

MULTILINGUAL_SYNONYMS: dict[str, set[str]] = {}
for _group in _SYNONYM_GROUPS:
    for _item in _group:
        _k = _item.casefold()
        if _k not in MULTILINGUAL_SYNONYMS:
            MULTILINGUAL_SYNONYMS[_k] = set()
        MULTILINGUAL_SYNONYMS[_k].update(g.casefold() for g in _group)


def _check_synonym_match(val_clean: str, desc_clean: str) -> bool:
    """Check if val_clean and desc_clean match via multilingual synonyms."""
    if val_clean == desc_clean:
        return True

    # 1. Direct single-term synonym lookup
    syns_val = MULTILINGUAL_SYNONYMS.get(val_clean, set())
    if desc_clean in syns_val:
        return True
    syns_desc = MULTILINGUAL_SYNONYMS.get(desc_clean, set())
    if val_clean in syns_desc:
        return True

    # 2. Multi-word composite synonym normalization
    v_tokens = [t.strip() for t in re.split(r"[\s,;]+", val_clean) if t.strip()]
    d_tokens = [t.strip() for t in re.split(r"[\s,;]+", desc_clean) if t.strip()]

    if len(v_tokens) == len(d_tokens) and len(v_tokens) > 0:
        match_all = True
        for vt, dt in zip(v_tokens, d_tokens):
            if vt != dt and dt not in MULTILINGUAL_SYNONYMS.get(vt, set()) and vt not in MULTILINGUAL_SYNONYMS.get(dt, set()):
                match_all = False
                break
        if match_all:
            return True

    # 3. Phrase replacement
    v_replaced = val_clean
    d_replaced = desc_clean
    for group in _SYNONYM_GROUPS:
        canonical = min(group, key=len)
        for term in sorted(group, key=len, reverse=True):
            if term != canonical and term in v_replaced:
                v_replaced = re.sub(rf"(?:^|[\s,;/]){re.escape(term)}(?:$|[\s,;/])", f" {canonical} ", v_replaced)
            if term != canonical and term in d_replaced:
                d_replaced = re.sub(rf"(?:^|[\s,;/]){re.escape(term)}(?:$|[\s,;/])", f" {canonical} ", d_replaced)

    v_replaced_clean = re.sub(r"\s+", " ", v_replaced).strip()
    d_replaced_clean = re.sub(r"\s+", " ", d_replaced).strip()
    if v_replaced_clean and v_replaced_clean == d_replaced_clean:
        return True

    return False


def _find_candidate_specs_for_attribute(
    attr_norm: str,
    attr_display_name: str,
    specs: dict[str, Any],
    entries: tuple[RuleEntry, ...],
) -> list[tuple[str, str]]:
    """Gather candidate (spec_key, spec_value) pairs from specs for an attribute."""
    candidates: list[tuple[int, str, str]] = []

    _EXCLUDED_META_KEYS = {
        "is_catalog", "notes", "description", "raw_text", "datasheet_path",
        "material_type", "manufacturer_code", "capacitance_pf", "part_number",
        "datasheet_url", "serial_counter", "value_pn", "value_diode", "value_fet", "value_tra",
    }
    _GENERIC_STOPWORDS = {
        "type", "tip", "value", "size", "number", "no", "relay", "contact",
        "special", "def", "definition", "interface", "sensor", "receiver", "transceiver",
        "resistor", "resistors", "capacitor", "capacitors", "inductor", "diode",
        "regulator", "display", "adapter", "buzzer", "fuse", "switch", "thermistor",
    }

    attr_clean = attr_norm.replace("definition", "def").casefold()
    attr_tokens = set(re.findall(r"[a-z0-9]+", attr_display_name.casefold())) - _GENERIC_STOPWORDS

    for k, v in specs.items():
        if v is None or v == "":
            continue
        if k in _EXCLUDED_META_KEYS:
            continue

        val_str = str(v).strip()
        k_clean = _normalize_label(k).replace("definition", "def").casefold()
        k_tokens = set(re.findall(r"[a-z0-9]+", k.casefold())) - _GENERIC_STOPWORDS

        priority = 0

        if k_clean == attr_clean or _normalize_label(k) == attr_norm:
            priority = 100
        elif len(k_clean) >= 5 and (k_clean in attr_clean or attr_clean in k_clean):
            priority = 80
        elif k_tokens and attr_tokens and (k_tokens & attr_tokens):
            priority = 60
        else:
            val_clean = val_str.rstrip(",").strip().casefold()
            for e in entries:
                e_desc_clean = (e.value_description or "").rstrip(",").strip().casefold()
                if e_desc_clean and (val_clean == e_desc_clean or _check_synonym_match(val_clean, e_desc_clean)):
                    priority = 40
                    break

        if priority > 0:
            candidates.append((priority, k, val_str))

    candidates.sort(key=lambda x: x[0], reverse=True)
    return [(k, val) for _, k, val in candidates]


def _is_dimension_part_present(part: str, text: str) -> bool:
    """Check if a dimension part (or its synonyms) is present as a token/phrase in text."""
    part = part.casefold()
    text = text.casefold()
    p_pat = rf"(?:^|[\s,;/]){re.escape(part)}(?:$|[\s,;/])"
    if re.search(p_pat, text):
        return True
    for syn in MULTILINGUAL_SYNONYMS.get(part, ()):
        s_pat = rf"(?:^|[\s,;/]){re.escape(syn)}(?:$|[\s,;/])"
        if re.search(s_pat, text):
            return True
    subparts = [p.strip() for p in text.split(",") if p.strip()]
    if len(subparts) > 1:
        for sp in subparts:
            if _check_synonym_match(sp, part):
                return True
    return False


def _match_spec_to_entries(
    cand_val: str,
    entries: tuple[RuleEntry, ...],
) -> tuple[RuleEntry | None, str]:
    """Match a candidate spec value against candidate RuleEntry items for this SORTNO."""
    if not cand_val:
        return None, "BULUNAMADI"

    val_str = str(cand_val).strip()
    val_clean = val_str.rstrip(",").strip().casefold()

    # Pass 1: Exact match (case-insensitive, ignoring trailing punctuation)
    for e in entries:
        desc = (e.value_description or "").strip().rstrip(",").strip().casefold()
        if desc and val_clean == desc:
            return e, "TAM EŞLEŞTİ"

    # Pass 2: Synonym expansion match
    for e in entries:
        desc = (e.value_description or "").strip().rstrip(",").strip().casefold()
        if desc and _check_synonym_match(val_clean, desc):
            return e, "TAM EŞLEŞTİ"

    # Pass 3: Substring / token boundary match
    for e in entries:
        desc = (e.value_description or "").strip().rstrip(",").strip().casefold()
        if not desc:
            continue
        desc_parts = [p.strip() for p in desc.split(",") if p.strip()]
        if len(desc_parts) >= 2:
            # Multi-dimensional composite attribute (e.g. '4 Digit, COM-,')
            # Require all core dimension tokens (e.g. both digit count and polarity) to be present in val_clean
            if all(_is_dimension_part_present(dp, val_clean) for dp in desc_parts):
                return e, "TAM EŞLEŞTİ"
        else:
            pattern_desc = rf"(?:^|[\s,;/]){re.escape(desc)}(?:$|[\s,;/])"
            pattern_val = rf"(?:^|[\s,;/]){re.escape(val_clean)}(?:$|[\s,;/])"
            if re.search(pattern_desc, val_clean) or re.search(pattern_val, desc):
                return e, "TAM EŞLEŞTİ"

    # Pass 4: Token set overlap
    v_tokens = set(re.findall(r"[\w\+\-]+", val_clean))
    if len(v_tokens) >= 2:
        for e in entries:
            desc = (e.value_description or "").strip().rstrip(",").strip().casefold()
            d_tokens = set(re.findall(r"[\w\+\-]+", desc))
            if v_tokens and v_tokens == d_tokens:
                return e, "TAM EŞLEŞTİ"

    return None, "BULUNAMADI"


def _get_rulebook_attribute_sorts(rulebook: RuleBook, type_key: str) -> list[tuple[float, str, tuple[RuleEntry, ...]]]:
    rb_id = id(rulebook)
    with _RULEBOOK_SORT_CACHE_LOCK:
        per_rb = _RULEBOOK_SORT_CACHE_MAP.get(rb_id)
        if per_rb is not None and type_key in per_rb:
            return per_rb[type_key]

    by_sort: dict[tuple[float, str], list[RuleEntry]] = {}
    for e in rulebook.entries:
        if _normalize_label(e.material_type) == type_key and e.attribute_name:
            try:
                s_order = float(e.sort_order)
            except (ValueError, TypeError):
                s_order = 999.0
            by_sort.setdefault((s_order, _normalize_attribute(e.attribute_name)), []).append(e)

    attribute_sorts: list[tuple[float, str, tuple[RuleEntry, ...]]] = [
        (s, a, tuple(ents)) for (s, a), ents in sorted(by_sort.items(), key=lambda x: x[0][0])
    ]
    with _RULEBOOK_SORT_CACHE_LOCK:
        per_rb = _RULEBOOK_SORT_CACHE_MAP.get(rb_id)
        if per_rb is None:
            per_rb = {}
            weakref.finalize(rulebook, _evict_rulebook_caches, rb_id)
            _RULEBOOK_SORT_CACHE_MAP[rb_id] = per_rb
        per_rb[type_key] = attribute_sorts
    return attribute_sorts


def map_specs_to_erp(rulebook: RuleBook, material_type: str, specs: dict[str, Any]) -> tuple[list[PropertyMapping], str, str]:
    """Map extracted specifications to the exact ERP rules for the material type."""
    material_type = (material_type or "").strip().upper()
    type_key = _normalize_label(material_type)
    typed_rules = rulebook.by_type_attribute.get(type_key, {})
    if not typed_rules:
        # Fallback if material type not found in rulebook
        return [], "", ""

    attribute_sorts = _get_rulebook_attribute_sorts(rulebook, type_key)

    mappings: list[PropertyMapping] = []
    description_tokens: list[str] = []
    code_tokens: list[str] = []

    _cap_non_meta_str = " ".join(
        str(v)
        for k, v in specs.items()
        if k not in ("datasheet_url", "manufacturer", "manufacturer_code", "value_pn")
    ).casefold()
    _has_elec_signal = (
        bool(specs.get("load_life"))
        or bool(specs.get("size_cap"))
        or any(k in _cap_non_meta_str for k in ("electrolytic", "aluminium", "aluminum", "radial"))
    )
    is_ceramic_mlcc = (
        material_type == "CAP"
        and not _has_elec_signal
        and (
            specs.get("package") in ("0201", "0402", "0603", "0805", "1206", "1210", "1812", "2220")
            or specs.get("special_def") in ("X7R", "X5R", "C0G", "NP0", "Y5V", "X7S", "NPO")
            or "mlcc" in _cap_non_meta_str
            or (specs.get("mounting") == "SMD" and "tantalum" not in _cap_non_meta_str)
        )
    )
    is_electrolytic = (
        material_type == "CAP"
        and not is_ceramic_mlcc
        and _has_elec_signal
    )

    for sort_no, attr_norm, entries in attribute_sorts:
        raw_name = entries[0].attribute_name if entries else ""
        attr_display_name = raw_name.strip()
        matched_entry: RuleEntry | None = None
        extracted_val_str = ""
        status = "BULUNAMADI"
        is_default_rule = False

        # Sub-group conditional attributes: ceramic MLCCs do not show loadlife, pitch, sizecapacitor in property mappings, but DEKA ERP code requires '0' for each
        if is_ceramic_mlcc and any(k in attr_norm for k in ("loadlife", "pitch", "sizecapacitor")):
            code_tokens.append("0")
            continue

        if is_electrolytic and "specialdefinition" in attr_norm:
            continue

        # Sequential ERP Counter (e.g. Serial Antenna Number, Serial Connector Number, Serial Crystal Number, etc.)
        # Guard: LED 'Serial Led Number' holds real Kelvin color-temp entries (5700K, 4000K...) rather than a blank counter.
        is_blank_serial_counter = (
            "serial" in attr_norm
            and not any((e.value_description or "").strip() for e in entries)
        )
        if is_blank_serial_counter:
            counter_val = get_serial_counter_value(material_type, specs.get("serial_counter"))
            mappings.append(PropertyMapping(
                attribute_name=attr_display_name,
                sort_no=sort_no,
                extracted_value=f"DEKA ERP Dahili Sıra Sayacı ({counter_val})",
                matched_erp_value="Otomatik Sayaç",
                erp_code=counter_val,
                prefix=entries[0].prefix or "",
                status="ERP SAYAÇ (Dahili)",
            ))
            code_tokens.append(counter_val)
            continue

        # 1. MOUNTING
        if attr_norm == "mounting":
            target = str(specs.get("mounting") or "SMD").strip().upper()
            extracted_val_str = target
            for e in entries:
                if e.value == "S" and target == "SMD":
                    matched_entry = e
                    break
                elif e.value == "T" and target == "TH":
                    matched_entry = e
                    break
                elif e.value == "C" and target in ("C", "CABLE"):
                    matched_entry = e
                    break
                elif e.value_description and target in e.value_description.upper():
                    matched_entry = e
                    break
            if matched_entry:
                status = "TAM EŞLEŞTİ"

        # 2. PACKAGE
        elif attr_norm in ("package", "packagecapacitor", "packageinductor"):
            pkg = str(specs.get("package") or "").strip()
            # Non-EIA 4-digit molded dimension codes on Inductors (e.g. '4030', '1275', '0630', '2525')
            # belong to Size Inductor, not EIA Package (preserve standard EIA 0402/0603/0805/1206/1210/1812/2010/2512).
            if (
                material_type == "IND"
                and specs.get("size_inductor")
                and re.fullmatch(r"\d{4}", pkg)
                and pkg not in ("0201", "0402", "0603", "0805", "1206", "1210", "1812", "2010", "2512")
            ):
                continue
            extracted_val_str = pkg
            if pkg:
                def _norm_pkg_key(val: str) -> str:
                    base = re.sub(r"\bpackage\b", "", (val or "").strip().rstrip(",").strip(), flags=re.I)
                    return re.sub(r"[^A-Za-z0-9]", "", base).upper()

                _prefer_2char_pkg = material_type in set(load_canonical_overrides().get("package_prefer_2char_types") or ())

                def _pick_best_pkg_entry(cands: list[RuleEntry]) -> RuleEntry:
                    """When rules.xlsx has duplicate descriptions (e.g. 'ZF)' vs 'ZF9' for LGA, 'Z' vs 'ZK' for TSSOP-8,
                    'ZE1' vs 'V1' for 6-WDFN on ICS), prefer clean alphanumeric codes (and 2-char codes for configured types)."""
                    if len(cands) == 1:
                        return cands[0]
                    return min(
                        cands,
                        key=lambda e: (
                            0 if (e.value or "").strip().isalnum() else 1,
                            0 if (len((e.value or "").strip()) >= 2 or (e.value or "").strip() == "0") else 1,
                            (0 if len((e.value or "").strip()) == 2 else 1) if _prefer_2char_pkg else 0,
                        ),
                    )

                pkg_norm = _norm_pkg_key(pkg)
                # Pass 0a: exact case-insensitive string match (ignoring trailing comma)
                exact_cands = [
                    e for e in entries
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == pkg.casefold()
                ]
                if exact_cands:
                    matched_entry = _pick_best_pkg_entry(exact_cands)
                    status = "TAM EŞLEŞTİ"
                # Pass 0b: exact hyphen/space/Package-normalized match (matches 'SOT-23' -> 'SOT23,' NOT 'SOT-23-8,'; '0603' -> '0603 Package,')
                if not matched_entry and pkg_norm:
                    norm_cands = [
                        e for e in entries
                        if not re.search(r"\b\d+x", e.value_description or "", re.I)
                        and _norm_pkg_key(e.value_description or "") == pkg_norm
                    ]
                    if norm_cands:
                        matched_entry = _pick_best_pkg_entry(norm_cands)
                        status = "TAM EŞLEŞTİ"
                # Pass 0c: Exposed-pad alias when bare package missing (e.g. MSOP-8 -> MSOP-8EP)
                if not matched_entry and pkg_norm and not pkg_norm.endswith("EP"):
                    ep_cands = [
                        e for e in entries
                        if _norm_pkg_key(e.value_description or "") == f"{pkg_norm}EP"
                    ]
                    if ep_cands:
                        matched_entry = _pick_best_pkg_entry(ep_cands)
                        status = "TAM EŞLEŞTİ"
                # Pass 1: strict hyphen-aware boundary match (so 'SOT-23' NEVER matches 'SOT-23-8' or 'TSOT-23-8'!)
                if not matched_entry:
                    pkg_pat = rf"(?<![A-Za-z0-9\-]){re.escape(pkg)}(?![A-Za-z0-9\-])"
                    for e in entries:
                        desc = e.value_description or ""
                        if re.search(r"\b\d+x", desc, re.I):
                            continue
                        if re.search(pkg_pat, desc, re.I):
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                # Pass 1b: Reversed pin-count & family IC aliases (e.g. '24-QFN' <-> 'QFN-24', 'UFQFPN-32' <-> '32-UFQFN', 'SPDIP-28' -> 'DIP28', 'MAPBGA-289' -> '289-LFBGA')
                if not matched_entry:
                    m_rev_a = re.fullmatch(r"([A-Za-z]+)-?(\d+)", pkg.strip())
                    m_rev_b = re.fullmatch(r"(\d+)-([A-Za-z]+)", pkg.strip())
                    alias_norms: list[str] = []
                    if m_rev_a:
                        fam_a, pin_a = m_rev_a.group(1).upper(), m_rev_a.group(2)
                        alias_norms.append(f"{pin_a}{fam_a}")
                        if fam_a == "UFQFPN":
                            alias_norms.extend([f"{pin_a}UFQFN", f"UFQFN{pin_a}"])
                        elif fam_a == "UFQFN":
                            alias_norms.extend([f"{pin_a}UFQFPN", f"UFQFPN{pin_a}"])
                        elif fam_a in ("SPDIP", "PDIP"):
                            alias_norms.extend([f"DIP{pin_a}", f"{pin_a}DIP"])
                    elif m_rev_b:
                        pin_b, fam_b = m_rev_b.group(1), m_rev_b.group(2).upper()
                        alias_norms.append(f"{fam_b}{pin_b}")
                        if fam_b == "UFQFPN":
                            alias_norms.extend([f"{pin_b}UFQFN", f"UFQFN{pin_b}"])
                        elif fam_b == "UFQFN":
                            alias_norms.extend([f"{pin_b}UFQFPN", f"UFQFPN{pin_b}"])
                    for an in alias_norms:
                        cands_a = [
                            e for e in entries
                            if not re.search(r"\b\d+x", e.value_description or "", re.I)
                            and _norm_pkg_key(e.value_description or "") == an
                        ]
                        if cands_a:
                            matched_entry = _pick_best_pkg_entry(cands_a)
                            status = "TAM EŞLEŞTİ"
                            break
                    # Unique BGA ball-count match for vendor BGA variants (e.g. 'MAPBGA-289' -> '289-LFBGA')
                    if not matched_entry and m_rev_a and m_rev_a.group(1).upper().endswith("BGA"):
                        bga_pins = m_rev_a.group(2)
                        bga_cands = [
                            e for e in entries
                            if re.fullmatch(rf"(?:{bga_pins}[A-Z]*BGA|[A-Z]*BGA{bga_pins})", _norm_pkg_key(e.value_description or ""))
                        ]
                        if len(bga_cands) == 1:
                            matched_entry = bga_cands[0]
                            status = "YAKIN EŞLEŞTİ"
                # Pass 2: ICC Non-Standard fallback for custom/dimensional/unlisted SMD packages (e.g. 'SMD,18x25.5mm', 'LGA-6', 'PG-TSON-10')
                if not matched_entry and material_type == "ICC":
                    non_std = next(
                        (e for e in entries if "non-standard" in (e.value_description or "").casefold()),
                        None,
                    )
                    if non_std is not None:
                        matched_entry = non_std
                        status = "TAM EŞLEŞTİ" if pkg.casefold().strip() == "non-standard" else "YAKIN EŞLEŞTİ"

        # 3. VALUE
        elif attr_norm in ("value", "valuecapacitors", "valueresistors", "valueresistor", "valuecrystals"):
            if material_type == "CAP":
                target_val = str(specs.get("capacitance_str") or "").strip()
                extracted_val_str = target_val
                if target_val:
                    # Pass 1: exact string / unit match (e.g. '1000pF' in '1000pF,', '0.1uF' in '0.1uF,')
                    for e in entries:
                        desc = (e.value_description or "").strip().rstrip(",").strip().casefold()
                        if desc == target_val.casefold():
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                    # Pass 2: exact normalized numeric comparison (NO blind substring fallback!)
                    if not matched_entry:
                        c_target = _extract_capacitance(target_val.casefold())
                        if c_target is not None:
                            for e in entries:
                                c_entry = _extract_capacitance((e.value_description or "").casefold())
                                if c_entry is not None and c_entry == c_target:
                                    matched_entry = e
                                    status = "TAM EŞLEŞTİ"
                                    break

            elif material_type == "RES":
                target_val = str(specs.get("resistance_str") or "").strip()
                extracted_val_str = target_val
                if target_val:
                    t_cf = target_val.rstrip(",").strip().casefold()
                    # Pass 1: exact string match
                    for e in entries:
                        desc = (e.value_description or "").strip().rstrip(",").strip().casefold()
                        if desc == t_cf:
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                    # Pass 2: exact numeric equality with _normalize_mega (fixes 0R, 1k, 2k, 20k, 2.2M, 4.7M!)
                    if not matched_entry:
                        r_target = _extract_resistance(_normalize_mega(target_val).casefold())
                        if r_target is not None:
                            for e in entries:
                                r_entry = _extract_resistance(_normalize_mega(e.value_description or "").casefold())
                                if r_entry is not None and r_entry == r_target:
                                    matched_entry = e
                                    status = "TAM EŞLEŞTİ"
                                    break

            elif material_type == "IND":
                target_val = str(specs.get("inductance_str") or "").strip()
                extracted_val_str = target_val
                if target_val:
                    t_cf = target_val.rstrip(",").strip().casefold()
                    for e in entries:
                        if (e.value_description or "").strip().rstrip(",").strip().casefold() == t_cf:
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                    if not matched_entry:
                        i_target = _extract_inductance(target_val.casefold())
                        if i_target is not None:
                            for e in entries:
                                i_entry = _extract_inductance((e.value_description or "").casefold())
                                if i_entry is not None and i_entry == i_target:
                                    matched_entry = e
                                    status = "TAM EŞLEŞTİ"
                                    break

            elif material_type in ("TER", "POT"):
                target_val = str(specs.get("resistance_str") or "").strip()
                extracted_val_str = target_val
                if target_val:
                    t_cf = target_val.rstrip(",").strip().casefold()
                    for e in entries:
                        if (e.value_description or "").strip().rstrip(",").strip().casefold() == t_cf:
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                    if not matched_entry:
                        r_target = _extract_resistance(_normalize_mega(target_val).casefold())
                        if r_target is not None:
                            for e in entries:
                                r_entry = _extract_resistance(_normalize_mega(e.value_description or "").casefold())
                                if r_entry is not None and r_entry == r_target:
                                    matched_entry = e
                                    status = "TAM EŞLEŞTİ"
                                    break

            elif material_type == "CRY":
                target_val = specs.get("frequency_str", "") or specs.get("frequency", "") or specs.get("value", "")
                extracted_val_str = target_val
                if target_val:
                    # Pass 1: exact string match
                    for e in entries:
                        desc = (e.value_description or "").strip().rstrip(",").strip().casefold()
                        if desc == target_val.casefold().strip():
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                    # Pass 2: normalized frequency numeric comparison
                    if not matched_entry:
                        f_target = _extract_frequency_hz(target_val)
                        if f_target is not None:
                            best_diff = float("inf")
                            best_entry = None
                            for e in entries:
                                f_entry = _extract_frequency_hz(e.value_description or "")
                                if f_entry is not None:
                                    diff = abs(f_entry - f_target)
                                    rel_diff = diff / max(f_entry, f_target)
                                    if diff == 0:
                                        best_entry = e
                                        best_diff = 0
                                        break
                                    elif rel_diff < 0.05 and rel_diff < best_diff:
                                        best_entry = e
                                        best_diff = rel_diff
                            if best_entry:
                                matched_entry = best_entry
                                status = "TAM EŞLEŞTİ" if best_diff == 0 else "YAKIN EŞLEŞTİ"

            elif material_type == "DIO":
                target_val = specs.get("value_diode", "")
                extracted_val_str = target_val
                if target_val:
                    t_cf = target_val.strip().rstrip(",").strip().casefold()
                    # Pass 1: exact match
                    for e in entries:
                        if (e.value_description or "").strip().rstrip(",").strip().casefold() == t_cf:
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                    # Pass 2: word boundary match
                    if not matched_entry:
                        for e in entries:
                            if re.search(rf"\b{re.escape(t_cf)}\b", (e.value_description or "").casefold()):
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break
                    # Pass 3: substring or base-stem fallback (choose longest rulebook match)
                    if not matched_entry:
                        best_e = None
                        best_len = 0
                        for e in entries:
                            d_cf = (e.value_description or "").strip().rstrip(",").strip().casefold()
                            if not d_cf:
                                continue
                            if t_cf in d_cf or (len(d_cf) >= 4 and t_cf.startswith(d_cf)):
                                if len(d_cf) > best_len:
                                    best_e = e
                                    best_len = len(d_cf)
                        if best_e is not None:
                            matched_entry = best_e
                            status = "TAM EŞLEŞTİ"

            elif material_type in ("FET", "TRA"):
                target_val = specs.get("value_fet" if material_type == "FET" else "value_tra", "")
                extracted_val_str = target_val
                if target_val:
                    t_cf = target_val.strip().rstrip(",").strip().casefold()
                    for e in entries:
                        if (e.value_description or "").strip().rstrip(",").strip().casefold() == t_cf:
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                    if not matched_entry:
                        best_e = None
                        best_len = 0
                        for e in entries:
                            d_cf = (e.value_description or "").strip().rstrip(",").strip().casefold()
                            if not d_cf:
                                continue
                            if t_cf in d_cf or (len(d_cf) >= 4 and t_cf.startswith(d_cf)):
                                if len(d_cf) > best_len:
                                    best_e = e
                                    best_len = len(d_cf)
                        if best_e is not None:
                            matched_entry = best_e
                            status = "TAM EŞLEŞTİ"

            else:
                target_val = specs.get("value_pn", "")
                extracted_val_str = target_val
                if target_val:
                    t_cf = _tr_fold(target_val.strip().rstrip(",").strip())
                    t_stripped = re.sub(r"\(r\)$", "", t_cf)
                    t_stripped = re.sub(r"[-_]?(?:tr|reel)$", "", t_stripped)
                    # Pass 1a: Exact match first (preserves STKNXTR -> A68 vs STKNX -> A67, AZ431AN-ATRE1 -> B75 vs AZ431AN -> B74)
                    for e in entries:
                        d_cf = _tr_fold((e.value_description or "").strip().rstrip(",").strip())
                        if d_cf and d_cf == t_cf:
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                    # Pass 1b: Reel-stripped, parenthetical, '#' packaging, REN-prefix & 'x' wildcard exact match
                    if not matched_entry:
                        from .providers import expand_mpn_parentheses

                        alt_targets: list[str] = []
                        if t_stripped and t_stripped != t_cf:
                            alt_targets.append(t_stripped)
                        for exp_v in expand_mpn_parentheses(target_val.strip()):
                            ef = _tr_fold(exp_v.strip())
                            if ef and ef not in alt_targets:
                                alt_targets.append(ef)
                        if t_cf.startswith("renupd"):
                            alt_targets.append(t_cf[3:])
                        t_hash_base = t_cf.split("#", 1)[0] if "#" in t_cf else ""
                        for e in entries:
                            d_raw = (e.value_description or "").strip().rstrip(",").strip()
                            d_cf = _tr_fold(d_raw)
                            if not d_cf:
                                continue
                            if d_cf in alt_targets:
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break
                            if t_hash_base and "#" in d_cf and d_cf.split("#", 1)[0] == t_hash_base:
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break
                            if "x" in d_raw and len(d_raw) == len(t_cf):
                                pat_x = "^" + "".join("[a-z0-9]" if ch == "x" else re.escape(_tr_fold(ch)) for ch in d_raw) + "$"
                                if re.match(pat_x, t_cf):
                                    matched_entry = e
                                    status = "TAM EŞLEŞTİ"
                                    break
                    if not matched_entry:
                        best_e = None
                        best_len = 0
                        for e in entries:
                            d_cf = _tr_fold((e.value_description or "").strip().rstrip(",").strip())
                            if not d_cf:
                                continue
                            if t_cf in d_cf or (len(d_cf) >= 4 and t_cf.startswith(d_cf)):
                                if len(d_cf) > best_len:
                                    best_e = e
                                    best_len = len(d_cf)
                        if best_e is not None:
                            matched_entry = best_e
                            status = "TAM EŞLEŞTİ"

        # 4. VOLTAGE
        elif attr_norm == "voltage":
            target_volt = specs.get("voltage", "")
            extracted_val_str = target_volt
            if target_volt:
                for e in entries:
                    v_entry = _extract_voltage(e.value_description.casefold())
                    v_target = _extract_voltage(target_volt.casefold())
                    if v_entry is not None and v_target is not None and v_entry == v_target:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

        # 5. TOLERANCE
        elif attr_norm == "tolerance":
            target_tol = str(specs.get("tolerance") or "").strip()
            extracted_val_str = target_tol
            if target_tol:
                t_norm_str = target_tol.replace(" ", "").replace("+-", "±").rstrip(",").casefold()
                # Pass 1: Exact normalized string match (handles ±0.1pF, ±0.25pF, ±0.5pF, Jumper, +80/-20%, %0.5)
                for e in entries:
                    d_norm_str = (e.value_description or "").replace(" ", "").replace("+-", "±").rstrip(",").casefold()
                    if d_norm_str and d_norm_str == t_norm_str:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                # Pass 2: Numeric percentage & decimal float representation (e.g. 0.01 for 1%, 0.005 for 0.5%)
                if not matched_entry and "pf" not in t_norm_str and "jumper" not in t_norm_str:
                    t_target = _extract_tolerance(target_tol.casefold())
                    tol_num = re.search(r"(\d+(?:\.\d+)?)", target_tol)
                    for e in entries:
                        t_entry = _extract_tolerance((e.value_description or "").casefold())
                        if t_entry is not None and t_target is not None and t_entry == t_target:
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                        if tol_num and e.value_description:
                            try:
                                dec = float(e.value_description.strip(" ,%"))
                                if dec < 1.0 and abs(dec * 100.0 - float(tol_num.group(1))) < 0.01:
                                    matched_entry = e
                                    status = "TAM EŞLEŞTİ"
                                    break
                            except ValueError:
                                pass

        # 6. COMPOSITION (e.g. Composition - Resistors)
        elif "composition" in attr_norm:
            target_comp = specs.get("composition", "")
            extracted_val_str = target_comp
            if target_comp:
                for e in entries:
                    if target_comp.casefold() in e.value_description.casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

        # 7. SPECIAL DEFINITION / DIELECTRIC
        elif "specialdefinition" in attr_norm and material_type != "DSP":
            if material_type == "CAP" and int(float(sort_no)) == 100:
                target_sp = specs.get("special_def_2", "")
                extracted_val_str = target_sp
                if target_sp:
                    for e in entries:
                        if e.value_description and target_sp.casefold() in e.value_description.casefold():
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                if not matched_entry:
                    # For standard commercial MLCCs, DEKA ERP maps Sort 100 to 'A'
                    default_a = next((e for e in entries if str(e.value).strip() == "A"), None)
                    if default_a:
                        matched_entry = default_a
                        status = "TAM EŞLEŞTİ"
                        is_default_rule = True
            else:
                target_sp = specs.get("special_def", "")
                extracted_val_str = target_sp
                if target_sp:
                    for e in entries:
                        if e.value_description and target_sp.casefold() in e.value_description.casefold():
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
            if not matched_entry:
                # Generalized Null/Default Standard Rule Fallback for Qualifiers
                for e in entries:
                    val_s = str(e.value).strip() if e.value is not None else ""
                    desc_s = (e.value_description or "").strip().rstrip(",").strip()
                    if val_s in ("0", "00") or desc_s in ("", "Standart", "Standard", "None"):
                        pad2 = max((len(str(x.value).strip()) for x in entries if x.value is not None), default=1) >= 2
                        matched_entry = RuleEntry(
                            material_type=e.material_type,
                            attribute_code=e.attribute_code,
                            attribute_name=e.attribute_name,
                            value="00" if pad2 else "0",
                            value_description="Standart",
                            language=e.language,
                            sort_order=e.sort_order,
                            prefix=e.prefix,
                            suffix=e.suffix,
                        )
                        status = "TAM EŞLEŞTİ"
                        extracted_val_str = "Standart"
                        is_default_rule = True
                        break

        # 8. WATTAGE
        elif attr_norm == "wattage":
            target_w = str(specs.get("wattage") or "").strip()
            extracted_val_str = target_w
            if target_w:
                tw_cf = target_w.rstrip(",").casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == tw_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    w_target = _parse_power_watts(target_w)
                    if w_target is not None:
                        for e in entries:
                            w_entry = _parse_power_watts(e.value_description or "")
                            if w_entry is not None and abs(w_entry - w_target) <= max(1e-6, 0.005 * w_target):
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break

        # 9. TEMPERATURE
        elif attr_norm == "temperature":
            target_temp = specs.get("temperature", "")
            extracted_val_str = target_temp
            if target_temp:
                for e in entries:
                    if target_temp.casefold() in e.value_description.casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

        # 10. MANUFACTURER (Q)
        elif attr_norm == "q":
            target_mfr = specs.get("manufacturer", "")
            target_mfr_code = specs.get("manufacturer_code", "")
            mfr_registry = rulebook.manufacturers if (rulebook and rulebook.manufacturers) else KNOWN_MANUFACTURERS
            if target_mfr:
                alias_code = _SHORT_MFR_CODE_ALIASES.get(_tr_fold(target_mfr))
                if alias_code:
                    target_mfr_code = alias_code
                elif not target_mfr_code:
                    target_mfr_code = _resolve_manufacturer_code(target_mfr, rulebook)
            extracted_val_str = target_mfr
            if target_mfr or target_mfr_code:
                # Pass 0: exact code and compatible description match (e.g. 'KLY' == 'KLY' with description 'Kinley')
                if target_mfr_code:
                    for e in entries:
                        if target_mfr_code.upper() == e.value.strip().upper():
                            if not target_mfr or _tr_fold(target_mfr) in _tr_fold(e.value_description) or _tr_fold(e.value_description.strip().rstrip(",")) in _tr_fold(target_mfr):
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break
                # Pass 1: exact description match (e.g. 'TE Connectivity' == 'TE Connectivity' or 'Samsung' == 'Samsung')
                if not matched_entry and target_mfr:
                    for e in entries:
                        if _tr_fold(target_mfr) == _tr_fold(e.value_description.strip().rstrip(",")):
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                # Pass 2: word boundary match (e.g. '\bTE Connectivity\b' or '\bSamsung\b')
                if not matched_entry and target_mfr:
                    for e in entries:
                        if re.search(rf"\b{re.escape(_tr_fold(target_mfr))}\b", _tr_fold(e.value_description)):
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                # Pass 3: exact code match (e.g. 'TC' == e.value or 'FT' == e.value for FTDI)
                if not matched_entry and target_mfr_code:
                    for e in entries:
                        if target_mfr_code.upper() == e.value.strip().upper():
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                # Pass 4: substring match ONLY if length >= 4 (to avoid 2-letter false matches like 'TE' matching 'Qualitek')
                if not matched_entry and target_mfr and len(target_mfr) >= 4:
                    for e in entries:
                        if _tr_fold(target_mfr) in _tr_fold(e.value_description):
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break

        # 11. CONNECTOR ATTRIBUTES
        elif "typeconnector" in attr_norm:
            tc = specs.get("type_connector", "")
            extracted_val_str = tc
            if tc:
                for e in entries:
                    if tc.casefold() in e.value_description.casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif "pintype" in attr_norm:
            pt = specs.get("pin_type", "")
            extracted_val_str = pt
            if pt:
                for e in entries:
                    if pt.casefold() in e.value_description.casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
            if not matched_entry:
                tc = specs.get("type_connector", "")
                if tc in CARD_OR_INTERFACE_CONNECTORS:
                    # Card sockets, USB, and Jacks have no pin gender by default; map to unassigned rule entry '0'
                    for e in entries:
                        if str(e.value).strip() in ("0", "00", ""):
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
        elif "pitch" in attr_norm:
            tc = specs.get("type_connector", "")
            if tc in ("SIM Card", "MicroSIM Card", "MicroSD Card", "Memory Connectors"):
                # SIM and Memory card sockets have fixed unassigned pitch '00' in DEKA ERP
                for e in entries:
                    if str(e.value).strip() in ("00", "0", ""):
                        matched_entry = RuleEntry(
                            material_type=e.material_type,
                            attribute_code=e.attribute_code,
                            attribute_name=e.attribute_name,
                            value="00",
                            value_description="",
                            language=e.language,
                            sort_order=e.sort_order,
                            prefix=e.prefix,
                            suffix=e.suffix,
                        )
                        status = "TAM EŞLEŞTİ"
                        break
            else:
                p_val = specs.get("pitch", "")
                extracted_val_str = p_val
                if p_val:
                    # 1. Exact string match first (preserves '0.50mm' -> 'Z0' vs '0.5mm' -> '5', '0.80mm' -> 'E', etc.)
                    for e in entries:
                        if p_val.strip().casefold() == e.value_description.strip().rstrip(",").casefold():
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                    # 2. Float numeric tolerance match if no exact string match
                    if not matched_entry:
                        target_pitch_m = re.search(r"(\d+(?:\.\d+)?)", p_val)
                        target_pitch_num = float(target_pitch_m.group(1)) if target_pitch_m else None
                        if target_pitch_num is not None:
                            for e in entries:
                                em = re.search(r"(\d+(?:\.\d+)?)\s*mm", e.value_description.casefold())
                                if em and abs(float(em.group(1)) - target_pitch_num) < 0.001:
                                    matched_entry = e
                                    status = "TAM EŞLEŞTİ"
                                    break
                if not matched_entry and not p_val:
                    # Unspecified pitch in connector schema defaults to rule entry '0'
                    for e in entries:
                        if str(e.value).strip() in ("0", ""):
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
        elif "pinnumber" in attr_norm:
            pn_val = specs.get("pin_number", "")
            extracted_val_str = pn_val
            if pn_val:
                # 1. Exact description string match first (preserves multi-row/notations: '2x6 pin' -> '0E', '2x5 pin' -> '0D', '6P6C' -> '2A', '35 pin' -> '25', '40 pin' -> '23', '67 pin' -> '34')
                for e in entries:
                    desc_clean = e.value_description.strip().rstrip(",").casefold()
                    if desc_clean == pn_val.strip().casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                # 2. Pin count match (e.g. '2 pin', '3 pin', or bare integer '4' from LLM/UI)
                if not matched_entry:
                    t_m = re.search(r"^(\d+)(?:\s*pin)?$", str(pn_val).strip().casefold())
                    target_pin_count = int(t_m.group(1)) if t_m else None
                    if target_pin_count is not None:
                        for e in entries:
                            desc_clean = e.value_description.strip().rstrip(",").casefold()
                            if desc_clean == f"{target_pin_count} pin":
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break
                    if not matched_entry and target_pin_count is not None:
                        for e in entries:
                            em = re.search(r"^(\d+)\s*pin", e.value_description.strip().casefold())
                            if em and int(em.group(1)) == target_pin_count:
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break
        elif "angle" in attr_norm:
            ang = specs.get("angle", "")
            extracted_val_str = ang
            if ang:
                for e in entries:
                    if ang.casefold() in e.value_description.casefold() or (
                        "90" in ang and "90" in e.value_description
                    ) or (
                        "180" in ang and "180" in e.value_description
                    ):
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
            if not matched_entry and not ang:
                for e in entries:
                    if str(e.value).strip() in ("0", ""):
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

        # 12. DIODE TYPE
        elif "typediode" in attr_norm:
            td = str(specs.get("type_diode") or "").strip()
            extracted_val_str = td
            if td:
                td_cf = td.rstrip(",").casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == td_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    for e in entries:
                        if td_cf in (e.value_description or "").casefold():
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break

        # 13. FET CHANNEL TYPE (exact first so 'P Channel' NEVER hits 'N-P Channel'!)
        elif "fetchannel" in attr_norm:
            fc = str(specs.get("fet_channel") or "").strip()
            extracted_val_str = fc
            if fc:
                fc_cf = re.sub(r"\s+", " ", fc.rstrip(",").strip().casefold())
                for e in entries:
                    desc_cf = re.sub(r"\s+", " ", (e.value_description or "").strip().rstrip(",").strip().casefold())
                    if desc_cf == fc_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

        # 14. TRANSISTOR TYPE (exact first so 'NPN'/'PNP' NEVER hit 'NPN/PNP'!)
        elif "typetransistor" in attr_norm:
            tt = str(specs.get("tra_type") or "").strip()
            extracted_val_str = tt
            if tt:
                tt_cf = tt.rstrip(",").strip().casefold()
                for e in entries:
                    desc_cf = (e.value_description or "").strip().rstrip(",").strip().casefold()
                    if desc_cf == tt_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

        # 15. REGULATOR ATTRIBUTES
        elif "typeregulator" in attr_norm:
            tr = str(specs.get("type_regulator") or "").strip()
            extracted_val_str = tr
            if tr:
                tr_cf = tr.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == tr_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    for e in entries:
                        if tr_cf in (e.value_description or "").casefold():
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
        elif "regulatoroutputvoltage" in attr_norm:
            rv = str(specs.get("regulator_voltage") or "").strip()
            extracted_val_str = rv
            if rv:
                rv_cf = rv.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == rv_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    v_t = _parse_voltage_volts(rv)
                    if v_t is not None:
                        for e in entries:
                            v_e = _parse_voltage_volts(e.value_description or "")
                            if v_e is not None and abs(v_e - v_t) <= 1e-4:
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break
        elif "regulatorcurrent" in attr_norm:
            rc = str(specs.get("regulator_current") or specs.get("current") or "").strip()
            extracted_val_str = rc
            if rc:
                rc_cf = rc.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == rc_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    i_t = _parse_current_amps(rc)
                    if i_t is not None:
                        for e in entries:
                            i_e = _parse_current_amps(e.value_description or "")
                            if i_e is not None and abs(i_e - i_t) <= max(1e-6, 0.005 * i_t):
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break

        # 16. INDUCTOR SIZE (exact normalized + 3D/2D numeric & footprint matching)
        elif "sizeinductor" in attr_norm:
            si = str(specs.get("size_inductor") or "").strip()
            extracted_val_str = si
            if si:
                def _norm_dim_str(s: str) -> str:
                    s2 = (s or "").strip().rstrip(",").strip().lower()
                    s2 = re.sub(r"\s+", "", s2).replace("×", "x").replace("*", "x")
                    s2 = re.sub(r"mm$", "", s2)
                    return s2

                def _parse_dim_nums(s: str) -> tuple[bool, list[float]]:
                    s2 = _norm_dim_str(s)
                    is_round = s2.startswith("r")
                    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", s2)]
                    return is_round, nums

                si_norm = _norm_dim_str(si)
                si_round, si_nums = _parse_dim_nums(si)

                # Pass 1: exact normalized string match (ignoring spaces, 'mm', trailing comma)
                for e in entries:
                    e_norm = _norm_dim_str(e.value_description or "")
                    if e_norm and e_norm == si_norm:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

                # Pass 2: exact numeric match (same dimensionality, commutative L/W)
                if not matched_entry and len(si_nums) >= 2:
                    for e in entries:
                        e_round, e_nums = _parse_dim_nums(e.value_description or "")
                        if e_round != si_round or len(e_nums) != len(si_nums):
                            continue
                        if len(si_nums) == 3:
                            lw_ok = (
                                (abs(si_nums[0] - e_nums[0]) < 0.05 and abs(si_nums[1] - e_nums[1]) < 0.05)
                                or (abs(si_nums[0] - e_nums[1]) < 0.05 and abs(si_nums[1] - e_nums[0]) < 0.05)
                            )
                            if lw_ok and abs(si_nums[2] - e_nums[2]) < 0.05:
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break
                        elif len(si_nums) == 2:
                            lw_ok = (
                                (abs(si_nums[0] - e_nums[0]) < 0.05 and abs(si_nums[1] - e_nums[1]) < 0.05)
                                or (abs(si_nums[0] - e_nums[1]) < 0.05 and abs(si_nums[1] - e_nums[0]) < 0.05)
                            )
                            if lw_ok:
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break

                # Pass 3: 2D footprint (e.g. '4.1x4.1mm') -> exact LxW match on 3D rulebook entry ('4.1x4.1x3.1mm,')
                #         or 3D (e.g. '12.5x12.5x6.0mm') -> exact/close LxW match on 2D rulebook entry ('12x12mm,')
                if not matched_entry and len(si_nums) >= 2:
                    exact_lw_cands: list[RuleEntry] = []
                    close_cands: list[tuple[float, RuleEntry]] = []
                    si_lw = sorted(si_nums[:2])
                    for e in entries:
                        e_round, e_nums = _parse_dim_nums(e.value_description or "")
                        if e_round != si_round or len(e_nums) < 2:
                            continue
                        e_lw = sorted(e_nums[:2])
                        d0 = abs(si_lw[0] - e_lw[0])
                        d1 = abs(si_lw[1] - e_lw[1])
                        if d0 < 0.05 and d1 < 0.05:
                            # If both are 3D, check height compatibility too
                            if len(si_nums) == 3 and len(e_nums) == 3:
                                if abs(si_nums[2] - e_nums[2]) <= 0.3:
                                    exact_lw_cands.append(e)
                            else:
                                exact_lw_cands.append(e)
                        elif (
                            d0 <= max(0.55, 0.06 * max(si_lw[0], e_lw[0]))
                            and d1 <= max(0.55, 0.06 * max(si_lw[1], e_lw[1]))
                        ):
                            # For 3D vs 3D, require height close too so 12.5x12.5x6.0 matches 12x12mm (NOT 12x12x8mm!)
                            if len(si_nums) == 3 and len(e_nums) == 3 and abs(si_nums[2] - e_nums[2]) > 0.6:
                                continue
                            err = d0 + d1 + (0.0 if len(e_nums) == 2 else 0.1)
                            close_cands.append((err, e))
                    if len(exact_lw_cands) == 1:
                        matched_entry = exact_lw_cands[0]
                        status = "TAM EŞLEŞTİ"
                    elif exact_lw_cands:
                        # Prefer 2D entry when 3D height doesn't match any 3D entry
                        twod = [c for c in exact_lw_cands if len(_parse_dim_nums(c.value_description or "")[1]) == 2]
                        matched_entry = twod[0] if twod else exact_lw_cands[0]
                        status = "YAKIN EŞLEŞTİ"
                    elif close_cands:
                        close_cands.sort(key=lambda x: x[0])
                        matched_entry = close_cands[0][1]
                        status = "YAKIN EŞLEŞTİ"

        # 16b. CAPACITOR LOAD LIFE & SIZE
        elif "loadlife" in attr_norm:
            ll = str(specs.get("load_life") or "").strip()
            extracted_val_str = ll
            if ll:
                ll_cf = ll.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == ll_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    m_lh = re.search(r"(\d+)\s*h", ll_cf)
                    if m_lh:
                        target_h = int(m_lh.group(1))
                        best_h_cands: list[tuple[float, int, RuleEntry]] = []
                        for e in entries:
                            m_eh = re.search(r"(\d+)\s*h", (e.value_description or "").casefold())
                            if m_eh:
                                eh = int(m_eh.group(1))
                                rel_err = abs(eh - target_h) / max(1, target_h)
                                if rel_err <= 0.25:
                                    # Prefer equal/lower safe rating on tie
                                    best_h_cands.append((rel_err, 0 if eh <= target_h else 1, e))
                        if best_h_cands:
                            best_h_cands.sort(key=lambda x: (x[0], x[1]))
                            matched_entry = best_h_cands[0][2]
                            status = "YAKIN EŞLEŞTİ"
        elif "sizecapacitor" in attr_norm:
            sc = str(specs.get("size_cap") or "").strip()
            extracted_val_str = sc
            if sc:
                sc_norm = re.sub(r"\s+", "", sc.rstrip(",").strip().lower()).replace("×", "x").replace("*", "x")
                sc_bare = re.sub(r"^[rdl]", "", sc_norm)
                for e in entries:
                    e_norm = re.sub(r"\s+", "", (e.value_description or "").rstrip(",").strip().lower()).replace("×", "x").replace("*", "x")
                    e_bare = re.sub(r"^[rdl]", "", e_norm)
                    if e_norm and (e_norm == sc_norm or e_bare == sc_bare):
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

        # 17. LED COLOR
        elif "ledcolor" in attr_norm:
            lc = str(specs.get("led_color") or "").strip()
            extracted_val_str = lc
            if lc:
                lc_cf = lc.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == lc_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    for e in entries:
                        if re.search(rf"(?<![a-z0-9]){re.escape(lc_cf)}(?![a-z0-9-])", (e.value_description or "").casefold()):
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
                if not matched_entry:
                    for e in entries:
                        if lc_cf in (e.value_description or "").casefold():
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break

        # 18. FUSE ATTRIBUTES
        elif "typefuse" in attr_norm:
            tf = str(specs.get("type_fuse") or "").strip()
            extracted_val_str = tf
            if tf:
                tf_cf = tf.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == tf_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    for e in entries:
                        if tf_cf in (e.value_description or "").casefold():
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
        elif "fusecurrent" in attr_norm:
            fc = str(specs.get("fuse_current") or "").strip()
            extracted_val_str = fc
            if fc:
                fc_cf = fc.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == fc_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    i_t = _parse_current_amps(fc)
                    if i_t is not None:
                        for e in entries:
                            i_e = _parse_current_amps(e.value_description or "")
                            if i_e is not None and abs(i_e - i_t) <= max(1e-6, 0.005 * i_t):
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break

        # 19. VARISTOR ATTRIBUTES
        elif "voltageac" in attr_norm:
            vac = str(specs.get("voltage_ac") or "").strip()
            extracted_val_str = vac
            if vac:
                vac_cf = vac.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == vac_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    v_t = _parse_voltage_volts(vac)
                    if v_t is not None:
                        for e in entries:
                            v_e = _parse_voltage_volts(e.value_description or "")
                            if v_e is not None and abs(v_e - v_t) <= 1e-4:
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break
        elif "varistorsize" in attr_norm:
            vs = str(specs.get("varistor_size") or "").strip()
            extracted_val_str = vs
            if vs:
                vs_cf = vs.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == vs_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

        # 20. THERMISTOR TYPE
        elif "typethermistor" in attr_norm:
            tt = str(specs.get("type_thermistor") or "").strip()
            extracted_val_str = tt
            if tt:
                tt_cf = tt.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == tt_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

        # 21. POT TURNS
        elif "potturn" in attr_norm:
            pt = str(specs.get("pot_turns") or "").strip()
            extracted_val_str = pt
            if pt:
                for e in entries:
                    if pt.casefold() in (e.value_description or "").casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

        # 22. RELAY ATTRIBUTES
        elif "relaycoilvoltage" in attr_norm:
            rcv = str(specs.get("relay_coil_voltage") or specs.get("voltage") or "").strip()
            extracted_val_str = rcv
            if rcv:
                rcv_cf = rcv.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == rcv_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    v_t = _parse_voltage_volts(rcv)
                    if v_t is not None:
                        for e in entries:
                            v_e = _parse_voltage_volts(e.value_description or "")
                            if v_e is not None and abs(v_e - v_t) <= 1e-4:
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break
        elif "relaycontactvoltage" in attr_norm:
            rcvolt = str(specs.get("relay_contact_voltage") or specs.get("voltage_ac") or "").strip()
            extracted_val_str = rcvolt
            if rcvolt:
                v_t = _parse_voltage_volts(rcvolt)
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == rcvolt.casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                    if v_t is not None:
                        v_e = _parse_voltage_volts(e.value_description or "")
                        if v_e is not None and abs(v_e - v_t) <= 1e-4:
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
        elif "relaycontactcurrent" in attr_norm:
            rci = str(specs.get("relay_contact_current") or specs.get("current") or "").strip()
            extracted_val_str = rci
            if rci:
                rci_cf = rci.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == rci_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    i_t = _parse_current_amps(rci)
                    if i_t is not None:
                        for e in entries:
                            i_e = _parse_current_amps(e.value_description or "")
                            if i_e is not None and abs(i_e - i_t) <= max(1e-6, 0.005 * i_t):
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break
        elif "relaycontacttype" in attr_norm:
            rct = str(specs.get("relay_contact_type") or "").strip()
            extracted_val_str = rct
            if rct:
                rct_cf = rct.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == rct_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

        # 23. SWITCH / FERRITE / BUZZER / TRANSFORMER
        elif "typeswitch" in attr_norm:
            ts = specs.get("type_switch", "")
            extracted_val_str = ts
            if ts:
                for e in entries:
                    if ts.casefold() in e.value_description.casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif "ferritetypes" in attr_norm:
            ft = specs.get("ferrite_type", "")
            extracted_val_str = ft
            if ft:
                for e in entries:
                    if ft.casefold() in e.value_description.casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif "buzzerratedvoltage" in attr_norm:
            bv = specs.get("buzzer_voltage", "")
            extracted_val_str = bv
            if bv:
                for e in entries:
                    if bv.casefold() in e.value_description.casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif "buzzerfrequency" in attr_norm:
            bf = specs.get("buzzer_frequency", "")
            extracted_val_str = bf
            if bf:
                # Pass 1: exact match
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == bf.strip().casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                # Pass 2: precise numeric match (< 0.01 tolerance)
                if not matched_entry:
                    bf_num_m = re.search(r"(\d+(?:\.\d+)?)", bf)
                    bf_num = float(bf_num_m.group(1)) if bf_num_m else None
                    for e in entries:
                        em = re.search(r"(\d+(?:\.\d+)?)", e.value_description)
                        if em and bf_num is not None and abs(float(em.group(1)) - bf_num) < 0.01:
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
        elif "soundlevelbuzzer" in attr_norm:
            sl = specs.get("sound_level", "")
            extracted_val_str = sl
            if sl:
                sl_num_m = re.search(r"(\d+)", sl)
                sl_num = int(sl_num_m.group(1)) if sl_num_m else None
                for e in entries:
                    em = re.search(r"(\d+)", e.value_description)
                    if em and sl_num is not None and int(em.group(1)) == sl_num:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                    elif sl.casefold() in e.value_description.casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif "buzzersize" in attr_norm:
            bsz = specs.get("buzzer_size", "")
            extracted_val_str = bsz
            if bsz:
                bsz_num_m = re.search(r"(\d+(?:\.\d+)?)", bsz)
                bsz_num = float(bsz_num_m.group(1)) if bsz_num_m else None
                for e in entries:
                    em = re.search(r"(\d+(?:\.\d+)?)", e.value_description)
                    if em and bsz_num is not None and abs(float(em.group(1)) - bsz_num) < 0.05:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    for e in entries:
                        if re.search(rf"(?:^|[^\d.]){re.escape(bsz.casefold())}(?:$|[^\d.])", e.value_description.casefold()):
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
        elif "typebatteryholder" in attr_norm:
            tbh = specs.get("type_battery_holder", "")
            extracted_val_str = tbh
            if tbh:
                for e in entries:
                    if tbh.casefold() in e.value_description.casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif "typetransformer" in attr_norm:
            ttrf = specs.get("type_transformer", "")
            extracted_val_str = "" if ttrf == "__NONE__" else ttrf
            if ttrf == "__NONE__":
                for e in entries:
                    if str(e.value or "").strip() == "0":
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
            elif ttrf:
                ttrf_cf = ttrf.strip().rstrip(",").casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").casefold() == ttrf_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                if not matched_entry:
                    for e in entries:
                        if ttrf_cf in (e.value_description or "").casefold():
                            matched_entry = e
                            status = "TAM EŞLEŞTİ"
                            break
        elif "typeantenna" in attr_norm:
            ta = specs.get("type_antenna", "")
            extracted_val_str = ta
            if ta:
                for e in entries:
                    if ta.casefold() in e.value_description.casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

        # 24. ADAPTER ATTRIBUTES
        elif "typeadaptor" in attr_norm:
            ta = specs.get("type_adaptor", "AC/DC Duvar Tipi Adaptör")
            extracted_val_str = ta
            for e in entries:
                if ta.casefold() in e.value_description.casefold():
                    matched_entry = e
                    status = "TAM EŞLEŞTİ"
                    break
        elif "voltageadapterinput" in attr_norm:
            vai = specs.get("voltage_adapter_input") or specs.get("voltage_input") or "176 - 264VAC"
            extracted_val_str = vai
            for e in entries:
                if vai.casefold() in e.value_description.casefold() or str(e.value).strip() == "0":
                    matched_entry = e
                    status = "TAM EŞLEŞTİ"
                    break
        elif "voltageadapteroutput" in attr_norm:
            vo = specs.get("voltage_adapter_output") or specs.get("voltage_output") or specs.get("voltage")
            extracted_val_str = str(vo) if vo else ""
            if vo:
                for e in entries:
                    if str(vo).strip().casefold() in e.value_description.casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif "currentadapteroutput" in attr_norm:
            io = specs.get("current_adapter_output") or specs.get("current_output") or specs.get("current")
            extracted_val_str = str(io) if io else ""
            if io:
                for e in entries:
                    if str(io).strip().casefold() in e.value_description.casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break


        # 24b. ICC TYPE INTERFACE (Attr 86: Blue+Wifi Trans. Module, RF Transciever, RS485 Transceiver, PMIC, etc.)
        elif "typeinterface" in attr_norm:
            ti = str(specs.get("type_interface") or "").strip()
            extracted_val_str = ti
            if ti:
                ti_norm = _tr_fold(ti.rstrip(",").strip()).replace("transceiver", "transciever")
                # Pass 1: exact match (typo-tolerant for transceiver/transciever)
                for e in entries:
                    d_norm = _tr_fold((e.value_description or "").strip().rstrip(",").strip()).replace("transceiver", "transciever")
                    if d_norm and d_norm == ti_norm:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
                # Pass 2: rulebook/semantic normalization fallback if LLM returned a near-synonym (e.g. "WiFi + Bluetooth Module")
                if not matched_entry:
                    from .providers import extract_icc_type_interface

                    canon_ti = extract_icc_type_interface(ti, rulebook=rulebook)
                    if canon_ti:
                        c_norm = _tr_fold(canon_ti.rstrip(",").strip()).replace("transceiver", "transciever")
                        for e in entries:
                            d_norm = _tr_fold((e.value_description or "").strip().rstrip(",").strip()).replace("transceiver", "transciever")
                            if d_norm and d_norm == c_norm:
                                matched_entry = e
                                status = "TAM EŞLEŞTİ"
                                break

        # 24c. ICM / ICD / ICB / FLT / ENC / SPK / LED-CCT SCHEMA MATCHERS
        elif attr_norm == "sizememory":
            sm = str(specs.get("size_memory") or "").strip()
            extracted_val_str = sm
            if sm:
                sm_cf = sm.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == sm_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif "typesesmotorled" in attr_norm:
            td = str(specs.get("type_driver") or "").strip()
            extracted_val_str = td
            if td:
                td_f = _tr_fold(td.rstrip(",").strip())
                for e in entries:
                    if _tr_fold((e.value_description or "").strip().rstrip(",").strip()) == td_f:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif "typebataryayonetim" in attr_norm:
            tb = str(specs.get("type_battery_ic") or "").strip()
            extracted_val_str = tb
            if tb:
                tb_f = _tr_fold(tb.rstrip(",").strip())
                for e in entries:
                    if _tr_fold((e.value_description or "").strip().rstrip(",").strip()) == tb_f:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif attr_norm == "filtertype":
            ft = str(specs.get("filter_type") or "").strip()
            extracted_val_str = ft
            if ft:
                ft_cf = ft.rstrip(",").strip().casefold()
                for e in entries:
                    if ft_cf in (e.value_description or "").strip().rstrip(",").strip().casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif "encoderresolution" in attr_norm:
            er = str(specs.get("encoder_resolution") or "").strip()
            extracted_val_str = er
            if er:
                er_cf = er.rstrip(",").strip().casefold()
                for e in entries:
                    if er_cf in (e.value_description or "").strip().rstrip(",").strip().casefold():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif attr_norm == "impedancespeaker":
            is_val = str(specs.get("impedance_speaker") or "").strip()
            extracted_val_str = is_val
            if is_val:
                is_cf = is_val.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == is_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif attr_norm == "soundlevelspeaker":
            sl = str(specs.get("sound_level_speaker") or "").strip()
            extracted_val_str = sl
            if sl:
                sl_cf = sl.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == sl_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif attr_norm == "sizespeaker":
            szs = str(specs.get("size_speaker") or "").strip()
            extracted_val_str = szs
            if szs:
                szs_cf = szs.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == szs_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
        elif attr_norm == "seriallednumber":
            cct = str(specs.get("color_temp") or "").strip()
            extracted_val_str = cct
            if cct:
                cct_cf = cct.rstrip(",").strip().casefold()
                for e in entries:
                    if (e.value_description or "").strip().rstrip(",").strip().casefold() == cct_cf:
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break
            else:
                for e in entries:
                    if not (e.value_description or "").strip() and (e.value or "").strip():
                        matched_entry = e
                        status = "TAM EŞLEŞTİ"
                        break

        # 25. UNIVERSAL SEMANTIC MATCHER
        # Grounded semantic matching for any unhandled attribute sort (only accepts genuine matches; never pollutes extracted_val_str on miss)
        if not matched_entry and attr_norm not in ("mounting", "package", "value", "voltage", "tolerance", "q", "ferritetypes") and "typeinterface" not in attr_norm:
            candidates = _find_candidate_specs_for_attribute(attr_norm, attr_display_name, specs, entries)
            for spec_key, cand_val in candidates:
                val_cand_str = str(cand_val).strip()
                matched, match_status = _match_spec_to_entries(val_cand_str, entries)
                if matched:
                    matched_entry = matched
                    extracted_val_str = val_cand_str
                    status = match_status
                    break

        if matched_entry:
            raw_code_val = matched_entry.value or ""
            if not raw_code_val:
                recovered = recover_blank_rule_value(attr_norm, matched_entry.value_description or "")
                if recovered:
                    raw_code_val = recovered
            if attr_norm in ("package", "packagecapacitor", "packageinductor") and raw_code_val == "0":
                # In DEKA rules.xlsx, Package 'Non-Standard,' is stored as integer 0 in General-formatted cells,
                # whereas ERP codes with 2+ char package slots (e.g. ICC -> ICCS000MA19-ES) require 2-digit '00'.
                if "non-standard" in (matched_entry.value_description or "").casefold():
                    has_2plus_codes = any(len(str(x.value or "").strip()) >= 2 for x in entries)
                    if has_2plus_codes:
                        raw_code_val = "00"
            else:
                raw_code_val = apply_zero_pad(material_type, attr_norm, str(raw_code_val))
            code_val = (matched_entry.prefix or "") + raw_code_val
            mappings.append(PropertyMapping(
                attribute_name=attr_display_name,
                sort_no=sort_no,
                extracted_value=extracted_val_str,
                matched_erp_value=matched_entry.value_description,
                erp_code=raw_code_val,
                prefix=matched_entry.prefix or "",
                status=status,
            ))
            desc_val = matched_entry.value_description.strip()
            if desc_val:
                clean_token = desc_val.rstrip(",").strip()
                if is_default_rule and clean_token.casefold() in ("standart", "standard", "none", "general"):
                    pass
                elif clean_token.casefold() in ("standart", "standard", "none"):
                    pass
                else:
                    description_tokens.append(desc_val)
                    if material_type == "CON" and attr_norm == "typeconnector" and specs.get("style") and specs.get("type_connector") in CARD_OR_INTERFACE_CONNECTORS:
                        description_tokens.append(f"{specs['style']},")
                    elif material_type == "ADP" and attr_norm == "currentadapteroutput" and specs.get("cable"):
                        description_tokens.append(f"{specs['cable']},")
            if code_val:
                code_tokens.append(code_val)
        elif extracted_val_str:
            mappings.append(PropertyMapping(
                attribute_name=attr_display_name,
                sort_no=sort_no,
                extracted_value=extracted_val_str,
                matched_erp_value="—",
                erp_code="—",
                prefix="",
                status="SÖZLÜKTE YOK",
                code_offset=sum(map(len, code_tokens)),
            ))
        else:
            # Attribute is in the ERP dictionary schema for this material type, but not specified in datasheet.
            # Non-EIA power inductors identify dimensions via Size Inductor, not Package
            if material_type == "IND" and attr_norm == "package" and specs.get("size_inductor"):
                continue
            # Non-electrolytic capacitors (e.g. Tantalum, Film, Ceramic) do not require Electrolytic Load Life / Size
            if material_type == "CAP" and not is_electrolytic and any(k in attr_norm for k in ("loadlife", "sizecapacitor", "pitch")):
                continue
            # Only include if it is a CORE essential attribute for this material type (e.g. resistance, voltage, package)
            core_attrs = CORE_ATTRIBUTES_BY_TYPE.get(material_type, {"mounting", "package", "value", "q"})
            if attr_norm in core_attrs:
                mappings.append(PropertyMapping(
                    attribute_name=attr_display_name,
                    sort_no=sort_no,
                    extracted_value="Belirtilmemiş",
                    matched_erp_value="—",
                    erp_code="—",
                    prefix="",
                    status="BULUNAMADI",
                ))

    suggested_desc = " ".join(description_tokens).strip().rstrip(" ,").strip()
    if specs.get("is_catalog"):
        suggested_desc = f"{suggested_desc} [Katalog Dokümanı - Tam MPN Belirtiniz]".strip()

    first_token = code_tokens[0] if code_tokens else ""
    if first_token.startswith(material_type):
        suggested_code = "".join(code_tokens).strip()
    else:
        suggested_code = (material_type + "".join(code_tokens)).strip() if code_tokens else ""

    if not first_token.startswith(material_type):
        for mapping in mappings:
            if mapping.code_offset is not None:
                mapping.code_offset += len(material_type)
    return mappings, suggested_desc, suggested_code


def build_rich_description(material_type: str, specs: dict[str, Any], text: str = "") -> str:
    """Build a rich, industry-standard engineering description for any electronic component."""
    mfr = specs.get("manufacturer", "")
    text_lower = text.casefold()

    if material_type == "ANT":
        # e.g.: RF Flex Antenna, WLAN, 185mm UFL Cable (I-PEX), Ezurio
        type_ant = specs.get("type_antenna", "RF")
        if "flex" in text_lower or specs.get("structure") == "Flex" or "flexible" in text_lower:
            struct = "Flex Antenna"
        elif specs.get("mounting") == "TH" or "pcb" in text_lower or "board" in text_lower:
            struct = "Board Antenna"
        else:
            struct = "Antenna"
        proto = specs.get("protocol") or ("WLAN" if "wlan" in text_lower or "802.11" in text_lower else ("WiFi" if "wifi" in text_lower else ""))
        cable_parts = []
        if specs.get("cable_length"):
            cable_parts.append(specs["cable_length"])
        conn = specs.get("mating_connector", "")
        if "ufl" in conn.lower() and "i-pex" in conn.lower():
            cable_parts.append("UFL Cable (I-PEX)")
        elif conn:
            cable_parts.append(f"{conn} Cable")
        elif specs.get("cable"):
            cable_parts.append(specs["cable"])
        cable_str = " ".join(cable_parts)

        tokens = [f"{type_ant} {struct}".strip()]
        if proto:
            tokens.append(proto)
        if cable_str:
            tokens.append(cable_str)
        if mfr:
            tokens.append(mfr)
        return ", ".join(tokens)

    elif material_type == "RES":
        # e.g.: Thick Film Chip Resistor, 255K 1% 1/10W, 0603 SMD, Automotive AEC-Q200, Yageo
        comp = specs.get("composition", "Thick Film")
        title = f"{comp} Chip Resistor" if specs.get("mounting") == "SMD" else f"{comp} Resistor"
        val_parts = []
        if specs.get("resistance_str"):
            val_parts.append(specs["resistance_str"])
        if specs.get("tolerance"):
            val_parts.append(specs["tolerance"])
        if specs.get("wattage"):
            val_parts.append(specs["wattage"])
        val_str = " ".join(val_parts)
        pkg_str = f"{specs.get('package', '')} {specs.get('mounting', 'SMD')}".strip()
        tokens = [title]
        if val_str:
            tokens.append(val_str)
        if pkg_str:
            tokens.append(pkg_str)
        if specs.get("special_def") and specs["special_def"] != "General":
            tokens.append(specs["special_def"])
        if mfr:
            tokens.append(mfr)
        return ", ".join(tokens)

    elif material_type == "CAP":
        # e.g.: SMD 0402 Package, 1uF, 16V, %10, -55°C~+85°C, X5R, Automotive, Murata
        tokens = []
        mount = specs.get("mounting", "SMD")
        pkg = specs.get("package", "")
        if pkg:
            tokens.append(f"{mount} {pkg} Package".strip())
        else:
            tokens.append(mount)
        if specs.get("capacitance_str"):
            tokens.append(specs["capacitance_str"])
        if specs.get("voltage"):
            tokens.append(specs["voltage"])
        if specs.get("tolerance"):
            tokens.append(specs["tolerance"])
        if specs.get("temperature"):
            tokens.append(specs["temperature"])
        if specs.get("load_life"):
            tokens.append(specs["load_life"])
        if specs.get("size_cap"):
            tokens.append(specs["size_cap"])
        if specs.get("pitch"):
            tokens.append(f"Pitch {specs['pitch']}")
        if specs.get("esr"):
            tokens.append(f"ESR {specs['esr']}")
        if specs.get("ripple_current"):
            tokens.append(specs["ripple_current"])
        if specs.get("special_def"):
            tokens.append(specs["special_def"])
        if specs.get("special_def_2") and specs["special_def_2"] != specs.get("special_def"):
            tokens.append(specs["special_def_2"])
        if mfr:
            tokens.append(mfr)
        return ", ".join(tokens)

    elif material_type == "DIO":
        # e.g.: SMD SOD123, Schottky, 20V, 500mA,, SS0520,  Panjit
        m_type = specs.get("mounting", "SMD")
        pkg = specs.get("package", "")
        pkg_str = f"{m_type} {pkg}".strip() if pkg else m_type
        t_dio = specs.get("type_diode", "Schottky")
        volt = specs.get("voltage", "")
        curr = specs.get("current", "")
        watt_d = specs.get("wattage", "")
        sp_def = specs.get("special_def") or ""
        if sp_def in ("General", "Standard", "None", "Standart"):
            sp_def = ""
        val = specs.get("value_diode") or specs.get("value_pn") or ""

        tokens = [pkg_str, t_dio]
        if volt:
            tokens.append(volt)
        if curr:
            tokens.append(curr)
        elif watt_d:
            tokens.append(watt_d)
        if sp_def:
            tokens.append(sp_def)
            if val:
                tokens.append(val)
            desc_core = ", ".join(tokens)
        else:
            if val:
                desc_core = ", ".join(tokens) + f",, {val}"
            else:
                desc_core = ", ".join(tokens)

        if mfr:
            return f"{desc_core},  {mfr}"
        return desc_core

    elif material_type == "BUZ":
        # e.g.: Piezo Buzzer, SMD, 3V, 4kHz, 75dB, 3mm, Murata
        struct = "Buzzer"
        if "piezo" in text_lower or (specs.get("special_def") and "piezo" in str(specs.get("special_def")).lower()) or (specs.get("type_buzzer") and "piezo" in str(specs.get("type_buzzer")).lower()) or "pklcs" in str(specs.get("part_number", "")).lower():
            struct = "Piezo Buzzer"
        elif "magnetic" in text_lower or "electromagnetic" in text_lower or (specs.get("type_buzzer") and "magnetic" in str(specs.get("type_buzzer")).lower()):
            struct = "Magnetic Buzzer"
        tokens = [struct]
        if specs.get("mounting"):
            tokens.append(specs["mounting"])
        if specs.get("buzzer_voltage"):
            tokens.append(specs["buzzer_voltage"])
        if specs.get("buzzer_frequency"):
            tokens.append(specs["buzzer_frequency"])
        if specs.get("sound_level"):
            tokens.append(specs["sound_level"])
        size = specs.get("buzzer_dimensions") or specs.get("buzzer_size")
        if size:
            tokens.append(size)
        if mfr:
            tokens.append(mfr)
        return ", ".join(tokens)

    elif material_type == "CON":
        # e.g.: TH Wire to Board Konnektör, Erkek, 1.27mm, 4 pin, 180°(Dik), Molex
        title = specs.get("type_connector", "Konnektör")
        mounting = specs.get("mounting", "")
        lead = f"{mounting} {title}" if mounting and not title.startswith(mounting) else title
        tokens = [lead]
        if specs.get("style"):
            tokens.append(specs["style"])
        if title not in CARD_OR_INTERFACE_CONNECTORS:
            if specs.get("pin_type"):
                tokens.append(specs["pin_type"])
            if specs.get("pitch"):
                tokens.append(specs["pitch"])
        if specs.get("pin_number"):
            tokens.append(specs["pin_number"])
        if specs.get("angle"):
            tokens.append(specs["angle"])
        if mfr:
            tokens.append(mfr)
        return ", ".join(tokens)

    elif material_type == "IND":
        # e.g.: SMD Power Inductor, 10uH, ±20%, 3.05A, 100.8mΩ, 4.1x4.1x3.1mm, Automotive, Wurth
        mount = str(specs.get("mounting") or "").strip()
        pkg_raw = str(specs.get("package") or "").strip()
        is_th_radial = mount == "TH" and (
            pkg_raw == "Radial" or str(specs.get("size_inductor") or "").startswith("R")
        )
        lead = "TH Radial" if is_th_radial else (f"{mount} Power Inductor".strip() if mount else "Power Inductor")
        tokens = [lead]
        if specs.get("pitch") and is_th_radial:
            tokens.append(str(specs["pitch"]).strip())
        if specs.get("inductance_str"):
            tokens.append(str(specs["inductance_str"]).strip())
        if specs.get("tolerance"):
            tol_s = str(specs["tolerance"]).strip()
            tokens.append(tol_s)
        if specs.get("current"):
            tokens.append(str(specs["current"]).strip())
        if specs.get("isat") and str(specs["isat"]).strip() != str(specs.get("current") or "").strip():
            tokens.append(f"Isat {str(specs['isat']).strip()}")
        if specs.get("dcr"):
            tokens.append(str(specs["dcr"]).strip())
        if specs.get("size_inductor"):
            sz_s = str(specs["size_inductor"]).strip()
            tokens.append(sz_s)
            sz_nums = re.findall(r"\d+(?:\.\d+)?", sz_s)
            if len(sz_nums) >= 3:
                try:
                    h_val = float(sz_nums[2])
                    h_tag = f"H{int(h_val) if h_val.is_integer() else h_val:g}mm"
                    tokens.append(h_tag)
                except ValueError:
                    pass
        if specs.get("pitch") and not is_th_radial:
            tokens.append(str(specs["pitch"]).strip())
        is_molded_dim_pkg = (
            bool(specs.get("size_inductor"))
            and re.fullmatch(r"\d{4}", pkg_raw)
            and pkg_raw not in ("0201", "0402", "0603", "0805", "1206", "1210", "1812", "2010", "2512")
        )
        if pkg_raw and not is_molded_dim_pkg and not (is_th_radial and pkg_raw == "Radial") and pkg_raw not in tokens:
            tokens.append(pkg_raw)
        sp_def = str(specs.get("special_def") or "").strip()
        if sp_def and sp_def not in ("General", "Standard", "Standart", "None"):
            tokens.append(sp_def)
        if mfr:
            tokens.append(mfr)
        return ", ".join(tokens)

    elif material_type == "LED":
        mount = str(specs.get("mounting") or "SMD").strip()
        pkg = str(specs.get("package") or "").strip()
        tokens = [f"{mount} LED".strip()]
        if specs.get("led_color"):
            tokens.append(str(specs["led_color"]).strip())
        if specs.get("wavelength"):
            tokens.append(str(specs["wavelength"]).strip())
        if pkg:
            tokens.append(pkg)
        if specs.get("forward_voltage") or specs.get("voltage"):
            tokens.append(str(specs.get("forward_voltage") or specs.get("voltage")).strip())
        if specs.get("current"):
            tokens.append(str(specs["current"]).strip())
        if specs.get("wattage"):
            tokens.append(str(specs["wattage"]).strip())
        if mfr:
            tokens.append(mfr)
        return ", ".join(tokens)

    elif material_type == "CRY":
        mount_pkg_parts = []
        if specs.get("mounting"):
            mount_pkg_parts.append(specs["mounting"])
        if specs.get("package"):
            if specs["package"] != specs.get("mounting"):
                mount_pkg_parts.append(specs["package"])
        mount_pkg_str = " ".join(mount_pkg_parts).strip()

        tokens = []
        if mount_pkg_str:
            tokens.append(mount_pkg_str)
        if specs.get("frequency_str"):
            tokens.append(specs["frequency_str"])
        if specs.get("load_capacitance"):
            tokens.append(specs["load_capacitance"])
        if specs.get("esr"):
            tokens.append(specs["esr"])
        if mfr:
            tokens.append(mfr)
        if not tokens:
            tokens.append("Quartz Crystal")
        return ", ".join(tokens)

    elif material_type == "VAR":
        # e.g.: SIOV Leaded Metal Oxide Varistor, 275VAC, 7mm Disc, Epcos
        tokens = ["Metal Oxide Varistor"]
        if specs.get("voltage_ac"):
            tokens.append(specs["voltage_ac"])
        if specs.get("varistor_size"):
            tokens.append(specs["varistor_size"])
        if specs.get("mounting"):
            tokens.append(specs["mounting"])
        if mfr:
            tokens.append(mfr)
        return ", ".join(tokens)

    elif material_type == "BAH":
        # e.g.: SMD CR2032 Pil Yuvası, Connfly
        t_bah = specs.get("type_battery_holder", "Pil Yuvası")
        m_str = specs.get("mounting", "")
        prefix = f"{m_str} {t_bah}".strip() if m_str else t_bah
        tokens = [prefix]
        if specs.get("special_def"):
            tokens.append(specs["special_def"])
        if mfr:
            tokens.append(mfr)
        return ", ".join(tokens)

    elif material_type == "DSP":
        # e.g.: TH 7 Segment Display, Beyaz, 4 Digit, COM-,  Foryard
        mounting = str(specs.get("mounting", "")).strip()
        type_display = str(specs.get("type_display", "7 Segment Display")).strip()
        color = str(specs.get("color", "")).strip()
        special_def = specs.get("special_def_display") or specs.get("special_def", "")
        if not special_def and specs.get("digits") and specs.get("polarity"):
            special_def = f"{specs['digits']}, {specs['polarity']}"
        special_def = str(special_def).strip().rstrip(",")

        first_part = f"{mounting} {type_display}".strip() if mounting else type_display
        parts = [first_part] if first_part else []
        if color:
            parts.append(color)
        if special_def:
            parts.append(special_def)

        base_desc = ", ".join(parts)
        if mfr:
            return f"{base_desc},  {mfr}" if base_desc else mfr
        return base_desc

    elif material_type == "ADP":
        # Format: AC/DC Duvar Tipi Adaptör, 176 - 264VAC, 12VDC, 2A, 1.5mm Cable, SIMSUKIAN
        t_adp = specs.get("type_adaptor", "AC/DC Duvar Tipi Adaptör")
        tokens = [t_adp]
        vi = specs.get("voltage_adapter_input") or specs.get("voltage_input") or "176 - 264VAC"
        if vi:
            tokens.append(str(vi).rstrip(","))
        vo = specs.get("voltage_output") or specs.get("voltage_adapter_output") or specs.get("voltage")
        if vo:
            tokens.append(str(vo).rstrip(","))
        io = specs.get("current_output") or specs.get("current_adapter_output") or specs.get("current")
        if io:
            tokens.append(str(io).rstrip(","))
        cable = specs.get("cable") or specs.get("cable_spec")
        if cable:
            tokens.append(str(cable).rstrip(","))
        if mfr:
            tokens.append(mfr)
        return ", ".join(tokens)

    elif material_type in (
        "ICC", "ICS", "ICR", "MCU", "ICM", "ICL", "ICD", "ICB",
        "AMP", "FET", "TRA", "TRI", "SCR", "OPT", "REL", "FUS",
        "TER", "FER", "SWT",
    ):
        mat_name = MATERIAL_TYPE_NAMES.get(material_type, material_type)
        tokens = [mat_name]
        val = (
            specs.get("value_pn")
            or specs.get("value_fet")
            or specs.get("value_tra")
            or specs.get("value_diode")
            or specs.get("part_number")
        )
        if val:
            tokens.append(str(val))
        pkg = specs.get("package")
        mnt = specs.get("mounting")
        if pkg and mnt:
            tokens.append(f"{pkg} {mnt}")
        elif pkg or mnt:
            tokens.append(str(pkg or mnt))
        for key in (
            "fet_channel",
            "tra_type",
            "type_regulator",
            "regulator_voltage",
            "regulator_current",
            "type_thermistor",
            "type_fuse",
            "type_switch",
            "switch_characteristic",
            "type_interface",
            "impedance",
            "inductance_str",
            "resistance_str",
            "core_bits",
            "frequency_str",
            "voltage",
            "voltage_ac",
            "supply_voltage",
            "isolation_voltage",
            "current",
            "fuse_current",
            "wattage",
            "rds_on",
            "dcr",
            "tolerance",
            "relay_coil_voltage",
            "relay_contact_voltage",
            "relay_contact_current",
            "special_def",
        ):
            v_item = specs.get(key)
            v_s = str(v_item).strip() if v_item is not None else ""
            if key == "special_def" and v_s in ("General", "Standard", "Standart", "None"):
                continue
            if v_s and v_s not in tokens:
                tokens.append(v_s)
        if mfr and mfr not in tokens:
            tokens.append(mfr)
        return ", ".join(tokens)

    # General fallback
    mat_name = MATERIAL_TYPE_NAMES.get(material_type, material_type)
    tokens = [mat_name]
    for key in ("value_pn", "voltage", "current", "package", "mounting"):
        if specs.get(key):
            tokens.append(str(specs[key]))
    if mfr:
        tokens.append(mfr)
    return ", ".join(tokens)


CRITICAL_SPECS_BY_MATERIAL_TYPE: dict[str, tuple[str, ...]] = {
    "CON": ("pitch", "pin_number"),
    "RES": ("resistance_str",),
    "CAP": ("capacitance_str", "capacitance_pf"),
    "IND": ("inductance_str", "package", "size_inductor"),
    "FER": ("package", "impedance"),
    "DIO": ("voltage", "current"),
    "FET": ("package", "fet_channel", "voltage", "current"),
    "TRA": ("tra_type", "package", "voltage", "current"),
    "CRY": ("frequency_str",),
    "DSP": ("type_display", "color", "digits"),
    "FUS": ("fuse_current", "type_fuse", "package"),
    "REL": ("relay_coil_voltage", "relay_contact_current", "package"),
    "SWT": ("switch_characteristic", "type_switch", "package"),
    "ADP": ("voltage_output", "current_output", "voltage_adapter_output", "current_adapter_output", "type_adaptor"),
    "ANT": ("type_antenna", "protocol", "mating_connector", "cable"),
    "BAH": ("type_battery_holder",),
    "BUZ": ("buzzer_voltage", "buzzer_frequency", "sound_level"),
    "VAR": ("voltage", "voltage_ac", "varistor_size"),
    "TER": ("resistance_str", "type_thermistor", "package"),
    "AMP": ("package",),
    "ICC": ("package", "type_interface"),
    "ICS": ("package",),
    "ICR": ("package", "regulator_voltage", "type_regulator"),
    "MCU": ("package",),
    "ICM": ("package",),
    "ICL": ("package",),
    "ICD": ("package",),
    "ICB": ("package",),
    "OPT": ("package",),
    "TRI": ("package",),
    "SCR": ("package",),
    "TRF": ("type_transformer",),
    "LDR": ("package", "pitch"),
    "FLT": ("package", "filter_type"),
    "LED": ("package", "led_color"),
    "POT": ("resistance_str", "pot_turns"),
    "MIC": ("voltage",),
    "SPK": ("impedance_speaker", "sound_level_speaker"),
    "ENC": ("encoder_resolution",),
}

_ECHO_OR_META_SPEC_KEYS = frozenset({
    "mounting",
    "value_pn",
    "value_diode",
    "value_fet",
    "value_tra",
    "part_number",
    "is_catalog",
    "serial_counter",
    "datasheet_url",
    "material_type",
})


def is_critical_spec_missing(
    mat_type: str,
    specs: dict[str, Any],
    is_text_empty: bool = False,
    *,
    strict: bool = False,
) -> bool:
    """Determine whether critical specs are missing.

    - ``strict=False`` (default): PDF/Vision fallback check — returns True if
      material type is unknown, text is empty, or none of the material's
      primary real technical specs exist (ignoring echo-only keys like
      ``value_pn`` or ``mounting``).
    - ``strict=True``: 4-tier MPN waterfall & auto-cache completeness gate —
      requires the core technical spec pair (e.g. ``pitch`` + ``pin_number``
      for connectors, ``resistance_str`` + ``package``/``wattage`` for
      resistors, ``package`` for ICs/semiconductors).
    """
    if is_text_empty or mat_type == "BİLİNMİYOR" or not mat_type:
        return True

    def _has(k: str) -> bool:
        v = specs.get(k)
        return v is not None and str(v).strip() not in ("", "—", "Belirtilmemiş")

    if strict:
        if mat_type == "RES":
            return not (_has("resistance_str") and (_has("package") or _has("wattage")))
        if mat_type == "CAP":
            return not ((_has("capacitance_str") or _has("capacitance_pf")) and (_has("package") or _has("voltage")))
        if mat_type == "CON":
            if specs.get("type_connector") in CARD_OR_INTERFACE_CONNECTORS:
                return not (_has("pin_number") or _has("mounting") or _has("style"))
            return not (_has("pitch") and _has("pin_number"))
        if mat_type == "DIO":
            return not (_has("package") and (_has("voltage") or _has("current") or _has("type_diode")))
        if mat_type == "FET":
            return not (_has("package") and (_has("fet_channel") or _has("voltage") or _has("current")))
        if mat_type == "TRA":
            return not (_has("package") and (_has("tra_type") or _has("voltage") or _has("current")))
        if mat_type == "ICR":
            return not (_has("package") and (_has("type_regulator") or _has("regulator_voltage") or _has("voltage") or _has("regulator_current")))
        if mat_type == "IND":
            return not (_has("inductance_str") and (_has("package") or _has("size_inductor")))
        if mat_type == "FER":
            return not (_has("package") and (_has("impedance") or _has("resistance_str") or _has("current") or _has("mounting")))
        if mat_type == "FUS":
            return not (_has("fuse_current") and (_has("package") or _has("type_fuse")))
        if mat_type == "REL":
            return not (_has("relay_coil_voltage") and (_has("relay_contact_current") or _has("package") or _has("mounting")))
        if mat_type == "CRY":
            return not (_has("frequency_str") and (_has("package") or _has("load_capacitance") or _has("mounting")))
        if mat_type == "VAR":
            return not ((_has("voltage_ac") or _has("voltage")) and (_has("varistor_size") or _has("package")))
        if mat_type == "TER":
            return not (_has("resistance_str") and (_has("package") or _has("type_thermistor")))
        if mat_type == "ADP":
            return not ((_has("voltage_output") or _has("voltage_adapter_output")) and (_has("current_output") or _has("current_adapter_output")))
        if mat_type == "DSP":
            return not (_has("type_display") and (_has("color") or _has("digits") or _has("special_def_display")))
        if mat_type == "BUZ":
            return not ((_has("buzzer_voltage") or _has("buzzer_frequency")) and (_has("mounting") or _has("sound_level") or _has("buzzer_size") or _has("buzzer_dimensions")))
        if mat_type == "SWT":
            return not ((_has("switch_characteristic") or _has("type_switch")) and (_has("package") or _has("mounting")))
        if mat_type in ("AMP", "ICC", "ICS", "MCU", "ICM", "ICL", "ICD", "ICB", "OPT", "TRI", "SCR"):
            return not _has("package")

    req = CRITICAL_SPECS_BY_MATERIAL_TYPE.get(mat_type)
    if req:
        return not any(_has(k) for k in req)

    # General fallback for any other material type
    non_meta = {k: v for k, v in specs.items() if k not in _ECHO_OR_META_SPEC_KEYS and _has(k)}
    return not _has("package") and not non_meta


def _pn_has_core_specs(mat_type: str, pn_specs: dict[str, Any]) -> bool:
    """Return True if deterministic MPN decoding alone resolved the core technical specs."""
    if not mat_type or mat_type == "BİLİNMİYOR" or not pn_specs:
        return False
    if mat_type == "RES":
        return bool(pn_specs.get("resistance_str") and pn_specs.get("package"))
    if mat_type == "CAP":
        return bool((pn_specs.get("capacitance_str") or pn_specs.get("capacitance_pf")) and pn_specs.get("package"))
    if mat_type == "CON":
        return bool(pn_specs.get("pitch") and pn_specs.get("pin_number"))
    if mat_type == "DSP":
        return bool(pn_specs.get("digits") and pn_specs.get("polarity"))
    if mat_type == "ADP":
        return bool(pn_specs.get("voltage_adapter_output") and pn_specs.get("current_adapter_output"))
    if mat_type == "BUZ":
        return bool(pn_specs.get("buzzer_frequency") and pn_specs.get("buzzer_voltage"))
    if mat_type == "DIO":
        return bool(pn_specs.get("package") and (pn_specs.get("voltage") or pn_specs.get("current") or pn_specs.get("type_diode")))
    if mat_type == "BAH":
        return bool(pn_specs.get("type_battery_holder"))
    if mat_type == "CRY":
        return bool(pn_specs.get("frequency_str"))
    if mat_type == "VAR":
        return bool((pn_specs.get("voltage_ac") or pn_specs.get("voltage")) and pn_specs.get("varistor_size"))
    if mat_type in ("FET", "TRA", "ICR", "ICS", "MCU", "AMP", "ICC", "ICL", "ICD", "ICM", "ICB", "OPT", "TRI", "SCR"):
        return bool(pn_specs.get("package"))
    if mat_type in ("IND", "FER"):
        return bool(pn_specs.get("inductance_str") or pn_specs.get("package"))
    if mat_type == "FUS":
        return bool(pn_specs.get("fuse_current"))
    if mat_type == "REL":
        return bool(pn_specs.get("relay_coil_voltage"))
    if mat_type == "TER":
        return bool(pn_specs.get("resistance_str"))
    return False


def _recover_cached_counter(material_type: str, template: str, stored_code: str) -> str | None:
    """Recover only a numeric slot from an otherwise identical legacy ERP code."""
    fmt = load_canonical_overrides().get("serial_counter_formats", {}).get(material_type, {})
    placeholder = get_serial_counter_value(material_type, None)
    if "XX" not in placeholder or template.count(placeholder) != 1:
        return None
    prefix, suffix = template.split(placeholder)
    match = re.fullmatch(re.escape(prefix) + r"([0-9]+)" + re.escape(suffix), stored_code)
    if not match:
        return None
    counter = match.group(1)
    if fmt.get("width") and len(counter) != fmt["width"]:
        return None
    return counter


def _clean_specs_for_cache(specs: dict[str, Any], datasheet_url: str = "") -> dict[str, Any]:
    """Strip transient/internal keys and persist datasheet_url before writing to ComponentStore."""
    cleaned = {
        k: str(v) if isinstance(v, Decimal) else v
        for k, v in specs.items()
        if k not in ("is_catalog", "serial_counter", "material_type")
        and v is not None
        and str(v).strip() != ""
    }
    url_val = str(datasheet_url or cleaned.get("datasheet_url") or "").strip()
    if url_val:
        cleaned["datasheet_url"] = url_val
    return cleaned


def _should_auto_cache(
    *,
    auto_save_cache: bool,
    active_store: Any | None,
    part_number: str,
    material_type: str,
    material_type_override: str | None,
    is_catalog: bool,
    specs: dict[str, Any],
    erp_code: str,
    confidence: float,
    rulebook: RuleBook | None,
    mappings: list[PropertyMapping],
    min_confidence: float = 0.85,
) -> bool:
    """Strict auto-cache gate preventing low-quality, partial, overridden, or catalog results from polluting SQLite."""
    if not auto_save_cache or active_store is None:
        return False
    clean_pn = (part_number or "").strip()
    if not clean_pn or is_catalog or is_catalog_document_name(clean_pn):
        return False
    if material_type_override and material_type_override.strip().upper() != "AUTO":
        return False
    if not material_type or material_type == "BİLİNMİYOR":
        return False
    if rulebook is not None and _normalize_label(material_type) not in rulebook.material_types:
        return False
    clean_erp = (erp_code or "").strip()
    if not mappings or any(p.status in ("BULUNAMADI", "SÖZLÜKTE YOK") for p in mappings):
        return False
    if not clean_erp or clean_erp == "—" or "0XX" in clean_erp:
        return False
    if float(confidence or 0.0) < min_confidence:
        return False
    if is_critical_spec_missing(material_type, specs, is_text_empty=False, strict=True):
        return False
    return True


def analyze_datasheet(
    stream_or_path: BinaryIO | bytes | Path | str,
    part_number: str | None = None,
    material_type_override: str | None = None,
    rulebook: RuleBook | None = None,
    filename: str = "datasheet.pdf",
    client: VisionLLMClient | None = None,
    serial_counter: str | None = None,
    text: str | None = None,
    allow_llm: bool = True,
) -> dict[str, Any]:
    """Analyze a single datasheet PDF with multimodal hybrid fusion and map to DEKA ERP format."""
    # 1. Normalize stream_or_path
    if isinstance(stream_or_path, (bytes, bytearray)):
        file_bytes = bytes(stream_or_path)
    elif isinstance(stream_or_path, (str, Path)):
        p = Path(stream_or_path)
        if not filename or filename == "datasheet.pdf":
            filename = p.name
        try:
            file_bytes = p.read_bytes()
        except Exception:
            file_bytes = b""
    elif hasattr(stream_or_path, "read"):
        try:
            pos = stream_or_path.tell() if hasattr(stream_or_path, "tell") else None
            file_bytes = stream_or_path.read()
            if isinstance(file_bytes, str):
                file_bytes = file_bytes.encode("utf-8", errors="replace")
            if pos is not None and hasattr(stream_or_path, "seek"):
                stream_or_path.seek(pos)
        except Exception:
            file_bytes = b""
    else:
        file_bytes = b""

    if rulebook is None:
        rulebook = get_default_rulebook()

    # 2. Priority 1 (Fast-Path): PN Decoding
    raw_pn = (part_number or Path(filename).stem).strip()
    raw_pn = re.sub(r"\.pdf$", "", raw_pn, flags=re.I).strip()
    pn = raw_pn

    override_mat = (
        material_type_override.strip().upper()
        if (material_type_override and material_type_override.strip().upper() != "AUTO")
        else None
    )

    pn_specs: dict[str, Any] = {}
    if pn:
        try:
            pn_specs = decode_manufacturer_pn(pn, rulebook=rulebook) or {}
        except Exception:
            pn_specs = {}

    # Check if PN already resolves material type and core specs
    if override_mat:
        mat_type = override_mat
        conf = 1.0
        reason = f"Kullanıcı tarafından seçildi ({mat_type})."
    else:
        mat_type, conf, reason = classify_material_type("", pn, filename=filename, rulebook=rulebook)
    if not override_mat and mat_type == "BİLİNMİYOR" and pn_specs:
        if pn_specs.get("material_type"):
            mat_type = pn_specs["material_type"]
            conf = 0.95
            reason = f"Parça numarası evrensel kod çözümünden ({mat_type}) olarak tespit edildi."
        elif "resistance_str" in pn_specs or "wattage" in pn_specs:
            mat_type = "RES"
            conf = 0.90
            reason = "Parça numarası kod çözümünden direnç olarak tespit edildi."
        elif "capacitance_str" in pn_specs or "capacitance_pf" in pn_specs:
            mat_type = "CAP"
            conf = 0.90
            reason = "Parça numarası kod çözümünden kapasitör olarak tespit edildi."
        elif "pitch" in pn_specs or "type_connector" in pn_specs or "pin_number" in pn_specs:
            mat_type = "CON"
            conf = 0.90
            reason = "Parça numarası kod çözümünden konnektör olarak tespit edildi."
        elif "voltage_adapter_output" in pn_specs or "current_adapter_output" in pn_specs or "type_adaptor" in pn_specs:
            mat_type = "ADP"
            conf = 0.90
            reason = "Parça numarası kod çözümünden adaptör olarak tespit edildi (ADP)."
        elif "buzzer_frequency" in pn_specs or "buzzer_voltage" in pn_specs or "sound_level" in pn_specs:
            mat_type = "BUZ"
            conf = 0.90
            reason = "Parça numarası kod çözümünden buzzer olarak tespit edildi."
        elif "type_diode" in pn_specs or "value_diode" in pn_specs:
            mat_type = "DIO"
            conf = 0.90
            reason = "Parça numarası kod çözümünden diyot olarak tespit edildi."
        elif "type_battery_holder" in pn_specs:
            mat_type = "BAH"
            conf = 0.90
            reason = "Parça numarası kod çözümünden pil yuvası olarak tespit edildi."
        elif "type_display" in pn_specs:
            mat_type = "DSP"
            conf = 0.90
            reason = "Parça numarası kod çözümünden ekran olarak tespit edildi."
        elif "type_antenna" in pn_specs:
            mat_type = "ANT"
            conf = 0.90
            reason = "Parça numarası kod çözümünden anten olarak tespit edildi."
        elif "frequency_str" in pn_specs or pn_specs.get("load_capacitance"):
            mat_type = "CRY"
            conf = 0.90
            reason = "Parça numarası kod çözümünden kristal olarak tespit edildi."

    pn_has_core = _pn_has_core_specs(mat_type, pn_specs)

    # 3. Priority 2: Text Extraction
    error_msg = None
    if text:
        text, page_count, analyzed_pages = text, 1, [1]
    elif file_bytes:
        try:
            text, page_count, analyzed_pages = extract_pdf_data(file_bytes, part_number=pn)
        except Exception as exc:
            text, page_count, analyzed_pages = "", 0, []
            error_msg = f"PDF okunamadı: {str(exc)}"
    else:
        text, page_count, analyzed_pages = "", 0, []

    clean_text = text.strip()

    is_catalog = is_catalog_document_name(pn)
    if is_catalog and pn_specs:
        core_spec_keys = {"pin_number", "resistance_str", "capacitance_str", "inductance_str", "voltage", "current"}
        if any(k in pn_specs for k in core_spec_keys):
            is_catalog = False
    detected_mpns = extract_part_numbers_from_text(text)

    # Internal drawing IDs can coexist with a clearly labelled, repeated model number.
    model_numbers = set(re.findall(r"\bMODEL\s*(?:NO\.?|NUMBER)\s*[:：]\s*([\w.-]+)", text.upper()))
    candidates = [m for m in detected_mpns if not is_catalog_document_name(m)]
    if len(model_numbers) == 1 and len(candidates) > 1:
        model = next(iter(model_numbers))
        if model in candidates and text.upper().count(model) > 1 and all(
            m == model or re.search(r"机种编号\s*" + re.escape(m), text, re.I) for m in candidates
        ):
            candidates = [model]
    explicit_target = bool(part_number and not is_catalog)
    if candidates:
        has_target = any(same_mpn(pn, m) for m in candidates)
        ambiguous = not explicit_target and len(candidates) > 1
        # A series drawing can list alternatives such as FYQ-5643C/DX-XX.
        series_drawing = any(
            pn.upper().startswith(m) and re.search(re.escape(m) + r"/[\w-]*X{2}", text, re.I)
            for m in candidates
        )
        target_present = re.search(r"(?<![\w+./-])" + re.escape(pn) + r"(?![\w+/-]|\.\d)", text, re.I)
        conflict = explicit_target and not (has_target or target_present or series_drawing)
        if ambiguous or conflict:
            message = (
                f"Girilen MPN ({pn}) ile PDF içeriği uyuşmuyor. Bulunan kodlar: {', '.join(candidates)}"
                if conflict else "PDF birden fazla ürün içeriyor. Lütfen tam ürün kodunu seçin."
            )
            result = DatasheetAnalysisResult(
                filename=filename, part_number=pn if conflict else "",
                material_type="BİLİNMİYOR", material_type_name="Bilinmiyor",
                inferred_mounting="", confidence=0.0, suggested_description="",
                page_count=page_count, analyzed_pages=analyzed_pages, summary_text=message,
                error=message if conflict else None, is_catalog=ambiguous, detected_part_numbers=candidates,
            )
            return {**result.to_dict(), "_mappings": []}
        if not explicit_target:
            pn = candidates[0]
            is_catalog = False
            # A decoded filename belongs to the old identity. Never mix two variants.
            pn_specs = decode_manufacturer_pn(pn, rulebook=rulebook) or {}
            if not override_mat:
                mat_type, conf, reason = classify_material_type("", pn, rulebook=rulebook)
            pn_has_core = _pn_has_core_specs(mat_type, pn_specs)

    # 4. Material Type Classification (evaluate with document text if not overridden)
    if not override_mat:
        text_mat, text_conf, text_reason = classify_material_type(text, pn, filename=filename, rulebook=rulebook)
        if text_mat != "BİLİNMİYOR" and (mat_type == "BİLİNMİYOR" or text_conf > conf or conf < 0.95):
            mat_type = text_mat
            conf = text_conf
            reason = text_reason
        elif mat_type == "BİLİNMİYOR" and pn_specs:
            if pn_specs.get("material_type"):
                mat_type = pn_specs["material_type"]
                conf = 0.95
                reason = f"Parça numarası evrensel kod çözümünden ({mat_type}) olarak tespit edildi."
            elif "resistance_str" in pn_specs or "wattage" in pn_specs:
                mat_type = "RES"
                conf = 0.90
                reason = "Parça numarası kod çözümünden direnç olarak tespit edildi."
            elif "capacitance_str" in pn_specs or "capacitance_pf" in pn_specs:
                mat_type = "CAP"
                conf = 0.90
                reason = "Parça numarası kod çözümünden kapasitör olarak tespit edildi."
            elif "pitch" in pn_specs or "type_connector" in pn_specs or "pin_number" in pn_specs:
                mat_type = "CON"
                conf = 0.90
                reason = "Parça numarası kod çözümünden konnektör olarak tespit edildi."
            elif "voltage_adapter_output" in pn_specs or "current_adapter_output" in pn_specs or "type_adaptor" in pn_specs:
                mat_type = "ADP"
                conf = 0.90
                reason = "Parça numarası kod çözümünden adaptör olarak tespit edildi (ADP)."
            elif "buzzer_frequency" in pn_specs or "buzzer_voltage" in pn_specs or "sound_level" in pn_specs:
                mat_type = "BUZ"
                conf = 0.90
                reason = "Parça numarası kod çözümünden buzzer olarak tespit edildi."
            elif "type_diode" in pn_specs or "value_diode" in pn_specs:
                mat_type = "DIO"
                conf = 0.90
                reason = "Parça numarası kod çözümünden diyot olarak tespit edildi."
            elif "type_battery_holder" in pn_specs:
                mat_type = "BAH"
                conf = 0.90
                reason = "Parça numarası kod çözümünden pil yuvası olarak tespit edildi."
            elif "type_display" in pn_specs:
                mat_type = "DSP"
                conf = 0.90
                reason = "Parça numarası kod çözümünden ekran olarak tespit edildi."
            elif "type_antenna" in pn_specs:
                mat_type = "ANT"
                conf = 0.90
                reason = "Parça numarası kod çözümünden anten olarak tespit edildi."

    # Re-check pn_has_core if PN was discovered from text
    if not pn_has_core:
        pn_has_core = _pn_has_core_specs(mat_type, pn_specs)

    # Return early if unreadable empty document and unknown
    if mat_type == "BİLİNMİYOR" and error_msg:
        return {
            "filename": filename,
            "part_number": pn,
            "material_type": "BİLİNMİYOR",
            "material_type_name": "Bilinmiyor",
            "inferred_mounting": "",
            "confidence": 0.0,
            "suggested_description": "",
            "rich_description": "",
            "suggested_erp_code": "",
            "erp_code": "",
            "page_count": 0,
            "analyzed_pages": [],
            "summary_text": "",
            "error": error_msg,
            "is_catalog": False,
            "detected_part_numbers": [],
            "analysis_method": "deterministic_text",
            "llm_status": "error",
            "llm_trace": [],
            "llm_specs": {},
            "regex_specs": {},
            "properties": [],
            "_mappings": [],
            "raw_specs": {},
            "specs": {},
            "is_verified": False,
            "resolution_source": "deterministic_text",
            "datasheet_url": "",
        }

    # Deterministic spec extraction
    # Fast-Path: when pn_has_core is True, do not pass file_bytes to avoid slow 2D CAD vector table extraction
    effective_file_bytes = None if pn_has_core else file_bytes
    specs = extract_component_specs(
        mat_type, text, pn, is_catalog=is_catalog, file_bytes=effective_file_bytes, rulebook=rulebook
    )
    for k, v in pn_specs.items():
        if k == "material_type":
            continue
        if k in ("manufacturer", "manufacturer_code") and specs.get("manufacturer"):
            continue
        if mat_type == "ICC" and k in ("type_interface", "package") and specs.get(k):
            continue
        if mat_type == "MCU" and k in ("package", "mounting") and specs.get(k):
            continue
        if v is not None and str(v).strip() != "":
            specs[k] = v
    if serial_counter is not None:
        specs["serial_counter"] = serial_counter

    # 5. Deep Hybrid Semantic Intelligence & Fusion
    # Automatically engages Cloud LLM (Gemini/OpenAI) if configured, else local Ollama Vision/Text LLM:
    # 1. Scanned / empty text -> Vision LLM extracts from page renders
    # 2. Digital text with red flags, ambiguity, complex categories -> Text LLM auditor & arbitrator
    from .providers import CloudLLMClient, get_best_llm_client

    regex_specs = copy.deepcopy(specs)
    llm_trace: list[dict[str, Any]] = []
    llm_raw_specs: dict[str, Any] = {}

    is_text_empty = len(clean_text) == 0
    are_critical_missing = is_critical_spec_missing(mat_type, specs, is_text_empty)
    specs_missing_core = is_critical_spec_missing(mat_type, specs, is_text_empty=False)
    has_gender_conflict = (
        specs.get("pin_type") == "Erkek" and any(w in clean_text.casefold() for w in ("socket", "receptacle", "female", "dişi"))
    ) or (
        specs.get("pin_type") == "Dişi" and any(w in clean_text.casefold() for w in ("male header", "pin header", "plug", "erkek"))
    )
    has_mounting_conflict = (
        specs.get("mounting") == "SMD" and any(w in clean_text.casefold() for w in ("through hole", "tht", " dip ", "leaded"))
    ) or (
        specs.get("mounting") == "TH" and any(w in clean_text.casefold() for w in ("surface mount", "smd", "smt"))
    )
    has_red_flag = has_gender_conflict or has_mounting_conflict
    is_pure_passive = mat_type in ("RES", "CAP") and pn_has_core and conf >= 0.98 and not is_catalog
    has_card_or_detect_context = any(
        k in clean_text.casefold() for k in ("detect pin", "detection switch")
    )

    has_unmatched_erp_spec = False
    if rulebook is not None and mat_type != "BİLİNMİYOR" and bool(clean_text) and not is_pure_passive:
        try:
            cur_mappings, _, _ = map_specs_to_erp(rulebook, mat_type, specs)
            has_unmatched_erp_spec = any(
                m.status in ("BULUNAMADI", "SÖZLÜKTE YOK") and m.extracted_value not in ("", "—", None)
                for m in cur_mappings
            )
        except Exception:
            has_unmatched_erp_spec = False

    used_vision = False
    used_text_llm = False
    vlm = (client or get_best_llm_client()) if allow_llm else None

    wants_text_llm = (
        bool(clean_text)
        and (bool(file_bytes) or client is not None)
        and (
            has_red_flag
            or (
                not is_pure_passive
                and (
                    specs_missing_core
                    or has_unmatched_erp_spec
                    or has_card_or_detect_context
                    or mat_type == "BİLİNMİYOR"
                    or is_catalog
                    or not pn
                    or pn.startswith("media_")
                )
            )
        )
    )
    wants_vision_llm = bool(file_bytes) and (is_text_empty or (specs_missing_core and not pn_has_core))

    if client is not None or wants_text_llm or wants_vision_llm:
        vlm_available = bool(vlm and vlm.is_available())
        llm_status = "standby" if vlm_available else "offline"
    else:
        vlm_available = False
        llm_status = "standby"

    should_trigger_text_llm = vlm_available and wants_text_llm

    def _run_vision_fusion() -> None:
        nonlocal mat_type, conf, reason, used_vision, llm_status, llm_raw_specs
        try:
            rendered = select_and_render_pages(file_bytes, target_pn=pn, max_pages=2)
            images = [p["base64_png"] for p in rendered if "base64_png" in p]
            if images:
                vlm_hint = mat_type if mat_type != "BİLİNMİYOR" else None
                vlm_res = vlm.extract_specs_from_images(images, target_pn=pn, material_type_hint=vlm_hint)
                if vlm_res and vlm_res.get("part_number") and not is_catalog and not same_mpn(pn, vlm_res["part_number"]):
                    llm_status = "unrecognized"
                    return
                if vlm_res:
                    vlm_specs = vlm_res.get("specs") or {}
                    llm_raw_specs = {**llm_raw_specs, **vlm_specs}
                    for k, v in vlm_specs.items():
                        if v is not None and (k not in specs or specs[k] is None or specs[k] == ""):
                            s_v = str(v).strip()
                            if s_v and s_v not in ("...", "N/A", "null", "None", "<...>", "—") and not (s_v.startswith("<") and s_v.endswith(">")):
                                specs[k] = v
                                llm_trace.append({
                                    "attribute": k,
                                    "regex_val": None,
                                    "llm_val": v,
                                    "final_val": v,
                                    "reason": "Vision AI boş alanı doldurdu",
                                    "source": "llm_filled_empty",
                                })

                    vlm_mat = vlm_res.get("material_type")
                    if vlm_mat:
                        vlm_mat_clean = vlm_mat.strip().upper()
                        vlm_mat_normalized = NORMALIZE_VLM_TYPE.get(vlm_mat_clean, vlm_mat_clean)
                        if not override_mat and (mat_type == "BİLİNMİYOR" or not mat_type):
                            mat_type = vlm_mat_normalized
                            conf = float(vlm_res.get("confidence", 0.85))
                            reason = f"Vision AI tarafından tespit edildi ({MATERIAL_TYPE_NAMES.get(mat_type, mat_type)})."
                    elif vlm_res.get("confidence"):
                        conf = max(conf, float(vlm_res.get("confidence", 0.0)))

                    if not specs.get("manufacturer") and vlm_res.get("manufacturer"):
                        vlm_mfr = str(vlm_res["manufacturer"]).strip()
                        if vlm_mfr and vlm_mfr not in ("...", "N/A", "null", "None", "<...>") and not (vlm_mfr.startswith("<") and vlm_mfr.endswith(">")):
                            specs["manufacturer"] = vlm_mfr
                            llm_trace.append({
                                "attribute": "manufacturer",
                                "regex_val": None,
                                "llm_val": vlm_mfr,
                                "final_val": vlm_mfr,
                                "reason": "Vision AI üreticiyi tespit etti",
                                "source": "llm_filled_empty",
                            })

                    used_vision = True
                    llm_status = "active"
                else:
                    if getattr(vlm, "last_status", None) == "timeout":
                        llm_status = "timeout"
                    elif getattr(vlm, "last_status", None) == "connection_error":
                        llm_status = "offline"
                    else:
                        s = getattr(vlm, "last_status", "error")
                        llm_status = s if s in ("active", "standby", "offline", "timeout", "error") else "error"
        except Exception:
            llm_status = "error"

    if is_text_empty and file_bytes and vlm_available:
        _run_vision_fusion()
    elif should_trigger_text_llm:
        try:
            text_window = select_relevant_text_window(clean_text, target_pn=pn, max_chars=6000)
            text_timeout = (
                max(float(getattr(vlm, "timeout", 15.0)), 15.0)
                if isinstance(vlm, CloudLLMClient)
                else 5.0
            )
            llm_res = vlm.extract_specs_from_text(
                text_window,
                target_pn=pn,
                material_type_hint=mat_type if mat_type != "BİLİNMİYOR" else None,
                timeout=text_timeout,
            )
            if llm_res and llm_res.get("part_number") and (explicit_target or candidates) and not same_mpn(pn, llm_res["part_number"]):
                llm_res = None
                llm_status = "unrecognized"
            if llm_res:
                # Part number discovery from LLM if missing/generic
                llm_pn = str(llm_res.get("part_number") or "").strip()
                if llm_pn and llm_pn not in ("...", "N/A", "null", "None", "<...>") and not is_catalog_document_name(llm_pn):
                    if is_catalog or not part_number or pn.startswith("media_"):
                        pn = llm_pn
                        is_catalog = False

                llm_mat = str(llm_res.get("material_type") or "").strip().upper()
                if llm_mat and not override_mat and (mat_type == "BİLİNMİYOR" or not mat_type):
                    norm_m = NORMALIZE_VLM_TYPE.get(llm_mat, llm_mat)
                    if norm_m != "BİLİNMİYOR":
                        mat_type = norm_m
                        conf = max(conf, float(llm_res.get("confidence", 0.85)))

                llm_raw_specs = llm_res.get("specs") or {}

                # a) pin_type arbitration
                if llm_raw_specs.get("pin_type") in ("Dişi", "Erkek"):
                    old_v = specs.get("pin_type")
                    if not old_v:
                        specs["pin_type"] = llm_raw_specs["pin_type"]
                        llm_trace.append({
                            "attribute": "pin_type",
                            "regex_val": None,
                            "llm_val": specs["pin_type"],
                            "final_val": specs["pin_type"],
                            "reason": "LLM pin tipini doldurdu",
                            "source": "llm_filled_empty",
                        })
                    elif old_v != llm_raw_specs["pin_type"]:
                        specs["pin_type"] = llm_raw_specs["pin_type"]
                        llm_trace.append({
                            "attribute": "pin_type",
                            "regex_val": old_v,
                            "llm_val": specs["pin_type"],
                            "final_val": specs["pin_type"],
                            "reason": "LLM bağlamsal analiziyle pin_type güncellendi",
                            "source": "llm_override",
                        })

                # b) mounting arbitration
                if llm_raw_specs.get("mounting") in ("SMD", "TH"):
                    old_m = specs.get("mounting")
                    has_explicit_smd_text = bool(
                        re.search(r"\b(?:surface[\s-]mount|smd|smt)\b", clean_text.casefold())
                    )
                    has_explicit_th_text = bool(
                        re.search(r"\b(?:through[\s-]hole|thru[\s-]hole|tht|dip|leaded)\b", clean_text.casefold())
                    )
                    old_m_is_unconfirmed_default = (
                        not pn_specs.get("mounting")
                        and (
                            (old_m == "SMD" and not has_explicit_smd_text)
                            or (old_m == "TH" and not has_explicit_th_text)
                        )
                    )
                    if not old_m:
                        specs["mounting"] = llm_raw_specs["mounting"]
                        llm_trace.append({
                            "attribute": "mounting",
                            "regex_val": None,
                            "llm_val": specs["mounting"],
                            "final_val": specs["mounting"],
                            "reason": "LLM montaj tipini doldurdu",
                            "source": "llm_filled_empty",
                        })
                    elif old_m != llm_raw_specs["mounting"] and (has_mounting_conflict or old_m_is_unconfirmed_default):
                        specs["mounting"] = llm_raw_specs["mounting"]
                        llm_trace.append({
                            "attribute": "mounting",
                            "regex_val": old_m,
                            "llm_val": specs["mounting"],
                            "final_val": specs["mounting"],
                            "reason": "LLM metin kanıtıyla montaj tipini güncelledi",
                            "source": "llm_override",
                        })

                # c) type_connector, style, pin_number, angle arbitration
                llm_type_conn = llm_raw_specs.get("type_connector")
                if llm_type_conn and (llm_type_conn in CARD_OR_INTERFACE_CONNECTORS or mat_type == "CON"):
                    old_tc = specs.get("type_connector")
                    if old_tc != llm_type_conn:
                        specs["type_connector"] = llm_type_conn
                        llm_trace.append({
                            "attribute": "type_connector",
                            "regex_val": old_tc,
                            "llm_val": llm_type_conn,
                            "final_val": llm_type_conn,
                            "reason": "LLM arayüz/bağlantı konnektör tipini belirledi",
                            "source": "llm_override" if old_tc else "llm_filled_empty",
                        })

                # Compound pin count arbitration (e.g. 8 pin vs 6 pin)
                llm_pin = str(llm_raw_specs.get("pin_number") or "").strip()
                if llm_pin:
                    if not llm_pin.endswith("pin") and llm_pin.isdigit():
                        llm_pin = f"{llm_pin} pin"
                    old_pin = specs.get("pin_number")
                    curr_digits = re.search(r"\d+", str(old_pin or "0"))
                    llm_digits = re.search(r"\d+", llm_pin)
                    curr_count = int(curr_digits.group(0)) if curr_digits else 0
                    llm_count = int(llm_digits.group(0)) if llm_digits else 0
                    if ("detect" in clean_text.casefold() or "switch" in clean_text.casefold()) and llm_count > curr_count:
                        specs["pin_number"] = llm_pin
                        llm_trace.append({
                            "attribute": "pin_number",
                            "regex_val": old_pin,
                            "llm_val": llm_pin,
                            "final_val": llm_pin,
                            "reason": "LLM algılama anahtarı (detect pin) dahil gerçek pin sayısını güncelledi",
                            "source": "llm_override" if old_pin else "llm_filled_empty",
                        })
                    elif not old_pin and llm_pin:
                        specs["pin_number"] = llm_pin
                        llm_trace.append({
                            "attribute": "pin_number",
                            "regex_val": None,
                            "llm_val": llm_pin,
                            "final_val": llm_pin,
                            "reason": "LLM pin sayısını doldurdu",
                            "source": "llm_filled_empty",
                        })

                # Style and angle arbitration
                if llm_raw_specs.get("style"):
                    cand_style = str(llm_raw_specs["style"]).strip()
                    if cand_style.casefold() not in ("through hole", "surface mount", "smd", "th", "none", "n/a", "standard"):
                        should_set_style = False
                        if cand_style.casefold() in ("push-push", "push-pull", "hinged", "ejector"):
                            if any(k in clean_text.casefold() for k in ("sim", "card", "microsd", "memory")) or specs.get("type_connector") in CARD_OR_INTERFACE_CONNECTORS:
                                should_set_style = True
                        else:
                            should_set_style = True
                        if should_set_style:
                            old_style = specs.get("style")
                            if old_style != cand_style:
                                specs["style"] = cand_style
                                llm_trace.append({
                                    "attribute": "style",
                                    "regex_val": old_style,
                                    "llm_val": cand_style,
                                    "final_val": cand_style,
                                    "reason": "LLM stil bilgisini güncelledi" if old_style else "LLM stil bilgisini doldurdu",
                                    "source": "llm_override" if old_style else "llm_filled_empty",
                                })

                if llm_raw_specs.get("angle") and specs.get("mounting") != "Cable":
                    cand_angle = str(llm_raw_specs["angle"]).strip()
                    has_angle_text = bool(re.search(r"\b(?:right[\s-]angle|90\s*deg(?:rees)?|90°|horizontal|yatık|vertical|straight|180\s*deg(?:rees)?|180°|dik)\b", clean_text.casefold()))
                    is_card = specs.get("type_connector") in ("SIM Card", "MicroSIM Card", "MicroSD Card", "Memory Connectors")
                    if has_angle_text or is_card:
                        old_angle = specs.get("angle")
                        if not old_angle:
                            specs["angle"] = cand_angle
                            llm_trace.append({
                                "attribute": "angle",
                                "regex_val": None,
                                "llm_val": cand_angle,
                                "final_val": cand_angle,
                                "reason": "LLM açı bilgisini doldurdu",
                                "source": "llm_filled_empty",
                            })
                        elif old_angle != cand_angle:
                            specs["angle"] = cand_angle
                            llm_trace.append({
                                "attribute": "angle",
                                "regex_val": old_angle,
                                "llm_val": cand_angle,
                                "final_val": cand_angle,
                                "reason": "LLM açı bilgisini güncelledi",
                                "source": "llm_override",
                            })

                # Manufacturer resolution via LLM with rulebook matching
                if not specs.get("manufacturer") and llm_res.get("manufacturer"):
                    m_cand = str(llm_res["manufacturer"]).strip()
                    if m_cand and m_cand not in ("...", "N/A", "null", "None", "<...>"):
                        mfr_lower = m_cand.lower()
                        matched_mfr, matched_code = None, None
                        if rulebook and hasattr(rulebook, "manufacturers"):
                            for s_term, d_name, e_code in rulebook.manufacturers:
                                if re.search(rf"\b{re.escape(s_term)}\b", mfr_lower):
                                    matched_mfr, matched_code = d_name, e_code
                                    break
                        if not matched_mfr:
                            for kw, d_name, e_code in KNOWN_MANUFACTURERS:
                                if re.search(rf"\b{re.escape(kw)}\b", mfr_lower):
                                    matched_mfr, matched_code = d_name, e_code
                                    break
                        final_mfr = matched_mfr if matched_mfr else m_cand
                        specs["manufacturer"] = final_mfr
                        if matched_code:
                            specs["manufacturer_code"] = matched_code
                        llm_trace.append({
                            "attribute": "manufacturer",
                            "regex_val": None,
                            "llm_val": final_mfr,
                            "final_val": final_mfr,
                            "reason": "LLM üreticiyi tespit etti",
                            "source": "llm_filled_empty",
                        })

                # d) Fill empty/None fields OR override invalid regex values when LLM matches rules.xlsx
                for k, v in llm_raw_specs.items():
                    if k in ("style", "pin_number", "type_connector", "angle", "pin_type", "mounting", "part_number", "manufacturer"):
                        continue
                    if v is None:
                        continue
                    s_v = str(v).strip()
                    if not s_v or s_v in ("...", "N/A", "null", "None", "<...>", "—") or (s_v.startswith("<") and s_v.endswith(">")):
                        continue
                    old_val = specs.get(k)
                    if old_val is None or old_val == "":
                        specs[k] = v
                        llm_trace.append({
                            "attribute": k,
                            "regex_val": None,
                            "llm_val": v,
                            "final_val": v,
                            "reason": "LLM boş alanı doldurdu",
                            "source": "llm_filled_empty",
                        })
                    elif str(old_val) != s_v and k not in pn_specs and rulebook is not None and mat_type != "BİLİNMİYOR":
                        # Rulebook-grounded arbitration: override if old_val failed rulebook match and new v succeeds
                        try:
                            before_m, _, _ = map_specs_to_erp(rulebook, mat_type, specs)
                            after_m, _, _ = map_specs_to_erp(rulebook, mat_type, {**specs, k: v})
                            before_ok = sum(1 for m in before_m if m.status in ("TAM EŞLEŞTİ", "YAKIN EŞLEŞTİ"))
                            after_ok = sum(1 for m in after_m if m.status in ("TAM EŞLEŞTİ", "YAKIN EŞLEŞTİ"))
                            if after_ok > before_ok:
                                specs[k] = v
                                llm_trace.append({
                                    "attribute": k,
                                    "regex_val": old_val,
                                    "llm_val": v,
                                    "final_val": v,
                                    "reason": "LLM değeri DEKA ERP sözlüğü (rules.xlsx) ile doğrulandı",
                                    "source": "llm_override",
                                })
                        except Exception:
                            pass

                used_text_llm = True
                llm_status = "active"
            else:
                if getattr(vlm, "last_status", None) == "timeout":
                    llm_status = "timeout"
                elif getattr(vlm, "last_status", None) == "connection_error":
                    llm_status = "offline"
                else:
                    s = getattr(vlm, "last_status", "error")
                    llm_status = s if s in ("active", "standby", "offline", "timeout", "error") else "error"
        except Exception:
            llm_status = "error"

    # Root Cause #1 Fix: If a real PDF has cover text (not is_text_empty), but critical specs are STILL
    # missing because they reside inside a CAD drawing / raster image table, engage Vision LLM!
    if (
        not is_text_empty
        and file_bytes
        and not used_vision
        and not pn_has_core
        and is_critical_spec_missing(mat_type, specs, is_text_empty=False)
        and vlm_available
    ):
        _run_vision_fusion()

    # 6. Analysis Method Determination
    if used_vision:
        analysis_method = "hybrid_vision"
    elif used_text_llm:
        analysis_method = "hybrid_llm"
    elif pn_has_core:
        analysis_method = "fast_path"
    else:
        analysis_method = "deterministic_text"

    # 7. ERP Property Mapping & Presentation
    mat_type_name = MATERIAL_TYPE_NAMES.get(mat_type, mat_type)
    specs["is_catalog"] = is_catalog
    mounting = str(specs.get("mounting") or "").strip()

    if rulebook is not None and mat_type != "BİLİNMİYOR":
        mappings, suggested_desc, suggested_code = map_specs_to_erp(rulebook, mat_type, specs)
    else:
        mappings, suggested_desc, suggested_code = [], "", ""

    rich_desc = build_rich_description(mat_type, specs, text=text)

    if is_catalog:
        conf = min(conf, 0.65)
        mfr = specs.get("manufacturer", "Üretici")
        summary = (
            f"⚠️ Katalog/Seri Dokümanı Tespit Edildi ({raw_pn}). "
            f"Bu doküman {mfr} genel ürün serisi kataloğudur (birden fazla kılıf ve değer içerir). "
            f"Kesin kılıf, direnç, tolerans ve güç eşleşmesi için lütfen tam parça kodunu (örn: RC0805JR-07300RL) giriniz."
        )
    elif mat_type == "BİLİNMİYOR":
        summary = "Malzeme tipi kesin belirlenemedi."
    else:
        summary = f"{mat_type_name} olarak tespit edildi ({int(conf * 100)}% güven). {reason}"

    serialized_specs = {
        k: str(v) if isinstance(v, Decimal) else v
        for k, v in specs.items()
    }

    gaps, template_code = build_dictionary_gap_report(mat_type, mappings, suggested_code)
    return {
        "filename": filename,
        "part_number": pn,
        "material_type": mat_type,
        "material_type_name": mat_type_name,
        "inferred_mounting": mounting,
        "confidence": round(conf, 2),
        "suggested_description": suggested_desc,
        "rich_description": rich_desc or suggested_desc,
        "suggested_erp_code": suggested_code,
        "suggested_erp_template": template_code,
        "dictionary_gaps": gaps,
        "erp_code": suggested_code,
        "page_count": page_count,
        "analyzed_pages": analyzed_pages,
        "summary_text": summary,
        "error": error_msg,
        "is_catalog": is_catalog,
        "detected_part_numbers": detected_mpns,
        "analysis_method": analysis_method,
        "llm_status": llm_status,
        "llm_trace": llm_trace,
        "llm_specs": llm_raw_specs,
        "regex_specs": regex_specs,
        "properties": [
            {
                "attribute_name": p.attribute_name,
                "sort_no": p.sort_no,
                "extracted_value": p.extracted_value,
                "matched_erp_value": p.matched_erp_value,
                "erp_code": p.erp_code,
                "prefix": p.prefix,
                "status": p.status,
            }
            for p in mappings
        ],
        "_mappings": mappings,
        "raw_specs": serialized_specs,
        "specs": serialized_specs,
        "is_verified": False,
        "resolution_source": analysis_method,
        "datasheet_url": "",
    }


_API_OR_LLM_CACHE_SOURCES = frozenset({
    "digikey_api",
    "mouser_api",
    "jlcpcb_api",
    "public_web_search",
    "cloud_llm_gemini",
    "cloud_llm_openai",
    "local_ollama",
})


_SHORT_MFR_CODE_ALIASES: dict[str, str] = get_canonical_mfr_aliases()


def _attach_dictionary_gaps(res: dict[str, Any]) -> dict[str, Any]:
    """Attach `dictionary_gaps` and `suggested_erp_template` to any analysis result dict."""
    gaps, tmpl = build_dictionary_gap_report(
        str(res.get("material_type") or ""),
        list(res.get("_mappings") or []),
        str(res.get("suggested_erp_code") or ""),
    )
    res["dictionary_gaps"] = gaps
    res["suggested_erp_template"] = tmpl
    return res


def _resolve_manufacturer_code(mfr_name: str, rulebook: RuleBook | None) -> str:
    """Resolve DEKA ERP manufacturer suffix code from a display/brand name."""
    clean = (mfr_name or "").strip()
    if not clean:
        return ""
    low = _tr_fold(clean)
    if low in _SHORT_MFR_CODE_ALIASES:
        return _SHORT_MFR_CODE_ALIASES[low]
    if rulebook is not None:
        for term, disp_name, m_code in getattr(rulebook, "manufacturers", ()):
            if low == _tr_fold(term) or low == _tr_fold(disp_name):
                return m_code
    for kw, disp_name, m_code in KNOWN_MANUFACTURERS:
        if low == _tr_fold(kw) or low == _tr_fold(disp_name):
            return m_code
    # Word-boundary fallback (including key short/shared brands like 'TDK InvenSense' -> 'TK', 'Holtek Semicon' -> 'HT')
    for short_k, short_c in (
        ("tdk", "TK"), ("ftdi", "FT"), ("simcom", "SMC"), ("tuya", "TA"),
        ("micronas", "MX"), ("seeed", "SET"), ("holtek", "HT"), ("atmel", "AT"),
        ("wurth", "WU"), ("wuerth", "WU"), ("senba", "SE"), ("talema", "TLM"),
        ("zettler", "ZTL"), ("hahn", "HA"), ("pulse", "PLS"),
    ):
        if re.search(rf"\b{re.escape(short_k)}\b", low):
            return short_c
    for kw, _disp_name, m_code in KNOWN_MANUFACTURERS:
        kw_l = _tr_fold(kw).strip()
        if len(kw_l) >= 4 and re.search(rf"\b{re.escape(kw_l)}\b", low):
            return m_code
    return ""


_ENRICH_IGNORED_UNMAPPED_ATTRS = frozenset({
    "value",
    "valuepn",
    "valuefets",
    "valuediodes",
    "valuetransistors",
    "valuemicrocontrollers",
    "valuememory",
    "valueoptoisolators",
    "valueics",
    "valuelogic",
    "valueamplifiers",
    "valueinterface",
    "valuedrivers",
    "valuesmpsics",
    "valueregulators",
    "valuethyristors",
    "valuetriacs",
    "regulatoroutputvoltage",
    "typeregulator",
})


def _is_tier3_enrichment_needed(
    mat_type: str,
    specs: dict[str, Any],
    mappings: list[PropertyMapping],
    rulebook: RuleBook | None,
) -> bool:
    """Return True if Tier 3 returned partial specs where technical engineering attributes or Q can be enriched by Cloud AI."""
    if not mat_type or mat_type == "BİLİNMİYOR":
        return True
    for m in mappings:
        a_norm = _normalize_label(m.attribute_name)
        if a_norm in _ENRICH_IGNORED_UNMAPPED_ATTRS:
            continue
        if material_type_is_ind := (mat_type == "IND" and a_norm == "package" and bool(specs.get("size_inductor"))):
            if material_type_is_ind:
                continue
        if m.status == "BULUNAMADI":
            return True
    if specs.get("manufacturer") and not specs.get("manufacturer_code") and not _resolve_manufacturer_code(str(specs["manufacturer"]), rulebook):
        return True
    if not specs.get("manufacturer"):
        return True
    if mat_type == "IND":
        sz_nums = re.findall(r"\d+(?:\.\d+)?", str(specs.get("size_inductor") or ""))
        if len(sz_nums) < 3 or not specs.get("current") or not specs.get("dcr"):
            return True
    elif mat_type == "CAP":
        if not specs.get("voltage") or not specs.get("tolerance"):
            return True
    elif mat_type == "RES":
        if not specs.get("tolerance") or not specs.get("wattage"):
            return True
    elif mat_type == "FET":
        if not specs.get("voltage") or not specs.get("current"):
            return True
    elif mat_type == "DIO":
        if not specs.get("voltage"):
            return True
    elif mat_type == "ICR":
        if not specs.get("regulator_voltage") and not specs.get("regulator_current") and not specs.get("current"):
            return True
    elif mat_type == "REL":
        if not (specs.get("relay_coil_voltage") or specs.get("voltage")):
            return True
    elif mat_type == "ICC":
        if not specs.get("type_interface"):
            return True
    return False


def analyze_part_number(
    part_number: str,
    *,
    material_type_override: str | None = None,
    rulebook: RuleBook | None = None,
    serial_counter: str | None = None,
    store: Any | None = None,
    digikey_provider: Any | None = None,
    mouser_provider: Any | None = None,
    jlcpcb_provider: Any | None = None,
    public_web_resolver: Any | None = None,
    cloud_client: Any | None = None,
    vision_client: VisionLLMClient | None = None,
    auto_save_cache: bool = True,
    force_refresh: bool = False,
    api_first: bool = True,
) -> dict[str, Any]:
    """API-First 4-Tier Waterfall Component Resolution Engine for Part Number (MPN) lookups.

    1. Human-Verified Golden Records & Verified API/LLM Cache (`ComponentStore` SQLite DB)
    2. Distributor Catalog APIs — AUTOMATICALLY on every non-cached search
       (`DigiKey v4` → `Mouser v1` → free zero-key `JLCPCB/LCSC Catalog API` → `Public Web`),
       enriched with DEKA deterministic MPN & rulebook rules.
    3. LLM Fallback — AUTOMATICALLY when Distributor APIs miss or leave critical specs empty
       (`CloudLLMClient` Gemini/OpenAI → local Ollama `VisionLLMClient.resolve_part_number`).
    4. Deterministic MPN Decoder graceful offline fallback when external APIs & LLMs are unavailable.
    """
    from .component_store import get_default_component_store
    from .providers import (
        CloudLLMClient,
        DigiKeyProvider,
        JLCPCBCatalogProvider,
        MouserProvider,
        PublicDistributorWebResolver,
        extract_inline_brand_hint,
        matches_orderable_part,
    )

    clean_pn = (part_number or "").strip()
    override_mat = (
        material_type_override.strip().upper()
        if (material_type_override and material_type_override.strip().upper() != "AUTO")
        else None
    )
    if rulebook is None:
        rulebook = get_default_rulebook()
    active_store = store if store is not None else get_default_component_store()

    # Short-circuit Dummy / Placeholder BOM items (e.g. 'REL-NONE/PN(DUMMY)', '22-PCB-NONE/PN(DUMMY)SİLİNECEK')
    pn_upper = clean_pn.upper()
    if "NONE/PN" in pn_upper and "DUMMY" in pn_upper:
        m_dum = re.search(r"(?:^|\d+-)([A-Z]{2,5})-NONE/PN", pn_upper)
        dum_mat = override_mat or (m_dum.group(1) if m_dum else "BİLİNMİYOR")
        dum_desc = f"{dum_mat if dum_mat != 'BİLİNMİYOR' else 'DUMMY'} - None Part Number / Dummy Materials"
        return {
            "filename": f"{clean_pn or 'DUMMY'}.pdf",
            "part_number": clean_pn,
            "material_type": dum_mat,
            "material_type_name": MATERIAL_TYPE_NAMES.get(dum_mat, dum_mat),
            "inferred_mounting": "",
            "confidence": 1.0,
            "suggested_description": dum_desc,
            "rich_description": dum_desc,
            "suggested_erp_code": "",
            "erp_code": "",
            "page_count": 0,
            "analyzed_pages": [],
            "summary_text": f"⏭️ Dummy / Yer Tutucu Malzeme ({dum_mat}): Dış API ve AI sorgusu atlandı.",
            "error": None,
            "is_catalog": False,
            "detected_part_numbers": [],
            "analysis_method": "deterministic_text",
            "llm_status": "standby",
            "llm_trace": [],
            "llm_specs": {},
            "regex_specs": {"part_number": clean_pn},
            "is_verified": False,
            "resolution_source": "dummy_material",
            "datasheet_url": "",
            "properties": [],
            "_mappings": [],
            "raw_specs": {"part_number": clean_pn},
            "specs": {"part_number": clean_pn},
        }

    lookup_pn, hinted_mfr = extract_inline_brand_hint(clean_pn, rulebook)
    lookup_pn = (lookup_pn or clean_pn).strip()

    # ── TIER 1: Persistent Component Memory (Human Golden Records & Verified API/LLM Cache) ──
    if not force_refresh and active_store is not None and clean_pn:
        stored = active_store.get(clean_pn)
        is_trusted_cache = False
        if stored is not None:
            if stored.is_verified and stored.source == "verified_human":
                # Existing manually approved cards may use dictionary defaults (e.g. connector pitch).
                is_trusted_cache = bool(stored.specs and stored.erp_code)
            elif (
                stored.source in _API_OR_LLM_CACHE_SOURCES
                and not stored.is_verified and stored.confidence >= 0.85
                and str(stored.erp_code or "").strip() not in ("", "—")
                and not is_critical_spec_missing(stored.material_type, stored.specs, is_text_empty=False, strict=True)
                and (stored.material_type != "ICC" or bool(stored.specs.get("type_interface")))
            ):
                is_trusted_cache = True

        if stored is not None and is_trusted_cache:
            is_overridden = bool(override_mat and override_mat != stored.material_type)
            mat_type = override_mat if override_mat else stored.material_type
            specs = dict(stored.specs)
            if serial_counter is not None and str(serial_counter).strip():
                specs["serial_counter"] = str(serial_counter).strip()

            if rulebook is not None and mat_type != "BİLİNMİYOR":
                mappings, suggested_desc, suggested_code = map_specs_to_erp(rulebook, mat_type, specs)
                if not is_overridden and not specs.get("serial_counter") and any(
                    p.status == "ERP SAYAÇ (Dahili)" and "XX" in p.erp_code for p in mappings
                ):
                    recovered = _recover_cached_counter(mat_type, suggested_code, stored.erp_code)
                    if recovered:
                        restored = dict(specs, serial_counter=recovered)
                        remapped = map_specs_to_erp(rulebook, mat_type, restored)
                        if remapped[2] == stored.erp_code:
                            specs = restored
                            mappings, suggested_desc, suggested_code = remapped
            elif is_overridden:
                mappings, suggested_desc, suggested_code = [], "", ""
            else:
                mappings, suggested_desc, suggested_code = [], stored.suggested_description, stored.erp_code

            if is_overridden:
                final_erp_code = suggested_code
                final_suggested_desc = suggested_desc
                rich_desc = build_rich_description(mat_type, specs, text="") if mat_type != "BİLİNMİYOR" else ""
                final_verified = False
                final_conf = round(min(float(stored.confidence), 0.70), 2)
                final_res_source = "manual_override"
                badge_label = f"Manuel Tip Geçersiz Kılma ({stored.material_type} → {mat_type})"
            else:
                final_erp_code = suggested_code or stored.erp_code
                final_suggested_desc = suggested_desc or stored.suggested_description
                rich_desc = (
                    build_rich_description(mat_type, specs, text="")
                    if mat_type != "BİLİNMİYOR"
                    else stored.rich_description
                ) or stored.rich_description or final_suggested_desc
                final_verified = bool(
                    stored.is_verified and suggested_code == stored.erp_code
                    and not any(p.status in ("BULUNAMADI", "SÖZLÜKTE YOK") for p in mappings)
                    and "0XX" not in final_erp_code
                )
                final_conf = round(float(stored.confidence), 2)
                final_res_source = stored.source
                badge_label = f"Önbellek ({stored.source})"
                if final_verified:
                    badge_label = "Onaylı Kayıt (Golden Record)"
                elif stored.is_verified:
                    final_res_source = "manual_override"
                    final_conf = min(final_conf, 0.70)
                    badge_label = "Onaylı karttan farklı sonuç — kontrol gerekli"

            mat_type_name = MATERIAL_TYPE_NAMES.get(mat_type, mat_type)
            summary = f"💾 Hafızadan Yüklendi [{badge_label}]: {mat_type_name} ({int(final_conf * 100)}% güven)."

            return _attach_dictionary_gaps({
                "filename": f"{stored.part_number} (Hafıza)",
                "part_number": stored.part_number,
                "material_type": mat_type,
                "material_type_name": mat_type_name,
                "inferred_mounting": str(specs.get("mounting") or "").strip(),
                "confidence": final_conf,
                "suggested_description": final_suggested_desc,
                "rich_description": rich_desc,
                "suggested_erp_code": final_erp_code,
                "erp_code": final_erp_code,
                "page_count": 0,
                "analyzed_pages": [],
                "summary_text": summary,
                "error": None,
                "is_catalog": False,
                "detected_part_numbers": [stored.part_number],
                "analysis_method": "memory_cache",
                "llm_status": "standby",
                "llm_trace": [
                    {
                        "attribute": k,
                        "regex_val": v,
                        "llm_val": None,
                        "final_val": v,
                        "reason": f"DEKA Komponent Hafızasından yüklendi ({badge_label})",
                        "source": "memory_cache",
                    }
                    for k, v in specs.items()
                    if k not in ("is_catalog", "datasheet_url")
                ],
                "llm_specs": {},
                "regex_specs": specs,
                "is_verified": final_verified,
                "resolution_source": final_res_source,
                "datasheet_url": str(specs.get("datasheet_url") or ""),
                "properties": [
                    {
                        "attribute_name": p.attribute_name,
                        "sort_no": p.sort_no,
                        "extracted_value": p.extracted_value,
                        "matched_erp_value": p.matched_erp_value,
                        "erp_code": p.erp_code,
                        "prefix": p.prefix,
                        "status": p.status,
                    }
                    for p in mappings
                ],
                "_mappings": mappings,
                "raw_specs": specs,
                "specs": specs,
            })

    # ── TIER 2 BASELINE: Deterministic MPN Decoder & DEKA Catalog Rules ──
    res = analyze_datasheet(
        b"",
        part_number=clean_pn,
        material_type_override=material_type_override,
        rulebook=rulebook,
        filename=f"{clean_pn or 'MPN'}.pdf",
        client=vision_client,
        serial_counter=serial_counter,
    )
    mat_type = res["material_type"]
    specs = dict(res["specs"])
    if hinted_mfr:
        specs["manufacturer"] = hinted_mfr
        h_code = _resolve_manufacturer_code(hinted_mfr, rulebook)
        if h_code:
            specs["manufacturer_code"] = h_code
        res["specs"] = specs
        res["raw_specs"] = specs
        if rulebook is not None and mat_type != "BİLİNMİYOR":
            h_maps, h_sugg, h_code_erp = map_specs_to_erp(rulebook, mat_type, specs)
            res["suggested_erp_code"] = h_code_erp
            res["erp_code"] = h_code_erp
            res["suggested_description"] = h_sugg
            res["rich_description"] = build_rich_description(mat_type, specs) or h_sugg
            res["_mappings"] = h_maps
    tier2_missing_core = is_critical_spec_missing(mat_type, specs, is_text_empty=False, strict=True)

    # ── TIER 3 (API-FIRST): Official Distributor APIs (DigiKey → Mouser → JLCPCB/LCSC → Public Web) ──
    dk = digikey_provider if digikey_provider is not None else DigiKeyProvider()
    ms = mouser_provider if mouser_provider is not None else MouserProvider()
    jlc = jlcpcb_provider if jlcpcb_provider is not None else JLCPCBCatalogProvider()
    web_res = public_web_resolver if public_web_resolver is not None else PublicDistributorWebResolver()

    tier3_sources: list[str] = []
    tier3_conf = 0.0
    tier3_desc = ""
    tier3_context_parts: list[str] = []
    tier3_is_catalog = False
    tier3_is_sibling = False
    tier3_detected_mpns: list[str] = []
    datasheet_url = str(res.get("datasheet_url") or "")
    trace_list = list(res.get("llm_trace") or [])
    locked_by_official_api: set[str] = set()
    got_official_complete = False

    exact_rb_hit_pn = _lookup_pn_in_rulebook(clean_pn, rulebook=rulebook, exact_only=True) if clean_pn else None
    locked_rb_mat = exact_rb_hit_pn[0] if exact_rb_hit_pn else None

    if api_first or mat_type == "BİLİNMİYOR" or tier2_missing_core:
        tier3_chain: list[tuple[str, Any, bool]] = [
            ("digikey", dk, bool(dk.is_configured())),
            ("mouser", ms, bool(ms.is_configured())),
            ("jlcpcb", jlc, bool(jlc.is_configured())),
            ("public_web", web_res, True),
        ]

        for prov_kind, provider_obj, is_enabled in tier3_chain:
            if not is_enabled or not clean_pn:
                continue
            is_official = prov_kind in ("digikey", "mouser", "jlcpcb")

            # Stop calling further APIs once an official structured catalog API gave complete specs
            if got_official_complete:
                break
            # Only invoke slow/unstructured public_web fallback if official APIs failed AND specs are still missing
            if not is_official:
                still_need = (mat_type == "BİLİNMİYOR") or is_critical_spec_missing(
                    mat_type, specs, is_text_empty=False, strict=True
                )
                if not still_need:
                    break

            try:
                prov_res = provider_obj.lookup_part(lookup_pn, rulebook=rulebook)
            except TypeError:
                prov_res = provider_obj.lookup_part(lookup_pn)
            except Exception:
                prov_res = None
            if not prov_res:
                continue

            returned_pn = str(prov_res.get("part_number") or "").strip()
            if returned_pn and not matches_orderable_part(lookup_pn, returned_pn):
                continue
            src_name = str(prov_res.get("source") or prov_kind)
            tier3_sources.append(src_name)
            source_conf = float(prov_res.get("confidence") or 0.0)
            tier3_conf = source_conf if len(tier3_sources) == 1 else min(tier3_conf, source_conf)
            if prov_res.get("is_catalog"):
                tier3_is_catalog = True
            if prov_res.get("is_sibling_family"):
                tier3_is_sibling = True
            if prov_res.get("detected_part_numbers"):
                for cand_m in prov_res["detected_part_numbers"]:
                    if cand_m and cand_m not in tier3_detected_mpns:
                        tier3_detected_mpns.append(cand_m)
            if prov_res.get("family_context"):
                tier3_context_parts.append(str(prov_res["family_context"]))
            if prov_res.get("datasheet_url") and not datasheet_url:
                datasheet_url = str(prov_res["datasheet_url"]).strip()
            if prov_res.get("description"):
                desc_s = str(prov_res["description"]).strip()
                if not tier3_desc:
                    tier3_desc = desc_s
                tier3_context_parts.append(f"[{src_name}] Description: {desc_s}")
            if prov_res.get("category"):
                tier3_context_parts.append(f"[{src_name}] Category: {prov_res['category']}")
            if prov_res.get("manufacturer"):
                tier3_context_parts.append(f"[{src_name}] Manufacturer: {prov_res['manufacturer']}")
            if isinstance(prov_res.get("raw_parameters"), dict) and prov_res["raw_parameters"]:
                param_summary = "; ".join(f"{pk}: {pv}" for pk, pv in list(prov_res["raw_parameters"].items())[:12])
                tier3_context_parts.append(f"[{src_name}] Parameters: {param_summary}")

            api_mat = str(prov_res.get("material_type") or "").strip().upper()
            if api_mat:
                api_mat = NORMALIZE_VLM_TYPE.get(api_mat, api_mat)
            if not override_mat and not locked_rb_mat and api_mat and api_mat != "BİLİNMİYOR":
                if mat_type == "BİLİNMİYOR" or not mat_type or (is_official and tier2_missing_core):
                    mat_type = api_mat

            api_specs = prov_res.get("specs") or {}
            for k, v in api_specs.items():
                if k in ("material_type", "is_catalog"):
                    continue
                if v is None or str(v).strip() == "":
                    continue
                old_v = specs.get(k)
                # Preserve DEKA rulebook value_pn / value_* identifiers if already known
                if k in ("value_pn", "value_diode", "value_fet", "value_tra") and old_v:
                    continue
                # Preserve specific Tier 2 ICC type_interface over generic distributor categories ('Interface', 'Memory', 'USB to UART' vs 'USB to Serial UART')
                if k == "type_interface" and old_v:
                    old_ti_cf = _tr_fold(str(old_v))
                    new_ti_cf = _tr_fold(str(v))
                    if new_ti_cf in ("interface", "memory") or (old_ti_cf == "usb to serial uart" and new_ti_cf == "usb to uart"):
                        continue
                # Preserve more precise 3D inductor dimensions (e.g. 4.1x4.1x3.1mm) over 2D API footprint (4.1x4.1mm)
                if k == "size_inductor" and old_v:
                    old_dims = re.findall(r"\d+(?:\.\d+)?", str(old_v))
                    new_dims = re.findall(r"\d+(?:\.\d+)?", str(v))
                    if len(old_dims) >= 3 and len(new_dims) < 3:
                        continue
                # Preserve Automotive qualification from deterministic MPN series if API only says General/Consumer
                if k == "special_def" and old_v and "automotive" in str(old_v).lower() and "automotive" not in str(v).lower():
                    continue
                # Manufacturer: preserve inline explicit brand hints and Epcos over TDK; prefer DEKA-recognized manufacturer
                if k == "manufacturer":
                    new_mfr = str(v).strip()
                    if hinted_mfr and new_mfr.lower() != hinted_mfr.lower():
                        continue
                    if str(old_v or "").lower() == "epcos" and new_mfr.lower() == "tdk":
                        continue
                    new_code = _resolve_manufacturer_code(new_mfr, rulebook)
                    old_code = _resolve_manufacturer_code(str(old_v or ""), rulebook)
                    if old_v and old_code and not new_code:
                        continue
                    specs["manufacturer"] = new_mfr
                    if new_code:
                        specs["manufacturer_code"] = new_code
                    if is_official:
                        locked_by_official_api.add(k)
                    trace_list.append({
                        "attribute": k,
                        "regex_val": old_v,
                        "llm_val": new_mfr,
                        "final_val": new_mfr,
                        "reason": f"Distribütör API ({src_name}) üretici bilgisinden alındı",
                        "source": "distributor_api",
                    })
                    continue

                if not is_official and (k in locked_by_official_api or old_v):
                    continue
                # Official API takes priority unless already locked by an earlier official API (e.g. DigiKey > Mouser > JLCPCB)
                if is_official and k in locked_by_official_api and old_v:
                    continue
                specs[k] = v
                if k == "special_def" and str(v).upper() == "X5R" and specs.get("temperature") == "-55°C~+125°C":
                    specs["temperature"] = "-55°C~+85°C"
                if is_official:
                    locked_by_official_api.add(k)
                trace_list.append({
                    "attribute": k,
                    "regex_val": old_v,
                    "llm_val": v,
                    "final_val": v,
                    "reason": f"Distribütör API ({src_name}) parametresinden alındı",
                    "source": "distributor_api",
                })

            if not specs.get("manufacturer") and prov_res.get("manufacturer"):
                m_val = str(prov_res["manufacturer"]).strip()
                if m_val:
                    specs["manufacturer"] = m_val
                    m_code = _resolve_manufacturer_code(m_val, rulebook)
                    if m_code:
                        specs["manufacturer_code"] = m_code

            if (
                is_official
                and not prov_res.get("is_sibling_family")
                and mat_type != "BİLİNMİYOR"
                and (
                    prov_res.get("is_catalog")
                    or not is_critical_spec_missing(mat_type, specs, is_text_empty=False, strict=True)
                )
            ):
                got_official_complete = True

    if tier3_sources:
        if serial_counter is not None and str(serial_counter).strip():
            specs["serial_counter"] = str(serial_counter).strip()
        if datasheet_url:
            specs["datasheet_url"] = datasheet_url
        if mat_type == "ICC" and not specs.get("type_interface"):
            from .providers import extract_icc_type_interface

            ti_t3 = extract_icc_type_interface(
                " ".join(tier3_context_parts) or tier3_desc,
                part_number=lookup_pn,
                rulebook=rulebook,
            )
            if ti_t3:
                specs["type_interface"] = ti_t3

        if rulebook is not None and mat_type != "BİLİNMİYOR":
            mappings, suggested_desc, suggested_code = map_specs_to_erp(rulebook, mat_type, specs)
        else:
            mappings, suggested_desc, suggested_code = [], "", ""

        rich_desc = build_rich_description(mat_type, specs, text=tier3_desc)
        mat_type_name = MATERIAL_TYPE_NAMES.get(mat_type, mat_type)
        conf_val = tier3_conf
        primary_src = tier3_sources[0]

        is_cat_res = bool(res.get("is_catalog") or tier3_is_catalog)
        det_mpns = tier3_detected_mpns or list(res.get("detected_part_numbers") or [])
        summary_msg = (
            f"⚠️ {clean_pn} bir seri/katalog önekidir ({primary_src}): "
            f"{len(det_mpns)} varyant bulundu. Kesin özellikler için tam parça kodunu seçin."
            if is_cat_res
            else f"🌐 Distribütör API ({primary_src}) ile çözümlendi: {mat_type_name} ({int(conf_val * 100)}% güven)."
        )

        res.update({
            "material_type": mat_type,
            "material_type_name": mat_type_name,
            "inferred_mounting": str(specs.get("mounting") or "").strip(),
            "confidence": round(conf_val, 2),
            "suggested_description": suggested_desc,
            "rich_description": rich_desc or suggested_desc,
            "suggested_erp_code": suggested_code,
            "erp_code": suggested_code,
            "summary_text": summary_msg,
            "analysis_method": "distributor_api",
            "resolution_source": primary_src,
            "datasheet_url": datasheet_url,
            "is_catalog": is_cat_res,
            "is_sibling_family": tier3_is_sibling,
            "detected_part_numbers": det_mpns,
            "llm_trace": trace_list,
            "properties": [
                {
                    "attribute_name": p.attribute_name,
                    "sort_no": p.sort_no,
                    "extracted_value": p.extracted_value,
                    "matched_erp_value": p.matched_erp_value,
                    "erp_code": p.erp_code,
                    "prefix": p.prefix,
                    "status": p.status,
                }
                for p in mappings
            ],
            "_mappings": mappings,
            "raw_specs": specs,
            "specs": specs,
        })

        tier3_incomplete = (mat_type == "BİLİNMİYOR") or is_critical_spec_missing(
            mat_type, specs, is_text_empty=False, strict=True
        )
        cc_precheck = cloud_client if cloud_client is not None else CloudLLMClient()
        wants_cloud_enrichment = (
            not tier3_is_catalog
            and not tier3_incomplete
            and bool(cc_precheck and cc_precheck.is_available())
            and _is_tier3_enrichment_needed(mat_type, specs, mappings, rulebook)
        )
        if tier3_is_catalog or (not tier3_is_sibling and not tier3_incomplete and not wants_cloud_enrichment):
            if _should_auto_cache(
                auto_save_cache=auto_save_cache and not serial_counter,
                active_store=active_store,
                part_number=clean_pn,
                material_type=mat_type,
                material_type_override=material_type_override,
                is_catalog=bool(res.get("is_catalog")),
                specs=specs,
                erp_code=suggested_code,
                confidence=conf_val,
                mappings=mappings,
                rulebook=rulebook,
            ):
                active_store.upsert(
                    part_number=clean_pn,
                    material_type=mat_type,
                    specs=_clean_specs_for_cache(specs, datasheet_url),
                    erp_code=suggested_code,
                    suggested_description=suggested_desc,
                    rich_description=rich_desc or suggested_desc,
                    confidence=conf_val,
                    source=primary_src,
                    is_verified=False,
                )
            return _attach_dictionary_gaps(res)

    # If APIs missed completely, check if Tier 2 deterministic decoder already resolved full core specs
    if not tier3_sources and mat_type != "BİLİNMİYOR" and not tier2_missing_core:
        res["resolution_source"] = "mpn_decoder"
        return _attach_dictionary_gaps(res)

    # ── TIER 4: LLM Fallback (Cloud AI OpenAI/Gemini → Local Ollama) when APIs miss or are incomplete ──
    tier3_context = "\n".join(tier3_context_parts)[:1500]
    cc = cloud_client if cloud_client is not None else CloudLLMClient()
    from .datasheet_research import research_enabled

    research_mode = isinstance(cc, CloudLLMClient) and cc.provider == "gemini" and research_enabled()
    llm_res: dict[str, Any] | None = None
    llm_provider_label = ""
    llm_source_tag = ""
    llm_attempted = False
    llm_fail_status = "offline"
    tier3_had_complete_core = bool(
        tier3_sources
        and mat_type != "BİLİNMİYOR"
        and not is_critical_spec_missing(mat_type, specs, is_text_empty=False, strict=True)
    )

    if research_mode and cc.is_available() and clean_pn:
        llm_attempted = True
        research = cc.research_part_number(
            lookup_pn, store=active_store, datasheet_url=datasheet_url if not tier3_is_sibling else "",
            manufacturer_hint=str(hinted_mfr or specs.get("manufacturer") or ""),
            force_refresh=force_refresh,
        )
        res["datasheet_research"] = research
        if research.get("status") == "verified":
            candidate_type = str(research.get("material_type") or "")
            if mat_type not in ("", "BİLİNMİYOR", candidate_type):
                res["datasheet_research"] = {**research, "status": "conflict"}
                llm_fail_status = "unrecognized"
            elif research.get("part_number") and same_mpn(lookup_pn, research["part_number"]):
                llm_res = research
                llm_provider_label = f"Gemini üretici datasheet ({research.get('model', cc.model)})"
                llm_source_tag = "gemini_datasheet"
                datasheet_url = research["datasheet_url"]
                tier3_is_sibling = False
            else:
                res["datasheet_research"] = {**research, "status": "conflict"}
                llm_fail_status = "unrecognized"
        else:
            llm_fail_status = "unrecognized"
    elif cc.is_available() and clean_pn:
        llm_attempted = True
        try:
            if tier3_context:
                llm_res = cc.resolve_part_number(
                    lookup_pn,
                    material_type_hint=mat_type if mat_type != "BİLİNMİYOR" else None,
                    context_hint=tier3_context,
                )
            else:
                llm_res = cc.resolve_part_number(
                    lookup_pn,
                    material_type_hint=mat_type if mat_type != "BİLİNMİYOR" else None,
                )
        except TypeError:
            llm_res = cc.resolve_part_number(
                lookup_pn,
                material_type_hint=mat_type if mat_type != "BİLİNMİYOR" else None,
            )
        except Exception:
            llm_res = None
        if llm_res and llm_res.get("part_number") and not same_mpn(lookup_pn, llm_res["part_number"]):
            llm_res = None
            llm_fail_status = "unrecognized"
        if llm_res:
            llm_provider_label = f"Bulut AI ({cc.provider}/{cc.model})"
            llm_source_tag = f"cloud_llm_{cc.provider}"
        else:
            cc_st = getattr(cc, "last_status", None)
            if llm_fail_status == "unrecognized" or cc_st == "unrecognized":
                llm_fail_status = "unrecognized"
            elif cc_st == "timeout":
                llm_fail_status = "timeout"
            else:
                llm_fail_status = "error"

    if llm_res is None and clean_pn and not tier3_had_complete_core and not (research_mode and llm_attempted):
        local_llm = vision_client if vision_client is not None else VisionLLMClient()
        if local_llm is not None and local_llm.is_available() and hasattr(local_llm, "resolve_part_number"):
            llm_attempted = True
            try:
                llm_res = local_llm.resolve_part_number(
                    lookup_pn,
                    material_type_hint=mat_type if mat_type != "BİLİNMİYOR" else None,
                    context_hint=tier3_context or None,
                )
            except TypeError:
                llm_res = local_llm.resolve_part_number(
                    lookup_pn,
                    material_type_hint=mat_type if mat_type != "BİLİNMİYOR" else None,
                )
            except Exception:
                llm_res = None
            if llm_res and llm_res.get("part_number") and not same_mpn(lookup_pn, llm_res["part_number"]):
                llm_res = None
                llm_fail_status = "unrecognized"
            if llm_res:
                llm_provider_label = "Yerel Ollama AI"
                llm_source_tag = "local_ollama"
            else:
                loc_st = getattr(local_llm, "last_status", None)
                if loc_st == "timeout":
                    llm_fail_status = "timeout"
                elif loc_st == "connection_error":
                    llm_fail_status = "offline"
                elif loc_st == "unrecognized":
                    llm_fail_status = "unrecognized"
                else:
                    llm_fail_status = "error"

    if llm_res:
        c_mat = str(llm_res.get("material_type") or "").strip().upper()
        if c_mat and not override_mat and (mat_type == "BİLİNMİYOR" or not mat_type):
            norm_m = NORMALIZE_VLM_TYPE.get(c_mat, c_mat)
            if norm_m != "BİLİNMİYOR":
                mat_type = norm_m
        c_specs = llm_res.get("specs") or {}
        trace_list = list(res.get("llm_trace") or [])
        for k, v in c_specs.items():
            if k in ("material_type", "is_catalog", "manufacturer_code", "serial_counter", "datasheet_url"):
                continue
            if v is None or str(v).strip() == "":
                continue
            old_v = specs.get(k)
            should_upgrade_3d = (
                k == "size_inductor"
                and old_v
                and len(re.findall(r"\d+(?:\.\d+)?", str(old_v))) < 3
                and len(re.findall(r"\d+(?:\.\d+)?", str(v))) >= 3
            )
            if not old_v or should_upgrade_3d or llm_source_tag == "gemini_datasheet":
                specs[k] = v
                trace_list.append({
                    "attribute": k,
                    "regex_val": old_v,
                    "llm_val": v,
                    "final_val": v,
                    "reason": f"{llm_provider_label} katalog bilgisinden çözümledi",
                    "source": "manufacturer_datasheet" if llm_source_tag == "gemini_datasheet" else ("llm_override" if old_v else "llm_filled_empty"),
                })
        if llm_res.get("manufacturer"):
            from .providers import _normalize_mfr_name

            raw_m_val = str(llm_res["manufacturer"]).strip()
            m_val = _normalize_mfr_name(raw_m_val) or raw_m_val
            old_mfr = str(specs.get("manufacturer") or "").strip()
            old_code = specs.get("manufacturer_code") or _resolve_manufacturer_code(old_mfr, rulebook)
            new_code = _resolve_manufacturer_code(m_val, rulebook)
            skip_epcos_to_tdk = old_mfr.lower() == "epcos" and m_val.lower() == "tdk"
            if m_val and not hinted_mfr and not skip_epcos_to_tdk and (
                llm_source_tag == "gemini_datasheet" or not old_mfr or (not old_code and new_code)
            ):
                specs["manufacturer"] = m_val
                specs.pop("manufacturer_code", None)
                if new_code:
                    specs["manufacturer_code"] = new_code
                trace_list.append({
                    "attribute": "manufacturer",
                    "regex_val": old_mfr or None,
                    "llm_val": m_val,
                    "final_val": m_val,
                    "reason": f"{llm_provider_label} üreticiyi DEKA sözlüğüyle eşledi",
                    "source": "llm_override" if old_mfr else "llm_filled_empty",
                })
        if serial_counter is not None and str(serial_counter).strip():
            specs["serial_counter"] = str(serial_counter).strip()
        if datasheet_url:
            specs["datasheet_url"] = datasheet_url

        if rulebook is not None and mat_type != "BİLİNMİYOR":
            mappings, suggested_desc, suggested_code = map_specs_to_erp(rulebook, mat_type, specs)
        else:
            mappings, suggested_desc, suggested_code = [], "", ""

        rich_desc = build_rich_description(mat_type, specs, text=tier3_desc)
        mat_type_name = MATERIAL_TYPE_NAMES.get(mat_type, mat_type)
        conf_val = float(llm_res.get("confidence") or 0.0)
        if tier3_sources:
            conf_val = min(conf_val, tier3_conf)
        if tier3_is_sibling:
            conf_val = min(conf_val, 0.84)
        det_mpns = tier3_detected_mpns or list(res.get("detected_part_numbers") or [])

        res.update({
            "material_type": mat_type,
            "material_type_name": mat_type_name,
            "inferred_mounting": str(specs.get("mounting") or "").strip(),
            "confidence": round(conf_val, 2),
            "suggested_description": suggested_desc,
            "rich_description": rich_desc or suggested_desc,
            "suggested_erp_code": suggested_code,
            "erp_code": suggested_code,
            "summary_text": f"🧠 {llm_provider_label} ile çözümlendi: {mat_type_name} ({int(conf_val * 100)}% güven).",
            "analysis_method": "hybrid_llm",
            "llm_status": "active",
            "resolution_source": llm_source_tag,
            "datasheet_url": datasheet_url,
            "detected_part_numbers": det_mpns,
            "is_sibling_family": tier3_is_sibling,
            "llm_trace": trace_list,
            "llm_specs": c_specs,
            "properties": [
                {
                    "attribute_name": p.attribute_name,
                    "sort_no": p.sort_no,
                    "extracted_value": p.extracted_value,
                    "matched_erp_value": p.matched_erp_value,
                    "erp_code": p.erp_code,
                    "prefix": p.prefix,
                    "status": p.status,
                }
                for p in mappings
            ],
            "_mappings": mappings,
            "raw_specs": specs,
            "specs": specs,
        })
        if tier3_sources and llm_source_tag != "gemini_datasheet" and _should_auto_cache(
            auto_save_cache=auto_save_cache and not serial_counter,
            active_store=active_store,
            part_number=clean_pn,
            material_type=mat_type,
            material_type_override=material_type_override,
            is_catalog=bool(res.get("is_catalog")),
            specs=specs,
            erp_code=suggested_code,
            confidence=conf_val,
            mappings=mappings,
            rulebook=rulebook,
        ):
            active_store.upsert(
                part_number=clean_pn,
                material_type=mat_type,
                specs=_clean_specs_for_cache(specs, datasheet_url),
                erp_code=suggested_code,
                suggested_description=suggested_desc,
                rich_description=rich_desc or suggested_desc,
                confidence=conf_val,
                source=llm_source_tag,
                is_verified=False,
            )
        return _attach_dictionary_gaps(res)

    # Tier 4 was needed (missing critical specs or unknown part), and LLM did not resolve it:
    # NEVER leave misleading 'standby' ("Kural Motoru Yeterli") on an unresolved/incomplete part!
    res["llm_status"] = llm_fail_status if llm_attempted else "offline"

    if res.get("material_type") == "BİLİNMİYOR":
        res["summary_text"] = (
            f"⚠️ '{clean_pn}' kodu yerel hafıza, kural motoru ve distribütör kataloglarında bulunamadı "
            "(müşteri/OEM iç kodu veya standart dışı parça olabilir). "
            "PDF datasheet yükleyebilir veya aşağıdan elle tanımlayıp Golden Record olarak kaydedebilirsiniz."
        )
    return _attach_dictionary_gaps(res)


def analyze_single_datasheet(
    filename: str,
    file_bytes: bytes,
    rulebook: RuleBook,
    part_number_override: str | None = None,
    material_type_override: str | None = None,
    store: Any | None = None,
    use_cache: bool = False,
    force_refresh: bool = False,
    auto_save_cache: bool = True,
) -> DatasheetAnalysisResult:
    """Analyze a single datasheet PDF (or MPN-only query when `file_bytes` is empty) and map to DEKA ERP."""
    from .component_store import get_default_component_store

    active_store = store if store is not None else (get_default_component_store() if use_cache else None)
    effective_pn = (part_number_override or Path(filename).stem).strip()
    effective_pn = re.sub(r"\.pdf$", "", effective_pn, flags=re.I).strip()

    if not file_bytes and use_cache and effective_pn:
        res = analyze_part_number(
            effective_pn,
            material_type_override=material_type_override,
            rulebook=rulebook,
            store=active_store,
            auto_save_cache=auto_save_cache,
            force_refresh=force_refresh,
        )
        res["filename"] = filename or res.get("filename", f"{effective_pn} (MPN)")
    else:
        # Check the uploaded identity locally before using a previously approved card.
        cached = active_store.get(effective_pn) if use_cache and not force_refresh and active_store else None
        used_golden = False
        res = analyze_datasheet(
            stream_or_path=file_bytes,
            part_number=part_number_override,
            material_type_override=material_type_override,
            rulebook=rulebook,
            filename=filename,
            allow_llm=not (cached and cached.is_verified),
        )
        discovered_pn = str(res.get("part_number") or "").strip()
        if (
            use_cache
            and not force_refresh
            and active_store is not None
            and discovered_pn
            and not res.get("is_catalog")
            and not res.get("error")
        ):
            # Catalog-named PDF revealed a genuine MPN; check if a Golden Record exists for it
            stored_disc = cached if discovered_pn == effective_pn else active_store.get(discovered_pn)
            if stored_disc is not None and stored_disc.is_verified:
                res = analyze_part_number(
                    discovered_pn,
                    material_type_override=material_type_override,
                    rulebook=rulebook,
                    store=active_store,
                    auto_save_cache=False,
                    force_refresh=False,
                )
                res["filename"] = filename
                used_golden = True

        if (
            not used_golden
            and not res.get("error")
            and use_cache
            and _should_auto_cache(
                auto_save_cache=auto_save_cache,
                active_store=active_store,
                part_number=discovered_pn,
                material_type=str(res.get("material_type") or ""),
                material_type_override=material_type_override,
                is_catalog=bool(res.get("is_catalog")),
                specs=res.get("specs") or {},
                erp_code=str(res.get("suggested_erp_code") or ""),
                confidence=float(res.get("confidence", 0.0)),
                mappings=res["_mappings"],
                rulebook=rulebook,
            )
        ):
            active_store.upsert(
                part_number=discovered_pn,
                material_type=res["material_type"],
                specs=_clean_specs_for_cache(res["specs"], str(res.get("datasheet_url") or "")),
                erp_code=res["suggested_erp_code"],
                suggested_description=res["suggested_description"],
                rich_description=res["rich_description"],
                confidence=float(res["confidence"]),
                source="pdf_analysis",
                is_verified=False,
            )

    return DatasheetAnalysisResult(
        filename=res["filename"],
        part_number=res["part_number"],
        material_type=res["material_type"],
        material_type_name=res["material_type_name"],
        inferred_mounting=res["inferred_mounting"],
        confidence=res["confidence"],
        suggested_description=res["suggested_description"],
        rich_description=res["rich_description"],
        suggested_erp_code=res["suggested_erp_code"],
        properties=res["_mappings"],
        raw_specs=res["raw_specs"],
        page_count=res["page_count"],
        analyzed_pages=res["analyzed_pages"],
        summary_text=res["summary_text"],
        error=res["error"],
        is_catalog=res["is_catalog"],
        detected_part_numbers=res["detected_part_numbers"],
        analysis_method=res["analysis_method"],
        llm_status=res.get("llm_status", "standby"),
        llm_trace=res.get("llm_trace", []),
        llm_specs=res.get("llm_specs", {}),
        regex_specs=res.get("regex_specs", {}),
        is_verified=bool(res.get("is_verified", False)),
        resolution_source=str(res.get("resolution_source") or res.get("analysis_method", "")),
        datasheet_url=str(res.get("datasheet_url", "")),
        suggested_erp_template=str(res.get("suggested_erp_template") or res.get("suggested_erp_code", "")),
        dictionary_gaps=list(res.get("dictionary_gaps") or []),
        is_sibling_family=bool(res.get("is_sibling_family")),
        datasheet_research=dict(res.get("datasheet_research") or {}),
    )


def generate_datasheet_excel_report(analyses: list[DatasheetAnalysisResult], output_path: Path | str) -> None:
    """Generate a clean, formula-safe, styled Excel report with DEKA colors for datasheet analyses."""
    out_path = Path(output_path)
    wb = Workbook()
    try:
        # ── Sheet 1: Genel Özet (Summary) ──
        ws_summary = wb.active
        ws_summary.title = "Datasheet ERP Eşleme Özeti"

        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="CA130D", end_color="CA130D", fill_type="solid")  # DEKA Red
        thin_border = Border(
            left=Side(style="thin", color="CCCCCC"),
            right=Side(style="thin", color="CCCCCC"),
            top=Side(style="thin", color="CCCCCC"),
            bottom=Side(style="thin", color="CCCCCC"),
        )
        align_center = Alignment(horizontal="center", vertical="center", wrap_text=True)
        align_left = Alignment(horizontal="left", vertical="center", wrap_text=True)

        headers_summary = [
            "No",
            "Dosya Adı",
            "Part Number",
            "Malzeme Tipi",
            "Montaj (TH/SMD)",
            "Önerilen ERP Kodu",
            "Zengin Mühendislik Açıklaması",
            "Sözlük ERP Açıklaması",
            "Güven Skoru",
            "Sayfa Sayısı",
            "Eşleşen Özellik Sayısı",
            "Kaynak",
            "Onaylı",
            "Durum / Hata",
        ]
        ws_summary.append(headers_summary)
        for col_idx in range(1, len(headers_summary) + 1):
            cell = ws_summary.cell(row=1, column=col_idx)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = align_center
            cell.border = thin_border

        # ── Sheet 2: Detaylı Özellikler (Properties Breakdown) ──
        ws_details = wb.create_sheet(title="Özellik Eşleme Detayları")
        headers_details = [
            "No",
            "Dosya Adı",
            "Part Number",
            "Malzeme Tipi",
            "ERP Özellik Adı",
            "SORTNO",
            "Datasheet Değeri",
            "Eşleşen ERP Açıklaması (VALUE AÇIKLAMASI)",
            "ERP Değer Kodu (VALUE)",
            "ERP Prefix",
            "Eşleşme Durumu",
        ]
        ws_details.append(headers_details)
        for col_idx in range(1, len(headers_details) + 1):
            cell = ws_details.cell(row=1, column=col_idx)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = align_center
            cell.border = thin_border

        # Fill data
        for idx, item in enumerate(analyses, start=1):
            matched_count = len(
                [p for p in item.properties if p.status in ("TAM EŞLEŞTİ", "YAKIN EŞLEŞTİ")]
            )
            status_note = item.erp_status
            ws_summary.append([
                idx,
                _sanitize_excel_cell(item.filename),
                _sanitize_excel_cell(item.part_number),
                _sanitize_excel_cell(item.material_type_name),
                _sanitize_excel_cell(item.inferred_mounting),
                _sanitize_excel_cell(item.suggested_erp_code),
                _sanitize_excel_cell(item.rich_description or item.suggested_description),
                _sanitize_excel_cell(item.suggested_description),
                f"{int((item.confidence or 0.0) * 100)}%",
                item.page_count,
                matched_count,
                _sanitize_excel_cell(item.resolution_source or item.analysis_method),
                "Evet" if item.is_verified else "Hayır",
                _sanitize_excel_cell(status_note),
            ])
            s_row = ws_summary.max_row
            for col_idx in range(1, len(headers_summary) + 1):
                cell = ws_summary.cell(row=s_row, column=col_idx)
                cell.border = thin_border
                cell.alignment = (
                    align_center if col_idx in (1, 4, 5, 9, 10, 11, 12, 13) else align_left
                )

            # Details rows
            for p in item.properties:
                ws_details.append([
                    idx,
                    _sanitize_excel_cell(item.filename),
                    _sanitize_excel_cell(item.part_number),
                    _sanitize_excel_cell(item.material_type),
                    _sanitize_excel_cell(p.attribute_name),
                    p.sort_no,
                    _sanitize_excel_cell(p.extracted_value),
                    _sanitize_excel_cell(p.matched_erp_value),
                    _sanitize_excel_cell(p.erp_code),
                    _sanitize_excel_cell(p.prefix),
                    _sanitize_excel_cell(p.status),
                ])
                d_row = ws_details.max_row
                for col_idx in range(1, len(headers_details) + 1):
                    cell = ws_details.cell(row=d_row, column=col_idx)
                    cell.border = thin_border
                    cell.alignment = (
                        align_center if col_idx in (1, 4, 6, 9, 10, 11) else align_left
                    )

        sheets = [ws_summary, ws_details]
        if any(item.datasheet_research for item in analyses):
            ws_sources = wb.create_sheet(title="Üretici Datasheet Kanıtları")
            ws_sources.append(["Part Number", "Durum", "Model", "PDF URL", "Özellik", "Değer", "Sayfa", "Kanıt"])
            for item in analyses:
                research = item.datasheet_research
                if not research:
                    continue
                evidence = research.get("evidence") or {"": {}}
                for attribute, field_evidence in evidence.items():
                    ws_sources.append([
                        _sanitize_excel_cell(item.part_number),
                        _sanitize_excel_cell(research.get("status", "")),
                        _sanitize_excel_cell(research.get("model", "")),
                        _sanitize_excel_cell(research.get("datasheet_url", "")),
                        _sanitize_excel_cell(attribute),
                        _sanitize_excel_cell(field_evidence.get("value", "")),
                        field_evidence.get("page"),
                        _sanitize_excel_cell(field_evidence.get("quote", "")),
                    ])
            for cell in ws_sources[1]:
                cell.font = header_font
                cell.fill = header_fill
            sheets.append(ws_sources)

        # Auto column width
        for ws in sheets:
            for col in ws.columns:
                max_len = max(len(str(cell.value or "")) for cell in col)
                col_letter = col[0].column_letter
                ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 60)

        out_path.parent.mkdir(parents=True, exist_ok=True)
        wb.save(out_path)
    finally:
        wb.close()

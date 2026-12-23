"""Local web interface for three-workbook BOM comparison & 4-Tier Datasheet ERP Engine."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import tempfile
from threading import Lock
import csv
import io
import json
import re
from typing import Any
from uuid import uuid4
from zipfile import BadZipFile

_PROJECT_ROOT = Path(__file__).resolve().parents[2]
_ENV_FILE_PATH = _PROJECT_ROOT / ".env"

try:
    from dotenv import load_dotenv
    load_dotenv(_ENV_FILE_PATH, override=False)
except ImportError:
    pass

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from openpyxl import Workbook
from openpyxl.utils.exceptions import InvalidFileException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from bom_enricher.comparison import RuleBook, compare_workbooks, load_rulebook
from bom_enricher.component_store import get_default_component_store
from bom_enricher.providers import CloudLLMClient, DigiKeyProvider, JLCPCBCatalogProvider, MouserProvider

try:
    from bom_enricher.datasheet_analyzer import (
        analyze_single_datasheet,
        generate_datasheet_excel_report,
        get_default_rulebook,
    )
    from bom_enricher.vision_llm import VisionLLMClient
    from bom_enricher.vision_client import ensure_local_ollama_running, find_local_ollama_executable
except ImportError:
    analyze_single_datasheet = None  # type: ignore[assignment]
    generate_datasheet_excel_report = None  # type: ignore[assignment]
    get_default_rulebook = None  # type: ignore[assignment]
    VisionLLMClient = None  # type: ignore[assignment]
    ensure_local_ollama_running = None  # type: ignore[assignment]
    find_local_ollama_executable = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

_MAX_UPLOAD_BYTES = 20 * 1024 * 1024
_MAX_PDF_FILES = 25
_MAX_BATCH_MPNS = 50
_MAX_JOBS = 100
_RESULT_TTL = timedelta(hours=2)
_STATIC_DIR = Path(__file__).with_name("static")
DEFAULT_RULES_PATH = Path(__file__).resolve().parents[2] / "data" / "rules.xlsx"
_jobs: dict[str, tuple[Path, datetime, tempfile.TemporaryDirectory]] = {}
_jobs_lock = Lock()

_WINDOWS_RESERVED_NAMES = frozenset({
    "CON", "PRN", "AUX", "NUL",
    "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7", "COM8", "COM9",
    "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
})


class VerifyComponentRequest(BaseModel):
    part_number: str = Field(..., min_length=1, max_length=200)
    material_type: str = Field(..., min_length=1, max_length=40)
    specs: dict[str, Any] = Field(default_factory=dict)
    serial_counter: str | None = Field(default=None, max_length=40)
    notes: str = Field(default="", max_length=2000)


def _safe_cleanup(directory: tempfile.TemporaryDirectory | None) -> None:
    if directory is None:
        return
    try:
        directory.cleanup()
    except (PermissionError, OSError):
        pass


def _sanitize_path_segment(segment: str) -> str:
    """Sanitize a filename/folder segment so it cannot traverse directories or use Windows drives/devices."""
    cleaned = re.sub(r"^[A-Za-z]:", "", (segment or "").strip())
    cleaned = re.sub(r"[^A-Za-z0-9._\-\u00c0-\u024f\u011e\u011f\u0130\u0131\u015e\u015f ]+", "_", cleaned)
    cleaned = cleaned.strip(" ._")
    if not cleaned or cleaned in (".", ".."):
        return ""
    if cleaned.upper().split(".", 1)[0] in _WINDOWS_RESERVED_NAMES:
        cleaned = f"file_{cleaned}"
    return cleaned[:100]


def _safe_join_in_dir(base_dir: Path, filename: str) -> Path:
    """Resolve *filename* strictly inside *base_dir* or raise HTTPException(400)."""
    safe_name = _sanitize_path_segment(Path(filename.replace("\\", "/")).name) or f"upload_{uuid4().hex[:8]}"
    base_resolved = base_dir.resolve()
    candidate = (base_resolved / safe_name).resolve()
    try:
        if not candidate.is_relative_to(base_resolved):
            raise HTTPException(status_code=400, detail="Geçersiz dosya yolu.")
    except AttributeError:
        if str(base_resolved) not in str(candidate.parents):
            raise HTTPException(status_code=400, detail="Geçersiz dosya yolu.")
    return candidate


def _split_mpn_batch(raw_text: str) -> list[str]:
    """Split a multi-MPN input by newlines/semicolons/pipes and commas outside parentheses.

    Preserves internal commas inside parentheses like ``TLP293(BL-TPL,E)`` and short numeric
    reel suffixes like ``BAS16,215`` while splitting comma-separated lists such as
    ``RC0603FR-0710KL, 1N4148W``.
    """
    if not raw_text or not raw_text.strip():
        return []
    tokens: list[str] = []
    buf: list[str] = []
    paren_depth = 0
    i = 0
    n = len(raw_text)
    while i < n:
        ch = raw_text[i]
        if ch in "([":
            paren_depth += 1
            buf.append(ch)
        elif ch in ")]":
            paren_depth = max(0, paren_depth - 1)
            buf.append(ch)
        elif ch in "\r\n;|":
            item = "".join(buf).strip()
            if item:
                tokens.append(item)
            buf = []
            paren_depth = 0
        elif ch == "," and paren_depth == 0:
            rest = raw_text[i + 1 :]
            # Split if followed by whitespace, OR if the next comma-free token looks like a distinct MPN
            next_seg_m = re.match(r"^\s*([^\r\n;|,]+)", rest)
            next_seg = next_seg_m.group(1).strip() if next_seg_m else ""
            has_leading_space = bool(rest) and rest[0].isspace()
            looks_like_mpn = (len(next_seg) >= 4 and bool(re.search(r"[A-Za-z]", next_seg))) or len(next_seg) >= 5
            if has_leading_space or looks_like_mpn:
                item = "".join(buf).strip()
                if item:
                    tokens.append(item)
                buf = []
            else:
                buf.append(ch)
        else:
            buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        tokens.append(tail)
    return tokens


def _convert_csv_to_xlsx(content: bytes, dest_path: Path) -> None:
    text = None
    for enc in ("utf-8-sig", "utf-8", "cp1254", "iso-8859-9", "latin-1"):
        try:
            text = content.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = content.decode("utf-8", errors="replace")

    sample = text[:4096]
    delimiter = ","
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
        delimiter = dialect.delimiter
    except Exception:
        semis = sample.count(";")
        commas = sample.count(",")
        tabs = sample.count("\t")
        if semis > commas and semis > tabs:
            delimiter = ";"
        elif tabs > commas and tabs > semis:
            delimiter = "\t"
        else:
            delimiter = ","

    wb = Workbook()
    try:
        ws = wb.active
        ws.title = "BOM"
        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        for row in reader:
            ws.append(row)
        wb.save(dest_path)
    finally:
        wb.close()


app = FastAPI(
    title="DEKA BOM Karşılaştırma",
    description="Müşteri BOM, ERP ve malzeme sözlüğü dosyalarını karşılaştırma ve Datasheet ERP eşleştirme servisi.",
    version="0.3.0",
)


@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


app.mount("/static", StaticFiles(directory=_STATIC_DIR), name="static")


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def index() -> HTMLResponse:
    return HTMLResponse(
        (_STATIC_DIR / "index.html").read_text(encoding="utf-8"),
        headers={"Cache-Control": "no-store, no-cache, must-revalidate, max-age=0"},
    )


@app.get("/api/health", tags=["system"])
def health() -> dict[str, str]:
    return {"status": "ok", "service": "bom-comparison"}


@app.get("/api/health/llm", tags=["Health"])
def get_llm_health() -> dict[str, object]:
    is_online = False
    text_model = "llama3.2:3b"
    vision_model = "moondream:latest"
    host = "http://127.0.0.1:11434"
    if VisionLLMClient is not None:
        vlm = VisionLLMClient()
        raw_host = getattr(vlm, "base_url", None)
        if isinstance(raw_host, str) and raw_host.strip():
            host = raw_host
        is_online = bool(vlm.is_available())
        if is_online:
            resolve_t = getattr(vlm, "_resolve_text_model", None)
            resolve_v = getattr(vlm, "_resolve_model", None)
            t_mod = resolve_t() if callable(resolve_t) else None
            v_mod = resolve_v() if callable(resolve_v) else None
            if isinstance(t_mod, str) and t_mod.strip():
                text_model = t_mod
            if isinstance(v_mod, str) and v_mod.strip():
                vision_model = v_mod

    cc = CloudLLMClient()
    return {
        "status": "online" if is_online else "offline",
        "datasheet_enabled": analyze_single_datasheet is not None,
        "text_model": text_model,
        "vision_model": vision_model,
        "host": host,
        "cloud_llm": {
            "configured": cc.is_available(),
            "provider": cc.provider,
            "model": cc.model,
        },
    }


@app.post("/api/compare", tags=["BOM"])
async def compare_uploads(
    customer_files: list[UploadFile] = File(default=[]),
    customer_file: UploadFile | None = File(None),
    erp_file: UploadFile = File(...),
    rules_file: UploadFile | None = File(None),
) -> dict[str, object]:
    all_customer_uploads: list[UploadFile] = []
    if customer_file is not None and getattr(customer_file, "filename", None):
        all_customer_uploads.append(customer_file)
    for u in customer_files:
        if getattr(u, "filename", None):
            all_customer_uploads.append(u)

    if not all_customer_uploads:
        raise HTTPException(status_code=400, detail="customer: en az bir müşteri BOM dosyası yükleyin.")
    if len(all_customer_uploads) > _MAX_PDF_FILES:
        raise HTTPException(status_code=400, detail=f"Tek seferde en fazla {_MAX_PDF_FILES} müşteri BOM dosyası yükleyebilirsiniz.")

    job_dir = tempfile.TemporaryDirectory(prefix="bom-comparison-")
    job_base = Path(job_dir.name)
    customer_paths: list[Path] = []
    paths: dict[str, Path | None] = {}
    try:
        raw_names = [(u.filename or "").replace("\\", "/").strip("/") for u in all_customer_uploads]
        base_names = [Path(rn).name for rn in raw_names]
        has_duplicate_basenames = len(base_names) != len(set(base_names))

        for index, upload in enumerate(all_customer_uploads, start=1):
            raw_fn = (upload.filename or "").replace("\\", "/").strip("/")
            raw_parts = [p for p in raw_fn.split("/") if p]
            base_name = raw_parts[-1] if raw_parts else f"customer_{index}.xlsx"
            path_obj = Path(base_name)
            suffix = path_obj.suffix.casefold()
            if suffix not in (".xlsx", ".csv"):
                raise HTTPException(status_code=400, detail="customer: yalnızca .xlsx veya .csv dosyası yükleyin.")
            content = await upload.read(_MAX_UPLOAD_BYTES + 1)
            if not content:
                raise HTTPException(status_code=400, detail="customer: seçilen dosya boş.")
            if len(content) > _MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="customer: dosya 20 MB sınırını aşıyor.")
            if content.startswith(b"\xd0\xcf\x11\xe0"):
                raise HTTPException(
                    status_code=422,
                    detail=f"'{base_name}': Dosya şifre korumalı veya eski Excel (.xls) formatında. Lütfen dosyayı Excel ile açıp modern '.xlsx' formatında kaydederek tekrar yükleyin.",
                )

            safe_parents = [_sanitize_path_segment(p) for p in raw_parts[:-1]]
            safe_parents = [p for p in safe_parents if p]
            subfolder_prefix = "_".join(safe_parents)
            safe_stem = _sanitize_path_segment(path_obj.stem) or f"bom_{index}"
            if (has_duplicate_basenames or (job_base / f"{safe_stem}.xlsx").exists()) and subfolder_prefix:
                target_stem = f"{subfolder_prefix}_{safe_stem}"
            else:
                target_stem = safe_stem

            c_path = _safe_join_in_dir(job_base, f"{target_stem}.xlsx")
            if c_path.exists():
                alt_name = (
                    f"{subfolder_prefix}_{index}_{safe_stem}.xlsx"
                    if subfolder_prefix
                    else f"{index}_{target_stem}.xlsx"
                )
                c_path = _safe_join_in_dir(job_base, alt_name)

            if suffix == ".csv":
                await run_in_threadpool(_convert_csv_to_xlsx, content, c_path)
            else:
                c_path.write_bytes(content)
            customer_paths.append(c_path)

        other_uploads: dict[str, UploadFile] = {"erp": erp_file}
        if rules_file is not None and getattr(rules_file, "filename", None):
            other_uploads["rules"] = rules_file

        for role, upload in other_uploads.items():
            raw_fn = (upload.filename or "").replace("\\", "/").strip("/")
            base_name = Path(raw_fn).name
            suffix = Path(base_name).suffix.casefold()
            allowed = (".xlsx",) if role == "rules" else (".xlsx", ".csv")
            if suffix not in allowed:
                allowed_str = "yalnızca .xlsx" if role == "rules" else "yalnızca .xlsx veya .csv"
                raise HTTPException(status_code=400, detail=f"{role}: {allowed_str} dosyası yükleyin.")
            content = await upload.read(_MAX_UPLOAD_BYTES + 1)
            if not content:
                raise HTTPException(status_code=400, detail=f"{role}: seçilen dosya boş.")
            if len(content) > _MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail=f"{role}: dosya 20 MB sınırını aşıyor.")
            if content.startswith(b"\xd0\xcf\x11\xe0"):
                raise HTTPException(
                    status_code=422,
                    detail=f"'{base_name}': Dosya şifre korumalı veya eski Excel (.xls) formatında. Lütfen dosyayı Excel ile açıp modern '.xlsx' formatında kaydederek tekrar yükleyin.",
                )
            path = _safe_join_in_dir(job_base, f"{role}.xlsx")
            if suffix == ".csv":
                await run_in_threadpool(_convert_csv_to_xlsx, content, path)
            else:
                path.write_bytes(content)
            paths[role] = path

        if "rules" not in paths:
            paths["rules"] = None

        output_path = job_base / "Hata_ve_Kiyaslama_Raporu.xlsx"
        result = await run_in_threadpool(
            compare_workbooks, customer_paths, paths["erp"], paths.get("rules"), output_path
        )

        # Clean up uploaded inputs now that the report workbook is written
        for tmp_in in [*customer_paths, paths.get("erp"), paths.get("rules")]:
            if tmp_in is not None and tmp_in != output_path:
                try:
                    tmp_in.unlink(missing_ok=True)
                except OSError:
                    pass
    except HTTPException:
        _safe_cleanup(job_dir)
        raise
    except (BadZipFile, InvalidFileException, ValueError, RuntimeError) as error:
        _safe_cleanup(job_dir)
        logger.warning("BOM comparison validation error: %s", error)
        raise HTTPException(status_code=422, detail=str(error)) from error
    except Exception as error:
        _safe_cleanup(job_dir)
        logger.exception("Unexpected error during BOM comparison")
        raise HTTPException(status_code=422, detail="Dosya işlenirken beklenmeyen bir hata oluştu.") from error
    finally:
        for upload in all_customer_uploads:
            await upload.close()
        await erp_file.close()
        if rules_file is not None:
            await rules_file.close()

    result_id = uuid4().hex
    _store_result(result_id, output_path, job_dir)
    status_counts: dict[str, int] = {}
    error_count = sum(1 for row in result.rows if row.get("Durum") == "HATA")
    info_count = sum(
        1 for row in result.rows
        if row.get("Durum") == "UYARI" and ("Montaj Dışı" in row.get("Hata/Uyarı Durumu", "") or "ERP'ye Girilmez" in row.get("Hata/Uyarı Durumu", ""))
    )
    warning_count = sum(
        1 for row in result.rows
        if row.get("Durum") == "UYARI" and not ("Montaj Dışı" in row.get("Hata/Uyarı Durumu", "") or "ERP'ye Girilmez" in row.get("Hata/Uyarı Durumu", ""))
    )
    clean_count = sum(1 for row in result.rows if row.get("Durum") == "UYGUN")

    for row in result.rows:
        issue_text = row.get("Hata/Uyarı Durumu", "")
        if issue_text:
            for issue in issue_text.split("; "):
                if issue:
                    status_counts[issue] = status_counts.get(issue, 0) + 1
    return {
        "result_id": result_id,
        "row_count": len(result.rows),
        "total_part_count": result.total_part_count,
        "error_count": error_count,
        "warning_count": warning_count,
        "info_count": info_count,
        "clean_count": clean_count,
        "issue_count": sum(status_counts.values()),
        "status_counts": status_counts,
        "rows": result.rows[:500],
        "preview_limited": len(result.rows) > 500,
        "download_url": f"/api/results/{result_id}/workbook",
    }


@app.post("/api/datasheet-analyze", tags=["Datasheet"])
async def analyze_datasheets(
    datasheet_files: list[UploadFile] = File(default=[]),
    pdf_files: list[UploadFile] = File(default=[]),
    file: UploadFile | None = File(None),
    datasheet_file: UploadFile | None = File(None),
    rules_file: UploadFile | None = File(None),
    part_numbers_json: str | None = Form(None),
    material_types_json: str | None = Form(None),
    part_number: str | None = Form(None),
    material_type: str | None = Form(None),
    force_refresh: bool = Form(False),
) -> dict[str, object]:
    if analyze_single_datasheet is None or generate_datasheet_excel_report is None:
        raise HTTPException(status_code=501, detail="Datasheet analiz modülü bu dalda devre dışıdır.")

    all_uploads_to_close: list[UploadFile] = []
    all_datasheet_uploads: list[UploadFile] = []
    for single in (file, datasheet_file):
        if single is not None:
            all_uploads_to_close.append(single)
            if getattr(single, "filename", None):
                all_datasheet_uploads.append(single)
    for u in (*datasheet_files, *pdf_files):
        all_uploads_to_close.append(u)
        if getattr(u, "filename", None):
            all_datasheet_uploads.append(u)

    if not all_datasheet_uploads and not (part_number and part_number.strip()):
        for u in all_uploads_to_close:
            await u.close()
        if rules_file is not None:
            await rules_file.close()
        raise HTTPException(status_code=400, detail="En az bir PDF datasheet dosyası yükleyin veya Ürün Kodu (MPN) girin.")

    if len(all_datasheet_uploads) > _MAX_PDF_FILES:
        for u in all_uploads_to_close:
            await u.close()
        if rules_file is not None:
            await rules_file.close()
        raise HTTPException(status_code=400, detail=f"Tek seferde en fazla {_MAX_PDF_FILES} PDF datasheet yükleyebilirsiniz.")

    job_dir = tempfile.TemporaryDirectory(prefix="datasheet-analysis-")
    job_base = Path(job_dir.name)
    try:
        # Load rules
        custom_rules_used = False
        if rules_file is not None and getattr(rules_file, "filename", None):
            custom_rules_used = True
            filename = Path((rules_file.filename or "").replace("\\", "/")).name
            if Path(filename).suffix.casefold() != ".xlsx":
                raise HTTPException(status_code=400, detail="Kurallar dosyası yalnızca .xlsx olmalıdır.")
            content = await rules_file.read(_MAX_UPLOAD_BYTES + 1)
            if not content:
                raise HTTPException(status_code=400, detail="Kurallar dosyası boş.")
            if len(content) > _MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="Kurallar dosyası 20 MB sınırını aşıyor.")
            if content.startswith(b"\xd0\xcf\x11\xe0"):
                raise HTTPException(
                    status_code=422,
                    detail=f"'{filename}': Dosya şifre korumalı veya eski Excel (.xls) formatında. Lütfen dosyayı Excel ile açıp modern '.xlsx' formatında kaydederek tekrar yükleyin.",
                )
            rules_path = job_base / "rules.xlsx"
            rules_path.write_bytes(content)
            try:
                rulebook = await run_in_threadpool(load_rulebook, rules_path, use_cache=False)
            except ValueError as ve:
                raise HTTPException(
                    status_code=400,
                    detail=f"Seçtiğiniz '{filename}' kural dosyasında 'BİRLEŞTİRİLMİŞ' sayfası bulunamadı. Lütfen DEKA Malzeme_Tipleri.xlsx kural dosyasını yükleyin veya sistemdeki varsayılan kuralları kullanmak için kural dosyası alanını boş bırakın.",
                ) from ve
            finally:
                try:
                    rules_path.unlink(missing_ok=True)
                except OSError:
                    pass
        elif DEFAULT_RULES_PATH.exists():
            rulebook = await run_in_threadpool(lambda: get_default_rulebook() or RuleBook())
        else:
            rulebook = RuleBook()

        # Parse and strictly validate JSON override dicts
        pn_overrides: dict[str, str] = {}
        if part_numbers_json:
            try:
                parsed_pn = json.loads(part_numbers_json)
            except Exception as exc:
                raise HTTPException(status_code=400, detail="part_numbers_json geçerli bir JSON nesnesi olmalıdır.") from exc
            if not isinstance(parsed_pn, dict):
                raise HTTPException(status_code=400, detail="part_numbers_json bir JSON sözlüğü (object) olmalıdır.")
            pn_overrides = {
                str(k): str(v).strip()
                for k, v in parsed_pn.items()
                if v is not None and str(v).strip()
            }

        mat_overrides: dict[str, str] = {}
        if material_types_json:
            try:
                parsed_mat = json.loads(material_types_json)
            except Exception as exc:
                raise HTTPException(status_code=400, detail="material_types_json geçerli bir JSON nesnesi olmalıdır.") from exc
            if not isinstance(parsed_mat, dict):
                raise HTTPException(status_code=400, detail="material_types_json bir JSON sözlüğü (object) olmalıdır.")
            mat_overrides = {
                str(k): str(v).strip()
                for k, v in parsed_mat.items()
                if v is not None and str(v).strip()
            }

        auto_save = not custom_rules_used
        analyses = []

        if all_datasheet_uploads:
            for upload in all_datasheet_uploads:
                fname = Path((upload.filename or "").replace("\\", "/")).name
                if not fname:
                    continue
                if Path(fname).suffix.casefold() != ".pdf":
                    raise HTTPException(status_code=400, detail=f"'{fname}': Yalnızca PDF dosyası yükleyebilirsiniz.")
                pdf_bytes = await upload.read(_MAX_UPLOAD_BYTES + 1)
                if not pdf_bytes:
                    raise HTTPException(status_code=400, detail=f"'{fname}': PDF dosyası boş.")
                if len(pdf_bytes) > _MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail=f"'{fname}': PDF dosyası 20 MB sınırını aşıyor.")
                if not pdf_bytes.lstrip()[:5] == b"%PDF-":
                    raise HTTPException(
                        status_code=400,
                        detail=f"'{fname}': Geçersiz PDF dosyası (PDF başlığı bulunamadı).",
                    )
                pn_override = pn_overrides.get(fname) or (
                    part_number.strip()
                    if (len(all_datasheet_uploads) == 1 and part_number and part_number.strip())
                    else None
                )
                mat_override = mat_overrides.get(fname) or (
                    material_type.strip() if material_type and material_type.strip() else None
                )
                res = await run_in_threadpool(
                    analyze_single_datasheet,
                    fname,
                    pdf_bytes,
                    rulebook,
                    part_number_override=pn_override,
                    material_type_override=mat_override,
                    use_cache=True,
                    force_refresh=bool(force_refresh),
                    auto_save_cache=auto_save,
                )
                analyses.append(res)
        elif part_number and part_number.strip():
            # MPN-Only Mode (4-Tier Waterfall without PDF upload)
            raw_lines = _split_mpn_batch(part_number.strip())
            if len(raw_lines) > _MAX_BATCH_MPNS:
                raise HTTPException(
                    status_code=400,
                    detail=f"Tek seferde en fazla {_MAX_BATCH_MPNS} parça kodu (MPN) sorgulayabilirsiniz.",
                )
            mat_override = material_type.strip() if material_type and material_type.strip() else None
            for mpn_item in raw_lines:
                res = await run_in_threadpool(
                    analyze_single_datasheet,
                    f"{mpn_item}.pdf",
                    b"",
                    rulebook,
                    part_number_override=mpn_item,
                    material_type_override=mat_override,
                    use_cache=True,
                    force_refresh=bool(force_refresh),
                    auto_save_cache=auto_save,
                )
                analyses.append(res)

        if not analyses:
            raise HTTPException(status_code=400, detail="Geçerli bir PDF dosyası veya ürün kodu işlenemedi.")

        # Generate Excel report
        report_path = job_base / "Datasheet_ERP_Esleme_Raporu.xlsx"
        await run_in_threadpool(generate_datasheet_excel_report, analyses, report_path)

        result_id = uuid4().hex
        _store_result(result_id, report_path, job_dir)

        primary = analyses[0].to_dict() if analyses else {}
        dl_url = f"/api/results/{result_id}/workbook"
        return {
            **primary,
            "result_id": result_id,
            "count": len(analyses),
            "total_count": len(analyses),
            "analyses": [a.to_dict() for a in analyses],
            "download_url": dl_url,
            "report_download_url": f"/api/datasheet-report/{result_id}",
            "analysis_method": primary.get("analysis_method", "deterministic_text"),
            "material_type": primary.get("material_type", ""),
            "part_number": primary.get("part_number", ""),
        }
    except HTTPException:
        _safe_cleanup(job_dir)
        raise
    except Exception as exc:
        _safe_cleanup(job_dir)
        logger.exception("Unexpected error during datasheet analysis")
        raise HTTPException(status_code=422, detail="Datasheet analizi sırasında beklenmeyen bir hata oluştu.") from exc
    finally:
        for upload in all_uploads_to_close:
            await upload.close()
        if rules_file is not None:
            await rules_file.close()


@app.get("/api/results/{result_id}/workbook", tags=["BOM"], include_in_schema=False)
@app.get("/api/datasheet-report/{result_id}", tags=["Datasheet"], include_in_schema=False)
def download_result(result_id: str) -> FileResponse:
    now = datetime.now(timezone.utc)
    with _jobs_lock:
        job = _jobs.get(result_id)
        if job is not None and now - job[1] > _RESULT_TTL:
            _, _, owner = _jobs.pop(result_id)
            _safe_cleanup(owner)
            job = None
    if job is None or not job[0].is_file():
        raise HTTPException(status_code=404, detail="Rapor bulunamadı veya indirme süresi doldu.")
    return FileResponse(
        job[0],
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=job[0].name,
    )


@app.get("/api/system/status", tags=["System"])
def get_system_status() -> dict[str, Any]:
    """Return live status of the 4-Tier Component Resolution Engine and SQLite Memory Store."""
    store = get_default_component_store()
    dk = DigiKeyProvider()
    ms = MouserProvider()
    jlc = JLCPCBCatalogProvider()
    cc = CloudLLMClient()
    ollama_ok = False
    ollama_url = "http://127.0.0.1:11434"
    ollama_text_model = ""
    ollama_vision_model = ""
    if VisionLLMClient is not None:
        vlm = VisionLLMClient()
        raw_url = getattr(vlm, "base_url", None)
        if isinstance(raw_url, str) and raw_url.strip():
            ollama_url = raw_url
        ollama_ok = bool(vlm.is_available())
        if ollama_ok:
            rt = getattr(vlm, "_resolve_text_model", None)
            rv = getattr(vlm, "_resolve_model", None)
            t_m = rt() if callable(rt) else None
            v_m = rv() if callable(rv) else None
            ollama_text_model = t_m if isinstance(t_m, str) else ""
            ollama_vision_model = v_m if isinstance(v_m, str) else ""

    return {
        "memory_db": store.stats(),
        "mpn_decoder": {
            "active": True,
            "description": "Deterministik MPN Kod Çözücü & DEKA Katalog Kuralları",
        },
        "distributor_apis": {
            "digikey": {"configured": dk.is_configured()},
            "mouser": {"configured": ms.is_configured()},
            "jlcpcb": {"configured": jlc.is_configured()},
            "public_web": {"configured": True},
        },
        "ai_engines": {
            "cloud_llm": {
                "configured": cc.is_available(),
                "provider": cc.provider,
                "model": cc.model,
            },
            "local_ollama": {
                "available": ollama_ok,
                "installed": bool(find_local_ollama_executable()) if callable(find_local_ollama_executable) else False,
                "base_url": ollama_url,
                "text_model": ollama_text_model,
                "vision_model": ollama_vision_model,
            },
        },
    }


@app.get("/api/components", tags=["Component Library"])
def list_components(
    q: str = "",
    material_type: str = "",
    verified_only: bool = False,
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    """Search and list components stored in the DEKA SQLite Component Memory."""
    store = get_default_component_store()
    items = store.search(query=q, material_type=material_type, verified_only=verified_only, limit=limit)
    return {
        "items": [item.to_dict() for item in items],
        "stats": store.stats(),
    }


@app.post("/api/components/verify", tags=["Component Library"])
def verify_and_save_component(payload: VerifyComponentRequest) -> dict[str, Any]:
    """Verify/edit component specifications, compute exact DEKA ERP code, and persist as a Golden Record."""
    if get_default_rulebook is None:
        raise HTTPException(status_code=501, detail="Datasheet analiz modülü bu dalda devre dışıdır.")

    part_number = payload.part_number.strip()
    if not part_number:
        raise HTTPException(status_code=400, detail="Ürün kodu (part_number) zorunludur.")

    material_type = payload.material_type.strip().upper()
    if not material_type or material_type in ("BİLİNMİYOR", "BILINMIYOR", "AUTO"):
        raise HTTPException(status_code=400, detail="Geçerli bir malzeme tipi seçilmelidir.")

    clean_specs: dict[str, str] = {}
    for k, v in (payload.specs or {}).items():
        if v is None or isinstance(v, (dict, list)):
            continue
        s_v = str(v).strip()
        if s_v:
            clean_specs[str(k).strip()] = s_v

    serial_counter = (payload.serial_counter or "").strip() or None
    notes = (payload.notes or "").strip()

    rulebook = get_default_rulebook()
    store = get_default_component_store()
    try:
        saved = store.verify_and_save(
            part_number=part_number,
            material_type=material_type,
            specs=clean_specs,
            rulebook=rulebook,
            serial_counter=serial_counter,
            notes=notes,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "component": saved,
        "stats": store.stats(),
    }


@app.delete("/api/components", tags=["Component Library"])
def delete_component_by_query(
    part_number: str = Query(..., min_length=1, description="Silinecek ürün kodu (MPN)"),
) -> dict[str, Any]:
    """Delete a component by query parameter (safely supports MPNs containing slashes like LM358/NOPB)."""
    store = get_default_component_store()
    deleted = store.delete(part_number)
    if not deleted:
        raise HTTPException(status_code=404, detail=f"'{part_number}' hafızada bulunamadı.")
    return {
        "deleted": True,
        "stats": store.stats(),
    }


@app.delete("/api/components/{part_number:path}", tags=["Component Library"])
def delete_component(part_number: str) -> dict[str, Any]:
    """Delete a component from the DEKA Component Memory."""
    store = get_default_component_store()
    deleted = store.delete(part_number)
    return {
        "deleted": deleted,
        "stats": store.stats(),
    }


@app.get("/download/master", tags=["BOM"])
def download_master_report() -> FileResponse:
    report_file = Path(__file__).resolve().parents[2] / "reports" / "MASTER_ORTAK_RAPOR.xlsx"
    if not report_file.exists():
        raise HTTPException(status_code=404, detail="Rapor dosyası bulunamadı.")
    return FileResponse(
        report_file,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename="MASTER_ORTAK_RAPOR.xlsx",
    )


def _store_result(
    result_id: str, output_path: Path, directory: tempfile.TemporaryDirectory
) -> None:
    now = datetime.now(timezone.utc)
    with _jobs_lock:
        expired = [job_id for job_id, (_, created, _) in _jobs.items() if now - created > _RESULT_TTL]
        for job_id in expired:
            _, _, owner = _jobs.pop(job_id)
            _safe_cleanup(owner)
        while len(_jobs) >= _MAX_JOBS:
            oldest_id = min(_jobs.items(), key=lambda item: item[1][1])[0]
            _, _, owner = _jobs.pop(oldest_id)
            _safe_cleanup(owner)
        _jobs[result_id] = (output_path, now, directory)


if __name__ == "__main__":
    import uvicorn

    if callable(ensure_local_ollama_running):
        try:
            ensure_local_ollama_running(wait_seconds=3.0)
        except Exception:
            pass

    uvicorn.run("bom_enricher.web:app", host="127.0.0.1", port=8000, reload=True)

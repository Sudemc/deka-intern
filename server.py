from __future__ import annotations

import base64
import ast
import array
import gc
import gzip
import json
try:
    import orjson
except ImportError:
    orjson = None
import math
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import socket
import struct
import sys
import threading
import time
import uuid
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime
from io import BytesIO, StringIO
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse


ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
JOBS = ROOT / "jobs_alpha36"
AR_ASSETS = JOBS / "ar"
MODEL_ASSETS = JOBS / "models"
SYSTEM_TEST_ROOT = ROOT / "test_runs"
SERVER_PORT = int(os.environ.get("PORT", "8090"))
BIND_HOST = os.environ.get("ARDENIX_HOST", "127.0.0.1").strip() or "127.0.0.1"
CLOUD_MODE = os.environ.get("ARDENIX_CLOUD_MODE", "").strip().lower() in {"1", "true", "yes", "on"}
ALLOW_DESKTOP_SAVE = (not CLOUD_MODE) and (BIND_HOST in {"127.0.0.1", "localhost", "::1"}) and (
    os.environ.get("ARDENIX_ALLOW_DESKTOP_SAVE", "1").strip().lower() in {"1", "true", "yes", "on"}
)
ENABLE_SYSTEM_TEST = (not CLOUD_MODE) and (
    os.environ.get("ARDENIX_ENABLE_SYSTEM_TEST", "1").strip().lower() in {"1", "true", "yes", "on"}
)
ALLOWED_ORIGINS = frozenset(
    o.strip().rstrip("/")
    for o in os.environ.get("ARDENIX_ALLOWED_ORIGINS", "").split(",")
    if o.strip()
)
def _normalize_base_path(raw: str) -> str:
    val = (raw or "").strip()
    if not val or val == "/":
        return ""
    if not val.startswith("/"):
        val = "/" + val
    val = val.rstrip("/")
    if not re.fullmatch(r"/[A-Za-z0-9._/-]+", val) or ".." in val:
        return ""
    return val

def _normalize_frame_ancestors(raw: str) -> tuple[str, ...]:
    out: list[str] = []
    for token in re.split(r"[\s,]+", (raw or "").strip()):
        tok = token.strip().rstrip("/")
        if not tok:
            continue
        if tok == "'self'" or re.fullmatch(r"https?://[A-Za-z0-9.*:-]+", tok):
            out.append(tok)
    return tuple(dict.fromkeys(out))

BASE_PATH = _normalize_base_path(os.environ.get("ARDENIX_BASE_PATH", ""))
FRAME_ANCESTORS = _normalize_frame_ancestors(os.environ.get("ARDENIX_FRAME_ANCESTORS", ""))
APP_VERSION = "1.0.0-alpha.5.2.6"
PUBLIC_BASE_URL = os.environ.get("ARDENIX_PUBLIC_BASE_URL", "").rstrip("/")
SAMPLES = {}  # No private or historical sample files in Viewer.
MAX_FILES = 3500
MAX_UPLOAD_BYTES = int(os.environ.get("ARDENIX_MAX_UPLOAD_MB", "256")) * 1024 * 1024
MAX_XLSX_XML_BYTES = 32 * 1024 * 1024
MAX_ARCHIVE_FILE_BYTES = 512 * 1024 * 1024
MAX_ARCHIVE_TOTAL_BYTES = 2 * 1024 * 1024 * 1024
MAX_OBJECTS_PER_LAYER = max(10000, int(os.environ.get("ARDENIX_MAX_OBJECTS_PER_LAYER", "600000")))
MAX_AB_DEPTH = 16
JOB_TTL_SECONDS = int(os.environ.get("ARDENIX_JOB_TTL_SECONDS", str(24 * 3600)))
MAX_STORED_JOBS = int(os.environ.get("ARDENIX_MAX_STORED_JOBS", "30"))
MAX_CONCURRENT_JOBS = max(1, int(os.environ.get("ARDENIX_MAX_CONCURRENT_JOBS", str(min(4, max(2, os.cpu_count() or 2))))))

# LAN connectivity is independent from feature selection. There is no license/profile layer.
LAN_MODE = False

OPEN_JOBS: dict[str, dict] = {}
OPEN_JOBS_LOCK = threading.Lock()
OPEN_JOB_SEMAPHORE = threading.BoundedSemaphore(MAX_CONCURRENT_JOBS)
SYSTEM_TEST_JOBS: dict[str, dict] = {}
SYSTEM_TEST_LOCK = threading.Lock()
_CACHED_LOCAL_IP: str | None = None


class HttpInputError(ValueError):
    """Client-side HTTP input error with explicit 4xx status code."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class OpenJobCancelled(Exception):
    pass

def _read_zip_member_limited(book: zipfile.ZipFile, member_name: str, max_bytes: int | None = None) -> bytes:
    limit = MAX_XLSX_XML_BYTES if max_bytes is None else max_bytes
    info = book.getinfo(member_name)
    if info.file_size > limit:
        raise HttpInputError(f"XLSX içeriği izin verilen boyutu aşıyor: {member_name}", status=413)
    chunks: list[bytes] = []
    total = 0
    with book.open(info, "r") as src:
        while True:
            chunk = src.read(65536)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                raise HttpInputError(f"XLSX açılmış içeriği boyut sınırını aşıyor: {member_name}", status=413)
            chunks.append(chunk)
    return b"".join(chunks)


def xlsx_to_tsv(filename: str, payload: bytes) -> dict:
    if not filename.lower().endswith(".xlsx"):
        raise HttpInputError("Yalnız .xlsx çalışma kitapları desteklenir.", status=400)
    if len(payload) > MAX_XLSX_XML_BYTES:
        raise HttpInputError("XLSX dosyası boyut sınırını aşıyor.", status=413)
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
          "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
          "p": "http://schemas.openxmlformats.org/package/2006/relationships"}
    with zipfile.ZipFile(BytesIO(payload)) as book:
        names = set(book.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(_read_zip_member_limited(book, "xl/sharedStrings.xml"))
            shared = ["".join(node.text or "" for node in item.findall(".//m:t", ns))
                      for item in root.findall("m:si", ns)]
        workbook = ET.fromstring(_read_zip_member_limited(book, "xl/workbook.xml"))
        rels = ET.fromstring(_read_zip_member_limited(book, "xl/_rels/workbook.xml.rels"))
        targets = {rel.attrib["Id"]: rel.attrib["Target"] for rel in rels.findall("p:Relationship", ns)}
        sheets = workbook.findall("m:sheets/m:sheet", ns)
        if not sheets:
            raise ValueError("XLSX içinde çalışma sayfası bulunamadı.")
        chosen_name, rows = "", []
        for sheet in sheets:
            rid = sheet.attrib.get(f"{{{ns['r']}}}id", "")
            target = targets.get(rid, "")
            path = target.lstrip("/") if target.startswith("/xl/") else f"xl/{target.lstrip('/')}"
            if path not in names:
                continue
            root = ET.fromstring(_read_zip_member_limited(book, path))
            parsed = []
            for row in root.findall(".//m:sheetData/m:row", ns):
                values, max_col = {}, -1
                for cell in row.findall("m:c", ns):
                    ref = cell.attrib.get("r", "")
                    letters = re.match(r"[A-Z]+", ref.upper())
                    col = 0
                    for ch in (letters.group(0) if letters else ""):
                        col = col * 26 + ord(ch) - 64
                    col = max(0, col - 1)
                    kind = cell.attrib.get("t", "")
                    if kind == "inlineStr":
                        value = "".join(node.text or "" for node in cell.findall(".//m:t", ns))
                    else:
                        node = cell.find("m:v", ns)
                        value = node.text if node is not None and node.text is not None else ""
                        if kind == "s" and value:
                            index = int(value)
                            value = shared[index] if 0 <= index < len(shared) else ""
                        elif kind == "b":
                            value = "TRUE" if value == "1" else "FALSE"
                    values[col], max_col = value, max(max_col, col)
                if max_col >= 0:
                    parsed.append([values.get(i, "") for i in range(max_col + 1)])
            non_empty = [row for row in parsed if any(str(value).strip() for value in row)]
            if non_empty:
                chosen_name, rows = sheet.attrib.get("name", "Sheet1"), non_empty
                break
        if not rows:
            raise ValueError("XLSX içinde okunabilir BOM satırı bulunamadı.")
        width = max(len(row) for row in rows)
        lines = ["\t".join(str(row[i] if i < len(row) else "").replace("\t", " ").replace("\r", " ").replace("\n", " ")
                           for i in range(width)) for row in rows]
        return {"ok": True, "filename": filename, "sheet": chosen_name, "rowCount": len(rows), "text": "\n".join(lines)}

def open_job_update(job_id: str, **values) -> None:
    with OPEN_JOBS_LOCK:
        job = OPEN_JOBS.setdefault(job_id, {"jobId": job_id, "status": "processing", "createdAt": time.time()})
        job.update(values)
        job["updatedAt"] = time.time()

def open_job_snapshot(job_id: str) -> dict | None:
    with OPEN_JOBS_LOCK:
        job = OPEN_JOBS.get(job_id)
        return dict(job) if job else None

def open_job_cancelled(job_id: str) -> bool:
    with OPEN_JOBS_LOCK:
        return bool(OPEN_JOBS.get(job_id, {}).get("cancelRequested"))

def check_open_cancel(job_id: str | None) -> None:
    if job_id and open_job_cancelled(job_id):
        raise OpenJobCancelled("Yükleme kullanıcı tarafından iptal edildi.")

def trim_open_jobs(limit: int = 20) -> None:
    with OPEN_JOBS_LOCK:
        if len(OPEN_JOBS) <= limit:
            return
        ordered = sorted(OPEN_JOBS.items(), key=lambda kv: kv[1].get("updatedAt", kv[1].get("createdAt", 0)))
        for key, val in ordered[: max(0, len(OPEN_JOBS) - limit)]:
            if val.get("status") == "processing":
                continue
            OPEN_JOBS.pop(key, None)


def cleanup_expired_jobs(
    ttl_seconds: int | None = None,
    max_stored: int | None = None,
    exclude_job_id: str | None = None,
    min_age_seconds: int = 300,
) -> int:
    """Prune stale job directories on disk to prevent unbounded storage growth.

    Never deletes active/processing jobs, jobs newer than min_age_seconds (for
    the count cap), the currently requested job, or shared asset directories
    (ar/, models/).
    """
    if not JOBS.exists():
        return 0
    ttl = JOB_TTL_SECONDS if ttl_seconds is None else max(0, int(ttl_seconds))
    cap = MAX_STORED_JOBS if max_stored is None else max(1, int(max_stored))
    min_age = max(0, int(min_age_seconds))
    now = time.time()
    with OPEN_JOBS_LOCK:
        active_ids = {
            jid.lower()
            for jid, info in OPEN_JOBS.items()
            if info.get("status") in {"processing", "queued"}
        }
    if exclude_job_id:
        active_ids.add(exclude_job_id.lower())

    candidates: list[tuple[float, Path]] = []
    for entry in JOBS.iterdir():
        if not entry.is_dir():
            continue
        name = entry.name
        if not re.fullmatch(r"[0-9a-fA-F]{12}", name):
            continue
        if name.lower() in active_ids:
            continue
        try:
            mtime = entry.stat().st_mtime
        except OSError:
            continue
        candidates.append((mtime, entry))

    removed = 0
    surviving: list[tuple[float, Path]] = []
    for mtime, entry in candidates:
        if ttl > 0 and (now - mtime) > ttl:
            shutil.rmtree(entry, ignore_errors=True)
            removed += 1
        else:
            surviving.append((mtime, entry))

    if len(surviving) > cap:
        surviving.sort(key=lambda item: item[0])
        excess = len(surviving) - cap
        for mtime, entry in surviving:
            if excess <= 0:
                break
            if (now - mtime) < min_age:
                continue
            shutil.rmtree(entry, ignore_errors=True)
            removed += 1
            excess -= 1
    return removed


def system_test_update(run_id: str, **values) -> None:
    with SYSTEM_TEST_LOCK:
        job = SYSTEM_TEST_JOBS.setdefault(run_id, {"runId": run_id, "status": "processing", "createdAt": time.time(), "counts": {"pass": 0, "fail": 0, "warning": 0, "blocked": 0, "screenshots": 0}})
        job.update(values)
        job["updatedAt"] = time.time()


def system_test_snapshot(run_id: str) -> dict | None:
    with SYSTEM_TEST_LOCK:
        job = SYSTEM_TEST_JOBS.get(run_id)
        return dict(job) if job else None


def trim_system_test_runs(limit: int = 8) -> None:
    SYSTEM_TEST_ROOT.mkdir(parents=True, exist_ok=True)
    runs = sorted((path for path in SYSTEM_TEST_ROOT.iterdir() if path.is_dir()), key=lambda path: path.stat().st_mtime)
    for path in runs[:-limit]:
        shutil.rmtree(path, ignore_errors=True)


def log(message: str) -> None:
    print(message, flush=True)


def local_ip() -> str:
    global _CACHED_LOCAL_IP
    if _CACHED_LOCAL_IP is not None:
        return _CACHED_LOCAL_IP
    if CLOUD_MODE:
        _CACHED_LOCAL_IP = "127.0.0.1"
        return _CACHED_LOCAL_IP
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.5)
        try:
            sock.connect(("8.8.8.8", 80))
            ip = sock.getsockname()[0]
        finally:
            sock.close()
        _CACHED_LOCAL_IP = ip
        return ip
    except Exception:
        try:
            _CACHED_LOCAL_IP = socket.gethostbyname(socket.gethostname())
            return _CACHED_LOCAL_IP
        except Exception:
            _CACHED_LOCAL_IP = "127.0.0.1"
            return _CACHED_LOCAL_IP


def public_url(path: str) -> str:
    if PUBLIC_BASE_URL:
        return f"{PUBLIC_BASE_URL}{path}"
    host_ip = local_ip()
    return f"http://{host_ip}:{SERVER_PORT}{path}"


def gf_mul(a: int, b: int) -> int:
    result = 0
    while b:
        if b & 1:
            result ^= a
        a <<= 1
        if a & 0x100:
            a ^= 0x11D
        b >>= 1
    return result


def rs_generator(degree: int) -> list[int]:
    poly = [1]
    root = 1
    for _ in range(degree):
        poly.append(0)
        for i in range(len(poly) - 1):
            poly[i] = gf_mul(poly[i], root)
            poly[i] ^= poly[i + 1]
        root = gf_mul(root, 2)
    return poly[:-1]


def rs_remainder(data: list[int], degree: int) -> list[int]:
    gen = rs_generator(degree)
    rem = [0] * degree
    for b in data:
        factor = b ^ rem.pop(0)
        rem.append(0)
        for i, g in enumerate(gen):
            rem[i] ^= gf_mul(g, factor)
    return rem


def append_bits(out: list[int], value: int, length: int) -> None:
    for i in range(length - 1, -1, -1):
        out.append((value >> i) & 1)


def qr_codewords(text: str) -> list[int]:
    raw = text.encode("utf-8")
    if len(raw) > 100:
        raise ValueError("QR linki çok uzun.")
    bits: list[int] = []
    append_bits(bits, 0b0100, 4)
    append_bits(bits, len(raw), 8)
    for b in raw:
        append_bits(bits, b, 8)
    capacity_bits = 108 * 8
    append_bits(bits, 0, min(4, capacity_bits - len(bits)))
    while len(bits) % 8:
        bits.append(0)
    data = []
    for i in range(0, len(bits), 8):
        value = 0
        for bit in bits[i : i + 8]:
            value = (value << 1) | bit
        data.append(value)
    pad = 0xEC
    while len(data) < 108:
        data.append(pad)
        pad = 0x11 if pad == 0xEC else 0xEC
    return data + rs_remainder(data, 26)


def qr_format_bits(mask: int = 0) -> int:
    data = (1 << 3) | mask  # ECC Low, mask 0
    value = data << 10
    poly = 0x537
    for i in range(14, 9, -1):
        if (value >> i) & 1:
            value ^= poly << (i - 10)
    return ((data << 10) | value) ^ 0x5412


def qr_svg(text: str, border: int = 4, scale: int = 7) -> str:
    version, size = 5, 37
    modules = [[False] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    def setm(x: int, y: int, dark: bool, reserve: bool = True) -> None:
        if 0 <= x < size and 0 <= y < size:
            modules[y][x] = dark
            if reserve:
                reserved[y][x] = True

    def finder(x: int, y: int) -> None:
        for dy in range(-1, 8):
            for dx in range(-1, 8):
                xx, yy = x + dx, y + dy
                if 0 <= xx < size and 0 <= yy < size:
                    dark = 0 <= dx <= 6 and 0 <= dy <= 6 and (dx in {0, 6} or dy in {0, 6} or (2 <= dx <= 4 and 2 <= dy <= 4))
                    setm(xx, yy, dark)

    finder(0, 0)
    finder(size - 7, 0)
    finder(0, size - 7)
    for i in range(8, size - 8):
        setm(i, 6, i % 2 == 0)
        setm(6, i, i % 2 == 0)
    for cy in (6, 30):
        for cx in (6, 30):
            if (cx, cy) in {(6, 6), (30, 6), (6, 30)}:
                continue
            for dy in range(-2, 3):
                for dx in range(-2, 3):
                    dist = max(abs(dx), abs(dy))
                    setm(cx + dx, cy + dy, dist != 1)
    setm(8, 4 * version + 9, True)
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
            reserved[8][size - 1 - i] = True
            reserved[size - 1 - i][8] = True
    for i in range(8):
        reserved[8][size - 8 + i] = True
        reserved[size - 8 + i][8] = True

    bits: list[int] = []
    for b in qr_codewords(text):
        append_bits(bits, b, 8)
    bit_index = 0
    upward = True
    x = size - 1
    while x > 0:
        if x == 6:
            x -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for y in rows:
            for dx in (0, 1):
                xx = x - dx
                if reserved[y][xx]:
                    continue
                bit = bits[bit_index] if bit_index < len(bits) else 0
                dark = bool(bit)
                if (xx + y) % 2 == 0:
                    dark = not dark
                setm(xx, y, dark, False)
                bit_index += 1
        upward = not upward
        x -= 2

    fmt = qr_format_bits(0)
    def fbit(i: int) -> bool:
        return bool((fmt >> i) & 1)
    for i in range(6):
        setm(8, i, fbit(i))
    setm(8, 7, fbit(6))
    setm(8, 8, fbit(7))
    setm(7, 8, fbit(8))
    for i in range(9, 15):
        setm(14 - i, 8, fbit(i))
    for i in range(8):
        setm(size - 1 - i, 8, fbit(i))
    for i in range(8, 15):
        setm(8, size - 15 + i, fbit(i))

    full = (size + border * 2) * scale
    rects = []
    for y, row in enumerate(modules):
        for x, dark in enumerate(row):
            if dark:
                rects.append(f'<rect x="{(x + border) * scale}" y="{(y + border) * scale}" width="{scale}" height="{scale}"/>')
    return f'<svg xmlns="http://www.w3.org/2000/svg" width="{full}" height="{full}" viewBox="0 0 {full} {full}"><rect width="100%" height="100%" fill="#fff"/><g fill="#000">{"".join(rects)}</g></svg>'


def parse_uploads(headers, stream) -> list[tuple[str, bytes]]:
    content_type = headers.get("Content-Type", "")
    if "multipart/form-data" not in content_type.lower():
        raise HttpInputError("Beklenen istek tipi multipart/form-data.", status=415)
    boundary_match = re.search(r'boundary=(?:"([^"]+)"|([^;\s]+))', content_type, re.I)
    if not boundary_match:
        raise HttpInputError("Multipart boundary bulunamadı.", status=400)
    raw_length = headers.get("Content-Length", "0") or "0"
    try:
        length = int(raw_length)
    except ValueError as exc:
        raise HttpInputError("Geçersiz Content-Length başlığı.", status=400) from exc
    if length <= 0:
        raise HttpInputError("Boş upload isteği.", status=400)
    if length > MAX_UPLOAD_BYTES:
        raise HttpInputError(f"Yükleme boyutu izin verilen sınırı ({MAX_UPLOAD_BYTES // (1024 * 1024)} MB) aşıyor.", status=413)

    body = stream.read(length)
    boundary_token = boundary_match.group(1) or boundary_match.group(2)
    boundary = ("--" + boundary_token).encode("latin1")
    uploads: list[tuple[str, bytes]] = []
    if len(body) != length:
        raise HttpInputError(f"Yükleme eksik geldi: beklenen {length} bayt, alınan {len(body)} bayt.", status=400)
    # Linear boundary scan avoids creating a full copy list via body.split(boundary)
    # so large 100-256 MB Gerber archives do not spike RAM 3x.
    blen = len(boundary)
    pos = body.find(boundary)
    while pos != -1:
        part_start = pos + blen
        next_pos = body.find(boundary, part_start)
        if next_pos == -1:
            break
        if body[part_start:part_start + 2] == b"--":
            break
        if body[part_start:part_start + 2] == b"\r\n":
            part_start += 2
        part_end = next_pos
        # Multipart format inserts exactly ONE CRLF before the next boundary;
        # rstrip()/strip() corrupts arbitrary ZIP/RAR bytes at the EOF.
        if part_end >= part_start + 2 and body[part_end - 2:part_end] == b"\r\n":
            part_end -= 2
        sep = body.find(b"\r\n\r\n", part_start, part_end)
        if sep != -1:
            header_text = body[part_start:sep].decode("latin1", errors="replace")
            if any(f'name="{field}"' in header_text for field in ('files', 'project', 'model')):
                filename_match = re.search(r'filename="([^"]*)"', header_text)
                if filename_match:
                    filename = filename_match.group(1).replace("\\", "/").strip("/")
                    if filename:
                        if len(uploads) >= MAX_FILES:
                            raise HttpInputError(f"Tek seferde en fazla {MAX_FILES} dosya yüklenebilir.", status=413)
                        uploads.append((filename, body[sep + 4:part_end]))
        pos = next_pos
    del body
    if not uploads:
        raise HttpInputError("Yüklenecek dosya bulunamadı.", status=400)
    return uploads


def parse_system_test_form(headers, stream) -> tuple[list[tuple[str, bytes]], dict[str, str]]:
    content_type = headers.get("Content-Type", "")
    length = int(headers.get("Content-Length", "0") or "0")
    if "multipart/form-data" not in content_type:
        raise ValueError("Beklenen istek tipi multipart/form-data.")
    boundary_match = re.search(r'boundary="?([^";]+)"?', content_type)
    if not boundary_match or length <= 0:
        raise ValueError("Test upload verisi veya multipart boundary bulunamadı.")
    if length > 1024 * 1024 * 1024:
        raise ValueError("Tam sistem test girdileri 1 GB sınırını aşıyor.")
    body = stream.read(length)
    boundary = ("--" + boundary_match.group(1)).encode()
    uploads: list[tuple[str, bytes]] = []
    fields: dict[str, str] = {}
    for raw in body.split(boundary):
        part = raw.strip(b"\r\n")
        if not part or part == b"--" or b"\r\n\r\n" not in part:
            continue
        header_bytes, payload = part.split(b"\r\n\r\n", 1)
        header_text = header_bytes.decode("latin1", errors="replace")
        name_match = re.search(r'\bname="([^"]+)"', header_text)
        if not name_match:
            continue
        field_name = name_match.group(1)
        filename_match = re.search(r'filename="([^"]*)"', header_text)
        clean_payload = payload[:-2] if payload.endswith(b"\r\n") else payload
        if filename_match:
            filename = Path(filename_match.group(1).replace("\\", "/")).name
            if filename:
                uploads.append((filename, clean_payload))
        else:
            fields[field_name] = clean_payload.decode("utf-8", errors="replace")
    if not uploads:
        raise ValueError("Tam sistem testi için dosya bulunamadı.")
    return uploads, fields


def process_system_test(run_id: str, inputs: dict[str, str], config: dict) -> None:
    run_dir = SYSTEM_TEST_ROOT / run_id
    try:
        from full_system_test import run_full_system_test
        paths = {role: run_dir / relative for role, relative in inputs.items()}
        base_url = f"http://127.0.0.1:{SERVER_PORT}"
        artifact = run_full_system_test(run_dir, paths, config, base_url, lambda **values: system_test_update(run_id, **values))
        system_test_update(run_id, status="ready", artifact=artifact.name, report="report.html", percent=100)
    except Exception as exc:
        log(f"Full system test {run_id} failed: {exc}")
        system_test_update(run_id, status="error", stage="error", stageLabel="Test durdu", error=str(exc), message="Tam sistem testi tamamlanamadı.")


def safe_path(root: Path, relative: str) -> Path:
    root_resolved = root.resolve()
    target = root_resolved / str(relative or "").replace(":", "_")
    resolved = target.resolve()
    if not resolved.is_relative_to(root_resolved):
        raise ValueError(f"Güvensiz dosya yolu: {relative}")
    return resolved


def archive_member_target(out_dir: Path, member_name: str) -> Path:
    # Do not trust paths supplied by a third-party archive, including RAR's
    # Windows-style separators and drive/UNC paths on a Unix host.
    name = str(member_name or '').replace("\\", "/")
    segments = name.split("/")
    if (not name or name.startswith("/") or name.startswith("//")
        or any(part in {"", ".", ".."} for part in segments if part != segments[-1])
        or any(part == ".." for part in segments) or ":" in segments[0]
        or "\x00" in name):
        raise ValueError(f"Arşiv içinde güvensiz dosya yolu: {member_name}")
    rel = name.rstrip("/")
    if not rel or rel == ".":
        raise ValueError(f"Arşiv içinde geçersiz dosya yolu: {member_name}")
    resolved = (out_dir / rel).resolve()
    if not resolved.is_relative_to(out_dir.resolve()):
        raise ValueError(f"Arşiv yolu proje klasörü dışına çıkıyor: {member_name}")
    return resolved


def _archive_progress(progress, job_id, label, index, total, filename):
    check_open_cancel(job_id)
    if progress:
        progress(stage="extract", percent=28 + int(12 * index / max(1,total)),
                 message=f"{label} içeriği açılıyor.", currentFile=filename,
                 fileIndex=index, totalFiles=total)


def safe_extract_zip(zip_path: Path, out_dir: Path, progress=None, job_id: str | None = None) -> None:
    total_bytes = 0
    with zipfile.ZipFile(zip_path) as archive:
        members = archive.infolist()
        if len(members) > MAX_FILES:
            raise ValueError(f"ZIP içinde çok fazla dosya var. Limit: {MAX_FILES}")
        # Validate all members *before* writing the first file.
        for member in members:
            archive_member_target(out_dir, member.filename)
            if stat.S_ISLNK((member.external_attr >> 16) & 0xffff):
                raise ValueError(f"ZIP içinde sembolik bağlantı desteklenmez: {member.filename}")
            if member.file_size > MAX_ARCHIVE_FILE_BYTES:
                raise ValueError(f"ZIP dosyası çok büyük: {member.filename}")
            total_bytes += member.file_size
            if total_bytes > MAX_ARCHIVE_TOTAL_BYTES:
                raise ValueError("ZIP açılmış içerik boyutu sınırını aşıyor.")
        streamed_total = 0
        for index, member in enumerate(members, start=1):
            _archive_progress(progress,job_id,'ZIP',index,len(members),member.filename)
            target = archive_member_target(out_dir, member.filename)
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            file_bytes = 0
            with archive.open(member) as src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    file_bytes += len(chunk)
                    streamed_total += len(chunk)
                    if file_bytes > MAX_ARCHIVE_FILE_BYTES:
                        raise ValueError(f"ZIP dosyası boyut sınırını aşıyor: {member.filename}")
                    if streamed_total > MAX_ARCHIVE_TOTAL_BYTES:
                        raise ValueError("ZIP açılmış içerik boyutu sınırını aşıyor.")
                    dst.write(chunk)


def archive_looks_like_tar(path: Path) -> bool:
    low = path.name.lower()
    if low.endswith((".tgz", ".tar", ".tar.gz", ".tar.bz2", ".tbz2", ".tar.xz", ".txz")):
        return True
    try:
        with path.open("rb") as fh:
            head = fh.read(512)
    except OSError:
        return False
    if head.startswith((b"\x1f\x8b", b"BZh", b"\xfd7zXZ\x00")):
        return tarfile.is_tarfile(path)
    return len(head) >= 262 and head[257:262] == b"ustar"


def safe_extract_tar(tar_path: Path, out_dir: Path, progress=None, job_id: str | None = None) -> None:
    total_bytes = 0
    with tarfile.open(tar_path, "r:*") as archive:
        members = archive.getmembers()
        if len(members) > MAX_FILES:
            raise ValueError(f"TAR içinde çok fazla dosya var. Limit: {MAX_FILES}")
        planned: list[tuple[tarfile.TarInfo, str]] = []
        for member in members:
            raw_name = str(member.name or "").replace("\\", "/")
            clean_name = re.sub(r"^(?:\./)+", "", raw_name)
            if not clean_name or clean_name == ".":
                if member.isdir() and raw_name in {".", "./"}:
                    continue
                raise ValueError(f"Arşiv içinde geçersiz dosya yolu: {member.name}")
            archive_member_target(out_dir, clean_name)
            if member.issym() or member.islnk() or not (member.isfile() or member.isdir()):
                raise ValueError(f"TAR içinde sembolik/özel bağlantı desteklenmez: {member.name}")
            if member.size < 0 or member.size > MAX_ARCHIVE_FILE_BYTES:
                raise ValueError(f"TAR dosyası çok büyük: {member.name}")
            total_bytes += member.size
            if total_bytes > MAX_ARCHIVE_TOTAL_BYTES:
                raise ValueError("TAR açılmış içerik boyutu sınırını aşıyor.")
            planned.append((member, clean_name))

        streamed_total = 0
        for index, (member, clean_name) in enumerate(planned, start=1):
            _archive_progress(progress, job_id, "TAR", index, len(planned), clean_name)
            target = archive_member_target(out_dir, clean_name)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            src = archive.extractfile(member)
            if src is None:
                continue
            file_bytes = 0
            with src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(1024 * 1024)
                    if not chunk:
                        break
                    file_bytes += len(chunk)
                    streamed_total += len(chunk)
                    if file_bytes > MAX_ARCHIVE_FILE_BYTES:
                        raise ValueError(f"TAR dosyası boyut sınırını aşıyor: {clean_name}")
                    if streamed_total > MAX_ARCHIVE_TOTAL_BYTES:
                        raise ValueError("TAR açılmış içerik boyutu sınırını aşıyor.")
                    dst.write(chunk)


def _discover_archive_tool(kind: str) -> str | None:
    """Find a locally installed extractor, not just executables in PATH."""
    is_zip = kind == '7zip'
    envkey = 'ARDENIX_7ZIP_EXE' if is_zip else 'ARDENIX_UNRAR_EXE'
    exe_names = ('7z.exe', '7zz.exe') if is_zip else ('UnRAR.exe', 'Rar.exe')
    folder_names = ('7-Zip',) if is_zip else ('WinRAR',)
    candidates = [os.environ.get(envkey, '').strip().strip('"')]
    if os.name == 'nt':
        for key in ('ProgramFiles', 'ProgramFiles(x86)', 'ProgramW6432', 'LOCALAPPDATA'):
            base = os.environ.get(key, '')
            if base:
                for folder in folder_names:
                    for exe in exe_names:
                        candidates.extend([str(Path(base) / folder / exe), str(Path(base) / 'Programs' / folder / exe)])
        candidates.extend(exe_names)
    else:
        candidates.extend(('7zz', '7z') if is_zip else ('unrar', 'rar'))
    for candidate in dict.fromkeys(candidates):
        if candidate and (Path(candidate).is_file() or shutil.which(candidate)):
            return candidate
    return None


def find_7zip_tool() -> str | None:
    return _discover_archive_tool('7zip')


def find_unrar_tool() -> str | None:
    return _discover_archive_tool('unrar')


def rar_backend_status() -> dict:
    sevenzip = find_7zip_tool()
    unrar = find_unrar_tool()
    return {'preferred': ('7zip' if sevenzip else 'unrar' if unrar else 'python'),
            '7zip': sevenzip or '', 'unrar': unrar or ''}


def _prepare_rar_backend(rarfile_module):
    sevenzip = find_7zip_tool()
    unrar = find_unrar_tool()
    if sevenzip:
        rarfile_module.SEVENZIP_TOOL = sevenzip
        rarfile_module.SEVENZIP2_TOOL = sevenzip
    if unrar:
        rarfile_module.UNRAR_TOOL = unrar


def _rar_corruption_message(err, have_tool: bool) -> str:
    raw = str(err)
    if 'Failed the read enough data' in raw or 'Unexpected EOF' in raw or 'CRC' in raw:
        return (f"RAR verisi okunamadı ({raw}). "
                + ("Kurulu arşiv aracının testi başarısız; RAR'ın eksik/bozuk olup olmadığını kontrol edin."
                   if have_tool else "Ardenix 7-Zip / WinRAR (UnRAR.exe) bulamadı. Lütfen 7-Zip veya WinRAR kurun, uygulamayı yeniden başlatın; alternatif olarak RAR'ı manuel açıp dosyaları ZIP yapın."))
    return f"RAR açılamadı: {raw}"


def _external_rar_members(backend: str, executable: str, rar_path: Path) -> list[dict]:
    """List independently of rarfile's Python RAR-header parser.

    7-Zip uses -slt long records; RARLAB UnRAR uses bare file list.
    Member bytes are extracted individually to stdout, never via untrusted paths.
    """
    rar_arg = str(rar_path.resolve())
    if backend == '7zip':
        cmd = [executable, 'l', '-slt', '-ba', '-sccUTF-8', '-p-', '--', rar_arg]
    else:
        cmd = [executable, 'lb', '-p-', '--', rar_arg]
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, timeout=90, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise ValueError(f"{backend} arşiv listesi okunamadı: {e}") from e
    if r.returncode != 0:
        detail = (r.stderr or r.stdout)[:1000].decode('utf-8', errors='replace')
        raise ValueError(f"{backend} RAR listesini açamadı (kod {r.returncode}): {detail}")
    if len(r.stdout) > 8 * 1024 * 1024:
        raise ValueError("RAR dosya listesi çok büyük.")
    output = r.stdout.decode('utf-8-sig', errors='replace')
    members=[]
    if backend == '7zip':
        for block in output.replace('\r\n', '\n').split('\n\n'):
            kv={}
            for line in block.splitlines():
                if ' = ' in line:
                    key, value=line.split(' = ', 1)
                    kv[key.strip()] = value.strip()
            if 'Path' not in kv or 'Size' not in kv:
                continue
            try:
                size=int(kv['Size'])
            except ValueError:
                raise ValueError('7-Zip listesinde geçersiz dosya boyutu.')
            folder = kv.get('Folder') == '+' or kv.get('Attributes', '').startswith('D')
            attr=kv.get('Attributes','').lower()
            is_link=bool(kv.get('Symbolic Link') or kv.get('Hard Link') or 'lrwx' in attr)
            members.append({'name':kv['Path'],'size':size,'dir':folder,'link':is_link,
                            'encrypted':kv.get('Encrypted')=='+'})
    else:
        # RARLAB's `lb` prints bare names. Preserve their spelling exactly.
        for line in output.replace('\r\n', '\n').splitlines():
            name=line.strip()
            if not name or name.startswith(('UNRAR ', 'Copyright ', 'Archive:')):
                continue
            members.append({'name':name,'size':None,
                            'dir':name.endswith(('/', '\\')),'link':False,'encrypted':False})
    if not members:
        raise ValueError(f"{backend} RAR içinde okunabilir dosya bulamadı. RAR parçalı/şifreli ya da bozuk olabilir.")
    return members


def _extract_rar_member_external(backend: str, executable: str, rar_path: Path,
                                  member: dict, target: Path, budget: int) -> int:
    # stdout-only extraction prevents archive paths from creating files outside out_dir.
    name=member['name']
    rar_arg = str(rar_path.resolve())
    if backend == '7zip':
        if name.startswith('@'):
            raise ValueError(f"Güvensiz RAR üye adı (@-listfile): {name}")
        cmd=[executable, 'x','-so','-bd','-spd','-p-','--',rar_arg,name]
    else:
        cmd=[executable, 'p','-inul','-p-','--',rar_arg,name]
    tmp_target=target.with_name(target.name + '.part-' + uuid.uuid4().hex[:8])
    count=0
    try:
        with tempfile.TemporaryFile() as errors, tmp_target.open('wb') as outfile:
            try:
                proc=subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                      stderr=errors)
            except OSError as exc:
                raise ValueError(f"{backend} çalıştırılamadı: {exc}") from exc
            try:
                with proc.stdout:
                    while True:
                        check_open_cancel(None)
                        chunk=proc.stdout.read(1024*1024)
                        if not chunk: break
                        count+=len(chunk)
                        if count > min(MAX_ARCHIVE_FILE_BYTES, budget):
                            proc.kill()
                            raise ValueError(f"RAR çıkarma boyut sınırı aşıldı: {name}")
                        outfile.write(chunk)
                try: code=proc.wait(timeout=120)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
                    raise ValueError(f"RAR çıkarma zaman aşımına uğradı: {name}")
                if code != 0:
                    errors.seek(0)
                    detail=errors.read(2000).decode('utf-8',errors='replace').strip()
                    raise ValueError(f"{backend} çıkarma hatası (kod={code}, {name}): {detail}. Arşivi 7-Zip/WinRAR > Test ile kontrol edin.")
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
        if member['size'] is not None and count != member['size']:
            raise ValueError(f"RAR dosyası beklenen boyutla uyuşmuyor: {name} ({count}/{member['size']}).")
        tmp_target.replace(target)
        return count
    finally:
        tmp_target.unlink(missing_ok=True)


def _extract_rar_batch_safe(backend: str, exe: str, rar_path: Path, out_dir: Path,
                            members: list[dict], progress=None, job_id: str | None = None) -> None:
    """Extract in one process to a private staging folder; never trust output paths.

    The manifest is validated before calling this function. The staging tree is
    monitored for size/count/time, then every file is compared with that manifest
    before being moved into the project. No filesystem links are accepted.
    """
    import time
    from collections import Counter
    expected_files = {}
    expected_dirs = set()
    for entry in members:
        name = entry['name'].replace('\\', '/').rstrip('/')
        if entry['dir']:
            expected_dirs.add(name)
        else:
            if name in expected_files:
                raise ValueError(f'RAR içinde yinelenen dosya adı: {name}')
            expected_files[name] = entry
    # This is a safe optimization only when the backend's listing provides
    # complete file metadata including uncompressed size (7-Zip -slt).
    # UnRAR "lb" does not expose sizes or links, so retain stdout-per-member
    # safe extraction for that backend instead of guessing.
    if backend != '7zip' or any(v['size'] is None for v in expected_files.values()):
        raise ValueError('RAR toplu çıkarma yalnız güvenilir 7-Zip metadata ile desteklenir.')
    with tempfile.TemporaryDirectory(prefix='ardrar_stage_', dir=str(out_dir.parent)) as scratch:
        staging = Path(scratch) / 'payload'
        staging.mkdir()
        cmd = [exe, 'x', '-y', '-bd', '-p-', f'-o{staging}', '--', str(rar_path.resolve())]
        _archive_progress(progress, job_id, 'RAR', 0, 1, rar_path.name)
        log('RAR batch extraction: one 7-Zip process, staged and validated')
        with tempfile.TemporaryFile() as errors:
            try:
                proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=errors)
            except OSError as exc:
                raise ValueError(f'7-Zip toplu çıkarma başlatılamadı: {exc}') from exc
            start = time.monotonic()
            try:
                while proc.poll() is None:
                    check_open_cancel(job_id)
                    if time.monotonic() - start > 180:
                        raise ValueError('RAR toplu çıkarma zaman aşımına uğradı.')
                    _scan_staged_archive(staging, MAX_ARCHIVE_TOTAL_BYTES, MAX_FILES)
                    try:
                        proc.wait(timeout=0.20)
                    except subprocess.TimeoutExpired:
                        pass
                if proc.returncode != 0:
                    errors.seek(0)
                    detail=errors.read(2000).decode('utf-8',errors='replace').strip()
                    raise ValueError(f'7-Zip RAR toplu çıkarma hatası (kod={proc.returncode}): {detail}')
            except Exception:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                raise
        scanned = _scan_staged_archive(staging, MAX_ARCHIVE_TOTAL_BYTES, MAX_FILES)
        found_files = scanned['files']
        if set(found_files) != set(expected_files):
            missing = set(expected_files)-set(found_files)
            unexpected = set(found_files)-set(expected_files)
            raise ValueError(f'RAR çıkarılan dosyalar listeyle eşleşmiyor: eksik={list(missing)[:3]}, fazladan={list(unexpected)[:3]}')
        for rel, path in found_files.items():
            expected = expected_files[rel]['size']
            if path.stat().st_size != expected:
                raise ValueError(f'RAR dosyası beklenen boyutta değil: {rel}')
        total=len(members)
        for i,item in enumerate(members,1):
            check_open_cancel(job_id)
            _archive_progress(progress,job_id,'RAR',i,total,item['name'])
            target=archive_member_target(out_dir,item['name'])
            rel=item['name'].replace('\\','/').rstrip('/')
            if item['dir']:
                target.mkdir(parents=True,exist_ok=True)
                continue
            if target.is_dir():
                raise ValueError(f'RAR dosyası mevcut klasörle çakışıyor: {rel}')
            target.parent.mkdir(parents=True,exist_ok=True)
            found_files[rel].replace(target)


def _scan_staged_archive(root: Path, max_bytes: int, max_files: int) -> dict:
    """Inspect without following links. Reject unexpected filesystem entry types."""
    files={}; size=0; count=0
    for basedir, dirs, names in os.walk(root, followlinks=False):
        for name in dirs:
            path=Path(basedir)/name
            if path.is_symlink() or not path.is_dir():
                raise ValueError(f'RAR içindeki bağlantı/özel klasör reddedildi: {name}')
        for name in names:
            path=Path(basedir)/name
            if path.is_symlink() or not path.is_file():
                raise ValueError(f'RAR içindeki bağlantı/özel dosya reddedildi: {name}')
            rel=path.relative_to(root).as_posix()
            count+=1
            if count > max_files:
                raise ValueError('RAR çıkarma dosya adedi sınırını aştı.')
            n=path.stat().st_size
            if n>MAX_ARCHIVE_FILE_BYTES:
                raise ValueError(f'RAR dosya boyutu sınırını aştı: {rel}')
            size+=n
            if size>max_bytes:
                raise ValueError('RAR çıkarma toplam boyut sınırını aştı.')
            files[rel]=path
    return {'files':files,'size':size}


def _extract_rar_external(backend: str, exe: str, rar_path: Path, out_dir: Path,
                          progress=None, job_id: str | None = None) -> None:
    members = _external_rar_members(backend,exe,rar_path)
    if len(members) > MAX_FILES:
        raise ValueError(f"RAR içinde çok fazla dosya var. Limit: {MAX_FILES}")
    expected=0
    for item in members:
        name=item['name']
        archive_member_target(out_dir, name)
        if any(c in name for c in ('*','?')) or name.startswith('-'):
            raise ValueError(f"RAR içinde özel karakterli dosya adı desteklenmez: {name}")
        if item['link']:
            raise ValueError(f"RAR içinde sembolik/hard bağlantı desteklenmez: {name}")
        if item['encrypted']:
            raise ValueError(f"RAR şifreli dosya içeriyor: {name}")
        if item['size'] is not None:
            if item['size'] < 0 or item['size'] > MAX_ARCHIVE_FILE_BYTES:
                raise ValueError(f"RAR dosyası çok büyük: {name}")
            expected+=item['size']
            if expected > MAX_ARCHIVE_TOTAL_BYTES:
                raise ValueError("RAR açılmış içerik boyutu sınırını aşıyor.")
    # Some RAR CLI tools (notably WinRAR/UnRAR `lb`) list directory names
    # without a trailing slash or a Folder attribute, and may list the root
    # directory AFTER its children.  Infer every ancestor from member paths
    # before extraction.  Otherwise the directory is incorrectly piped to a
    # .part-* file and os.replace() raises WinError 5 on an existing folder.
    implied_dirs = set()
    for item in members:
        parts = item['name'].replace('\\', '/').rstrip('/').split('/')
        for end in range(1, len(parts)):
            implied_dirs.add('/'.join(parts[:end]))
    for item in members:
        normalized_name = item['name'].replace('\\', '/').rstrip('/')
        if normalized_name in implied_dirs:
            item['dir'] = True

    # 7-Zip exposes type/size metadata: one sandboxed extraction is much
    # faster for multi-file and solid archives than launching 7-Zip per member.
    if backend == '7zip':
        return _extract_rar_batch_safe(backend,exe,rar_path,out_dir,members,progress,job_id)

    # UnRAR lb does not expose full link/size metadata, so retain the proven
    # secure stdout-per-member path for WinRAR-only installations.
    total=0
    for i,item in enumerate(members,1):
        check_open_cancel(job_id)
        _archive_progress(progress,job_id,'RAR',i,len(members),item['name'])
        target=archive_member_target(out_dir,item['name'])
        if item['dir']:
            if target.exists() and not target.is_dir():
                raise ValueError(f'RAR içindeki klasör adı başka bir dosyayla çakışıyor: {item["name"]}')
            target.mkdir(parents=True,exist_ok=True)
            continue
        if target.is_dir():
            raise ValueError(f'RAR içindeki dosya adı mevcut bir klasörle çakışıyor: {item["name"]}')
        target.parent.mkdir(parents=True,exist_ok=True)
        total+=_extract_rar_member_external(backend,exe,rar_path,item,target,MAX_ARCHIVE_TOTAL_BYTES-total)
        if total > MAX_ARCHIVE_TOTAL_BYTES:
            raise ValueError('RAR açılmış içerik boyutu sınırını aşıyor.')


def archive_looks_like_rar(path: Path) -> bool:
    with path.open('rb') as handle:
        return handle.read(8).startswith((b'Rar!\x1a\x07\x00', b'Rar!\x1a\x07\x01\x00'))


def safe_extract_rar(rar_path: Path, out_dir: Path, progress=None, job_id: str | None = None) -> None:
    # External engines always run before rarfile; archive metadata reading by
    # rarfile is the source of req=X got=Y failures for some valid RARs.
    sevenzip = find_7zip_tool()
    unrar = find_unrar_tool()
    if sevenzip or unrar:
        backend='7zip' if sevenzip else 'unrar'
        exe=sevenzip or unrar
        log(f"RAR backend: {backend} ({exe})")
        try:
            return _extract_rar_external(backend,exe,rar_path,out_dir,progress,job_id)
        except ValueError as exc:
            # If 7-Zip listing fails, try independently with WinRAR/UnRAR.
            if sevenzip and unrar and ('listesini' in str(exc) or 'listesi ' in str(exc)):
                log(f"RAR 7-Zip metadata failed, trying UnRAR: {exc}")
                return _extract_rar_external('unrar',unrar,rar_path,out_dir,progress,job_id)
            raise
    try:
        import rarfile
    except ImportError as exc:
        raise ValueError('RAR açma aracı bulunamadı. 7-Zip veya WinRAR kurun. Alternatif: RAR içeriğini elle ZIP olarak sıkıştırın.') from exc
    # Compatibility fallback only if no external extractor is installed.
    try:
        with rarfile.RarFile(rar_path) as archive:
            members=archive.infolist()
            if not members or len(members)>MAX_FILES:
                raise ValueError('RAR dosya listesi boş veya limit aşıldı.')
            if archive.needs_password():
                raise ValueError('Şifreli RAR desteklenmiyor.')
            expected=0
            for m in members:
                archive_member_target(out_dir,m.filename)
                if m.is_symlink() or getattr(m,'file_redir',None) is not None:
                    raise ValueError('RAR bağlantı dosyası desteklenmiyor.')
                if m.flags & (rarfile.RAR_FILE_SPLIT_BEFORE|rarfile.RAR_FILE_SPLIT_AFTER):
                    raise ValueError('RAR parçalı arşiv desteklenmiyor.')
                expected+=m.file_size
                if m.file_size>MAX_ARCHIVE_FILE_BYTES or expected>MAX_ARCHIVE_TOTAL_BYTES:
                    raise ValueError('RAR boyut sınırı aşıldı.')
            for i,m in enumerate(members,1):
                _archive_progress(progress,job_id,'RAR',i,len(members),m.filename)
                target=archive_member_target(out_dir,m.filename)
                if m.is_dir():
                    target.mkdir(parents=True,exist_ok=True)
                    continue
                target.parent.mkdir(parents=True,exist_ok=True)
                tmp=target.with_name(target.name+'.part-'+uuid.uuid4().hex[:8])
                try:
                    with archive.open(m) as source, tmp.open('wb') as output:
                        extracted=0
                        while True:
                            block=source.read(1024*1024)
                            if not block: break
                            extracted+=len(block)
                            if extracted>m.file_size or extracted>MAX_ARCHIVE_FILE_BYTES:
                                raise ValueError(f'RAR boyut sınırı aşıldı: {m.filename}')
                            output.write(block)
                    if tmp.stat().st_size!=m.file_size:
                        raise ValueError(f'RAR dosya boyutu uyuşmuyor: {m.filename}')
                    tmp.replace(target)
                finally:
                    tmp.unlink(missing_ok=True)
    except (rarfile.BadRarFile, rarfile.RarExecError, rarfile.NeedFirstVolume) as exc:
        raise ValueError(_rar_corruption_message(exc,False)) from exc


# Alpha 5.0: classification only during import. No geometry or render-loop changes.
def read_cam_header(path: Path, size: int = 65536) -> str:
    with path.open("rb") as stream:
        return stream.read(size).decode("ascii", errors="ignore")


def descriptive_cam_kind(name: str | None) -> str | None:
    """Anchored exporter names; do not guess from arbitrary substrings."""
    if not name:
        return None
    stem = Path(name.lower()).stem
    for pattern, kind in (
        (r"(?:^|[-_. ])f[_.-]cu$", "top"),
        (r"(?:^|[-_. ])b[_.-]cu$", "bottom"),
        (r"(?:^|[-_. ])f[_.-]mask$", "top_mask"),
        (r"(?:^|[-_. ])b[_.-]mask$", "bottom_mask"),
        (r"(?:^|[-_. ])f[_.-]paste$", "top_paste"),
        (r"(?:^|[-_. ])b[_.-]paste$", "bottom_paste"),
        (r"(?:^|[-_. ])f[_.-]silks(?:creen)?$", "top_silk"),
        (r"(?:^|[-_. ])b[_.-]silks(?:creen)?$", "bottom_silk"),
        (r"(?:^|[-_. ])edge[_.-]cuts$", "outline"),
        (r"(?:^|[-_. ])in\d+[_.-]cu$", "gerber"),
        (r"(?:^|[-_. ])top[ _-]*(?:overlay|silkscreen)$", "top_silk"),
        (r"(?:^|[-_. ])bottom[ _-]*(?:overlay|silkscreen)$", "bottom_silk"),
        (r"(?:^|[-_. ])top[ _-]*solder[ _-]*mask$", "top_mask"),
        (r"(?:^|[-_. ])bottom[ _-]*solder[ _-]*mask$", "bottom_mask"),
    ):
        if re.search(pattern, stem):
            return kind
    return None


def drawing_name(name: str) -> bool:
    return bool(re.search(r"(?:drill|hole)[ _.-]*(?:drawing|map|legend|chart)|assembly[ _.-]*drawing", name.lower()) or Path(name.lower()).suffix in {".gdd", ".dri", ".gpi", ".pom"})


def cam_format(head: str) -> str:
    upper = head.upper()
    if "%FS" in upper and ("%ADD" in upper or "%MO" in upper or "G54D" in upper):
        return "gerber"
    if re.search(r"(?m)^\s*M48(?:\s|$)", upper) and re.search(r"(?m)^\s*T\d+[^\r\n]*C[\d.]", upper):
        return "excellon"
    return ""


def layer_kind(path: Path) -> str:
    # Format evidence wins over an extension that may be misleading.
    legacy = legacy_layer_kind(path)
    if legacy == "odb" or path.suffix.lower() in {".pdf", ".xlsx", ".xls", ".doc", ".docx", ".ppt", ".pptx", ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}:
        return legacy
    try:
        head = read_cam_header(path)
    except OSError:
        return legacy
    fmt = cam_format(head)
    if fmt == "excellon":
        return "drill"
    if fmt == "gerber":
        # Keep the filename result as independent evidence; the parser applies
        # authoritative FileFunction before its existing role-dependent handling.
        if drawing_name(path.name):
            return "gerber"
        named = descriptive_cam_kind(path.name)
        if legacy in {"other", "gerber"} and named:
            return named
        return "gerber" if legacy == "other" else legacy
    return legacy


def legacy_layer_kind(path: Path) -> str:
    name = path.name.lower()
    stem = path.stem.lower()
    joined = str(path).replace("\\", "/").lower()
    local_name = f"{path.parent.name}/{path.name}".lower()
    # Never infer CAM roles from descriptive words inside binary/document
    # filenames (for example "drill drawing.pdf").  Such files belong to the
    # manufacturing package but are not Gerber/Excellon render layers.
    if path.suffix.lower() in {".pdf", ".xlsx", ".xls", ".doc", ".docx", ".ppt", ".pptx", ".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}:
        return "other"
    content_hint = ""
    if name.endswith((".gbx", ".gbr")):
        try:
            content_hint = read_cam_header(path, 2048).lower()
        except OSError:
            content_hint = ""
    combined_hint = f"{local_name} {content_hint}"
    if any(tok in combined_hint for tok in ("solderpastetop", "top_paste", "toppaste", "topsmd", "paste_top", "smd top")):
        return "top_paste"
    if any(tok in combined_hint for tok in ("solderpastebottom", "bottom_paste", "bottompaste", "botpaste", "bottomsmd", "botsmd", "paste_bot", "smd bottom")):
        return "bottom_paste"
    if "/symbols/" in joined or "/fonts/" in joined or "/wheels/" in joined:
        return "other"
    if name == "profile" and path.parent.parent.name.lower() == "layers":
        return "other"
    if name in {"features", "features.gz", "components"} or (name == "profile" and path.parent.parent.name.lower() == "steps") or "/odb/" in joined:
        return "odb"
    # Several CAM tools export conventional extensions as complete filenames
    # (for example "gtl" instead of "board.gtl"). They are still valid
    # Gerber/Excellon files and must retain their normal layer roles.
    bare_kind = {
        "gtl": "top", "gbl": "bottom",
        "gts": "top_mask", "gbs": "bottom_mask",
        "gtp": "top_paste", "gbp": "bottom_paste",
        "gto": "top_silk", "gbo": "bottom_silk",
        "gko": "outline", "gml": "outline",
        "drl": "drill", "xln": "drill", "drd": "drill", "dri": "drill",
        "cpatt": "top", "cmask": "top_mask", "csilk": "top_silk", "ssilk": "bottom_silk",
        # JLC CAM Pro / CAM-station extensionless layer names. These are exact
        # filenames, not substring guesses, so normal files such as notes/to.txt
        # are not reclassified.
        "tl": "top", "bl": "bottom",
        "ts": "top_mask", "bs": "bottom_mask",
        "gtp": "top_paste", "gbp": "bottom_paste",
        "to": "top_silk", "bo": "bottom_silk",
        "ko": "outline", "sk": "drill",
    }.get(name)
    if bare_kind:
        return bare_kind
    # Gerber drill maps / drill drawings are documentation layers, not NC drill data.
    # Treat them as generic Gerber before the broad "drill" filename rule below,
    # otherwise legends/tables can be mistaken for thousands of physical holes.
    if name.endswith((".gbr", ".ger", ".pho", ".art")) and any(token in stem for token in ("drill_map", "drillmap", "hole_map", "holemap", "drill_drawing", "drilldrawing")):
        return "gerber"
    drill_text_name = name.endswith(".txt") and any(token in local_name for token in ("roundholes", "slotholes", "round_holes", "slot_holes", "hole", "drill", "nc"))
    if stem in {"pth", "npth", "drill", "delik", "plated", "nonplated"} or name.endswith((".drl", ".xln", ".drd", ".dri")) or is_gerber_drill_extension(path) or "drill" in local_name or "delik" in local_name or drill_text_name:
        return "drill"
    if stem in {"q", "rout", "route", "score", "vcutline", "v-cut", "profile", "outline", "edge", "mill", "cevre", "çevre", "contour", "boardoutline", "board_outline", "board-edge", "board_edge"} or name.endswith((".gko", ".gm", ".gm1", ".gml")) or (name.endswith(".gbr") and any(tok in name for tok in ("profile", "outline", "rout", "route", "score", "cevre", "çevre", "contour", "board_edge", "board-outline"))):
        return "outline"
    if stem in {"top", "toplayer", "top_layer"} or name.endswith((".gtl",)) or ("top" in name and "copper" in name):
        return "top"
    if stem in {"cpatt", "componentpattern", "component_pattern"}:
        return "top"
    if stem in {"bottom", "bot", "bottomlayer", "bottom_layer"} or name.endswith((".gbl",)) or ("bottom" in name and "copper" in name) or ("bot" in name and "copper" in name):
        return "bottom"
    if stem in {"topmask", "top_mask"} or name.endswith((".gts",)) or "topmask" in name or "soldermask_top" in name:
        return "top_mask"
    if stem == "cmask":
        return "top_mask"
    if stem in {"bottommask", "botmask", "bottom_mask"} or name.endswith((".gbs",)) or "botmask" in name or "bottommask" in name or "soldermask_bot" in name:
        return "bottom_mask"
    if stem in {"topsmd", "toppaste", "toppast", "top_paste"} or name.endswith((".gtp",)) or "toppast" in name or "topsmd" in name or "paste_top" in name:
        return "top_paste"
    if stem in {"bottomsmd", "botsmd", "bottompaste", "botpaste", "botpast", "bottom_paste"} or name.endswith((".gbp",)) or "botpast" in name or "bottomsmd" in name or "botsmd" in name or "paste_bot" in name:
        return "bottom_paste"
    if stem in {"topsilk", "top_silk"} or name.endswith((".gto",)) or "topsilk" in name or "legend_top" in name:
        return "top_silk"
    if stem == "csilk":
        return "top_silk"
    if stem in {"bottomsilk", "botsilk", "bottom_silk"} or name.endswith((".gbo",)) or "botsilk" in name or "bottomsilk" in name or "legend_bot" in name:
        return "bottom_silk"
    if stem == "ssilk":
        return "bottom_silk"
    if name.endswith(".gdd"):
        return "gerber"
    if "peelable" in name and name.endswith((".gbr", ".lj-t")):
        return "gerber"
    if name.endswith((".gbr", ".gbx", ".gtl", ".gbl", ".gko", ".gts", ".gbs", ".gtp", ".gbp", ".gto", ".gbo", ".gm", ".gm1", ".gm2", ".gm3", ".gm4", ".gm5")):
        return "gerber"
    # Safe content-signature fallback for manufacturer-specific extensions.
    # This deliberately ignores PDFs/spreadsheets and only promotes ASCII CAM
    # files that actually carry RS-274X or Excellon control records.
    try:
        if path.stat().st_size <= 32 * 1024 * 1024:
            head = read_cam_header(path, 8192).upper()
            if "%FS" in head and ("%ADD" in head or "%MO" in head or "G54D" in head):
                return "gerber"
            if "M48" in head and re.search(r"(?:^|\n)T\d+C[\d.]", head):
                return "drill"
    except OSError:
        pass
    return "other"


def is_gerber_drill_extension(path: Path) -> bool:
    name = path.name.lower()
    if not name.endswith(".d"):
        return False
    try:
        head = read_cam_header(path, 4096).upper()
    except OSError:
        return False
    if "%FS" not in head or "%ADD" not in head:
        return False
    return "D03" in head or re.search(r"%LN[^*]*(DRILL|HOLE|\.D)\*", head)


def x2_file_function(text: str) -> str | None:
    # Also recognize the explicit attribute-in-comment representation.
    values = re.findall(r"%TF\.FileFunction,([^*%]+)\*%", text, re.I)
    values += re.findall(r"(?<![A-Za-z0-9])G04\s+#@!\s*TF\.FileFunction,([^*\r\n]+)\*", text, re.I)
    normalized = {tuple(x.strip().lower() for x in v.split(",")) for v in values}
    if len(normalized) > 1:
        return "Conflict,FileFunction"  # no silent surface selection
    return values[0].strip() if values else None


def gerber_layer_name(text: str) -> str | None:
    # Many stencil/CAM outputs, especially .GBX from CircuitCAM, carry layer intent in %LN...*%
    # rather than Gerber X2 FileFunction. Example: %LNSolderPasteTop_Ready*%
    match = re.search(r"%LN([^*%]+)\*%", text, re.I)
    return match.group(1).strip() if match else None


def gerber_comment_layer_name(text: str) -> str | None:
    # JLC CAM Pro writes semantic layer identifiers in comments such as
    #   G04 -- layer:tl*
    # Keep this separate from X2 FileFunction because the short names need a
    # deliberately narrow mapping rather than broad substring inference.
    match = re.search(r"(?:^|\*)\s*G04\s+--\s*layer\s*:\s*([^*\r\n]+)\*", text, re.I)
    return match.group(1).strip() if match else None


def kind_from_layer_name(layer_name: str | None) -> str | None:
    if not layer_name:
        return None
    raw = layer_name.strip().lower()
    name = Path(raw).name
    stem = Path(name).stem
    exact = {
        "tl": "top", "bl": "bottom",
        "ts": "top_mask", "bs": "bottom_mask",
        "gtp": "top_paste", "gbp": "bottom_paste",
        "to": "top_silk", "bo": "bottom_silk",
        "ko": "outline", "sk": "drill", "drl": "drill",
        "top": "top", "bot": "bottom", "bottom": "bottom",
        "topmask": "top_mask", "botmask": "bottom_mask", "bottommask": "bottom_mask",
        "topsilk": "top_silk", "botsilk": "bottom_silk", "bottomsilk": "bottom_silk",
        "toppast": "top_paste", "toppaste": "top_paste",
        "botpast": "bottom_paste", "botpaste": "bottom_paste",
        "rout": "outline", "route": "outline", "profile": "outline",
        "outline": "outline", "cevre": "outline", "çevre": "outline",
    }
    if name in exact:
        return exact[name]
    if re.match(r"^solderpastetop(?:_|$)", name): return "top_paste"
    if re.match(r"^solderpastebottom(?:_|$)", name): return "bottom_paste"
    # %LN is a legacy load/layer name, not an X2 semantic FileFunction. Do not
    # turn drill maps/drawings into physical NC-drill layers just because their
    # display name contains the word "drill".
    if any(tok in stem for tok in ("drill_map", "drillmap", "hole_map", "holemap", "drill_drawing", "drilldrawing")):
        return None
    if name.endswith((".gtl",)): return "top"
    if name.endswith((".gbl",)): return "bottom"
    if name.endswith((".gts",)): return "top_mask"
    if name.endswith((".gbs",)): return "bottom_mask"
    if name.endswith((".gtp",)): return "top_paste"
    if name.endswith((".gbp",)): return "bottom_paste"
    if name.endswith((".gto",)): return "top_silk"
    if name.endswith((".gbo",)): return "bottom_silk"
    if name.endswith((".gko", ".gml", ".gm1")): return "outline"
    return descriptive_cam_kind(name)


def kind_from_file_function(file_function: str | None) -> str | None:
    """Exact token interpretation. Explicit non-surface/unknown roles stay 2D."""
    if not file_function:
        return None
    tokens = [x.strip().lower() for x in file_function.split(",")]
    role = tokens[0]
    if role == "copper":
        # L10 is not L1. The explicit side, not the layer number, defines the surface.
        if len(tokens) >= 3 and re.fullmatch(r"l[1-9]\d*", tokens[1]):
            return {"top": "top", "bot": "bottom", "bottom": "bottom", "inr": "gerber", "inner": "gerber"}.get(tokens[2], "gerber")
        return "gerber"
    suffix = {"soldermask": "mask", "solder_mask": "mask", "paste": "paste", "legend": "silk", "silk": "silk", "overlay": "silk"}.get(role)
    if suffix:
        side = {"top": "top", "bot": "bottom", "bottom": "bottom"}.get(tokens[1] if len(tokens)>1 else "")
        return f"{side}_{suffix}" if side else "gerber"
    if role in {"profile", "outline"}:
        return "outline"
    if role in {"plated", "nonplated"}:
        # Only declared full through-hole classes enter the existing bare-board hole model.
        if len(tokens) >= 4 and tokens[1] == "1" and tokens[2].isdigit() and int(tokens[2]) > 1 and tokens[3] == ("pth" if role == "plated" else "npth") and not any(x in {"blind", "buried", "mixed"} for x in tokens[4:]):
            return "drill"
        return "gerber"
    # Drill maps, routing, inner copper, assembly, and unrecognized functions
    # must never become an exterior surface by filename fallback.
    return "gerber"


def drill_file_function(text: str) -> str | None:
    # Excellon comment form of Gerber file attributes, not a drawing legend.
    values = re.findall(r"(?im)^\s*;\s*#@!\s*TF\.FileFunction,([^*\r\n]+)", text)
    normalized = {tuple(x.strip().lower() for x in v.split(",")) for v in values}
    if len(normalized) > 1:
        return "Conflict,FileFunction"
    return values[0].strip() if values else None


def classification_metadata(kind: str, source: str, file_function: str | None,
                            original_kind: str, name: str, legacy_hint: str | None = None) -> dict:
    conflict = original_kind not in {"gerber", "other", kind} and kind != original_kind
    if legacy_hint and legacy_hint != kind and source == "x2":
        conflict = True
    conventional = next((k for k, exts in KNOWN_EXTENSIONS.items() if Path(name.lower()).suffix in exts), None)
    if conventional and conventional != kind and source in {"x2", "excellon", "excellon_x2"}:
        conflict = True
    if file_function == "Conflict,FileFunction":
        conflict = True
    helper = drawing_name(name) or bool(file_function and re.match(r"(?i)other\s*,\s*(?:drilldrawing|drillmap|assemblydrawing)", file_function))
    tokens = [v.strip().lower() for v in (file_function or "").split(",")]
    inner = kind == "gerber" and ((len(tokens) >= 3 and tokens[0] == "copper" and tokens[2] in {"inr", "inner"}) or (not file_function and bool(re.search(r"(?:^|[-_. ])in\d+[_.-]cu$", Path(name.lower()).stem))))
    non_surface_drill = kind == "gerber" and tokens[0] in {"plated", "nonplated", "drill"}
    semantic = "inner_copper" if inner else "auxiliary" if helper else "non_surface_drill" if non_surface_drill else kind
    ambiguous = kind == "gerber" and not helper and not inner
    basis = {"x2": "X2 FileFunction", "excellon_x2": "Excellon FileFunction", "comment": "CAM katman yorumu", "ln": "Gerber LN katman adı", "filename": "Dosya adı / uzantı", "excellon": "Excellon formatı", "generic": "Genel CAM verisi"}.get(source, source)
    reason = basis + (f": {file_function}" if file_function else "")
    if conflict:
        reason += f"; dosya adı / katman adı ile çelişki (ilk rol: {original_kind})"
    if helper:
        reason += "; yardımcı teknik çizim"
    if inner:
        reason += "; iç bakır, yalnızca 2D görünüm"
    if ambiguous:
        reason += "; fiziksel rol belirsiz veya bu sürümde desteklenmiyor"
    if kind == "outline" and Path(name.lower()).suffix in {".gm", ".gm1"} and source != "x2":
        reason += "; mekanik profil adayı, doğrulama gerekli"
        ambiguous = True
    return {"basis": source, "reason": reason, "conflict": conflict, "needsReview": conflict or ambiguous, "auxiliary": helper, "semanticRole": semantic, "initialKind": original_kind}


KNOWN_EXTENSIONS = {
    "top": (".gtl",),
    "bottom": (".gbl",),
    "top_mask": (".gts",),
    "bottom_mask": (".gbs",),
    "top_paste": (".gtp",),
    "bottom_paste": (".gbp",),
    "top_silk": (".gto",),
    "bottom_silk": (".gbo",),
    "drill": (".drl", ".xln", ".drd", ".dri", ".d"),
    "outline": (".gko", ".gm1", ".gml"),
}


def layer_detection(path: Path, layer: dict, initial_kind: str) -> dict:
    kind = layer.get("kind") or initial_kind
    meta = layer.get("meta") or {}
    info = meta.get("classification") or classification_metadata(kind, "filename" if kind != "gerber" else "generic", None, initial_kind, path.name)
    score = {"x2": 98, "excellon_x2": 98, "comment": 90, "ln": 88, "excellon": 94, "filename": 88, "generic": 55}.get(info["basis"], 55)
    if info["needsReview"]:
        score = min(score, 69)
    return {**info, "kind": kind, "confidence": score,
            "fileFunction": meta.get("x2FileFunction") or meta.get("commentLayerName") or meta.get("lnLayerName") or ""}


COLORS = {
    "top": "#d8b247",
    "bottom": "#66b36a",
    "top_mask": "#39a86b",
    "bottom_mask": "#2f8f60",
    "top_paste": "#c8c8c8",
    "bottom_paste": "#a9a9a9",
    "top_silk": "#ffffff",
    "bottom_silk": "#e6e6e6",
    "drill": "#7dd3fc",
    "outline": "#ff4c4c",
    "odb": "#d8b247",
    "gerber": "#7aa7ff",
}


def discover_project(project_dir: Path, progress=None, job_id: str | None = None) -> dict:
    files = [p for p in project_dir.rglob("*") if p.is_file() and "/.git/" not in str(p).replace("\\", "/")]
    layers = []
    counts = Counter()
    total_files = max(1, len(files))
    parsed_objects = 0
    if progress:
        progress(stage="scan", percent=42, message=f"{len(files)} dosya bulundu; katman adayları taranıyor.", totalFiles=len(files), fileIndex=0, layerCount=0, objectCount=0)
    for file_index, path in enumerate(files, start=1):
        check_open_cancel(job_id)
        if progress:
            progress(stage="parse", percent=44 + int(44 * file_index / total_files), message="Katman işleniyor.", currentFile=path.name, fileIndex=file_index, totalFiles=len(files), layerCount=len(layers), objectCount=parsed_objects)
        kind = layer_kind(path)
        counts[kind] += 1
        if kind == "odb" and path.name.lower() not in {"features", "features.gz", "profile"}:
            continue
        if kind == "other":
            continue
        layer = parse_layer(path, kind)
        if layer and layer["objects"]:
            layer["meta"]["layerDetection"] = layer_detection(path, layer, kind)
            layers.append(layer)
            parsed_objects += len(layer.get("objects") or [])
            if progress:
                progress(stage="parse", percent=44 + int(44 * file_index / total_files), message=f"{len(layer.get('objects') or []):,} obje işlendi.", currentFile=path.name, fileIndex=file_index, totalFiles=len(files), layerCount=len(layers), objectCount=parsed_objects)
    if not layers:
        raise ValueError("Görüntülenebilir Gerber/ODB++ features/Drill layer bulunamadı.")

    outline_layers = [l for l in layers if l.get("bounds") and l["kind"] == "outline"]
    all_bounds = merge_bounds([l["bounds"] for l in layers if l.get("bounds")])
    # A manufacturing package can contain both the final panel perimeter and
    # smaller ROUTING/GKO cut-outs.  Merging or preferring a filename such as
    # "rout" makes the reported board size wrong.  The outermost usable
    # profile is the largest single outline bounding box; inner routes remain
    # visible as their own layers but do not define the board envelope.
    def _bounds_area(layer):
        b = layer.get("bounds") or {}
        return max(0.0, float(b.get("maxX", 0)) - float(b.get("minX", 0))) * max(0.0, float(b.get("maxY", 0)) - float(b.get("minY", 0)))
    board_layer = max(outline_layers, key=_bounds_area) if outline_layers else None
    board_bounds = dict(board_layer["bounds"]) if board_layer else None
    functional_kinds = {"top", "bottom", "top_mask", "bottom_mask", "top_paste", "bottom_paste", "top_silk", "bottom_silk", "drill", "outline"}
    functional_bounds = merge_bounds([l["bounds"] for l in layers if l.get("bounds") and l.get("kind") in functional_kinds])
    fit_bounds = board_bounds or functional_bounds or all_bounds
    bounds_source = "outline_outer" if board_bounds else ("functional_data" if functional_bounds else "data")
    bounds = all_bounds
    for idx, layer in enumerate(layers):
        layer["id"] = f"L{idx+1:03d}"
        layer["visible"] = True
        if layer["kind"] in {"top", "bottom", "top_paste", "bottom_paste", "top_silk", "bottom_silk", "drill", "outline"}:
            layer["opacity"] = 1.0
        elif layer["kind"] in {"top_mask", "bottom_mask"}:
            layer["opacity"] = 0.35
        else:
            layer["opacity"] = 0.82
        layer["color"] = COLORS.get(layer["kind"], "#6ea8ff")

    return {
        "projectId": uuid.uuid4().hex[:10].upper(),
        "summary": {
            "fileCount": len(files),
            "layerCount": len(layers),
            "objectCount": sum(len(l["objects"]) for l in layers),
            "bounds": bounds,
            "dataBounds": all_bounds,
            "boardBounds": board_bounds,
            "fitBounds": fit_bounds,
            "boardOutlineLayer": board_layer.get("name") if board_layer else None,
            "widthMm": round(board_bounds["maxX"] - board_bounds["minX"], 3) if board_bounds else 0,
            "heightMm": round(board_bounds["maxY"] - board_bounds["minY"], 3) if board_bounds else 0,
            "dataWidthMm": round(all_bounds["maxX"] - all_bounds["minX"], 3) if all_bounds else 0,
            "dataHeightMm": round(all_bounds["maxY"] - all_bounds["minY"], 3) if all_bounds else 0,
            "boundsSource": bounds_source,
            "evidence": dict(counts),
        },
        "layers": layers,
    }



def _layer_display_defaults(layer: dict, index: int) -> None:
    layer["id"] = f"L{index:03d}"
    layer["visible"] = True
    if layer["kind"] in {"top", "bottom", "top_paste", "bottom_paste", "top_silk", "bottom_silk", "drill", "outline"}:
        layer["opacity"] = 1.0
    elif layer["kind"] in {"top_mask", "bottom_mask"}:
        layer["opacity"] = 0.35
    else:
        layer["opacity"] = 0.82
    layer["color"] = COLORS.get(layer["kind"], "#6ea8ff")


def compact_layer_transport(layer: dict) -> dict:
    """Remove repeated default render metadata from async Viewer JSON.

    Geometry is untouched. Gerber draw objects repeat the same aperture label,
    positive polarity and round line cap hundreds of thousands of times in
    production panels. The frontend already treats missing polarity/cap as
    dark/round; keep the D-code-to-aperture label once per layer so inspector
    text remains available without paying the per-object JSON/heap cost.
    """
    dcode_apertures: dict[str, str] = {}
    for obj in layer.get("objects") or []:
        dcode = obj.get("dcode")
        aperture = obj.get("aperture")
        if dcode and aperture:
            dcode_apertures.setdefault(str(dcode), str(aperture))
        obj.pop("aperture", None)
        if obj.get("pol") == "dark":
            obj.pop("pol", None)
        if obj.get("cap") == "round":
            obj.pop("cap", None)
        # Transport polygon points as a flat numeric array.  The coordinate
        # values are unchanged; only the JSON/JS representation is compacted.
        # ``p`` = [x0,y0,x1,y1,...]. The browser keeps this packed form in the
        # hot Viewer path and materializes legacy ``pts`` objects only on demand.
        pts = obj.get("pts")
        if obj.get("type") == "poly" and isinstance(pts, list) and pts and isinstance(pts[0], dict):
            flat: list[float] = []
            extend = flat.extend
            for point in pts:
                extend((point.get("x", 0.0), point.get("y", 0.0)))
            obj["p"] = flat
            obj.pop("pts", None)
    if dcode_apertures:
        layer.setdefault("meta", {})["dcodeApertures"] = dcode_apertures
    # Absolute server paths are not used by the browser and needlessly expose
    #/duplicate long temporary paths in saved project payloads.
    layer.pop("path", None)
    return layer


def json_bytes(obj, *, compact: bool = True) -> bytes:
    if orjson is not None:
        return orjson.dumps(obj, option=orjson.OPT_NON_STR_KEYS)
    if compact:
        return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return json.dumps(obj, ensure_ascii=False, allow_nan=False).encode("utf-8")


RENDER_GEOMETRY_MAGIC = b"ARXGEO3\x00"
RENDER_GEOMETRY_VERSION = 1
RENDER_GEOMETRY_HEADER = struct.Struct("<8s14I")  # 64 bytes, little-endian


def _align8(value: int) -> int:
    return (int(value) + 7) & ~7


def _array_bytes(values: array.array) -> bytes:
    if sys.byteorder != "little":
        values.byteswap()
    return values.tobytes()


def write_render_layer_binary(layer: dict, path: Path) -> dict:
    """Pack one render layer in one object pass using lossless Float64 arrays."""
    objects = layer.get("objects") or []
    count = len(objects)
    types = bytearray()
    flags = bytearray()
    geom = array.array("d")
    poly_offsets = array.array("I")
    poly_counts = array.array("I")
    poly_coords = array.array("d")
    pair_pos = 0

    for obj in objects:
        t = obj.get("type")
        tc = 1 if t == "line" else 2 if t == "poly" else 3 if t == "rect" else 4 if t == "oval" else 5 if (t == "circle" or isinstance(obj.get("r"), (int, float))) else 0
        if tc == 0:
            raise ValueError(f"Binary render transport: desteklenmeyen obje tipi {t!r}")
        types.append(tc)
        fl = 1 if obj.get("pol") == "clear" else 0
        cap = obj.get("cap") or "round"
        if cap == "butt": fl |= 2
        elif cap == "square": fl |= 4
        if obj.get("fillLine"): fl |= 8
        flags.append(fl)

        if tc == 1:
            geom.extend((float(obj.get("x1") or 0), float(obj.get("y1") or 0), float(obj.get("x2") or 0), float(obj.get("y2") or 0), float(obj.get("w") or 0), 0.0))
        elif tc in {3, 4}:
            geom.extend((float(obj.get("x") or 0), float(obj.get("y") or 0), float(obj.get("w") or 0), float(obj.get("h") or 0), 0.0, 0.0))
        elif tc == 5:
            geom.extend((float(obj.get("x") or 0), float(obj.get("y") or 0), float(obj.get("r") or 0), 0.0, 0.0, 0.0))
        else:
            geom.extend((0.0, 0.0, 0.0, 0.0, 0.0, 0.0))

        poly_offsets.append(pair_pos)
        if tc == 2:
            packed = obj.get("p")
            if isinstance(packed, list):
                cnt = len(packed) // 2
                poly_coords.fromlist(packed)
            elif isinstance(packed, tuple):
                cnt = len(packed) // 2
                poly_coords.extend(packed)
            else:
                pts = obj.get("pts") or []
                cnt = len(pts)
                for point in pts:
                    poly_coords.extend((float(point.get("x") or 0), float(point.get("y") or 0)))
            poly_counts.append(cnt)
            pair_pos += cnt
        else:
            poly_counts.append(0)

    poly_vertices = pair_pos
    header_size = RENDER_GEOMETRY_HEADER.size
    types_offset = header_size
    flags_offset = types_offset + count
    geom_offset = _align8(flags_offset + count)
    poly_offset_offset = geom_offset + count * 6 * 8
    poly_count_offset = poly_offset_offset + count * 4
    poly_coords_offset = _align8(poly_count_offset + count * 4)
    byte_length = poly_coords_offset + poly_vertices * 2 * 8
    revision = int(layer.get("geometryRevision") or 0)

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        fh.write(RENDER_GEOMETRY_HEADER.pack(
            RENDER_GEOMETRY_MAGIC, RENDER_GEOMETRY_VERSION, header_size,
            count, poly_vertices, revision, 0, types_offset, flags_offset,
            geom_offset, poly_offset_offset, poly_count_offset,
            poly_coords_offset, byte_length, 0,
        ))
        fh.write(types); fh.write(flags)
        if fh.tell() < geom_offset: fh.write(b"\x00" * (geom_offset - fh.tell()))
        fh.write(_array_bytes(geom))
        fh.write(_array_bytes(poly_offsets)); fh.write(_array_bytes(poly_counts))
        if fh.tell() < poly_coords_offset: fh.write(b"\x00" * (poly_coords_offset - fh.tell()))
        fh.write(_array_bytes(poly_coords))
        if fh.tell() != byte_length:
            raise ValueError(f"Binary render transport byte mismatch: {fh.tell()} != {byte_length}")

    return {"id": layer.get("id"), "revision": revision, "objects": count,
            "polyVertices": poly_vertices, "bytes": byte_length,
            "formatVersion": RENDER_GEOMETRY_VERSION}


def discover_project_to_json(project_dir: Path, output_path: Path, job: str, progress=None, job_id: str | None = None) -> dict:
    """Parse one CAM layer at a time and serialize it before parsing the next.

    The normal in-memory report is useful for tests and synchronous compatibility,
    but retaining several million polygon point dictionaries across all layers can
    push a production panel above 1 GB peak RSS. The Viewer async import only needs
    the final cam_view.json, so keep at most one parsed layer resident here.
    """
    files = [p for p in project_dir.rglob("*") if p.is_file() and "/.git/" not in str(p).replace("\\", "/")]
    counts = Counter()
    total_files = max(1, len(files))
    parsed_objects = 0
    layer_infos: list[dict] = []
    tmp_dir = output_path.parent / ".layer_stream"
    shutil.rmtree(tmp_dir, ignore_errors=True)
    tmp_dir.mkdir(parents=True, exist_ok=True)
    layer_paths: list[Path] = []
    render_dir = output_path.parent / "render_geometry"
    shutil.rmtree(render_dir, ignore_errors=True)
    render_dir.mkdir(parents=True, exist_ok=True)
    render_layers: list[dict] = []
    if progress:
        progress(stage="scan", percent=42, message=f"{len(files)} dosya bulundu; katman adayları taranıyor.", totalFiles=len(files), fileIndex=0, layerCount=0, objectCount=0)
    try:
        for file_index, path in enumerate(files, start=1):
            check_open_cancel(job_id)
            if progress:
                progress(stage="parse", percent=44 + int(44 * file_index / total_files), message="Katman işleniyor.", currentFile=path.name, fileIndex=file_index, totalFiles=len(files), layerCount=len(layer_paths), objectCount=parsed_objects)
            kind = layer_kind(path)
            counts[kind] += 1
            if kind == "odb" and path.name.lower() not in {"features", "features.gz", "profile"}:
                continue
            if kind == "other":
                continue
            layer = parse_layer(path, kind)
            if not layer or not layer.get("objects"):
                continue
            layer["meta"]["layerDetection"] = layer_detection(path, layer, kind)
            _layer_display_defaults(layer, len(layer_paths) + 1)
            obj_count = len(layer.get("objects") or [])
            parsed_objects += obj_count
            # Keep only summary/bounds metadata in RAM. Serialize the heavy object
            # array while this is the sole active layer, then release it.
            layer_infos.append({
                "name": layer.get("name"), "kind": layer.get("kind"),
                "bounds": dict(layer.get("bounds") or {}), "objectCount": obj_count,
            })
            lp = tmp_dir / f"layer_{len(layer_paths)+1:04d}.json"
            compact_layer_transport(layer)
            render_meta = write_render_layer_binary(layer, render_dir / f"{layer['id']}.bin")
            render_layers.append(render_meta)
            lp.write_bytes(json_bytes(layer))
            layer_paths.append(lp)
            if progress:
                progress(stage="parse", percent=44 + int(44 * file_index / total_files), message=f"{obj_count:,} obje işlendi.", currentFile=path.name, fileIndex=file_index, totalFiles=len(files), layerCount=len(layer_paths), objectCount=parsed_objects)
            del layer
            if obj_count >= 20000:
                gc.collect()
        if not layer_paths:
            raise ValueError("Görüntülenebilir Gerber/ODB++ features/Drill layer bulunamadı.")

        def area(info: dict) -> float:
            b = info.get("bounds") or {}
            return max(0.0, float(b.get("maxX", 0)) - float(b.get("minX", 0))) * max(0.0, float(b.get("maxY", 0)) - float(b.get("minY", 0)))
        outline_layers = [l for l in layer_infos if l.get("bounds") and l.get("kind") == "outline"]
        all_bounds = merge_bounds([l["bounds"] for l in layer_infos if l.get("bounds")])
        board_layer = max(outline_layers, key=area) if outline_layers else None
        board_bounds = dict(board_layer["bounds"]) if board_layer else None
        functional_kinds = {"top", "bottom", "top_mask", "bottom_mask", "top_paste", "bottom_paste", "top_silk", "bottom_silk", "drill", "outline"}
        functional_bounds = merge_bounds([l["bounds"] for l in layer_infos if l.get("bounds") and l.get("kind") in functional_kinds])
        fit_bounds = board_bounds or functional_bounds or all_bounds
        summary = {
            "fileCount": len(files), "layerCount": len(layer_paths), "objectCount": parsed_objects,
            "bounds": all_bounds, "dataBounds": all_bounds, "boardBounds": board_bounds, "fitBounds": fit_bounds,
            "boardOutlineLayer": board_layer.get("name") if board_layer else None,
            "widthMm": round(board_bounds["maxX"] - board_bounds["minX"], 3) if board_bounds else 0,
            "heightMm": round(board_bounds["maxY"] - board_bounds["minY"], 3) if board_bounds else 0,
            "dataWidthMm": round(all_bounds["maxX"] - all_bounds["minX"], 3) if all_bounds else 0,
            "dataHeightMm": round(all_bounds["maxY"] - all_bounds["minY"], 3) if all_bounds else 0,
            "boundsSource": "outline_outer" if board_bounds else ("functional_data" if functional_bounds else "data"),
            "evidence": dict(counts),
        }
        project_id = uuid.uuid4().hex[:10].upper()
        # Concatenate all already-aligned layer stores into one binary payload.
        # One Worker fetch is substantially cheaper than 10-30 separate layer
        # requests on large production panels, and TypedArray views can point
        # directly into this single ArrayBuffer without copying.
        render_binary = output_path.parent / "render_geometry.bin"
        offset = 0
        with render_binary.open("wb") as dst:
            for item in render_layers:
                item["offset"] = offset
                src_path = render_dir / f"{item['id']}.bin"
                with src_path.open("rb") as src:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                offset += int(item.get("bytes") or 0)
        render_manifest = {
            "format": "ardenix.render-geometry",
            "version": RENDER_GEOMETRY_VERSION,
            "jobId": job,
            "projectId": project_id,
            "bounds": all_bounds,
            "layerCount": len(render_layers),
            "objectCount": parsed_objects,
            "totalBytes": offset,
            "layers": render_layers,
        }
        (output_path.parent / "render_geometry_manifest.json").write_bytes(json_bytes(render_manifest))
        # Assemble the final JSON by copying already serialized layer files. No
        # giant report string or all-layers Python graph is recreated here.
        with output_path.open("wb") as out:
            prefix = json_bytes({"projectId": project_id, "summary": summary})
            out.write(prefix[:-1]); out.write(b',"layers":[')
            for idx, lp in enumerate(layer_paths):
                if idx: out.write(b',')
                with lp.open("rb") as src:
                    shutil.copyfileobj(src, out, length=1024 * 1024)
            out.write(b'],"jobId":'); out.write(json_bytes(job)); out.write(b'}')
        return {"projectId": project_id, "summary": summary, "layers": [], "jobId": job}
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
        shutil.rmtree(render_dir, ignore_errors=True)

def parse_layer(path: Path, kind: str) -> dict | None:
    if kind == "odb":
        return parse_odb_features(path, kind)
    fmt = cam_format(read_cam_header(path))
    if fmt == "excellon":
        return parse_drill(path, kind)
    if fmt == "gerber" or kind != "drill":
        return parse_gerber(path, kind)
    # Compatibility with older headerless NC files; drill information sheets
    # are not NC geometry.
    if drawing_name(path.name):
        return None
    return parse_drill(path, kind)


def unsupported_gerber_features(text: str) -> list[str]:
    """Return geometry-affecting constructs this renderer must not silently ignore."""
    upper = text.upper()
    unsupported: list[str] = []
    # %AB aperture blocks and %LM/%LR/%LS aperture transforms are interpreted by parse_gerber.
    # SR step-repeat is interpreted by parse_gerber.  Unsupported transforms
    # inside an SR block are still caught independently below.
    # Legacy image transformations are accepted only in identity form.  A
    # non-identity transform must never be shown as if it were normal geometry.
    for body in re.findall(r"%MI([^%]*)%", upper, flags=re.S):
        vals = [float(v) for v in re.findall(r"[ABXY]([+\-]?\d+(?:\.\d+)?)", body)]
        if any(abs(v) > 1e-12 for v in vals):
            unsupported.append("MI image mirror"); break
    for body in re.findall(r"%OF([^%]*)%", upper, flags=re.S):
        vals = [float(v) for v in re.findall(r"[ABXY]([+\-]?\d+(?:\.\d+)?)", body)]
        if any(abs(v) > 1e-12 for v in vals):
            unsupported.append("OF image offset"); break
    for body in re.findall(r"%SF([^%]*)%", upper, flags=re.S):
        vals = [float(v) for v in re.findall(r"[ABXY]([+\-]?\d+(?:\.\d+)?)", body)]
        if any(abs(v - 1.0) > 1e-12 for v in vals):
            unsupported.append("SF image scale"); break
    return list(dict.fromkeys(unsupported))


def parse_gerber(path: Path, kind: str) -> dict | None:
    text = path.read_text(errors="ignore")
    unsupported = unsupported_gerber_features(text)
    if unsupported:
        raise ValueError(
            f"{path.name}: desteklenmeyen Gerber geometri özelliği bulundu ({', '.join(unsupported)}). "
            "Eksik/kısmi görüntü üretmek yerine yükleme durduruldu."
        )
    file_function = x2_file_function(text)
    ln_layer_name = gerber_layer_name(text)
    comment_layer_name = gerber_comment_layer_name(text)
    x2_kind = kind_from_file_function(file_function)
    ln_kind = kind_from_layer_name(ln_layer_name)
    comment_kind = kind_from_layer_name(comment_layer_name)
    original_kind = kind
    basis = "filename" if kind != "gerber" else "generic"
    if file_function:
        kind = x2_kind or "gerber"
        basis = "x2"
    elif drawing_name(path.name):
        kind = "gerber"
        basis = "filename"
    elif comment_kind:
        kind = comment_kind
        basis = "comment"
    elif ln_kind:
        kind = ln_kind
        basis = "ln"
    # A Gerber called "drill map" is never physical drill data. A Gerber with
    # a drill-like name alone is not sufficient evidence unless legacy .d or NC extension.
    if kind == "drill" and not file_function and Path(path.name.lower()).suffix not in {".d", ".drl", ".xln", ".drd"} and comment_kind != "drill" and ln_kind != "drill":
        kind = "gerber"
        basis = "generic"
    # Explicit auxiliary filename + conflicting metadata: quarantine rather than drill or surface.
    if drawing_name(path.name) and kind != "gerber":
        kind = "gerber"
    classification = classification_metadata(kind, basis, file_function, original_kind, path.name, comment_kind or ln_kind)
    if drawing_name(path.name) and x2_kind not in {None, "gerber"}:
        classification.update(conflict=True, needsReview=True)
        classification["reason"] += "; yardımcı dosya adı ile X2 çelişiyor"
    fmt = parse_format(text)
    unit_scale_ap = 25.4 if fmt["unit"] == "inch" else 1.0
    macros = parse_aperture_macros(text, fmt)
    apertures, has_dup_add = _parse_apertures_with_meta(text, fmt, macros)
    need_stream_add = has_dup_add or ("%AB" in text.upper())
    objects = []
    sr_state: dict | None = None
    ab_stack: list[dict] = []
    sr_blocks = 0
    sr_instances = 0

    def emit(obj: dict) -> None:
        if ab_stack:
            target = ab_stack[-1]["objects"]
        elif sr_state is not None:
            target = sr_state["objects"]
        else:
            target = objects
        target.append(obj)
        # Guard buffered AB/SR blocks and the final expanded layer.
        if len(target) >= MAX_OBJECTS_PER_LAYER:
            raise ValueError(
                f"{path.name}: tek katmanda {MAX_OBJECTS_PER_LAYER:,}+ render objesi oluştu. "
                "Katmanı sessizce kırpmamak için yükleme durduruldu."
            )

    def translate_obj(obj: dict, dx: float, dy: float) -> dict:
        if abs(dx) < 1e-15 and abs(dy) < 1e-15:
            if obj.get("type") != "poly":
                return dict(obj)
            if isinstance(obj.get("p"), list):
                return {**obj, "p": list(obj.get("p") or [])}
            return {**obj, "pts": [dict(pt) for pt in obj.get("pts", [])]}
        out = dict(obj)
        for key in ("x", "x1", "x2"):
            if key in out: out[key] = float(out[key]) + dx
        for key in ("y", "y1", "y2"):
            if key in out: out[key] = float(out[key]) + dy
        if "p" in out and isinstance(out.get("p"), list):
            src = out.get("p") or []
            packed = [0.0] * len(src)
            for idx in range(0, len(src) - 1, 2):
                packed[idx] = float(src[idx]) + dx
                packed[idx + 1] = float(src[idx + 1]) + dy
            out["p"] = packed
        elif "pts" in out:
            out["pts"] = [{**pt, "x": float(pt.get("x", 0.0)) + dx, "y": float(pt.get("y", 0.0)) + dy} for pt in out.get("pts", [])]
        return out

    def flush_sr() -> None:
        nonlocal sr_state, sr_blocks, sr_instances
        if sr_state is None:
            return
        base = sr_state.get("objects", [])
        xr = int(sr_state.get("x", 1)); yr = int(sr_state.get("y", 1))
        istep = float(sr_state.get("i", 0.0)); jstep = float(sr_state.get("j", 0.0))
        projected = len(objects) + len(base) * xr * yr
        if projected >= MAX_OBJECTS_PER_LAYER:
            raise ValueError(
                f"{path.name}: SR açılımı {projected:,} render objesi oluşturuyor; "
                f"katman limiti {MAX_OBJECTS_PER_LAYER:,}. Eksik görüntü üretmek yerine yükleme durduruldu."
            )
        # Gerber SR accumulates the graphical objects in the block and repeats
        # them first in +Y, then in +X. Preserve object/polarity order within
        # each instance because clear/dark order can affect the image.
        for xi in range(xr):
            for yi in range(yr):
                dx, dy = xi * istep, yi * jstep
                for obj in base:
                    objects.append(translate_obj(obj, dx, dy))
        sr_blocks += 1
        sr_instances += xr * yr
        sr_state = None
    current_d: str | None = None
    current_x: float | None = None
    current_y: float | None = None
    current_op: str | None = None
    interpolation = "linear"
    quadrant_mode = "multi"
    polarity = "dark"
    image_polarity = "positive"
    ap_mirror = "N"
    ap_rot = 0.0
    ap_scale = 1.0
    ap_xform_active = False
    x2_aper_attrs: dict[str, str] = {}
    x2_obj_attrs: dict[str, str] = {}
    x2_seen_aper_funcs: set[str] = set()
    x2_seen_nets: set[str] = set()
    x2_seen_components: set[str] = set()
    x2_attr_events = 0
    in_region = False
    region_points: list[tuple[float, float]] = []
    modal_draw = modal_move = modal_flash = g54_count = region_count = 0
    command_draw = command_move = command_flash = 0

    # Hot-loop regexes: compile once per layer instead of routing hundreds of
    # thousands of commands through the global re cache/compiler wrapper.
    sr_x_re = re.compile(r"X(\d+)")
    sr_y_re = re.compile(r"Y(\d+)")
    sr_i_re = re.compile(r"I([+\-]?\d+(?:\.\d+)?)")
    sr_j_re = re.compile(r"J([+\-]?\d+(?:\.\d+)?)")
    ab_open_re = re.compile(r"ABD(\d+)", re.I)
    add_stmt_re = re.compile(r"ADD(\d+)([^,*%]+)(?:,(.*))?$", re.I)
    float_val_re = re.compile(r"([+\-]?\d+(?:\.\d+)?)")
    g54_re = re.compile(r"G54D(\d+)", re.I)
    d_only_re = re.compile(r"D(\d+)", re.I)
    coord_cmd_re = re.compile(
        r"(?:X([+\-]?\d+))?"
        r"(?:Y([+\-]?\d+))?"
        r"(?:I([+\-]?\d+))?"
        r"(?:J([+\-]?\d+))?"
        r".*?(?:D(0?[123]))?$",
        re.I,
    )

    # Coordinate decoding is one of the hottest paths on dense CAM output.
    # Build decoders once per file instead of recomputing format widths, zero
    # suppression mode, powers of ten and unit conversion for every X/Y/I/J.
    # The arithmetic/order intentionally mirrors coord_to_mm so output floats
    # remain bit-for-bit stable for regression hashing.
    trailing_zero = str(fmt.get("zeroMode", "L")).upper().startswith("T")
    unit_factor = 25.4 if fmt["unit"] == "inch" else 1.0

    def make_coord_decoder(int_digits: int, decimals: int):
        width = max(1, int(int_digits) + int(decimals))
        divisor = 10 ** int(decimals)
        if trailing_zero:
            def decode(raw: str) -> float:
                sign = -1 if raw[0] == "-" else 1
                digits = raw[1:] if raw[0] in "+-" else raw
                if not digits:
                    return 0.0
                missing = width - len(digits)
                if missing > 0:
                    digits = digits + ("0" * missing)
                return (sign * int(digits) / divisor) * unit_factor
            return decode

        if unit_factor == 1.0:
            def decode(raw: str) -> float:
                return int(raw) / divisor
            return decode

        def decode(raw: str) -> float:
            return (int(raw) / divisor) * unit_factor
        return decode

    decode_x = make_coord_decoder(fmt["x_int"], fmt["x_dec"])
    decode_y = make_coord_decoder(fmt["y_int"], fmt["y_dec"])

    # Pre-cache aperture annotation strings per (dcode, id(ap)) to avoid
    # formatting & interning identical labels hundreds of thousands of times.
    annot_cache: dict[tuple[str | None, int], tuple[str | None, str | None]] = {}

    def fast_annotate(obj: dict, dcode: str | None, ap: dict) -> None:
        key = (dcode, id(ap))
        cached = annot_cache.get(key)
        if cached is None:
            dc_s = sys.intern(f"D{dcode}") if dcode else None
            shape = ap.get("shape", "C")
            w = float(ap.get("w", 0.0) or 0.0)
            h = float(ap.get("h", w) or w)
            if shape == "P":
                shape = f"P{int(ap.get('vertices', 3) or 3)}"
            elif shape == "AM":
                shape = f"AM:{ap.get('macro', 'MACRO')}"
            elif shape == "AB":
                shape = "AB"
            ap_s = sys.intern(f"{shape} {w:.3f}x{h:.3f}mm") if w else None
            cached = (dc_s, ap_s)
            if len(annot_cache) < 4096:
                annot_cache[key] = cached
        dc_s, ap_s = cached
        if dc_s is not None:
            obj["dcode"] = dc_s
        if ap_s is not None:
            obj["aperture"] = ap_s

    def flush_region_contour() -> None:
        nonlocal region_points, region_count
        if len(region_points) >= 3:
            if region_points[0] != region_points[-1]:
                region_points.append(region_points[0])
            packed_region: list[float] = []
            extend_region = packed_region.extend
            for rx, ry in region_points:
                extend_region((rx, ry))
            emit({"type": "poly", "p": packed_region, "pol": polarity})
            region_count += 1
        region_points = []

    def effective_draw_aperture(ap: dict) -> dict:
        if abs(ap_scale - 1.0) <= 1e-12 and abs(ap_rot) <= 1e-12:
            return ap
        w = float(ap.get("w", 0.18)) * ap_scale
        h = float(ap.get("h", w)) * ap_scale
        if ap.get("shape") == "R" and int(round(ap_rot / 90.0)) % 2:
            w, h = h, w
        return {**ap, "w": w, "h": h}

    def emit_flash(fx: float, fy: float) -> None:
        ap = apertures.get(current_d or "", {"shape": "C", "w": 0.18, "h": 0.18})
        if ap.get("shape") == "AB":
            blk_objs = ap.get("objects") or ()
            active_target = ab_stack[-1]["objects"] if ab_stack else (sr_state["objects"] if sr_state is not None else objects)
            if len(active_target) + len(blk_objs) >= MAX_OBJECTS_PER_LAYER:
                raise ValueError(
                    f"{path.name}: AB blok açılımı katman limitini ({MAX_OBJECTS_PER_LAYER:,}) aşıyor."
                )
            for src_obj in blk_objs:
                obj = _transform_local_obj(src_obj, ap_mirror, ap_rot, ap_scale, fx, fy) if ap_xform_active else translate_obj(src_obj, fx, fy)
                src_clear = (src_obj.get("pol") == "clear")
                eff_clear = (not src_clear) if polarity == "clear" else src_clear
                obj["pol"] = "clear" if eff_clear else "dark"
                if not obj.get("dcode") and current_d:
                    fast_annotate(obj, current_d, ap)
                emit(obj)
            return
        if not ap_xform_active:
            raw_objs = flash_objects(fx, fy, ap)
        else:
            raw_objs = [
                _transform_local_obj(o, ap_mirror, ap_rot, ap_scale, fx, fy)
                for o in flash_objects(0.0, 0.0, ap)
            ]
        for obj in raw_objs:
            local_clear = bool(obj.pop("_localClear", False))
            obj["pol"] = ("clear" if polarity == "dark" else "dark") if local_clear else polarity
            fast_annotate(obj, current_d, ap)
            emit(obj)

    for cmd in split_gerber_commands(text, include_add=need_stream_add):
        if not cmd:
            continue
        # Dense CAM output is overwhelmingly coordinate traffic.  Avoid
        # running every ordinary X/Y/I/J record through the extended/G-code
        # directive ladder; those records can go straight to the coordinate
        # matcher.  Directive/modal records retain the exact legacy path.
        fast_coord = (cmd[0] in "XYIJxyij") and len(cmd) > 1 and (cmd[1] in "0123456789+-")
        if not fast_coord:
            up = cmd.upper()

            if up.startswith("SR"):
                body = up[2:].strip()
                # A modern empty %SR*% closes the block. Legacy CAM systems also
                # frequently use X1Y1 (often with stale I/J values) as the close.
                if not body:
                    flush_sr()
                    current_x = current_y = None
                    continue
                mx = sr_x_re.search(body); my = sr_y_re.search(body)
                mi = sr_i_re.search(body); mj = sr_j_re.search(body)
                xr = int(mx.group(1)) if mx else 1; yr = int(my.group(1)) if my else 1
                if xr <= 0 or yr <= 0:
                    raise ValueError(f"{path.name}: geçersiz SR tekrar sayısı X{xr} Y{yr}.")
                if xr == 1 and yr == 1:
                    flush_sr()
                    current_x = current_y = None
                    continue
                # Starting a new SR implicitly terminates a previous one in legacy
                # files. Distances are decimal MO units, not FS coordinate fields.
                flush_sr()
                scale = 25.4 if fmt["unit"] == "inch" else 1.0
                sr_state = {
                    "x": xr, "y": yr,
                    "i": (float(mi.group(1)) if mi else 0.0) * scale,
                    "j": (float(mj.group(1)) if mj else 0.0) * scale,
                    "objects": [],
                }
                current_x = current_y = None
                continue

            if up.startswith("ADD"):
                m_add = add_stmt_re.fullmatch(cmd)
                if m_add:
                    code_s, shape_s, params_s = m_add.group(1), m_add.group(2).strip().upper(), (m_add.group(3) or "")
                    apertures[code_s] = _parse_add_definition(shape_s, params_s, macros, unit_scale_ap)
                    annot_cache.clear()
                continue

            if up.startswith("AB"):
                if in_region:
                    flush_region_contour()
                    in_region = False
                m_ab = ab_open_re.fullmatch(up)
                if m_ab:
                    if len(ab_stack) >= MAX_AB_DEPTH:
                        raise ValueError(f"{path.name}: iç içe AB blok derinliği sınırı ({MAX_AB_DEPTH}) aşıldı.")
                    ab_stack.append({"code": str(int(m_ab.group(1))), "objects": []})
                    current_x = current_y = None
                elif up == "AB":
                    if ab_stack:
                        blk = ab_stack.pop()
                        blk_objs = blk["objects"]
                        bw = bh = 0.18
                        if blk_objs:
                            try:
                                bb = object_bounds(blk_objs)
                                bw = max(bb["maxX"] - bb["minX"], 0.02)
                                bh = max(bb["maxY"] - bb["minY"], 0.02)
                            except Exception:
                                pass
                        apertures[blk["code"]] = {"shape": "AB", "objects": blk_objs, "w": bw, "h": bh}
                        annot_cache.clear()
                    current_x = current_y = None
                continue

            if up.startswith("LM"):
                mode = up[2:].strip()
                if mode in {"N", "X", "Y", "XY"}:
                    ap_mirror = mode
                elif mode == "YX":
                    ap_mirror = "XY"
                ap_xform_active = (ap_mirror != "N" or abs(ap_rot) > 1e-12 or abs(ap_scale - 1.0) > 1e-12)
                continue

            if up.startswith("LR"):
                m_lr = float_val_re.search(up[2:])
                if m_lr:
                    ap_rot = float(m_lr.group(1))
                    ap_xform_active = (ap_mirror != "N" or abs(ap_rot) > 1e-12 or abs(ap_scale - 1.0) > 1e-12)
                continue

            if up.startswith("LS"):
                m_ls = float_val_re.search(up[2:])
                if m_ls:
                    val_ls = float(m_ls.group(1))
                    if val_ls <= 0:
                        raise ValueError(f"{path.name}: geçersiz LS ölçek katsayısı ({val_ls}).")
                    ap_scale = val_ls
                    ap_xform_active = (ap_mirror != "N" or abs(ap_rot) > 1e-12 or abs(ap_scale - 1.0) > 1e-12)
                continue

            if up in {"G36", "G36D01", "G36D02"}:
                in_region = True
                region_points = []
                current_op = "02"
                continue
            if up in {"G37", "G37D01", "G37D02"}:
                flush_region_contour()
                in_region = False
                current_op = None
                continue

            if up == "G74":
                quadrant_mode = "single"
                continue
            if up == "G75":
                quadrant_mode = "multi"
                continue
            if up.startswith(("G04", "M00", "M01", "M02")):
                continue
            if up in {"LPD", "%LPD"}:
                polarity = "dark"
                continue
            if up in {"LPC", "%LPC"}:
                polarity = "clear"
                continue
            if up.startswith("IP"):
                ip_mode = up[2:].strip()
                if ip_mode == "NEG":
                    image_polarity = "negative"
                elif ip_mode == "POS":
                    image_polarity = "positive"
                continue
            if up.startswith("TA"):
                raw_attr = cmd[2:].strip()
                if raw_attr:
                    akey, _, aval = raw_attr.partition(",")
                    akey = akey.strip()
                    aval = aval.strip()
                    x2_aper_attrs[akey] = aval
                    x2_attr_events += 1
                    if akey == ".AperFunction" and aval and len(x2_seen_aper_funcs) < 64:
                        x2_seen_aper_funcs.add(aval.split(",")[0].strip())
                continue
            if up.startswith("TO"):
                raw_attr = cmd[2:].strip()
                if raw_attr:
                    akey, _, aval = raw_attr.partition(",")
                    akey = akey.strip()
                    aval = aval.strip()
                    x2_obj_attrs[akey] = aval
                    x2_attr_events += 1
                    if akey == ".N" and aval and len(x2_seen_nets) < 2048:
                        x2_seen_nets.add(aval)
                    elif akey == ".C" and aval and len(x2_seen_components) < 2048:
                        x2_seen_components.add(aval)
                continue
            if up.startswith("TD"):
                del_key = cmd[2:].strip()
                if not del_key:
                    x2_aper_attrs.clear()
                    x2_obj_attrs.clear()
                else:
                    x2_aper_attrs.pop(del_key, None)
                    x2_obj_attrs.pop(del_key, None)
                continue
            if up.startswith("G01"):
                interpolation, cmd = "linear", cmd[3:]
            elif up.startswith("G1"):
                interpolation, cmd = "linear", cmd[2:]
            elif up.startswith("G02"):
                interpolation, cmd = "cw", cmd[3:]
            elif up.startswith("G2"):
                interpolation, cmd = "cw", cmd[2:]
            elif up.startswith("G03"):
                interpolation, cmd = "ccw", cmd[3:]
            elif up.startswith("G3"):
                interpolation, cmd = "ccw", cmd[2:]
            if not cmd:
                continue

            g54 = g54_re.fullmatch(cmd)
            if g54:
                code = int(g54.group(1))
                if code >= 10:
                    current_d = str(code)
                    g54_count += 1
                elif code in {1, 2, 3}:
                    current_op = f"0{code}"
                continue

            d_only = d_only_re.fullmatch(cmd)
            if d_only:
                code = int(d_only.group(1))
                if code >= 10:
                    current_d = str(code)
                elif code in {1, 2, 3}:
                    current_op = f"0{code}"
                    # Altium commonly emits a coordinate move followed by a standalone
                    # D03 command. D03 is an operation at the current coordinate, not
                    # merely a modal state change. Preserve D01/D02 as modal controls,
                    # but materialise standalone flashes so paste/mask apertures are not
                    # silently dropped from Viewer and 3D.
                    if code == 3 and current_x is not None and current_y is not None:
                        emit_flash(current_x, current_y)
                        command_flash += 1
                continue

        match = coord_cmd_re.match(cmd) if fast_coord else coord_cmd_re.search(cmd)
        if not match:
            continue
        x_raw, y_raw, i_raw, j_raw, op = match.groups()
        if x_raw is None and y_raw is None and i_raw is None and j_raw is None and op is None:
            continue

        x_value = decode_x(x_raw) if x_raw is not None else None
        y_value = decode_y(y_raw) if y_raw is not None else None
        if fmt.get("notation") == "I":
            nx = (current_x or 0.0) + x_value if x_value is not None else current_x
            ny = (current_y or 0.0) + y_value if y_value is not None else current_y
        else:
            nx = x_value if x_value is not None else current_x
            ny = y_value if y_value is not None else current_y
        ii = decode_x(i_raw) if i_raw is not None else None
        jj = decode_y(j_raw) if j_raw is not None else None
        if nx is None or ny is None or not (math.isfinite(nx) and math.isfinite(ny)):
            continue

        if op is not None:
            current_op = op.zfill(2)
        else:
            op = current_op
            if op == "01":
                modal_draw += 1
            elif op == "02":
                modal_move += 1
            elif op == "03":
                modal_flash += 1

        if op is None:
            current_x, current_y = nx, ny
            continue
        if op == "01":
            command_draw += 1
        elif op == "02":
            command_move += 1
        elif op == "03":
            command_flash += 1

        if in_region:
            if op == "02":
                # A new D02 inside G36..G37 closes any prior contour and starts a new sub-contour
                # so disjoint islands never get bridged by diagonal artifacts.
                if len(region_points) >= 3:
                    flush_region_contour()
                region_points = [(nx, ny)]
            elif op == "01":
                if interpolation in {"cw", "ccw"} and None not in (current_x, current_y, ii, jj):
                    region_points.extend(arc_segment_points_mode(current_x, current_y, nx, ny, ii, jj, interpolation == "cw", quadrant_mode))
                else:
                    region_points.append((nx, ny))
            current_x, current_y = nx, ny
            continue

        ap = apertures.get(current_d or "", {"shape": "C", "w": 0.18, "h": 0.18})
        if op == "02":
            current_x, current_y = nx, ny
        elif op == "01":
            if current_x is not None and current_y is not None:
                draw_ap = effective_draw_aperture(ap) if ap_xform_active else ap
                if interpolation in {"cw", "ccw"} and ii is not None and jj is not None:
                    sx, sy = current_x, current_y
                    for px, py in arc_segment_points_mode(current_x, current_y, nx, ny, ii, jj, interpolation == "cw", quadrant_mode):
                        obj = line_object(sx, sy, px, py, draw_ap, kind, polarity)
                        fast_annotate(obj, current_d, draw_ap)
                        emit(obj)
                        sx, sy = px, py
                else:
                    obj = line_object(current_x, current_y, nx, ny, draw_ap, kind, polarity)
                    fast_annotate(obj, current_d, draw_ap)
                    emit(obj)
            current_x, current_y = nx, ny
        elif op == "03":
            emit_flash(nx, ny)
            current_x, current_y = nx, ny
    ab_stack.clear()
    # Deprecated files may omit an explicit SR close at EOF. Flush the final
    # block instead of silently dropping it.
    flush_sr()
    if image_polarity == "negative" and objects:
        for obj in objects:
            obj["pol"] = "dark" if obj.get("pol") == "clear" else "clear"
        try:
            neg_b = object_bounds(objects)
            pad_bg = 0.5
            objects.insert(0, {
                "type": "rect",
                "x": neg_b["minX"] - pad_bg,
                "y": neg_b["minY"] - pad_bg,
                "w": (neg_b["maxX"] - neg_b["minX"]) + 2.0 * pad_bg,
                "h": (neg_b["maxY"] - neg_b["minY"]) + 2.0 * pad_bg,
                "pol": "dark",
                "imagePolarityBg": True,
            })
        except ValueError:
            pass
    objects, solidified_count, scanline_count = postprocess_scanline_fills(objects, kind)

    layer_meta = {
        "apertures": len(apertures),
        "unit": fmt["unit"],
        "format": f"{fmt['x_int']}.{fmt['x_dec']} / {fmt['y_int']}.{fmt['y_dec']}",
        "zeroMode": fmt.get("zeroMode", "L"),
        "notation": fmt.get("notation", "A"),
        "imagePolarity": image_polarity,
        "regions": region_count,
        "commands": {"draw": command_draw, "move": command_move, "flash": command_flash},
        "modal": {"draw": modal_draw, "move": modal_move, "flash": modal_flash},
        "g54": g54_count,
        "apertureShapes": dict(sorted(Counter(ap.get("shape", "?") for ap in apertures.values()).items())),
        "solidifiedFills": solidified_count,
        "scanlineFillLines": scanline_count,
        "truncated": False,
        "x2FileFunction": file_function or "",
        "lnLayerName": ln_layer_name or "",
        "commentLayerName": comment_layer_name or "",
        "x2Kind": x2_kind or comment_kind or ln_kind or "",
        "classification": classification,
        "stepRepeatBlocks": sr_blocks,
        "stepRepeatInstances": sr_instances,
    }
    if x2_attr_events:
        layer_meta["x2Attributes"] = {
            "eventCount": x2_attr_events,
            "aperFunctions": sorted(x2_seen_aper_funcs),
            "netCount": len(x2_seen_nets),
            "componentCount": len(x2_seen_components),
            "netsSample": sorted(x2_seen_nets)[:64],
            "componentsSample": sorted(x2_seen_components)[:64],
        }

    return layer_record(path, kind, objects, layer_meta)


def parse_format(text: str) -> dict:
    upper = text.upper()
    if re.search(r"%MO(?:IN|MOIN)\*%", text, re.I) or "MOIN" in upper or re.search(r"(?:^|\*)G70\*", upper):
        unit = "inch"
    else:
        unit = "mm"
    fmt = {"unit": unit, "x_int": 2, "x_dec": 5, "y_int": 2, "y_dec": 5, "zeroMode": "L", "notation": "A"}
    m = re.search(r"%FS([LT]?)([AI]?)X(\d)(\d)Y(\d)(\d)\*%", text, re.I)
    if m:
        fmt.update({
            "zeroMode": (m.group(1) or "L").upper(),
            "notation": (m.group(2) or "A").upper(),
            "x_int": int(m.group(3)), "x_dec": int(m.group(4)),
            "y_int": int(m.group(5)), "y_dec": int(m.group(6)),
        })
    return fmt


def coord_to_mm(raw: str | None, int_digits: int, decimals: int, unit: str, zero_mode: str = "L") -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    sign = -1 if text.startswith("-") else 1
    digits = text.lstrip("+-")
    if not digits:
        return 0.0
    width = max(1, int(int_digits) + int(decimals))
    # Leading-zero suppression can be decoded directly as an integer divided
    # by 10^decimals.  Trailing-zero suppression requires right-padding to the
    # declared coordinate width first.
    if str(zero_mode).upper().startswith("T") and len(digits) < width:
        digits = digits.ljust(width, "0")
    value = sign * int(digits) / (10 ** int(decimals))
    return value * 25.4 if unit == "inch" else value

def split_gerber_commands(text: str, include_add: bool = False):
    """Yield Gerber commands in a single fast scan over %...% and * delimiters.

    Parameter blocks are consumed in order; LP, IP, SR, AB, LM/LR/LS, and
    X2 TA/TO/TD attributes are surfaced to the geometry interpreter while
    FS/MO/AM and (unless needed for mid-stream redefinition or AB blocks) ADD
    blocks are skipped here. G04 comments containing '%' never flip parameter
    block parity.
    """
    prefixes = (
        ("LP", "IP", "SR", "AB", "LM", "LR", "LS", "TA", "TO", "TD", "ADD")
        if include_add
        else ("LP", "IP", "SR", "AB", "LM", "LR", "LS", "TA", "TO", "TD")
    )
    flat = text.replace("\r", "").replace("\n", "")
    n = len(flat)
    pos = 0
    in_parameter = False
    normal_buf = ""

    while pos < n:
        pct = flat.find("%", pos)
        chunk = flat[pos:] if pct < 0 else flat[pos:pct]
        if in_parameter:
            raw_param = chunk.strip()
            if raw_param:
                up0 = raw_param[:3].upper()
                if not up0.startswith("AM") and ("*" in raw_param[:-1] or raw_param.upper().startswith(prefixes)):
                    for stmt in raw_param.split("*"):
                        body = stmt.strip()
                        if body and body.upper().startswith(prefixes):
                            yield body
            in_parameter = False
            if pct < 0:
                break
            pos = pct + 1
            continue

        # Outside a parameter block: if a G04 comment started before '%',
        # '%' is literal comment text until the terminating '*'.
        if pct >= 0:
            data = (normal_buf + chunk) if normal_buf else chunk
            last_star = data.rfind("*")
            tail_cmd = data[last_star + 1 :].lstrip() if last_star >= 0 else data.lstrip()
            if tail_cmd[:3].upper() == "G04":
                if last_star >= 0:
                    for part in data[:last_star].split("*"):
                        s = part.strip()
                        if s:
                            yield s
                normal_buf = ""
                end_star = flat.find("*", pct + 1)
                if end_star < 0:
                    break
                pos = end_star + 1
                continue

        if chunk:
            data = (normal_buf + chunk) if normal_buf else chunk
            pieces = data.split("*")
            normal_buf = pieces.pop()
            for part in pieces:
                s = part.strip()
                if s:
                    yield s
        if pct < 0:
            break
        in_parameter = True
        pos = pct + 1

    tail = normal_buf.strip()
    if tail:
        yield tail


def _arc_points_from_center(x0: float, y0: float, x1: float, y1: float, cx: float, cy: float, clockwise: bool) -> tuple[list[tuple[float, float]], float]:
    r0 = math.hypot(x0 - cx, y0 - cy)
    r1 = math.hypot(x1 - cx, y1 - cy)
    r = (r0 + r1) / 2
    if r <= 1e-9:
        return [(x1, y1)], 0.0
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    if clockwise:
        while a1 >= a0:
            a1 -= 2 * math.pi
    else:
        while a1 <= a0:
            a1 += 2 * math.pi
    sweep = a1 - a0
    if abs(sweep) < 1e-9:
        sweep = -2 * math.pi if clockwise else 2 * math.pi
    segs = max(8, min(160, int(abs(sweep) * max(10, r * 2.2))))
    pts = [(cx + math.cos(a0 + sweep * k / segs) * r, cy + math.sin(a0 + sweep * k / segs) * r) for k in range(1, segs + 1)]
    pts[-1] = (x1, y1)
    return pts, sweep


def arc_segment_points_mode(x0: float, y0: float, x1: float, y1: float, i: float, j: float, clockwise: bool, quadrant_mode: str = "multi") -> list[tuple[float, float]]:
    if quadrant_mode != "single":
        return arc_segment_points(x0, y0, x1, y1, i, j, clockwise)
    # RS-274X G74 single-quadrant arcs encode I/J as magnitudes.  Resolve the
    # center from the four sign combinations and choose the <=90 degree arc
    # whose start/end radii agree best.
    ai, aj = abs(i or 0.0), abs(j or 0.0)
    candidates = []
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            cx, cy = x0 + sx * ai, y0 + sy * aj
            r0, r1 = math.hypot(x0 - cx, y0 - cy), math.hypot(x1 - cx, y1 - cy)
            pts, sweep = _arc_points_from_center(x0, y0, x1, y1, cx, cy, clockwise)
            quadrant_penalty = max(0.0, abs(sweep) - (math.pi / 2 + 1e-7))
            radius_err = abs(r0 - r1)
            candidates.append((quadrant_penalty * 1e6 + radius_err, abs(sweep), pts))
    candidates.sort(key=lambda item: (item[0], item[1]))
    return candidates[0][2] if candidates else [(x1, y1)]


def arc_segment_points(x0: float, y0: float, x1: float, y1: float, i: float, j: float, clockwise: bool) -> list[tuple[float, float]]:
    cx, cy = x0 + i, y0 + j
    r = (math.hypot(x0 - cx, y0 - cy) + math.hypot(x1 - cx, y1 - cy)) / 2
    if r <= 1e-9:
        return [(x1, y1)]
    a0 = math.atan2(y0 - cy, x0 - cx)
    a1 = math.atan2(y1 - cy, x1 - cx)
    if clockwise:
        if a1 >= a0:
            a1 -= 2 * math.pi
    else:
        if a1 <= a0:
            a1 += 2 * math.pi
    sweep = a1 - a0
    if abs(sweep) < 1e-9:
        sweep = -2 * math.pi if clockwise else 2 * math.pi
    steps = max(8, int(abs(sweep) / math.radians(4)) + 1)
    points = []
    for index in range(1, steps + 1):
        a = a0 + sweep * index / steps
        points.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    points[-1] = (x1, y1)
    return points


def parse_aperture_macros(text: str, fmt: dict) -> dict:
    """Return raw RS-274X aperture-macro templates.

    CAM350 and UcamX legitimately use names such as ``OC8-D14MY_270`` and
    ``OverOverOC8-D17``.  The old identifier regex stopped at the hyphen and
    later interpreted the digits in the remainder as aperture dimensions,
    producing hundreds/metres-wide fake pads.  Keep the complete macro name
    and instantiate it only when the corresponding ADD is parsed.
    """
    macros: dict[str, str] = {}
    for match in re.finditer(r"%AM([^*%]+)\*(.*?)%", text, flags=re.I | re.S):
        name = match.group(1).strip().upper()
        if name:
            macros[name] = match.group(2)
    return macros


def _macro_eval(expr: str, variables: dict[int, float]) -> float:
    value = str(expr or "0").strip()
    value = re.sub(r"\$(\d+)", lambda m: f"v{int(m.group(1))}", value)
    value = value.replace("X", "*").replace("x", "*")
    tree = ast.parse(value, mode="eval")
    allowed_bin = (ast.Add, ast.Sub, ast.Mult, ast.Div)
    allowed_unary = (ast.UAdd, ast.USub)

    def visit(node):
        if isinstance(node, ast.Expression):
            return visit(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name) and re.fullmatch(r"v\d+", node.id):
            return float(variables.get(int(node.id[1:]), 0.0))
        if isinstance(node, ast.BinOp) and isinstance(node.op, allowed_bin):
            a, b = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Add): return a + b
            if isinstance(node.op, ast.Sub): return a - b
            if isinstance(node.op, ast.Mult): return a * b
            if isinstance(node.op, ast.Div): return a / b if abs(b) > 1e-15 else 0.0
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, allowed_unary):
            v = visit(node.operand)
            return v if isinstance(node.op, ast.UAdd) else -v
        raise ValueError(f"Desteklenmeyen aperture macro ifadesi: {expr}")

    return float(visit(tree))


def _rotate_xy(x: float, y: float, degrees: float) -> tuple[float, float]:
    if not degrees:
        return x, y
    a = math.radians(degrees)
    ca, sa = math.cos(a), math.sin(a)
    return x * ca - y * sa, x * sa + y * ca


def _rect_poly(cx: float, cy: float, w: float, h: float, rotation: float = 0.0) -> list[dict]:
    pts = [(-w / 2, -h / 2), (w / 2, -h / 2), (w / 2, h / 2), (-w / 2, h / 2)]
    out = []
    for x, y in pts:
        x, y = _rotate_xy(x, y, rotation)
        out.append({"x": cx + x, "y": cy + y})
    return out


def _thermal_quadrant_polys(cx: float, cy: float, outer_d: float, inner_d: float, gap: float, rotation: float) -> list[dict]:
    ro = abs(outer_d) / 2.0
    ri = max(0.0, abs(inner_d) / 2.0)
    hg = max(0.0, abs(gap) / 2.0)
    if ro <= 1e-9 or ro <= ri + 1e-9 or hg >= ro - 1e-9:
        return []
    a_o0 = math.asin(min(1.0, hg / ro))
    a_o1 = math.pi / 2.0 - a_o0
    if a_o1 <= a_o0 + 1e-7:
        return []
    steps = 12
    polys: list[dict] = []
    for q in range(4):
        q_rot = q * 90.0 + rotation
        pts_local: list[tuple[float, float]] = []
        for s in range(steps + 1):
            a = a_o0 + (a_o1 - a_o0) * (s / steps)
            pts_local.append((ro * math.cos(a), ro * math.sin(a)))
        if ri > hg + 1e-9:
            a_i0 = math.asin(min(1.0, hg / ri))
            a_i1 = math.pi / 2.0 - a_i0
            if a_i1 > a_i0 + 1e-7:
                for s in range(steps, -1, -1):
                    a = a_i0 + (a_i1 - a_i0) * (s / steps)
                    pts_local.append((ri * math.cos(a), ri * math.sin(a)))
            else:
                pts_local.append((hg, hg))
        else:
            pts_local.append((hg, hg))
        out_pts = []
        for px, py in pts_local:
            rx, ry = _rotate_xy(px, py, q_rot)
            out_pts.append({"x": cx + rx, "y": cy + ry})
        if len(out_pts) >= 3:
            polys.append({"type": "poly", "pts": out_pts})
    return polys


def instantiate_aperture_macro(name: str, body: str, modifiers: list[float], unit_scale: float) -> dict | None:
    variables = {index + 1: float(value) for index, value in enumerate(modifiers)}
    primitives: list[dict] = []

    def push(prim: dict, is_clear: bool = False) -> None:
        if is_clear:
            prim["_localClear"] = True
        primitives.append(prim)

    for raw in body.replace("\r", "").replace("\n", "").split("*"):
        cmd = raw.strip()
        if not cmd or cmd.startswith("0,"):
            continue
        assignment = re.fullmatch(r"\$(\d+)\s*=\s*(.+)", cmd)
        if assignment:
            try:
                variables[int(assignment.group(1))] = _macro_eval(assignment.group(2), variables)
            except Exception:
                return None
            continue
        fields = [part.strip() for part in cmd.split(",")]
        try:
            code = int(round(_macro_eval(fields[0], variables)))
            values = [_macro_eval(part, variables) for part in fields[1:]]
        except Exception:
            return None
        if not values:
            continue
        try:
            if code == 6 and len(values) >= 8:  # Moiré (no exposure parameter; always dark)
                cx, cy = values[0] * unit_scale, values[1] * unit_scale
                outer_d = abs(values[2] * unit_scale)
                ring_t = abs(values[3] * unit_scale)
                ring_gap = abs(values[4] * unit_scale)
                max_rings = max(0, min(64, int(round(values[5]))))
                cross_t = abs(values[6] * unit_scale)
                cross_len = abs(values[7] * unit_scale)
                rotation = values[8] if len(values) >= 9 else 0.0
                rcx, rcy = _rotate_xy(cx, cy, rotation)
                cur_d = outer_d
                for _ in range(max_rings):
                    if cur_d <= 1e-9 or ring_t <= 1e-9:
                        break
                    push({"type": "circle", "x": rcx, "y": rcy, "r": cur_d / 2.0})
                    inner_d = cur_d - 2.0 * ring_t
                    if inner_d > 1e-9:
                        push({"type": "circle", "x": rcx, "y": rcy, "r": inner_d / 2.0}, is_clear=True)
                    cur_d = inner_d - 2.0 * ring_gap
                if cross_t > 1e-9 and cross_len > 1e-9:
                    push({"type": "poly", "pts": _rect_poly(rcx, rcy, cross_len, cross_t, rotation)})
                    push({"type": "poly", "pts": _rect_poly(rcx, rcy, cross_t, cross_len, rotation)})
                continue
            if code == 7 and len(values) >= 5:  # Thermal (no exposure parameter; always dark)
                cx, cy = values[0] * unit_scale, values[1] * unit_scale
                outer_d = abs(values[2] * unit_scale)
                inner_d = abs(values[3] * unit_scale)
                gap = abs(values[4] * unit_scale)
                rotation = values[5] if len(values) >= 6 else 0.0
                rcx, rcy = _rotate_xy(cx, cy, rotation)
                for qpoly in _thermal_quadrant_polys(rcx, rcy, outer_d, inner_d, gap, rotation):
                    push(qpoly)
                continue

            is_clear = values[0] <= 0
            if code == 1 and len(values) >= 4:  # circle
                diameter, cx, cy = values[1] * unit_scale, values[2] * unit_scale, values[3] * unit_scale
                rotation = values[4] if len(values) >= 5 else 0.0
                if abs(diameter) <= 1e-9 or not (math.isfinite(diameter) and math.isfinite(cx) and math.isfinite(cy)):
                    continue
                cx, cy = _rotate_xy(cx, cy, rotation)
                push({"type": "circle", "x": cx, "y": cy, "r": abs(diameter) / 2}, is_clear=is_clear)
            elif code == 20 and len(values) >= 7:  # vector line, square ends
                width = abs(values[1] * unit_scale)
                if width <= 1e-9 or not math.isfinite(width):
                    continue
                x1, y1, x2, y2 = [v * unit_scale for v in values[2:6]]
                rotation = values[6]
                x1, y1 = _rotate_xy(x1, y1, rotation); x2, y2 = _rotate_xy(x2, y2, rotation)
                dx, dy = x2 - x1, y2 - y1; length = math.hypot(dx, dy)
                if length <= 1e-12:
                    push({"type": "circle", "x": x1, "y": y1, "r": width / 2}, is_clear=is_clear)
                else:
                    nx, ny = -dy / length * width / 2, dx / length * width / 2
                    push({"type": "poly", "pts": [
                        {"x": x1 + nx, "y": y1 + ny}, {"x": x2 + nx, "y": y2 + ny},
                        {"x": x2 - nx, "y": y2 - ny}, {"x": x1 - nx, "y": y1 - ny},
                    ]}, is_clear=is_clear)
            elif code == 21 and len(values) >= 6:  # center line
                w, h = abs(values[1] * unit_scale), abs(values[2] * unit_scale)
                if w <= 1e-9 or h <= 1e-9:
                    continue
                cx, cy, rotation = values[3] * unit_scale, values[4] * unit_scale, values[5]
                rcx, rcy = _rotate_xy(cx, cy, rotation)
                push({"type": "poly", "pts": _rect_poly(rcx, rcy, w, h, rotation)}, is_clear=is_clear)
            elif code == 22 and len(values) >= 6:  # lower-left line
                w, h = abs(values[1] * unit_scale), abs(values[2] * unit_scale)
                if w <= 1e-9 or h <= 1e-9:
                    continue
                llx, lly, rotation = values[3] * unit_scale, values[4] * unit_scale, values[5]
                cx, cy = llx + w / 2, lly + h / 2
                rcx, rcy = _rotate_xy(cx, cy, rotation)
                push({"type": "poly", "pts": _rect_poly(rcx, rcy, w, h, rotation)}, is_clear=is_clear)
            elif code == 4 and len(values) >= 5:  # outline
                count = int(round(values[1]))
                coords = values[2:-1]
                rotation = values[-1]
                if 3 <= count <= 5000 and len(coords) >= (count + 1) * 2:
                    pts = []
                    for i in range(0, (count + 1) * 2, 2):
                        x, y = _rotate_xy(coords[i] * unit_scale, coords[i + 1] * unit_scale, rotation)
                        pts.append({"x": x, "y": y})
                    if len(pts) > 1 and math.hypot(pts[0]["x"] - pts[-1]["x"], pts[0]["y"] - pts[-1]["y"]) <= 1e-7:
                        pts.pop()
                    if len(pts) >= 3:
                        push({"type": "poly", "pts": pts}, is_clear=is_clear)
            elif code == 5 and len(values) >= 6:  # regular polygon
                count = max(3, min(64, int(round(values[1]))))
                cx, cy = values[2] * unit_scale, values[3] * unit_scale
                diameter, rotation = abs(values[4] * unit_scale), values[5]
                if diameter <= 1e-9:
                    continue
                rcx, rcy = _rotate_xy(cx, cy, rotation)
                push({"type": "poly", "pts": regular_polygon_points(rcx, rcy, diameter / 2, count, rotation)}, is_clear=is_clear)
        except (ValueError, IndexError, TypeError):
            return None
    if not primitives:
        return None
    try:
        b = object_bounds(primitives)
    except Exception:
        return None
    return {
        "shape": "AM", "primitives": primitives, "macro": name,
        "w": max(b["maxX"] - b["minX"], 0.02), "h": max(b["maxY"] - b["minY"], 0.02),
    }


def _oval_local_points(cx: float, cy: float, w: float, h: float, steps: int = 12) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    if w >= h:
        r = h / 2.0
        dx = (w - h) / 2.0
        for s in range(steps + 1):
            a = -math.pi / 2.0 + math.pi * (s / steps)
            pts.append((cx + dx + r * math.cos(a), cy + r * math.sin(a)))
        for s in range(steps + 1):
            a = math.pi / 2.0 + math.pi * (s / steps)
            pts.append((cx - dx + r * math.cos(a), cy + r * math.sin(a)))
    else:
        r = w / 2.0
        dy = (h - w) / 2.0
        for s in range(steps + 1):
            a = math.pi * (s / steps)
            pts.append((cx + r * math.cos(a), cy + dy + r * math.sin(a)))
        for s in range(steps + 1):
            a = math.pi + math.pi * (s / steps)
            pts.append((cx + r * math.cos(a), cy - dy + r * math.sin(a)))
    return pts


def _transform_local_obj(obj: dict, mirror: str, rot_deg: float, scale: float, tx: float, ty: float) -> dict:
    mx = -1.0 if "X" in mirror else 1.0
    my = -1.0 if "Y" in mirror else 1.0
    has_rot = abs(rot_deg) > 1e-12
    if has_rot:
        rad = math.radians(rot_deg)
        ca, sa = math.cos(rad), math.sin(rad)
    else:
        ca, sa = 1.0, 0.0

    def xpt(lx: float, ly: float) -> tuple[float, float]:
        px, py = lx * mx, ly * my
        if has_rot:
            px, py = px * ca - py * sa, px * sa + py * ca
        return tx + px * scale, ty + py * scale

    out = dict(obj)
    typ = out.get("type")
    if typ == "circle":
        out["x"], out["y"] = xpt(float(out.get("x", 0.0)), float(out.get("y", 0.0)))
        out["r"] = float(out.get("r", 0.09)) * scale
        if "diameter" in out:
            out["diameter"] = float(out["diameter"]) * scale
        return out
    if typ == "line":
        out["x1"], out["y1"] = xpt(float(out["x1"]), float(out["y1"]))
        out["x2"], out["y2"] = xpt(float(out["x2"]), float(out["y2"]))
        out["w"] = max(float(out.get("w", 0.05)) * scale, 0.01)
        return out
    if typ == "rect":
        x0, y0 = float(out["x"]), float(out["y"])
        rw, rh = float(out["w"]), float(out["h"])
        corners = [xpt(x0, y0), xpt(x0 + rw, y0), xpt(x0 + rw, y0 + rh), xpt(x0, y0 + rh)]
        rem90 = rot_deg % 90.0
        if not has_rot or rem90 <= 1e-7 or (90.0 - rem90) <= 1e-7:
            xs = [c[0] for c in corners]
            ys = [c[1] for c in corners]
            min_x, max_x = min(xs), max(xs)
            min_y, max_y = min(ys), max(ys)
            out["x"], out["y"] = min_x, min_y
            out["w"], out["h"] = max_x - min_x, max_y - min_y
            return out
        out.pop("x", None); out.pop("y", None); out.pop("w", None); out.pop("h", None)
        out["type"] = "poly"
        out["pts"] = [{"x": cx, "y": cy} for cx, cy in corners]
        return out
    if typ == "oval":
        cx, cy = float(out["x"]), float(out["y"])
        ow, oh = float(out["w"]), float(out["h"])
        rem90 = rot_deg % 90.0
        if not has_rot or rem90 <= 1e-7 or (90.0 - rem90) <= 1e-7:
            nx, ny = xpt(cx, cy)
            q = int(round(rot_deg / 90.0)) % 2
            out["x"], out["y"] = nx, ny
            out["w"] = (oh if q else ow) * scale
            out["h"] = (ow if q else oh) * scale
            return out
        pts_local = _oval_local_points(cx, cy, ow, oh)
        out.pop("x", None); out.pop("y", None); out.pop("w", None); out.pop("h", None)
        out["type"] = "poly"
        out["pts"] = [{"x": px, "y": py} for px, py in (xpt(lx, ly) for lx, ly in pts_local)]
        return out
    if typ == "poly":
        packed = out.get("p")
        if isinstance(packed, list):
            np: list[float] = [0.0] * len(packed)
            for idx in range(0, len(packed) - 1, 2):
                nx, ny = xpt(float(packed[idx]), float(packed[idx + 1]))
                np[idx], np[idx + 1] = nx, ny
            out["p"] = np
        elif "pts" in out:
            out["pts"] = [
                {**pt, "x": nx, "y": ny}
                for pt in (out.get("pts") or [])
                for nx, ny in (xpt(float(pt.get("x", 0.0)), float(pt.get("y", 0.0))),)
            ]
        return out
    out["x"], out["y"] = xpt(float(out.get("x", 0.0)), float(out.get("y", 0.0)))
    return out


def _parse_add_definition(shape: str, params: str, macros: dict, unit_scale: float) -> dict:
    raw_nums = [float(x) for x in re.findall(r"[-+]?\d*\.?\d+", params)]
    nums = [value * unit_scale for value in raw_nums]
    if shape in macros:
        macro = instantiate_aperture_macro(shape, macros[shape], raw_nums, unit_scale)
        if macro:
            return macro
        if len(nums) >= 2:
            return {"shape": "R", "w": abs(nums[0]), "h": abs(nums[1]), "macro": shape, "macroFallback": True}
        if nums:
            return {"shape": "C", "w": abs(nums[0]), "h": abs(nums[0]), "macro": shape, "macroFallback": True}
        return {"shape": "C", "w": 0.18, "h": 0.18, "macro": shape, "macroFallback": True}
    if shape == "P" and raw_nums:
        diameter = raw_nums[0] * unit_scale
        vertices = int(round(raw_nums[1])) if len(raw_nums) >= 2 else 3
        rotation = raw_nums[2] if len(raw_nums) >= 3 else 0.0
        ap = {"shape": "P", "w": diameter, "h": diameter, "vertices": max(3, min(64, vertices)), "rotation": rotation}
        hole = raw_nums[3:]
        if hole:
            ap["holeW"] = abs(hole[0] * unit_scale); ap["holeH"] = abs((hole[1] if len(hole) >= 2 else hole[0]) * unit_scale); ap["holeShape"] = "R" if len(hole) >= 2 else "C"
        return ap
    if shape.startswith("OC") and nums:
        return {"shape": "OC8", "w": nums[0] * 1.08239, "h": nums[0] * 1.08239, "macro": shape}
    if shape == "R" and len(nums) >= 2:
        ap = {"shape": "R", "w": nums[0], "h": nums[1]}
        hole = raw_nums[2:]
        if hole:
            ap["holeW"] = abs(hole[0] * unit_scale); ap["holeH"] = abs((hole[1] if len(hole) >= 2 else hole[0]) * unit_scale); ap["holeShape"] = "R" if len(hole) >= 2 else "C"
        return ap
    if shape == "O" and len(nums) >= 2:
        ap = {"shape": "O", "w": nums[0], "h": nums[1]}
        hole = raw_nums[2:]
        if hole:
            ap["holeW"] = abs(hole[0] * unit_scale); ap["holeH"] = abs((hole[1] if len(hole) >= 2 else hole[0]) * unit_scale); ap["holeShape"] = "R" if len(hole) >= 2 else "C"
        return ap
    if shape == "C" and nums:
        ap = {"shape": "C", "w": nums[0], "h": nums[0]}
        hole = raw_nums[1:]
        if hole:
            ap["holeW"] = abs(hole[0] * unit_scale); ap["holeH"] = abs((hole[1] if len(hole) >= 2 else hole[0]) * unit_scale); ap["holeShape"] = "R" if len(hole) >= 2 else "C"
        return ap
    if len(nums) >= 2:
        return {"shape": "R", "w": nums[0], "h": nums[1], "macro": shape}
    if nums:
        return {"shape": "C", "w": nums[0], "h": nums[0]}
    return {"shape": "C", "w": 0.18, "h": 0.18, "macro": shape}


_ADD_STMT_SCAN_RE = re.compile(r"^ADD(\d+)([^,*%]+)(?:,([^%*]*))?$", re.I)


def _parse_apertures_with_meta(text: str, fmt: dict, macros: dict | None = None) -> tuple[dict, bool]:
    apertures: dict[str, dict] = {}
    has_dup = False
    unit_scale = 25.4 if fmt["unit"] == "inch" else 1.0
    if macros is None:
        macros = parse_aperture_macros(text, fmt)
    for blk in re.finditer(r"%([^%]+)%", text):
        raw = blk.group(1).replace("\r", "").replace("\n", "").strip()
        if not raw or raw[:2].upper() == "AM":
            continue
        if "ADD" not in raw.upper():
            continue
        for stmt in raw.split("*"):
            stmt = stmt.strip()
            if not stmt:
                continue
            m = _ADD_STMT_SCAN_RE.match(stmt)
            if m:
                code, shape, params = m.group(1), m.group(2).strip().upper(), (m.group(3) or "")
                if code in apertures:
                    has_dup = True
                apertures[code] = _parse_add_definition(shape, params, macros, unit_scale)
    return apertures, has_dup


def line_object(x1: float, y1: float, x2: float, y2: float, ap: dict, kind: str, polarity: str) -> dict:
    w = max(float(ap.get("w", 0.18)), 0.02)
    h = max(float(ap.get("h", w)), 0.02)
    if ap.get("shape") == "R":
        dx, dy = x2 - x1, y2 - y1
        tol = max(0.002, min(w, h) * 0.01)
        if abs(dy) <= tol:
            return {
                "type": "rect",
                "x": min(x1, x2) - w / 2,
                "y": ((y1 + y2) / 2) - h / 2,
                "w": abs(dx) + w,
                "h": h,
                "pol": polarity,
                "apertureStroke": "R",
            }
        if abs(dx) <= tol:
            return {
                "type": "rect",
                "x": ((x1 + x2) / 2) - w / 2,
                "y": min(y1, y2) - h / 2,
                "w": w,
                "h": abs(dy) + h,
                "pol": polarity,
                "apertureStroke": "R",
            }
        length = max(math.hypot(dx, dy), 1e-9)
        ux, uy = dx / length, dy / length
        nx, ny = -uy, ux
        ex, ey = ux * w / 2, uy * w / 2
        px, py = nx * h / 2, ny * h / 2
        return {
            "type": "poly",
            "pts": [
                {"x": x1 - ex + px, "y": y1 - ey + py},
                {"x": x2 + ex + px, "y": y2 + ey + py},
                {"x": x2 + ex - px, "y": y2 + ey - py},
                {"x": x1 - ex - px, "y": y1 - ey - py},
            ],
            "pol": polarity,
            "apertureStroke": "R",
        }
    return {
        "type": "line",
        "x1": x1,
        "y1": y1,
        "x2": x2,
        "y2": y2,
        "w": w,
        "cap": "round",
        "pol": polarity,
    }


def postprocess_scanline_fills(objects: list[dict], kind: str) -> tuple[list[dict], int, int]:
    if kind in {"top", "bottom"}:
        return objects, 0, mark_scanline_fill_lines(objects)
    return objects, 0, 0  # Viewer: never replace actual paste strokes with approximate rectangles.


def mark_scanline_fill_lines(objects: list[dict]) -> int:
    groups: dict[tuple[str, float, str], list[tuple[int, dict, float, float, float]]] = {}
    for idx, obj in enumerate(objects):
        if obj.get("type") != "line" or obj.get("pol", "dark") != "dark":
            continue
        w = float(obj.get("w", 0) or 0)
        if w < 0.08:
            continue
        dx = obj["x2"] - obj["x1"]
        dy = obj["y2"] - obj["y1"]
        length = math.hypot(dx, dy)
        if length < w * 6:
            continue
        orientation = None
        if abs(dy) <= max(0.015, length * 0.015):
            orientation = "h"
            major = (obj["y1"] + obj["y2"]) / 2
            span_min, span_max = sorted((obj["x1"], obj["x2"]))
        elif abs(dx) <= max(0.015, length * 0.015):
            orientation = "v"
            major = (obj["x1"] + obj["x2"]) / 2
            span_min, span_max = sorted((obj["y1"], obj["y2"]))
        if not orientation:
            continue
        key = (orientation, round(w, 3), str(obj.get("dcode", "")))
        groups.setdefault(key, []).append((idx, obj, major, span_min, span_max))

    marked: set[int] = set()
    for (_orientation, width, _dcode), items in groups.items():
        if len(items) < 12:
            continue
        items.sort(key=lambda item: item[2])
        clusters: list[dict] = []
        active: list[dict] = []
        max_gap = max(width * 1.35, 0.08)
        for idx, _obj, major, span_min, span_max in items:
            active = [c for c in active if major - c["last"] <= max_gap * 2.5]
            best = None
            best_overlap = 0.0
            span_len = max(span_max - span_min, 1e-9)
            for cluster in active:
                overlap = min(span_max, cluster["max"]) - max(span_min, cluster["min"])
                if overlap <= 0:
                    continue
                ratio = overlap / max(min(span_len, cluster["max"] - cluster["min"]), 1e-9)
                if ratio >= 0.45 and ratio > best_overlap:
                    best = cluster
                    best_overlap = ratio
            if best is None:
                best = {"items": [], "last": major, "min": span_min, "max": span_max}
                clusters.append(best)
                active.append(best)
            best["items"].append(idx)
            best["last"] = major
            best["min"] = min(best["min"], span_min)
            best["max"] = max(best["max"], span_max)

        for cluster in clusters:
            if len(cluster["items"]) >= 5:
                marked.update(cluster["items"])

    for idx in marked:
        objects[idx]["fillLine"] = True
    return len(marked)


def drill_parse_settings(path: Path, text: str) -> dict:
    sidecar = path.with_suffix(".dri")
    context = text
    if sidecar.exists():
        context += "\n" + sidecar.read_text(errors="ignore")
    # Check unit directives on non-comment lines so comments like
    # "; Generated from 10 inch panel" never misclassify a METRIC file as INCH.
    non_comment_lines = [ln for ln in text.replace("\r", "").splitlines() if not ln.lstrip().startswith(";")]
    non_comment_upper = "\n".join(non_comment_lines).upper()
    upper = context.upper()
    if re.search(r"\b(?:METRIC|M71)\b", non_comment_upper) and not re.search(r"\b(?:INCH|M72)\b", non_comment_upper):
        unit = "metric"
    elif re.search(r"\b(?:INCH|M72)\b", non_comment_upper):
        unit = "inch"
    else:
        unit = "inch" if ("M72" in upper or "INCH" in upper) and "METRIC" not in upper else "metric"
    unit_scale = 25.4 if unit == "inch" else 1.0
    int_digits = dec_digits = None
    zero_mode = ""
    file_fmt = re.search(r"FILE_FORMAT\s*=\s*(\d+)\s*[:.]\s*(\d+)", context, re.I)
    if file_fmt:
        int_digits, dec_digits = int(file_fmt.group(1)), int(file_fmt.group(2))
    # Support explicit zero-pattern headers such as METRIC,000.000 or INCH,00.0000
    pat_fmt = re.search(r"(?:METRIC|INCH)\s*,\s*(0+)\.(0+)", non_comment_upper)
    if pat_fmt and dec_digits is None:
        int_digits, dec_digits = len(pat_fmt.group(1)), len(pat_fmt.group(2))
    fm = re.search(r"coordinate\s+format\s+(\d+)\.(\d+)\s*(inch|mm|metric)?", context, re.I)
    if fm and dec_digits is None:
        int_digits, dec_digits = int(fm.group(1)), int(fm.group(2))
        if fm.group(3) and fm.group(3).lower() == "inch":
            unit, unit_scale = "inch", 25.4
        elif fm.group(3):
            unit, unit_scale = "metric", 1.0
    zm = re.search(r"(?:METRIC|INCH)\s*,\s*(?:0+\.0+\s*,\s*)?(LZ|TZ)", non_comment_upper) or re.search(r"(?:METRIC|INCH)\s*,\s*(LZ|TZ)", upper)
    if zm:
        zero_mode = zm.group(1)
    divisor = None
    m = re.search(r"1\s*/\s*(\d+)\s*(INCH|MM|METRIC)?", context, re.I)
    if m:
        divisor = float(m.group(1))
        if m.group(2) and m.group(2).upper() == "INCH":
            unit, unit_scale = "inch", 25.4
        elif m.group(2):
            unit, unit_scale = "metric", 1.0
    if divisor is None and dec_digits is not None:
        divisor = float(10 ** dec_digits)
    # CAM350/DFMStream commonly emits only ``METRIC,LZ`` + ``FMAT,2`` and
    # omits an explicit coordinate format.  Those files use the conventional
    # 3:3 metric (2:4 inch) field width.  Treating every token as /1000 makes
    # variable-length LZ coordinates such as Y44867 become 44.867 instead of
    # 448.670, shifting part of the drill map by a factor of ten.
    if int_digits is None and dec_digits is None and zero_mode in {"LZ", "TZ"}:
        if unit == "inch":
            int_digits, dec_digits = 2, 4
        else:
            int_digits, dec_digits = 3, 3
        divisor = float(10 ** dec_digits)
    if divisor is None:
        divisor = 100000.0 if unit == "inch" else 1000.0
    return {"unit": unit, "unitScale": unit_scale, "coordDivisor": divisor, "intDigits": int_digits, "decDigits": dec_digits, "zeroMode": zero_mode}


def normalize_drill_coord(raw: str, settings: dict) -> float:
    text = str(raw).strip()
    if "." in text:
        # Explicit decimal coordinates (e.g. KiCad X4.502Y-3.8691) bypass integer LZ/TZ padding & divisor.
        return float(text) * float(settings["unitScale"])
    sign = -1 if text.startswith("-") else 1
    digits = text.lstrip("+-")
    int_digits, dec_digits = settings.get("intDigits"), settings.get("decDigits")
    if int_digits is not None and dec_digits is not None:
        total = int(int_digits) + int(dec_digits)
        if len(digits) < total:
            # Altium's ASCII NC drill exports marked LZ use variable-length
            # coordinates such as X009594 for 95.9400 mm in a 4:4 format.
            # Reconstruct the omitted trailing zeroes before applying decimals.
            digits = digits.ljust(total, "0") if settings.get("zeroMode") == "LZ" else digits.rjust(total, "0")
        value = int(digits or "0") / float(10 ** int(dec_digits))
    else:
        value = int(digits or "0") / float(settings["coordDivisor"])
    return sign * value * float(settings["unitScale"])

def flash_objects(x: float, y: float, ap: dict) -> list[dict]:
    if ap.get("shape") == "AM" and ap.get("primitives"):
        out = []
        for primitive in ap["primitives"]:
            obj = dict(primitive)
            if obj.get("type") == "poly":
                obj["pts"] = [{"x": x + float(p["x"]), "y": y + float(p["y"])} for p in primitive.get("pts") or []]
            elif obj.get("type") == "line":
                obj["x1"] = x + float(obj["x1"]); obj["x2"] = x + float(obj["x2"])
                obj["y1"] = y + float(obj["y1"]); obj["y2"] = y + float(obj["y2"])
            elif obj.get("type") == "rect":
                obj["x"] = x + float(obj["x"]); obj["y"] = y + float(obj["y"])
            else:
                obj["x"] = x + float(obj.get("x", 0.0)); obj["y"] = y + float(obj.get("y", 0.0))
            out.append(obj)
        if out:
            return out
    out = [flash_object(x, y, ap)]
    hole_w = float(ap.get("holeW", 0.0) or 0.0)
    hole_h = float(ap.get("holeH", hole_w) or hole_w)
    if hole_w > 0 and hole_h > 0:
        if ap.get("holeShape") == "R":
            hole = {"type": "rect", "x": x - hole_w / 2, "y": y - hole_h / 2, "w": hole_w, "h": hole_h}
        else:
            hole = {"type": "circle", "x": x, "y": y, "r": hole_w / 2}
        hole["apertureHole"] = True
        hole["_localClear"] = True
        out.append(hole)
    return out


def flash_object(x: float, y: float, ap: dict) -> dict:
    shape = ap.get("shape", "C")
    w = max(float(ap.get("w", 0.18)), 0.05)
    h = max(float(ap.get("h", w)), 0.05)
    if shape == "R":
        return {"type": "rect", "x": x - w / 2, "y": y - h / 2, "w": w, "h": h}
    if shape == "O":
        return {"type": "oval", "x": x, "y": y, "w": w, "h": h}
    if shape == "OC8":
        return {"type": "poly", "pts": octagon_points(x, y, w / 2)}
    if shape == "P":
        return {"type": "poly", "pts": regular_polygon_points(x, y, w / 2, int(ap.get("vertices", 3) or 3), float(ap.get("rotation", 0.0) or 0.0))}
    if shape == "AM" and ap.get("points"):
        return {"type": "poly", "pts": [{"x": x + float(point["x"]), "y": y + float(point["y"])} for point in ap["points"]]}
    return {"type": "circle", "x": x, "y": y, "r": w / 2}


def regular_polygon_points(x: float, y: float, radius: float, vertices: int, rotation: float = 0.0) -> list[dict]:
    vertices = max(3, min(64, int(vertices)))
    return [
        {"x": x + radius * math.cos(math.radians(rotation + index * 360.0 / vertices)),
         "y": y + radius * math.sin(math.radians(rotation + index * 360.0 / vertices))}
        for index in range(vertices)
    ]


def octagon_points(x: float, y: float, radius: float) -> list[dict]:
    return [
        {"x": x + radius * math.cos(math.radians(22.5 + index * 45)), "y": y + radius * math.sin(math.radians(22.5 + index * 45))}
        for index in range(8)
    ]


def parse_drill(path: Path, kind: str) -> dict | None:
    text = path.read_text(errors="ignore")
    original_kind = kind
    file_function = drill_file_function(text)
    kind = kind_from_file_function(file_function) if file_function else "drill"
    if kind != "drill":
        kind = "gerber"  # NC data with unsupported/non-through semantic role: 2D only.
    if drawing_name(path.name):
        kind = "gerber"
    classification = classification_metadata(kind, "excellon_x2" if file_function else "excellon", file_function, original_kind, path.name)
    if drawing_name(path.name):
        classification.update(conflict=True, needsReview=True)
        classification["reason"] += "; NC formatı yardımcı dosya adıyla çelişiyor"
    settings = drill_parse_settings(path, text)
    tools: dict[str, float] = {}
    current_tool_key: str | None = None
    current_tool_label: str | None = None
    current_x = current_y = None
    route_start = None
    route_active = False
    incremental_mode = False
    objects = []
    coord_x_re = re.compile(r"X([+\-]?(?:\d+(?:\.\d*)?|\.\d+))", re.I)
    coord_y_re = re.compile(r"Y([+\-]?(?:\d+(?:\.\d*)?|\.\d+))", re.I)
    repeat_re = re.compile(r"^R(\d+)(.*)$", re.I)
    for raw_line in text.replace("\r", "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith(";"):
            continue
        up_line = line.upper()
        if up_line.startswith("ICI,ON"):
            incremental_mode = True
            continue
        if up_line.startswith("ICI,OFF"):
            incremental_mode = False
            continue
        if up_line == "G91":
            incremental_mode = True
            continue
        if up_line == "G90":
            incremental_mode = False
            continue
        if up_line in {"M71", "METRIC"} or up_line.startswith("METRIC,"):
            settings = {**settings, "unit": "metric", "unitScale": 1.0}
            continue
        if up_line in {"M72", "INCH"} or up_line.startswith("INCH,"):
            settings = {**settings, "unit": "inch", "unitScale": 25.4}
            continue
        tm = re.match(r"T(\d+).*?C([\d.]+)", line, re.I)
        if tm:
            tnum = int(tm.group(1))
            if tnum > 0:
                dia_val = float(tm.group(2)) * settings["unitScale"]
                if math.isfinite(dia_val) and dia_val > 0:
                    tools[str(tnum)] = dia_val
            continue
        tsel = re.match(r"T(\d+)$", line, re.I)
        if tsel:
            tnum = int(tsel.group(1))
            if tnum == 0:
                current_tool_key = None
                current_tool_label = None
            else:
                current_tool_key = str(tnum)
                current_tool_label = tsel.group(1)
            continue
        if up_line.startswith("M15"):
            route_active = True
            route_start = (current_x, current_y) if current_x is not None and current_y is not None else None
            continue
        if up_line.startswith(("M16", "M17")):
            route_active = False
            route_start = None
            continue
        rm = repeat_re.match(line)
        if rm and current_x is not None and current_y is not None:
            rcount = int(rm.group(1))
            if 1 <= rcount <= 50000:
                rest = rm.group(2)
                rxm, rym = coord_x_re.search(rest), coord_y_re.search(rest)
                dx = normalize_drill_coord(rxm.group(1), settings) if rxm else 0.0
                dy = normalize_drill_coord(rym.group(1), settings) if rym else 0.0
                if math.isfinite(dx) and math.isfinite(dy):
                    dia = tools.get(current_tool_key or "", 0.6)
                    for _ in range(rcount):
                        current_x += dx
                        current_y += dy
                        obj = {"type": "circle", "x": current_x, "y": current_y, "r": max(dia / 2, 0.08), "diameter": dia}
                        if current_tool_label:
                            obj["tool"] = f"T{current_tool_label}"
                        add_obj(objects, obj)
            continue
        if "G85" in up_line:
            left, right = re.split(r"G85", line, maxsplit=1, flags=re.I)
            lxm, lym = coord_x_re.search(left), coord_y_re.search(left)
            rxm, rym = coord_x_re.search(right), coord_y_re.search(right)
            if incremental_mode:
                sx = (current_x or 0.0) + normalize_drill_coord(lxm.group(1), settings) if lxm else current_x
                sy = (current_y or 0.0) + normalize_drill_coord(lym.group(1), settings) if lym else current_y
                ex = (sx or 0.0) + normalize_drill_coord(rxm.group(1), settings) if rxm else sx
                ey = (sy or 0.0) + normalize_drill_coord(rym.group(1), settings) if rym else sy
            else:
                sx = normalize_drill_coord(lxm.group(1), settings) if lxm else current_x
                sy = normalize_drill_coord(lym.group(1), settings) if lym else current_y
                ex = normalize_drill_coord(rxm.group(1), settings) if rxm else sx
                ey = normalize_drill_coord(rym.group(1), settings) if rym else sy
            if None not in (sx, sy, ex, ey) and all(math.isfinite(v) for v in (sx, sy, ex, ey)):
                dia = tools.get(current_tool_key or "", 0.6)
                obj = {"type": "line", "x1": sx, "y1": sy, "x2": ex, "y2": ey, "w": max(dia, 0.16), "diameter": dia, "slot": True}
                if current_tool_label:
                    obj["tool"] = f"T{current_tool_label}"
                add_obj(objects, obj)
                current_x, current_y = ex, ey
            continue
        xm = coord_x_re.search(line)
        ym = coord_y_re.search(line)
        if not xm and not ym:
            continue
        if incremental_mode:
            nx = (current_x or 0.0) + normalize_drill_coord(xm.group(1), settings) if xm else current_x
            ny = (current_y or 0.0) + normalize_drill_coord(ym.group(1), settings) if ym else current_y
        else:
            nx = normalize_drill_coord(xm.group(1), settings) if xm else current_x
            ny = normalize_drill_coord(ym.group(1), settings) if ym else current_y
        if nx is None or ny is None or not (math.isfinite(nx) and math.isfinite(ny)):
            continue
        dia = tools.get(current_tool_key or "", 0.6)
        is_route_move = up_line.startswith("G00")
        is_route_draw = up_line.startswith("G01") or route_active
        if is_route_draw and current_x is not None and current_y is not None and (nx != current_x or ny != current_y):
            obj = {"type": "line", "x1": current_x, "y1": current_y, "x2": nx, "y2": ny, "w": max(dia, 0.16), "diameter": dia, "slot": True}
            if current_tool_label:
                obj["tool"] = f"T{current_tool_label}"
            add_obj(objects, obj)
        elif not is_route_move:
            obj = {"type": "circle", "x": nx, "y": ny, "r": max(dia / 2, 0.08), "diameter": dia}
            if current_tool_label:
                obj["tool"] = f"T{current_tool_label}"
            add_obj(objects, obj)
        current_x, current_y = nx, ny
        if route_active and route_start is None:
            route_start = (nx, ny)
    return layer_record(path, kind, objects, {"tools": len(tools), "unit": settings["unit"], "coordDivisor": settings["coordDivisor"], "format": f"{settings.get('intDigits') or '-'}:{settings.get('decDigits') or '-'}", "zeroMode": settings.get("zeroMode") or "", "x2FileFunction": file_function or "", "classification": classification})

_ODB_STD_SYM_RE = re.compile(
    r"^(?:"
    r"(?P<r>r|bfr)(?P<rd>\d+(?:\.\d+)?)"
    r"|(?P<s>s|bfs)(?P<sd>\d+(?:\.\d+)?)"
    r"|rect(?P<rw>\d+(?:\.\d+)?)x(?P<rh>\d+(?:\.\d+)?)(?:x(?P<rk>[rc])(?P<rr>\d+(?:\.\d+)?)(?:x\d+)?)?"
    r"|(?P<ov>oval|el)(?P<ow>\d+(?:\.\d+)?)x(?P<oh>\d+(?:\.\d+)?)"
    r"|oct(?P<octw>\d+(?:\.\d+)?)x(?P<octh>\d+(?:\.\d+)?)x(?P<octr>\d+(?:\.\d+)?)"
    r"|donut_r(?P<drod>\d+(?:\.\d+)?)x(?P<drid>\d+(?:\.\d+)?)"
    r"|donut_s(?P<dsod>\d+(?:\.\d+)?)x(?P<dsid>\d+(?:\.\d+)?)"
    r"|tri(?P<triw>\d+(?:\.\d+)?)x(?P<trih>\d+(?:\.\d+)?)"
    r"|th[rs](?P<thod>\d+(?:\.\d+)?)x(?P<thid>\d+(?:\.\d+)?)x(?P<thang>[+\-]?\d+(?:\.\d+)?)x(?P<thnum>\d+)x(?P<thgap>\d+(?:\.\d+)?)"
    r")$",
    re.I,
)


def _find_odb_root(path: Path) -> Path | None:
    cur = path.parent
    for _ in range(6):
        if (cur / "matrix" / "matrix").is_file() or (cur / "steps").is_dir() or (cur / "symbols").is_dir():
            return cur
        if cur.parent == cur:
            break
        cur = cur.parent
    return None


def _load_odb_matrix_roles(odb_root: Path | None) -> dict[str, str]:
    if odb_root is None:
        return {}
    matrix_file = odb_root / "matrix" / "matrix"
    if not matrix_file.is_file():
        return {}
    try:
        text = matrix_file.read_text(errors="ignore")
    except OSError:
        return {}
    rows: list[dict[str, str | int]] = []
    for m in re.finditer(r"LAYER\s*\{([^}]*)\}", text, flags=re.I | re.S):
        kv: dict[str, str] = {}
        for line in m.group(1).splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                kv[k.strip().upper()] = v.strip()
        name = kv.get("NAME", "").strip()
        if not name:
            continue
        try:
            row_num = int(kv.get("ROW", "0") or 0)
        except ValueError:
            row_num = len(rows) + 1
        rows.append({
            "row": row_num,
            "name": name.lower(),
            "context": kv.get("CONTEXT", "").upper(),
            "type": kv.get("TYPE", "").upper(),
            "add_type": kv.get("ADD_TYPE", "").upper(),
            "start": kv.get("START_NAME", "").lower(),
            "end": kv.get("END_NAME", "").lower(),
        })
    rows.sort(key=lambda r: int(r["row"]))
    cu_rows = [r for r in rows if r["context"] == "BOARD" and r["type"] in {"SIGNAL", "POWER_GROUND", "MIXED"}]
    first_cu = cu_rows[0] if cu_rows else None
    last_cu = cu_rows[-1] if len(cu_rows) > 1 else None
    first_row = int(first_cu["row"]) if first_cu else None
    last_row = int(last_cu["row"]) if last_cu else first_row

    roles: dict[str, str] = {}
    for r in rows:
        nm = str(r["name"])
        tp = str(r["type"])
        ctx = str(r["context"])
        rn = int(r["row"])
        if ctx == "BOARD" and tp in {"SIGNAL", "POWER_GROUND", "MIXED"}:
            if first_cu and nm == first_cu["name"]:
                roles[nm] = "top"
            elif last_cu and nm == last_cu["name"]:
                roles[nm] = "bottom"
            else:
                roles[nm] = "odb"
        elif ctx == "BOARD" and tp == "SOLDER_PASTE":
            if first_row is not None and last_row is not None and first_row != last_row:
                roles[nm] = "top_paste" if rn <= first_row else ("bottom_paste" if rn >= last_row else "odb")
            else:
                roles[nm] = "bottom_paste" if ("bot" in nm or nm.endswith("b")) else "top_paste"
        elif ctx == "BOARD" and tp == "SOLDER_MASK":
            if r["add_type"]:
                roles[nm] = "odb"
            elif first_row is not None and rn < first_row:
                roles[nm] = "top_mask"
            elif last_row is not None and rn > last_row:
                roles[nm] = "bottom_mask"
            else:
                roles[nm] = "bottom_mask" if ("bot" in nm or nm.endswith("b")) else "top_mask"
        elif ctx == "BOARD" and tp == "SILK_SCREEN":
            if first_row is not None and rn < first_row:
                roles[nm] = "top_silk"
            elif last_row is not None and rn > last_row:
                roles[nm] = "bottom_silk"
            else:
                roles[nm] = "bottom_silk" if ("bot" in nm or nm.endswith("b")) else "top_silk"
        elif tp == "ROUT" or any(k in nm for k in ("board_outline", "outline", "profile")):
            roles[nm] = "outline"
        elif tp == "DRILL":
            st, en = str(r["start"]), str(r["end"])
            if not st and not en:
                roles[nm] = "drill"
            elif first_cu and last_cu and {st, en} == {str(first_cu["name"]), str(last_cu["name"])}:
                roles[nm] = "drill"
            else:
                roles[nm] = "odb"
        else:
            roles[nm] = "odb"
    return roles


def _odb_rounded_rect_pts(w: float, h: float, rad: float, chamfer: bool = False) -> list[dict]:
    r = min(max(0.0, rad), w / 2.0, h / 2.0)
    hw, hh = w / 2.0, h / 2.0
    if r <= 1e-4:
        return [{"x": -hw, "y": -hh}, {"x": hw, "y": -hh}, {"x": hw, "y": hh}, {"x": -hw, "y": hh}]
    if chamfer:
        return [
            {"x": -hw + r, "y": -hh}, {"x": hw - r, "y": -hh},
            {"x": hw, "y": -hh + r}, {"x": hw, "y": hh - r},
            {"x": hw - r, "y": hh}, {"x": -hw + r, "y": hh},
            {"x": -hw, "y": hh - r}, {"x": -hw, "y": -hh + r},
        ]
    pts: list[dict] = []
    corners = [
        (hw - r, -hh + r, -90.0, 0.0),
        (hw - r, hh - r, 0.0, 90.0),
        (-hw + r, hh - r, 90.0, 180.0),
        (-hw + r, -hh + r, 180.0, 270.0),
    ]
    for cx, cy, a0, a1 in corners:
        for s in range(5):
            ang = math.radians(a0 + (a1 - a0) * (s / 4.0))
            pts.append({"x": cx + r * math.cos(ang), "y": cy + r * math.sin(ang)})
    return pts


def _read_odb_text(path: Path) -> str:
    if path.name.lower().endswith(".gz"):
        return gzip.decompress(path.read_bytes()).decode("utf-8", errors="ignore")
    return path.read_text(errors="ignore")


def _parse_odb_symbol_def(
    sym_name: str,
    sym_scale: float,
    odb_root: Path | None,
    sym_dirs: dict[str, Path],
    user_sym_cache: dict[str, dict],
    depth: int,
) -> dict:
    m = _ODB_STD_SYM_RE.match(sym_name)
    if m:
        if m.group("r"):
            d = float(m.group("rd")) * sym_scale
            r_pad = max(d / 2.0, 0.025)
            return {"w": d, "circle_r": r_pad, "prims": [{"type": "circle", "x": 0.0, "y": 0.0, "r": r_pad}]}
        if m.group("s"):
            s_mm = max(float(m.group("sd")) * sym_scale, 0.02)
            return {"w": s_mm, "prims": [{"type": "rect", "x": -s_mm / 2.0, "y": -s_mm / 2.0, "w": s_mm, "h": s_mm}]}
        if m.group("rw"):
            w_mm = max(float(m.group("rw")) * sym_scale, 0.02)
            h_mm = max(float(m.group("rh")) * sym_scale, 0.02)
            rk = (m.group("rk") or "").lower()
            rr = float(m.group("rr") or 0.0) * sym_scale
            if rk and rr > 0.005:
                return {"w": min(w_mm, h_mm), "prims": [{"type": "poly", "pts": _odb_rounded_rect_pts(w_mm, h_mm, rr, chamfer=(rk == "c"))}]}
            return {"w": min(w_mm, h_mm), "prims": [{"type": "rect", "x": -w_mm / 2.0, "y": -h_mm / 2.0, "w": w_mm, "h": h_mm}]}
        if m.group("ov"):
            w_mm = max(float(m.group("ow")) * sym_scale, 0.02)
            h_mm = max(float(m.group("oh")) * sym_scale, 0.02)
            return {"w": min(w_mm, h_mm), "prims": [{"type": "oval", "x": 0.0, "y": 0.0, "w": w_mm, "h": h_mm}]}
        if m.group("octw"):
            w_mm = max(float(m.group("octw")) * sym_scale, 0.02)
            h_mm = max(float(m.group("octh")) * sym_scale, 0.02)
            r_mm = float(m.group("octr")) * sym_scale
            return {"w": min(w_mm, h_mm), "prims": [{"type": "poly", "pts": _odb_rounded_rect_pts(w_mm, h_mm, r_mm, chamfer=True)}]}
        if m.group("drod"):
            od = max(float(m.group("drod")) * sym_scale, 0.04)
            id_mm = max(float(m.group("drid")) * sym_scale, 0.0)
            prims = [{"type": "circle", "x": 0.0, "y": 0.0, "r": od / 2.0}]
            if 0.005 < id_mm < od:
                prims.append({"type": "circle", "x": 0.0, "y": 0.0, "r": id_mm / 2.0, "_localClear": True})
            return {"w": od, "prims": prims}
        if m.group("dsod"):
            od = max(float(m.group("dsod")) * sym_scale, 0.04)
            id_mm = max(float(m.group("dsid")) * sym_scale, 0.0)
            prims = [{"type": "rect", "x": -od / 2.0, "y": -od / 2.0, "w": od, "h": od}]
            if 0.005 < id_mm < od:
                prims.append({"type": "rect", "x": -id_mm / 2.0, "y": -id_mm / 2.0, "w": id_mm, "h": id_mm, "_localClear": True})
            return {"w": od, "prims": prims}
        if m.group("triw"):
            bw = max(float(m.group("triw")) * sym_scale, 0.02)
            bh = max(float(m.group("trih")) * sym_scale, 0.02)
            return {"w": min(bw, bh), "prims": [{"type": "poly", "pts": [{"x": -bw / 2.0, "y": -bh / 2.0}, {"x": bw / 2.0, "y": -bh / 2.0}, {"x": 0.0, "y": bh / 2.0}]}]}
        if m.group("thod"):
            od = max(float(m.group("thod")) * sym_scale, 0.05)
            id_mm = max(float(m.group("thid")) * sym_scale, 0.01)
            ang = float(m.group("thang"))
            gap = max(float(m.group("thgap")) * sym_scale, 0.01)
            qpolys = _thermal_quadrant_polys(0.0, 0.0, od, id_mm, gap, ang)
            if qpolys:
                return {"w": od, "prims": qpolys}
            return {"w": od, "prims": [{"type": "circle", "x": 0.0, "y": 0.0, "r": od / 2.0}, {"type": "circle", "x": 0.0, "y": 0.0, "r": id_mm / 2.0, "_localClear": True}]}

    low_sym = sym_name.lower()
    if depth < 2 and low_sym in sym_dirs:
        if low_sym in user_sym_cache:
            return user_sym_cache[low_sym]
        sdir = sym_dirs[low_sym]
        feat_p = sdir / "features"
        if not feat_p.is_file():
            feat_p = sdir / "features.gz"
        if feat_p.is_file():
            sub_objs, _ = _parse_odb_stream(_read_odb_text(feat_p), odb_root, sym_dirs, user_sym_cache, "odb", depth + 1)
            if sub_objs:
                prims = []
                for so in sub_objs:
                    cp = dict(so)
                    if cp.pop("pol", "dark") == "clear":
                        cp["_localClear"] = True
                    prims.append(cp)
                try:
                    bb = object_bounds(prims)
                    sw = max(min(bb["maxX"] - bb["minX"], bb["maxY"] - bb["minY"]), 0.05)
                except Exception:
                    sw = 0.2
                entry = {"w": sw, "prims": prims}
                user_sym_cache[low_sym] = entry
                return entry

    m_box = re.search(r"(\d+(?:\.\d+)?)x(\d+(?:\.\d+)?)", low_sym)
    if m_box:
        v1, v2 = float(m_box.group(1)), float(m_box.group(2))
        factor = 1.0 if (sym_scale > 0.01 and max(v1, v2) <= 5.0) else sym_scale
        w_mm, h_mm = max(v1 * factor, 0.04), max(v2 * factor, 0.04)
        return {"w": min(w_mm, h_mm), "prims": [{"type": "rect", "x": -w_mm / 2.0, "y": -h_mm / 2.0, "w": w_mm, "h": h_mm}]}
    return {"w": 0.2, "circle_r": 0.1, "prims": [{"type": "circle", "x": 0.0, "y": 0.0, "r": 0.1}]}


def _parse_odb_stream(
    text: str,
    odb_root: Path | None,
    sym_dirs: dict[str, Path],
    user_sym_cache: dict[str, dict],
    detected_kind: str,
    depth: int = 0,
) -> tuple[list[dict], dict]:
    # ODB++ default unit when UNITS= is omitted is INCH (coords in inch, symbols in mil).
    unit_name = "inch"
    coord_scale = 25.4
    default_sym_scale = 0.0254
    symbols: dict[int, dict] = {}
    objects: list[dict] = []
    in_surface = False
    surf_pol = "dark"
    contour_pol = "dark"
    contour_pts: list[tuple[float, float]] = []
    surface_count = 0
    is_drill = (detected_kind == "drill")

    def flush_odb_contour() -> None:
        nonlocal contour_pts, surface_count
        if len(contour_pts) >= 3:
            if contour_pts[0] != contour_pts[-1]:
                contour_pts.append(contour_pts[0])
            packed: list[float] = []
            ext = packed.extend
            for cx, cy in contour_pts:
                ext((cx, cy))
            objects.append({"type": "poly", "p": packed, "pol": contour_pol})
            surface_count += 1
        contour_pts = []

    def _odb_fin(*vals: float) -> bool:
        return all(math.isfinite(v) for v in vals)

    skipped_non_finite = 0
    for raw_line in text.splitlines():
        if not raw_line:
            continue
        c0 = raw_line[0]
        if c0 in "#@&":
            continue
        if c0 == "$":
            parts = raw_line.split()
            if len(parts) >= 2:
                try:
                    s_idx = int(parts[0][1:])
                except ValueError:
                    continue
                unit_override = parts[2].upper() if len(parts) >= 3 else ""
                s_scale = 0.0254 if unit_override == "I" else (0.001 if unit_override == "M" else default_sym_scale)
                symbols[s_idx] = _parse_odb_symbol_def(parts[1], s_scale, odb_root, sym_dirs, user_sym_cache, depth)
            continue
        if raw_line.startswith(("UNITS", "U ")):
            up_u = raw_line.upper()
            if "MM" in up_u:
                unit_name = "mm"
                coord_scale = 1.0
                default_sym_scale = 0.001
            else:
                unit_name = "inch"
                coord_scale = 25.4
                default_sym_scale = 0.0254
            continue

        head = raw_line.split(";", 1)[0] if ";" in raw_line else raw_line
        parts = head.split()
        if not parts:
            continue
        code = parts[0]
        try:
            if code == "L" and len(parts) >= 5:
                x1 = float(parts[1]) * coord_scale
                y1 = float(parts[2]) * coord_scale
                x2 = float(parts[3]) * coord_scale
                y2 = float(parts[4]) * coord_scale
                if not _odb_fin(x1, y1, x2, y2):
                    skipped_non_finite += 1
                    continue
                sym = symbols.get(int(parts[5])) if len(parts) >= 6 else None
                w = max(float(sym["w"]) if sym else 0.12, 0.05)
                if not math.isfinite(w):
                    w = 0.12
                pol = "clear" if (len(parts) >= 7 and parts[6] in {"N", "n"}) else "dark"
                objects.append({"type": "line", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "w": w, "pol": pol})
            elif code == "P" and len(parts) >= 3:
                px = float(parts[1]) * coord_scale
                py = float(parts[2]) * coord_scale
                if not _odb_fin(px, py):
                    skipped_non_finite += 1
                    continue
                sym = symbols.get(int(parts[3])) if len(parts) >= 4 else None
                pad_clear = (len(parts) >= 5 and parts[4] in {"N", "n"})
                if sym is None:
                    r_def = 0.125
                    obj = {"type": "circle", "x": px, "y": py, "r": r_def, "pol": "clear" if pad_clear else "dark"}
                    if is_drill:
                        obj["diameter"] = r_def * 2.0
                    objects.append(obj)
                elif "circle_r" in sym:
                    cr = float(sym["circle_r"])
                    if not math.isfinite(cr) or cr <= 0:
                        skipped_non_finite += 1
                        continue
                    obj = {"type": "circle", "x": px, "y": py, "r": cr, "pol": "clear" if pad_clear else "dark"}
                    if is_drill:
                        obj["diameter"] = round(cr * 2.0, 6)
                    objects.append(obj)
                else:
                    orient = int(parts[6]) if len(parts) >= 7 else 0
                    mirror = "N"
                    rot_ccw = 0.0
                    if orient in {1, 2, 3}:
                        rot_ccw = -90.0 * orient
                    elif orient in {4, 5, 6, 7}:
                        mirror = "X"
                        rot_ccw = 90.0 * (orient - 4)
                    elif orient == 8:
                        cw_deg = float(parts[7]) if len(parts) >= 8 else 0.0
                        if not math.isfinite(cw_deg):
                            skipped_non_finite += 1
                            continue
                        rot_ccw = -cw_deg
                    elif orient == 9:
                        cw_deg = float(parts[7]) if len(parts) >= 8 else 0.0
                        if not math.isfinite(cw_deg):
                            skipped_non_finite += 1
                            continue
                        mirror = "X"
                        rot_ccw = cw_deg
                    for prim in sym["prims"]:
                        obj = _transform_local_obj(prim, mirror, rot_ccw, 1.0, px, py)
                        l_clr = bool(obj.pop("_localClear", False))
                        eff_clr = (not l_clr) if pad_clear else l_clr
                        obj["pol"] = "clear" if eff_clr else "dark"
                        objects.append(obj)
            elif code == "A" and len(parts) >= 7:
                xs = float(parts[1]) * coord_scale
                ys = float(parts[2]) * coord_scale
                xe = float(parts[3]) * coord_scale
                ye = float(parts[4]) * coord_scale
                xc = float(parts[5]) * coord_scale
                yc = float(parts[6]) * coord_scale
                if not _odb_fin(xs, ys, xe, ye, xc, yc):
                    skipped_non_finite += 1
                    continue
                sym = symbols.get(int(parts[7])) if len(parts) >= 8 else None
                w = max(float(sym["w"]) if sym else 0.12, 0.05)
                pol = "clear" if (len(parts) >= 9 and parts[8] in {"N", "n"}) else "dark"
                cw = (len(parts) >= 11 and parts[10] in {"Y", "y"})
                arc_pts, _ = _arc_points_from_center(xs, ys, xe, ye, xc, yc, cw)
                sx, sy = xs, ys
                for ax, ay in arc_pts:
                    if not _odb_fin(ax, ay):
                        continue
                    objects.append({"type": "line", "x1": sx, "y1": sy, "x2": ax, "y2": ay, "w": w, "pol": pol})
                    sx, sy = ax, ay
            elif code == "S":
                if in_surface and contour_pts:
                    flush_odb_contour()
                in_surface = True
                surf_pol = "clear" if (len(parts) >= 2 and parts[1] in {"N", "n"}) else "dark"
            elif code == "OB" and len(parts) >= 3:
                if contour_pts:
                    flush_odb_contour()
                bx = float(parts[1]) * coord_scale
                by = float(parts[2]) * coord_scale
                if not _odb_fin(bx, by):
                    skipped_non_finite += 1
                    continue
                is_hole = (len(parts) >= 4 and parts[3] in {"H", "h"})
                contour_pol = ("clear" if surf_pol == "dark" else "dark") if is_hole else surf_pol
                contour_pts = [(bx, by)]
            elif code == "OS" and len(parts) >= 3:
                ox, oy = float(parts[1]) * coord_scale, float(parts[2]) * coord_scale
                if not _odb_fin(ox, oy):
                    skipped_non_finite += 1
                    continue
                contour_pts.append((ox, oy))
            elif code == "OC" and len(parts) >= 5:
                xe = float(parts[1]) * coord_scale
                ye = float(parts[2]) * coord_scale
                xc = float(parts[3]) * coord_scale
                yc = float(parts[4]) * coord_scale
                if not _odb_fin(xe, ye, xc, yc):
                    skipped_non_finite += 1
                    continue
                cw = (len(parts) >= 6 and parts[5] in {"Y", "y"})
                if contour_pts:
                    sx, sy = contour_pts[-1]
                    arc_pts, _ = _arc_points_from_center(sx, sy, xe, ye, xc, yc, cw)
                    contour_pts.extend(pt for pt in arc_pts if _odb_fin(pt[0], pt[1]))
                else:
                    contour_pts.append((xe, ye))
            elif code == "OE":
                flush_odb_contour()
            elif code == "SE":
                if contour_pts:
                    flush_odb_contour()
                in_surface = False
        except (ValueError, IndexError):
            continue
        if len(objects) >= MAX_OBJECTS_PER_LAYER:
            break

    if contour_pts:
        flush_odb_contour()
    meta_out = {"unit": unit_name, "symbols": len(symbols), "surfaces": surface_count}
    if skipped_non_finite:
        meta_out["skippedNonFinite"] = skipped_non_finite
    return objects, meta_out


def parse_odb_features(path: Path, kind: str) -> dict | None:
    rel = str(path.parent).replace("\\", "/")
    layer_name = path.parent.name
    odb_root = _find_odb_root(path)
    if path.name.lower() == "profile":
        detected = "outline"
    else:
        matrix_roles = _load_odb_matrix_roles(odb_root)
        detected = matrix_roles.get(layer_name.lower()) or detect_odb_layer_kind(rel, layer_name)
    sym_dirs: dict[str, Path] = {}
    if odb_root is not None and (odb_root / "symbols").is_dir():
        try:
            sym_dirs = {p.name.lower(): p for p in (odb_root / "symbols").iterdir() if p.is_dir()}
        except OSError:
            sym_dirs = {}
    text = _read_odb_text(path)
    objects, stats = _parse_odb_stream(text, odb_root, sym_dirs, {}, detected, depth=0)
    # Detect ODB++ stephdr STEP-REPEAT blocks so panelized ODB++ jobs expose explicit metadata.
    sr_count = 0
    step_dir = path.parent if path.name.lower() == "profile" else path.parent.parent.parent
    stephdr = step_dir / "stephdr"
    if stephdr.is_file():
        try:
            sr_count = len(re.findall(r"(?m)^\s*STEP-REPEAT\s*\{", stephdr.read_text(errors="ignore"), re.I))
        except OSError:
            sr_count = 0
    odb_meta = {
        "source": "ODB++ features",
        "unit": stats["unit"],
        "apertures": stats["symbols"],
        "regions": stats["surfaces"],
        "truncated": len(objects) >= MAX_OBJECTS_PER_LAYER,
    }
    if stats.get("skippedNonFinite"):
        odb_meta["skippedNonFinite"] = stats["skippedNonFinite"]
    if sr_count:
        odb_meta["odbStepRepeatCount"] = sr_count
    return layer_record(path, detected, objects, odb_meta)


def detect_odb_layer_kind(rel: str, layer_name: str) -> str:
    ln = layer_name.lower()
    text = f"{rel}/{layer_name}".lower()
    if any(k in ln for k in ("rout", "outline", "profile")):
        return "outline"
    if "drill" in text or re.fullmatch(r"d_\d+_\d+", ln):
        return "drill"
    if ln in {"top_layer", "top", "gtl", "l1"} or "top_layer" in text:
        return "top"
    if ln in {"bottom_layer", "bottom", "bot", "gbl"} or "bottom_layer" in text:
        return "bottom"
    if ln in {"soldermask_top", "top_solder", "gts", "smt"} or "top_solder" in text or "soldermask_top" in text:
        return "top_mask"
    if ln in {"soldermask_bottom", "soldermask_bot", "bottom_solder", "gbs", "smb"} or "bottom_solder" in text or "soldermask_bot" in text:
        return "bottom_mask"
    if ln in {"spt", "top_paste", "solderpaste_top", "gtp"} or "top_paste" in text:
        return "top_paste"
    if ln in {"spb", "bottom_paste", "solderpaste_bottom", "solderpaste_bot", "gbp"} or "bottom_paste" in text:
        return "bottom_paste"
    if ln in {"sst", "top_overlay", "top_silk", "silkscreen_top", "gto"} or "top_overlay" in text:
        return "top_silk"
    if ln in {"ssb", "bottom_overlay", "bottom_silk", "silkscreen_bottom", "silkscreen_bot", "gbo"} or "bottom_overlay" in text:
        return "bottom_silk"
    return "odb"


def layer_record(path: Path, kind: str, objects: list[dict], meta: dict) -> dict | None:
    if not objects:
        return None
    bounds = object_bounds(objects)
    meta = dict(meta)
    meta["audit"] = build_layer_audit(objects, meta)
    low_name = path.name.lower()
    display_name = (
        f"{path.parent.name}_profile"
        if low_name == "profile"
        else (path.parent.name if low_name in {"features", "features.gz"} else path.name)
    )
    return {
        "name": display_name,
        "path": str(path),
        "kind": kind,
        "objects": objects,
        "objectCount": len(objects),
        "bounds": bounds,
        "meta": meta,
    }


def add_obj(objects: list[dict], obj: dict) -> None:
    objects.append(obj)


def top_counter(counter: Counter, limit: int = 12) -> dict:
    return {str(k): v for k, v in counter.most_common(limit)}


def build_layer_audit(objects: list[dict], meta: dict) -> dict:
    type_counts: Counter = Counter()
    polarity_counts: Counter = Counter()
    dcode_counts: Counter = Counter()
    aperture_counts: Counter = Counter()
    aperture_shape_counts: Counter = Counter()
    stroke_counts: Counter = Counter()
    cap_counts: Counter = Counter()
    fill_line_objects = 0
    for obj in objects:
        typ = obj.get("type", "?")
        type_counts[typ] += 1
        polarity_counts[obj.get("pol", "dark")] += 1
        dc = obj.get("dcode")
        if dc:
            dcode_counts[dc] += 1
        ap = obj.get("aperture")
        if ap:
            aperture_counts[ap] += 1
            sp = ap.find(" ")
            aperture_shape_counts[ap[:sp] if sp > 0 else ap] += 1
        st = obj.get("apertureStroke")
        if st:
            stroke_counts[st] += 1
        if typ == "line":
            cap_counts[obj.get("cap")] += 1
        if obj.get("fillLine"):
            fill_line_objects += 1
    return {
        "objectTypes": dict(sorted(type_counts.items())),
        "polarity": dict(sorted(polarity_counts.items())),
        "dcodes": top_counter(dcode_counts),
        "apertures": top_counter(aperture_counts),
        "apertureShapes": dict(sorted(aperture_shape_counts.items())),
        "convertedStrokes": dict(sorted(stroke_counts.items())),
        "lineCaps": dict(sorted(cap_counts.items())),
        "commands": meta.get("commands") or {},
        "modalCommands": meta.get("modal") or {},
        "regions": meta.get("regions", 0),
        "g54": meta.get("g54", 0),
        "solidifiedFills": meta.get("solidifiedFills", 0),
        "scanlineFillLines": meta.get("scanlineFillLines", 0),
        "fillLineObjects": fill_line_objects,
        "truncated": bool(meta.get("truncated")),
    }


def object_bounds(objects: list[dict]) -> dict:
    min_x = min_y = float("inf")
    max_x = max_y = float("-inf")
    isfinite = math.isfinite
    for obj in objects:
        typ = obj["type"]
        if typ == "line":
            x1, y1, x2, y2 = obj["x1"], obj["y1"], obj["x2"], obj["y2"]
            if not (isfinite(x1) and isfinite(y1) and isfinite(x2) and isfinite(y2)):
                continue
            if x1 < min_x: min_x = x1
            if x1 > max_x: max_x = x1
            if x2 < min_x: min_x = x2
            if x2 > max_x: max_x = x2
            if y1 < min_y: min_y = y1
            if y1 > max_y: max_y = y1
            if y2 < min_y: min_y = y2
            if y2 > max_y: max_y = y2
        elif typ == "rect":
            x1, y1 = obj["x"], obj["y"]
            x2, y2 = x1 + obj["w"], y1 + obj["h"]
            if not (isfinite(x1) and isfinite(y1) and isfinite(x2) and isfinite(y2)):
                continue
            if x1 < min_x: min_x = x1
            if x1 > max_x: max_x = x1
            if x2 < min_x: min_x = x2
            if x2 > max_x: max_x = x2
            if y1 < min_y: min_y = y1
            if y1 > max_y: max_y = y1
            if y2 < min_y: min_y = y2
            if y2 > max_y: max_y = y2
        elif typ == "poly":
            packed = obj.get("p")
            if isinstance(packed, list) and packed:
                for idx in range(0, len(packed) - 1, 2):
                    px, py = packed[idx], packed[idx + 1]
                    if not (isfinite(px) and isfinite(py)):
                        continue
                    if px < min_x: min_x = px
                    if px > max_x: max_x = px
                    if py < min_y: min_y = py
                    if py > max_y: max_y = py
            else:
                for pt in obj.get("pts") or []:
                    if isinstance(pt, dict) and "x" in pt and "y" in pt:
                        px, py = pt["x"], pt["y"]
                        if not (isfinite(px) and isfinite(py)):
                            continue
                        if px < min_x: min_x = px
                        if px > max_x: max_x = px
                        if py < min_y: min_y = py
                        if py > max_y: max_y = py
        else:
            r = obj.get("r", max(obj.get("w", 0.1), obj.get("h", 0.1)) / 2)
            ox, oy = obj["x"], obj["y"]
            if not (isfinite(ox) and isfinite(oy) and isfinite(r)):
                continue
            if ox - r < min_x: min_x = ox - r
            if ox + r > max_x: max_x = ox + r
            if oy - r < min_y: min_y = oy - r
            if oy + r > max_y: max_y = oy + r
    if min_x == float("inf") or min_y == float("inf"):
        raise ValueError("Katman geometrisi koordinat sınırı üretmedi.")
    return {"minX": min_x, "minY": min_y, "maxX": max_x, "maxY": max_y}


def merge_bounds(bounds_list: list[dict]) -> dict | None:
    valid = [b for b in (bounds_list or []) if isinstance(b, dict) and all(k in b for k in ("minX", "minY", "maxX", "maxY"))]
    if not valid:
        return None
    return {
        "minX": min(b["minX"] for b in valid),
        "minY": min(b["minY"] for b in valid),
        "maxX": max(b["maxX"] for b in valid),
        "maxY": max(b["maxY"] for b in valid),
    }



def sanitize_report_filename(name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", str(name or "ProjectCam_raporu")).strip("._")
    if not base:
        base = "ProjectCam_raporu"
    if not base.lower().endswith(".pdf"):
        base += ".pdf"
    return base[:180]


def find_desktop_dir() -> Path | None:
    home = Path.home()
    candidates: list[Path] = []
    if os.name == "nt":
        try:
            import winreg
            key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                raw, _ = winreg.QueryValueEx(key, "Desktop")
                if raw:
                    candidates.append(Path(os.path.expandvars(str(raw))))
        except Exception:
            pass
    candidates.extend([
        home / "Desktop",
        home / "Masaüstü",
        home / "OneDrive" / "Desktop",
        home / "OneDrive" / "Masaüstü",
    ])
    seen: set[str] = set()
    for candidate in candidates:
        key = str(candidate).lower()
        if key in seen:
            continue
        seen.add(key)
        if candidate.exists() and candidate.is_dir():
            return candidate
    return None


def decode_data_uri_image(value: str | None, max_bytes: int = 16 * 1024 * 1024) -> bytes | None:
    if not value or not isinstance(value, str):
        return None
    if len(value) > int(max_bytes * 1.4) + 64:
        return None
    match = re.match(r"^data:image/(?:png|jpeg|jpg);base64,(.+)$", value, re.I | re.S)
    if not match:
        return None
    try:
        data = base64.b64decode(match.group(1), validate=False)
        if not data or len(data) > max_bytes:
            return None
        return data
    except Exception:
        return None


def build_compare_report_pdf(payload: dict) -> bytes:
    try:
        from reportlab.lib import colors
        from reportlab.lib.enums import TA_CENTER, TA_RIGHT
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import mm
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.platypus import (
            SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image as RLImage,
            PageBreak, HRFlowable, KeepTogether
        )
    except Exception as exc:
        raise RuntimeError(f"PDF motoru kullanılamıyor: {exc}") from exc

    from xml.sax.saxutils import escape as xml_escape

    font_candidates: list[tuple[Path, Path]] = []
    custom_font_dir = os.environ.get("ARDENIX_PDF_FONT_DIR", "").strip()
    if custom_font_dir:
        cfd = Path(custom_font_dir)
        font_candidates.extend([
            (cfd / 'DejaVuSans.ttf', cfd / 'DejaVuSans-Bold.ttf'),
            (cfd / 'NotoSans-Regular.ttf', cfd / 'NotoSans-Bold.ttf'),
            (cfd / 'LiberationSans-Regular.ttf', cfd / 'LiberationSans-Bold.ttf'),
        ])
    font_candidates.extend([
        (Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'), Path('/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf')),
        (Path('/usr/share/fonts/dejavu/DejaVuSans.ttf'), Path('/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf')),
        (Path('/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf'), Path('/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf')),
        (Path('/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf'), Path('/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf')),
        (Path('/usr/share/fonts/truetype/freefont/FreeSans.ttf'), Path('/usr/share/fonts/truetype/freefont/FreeSansBold.ttf')),
        (Path('/System/Library/Fonts/Supplemental/Arial.ttf'), Path('/System/Library/Fonts/Supplemental/Arial Bold.ttf')),
        (Path('/Library/Fonts/Arial.ttf'), Path('/Library/Fonts/Arial Bold.ttf')),
        (Path('C:/Windows/Fonts/arial.ttf'), Path('C:/Windows/Fonts/arialbd.ttf')),
        (Path('C:/Windows/Fonts/segoeui.ttf'), Path('C:/Windows/Fonts/segoeuib.ttf')),
        (Path.home() / 'AppData/Local/Microsoft/Windows/Fonts/arial.ttf', Path.home() / 'AppData/Local/Microsoft/Windows/Fonts/arialbd.ttf'),
    ])
    font_name, bold_name = 'Helvetica', 'Helvetica-Bold'
    for regular, bold in font_candidates:
        if not (regular.exists() and bold.exists()):
            continue
        try:
            pdfmetrics.registerFont(TTFont('ArdenixSans', str(regular)))
            pdfmetrics.registerFont(TTFont('ArdenixSans-Bold', str(bold)))
            font_name, bold_name = 'ArdenixSans', 'ArdenixSans-Bold'
            break
        except Exception:
            continue

    report = payload.get('report') if isinstance(payload.get('report'), dict) else {}
    snapshots = payload.get('snapshots') if isinstance(payload.get('snapshots'), list) else []
    project_name = str(report.get('projectName') or 'ProjectCam')
    report_type = 'Stencil Compare' if report.get('type') == 'stencil' else 'Gerber Compare'
    kind = 'stencil' if report.get('type') == 'stencil' else 'gerber'
    status = str(report.get('status') or 'NOT ANALYZED').upper()
    generated_at = str(report.get('generatedAt') or datetime.now().isoformat(timespec='seconds'))
    report_id = str(report.get('reportId') or uuid.uuid4().hex[:10].upper())

    buffer = BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, rightMargin=14*mm, leftMargin=14*mm,
        topMargin=15*mm, bottomMargin=15*mm, title=f"{project_name} - {report_type} Raporu",
        author='Ardenix Gerber Viewer', subject='PCB CAM Compare Report'
    )
    styles = getSampleStyleSheet()
    base = ParagraphStyle('Base', parent=styles['BodyText'], fontName=font_name, fontSize=8.3, leading=10.5, textColor=colors.HexColor('#26364d'))
    small = ParagraphStyle('Small', parent=base, fontSize=7.0, leading=8.6, textColor=colors.HexColor('#617089'))
    tiny = ParagraphStyle('Tiny', parent=small, fontSize=6.2, leading=7.5)
    h1 = ParagraphStyle('H1', parent=styles['Heading1'], fontName=bold_name, fontSize=18, leading=21, textColor=colors.HexColor('#10213b'), spaceAfter=3)
    h2 = ParagraphStyle('H2', parent=styles['Heading2'], fontName=bold_name, fontSize=11, leading=14, textColor=colors.HexColor('#19345d'), spaceBefore=7, spaceAfter=5)
    h3 = ParagraphStyle('H3', parent=h2, fontSize=9.5, leading=12, spaceBefore=4, spaceAfter=3)
    white_bold = ParagraphStyle('WhiteBold', parent=base, fontName=bold_name, textColor=colors.white, alignment=TA_CENTER)
    center = ParagraphStyle('Center', parent=base, alignment=TA_CENTER)

    def P(value, style=base):
        return Paragraph(xml_escape(str(value if value is not None else '-')), style)

    def fmt_num(v, digits=3):
        try: return f"{float(v):.{digits}f}"
        except Exception: return '-'

    def image_flow(snap, max_w=165*mm, max_h=92*mm):
        if not isinstance(snap, dict): return None
        raw = decode_data_uri_image(snap.get('data'))
        if not raw: return None
        try:
            from PIL import Image as PILImage
            im = PILImage.open(BytesIO(raw)); w, h = im.size
            ratio = min(max_w/max(w,1), max_h/max(h,1))
            return RLImage(BytesIO(raw), width=w*ratio, height=h*ratio)
        except Exception:
            return None

    def layer_stats_table(stat):
        if not isinstance(stat, dict): return P('Katman bilgisi bulunamadı.', small)
        shapes = stat.get('shapeCounts') if isinstance(stat.get('shapeCounts'), dict) else {}
        rows = [
            ['Katman', stat.get('name','-'), 'Role', stat.get('role','-')],
            ['Dış Ölçü', stat.get('boundsText','-'), 'Obje', str(stat.get('objectCount',0))],
            ['Açıklık / Aperture', str(stat.get('apertureCount',0)), 'Açıklık Alanı', f"{fmt_num(stat.get('apertureAreaMm2',0))} mm²"],
            ['Aperture Pattern', stat.get('aperturePatternText','-'), 'Dark / Clear', f"{stat.get('darkCount',0)} / {stat.get('clearCount',0)}"],
            ['Şekiller', f"Rect {shapes.get('rect',0)} · Oval {shapes.get('oval',0)} · Circle {shapes.get('circle',0)}", 'Poly / Line', f"{shapes.get('poly',0)} / {shapes.get('line',0)}"],
        ]
        t = Table(rows, colWidths=[31*mm, 54*mm, 31*mm, 49*mm])
        t.setStyle(TableStyle([
            ('FONTNAME',(0,0),(-1,-1),font_name),('FONTSIZE',(0,0),(-1,-1),7.2),
            ('BACKGROUND',(0,0),(0,-1),colors.HexColor('#eef4fb')),('BACKGROUND',(2,0),(2,-1),colors.HexColor('#eef4fb')),
            ('FONTNAME',(0,0),(0,-1),bold_name),('FONTNAME',(2,0),(2,-1),bold_name),
            ('GRID',(0,0),(-1,-1),0.35,colors.HexColor('#c9d5e6')),('VALIGN',(0,0),(-1,-1),'MIDDLE'),
            ('TOPPADDING',(0,0),(-1,-1),3.4),('BOTTOMPADDING',(0,0),(-1,-1),3.4),
        ]))
        return t

    status_colors = {'PASS': ('#0f8a5f','#e8f8f2'),'WARNING':('#b77900','#fff6dd'),'FAIL':('#c0392b','#fdeceb'),'NOT ANALYZED':('#53657d','#edf2f7')}
    status_fg,status_bg = status_colors.get(status,status_colors['NOT ANALYZED'])
    story=[]
    logo_path=STATIC/'assets'/'ardenix-app-icon-dark.png'
    logo=RLImage(str(logo_path),width=17*mm,height=17*mm) if logo_path.exists() else P('A',h1)
    title_block=[P('ARDENIX CAM STUDIO',h1),P(f'{report_type} Teknik Karşılaştırma Raporu',base)]
    status_table=Table([[P(status,white_bold)]],colWidths=[35*mm],rowHeights=[10*mm])
    status_table.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),colors.HexColor(status_fg)),('BOX',(0,0),(-1,-1),.8,colors.HexColor(status_fg)),('VALIGN',(0,0),(-1,-1),'MIDDLE')]))
    head=Table([[logo,title_block,status_table]],colWidths=[21*mm,102*mm,42*mm],hAlign='LEFT')
    head.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'MIDDLE'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),3),('TOPPADDING',(0,0),(-1,-1),0),('BOTTOMPADDING',(0,0),(-1,-1),0)]))
    story += [head,Spacer(1,4*mm),HRFlowable(width='100%',thickness=1,color=colors.HexColor('#2f6ee5')),Spacer(1,3*mm)]

    meta=[['Proje',project_name,'Rapor ID',report_id],['Karşılaştırma',report_type,'Oluşturma',generated_at.replace('T',' ')],['Uygulama',f"Ardenix Gerber Viewer V{report.get('version','9.8.17')}",'Analiz Durumu',str(report.get('analysisState') or '-')]]
    mt=Table(meta,colWidths=[25*mm,58*mm,26*mm,56*mm])
    mt.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font_name),('FONTSIZE',(0,0),(-1,-1),7.8),('BACKGROUND',(0,0),(0,-1),colors.HexColor('#eef4fb')),('BACKGROUND',(2,0),(2,-1),colors.HexColor('#eef4fb')),('FONTNAME',(0,0),(0,-1),bold_name),('FONTNAME',(2,0),(2,-1),bold_name),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#c9d5e6')),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
    story += [mt,Spacer(1,4*mm)]
    summary_box=Table([[P(report.get('resultSummary') or 'Karşılaştırma özeti henüz oluşturulmadı.',base)]],colWidths=[165*mm])
    summary_box.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,-1),colors.HexColor(status_bg)),('BOX',(0,0),(-1,-1),.8,colors.HexColor(status_fg)),('LEFTPADDING',(0,0),(-1,-1),8),('RIGHTPADDING',(0,0),(-1,-1),8),('TOPPADDING',(0,0),(-1,-1),7),('BOTTOMPADDING',(0,0),(-1,-1),7)]))
    story.append(summary_box)

    files=report.get('files') if isinstance(report.get('files'),dict) else {}; source=files.get('source') or {}; target=files.get('target') or {}; mapping=report.get('mapping') or {}
    story += [P('Dosyalar ve Mapping',h2)]
    ft=Table([['Kaynak',source.get('name','-'),source.get('role','-'),str(source.get('layerCount','-'))],['Hedef',target.get('name','-'),target.get('role','-'),str(target.get('layerCount','-'))],['Mapping',f"Eşleşen: {mapping.get('matched',0)}",f"İnceleme: {mapping.get('review',0)}",f"Eksik: {mapping.get('missing',0)}"]],colWidths=[21*mm,67*mm,45*mm,32*mm])
    ft.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font_name),('FONTSIZE',(0,0),(-1,-1),7.7),('BACKGROUND',(0,0),(0,-1),colors.HexColor('#eef4fb')),('FONTNAME',(0,0),(0,-1),bold_name),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#ccd7e6')),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
    story.append(ft)

    alignment=report.get('alignment') if isinstance(report.get('alignment'),dict) else {}
    story += [P('Hizalama ve Yön',h2)]
    at=Table([['Kaynak Origin',alignment.get('sourceOriginText','Seçilmedi'),'Hedef Origin',alignment.get('targetOriginText','Seçilmedi')],['Offset X',f"{fmt_num(alignment.get('offsetX'),4)} mm",'Offset Y',f"{fmt_num(alignment.get('offsetY'),4)} mm"],['Rotation',f"{fmt_num(alignment.get('rotation'),1)}°",'Mirror',alignment.get('mirrorText','Yok')],['ROI',alignment.get('roiText','-'),'Güven',alignment.get('confidenceText','Pending')]],colWidths=[30*mm,52.5*mm,30*mm,52.5*mm])
    at.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font_name),('FONTSIZE',(0,0),(-1,-1),7.7),('BACKGROUND',(0,0),(0,-1),colors.HexColor('#eef4fb')),('BACKGROUND',(2,0),(2,-1),colors.HexColor('#eef4fb')),('FONTNAME',(0,0),(0,-1),bold_name),('FONTNAME',(2,0),(2,-1),bold_name),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#ccd7e6')),('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
    story.append(at)

    metrics=report.get('metrics') if isinstance(report.get('metrics'),dict) else {}
    story += [P('Analiz Özeti',h2)]
    metric_data=[[P('Critical',small),P('Warning',small),P('Minor',small),P('Cosmetic',small),P('Missing Layer',small)],[str(metrics.get('critical',0)),str(metrics.get('warning',0)),str(metrics.get('minor',0)),str(metrics.get('cosmetic',0)),str(metrics.get('missingLayers',0))]]
    metrict=Table(metric_data,colWidths=[33*mm]*5,rowHeights=[7*mm,10*mm])
    metrict.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font_name),('FONTSIZE',(0,1),(-1,1),14),('FONTNAME',(0,1),(-1,1),bold_name),('ALIGN',(0,0),(-1,-1),'CENTER'),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#eef4fb')),('GRID',(0,0),(-1,-1),.4,colors.HexColor('#c8d4e5')),('TEXTCOLOR',(0,1),(0,1),colors.HexColor('#c0392b')),('TEXTCOLOR',(1,1),(1,1),colors.HexColor('#b77900'))]))
    story.append(metrict)

    if kind=='stencil':
        sm=report.get('stencilMetrics') if isinstance(report.get('stencilMetrics'),dict) else {}; pcb=sm.get('pcb') or {}; st=sm.get('stencil') or {}
        story += [P('Stencil Açıklık ve Çerçeve Özeti',h2)]
        rows=[['Parametre','PCB Paste','Stencil / Elek'],['Toplam açıklık / aperture',str(pcb.get('apertureCount',0)),str(st.get('apertureCount',0))],['En dış ölçü',pcb.get('boundsText','-'),st.get('boundsText','-')],['Aperture pattern ölçüsü',pcb.get('aperturePatternText','-'),st.get('aperturePatternText','-')],['Toplam açıklık alanı',f"{fmt_num(pcb.get('apertureAreaMm2',0))} mm²",f"{fmt_num(st.get('apertureAreaMm2',0))} mm²"],['Obje sayısı',str(pcb.get('objectCount',0)),str(st.get('objectCount',0))]]
        smt=Table(rows,colWidths=[55*mm,55*mm,55*mm],repeatRows=1)
        smt.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font_name),('FONTSIZE',(0,0),(-1,-1),7.3),('FONTNAME',(0,0),(-1,0),bold_name),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#19345d')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#cbd6e5')),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
        story.append(smt)
        ep=report.get('stencilEngineeringProfile') if isinstance(report.get('stencilEngineeringProfile'),dict) else {}
        if ep:
            thickness=ep.get('thicknessUm')
            fw=ep.get('frameWidthMm'); fh=ep.get('frameHeightMm')
            def src_label(src):
                return {'user':'Kullanıcı girişi','filename':'Dosya adından tahmin','gbx':'GBX dış geometrisi','not-entered':'Girilmedi'}.get(str(src or ''),str(src or 'Girilmedi'))
            story += [P('Elek Teknik Bilgileri',h2)]
            erows=[['Parametre','Değer','Kaynak'],
                   ['Elek kalınlığı',f"{fmt_num(thickness,0)} µm" if thickness else 'Girilmedi',src_label(ep.get('thicknessSource'))],
                   ['Dış çerçeve',f"{fmt_num(fw,3)} x {fmt_num(fh,3)} mm" if fw and fh else 'Girilmedi',src_label(ep.get('frameSource'))],
                   ['Minimum area ratio kriteri',fmt_num(ep.get('minAreaRatio',0.66),2),'Proses kriteri'],
                   ['Bilgi doğrulaması','Kullanıcı doğruladı' if ep.get('verified') else 'Doğrulanmadı','Kullanıcı durumu']]
            et=Table(erows,colWidths=[58*mm,55*mm,52*mm],repeatRows=1)
            et.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font_name),('FONTSIZE',(0,0),(-1,-1),7.3),('FONTNAME',(0,0),(-1,0),bold_name),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#19345d')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#cbd6e5')),('BACKGROUND',(0,1),(0,-1),colors.HexColor('#eef4fb')),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
            story.append(et)
        am=report.get('stencilApertureMetrics') if isinstance(report.get('stencilApertureMetrics'),dict) else {}
        if am:
            story += [P('Stencil Aperture Eşleştirme Sonuçları',h2)]
            arows=[['Parametre','Sonuç','Parametre','Sonuç'],
                   ['PCB Paste aperture',str(am.get('pcbApertures',0)),'Stencil aperture',str(am.get('stencilApertures',0))],
                   ['Eşleşen',str(am.get('matched',0)),'Temiz eşleşen',str(am.get('cleanMatched',0))],
                   ['Eksik aperture',str(am.get('missing',0)),'Ekstra aperture',str(am.get('extra',0))],
                   ['Konum farkı',str(am.get('positionDelta',0)),'Alan farkı',str(am.get('areaDelta',0))],
                   ['Şekil uyuşmazlığı',str(am.get('shapeMismatch',0)),'Overlap Score',f"%{fmt_num(am.get('overlapScore',0),2)}"],
                   ['Kabul edilen küçültme',str(am.get('acceptedReduction',0)),'Fiducial adayı',str(am.get('fiducialCandidates',0))],
                   ['Diğer yardımcı geometri',str(max(0,(am.get('auxiliaryFeatures',0) or 0)-(am.get('fiducialCandidates',0) or 0))),'Ham stencil aperture',str(am.get('rawStencilApertures',0))],
                   ['Area ratio riski',str(am.get('areaRatioRisk',0)),'Minimum area ratio',('-' if am.get('minAreaRatio') is None else fmt_num(am.get('minAreaRatio'),2))],
                   ['Temiz eşleşme skoru',f"%{fmt_num(am.get('cleanScore',0),2)}",'Ortalama reduction',f"%{fmt_num(am.get('averageReductionPct',0),2)}"]]
            amt=Table(arows,colWidths=[48*mm,34.5*mm,48*mm,34.5*mm],repeatRows=1)
            amt.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font_name),('FONTSIZE',(0,0),(-1,-1),7.3),('FONTNAME',(0,0),(-1,0),bold_name),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#19345d')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('BACKGROUND',(0,1),(0,-1),colors.HexColor('#eef4fb')),('BACKGROUND',(2,1),(2,-1),colors.HexColor('#eef4fb')),('FONTNAME',(0,1),(0,-1),bold_name),('FONTNAME',(2,1),(2,-1),bold_name),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#cbd6e5')),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
            story.append(amt)
            tol=am.get('tolerances') if isinstance(am.get('tolerances'),dict) else {}
            if tol:
                story.append(P(f"Toleranslar: Konum OK ≤ {fmt_num(tol.get('positionOkMm',0),3)} mm, Konum Fail > {fmt_num(tol.get('positionFailMm',0),3)} mm, Alan OK ≤ %{fmt_num(tol.get('areaOkPct',0),1)}, Alan Review > %{fmt_num(tol.get('areaReviewPct',0),1)}, Match Radius {fmt_num(tol.get('matchRadiusMm',0),3)} mm.",small))

    if kind=='gerber':
        gm=report.get('gerberAccuracyMetrics') if isinstance(report.get('gerberAccuracyMetrics'),dict) else {}
        if gm:
            story += [P('Gerber Role Doğruluk Analizi',h2)]
            drill=gm.get('drill') if isinstance(gm.get('drill'),dict) else {}; outline=gm.get('outline') if isinstance(gm.get('outline'),dict) else {}; lowest=gm.get('lowestRole') if isinstance(gm.get('lowestRole'),dict) else {}
            grows=[['Parametre','Sonuç','Parametre','Sonuç'],
                   ['Ortalama role overlap',f"%{fmt_num(gm.get('averageOverlapScore',0),2)}",'En düşük role',f"{lowest.get('label','-')} / %{fmt_num(lowest.get('score',0),2)}"],
                   ['Drill kaynak / hedef',f"{drill.get('sourceCount',0)} / {drill.get('targetCount',0)}",'Drill eşleşen',str(drill.get('matched',0))],
                   ['Drill eksik / ekstra',f"{drill.get('missing',0)} / {drill.get('extra',0)}",'Konum / çap farkı',f"{drill.get('positionDelta',0)} / {drill.get('diameterDelta',0)}"],
                   ['Outline ΔW',f"{fmt_num(outline.get('widthDeltaMm',0),3)} mm",'Outline ΔH',f"{fmt_num(outline.get('heightDeltaMm',0),3)} mm"],
                   ['Outline merkez farkı',f"{fmt_num(outline.get('centerDeltaMm',0),3)} mm",'Analiz süresi',f"{fmt_num(gm.get('elapsedMs',0),1)} ms"]]
            gmt=Table(grows,colWidths=[48*mm,34.5*mm,48*mm,34.5*mm],repeatRows=1)
            gmt.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font_name),('FONTSIZE',(0,0),(-1,-1),7.3),('FONTNAME',(0,0),(-1,0),bold_name),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#19345d')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('BACKGROUND',(0,1),(0,-1),colors.HexColor('#eef4fb')),('BACKGROUND',(2,1),(2,-1),colors.HexColor('#eef4fb')),('FONTNAME',(0,1),(0,-1),bold_name),('FONTNAME',(2,1),(2,-1),bold_name),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#cbd6e5')),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
            story.append(gmt)
            roles=gm.get('roles') if isinstance(gm.get('roles'),list) else []
            if roles:
                story += [P('Role Bazlı Hassasiyet Metrikleri',h2)]
                rrows=[['Role','Overlap','Alan Δ','Merkez Δ','Ölçü ΔW / ΔH']]
                for r in roles[:30]:
                    rrows.append([r.get('roleLabel') or str(r.get('role','-')).replace('_',' ').title(),f"%{fmt_num(r.get('overlapScore',0),2)}",f"%{fmt_num(r.get('areaDeltaPct',0),2)}",f"{fmt_num(r.get('centerDeltaMm',0),3)} mm",f"{fmt_num(r.get('widthDeltaMm',0),3)} / {fmt_num(r.get('heightDeltaMm',0),3)} mm"])
                grt=Table(rrows,colWidths=[43*mm,27*mm,27*mm,31*mm,37*mm],repeatRows=1)
                grt.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font_name),('FONTSIZE',(0,0),(-1,-1),7.1),('FONTNAME',(0,0),(-1,0),bold_name),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#19345d')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#cbd6e5')),('ALIGN',(1,1),(-1,-1),'CENTER'),('VALIGN',(0,0),(-1,-1),'MIDDLE'),('TOPPADDING',(0,0),(-1,-1),3.5),('BOTTOMPADDING',(0,0),(-1,-1),3.5)]))
                story.append(grt)
            tol=gm.get('tolerances') if isinstance(gm.get('tolerances'),dict) else {}
            if tol:
                story.append(P(f"Toleranslar: genel konum uyarı {fmt_num(tol.get('positionWarnMm',0),3)} mm / fail {fmt_num(tol.get('positionFailMm',0),3)} mm; alan uyarı %{fmt_num(tol.get('areaWarnPct',0),1)}; outline uyarı {fmt_num(tol.get('outlineDimWarnMm',0),3)} mm; drill konum uyarı {fmt_num(tol.get('drillPosWarnMm',0),3)} mm; drill çap uyarı {fmt_num(tol.get('drillDiameterWarnMm',0),3)} mm.",small))

    role_summary=report.get('roleSummary') if isinstance(report.get('roleSummary'),list) else []
    if role_summary:
        story += [P('Role Bazlı Dağılım',h2)]
        rows=[['Role','Toplam','Critical','Warning','Minor/Cosmetic']]+[[r.get('role','-'),str(r.get('total',0)),str(r.get('critical',0)),str(r.get('warning',0)),str(r.get('soft',0))] for r in role_summary[:30]]
        rt=Table(rows,colWidths=[65*mm,25*mm,25*mm,25*mm,25*mm],repeatRows=1)
        rt.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font_name),('FONTSIZE',(0,0),(-1,-1),7.5),('FONTNAME',(0,0),(-1,0),bold_name),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#19345d')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#cbd6e5')),('ALIGN',(1,1),(-1,-1),'CENTER'),('TOPPADDING',(0,0),(-1,-1),3.5),('BOTTOMPADDING',(0,0),(-1,-1),3.5)]))
        story.append(rt)

    story += [PageBreak(),P('Rapor Parametreleri - Kısa Açıklama',h1)]
    glossary=[['Parametre','Anlamı'],['ROI','Karşılaştırmanın yapıldığı seçili kart / stencil alanı. Panelin tamamı yerine hedef hücreyi sınırlar.'],['Mapping','Dosya katmanlarının Top Copper, Bottom Paste, Outline gibi üretim rollerine atanması.'],['Origin / Offset','Kaynak ve hedef datasını aynı fiziksel noktada hizalamak için kullanılan referans ve X/Y kayması.'],['Confidence / Güven','Otomatik hizalama kullanıldığında önerinin güven oranı. Pending ise manuel origin ile çalışılmış veya skor hesaplanmamıştır.'],['Critical','Üretimi doğrudan etkileyebilecek bakır, drill veya outline farkı.'],['Warning','Mask, paste, silk veya tolerans doğrulaması gerektiren fark.'],['Aperture / Açıklık','Stencil üzerinde pasta geçişi için açılan tekil geometrik açıklık.'],['Overlap Score','Eşleştirilebilen aperture sayısının PCB Paste ve Stencil tarafındaki en yüksek aperture sayısına oranı.'],['Position Delta','Eşleşen aperture merkezleri arasındaki X/Y bileşke mesafe farkı.'],['Area Delta','Eşleşen aperture alanlarının yüzde farkı; bilinçli stencil reduction olabilir.'],['Shape Mismatch','Eşleşen bölgede rectangle, oval, circle veya polygon tiplerinin uyumsuzluğu.'],['Role Overlap','Aynı role atanmış Single ve Panel geometrilerinin raster kesişim / birleşim oranı. %100 tam geometrik örtüşmeyi gösterir.'],['Drill Position Delta','Eşleşen delik merkezleri arasındaki mesafe farkı.'],['Drill Diameter Delta','Eşleşen deliklerin çap farkı.'],['Outline Dimension Delta','Single ve Panel kart dış ölçülerindeki genişlik / yükseklik farkı.'],['Object / Obje','Gerber parser tarafından okunan çizgi, polygon, rectangle, oval veya circle primitive sayısı. Aperture sayısıyla aynı olmak zorunda değildir.']]
    gt=Table([[P(c,small) for c in row] for row in glossary],colWidths=[42*mm,123*mm],repeatRows=1)
    gt.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font_name),('FONTNAME',(0,0),(-1,0),bold_name),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#19345d')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('GRID',(0,0),(-1,-1),.35,colors.HexColor('#cbd6e5')),('VALIGN',(0,0),(-1,-1),'TOP'),('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
    story.append(gt)

    inventory=report.get('inventory') if isinstance(report.get('inventory'),dict) else {}; inv_source=inventory.get('source') if isinstance(inventory.get('source'),list) else []; inv_target=inventory.get('target') if isinstance(inventory.get('target'),list) else []
    inv_shots=[x for x in snapshots if isinstance(x,dict) and x.get('section')=='inventory']
    for side,stats,title in [('source',inv_source,'PCB Gerber Katmanları' if kind=='stencil' else 'Single / Golden Katmanları'),('target',inv_target,'Stencil / Elek Katmanları' if kind=='stencil' else 'Panel / Revision Katmanları')]:
        story += [PageBreak(),P(title,h1)]
        if not stats: story.append(P('Bu tarafta raporlanacak katman bulunamadı.',base)); continue
        for idx,stat in enumerate(stats):
            if idx: story.append(Spacer(1,4*mm))
            story.append(P(f"{idx+1}. {stat.get('name','-')} - {stat.get('role','-')}",h2))
            story.append(layer_stats_table(stat))
            snap=next((x for x in inv_shots if x.get('side')==side and x.get('layerId')==stat.get('id')),None)
            img=image_flow(snap,165*mm,82*mm)
            if img: story += [Spacer(1,2*mm),img,P(snap.get('caption',''),small)]
            else: story.append(P('Katman görseli alınamadı.',small))
            if idx < len(stats)-1: story.append(PageBreak())

    role_shots=[x for x in snapshots if isinstance(x,dict) and x.get('section')=='role']
    roles=[]
    for x in role_shots:
        if x.get('role') not in roles: roles.append(x.get('role'))
    if roles:
        story += [PageBreak(),P('Role Bazlı Karşılaştırma Görselleri',h1),P('Her role için kaynak katmanı, hedef katmanı, birleşim ve difference görünümü birlikte sunulur.',base)]
        for ridx,role in enumerate(roles):
            if ridx: story.append(PageBreak())
            story.append(P(str(role).replace('_',' ').title(),h1))
            cells=[]
            ordered=['single','panel','overlay','diff']
            for view in ordered:
                snap=next((x for x in role_shots if x.get('role')==role and x.get('view')==view),None)
                img=image_flow(snap,78*mm,52*mm)
                title=snap.get('title') if snap else {'single':'Kaynak','panel':'Hedef','overlay':'Overlay','diff':'Difference'}[view]
                cells.append([P(title,h3),img or P('Görsel yok',small)])
            grid=Table([[cells[0],cells[1]],[cells[2],cells[3]]],colWidths=[82.5*mm,82.5*mm])
            grid.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('BOX',(0,0),(-1,-1),.35,colors.HexColor('#cbd6e5')),('INNERGRID',(0,0),(-1,-1),.35,colors.HexColor('#cbd6e5')),('LEFTPADDING',(0,0),(-1,-1),4),('RIGHTPADDING',(0,0),(-1,-1),4),('TOPPADDING',(0,0),(-1,-1),4),('BOTTOMPADDING',(0,0),(-1,-1),4)]))
            story.append(grid)

    issues=report.get('issues') if isinstance(report.get('issues'),list) else []
    issue_shots=[x for x in snapshots if isinstance(x,dict) and x.get('section')=='issue']
    if issue_shots:
        story += [PageBreak(),P('Kritik ve Uyarı Difference Yakın Planları',h1),P('Her kritik/uyarı kaydı kendi fark bölgesine yakınlaştırılmış görüntüyle gösterilir.',base)]
        for n,snap in enumerate(issue_shots):
            issue=next((i for i in issues if i.get('id')==snap.get('issueId')),None) or {}
            if n and n%2==0: story.append(PageBreak())
            img=image_flow(snap,165*mm,62*mm)
            headtxt=f"#{snap.get('index',n+1)} {str(issue.get('severity','warning')).upper()} - {issue.get('role','-')} - {issue.get('side','-')}"
            block=[P(headtxt,h2),P(issue.get('description') or issue.get('note') or '-',base)]
            if img:block.append(img)
            block.append(P(f"Boyut: {fmt_num(issue.get('widthMm'))} x {fmt_num(issue.get('heightMm'))} mm · Alan: {fmt_num(issue.get('areaMm2'))} mm²",small))
            story.append(KeepTogether(block))

    story += [PageBreak(),P('Fark ve Uyarı Listesi',h1)]
    if issues:
        rows=[['#','Önem','Role','Taraf','Açıklama','Boyut / Alan']]
        for idx,item in enumerate(issues[:200],1):
            size=f"{fmt_num(item.get('widthMm'))} x {fmt_num(item.get('heightMm'))} mm / {fmt_num(item.get('areaMm2'))} mm²"
            rows.append([str(idx),str(item.get('severity','-')).upper(),str(item.get('role','-')),str(item.get('side','-')),P(item.get('description') or item.get('note') or '-',tiny),size])
        it=Table(rows,colWidths=[8*mm,20*mm,27*mm,21*mm,58*mm,31*mm],repeatRows=1)
        it.setStyle(TableStyle([('FONTNAME',(0,0),(-1,-1),font_name),('FONTSIZE',(0,0),(-1,-1),6.5),('FONTNAME',(0,0),(-1,0),bold_name),('BACKGROUND',(0,0),(-1,0),colors.HexColor('#19345d')),('TEXTCOLOR',(0,0),(-1,0),colors.white),('GRID',(0,0),(-1,-1),.3,colors.HexColor('#cbd6e5')),('VALIGN',(0,0),(-1,-1),'TOP'),('ALIGN',(0,0),(3,-1),'CENTER'),('TOPPADDING',(0,0),(-1,-1),3),('BOTTOMPADDING',(0,0),(-1,-1),3)]))
        story.append(it)
        if len(issues)>200: story.append(P(f"Not: İlk 200 kayıt gösterildi. Toplam kayıt: {len(issues)}",small))
    else: story.append(P('Listelenecek fark bulunmadı veya analiz henüz çalıştırılmadı.',base))

    assessment=report.get('engineeringAssessment') if isinstance(report.get('engineeringAssessment'),list) else []
    if kind=='stencil':
        story += [P('Mühendislik Değerlendirmesi',h2)]
        if assessment:
            for line in assessment: story.append(P(f"• {line}",base))
        else:
            story.append(P('Girilen teknik veri bulunmadığı için ek stencil mühendislik yorumu üretilemedi.',base))

    recs=report.get('recommendations') if isinstance(report.get('recommendations'),list) else []
    story += [P('Öneriler',h2)]
    if recs:
        for rec in recs: story.append(P(f"• {rec}",base))
    else: story.append(P('Ek öneri bulunmuyor.',base))

    def page_decor(canvas,doc_obj):
        canvas.saveState();canvas.setFont(font_name,7);canvas.setFillColor(colors.HexColor('#6a788e'));canvas.drawString(14*mm,8*mm,f"Ardenix Gerber Viewer - {project_name}");canvas.drawRightString(A4[0]-14*mm,8*mm,f"Sayfa {doc_obj.page}");canvas.setStrokeColor(colors.HexColor('#d8e1ed'));canvas.line(14*mm,11*mm,A4[0]-14*mm,11*mm);canvas.restoreState()

    doc.build(story,onFirstPage=page_decor,onLaterPages=page_decor)
    return buffer.getvalue()



def _ipc356_slice_int(line: str, start: int, end: int) -> int | None:
    raw = line[start:end].strip()
    if not raw:
        return None
    try:
        return int(raw)
    except ValueError:
        match = re.search(r"[-+]?\d+", raw)
        return int(match.group(0)) if match else None


def parse_ipc356_bytes(filename: str, data: bytes) -> dict:
    """Parse the IPC-D-356 test-record subset used by Repair Assist V1.

    The parser keeps electrical test points, net names, component/pin identity,
    access layer, feature type and optional dimensions. Conductor/adjacency
    records are summarized but are not converted into guessed copper paths.
    """
    if not data:
        raise ValueError("Netlist dosyası boş.")
    text = data.decode("utf-8", errors="replace")
    if text.count("�") > max(3, len(text) // 200):
        text = data.decode("latin-1", errors="replace")
    lines = [ln.rstrip("\r\n") for ln in text.splitlines() if ln.strip()]
    if not lines:
        raise ValueError("Netlist içinde okunabilir kayıt yok.")

    units = "inch"
    unit_scale = 0.0001 * 25.4  # IPC CUST 0 -> 0.0001 inch, output mm
    net_aliases: dict[str, str] = {}
    comments: list[str] = []
    records: list[dict] = []
    adjacency: dict[str, list[str]] = {}
    conductor_count = 0
    outline_count = 0
    malformed = 0
    feature_types = {
        "1": "through-hole",
        "2": "smt",
        "3": "tooling-feature",
        "4": "tooling-hole",
        "6": "non-plated-tooling-hole",
    }
    access_names = ["both", "top", "layer2", "layer3", "layer4", "layer5", "layer6", "layer7", "bottom"]

    for original in lines:
        line = original.rstrip()
        if not line:
            continue
        if line.startswith("C"):
            if len(comments) < 40:
                comments.append(line[2:].strip())
            continue
        if line.startswith("P"):
            parts = line[2:].strip().split()
            if not parts:
                continue
            key, value = parts[0], " ".join(parts[1:])
            if key == "UNITS":
                if value == "CUST 1":
                    units, unit_scale = "metric", 0.001
                else:
                    units, unit_scale = "inch", 0.0001 * 25.4
            elif re.fullmatch(r"NNAME\d+", key):
                net_aliases[key] = value
            continue
        code = line[:3]
        if code in {"317", "327", "367"}:
            try:
                padded = line.ljust(82)
                offset = 0
                if len(line) >= 27 and line[26] != "-":
                    found = line[26:].find("-")
                    offset = 0 if found < 0 else found
                net_name = padded[3:17].strip() or "(unnamed)"
                net_name = net_aliases.get(net_name, net_name)
                id_end = 26 + offset
                component = padded[20:id_end].strip() or None
                pin = padded[27 + offset:31 + offset].strip() or None
                location = "middle" if padded[31 + offset:32 + offset] == "M" else "end"
                hole_diameter = None
                plated = None
                if padded[32 + offset:33 + offset] == "D":
                    raw_dia = _ipc356_slice_int(padded, 33 + offset, 37 + offset)
                    if raw_dia is not None:
                        hole_diameter = raw_dia * unit_scale
                    plated = padded[37 + offset:38 + offset] == "P"
                access_idx = _ipc356_slice_int(padded, 39 + offset, 41 + offset)
                access = access_names[access_idx] if access_idx is not None and 0 <= access_idx < len(access_names) else "unknown"
                x_raw = _ipc356_slice_int(padded, 42 + offset, 49 + offset)
                y_raw = _ipc356_slice_int(padded, 50 + offset, 57 + offset)
                if x_raw is None or y_raw is None:
                    malformed += 1
                    continue
                rect_x_raw = _ipc356_slice_int(padded, 58 + offset, 62 + offset)
                rect_y_raw = _ipc356_slice_int(padded, 63 + offset, 67 + offset)
                rot_raw = _ipc356_slice_int(padded, 68 + offset, 71 + offset)
                feature_code = padded[1:2]
                records.append({
                    "recordType": code,
                    "featureType": feature_types.get(feature_code, f"feature-{feature_code or 'unknown'}"),
                    "net": net_name,
                    "component": component,
                    "pin": pin,
                    "location": location,
                    "holeDiameterMm": hole_diameter,
                    "plated": plated,
                    "access": access,
                    "x": x_raw * unit_scale,
                    "y": y_raw * unit_scale,
                    "widthMm": rect_x_raw * unit_scale if rect_x_raw is not None else None,
                    "heightMm": rect_y_raw * unit_scale if rect_y_raw is not None else None,
                    "rotationDeg": rot_raw,
                    "soldermask": padded[73 + offset:74 + offset].strip() or None,
                })
            except Exception:
                malformed += 1
            continue
        if code == "378":
            conductor_count += 1
            continue
        if code == "379":
            parts = line[3:].strip().split()
            if parts:
                adjacency[net_aliases.get(parts[0], parts[0])] = [net_aliases.get(v, v) for v in parts[1:]]
            continue
        if code == "389":
            outline_count += 1
            continue

    if not records:
        raise ValueError("IPC-D-356 test record bulunamadı. 317/327/367 kayıtları içeren aynı PCB revizyonuna ait netlist seç.")

    net_map: dict[str, list[dict]] = {}
    components: set[str] = set()
    via_count = 0
    for rec in records:
        net_map.setdefault(rec["net"], []).append(rec)
        comp = rec.get("component")
        if comp:
            if comp.upper() == "VIA":
                via_count += 1
            else:
                components.add(comp)
    nets = []
    for name, points in net_map.items():
        points.sort(key=lambda p: (p.get("component") or "", p.get("pin") or "", p["x"], p["y"]))
        nets.append({"name": name, "points": points, "adjacentNets": adjacency.get(name, [])})
    nets.sort(key=lambda n: (-len(n["points"]), n["name"].lower()))
    xs = [r["x"] for r in records]
    ys = [r["y"] for r in records]
    bounds = {"minX": min(xs), "minY": min(ys), "maxX": max(xs), "maxY": max(ys)}
    return {
        "ok": True,
        "format": "IPC-D-356 / IPC-D-356A",
        "fileName": Path(filename or "netlist.ipc").name,
        "units": units,
        "summary": {
            "netCount": len(nets),
            "testPointCount": len(records),
            "componentCount": len(components),
            "viaCount": via_count,
            "conductorRecordCount": conductor_count,
            "outlineRecordCount": outline_count,
            "malformedRecordCount": malformed,
            "boundsMm": bounds,
            "widthMm": bounds["maxX"] - bounds["minX"],
            "heightMm": bounds["maxY"] - bounds["minY"],
        },
        "nets": nets,
        "comments": comments,
    }

class Handler(BaseHTTPRequestHandler):
    def _resolve_cors_origin(self) -> str | None:
        origin = (self.headers.get("Origin") or "").strip().rstrip("/")
        if not origin:
            return None
        if origin in ALLOWED_ORIGINS:
            return origin
        if not CLOUD_MODE:
            parsed_origin = urlparse(origin)
            host_hdr = (self.headers.get("Host") or "").strip().lower()
            origin_netloc = (parsed_origin.netloc or "").lower()
            if parsed_origin.scheme in {"http", "https"} and (
                origin_netloc == host_hdr
                or parsed_origin.hostname in {"127.0.0.1", "localhost", "::1"}
            ):
                return origin
        return None

    def end_headers(self):
        allowed_origin = self._resolve_cors_origin()
        if allowed_origin:
            self.send_header("Access-Control-Allow-Origin", allowed_origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Vary", "Origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        if FRAME_ANCESTORS:
            ancestors = " ".join(("'self'", *(a for a in FRAME_ANCESTORS if a != "'self'")))
            self.send_header("Content-Security-Policy", f"frame-ancestors {ancestors}")
        else:
            self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Referrer-Policy", "no-referrer")
        # V10.4 local multi-core render pool: cross-origin isolation enables
        # SharedArrayBuffer so several local workers can read one geometry store
        # without duplicating the 10-50+ MB render payload per worker.
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "credentialless")
        self.send_header("Cross-Origin-Resource-Policy", "cross-origin" if FRAME_ANCESTORS else "same-origin")
        super().end_headers()

    def _strip_base_path(self, raw_path: str) -> str:
        if BASE_PATH and (raw_path == BASE_PATH or raw_path.startswith(BASE_PATH + "/")):
            stripped = raw_path[len(BASE_PATH):]
            return stripped or "/"
        return raw_path

    def _serve_html_with_base(self, path: Path):
        if not BASE_PATH:
            return self.serve_file(path, "text/html; charset=utf-8")
        try:
            html = path.read_text(encoding="utf-8")
        except OSError:
            self.send_error(404)
            return
        inject = f"<script>window.__ARDENIX_BASE_PATH__={json.dumps(BASE_PATH)};</script>"
        if "<head>" in html:
            html = html.replace("<head>", "<head>\n  " + inject, 1)
        else:
            html = inject + html
        html = html.replace('"/static/', f'"{BASE_PATH}/static/').replace("'/static/", f"'{BASE_PATH}/static/")
        data = html.encode("utf-8")
        payload, compressed = self._compress_if_beneficial(data, "text/html; charset=utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        if compressed:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_OPTIONS(self):
        origin = (self.headers.get("Origin") or "").strip()
        if origin and not self._resolve_cors_origin():
            self.send_response(403)
            self.end_headers()
            return
        self.send_response(204)
        self.end_headers()

    def do_GET(self):
        parsed = urlparse(self.path)
        path = self._strip_base_path(parsed.path)
        if path == "/" or path == "/index.html":
            return self._serve_html_with_base(STATIC / "index.html")
        if path == "/test-setup" or path == "/test-setup.html":
            if not ENABLE_SYSTEM_TEST:
                self.send_error(404)
                return
            return self._serve_html_with_base(STATIC / "test_setup.html")
        if path == "/mobile" or path == "/mobile.html":
            return self._serve_html_with_base(STATIC / "mobile.html")
        if re.fullmatch(r"/m/[0-9a-fA-F]{12}", path or ""):
            return self._serve_html_with_base(STATIC / "mobile.html")
        if path.startswith("/static/"):
            try:
                target = safe_path(STATIC, path.removeprefix("/static/"))
            except ValueError:
                self.send_error(404)
                return
            return self.serve_file(target, guess_type(path), allowed_root=STATIC)
        if path.startswith("/css/") or path.startswith("/js/"):
            try:
                target = safe_path(STATIC, path.lstrip("/"))
            except ValueError:
                self.send_error(404)
                return
            return self.serve_file(target, guess_type(path), allowed_root=STATIC)
        if path.startswith("/ar/"):
            return self.serve_ar_asset(path.removeprefix("/ar/"))
        if path.startswith("/model/"):
            return self.serve_model_asset(path.removeprefix("/model/"))
        if path.startswith("/test-runs/"):
            if not ENABLE_SYSTEM_TEST:
                self.send_error(404)
                return
            return self.serve_system_test_asset(path.removeprefix("/test-runs/"))
        if path == "/api/health":
            return self.json({
                "ok": True,
                "version": APP_VERSION,
                "service": "Deka Gerber Viewer",
                "cloudMode": CLOUD_MODE,
                "basePath": BASE_PATH,
                "frameAncestorsEnabled": bool(FRAME_ANCESTORS),
                "maxUploadMb": MAX_UPLOAD_BYTES // (1024 * 1024),
                "maxObjectsPerLayer": MAX_OBJECTS_PER_LAYER,
            })
        if path == "/api/system-test/status":
            if not ENABLE_SYSTEM_TEST:
                return self.error_json("Sistem testi bu ortamda devre dışı.", status=404)
            run_id = parse_qs(parsed.query).get("run", [""])[0]
            snapshot = system_test_snapshot(run_id)
            if not snapshot:
                return self.json({"error": "Tam sistem test işi bulunamadı."}, status=404)
            return self.json(snapshot)
        if path == "/api/system-test/report":
            if not ENABLE_SYSTEM_TEST:
                return self.error_json("Sistem testi bu ortamda devre dışı.", status=404)
            return self.serve_system_test_file(parse_qs(parsed.query).get("run", [""])[0], "report.html", "text/html; charset=utf-8", inline=True)
        if path == "/api/system-test/artifact":
            if not ENABLE_SYSTEM_TEST:
                return self.error_json("Sistem testi bu ortamda devre dışı.", status=404)
            return self.serve_system_test_file(parse_qs(parsed.query).get("run", [""])[0], "Ardenix_Module_Test_Evidence.zip", "application/zip", inline=False)
        if path == "/api/open-progress":
            job_id = parse_qs(parsed.query).get("job", [""])[0]
            snapshot = open_job_snapshot(job_id)
            if not snapshot:
                return self.json({"error": "Yükleme işi bulunamadı."}, status=404)
            # The parsed project can contain 100k+ Python dictionaries.  Keep it
            # only until the first ready poll; the durable copy already lives in
            # jobs/<id>/cam_view.json.  This prevents successive panel imports
            # from accumulating entire projects in OPEN_JOBS RAM.
            if snapshot.get("status") == "ready" and snapshot.get("result") is not None:
                with OPEN_JOBS_LOCK:
                    live = OPEN_JOBS.get(job_id)
                    if live and live.get("status") == "ready":
                        live["result"] = None
                        live["resultDelivered"] = True
                        live["updatedAt"] = time.time()
            return self.json(snapshot)
        if path == "/api/job-render-manifest":
            job = parse_qs(parsed.query).get("job", [""])[0]
            return self.load_render_manifest(job)
        if path == "/api/job-render-binary":
            job = parse_qs(parsed.query).get("job", [""])[0]
            return self.load_render_binary(job)
        if path == "/api/job":
            job = parse_qs(parsed.query).get("job", [""])[0]
            return self.load_job(job)
        if path == "/api/share":
            job = parse_qs(parsed.query).get("job", [""])[0]
            return self.share_job(job)
        if path == "/api/qr":
            text = parse_qs(parsed.query).get("text", [""])[0]
            return self.serve_qr(text)
        if path == "/api/sample":
            name = parse_qs(parsed.query).get("name", [""])[0]
            return self.load_sample(name)
        self.send_error(404)

    def do_POST(self):
        parsed = urlparse(self.path)
        path = self._strip_base_path(parsed.path)
        if path == "/api/system-test/start":
            if not ENABLE_SYSTEM_TEST:
                return self.error_json("Sistem testi bu ortamda devre dışı.", status=404)
            return self.start_system_test()
        if path == "/api/ar-glb":
            job = parse_qs(parsed.query).get("job", [""])[0]
            return self.save_ar_glb(job)
        if path == "/api/model-asset":
            job = parse_qs(parsed.query).get("job", [""])[0]
            return self.save_model_asset(job)
        if path == "/api/netlist-parse":
            try:
                uploads = parse_uploads(self.headers, self.rfile)
                if len(uploads) != 1:
                    raise HttpInputError("Tek bir IPC-D-356 netlist dosyası seç.", status=400)
                filename, payload = uploads[0]
                return self.json(parse_ipc356_bytes(filename, payload))
            except HttpInputError as exc:
                return self.error_json(str(exc), status=exc.status)
            except ValueError as exc:
                return self.error_json(str(exc), status=400)
            except Exception as exc:
                log(f"POST /api/netlist-parse failed: {exc}")
                return self.error_json("Netlist dosyası ayrıştırılamadı.", status=500)
        if path == "/api/assembly-bom-xlsx":
            try:
                uploads = parse_uploads(self.headers, self.rfile)
                if len(uploads) != 1:
                    raise HttpInputError("Tek bir XLSX BOM dosyası seç.", status=400)
                filename, payload = uploads[0]
                return self.json(xlsx_to_tsv(filename, payload))
            except HttpInputError as exc:
                return self.error_json(str(exc), status=exc.status)
            except ValueError as exc:
                return self.error_json(str(exc), status=400)
            except Exception as exc:
                log(f"POST /api/assembly-bom-xlsx failed: {exc}")
                return self.error_json("BOM dosyası ayrıştırılamadı.", status=500)
        if path == "/api/compare-report":
            return self.create_compare_report()
        if path == "/api/open-start":
            try:
                uploads = parse_uploads(self.headers, self.rfile)
                job_id = uuid.uuid4().hex[:12]
                trim_open_jobs()
                cleanup_expired_jobs(exclude_job_id=job_id)
                open_job_update(job_id, status="processing", stage="prepare", percent=24, message=f"{len(uploads)} dosya sunucuya ulaştı.", fileIndex=0, totalFiles=len(uploads), layerCount=0, objectCount=0, elapsed=0)
                thread = threading.Thread(target=process_open_job, args=(job_id, uploads), daemon=True, name=f"open-{job_id}")
                thread.start()
                return self.json({"ok": True, "jobId": job_id})
            except HttpInputError as exc:
                return self.error_json(str(exc), status=exc.status)
            except ValueError as exc:
                return self.error_json(str(exc), status=400)
            except Exception as exc:
                log(f"POST /api/open-start failed: {exc}")
                return self.error_json("Yükleme başlatılamadı.", status=500)
        if path == "/api/open-cancel":
            job_id = parse_qs(parsed.query).get("job", [""])[0]
            if not re.fullmatch(r"[0-9a-fA-F]{12}", job_id or ""):
                return self.error_json("Geçersiz job id.", status=400)
            with OPEN_JOBS_LOCK:
                if job_id in OPEN_JOBS:
                    OPEN_JOBS[job_id]["cancelRequested"] = True
                    OPEN_JOBS[job_id]["updatedAt"] = time.time()
            return self.json({"ok": True, "jobId": job_id})
        if path != "/api/open":
            self.send_error(404)
            return
        try:
            log("POST /api/open started")
            uploads = parse_uploads(self.headers, self.rfile)
            cleanup_expired_jobs()
            with OPEN_JOB_SEMAPHORE:
                report = build_job_from_uploads(uploads)
            log(f"POST /api/open complete: layers={report['summary']['layerCount']}, objects={report['summary']['objectCount']}")
            self.json(report)
        except HttpInputError as exc:
            self.error_json(str(exc), status=exc.status)
        except ValueError as exc:
            self.error_json(str(exc), status=400)
        except Exception as exc:
            log(f"POST /api/open failed: {exc}")
            self.error_json("Proje açılamadı.", status=500)

    def start_system_test(self):
        try:
            uploads, fields = parse_system_test_form(self.headers, self.rfile)
            run_id = datetime.now().strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
            trim_system_test_runs()
            run_dir = SYSTEM_TEST_ROOT / run_id
            input_dir = run_dir / "inputs"
            input_dir.mkdir(parents=True, exist_ok=False)
            allowed_roles = {
                "viewer_board", "compare_reference", "compare_target", "stencil_viewer",
                "stencil_paste", "stencil_target", "three_d_board", "three_d_model",
                "repair_board", "repair_netlist", "baseline",
                # V9.6.79 clients remain accepted; the runner normalizes these roles.
                "primary", "paste", "stencil", "compare", "netlist", "model",
            }
            input_map: dict[str, str] = {}
            for filename, payload in uploads:
                role, separator, original = filename.partition("__")
                if not separator or role not in allowed_roles:
                    raise ValueError(f"Bilinmeyen test dosyası rolü: {filename}")
                clean_name = re.sub(r"[^A-Za-z0-9._()\[\]-]+", "_", Path(original).name)[:180] or f"{role}.bin"
                target = safe_path(input_dir, f"{role}__{clean_name}")
                target.write_bytes(payload)
                input_map[role] = target.relative_to(run_dir).as_posix()
            module_requirements = {
                "viewer": {"viewer_board"},
                "gerber_compare": {"compare_reference", "compare_target"},
                "stencil_viewer": {"stencil_viewer"},
                "stencil_compare": {"stencil_paste", "stencil_target"},
                "three_d": {"three_d_board"},
                "repair": {"repair_board", "repair_netlist"},
            }
            try:
                modules = json.loads(fields.get("modules", "[]"))
            except json.JSONDecodeError as exc:
                raise ValueError("Seçili modül listesi okunamadı.") from exc
            if not isinstance(modules, list):
                raise ValueError("Seçili modül listesi geçersiz.")
            modules = list(dict.fromkeys(str(module) for module in modules if module in module_requirements))
            if not modules and "primary" in input_map:
                modules = ["viewer"]
                input_map.setdefault("viewer_board", input_map["primary"])
            if not modules:
                raise ValueError("Test etmek için en az bir modül seçin.")
            for module in modules:
                missing = sorted(module_requirements[module] - input_map.keys())
                if missing:
                    raise ValueError(f"{module} modülü için zorunlu test dosyaları eksik: {', '.join(missing)}")
            mode = fields.get("mode", "full")
            if mode not in {"quick", "full", "heavy"}:
                mode = "full"
            config = {"mode": mode, "modules": modules, "visibleBrowser": fields.get("visibleBrowser", "1") == "1", "allScreens": fields.get("allScreens", "1") == "1"}
            system_test_update(run_id, status="processing", stage="queued", stageLabel="Modül testleri kuyruğa alındı", percent=2, message=f"{len(modules)} modül için {len(input_map) - ('baseline' in input_map)} test dosyası hazır.", config=config)
            thread = threading.Thread(target=process_system_test, args=(run_id, input_map, config), daemon=True, name=f"system-test-{run_id}")
            thread.start()
            return self.json({"ok": True, "runId": run_id})
        except Exception as exc:
            log(f"POST /api/system-test/start failed: {exc}")
            return self.error_json(str(exc))

    def serve_system_test_file(self, run_id: str, filename: str, content_type: str, inline: bool = False):
        if not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", run_id or ""):
            return self.json({"error": "Geçersiz tam sistem test kimliği."}, status=400)
        path = SYSTEM_TEST_ROOT / run_id / filename
        if not path.is_file():
            return self.json({"error": "Test çıktısı henüz hazır değil."}, status=404)
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Disposition", ("inline" if inline else "attachment") + f'; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def serve_system_test_asset(self, route: str):
        run_id, separator, relative = route.partition("/")
        if not separator or not re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", run_id or ""):
            self.send_error(404)
            return
        relative = relative.replace("\\", "/").lstrip("/")
        if not relative or relative.startswith("inputs/") or relative.startswith("browser-profile/"):
            self.send_error(404)
            return
        root = SYSTEM_TEST_ROOT / run_id
        try:
            path = safe_path(root, relative)
        except ValueError:
            self.send_error(404)
            return
        return self.serve_file(path, guess_type(path.name), allowed_root=root)

    def create_compare_report(self):
        try:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError as exc:
                raise HttpInputError("Geçersiz Content-Length başlığı.", status=400) from exc
            if length <= 0:
                raise HttpInputError("Rapor verisi boş.", status=400)
            if length > 96 * 1024 * 1024:
                raise HttpInputError("Rapor verisi çok büyük.", status=413)
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise HttpInputError("Geçersiz JSON rapor verisi.", status=400) from exc
            if not isinstance(payload, dict):
                raise HttpInputError("Rapor verisi JSON nesnesi olmalıdır.", status=400)
            filename = sanitize_report_filename(payload.get("filename") or "ProjectCam_raporu.pdf")
            pdf_data = build_compare_report_pdf(payload)
            desktop_saved = False
            desktop_path = ""
            if ALLOW_DESKTOP_SAVE and payload.get("saveToDesktop", True):
                desktop = find_desktop_dir()
                if desktop:
                    target = desktop / filename
                    try:
                        target.write_bytes(pdf_data)
                        desktop_saved = True
                        desktop_path = str(target)
                    except Exception as desktop_exc:
                        log(f"Desktop PDF save skipped: {desktop_exc}")
            self.send_response(200)
            self.send_header("Content-Type", "application/pdf")
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("X-Ardenix-Filename", filename)
            self.send_header("X-Ardenix-Desktop-Saved", "1" if desktop_saved else "0")
            if desktop_path and ALLOW_DESKTOP_SAVE:
                self.send_header("X-Ardenix-Desktop-Path", base64.b64encode(desktop_path.encode("utf-8")).decode("ascii"))
            self.send_header("Content-Length", str(len(pdf_data)))
            self.end_headers()
            self.wfile.write(pdf_data)
            log(f"Compare PDF created: {filename}, bytes={len(pdf_data)}, desktop={desktop_saved}")
        except HttpInputError as exc:
            self.error_json(str(exc), status=exc.status)
        except ValueError as exc:
            self.error_json(str(exc), status=400)
        except Exception as exc:
            log(f"POST /api/compare-report failed: {exc}")
            self.error_json("PDF raporu oluşturulamadı.", status=500)

    def save_ar_glb(self, job: str = ""):
        try:
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError as exc:
                raise HttpInputError("Geçersiz Content-Length başlığı.", status=400) from exc
            if length <= 0:
                raise HttpInputError("Boş GLB upload.", status=400)
            if length > 60 * 1024 * 1024:
                raise HttpInputError("GLB çok büyük.", status=413)
            data = self.rfile.read(length)
            if data[:4] != b"glTF":
                raise HttpInputError("Geçersiz GLB dosyası.", status=400)
            AR_ASSETS.mkdir(parents=True, exist_ok=True)
            cached = bool(re.fullmatch(r"[0-9a-fA-F]{12}", job or ""))
            if cached and not (JOBS / job / "cam_view.json").exists():
                raise HttpInputError("GLB cache için geçerli job bulunamadı.", status=404)
            name = f"ardenix-pcb-{job.lower()}.glb" if cached else f"ardenix-pcb-{uuid.uuid4().hex[:12]}.glb"
            path = AR_ASSETS / name
            path.write_bytes(data)
            local_url = f"/ar/{name}"
            self.json({"ok": True, "url": public_url(local_url), "localUrl": local_url, "size": len(data), "jobCached": cached})
        except HttpInputError as exc:
            self.error_json(str(exc), status=exc.status)
        except Exception as exc:
            log(f"POST /api/ar-glb failed: {exc}")
            self.error_json("GLB kaydedilemedi.", status=500)

    def save_model_asset(self, job: str = ""):
        try:
            if not re.fullmatch(r"[0-9a-fA-F]{12}", job or ""):
                raise HttpInputError("Model import için önce geçerli bir Gerber job aç.", status=400)
            job_json = JOBS / job / "cam_view.json"
            if not job_json.exists():
                raise HttpInputError("Model import için proje session bulunamadı.", status=404)
            uploads = parse_uploads(self.headers, self.rfile)
            filename, data = uploads[0]
            if not data:
                raise HttpInputError("Boş model dosyası.", status=400)
            if len(data) > 90 * 1024 * 1024:
                raise HttpInputError("Model dosyası çok büyük. Limit 90 MB.", status=413)
            original = Path(filename.replace("\\", "/")).name
            ext = Path(original).suffix.lower()
            if ext not in {".step", ".stp", ".glb", ".gltf"}:
                raise HttpInputError("Desteklenen model formatları: STEP, STP, GLB, GLTF.", status=415)
            if ext == ".glb" and data[:4] != b"glTF":
                raise HttpInputError("Geçersiz GLB imzası.", status=400)
            if ext == ".gltf" and not data.lstrip().startswith(b"{"):
                raise HttpInputError("Geçersiz GLTF dosyası.", status=400)

            model_dir = MODEL_ASSETS / job.lower()
            model_dir.mkdir(parents=True, exist_ok=True)
            model_id = uuid.uuid4().hex[:12]
            stored_name = safe_model_filename(f"{model_id}_{original}")
            target = model_dir / stored_name
            target.write_bytes(data)
            local_url = f"/model/{job.lower()}/{stored_name}"
            ready = ext in {".glb", ".gltf"}
            asset = {
                "id": model_id,
                "name": original,
                "storedName": stored_name,
                "ext": ext.removeprefix("."),
                "type": "mesh" if ready else "step",
                "size": len(data),
                "status": "ready" if ready else "step_stored",
                "converted": ready,
                "localUrl": local_url,
                "url": public_url(local_url),
                "note": "GLB/GLTF hazır." if ready else "STEP kaydedildi; mesh dönüşümü için FreeCAD/OCC converter gerekir.",
            }
            report = json.loads(job_json.read_text(encoding="utf-8"))
            assets = [a for a in report.get("modelAssets", []) if a.get("id") != model_id]
            assets.append(asset)
            report["modelAssets"] = assets[-50:]
            job_json.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
            self.json({"ok": True, "asset": asset})
        except HttpInputError as exc:
            self.error_json(str(exc), status=exc.status)
        except Exception as exc:
            log(f"POST /api/model-asset failed: {exc}")
            self.error_json("Model kaydedilemedi.", status=500)

    def load_sample(self, name: str):
        try:
            sample = SAMPLES.get(name)
            if not sample or not sample.exists():
                raise ValueError(f"Sample bulunamadı: {name}")
            log(f"GET /api/sample name={name}")
            report = build_job_from_uploads([(sample.name, sample.read_bytes())])
            self.json(report)
        except Exception as exc:
            log(f"GET /api/sample failed: {exc}")
            self.error_json(str(exc))

    def _ensure_gzip_cache(self, path: Path) -> Path | None:
        gz_path = path.with_name(path.name + ".gz")
        try:
            src_stat = path.stat()
            if gz_path.exists() and gz_path.stat().st_mtime >= src_stat.st_mtime and gz_path.stat().st_size > 0:
                return gz_path
            tmp_path = path.with_name(f"{path.name}.{uuid.uuid4().hex[:8]}.gz.tmp")
            try:
                with path.open("rb") as src, gzip.open(tmp_path, "wb", compresslevel=1) as dst:
                    shutil.copyfileobj(src, dst, length=1024 * 1024)
                os.replace(tmp_path, gz_path)
                return gz_path
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
        except OSError as exc:
            log(f"gzip cache skipped for {path.name}: {exc}")
            return None

    def _send_stream_or_gzip_file(self, path: Path, content_type: str, extra_headers: dict[str, str] | None = None, allow_gzip: bool = True, max_gzip_bytes: int = 512 * 1024 * 1024):
        raw_size = path.stat().st_size
        if allow_gzip and self._accepts_gzip() and 1024 <= raw_size <= max_gzip_bytes:
            # Small files compress quickly in memory; large Gerber JSON/binary payloads (>2 MB)
            # stream-compress in 1 MB chunks to a sibling .gz cache so RAM stays flat (~2 MB)
            # and corporate network transfers shrink 4-10x even for 100+ MB projects.
            if raw_size <= 2 * 1024 * 1024:
                data = gzip.compress(path.read_bytes(), compresslevel=1)
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Encoding", "gzip")
                self.send_header("Vary", "Accept-Encoding")
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Ardenix-Version", APP_VERSION)
                for k, v in (extra_headers or {}).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            gz_path = self._ensure_gzip_cache(path)
            if gz_path is not None and gz_path.exists():
                gz_size = gz_path.stat().st_size
                if gz_size < raw_size:
                    self.send_response(200)
                    self.send_header("Content-Type", content_type)
                    self.send_header("Content-Encoding", "gzip")
                    self.send_header("Vary", "Accept-Encoding")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Ardenix-Version", APP_VERSION)
                    for k, v in (extra_headers or {}).items():
                        self.send_header(k, v)
                    self.send_header("Content-Length", str(gz_size))
                    self.end_headers()
                    with gz_path.open("rb") as fh:
                        shutil.copyfileobj(fh, self.wfile, length=1024 * 1024)
                    return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Ardenix-Version", APP_VERSION)
        for k, v in (extra_headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(raw_size))
        self.end_headers()
        with path.open("rb") as fh:
            shutil.copyfileobj(fh, self.wfile, length=1024 * 1024)

    def load_render_manifest(self, job: str):
        try:
            if not re.fullmatch(r"[0-9a-fA-F]{12}", job or ""):
                raise HttpInputError("Geçersiz job id.", status=400)
            path = JOBS / job / "render_geometry_manifest.json"
            if not path.exists():
                raise HttpInputError("Direct binary render manifest bulunamadı.", status=404)
            self._send_stream_or_gzip_file(path, "application/json; charset=utf-8", allow_gzip=True)
        except HttpInputError as exc:
            self.error_json(str(exc), status=exc.status)
        except Exception as exc:
            log(f"GET /api/job-render-manifest failed: {exc}")
            self.error_json("Render manifest okunamadı.", status=500)

    def load_render_binary(self, job: str):
        try:
            if not re.fullmatch(r"[0-9a-fA-F]{12}", job or ""):
                raise HttpInputError("Geçersiz job id.", status=400)
            path = JOBS / job / "render_geometry.bin"
            if not path.exists():
                raise HttpInputError("Direct binary render payload bulunamadı.", status=404)
            self._send_stream_or_gzip_file(
                path,
                "application/octet-stream",
                extra_headers={"X-Ardenix-Geometry-Format": "ARXGEO3-CONTAINER"},
                allow_gzip=True,
            )
        except HttpInputError as exc:
            self.error_json(str(exc), status=exc.status)
        except Exception as exc:
            log(f"GET /api/job-render-binary failed: {exc}")
            self.error_json("Render binary okunamadı.", status=500)

    def load_job(self, job: str):
        try:
            if not re.fullmatch(r"[0-9a-fA-F]{12}", job or ""):
                raise HttpInputError("Geçersiz job id.", status=400)
            path = JOBS / job / "cam_view.json"
            if not path.exists():
                raise HttpInputError("Paylaşılacak proje bulunamadı. PC'de Gerber'i yeniden aç.", status=404)
            # Normal Viewer import path: stream the already serialized project
            # directly from disk.  Parsing the 100k+ object JSON back into a
            # Python dict and serializing it again doubled peak RAM and made
            # successive manufacturer panels grow the server working set.
            ar_name = f"ardenix-pcb-{job.lower()}.glb"
            if not (AR_ASSETS / ar_name).exists():
                self._send_stream_or_gzip_file(path, "application/json; charset=utf-8", allow_gzip=True)
                return
            report = json.loads(path.read_text(encoding="utf-8"))
            self.attach_ar_cache(report, job)
            self.json(report)
        except HttpInputError as exc:
            self.error_json(str(exc), status=exc.status)
        except Exception as exc:
            log(f"GET /api/job failed: {exc}")
            self.error_json("Proje yüklenemedi.", status=500)

    def share_job(self, job: str):
        try:
            if not re.fullmatch(r"[0-9a-fA-F]{12}", job or ""):
                raise HttpInputError("Önce Gerber/ZIP proje aç.", status=400)
            path = JOBS / job / "cam_view.json"
            if not path.exists():
                raise HttpInputError("Proje session bulunamadı.", status=404)
            host_ip = local_ip()
            url = public_url(f"/m/{job}")
            payload = {"ok": True, "job": job, "url": url, "lanIp": host_ip, "port": SERVER_PORT, "httpsRequiredForCamera": True}
            self.attach_ar_cache(payload, job)
            self.json(payload)
        except HttpInputError as exc:
            self.error_json(str(exc), status=exc.status)
        except Exception as exc:
            log(f"GET /api/share failed: {exc}")
            self.error_json("Paylaşım bilgisi oluşturulamadı.", status=500)

    def attach_ar_cache(self, obj: dict, job: str):
        name = f"ardenix-pcb-{job.lower()}.glb"
        path = AR_ASSETS / name
        if not path.exists():
            obj["arGlbReady"] = False
            return
        obj["arGlbReady"] = True
        obj["arGlbUrl"] = public_url(f"/ar/{name}")
        obj["arGlbLocalUrl"] = f"/ar/{name}"
        obj["arGlbSize"] = path.stat().st_size

    def serve_qr(self, text: str):
        try:
            if not text:
                raise HttpInputError("QR text boş.", status=400)
            svg = qr_svg(text)
            data = svg.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        except HttpInputError as exc:
            self.error_json(str(exc), status=exc.status)
        except ValueError as exc:
            self.error_json(str(exc), status=400)
        except Exception as exc:
            log(f"GET /api/qr failed: {exc}")
            self.error_json("QR oluşturulamadı.", status=500)

    def _send_ranged_file(self, path: Path, content_type: str):
        size = path.stat().st_size
        range_header = self.headers.get("Range", "")
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip()) if range_header else None
        if m:
            start_s, end_s = m.groups()
            if size == 0 or (not start_s and not end_s):
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            if not start_s:
                suffix = int(end_s)
                if suffix <= 0:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                start = max(0, size - suffix)
                end = size - 1
            else:
                start = int(start_s)
                end = int(end_s) if end_s else size - 1
                if start >= size or end < start:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
                end = min(end, size - 1)
            length = end - start + 1
            self.send_response(206)
            self.send_header("Content-Type", content_type)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(length))
            self.end_headers()
            with path.open("rb") as fh:
                fh.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = fh.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            return
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(size))
        self.end_headers()
        with path.open("rb") as fh:
            shutil.copyfileobj(fh, self.wfile, length=1024 * 1024)

    def serve_ar_asset(self, name: str):
        if not re.fullmatch(r"ardenix-pcb-[0-9a-f]{12}\.glb", name or ""):
            self.send_error(404)
            return
        path = AR_ASSETS / name
        if not path.exists() or not path.is_file():
            self.send_error(404)
            return
        self._send_ranged_file(path, "model/gltf-binary")

    def serve_model_asset(self, route: str):
        m = re.fullmatch(r"([0-9a-f]{12})/([0-9a-f]{12}_[A-Za-z0-9._-]+)", route or "")
        if not m:
            self.send_error(404)
            return
        job, name = m.groups()
        path = MODEL_ASSETS / job / name
        if not path.exists() or not path.is_file():
            self.send_error(404)
            return
        self._send_ranged_file(path, guess_type(path.name))

    def _accepts_gzip(self) -> bool:
        return "gzip" in (self.headers.get("Accept-Encoding") or "").lower()

    def _compress_if_beneficial(self, data: bytes, content_type: str) -> tuple[bytes, bool]:
        ctype = (content_type or "").lower()
        compressible = (
            ctype.startswith(("text/", "application/json", "application/javascript", "image/svg+xml"))
            or ctype == "application/octet-stream"
        )
        if compressible and len(data) >= 1024 and self._accepts_gzip():
            compressed = gzip.compress(data, compresslevel=1)
            if len(compressed) < len(data):
                return compressed, True
        return data, False

    def serve_file(self, path: Path, content_type: str, allowed_root: Path | None = None):
        try:
            resolved = path.resolve()
            if allowed_root is not None and not resolved.is_relative_to(allowed_root.resolve()):
                self.send_error(404)
                return
        except OSError:
            self.send_error(404)
            return
        if not resolved.exists() or not resolved.is_file():
            self.send_error(404)
            return
        data, is_gz = self._compress_if_beneficial(resolved.read_bytes(), content_type)
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        if is_gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        suffix = resolved.suffix.lower()
        if suffix in {".html", ".js", ".css"}:
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
        else:
            self.send_header("Cache-Control", "public, max-age=31536000, immutable")
        self.send_header("X-Ardenix-Version", APP_VERSION)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def json(self, obj: dict, status: int = 200):
        raw = json_bytes(obj, compact=True)
        data, is_gz = self._compress_if_beneficial(raw, "application/json; charset=utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        if is_gz:
            self.send_header("Content-Encoding", "gzip")
            self.send_header("Vary", "Accept-Encoding")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def read_json_body(self, max_bytes: int = 32768) -> dict:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("Geçersiz Content-Length.") from exc
        if length <= 0 or length > max_bytes:
            raise ValueError("JSON gövdesi boş veya izin verilen sınırı aşıyor.")
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("JSON nesnesi bekleniyor.")
        return payload

    def error_json(self, message: str, status: int = 500):
        data = json_bytes({"error": message}, compact=True)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        if status in {413, 415, 400}:
            self.send_header("Connection", "close")
            self.close_connection = True
        self.end_headers()
        self.wfile.write(data)
        self.wfile.flush()
        if status == 413:
            # Half-close write side and briefly drain a bounded unread window so
            # synchronous HTTP/1.1 clients (browsers, urllib, curl on Windows)
            # finish writing and read the 413 JSON cleanly instead of hitting TCP RST.
            try:
                self.connection.shutdown(socket.SHUT_WR)
                self.connection.settimeout(0.35)
                drained = 0
                while drained < 4 * 1024 * 1024:
                    chunk = self.connection.recv(65536)
                    if not chunk:
                        break
                    drained += len(chunk)
            except OSError:
                pass


def build_job_from_uploads(uploads: list[tuple[str, bytes]], progress=None, job_id: str | None = None, memory_efficient: bool = False) -> dict:
    job = job_id or uuid.uuid4().hex[:12]
    job_dir = JOBS / job
    upload_dir = job_dir / "upload"
    project_dir = job_dir / "project"
    upload_dir.mkdir(parents=True, exist_ok=True)
    project_dir.mkdir(parents=True, exist_ok=True)
    log(f"Uploads received: {len(uploads)}")
    if progress:
        progress(stage="prepare", percent=25, message=f"{len(uploads)} dosya alındı; çalışma alanı hazırlanıyor.", totalFiles=len(uploads), fileIndex=0, layerCount=0, objectCount=0)
    for index, (filename, data) in enumerate(uploads, start=1):
        check_open_cancel(job_id)
        if progress:
            progress(stage="prepare", percent=25 + int(3 * index / max(1, len(uploads))), message="Dosya hazırlanıyor.", currentFile=filename, fileIndex=index, totalFiles=len(uploads))
        target = safe_path(upload_dir, filename)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if zipfile.is_zipfile(target):
            log(f"Extracting ZIP: {filename}")
            safe_extract_zip(target, project_dir, progress=progress, job_id=job_id)
        elif target.suffix.lower() == '.rar' or archive_looks_like_rar(target):
            log(f"Extracting RAR: {filename}")
            safe_extract_rar(target, project_dir, progress=progress, job_id=job_id)
        elif archive_looks_like_tar(target):
            log(f"Extracting TAR: {filename}")
            safe_extract_tar(target, project_dir, progress=progress, job_id=job_id)
        else:
            out = safe_path(project_dir, filename)
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, out)
    if progress:
        progress(stage="scan", percent=41, message="Gerber, Drill ve GBX katmanları taranıyor.")
    if memory_efficient:
        report = discover_project_to_json(project_dir, job_dir / "cam_view.json", job, progress=progress, job_id=job_id)
    else:
        report = discover_project(project_dir, progress=progress, job_id=job_id)
        report["jobId"] = job
        (job_dir / "cam_view.json").write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
    check_open_cancel(job_id)
    if progress:
        progress(stage="finalize", percent=92, message="Katman rolleri ve proje özeti hazırlanıyor.", layerCount=report.get("summary", {}).get("layerCount", 0), objectCount=report.get("summary", {}).get("objectCount", 0))
    if progress:
        progress(stage="ready", percent=100, message="Proje başarıyla hazırlandı.", layerCount=report.get("summary", {}).get("layerCount", 0), objectCount=report.get("summary", {}).get("objectCount", 0))
    return report

def process_open_job(job_id: str, uploads: list[tuple[str, bytes]]) -> None:
    started = time.time()
    def progress(**values):
        values.setdefault("elapsed", round(time.time() - started, 2))
        open_job_update(job_id, **values)
    acquired = False
    try:
        if not OPEN_JOB_SEMAPHORE.acquire(blocking=False):
            open_job_update(job_id, status="processing", stage="queued", percent=24, message="Diğer aktif iş tamamlanana kadar sıraya alındı.", elapsed=round(time.time() - started, 2))
            OPEN_JOB_SEMAPHORE.acquire()
        acquired = True
        check_open_cancel(job_id)
        result = build_job_from_uploads(uploads, progress=progress, job_id=job_id, memory_efficient=True)
        summary = result.get("summary", {}) if isinstance(result, dict) else {}
        layer_count = int(summary.get("layerCount", 0) or 0)
        object_count = int(summary.get("objectCount", 0) or 0)
        # cam_view.json is already durable.  Do not put the complete parsed
        # project back into OPEN_JOBS; the client retrieves it via /api/job.
        del result
        gc.collect()
        open_job_update(job_id, status="ready", stage="ready", percent=100, message="Proje başarıyla hazırlandı.", result=None, resultDelivered=True, layerCount=layer_count, objectCount=object_count, elapsed=round(time.time()-started, 2))
    except OpenJobCancelled as exc:
        shutil.rmtree(JOBS / job_id, ignore_errors=True)
        open_job_update(job_id, status="cancelled", stage="cancelled", message=str(exc), elapsed=round(time.time()-started, 2))
    except Exception as exc:
        shutil.rmtree(JOBS / job_id, ignore_errors=True)
        log(f"Open job {job_id} failed: {exc}")
        open_job_update(job_id, status="error", stage="error", error=str(exc), message="Dosya işlenemedi.", elapsed=round(time.time()-started, 2))
    finally:
        if acquired:
            OPEN_JOB_SEMAPHORE.release()


def safe_model_filename(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    if not cleaned:
        cleaned = f"model_{uuid.uuid4().hex[:8]}.bin"
    return cleaned[:160]


def guess_type(path: str) -> str:
    low = path.lower()
    if low.endswith(".html"):
        return "text/html; charset=utf-8"
    if low.endswith(".js"):
        return "application/javascript; charset=utf-8"
    if low.endswith(".css"):
        return "text/css; charset=utf-8"
    if low.endswith(".json"):
        return "application/json; charset=utf-8"
    if low.endswith(".svg"):
        return "image/svg+xml"
    if low.endswith(".ico"):
        return "image/x-icon"
    if low.endswith(".png"):
        return "image/png"
    if low.endswith(".jpg") or low.endswith(".jpeg"):
        return "image/jpeg"
    if low.endswith(".webp"):
        return "image/webp"
    if low.endswith(".wasm"):
        return "application/wasm"
    if low.endswith(".zip"):
        return "application/zip"
    if low.endswith(".glb"):
        return "model/gltf-binary"
    if low.endswith(".gltf"):
        return "model/gltf+json"
    if low.endswith(".step") or low.endswith(".stp"):
        return "application/step"
    return "application/octet-stream"


class ArdenixHTTPServer(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    JOBS.mkdir(exist_ok=True)
    if ENABLE_SYSTEM_TEST:
        SYSTEM_TEST_ROOT.mkdir(exist_ok=True)
    AR_ASSETS.mkdir(parents=True, exist_ok=True)
    MODEL_ASSETS.mkdir(parents=True, exist_ok=True)
    pruned = cleanup_expired_jobs()
    if pruned:
        log(f"Startup cleanup removed {pruned} expired job(s).")
    port = SERVER_PORT
    bind_host = BIND_HOST
    server = ArdenixHTTPServer((bind_host, port), Handler)
    log(f"Ardenix Gerber Viewer V{APP_VERSION} running at http://{bind_host}:{port} (cloudMode={CLOUD_MODE})")
    if LAN_MODE:
        log(f"LOCAL NETWORK ACCESS enabled: http://{local_ip()}:{port}")
    elif CLOUD_MODE:
        log("Cloud/Web hardened mode active (desktop save & system test disabled).")
    else:
        log("Viewer Alpha 4.0: local access only.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        log("Shutting down Ardenix Gerber Viewer...")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()

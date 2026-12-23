"""Persistent SQLite Component Library & Verified Memory Store for DEKA ERP.

Stores both human-verified 'Golden Records' and high-confidence analyzed component
specifications so that subsequent queries for the same Part Number (MPN) resolve
in <1ms without requiring a PDF datasheet upload or external API call.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
from threading import Lock
from typing import Any


_REPO_ROOT = Path(__file__).resolve().parents[2]
_DEFAULT_DB_FILE = _REPO_ROOT / "data" / "component_cache.db"
DEFAULT_DB_PATH = Path(os.environ.get("DEKA_COMPONENT_DB", str(_DEFAULT_DB_FILE)))


def _escape_like(value: str) -> str:
    """Escape SQLite LIKE wildcard characters so user input is matched literally."""
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def normalize_mpn(part_number: str | None) -> tuple[str, str]:
    """Return (normalized_pn, compact_pn) for consistent database indexing.

    - normalized_pn: Uppercase, whitespace-trimmed, unicode dashes normalized to '-'
    - compact_pn: Only alphanumeric characters [A-Z0-9]
    """
    if not part_number:
        return "", ""
    cleaned = str(part_number).strip().upper()
    cleaned = re.sub(r"[\u2010-\u2015\u2212]", "-", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    compact = re.sub(r"[^A-Z0-9]", "", cleaned)
    return cleaned, compact


def same_mpn(left: str, right: str) -> bool:
    """Ignore typographic separators, preserving orderable suffixes like +, / and decimals."""
    a, b = (normalize_mpn(value)[0].replace("-", "").replace(" ", "") for value in (left, right))
    return bool(a) and a == b


@dataclass(frozen=True)
class StoredComponent:
    """Represents a single component record persisted in the DEKA Component Store."""

    normalized_pn: str
    part_number: str
    compact_pn: str
    material_type: str
    specs: dict[str, Any] = field(default_factory=dict)
    erp_code: str = ""
    suggested_description: str = ""
    rich_description: str = ""
    confidence: float = 1.0
    source: str = "auto"
    is_verified: bool = False
    notes: str = ""
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "normalized_pn": self.normalized_pn,
            "part_number": self.part_number,
            "compact_pn": self.compact_pn,
            "material_type": self.material_type,
            "specs": dict(self.specs),
            "erp_code": self.erp_code,
            "suggested_description": self.suggested_description,
            "rich_description": self.rich_description,
            "confidence": round(float(self.confidence), 2),
            "source": self.source,
            "is_verified": bool(self.is_verified),
            "notes": self.notes,
            "updated_at": self.updated_at,
        }


class ComponentStore:
    """SQLite-backed component specification memory & Golden Record store."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS components (
                        normalized_pn TEXT PRIMARY KEY,
                        part_number TEXT NOT NULL,
                        compact_pn TEXT NOT NULL,
                        material_type TEXT NOT NULL,
                        specs_json TEXT NOT NULL,
                        erp_code TEXT NOT NULL,
                        suggested_description TEXT NOT NULL,
                        rich_description TEXT NOT NULL,
                        confidence REAL NOT NULL DEFAULT 1.0,
                        source TEXT NOT NULL DEFAULT 'auto',
                        is_verified INTEGER NOT NULL DEFAULT 0,
                        notes TEXT NOT NULL DEFAULT '',
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_components_compact_pn ON components(compact_pn)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_components_material_type ON components(material_type)"
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    @staticmethod
    def _row_to_model(row: sqlite3.Row) -> StoredComponent:
        try:
            specs = json.loads(row["specs_json"] or "{}")
            if not isinstance(specs, dict):
                specs = {}
        except Exception:
            specs = {}
        return StoredComponent(
            normalized_pn=row["normalized_pn"],
            part_number=row["part_number"],
            compact_pn=row["compact_pn"],
            material_type=row["material_type"],
            specs=specs,
            erp_code=row["erp_code"],
            suggested_description=row["suggested_description"],
            rich_description=row["rich_description"],
            confidence=float(row["confidence"]),
            source=row["source"],
            is_verified=bool(row["is_verified"]),
            notes=row["notes"] or "",
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _find_equivalent(conn: sqlite3.Connection, norm: str, compact: str) -> sqlite3.Row | None:
        rows = conn.execute(
            "SELECT * FROM components WHERE compact_pn = ? ORDER BY is_verified DESC, updated_at DESC",
            (compact,),
        )
        return next((row for row in rows if same_mpn(norm, row["normalized_pn"])), None)

    def reserve_research(self, key: str, daily_limit: int, *, force_refresh: bool = False) -> tuple[int | None, dict[str, Any] | None]:
        """Atomically reuse research or reserve one bounded attempt across requests and restarts."""
        now = datetime.now(timezone.utc)
        with closing(self._connect()) as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS datasheet_research_attempts (
                id INTEGER PRIMARY KEY, lookup_key TEXT NOT NULL, started_at TEXT NOT NULL,
                result_json TEXT
            )""")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_research_lookup ON datasheet_research_attempts(lookup_key, id)")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_research_started ON datasheet_research_attempts(started_at)")
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT * FROM datasheet_research_attempts WHERE lookup_key=? ORDER BY id DESC LIMIT 1",
                    (key,),
                ).fetchone()
                if row is not None:
                    age = now - datetime.fromisoformat(row["started_at"])
                    if row["result_json"] is None and age < timedelta(minutes=5):
                        conn.execute("COMMIT")
                        return None, {"status": "in_progress"}
                    if row["result_json"] and not force_refresh:
                        cached = json.loads(row["result_json"])
                        status = cached.get("status")
                        ttl = (
                            timedelta(days=30) if status == "verified"
                            else timedelta(minutes=15) if status in ("quota_exhausted", "error")
                            else timedelta(days=1)
                        )
                        if age < ttl:
                            conn.execute("COMMIT")
                            return None, {**cached, "cached": True}
                cooldown = (now - timedelta(minutes=15)).isoformat()
                recent = conn.execute(
                    """SELECT 1 FROM datasheet_research_attempts
                       WHERE started_at >= ? AND json_extract(result_json, '$.status')='quota_exhausted'
                       LIMIT 1""", (cooldown,)
                ).fetchone()
                if recent:
                    conn.execute("COMMIT")
                    return None, {"status": "quota_exhausted", "cooldown": True}
                day_start = now.replace(hour=0, minute=0, second=0, microsecond=0).isoformat()
                count = conn.execute(
                    "SELECT COUNT(*) FROM datasheet_research_attempts WHERE started_at >= ?", (day_start,)
                ).fetchone()[0]
                if count >= daily_limit:
                    conn.execute("COMMIT")
                    return None, {"status": "budget_limit"}
                cursor = conn.execute(
                    "INSERT INTO datasheet_research_attempts(lookup_key, started_at) VALUES (?, ?)",
                    (key, now.isoformat()),
                )
                conn.execute("COMMIT")
                return cursor.lastrowid, None
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def finish_research(self, attempt_id: int, result: dict[str, Any]) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                "UPDATE datasheet_research_attempts SET result_json=? WHERE id=?",
                (json.dumps(result, ensure_ascii=False), attempt_id),
            )

    def get(self, part_number: str | None) -> StoredComponent | None:
        """Look up a component by exact normalized MPN, compact MPN, or parenthetical inner MPN."""
        norm, compact = normalize_mpn(part_number)
        if not norm:
            return None

        with closing(self._connect()) as conn:
            # 1. Exact normalized match
            row = conn.execute(
                "SELECT * FROM components WHERE normalized_pn = ?",
                (norm,),
            ).fetchone()
            if row is not None:
                return self._row_to_model(row)

            # 2. Compact alphanumeric match (e.g., "39281023" matches "39-28-1023")
            if len(compact) >= 3:
                row = self._find_equivalent(conn, norm, compact)
                if row is not None:
                    return self._row_to_model(row)

            # 3. Parenthetical inner MPN match (e.g., "CUST-001 (39281023)")
            paren_match = re.search(r"\(([^()]{3,})\)", norm)
            if paren_match:
                inner_norm, inner_compact = normalize_mpn(paren_match.group(1))
                if inner_norm:
                    row = self._find_equivalent(conn, inner_norm, inner_compact)
                    if row is not None:
                        return self._row_to_model(row)

        return None

    def upsert(
        self,
        *,
        part_number: str,
        material_type: str,
        specs: dict[str, Any],
        erp_code: str,
        suggested_description: str,
        rich_description: str = "",
        confidence: float = 1.0,
        source: str = "auto",
        is_verified: bool = False,
        notes: str | None = None,
        force: bool = False,
    ) -> StoredComponent:
        """Insert or update a component record atomically.

        Golden Record Guard: An existing record with `is_verified=True` will NEVER
        be overwritten by an unverified (`is_verified=False`) automatic update unless `force=True`.
        Parenthetical wrapper MPNs (e.g. `CUST-001 (39281023)`) are stored under their
        own normalized key and never overwrite or corrupt the inner MPN row.
        """
        norm, compact = normalize_mpn(part_number)
        if not norm:
            raise ValueError("part_number boş olamaz.")

        now_iso = datetime.now(timezone.utc).isoformat()
        clean_specs = {
            str(k): v
            for k, v in (specs or {}).items()
            if v is not None and str(v).strip() != ""
        }
        specs_json = json.dumps(clean_specs, ensure_ascii=False, sort_keys=True)
        mat_upper = (material_type or "BİLİNMİYOR").strip().upper()
        explicit_notes = notes is not None
        notes_val = (notes or "") if explicit_notes else ""

        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                # Match ONLY exact normalized_pn, or exact compact_pn when not a parenthetical wrapper
                existing_row = conn.execute(
                    "SELECT * FROM components WHERE normalized_pn = ?",
                    (norm,),
                ).fetchone()
                if existing_row is None and "(" not in norm and len(compact) >= 3:
                    existing_row = self._find_equivalent(conn, norm, compact)

                if existing_row is not None and bool(existing_row["is_verified"]) and not is_verified and not force:
                    conn.execute("COMMIT")
                    return self._row_to_model(existing_row)

                target_norm = existing_row["normalized_pn"] if existing_row is not None else norm
                target_compact = existing_row["compact_pn"] if existing_row is not None else compact
                target_display = (
                    existing_row["part_number"]
                    if (existing_row is not None and not is_verified)
                    else part_number.strip()
                )

                # For verified/explicit updates, allow clearing notes to ""; for auto updates preserve existing notes unless non-empty
                notes_update_expr = (
                    "excluded.notes"
                    if (is_verified and explicit_notes)
                    else "CASE WHEN excluded.notes != '' THEN excluded.notes ELSE components.notes END"
                )
                guard_where = "WHERE components.is_verified = 0" if (not is_verified and not force) else ""

                conn.execute(
                    f"""
                    INSERT INTO components (
                        normalized_pn, part_number, compact_pn, material_type,
                        specs_json, erp_code, suggested_description, rich_description,
                        confidence, source, is_verified, notes, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(normalized_pn) DO UPDATE SET
                        part_number = excluded.part_number,
                        compact_pn = excluded.compact_pn,
                        material_type = excluded.material_type,
                        specs_json = excluded.specs_json,
                        erp_code = excluded.erp_code,
                        suggested_description = excluded.suggested_description,
                        rich_description = excluded.rich_description,
                        confidence = excluded.confidence,
                        source = excluded.source,
                        is_verified = excluded.is_verified,
                        notes = {notes_update_expr},
                        updated_at = excluded.updated_at
                    {guard_where}
                    """,
                    (
                        target_norm,
                        target_display,
                        target_compact,
                        mat_upper,
                        specs_json,
                        erp_code or "—",
                        suggested_description or "—",
                        rich_description or suggested_description or "—",
                        float(confidence),
                        source or "auto",
                        1 if is_verified else 0,
                        notes_val,
                        now_iso,
                    ),
                )

                row = conn.execute(
                    "SELECT * FROM components WHERE normalized_pn = ?",
                    (target_norm,),
                ).fetchone()
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        if row is not None:
            return self._row_to_model(row)
        return StoredComponent(
            normalized_pn=target_norm,
            part_number=target_display,
            compact_pn=target_compact,
            material_type=mat_upper,
            specs=clean_specs,
            erp_code=erp_code or "—",
            suggested_description=suggested_description or "—",
            rich_description=rich_description or suggested_description or "—",
            confidence=float(confidence),
            source=source or "auto",
            is_verified=bool(is_verified),
            notes=notes_val,
            updated_at=now_iso,
        )

    def verify_and_save(
        self,
        *,
        part_number: str,
        material_type: str,
        specs: dict[str, Any],
        rulebook: Any | None = None,
        serial_counter: str | None = None,
        notes: str = "",
    ) -> dict[str, Any]:
        """Re-compute DEKA ERP code & descriptions from user-verified specs and save as a Golden Record."""
        from .comparison import KNOWN_MANUFACTURERS
        from .datasheet_analyzer import (
            MATERIAL_TYPE_NAMES,
            build_rich_description,
            get_default_rulebook,
            is_critical_spec_missing,
            map_specs_to_erp,
        )

        rb = rulebook if rulebook is not None else get_default_rulebook()
        mat = (material_type or "").strip().upper()
        if not mat or mat in ("BİLİNMİYOR", "BILINMIYOR", "AUTO"):
            raise ValueError("Geçerli bir malzeme tipi seçilmelidir (BİLİNMİYOR kaydedilemez).")

        merged_specs: dict[str, Any] = {}
        for k, v in (specs or {}).items():
            if v is None:
                continue
            s_v = str(v).strip()
            if s_v != "":
                merged_specs[str(k)] = s_v

        if serial_counter and str(serial_counter).strip():
            merged_specs["serial_counter"] = str(serial_counter).strip()

        # Preserve existing datasheet_url if not explicitly provided
        existing = self.get(part_number)
        if existing is not None and not merged_specs.get("datasheet_url") and existing.specs.get("datasheet_url"):
            merged_specs["datasheet_url"] = str(existing.specs["datasheet_url"])

        # Always recompute or clear manufacturer_code from the current manufacturer name
        merged_specs.pop("manufacturer_code", None)
        if merged_specs.get("manufacturer"):
            mfr_clean = str(merged_specs["manufacturer"]).strip()
            mfr_lower = mfr_clean.lower()
            matched_code = ""
            if rb is not None:
                for term, disp_name, m_code in getattr(rb, "manufacturers", ()):
                    if mfr_lower == term or mfr_lower == disp_name.lower():
                        matched_code = m_code
                        break
            if not matched_code:
                for kw, disp_name, m_code in KNOWN_MANUFACTURERS:
                    if mfr_lower == kw.lower() or mfr_lower == disp_name.lower():
                        matched_code = m_code
                        break
            if matched_code:
                merged_specs["manufacturer_code"] = matched_code

        if rb is None:
            raise ValueError("ERP sözlüğü yüklenemedi. Onay kaydedilmedi.")
        if is_critical_spec_missing(mat, merged_specs, strict=True):
            raise ValueError(f"{mat} için kritik teknik özellikler eksik. Onay kaydedilmedi.")
        properties, suggested_desc, erp_code = map_specs_to_erp(rb, mat, merged_specs)
        if not properties or not erp_code or erp_code == "—":
            raise ValueError(f"{mat} için geçerli bir ERP kodu oluşturulamadı.")
        gaps = [p.attribute_name for p in properties if p.status == "SÖZLÜKTE YOK"]
        if gaps:
            raise ValueError("ERP sözlüğünde eşleşmeyen alanlar: " + ", ".join(gaps))
        missing = [p.attribute_name for p in properties if p.status == "BULUNAMADI"]
        if missing:
            raise ValueError("Onay için eksik ERP alanlarını tamamlayın: " + ", ".join(missing))
        for entry in properties:
            if entry.status == "ERP SAYAÇ (Dahili)" and not entry.erp_code.isdecimal():
                raise ValueError("Onay için geçerli bir ERP sayaç numarası gerekli.")

        rich_desc = build_rich_description(mat, merged_specs, "") or suggested_desc

        stored = self.upsert(
            part_number=part_number,
            material_type=mat,
            specs=merged_specs,
            erp_code=erp_code,
            suggested_description=suggested_desc,
            rich_description=rich_desc,
            confidence=1.0,
            source="verified_human",
            is_verified=True,
            notes=notes if notes is not None else "",
            force=True,
        )

        payload = stored.to_dict()
        payload["material_type_name"] = MATERIAL_TYPE_NAMES.get(mat, mat)
        payload["properties"] = [
            {
                "attribute_name": p.attribute_name,
                "sort_no": p.sort_no,
                "extracted_value": p.extracted_value,
                "matched_erp_value": p.matched_erp_value,
                "erp_code": p.erp_code,
                "prefix": p.prefix,
                "status": p.status,
            }
            for p in properties
        ]
        return payload

    def delete(self, part_number: str) -> bool:
        """Delete a component by exact normalized MPN or exact compact MPN (never parenthetical inner MPN)."""
        norm, compact = normalize_mpn(part_number)
        if not norm:
            return False
        with closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.execute(
                    "DELETE FROM components WHERE normalized_pn = ?",
                    (norm,),
                )
                deleted = cur.rowcount > 0
                if not deleted and "(" not in norm and len(compact) >= 3:
                    row = self._find_equivalent(conn, norm, compact)
                    if row is not None:
                        cur2 = conn.execute(
                            "DELETE FROM components WHERE normalized_pn = ?",
                            (row["normalized_pn"],),
                        )
                        deleted = cur2.rowcount > 0
                conn.execute("COMMIT")
                return deleted
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def search(
        self,
        query: str = "",
        material_type: str = "",
        verified_only: bool = False,
        limit: int = 100,
    ) -> list[StoredComponent]:
        """Search and list stored components with SQL LIKE wildcard escaping."""
        clauses: list[str] = []
        params: list[Any] = []

        if verified_only:
            clauses.append("is_verified = 1")
        if material_type and material_type.strip().upper() not in ("", "ALL", "AUTO"):
            clauses.append("material_type = ?")
            params.append(material_type.strip().upper())
        if query and query.strip():
            raw_q = query.strip()
            q = f"%{_escape_like(raw_q.upper())}%"
            _, q_compact = normalize_mpn(raw_q)
            has_wildcard = any(ch in raw_q for ch in ("%", "_"))
            if not has_wildcard and len(q_compact) >= 3:
                clauses.append(
                    "(UPPER(part_number) LIKE ? ESCAPE '\\' OR compact_pn LIKE ? ESCAPE '\\' OR UPPER(erp_code) LIKE ? ESCAPE '\\' OR UPPER(rich_description) LIKE ? ESCAPE '\\' OR UPPER(specs_json) LIKE ? ESCAPE '\\')"
                )
                params.extend([q, f"%{_escape_like(q_compact)}%", q, q, q])
            else:
                clauses.append(
                    "(UPPER(part_number) LIKE ? ESCAPE '\\' OR UPPER(erp_code) LIKE ? ESCAPE '\\' OR UPPER(rich_description) LIKE ? ESCAPE '\\' OR UPPER(specs_json) LIKE ? ESCAPE '\\')"
                )
                params.extend([q, q, q, q])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"""
            SELECT * FROM components
            {where_sql}
            ORDER BY is_verified DESC, updated_at DESC
            LIMIT ?
        """
        params.append(max(1, min(int(limit), 1000)))

        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
        return [self._row_to_model(r) for r in rows]

    def stats(self) -> dict[str, Any]:
        """Return consistent summary statistics about the component library."""
        with closing(self._connect()) as conn:
            conn.execute("BEGIN DEFERRED")
            try:
                counts_row = conn.execute(
                    "SELECT COUNT(*) AS total, COALESCE(SUM(CASE WHEN is_verified = 1 THEN 1 ELSE 0 END), 0) AS verified FROM components"
                ).fetchone()
                total = int(counts_row["total"] or 0)
                verified = int(counts_row["verified"] or 0)
                type_rows = conn.execute(
                    "SELECT material_type, COUNT(*) as cnt FROM components GROUP BY material_type ORDER BY cnt DESC"
                ).fetchall()
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

        return {
            "total_count": total,
            "verified_count": verified,
            "auto_cached_count": total - verified,
            "material_type_counts": {r["material_type"]: int(r["cnt"]) for r in type_rows},
        }


_DEFAULT_STORE: ComponentStore | None = None
_DEFAULT_STORE_LOCK = Lock()


def get_default_component_store() -> ComponentStore:
    """Return thread-safe singleton ComponentStore instance anchored to repo data/ or DEKA_COMPONENT_DB."""
    global _DEFAULT_STORE
    current_env_path = Path(os.environ.get("DEKA_COMPONENT_DB", str(_DEFAULT_DB_FILE)))
    with _DEFAULT_STORE_LOCK:
        if _DEFAULT_STORE is None or _DEFAULT_STORE.db_path != current_env_path:
            _DEFAULT_STORE = ComponentStore(current_env_path)
        return _DEFAULT_STORE

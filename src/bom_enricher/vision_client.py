"""
Local Vision LLM Client for Datasheet & Engineering Drawing Specification Extraction.
Interacts with local Ollama REST endpoints (e.g. llama3.2-vision:3b or qwen2-vl:2b)
with single-stage target PN injection, drawing variant guidance, and robust offline fallback.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
from typing import Any

import httpx

from .component_store import same_mpn

logger = logging.getLogger(__name__)

_OLLAMA_AVAIL_CACHE: dict[str, tuple[bool, float]] = {}


def find_local_ollama_executable() -> str | None:
    """Locate the installed Ollama CLI executable on PATH or standard Windows/macOS/Linux locations."""
    found = shutil.which("ollama")
    if found:
        return found
    candidates: list[Path] = []
    if os.name == "nt":
        local_app = os.environ.get("LOCALAPPDATA", "").strip()
        prog_files = os.environ.get("ProgramFiles", "").strip()
        if local_app:
            candidates.append(Path(local_app) / "Programs" / "Ollama" / "ollama.exe")
        if prog_files:
            candidates.append(Path(prog_files) / "Ollama" / "ollama.exe")
    else:
        candidates.extend([Path("/usr/local/bin/ollama"), Path("/opt/homebrew/bin/ollama")])
    for cand in candidates:
        try:
            if cand.is_file():
                return str(cand)
        except OSError:
            continue
    return None


def ensure_local_ollama_running(
    base_url: str = "http://127.0.0.1:11434",
    wait_seconds: float = 4.0,
) -> dict[str, Any]:
    """Ensure local Ollama HTTP server is running if installed on this machine.

    Returns a status dict with keys: `available`, `started`, `installed`, `executable`, `message`.
    Never raises; safe to call during server boot or from the UI quick-start endpoint.
    """
    clean_url = base_url.rstrip("/")
    client = VisionLLMClient(base_url=clean_url)
    _OLLAMA_AVAIL_CACHE.pop(clean_url, None)
    if client.is_available():
        return {
            "available": True,
            "started": False,
            "installed": True,
            "executable": find_local_ollama_executable() or "ollama",
            "message": "Yerel Ollama servisi zaten çalışıyor.",
        }

    exe = find_local_ollama_executable()
    if not exe:
        return {
            "available": False,
            "started": False,
            "installed": False,
            "executable": None,
            "message": "Bu bilgisayarda Ollama kurulu değil (https://ollama.com).",
        }

    try:
        popen_kwargs: dict[str, Any] = {
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
            "stdin": subprocess.DEVNULL,
        }
        if os.name == "nt":
            creationflags = (
                getattr(subprocess, "CREATE_NO_WINDOW", 0)
                | getattr(subprocess, "DETACHED_PROCESS", 0)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            )
            popen_kwargs["creationflags"] = creationflags
        else:
            popen_kwargs["start_new_session"] = True
        subprocess.Popen([exe, "serve"], **popen_kwargs)
    except Exception as exc:
        logger.warning("Failed to auto-start Ollama executable '%s': %s", exe, exc)
        return {
            "available": False,
            "started": False,
            "installed": True,
            "executable": exe,
            "message": f"Ollama başlatılamadı: {exc}",
        }

    deadline = time.monotonic() + max(0.5, float(wait_seconds))
    while time.monotonic() < deadline:
        time.sleep(0.35)
        _OLLAMA_AVAIL_CACHE.pop(clean_url, None)
        if client.is_available():
            return {
                "available": True,
                "started": True,
                "installed": True,
                "executable": exe,
                "message": "Yerel Ollama servisi otomatik olarak başlatıldı.",
            }

    return {
        "available": False,
        "started": True,
        "installed": True,
        "executable": exe,
        "message": "Ollama başlatma komutu gönderildi ancak henüz yanıt vermedi; birkaç saniye sonra tekrar deneyin.",
    }


def select_relevant_text_window(
    clean_text: str,
    target_pn: str | None = None,
    max_chars: int = 6000,
) -> str:
    """Select the most specification-rich text window from a multi-page datasheet.

    Always keeps the cover/title section, and if the text exceeds `max_chars`,
    appends sections/pages containing `target_pn` and specification/ordering headers.
    """
    if not clean_text or len(clean_text) <= max_chars:
        return clean_text or ""

    head_budget = min(2000, max_chars // 2)
    head = clean_text[:head_budget]
    remainder = clean_text[head_budget:]
    remaining_budget = max_chars - len(head) - 10
    if remaining_budget <= 0:
        return clean_text[:max_chars]

    # Split remainder by page markers or double newlines
    chunks = re.split(r"(?=\n--- PAGE \d+ ---)", remainder)
    if len(chunks) <= 1:
        chunks = [remainder[i : i + 1200] for i in range(0, len(remainder), 1200)]

    pn_lower = (target_pn or "").strip().lower()
    pn_prefix = pn_lower.rsplit("-", 1)[0] if "-" in pn_lower and len(pn_lower.rsplit("-", 1)[0]) >= 4 else ""
    spec_keywords = (
        "ordering",
        "part number",
        "electrical",
        "specification",
        "dimension",
        "pitch",
        "voltage",
        "current",
        "capacitance",
        "resistance",
        "frequency",
        "package",
        "mounting",
    )

    scored_chunks: list[tuple[int, int, str]] = []
    for idx, ch in enumerate(chunks):
        c_low = ch.lower()
        score = 0
        if pn_lower and len(pn_lower) >= 3 and pn_lower in c_low:
            score += 50
        elif pn_prefix and pn_prefix in c_low:
            score += 25
        score += sum(3 for kw in spec_keywords if kw in c_low)
        scored_chunks.append((score, idx, ch))

    # Sort by score descending, then original page order
    scored_chunks.sort(key=lambda item: (-item[0], item[1]))
    selected_indices: list[int] = []
    used_chars = 0
    for score, idx, ch in scored_chunks:
        if used_chars + len(ch) <= remaining_budget:
            selected_indices.append(idx)
            used_chars += len(ch)
        elif used_chars < remaining_budget:
            selected_indices.append(idx)
            break

    selected_indices.sort()
    body = "\n".join(chunks[i] for i in selected_indices)
    combined = f"{head}\n{body}"
    return combined[:max_chars]


class VisionLLMClient:
    """Client for local Ollama Vision LLM inference with strict timeout resilience."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:11434",
        model: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._configured_model = model
        self.model = model or "llama3.2-vision:3b"
        self.timeout = float(timeout)
        self.last_status: str = "uninitialized"

    def _resolve_model(self) -> str:
        """Resolve available vision model from Ollama, auto-detecting if preferred isn't set."""
        if self._configured_model:
            return self._configured_model
        try:
            resp = httpx.get(f"{self.base_url}/api/tags", timeout=1.5)
            if resp.status_code == 200:
                models = resp.json().get("models", [])
                names = [m.get("name", "") for m in models]
                # Check for preferred lightweight vision models only (never pick text-only models for PNGs)
                for cand in ("moondream", "llama3.2-vision", "llava", "qwen2-vl", "minicpm-v", "vision", "-vl"):
                    for n in names:
                        if cand in n.lower():
                            return n
        except Exception:
            pass
        return self.model

    def _resolve_text_model(self) -> str:
        """Resolve available text / instruct model from Ollama for fast semantic extraction."""
        if self._configured_model:
            return self._configured_model
        try:
            resp = httpx.get(f"{self.base_url}/api/tags", timeout=1.5)
            if resp.status_code == 200:
                models = resp.json().get("models", [])
                names = [m.get("name", "") for m in models]
                text_names = [n for n in names if not any(v in n.lower() for v in ("-vision", "moondream", "llava", "-vl"))]
                # Check for preferred lightweight text instruct models
                for cand in ("llama3.2:3b", "llama3.2", "qwen2.5:3b", "qwen2.5", "mistral", "phi3", "llama3"):
                    for n in text_names:
                        if cand in n.lower():
                            return n
                if text_names:
                    return text_names[0]
        except Exception:
            pass
        return "llama3.2:3b"

    def is_available(self) -> bool:
        """Quickly check if the local Ollama server is running and reachable."""
        is_mocked = hasattr(httpx.get, "_mock_name") or "unittest.mock" in str(type(httpx.get))
        now = time.monotonic()
        if not is_mocked:
            cached = _OLLAMA_AVAIL_CACHE.get(self.base_url)
            if cached is not None and (now - cached[1]) < 15.0:
                return cached[0]
        try:
            resp = httpx.get(f"{self.base_url}/api/tags", timeout=max(0.1, min(1.5, self.timeout)))
            ok = resp.status_code == 200
            if not is_mocked:
                _OLLAMA_AVAIL_CACHE[self.base_url] = (ok, now)
            return ok
        except Exception as e:
            logger.debug("Vision LLM service not available at %s: %s", self.base_url, e)
            if not is_mocked:
                _OLLAMA_AVAIL_CACHE[self.base_url] = (False, now)
            return False

    @staticmethod
    def _try_repair_json(text: str) -> dict[str, Any] | None:
        """Attempt to repair truncated or unclosed JSON output from LLM."""
        try:
            res = json.loads(text)
            if isinstance(res, dict):
                return res
        except Exception:
            pass

        def _close_json(candidate: str) -> str:
            in_str = False
            escaped = False
            stack: list[str] = []
            for ch in candidate:
                if escaped:
                    escaped = False
                    continue
                if ch == "\\" and in_str:
                    escaped = True
                    continue
                if ch == '"':
                    in_str = not in_str
                    continue
                if not in_str:
                    if ch == "{":
                        stack.append("}")
                    elif ch == "[":
                        stack.append("]")
                    elif ch in ("}", "]") and stack and stack[-1] == ch:
                        stack.pop()
            repaired = candidate
            if in_str:
                repaired += '"'
            repaired += "".join(reversed(stack))
            return repaired

        # Try backwards recovery at punctuation boundaries
        for i in range(len(text) - 1, 0, -1):
            if text[i] in (",", "{", "}", "[", "]", '"'):
                candidate = text[:i].rstrip(", \t\r\n")
                if not candidate:
                    continue
                try:
                    res = json.loads(_close_json(candidate))
                    if isinstance(res, dict):
                        return res
                except Exception:
                    continue
        return None

    def extract_specs_from_images(
        self,
        images: list[str],
        target_pn: str,
        material_type_hint: str | None = None,
    ) -> dict[str, Any] | None:
        """Extract component specifications from base64 PNG images using Vision LLM.

        Args:
            images: List of base64-encoded PNG image strings.
            target_pn: Target manufacturer part number to locate in drawings/tables.
            material_type_hint: Optional material type hint (e.g. "CON", "RES", "CAP").

        Returns:
            Dictionary matching the unified schema or None if extraction fails or times out.
        """
        if not images:
            logger.debug("No images provided for Vision LLM extraction.")
            return None

        clean_pn = target_pn.strip() if target_pn else ""
        if not clean_pn:
            logger.debug("Empty target_pn provided for Vision LLM extraction.")
            return None

        system_prompt = (
            "You are an expert electronics component engineer analyzing engineering drawings, "
            "CAD diagrams, and specification sheets from component datasheets."
        )

        user_prompt_lines = [
            f"Target Part Number: {clean_pn}",
        ]
        if material_type_hint and material_type_hint.strip():
            user_prompt_lines.append(f"Material Type Hint: {material_type_hint.strip()}")

        user_prompt_lines.extend(
            [
                "",
                "IMPORTANT DRAWING INSTRUCTIONS:",
                "1. Datasheets and engineering drawings frequently contain multi-variant tables or dimension tables "
                "with columns and rows for various pin counts, pitches, or body sizes.",
                f"2. You MUST locate and extract specifications specifically for the Target Part Number '{clean_pn}' "
                "or its exact pin count / variant row. Do not mix up values from other variants or generic series entries.",
                "3. Extract all relevant electrical and mechanical specs visible in the drawing or tables "
                "(e.g., pitch, pin_number, type_connector, mounting, pin_type, capacitance, resistance, voltage, current).",
                "4. For card connectors (SIM, MicroSIM, SD, MicroSD), sum contact circuits and any detect/switch pins "
                "(e.g. 6 circuits + 2 detect pins = 8 pin), classify type_connector ('SIM Card', 'MicroSIM Card', 'MicroSD Card'), "
                "style ('Push-Push', 'Push-Pull', 'Hinged'), and orientation ('90°(Yatık)' for horizontal front/side entry).",
                "",
                "SCHEMA INSTRUCTIONS:",
                "Return ONLY a valid JSON object matching the following structure:",
                "{",
                '  "material_type": "<e.g. CON, RES, CAP, IND, DIODE, TRANS, IC, RELAY>",',
                '  "confidence": <float between 0.0 and 1.0>,',
                '  "manufacturer": "<manufacturer name or null>",',
                '  "specs": {',
                '    "<property_name>": "<property_value>"',
                "  }",
                "}",
                "Ensure 'specs' is an object mapping property names to string values. Do not wrap with explanation or markdown.",
            ]
        )
        user_prompt = "\n".join(user_prompt_lines)

        active_model = self._resolve_model()
        is_moondream = "moondream" in active_model.lower()

        messages: list[dict[str, Any]] = []
        if not is_moondream:
            messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": user_prompt, "images": images})
        else:
            # Moondream works best with direct user prompt without separate system role
            messages.append({"role": "user", "content": f"{system_prompt}\n\n{user_prompt}", "images": images})

        payload = {
            "model": active_model,
            "messages": messages,
            "format": "json",
            "options": {
                "temperature": 0.1,
                "num_predict": 256,
            },
            "stream": False,
        }

        try:
            resp = httpx.post(
                f"{self.base_url}/api/chat",
                json=payload,
                timeout=self.timeout,
            )
            if resp.status_code == 400:
                payload.pop("format", None)
                resp = httpx.post(
                    f"{self.base_url}/api/chat",
                    json=payload,
                    timeout=self.timeout,
                )
            resp.raise_for_status()
            data = resp.json()

            raw_content = data.get("message", {}).get("content", "")
            if not raw_content or not isinstance(raw_content, str):
                logger.warning("Empty content in Vision LLM response for %s", clean_pn)
                self.last_status = "empty_response"
                return None

            cleaned_content = raw_content.strip()
            # Strip markdown fences if present
            if cleaned_content.startswith("```"):
                cleaned_content = re.sub(r"^```(?:json)?\s*", "", cleaned_content, flags=re.IGNORECASE)
                cleaned_content = re.sub(r"\s*```$", "", cleaned_content)
                cleaned_content = cleaned_content.strip()

            if not cleaned_content:
                self.last_status = "empty_response"
                return None

            start_idx = cleaned_content.find("{")
            end_idx = cleaned_content.rfind("}")
            if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
                json_candidate = cleaned_content[start_idx : end_idx + 1]
            else:
                json_candidate = cleaned_content

            parsed = None
            try:
                parsed = json.loads(json_candidate)
            except Exception:
                parsed = self._try_repair_json(json_candidate)

            # Heuristic text fallback if JSON parsing failed completely
            if not isinstance(parsed, dict) or ("material_type" not in parsed and "specs" not in parsed):
                extracted_specs: dict[str, Any] = {}
                mat_type = None

                # Detect material type from text
                m_type = re.search(r"(?:Type|Component|Material(?:\s*Type)?)\s*[:=]\s*([A-Za-z0-9_-]+)", cleaned_content, re.IGNORECASE)
                if m_type:
                    cand = m_type.group(1).upper()
                    if cand in ("CON", "RES", "CAP", "IND", "DIO", "TRA", "CRY", "DSP", "FUS", "REL", "SWT"):
                        mat_type = cand
                    elif "CONNECTOR" in cand or "HEADER" in cand or "TERMINAL" in cand:
                        mat_type = "CON"
                    elif "RESISTOR" in cand:
                        mat_type = "RES"
                    elif "CAPACITOR" in cand:
                        mat_type = "CAP"
                    elif "DIODE" in cand:
                        mat_type = "DIO"
                    elif "TRANSISTOR" in cand or "MOSFET" in cand:
                        mat_type = "TRA"
                    elif "CRYSTAL" in cand or "OSCILLATOR" in cand:
                        mat_type = "CRY"
                    elif "DISPLAY" in cand:
                        mat_type = "DSP"

                # Pitch
                pitch_m = re.search(r"\b(?:pitch|spacing)\b\s*[:=]?\s*([0-9.]+)\s*(?:mm)?", cleaned_content, re.IGNORECASE)
                if pitch_m:
                    extracted_specs["pitch"] = f"{pitch_m.group(1)}mm"

                # Pin count
                pin_m = re.search(
                    r"(?:(?:pin(?:s|\s*number|\s*count)?|positions?|poles?)\s*[:=]?\s*(\d+))|(?:\b(\d+)\s*(?:pin|pins|position|positions|pole|poles)\b)",
                    cleaned_content,
                    re.IGNORECASE,
                )
                if pin_m:
                    p_val = pin_m.group(1) or pin_m.group(2)
                    extracted_specs["pin_number"] = f"{p_val} pin"

                # Mounting
                if re.search(r"\b(?:through[- ]hole|th)\b", cleaned_content, re.IGNORECASE):
                    extracted_specs["mounting"] = "TH"
                elif re.search(r"\b(?:surface[- ]mount|smd|smt)\b", cleaned_content, re.IGNORECASE):
                    extracted_specs["mounting"] = "SMD"

                if mat_type or extracted_specs:
                    parsed = {
                        "material_type": mat_type or material_type_hint or "CON",
                        "confidence": 0.75,
                        "manufacturer": None,
                        "specs": extracted_specs,
                    }

            if not isinstance(parsed, dict):
                logger.warning("Vision LLM response could not be parsed into a dict for %s", clean_pn)
                self.last_status = "parse_error"
                return None

            # Validate schema
            if "material_type" not in parsed or not isinstance(parsed["material_type"], str):
                if material_type_hint:
                    parsed["material_type"] = material_type_hint
                else:
                    logger.warning("Missing or invalid 'material_type' in Vision LLM response for %s", clean_pn)
                    self.last_status = "parse_error"
                    return None

            if "specs" not in parsed or not isinstance(parsed["specs"], dict):
                parsed["specs"] = {}

            # Normalize property keys to internal schema & filter out placeholder strings
            self.last_status = "success"
            return self._normalize_parsed_response(parsed, clean_pn)

        except httpx.TimeoutException:
            logger.warning("Vision LLM extraction timed out for %s", clean_pn)
            self.last_status = "timeout"
            return None
        except httpx.ConnectError:
            logger.warning("Vision LLM connection error for %s", clean_pn)
            self.last_status = "connection_error"
            return None
        except Exception as e:
            logger.warning("Vision LLM extraction failed for %s: %s", clean_pn, e)
            self.last_status = "error"
            return None

    def _normalize_parsed_response(self, parsed: dict[str, Any], clean_pn: str) -> dict[str, Any]:
        """Normalize parsed JSON keys, types, confidence, and aliases into the unified schema."""
        raw_specs = parsed.get("specs", {})
        if not isinstance(raw_specs, dict):
            raw_specs = {}

        normalized_specs: dict[str, Any] = {}
        key_aliases = {
            "vrrm": "voltage",
            "reverse_voltage": "voltage",
            "breakdown_voltage": "voltage",
            "blocking_voltage": "voltage",
            "rated_voltage": "voltage",
            "vf": "forward_voltage",
            "forward_voltage": "forward_voltage",
            "if": "current",
            "if_av": "current",
            "forward_current": "current",
            "rated_current": "current",
            "average_current": "current",
            "freq": "frequency_str",
            "frequency": "frequency_str",
            "cap": "capacitance_str",
            "capacitance": "capacitance_str",
            "res": "resistance_str",
            "resistance": "resistance_str",
            "ind": "inductance_str",
            "inductance": "inductance_str",
            "pkg": "package",
            "case": "package",
            "pins": "pin_number",
            "pin_count": "pin_number",
            "circuits": "pin_number",
            "connector_type": "type_connector",
            "connector": "type_connector",
            "mount": "mounting",
            "orientation": "angle",
            "dielectric": "special_def",
            "power": "wattage",
            "power_rating": "wattage",
            "channel": "fet_channel",
            "dc_resistance": "dcr",
            "r_dc": "dcr",
            "saturation_current": "isat",
            "i_sat": "isat",
            "i_rms": "current",
            "rms_current": "current",
            "dimensions": "size_inductor",
            "inductor_size": "size_inductor",
            "body_size": "size_inductor",
            "operating_temperature": "temperature",
            "temp_range": "temperature",
            "on_resistance": "rds_on",
        }

        _INVALID_PLACEHOLDERS = {
            "...",
            "n/a",
            "na",
            "null",
            "none",
            "<...>",
            "—",
            "-",
            "unknown",
            "tbd",
            "belirtilmemiş",
            "belirtilmemis",
            "bilinmiyor",
            "bili̇nmi̇yor",
            "bılınmıyor",
            "bilinmeyen",
            "not specified",
            "unspecified",
        }

        def _is_valid(val: Any) -> bool:
            if val is None:
                return False
            s = str(val).strip()
            s_ascii_tr = s.replace("İ", "i").replace("I", "i").replace("ı", "i").casefold()
            if not s or s_ascii_tr in _INVALID_PLACEHOLDERS or s.lower() in _INVALID_PLACEHOLDERS:
                return False
            if s.startswith("<") and s.endswith(">"):
                return False
            return True

        for k, v in raw_specs.items():
            # Models can extract technical attributes, never internal ERP identifiers.
            if k.strip().lower() in {"serial_counter", "manufacturer_code", "erp_code", "datasheet_url", "is_verified"}:
                continue
            if not _is_valid(v):
                continue
            normalized_specs[k] = v
            norm_k = key_aliases.get(k.lower().strip())
            if norm_k and norm_k != k:
                if norm_k == "voltage" and "voltage" in normalized_specs:
                    continue
                normalized_specs[norm_k] = v

        # Normalize pin_number string format (strip whitespace)
        if "pin_number" in normalized_specs:
            normalized_specs["pin_number"] = str(normalized_specs["pin_number"]).strip()

        # Normalize mounting (word-boundary safe so 'with' / 'other' NEVER match 'th'!)
        if "mounting" in normalized_specs:
            m_s = str(normalized_specs["mounting"]).casefold()
            if re.search(r"\b(?:smd|smt|surface[\s-]?mount)\b", m_s):
                normalized_specs["mounting"] = "SMD"
            elif re.search(r"\b(?:th|tht|through[\s-]?hole|thru[\s-]?hole|dip|radial|axial)\b", m_s):
                normalized_specs["mounting"] = "TH"
            elif re.search(r"\b(?:cable|free[\s-]?hanging|in[\s-]?line|wire)\b", m_s):
                normalized_specs["mounting"] = "Cable"

        # Normalize angle (e.g. "90" -> "90°(Yatık)", "180" -> "180°(Dik)")
        if "angle" in normalized_specs:
            ang_s = str(normalized_specs["angle"]).casefold()
            if "90" in ang_s or "right" in ang_s or "horizontal" in ang_s or "yatık" in ang_s:
                normalized_specs["angle"] = "90°(Yatık)"
            elif "180" in ang_s or "vertical" in ang_s or "straight" in ang_s or "dik" in ang_s:
                normalized_specs["angle"] = "180°(Dik)"

        # Guard against small-LLM hallucination echoing the MPN as package or 'Deka' as manufacturer
        if clean_pn and "package" in normalized_specs:
            pkg_raw = str(normalized_specs["package"]).strip()
            if pkg_raw.casefold() == clean_pn.strip().casefold():
                normalized_specs.pop("package", None)

        # Combine 2D inductor footprint + separate height into 3D size_inductor
        if normalized_specs.get("size_inductor") and normalized_specs.get("height"):
            sz_dims = re.findall(r"\d+(?:\.\d+)?", str(normalized_specs["size_inductor"]))
            h_m = re.search(r"(\d+(?:\.\d+)?)", str(normalized_specs["height"]))
            if len(sz_dims) == 2 and h_m:
                normalized_specs["size_inductor"] = f"{sz_dims[0]}x{sz_dims[1]}x{h_m.group(1)}mm"

        # Normalize operating temperature (Unicode ℃ -> °C, strip trailing @(Tj)/(Ta)/(Tc))
        if "temperature" in normalized_specs:
            t_str = str(normalized_specs["temperature"]).strip()
            t_str = t_str.replace("℃", "°C")
            t_str = re.sub(r"\s*@\s*\([^)]+\)\s*$", "", t_str).strip()
            if t_str:
                normalized_specs["temperature"] = t_str

        parsed["specs"] = normalized_specs

        # Normalize confidence if present or set conservative default (below 0.85 auto-cache floor)
        if "confidence" in parsed and isinstance(parsed["confidence"], (int, float)):
            parsed["confidence"] = max(0.0, min(1.0, float(parsed["confidence"])))
        else:
            parsed["confidence"] = 0.50

        mfr_val = parsed.get("manufacturer")
        if not _is_valid(mfr_val) or str(mfr_val).strip().casefold() in ("deka", "deka elektronik"):
            parsed["manufacturer"] = None
        else:
            parsed["manufacturer"] = str(mfr_val).strip()

        pn_val = parsed.get("part_number")
        if not _is_valid(pn_val):
            parsed["part_number"] = None
        else:
            parsed["part_number"] = str(pn_val).strip()

        return parsed

    def extract_specs_from_text(
        self,
        text: str,
        target_pn: str | None = None,
        material_type_hint: str | None = None,
        timeout: float = 5.0,
    ) -> dict[str, Any] | None:
        """Extract structured component specifications from datasheet text using local LLM.

        Args:
            text: Extracted text from PDF (first pages summary).
            target_pn: Target manufacturer part number.
            material_type_hint: Optional material type hint (e.g. "CON", "RES", "CAP", "DIO").
            timeout: Maximum timeout in seconds (default: 5.0s).

        Returns:
            Dictionary matching the unified schema or None if extraction fails or times out.
        """
        clean_text = text.strip() if text else ""
        if not clean_text:
            return None

        clean_pn = target_pn.strip() if target_pn else ""
        active_model = self._resolve_text_model()

        system_prompt = (
            "You are an expert electronics component engineer analyzing component datasheets. "
            "Extract structured engineering specifications for the Target Part Number. "
            "Follow strict domain rules for component categorization and compound pin math."
        )

        user_prompt_lines = [
            f"Target Part Number: {clean_pn or 'From Document'}",
        ]
        if material_type_hint and material_type_hint.strip() and material_type_hint != "BİLİNMİYOR":
            user_prompt_lines.append(f"Material Type Hint: {material_type_hint.strip()}")

        user_prompt_lines.extend([
            "",
            "Document Text (Targeted Specification Summary):",
            select_relevant_text_window(clean_text, target_pn=clean_pn, max_chars=6000),
            "",
            "DOMAIN EXTRACTION GUIDELINES:",
            "1. Accurately classify component category and subtype:",
            "   - Connectors: 'SIM Card', 'MicroSIM Card', 'MicroSD Card', 'Memory Connectors', 'USB C Type', 'USB-microB', 'USB A Type', 'FFC/FPC Konnektör', 'D-Sub', 'DC Power Jack', 'Modular Jack', 'Wire to Board Konnektör', 'Wire to Board Kilitli Konnektör', 'Pin Header', 'PCB Klemens'.",
            "   - Sockets/Holders: If the title/category indicates SIM Card or Memory Card, do NOT classify as wire-to-board even if 'housing height' is mentioned in the text.",
            "2. Compound Pin Math: For card/modular connectors, calculate total physical pin count by summing contact circuits and any detect/switch pins (e.g. 6 circuits + 2 detect pins = 8 pin).",
            "3. Mounting: 'SMD' (Surface Mount) or 'TH' (Through Hole).",
            "4. Orientation / Angle: Horizontal / front card insertion on surface mount is '90°(Yatık)'. Vertical is '180°(Dik)'.",
            "5. Style: e.g. 'Push-Push', 'Push-Pull', 'Hinged' (never use mounting terms like 'Through Hole' or 'Surface Mount' for style).",
            "6. Manufacturer: Genuine manufacturer name (e.g. Ezurio, Laird, Molex, JST, TE Connectivity, Amphenol, Murata, Yageo, Panjit, Simsukian).",
            "7. Part Number / Model Number: Extract genuine MPN / model number if present in text/title (e.g. MAF95310, SK03T-1200200V, 475532001).",
            "8. Antennas (ANT): mounting ('TH' for board/flex/embedded, 'SMD' for chip, 'Cable' for external), type_antenna ('RF', 'Chip', 'Wire'), protocol ('WLAN', 'WiFi', 'BLE', 'Cellular'), cable_length, and mating_connector.",
            "9. Adapters (ADP): type_adaptor, voltage_adapter_input, voltage_output, current_output, and cable.",
            "",
            "SCHEMA INSTRUCTIONS:",
            "Return ONLY a valid JSON object matching the following structure:",
            "{",
            '  "material_type": "<e.g. CON, RES, CAP, IND, DIO, TRA, ICR, CRY, DSP, ANT, ADP>",',
            '  "part_number": "<genuine MPN or model number from text/title, or null>",',
            '  "confidence": <float between 0.0 and 1.0>,',
            '  "manufacturer": "<manufacturer name or null>",',
            '  "specs": {',
            '    "<property_name>": "<property_value>"',
            '  }',
            "}",
            "Ensure 'specs' is an object mapping property names to string or numeric values. Do not wrap with explanation or markdown.",
        ])

        user_prompt = "\n".join(user_prompt_lines)
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]

        payload = {
            "model": active_model,
            "messages": messages,
            "format": "json",
            "options": {
                "temperature": 0.1,
                "num_predict": 300,
            },
            "stream": False,
        }

        try:
            resp = httpx.post(f"{self.base_url}/api/chat", json=payload, timeout=timeout)
            if resp.status_code == 400:
                payload.pop("format", None)
                resp = httpx.post(f"{self.base_url}/api/chat", json=payload, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            raw_content = data.get("message", {}).get("content", "")
            if not raw_content or not isinstance(raw_content, str):
                self.last_status = "empty_response"
                return None

            cleaned_content = raw_content.strip()
            if cleaned_content.startswith("```"):
                cleaned_content = re.sub(r"^```(?:json)?\s*", "", cleaned_content, flags=re.IGNORECASE)
                cleaned_content = re.sub(r"\s*```$", "", cleaned_content)
                cleaned_content = cleaned_content.strip()

            if not cleaned_content:
                self.last_status = "empty_response"
                return None

            start_idx = cleaned_content.find("{")
            end_idx = cleaned_content.rfind("}")
            if start_idx != -1 and end_idx != -1 and end_idx > start_idx:
                json_candidate = cleaned_content[start_idx : end_idx + 1]
            else:
                json_candidate = cleaned_content

            parsed = None
            try:
                parsed = json.loads(json_candidate)
            except Exception:
                parsed = self._try_repair_json(json_candidate)

            if isinstance(parsed, dict) and (isinstance(parsed.get("material_type"), str) or isinstance(parsed.get("specs"), dict)):
                self.last_status = "success"
                return self._normalize_parsed_response(parsed, clean_pn)

            self.last_status = "parse_error"
            return None
        except httpx.TimeoutException:
            logger.debug("Local text LLM extraction timed out after %.1fs", timeout)
            self.last_status = "timeout"
            return None
        except httpx.ConnectError:
            logger.debug("Local text LLM connection error")
            self.last_status = "connection_error"
            return None
        except Exception as e:
            logger.debug("Local text LLM extraction failed: %s", e)
            self.last_status = "error"
            return None

    def resolve_part_number(
        self,
        part_number: str,
        *,
        material_type_hint: str | None = None,
        context_hint: str | None = None,
        timeout: float = 35.0,
    ) -> dict[str, Any] | None:
        """Resolve an electronic component MPN using local Ollama text LLM when distributor APIs miss."""
        clean_pn = (part_number or "").strip()
        if not clean_pn or not self.is_available():
            return None

        active_model = self._resolve_text_model()
        system_prompt = (
            "You are a senior electronics component engineer. Identify the electronic component "
            "from its Manufacturer Part Number (MPN) and return ONLY a strict JSON object with "
            "part_number (exact MPN or null), material_type, confidence, manufacturer, and specs. "
            "Valid material_type codes: RES, CAP, IND, DIO, FET, TRA, ICR, ICS, MCU, AMP, ICC, ICM, "
            "ICL, ICD, ICB, OPT, TRI, SCR, CON, LED, CRY, SWT, REL, FUS, VAR, TER, FER, BUZ, ANT, "
            "BAH, ADP, DSP, TRF, POT, BİLİNMİYOR. "
            "STRICT ANTI-HALLUCINATION RULE: Never invent or guess specifications, never copy the MPN "
            "into 'package', and never output 'Deka' as manufacturer. If you are not certain of the exact "
            "real-world electronic component for this MPN, you MUST return "
            '{"material_type":"BİLİNMİYOR","confidence":0.0,"manufacturer":null,"specs":{}}.'
        )
        user_lines = [f"Manufacturer Part Number (MPN): {clean_pn}"]
        if material_type_hint and material_type_hint != "BİLİNMİYOR":
            user_lines.append(f"Material Type Hint: {material_type_hint}")
        if context_hint and context_hint.strip():
            user_lines.append(f"Partial Distributor Context:\n{context_hint.strip()[:1200]}")
        user_lines.append(
            "Return JSON schema:\n"
            '{"material_type":"<DEKA CODE>","confidence":0.9,"manufacturer":"<brand>",'
            '"specs":{"mounting":"SMD or TH","package":"<package>","size_inductor":null,"resistance_str":null,'
            '"capacitance_str":null,"inductance_str":null,"voltage":null,"current":null,"dcr":null,"isat":null,'
            '"rds_on":null,"esr":null,"tolerance":null,"wattage":null,"special_def":null,"type_diode":null,'
            '"fet_channel":null,"tra_type":null,"type_regulator":null,"regulator_voltage":null,'
            '"regulator_current":null,"pitch":null,"pin_number":null,"frequency_str":null}}'
        )

        payload: dict[str, Any] = {
            "model": active_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": "\n".join(user_lines)},
            ],
            "format": "json",
            "options": {"temperature": 0.05, "num_predict": 320},
            "stream": False,
        }
        try:
            resp = httpx.post(f"{self.base_url}/api/chat", json=payload, timeout=timeout)
            if resp.status_code == 400:
                payload.pop("format", None)
                resp = httpx.post(f"{self.base_url}/api/chat", json=payload, timeout=timeout)
            resp.raise_for_status()
            raw_content = resp.json().get("message", {}).get("content", "")
            if not raw_content or not isinstance(raw_content, str):
                self.last_status = "empty_response"
                return None
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_content.strip(), flags=re.I).strip()
            s_idx, e_idx = cleaned.find("{"), cleaned.rfind("}")
            cand = cleaned[s_idx : e_idx + 1] if (s_idx != -1 and e_idx > s_idx) else cleaned
            try:
                parsed = json.loads(cand)
            except Exception:
                parsed = self._try_repair_json(cand)
            if isinstance(parsed, dict) and (isinstance(parsed.get("material_type"), str) or isinstance(parsed.get("specs"), dict)):
                norm = self._normalize_parsed_response(parsed, clean_pn)
                norm_mat = str(norm.get("material_type") or "").strip().upper()
                norm_specs = norm.get("specs") or {}
                if norm.get("part_number") and not same_mpn(clean_pn, norm["part_number"]):
                    self.last_status = "unrecognized"
                    return None
                norm_conf = float(norm.get("confidence") or 0.0)
                # Reject unrecognized or blatantly hallucinated empty-value passive guesses
                if not norm_mat or norm_mat in ("BİLİNMİYOR", "BILINMIYOR", "UNKNOWN") or norm_conf < 0.5:
                    self.last_status = "unrecognized"
                    return None
                if not context_hint and (
                    (norm_mat == "RES" and not norm_specs.get("resistance_str"))
                    or (norm_mat == "CAP" and not norm_specs.get("capacitance_str"))
                    or (norm_mat == "IND" and not norm_specs.get("inductance_str"))
                ):
                    self.last_status = "unrecognized"
                    return None
                self.last_status = "success"
                return norm
            self.last_status = "parse_error"
            return None
        except httpx.TimeoutException:
            self.last_status = "timeout"
            return None
        except httpx.ConnectError:
            self.last_status = "connection_error"
            return None
        except Exception as e:
            logger.debug("Local Ollama MPN resolve failed for %s: %s", clean_pn, e)
            self.last_status = "error"
            return None

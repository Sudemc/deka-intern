"""
Smart PDF Page Selection & High-Speed Rendering using pypdfium2.
Renders target pages to base64 PNG images for Multimodal Vision LLM processing.
"""
from __future__ import annotations

import base64
import io
import logging
import re
from threading import Lock
from typing import Any

import pypdfium2 as pdfium

logger = logging.getLogger(__name__)

_PDFIUM_LOCK = Lock()
MAX_SCAN_PAGES = 50
MAX_RENDER_DIM = 2048.0


def select_target_pages(
    total_pages: int,
    page_texts: list[str],
    target_pn: str | None = None,
    max_pages: int = 2,
) -> list[int]:
    """Select up to max_pages 0-indexed page indices for visual inspection.

    Strategy:
    - Page 0 (cover/overview) is always included.
    - If target_pn is provided, find first page index i > 0 where clean PN
      or series token appears in page_texts[i].
    - If found, add i.
    - If not found and total_pages > 1, add page 1.
    - Cap result list at max_pages.
    """
    if total_pages <= 0 or max_pages <= 0:
        return []

    selected: list[int] = [0]
    if total_pages == 1 or max_pages == 1:
        return selected

    found_page: int | None = None
    if target_pn and target_pn.strip():
        pn_clean = target_pn.strip().lower()
        search_tokens: list[str] = [pn_clean]

        # Suffix removal (parentheses / brackets e.g. packaging)
        no_suffix = re.sub(r"[\(\[].*?[\)\]]", "", target_pn).strip().lower()
        if no_suffix and no_suffix not in search_tokens:
            search_tokens.append(no_suffix)

        # Common packaging / tape-reel suffixes
        suffix_clean = re.sub(r"([-_/#+](?:tr|reel|tape|t|nd|pbf))+$", "", pn_clean, flags=re.IGNORECASE).strip()
        if suffix_clean and suffix_clean not in search_tokens:
            search_tokens.append(suffix_clean)

        # Prefix before last dash/hyphen
        if "-" in pn_clean:
            prefix = pn_clean.rsplit("-", 1)[0]
            if len(prefix) >= 3 and prefix not in search_tokens:
                search_tokens.append(prefix)

        # First alphanumeric token before delimiter (e.g. series prefix like DG8HS)
        delim_parts = [p for p in re.split(r"[-_/#+\s]+", pn_clean) if p]
        if delim_parts and len(re.sub(r"[^a-z0-9]", "", delim_parts[0])) >= 4 and delim_parts[0] not in search_tokens:
            search_tokens.append(delim_parts[0])

        for token in search_tokens:
            for idx in range(1, total_pages):
                text = page_texts[idx] if idx < len(page_texts) else ""
                if len(token) < 5:
                    matched = bool(re.search(rf"\b{re.escape(token)}\b", text, re.IGNORECASE))
                else:
                    matched = token in text.lower()
                if matched:
                    found_page = idx
                    break
            if found_page is not None:
                break

    if found_page is not None:
        selected.append(found_page)
    elif total_pages > 1:
        spec_keywords = (
            "ordering information",
            "part numbering",
            "electrical characteristics",
            "mechanical dimensions",
            "dimension table",
            "recommended land pattern",
            "pin configuration",
        )
        best_spec_page: int | None = None
        best_score = 0
        for idx in range(1, total_pages):
            p_text = (page_texts[idx] if idx < len(page_texts) else "").lower()
            score = sum(1 for kw in spec_keywords if kw in p_text)
            if score > best_score:
                best_score = score
                best_spec_page = idx
        selected.append(best_spec_page if best_spec_page is not None else 1)

    # If max_pages allows more and we have remaining pages, fill sequentially
    if len(selected) < max_pages:
        for idx in range(1, total_pages):
            if idx not in selected:
                selected.append(idx)
            if len(selected) >= max_pages:
                break

    return selected[:max_pages]


def select_and_render_pages(
    pdf_bytes: bytes,
    target_pn: str | None = None,
    max_pages: int = 2,
    scale: float = 2.0,
) -> list[dict[str, Any]]:
    """Render selected pages of a PDF to base64 PNG images safely (thread-locked, OOM-bounded).

    Args:
        pdf_bytes: Raw PDF content as bytes.
        target_pn: Target manufacturer part number to look for in pages.
        max_pages: Maximum number of pages to render (default: 2).
        scale: Resolution scale factor, clamped to [0.5, 4.0] (default: 2.0).

    Returns:
        List of dicts with keys:
            - page_number: int (1-indexed)
            - base64_png: str (base64-encoded PNG image data)
            - width: int (pixel width of rendered image)
            - height: int (pixel height of rendered image)
    """
    if not pdf_bytes or max_pages <= 0:
        return []

    clamped_scale = max(0.5, min(float(scale or 2.0), 4.0))
    rendered_pages: list[dict[str, Any]] = []

    with _PDFIUM_LOCK:
        try:
            doc = pdfium.PdfDocument(pdf_bytes)
        except Exception as exc:
            logger.warning("Failed to open PDF with pypdfium2: %s", exc)
            return []

        try:
            total_pages = len(doc)
            if total_pages == 0:
                return []

            scan_limit = min(total_pages, MAX_SCAN_PAGES)
            page_texts: list[str] = []
            for i in range(scan_limit):
                page = None
                textpage = None
                try:
                    page = doc[i]
                    textpage = page.get_textpage()
                    page_texts.append(textpage.get_text_range() or "")
                except Exception as e:
                    logger.debug("Failed to extract text from page %d: %s", i, e)
                    page_texts.append("")
                finally:
                    if textpage is not None:
                        try:
                            textpage.close()
                        except Exception:
                            pass
                    if page is not None:
                        try:
                            page.close()
                        except Exception:
                            pass

            target_indices = select_target_pages(
                total_pages=scan_limit,
                page_texts=page_texts,
                target_pn=target_pn,
                max_pages=max_pages,
            )

            for page_idx in target_indices:
                page = None
                bitmap = None
                try:
                    page = doc[page_idx]
                    w_pt, h_pt = page.get_size()
                    max_dim = max(float(w_pt or 1.0), float(h_pt or 1.0), 1.0)
                    effective_scale = min(clamped_scale, MAX_RENDER_DIM / max_dim)
                    effective_scale = max(0.25, effective_scale)
                    bitmap = page.render(scale=effective_scale)
                    pil_img = bitmap.to_pil()
                    img_buf = io.BytesIO()
                    pil_img.save(img_buf, format="PNG")
                    b64_str = base64.b64encode(img_buf.getvalue()).decode("utf-8")

                    rendered_pages.append({
                        "page_number": page_idx + 1,  # 1-indexed
                        "base64_png": b64_str,
                        "width": pil_img.width,
                        "height": pil_img.height,
                    })
                except Exception as e:
                    logger.warning("Failed to render page %d: %s", page_idx, e)
                finally:
                    if bitmap is not None:
                        try:
                            bitmap.close()
                        except Exception:
                            pass
                    if page is not None:
                        try:
                            page.close()
                        except Exception:
                            pass
        finally:
            try:
                doc.close()
            except Exception:
                pass

    return rendered_pages

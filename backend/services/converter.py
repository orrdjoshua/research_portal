from __future__ import annotations

import io
import logging
import mimetypes
from pathlib import Path
from typing import Dict, Optional, Tuple

from .paginator import build_pdf_page_index_from_segments, build_derived_page_index_from_markdown

logger = logging.getLogger("converter")


def _infer_mime(mime_type: Optional[str], filename: Optional[str]) -> Optional[str]:
    if mime_type:
        return mime_type
    if filename:
        guessed, _ = mimetypes.guess_type(filename, strict=False)
        return guessed
    return None


def _ext_of(filename: Optional[str]) -> Optional[str]:
    try:
        if not filename:
            return None
        ext = Path(filename).suffix.lower().lstrip(".")
        return ext or None
    except Exception:
        return None


def convert_to_markdown(data: bytes, mime_type: Optional[str], filename: Optional[str]) -> Tuple[str, Dict]:
    """
    Return (markdown_text, meta) where meta includes:
      {
        "source": "pdf|html|docx|text|markdown|binary",
        "strategy": "pdfplumber|pypdf|markdownify|plain|passthrough|python-docx",
        "original_ext": "pdf|html|docx|txt|md|...",
        "converted_ext": "md|txt",
        "page_count": int?,
        "mime_inferred": "text/markdown|text/plain|application/pdf|...",
        "pages"?: {
          "count": int,
          "mode": "pdf|derived|none",
          "ranges": [ { "page": 1, "start": 0, "end": 1234 }, ... ],
          "marker": "## Page " | ""
        }
      }
    """
    mt = (_infer_mime(mime_type, filename) or "application/octet-stream").lower()
    original_ext = _ext_of(filename)
    meta: Dict = {"source": "binary", "strategy": "plain", "original_ext": original_ext, "converted_ext": "txt", "mime_inferred": mt}

    # Markdown passthrough (derive pages)
    if mt.startswith("text/markdown") or (original_ext == "md"):
        try:
            markdown = data.decode("utf-8", "replace")
        except Exception:
            markdown = data.decode("utf-8", "replace")
        meta["source"] = "markdown"
        meta["strategy"] = "passthrough"
        meta["converted_ext"] = "md"
        pages_index = build_derived_page_index_from_markdown(markdown)
        if pages_index.get("count", 0) > 0:
            meta["pages"] = pages_index
            meta["page_count"] = pages_index.get("count")
            logger.info("convert.page_index.computed %s", {"mode": "derived", "count": pages_index.get("count", 0), "strategy": "markdown"})
        return markdown, meta

    # Plain text → treat as markdown-lite (derive pages via char windows)
    if mt.startswith("text/plain") or (original_ext == "txt"):
        text = data.decode("utf-8", "replace")
        meta["source"] = "text"
        meta["strategy"] = "plain"
        meta["converted_ext"] = "txt"
        pages_index = build_derived_page_index_from_markdown(text)
        if pages_index.get("count", 0) > 0:
            meta["pages"] = pages_index
            meta["page_count"] = pages_index.get("count")
            logger.info("convert.page_index.computed %s", {"mode": "derived", "count": pages_index.get("count", 0), "strategy": "plain-text"})
        return text, meta

    # HTML → Markdown (derive pages)
    if mt in {"text/html", "application/xhtml+xml"} or (original_ext in {"html", "htm", "xhtml"}):
        try:
            from bs4 import BeautifulSoup  # type: ignore
            from markdownify import markdownify as md  # type: ignore

            html = data.decode("utf-8", "replace")
            soup = BeautifulSoup(html, "html.parser")
            title = soup.title.string.strip() if soup.title and soup.title.string else None
            markdown = md(html, heading_style="ATX", bullets="*", strip=["script", "style", "noscript"])
            if title:
                markdown = f"# {title}\n\n{markdown}"
            meta["source"] = "html"
            meta["strategy"] = "markdownify"
            meta["converted_ext"] = "md"
            pages_index = build_derived_page_index_from_markdown(markdown)
            if pages_index.get("count", 0) > 0:
                meta["pages"] = pages_index
                meta["page_count"] = pages_index.get("count")
                logger.info("convert.page_index.computed %s", {"mode": "derived", "count": pages_index.get("count", 0), "strategy": "markdownify"})
            return markdown, meta
        except Exception:
            # Fallback to plain decode (no derived pages for error path)
            meta["source"] = "html"
            meta["strategy"] = "plain"
            meta["converted_ext"] = "txt"
            return data.decode("utf-8", "replace"), meta

    # PDF → Markdown + pages index
    if mt == "application/pdf" or (original_ext == "pdf"):
        marker = "## Page "
        joiner = "\n\n"

        # Try pdfplumber first
        try:
            try:
                import pdfplumber  # type: ignore
                with pdfplumber.open(io.BytesIO(data)) as pdf:
                    segments = []
                    for i, page in enumerate(pdf.pages, start=1):
                        txt = page.extract_text(x_tolerance=1.5, y_tolerance=2.0, layout=True) or ""
                        segments.append(f"{marker}{i}\n\n{txt.rstrip()}")
                    markdown, pages_index = build_pdf_page_index_from_segments(segments, joiner=joiner, marker=marker)
                    meta["page_count"] = len(pdf.pages)
                    meta["source"] = "pdf"
                    meta["strategy"] = "pdfplumber"
                    meta["converted_ext"] = "md"
                    meta["pages"] = pages_index
                    logger.info("convert.page_index.computed %s", {"mode": "pdf", "count": pages_index.get("count", 0), "strategy": "pdfplumber"})
                    return markdown.strip(), meta
            except Exception:
                from pypdf import PdfReader  # type: ignore

                reader = PdfReader(io.BytesIO(data))
                segments = []
                for i, page in enumerate(reader.pages, start=1):
                    txt = page.extract_text() or ""
                    segments.append(f"{marker}{i}\n\n{txt.rstrip()}")
                markdown, pages_index = build_pdf_page_index_from_segments(segments, joiner=joiner, marker=marker)
                meta["page_count"] = len(segments)
                meta["source"] = "pdf"
                meta["strategy"] = "pypdf"
                meta["converted_ext"] = "md"
                meta["pages"] = pages_index
                logger.info("convert.page_index.computed %s", {"mode": "pdf", "count": pages_index.get("count", 0), "strategy": "pypdf"})
                return markdown.strip(), meta
        except Exception:
            # Fallback to plain decode if libraries fail in unexpected ways
            meta["source"] = "pdf"
            meta["strategy"] = "plain"
            meta["converted_ext"] = "txt"
            return data.decode("utf-8", "replace"), meta

    # DOCX → Markdown-lite (derive pages)
    if mt in {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"} or (original_ext == "docx"):
        try:
            from docx import Document  # type: ignore

            doc = Document(io.BytesIO(data))
            paras = []
            for p in doc.paragraphs:
                text = p.text or ""
                if text.strip():
                    paras.append(text)
            markdown = "\n\n".join(paras).strip()
            meta["source"] = "docx"
            meta["strategy"] = "python-docx"
            meta["converted_ext"] = "md"
            pages_index = build_derived_page_index_from_markdown(markdown)
            if pages_index.get("count", 0) > 0:
                meta["pages"] = pages_index
                meta["page_count"] = pages_index.get("count")
                logger.info("convert.page_index.computed %s", {"mode": "derived", "count": pages_index.get("count", 0), "strategy": "python-docx"})
            return markdown, meta
        except Exception:
            meta["source"] = "docx"
            meta["strategy"] = "plain"
            meta["converted_ext"] = "txt"
            return data.decode("utf-8", "replace"), meta

    # Default: decode as UTF-8 (best effort, no pages)
    meta["source"] = "binary"
    meta["strategy"] = "plain"
    meta["converted_ext"] = "txt"
    return data.decode("utf-8", "replace"), meta

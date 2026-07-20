from __future__ import annotations

import io
import mimetypes
from pathlib import Path
from typing import Dict, Optional, Tuple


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
        "strategy": "pdfplumber|pypdf|markdownify|plain|passthrough",
        "original_ext": "pdf|html|docx|txt|md|...",
        "converted_ext": "md|txt",
        "page_count": int?,
        "mime_inferred": "text/markdown|text/plain|application/pdf|..."
      }
    """
    mt = (_infer_mime(mime_type, filename) or "application/octet-stream").lower()
    original_ext = _ext_of(filename)
    meta: Dict = {"source": "binary", "strategy": "plain", "original_ext": original_ext, "converted_ext": "txt", "mime_inferred": mt}

    # Markdown passthrough
    if mt.startswith("text/markdown") or (original_ext == "md"):
        try:
            meta["source"] = "markdown"
            meta["strategy"] = "passthrough"
            meta["converted_ext"] = "md"
            return data.decode("utf-8", "replace"), meta
        except Exception:
            meta["source"] = "markdown"
            meta["strategy"] = "passthrough"
            meta["converted_ext"] = "md"
            return data.decode("utf-8", "replace"), meta

    # Plain text → treat as markdown-lite
    if mt.startswith("text/plain") or (original_ext == "txt"):
        meta["source"] = "text"
        meta["strategy"] = "plain"
        meta["converted_ext"] = "txt"
        return data.decode("utf-8", "replace"), meta

    # HTML → Markdown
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
            return markdown, meta
        except Exception:
            # Fallback to plain
            meta["source"] = "html"
            meta["strategy"] = "plain"
            meta["converted_ext"] = "txt"
            return data.decode("utf-8", "replace"), meta

    # PDF → Markdown
    if mt == "application/pdf" or (original_ext == "pdf"):
        try:
            try:
                import pdfplumber  # type: ignore
                with pdfplumber.open(io.BytesIO(data)) as pdf:
                    pages = []
                    for i, page in enumerate(pdf.pages, start=1):
                        txt = page.extract_text(x_tolerance=1.5, y_tolerance=2.0, layout=True) or ""
                        pages.append(f"## Page {i}\n\n{txt.rstrip()}")
                    markdown = "\n\n".join(pages).strip()
                    meta["page_count"] = len(pdf.pages)
                    meta["source"] = "pdf"
                    meta["strategy"] = "pdfplumber"
                    meta["converted_ext"] = "md"
                    return markdown, meta
            except Exception:
                from pypdf import PdfReader  # type: ignore

                reader = PdfReader(io.BytesIO(data))
                pages = []
                for i, page in enumerate(reader.pages, start=1):
                    txt = page.extract_text() or ""
                    pages.append(f"## Page {i}\n\n{txt.rstrip()}")
                markdown = "\n\n".join(pages).strip()
                meta["page_count"] = len(pages)
                meta["source"] = "pdf"
                meta["strategy"] = "pypdf"
                meta["converted_ext"] = "md"
                return markdown, meta
        except Exception:
            meta["source"] = "pdf"
            meta["strategy"] = "plain"
            meta["converted_ext"] = "txt"
            return data.decode("utf-8", "replace"), meta

    # DOCX → Markdown-lite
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
            return markdown, meta
        except Exception:
            meta["source"] = "docx"
            meta["strategy"] = "plain"
            meta["converted_ext"] = "txt"
            return data.decode("utf-8", "replace"), meta

    # Default: decode as UTF-8 (best effort)
    meta["source"] = "binary"
    meta["strategy"] = "plain"
    meta["converted_ext"] = "txt"
    return data.decode("utf-8", "replace"), meta
    

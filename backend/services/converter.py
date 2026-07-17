from __future__ import annotations

import io
import mimetypes
from typing import Dict, Optional, Tuple

def _infer_mime(mime_type: Optional[str], filename: Optional[str]) -> Optional[str]:
    if mime_type:
        return mime_type
    if filename:
        guessed, _ = mimetypes.guess_type(filename, strict=False)
        return guessed
    return None


def convert_to_markdown(data: bytes, mime_type: Optional[str], filename: Optional[str]) -> Tuple[str, Dict]:
    """
    Return (markdown_text, meta).
    meta includes keys like: {"source": "...", "page_count": int?}
    """
    mt = (_infer_mime(mime_type, filename) or "application/octet-stream").lower()
    meta: Dict = {"source": mt}

    # Text/Markdown direct decode
    if mt.startswith("text/markdown"):
        try:
            return data.decode("utf-8", "replace"), meta
        except Exception:
            return data.decode("utf-8", "replace"), meta  # still return decoded

    if mt.startswith("text/plain"):
        return data.decode("utf-8", "replace"), meta

    # HTML → Markdown
    if mt in {"text/html", "application/xhtml+xml"} or (filename or "").lower().endswith((".html", ".htm", ".xhtml")):
        try:
            from bs4 import BeautifulSoup  # type: ignore
            from markdownify import markdownify as md  # type: ignore

            html = data.decode("utf-8", "replace")
            soup = BeautifulSoup(html, "html.parser")
            title = soup.title.string.strip() if soup.title and soup.title.string else None
            markdown = md(
                html,
                heading_style="ATX",
                bullets="*",
                strip=["script", "style", "noscript"],
            )
            if title:
                markdown = f"# {title}\n\n{markdown}"
            meta["source"] = "html"
            return markdown, meta
        except Exception:
            # Fallback to plain text if HTML conversion libs fail
            return data.decode("utf-8", "replace"), meta

    # PDF → Markdown-ish (prefer pdfplumber if present for better layout fidelity)
    if mt == "application/pdf" or (filename or "").lower().endswith(".pdf"):
        try:
            try:
                import pdfplumber  # type: ignore
                with pdfplumber.open(io.BytesIO(data)) as pdf:
                    pages = []
                    for i, page in enumerate(pdf.pages, start=1):
                        # layout=True keeps approximate line breaks; tolerances tune adjacency
                        txt = page.extract_text(x_tolerance=1.5, y_tolerance=2.0, layout=True) or ""
                        # Preserve line endings; avoid stripping leading whitespace that might be meaningful
                        pages.append(f"## Page {i}\n\n{txt.rstrip()}")
                    markdown = "\n\n".join(pages).strip()
                    meta["page_count"] = len(pdf.pages)
                    meta["source"] = "pdf"
                    return markdown, meta
            except Exception:
                # Fall back to PyPDF
                from pypdf import PdfReader  # type: ignore

                reader = PdfReader(io.BytesIO(data))
                pages = []
                for i, page in enumerate(reader.pages, start=1):
                    txt = page.extract_text() or ""
                    # Keep internal newlines; only rstrip to avoid tail-only whitespace
                    pages.append(f"## Page {i}\n\n{txt.rstrip()}")
                markdown = "\n\n".join(pages).strip()
                meta["page_count"] = len(pages)
                meta["source"] = "pdf"
                return markdown, meta
        except Exception:
            # Fallback decode (binary → printable)
            return data.decode("utf-8", "replace"), meta

    # DOCX → Markdown-lite
    if mt in {"application/vnd.openxmlformats-officedocument.wordprocessingml.document"} or (filename or "").lower().endswith(".docx"):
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
            return markdown, meta
        except Exception:
            return data.decode("utf-8", "replace"), meta

    # Default: decode as UTF-8 (best effort)
    return data.decode("utf-8", "replace"), meta

from __future__ import annotations

from typing import Dict, List, Tuple


def build_pdf_page_index_from_segments(
    segments: List[str],
    *,
    joiner: str = "\n\n",
    marker: str = "## Page "
) -> Tuple[str, Dict]:
    """
    Build a unified markdown string and a pages index from per-page markdown segments.

    Returns:
      combined_markdown, {
        "count": N,
        "mode": "pdf",
        "ranges": [ { "page": 1, "start": 0, "end": 1234 }, ... ],
        "marker": "## Page "
      }

    Notes:
    - Offsets are character offsets into the combined_markdown string.
    - Each segment is presumed to already include its page heading (e.g., '## Page i\\n\\n...').
    - joiner is inserted between segments.
    """
    combined = ""
    ranges: List[Dict] = []

    for i, seg in enumerate(segments, start=1):
        if i > 1:
            combined += joiner
        start = len(combined)
        combined += seg
        end = len(combined)
        ranges.append({"page": i, "start": start, "end": end})

    pages_index: Dict = {
        "count": len(segments),
        "mode": "pdf",
        "ranges": ranges,
        "marker": marker,
    }
    return combined, pages_index

from __future__ import annotations

import re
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


def build_derived_page_index_from_markdown(
    md: str,
    *,
    target_chars: int = 4000,
    min_chars: int = 2000,
    max_chars: int = 6000
) -> Dict:
    """
    Compute a derived page index over a Markdown string.

    Strategy:
      - Prefer splitting at ATX headings (#..######) while packing sections
        to stay between [min_chars, max_chars], aiming for target_chars.
      - If headings are sparse or absent, fall back to fixed char windows.

    Returns:
      { "count": N, "mode": "derived", "ranges": [ {page,start,end}, ... ], "marker": "" }

    Notes:
      - Offsets are character offsets into the original md string.
      - marker is empty (PDF-only marker is '## Page ').
    """
    n = len(md or "")
    if n == 0:
        return {"count": 0, "mode": "derived", "ranges": [], "marker": ""}

    # Find ATX headings (up to 3 leading spaces allowed)
    heads = [m.start() for m in re.finditer(r"(?m)^(?: {0,3})(?:#{1,6})\s+\S", md)]

    def _char_windows() -> Dict:
        ranges: List[Dict] = []
        start = 0
        page = 1
        while start < n:
            end = min(n, start + target_chars)
            ranges.append({"page": page, "start": start, "end": end})
            start = end
            page += 1
        return {"count": len(ranges), "mode": "derived", "ranges": ranges, "marker": ""}

    # Headings too sparse or doc too small: fallback to fixed windows
    if len(heads) < 3 or n <= int(target_chars * 1.25):
        return _char_windows()

    # Build section boundaries from headings; include 0 and EOF
    ranges: List[Dict] = []
    points = [0] + heads + [n]
    sections: List[tuple[int, int]] = []
    for i in range(1, len(points)):
        s = points[i]
        e = points[i + 1] if i + 1 < len(points) else n
        if s < e:
            sections.append((s, e))

    cur_start = 0
    cur_len = 0
    page = 1
    cursor = 0
    while cursor < len(sections):
        s, e = sections[cursor]
        if cur_len == 0:
            cur_start = s
            cur_len = e - s
            cursor += 1
            if cur_len > max_chars:
                # Hard-cut overly large section
                end = min(n, cur_start + max_chars)
                ranges.append({"page": page, "start": cur_start, "end": end})
                page += 1
                cur_len = 0
                # Skip any sections that start before our cut
                while cursor < len(sections) and sections[cursor][0] < end:
                    cursor += 1
            continue

        next_len = cur_len + (e - s)
        if next_len <= max_chars or cur_len < min_chars:
            cur_len = next_len
            cursor += 1
            continue

        # Close current page
        end = cur_start + cur_len
        ranges.append({"page": page, "start": cur_start, "end": end})
        page += 1
        cur_len = 0
        # Start a new page from current section (no cursor advance here)

    if cur_len > 0:
        end = cur_start + cur_len
        ranges.append({"page": page, "start": cur_start, "end": end})

    # Sanitize and re-number sequentially
    cleaned: List[Dict] = []
    last_end = 0
    for i, r in enumerate(ranges, start=1):
        s = max(0, min(n, int(r["start"])))
        e = max(s, min(n, int(r["end"])))
        if s < last_end:
            s = last_end
        cleaned.append({"page": i, "start": s, "end": e})
        last_end = e

    return {"count": len(cleaned), "mode": "derived", "ranges": cleaned, "marker": ""}

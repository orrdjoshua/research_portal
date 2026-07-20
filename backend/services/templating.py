from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Dict

from fastapi.templating import Jinja2Templates
from jinja2 import StrictUndefined, meta


_TEMPLATES: Jinja2Templates | None = None


def _human_bytes(n: Any) -> str:
    """
    Convert a byte count into a human-readable string.
    Example: 1536 -> '1.5 KB', 512 -> '512 B'
    """
    try:
        f = float(n or 0)
        units = ["B", "KB", "MB", "GB", "TB"]
        i = 0
        while f >= 1024.0 and i < len(units) - 1:
            f /= 1024.0
            i += 1
        return f"{f:.1f} {units[i]}" if i > 0 else f"{int(f)} {units[i]}"
    except Exception:
        return "0 B"


def _short_checksum(s: Any) -> str:
    """
    Return a short checksum form: first 12 chars + ellipsis, or empty if None.
    """
    try:
        s = str(s or "")
        return (s[:12] + "…") if s else ""
    except Exception:
        return ""


def get_templates() -> Jinja2Templates:
    """
    Lazily construct and return the shared Jinja2Templates instance.

    - Uses StrictUndefined so missing variables cause immediate template errors (fail loudly).
    - Registers small filters (human_bytes, short_checksum).
    - Loads from chung_mung/templates.
    """
    global _TEMPLATES
    if _TEMPLATES is None:
        project_root = Path(__file__).resolve().parents[2]
        templates_dir = project_root / "templates"
        _TEMPLATES = Jinja2Templates(directory=str(templates_dir))
        # Fail loudly on missing variables referenced by a template.
        _TEMPLATES.env.undefined = StrictUndefined
        # Helpful filters
        _TEMPLATES.env.filters["human_bytes"] = _human_bytes
        _TEMPLATES.env.filters["short_checksum"] = _short_checksum
    return _TEMPLATES


def render_to_string(template_name: str, context: Dict[str, Any]) -> str:
    """
    Render a template to a string with developer-friendly behavior:

    - Logs any 'unused' context keys not referenced by the template (best-effort).
    - Raises on missing variables (StrictUndefined).
    - Returns the rendered HTML fragment.
    """
    templates = get_templates()

    # Best-effort introspection of referenced variables
    try:
        source, filename, _ = templates.env.loader.get_source(templates.env, template_name)
        ast = templates.env.parse(source)
        referenced = set(meta.find_undeclared_variables(ast))
        extras = set(context.keys()) - referenced - {"request"}
        if extras:
            logging.info(
                "template.unused_keys %s",
                json.dumps({"template": template_name, "unused_keys": sorted(extras)})
            )
    except Exception:
        # Introspection is best-effort; do not block rendering
        pass

    tmpl = templates.env.get_template(template_name)
    return tmpl.render(**context)

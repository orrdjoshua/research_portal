from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from .scratchpad import SCRATCH_ROOT

logger = logging.getLogger(__name__)


def _dir_last_access(sid_dir: Path) -> Optional[datetime]:
    man = sid_dir / "manifest.json"
    try:
        if man.exists():
            ts = datetime.fromtimestamp(man.stat().st_mtime, tz=timezone.utc)
            return ts
    except Exception:
        pass
    # Fallback to dir mtime
    try:
        return datetime.fromtimestamp(sid_dir.stat().st_mtime, tz=timezone.utc)
    except Exception:
        return None


def _is_stale(sid_dir: Path, cutoff: datetime) -> bool:
    ts = _dir_last_access(sid_dir)
    if ts is None:
        return True
    return ts < cutoff


def _safe_rm_tree(p: Path) -> None:
    try:
        if not p.exists():
            return
        for node in sorted(p.rglob("*"), reverse=True):
            try:
                node.unlink()
            except IsADirectoryError:
                try:
                    node.rmdir()
                except Exception:
                    pass
        try:
            p.rmdir()
        except Exception:
            pass
    except Exception:
        pass


async def _gc_loop(ttl_hours: int, sweep_sec: int) -> None:
    ttl = timedelta(hours=max(1, int(ttl_hours)))
    sweep = max(60, int(sweep_sec))
    while True:
        try:
            cutoff = datetime.now(timezone.utc) - ttl
            root = SCRATCH_ROOT
            removed = 0
            if root.exists():
                for sid_dir in root.iterdir():
                    if not sid_dir.is_dir():
                        continue
                    if _is_stale(sid_dir, cutoff):
                        _safe_rm_tree(sid_dir)
                        removed += 1
                if removed:
                    logger.info("scratchpad.gc %s", {"removed": removed, "ttl_hours": ttl_hours})
        except Exception as e:
            logger.error("scratchpad.gc.error %s", {"error": e.__class__.__name__})
        await asyncio.sleep(sweep)


def start_scratchpad_ttl_gc(ttl_hours: int, sweep_sec: int) -> asyncio.Task:
    loop = asyncio.get_event_loop()
    return loop.create_task(_gc_loop(ttl_hours=ttl_hours, sweep_sec=sweep_sec))

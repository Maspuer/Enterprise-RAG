"""Publish only complete trace files; callers bound waiting time."""
from pathlib import Path
from backend.services.execution import check_deadline


def write_trace(directory, trace_id, content, *, deadline=None, cancelled=None):
    check_deadline(deadline, cancelled)
    root = Path(directory)
    root.mkdir(parents=True, exist_ok=True)
    temporary = root / f"{trace_id}.tmp"
    try:
        check_deadline(deadline, cancelled)
        temporary.write_text(content, encoding="utf-8")
        check_deadline(deadline, cancelled)
        temporary.replace(root / f"{trace_id}.json")
    finally:
        temporary.unlink(missing_ok=True)

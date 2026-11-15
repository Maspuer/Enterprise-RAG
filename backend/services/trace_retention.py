"""Manual retention for published traces. No model or configuration imports."""
from dataclasses import dataclass
import math
import os
from pathlib import Path
import re
import stat
import time


TRACE_NAME = re.compile(r"[0-9a-f]{32}\.json\Z")


def _plain(info):
    return not (stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & 0x400)


def _root(directory):
    root = Path(os.path.abspath(directory))
    # Reject symlinks and Windows junctions, including ancestor directories.
    for path in (*reversed(root.parents), root):
        info = path.lstat()
        if not _plain(info) or not stat.S_ISDIR(info.st_mode):
            raise ValueError("Trace directory must contain only ordinary directories")
    return root


def _signature(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


@dataclass(frozen=True)
class Candidate:
    name: str
    signature: tuple


@dataclass(frozen=True)
class RetentionPlan:
    root: Path
    root_identity: tuple
    cutoff: float
    candidates: tuple[Candidate, ...]

    def preview(self):
        return {"directory": str(self.root), "cutoff_unix": self.cutoff,
                "candidate_count": len(self.candidates),
                "candidate_bytes": sum(item.signature[2] for item in self.candidates),
                "files": [item.name for item in self.candidates]}


def preview_retention(directory, keep_days=30, *, now=None):
    """Select regular top-level trace files with mtime strictly before cutoff."""
    if isinstance(keep_days, bool) or not isinstance(keep_days, (int, float)) or not math.isfinite(keep_days) or keep_days <= 0:
        raise ValueError("keep_days must be finite and positive")
    now = time.time() if now is None else now
    if not math.isfinite(now):
        raise ValueError("now must be finite")
    cutoff = now - keep_days * 86400
    if not math.isfinite(cutoff):
        raise ValueError("Retention cutoff must be finite")
    root = _root(directory)
    identity = _signature(root.lstat())[:2]
    candidates = []
    for path in sorted(root.iterdir()):
        if not TRACE_NAME.fullmatch(path.name):
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue  # Another cleaner may have removed the file.
        if _plain(info) and stat.S_ISREG(info.st_mode) and info.st_mtime < cutoff:
            candidates.append(Candidate(path.name, _signature(info)))
    return RetentionPlan(root, identity, cutoff, tuple(candidates))


def apply_retention(plan):
    """Recheck each previewed file; never expand the selection during deletion.

    This is not an atomic filesystem transaction. Use a trusted directory;
    concurrent hostile replacement between lstat and unlink is not supported.
    """
    results = {"deleted": [], "skipped": [], "errors": []}
    for item in plan.candidates:
        # Check before every unlink, not just once at the start of the batch.
        root = _root(plan.root)
        if _signature(root.lstat())[:2] != plan.root_identity:
            raise ValueError("Trace directory changed since preview")
        if not TRACE_NAME.fullmatch(item.name):
            raise ValueError("Invalid trace filename")
        path = root / item.name
        try:
            info = path.lstat()
            if not (_plain(info) and stat.S_ISREG(info.st_mode)
                    and _signature(info) == item.signature and info.st_mtime < plan.cutoff):
                results["skipped"].append(item.name)
                continue
            path.unlink()
            results["deleted"].append(item.name)
        except FileNotFoundError:
            results["skipped"].append(item.name)
        except OSError as exc:
            results["errors"].append({"file": item.name, "type": type(exc).__name__})
    return results

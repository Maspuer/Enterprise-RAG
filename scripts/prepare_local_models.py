"""Verify pinned BAAI files; only --download permits official Hub downloads.

Does not load project configuration, credentials, ML models or business data.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import stat
from uuid import uuid4

MANIFEST = Path(__file__).resolve().parents[1] / "backend/eval/local_models.json"


def no_links(path):
    path = Path(os.path.abspath(path))
    for part in (path, *path.parents):
        if part.exists() or part.is_symlink():
            info = part.lstat()
            if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400:
                raise ValueError("Linked model path")
    return path


def model_directory(root, spec):
    return no_links(Path(root) / spec["repo_id"].replace("/", "--") / spec["revision"])


def download_directory(directory):
    # Hub 1.x appends a UUID after its own long-path check. A 254-char
    # incomplete path can consequently become 263 chars on Windows.
    value = str(directory)
    if os.name == "nt" and not value.startswith("\\\\?\\"):
        return "\\\\?\\UNC\\" + value[2:] if value.startswith("\\\\") else "\\\\?\\" + value
    return value


def check_file(path, expected):
    path = no_links(path)
    if not path.exists():
        return {"status": "missing"}
    size, algorithm, digest = expected
    if not path.is_file() or path.stat().st_size != size:
        return {"status": "mismatch"}
    upstream = hashlib.sha256() if algorithm == "sha256" else hashlib.sha1()
    if algorithm == "git_blob":
        upstream.update(f"blob {size}\0".encode())
    elif algorithm != "sha256":
        raise ValueError("Unsupported digest")
    sha256 = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            upstream.update(block)
            sha256.update(block)
    return {"status": "verified" if upstream.hexdigest() == digest else "mismatch",
            "sha256": sha256.hexdigest(), "size": size}


def check_tree(directory, filenames):
    if not directory.exists():
        return
    for parent, dirs, files in os.walk(directory, followlinks=False):
        for name in [*dirs, *files]:
            path = no_links(Path(parent) / name)
            relative = path.relative_to(directory).as_posix()
            if path.is_file() and not relative.startswith(".cache/") and relative not in filenames:
                # An extra safetensors/config file could change what the loader
                # selects even though all pinned files remain intact.
                raise ValueError("Unexpected model file")


def prepare(root, *, download=False):
    manifest_bytes = MANIFEST.read_bytes()
    manifest = json.loads(manifest_bytes)
    report = {"kind": "local_model_files", "schema_version": 1, "run_id": uuid4().hex,
              "created_at": datetime.now(timezone.utc).isoformat(),
              "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
              "endpoint": manifest["endpoint"], "download_requested": download,
              "status": "verified", "models": {}}
    for role, spec in manifest["models"].items():
        directory = model_directory(root, spec)
        check_tree(directory, spec["files"])
        row = {"repo_id": spec["repo_id"], "revision": spec["revision"], "files": {}}
        report["models"][role] = row
        for filename, expected in spec["files"].items():
            target = directory / filename
            result = check_file(target, expected)
            if download and result["status"] == "missing":
                try:
                    from huggingface_hub import hf_hub_download
                    # Explicit public origin and no implicit credential use. Do not
                    # import backend.config, which has a different default endpoint.
                    hf_hub_download(repo_id=spec["repo_id"], filename=filename,
                                    revision=spec["revision"], endpoint=manifest["endpoint"],
                                    local_dir=download_directory(directory), token=False)
                    result = check_file(target, expected)
                except Exception as exc:
                    import traceback
                    result = {"status": "download_error", "error_type": type(exc).__name__,
                              "error_frames": [frame.name for frame in traceback.extract_tb(exc.__traceback__)]}
            row["files"][filename] = result
            if result["status"] != "verified":
                report["status"] = "incomplete"
                # Stop network attempts on first failure, keeping existing files.
                # Hub controls its temporary files; resume is not guaranteed.
                # Never replace mismatched weights.
                if download:
                    return report
    return report


def save_report(report, root):
    root = no_links(root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / f"{report['kind'].replace('_', '-')}-{report['run_id']}.json"
    with path.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
    return path


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, help="Dedicated local weight directory")
    parser.add_argument("--download", action="store_true")
    parser.add_argument("--report-dir")
    args = parser.parse_args(argv)
    try:
        report = prepare(args.root, download=args.download)
        if args.report_dir:
            save_report(report, args.report_dir)
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["status"] == "verified" else 2
    except Exception as exc:
        print(json.dumps({"status": "error", "error_type": type(exc).__name__}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

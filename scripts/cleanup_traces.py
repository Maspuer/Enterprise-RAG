"""Preview trace retention by default; --apply explicitly enables deletion."""
import argparse
import json
from backend.services.trace_retention import preview_retention, apply_retention


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True, help="Explicit trace directory (no recursion)")
    parser.add_argument("--keep-days", type=float, default=30, help="Positive retention period, default 30 days")
    parser.add_argument("--apply", action="store_true", help="Print preview, then delete unchanged candidates")
    args = parser.parse_args(argv)
    try:
        plan = preview_retention(args.directory, args.keep_days)
        print(json.dumps({"action": "preview", **plan.preview()}, ensure_ascii=False), flush=True)
        if args.apply:
            result = apply_retention(plan)
            print(json.dumps({"action": "apply", **result}, ensure_ascii=False), flush=True)
            return 1 if result["errors"] else 0
    except (ValueError, OSError) as exc:
        # Do not echo exception text, which may contain private paths.
        print(json.dumps({"action": "error", "type": type(exc).__name__}), flush=True)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

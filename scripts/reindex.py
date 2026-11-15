"""Explicit indexing; only root knowledge documents by default, never archived uploads."""
import argparse
from pathlib import Path
from backend import config
from backend.vector.chroma import build_vector_store


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("paths", nargs="*", help="Explicit current document paths")
    parser.add_argument("--collection", default=config.COLLECTION_NAME)
    args = parser.parse_args()
    paths = [Path(p) for p in args.paths] if args.paths else sorted(Path(config.UPLOAD_DIR).glob("*"))
    for path in paths:
        if path.is_file() and path.suffix.lower() in config.ALLOWED_EXTENSIONS:
            print(f"Indexing {path.name}", flush=True)
            build_vector_store(str(path), collection_name=args.collection)
    print(f"Completed: {args.collection}")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""Compact/verify/restore finalized Offline datasets without losing any bytes."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from offline.Storage import DatasetStorage, archive_dataset, compact_dataset, restore_dataset


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("compact", "verify", "restore", "archive"))
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path, nargs="?")
    parser.add_argument("--level", type=int, default=3, choices=range(1, 20))
    parser.add_argument("--report", type=Path, help="Write JSON outside the source/destination Dataset")
    args = parser.parse_args(argv)
    if args.action != "verify" and args.destination is None:
        parser.error("Provide a new destination (.tar.zst file for archive, directory otherwise)")
    if args.report:
        for root in (args.source, args.destination):
            if root and args.report.resolve().is_relative_to(root.resolve()):
                parser.error("--report must be outside Dataset directories")
    try:
        if args.action == "archive":
            result = archive_dataset(args.source, args.destination, level=args.level)
        elif args.action == "compact":
            result = compact_dataset(args.source, args.destination, level=args.level)
        elif args.action == "restore":
            result = restore_dataset(args.source, args.destination)
        else:
            result = DatasetStorage(args.source).verify()
        encoded = json.dumps(result, ensure_ascii=False, indent=2)
        print(encoded)
        if args.report:
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(encoded + "\n", encoding="utf-8")
        return 0
    except Exception as exc:
        print(f"Lossless storage failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

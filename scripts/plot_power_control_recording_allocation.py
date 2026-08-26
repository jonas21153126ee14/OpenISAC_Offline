#!/usr/bin/env python3
"""Plot one recorded dynamic Power-Control allocation in paper Fig.4 style."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from summarize_power_control_isac_sweep import _plot_allocation


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--channel-profile", required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    summary = _plot_allocation(
        args.recording, args.output, args.channel_profile
    )
    summary_path = args.output / "allocation_summary.json"
    summary_path.write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Power-Control allocation: {summary['figure']}")
    print(f"Subcarrier CSV: {summary['subcarrier_csv']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

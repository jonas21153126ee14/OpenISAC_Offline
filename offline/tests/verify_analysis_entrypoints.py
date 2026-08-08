"""Smoke-test both one-command analysis entry points against C++ fixtures."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path


def _run(command: list[str], cwd: Path) -> None:
    completed = subprocess.run(command, cwd=cwd, text=True, capture_output=True)
    if completed.returncode != 0:
        raise AssertionError(
            f"command failed ({completed.returncode}): {' '.join(command)}\n"
            f"stdout:\n{completed.stdout}\nstderr:\n{completed.stderr}"
        )


def main() -> int:
    if len(sys.argv) != 5:
        raise SystemExit(
            "usage: verify_analysis_entrypoints.py "
            "<communication-fixture> <sensing-fixture> <communication-script> <sensing-script>"
        )
    communication_fixture, sensing_fixture, communication_script, sensing_script = map(
        Path, sys.argv[1:]
    )
    repository = communication_script.resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="openisac-analysis-entrypoints-") as temp:
        root = Path(temp)
        communication_input = root / "communication"
        sensing_input = root / "sensing"
        communication_output = root / "communication-report"
        sensing_output = root / "sensing-report"
        _run([str(communication_fixture), str(communication_input)], repository)
        _run([str(sensing_fixture), str(sensing_input)], repository)
        _run(
            [
                sys.executable,
                "-B",
                str(communication_script),
                str(communication_input),
                "--output",
                str(communication_output),
                "--no-plots",
            ],
            repository,
        )
        _run(
            [
                sys.executable,
                "-B",
                str(sensing_script),
                str(sensing_input),
                "--output",
                str(sensing_output),
                "--no-plots",
            ],
            repository,
        )

        communication_report = json.loads(
            (communication_output / "communication_report.json").read_text(encoding="utf-8")
        )
        sensing_report = json.loads(
            (sensing_output / "sensing_report.json").read_text(encoding="utf-8")
        )
        assert communication_report["role_frame_counts"]["bs_downlink_tx"] == 1
        assert communication_report["role_frame_counts"]["ue_downlink_rx"] == 1
        assert communication_report["links"]["downlink"]["matched_frames"] == 1
        assert communication_report["links"]["uplink"]["matched_frames"] == 1
        assert communication_report["links"]["downlink"]["matching_key"] == "packet_sequence"
        assert communication_report["links"]["uplink"]["matching_key"] == "packet_sequence"
        for direction in ("downlink", "uplink"):
            link = communication_report["links"][direction]
            assert link["ground_truth_valid"] is True
            assert link["matched_packets"] > 0
            assert link["coded_ber"] is not None and link["coded_ber"] <= 0.10
            assert link["information_ber"] is not None and link["information_ber"] <= 0.10
            assert link["ser"] is not None and link["ser"] <= 0.10
        assert communication_report["health_ok"] is True
        assert sensing_report["processed_batches"] == 2
        assert sensing_report["failed_batches"] == 0
        assert sensing_report["health_ok"] is True
        assert (sensing_output / "bs_sensing_report.json").is_file()
        assert (sensing_output / "ue_sensing_report.json").is_file()
        assert (sensing_output / "sensing_frame_metrics.csv").is_file()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

#!/usr/bin/env python3
"""Create machine-readable and Markdown summaries for an SNR/range MTI sweep."""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any


def _read(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path}")
    return value


def _role_summary(report: dict[str, Any], token: str) -> dict[str, Any]:
    summaries = report.get("mti_summary", {})
    if not isinstance(summaries, dict):
        return {}
    for role, values in summaries.items():
        if token in str(role) and isinstance(values, dict):
            return values
    return {}


def _truth_probability(node_report: dict[str, Any], mode: str) -> float | None:
    metrics = node_report.get("truth_metrics_by_mti", {}).get(mode, {})
    value = metrics.get("detection_probability") if isinstance(metrics, dict) else None
    return None if value is None else float(value)


def _finite_or_none(value: Any) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _row(scenario_dir: Path) -> dict[str, Any]:
    parameters = _read(scenario_dir / "scenario_parameters.json")
    communication = _read(
        scenario_dir / "analysis" / "communication" / "communication_report.json"
    )
    sensing = _read(scenario_dir / "analysis" / "sensing" / "sensing_report.json")
    bs_sensing = _read(scenario_dir / "analysis" / "sensing" / "bs_sensing_report.json")
    ue_sensing = _read(scenario_dir / "analysis" / "sensing" / "ue_sensing_report.json")
    downlink = communication["links"]["downlink"]
    uplink = communication["links"]["uplink"]
    bs_mti = _role_summary(sensing, "monostatic")
    ue_mti = _role_summary(sensing, "bistatic")
    stats_paths = sorted((scenario_dir / "data").glob("*/recorder_stats.json"))
    recorder_stats = [_read(path) for path in stats_paths]
    minimum_matched = int(parameters["minimum_matched_frames"])
    dl_matched = int(downlink["matched_frames"])
    ul_matched = int(uplink["matched_frames"])
    return {
        "scenario": parameters["scenario"],
        "snr_db": float(parameters["snr_db"]),
        "noise_power_dbfs": float(parameters["noise_power_dbfs"]),
        "moving_target_range_m": float(parameters["moving_target_range_m"]),
        "static_target_range_m": 120.0,
        "start_order": parameters["start_order"],
        "start_gap_s": float(parameters["start_gap_s"]),
        "capture_frames": int(parameters["capture_frames"]),
        "minimum_matched_frames": minimum_matched,
        "dl_matched_frames": dl_matched,
        "ul_matched_frames": ul_matched,
        "matched_requirement_met": dl_matched >= minimum_matched and ul_matched >= minimum_matched,
        "dl_matched_packets": int(downlink["matched_packets"]),
        "ul_matched_packets": int(uplink["matched_packets"]),
        "dl_coded_ber": _finite_or_none(downlink.get("coded_ber")),
        "ul_coded_ber": _finite_or_none(uplink.get("coded_ber")),
        "dl_payload_ber": _finite_or_none(downlink.get("information_ber")),
        "ul_payload_ber": _finite_or_none(uplink.get("information_ber")),
        "dl_ser": _finite_or_none(downlink.get("ser")),
        "ul_ser": _finite_or_none(uplink.get("ser")),
        "dl_evm_db": _finite_or_none(downlink.get("evm_db")),
        "ul_evm_db": _finite_or_none(uplink.get("evm_db")),
        "bs_mti_static_suppression_db": _finite_or_none(
            bs_mti.get("median_static_suppression_db")
        ),
        "ue_mti_static_suppression_db": _finite_or_none(
            ue_mti.get("median_static_suppression_db")
        ),
        "bs_mti_on_detection_probability": _truth_probability(bs_sensing, "mti_on"),
        "bs_mti_off_detection_probability": _truth_probability(bs_sensing, "mti_off"),
        "ue_mti_on_detection_probability": _truth_probability(ue_sensing, "mti_on"),
        "ue_mti_off_detection_probability": _truth_probability(ue_sensing, "mti_off"),
        "recorder_drops_or_failures": sum(
            int(stats.get(field, 0) or 0)
            for stats in recorder_stats
            for field in (
                "frames_dropped_queue_full",
                "writer_failures",
                "events_dropped_queue_full",
                "frames_not_submitted",
            )
        ),
        "communication_health_ok": bool(communication.get("health_ok")),
        "sensing_health_ok": bool(sensing.get("health_ok")),
    }


def _format(value: Any, digits: int = 4) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def summarize(root: Path) -> list[dict[str, Any]]:
    scenario_dirs = sorted(
        path for path in root.iterdir() if (path / "scenario_parameters.json").is_file()
    )
    if not scenario_dirs:
        raise RuntimeError(f"no completed scenario directories found in {root}")
    rows = [_row(path) for path in scenario_dirs]
    if any(not row["matched_requirement_met"] for row in rows):
        failed = [row["scenario"] for row in rows if not row["matched_requirement_met"]]
        raise RuntimeError(f"matched-frame requirement failed: {failed}")

    json_path = root / "snr_range_mti_summary.json"
    csv_path = root / "snr_range_mti_summary.csv"
    markdown_path = root / "snr_range_mti_summary.md"
    json_path.write_text(
        json.dumps({"scenario_count": len(rows), "scenarios": rows}, indent=2) + "\n",
        encoding="utf-8",
    )
    with csv_path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)

    headers = (
        "Scenario", "SNR", "Target m", "Start", "DL matched", "UL matched",
        "DL BER", "UL BER", "DL EVM dB", "UL EVM dB", "BS MTI dB", "UE MTI dB",
        "BS Pd on/off", "UE Pd on/off", "Drops", "Health C/S",
    )
    lines = [
        "# OpenISAC 9 組 SNR／目標距離與 MTI 長時間測試",
        "",
        "每組設定 340 個錄製 frame，DL 與 UL 的 matched frames 均須至少 300。"
        "靜止目標固定於 120 m、0 m/s；MTI dB 為零速度帶的中位抑制量。",
        "",
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
    ]
    for row in rows:
        lines.append(
            "| "
            + " | ".join(
                (
                    str(row["scenario"]),
                    _format(row["snr_db"], 0),
                    _format(row["moving_target_range_m"], 0),
                    f"{row['start_order']} / {_format(row['start_gap_s'], 0)}s",
                    str(row["dl_matched_frames"]),
                    str(row["ul_matched_frames"]),
                    _format(row["dl_coded_ber"], 6),
                    _format(row["ul_coded_ber"], 6),
                    _format(row["dl_evm_db"], 2),
                    _format(row["ul_evm_db"], 2),
                    _format(row["bs_mti_static_suppression_db"], 2),
                    _format(row["ue_mti_static_suppression_db"], 2),
                    f"{_format(row['bs_mti_on_detection_probability'], 2)}/{_format(row['bs_mti_off_detection_probability'], 2)}",
                    f"{_format(row['ue_mti_on_detection_probability'], 2)}/{_format(row['ue_mti_off_detection_probability'], 2)}",
                    str(row["recorder_drops_or_failures"]),
                    f"{_format(row['communication_health_ok'])}/{_format(row['sensing_health_ok'])}",
                )
            )
            + " |"
        )
    markdown_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(markdown_path)
    print(csv_path)
    print(json_path)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("sweep", type=Path)
    args = parser.parse_args()
    summarize(args.sweep.expanduser().resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

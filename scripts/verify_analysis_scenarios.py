#!/usr/bin/env python3
"""Run communication+sensing analysis across multiple scenarios and enforce health gates."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


def _run(command: list[str], cwd: Path) -> None:
    process = subprocess.Popen(
        command,
        cwd=cwd,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=1,
    )
    assert process.stdout is not None
    for line in process.stdout:
        print(line.rstrip(), flush=True)
    code = process.wait()
    if code != 0:
        raise RuntimeError(f"command failed ({code}): {' '.join(command)}")


def _read_json(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path} is not a JSON object")
    return payload


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _verify_reports(report_root: Path) -> dict[str, Any]:
    comm = _read_json(report_root / "communication" / "communication_report.json")
    sensing = _read_json(report_root / "sensing" / "sensing_report.json")
    bs_comm = _read_json(report_root / "communication" / "bs_communication_report.json")
    ue_comm = _read_json(report_root / "communication" / "ue_communication_report.json")
    bs_sensing = _read_json(report_root / "sensing" / "bs_sensing_report.json")
    ue_sensing = _read_json(report_root / "sensing" / "ue_sensing_report.json")

    _require(bool(comm.get("health_ok")), "communication health_ok=false")
    _require(bool(sensing.get("health_ok")), "sensing health_ok=false")

    links = comm.get("links", {})
    for direction in ("downlink", "uplink"):
        entry = links.get(direction, {})
        matched = int(entry.get("matched_frames", 0) or 0)
        _require(matched > 0, f"{direction} matched=0")
        _require(
            entry.get("matching_key") == "packet_sequence",
            f"{direction} is not matched by packet_sequence",
        )
        _require(
            bool(entry.get("ground_truth_valid")),
            f"{direction} ground truth is not valid",
        )
        _require(int(entry.get("matched_packets", 0) or 0) > 0, f"{direction} matched_packets=0")
        for field in ("coded_ber", "information_ber", "ser"):
            value = entry.get(field)
            _require(value is not None, f"{direction} {field} is unavailable")
            _require(float(value) <= 0.10, f"{direction} {field}={value} exceeds 10%")

    return {
        "reports": {
            "bs_communication": str(report_root / "communication" / "bs_communication_report.json"),
            "ue_communication": str(report_root / "communication" / "ue_communication_report.json"),
            "bs_sensing": str(report_root / "sensing" / "bs_sensing_report.json"),
            "ue_sensing": str(report_root / "sensing" / "ue_sensing_report.json"),
        },
        "communication_health_ok": bool(comm.get("health_ok")),
        "sensing_health_ok": bool(sensing.get("health_ok")),
        "downlink_matched": int(links.get("downlink", {}).get("matched_frames", 0) or 0),
        "uplink_matched": int(links.get("uplink", {}).get("matched_frames", 0) or 0),
        "communication_links": {
            direction: {
                key: links.get(direction, {}).get(key)
                for key in (
                    "matching_key",
                    "ground_truth_valid",
                    "matched_frames",
                    "matched_packets",
                    "coded_ber",
                    "information_ber",
                    "ser",
                    "evm_db",
                )
            }
            for direction in ("downlink", "uplink")
        },
        "bs_comm_summary": bs_comm.get("analysis"),
        "ue_comm_summary": ue_comm.get("analysis"),
        "bs_sensing_summary": bs_sensing.get("analysis"),
        "ue_sensing_summary": ue_sensing.get("analysis"),
    }


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "對多個啟動場景/模擬設定重複執行分析，強制檢查 health_ok、matched>0，"
            "並確認輸出 BS/UE 通訊與感測四份報告。"
        )
    )
    parser.add_argument(
        "scenarios",
        nargs="+",
        type=Path,
        help="每個場景的實驗父資料夾或單一 Dataset 路徑",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=Path("analysis/scenario_matrix"),
        help="多場景分析輸出根目錄（預設 analysis/scenario_matrix）",
    )
    parser.add_argument(
        "--allow-anomalies",
        action="store_true",
        help="傳給分析腳本，允許 anomaly 仍 exit 0（本工具仍會做 matched/health gate）",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    repo = Path(__file__).resolve().parents[1]
    output_root = args.output_root.expanduser().resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    summary: list[dict[str, Any]] = []

    for index, scenario in enumerate(args.scenarios):
        scenario_path = scenario.expanduser().resolve()
        scenario_name = f"scenario_{index:02d}_{scenario_path.name}"
        scenario_output = output_root / scenario_name
        comm_output = scenario_output / "communication"
        sensing_output = scenario_output / "sensing"
        print(f"[SCENARIO] {scenario_path}", flush=True)

        comm_cmd = [
            sys.executable,
            "-B",
            str(repo / "scripts" / "analyze_communication_recording.py"),
            str(scenario_path),
            "--output",
            str(comm_output),
            "--no-open-plots",
        ]
        sensing_cmd = [
            sys.executable,
            "-B",
            str(repo / "scripts" / "analyze_sensing_recording.py"),
            str(scenario_path),
            "--output",
            str(sensing_output),
            "--no-open-plots",
        ]
        if args.allow_anomalies:
            comm_cmd.append("--allow-anomalies")
            sensing_cmd.append("--allow-anomalies")

        _run(comm_cmd, repo)
        _run(sensing_cmd, repo)
        checks = _verify_reports(scenario_output)
        summary.append(
            {
                "scenario": str(scenario_path),
                "output": str(scenario_output),
                **checks,
            }
        )
        print(
            "[OK] reports: BS通訊/UE通訊/BS感測/UE感測; "
            f"matched(downlink/uplink)={checks['downlink_matched']}/{checks['uplink_matched']}",
            flush=True,
        )

    summary_path = output_root / "scenario_analysis_summary.json"
    summary_path.write_text(
        json.dumps({"scenarios": summary}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"[SUMMARY] {summary_path}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

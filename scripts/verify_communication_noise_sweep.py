#!/usr/bin/env python3
"""Aggregate communication reports and verify BER/SER degradation as noise rises."""

from __future__ import annotations

import argparse
import csv
import json
import math
from pathlib import Path
from typing import Any


RATE_FIELDS = ("coded_ber", "information_ber", "ser")


def _read_report(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"{path} 不是 JSON object")
    return payload


def build_summary(
    points: list[tuple[float, Path]],
    controlled_direction: str = "downlink",
    control_axis: str = "snr_db",
) -> dict[str, Any]:
    if controlled_direction not in {"downlink", "uplink"}:
        raise ValueError(f"不支援的方向：{controlled_direction}")
    if len(points) < 2:
        raise ValueError("至少需要兩個不同通道品質測試點")
    if control_axis not in {"snr_db", "noise_power_dbfs"}:
        raise ValueError(f"不支援的控制軸：{control_axis}")
    # Rows always run from better to worse channel quality: SNR high-to-low or
    # AWGN power low-to-high.
    ordered = sorted(
        points,
        key=lambda item: item[0],
        reverse=control_axis == "snr_db",
    )
    control_values = [value for value, _ in ordered]
    if len(set(control_values)) != len(control_values):
        raise ValueError("控制測試點不可重複")

    rows: list[dict[str, Any]] = []
    for control_value, path in ordered:
        report = _read_report(path)
        links = report.get("links")
        if not isinstance(links, dict):
            raise ValueError(f"{path} 缺少 links")
        row: dict[str, Any] = {
            "control_value": control_value,
            "report": str(path),
            "health_ok": bool(report.get("health_ok")),
        }
        for direction in ("downlink", "uplink"):
            link = links.get(direction)
            if not isinstance(link, dict):
                raise ValueError(f"{path} 缺少 {direction}")
            tx_frames = int(link.get("tx_frames", 0) or 0)
            rx_frames = int(link.get("rx_frames", 0) or 0)
            denominator = min(tx_frames, rx_frames)
            matched = int(link.get("matched_frames", 0) or 0)
            row[f"{direction}_matched_ratio"] = (
                matched / denominator if denominator else None
            )
            row[f"{direction}_matched_frames"] = matched
            for field in RATE_FIELDS:
                value = link.get(field)
                if value is None or not math.isfinite(float(value)):
                    raise ValueError(f"{path} {direction}.{field} 無法用於趨勢驗證")
                row[f"{direction}_{field}"] = float(value)
        rows.append(row)

    controlled_checks: dict[str, Any] = {}
    for field in RATE_FIELDS:
        values = [float(row[f"{controlled_direction}_{field}"]) for row in rows]
        monotonic = all(
            right + 1.0e-12 >= left for left, right in zip(values, values[1:])
        )
        controlled_checks[field] = {
            "values": values,
            "nondecreasing_as_quality_worsens": monotonic,
            "strictly_increased": values[-1] > values[0] + 1.0e-12,
        }

    coverage = [float(row[f"{controlled_direction}_matched_ratio"]) for row in rows]
    coverage_nonincreasing = all(
        right <= left + 1.0e-12 for left, right in zip(coverage, coverage[1:])
    )
    trend_ok = (
        all(
            check["nondecreasing_as_quality_worsens"]
            for check in controlled_checks.values()
        )
        and controlled_checks["coded_ber"]["strictly_increased"]
        and controlled_checks["ser"]["strictly_increased"]
        and coverage_nonincreasing
    )
    return {
        "analysis": "OpenISAC communication noise sweep",
        "controlled_link": controlled_direction,
        "control_axis": control_axis,
        "control_order": (
            "high_to_low" if control_axis == "snr_db" else "low_to_high"
        ),
        "points": rows,
        "controlled_link_checks": controlled_checks,
        "controlled_link_matched_ratio_values": coverage,
        "controlled_link_coverage_nonincreasing_as_quality_worsens": coverage_nonincreasing,
        "trend_ok": trend_ok,
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="彙整多個通訊報告，驗證通道品質降低時 BER/SER 是否上升"
    )
    parser.add_argument(
        "--point",
        action="append",
        nargs=2,
        required=True,
        metavar=("CONTROL_VALUE", "COMMUNICATION_REPORT_JSON"),
    )
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--direction", choices=("downlink", "uplink"), default="downlink"
    )
    parser.add_argument(
        "--axis",
        choices=("snr_db", "noise_power_dbfs"),
        default="snr_db",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    points = [
        (float(snr), Path(path).expanduser().resolve())
        for snr, path in args.point
    ]
    summary = build_summary(points, args.direction, args.axis)
    output = args.output.expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    (output / "communication_noise_sweep.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    rows = summary["points"]
    columns = list(rows[0])
    with (output / "communication_noise_sweep.csv").open(
        "w", newline="", encoding="utf-8-sig"
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)

    label = "DL" if args.direction == "downlink" else "UL"
    axis_label = "SNR(dB)" if args.axis == "snr_db" else "Noise(dBFS)"
    print(f"{axis_label:11}  {label} coded BER  {label} payload BER  {label} SER      {label} matched", flush=True)
    for row in rows:
        print(
            f"{row['control_value']:11.1f}  {row[f'{args.direction}_coded_ber']:.9f}   "
            f"{row[f'{args.direction}_information_ber']:.9f}      "
            f"{row[f'{args.direction}_ser']:.9f}  "
            f"{row[f'{args.direction}_matched_ratio']:.3%}",
            flush=True,
        )
    print(f"trend_ok={summary['trend_ok']}", flush=True)
    print(f"JSON={output / 'communication_noise_sweep.json'}", flush=True)
    print(f"CSV={output / 'communication_noise_sweep.csv'}", flush=True)
    return 0 if summary["trend_ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

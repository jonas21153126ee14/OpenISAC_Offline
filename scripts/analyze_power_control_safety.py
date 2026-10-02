#!/usr/bin/env python3
"""Fail-closed digital waveform and Power Control allocation safety audit."""

from __future__ import annotations

import argparse
import csv
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

import numpy as np

_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from offline import DatasetLoader, schema


TX_ROLES = (schema.ROLE_BS_DOWNLINK_TX, schema.ROLE_UE_UPLINK_TX)


def waveform_statistics(samples: np.ndarray) -> dict[str, float | int]:
    values = np.asarray(samples, dtype=np.complex128).reshape(-1)
    if values.size == 0:
        raise ValueError("waveform is empty")
    power = np.abs(values) ** 2
    mean_power = float(np.mean(power))
    rms = math.sqrt(mean_power)
    peak = float(np.max(np.abs(values)))
    papr_db = (
        float("inf") if mean_power <= 0.0
        else 10.0 * math.log10(max(peak * peak / mean_power, 1.0))
    )
    return {
        "samples": int(values.size),
        "mean_power": mean_power,
        "rms": rms,
        "rms_dbfs": 20.0 * math.log10(max(rms, 1.0e-15)),
        "peak": peak,
        "peak_dbfs": 20.0 * math.log10(max(peak, 1.0e-15)),
        "papr_db": papr_db,
    }


def assess_statistics(
    statistics: dict[str, float | int],
    *,
    maximum_rms: float,
    maximum_peak: float,
    maximum_papr_db: float,
) -> list[str]:
    errors: list[str] = []
    if float(statistics["rms"]) > maximum_rms:
        errors.append(
            f"RMS {statistics['rms']:.6f} exceeds {maximum_rms:.6f}"
        )
    if float(statistics["peak"]) > maximum_peak:
        errors.append(
            f"peak {statistics['peak']:.6f} exceeds {maximum_peak:.6f}"
        )
    if float(statistics["papr_db"]) > maximum_papr_db:
        errors.append(
            f"PAPR {statistics['papr_db']:.3f} dB exceeds {maximum_papr_db:.3f} dB"
        )
    return errors


def _active_samples(frame: Any, values: np.ndarray) -> np.ndarray:
    period = frame.metadata.get("duplex_period")
    if frame.metadata.get("role") != schema.ROLE_UE_UPLINK_TX or not isinstance(period, dict):
        return values
    offset = period.get("active_window_offset_samples")
    count = period.get("active_window_sample_count")
    if not isinstance(offset, int) or not isinstance(count, int):
        return values
    if offset < 0 or count <= 0 or offset + count > values.size:
        raise ValueError(f"invalid uplink active window in {frame.path}")
    return values[offset : offset + count]


def _dataset_roots(recording: Path) -> Iterable[Path]:
    if (recording / "dataset.json").is_file():
        yield recording
        return
    for candidate in sorted(recording.rglob("dataset.json")):
        yield candidate.parent


def analyze(
    recording: Path,
    *,
    maximum_rms: float = 0.35,
    maximum_peak: float = 1.0,
    maximum_papr_db: float = 20.0,
    maximum_plan_average_power: float = 6.0,
    maximum_plan_peak_power: float = 10.0,
    require_uplink: bool = True,
) -> dict[str, Any]:
    frame_rows: list[dict[str, Any]] = []
    plan_rows: dict[int, dict[str, Any]] = {}
    errors: list[str] = []
    role_samples: dict[str, list[np.ndarray]] = defaultdict(list)

    roots = list(_dataset_roots(recording.resolve()))
    if not roots:
        raise RuntimeError(f"no OpenISAC dataset found under {recording}")
    for root in roots:
        loader = DatasetLoader(root)
        validation = loader.validate()
        errors.extend(f"{root}: {value}" for value in validation.errors)
        for role in TX_ROLES:
            for frame in loader.list_frames(role=role):
                values = frame.load_iq("tx_raw_iq", mmap_mode=None, required=False)
                if values is None:
                    continue
                active = _active_samples(frame, np.asarray(values))
                stats = waveform_statistics(active)
                row = {
                    "dataset": str(root),
                    "role": role,
                    "frame": str(frame.path),
                    **stats,
                }
                row_errors = assess_statistics(
                    stats,
                    maximum_rms=maximum_rms,
                    maximum_peak=maximum_peak,
                    maximum_papr_db=maximum_papr_db,
                )
                row["compliant"] = not row_errors
                row["errors"] = row_errors
                frame_rows.append(row)
                role_samples[role].append(np.asarray(active, dtype=np.complex64))
                errors.extend(f"{frame.path}: {value}" for value in row_errors)

                plan = frame.metadata.get("power_control")
                if isinstance(plan, dict):
                    plan_id = int(plan["plan_id"])
                    constraints = plan.get("constraints", {})
                    powers = np.asarray(plan.get("power_linear", []), dtype=float)
                    plan_row = {
                        "plan_id": plan_id,
                        "average_power": float(constraints.get("average_power", np.nan)),
                        "declared_peak_power": float(constraints.get("peak_power", np.nan)),
                        "measured_peak_power": float(np.max(powers)) if powers.size else float("nan"),
                        "subcarriers": int(powers.size),
                    }
                    plan_rows[plan_id] = plan_row

    role_rows: list[dict[str, Any]] = []
    for role, chunks in sorted(role_samples.items()):
        combined = np.concatenate(chunks)
        stats = waveform_statistics(combined)
        role_rows.append({"role": role, "frames": len(chunks), **stats})

    for plan in plan_rows.values():
        if plan["average_power"] > maximum_plan_average_power + 1.0e-9:
            errors.append(
                f"plan {plan['plan_id']} average power {plan['average_power']:.6f} "
                f"exceeds {maximum_plan_average_power:.6f}"
            )
        if plan["measured_peak_power"] > maximum_plan_peak_power + 1.0e-9:
            errors.append(
                f"plan {plan['plan_id']} peak power {plan['measured_peak_power']:.6f} "
                f"exceeds {maximum_plan_peak_power:.6f}"
            )

    required_roles = TX_ROLES if require_uplink else (schema.ROLE_BS_DOWNLINK_TX,)
    missing = sorted(set(required_roles) - set(role_samples))
    errors.extend(f"missing TX waveform role {role}" for role in missing)
    return {
        "analysis": "OpenISAC Power Control digital-output safety audit",
        "recording": str(recording.resolve()),
        "required_tx_roles": list(required_roles),
        "limits": {
            "maximum_rms": maximum_rms,
            "maximum_peak": maximum_peak,
            "maximum_papr_db": maximum_papr_db,
            "maximum_plan_average_power": maximum_plan_average_power,
            "maximum_plan_peak_power": maximum_plan_peak_power,
        },
        "compliant": not errors,
        "errors": errors,
        "roles": role_rows,
        "plans": sorted(plan_rows.values(), key=lambda value: value["plan_id"]),
        "frames": frame_rows,
        "hardware_boundary": (
            "Digital compliance does not certify N310 connector power. "
            "Measure RF output and use rated attenuation/isolation before OTA or cabled RX."
        ),
    }


def _write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fields = [
        "dataset", "role", "frame", "samples", "mean_power", "rms",
        "rms_dbfs", "peak", "peak_dbfs", "papr_db", "compliant", "errors",
    ]
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            current = dict(row)
            current["errors"] = "; ".join(current.get("errors", []))
            writer.writerow({key: current.get(key) for key in fields})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--maximum-rms", type=float, default=0.35)
    parser.add_argument("--maximum-peak", type=float, default=1.0)
    parser.add_argument("--maximum-papr-db", type=float, default=20.0)
    parser.add_argument("--maximum-plan-average-power", type=float, default=6.0)
    parser.add_argument("--maximum-plan-peak-power", type=float, default=10.0)
    parser.add_argument("--downlink-only", action="store_true",
                        help="Require BS downlink TX IQ only; still audit any recorded uplink TX IQ.")
    parser.add_argument("--allow-unsafe", action="store_true")
    args = parser.parse_args(argv)
    report = analyze(
        args.recording,
        maximum_rms=args.maximum_rms,
        maximum_peak=args.maximum_peak,
        maximum_papr_db=args.maximum_papr_db,
        maximum_plan_average_power=args.maximum_plan_average_power,
        maximum_plan_peak_power=args.maximum_plan_peak_power,
        require_uplink=not args.downlink_only,
    )
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "power_control_safety.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    _write_csv(args.output / "power_control_safety_frames.csv", report["frames"])
    print(
        f"Power Control safety: compliant={report['compliant']} "
        f"roles={len(report['roles'])} frames={len(report['frames'])}",
        flush=True,
    )
    for error in report["errors"]:
        print(f"ERROR: {error}", file=sys.stderr)
    return 0 if report["compliant"] or args.allow_unsafe else 1


if __name__ == "__main__":
    raise SystemExit(main())

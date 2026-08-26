#!/usr/bin/env python3
"""Validate one four-direction Power Control full-ISAC capture."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import math
import sys
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[2]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))
_SCRIPTS = _ROOT / "scripts"
if str(_SCRIPTS) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS))

from offline import DatasetLoader, schema
from scripts.analyze_communication_recording import (
    _has_user_payload,
    _verified_frame_matches,
)


def _load_events(dataset_paths: list[Path]) -> Counter[str]:
    counts: Counter[str] = Counter()
    for dataset_path in dataset_paths:
        events_path = dataset_path.parent / "events.jsonl"
        if not events_path.is_file():
            continue
        for line in events_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            name = event.get("event")
            if isinstance(name, str):
                counts[name] += 1
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--mode", choices=("communication", "sensing", "isac"), required=True
    )
    parser.add_argument("--minimum-role-frames", type=int, default=0)
    parser.add_argument("--minimum-matched-frame-coverage", type=float, default=0.8)
    args = parser.parse_args()
    if args.minimum_role_frames < 0:
        parser.error("--minimum-role-frames must be non-negative")
    if not 0.0 <= args.minimum_matched_frame_coverage <= 1.0:
        parser.error("--minimum-matched-frame-coverage must be within [0, 1]")
    dataset_paths = sorted(args.recording.glob("*/dataset.json"))
    loaders = [DatasetLoader(path.parent) for path in dataset_paths]
    event_counts = _load_events(dataset_paths)
    errors: list[str] = []
    roles: dict[str, int] = {}
    frames_by_role: dict[str, list[object]] = {}
    dynamic_frames = 0
    dynamic_frames_by_role: dict[str, int] = {}
    multiconstellation_frames = 0
    packet_sequences: dict[str, list[int]] = {}
    constellation_counts: dict[str, Counter[str]] = {}
    candidate_summaries: list[dict[str, object]] = []
    for loader in loaders:
        validation = loader.validate()
        errors.extend(str(value) for value in validation.errors)
        for role in loader.list_roles():
            frames = loader.list_frames(role=role)
            roles[role] = roles.get(role, 0) + len(frames)
            frames_by_role.setdefault(role, []).extend(frames)
            for frame in frames:
                if frame.metadata.get("power_control"):
                    dynamic_frames += 1
                    dynamic_frames_by_role[role] = dynamic_frames_by_role.get(role, 0) + 1
                    names = frame.metadata["power_control"].get("constellation_names", [])
                    constellation_counts.setdefault(role, Counter()).update(str(name) for name in names)
                    if len({str(name) for name in names}) >= 2:
                        multiconstellation_frames += 1
                sequences = packet_sequences.setdefault(role, [])
                candidate = frame.metadata.get("power_control_candidate")
                if isinstance(candidate, dict):
                    candidate_summaries.append(
                        {
                            "role": role,
                            "plan_id": candidate.get("plan_id"),
                            "csi_raw_mean_gain": candidate.get("csi_raw_mean_gain"),
                            "csi_raw_minimum_gain": candidate.get("csi_raw_minimum_gain"),
                            "csi_raw_maximum_gain": candidate.get("csi_raw_maximum_gain"),
                            "csi_normalized_mean_gain": candidate.get("csi_normalized_mean_gain"),
                            "constellation_counts": dict(
                                Counter(str(name) for name in candidate.get("constellation_names", []))
                            ),
                        }
                    )
                for field in ("tx_packets", "rx_packets"):
                    for packet in frame.metadata.get(field, []) or []:
                        if isinstance(packet, dict) and isinstance(packet.get("packet_sequence"), int):
                            sequences.append(int(packet["packet_sequence"]))
                for artifact in ("rx_raw_iq", "tx_raw_iq"):
                    values = frame.load_iq(artifact, mmap_mode="r", required=False)
                    if values is not None and not np.all(np.isfinite(values)):
                        errors.append(f"{frame.path}: {artifact} contains NaN/Inf")
                        break

    communication_requirements = {
        "UE downlink communication": roles.get(schema.ROLE_UE_DOWNLINK_RX, 0) > 0,
        "BS uplink communication": roles.get(schema.ROLE_BS_UPLINK_RX, 0) > 0,
        "BS downlink TX safety source": roles.get(schema.ROLE_BS_DOWNLINK_TX, 0) > 0,
        "UE uplink TX safety source": roles.get(schema.ROLE_UE_UPLINK_TX, 0) > 0,
    }
    sensing_requirements = {
        "BS monostatic sensing": any(schema.is_monostatic_role(role) and count for role, count in roles.items()),
        "UE bistatic sensing": roles.get(schema.ROLE_UE_BISTATIC, 0) > 0,
    }
    downlink_payload_tx = [
        frame
        for frame in frames_by_role.get(schema.ROLE_BS_DOWNLINK_TX, [])
        if _has_user_payload(frame, "tx_packets")
    ]
    uplink_payload_tx = [
        frame
        for frame in frames_by_role.get(schema.ROLE_UE_UPLINK_TX, [])
        if _has_user_payload(frame, "tx_packets")
    ]
    downlink_matches, _, _ = _verified_frame_matches(
        downlink_payload_tx,
        frames_by_role.get(schema.ROLE_UE_DOWNLINK_RX, []),
    )
    uplink_matches, _, _ = _verified_frame_matches(
        uplink_payload_tx,
        frames_by_role.get(schema.ROLE_BS_UPLINK_RX, []),
    )
    matched_coverage = {
        "downlink": (
            None if not downlink_payload_tx
            else len(downlink_matches) / len(downlink_payload_tx)
        ),
        "uplink": (
            None if not uplink_payload_tx
            else len(uplink_matches) / len(uplink_payload_tx)
        ),
    }
    downlink_overlap = set(packet_sequences.get(schema.ROLE_BS_DOWNLINK_TX, [])) & set(
        packet_sequences.get(schema.ROLE_UE_DOWNLINK_RX, [])
    )
    uplink_overlap = set(packet_sequences.get(schema.ROLE_UE_UPLINK_TX, [])) & set(
        packet_sequences.get(schema.ROLE_BS_UPLINK_RX, [])
    )
    communication_requirements["downlink packet-sequence ground truth"] = bool(downlink_overlap)
    communication_requirements["uplink packet-sequence ground truth"] = bool(uplink_overlap)
    if args.mode == "communication":
        requirements = dict(communication_requirements)
    elif args.mode == "sensing":
        requirements = dict(sensing_requirements)
    else:
        requirements = {**communication_requirements, **sensing_requirements}
    requirements.update(
        {
            "dynamic plan acknowledged":
                event_counts["power_control_plan_acknowledged"] > 0,
            "dynamic plan activated at BS":
                event_counts["power_control_plan_activated_bs"] > 0,
            "dynamic plan activated at UE":
                event_counts["power_control_plan_activated_ue"] > 0,
            "applied dynamic plan uses multiple constellations":
                multiconstellation_frames > 0,
        }
    )
    if args.mode in {"communication", "isac"}:
        requirements.update(
            {
                "downlink matched-frame coverage":
                    matched_coverage["downlink"] is not None and
                    matched_coverage["downlink"] >=
                        args.minimum_matched_frame_coverage,
                "uplink matched-frame coverage":
                    matched_coverage["uplink"] is not None and
                    matched_coverage["uplink"] >=
                        args.minimum_matched_frame_coverage,
            }
        )
        if args.minimum_role_frames > 0:
            for role in (
                schema.ROLE_BS_DOWNLINK_TX,
                schema.ROLE_UE_DOWNLINK_RX,
                schema.ROLE_UE_UPLINK_TX,
                schema.ROLE_BS_UPLINK_RX,
            ):
                requirements[f"{role} minimum frame count"] = (
                    roles.get(role, 0) >= args.minimum_role_frames
                )
            if args.mode == "isac":
                requirements[f"{schema.ROLE_UE_BISTATIC} minimum frame count"] = (
                    roles.get(schema.ROLE_UE_BISTATIC, 0) >= args.minimum_role_frames
                )
                for role, count in roles.items():
                    if schema.is_monostatic_role(role):
                        requirements[f"{role} minimum frame count"] = (
                            count >= args.minimum_role_frames
                        )
    errors.extend(f"missing {name}" for name, present in requirements.items() if not present)
    report = {
        "validation": f"Power Control full-ISAC {args.mode} capture",
        "mode": args.mode,
        "valid": not errors,
        "errors": errors,
        "requirements": requirements,
        "role_frame_counts": roles,
        "dynamic_plan_frames": dynamic_frames,
        "multiconstellation_frames": multiconstellation_frames,
        "dynamic_plan_frames_by_role": dynamic_frames_by_role,
        "dynamic_constellation_counts_by_role": {
            role: dict(counts) for role, counts in constellation_counts.items()
        },
        "candidate_summaries": candidate_summaries,
        "packet_sequence_summary": {
            role: {
                "count": len(values),
                "minimum": min(values) if values else None,
                "maximum": max(values) if values else None,
                "unique": len(set(values)),
            }
            for role, values in packet_sequences.items()
        },
        "packet_sequence_overlap": {
            "downlink": len(downlink_overlap),
            "uplink": len(uplink_overlap),
        },
        "matched_frames": {
            "downlink": len(downlink_matches),
            "uplink": len(uplink_matches),
        },
        "effective_payload_tx_frames": {
            "downlink": len(downlink_payload_tx),
            "uplink": len(uplink_payload_tx),
        },
        "matched_frame_coverage": matched_coverage,
        "minimum_matched_frame_coverage": args.minimum_matched_frame_coverage,
        "event_counts": dict(event_counts),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"ISAC point validation: valid={report['valid']} roles={roles} dynamic={dynamic_frames}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())

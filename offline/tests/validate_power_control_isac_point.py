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

from offline import DatasetLoader, schema


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("recording", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--mode", choices=("communication", "sensing"), required=True)
    args = parser.parse_args()
    loaders = [DatasetLoader(path.parent) for path in sorted(args.recording.glob("*/dataset.json"))]
    errors: list[str] = []
    roles: dict[str, int] = {}
    dynamic_frames = 0
    dynamic_frames_by_role: dict[str, int] = {}
    packet_sequences: dict[str, list[int]] = {}
    constellation_counts: dict[str, Counter[str]] = {}
    candidate_summaries: list[dict[str, object]] = []
    for loader in loaders:
        validation = loader.validate()
        errors.extend(str(value) for value in validation.errors)
        for role in loader.list_roles():
            frames = loader.list_frames(role=role)
            roles[role] = roles.get(role, 0) + len(frames)
            for frame in frames:
                if frame.metadata.get("power_control"):
                    dynamic_frames += 1
                    dynamic_frames_by_role[role] = dynamic_frames_by_role.get(role, 0) + 1
                    names = frame.metadata["power_control"].get("constellation_names", [])
                    constellation_counts.setdefault(role, Counter()).update(str(name) for name in names)
                sequences = packet_sequences.setdefault(role, [])
                candidate = frame.metadata.get("power_control_candidate")
                if isinstance(candidate, dict):
                    candidate_summaries.append(
                        {
                            "role": role,
                            "plan_id": candidate.get("plan_id"),
                            "csi_raw_mean_gain": candidate.get("csi_raw_mean_gain"),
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
    downlink_overlap = set(packet_sequences.get(schema.ROLE_BS_DOWNLINK_TX, [])) & set(
        packet_sequences.get(schema.ROLE_UE_DOWNLINK_RX, [])
    )
    uplink_overlap = set(packet_sequences.get(schema.ROLE_UE_UPLINK_TX, [])) & set(
        packet_sequences.get(schema.ROLE_BS_UPLINK_RX, [])
    )
    communication_requirements["downlink packet-sequence ground truth"] = bool(downlink_overlap)
    communication_requirements["uplink packet-sequence ground truth"] = bool(uplink_overlap)
    requirements = communication_requirements if args.mode == "communication" else sensing_requirements
    errors.extend(f"missing {name}" for name, present in requirements.items() if not present)
    report = {
        "validation": f"Power Control full-ISAC {args.mode} capture",
        "mode": args.mode,
        "valid": not errors,
        "errors": errors,
        "requirements": requirements,
        "role_frame_counts": roles,
        "dynamic_plan_frames": dynamic_frames,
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
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"ISAC point validation: valid={report['valid']} roles={roles} dynamic={dynamic_frames}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())

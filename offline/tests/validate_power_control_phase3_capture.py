"""Validate the live-simulator Power_Control_Phase3 boundary."""

from __future__ import annotations

import json
import sys
from pathlib import Path

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

from offline import DatasetLoader, schema


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit(
            "usage: validate_power_control_phase3_capture.py BS_DATASET UE_DATASET"
        )

    bs_root = Path(sys.argv[1]).resolve()
    ue_root = Path(sys.argv[2]).resolve()
    bs = DatasetLoader(bs_root)
    ue = DatasetLoader(ue_root)
    for loader in (bs, ue):
        report = loader.validate()
        if report.errors:
            raise AssertionError(report.errors)

    bs_frames = bs.list_frames(role=schema.ROLE_BS_DOWNLINK_TX)
    candidates = [
        frame.metadata["power_control_candidate"]
        for frame in bs_frames
        if "power_control_candidate" in frame.metadata
    ]
    if not candidates:
        raise AssertionError("BS capture contains no Phase3 candidate")
    for frame in bs_frames:
        if "power_control" in frame.metadata:
            raise AssertionError("Phase3 simulation unexpectedly applied a static TX plan")
        if frame.metadata.get("waveform", {}).get("modulation") != "QPSK":
            raise AssertionError("Phase3 changed the transmitted waveform before Phase4")

    candidate = candidates[-1]
    if candidate.get("phase_contract") != schema.POWER_CONTROL_CONTRACT_PHASE3:
        raise AssertionError("wrong Phase3 contract")
    if candidate.get("status") != schema.POWER_CONTROL_PHASE3_CANDIDATE_STATUS:
        raise AssertionError("Phase3 candidate is not diagnostic-only")
    if candidate.get("activation_frame", 0) <= candidate.get("source_air_frame", 0):
        raise AssertionError("Phase3 activation lead was not preserved")
    if len(candidate.get("constellation_ids", [])) != 1024:
        raise AssertionError("Phase3 candidate does not cover the full FFT")

    for frame in ue.list_frames():
        if "power_control_candidate" in frame.metadata:
            raise AssertionError("UE capture unexpectedly contains a BS-only candidate")

    events_path = bs_root / "events.jsonl"
    events = [
        json.loads(line)
        for line in events_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    generated = [
        event
        for event in events
        if event.get("event") == "power_control_candidate_generated"
    ]
    if not generated:
        raise AssertionError("BS emitted no Phase3 candidate-generated event")

    print(
        "Power_Control_Phase3 live simulation passed: "
        f"frames={len(bs_frames)} candidates={len(candidates)} "
        f"events={len(generated)} last_plan={candidate['plan_id']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

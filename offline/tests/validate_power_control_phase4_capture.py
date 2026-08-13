"""Validate live Phase4 plan delivery and synchronized dynamic 256QAM."""

from __future__ import annotations

import json
import sys
from pathlib import Path

_REPOSITORY_ROOT = Path(__file__).resolve().parents[2]
if str(_REPOSITORY_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPOSITORY_ROOT))

from offline import DatasetLoader, schema


def _events(root: Path) -> list[dict]:
    return [
        json.loads(line)
        for line in (root / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _require_event(events: list[dict], name: str) -> None:
    if not any(event.get("event") == name for event in events):
        raise AssertionError(f"missing event: {name}")


def main() -> int:
    if len(sys.argv) != 3:
        raise SystemExit(
            "usage: validate_power_control_phase4_capture.py BS_DATASET UE_DATASET"
        )
    bs_root = Path(sys.argv[1]).resolve()
    ue_root = Path(sys.argv[2]).resolve()
    bs = DatasetLoader(bs_root)
    ue = DatasetLoader(ue_root)
    for loader in (bs, ue):
        report = loader.validate()
        if report.errors:
            raise AssertionError(report.errors)

    bs_events = _events(bs_root)
    ue_events = _events(ue_root)
    for name in (
        "power_control_plan_staged",
        "power_control_plan_announced",
        "power_control_plan_acknowledged",
        "power_control_plan_activated_bs",
    ):
        _require_event(bs_events, name)
    for name in (
        "power_control_plan_staged_ue",
        "power_control_plan_activated_ue",
    ):
        _require_event(ue_events, name)

    bs_dynamic = [
        frame for frame in bs.list_frames(role=schema.ROLE_BS_DOWNLINK_TX)
        if "power_control" in frame.metadata
    ]
    ue_dynamic = [
        frame for frame in ue.list_frames(role=schema.ROLE_UE_DOWNLINK_RX)
        if "power_control" in frame.metadata
    ]
    if not bs_dynamic or not ue_dynamic:
        raise AssertionError("dynamic plan metadata is missing on BS or UE")

    bs_plans = {
        frame.metadata["power_control"]["plan_id"]:
        frame.metadata["power_control"]
        for frame in bs_dynamic
    }
    ue_plans = {
        frame.metadata["power_control"]["plan_id"]:
        frame.metadata["power_control"]
        for frame in ue_dynamic
    }
    shared_plan_ids = sorted(set(bs_plans) & set(ue_plans))
    if not shared_plan_ids:
        raise AssertionError("BS/UE captures contain no common activated plan ID")
    plan_id = shared_plan_ids[-1]
    bs_plan = bs_plans[plan_id]
    ue_plan = ue_plans[plan_id]
    if not all(name == "256QAM" for name in bs_plan["constellation_names"]):
        raise AssertionError("live Phase4 BS plan did not exercise 256QAM")
    if not all(name == "256QAM" for name in ue_plan["constellation_names"]):
        raise AssertionError("live Phase4 UE plan did not exercise 256QAM")
    if not all(
        frame.metadata["waveform"].get("modulation") == "per_subcarrier"
        for frame in bs_dynamic
    ):
        raise AssertionError("BS dynamic waveform metadata is not per_subcarrier")
    if not any(frame.metadata.get("rx_packets") for frame in ue_dynamic):
        raise AssertionError("UE decoded no payload after dynamic activation")

    print(
        "Power_Control_Phase4 live simulation passed: "
        f"plan_id={plan_id} "
        f"bs_dynamic_frames={len(bs_dynamic)} "
        f"ue_dynamic_frames={len(ue_dynamic)}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

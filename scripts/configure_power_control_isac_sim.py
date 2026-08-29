#!/usr/bin/env python3
"""Generate one full-ISAC dynamic power-control simulation point."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

CHANNEL_PROFILES = {
    "flat_awgn": [(0, 0.0, 0.0)],
    "mild_tdl": [(0, 0.0, 0.0), (3, -4.0, 35.0), (9, -8.0, -70.0)],
    "deep_notch_tdl": [(0, 0.0, 0.0), (5, -1.5, 180.0)],
    "graded_multitap_tdl": [
        (0, 0.0, 0.0),
        (2, -2.0, 165.0),
        (6, -5.0, 70.0),
        (13, -8.0, -110.0),
        (23, -12.0, 25.0),
    ],
}


def _scaled_taps(profile: str, snr_db: float) -> list[dict[str, float | int]]:
    """Set UE-active-window RX SNR; DL/sensing use simulator SNR control."""
    source = CHANNEL_PROFILES[profile]
    relative_power = sum(10.0 ** (gain_db / 10.0) for _, gain_db, _ in source)
    # The current normalized UE TDD waveform is about -12.5 dBFS RMS in its
    # active window. With -70 dBFS AWGN this makes total tap gain SNR-57.5 dB.
    desired_total_gain_db = snr_db - 57.5
    offset_db = desired_total_gain_db - 10.0 * math.log10(relative_power)
    return [
        {
            "delay_samples": delay,
            "gain_db": float(gain_db + offset_db),
            "phase_deg": phase_deg,
        }
        for delay, gain_db, phase_deg in source
    ]


def configure(
    bs_template: Path,
    ue_template: Path,
    bs_output: Path,
    ue_output: Path,
    recording: Path,
    profile: str,
    snr_db: float,
    bs_frame_stride: int,
    bs_max_frames: int,
    ue_frame_stride: int,
    ue_max_frames: int,
    capture_mode: str,
    minimum_average_rate: float,
    sensing_csi_source: str,
    activation_lead_frames: int,
    sensing_symbol_stride: int,
    record_start_frame: int,
) -> dict[str, object]:
    import yaml

    bs = yaml.safe_load(bs_template.read_text(encoding="utf-8"))
    ue = yaml.safe_load(ue_template.read_text(encoding="utf-8"))
    if sensing_csi_source == "monostatic" and capture_mode == "communication":
        raise ValueError("monostatic sensing CSI requires sensing or isac capture mode")
    token = f"{profile}_snr{snr_db:g}_{sensing_csi_source}".replace(".", "p")
    session = f"oisac_pc_{token}"
    taps = _scaled_taps(profile, snr_db)
    bs["simulation"].update(
        {
            "session": session,
            "enable_comm_rx": True,
            "enable_sensing_rx": True,
            "enable_uplink": True,
            "noise_power_dbfs": -70.0,
            "snr_control_enable": True,
            "target_snr_db": float(snr_db),
            "cfo_hz": 0.0,
            "sample_rate_offset_ppm": 0.0,
            "timing_offset_samples": 0,
            "comm_multipath_taps": taps,
        }
    )
    ue["simulation"].update(
        {"session": session, "sample_rate_offset_ppm": 0.0, "pacing_enabled": True}
    )
    ue["sync_tracking"]["predictive_delay"] = False

    bs["power_control"] = {
        "enabled": True,
        "optimizer_enabled": True,
        "optimizer_sensing_mode": "MF",
        "optimizer_sensing_csi_source": sensing_csi_source,
        "optimizer_average_power": 6.0,
        "optimizer_peak_power": 10.0,
        "optimizer_minimum_average_rate": float(minimum_average_rate),
        "optimizer_ber_threshold": 0.0001,
        # Paper Case 2 operating point. ChannelSimulator independently applies
        # the requested sweep SNR to the received waveform.
        "optimizer_communication_noise": 0.0094,
        "optimizer_coherent_symbols": 16,
        "optimizer_bilevel_max_iterations": 5000,
        "optimizer_dual_search_rate_samples": 201,
        "optimizer_dual_search_power_samples": 301,
        "csi_ewma_alpha": 0.25,
        "csi_min_observations": 128,
        "optimizer_update_interval_frames": 256,
        "csi_normalize_mean_gain": True,
        "csi_target_mean_gain": 1.0,
        "csi_channel_gain_floor": 1.0e-12,
        "optimizer_monostatic_channel": 0,
        "optimizer_joint_csi_max_age_frames": 256,
        "optimizer_activation_lead_frames": activation_lead_frames,
        "optimizer_plan_id_base": 3000,
        "dynamic_enabled": True,
        "dynamic_announcement_interval_frames": 16,
        "dynamic_maximum_announcement_retries": 128,
    }
    ue["power_control"] = {
        "enabled": True,
        "optimizer_enabled": False,
        "dynamic_enabled": True,
        "dynamic_announcement_interval_frames": 16,
        "dynamic_maximum_announcement_retries": 128,
    }

    sensing_enabled = capture_mode in {"sensing", "isac"}
    bs["simulation"]["enable_sensing_rx"] = sensing_enabled
    bs["sensing"]["rx_channel_count"] = 1 if sensing_enabled else 0
    bs["sensing"]["rx_channels"] = bs["sensing"]["rx_channels"][:1] if sensing_enabled else []
    bs["sensing"]["backend_processing_enabled"] = False
    bs["sensing"]["symbol_stride"] = sensing_symbol_stride
    bs["network_output"]["mono_sensing_output_enabled"] = False
    ue["sensing"]["bi_enabled"] = sensing_enabled
    ue["sensing"]["backend_processing_enabled"] = False
    ue["sensing"]["symbol_stride"] = sensing_symbol_stride
    ue["network_output"]["bi_sensing_output_enabled"] = False
    recorder_profile = {
        "communication": "communication_full",
        "sensing": "sensing_full",
        "isac": "isac_full",
    }[capture_mode]

    for node, side, stride, limit in (
        (bs, "bs", bs_frame_stride, bs_max_frames),
        (ue, "ue", ue_frame_stride, ue_max_frames),
    ):
        recorder = node["offline_recorder"]
        recorder.update(
            {
                "enable": True,
                "output_dir": str(recording),
                "dataset_id": f"{token}_{side}",
                "node_id": f"{side}0",
                "profile": recorder_profile,
                "queue_capacity_frames": 1024,
                "start_trigger": (
                    "immediate" if record_start_frame > 0 else "first_payload"
                ),
                "start_frame": record_start_frame,
                "max_frames": limit,
                "frame_stride": stride,
                "drop_policy": "drop_newest",
                "yaml_snapshots": ["BS.yaml", "UE.yaml"],
            }
        )

    bs_output.write_text(yaml.safe_dump(bs, sort_keys=False), encoding="utf-8")
    ue_output.write_text(yaml.safe_dump(ue, sort_keys=False), encoding="utf-8")
    manifest: dict[str, object] = {
        "experiment": "Power Control full-ISAC channel/SNR validation",
        "capture_mode": capture_mode,
        "channel_profile": profile,
        "target_snr_db": float(snr_db),
        "noise_power_dbfs": -70.0,
        "communication_taps": taps,
        "directions": [
            "BS monostatic sensing",
            "UE bistatic sensing",
            "BS-to-UE downlink communication",
            "UE-to-BS uplink communication",
        ],
        "power_control": {
            "mode": "dynamic constellation and power control",
            "sensing_csi_source": sensing_csi_source,
            "average_power_limit": 6.0,
            "peak_power_limit": 10.0,
            "minimum_average_rate": float(minimum_average_rate),
        },
        "recording_window": {
            "bs_frame_stride": bs_frame_stride,
            "bs_max_frames_per_role": bs_max_frames,
            "ue_frame_stride": ue_frame_stride,
            "ue_max_frames_per_role": ue_max_frames,
        },
    }
    (recording / "run.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bs-template", type=Path, required=True)
    parser.add_argument("--ue-template", type=Path, required=True)
    parser.add_argument("--bs-output", type=Path, required=True)
    parser.add_argument("--ue-output", type=Path, required=True)
    parser.add_argument("--recording", type=Path, required=True)
    parser.add_argument("--channel-profile", choices=sorted(CHANNEL_PROFILES), required=True)
    parser.add_argument("--snr-db", type=float, required=True)
    parser.add_argument("--bs-frame-stride", type=int, default=1)
    parser.add_argument("--bs-max-frames", type=int, default=1000)
    parser.add_argument("--ue-frame-stride", type=int, default=1)
    parser.add_argument("--ue-max-frames", type=int, default=1000)
    parser.add_argument(
        "--capture-mode",
        choices=("communication", "sensing", "isac"),
        required=True,
    )
    parser.add_argument("--minimum-average-rate", type=float, default=6.0)
    parser.add_argument(
        "--sensing-csi-source",
        choices=("analytic", "monostatic"),
        default="analytic",
    )
    parser.add_argument("--activation-lead-frames", type=int, default=1024)
    parser.add_argument("--sensing-symbol-stride", type=int, default=20)
    parser.add_argument("--record-start-frame", type=int, default=0)
    args = parser.parse_args()
    args.recording.mkdir(parents=True, exist_ok=True)
    configure(
        args.bs_template,
        args.ue_template,
        args.bs_output,
        args.ue_output,
        args.recording.resolve(),
        args.channel_profile,
        args.snr_db,
        args.bs_frame_stride,
        args.bs_max_frames,
        args.ue_frame_stride,
        args.ue_max_frames,
        args.capture_mode,
        args.minimum_average_rate,
        args.sensing_csi_source,
        args.activation_lead_frames,
        args.sensing_symbol_stride,
        args.record_start_frame,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

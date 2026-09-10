#!/usr/bin/env python3
"""Generate a BS-only monostatic dynamic Power Control simulation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from configure_power_control_isac_sim import _scaled_taps


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bs-template", type=Path, required=True)
    parser.add_argument("--bs-output", type=Path, required=True)
    parser.add_argument("--recording", type=Path, required=True)
    parser.add_argument(
        "--channel-profile",
        choices=("deep_notch_tdl", "flat_awgn", "graded_multitap_tdl", "mild_tdl"),
        required=True,
    )
    parser.add_argument("--snr-db", type=float, required=True)
    parser.add_argument("--activation-lead-frames", type=int, default=256)
    parser.add_argument("--record-start-frame", type=int, default=300)
    parser.add_argument("--max-frames", type=int, default=120)
    parser.add_argument("--minimum-average-rate", type=float, default=6.0)
    parser.add_argument("--sensing-symbol-stride", type=int, default=2)
    parser.add_argument("--optimizer-update-interval", type=int, default=64)
    parser.add_argument("--optimizer-iterations", type=int, default=5000)
    parser.add_argument("--optimizer-rate-samples", type=int, default=201)
    parser.add_argument("--optimizer-power-samples", type=int, default=301)
    parser.add_argument("--average-power", type=float, default=6.0)
    parser.add_argument("--peak-power", type=float, default=10.0)
    parser.add_argument("--sample-rate", type=float, default=None)
    parser.add_argument("--sensing-scene", choices=("template", "two_path_notch"), default="template")
    parser.add_argument("--sensing-backend", action="store_true")
    args = parser.parse_args()

    import yaml

    args.recording.mkdir(parents=True, exist_ok=True)
    bs = yaml.safe_load(args.bs_template.read_text(encoding="utf-8"))
    if args.sample_rate is not None:
        bs["rf_sampling"]["sample_rate"] = args.sample_rate
        bs["rf_sampling"]["bandwidth"] = args.sample_rate
    token = f"standalone_{args.channel_profile}_snr{args.snr_db:g}".replace(".", "p")
    bs["simulation"].update(
        {
            "session": f"oisac_pc_{token}",
            "enable_comm_rx": False,
            "enable_sensing_rx": True,
            "enable_uplink": False,
            "noise_power_dbfs": -70.0,
            "snr_control_enable": True,
            "target_snr_db": args.snr_db,
            "cfo_hz": 0.0,
            "sample_rate_offset_ppm": 0.0,
            "timing_offset_samples": 0,
            "comm_multipath_taps": _scaled_taps(
                args.channel_profile, args.snr_db
            ),
        }
    )
    if args.sensing_scene == "two_path_notch":
        # Equal stationary reflections create persistent frequency nulls in
        # monostatic CSI; communication taps do not affect this RX path.
        bs["simulation"]["targets"] = [
            {"range_m": 0.0, "velocity_mps": 0.0, "gain_db": -32.0, "angle_deg": 0.0},
            {"range_m": 150.0, "velocity_mps": 0.0, "gain_db": -32.0, "angle_deg": 0.0},
            {"range_m": 225.0, "velocity_mps": 5.0, "gain_db": -46.0, "angle_deg": 0.0},
        ]
    bs["power_control"] = {
        "enabled": True,
        "optimizer_enabled": True,
        "optimizer_sensing_mode": "MF",
        "optimizer_sensing_csi_source": "monostatic",
        "optimizer_standalone_monostatic": True,
        "optimizer_average_power": args.average_power,
        "optimizer_peak_power": args.peak_power,
        "optimizer_minimum_average_rate": args.minimum_average_rate,
        "optimizer_ber_threshold": 0.0001,
        "optimizer_communication_noise": 0.0094,
        "optimizer_coherent_symbols": 16,
        "optimizer_bilevel_max_iterations": args.optimizer_iterations,
        "optimizer_dual_search_rate_samples": args.optimizer_rate_samples,
        "optimizer_dual_search_power_samples": args.optimizer_power_samples,
        "csi_ewma_alpha": 0.25,
        "csi_min_observations": 8,
        "optimizer_update_interval_frames": args.optimizer_update_interval,
        "csi_normalize_mean_gain": True,
        "csi_target_mean_gain": 1.0,
        "csi_channel_gain_floor": 1.0e-12,
        "optimizer_monostatic_channel": 0,
        "optimizer_joint_csi_max_age_frames": 256,
        "optimizer_activation_lead_frames": args.activation_lead_frames,
        "optimizer_plan_id_base": 4000,
        "dynamic_enabled": True,
        "dynamic_announcement_interval_frames": 16,
        "dynamic_maximum_announcement_retries": 128,
    }
    bs["uplink"]["enabled"] = False
    bs["cpu_cores"]["uplink_cpu_cores"] = []
    bs["sensing"]["rx_channel_count"] = 1
    bs["sensing"]["rx_channels"] = bs["sensing"]["rx_channels"][:1]
    bs["sensing"]["backend_processing_enabled"] = args.sensing_backend
    bs["sensing"]["symbol_stride"] = args.sensing_symbol_stride
    bs["network_output"]["mono_sensing_output_enabled"] = False
    bs["offline_recorder"].update(
        {
            "enable": True,
            "output_dir": str(args.recording.resolve()),
            "dataset_id": f"{token}_bs",
            "node_id": "bs0",
            "profile": "isac_full",
            "queue_capacity_frames": 1024,
            "start_trigger": "immediate",
            "start_frame": args.record_start_frame,
            "max_frames": args.max_frames,
            "frame_stride": 1,
            "drop_policy": "drop_newest",
            "yaml_snapshots": ["BS.yaml"],
        }
    )
    args.bs_output.write_text(yaml.safe_dump(bs, sort_keys=False), encoding="utf-8")
    (args.recording / "run.json").write_text(
        json.dumps(
            {
                "experiment": "standalone BS monostatic dynamic Power Control",
                "channel_profile": args.channel_profile,
                "target_snr_db": args.snr_db,
                "minimum_average_rate": args.minimum_average_rate,
                "sensing_scene": args.sensing_scene,
                "sensing_symbol_stride": args.sensing_symbol_stride,
                "sample_rate": bs["rf_sampling"]["sample_rate"],
                "dataset_id": f"{token}_bs",
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

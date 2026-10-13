#!/usr/bin/env python3
"""Prepare a NEW full-data, DL-only QPSK capture; never starts a radio."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import zipfile
import yaml

from experiment_config import hardware_config, ROOT
from recording_contract import config_issues


def configure_pair(bs, ue, run_id, frames=512, raw_batches=4096):
    if frames < 20 or raw_batches < frames:
        raise ValueError("frames must be >= 20 and raw-batches >= frames")
    for side, cfg in (("BS", bs), ("UE", ue)):
        cfg["power_control"] = dict(enabled=False, optimizer_enabled=False, dynamic_enabled=False)
        cfg["uplink"].update(enabled=False, symbol_count=0, guard_symbols=0, arq_enabled=False)
        cfg["downlink"]["arq_enabled"] = False
        cfg["logging"] = dict(default_level="warn", timestamps=True, force_error=True,
                              modules={"offline": "info", "sync": "info", "radio": "info"})
        cfg["offline_recorder"] = dict(enable=True, output_dir="./recordings",
            dataset_id=run_id + "_" + side.lower(), node_id=side.lower() + "0",
            profile="isac_full", start_trigger="first_payload", start_frame=0,
            max_frames=frames, frame_stride=1, queue_capacity_frames=256,
            drop_policy="stop_recording", save_raw_iq=True, save_grid=True,
            save_bits=True, save_channel=True, save_llr=True, save_rd=True,
            yaml_snapshots=["BS.yaml", "UE.yaml", "capture_manifest.json"])
    bs["sensing"].update(rx_channel_count=1, rx_channels=bs["sensing"]["rx_channels"][:1],
        backend_processing_enabled=True, mti_enabled=False,
        view_range_bins=bs["sensing"]["range_fft_size"],
        view_doppler_bins=bs["sensing"]["doppler_fft_size"])
    ue["sensing"].update(bi_enabled=False, backend_processing_enabled=False)
    ue["rf_sampling"]["rx_agc_enable"] = False
    ue["offline_recorder"].update(capture_rx_stream_raw_iq=True, rx_stream_max_batches=raw_batches,
        capture_pre_sync_raw_iq=True, pre_sync_start_batch=0, pre_sync_max_batches=32,
        pre_sync_batch_stride=1, pre_sync_stop_after_normal=True)
    issues = config_issues(bs, ue)
    if issues:
        raise ValueError("; ".join(issues))
    return bs, ue


def prepare(output, run_id, frames=512, raw_batches=4096, bs_base=None, ue_base=None):
    if not run_id or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in run_id):
        raise ValueError("run-id must contain only ASCII letters, digits, '_' or '-'")
    bs = yaml.safe_load(bs_base.read_text(encoding="utf-8")) if bs_base else hardware_config("BS", "baseline")
    ue = yaml.safe_load(ue_base.read_text(encoding="utf-8")) if ue_base else hardware_config("UE", "baseline")
    configure_pair(bs, ue, run_id, frames, raw_batches)
    # Snapshot waveform/codec definitions as well as their hashes: a dirty Git
    # revision alone cannot identify what was used by a future standalone tool.
    sources = ["LDPC_504_1008.alist", "LDPC_504_1008G.alist",
               "include/Common.hpp", "include/OFDMCore.hpp", "include/LdpcPacketFlags.hpp",
               "src/power_control/Constellation.cpp", "src/power_control/Phase1Modem.cpp",
               "src/LDPCCodec.cpp"]
    contents = {name: (ROOT / name).read_bytes() for name in sources}
    output.mkdir(parents=True, exist_ok=False)
    hashes = {}
    for name in sources:
        source = ROOT / name
        data = contents[name]
        hashes[name] = hashlib.sha256(data).hexdigest()
        shutil.copyfile(source, output / source.name)
        for cfg in (bs, ue):
            cfg["offline_recorder"]["yaml_snapshots"].append(source.name)
    with zipfile.ZipFile(output / "capture_source.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for folder in (ROOT / name for name in ("src", "include", "tests", "offline", "scripts", "config")):
            for source in sorted(folder.rglob("*")):
                if source.is_file() and "__pycache__" not in source.parts:
                    archive.write(source, str(source.relative_to(ROOT)))
        archive.write(ROOT / "CMakeLists.txt", "CMakeLists.txt")
        for source in sources:
            if "/" not in source:
                archive.write(ROOT / source, source)
    hashes["capture_source.zip"] = hashlib.sha256((output / "capture_source.zip").read_bytes()).hexdigest()
    for cfg in (bs, ue):
        cfg["offline_recorder"]["yaml_snapshots"].append("capture_source.zip")
    result = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
    manifest = dict(contract="openisac-channel-capture-v1", run_id=run_id,
        git_commit=result.stdout.strip() or "unknown", source_sha256=hashes,
        topology="BS monostatic + UE downlink only", baseline="QPSK uniform power",
        raw_stream_stage="radio_rx_pre_clock_tracking", scene="unlabelled",
        target_distance_m=None, actual_rf_power_dbm=None,
        note="Fill scene/distance/power from physical measurements; software cannot infer them.")
    (output / "capture_manifest.json").write_text(json.dumps(manifest, indent=2)+"\n", encoding="utf-8")
    for side, cfg in (("BS", bs), ("UE", ue)):
        (output / f"{side}.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")
    return bs, ue


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--frames", type=int, default=512)
    parser.add_argument("--raw-batches", type=int, default=4096)
    parser.add_argument("--bs-base", type=Path)
    parser.add_argument("--ue-base", type=Path)
    args = parser.parse_args()
    prepare(args.output, args.run_id, args.frames, args.raw_batches, args.bs_base, args.ue_base)
    print(args.output.resolve())

if __name__ == "__main__":
    main()

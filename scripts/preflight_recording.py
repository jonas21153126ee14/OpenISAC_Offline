#!/usr/bin/env python3
"""Validate a monostatic BS or BS/UE recording pair and estimate disk capacity."""

from __future__ import annotations

import argparse
import math
import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

@dataclass(frozen=True)
class CapacityEstimate:
    bs_communication_bytes: int
    bs_sensing_bytes: int
    ue_communication_bytes: int
    ue_sensing_bytes: int
    ue_pre_sync_bytes: int
    metadata_bytes: int
    ue_rx_stream_bytes: int = 0

    @property
    def total_bytes(self) -> int:
        return (
            self.bs_communication_bytes
            + self.bs_sensing_bytes
            + self.ue_communication_bytes
            + self.ue_sensing_bytes
            + self.ue_pre_sync_bytes
            + self.metadata_bytes
            + self.ue_rx_stream_bytes
        )


def _mapping(value: Any, name: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{name} 必須是 YAML mapping")
    return value


def _positive_int(section: dict[str, Any], key: str, *, allow_zero: bool = False) -> int:
    value = section.get(key)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ValueError(f"{key} 必須是整數")
    if value < 0 or (value == 0 and not allow_zero):
        qualifier = "非負" if allow_zero else "正"
        raise ValueError(f"{key} 必須是{qualifier}整數")
    return value


def load_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml
    except ImportError as exc:
        raise RuntimeError(
            "缺少 PyYAML；請先依 Start Guide 安裝專案 Python 相依套件"
        ) from exc
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    return _mapping(value, str(path))


def _recorder_features(recorder: dict[str, Any]) -> dict[str, bool]:
    profile = recorder.get("profile", "isac_full")
    if not isinstance(profile, str):
        raise ValueError("offline_recorder.profile 必須是字串")
    valid_profiles = {
        "metadata_only",
        "communication_minimal",
        "communication_full",
        "sensing_paired",
        "sensing_full",
        "isac_full",
        "tx_only",
        "rx_only",
    }
    if profile not in valid_profiles:
        raise ValueError(f"未知的 offline_recorder.profile：{profile}")

    features = {
        "raw_iq": profile in {
            "communication_full", "sensing_paired", "sensing_full",
            "isac_full", "tx_only", "rx_only",
        },
        "grid": profile != "metadata_only",
        "bits": profile in {
            "communication_minimal", "communication_full", "isac_full",
            "tx_only", "rx_only",
        },
        "channel": profile in {
            "communication_minimal", "communication_full", "sensing_paired",
            "sensing_full", "isac_full", "rx_only",
        },
        "llr": profile in {
            "communication_minimal", "communication_full", "isac_full", "rx_only",
        },
        "rd": profile in {"sensing_full", "isac_full"},
        "communication": profile not in {"sensing_paired", "sensing_full"},
        "tx": profile not in {"sensing_paired", "sensing_full", "rx_only"},
        "rx": profile not in {"sensing_paired", "sensing_full", "tx_only"},
        "sensing": profile in {"sensing_paired", "sensing_full", "isac_full"},
    }
    for yaml_key, feature_key in (
        ("save_raw_iq", "raw_iq"),
        ("save_grid", "grid"),
        ("save_bits", "bits"),
        ("save_channel", "channel"),
        ("save_llr", "llr"),
        ("save_rd", "rd"),
    ):
        if yaml_key not in recorder:
            continue
        value = recorder[yaml_key]
        if not isinstance(value, bool):
            raise ValueError(f"offline_recorder.{yaml_key} 必須是布林值")
        features[feature_key] = value
    return features


def estimate_capacity(
    bs: dict[str, Any],
    ue: dict[str, Any] | None = None,
    *,
    assume_max_frames: int | None = None,
) -> CapacityEstimate:
    """Return a conservative profile-aware disk estimate."""

    bs_ofdm = _mapping(bs.get("ofdm_frame"), "BS.ofdm_frame")
    fft_size = _positive_int(bs_ofdm, "fft_size")
    cp_length = _positive_int(bs_ofdm, "cp_length", allow_zero=True)
    symbols = _positive_int(bs_ofdm, "num_symbols")
    if ue is not None:
        ue_ofdm = _mapping(ue.get("ofdm_frame"), "UE.ofdm_frame")
        if (
            _positive_int(ue_ofdm, "fft_size") != fft_size
            or _positive_int(ue_ofdm, "cp_length", allow_zero=True) != cp_length
            or _positive_int(ue_ofdm, "num_symbols") != symbols
        ):
            raise ValueError("BS 與 UE 的 fft_size/cp_length/num_symbols 必須一致")

    bs_rec = _mapping(bs.get("offline_recorder"), "BS.offline_recorder")
    limits: list[int] = []
    recorder_items = [("BS", bs_rec)]
    if ue is not None:
        recorder_items.append(
            ("UE", _mapping(ue.get("offline_recorder"), "UE.offline_recorder"))
        )
    for label, recorder in recorder_items:
        maximum = _positive_int(recorder, "max_frames", allow_zero=True)
        if maximum == 0:
            if assume_max_frames is None or assume_max_frames <= 0:
                raise ValueError(
                    f"{label}.offline_recorder.max_frames=0 無法估算上限；"
                    "請設定有限值或使用 --assume-max-frames"
                )
            maximum = assume_max_frames
        limits.append(maximum)

    bs_max = limits[0]
    ue_max = limits[1] if ue is not None else 0
    grid_re = fft_size * symbols
    frame_samples = (fft_size + cp_length) * symbols
    bs_features = _recorder_features(bs_rec)
    ue_features = (
        _recorder_features(recorder_items[1][1]) if ue is not None else None
    )

    def communication_bytes(features: dict[str, bool], maximum: int) -> tuple[int, int]:
        # Conservative upper bounds per RE. Bits includes information/coded bits,
        # QPSK indices, payload bytes and packet bookkeeping. LLR assumes float32.
        tx_per_frame = (
            (frame_samples * 8 if features["raw_iq"] else 0)
            + (grid_re * 9 if features["grid"] else 0)
            + (grid_re * 5 if features["bits"] else 0)
        )
        rx_per_frame = (
            (frame_samples * 8 if features["raw_iq"] else 0)
            + (grid_re * 16 if features["grid"] else 0)
            + (grid_re * 8 if features["channel"] else 0)
            + (grid_re * 8 if features["llr"] else 0)
            + (grid_re * 3 if features["bits"] else 0)
        )
        tx_total = maximum * tx_per_frame if features["communication"] and features["tx"] else 0
        rx_total = maximum * rx_per_frame if features["communication"] and features["rx"] else 0
        return tx_total + rx_total, int(bool(tx_total)) + int(bool(rx_total))

    bs_communication_bytes, bs_comm_streams = communication_bytes(bs_features, bs_max)
    ue_communication_bytes, ue_comm_streams = (
        communication_bytes(ue_features, ue_max)
        if ue_features is not None
        else (0, 0)
    )

    bs_sensing = _mapping(bs.get("sensing"), "BS.sensing")
    range_fft = _positive_int(bs_sensing, "range_fft_size")
    doppler_fft = _positive_int(bs_sensing, "doppler_fft_size")
    ue_sensing = None
    if ue is not None:
        ue_sensing = _mapping(ue.get("sensing"), "UE.sensing")
        if (
            _positive_int(ue_sensing, "range_fft_size") != range_fft
            or _positive_int(ue_sensing, "doppler_fft_size") != doppler_fft
        ):
            raise ValueError("BS 與 UE 的 range_fft_size/doppler_fft_size 必須一致")
    sensing_batch_elements = 2 * symbols * range_fft + doppler_fft * range_fft
    bs_sensing_pair_bytes = (
        (frame_samples * 8 if bs_features["raw_iq"] else 0)
        + (grid_re * 8 if bs_features["grid"] else 0)
    )
    ue_sensing_pair_bytes = (
        grid_re * 16 if ue_features is not None and ue_features["grid"] else 0
    )
    bs_sensing_batch_bytes = sensing_batch_elements * 8 if bs_features["rd"] else 0
    ue_sensing_batch_bytes = (
        sensing_batch_elements * 8
        if ue_features is not None and ue_features["rd"]
        else 0
    )
    bs_channels = _positive_int(bs_sensing, "rx_channel_count", allow_zero=True)
    ue_bistatic_enabled = bool(
        ue_sensing is not None and ue_sensing.get("bi_enabled", False)
    )
    bs_sensing_streams = bs_channels if bs_features["sensing"] else 0
    ue_sensing_streams = int(
        ue_bistatic_enabled and ue_features is not None and ue_features["sensing"]
    )
    committed_frames = (
        bs_max * (bs_comm_streams + bs_sensing_streams)
        + ue_max * (ue_comm_streams + ue_sensing_streams)
    )
    ue_pre_sync_batches = 0
    if ue is not None:
        ue_rec = recorder_items[1][1]
        capture_pre_sync = ue_rec.get("capture_pre_sync_raw_iq", False)
        if not isinstance(capture_pre_sync, bool):
            raise ValueError("UE.offline_recorder.capture_pre_sync_raw_iq 必須是布林值")
        if capture_pre_sync:
            ue_pre_sync_batches = _positive_int(ue_rec, "pre_sync_max_batches")
            _positive_int(ue_rec, "pre_sync_start_batch", allow_zero=True)
            _positive_int(ue_rec, "pre_sync_batch_stride")
    ue_pre_sync_bytes = ue_pre_sync_batches * (2 * frame_samples) * 8
    raw_batches = 0
    if ue is not None and ue_rec.get("capture_rx_stream_raw_iq", False):
        raw_batches = _positive_int(ue_rec, "rx_stream_max_batches")
    committed_frames += ue_pre_sync_batches
    return CapacityEstimate(
        bs_communication_bytes=bs_communication_bytes,
        bs_sensing_bytes=bs_max * bs_sensing_streams * (
            bs_sensing_pair_bytes + bs_sensing_batch_bytes
        ),
        ue_communication_bytes=ue_communication_bytes,
        ue_sensing_bytes=ue_max * ue_sensing_streams * (
            ue_sensing_pair_bytes + ue_sensing_batch_bytes
        ),
        ue_pre_sync_bytes=ue_pre_sync_bytes,
        # A raw batch includes the last complete recv() call, hence at most
        # one extra OFDM frame for the UE request sizes used by both paths.
        ue_rx_stream_bytes=raw_batches * (2 * frame_samples * 8 + 131072),
        metadata_bytes=committed_frames * 65536,
    )


def _human_size(value: int | float) -> str:
    size = float(value)
    for suffix in ("B", "KiB", "MiB", "GiB", "TiB"):
        if size < 1024.0 or suffix == "TiB":
            return f"{size:.2f} {suffix}"
        size /= 1024.0
    raise AssertionError("unreachable")


def _resolve_output(config: dict[str, Any], launch_dir: Path) -> tuple[Path, Path]:
    recorder = _mapping(config.get("offline_recorder"), "offline_recorder")
    output_value = recorder.get("output_dir")
    dataset_id = recorder.get("dataset_id")
    if not isinstance(output_value, str) or not output_value:
        raise ValueError("offline_recorder.output_dir 必須是非空字串")
    if not isinstance(dataset_id, str) or not dataset_id:
        raise ValueError("offline_recorder.dataset_id 必須是非空字串")
    output = Path(output_value).expanduser()
    if not output.is_absolute():
        output = launch_dir / output
    output = output.resolve()
    return output, output / dataset_id


def _radio_backend(config: dict[str, Any]) -> str:
    radio = config.get("radio", {})
    if radio is None:
        radio = {}
    radio = _mapping(radio, "radio")
    backend = radio.get("radio_backend", "uhd")
    if backend not in {"sim", "uhd"}:
        raise ValueError(f"radio.radio_backend 必須是 sim 或 uhd，目前為 {backend!r}")
    return str(backend)


def _fixed_allocation(config: dict[str, Any]) -> tuple[int, list[str], list[float]]:
    """Resolve the same default/vector/range precedence as Common.hpp."""
    pc = config["power_control"]
    n = int(config["ofdm_frame"]["fft_size"])
    names = list(pc.get("constellations", [pc.get("default_constellation", "QPSK")] * n))
    powers = list(pc.get("power_linear", [pc.get("default_power_linear", 1.0)] * n))
    if n <= 0 or len(names) != n or len(powers) != n:
        raise ValueError("固定配置 constellations／power_linear 長度必須等於 fft_size")
    for row in pc.get("allocations", []):
        if "subcarriers" in row:
            indices = row["subcarriers"]
        else:
            first, last = int(row["first_subcarrier"]), int(row["last_subcarrier"])
            if first < 0 or last < first or last >= n:
                raise ValueError("固定配置 allocation 範圍不合法")
            indices = range(first, last + 1)
        for index in indices:
            if not isinstance(index, int) or not 0 <= index < n:
                raise ValueError("固定配置 allocation subcarrier 超出範圍")
            names[index], powers[index] = row["constellation"], row["power_linear"]
    powers = [float(value) for value in powers]
    if any(not math.isfinite(value) or value <= 0 for value in powers):
        raise ValueError("固定配置 power_linear 必須是有限正數")
    return int(pc.get("plan_id", 0)), names, powers


def _recording_pair_issues(
    bs: dict[str, Any], ue: dict[str, Any], launch_dir: Path
) -> tuple[list[str], list[str]]:
    """Validate runtime-sensitive settings shared by simulation and physical USRP."""

    errors: list[str] = []
    warnings: list[str] = []
    bs_backend = _radio_backend(bs)
    ue_backend = _radio_backend(ue)
    if bs_backend != ue_backend:
        errors.append(f"radio_backend 不一致：BS={bs_backend!r}, UE={ue_backend!r}")
        return errors, warnings

    bs_pc, ue_pc = bs.get("power_control", {}), ue.get("power_control", {})
    if bool(bs_pc.get("enabled", False)) != bool(ue_pc.get("enabled", False)):
        errors.append("BS/UE power_control.enabled 必須一致")
    elif bs_pc.get("enabled", False):
        if bool(bs_pc.get("dynamic_enabled", False)) != bool(ue_pc.get("dynamic_enabled", False)):
            errors.append("BS/UE power_control.dynamic_enabled 必須一致")
        elif all(not pc.get("dynamic_enabled", False) and not pc.get("optimizer_enabled", False)
                 for pc in (bs_pc, ue_pc)):
            try:
                bs_plan, ue_plan = _fixed_allocation(bs), _fixed_allocation(ue)
                for key, left, right in zip(("plan_id", "constellations", "power_linear"), bs_plan, ue_plan):
                    if left != right:
                        errors.append(f"BS/UE 固定配置 power_control.{key} 必須一致")
            except (KeyError, TypeError, ValueError) as error:
                errors.append(f"固定配置無法驗證：{error}")

    for section, keys in (
        ("rf_sampling", ("sample_rate",)),
        ("downlink", ("center_freq",)),
        ("ofdm_frame", ("fft_size", "cp_length", "sync_pos", "num_symbols", "zc_root",
                        "enable_sec_sync_symbol", "enable_cfo_training_sequence",
                        "cfo_training_period_samples", "pilot_positions",
                        "midframe_pilot_symbols", "midframe_pilot_seed")),
    ):
        for key in keys:
            if bs.get(section, {}).get(key) != ue.get(section, {}).get(key):
                errors.append(f"BS/UE {section}.{key} 必須一致")
    for label, config in (("BS", bs), ("UE", ue)):
        ofdm = config.get("ofdm_frame", {})
        sensing = config.get("sensing", {})
        stride = int(sensing.get("symbol_stride", 20))
        symbols = int(ofdm.get("num_symbols", 100))
        cfo_symbol = int(ofdm.get("sync_pos", 1)) + 1
        if (ofdm.get("enable_cfo_training_sequence", False)
                and sensing.get("output_mode", "dense") == "dense"
                and stride > 0 and symbols > cfo_symbol
                and cfo_symbol % math.gcd(stride, symbols) == 0):
            errors.append(f"{label} sensing.symbol_stride={stride} 會取到 CFO training symbol {cfo_symbol}；請使用不重疊的 stride（本實驗為 20）")

    if bs_backend == "sim":
        bs_session = _mapping(bs.get("simulation"), "BS.simulation").get("session")
        ue_session = _mapping(ue.get("simulation"), "UE.simulation").get("session")
        if not isinstance(bs_session, str) or not bs_session:
            errors.append("BS simulation.session 必須是非空字串")
        if bs_session != ue_session:
            errors.append(f"simulation.session 不一致：BS={bs_session!r}, UE={ue_session!r}")
    else:
        n310_nodes: set[str] = set()
        clock_pairs: dict[str, tuple[str, str]] = {}
        for label, config in (("BS", bs), ("UE", ue)):
            usrp = _mapping(config.get("usrp_device"), f"{label}.usrp_device")
            device_args = usrp.get("device_args")
            if not isinstance(device_args, str) or not device_args.strip():
                errors.append(f"{label}.usrp_device.device_args 必須明確指定 USRP")
            clock = config.get("clock_time", usrp)
            clock = _mapping(clock, f"{label}.clock/time")
            clock_source = clock.get("clock_source", "")
            time_source = clock.get("time_source", "")
            clock_pairs[label] = (str(clock_source), str(time_source))
            if clock_source not in {"internal", "external", "gpsdo"}:
                errors.append(
                    f"{label} clock_source={clock_source!r}，必須是 internal/external/gpsdo"
                )
            if time_source not in {"", "internal", "external", "gpsdo"}:
                errors.append(
                    f"{label} time_source={time_source!r}，必須是 internal/external/gpsdo"
                )
            if isinstance(device_args, str) and "type=n3xx" in device_args:
                n310_nodes.add(label)
                if "master_clock_rate=122.88e6" not in device_args:
                    errors.append(
                        f"{label} N310 基線必須使用 master_clock_rate=122.88e6"
                    )
                rf = _mapping(config.get("rf_sampling"), f"{label}.rf_sampling")
                if float(rf.get("sample_rate", 0.0) or 0.0) != 30_720_000.0:
                    errors.append(f"{label} N310 基線 sample_rate 必須是 30720000")
                if label == "BS":
                    downlink = _mapping(config.get("downlink"), "BS.downlink")
                    sensing = _mapping(config.get("sensing"), "BS.sensing")
                    if downlink.get("tx_channel") not in range(4):
                        errors.append("BS N310 tx_channel 必須在 0..3")
                    channels = sensing.get("rx_channels", [])
                    if not isinstance(channels, list) or any(
                        not isinstance(channel, dict)
                        or channel.get("usrp_channel") not in range(4)
                        for channel in channels
                    ):
                        errors.append("BS N310 sensing usrp_channel 必須在 0..3")
                else:
                    downlink = _mapping(config.get("downlink"), "UE.downlink")
                    if downlink.get("rx_channel") not in range(4):
                        errors.append("UE N310 rx_channel 必須在 0..3")
        if n310_nodes == {"BS", "UE"}:
            if clock_pairs.get("BS") != clock_pairs.get("UE"):
                errors.append(
                    "BS/UE N310 clock_source 與 time_source 必須一致："
                    f"BS={clock_pairs.get('BS')}, UE={clock_pairs.get('UE')}"
                )
            elif clock_pairs.get("BS") == ("internal", "internal"):
                warnings.append(
                    "BS/UE 使用獨立 internal/internal：可作短時間啟動與錄製，"
                    "但不能宣稱跨 N310 頻率、秒邊界或相位同步"
                )
            elif clock_pairs.get("BS") != ("external", "external"):
                warnings.append(
                    "BS/UE 未使用 external/external：只有共用 10 MHz 或只有 PPS "
                    "不是完整的雙 N310 相干同步"
                )
        warnings.append(
            "USRP preflight 只能檢查 YAML；仍須執行 uhd_find_devices/uhd_usrp_probe，"
        "並實際確認 clock/time source、RF 衰減與天線接線"
        )

    for label, config in (("BS", bs), ("UE", ue)):
        recorder = _mapping(config.get("offline_recorder"), f"{label}.offline_recorder")
        if recorder.get("enable") is not True:
            errors.append(f"{label}.offline_recorder.enable 必須是 true")
        if recorder.get("start_trigger", "immediate") == "first_payload":
            if recorder.get("start_frame", 0) != 0:
                errors.append(
                    f"{label}.offline_recorder.start_frame 在 first_payload 模式必須是 0"
                )
        if int(recorder.get("queue_capacity_frames", 0) or 0) < 1:
            errors.append(f"{label}.offline_recorder.queue_capacity_frames 必須 >= 1")
        if int(recorder.get("frame_stride", 0) or 0) != 1:
            errors.append(
                f"{label}.offline_recorder.frame_stride 必須是 1，才能可靠保留共同 packet_sequence"
            )
        if label == "UE" and recorder.get("capture_pre_sync_raw_iq", False):
            if int(recorder.get("pre_sync_max_batches", 0) or 0) < 1:
                errors.append("UE.offline_recorder.pre_sync_max_batches 必須 >= 1")
            if int(recorder.get("pre_sync_batch_stride", 0) or 0) < 1:
                errors.append("UE.offline_recorder.pre_sync_batch_stride 必須 >= 1")
        snapshots = recorder.get("yaml_snapshots", [])
        if not isinstance(snapshots, list):
            errors.append(f"{label}.offline_recorder.yaml_snapshots 必須是 list")
        else:
            for snapshot in snapshots:
                if not isinstance(snapshot, str) or not snapshot:
                    errors.append(f"{label}.offline_recorder.yaml_snapshots 含無效路徑")
                    continue
                path = Path(snapshot).expanduser()
                if not path.is_absolute():
                    path = launch_dir / path
                if not path.is_file():
                    errors.append(f"{label} 設定快照不存在：{path.resolve()}")

    bs_uplink = _mapping(bs.get("uplink"), "BS.uplink")
    ue_uplink = _mapping(ue.get("uplink"), "UE.uplink")
    if bool(bs_uplink.get("enabled", False)) != bool(ue_uplink.get("enabled", False)):
        errors.append("BS/UE uplink.enabled 必須一致")
    if bool(bs_uplink.get("enabled", False)):
        if bs_uplink.get("duplex_mode", "tdd") != ue_uplink.get("duplex_mode", "tdd"):
            errors.append("BS/UE uplink.duplex_mode 必須一致")
        for key in ("symbol_start", "symbol_count", "guard_symbols"):
            if bs_uplink.get(key) != ue_uplink.get(key):
                errors.append(f"BS/UE uplink.{key} 必須一致")
    return errors, warnings


def _recording_monostatic_issues(
    bs: dict[str, Any], launch_dir: Path
) -> tuple[list[str], list[str]]:
    """Validate the one-PC/one-N310 sensing-only baseline."""

    errors: list[str] = []
    warnings: list[str] = []
    if _radio_backend(bs) != "uhd":
        errors.append("N310 單站模式必須使用 radio_backend: uhd")

    usrp = _mapping(bs.get("usrp_device"), "BS.usrp_device")
    device_args = usrp.get("device_args")
    if not isinstance(device_args, str) or not device_args.strip():
        errors.append("BS.usrp_device.device_args 必須明確指定 N310")
    elif "type=n3xx" not in device_args:
        errors.append("N310 單站 device_args 必須包含 type=n3xx")
    elif "master_clock_rate=122.88e6" not in device_args:
        errors.append("N310 單站基線必須使用 master_clock_rate=122.88e6")

    rf = _mapping(bs.get("rf_sampling"), "BS.rf_sampling")
    if float(rf.get("sample_rate", 0.0) or 0.0) != 30_720_000.0:
        errors.append("N310 單站基線 sample_rate 必須是 30720000")

    clock = _mapping(bs.get("clock_time"), "BS.clock_time")
    if clock.get("clock_source") != "internal" or clock.get("time_source") != "internal":
        errors.append("單台 N310 基線必須使用 internal/internal；外部參考請依實際接線另行修改")

    uplink = _mapping(bs.get("uplink"), "BS.uplink")
    if bool(uplink.get("enabled", False)):
        errors.append("N310 單站模式不得啟用 UE uplink")

    sensing = _mapping(bs.get("sensing"), "BS.sensing")
    if _positive_int(sensing, "rx_channel_count", allow_zero=True) != 1:
        errors.append("N310 單站模式必須設定一個 sensing RX channel")
    channels = sensing.get("rx_channels")
    if not isinstance(channels, list) or len(channels) != 1:
        errors.append("N310 單站 sensing.rx_channels 必須只有一筆")
    elif (
        channels[0].get("usrp_channel") != 0
        or channels[0].get("rx_antenna") != "RX2"
    ):
        errors.append("N310 單站基線使用 TX channel 0、sensing ch0/RX2")

    recorder = _mapping(bs.get("offline_recorder"), "BS.offline_recorder")
    if recorder.get("enable") is not True:
        errors.append("BS.offline_recorder.enable 必須是 true")
    if recorder.get("profile") != "sensing_full":
        errors.append("N310 單站必須使用 profile: sensing_full，才能完整錄製 TX/RX sensing artifacts")
    if recorder.get("start_trigger") != "immediate":
        errors.append("N310 單站 sensing-only 錄製必須使用 start_trigger: immediate")
    if int(recorder.get("queue_capacity_frames", 0) or 0) < 1:
        errors.append("BS.offline_recorder.queue_capacity_frames 必須 >= 1")
    if int(recorder.get("frame_stride", 0) or 0) != 1:
        errors.append("BS.offline_recorder.frame_stride 必須是 1")
    snapshots = recorder.get("yaml_snapshots")
    if snapshots != ["BS.yaml"]:
        errors.append("N310 單站 yaml_snapshots 必須只包含 BS.yaml")
    else:
        snapshot = (launch_dir / "BS.yaml").resolve()
        if not snapshot.is_file():
            errors.append(f"BS 設定快照不存在：{snapshot}")

    warnings.append(
        "單站 preflight 只能檢查 YAML；仍須執行 uhd_usrp_probe，確認 RF0 TX/RX、RF0 RX2、"
        "衰減器／天線、MTU 9000 與實際 RX 無 overflow"
    )
    return errors, warnings


def _existing_parent(path: Path) -> Path:
    current = path
    while not current.exists() and current.parent != current:
        current = current.parent
    if not current.exists():
        raise FileNotFoundError(f"找不到可檢查容量的上層路徑：{path}")
    return current


def _output_directory_issues(path: Path) -> list[str]:
    parent = _existing_parent(path)
    if not parent.is_dir():
        return [f"錄製 output_dir 的既有路徑不是資料夾：{parent}"]
    if not os.access(parent, os.W_OK | os.X_OK):
        return [f"錄製 output_dir 的上層資料夾不可寫入／存取：{parent}"]
    return []


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="錄製前設定與磁碟容量檢查")
    parser.add_argument("bs_config", nargs="?", type=Path, default=Path("BS.yaml"))
    parser.add_argument("ue_config", nargs="?", type=Path, default=Path("UE.yaml"))
    parser.add_argument(
        "--mode", choices=("pair", "monostatic"), default="pair",
        help="pair=BS/UE 雙站或模擬；monostatic=單一 BS/N310",
    )
    parser.add_argument(
        "--launch-dir", type=Path, default=Path.cwd(),
        help="BS/UE 實際啟動資料夾；相對 output_dir 會以此為基準",
    )
    parser.add_argument("--safety-factor", type=float, default=1.30)
    parser.add_argument("--reserve-gib", type=float, default=2.0)
    parser.add_argument("--assume-max-frames", type=int)
    parser.add_argument("--require-analysis-ready", action="store_true")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        if args.safety_factor < 1.0 or args.reserve_gib < 0.0:
            raise ValueError("safety-factor 必須 >= 1，reserve-gib 必須 >= 0")
        bs = load_yaml(args.bs_config.resolve())
        ue = None if args.mode == "monostatic" else load_yaml(args.ue_config.resolve())
        estimate = estimate_capacity(
            bs, ue, assume_max_frames=args.assume_max_frames
        )
        launch_dir = args.launch_dir.resolve()
        bs_output, bs_dataset = _resolve_output(bs, launch_dir)
        ue_output = None
        ue_dataset = None
        if ue is None:
            errors, warnings = _recording_monostatic_issues(bs, launch_dir)
        else:
            ue_output, ue_dataset = _resolve_output(ue, launch_dir)
            errors, warnings = _recording_pair_issues(bs, ue, launch_dir)
        backend = _radio_backend(bs)
        if args.require_analysis_ready:
            from recording_contract import config_issues
            errors.extend(config_issues(bs, ue))
        for output in {bs_output, ue_output} - {None}:
            errors.extend(_output_directory_issues(output))
        if ue_dataset is not None and bs_dataset == ue_dataset:
            errors.append("BS 與 UE 的 dataset_id 不可相同")
        datasets = [bs_dataset] + ([] if ue_dataset is None else [ue_dataset])
        for dataset in datasets:
            if dataset.exists():
                errors.append(f"資料集路徑已存在，錄製器不會覆寫：{dataset}")

        # Both ready-to-run profiles should land under one experiment parent.
        if ue_output is not None and bs_output != ue_output:
            errors.append(
                f"BS/UE output_dir 不一致：{bs_output} != {ue_output}"
            )

        free = shutil.disk_usage(_existing_parent(bs_output)).free
        required = int(estimate.total_bytes * args.safety_factor)
        reserve = int(args.reserve_gib * (1024 ** 3))
        print("錄製前檢查", flush=True)
        print(f"  BS 通訊估計：{_human_size(estimate.bs_communication_bytes)}", flush=True)
        print(f"  BS 單基地感測估計：{_human_size(estimate.bs_sensing_bytes)}", flush=True)
        print(f"  UE 通訊估計：{_human_size(estimate.ue_communication_bytes)}", flush=True)
        print(f"  UE 雙基地感測估計：{_human_size(estimate.ue_sensing_bytes)}", flush=True)
        print(f"  UE 同步前 raw IQ：{_human_size(estimate.ue_pre_sync_bytes)}", flush=True)
        print(f"  UE 補償前原始收流：{_human_size(estimate.ue_rx_stream_bytes)}", flush=True)
        print(f"  Metadata 估計：{_human_size(estimate.metadata_bytes)}", flush=True)
        print(f"  加安全係數後：{_human_size(required)}", flush=True)
        print(f"  磁碟可用：{_human_size(free)}", flush=True)
        print(f"  Radio backend：{backend}", flush=True)
        for message in warnings:
            print(f"[警告] {message}", flush=True)
        if free - reserve < required:
            errors.append(
                "磁碟容量不足：扣除保留空間後，無法容納安全係數後的估計量"
            )
        if errors:
            for message in errors:
                print(f"[錯誤] {message}", file=sys.stderr, flush=True)
            print("錄製前檢查失敗；請先修正以上問題。", file=sys.stderr, flush=True)
            return 2
        print(f"  BS Dataset：{bs_dataset}", flush=True)
        if ue_dataset is not None:
            print(f"  UE Dataset：{ue_dataset}", flush=True)
        if args.mode == "monostatic":
            print("錄製前檢查成功，可以在完成 N310 單站 RF 檢查後只啟動 BS。", flush=True)
        elif backend == "sim":
            print("錄製前檢查成功，可以啟動 ChannelSimulator、BS、UE。", flush=True)
        else:
            print("錄製前檢查成功，可以在完成硬體檢查後啟動 BS、UE。", flush=True)
        return 0
    except Exception as exc:
        print(f"[錯誤] 錄製前檢查無法完成：{exc}", file=sys.stderr, flush=True)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

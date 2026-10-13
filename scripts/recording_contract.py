"""Recording input checks only; no channel fitting or A/B performance analysis."""
from collections import Counter
from pathlib import Path

from preflight_recording import _recorder_features, _recording_pair_issues


def config_issues(bs, ue):
    errors = []
    if ue is None:
        return ["完整離線輸入需要 BS TX/回波與 UE RX 兩端設定"]
    for side, cfg in (("BS", bs), ("UE", ue)):
        rec = cfg.get("offline_recorder", {})
        features = _recorder_features(rec)
        if not rec.get("enable") or rec.get("frame_stride") != 1 or rec.get("max_frames", 0) < 1:
            errors.append(f"{side}: 完整錄製須 enable=true、frame_stride=1、有限 max_frames")
        for key in ("raw_iq", "grid", "bits", "channel", "llr"):
            if not features[key]:
                errors.append(f"{side}: 離線分析缺少 {key} 錄製")
        if not features["communication"] or (side == "BS" and not features["sensing"]):
            errors.append(f"{side}: profile 未包含必要通訊/感測 role")
        if rec.get("drop_policy") != "stop_recording":
            errors.append(f"{side}: 完整錄製必須用 drop_policy=stop_recording")
        if not {"BS.yaml", "UE.yaml", "capture_manifest.json"}.issubset(rec.get("yaml_snapshots", [])):
            errors.append(f"{side}: 缺少兩端設定與 capture_manifest.json 快照")
        if cfg.get("uplink", {}).get("enabled"):
            errors.append(f"{side}: 本錄製範圍必須關閉 uplink")
    if ue.get("sensing", {}).get("bi_enabled"):
        errors.append("UE: 本錄製範圍必須關閉 bistatic sensing")
    if ue.get("rf_sampling", {}).get("rx_agc_enable"):
        errors.append("UE: 通道錄製須固定 RX gain")
    if not ue.get("offline_recorder", {}).get("capture_rx_stream_raw_iq"):
        errors.append("UE: 須保存補償前 capture_rx_stream_raw_iq")
    sensing = bs.get("sensing", {})
    if sensing.get("rx_channel_count") != 1:
        errors.append("BS: 須有一個 monostatic RX channel")
    if not sensing.get("backend_processing_enabled") or not _recorder_features(bs["offline_recorder"])["rd"]:
        errors.append("BS: 須保存 runtime RD 供獨立軟體核對")
    if sensing.get("view_range_bins", sensing.get("range_fft_size")) != sensing.get("range_fft_size"):
        errors.append("BS: RD 錄製不可裁切 range bins")
    if sensing.get("view_doppler_bins", sensing.get("doppler_fft_size")) != sensing.get("doppler_fft_size"):
        errors.append("BS: RD 錄製不可裁切 Doppler bins")
    return errors


def inspect_inputs(roots):
    from offline import DatasetLoader, schema
    import yaml

    errors, counts = [], Counter()
    tx_packets, rx_packets, raw_intervals, rx_intervals = {}, [], [], []
    tx_air, paired_air, cpi_symbols = set(), set(), []
    common_configs = {}

    def fail(code, path, detail):
        errors.append(dict(severity="error", code=code, message=f"{path}: {detail}"))

    def require(frame, names):
        absent = sorted(set(names) - set(frame.metadata.get("artifacts", {})))
        if absent:
            fail("missing_analysis_artifacts", frame.path, ", ".join(absent))

    for root in roots:
        root = Path(root)
        loader = DatasetLoader(root, validate=False)
        configs = {}
        for side in ("BS", "UE"):
            path = root / "configs" / f"{side}.yaml"
            if path.is_file():
                configs[side] = yaml.safe_load(path.read_text(encoding="utf-8"))
                if side in common_configs and configs[side] != common_configs[side]:
                    fail("conflicting_config_snapshots", path, "兩端 Dataset 的設定快照不同")
                common_configs[side] = configs[side]
        if len(configs) == 2:
            for issue in config_issues(configs["BS"], configs["UE"]):
                fail("analysis_config", root, issue)
            pair_errors, _ = _recording_pair_issues(configs["BS"], configs["UE"], root / "configs")
            for issue in pair_errors:
                fail("analysis_config", root, issue)
        else:
            fail("analysis_config", root, "缺少 BS/UE YAML")
        if not (root / "configs/capture_manifest.json").is_file():
            fail("missing_capture_manifest", root, "缺少原始碼/LDPC 資產版本清單")
        for frame in loader.list_frames():
            m = frame.metadata
            role, kind = m["role"], m.get("record_kind")
            counts[role + ":" + str(kind)] += 1
            air = m.get("identity", {}).get("air_frame_seq", m.get("air_frame_seq"))
            # Dataset stores identity fields in a nested identity object.
            identity = m.get("identity", m)
            stream = m.get("stream", {})
            if stream and (not stream.get("complete") or stream.get("metadata_entries_dropped", 0)):
                fail("incomplete_stream", frame.path, "stream incomplete / metadata lost")
            for c in stream.get("chunks", []):
                if c.get("error_code") not in ("NONE", "timeout") or c.get("out_of_sequence"):
                    fail("radio_stream_error", frame.path, str(c.get("error_code")))
            if role == schema.ROLE_BS_DOWNLINK_TX:
                require(frame, ("tx_raw_iq", "tx_symbol_grid", "tx_resource_type"))
                if not m.get("tx_send_complete", False):
                    fail("incomplete_tx", frame.path, "TX 未完整送出")
                if air is not None:
                    tx_air.add(air)
                packets = [p for p in m.get("tx_packets", []) if p["flags"] in schema.USER_PAYLOAD_PACKET_FLAGS]
                if packets:
                    require(frame, ("tx_payload", "tx_bits", "tx_coded_bits"))
                    payload = frame.load_bytes("tx_payload") or b""
                    for p in packets:
                        seq = p["packet_sequence"]
                        if seq in tx_packets:
                            fail("ambiguous_packet_sequence", frame.path, str(seq))
                        tx_packets[seq] = payload[p["payload_offset"]:p["payload_offset"]+p["payload_size"]]
            elif role == schema.ROLE_UE_DOWNLINK_RX:
                require(frame, ("rx_raw_iq", "rx_symbol_grid", "rx_equalized_grid", "channel_est", "channel_anchor_symbols"))
                if not (frame.has_artifact("llr") or frame.has_artifact("llr_i16")):
                    fail("missing_analysis_artifacts", frame.path, "llr/llr_i16")
                packets = [p for p in m.get("rx_packets", []) if p["flags"] in schema.USER_PAYLOAD_PACKET_FLAGS]
                if packets:
                    require(frame, ("decoded_payload",))
                    payload = frame.load_bytes("decoded_payload") or b""
                    rx_packets.extend((p["packet_sequence"], payload[p["payload_offset"]:p["payload_offset"]+p["payload_size"]]) for p in packets)
                t = identity.get("radio_time_ns")
                ofdm = m["ofdm"]
                fs = ofdm["sample_rate_hz"]
                n = m.get("artifacts", {}).get("rx_raw_iq", {}).get("sample_count", 0)
                if t is not None and n:
                    step = 1 + m.get("clock_tracking", {}).get("sro_ppm", 0) * 1e-6
                    rx_intervals.append((t, t + n / fs * step * 1e9, str(frame.path)))
            elif role.startswith("bs_monostatic_rx_ch"):
                if kind == "paired_radio_frame":
                    require(frame, ("rx_raw_iq", "tx_symbol_grid"))
                    if air is not None:
                        paired_air.add(air)
                elif kind == "sensing_batch":
                    require(frame, ("sensing_channel_pre_mti", "sensing_channel_post_mti", "rd_complex"))
                    cpi_symbols.append((m.get("sensing", {}).get("selected_symbol_indices", []), m["ofdm"]["num_symbols"]))
            elif role == schema.ROLE_UE_RAW_STREAM_RX:
                require(frame, ("rx_raw_iq",))
                info = m.get("artifacts", {}).get("rx_raw_iq", {})
                if info.get("stage") != "radio_rx_pre_clock_tracking":
                    fail("raw_stream_stage", frame.path, "不是補償前 IQ")
                if sum(c["transferred_sample_count"] for c in stream.get("chunks", [])) != info.get("sample_count"):
                    fail("raw_stream_count", frame.path, "recv metadata/IQ 樣本數不一致")
                for c in stream.get("chunks", []):
                    if c.get("has_time_spec") and c["transferred_sample_count"]:
                        raw_intervals.append((c["radio_time_ns"], c["radio_time_ns"] + c["transferred_sample_count"] / m["ofdm"]["sample_rate_hz"] * 1e9))
            side = "BS" if role.startswith("bs_") else "UE"
            pc = configs.get(side, {}).get("power_control", {})
            if pc.get("enabled") and role in (schema.ROLE_BS_DOWNLINK_TX, schema.ROLE_UE_DOWNLINK_RX) and not m.get("power_control"):
                fail("missing_active_allocation", frame.path, "缺少實際生效星座/功率")
    matched = sum(seq in tx_packets and tx_packets[seq] == data for seq, data in rx_packets)
    if not matched:
        fail("no_exact_packet_pair", "BS/UE", "找不到共同 packet_sequence 與 byte-exact payload")
    if not tx_air.intersection(paired_air):
        fail("no_sensing_tx_pair", "BS", "回波沒有對應的已錄製 TX frame")
    if not cpi_symbols:
        fail("no_complete_cpi", "BS", "缺少完整 sensing batch")
    paired = tx_air & paired_air
    covered_cpis = sum(bool(symbols) and all(symbol // n in paired for symbol in symbols)
                       for symbols, n in cpi_symbols)
    if not covered_cpis:
        fail("no_raw_covered_cpi", "BS", "沒有 CPI 的全部符號同時具備 TX 與回波原始資料")
    merged = []
    for start, end in sorted(raw_intervals):
        if merged and start <= merged[-1][1] + 2: # integer-nanosecond rounding only
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    uncovered = sum(not any(a <= start + 2 and b >= end - 2 for a, b in merged)
                    for start, end, _ in rx_intervals)
    if not raw_intervals or not rx_intervals or uncovered:
        fail("raw_stream_coverage", "UE", f"補償前 IQ 未覆蓋 {uncovered}/{len(rx_intervals)} 接收幀；檢查預算/時間戳")
    return dict(ready=not errors, errors=errors, role_kind_counts=dict(counts),
                tx_payload_packets=len(tx_packets), rx_payload_packets=len(rx_packets),
                exact_packet_pairs=matched, sensing_tx_pairs=len(tx_air & paired_air),
                complete_cpis=len(cpi_symbols), raw_covered_cpis=covered_cpis,
                cpis_outside_raw_window=len(cpi_symbols)-covered_cpis,
                raw_uncovered_rx_frames=uncovered,
                scope="Readiness of common recorded windows only; use raw_covered_cpis for raw replay. Not a BER/PER or RF performance verdict.")

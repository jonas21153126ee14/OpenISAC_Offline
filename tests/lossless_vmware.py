"""Bounded VMware recording, compaction, corruption and exact restore audit."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import dc_null_dynamic_sweep as sweep
from offline import DatasetLoader
from offline import schema
from offline.Storage import DatasetStorage, compact_dataset, restore_dataset, file_digest
from check_recording import inspect_recording


def inventory(root):
    return {p.relative_to(root).as_posix(): file_digest(p)
            for p in root.rglob("*") if p.is_file()}


def logical_audit(loader):
    """Exercise every public read path; hash raw representations, not float equality."""
    result = []
    for frame in loader.list_frames():
        arrays = {}
        for name, info in frame.metadata.get("artifacts", {}).items():
            if info["path"].endswith(".npy"):
                array = frame.load_npy(name, required=True)
                data = array.tobytes()
                descriptor = [array.dtype.str, list(array.shape)]
            elif info.get("dtype") == "<f4-iq-interleaved":
                array = frame.load_iq(name, required=True)
                data, descriptor = array.tobytes(), [array.dtype.str, list(array.shape)]
            else:
                data, descriptor = frame.load_bytes(name, required=True), None
            arrays[name] = [hashlib.sha256(data).hexdigest(), descriptor]
        result.append(dict(index=frame.index_entry, metadata=frame.metadata, artifacts=arrays))
    return result


def packet_audit(directory):
    tx, rx = {}, []
    for root in sorted(directory.iterdir()):
        if not (root / "dataset.json").is_file():
            continue
        for frame in DatasetLoader(root).list_frames():
            if frame.metadata["role"] == schema.ROLE_BS_DOWNLINK_TX:
                data = frame.load_bytes("tx_payload") or b""
                for packet in frame.metadata.get("tx_packets", []):
                    if packet["flags"] in schema.USER_PAYLOAD_PACKET_FLAGS:
                        seq = packet["packet_sequence"]
                        if seq in tx:
                            raise ValueError(f"Ambiguous TX packet_sequence: {seq}")
                        tx[seq] = data[packet["payload_offset"]:packet["payload_offset"] + packet["payload_size"]]
            if frame.metadata["role"] == schema.ROLE_UE_DOWNLINK_RX:
                data = frame.load_bytes("decoded_payload") or b""
                for packet in frame.metadata.get("rx_packets", []):
                    if packet["flags"] in schema.USER_PAYLOAD_PACKET_FLAGS:
                        rx.append((packet["packet_sequence"], data[packet["payload_offset"]:packet["payload_offset"] + packet["payload_size"]]))
    return dict(tx_packets=len(tx), rx_packets=len(rx),
        exact_matches=sum(tx.get(seq) == data for seq, data in rx),
        mismatched_common_packets=sum(seq in tx and tx[seq] != data for seq, data in rx),
        tx_sha256={str(seq): hashlib.sha256(data).hexdigest() for seq, data in tx.items()},
        rx_sha256=[[seq, hashlib.sha256(data).hexdigest()] for seq, data in rx])


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--build", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--seconds", type=float, default=40)
    p.add_argument("--existing-capture", type=Path, help="Revalidate a preserved VMware capture without rerunning radio processes")
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    original = sweep.make_case_configs
    def configs(rate, fft):
        bs, ue = original(rate, fft)
        for cfg in (bs, ue):
            cfg["offline_recorder"].update(max_frames=32, save_raw_iq=True, save_grid=True,
                save_channel=True, save_bits=True, save_llr=True, drop_policy="stop_recording")
        # Bounded raw tap exercises the pre-correction stage too. It is a
        # startup window, not a claim of full channel-capture readiness.
        ue["offline_recorder"].update(capture_rx_stream_raw_iq=True, rx_stream_max_batches=16)
        return bs, ue
    sweep.make_case_configs = configs
    run = args.existing_capture or args.output / "capture"
    runtime = (json.loads((run / "result.json").read_text()) if args.existing_capture
               else sweep.run_case(run, args.build, 30720000, 1024, args.seconds))
    report = dict(scope="VMware / ChannelSimulator lossless storage; not RF or full channel-capture readiness",
                  runtime=runtime, datasets=[])
    (args.output / "verification.json").write_text(json.dumps(report, indent=2))
    for source in sorted((run / "recordings").iterdir()):
        if not (source / "dataset.json").exists():
            continue
        before_hashes = inventory(source)
        before = logical_audit(DatasetLoader(source))
        health_before = inspect_recording(source)
        target = args.output / "compressed" / source.name
        start = time.monotonic()
        compact = compact_dataset(source, target)
        compact["elapsed_s"] = time.monotonic() - start
        after = logical_audit(DatasetLoader(target))
        health_after = inspect_recording(target)
        restored = args.output / "restored" / source.name
        restore_dataset(target, restored)
        source_unchanged = before_hashes == inventory(source)
        restore_exact = before_hashes == inventory(restored)
        damaged = next((target / "objects").iterdir())
        saved = damaged.read_bytes()
        rejection = {}
        try:
            for kind, value in (("bit_flip", bytes([saved[0] ^ 1]) + saved[1:]),
                                ("truncate", saved[:-1]), ("missing", None)):
                if value is None:
                    damaged.unlink()
                else:
                    damaged.write_bytes(value)
                rejection[kind] = not inspect_recording(target)["health_ok"]
                damaged.write_bytes(saved)
        finally:
            damaged.write_bytes(saved)
        storage = DatasetStorage(target)
        storage.verify()
        by_type = {}
        for name, info in storage.files.items():
            key = Path(name).name
            value = by_type.setdefault(key, dict(files=0, original_bytes=0, encoded_bytes_before_dedup=0))
            value["files"] += 1
            value["original_bytes"] += info["raw_bytes"]
            value["encoded_bytes_before_dedup"] += sum(c["stored_bytes"] for c in info.get("chunks", [])) if info["kind"] == "chunks" else info["raw_bytes"]
        passed = (source_unchanged and restore_exact and before == after and health_before["health_ok"]
                  and health_after["health_ok"] and all(rejection.values()))
        report["datasets"].append(dict(dataset_id=source.name, passed=passed, compression=compact,
            logical_readers_byte_exact=(before == after), source_unchanged=source_unchanged,
            restored_files_byte_exact=restore_exact, original_file_count=len(before_hashes),
            corruption_rejected=rejection, health_before=health_before, health_after=health_after,
            artifact_sizes=by_type))
        (args.output / "verification.json").write_text(json.dumps(report, indent=2))
        print(json.dumps(dict(dataset=source.name, passed=passed, **compact)), flush=True)
    original_packets = packet_audit(run / "recordings")
    compact_packets = packet_audit(args.output / "compressed")
    report["recorded_packet_pairing"] = dict(original=original_packets, compact=compact_packets,
        unchanged=(original_packets == compact_packets))
    report["passed"] = (len(report["datasets"]) == 2 and all(d["passed"] for d in report["datasets"])
                        and runtime["payload_pass"] and runtime["runtime_clean"]
                        and runtime["recordings"].get("pass", False)
                        and original_packets == compact_packets and original_packets["exact_matches"] > 0
                        and original_packets["mismatched_common_packets"] == 0)
    report["binary_sha256"] = {name: file_digest(args.build / name)[1] for name in ("BS", "UE", "ChannelSimulator")}
    (args.output / "verification.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(dict(passed=report["passed"], sent=runtime["sent"], correct=runtime["correct"])), flush=True)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

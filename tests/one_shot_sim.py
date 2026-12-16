"""Exercise one-shot CSI collection, UE verification and recording in software radio."""

import argparse
from contextlib import ExitStack
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import time

import yaml
import zmq

from csi_sources_sim import configurations, event_records, fields

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from sensing_runtime_protocol import (  # noqa: E402
    CTRL_HEADER, REQ_HEADER, REQUEST_PACKET_STRUCT, make_control_dealer, make_tcp_endpoint,
)


def request(client, action, final_field):
    client.send(REQUEST_PACKET_STRUCT.pack(REQ_HEADER, b"OSPC", action))
    status = {}
    while client.poll(1000, zmq.POLLIN):
        packet = client.recv()
        if len(packet) != REQUEST_PACKET_STRUCT.size:
            continue
        header, field, value = REQUEST_PACKET_STRUCT.unpack(packet)
        if header == CTRL_HEADER and field.startswith(b"OS"):
            status[field] = value
            if field == final_field:
                return status
    raise TimeoutError("no reply from one-shot radio")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source", choices=["downlink_feedback", "uplink_reciprocity"],
                        default="downlink_feedback")
    parser.add_argument("--recorders", choices=["both", "bs", "ue", "neither"], default="both")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True)
    bs, ue = configurations(args.source, output)
    record_bs = args.recorders in ("both", "bs")
    record_ue = args.recorders in ("both", "ue")
    for name, cfg in (("BS", bs), ("UE", ue)):
        cfg["power_control"]["mode"] = "one_shot"
        cfg["offline_recorder"].update(enable=record_bs if name == "BS" else record_ue,
                                       start_trigger="first_payload", max_frames=3, frame_stride=1)
        (output / f"{name}.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))

    def connect(cfg):
        return make_control_dealer(make_tcp_endpoint("127.0.0.1", cfg["network_output"]["control_port"]))

    def plan_id(status):
        return ((status[b"OSPH"] & 0xFFFFFFFF) << 32) | (status[b"OSPL"] & 0xFFFFFFFF)

    payload = b"OpenISAC one-shot recording test"
    destination = ("127.0.0.1", bs["network_output"]["udp_input_port"])
    environment = dict(os.environ, OPENISAC_ASSET_DIR=str(ROOT), OMP_NUM_THREADS="1")
    processes = []
    with ExitStack() as stack:
        bs_client = stack.enter_context(connect(bs))
        udp = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        receiver = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_DGRAM))
        receiver.bind(("127.0.0.1", ue["network_output"]["udp_output_port"]))
        receiver.settimeout(0.05)

        def bs_status(action=0):
            return request(bs_client, action, b"OSST")

        def wait_for(expected, seconds=20):
            limit = time.monotonic() + seconds
            while time.monotonic() < limit:
                assert all(process.poll() is None for process in processes)
                status = bs_status()
                if status[b"OSST"] == expected:
                    return status
                assert status[b"OSST"] not in (8, 9), status
                time.sleep(0.05)
            raise TimeoutError(f"waiting for state {expected}, last status {status}")

        try:
            for name in ("ChannelSimulator", "UE", "BS"):
                log = stack.enter_context((output / f"{name}.log").open("wb"))
                processes.append(subprocess.Popen([str(args.build.resolve() / name)],
                    cwd=output, env=environment, stdout=log, stderr=subprocess.STDOUT))
                time.sleep(0.8)
            limit = time.monotonic() + 30
            while "Sync found" not in (output / "UE.log").read_text(errors="replace"):
                assert time.monotonic() < limit and all(p.poll() is None for p in processes)
                time.sleep(0.15)

            udp.sendto(b"OpenISAC before measurement", destination)
            assert bs_status(3)[b"OSST"] == 0
            first_collection = bs_status(1)
            restarted = bs_status(1)
            assert first_collection[b"OSST"] == restarted[b"OSST"] == 1
            assert restarted[b"OSID"] == first_collection[b"OSID"] + 1
            assert restarted[b"OSCM"] == restarted[b"OSSC"] == 0
            discarded = wait_for(3)
            assert discarded[b"OSID"] == restarted[b"OSID"]
            assert all(e["event"] != "power_control_plan_announced" for e in event_records(output))
            assert bs_status(2)[b"OSST"] in (4, 5)
            cancelled = bs_status(1)
            assert cancelled[b"OSST"] == 1 and cancelled[b"OSID"] == restarted[b"OSID"] + 1
            assert plan_id(cancelled) == 0
            ready = wait_for(3)
            assert plan_id(discarded) != plan_id(ready)
            assert ready[b"OSCM"] >= 2 and ready[b"OSSC"] >= 2, ready
            assert bs_status(3)[b"OSST"] == 3
            assert bs_status(2)[b"OSST"] in (4, 5)
            assert plan_id(wait_for(6)) == plan_id(ready)
            assert bs_status()[b"OSRC"] == (0 if record_bs else -2)
            assert bs_status()[b"OSUR"] == (0 if record_ue else -2)

            # Recollect in the same process before measurement. A fresh plan
            # must have a new ID even if the scene and optimizer are unchanged.
            assert bs_status(1)[b"OSST"] == 1
            second = wait_for(3)
            assert plan_id(second) != plan_id(ready)
            assert bs_status(2)[b"OSST"] in (4, 5)
            assert plan_id(wait_for(6)) == plan_id(second)
            assert bs_status(3)[b"OSST"] == 7

            limit = time.monotonic() + 10
            received = False
            while time.monotonic() < limit:
                udp.sendto(payload, destination)
                try:
                    received = receiver.recv(65535) == payload or received
                except TimeoutError:
                    pass
                bs_stats = bs_status()
                assert -1 not in (bs_stats[b"OSRC"], bs_stats[b"OSUR"])
                bs_target = 3 if record_bs else -1
                ue_target = 3 if record_ue else -1
                if (received and bs_stats[b"OSTX"] == bs_stats[b"OSSE"] == bs_target
                        and bs_stats[b"OSRX"] == ue_target):
                    break
                time.sleep(0.05)
            else:
                raise TimeoutError(f"recordings did not finish: {bs_stats}")
            bs_status(4)
        finally:
            for process in reversed(processes):
                if process.poll() is None:
                    process.send_signal(signal.SIGINT)
            for process in processes:
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()

    events = event_records(output)
    verified = [fields(event)["plan_id"] for event in events
                if event["event"] == "one_shot_plan_verified_by_ue"]
    if record_bs:
        assert verified == [str(plan_id(ready)), str(plan_id(second))], verified
        assert sum(e["event"] == "power_control_candidate_generated" for e in events) == 3
    assert all(p.returncode == 0 for p in processes)
    print(f"{args.source}: verified plans {plan_id(ready)}, {plan_id(second)}; UDP delivered; recorders={args.recorders}")


if __name__ == "__main__":
    main()

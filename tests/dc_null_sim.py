"""Bounded Linux/VMware DC-null test using the real BS/UE/ChannelSimulator.

Stores actual recorded FFT samples, unique byte-exact UDP results, and TX-null
checks. No recentering or DC subtraction is performed by this test or receiver.
"""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import socket
import struct
import subprocess
import time
import numpy as np
import yaml
import zmq
from constellation_sim_smoke import make_configs
from scripts.constellation_stream import decode_message

ROOT = Path(__file__).resolve().parents[1]
PILOTS = [571,631,692,752,812,872,933,993,29,89,150,210,270,330,391,451]


def geometry(layout):
    if layout == "dc-only":
        return dict(fft=1024, rate=30_720_000, active=1023, cp=128, period=16,
                    pilots=PILOTS, positive=511, negative=512, nulls=np.array([0]))
    return dict(fft=2048, rate=61_440_000, active=1024, cp=256, period=32,
                pilots=[k+1024 if k>=512 else k+1 for k in PILOTS],
                positive=512, negative=1536, nulls=np.r_[0,np.arange(513,1536)])


def configs(dc, layout="dc-only"):
    g=geometry(layout)
    bs, ue = make_configs()
    for role, cfg in (("BS", bs), ("UE", ue)):
        cfg["rf_sampling"].update(sample_rate=g["rate"], bandwidth=g["rate"])
        cfg["ofdm_frame"].update(fft_size=g["fft"], dc_null_active_subcarriers=g["active"],
            cp_length=g["cp"], num_symbols=100, sensing_symbol_num=100,
            cfo_training_period_samples=g["period"], pilot_positions=g["pilots"])
        cfg["sensing"].update(range_fft_size=g["fft"])
        cfg["simulation"].update(noise_power_dbfs=-65, comm_noise_power_dbfs=-65,
            ue_rx_dc_real=dc.real, ue_rx_dc_imag=dc.imag)
        cfg["power_control"] = dict(enabled=True, optimizer_enabled=False,
            dynamic_enabled=False, plan_id=2100, activation_frame=0,
            default_constellation="16QAM", default_power_linear=1.,
            minimum_average_rate=0., ber_threshold=1e-4, coherent_symbols=16,
            experiment_tx_rms=.05)
        cfg["logging"]["modules"].update(demod="info", mod_profiling="info")
        cfg["offline_recorder"] = dict(enable=True, output_dir="./recordings",
            dataset_id="dc_null_"+role.lower(), node_id=role.lower()+"0",
            profile="isac_full", start_trigger="first_payload", max_frames=24,
            frame_stride=8, queue_capacity_frames=128, save_raw_iq=False,
            save_grid=True, save_channel=True, save_rd=False,
            yaml_snapshots=["BS.yaml", "UE.yaml"])
    return bs, ue


def inspect_records(output, g):
    report = {"tx_records":0, "rx_records":0, "tx_null_max":0.,
              "tx_guard_max":0., "tx_positive_edge_min":float("inf"),
              "tx_negative_edge_min":float("inf"), "finite":True}
    sample_bins=[("rx_bin0",0), ("rx_bin512",512)]
    sample_bins += [(f"eq_bin{k}",k) for k in (g["positive"],g["negative"])]
    samples = {name:[] for name,k in sample_bins}
    guard = g["nulls"]
    for path in sorted((output/"recordings").glob("**/metadata.json")):
        meta = json.loads(path.read_text())
        if meta.get("status") != "complete": continue
        art = meta.get("artifacts", {})
        def read(name):
            return np.load(path.parent/art[name]["path"],allow_pickle=False)
        if "tx_symbol_grid" in art:
            grid=read("tx_symbol_grid")
            assert grid.shape == (g["fft"],100), grid.shape
            report["tx_records"] += 1
            report["tx_null_max"] = max(report["tx_null_max"],float(np.max(np.abs(grid[0]))))
            report["tx_guard_max"] = max(report["tx_guard_max"],float(np.max(np.abs(grid[guard]))))
            # Skip reserved sync/CFO symbols (0,1,2), whose reference amplitudes differ.
            report["tx_positive_edge_min"] = min(report["tx_positive_edge_min"],float(np.min(np.abs(grid[g["positive"],3:]))))
            report["tx_negative_edge_min"] = min(report["tx_negative_edge_min"],float(np.min(np.abs(grid[g["negative"],3:]))))
        if "rx_symbol_grid" in art and "rx_equalized_grid" in art:
            raw=read("rx_symbol_grid"); eq=read("rx_equalized_grid")
            report["rx_records"] += 1
            report["finite"] &= bool(np.isfinite(raw).all() and np.isfinite(eq).all())
            for name,k in sample_bins:
                grid = eq if name.startswith("eq_") else raw
                samples[name].append(grid[k,3:].copy())
    arrays = {k:np.concatenate(v) if v else np.array([],np.complex64) for k,v in samples.items()}
    np.savez_compressed(output/"received_bins.npz", **arrays)
    for name,values in arrays.items():
        report[name] = dict(samples=len(values), mean_real=float(values.real.mean()) if len(values) else None,
            mean_imag=float(values.imag.mean()) if len(values) else None)
    points=np.array([complex(i,q)/np.sqrt(10) for i in (-3,-1,1,3) for q in (-3,-1,1,3)])
    for name in (f"eq_bin{g['positive']}",f"eq_bin{g['negative']}"):
        values=arrays[name]
        if len(values):
            distances=np.abs(values[:,None]-points[None,:])
            report[name]["nearest_16qam_rms"] = float(np.sqrt(np.mean(np.min(distances,axis=1)**2)))
    stats={}
    for path in (output/"recordings").glob("**/recorder_stats.json"):
        stats[str(path.relative_to(output))]=json.loads(path.read_text())
    report["recorder_stats"]=stats
    report["pass"] = (report["tx_records"]>0 and report["rx_records"]>0 and report["finite"]
        and report["tx_guard_max"] == 0 and report["tx_positive_edge_min"]>0
        and report["tx_negative_edge_min"]>0 and all(len(v)>100 for v in arrays.values())
        and all(s.get(k,0)==0 for s in stats.values() for k in ("frames_dropped_queue_full","writer_failures")))
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--build",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True)
    p.add_argument("--seconds",type=float,default=22)
    p.add_argument("--dc-real",type=float,default=0)
    p.add_argument("--dc-imag",type=float,default=0)
    p.add_argument("--layout",choices=("dc-only","symmetric"),default="dc-only",
                   help="dc-only: 1024 FFT, only bin 0 empty; symmetric: prior 2048 FFT layout")
    args=p.parse_args(); args.output.mkdir(parents=True,exist_ok=False)
    g=geometry(args.layout)
    bs,ue=configs(complex(args.dc_real,args.dc_imag), args.layout)
    for role,cfg in (("BS",bs),("UE",ue)):
        (args.output/f"{role}.yaml").write_text(yaml.safe_dump(cfg,sort_keys=False))
    env=dict(os.environ,OPENISAC_ASSET_DIR=str(ROOT),OMP_NUM_THREADS="1")
    receiver=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    receiver.bind(("127.0.0.1",ue["network_output"]["udp_output_port"]))
    receiver.setblocking(False); sender=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    expected=set(); received=set(); corrupt=duplicates=0; errors=[]; procs={}; logs=[]
    payload_rng=np.random.default_rng(20261009)
    constellation=zmq.Context.instance().socket(zmq.SUB)
    constellation.setsockopt(zmq.SUBSCRIBE,b""); constellation.setsockopt(zmq.LINGER,0)
    constellation.connect(f"tcp://127.0.0.1:{ue['network_output']['constellation_port']}")
    payload_iq={g["positive"]:[],g["negative"]:[]}; last_group_frame=-1
    try:
        for name in ("ChannelSimulator","UE","BS"):
            log=(args.output/f"{name}.log").open("wb"); logs.append(log)
            procs[name]=subprocess.Popen([str(args.build.resolve()/name)],cwd=args.output,
                env=env,stdout=log,stderr=subprocess.STDOUT)
            time.sleep(.8)
        start=time.monotonic(); next_send=start+5; seq=0
        while time.monotonic()-start<args.seconds:
            if any(p.poll() is not None for p in procs.values()):
                raise RuntimeError("process exited early")
            if time.monotonic()>=next_send and time.monotonic()-start<args.seconds-4:
                packet=b"DCNULL01"+struct.pack("!Q",seq)+payload_rng.integers(0,256,1024,dtype=np.uint8).tobytes()
                expected.add(packet); sender.sendto(packet,("127.0.0.1",bs["network_output"]["udp_input_port"]))
                seq+=1; next_send=time.monotonic()+.1
            try:
                while True:
                    packet=receiver.recv(65536)
                    if packet not in expected: corrupt+=1
                    elif packet in received: duplicates+=1
                    else: received.add(packet)
            except BlockingIOError: pass
            for _ in range(8):
                try: parts=constellation.recv_multipart(flags=zmq.NOBLOCK)
                except zmq.Again: break
                meta,overview,groups=decode_message(parts)
                for group,samples in groups:
                    if group["id"] != 2 or group["frame"] <= last_group_frame: continue
                    last_group_frame=group["frame"]
                    for k in payload_iq:
                        selected=samples[samples["subcarrier"]==k]
                        payload_iq[k].extend(((selected["i"]+1j*selected["q"])/np.sqrt(selected["power"])).tolist())
            time.sleep(.002)
    except Exception as exc: errors.append(str(exc))
    finally:
        for name in procs:
            (args.output/f"{name}_active.log").write_bytes((args.output/f"{name}.log").read_bytes())
        for proc in reversed(list(procs.values())):
            if proc.poll() is None: proc.send_signal(signal.SIGINT)
        for proc in procs.values():
            try: proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill(); proc.wait(); errors.append("shutdown timeout")
        for log in logs: log.close()
        receiver.close(); sender.close(); constellation.close(0)
    texts={name:(args.output/f"{name}_active.log").read_text(errors="replace") for name in procs}
    event_keys=("TX blank frame injected","seq mismatch","queue full","UNDERFLOW","RESET","missing packet timing metadata")
    events={name:{k:text.count(k) for k in event_keys} for name,text in texts.items()}
    result=dict(environment="VMware software radio; no N310 hardware", layout=args.layout, fft_size=g["fft"],
        sample_rate=g["rate"], subcarrier_spacing=g["rate"]/g["fft"], active_subcarriers=g["active"],
        pilot_subcarriers=len(g["pilots"]), payload_subcarriers=g["active"]-len(g["pilots"]),
        positive_edge_bin=g["positive"], negative_edge_bin=g["negative"],
        active_signed_bins=([-512,-1,1,511] if args.layout=="dc-only" else [-512,-1,1,512]),
        injected_dc=[args.dc_real,args.dc_imag],
        dc_compensation=False, sent=len(expected),correct=len(received),corrupt=corrupt,
        duplicates=duplicates,errors=errors,events=events,
        exit_codes={n:p.returncode for n,p in procs.items()})
    result["payload_pass"]=len(expected)>=20 and received==expected and corrupt==duplicates==0
    try: result["recordings"]=inspect_records(args.output,g)
    except Exception as exc: result["recordings"]={"pass":False,"error":repr(exc)}
    payload_arrays={f"bin{k}":np.asarray(v,np.complex64) for k,v in payload_iq.items()}
    np.savez_compressed(args.output/"classified_payload.npz",**payload_arrays)
    points=np.array([complex(i,q)/np.sqrt(10) for i in (-3,-1,1,3) for q in (-3,-1,1,3)])
    result["classified_payload"]={}
    for name,values in payload_arrays.items():
        result["classified_payload"][name]={"samples":len(values),
            "nearest_16qam_rms":float(np.sqrt(np.mean(np.min(np.abs(values[:,None]-points[None,:]),axis=1)**2))) if len(values) else None}
    result["pass"]=bool(result["payload_pass"] and result["recordings"]["pass"] and not errors
        and all(p.returncode==0 for p in procs.values()) and not any(v for e in events.values() for v in e.values())
        and all(len(v)>=50 for v in payload_arrays.values()))
    (args.output/"result.json").write_text(json.dumps(result,indent=2))
    print(json.dumps(result),flush=True)
    return 0 if result["pass"] else 1

if __name__=="__main__": raise SystemExit(main())

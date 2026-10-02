#!/usr/bin/env python3
"""Bounded, reproducible BS/UE test with independent oscillator/epoch simulation.

All packet bytes and unique sequences must match; 50% delivery is NOT a pass.
The receiver sees IQ and its local timestamps, never oscillator model parameters.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import random
import re
import signal
import socket
import subprocess
import time
import yaml

PROFILES = {
    'positive': dict(bs_clock_offset_ppm=-1.0, ue_clock_offset_ppm=1.0833333333),
    'negative': dict(bs_clock_offset_ppm=1.0, ue_clock_offset_ppm=-1.0833333333),
    'thermal': dict(bs_clock_offset_ppm=-1.0, ue_clock_offset_ppm=1.0833333333,
                    bs_clock_drift_ppm_per_s=0.002, ue_clock_drift_ppm_per_s=-0.003,
                    bs_clock_wander_ppm=0.25, ue_clock_wander_ppm=0.35),
    'cfo_only': dict(bs_clock_offset_ppm=0.0, ue_clock_offset_ppm=0.0, cfo_hz=5000.0),
    'stress': dict(bs_clock_offset_ppm=-20.0, ue_clock_offset_ppm=20.0,
                   bs_clock_wander_ppm=0.2, ue_clock_wander_ppm=0.3),
}

def configure(root: Path, out: Path, profile: str, seed: int, mode: str,
              duplex: bool, snr: float, port: int, record: bool = False) -> dict:
    rng = random.Random(seed)
    bs = yaml.safe_load((root / 'config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml').read_text())
    ue = yaml.safe_load((root / 'config/UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml').read_text())
    session = f'clock_{os.getpid()}_{seed}_{time.time_ns()}'
    model = dict(session=session, independent_clocks=True, enable_comm_rx=True,
        enable_sensing_rx=False, enable_uplink=duplex, pacing_enabled=True,
        noise_power_dbfs=-70.0, snr_control_enable=True, target_snr_db=snr,
        cfo_hz=0.0, sample_rate_offset_ppm=0.0,
        # Match the hardware template's configured one-way RF-chain delay.
        # Its TADV=50 and DUTI=50 assume this delay; a zero-delay air model
        # would instead put the uplink FFT window about 120 samples too late.
        timing_offset_samples=round(ue['uplink']['ertm_dl_rf_delay_samples']),
        ue_rx_start_offset_samples=rng.randrange(115200),
        initial_phase_rad=rng.uniform(-3.141592653589793, 3.141592653589793),
        ue_time_offset_s=rng.uniform(5.0, 45.0), clock_seed=seed, clock_wander_period_s=20.0,
        ring_capacity_samples=1048576, control_port=port+20,
        comm_multipath_taps=[dict(delay_samples=0, gain_db=-10.0, phase_deg=15.0)],
        targets=[], bistatic_targets=[])
    model.update(PROFILES[profile])
    bs['simulation'] = model
    # Only the endpoint identity is supplied to UE. Truth stays in the channel process.
    ue['simulation'] = dict(session=session, independent_clocks=True,
                            ue_rx_start_offset_samples=model['ue_rx_start_offset_samples'])
    for cfg in (bs, ue):
        cfg['radio'] = dict(radio_backend='sim')
        cfg['rf_sampling'].update(sample_rate=30720000, bandwidth=30720000)
        cfg['power_control'].update(enabled=False, optimizer_enabled=False, dynamic_enabled=False)
        cfg['offline_recorder'] = dict(enable=False)
        cfg['ofdm_frame'].update(midframe_pilot_symbols=[20,40,60,80])
        cfg['uplink'].update(enabled=duplex, symbol_start=90, symbol_count=10 if duplex else 0,
                             guard_symbols=1, ertm_to_enable=False)
        cfg['measurement'] = dict(measurement_enable=False)
        cfg['sensing'].update(backend_processing_enabled=False, bi_enabled=False)
        cfg['logging'] = dict(default_level='warn', timestamps=True, force_error=True,
                               modules={'sync':'info','channelsim':'info','radio':'info'})
        cfg['network_output']['udp_input_ip'] = '127.0.0.1'
        cfg['network_output']['udp_output_ip'] = '127.0.0.1'
        cfg['network_output']['udp_egress_pacer_enabled'] = False
    bs['sensing']['rx_channels'] = []
    bs['sensing']['rx_channel_count'] = 0
    bs['network_output'].update(udp_input_port=port, udp_output_port=port+3,
                                mono_sensing_output_enabled=False, control_port=port+21)
    ue['network_output'].update(udp_input_port=port+2, udp_output_port=port+1,
                                bi_sensing_output_enabled=False, control_port=port+22)
    # 14-vCPU VMware: keep the radio/collector threads apart; worker queues retain defaults.
    bs['cpu_cores'] = dict(downlink_cpu_cores=[0,1,2,-1], uplink_cpu_cores=[10,11,12], main_cpu_core=-1)
    ue['cpu_cores'] = dict(downlink_cpu_cores=[3,4,5], demod_worker_cpu_cores=[6,7],
                           ldpc_worker_cpu_cores=[8,9], uplink_cpu_cores=[-1,12,13,-1],
                           sensing_cpu_cores=[-1], main_cpu_core=-1)
    ue['sync_tracking'].update(independent_clock_tracking=mode=='fixed',
        predictive_delay=mode=='legacy', hardware_sync=False, software_sync=True,
        sync_cfo_alias_search_range_hz=100000.0 if mode=='fixed' else 800000.0)
    for role, cfg in [('BS',bs),('UE',ue)]:
        if record:
            cfg['offline_recorder'] = dict(enable=True, output_dir=str(out/'recordings'),
                dataset_id=role.lower(), node_id=role.lower(), profile='communication_full',
                start_trigger='immediate', start_frame=512, frame_stride=128, max_frames=32,
                save_raw_iq=True, queue_capacity_frames=128, yaml_snapshots=['BS.yaml','UE.yaml'])
            cfg['logging']['modules'].update(ul_rx='info',ul_tx='info')
        (out/f'{role}.yaml').write_text(yaml.safe_dump(cfg, sort_keys=False))
    return model

def payload(sequence: int, direction: int) -> bytes:
    return b'ICLK' + bytes([direction]) + sequence.to_bytes(8,'big') + bytes((sequence+direction+i)%256 for i in range(115))

def air_time(path: Path) -> float:
    if not path.exists(): return 0.0
    with path.open('rb') as handle:
        handle.seek(max(0, path.stat().st_size - 8192))
        matches=re.findall(rb'\[clock_truth\] t=([-+\deE.]+)',handle.read())
    return float(matches[-1]) if matches else 0.0

def run(args) -> dict:
    out = args.output.resolve(); out.mkdir(parents=True, exist_ok=False)
    model = configure(args.root.resolve(), out, args.profile, args.seed, args.mode, args.duplex, args.snr, args.port, args.record)
    binaries = args.build.resolve()
    directions = 2 if args.duplex else 1
    receivers=[]; handles=[]; procs=[]
    sender=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    received=[set() for _ in range(directions)]
    corrupt=[0]*directions; duplicates=[0]*directions; sent=0
    start_failure=None; timed_out=False; start_air=0.0; elapsed_wall=0.0
    env=dict(os.environ, OMP_NUM_THREADS='1', OPENBLAS_NUM_THREADS='1')
    try:
        for d in range(directions):
            receiver=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
            receiver.bind(('127.0.0.1',args.port+1+2*d)); receiver.setblocking(False); receivers.append(receiver)
        for role, name, argv, delay in [('sim','ChannelSimulator',['BS.yaml'],0.6),('ue','UE',[],0.6),('bs','BS',[],0.0)]:
            handle=(out/f'{role}.log').open('wb'); handles.append(handle)
            procs.append(subprocess.Popen([str(binaries/name),*argv],cwd=out,stdout=handle,stderr=subprocess.STDOUT,env=env))
            time.sleep(delay)
        warmup_deadline=time.monotonic()+120.0
        while air_time(out/'sim.log') < args.warmup and time.monotonic() < warmup_deadline:
            if any(p.poll() is not None for p in procs): break
            time.sleep(0.2)
        begin=time.monotonic(); deadline=begin+max(90.0,args.duration*6.0); next_send=begin
        start_air=air_time(out/'sim.log'); finish_at=None; next_air_check=begin
        while time.monotonic() < deadline:
            now=time.monotonic()
            if now >= next_air_check:
                next_air_check=now+0.2
                if finish_at is None and air_time(out/'sim.log')-start_air >= args.duration:
                    finish_at=now+1.0
            if finish_at is not None and now >= finish_at: break
            if any(p.poll() is not None for p in procs):
                start_failure=[p.poll() for p in procs]; break
            if finish_at is None and now >= next_send:
                for d in range(directions): sender.sendto(payload(sent,d),('127.0.0.1',args.port+2*d))
                sent+=1; next_send+=0.1
            for d,receiver in enumerate(receivers):
                while True:
                    try: data,_=receiver.recvfrom(65535)
                    except BlockingIOError: break
                    seq=int.from_bytes(data[5:13],'big') if len(data)>=13 else -1
                    if seq<0 or seq>=sent or data!=payload(seq,d): corrupt[d]+=1
                    elif seq in received[d]: duplicates[d]+=1
                    else: received[d].add(seq)
            time.sleep(0.002)
        elapsed_wall=time.monotonic()-begin
        timed_out=finish_at is None and start_failure is None
    finally:
        for proc in reversed(procs):
            if proc.poll() is None: proc.send_signal(signal.SIGINT)
        for proc in procs:
            try: proc.wait(timeout=3)
            except subprocess.TimeoutExpired: proc.kill();proc.wait(timeout=3)
        for h in handles: h.close()
        for receiver in receivers: receiver.close()
        sender.close()
    ue_log=(out/'ue.log').read_text(errors='replace'); sim_log=(out/'sim.log').read_text(errors='replace')
    counters={key:len(re.findall(pattern,ue_log,re.I)) for key,pattern in {
        'acquisitions':r'Sync found at pos', 'resets':r'RESET No valid delay found',
        'err_beyond_cp':r'\[delay_track\] err_beyond_cp', 'sync_queue_full':r'sync queue full',
        'frame_queue_full':r'RX frame queue full', 'clock_updates':r'\[clock_track\] cfo_hz=',
        'local_reacquisitions':r'\[clock_track\] local_reacquisition',
    }.items()}
    truth=[dict(zip(['time_s','bs_ppm','ue_ppm','cfo_hz','sro_ppm','ue_epoch_s'],map(float,m))) for m in re.findall(
        r'\[clock_truth\] t=([-+\deE.]+) bs_ppm=([-+\deE.]+) ue_ppm=([-+\deE.]+) cfo_hz=([-+\deE.]+) sro_ppm=([-+\deE.]+) ue_epoch_s=([-+\deE.]+)',sim_log)]
    estimates=[dict(zip(['cfo_hz','sro_ppm','residual_cfo_hz','residual_sro_ppm'],map(float,m))) for m in re.findall(
        r'\[clock_track\] cfo_hz=([-+\deE.]+) sro_ppm=([-+\deE.]+) residual_cfo_hz=([-+\deE.]+) residual_sro_ppm=([-+\deE.]+)',ue_log)]
    result=dict(profile=args.profile,seed=args.seed,mode=args.mode,duplex=args.duplex,snr_db=args.snr,
        duration_s=args.duration,warmup_s=args.warmup,model=model,sent_per_direction=sent,
        elapsed_wall_s=elapsed_wall,validation_air_start_s=start_air,timed_out=timed_out,
        unique_received=[len(s) for s in received],corrupt=corrupt,duplicates=duplicates,
        missing_sequences=[sorted(set(range(sent))-s) for s in received],process_failure=start_failure,
        **counters,truth_samples=len(truth),air_time_s=truth[-1]['time_s'] if truth else 0)
    result['pass']=bool(sent>=10 and all(len(s)==sent for s in received) and not any(corrupt) and
        not any(duplicates) and start_failure is None and counters['acquisitions']==1 and
        all(counters[k]==0 for k in ['resets','err_beyond_cp','sync_queue_full','frame_queue_full']) and
        result['air_time_s']-start_air>=args.duration and not timed_out and
        (args.mode=='legacy' or counters['clock_updates']>0))
    (out/'truth.json').write_text(json.dumps(truth,indent=2));(out/'estimates.json').write_text(json.dumps(estimates,indent=2))
    (out/'result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps({k:v for k,v in result.items() if k not in ['model','missing_sequences']}),flush=True)
    return result

def main() -> int:
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root',type=Path,default=Path(__file__).resolve().parents[1])
    p.add_argument('--build',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--profile',choices=PROFILES,default='thermal');p.add_argument('--seed',type=int,default=17)
    p.add_argument('--mode',choices=['fixed','legacy'],default='fixed');p.add_argument('--duplex',action='store_true')
    p.add_argument('--record',action='store_true',help='save bounded, strided raw IQ/grid/metadata evidence')
    p.add_argument('--duration',type=float,default=30);p.add_argument('--warmup',type=float,default=5)
    p.add_argument('--snr',type=float,default=30);p.add_argument('--port',type=int,default=53000)
    args=p.parse_args()
    if args.duration<1 or args.warmup<0: p.error('duration must be positive and warmup nonnegative')
    return 0 if run(args)['pass'] else 1
if __name__=='__main__': raise SystemExit(main())

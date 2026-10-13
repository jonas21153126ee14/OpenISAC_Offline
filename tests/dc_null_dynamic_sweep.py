"""Actual BS/UE/ChannelSimulator matrix: DC-only null, dynamic plans and runtime RD.

Software-only, BS monostatic CSI with downlink announcements and no uplink.
Preserves every attempt, including startup faults; does not certify RF throughput.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import struct
import subprocess
import sys
import time

import numpy as np
import yaml
import zmq
from constellation_sim_smoke import make_configs
from dc_null_sim import PILOTS
from scripts.constellation_stream import decode_message

ROOT=Path(__file__).resolve().parents[1]
C=299792458.
EVENT_KEYS=('TX blank frame injected','seq mismatch','queue full','UNDERFLOW',
            'RESET','missing packet timing metadata','prefill timeout')


def make_case_configs(rate, range_fft):
    bs,ue=make_configs(announce_only=True)
    for role,cfg in (('BS',bs),('UE',ue)):
        cfg['rf_sampling'].update(sample_rate=rate,bandwidth=rate)
        cfg['ofdm_frame'].update(fft_size=1024,cp_length=128,dc_null_active_subcarriers=1023,
            pilot_positions=PILOTS,cfo_training_period_samples=16,num_symbols=100,sensing_symbol_num=100)
        cfg['simulation'].update(enable_sensing_rx=True,enable_comm_rx=True,enable_uplink=False,
            noise_power_dbfs=-65,comm_noise_power_dbfs=-65,snr_control_enable=False,
            cfo_hz=0,sample_rate_offset_ppm=0,ue_rx_dc_real=-.04,ue_rx_dc_imag=.02,
            targets=[dict(range_m=40.,velocity_mps=0.,gain_db=-6.,angle_deg=0.)],bistatic_targets=[])
        cfg['sensing'].update(range_fft_size=range_fft,doppler_fft_size=100,
            symbol_stride=20,view_range_bins=range_fft,view_doppler_bins=100,
            mti_enabled=False,bi_enabled=False,backend_processing_enabled=(role=='BS'))
        cfg['power_control'].update(enabled=True,dynamic_enabled=True,
            optimizer_enabled=(role=='BS'),experiment_tx_rms=.05,
            dynamic_announcement_interval_frames=16,dynamic_announcement_guard_frames=256)
        cfg['logging']['modules'].update(mod_profiling='info',sensing='info',config='info',demod='info')
        cfg['offline_recorder']=dict(enable=True,output_dir='./recordings',dataset_id='sweep_'+role.lower(),
            node_id=role.lower()+'0',profile='isac_full',start_trigger='first_payload',
            max_frames=12,frame_stride=1,queue_capacity_frames=128,save_raw_iq=False,
            save_grid=True,save_channel=True,save_bits=False,save_llr=False,save_rd=(role=='BS'),
            yaml_snapshots=['BS.yaml','UE.yaml'])
    bs['power_control'].update(optimizer_sensing_mode='RF',optimizer_minimum_average_rate=6,
        optimizer_coherent_symbols=100,csi_min_observations=32,optimizer_update_interval_frames=64,
        optimizer_dual_search_rate_samples=31,optimizer_dual_search_power_samples=41,
        optimizer_activation_lead_frames=64)
    # Match the existing bs_realtime_sim isolation: BS auto affinity reserves
    # two system cores; UE and the simulator run on a separate allowed set.
    ue['cpu_cores'].update(affinity_mode='manual',downlink_cpu_cores=[-1,-1,-1],
        demod_worker_cpu_cores=[],ldpc_worker_cpu_cores=[],main_cpu_core=-1)
    return bs,ue


def inspect(output, rate, range_fft):
    data=dict(tx_records=0,rx_records=0,tx_dc_max=0.,rd_records=[],failures=[],stats={})
    dc=[]; profiles=[]; raw_spacing=C/(2*rate); spacing=raw_spacing*1024/range_fft
    delay=int(np.floor(40/raw_spacing+.5))
    expected_bin=delay*range_fft/1024
    for path in sorted(output.glob('recordings/**/metadata.json')):
        meta=json.loads(path.read_text()); art=meta.get('artifacts',{})
        def read(key): return np.load(path.parent/art[key]['path'],allow_pickle=False)
        try:
            assert meta['status']=='complete'
            if 'tx_symbol_grid' in art:
                grid=read('tx_symbol_grid'); assert grid.shape==(1024,100)
                assert np.isfinite(grid).all()
                data['tx_records']+=1
                data['tx_dc_max']=max(data['tx_dc_max'],float(np.abs(grid[0]).max()))
            if 'rx_equalized_grid' in art:
                raw=read('rx_symbol_grid'); eq=read('rx_equalized_grid')
                assert np.isfinite(raw).all() and np.isfinite(eq).all()
                dc.extend(raw[0,3:].tolist()); data['rx_records']+=1
            if meta.get('record_kind')=='sensing_batch':
                rd=read('rd_complex'); assert rd.shape==(100,range_fft) and np.isfinite(rd).all()
                symbols=meta['sensing']['selected_symbol_indices']
                assert len(symbols)==100 and np.all(np.diff(symbols)==20)
                power=np.abs(rd)**2
                peak=tuple(int(v) for v in np.unravel_index(power.argmax(),power.shape))
                assert min(peak[0],100-peak[0])<=1,peak
                assert abs(peak[1]-expected_bin)<=1,(peak,expected_bin)
                plan=meta.get('power_control',{})
                if plan.get('plan_id'):
                    assert symbols[0]//100>=plan['activation_frame']
                profiles.append(power.max(axis=0))
                data['rd_records'].append(dict(path=str(path.relative_to(output)),shape=list(rd.shape),
                    peak=list(peak),peak_range_m=peak[1]*spacing,plan_id=plan.get('plan_id'),
                    first_symbol=symbols[0]))
        except Exception as exc: data['failures'].append(dict(path=str(path.relative_to(output)),error=repr(exc)))
    for path in output.glob('recordings/**/recorder_stats.json'):
        data['stats'][str(path.relative_to(output))]=json.loads(path.read_text())
    data.update(range_bin_spacing_m=spacing,nominal_bandwidth_resolution_m=raw_spacing,
        configured_target_range_m=40.,simulated_delay_samples=delay,simulated_target_range_m=delay*raw_spacing,
        expected_range_bin=expected_bin)
    np.savez_compressed(output/'sensing_samples.npz',raw_dc=np.asarray(dc,np.complex64),
        range_profiles=np.asarray(profiles),range_axis_m=np.arange(range_fft)*spacing)
    data['pass']=bool(data['tx_records'] and data['rx_records'] and data['tx_dc_max']==0
        and len(data['rd_records'])>=2 and not data['failures']
        and all(s.get(k,0)==0 for s in data['stats'].values() for k in
            ('frames_not_submitted','frames_dropped_queue_full','writer_failures','events_dropped_queue_full')))
    return data


def run_case(output,build,rate,range_fft,seconds):
    output.mkdir(parents=True,exist_ok=False)
    bs,ue=make_case_configs(rate,range_fft)
    for role,cfg in (('BS',bs),('UE',ue)):
        (output/f'{role}.yaml').write_text(yaml.safe_dump(cfg,sort_keys=False))
    env=dict(os.environ,OPENISAC_ASSET_DIR=str(ROOT),OMP_NUM_THREADS='1')
    env.pop('OPENISAC_CPU_AFFINITY',None)
    rx=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); rx.bind(('127.0.0.1',ue['network_output']['udp_output_port'])); rx.setblocking(False)
    tx=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
    sub=zmq.Context.instance().socket(zmq.SUB); sub.setsockopt(zmq.SUBSCRIBE,b''); sub.setsockopt(zmq.LINGER,0)
    sub.connect(f"tcp://127.0.0.1:{ue['network_output']['constellation_port']}")
    processes={}; logs=[]; errors=[]; expected={}; received=set(); corrupt=duplicates=0
    rx_packets=[]; latency_ms=[]
    rng=np.random.default_rng(20261010); last={}; samples=[]; allocations={}; catalog={}; frame_times=[]
    allowed=sorted(os.sched_getaffinity(0))
    if len(allowed)<8:raise RuntimeError('This isolated matrix requires at least 8 allowed CPU cores')
    bs_cpus=allowed[:5];other_cpus=allowed[5:]
    try:
        for name in ('ChannelSimulator','UE','BS'):
            log=(output/f'{name}.log').open('wb');logs.append(log)
            mask=bs_cpus if name=='BS' else other_cpus
            processes[name]=subprocess.Popen(['taskset','-c',','.join(map(str,mask)),str(build.resolve()/name)],cwd=output,env=env,stdout=log,stderr=subprocess.STDOUT)
            time.sleep(.8)
        start=time.monotonic(); next_send=start+8; seq=0
        while time.monotonic()-start<seconds:
            now=time.monotonic()
            if any(p.poll() is not None for p in processes.values()): raise RuntimeError('process exited early')
            if now>=next_send and now-start<seconds-5:
                packet=b'DYNSWEEP'+struct.pack('!Q',seq)+rng.integers(0,256,1024,dtype=np.uint8).tobytes()
                expected[packet]=now-start;tx.sendto(packet,('127.0.0.1',bs['network_output']['udp_input_port']))
                seq+=1;next_send=now+.1
            try:
                while True:
                    packet=rx.recv(65536)
                    known=packet in expected
                    duplicate=packet in received
                    rx_packets.append(dict(sha256=hashlib.sha256(packet).hexdigest(),
                        bytes=len(packet),host_time_ns=time.time_ns(),known=known,duplicate=duplicate))
                    if known and not duplicate:
                        latency_ms.append((time.monotonic()-start-expected[packet])*1000)
                    if packet not in expected:corrupt+=1
                    elif packet in received:duplicates+=1
                    else:received.add(packet)
            except BlockingIOError:pass
            for _ in range(12):
                try:parts=sub.recv_multipart(flags=zmq.NOBLOCK)
                except zmq.Again:break
                meta,overview,groups=decode_message(parts)
                if meta:
                    catalog.update(meta['catalog'])
                    if 0 in meta['data_indices']:raise RuntimeError('DC listed as data')
                    allocation=meta['allocation']
                    if allocation:
                        key=str(allocation['plan_id'])
                        if key not in allocations:
                            allocations[key]=dict(allocation,data_indices=meta['data_indices'],observed_seconds=now-start)
                    frame_times.append((now-start,meta['frame']))
                for group,values in groups:
                    if group['frame']<=last.get(group['id'],-1):continue
                    last[group['id']]=group['frame']
                    for value in values[values['subcarrier']==512]:
                        samples.append((group['id'],group['plan_id'] or 0,group['frame'],
                            float(value['power']),float(value['i']),float(value['q'])))
            time.sleep(.002)
    except Exception as exc:errors.append(repr(exc))
    finally:
        for name in processes:(output/f'{name}_active.log').write_bytes((output/f'{name}.log').read_bytes())
        for p in reversed(list(processes.values())):
            if p.poll() is None:p.send_signal(signal.SIGINT)
        for p in processes.values():
            try:p.wait(timeout=15)
            except subprocess.TimeoutExpired:p.kill();p.wait();errors.append('shutdown timeout')
        for log in logs:log.close()
        rx.close();tx.close();sub.close(0)
    texts={name:(output/f'{name}_active.log').read_text(errors='replace') for name in processes}
    events={name:{key:text.count(key) for key in EVENT_KEYS} for name,text in texts.items()}
    event_counts={}; activated={'bs':set(),'ue':set()}
    for path in output.glob('recordings/**/events.jsonl'):
        for line in path.read_text().splitlines():
            event=json.loads(line); kind=event.get('event',''); event_counts[kind]=event_counts.get(kind,0)+1
            for role in activated:
                if kind=='power_control_plan_activated_'+role:
                    match=re.search(r'plan_id=(\d+)',event.get('detail',''))
                    if match:activated[role].add(int(match[1]))
    samples_array=np.asarray(samples,dtype=[('type','u4'),('plan','u8'),('frame','u8'),('power','f4'),('i','f4'),('q','f4')])
    np.savez_compressed(output/'constellation_samples.npz',bin512=samples_array)
    (output/'allocations.json').write_text(json.dumps(dict(catalog=catalog,plans=allocations),indent=2))
    shared=sorted(activated['bs']&activated['ue'])
    observed_plans=set(samples_array['plan'].tolist())
    goodput=len(received)*1040*8/max(seconds-13,1)/1e6
    (output/'udp_packets.json').write_text(json.dumps(dict(
        transmitted=[dict(sha256=hashlib.sha256(packet).hexdigest(),bytes=len(packet),
            sent_seconds=t) for packet,t in expected.items()], received=rx_packets),indent=2))
    result=dict(sample_rate=rate,fft_size=1024,range_fft_size=range_fft,subcarrier_spacing_hz=rate/1024,
        active_subcarriers=1023,data_subcarriers=1007,seconds=seconds,injected_dc=[-.04,.02],
        bs_cpus=bs_cpus,ue_simulator_cpus=other_cpus,
        idle_symbol_method='scaled_cache',
        dynamic_enabled=True,optimizer_sensing_mode='RF',optimizer_input='BS monostatic CSI; downlink announcements; no UE CSI/ACK',
        sent=len(expected),correct=len(received),corrupt=corrupt,duplicates=duplicates,goodput_mbps=goodput,
        packet_latency_ms=dict(p50=float(np.percentile(latency_ms,50)),
            p99=float(np.percentile(latency_ms,99)),maximum=max(latency_ms)) if latency_ms else None,
        payload_pass=len(expected)>=20 and set(expected)==received and corrupt==duplicates==0,
        events=events,event_counts=event_counts,errors=errors,exit_codes={n:p.returncode for n,p in processes.items()},
        activated_plans={k:sorted(v) for k,v in activated.items()},shared_activated_plans=shared,
        payload_plan_ids=sorted(observed_plans),bin512_samples=len(samples),
        constellation_types={str(k):catalog.get(str(k),str(k)) for k in sorted(set(samples_array['type'].tolist()))},
        frame_deadline_ms=115200/rate*1000,
        processing_ms=[float(v) for v in re.findall(r'Average processing time: ([\d.]+) ms',texts.get('BS',''))],
        deadline_reports=[list(map(int,x)) for x in re.findall(r'Deadline misses: (\d+)/(\d+)',texts.get('BS',''))],
        limitation='Backpressured software radio, not a hardware sample-rate/throughput certification. Simulator target delays are integer samples.')
    unique_frames=sorted(set(frame for _,frame in frame_times))
    result['observed_ue_frame_span']=unique_frames[-1]-unique_frames[0] if len(unique_frames)>1 else 0
    result['dynamic_pass']=len(shared)>=2 and len(set(shared)&observed_plans)>=2
    result['runtime_clean']=not errors and all(p.returncode==0 for p in processes.values()) and not any(v for e in events.values() for v in e.values())
    try:result['recordings']=inspect(output,rate,range_fft)
    except Exception as exc:result['recordings']=dict(pass_=False,error=repr(exc))
    result['status']='PASS' if (result['payload_pass'] and result['dynamic_pass'] and result['runtime_clean'] and result['recordings'].get('pass',False)) else 'PARTIAL'
    (output/'result.json').write_text(json.dumps(result,indent=2))
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--build',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--seconds',type=float,default=65)
    p.add_argument('--rates',type=int,nargs='+',default=[30720000,61440000,100000000])
    p.add_argument('--range-ffts',type=int,nargs='+',default=[1024,2048,4096])
    p.add_argument('--resume',action='store_true',help='Keep completed cases, including any failures; never silently retry')
    args=p.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    results=[]
    for rate in args.rates:
        for rfft in args.range_ffts:
            name=f'fs_{rate}_range_{rfft}';folder=args.output/name
            if args.resume and (folder/'result.json').exists():
                results.append(dict(case=name,**json.loads((folder/'result.json').read_text())))
                (args.output/'sweep.json').write_text(json.dumps(results,indent=2))
                print(f'KEPT {name}',flush=True)
                continue
            if folder.exists():raise RuntimeError(f'Refusing to overwrite {folder}')
            print(f'START {name}',flush=True)
            result=run_case(folder,args.build,rate,rfft,args.seconds)
            results.append(dict(case=name,**result))
            (args.output/'sweep.json').write_text(json.dumps(results,indent=2))
            print(json.dumps(dict(case=name,status=result['status'],packets=f"{result['correct']}/{result['sent']}",
                plans=len(result['shared_activated_plans']),rd=len(result['recordings'].get('rd_records',[])),events=result['events'])),flush=True)
    return 0 if all(r['status']=='PASS' for r in results) else 1


if __name__=='__main__':raise SystemExit(main())

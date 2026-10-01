#!/usr/bin/env python3
"""Prepare the three N310 experiments, verify exact UDP payloads, and rehearse in sim.

Hardware preparation NEVER starts a radio. sim-run requires radio_backend=sim.
All output directories/files must be new. See docs/Experiment_20260922_zh-TW.md.
"""
import argparse
from collections import Counter
import copy
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import struct
import subprocess
import sys
import time
import zlib

import yaml

ROOT = Path(__file__).resolve().parents[1]


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as out:
        json.dump(value, out, indent=2)
        out.write('\n')


def prepare(args):
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    suffix = {'baseline': 'Recording', 'announcement': 'Announcement_Only',
              'joint': 'Dynamic_Power_Control'}[args.mode]
    configs = {}
    for role in ('BS', 'UE'):
        template = ROOT / f'config/{role}_N310_Monostatic_2USRP_SISO_{suffix}.yaml'
        mode_cfg = yaml.safe_load(template.read_text(encoding='utf-8'))
        base = getattr(args, role.lower() + '_base', None)
        cfg = yaml.safe_load(base.read_text(encoding='utf-8')) if base else mode_cfg
        cfg['power_control'] = copy.deepcopy(mode_cfg['power_control'])
        if args.mode == 'announcement':
            # A dense 100-symbol sensing batch at stride 20 spans 20 frames.
            # Frequent control-only frames otherwise reset every partial batch.
            cfg['power_control']['dynamic_announcement_interval_frames'] = 64
        cfg['radio'] = {'radio_backend': args.backend}
        cfg['uplink']['enabled'] = args.mode != 'announcement' and not args.downlink_only
        cfg['uplink']['arq_enabled'] = False
        cfg['downlink']['arq_enabled'] = False
        cfg['sensing']['backend_processing_enabled'] = False
        cfg['sensing']['symbol_stride'] = 20
        if role == 'UE':
            cfg['sensing']['bi_enabled'] = False
            cfg['rf_sampling']['rx_agc_enable'] = False
        cfg['network_output']['udp_input_ip'] = '127.0.0.1'
        cfg['network_output']['udp_input_port'] = 50000 if role == 'BS' else 50002
        cfg['network_output']['udp_output_ip'] = '127.0.0.1'
        cfg['network_output']['udp_output_port'] = 50003 if role == 'BS' else 50001
        cfg['network_output']['mono_sensing_output_enabled' if role == 'BS' else 'bi_sensing_output_enabled'] = False
        cfg.setdefault('runtime', {})['default_out_ip'] = '127.0.0.1'
        cfg['offline_recorder'] = dict(enable=True, output_dir='./recordings',
            dataset_id=f'{args.mode}_{role.lower()}', node_id=role.lower()+'0',
            profile='isac_full' if role == 'BS' else 'communication_full',
            queue_capacity_frames=256, start_trigger='first_payload', start_frame=0,
            max_frames=args.frames, frame_stride=1, drop_policy='drop_newest',
            save_raw_iq=True, yaml_snapshots=['BS.yaml', 'UE.yaml'])
        cfg['logging'] = dict(default_level='warn', timestamps=True, force_error=True,
                              modules={'sync':'info', 'sensing':'info', 'demod':'info', 'ul_rx':'info'})
        if args.backend == 'sim':
            simulation = yaml.safe_load((ROOT/'config/BS_Sim_Record.yaml').read_text())['simulation']
            simulation.update(session='exp_' + out.name, enable_comm_rx=True,
                enable_sensing_rx=True, enable_uplink=cfg['uplink']['enabled'],
                pacing_enabled=True, noise_power_dbfs=-70, snr_control_enable=True,
                sensing_snr_control_enable=False,
                target_snr_db=args.snr, cfo_hz=args.cfo, sample_rate_offset_ppm=args.sro,
                timing_offset_samples=0, control_port=10002,
                comm_multipath_taps=[dict(delay_samples=0, gain_db=args.snr-57.5, phase_deg=0)],
                targets=[dict(range_m=300*2e6/args.rate, velocity_mps=0, gain_db=-6, angle_deg=0),
                         dict(range_m=1500*2e6/args.rate, velocity_mps=0, gain_db=-12, angle_deg=0)],
                bistatic_targets=[])
            cfg['simulation'] = simulation
            cfg['rf_sampling'].update(sample_rate=args.rate, bandwidth=args.rate)
            cfg['uplink']['bs_dl_ul_timing_diff' if role == 'BS' else 'ue_timing_advance'] = -10
            cfg['sensing']['rx_channel_count'] = 1 if role == 'BS' else 0
            if role == 'BS':
                cfg['sensing']['rx_channels'] = cfg['sensing']['rx_channels'][:1]
                cfg['sensing']['rx_channels'][0].update(alignment=0, rx_cpu_core=-1, processing_cpu_core=-1)
            for key, value in cfg['cpu_cores'].items():
                if key in ("affinity_mode", "reserved_physical_cores"):
                    continue
                cfg['cpu_cores'][key] = [-1]*len(value) if isinstance(value, list) else -1
            if args.mode != 'baseline' and role == 'BS':
                cfg['power_control'].update(csi_min_observations=2, optimizer_update_interval_frames=32,
                    optimizer_activation_lead_frames=32,
                    dynamic_announcement_interval_frames=64 if args.mode=='announcement' else 2,
                    dynamic_announcement_guard_frames=20, optimizer_dual_search_rate_samples=11,
                    optimizer_dual_search_power_samples=11)
        configs[role] = cfg
        (out/f'{role}.yaml').write_text(yaml.safe_dump(cfg, sort_keys=False), encoding='utf-8')
    write_json(out/'preparation.json', dict(mode=args.mode, backend=args.backend,
        frames=args.frames, source_root=str(ROOT), bases=[str(args.bs_base), str(args.ue_base)],
        simulation_overrides=(configs['BS'].get('simulation') if args.backend=='sim' else None)))
    print(out, flush=True)


def packet(run, sequence, size=256):
    seed = run.encode() + struct.pack('!Q', sequence)
    header = b'OISAC21\0' + hashlib.sha256(run.encode()).digest()[:8] + struct.pack('!Q', sequence)
    data = header + hashlib.shake_256(seed).digest(size-len(header)-4)
    return data + struct.pack('!I', zlib.crc32(data))


def send(args):
    sent = []
    started = time.monotonic()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        for seq in range(args.count):
            data = packet(args.run, seq)
            udp.sendto(data, (args.host, args.port))
            sent.append(data.hex())
            time.sleep(args.interval)
    write_json(args.output, dict(run=args.run, sent=sent, count=len(sent),
                                elapsed_s=time.monotonic()-started, bytes_per_packet=256))


def receive(args):
    packets = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
        udp.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4*1024*1024)
        udp.bind((args.host, args.port))
        udp.settimeout(.2)
        started = time.monotonic()
        print(f'Listening {args.host}:{args.port}', flush=True)
        try:
            while time.monotonic()-started < args.seconds:
                try:
                    data = udp.recv(65536)
                    packets.append(data.hex())
                except socket.timeout:
                    pass
        except KeyboardInterrupt:
            pass
    write_json(args.output, dict(received=packets, count=len(packets), elapsed_s=time.monotonic()-started))


def truth(sent_path, received_path):
    tx = json.loads(Path(sent_path).read_text())
    rx = json.loads(Path(received_path).read_text())
    expected = set(tx['sent'])
    matched = [x for x in rx['received'] if x in expected]
    correct = len(set(matched))
    corrupt = sum(x not in expected for x in rx['received'])
    return dict(sent=tx['count'], correct_unique=correct, missing_or_wrong=tx['count']-correct,
        corrupt_or_unexpected_outputs=corrupt, duplicate_correct=len(matched)-correct,
        correct_delivery_ratio=correct/tx['count'] if tx['count'] else None,
        packet_error_ratio=1-correct/tx['count'] if tx['count'] else None,
        goodput_mbps=correct*tx['bytes_per_packet']*8/tx['elapsed_s']/1e6,
        pass_=tx['count']>0 and correct==tx['count'] and corrupt==0,
        definition='Exact match of every byte, including run ID, sequence and CRC; missing packets count as errors.')


def compare(args):
    report = truth(args.sent, args.received)
    write_json(args.output, report)
    print(json.dumps(report), flush=True)
    return 0 if report['pass_'] else 2


def sim_run(args):
    out = args.directory.resolve()
    bs = yaml.safe_load((out/'BS.yaml').read_text())
    ue = yaml.safe_load((out/'UE.yaml').read_text())
    if any(c['radio']['radio_backend'] != 'sim' for c in (bs, ue)):
        raise ValueError('sim-run refuses physical radios')
    if (out/'run_result.json').exists() or (out/'recordings').exists():
        raise ValueError('Use a NEW prepared directory for every run')
    env = dict(os.environ, OPENISAC_ASSET_DIR=str(ROOT), OMP_NUM_THREADS='1', MPLBACKEND='Agg')
    procs, handles, result = {}, [], {}

    def start(name, command):
        handle = (out/f'{name}.log').open('xb')
        handles.append(handle)
        procs[name] = subprocess.Popen(command, cwd=out, env=env, stdout=handle, stderr=subprocess.STDOUT)
        return procs[name]

    def pump(seconds):
        until = time.monotonic()+seconds
        while time.monotonic()<until:
            for name in ('ChannelSimulator', 'UE', 'BS'):
                if name in procs and procs[name].poll() is not None:
                    raise RuntimeError(f'{name} exited early: {procs[name].returncode}')
            time.sleep(.1)

    try:
        preflight = subprocess.run([sys.executable, str(ROOT/'scripts/preflight_recording.py'),
            str(out/'BS.yaml'), str(out/'UE.yaml'), '--launch-dir', str(out)],
            cwd=out, env=env, capture_output=True, text=True)
        (out/'preflight.log').write_text(preflight.stdout+preflight.stderr)
        if preflight.returncode:
            raise RuntimeError('preflight failed')
        for name in ('ChannelSimulator', 'UE', 'BS'):
            start(name, [str(args.build.resolve()/name)])
            pump(.8)
        if not getattr(args, 'allow_unsynchronized_ue', False):
            deadline = time.monotonic()+45
            while 'receiver state NORMAL' not in (out/'UE.log').read_text(errors='replace'):
                if time.monotonic()>deadline:
                    raise RuntimeError('UE NORMAL timeout')
                pump(.25)
        # Dynamic control/idle waveform may already have staged a plan. Keep
        # sending ordinary payload throughout recording and plan transitions.
        duration = args.count*args.interval
        drain_seconds = max(1.0, float(getattr(args, 'drain_seconds', 8.0)))
        directions = ['dl', 'ul'] if bs['uplink']['enabled'] else ['dl']
        script = str(Path(__file__).resolve())
        for direction in directions:
            port = 50001 if direction=='dl' else 50003
            start(direction+'_receive', [sys.executable, script, 'receive', '--port', str(port),
                '--seconds', str(duration+drain_seconds), '--output', str(out/f'{direction}_received.json')])
        pump(.5)
        for direction in directions:
            port = 50000 if direction=='dl' else 50002
            start(direction+'_send', [sys.executable, script, 'send', '--port', str(port),
                '--run', out.name+'_'+direction, '--count', str(args.count), '--interval', str(args.interval),
                '--output', str(out/f'{direction}_sent.json')])
        pump(duration+drain_seconds+1)
        for direction in directions:
            if procs[direction+'_send'].wait(timeout=10) or procs[direction+'_receive'].wait(timeout=10):
                raise RuntimeError('traffic helper failed')
            result[direction] = truth(out/f'{direction}_sent.json', out/f'{direction}_received.json')
    except Exception as error:
        result['error'] = str(error)
    finally:
        # Flush receivers/recorders while the simulated clock is still running.
        for name in ('BS', 'UE'):
            if name in procs and procs[name].poll() is None:
                procs[name].send_signal(signal.SIGINT)
        for name in ('BS', 'UE'):
            if name in procs:
                try:
                    procs[name].wait(timeout=20)
                except subprocess.TimeoutExpired:
                    procs[name].kill()
                    procs[name].wait()
        for proc in procs.values():
            if proc.poll() is None:
                proc.send_signal(signal.SIGINT)
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        for handle in handles:
            handle.close()
    result['exit_codes'] = {name:proc.returncode for name,proc in procs.items()}
    result['events'] = {}
    result['recorder_stats'] = {}
    for role in ('bs', 'ue'):
        root = out/'recordings'/f"{json.loads((out/'preparation.json').read_text())['mode']}_{role}"
        if (root/'events.jsonl').exists():
            result['events'][role] = dict(Counter(json.loads(line)['event'] for line in (root/'events.jsonl').read_text().splitlines()))
        if (root/'recorder_stats.json').exists():
            result['recorder_stats'][role] = json.loads((root/'recorder_stats.json').read_text())
    result['traffic_pass'] = all(result.get(d,{}).get('pass_',False) for d in (['dl','ul'] if bs['uplink']['enabled'] else ['dl']))
    bs_events = result['events'].get('bs', {})
    ue_events = result['events'].get('ue', {})
    dynamic = bs['power_control'].get('dynamic_enabled', False)
    result['control_pass'] = (
        (bs_events.get('power_control_plan_activated_bs', 0)>0
         and ue_events.get('power_control_plan_activated_ue', 0)>0
         and (bs_events.get('power_control_plan_acknowledged', 0)>0 if bs['uplink']['enabled']
              else bs_events.get('power_control_plan_acknowledged', 0)==0))
        if dynamic else bs_events.get('power_control_plan_activated_bs', 0)==0)
    result['allow_unsynchronized_ue'] = bool(getattr(args, 'allow_unsynchronized_ue', False))
    result['ue_synchronized'] = ue_events.get('ue_receiver_normal',0)>0
    result['recording_loss_free'] = len(result['recorder_stats'])==2 and all(
        (stats.get('frames_committed', 0)>0 or (role=='ue' and result['allow_unsynchronized_ue'])) and all(stats.get(key)==0 for key in
            ('frames_dropped_queue_full','writer_failures','events_dropped_queue_full','frames_not_submitted'))
        for role,stats in result['recorder_stats'].items())
    write_json(out/'run_result.json', result)
    print(json.dumps(result), flush=True)
    return 0 if result['traffic_pass'] and result['control_pass'] and result['recording_loss_free'] and not result.get('error') and all(code==0 for code in result['exit_codes'].values()) else 2


def analyze(args):
    out = args.directory.resolve()
    analysis = out/args.analysis_name
    analysis.mkdir(exist_ok=True)
    results = {}
    commands = {
        'integrity': ['check_recording.py', str(out/'recordings'), '--output', str(analysis/'recording_check.json')],
        'communication': ['analyze_communication_recording.py', str(out/'recordings'),
                          '--output', str(analysis/'communication'), '--no-open-plots'],
        'sensing': ['analyze_sensing_recording.py', str(out/'recordings'), '--output', str(analysis/'sensing'),
                    '--mode', 'monostatic', '--no-videos', '--plot-every-frames', '100',
                    '--maximum-range-m', str(args.maximum_range)],
    }
    env = dict(os.environ, MPLBACKEND='Agg')
    for name, command in commands.items():
        with (analysis/f'{name}.log').open('w') as handle:
            proc = subprocess.run([sys.executable, str(ROOT/'scripts'/command[0]), *command[1:]],
                                  stdout=handle, stderr=subprocess.STDOUT, env=env)
        results[name+'_exit_code'] = proc.returncode
    for name, path in [('integrity','recording_check.json'),
                       ('communication','communication/communication_report.json'),
                       ('sensing','sensing/sensing_report.json')]:
        report_path = analysis/path
        if report_path.exists():
            report = json.loads(report_path.read_text())
            results[name+'_health_ok'] = report.get('health_ok')
            results[name+'_issues'] = report.get('errors', report.get('anomalies', []))
            if name=='sensing':
                for key in ('processed_batches','failed_batches','truth_metrics_by_mti'):
                    results[key] = report.get(key)
    write_json(analysis/'analysis_result.json', results)
    print(json.dumps({k:(dict(count=len(v), codes=dict(Counter(x.get('code') for x in v)))
                         if k.endswith('_issues') else v) for k,v in results.items()}), flush=True)
    return 0 if all(results.get(k+'_exit_code')==0 for k in commands) else 2


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='command', required=True)
    prep = sub.add_parser('prepare')
    prep.add_argument('--mode', choices=['baseline','announcement','joint'], required=True)
    prep.add_argument('--backend', choices=['sim','uhd'], required=True)
    prep.add_argument('--output', type=Path, required=True)
    prep.add_argument('--bs-base', type=Path)
    prep.add_argument('--ue-base', type=Path)
    prep.add_argument('--frames', type=int, default=160)
    prep.add_argument('--downlink-only', action='store_true')
    prep.add_argument('--rate', type=float, default=2e6)
    prep.add_argument('--snr', type=float, default=40)
    prep.add_argument('--cfo', type=float, default=0)
    prep.add_argument('--sro', type=float, default=0)
    prep.set_defaults(func=prepare)
    tx = sub.add_parser('send')
    tx.add_argument('--run', required=True)
    tx.add_argument('--count', type=int, default=600)
    tx.add_argument('--interval', type=float, default=.05)
    for cmd in (tx, sub.add_parser('receive')):
        cmd.add_argument('--host', default='127.0.0.1')
        cmd.add_argument('--port', type=int, required=True)
        cmd.add_argument('--output', type=Path, required=True)
        if cmd is tx:
            cmd.set_defaults(func=send)
        else:
            cmd.add_argument('--seconds', type=float, default=120)
            cmd.set_defaults(func=receive)
    check = sub.add_parser('compare')
    check.add_argument('--sent', type=Path, required=True)
    check.add_argument('--received', type=Path, required=True)
    check.add_argument('--output', type=Path, required=True)
    check.set_defaults(func=compare)
    sim = sub.add_parser('sim-run')
    sim.add_argument('--directory', type=Path, required=True)
    sim.add_argument('--build', type=Path, required=True)
    sim.add_argument('--count', type=int, default=600)
    sim.add_argument('--interval', type=float, default=.05)
    sim.set_defaults(func=sim_run)
    analysis = sub.add_parser('analyze')
    analysis.add_argument('--directory', type=Path, required=True)
    analysis.add_argument('--maximum-range', type=float, default=2000)
    analysis.add_argument('--analysis-name', default='analysis')
    analysis.set_defaults(func=analyze)
    args = parser.parse_args()
    if args.command=='prepare' and args.downlink_only and args.mode!='baseline':
        parser.error('--downlink-only is only valid for baseline')
    if getattr(args, 'count', 1)<=0 or getattr(args, 'interval', 1)<=0 or getattr(args, 'frames', 1)<=0:
        parser.error('count, interval and frames must be positive')
    return args.func(args) or 0


if __name__=='__main__':
    raise SystemExit(main())

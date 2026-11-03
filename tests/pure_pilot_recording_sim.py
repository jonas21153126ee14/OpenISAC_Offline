"""Run the 1104 pure-pilot profile in software radio, with staggered starts.

Never starts UHD. Clock offsets apply only inside child processes, not to the OS.
The simulator sample clock is test truth, not a hardware cross-PC time reference.
"""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import time
import uuid

import yaml

ROOT = Path(__file__).resolve().parents[1]
CLOCK_SHIM = r'''
#define _GNU_SOURCE
#include <dlfcn.h>
#include <stdlib.h>
#include <time.h>
int clock_gettime(clockid_t id, struct timespec *ts) {
    static int (*real_clock_gettime)(clockid_t, struct timespec *);
    if (!real_clock_gettime) real_clock_gettime = dlsym(RTLD_NEXT, "clock_gettime");
    int result = real_clock_gettime(id, ts);
    if (result == 0 && id == CLOCK_REALTIME) {
        const char *offset = getenv("PILOT_TEST_HOST_OFFSET_SECONDS");
        if (offset) ts->tv_sec += strtoll(offset, 0, 10);
    }
    return result;
}
'''
DRAIN_SOURCE = r'''
#include "ShmRing.hpp"
#include <csignal>
#include <iostream>
#include <vector>
std::atomic<int> active{1};
void stop(int) { active.store(0); }
int main(int argc, char **argv) {
    std::signal(SIGINT, stop);
    if (argc > 2 && std::string(argv[2]) == "noise") {
        sim_shm::ShmRing tx, sensing;
        if (!tx.open(sim_shm::make_shm_name(argv[1], "tx"), &active, 10.0) ||
            !sensing.open(sim_shm::make_shm_name(argv[1], "rx.sens0"), &active, 10.0)) return 2;
        tx.set_timeline_origin(0);
        std::thread sink([&] {
            std::vector<sim_shm::sample_t> buffer(65536);
            while (active.load()) sensing.pop_block(buffer.data(), buffer.size(), &active, 0.1);
        });
        std::vector<sim_shm::sample_t> zero(65536);
        unsigned long long samples=0;
        while (active.load()) samples += tx.push_block(zero.data(),zero.size(),&active,0.1);
        sink.join();
        std::cout << "pre_BS_noise_input_samples=" << samples << '\n';
        return 0;
    }
    sim_shm::ShmRing ring;
    if (!ring.open(sim_shm::make_shm_name(argv[1], "rx.comm"), &active, 10.0)) return 2;
    std::vector<sim_shm::sample_t> samples(65536);
    unsigned long long discarded=0;
    while (active.load()) discarded += ring.pop_block(samples.data(), samples.size(), &active, 0.1);
    std::cout << "discarded_samples=" << discarded << " next_sample=" << ring.absolute_consumed() << '\n';
    return 0;
}
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--first', choices=['BS', 'UE'], default='UE')
    parser.add_argument('--delay', type=float, default=5)
    parser.add_argument('--seconds', type=float, default=12)
    parser.add_argument('--frames', type=int, default=128)
    parser.add_argument('--raw-batches', type=int, default=512)
    parser.add_argument('--bs-clock-offset', type=int, default=0)
    parser.add_argument('--ue-clock-offset', type=int, default=3600)
    parser.add_argument('--cfo', type=float, default=0)
    parser.add_argument('--sro', type=float, default=0)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    source = ROOT / 'config/1104/01_Pilot_Channel'
    configs = {role: yaml.safe_load((source / f'{role}.yaml').read_text()) for role in ('BS', 'UE')}
    simulation = yaml.safe_load((ROOT / 'config/BS_Sim_Record.yaml').read_text())['simulation']
    simulation.update(session='pilot1104_' + uuid.uuid4().hex[:12], enable_comm_rx=True,
        enable_sensing_rx=True, enable_uplink=False, pacing_enabled=True,
        snr_control_enable=False, noise_power_dbfs=-65, cfo_hz=args.cfo,
        sample_rate_offset_ppm=args.sro, timing_offset_samples=0, ring_capacity_samples=1048576,
        comm_multipath_taps=[dict(delay_samples=0, gain_db=0, phase_deg=0),
                             dict(delay_samples=5, gain_db=-8, phase_deg=35)],
        targets=[dict(range_m=300, velocity_mps=0, gain_db=-12, angle_deg=0)],
        bistatic_targets=[dict(range_m=0, velocity_mps=0, gain_db=-1000, angle_deg=0)],
        control_port=24002)
    for role, cfg in configs.items():
        cfg['radio']['radio_backend'] = 'sim'
        cfg['simulation'] = copy.deepcopy(simulation)
        cfg['offline_recorder'].update(output_dir=str(out/'recordings'),
            dataset_id=role.lower(), max_frames=args.frames)
        if role == 'UE':
            cfg['offline_recorder']['rx_stream_max_batches'] = args.raw_batches
        for key, value in cfg['network_output'].items():
            if key.endswith('_port'):
                cfg['network_output'][key] = value + 1000
        cfg['logging']['modules'].update(sync='info', offline='info', mod_profiling='warn')
    # Hardware alignment 67 is not a delay present in the software channel.
    configs['BS']['sensing']['rx_channels'][0]['alignment'] = 0
    for role in ('BS', 'UE'):
        launch = out/role.lower()
        launch.mkdir()
        for name, cfg in configs.items():
            (launch/f'{name}.yaml').write_text(yaml.safe_dump(cfg, sort_keys=False))
        shutil.copy2(source/'capture_manifest.json', launch/'capture_manifest.json')
    (out/'host_clock_offset.c').write_text(CLOCK_SHIM)
    subprocess.run(['cc', '-shared', '-fPIC', '-O2', str(out/'host_clock_offset.c'),
                    '-ldl', '-o', str(out/'host_clock_offset.so')], check=True)
    (out/'pre_ue_discard.cpp').write_text(DRAIN_SOURCE)
    subprocess.run(['c++', '-std=c++17', '-O2', '-pthread', '-I'+str(ROOT/'include'),
                    str(out/'pre_ue_discard.cpp'), '-o', str(out/'pre_ue_discard')], check=True)
    env = dict(os.environ, OPENISAC_ASSET_DIR=str(ROOT), OMP_NUM_THREADS='1')
    processes, logs, timeline = {}, [], []
    origin = time.monotonic()

    def start(name):
        log = (out/f'{name}.log').open('wb')
        logs.append(log)
        child_env = dict(env)
        if name in ('BS', 'UE'):
            child_env['LD_PRELOAD'] = str(out/'host_clock_offset.so')
            child_env['PILOT_TEST_HOST_OFFSET_SECONDS'] = str(
                args.bs_clock_offset if name == 'BS' else args.ue_clock_offset)
        processes[name] = subprocess.Popen([str(args.build.resolve()/name)],
            cwd=out/('ue' if name == 'UE' else 'bs'), env=child_env,
            stdout=log, stderr=subprocess.STDOUT)
        timeline.append(dict(event='start', process=name, elapsed_s=time.monotonic()-origin))

    error = None
    try:
        start('ChannelSimulator')
        time.sleep(0.8)
        log=(out/'pre_ue_discard.log').open('wb')
        logs.append(log)
        processes['pre_ue_discard']=subprocess.Popen(
            [str(out/'pre_ue_discard'),simulation['session'],'noise' if args.first=='UE' else 'discard'],
            stdout=log,stderr=subprocess.STDOUT)
        start(args.first)
        time.sleep(args.delay)
        processes['pre_ue_discard'].send_signal(signal.SIGINT)
        processes['pre_ue_discard'].wait(timeout=3)
        start('BS' if args.first == 'UE' else 'UE')
        deadline = time.monotonic() + args.seconds
        while time.monotonic() < deadline:
            if any(p.poll() is not None for n,p in processes.items() if n!='pre_ue_discard'):
                raise RuntimeError('process exited early')
            time.sleep(0.2)
    except Exception as exc:
        error = repr(exc)
    finally:
        for name in ('BS',):
            proc = processes.get(name)
            if proc is not None and proc.poll() is None:
                timeline.append(dict(event='stop', process=name, elapsed_s=time.monotonic()-origin))
                proc.send_signal(signal.SIGINT)
        # Keep UE and the channel hub alive while BS finishes its last send.
        proc=processes.get('BS')
        if proc is not None:
            try:proc.wait(timeout=30)
            except subprocess.TimeoutExpired:proc.kill();proc.wait()
        time.sleep(.5)
        proc=processes.get('UE')
        if proc is not None and proc.poll() is None:
            timeline.append(dict(event='stop',process='UE',elapsed_s=time.monotonic()-origin))
            proc.send_signal(signal.SIGINT)
        if 'pre_ue_discard' in processes and processes['pre_ue_discard'].poll() is None:
            processes['pre_ue_discard'].send_signal(signal.SIGINT)
            processes['pre_ue_discard'].wait(timeout=3)
        for name in ('UE', 'BS'):
            proc = processes.get(name)
            if proc is not None:
                try:
                    proc.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
        proc = processes.get('ChannelSimulator')
        if proc is not None and proc.poll() is None:
            proc.send_signal(signal.SIGINT)
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        for log in logs:
            log.close()
    result = dict(evidence='software_radio_not_N310', source_profile=str(source),
        source_yaml_sha256={r: hashlib.sha256((source/f'{r}.yaml').read_bytes()).hexdigest() for r in configs},
        args={k: str(v) if isinstance(v, Path) else v for k,v in vars(args).items()},
        timeline=timeline, error=error, exit_codes={n:p.returncode for n,p in processes.items()},
        sample_rate_hz=configs['BS']['rf_sampling']['sample_rate'],
        adaptations=['radio=sim, known channel', 'BS sensing alignment=0',
                     'isolated sessions/ports/directories', 'bounded recorder budgets from CLI',
                     'per-process CLOCK_REALTIME offsets; monotonic clock unchanged',
                     'BS-first: discard pre-UE samples to prevent simulator backpressure',
                     'UE-first: supply noise before BS starts, consuming real raw-capture budget'])
    (out/'run.json').write_text(json.dumps(result, indent=2)+'\n')
    print(json.dumps(result), flush=True)
    return 0 if error is None and all(v==0 for v in result['exit_codes'].values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())

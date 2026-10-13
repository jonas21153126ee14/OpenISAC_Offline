"""Benchmark fixed scaled-cache generation; optionally compare an archived original binary."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import statistics
import subprocess


def export_plans(source, target):
    data = json.loads(source.read_text())
    plans = sorted(data['plans'].values(), key=lambda p: p['plan_id'])
    lines = [f'{len(plans)} 1024']
    for plan in plans:
        # The live stream records only data bins. Both methods get identical
        # QPSK/P=1 placeholders for 16 pilots + DC, which never emit idle data.
        ids, powers = [1]*1024, [1.0]*1024
        assert len(plan['data_indices']) == len(plan['power_linear']) == len(plan['constellation_ids']) == 1007
        for k, cid, power in zip(plan['data_indices'], plan['constellation_ids'], plan['power_linear']):
            assert 0 < k < 1024
            ids[k], powers[k] = cid, power
        lines.append(str(plan['plan_id']))
        lines.extend(f'{cid} {p:.17g}' for cid, p in zip(ids, powers))
    target.write_text('\n'.join(lines)+'\n')


def summarize(rows):
    summary = []
    for case in dict.fromkeys(r['case'] for r in rows):
        periods = sorted({r.get('period_frames', 0) for r in rows if r['case'] == case})
        for period in periods:
            selected = [r for r in rows if r['case'] == case and r.get('period_frames', 0) == period]
            hashes = {r['waveform_hash'] for r in selected}
            if len(hashes) != 1:
                raise RuntimeError(f'Waveform mismatch: {case}, period={period}: {hashes}')
            entry = dict(case=case, period_frames=period, waveform_equal=True, methods={})
            for method in dict.fromkeys(r['method'] for r in selected):
                group = [r for r in selected if r['method'] == method]
                metrics = {}
                keys = ['us_per_frame'] if period else ['configure_us', 'fill_us']
                for key in keys:
                    values = [r[key] if period else r[key]['mean'] for r in group]
                    metrics[key] = dict(median_mean=statistics.median(values), min_mean=min(values), max_mean=max(values))
                    if not period:
                        metrics[key]['median_p99'] = statistics.median(r[key]['p99'] for r in group)
                entry['methods'][method] = metrics
            summary.append(entry)
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--build', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--allocations', type=Path, required=True)
    p.add_argument('--baseline', type=Path)
    p.add_argument('--repeats', type=int, default=6)
    p.add_argument('--cpu', type=int, default=2)
    p.add_argument('--simulate', action='store_true')
    p.add_argument('--seconds', type=float, default=65)
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    plans = args.output/'recorded_plans.txt'
    export_plans(args.allocations, plans)
    methods = ['scaled_cache']
    if args.baseline: methods.insert(0, 'original_cache')
    executables = {m: args.baseline if m == 'original_cache' else args.build/'IdleSymbolBenchmark' for m in methods}
    metadata = dict(platform=platform.platform(), python=platform.python_version(), cpu=args.cpu,
        allowed_cpus=sorted(os.sched_getaffinity(0)), repeats=args.repeats,
        compiler=subprocess.check_output(['c++','--version'],text=True).splitlines()[0],
        binaries={m: dict(path=str(exe), sha256=hashlib.sha256(exe.read_bytes()).hexdigest()) for m,exe in executables.items()},
        plan_source=str(args.allocations), source_sha256=hashlib.sha256(args.allocations.read_bytes()).hexdigest(),
        inactive_bin_assumption='16 pilots and DC use identical QPSK/P=1 placeholders; never emitted as idle data',
        layout='FFT=1024, 1007 data bins, 93 payload symbols = 93651 idle RE/frame',
        measurement='Release, one pinned guest CPU; 32 configure + 50 fill warmup; 300 configure + 500 fill samples/trial; rotating method order',
        limitation='VMware wall clock, not N310 streaming or dedicated physical CPU timing')
    (args.output/'environment.json').write_text(json.dumps(metadata,indent=2))
    rows=[]
    with (args.output/'microbench.jsonl').open('w') as output:
        for rep in range(args.repeats):
            order=methods[rep%len(methods):]+methods[:rep%len(methods)]
            if rep%2: order=order[::-1]
            for method in order:
                print(f'BENCH {rep+1}/{args.repeats} {method}',flush=True)
                command=['taskset','-c',str(args.cpu),str(executables[method]),method,str(rep),str(plans)]
                run=subprocess.run(command,text=True,capture_output=True,check=True)
                for line in run.stdout.splitlines():
                    row=json.loads(line); rows.append(row); output.write(line+'\n')
                output.flush()
    (args.output/'microbench_summary.json').write_text(json.dumps(summarize(rows),indent=2))
    if args.simulate:
        import dc_null_dynamic_sweep as sweep
        results=[]
        for trial,method in enumerate(['scaled_cache']):
            print(f'SIM {trial+1}/1 {method}',flush=True)
            folder=args.output/f'sim_{trial+1}_{method}'
            result=sweep.run_case(folder,args.build,100_000_000,4096,args.seconds)
            log=(folder/'BS_active.log').read_text(errors='replace')
            if f'Idle symbol method: {method}' not in log: raise RuntimeError('Runtime method not confirmed')
            result['modulation_deadline_misses']=sum(r[0] for r in result['deadline_reports'])
            result['profiled_frames']=sum(r[1] for r in result['deadline_reports'])
            result['timing_pass']=bool(result['profiled_frames']) and result['modulation_deadline_misses']==0
            if not result['timing_pass']: result['status']='PARTIAL'
            (folder/'result.json').write_text(json.dumps(result,indent=2))
            results.append(result)
            (args.output/'simulation_summary.json').write_text(json.dumps(results,indent=2))
            print(json.dumps(dict(method=method,packets=f"{result['correct']}/{result['sent']}",
                plans=len(result['shared_activated_plans']),misses=result['modulation_deadline_misses'],status=result['status'])),flush=True)
    return 0


if __name__=='__main__': raise SystemExit(main())

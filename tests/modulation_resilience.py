"""Bounded real BS/UE simulation and deliberate modulation-starvation recovery.

Fault injection requires OPENISAC_ENABLE_TIMING_FAULT_INJECTION=ON at build time
and is refused by the BS on hardware backends. No RF transmission is performed.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re

import dc_null_dynamic_sweep as sweep


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--seconds', type=float, default=65)
    parser.add_argument('--rates', type=int, nargs='+', default=[30720000, 61440000, 100000000])
    parser.add_argument('--stall-us', type=int, default=0)
    args = parser.parse_args()
    if args.seconds < 35 or not 0 <= args.stall_us <= 500000:
        parser.error('use at least 35 s and a stall between 0 and 500000 us')
    args.output.mkdir(parents=True, exist_ok=False)
    if args.stall_us:
        os.environ['OPENISAC_TEST_MOD_STALL_US'] = str(args.stall_us)
    else:
        os.environ.pop('OPENISAC_TEST_MOD_STALL_US', None)
    original_configs = sweep.make_case_configs

    def configs(rate, range_fft):
        bs, ue = original_configs(rate, range_fft)
        # Capture long enough to span forced stalls and recovery, not only startup.
        if args.stall_us:
            for config in (bs, ue):
                config['offline_recorder']['max_frames'] = 48
        return bs, ue

    sweep.make_case_configs = configs
    results = []
    for rate in args.rates:
        folder = args.output / f'fs_{rate}'
        print(f'START rate={rate} stall_us={args.stall_us}', flush=True)
        result = sweep.run_case(folder, args.build, rate, 4096, args.seconds)
        log = (folder/'BS.log').read_text(errors='replace')
        timing = re.search(r'Modulation summary: frames=(\d+), budget_overruns=(\d+), max_ms=([\d.]+), budget_ms=([\d.]+)', log)
        result['timing_summary'] = (dict(frames=int(timing[1]), misses=int(timing[2]),
            max_ms=float(timing[3]), budget_ms=float(timing[4])) if timing else None)
        result['injected_stalls'] = log.count('TEST modulation stall:')
        fallback = re.search(r'TX continuity summary: idle_fallback_frames=(\d+)', log)
        result['fallback_frames'] = int(fallback[1]) if fallback else None
        events = []
        for path in folder.glob('recordings/**/events.jsonl'):
            events.extend(json.loads(line) for line in path.read_text().splitlines())
        fallbacks = [e for e in events if e.get('event') == 'tx_idle_fallback']
        result['fallback_event_count'] = len(fallbacks)
        last_fallback_ns = max((e.get('host_time_ns', 0) for e in fallbacks), default=0)
        packet_audit = json.loads((folder/'udp_packets.json').read_text())
        result['correct_packets_after_last_fallback'] = sum(
            p['known'] and not p['duplicate'] and p['host_time_ns'] > last_fallback_ns
            for p in packet_audit['received']) if fallbacks else None
        result['fallback_event_integrity'] = bool(fallback) and len(fallbacks) == result['fallback_frames']
        # The fallback plan must match the most recently emitted normal plan.
        # It must not advertise/transmit an as-yet-unsent candidate or payload.
        active = None
        plan_integrity = True
        bs_events = [e for e in events if e.get('event') in
                     ('power_control_plan_activated_bs', 'tx_idle_fallback')]
        for event in sorted(bs_events, key=lambda e: (e.get('air_frame_seq', 0), e.get('host_time_ns', 0))):
            match = re.search(r'plan_id=(\d+|none)', event.get('detail', ''))
            plan = match[1] if match else None
            if event['event'] == 'power_control_plan_activated_bs':
                active = plan
            else:
                plan_integrity &= plan == (active or 'none') and 'payload_packets=0' in event['detail']
        result['fallback_plan_integrity'] = plan_integrity
        result['stall_us'] = args.stall_us
        result['timing_pass'] = bool(timing) and int(timing[2]) == 0
        result['continuity_pass'] = (result['payload_pass'] and result['dynamic_pass']
            and result['runtime_clean'] and result['recordings'].get('pass', False)
            and result['fallback_event_integrity'] and plan_integrity
            and result['event_counts'].get('sensing_sampling_gap', 0) == 0)
        if args.stall_us:
            result['continuity_pass'] &= (result['injected_stalls'] > 0 and
                result['fallback_frames'] is not None and result['fallback_frames'] > 0
                and result['correct_packets_after_last_fallback'] > 0)
            # Intentional stalls remain real budget overruns in the report.
            result['status'] = 'PASS' if result['continuity_pass'] else 'PARTIAL'
        else:
            result['status'] = 'PASS' if (result['continuity_pass'] and result['timing_pass']
                and result['fallback_frames'] == 0) else 'PARTIAL'
        result['binary_sha256'] = {name: hashlib.sha256((args.build/name).read_bytes()).hexdigest()
                                   for name in ('BS', 'UE', 'ChannelSimulator')}
        (folder/'result.json').write_text(json.dumps(result, indent=2))
        results.append(result)
        (args.output/'summary.json').write_text(json.dumps(results, indent=2))
        print(json.dumps({k: result[k] for k in ('sample_rate', 'status', 'sent', 'correct',
            'timing_summary', 'fallback_frames', 'injected_stalls', 'continuity_pass')}), flush=True)
    return 0 if all(r['status'] == 'PASS' for r in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())

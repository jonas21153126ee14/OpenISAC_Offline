"""BS/UE bootstrap checks; deliberately reject normal config before radio setup."""
import argparse
import copy
import json
import os
from pathlib import Path
import subprocess

import yaml
from constellation_sim_smoke import make_configs, ROOT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=False)
    allowed = sorted(os.sched_getaffinity(0))
    bs, ue = make_configs(legacy=True)
    env = dict(os.environ, OPENISAC_ASSET_DIR=str(ROOT))
    env.pop('OPENISAC_CPU_AFFINITY', None)
    cases = [
        ('invalid_mode', dict(affinity_mode='invalid'), None, False, 'mode must be auto or manual'),
        ('negative_reservation', dict(reserved_physical_cores=-1), None, False, 'must be non-negative'),
        ('all_reserved', dict(reserved_physical_cores=1000000), None, False, 'leaves no application cores'),
        ('restricted_cpuset', {}, None, True, 'leaves no application cores'),
        ('invalid_environment', {}, 'invalid', False, 'mode must be auto or manual'),
        ('manual_override', dict(reserved_physical_cores=1000000), 'manual', False, '[CPU affinity] mode=manual'),
        ('auto_override', dict(affinity_mode='manual', reserved_physical_cores=1000000), 'auto', False, 'leaves no application cores'),
        ('old_yaml_defaults', None, None, False, '[CPU affinity] mode=auto'),
    ]
    rows = []
    for role, original in (('BS', bs), ('UE', ue)):
        for name, changes, override, restrict, expected in cases:
            cfg = copy.deepcopy(original)
            cfg['cpu_bootstrap_test_stop'] = True  # invalid top-level scalar, rejected after CPU bootstrap
            cfg['cpu_cores'].update(affinity_mode='auto', reserved_physical_cores=2)
            if changes is None:
                cfg['cpu_cores'].pop('affinity_mode')
                cfg['cpu_cores'].pop('reserved_physical_cores')
            else:
                cfg['cpu_cores'].update(changes)
            directory = args.output / f'{role}_{name}'
            directory.mkdir()
            (directory / f'{role}.yaml').write_text(yaml.safe_dump(cfg, sort_keys=False))
            run_env = dict(env)
            if override is not None:
                run_env['OPENISAC_CPU_AFFINITY'] = override
            command = [str(args.build.resolve() / role)]
            if restrict:
                command = ['taskset', '-c', ','.join(map(str, allowed[:2]))] + command
            result = subprocess.run(command, cwd=directory, env=run_env, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, text=True, timeout=15)
            (directory / 'output.log').write_text(result.stdout)
            passed = result.returncode != 0 and expected in result.stdout
            if name in ('manual_override', 'old_yaml_defaults'):
                # Successful CPU bootstrap reaches the deliberately invalid
                # normal configuration, without ever initializing a radio.
                passed = passed and '[CPU affinity] startup failed' not in result.stdout and 'cpu_bootstrap_test_stop' in result.stdout
            else:
                passed = passed and '[CPU affinity] startup failed' in result.stdout
            rows.append(dict(role=role, case=name, command=command, override=override,
                             returncode=result.returncode, expected=expected, pass_=passed))
    report = dict(pass_=all(row['pass_'] for row in rows), cases=rows)
    (args.output / 'result.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if report['pass_'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

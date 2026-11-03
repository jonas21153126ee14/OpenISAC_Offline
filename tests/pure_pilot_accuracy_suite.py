"""Reproducible 1104 recording/accuracy matrix; software radio only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--case',action='append',choices=['ue_first','bs_first_clock_offsets','ue_first_reverse_offsets','no_overlap'])
    args=parser.parse_args()
    args.output=args.output.resolve();args.output.mkdir(parents=True,exist_ok=False)
    cases=[
        dict(name='ue_first',first='UE',bs=0,ue=3600,cfo=0,sro=0,seconds=8,frames=0),
        dict(name='bs_first_clock_offsets',first='BS',bs=-7200,ue=86400,cfo=5000,sro=20,seconds=8,frames=0),
        dict(name='ue_first_reverse_offsets',first='UE',bs=3600,ue=-86400,cfo=-7000,sro=-35,seconds=10,frames=0),
        dict(name='no_overlap',first='BS',bs=-7200,ue=86400,cfo=0,sro=0,seconds=4,frames=128),
    ]
    def command(label,command,path):
        print(label,flush=True)
        result=subprocess.run(command,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
        path.write_text(result.stdout)
        if result.returncode and label!='check no_overlap':
            print(result.stdout[-6000:],flush=True)
            raise RuntimeError(f'{label}: exit {result.returncode}')
        return result.returncode
    results={}
    for case in cases:
        if args.case and case['name'] not in args.case:continue
        # Each case writes multiple GB. Finish the previous case's delayed
        # filesystem writeback before competing for the same VM disk again.
        os.sync()
        name=case['name'];run=args.output/name
        cmd=[sys.executable,str(ROOT/'tests/pure_pilot_recording_sim.py'),'--build',str(args.build),
             '--output',str(run),'--first',case['first'],'--delay','5','--seconds',str(case['seconds']),
             '--frames',str(case['frames']),'--raw-batches','80000','--bs-clock-offset',str(case['bs']),
             '--ue-clock-offset',str(case['ue']),'--cfo',str(case['cfo']),'--sro',str(case['sro'])]
        command('simulate '+name,cmd,args.output/(name+'.launch.log'))
        code=command('check '+name,[sys.executable,str(ROOT/'scripts/check_pilot_recording.py'),
                     str(run/'recordings'),'--output',str(run/'check.json')],run/'check.log')
        check=json.loads((run/'check.json').read_text())
        truth=None
        if name=='no_overlap':
            assert code==1 and not check['pass_'] and check['independent_channels_ok'] and check['matched_frames']==0
        else:
            assert check['pass_']
            command('accuracy '+name,[sys.executable,str(ROOT/'tests/pure_pilot_sim_truth.py'),str(run)],run/'truth.log')
            truth=json.loads((run/'truth.json').read_text());assert truth['pass_']
        results[name]=dict(expected_outcome_met=True,recording=check,accuracy=truth)
        print(json.dumps(dict(case=name,matched=check['matched_frames'],common_cpis=check['common_complete_cpis'],
              accuracy_pass=truth['pass_'] if truth else None)),flush=True)
    profile=ROOT/'config/1104/01_Pilot_Channel'
    summary=dict(scope='software only; 896 active bins; null bins unmeasured',pass_=True,cases=results,
        binary_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in [args.build/n for n in ('BS','UE','ChannelSimulator')]},
        profile_sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in profile.iterdir() if p.suffix in ('.yaml','.json')})
    (args.output/'suite.json').write_text(json.dumps(summary,indent=2)+'\n')
    print('All expected recording/accuracy outcomes passed.',flush=True)


if __name__=='__main__':main()

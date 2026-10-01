#!/usr/bin/env python3
"""Sequential VMware RF transition scouting and independent, paired comparisons.

All profiles come from BS / ChannelSimulator / UE recordings. Exploratory seeds
never enter the formal comparison. Raw recordings, failures and logs are retained.
"""
from __future__ import annotations

import argparse
from collections import Counter
import contextlib
import json
from pathlib import Path
import time

import numpy as np

import rf_sensing_experiment as rf
from rf_sensing_statistics import calibrate_detector, evaluate_profiles, mean_ci, validate_detector


def emit(value):
    print(json.dumps(value, allow_nan=False), flush=True)


def point(args, group, rate, snr, seed, scene):
    name=f"{group}_r{rate:g}_snr{snr:g}_seed{seed}_{scene}"
    directory=args.output/"runs"/name
    audit_file=directory/"rf_live_audit.json"
    if not audit_file.exists():
        if args.command=="analyze":
            raise RuntimeError(f"missing recorded point; analyze never starts radios: {name}")
        if directory.exists():
            raise RuntimeError(f"incomplete existing run requires inspection: {directory}")
        directory.parent.mkdir(parents=True,exist_ok=True)
        started=time.time()
        with (args.output/(name+".runner.log")).open("w") as handle, contextlib.redirect_stdout(handle):
            rf.materialize(argparse.Namespace(prepared=args.prepared,output=directory,
                calibration=args.calibration,group=group,rate=rate,snr=snr,seed=seed,scene=scene,dynamic=False))
            rf.run_live(argparse.Namespace(directory=directory,build=args.build,count=1500,interval=.01))
        audit=json.loads(audit_file.read_text())
        progress=dict(point=name,valid=audit["valid"],failures=audit["failures"],
            complete_cpis=audit["complete_cpis"],per=audit["packet_error_ratio"],seconds=round(time.time()-started,2))
        with (args.output/"progress.jsonl").open("a") as handle:
            handle.write(json.dumps(progress)+"\n")
        emit(progress)
    audit=json.loads(audit_file.read_text())
    if not audit["valid"]:
        raise RuntimeError(f"invalid trial, retained for diagnosis: {name}: {audit['failures']}")
    if (audit["group"],audit["rate"],audit["snr_db"],audit["seed"],audit["scene"])!=(group,rate,snr,seed,scene):
        raise RuntimeError("existing audit does not match requested point")
    if audit["calibration_sha256"]!=rf.sha(args.calibration):
        raise RuntimeError("QPSK calibration changed")
    return audit,np.load(directory/"rf_profiles.npy")


def metrics(spec, profiles, noise, targets, detector):
    # An independent recorded empty scene estimates the noise power; a noiseless
    # reference waveform is never substituted for a received measurement.
    clean=np.sqrt(np.maximum(np.mean(abs(profiles)**2,axis=0)-np.mean(abs(noise)**2,axis=0),0)).astype(complex)
    cells=np.arange(spec["range_cells"][0],spec["range_cells"][1]+1)
    return evaluate_profiles(profiles,clean,noise,targets,detector,cells,
        rf.C/(2*spec["sample_rate_hz"]),spec["range_gate_bins"])


def scout(args, manifest):
    spec=manifest["spec"]; cells=np.arange(spec["range_cells"][0],spec["range_cells"][1]+1)
    previous=args.output/"scout.json"
    rows=json.loads(previous.read_text()) if previous.exists() else []
    for rate in args.rates:
        for snr in args.snrs:
            # One seed is only a location probe; it is never formal inference.
            _,noise=point(args,"A",rate,snr,spec["exploration_seed_offset"]+1,"empty")
            audit,profiles=point(args,"A",rate,snr,spec["exploration_seed_offset"],"strong_weak")
            detector=calibrate_detector(noise,cells,spec["false_alarm_probability_per_cell"])
            result=metrics(spec,profiles,noise,spec["scenes"]["strong_weak"],detector)
            row=dict(rate=rate,snr_db=snr,group="A",independent_seeds=1,
                evidence="exploratory software-radio recording; not formal inference",
                packet_error_ratio=audit["packet_error_ratio"],**result)
            rows=[r for r in rows if (r["rate"],r["snr_db"])!=(rate,snr)]+[row]
            rf.write_json(previous,rows)
            emit(dict(scout_rate=rate,snr_db=snr,strong_pd=result["targets"][0]["pd"],
                weak_pd=result["targets"][1]["pd"]))


def comparison(args, manifest):
    spec=manifest["spec"]; selection_file=args.output/"selection.json"
    if selection_file.exists():
        selection=json.loads(selection_file.read_text())
    else:
        scouts=json.loads((args.output/"scout.json").read_text())
        selected=[]
        for rate in spec["minimum_rates"]:
            candidates=[r for r in scouts if r["group"]=="A" and r["rate"]==rate and .1<=r["targets"][1]["pd"]<=.9]
            if not candidates: raise ValueError(f"no measured transition candidate for rate {rate}")
            chosen=min(candidates,key=lambda r:(abs(r["targets"][1]["pd"]-.5),r["snr_db"]))
            selected.append(dict(rate=rate,snr_db=chosen["snr_db"],exploratory_weak_pd=chosen["targets"][1]["pd"]))
        selection=dict(rule="For each minimum rate, choose baseline A weak-target Pd closest to 0.5 among 0.1..0.9 probes; ties choose lower SNR.",
            conditions=selected,scene="strong_weak",seeds=spec["seeds"],cpis_per_seed=spec["cpis_per_seed"],
            splits=dict(calibration=spec["calibration_seed_offset"],validation=spec["validation_seed_offset"],evaluation=0),
            noise_estimator="independent validation empty scene with matched replicate index",
            expected_runs=4*len(selected)*len(spec["seeds"])*3)
        rf.write_json(selection_file,selection)
    for seed in spec["seeds"]:
        for condition in selection["conditions"]:
            rate,snr=condition["rate"],condition["snr_db"]
            groups="ABCD"[seed%4:]+"ABCD"[:seed%4]
            for group in groups:
                for offset,scene in [(spec["calibration_seed_offset"],"empty"),
                    (spec["validation_seed_offset"],"empty"),(0,"strong_weak")]:
                    point(args,group,rate,snr,seed+offset,scene)
    analyze(args,manifest)


def analyze(args,manifest):
    spec=manifest["spec"]; selection=json.loads((args.output/"selection.json").read_text())
    cells=np.arange(spec["range_cells"][0],spec["range_cells"][1]+1)
    rows=[]; detectors=[]; summaries=[]; comparisons=[]
    for condition in selection["conditions"]:
        rate,snr=condition["rate"],condition["snr_db"]
        for group in "ABCD":
            cal=[point(args,group,rate,snr,seed+spec["calibration_seed_offset"],"empty")[1] for seed in spec["seeds"]]
            val=[point(args,group,rate,snr,seed+spec["validation_seed_offset"],"empty")[1] for seed in spec["seeds"]]
            detector=calibrate_detector(np.concatenate(cal),cells,spec["false_alarm_probability_per_cell"])
            validation=validate_detector(cal,val,cells,detector)
            detectors.append(dict(group=group,rate=rate,snr_db=snr,validation=validation,**detector))
            for seed,noise in zip(spec["seeds"],val):
                audit,profiles=point(args,group,rate,snr,seed,"strong_weak")
                result=metrics(spec,profiles,noise,spec["scenes"]["strong_weak"],detector)
                for target in result["targets"]:
                    rows.append(dict(group=group,rate=rate,snr_db=snr,seed=seed,
                        valid=validation["pass_"],miss_rate=1-target["pd"],
                        packet_error_ratio=audit["packet_error_ratio"],
                        byte_exact_goodput_mbps=audit["byte_exact_goodput_mbps"],**target))
        for delay in (8,20):
            subset=[r for r in rows if (r["rate"],r["delay_samples"])==(rate,delay)]
            for group in "ABCD":
                entries=[r for r in subset if r["group"]==group]
                summaries.append(dict(group=group,rate=rate,snr_db=snr,delay_samples=delay,
                    false_alarm_validation_pass=all(r["valid"] for r in entries),
                    metrics={key:mean_ci([r[key] for r in entries if r[key] is not None])
                        for key in ("pd","miss_rate","range_rmse_m","output_snr_db","packet_error_ratio","byte_exact_goodput_mbps")}))
            for lhs,rhs in [("B","A"),("C","A"),("D","A"),("D","B"),("D","C")]:
                for metric in ("pd","miss_rate","range_rmse_m","output_snr_db","packet_error_ratio","byte_exact_goodput_mbps"):
                    lookup={g:{r["seed"]:r for r in subset if r["group"]==g and r["valid"]} for g in (lhs,rhs)}
                    differences=[lookup[lhs][seed][metric]-lookup[rhs][seed][metric]
                        for seed in sorted(lookup[lhs].keys()&lookup[rhs].keys())
                        if lookup[lhs][seed][metric] is not None and lookup[rhs][seed][metric] is not None]
                    comparisons.append(dict(rate=rate,snr_db=snr,delay_samples=delay,contrast=lhs+"-"+rhs,
                        metric=metric,**mean_ci(differences)))
    out=args.output/"analysis"; out.mkdir(exist_ok=True)
    rf.write_json(out/"detectors.json",detectors); rf.write_json(out/"measurements.json",rows)
    rf.write_json(out/"group_summary.json",summaries); rf.write_json(out/"paired_comparisons.json",comparisons)
    plans={key:dict(selected_constellation_counts=dict(Counter(plan["ids"])),
        analytic_prediction={k:v for k,v in plan.items() if k not in ("ids","power")})
        for key,plan in manifest["plans"].items()}
    rf.write_json(out/"optimizer_predictions.json",plans)
    report=dict(evidence="VMware BS / ChannelSimulator / UE",hardware_measured=False,
        complete=all(d["validation"]["pass_"] for d in detectors),
        expected_comparison_runs=selection["expected_runs"],independent_seeds=len(spec["seeds"]),
        cpis_per_seed=spec["cpis_per_seed"],conditions=selection["conditions"],
        false_alarm_validation_passes=sum(d["validation"]["pass_"] for d in detectors),
        detector_count=len(detectors),scope="Frozen common-CSI strong/weak scene; dynamic announcements, single-target sweep and hardware not measured.")
    rf.write_json(out/"summary.json",report); emit(report)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("command",choices=["scout","compare","analyze"])
    for key in ("prepared","build","calibration","output"): p.add_argument("--"+key,type=Path,required=True)
    p.add_argument("--snrs",type=float,nargs="+",default=[0,-10,-20,-30])
    p.add_argument("--rates",type=float,nargs="+",default=[4,6])
    args=p.parse_args()
    if args.command=="analyze" and not args.output.is_dir(): raise ValueError("study directory does not exist")
    args.output.mkdir(parents=True,exist_ok=True)
    manifest=json.loads((args.prepared/"experiment.json").read_text())
    if args.command=="analyze":
        # Analysis may be corrected without changing or relabeling acquisition
        # provenance. Missing runs still fail in point(); no radios are started.
        acquisition=json.loads((args.output/"provenance.json").read_text())
        if (rf.sha(args.prepared/"experiment.json")!=acquisition["prepared_sha256"]
            or rf.sha(args.calibration)!=acquisition["calibration_sha256"]):
            raise RuntimeError("analysis inputs differ from recorded acquisition provenance")
        analyze(args,manifest)
        rf.write_json(args.output/"analysis/analysis_version.json",dict(
            acquisition_provenance=acquisition,
            analyzer_sha256=rf.sha(__file__),statistics_sha256=rf.sha(Path(__file__).with_name("rf_sensing_statistics.py")),
            zero_ci_tolerance="1e-12 times max(1, maximum absolute observation)",
            profiles_sha256={str(path.relative_to(args.output)):rf.sha(path)
                for path in sorted((args.output/"runs").glob("*/rf_profiles.npy"))}))
        return
    if any(rf.sha(rf.ROOT/path)!=digest for path,digest in manifest["source_sha256"].items()):
        raise RuntimeError("source differs from prepared snapshot")
    provenance=dict(prepared_sha256=rf.sha(args.prepared/"experiment.json"),calibration_sha256=rf.sha(args.calibration),
        transition_script_sha256=rf.sha(__file__),
        binaries={name:rf.sha(args.build/name) for name in ("BS","UE","ChannelSimulator")})
    provenance_file=args.output/"provenance.json"
    if provenance_file.exists() and json.loads(provenance_file.read_text())!=provenance:
        raise RuntimeError("experiment provenance changed; use a new study directory")
    rf.write_json(provenance_file,provenance)
    (args.output/"transition_script.py").write_bytes(Path(__file__).read_bytes())
    (args.output/"experiment.json").write_bytes((args.prepared/"experiment.json").read_bytes())
    {"scout":scout,"compare":comparison,"analyze":analyze}[args.command](args,manifest)


if __name__=="__main__":
    main()

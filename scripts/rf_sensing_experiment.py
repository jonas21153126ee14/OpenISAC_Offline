#!/usr/bin/env python3
"""RF factorial experiment: native plans, reproducible IQ model, software-radio configs.

model is explicitly a stochastic OFDM reference, not a BS/UE, decoder, or N310
measurement. Actual byte-exact goodput/PER is collected by the software-radio
runner. Default config and scope are in docs/RF_Sensing_Experiment_zh-TW.md.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor
from collections import Counter
import copy
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys

import numpy as np
import yaml

if __package__:
    from .experiment_config import hardware_config, rf_spec
else:
    from experiment_config import hardware_config, rf_spec

from rf_sensing_statistics import calibrate_detector, validate_detector, evaluate_profiles, mean_ci, paired_comparisons, live_validity

ROOT = Path(__file__).resolve().parents[1]
C = 299792458.0


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, allow_nan=False)+"\n", encoding="utf-8")


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def validate_spec(s):
    if s["receiver"] != "RF" or s["average_power"] != 1 or s["peak_power"] != 4:
        raise ValueError("this phase requires RF and average/peak power 1/4")
    if s["coherent_symbols"] != 100 or s["fft_size"] < 32 or s["cpis_per_seed"] < 1:
        raise ValueError("invalid FFT/CPI settings")
    seeds=s["seeds"]
    families=[set(seeds),{x+s["calibration_seed_offset"] for x in seeds},
              {x+s["validation_seed_offset"] for x in seeds}]
    if "exploration_seed_offset" in s:
        families.append({x+s["exploration_seed_offset"] for x in seeds})
    if len(seeds)<2 or len(set(seeds))!=len(seeds) or any(x<0 for x in seeds):
        raise ValueError("need at least two distinct nonnegative seeds")
    if any(families[a]&families[b] for a in range(len(families)) for b in range(a+1,len(families))):
        raise ValueError("calibration/validation/evaluation seeds overlap")
    if set(s["groups"]) != set("ABCD"):
        raise ValueError("four groups required")
    for group,values in s["groups"].items():
        scope=s.get("extended_catalog_size",13)
        if scope not in (13,16): raise ValueError("extended catalog must contain 13 or 16 entries")
        expected=list(range(1,8 if group in "AB" else scope+1))
        if values["constellation_ids"]!=expected or values["power_policy"]!=("uniform" if group in "AC" else "optimized"):
            raise ValueError("invalid factorial group definition")
    lo,hi=s["range_cells"]
    if not 0<=lo<hi<min(s["fft_size"],s["cp_length"]):
        raise ValueError("analysis cells must lie within CP-supported range")
    for targets in s["scenes"].values():
        for t in targets:
            if not lo+s["range_gate_bins"]<=t["delay_samples"]<=hi-s["range_gate_bins"] or t["velocity_mps"]!=0:
                raise ValueError("first phase requires static targets inside ROI")


def prepare(args):
    s=yaml.safe_load(args.spec.read_text(encoding="utf-8")) if args.spec else rf_spec(getattr(args,"preset","standard"))
    validate_spec(s)
    out=args.output.resolve(); out.mkdir(parents=True,exist_ok=False)
    exe=args.planner.resolve()
    catalog=json.loads(subprocess.check_output([str(exe),"--catalog"],text=True))
    n=s["fft_size"]; k=np.arange(n)
    # One immutable noiseless calibration, shared across groups, seeds and scenes.
    h=np.exp(-2j*np.pi*k*8/n)+.1*np.exp(-2j*np.pi*k*20/n)
    gains=abs(h)**2; gains/=gains.mean()
    plans={}
    for rate in s["minimum_rates"]:
        for group,g in s["groups"].items():
            values=[n,rate,g["power_policy"],len(g["constellation_ids"]),
                    *g["constellation_ids"],*np.ones(n),*gains]
            stdin=" ".join(map(str,values))+"\n"
            proc=subprocess.run([str(exe)],input=stdin,text=True,capture_output=True,check=True)
            p=json.loads(proc.stdout); p.update(group=group,power_policy=g["power_policy"])
            if not set(p["ids"])<=set(g["constellation_ids"]) or not np.isclose(np.mean(p["power"]),1,atol=1e-8):
                raise RuntimeError("native plan violated experiment constraints")
            if g["power_policy"]=="uniform" and not np.allclose(p["power"],1,atol=1e-12):
                raise RuntimeError("uniform plan changed power")
            key=f"{group}_r{rate:g}"; plans[key]=p
            (out/f"{key}.input.txt").write_text(stdin,encoding="utf-8")
            write_json(out/f"{key}.json",p)
    sources=["src/power_control/Phase2Optimizer.cpp","src/power_control/Constellation.cpp",
             "src/power_control/SensingExperimentPlan.cpp","scripts/rf_sensing_experiment.py",
             "scripts/rf_sensing_statistics.py","scripts/experiment_20260922.py","scripts/experiment_config.py",
             "include/OFDMCore.hpp","include/Common.hpp","src/BS.cpp","src/UE.cpp",
             "src/ChannelSimulator.cpp","src/SensingChannel.cpp",
             "include/SensingSampling.hpp","include/SensingChannel.hpp",
             "include/power_control/Phase2Optimizer.hpp","include/power_control/TxPowerNormalization.hpp",
             "include/offline/RecorderTypes.hpp","src/offline/RecorderManager.cpp"]
    manifest=dict(spec=s,catalog=catalog,plans=plans,common_sensing_csi=gains.tolist(),
        csi_evidence="noiseless two-tap simulation calibration; not measured RF CSI",
        planner=str(exe),planner_sha256=sha(exe),source_sha256={p:sha(ROOT/p) for p in sources})
    write_json(out/"experiment.json",manifest)
    snapshot=out/"source"; snapshot.mkdir()
    for name in sources:
        target=snapshot/name; target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes((ROOT/name).read_bytes())
    print(json.dumps(dict(prepared=str(out),plans=len(plans))),flush=True)


def range_profile(channel):
    """Zero-Doppler coherent average; symmetric Hamming range window, unit peak gain."""
    n=channel.shape[-1]
    window=np.hamming(n); window/=window.mean()
    return np.fft.ifft(channel.mean(axis=-2)*window,axis=-1)


def noise_profiles(plan,catalog,seed,cpis,m):
    """Common random payload labels/noise across groups; distinct streams across seeds.

    Realized useful-symbol transmit energy is exactly one in each CPI (unitary
    OFDM Parseval normalization). This is a reference waveform, without CP,
    pilots, radio backoff, decoder or scheduling effects.
    """
    rng=np.random.default_rng(np.random.SeedSequence([seed,3101]))
    nrng=np.random.default_rng(np.random.SeedSequence([seed,3102]))
    ids=np.asarray(plan["ids"]); power=np.asarray(plan["power"]); n=len(ids)
    profiles=np.empty((cpis,n),complex); inverse_energy=[]; exemplar=None
    for first in range(0,cpis,10):
        count=min(10,cpis-first)
        labels=rng.integers(0,2**32,size=(count,m,n),dtype=np.uint64)
        tx=np.empty(labels.shape,complex)
        for id in np.unique(ids):
            entry=catalog[int(id)]; points=np.array(entry["points"])
            symbols=points[:,0]+1j*points[:,1]; mask=ids==id
            tx[:,:,mask]=symbols[labels[:,:,mask]%len(symbols)]*np.sqrt(power[mask])
        tx/=np.sqrt(np.mean(abs(tx)**2,axis=(1,2),keepdims=True))
        noise=(nrng.normal(size=tx.shape)+1j*nrng.normal(size=tx.shape))/math.sqrt(2)
        profiles[first:first+count]=range_profile(noise/tx)
        inverse_energy.extend(np.mean(1/abs(tx)**2,axis=(1,2)).tolist())
        if exemplar is None: exemplar=(tx[0],noise[0])
    return profiles,inverse_energy,exemplar


def model_job(job):
    manifest,plan,seed,offset=job
    s=manifest["spec"]; catalog={x["id"]:x for x in manifest["catalog"]}
    p,energy,_=noise_profiles(plan,catalog,seed+offset,s["cpis_per_seed"],s["coherent_symbols"])
    return p,float(np.mean(energy))


def model(args):
    manifest=json.loads((args.prepared/"experiment.json").read_text(encoding="utf-8"))
    s=manifest["spec"]; validate_spec(s)
    out=args.output.resolve(); out.mkdir(parents=True,exist_ok=False)
    write_json(out/"experiment.json",manifest)
    cells=np.arange(s["range_cells"][0],s["range_cells"][1]+1)
    n=s["fft_size"]; k=np.arange(n); rows=[]; detectors=[]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for key,plan in manifest["plans"].items():
            calibration=list(pool.map(model_job,[(manifest,plan,seed,s["calibration_seed_offset"]) for seed in s["seeds"]]))
            detector=calibrate_detector(np.concatenate([x[0] for x in calibration]),cells,s["false_alarm_probability_per_cell"])
            validation=list(pool.map(model_job,[(manifest,plan,seed,s["validation_seed_offset"]) for seed in s["seeds"]]))
            holdout=validate_detector([x[0] for x in calibration],[x[0] for x in validation],cells,detector)
            detector.update(plan=key,validation=holdout,
                validation_seeds=[seed+s["validation_seed_offset"] for seed in s["seeds"]])
            detector["validation_pass"]=holdout["pass_"]
            detectors.append(detector)
            outputs=list(pool.map(model_job,[(manifest,plan,seed,0) for seed in s["seeds"]]))
            for seed,(unit_noise,inv) in zip(s["seeds"],outputs):
                for snr in s["reference_snr_db"]:
                    noise_variance=10**(-snr/10)
                    noise=unit_noise*math.sqrt(noise_variance)
                    d=dict(detector,threshold=detector["threshold"]*noise_variance)
                    for scene,targets in s["scenes"].items():
                        clean=np.zeros(n,complex)
                        for t in targets:
                            h=10**(t["relative_power_db"]/20)*np.exp(-2j*np.pi*k*t["delay_samples"]/n)
                            clean+=range_profile(h[None,:])
                        metrics=evaluate_profiles(noise+clean,clean,noise,targets,d,cells,C/(2*s["sample_rate_hz"]),s["range_gate_bins"])
                        snrs=[t["output_snr_db"] for t in metrics["targets"] if t["output_snr_db"] is not None]
                        rows.append(dict(group=plan["group"],rate=plan["minimum_rate"],snr_db=snr,scene=scene,
                            seed=seed,valid=True,detector_validated=detector["validation_pass"],
                            evidence="stochastic_ofdm_reference",complete_cpis=s["cpis_per_seed"],
                            tx_useful_symbol_power=1.0,measured_inverse_energy=inv,
                            mean_output_snr_db=float(np.mean(snrs)) if snrs else None,
                            byte_exact_goodput_mbps=None,packet_error_ratio=None,**metrics))
            print(json.dumps(dict(completed_plan=key,calibration_pfa=detector["target_pfa"],
                                  measured_holdout_pfa=detector["validation"]["mean"])),flush=True)
    write_json(out/"measurements.json",rows); write_json(out/"detectors.json",detectors)
    eligible=[dict(r,valid=r["valid"] and r["detector_validated"]) for r in rows]
    summary=dict(evidence="stochastic OFDM reference using production C++ plans/constellations; no live radio or decoder",
        complete_points=len(rows),complete_cpis=sum(r["complete_cpis"] for r in rows),
        detector_validation_pass=all(d["validation_pass"] for d in detectors),
        paired_comparisons=paired_comparisons(eligible),
        ceiling_effect=all(r["pd"] in (1.0,None) for r in rows),
        physical_hardware_verified=False,production_link_verified=False,
        inference="zero RMSE/Pd=1 can be resolution/ceiling limited; this does not establish a sensing improvement")
    write_json(out/"summary.json",summary)
    scalar=[{k:v for k,v in r.items() if not isinstance(v,(list,dict))} for r in rows]
    with (out/"measurements.csv").open("w",newline="",encoding="utf-8") as f:
        writer=csv.DictWriter(f,fieldnames=list(scalar[0])); writer.writeheader(); writer.writerows(scalar)
    plot_results(rows,out)
    print(json.dumps({k:v for k,v in summary.items() if k!="paired_comparisons"}),flush=True)


def plot_results(rows,out):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig,axes=plt.subplots(2,3,figsize=(13,7),squeeze=False)
    rates=sorted({r["rate"] for r in rows})
    for row,rate in enumerate(rates[:2]):
        for col,metric in enumerate(["mean_output_snr_db","range_rmse_m","pd"]):
            for group in "ABCD":
                subset=[r for r in rows if r["rate"]==rate and r["group"]==group and r["scene"]=="strong_weak"]
                xs=sorted({r["snr_db"] for r in subset})
                ys=[np.mean([r[metric] for r in subset if r["snr_db"]==x and r[metric] is not None]) for x in xs]
                axes[row,col].plot(xs,ys,"o-",label=group)
            axes[row,col].set(title=f"Rmin={rate}: {metric}",xlabel="QPSK reference input SNR (dB)")
            axes[row,col].grid(alpha=.3); axes[row,col].legend()
    fig.suptitle("Stochastic RF reference model — not measured N310 / decoded link")
    fig.tight_layout(); fig.savefig(out/"rf_comparison.png",dpi=140); plt.close(fig)


def materialize(args):
    manifest=json.loads((args.prepared/"experiment.json").read_text(encoding="utf-8")); s=manifest["spec"]
    plan=manifest["plans"][f"{args.group}_r{args.rate:g}"]
    if args.scene not in s["scenes"] or args.snr not in s["reference_snr_db"]:
        raise ValueError("point outside prepared matrix")
    qpsk_calibration=getattr(args,"qpsk_calibration",False)
    split="evaluation"; replicate=args.seed
    if not qpsk_calibration:
        options=[(name,args.seed-offset) for name,offset in [("evaluation",0),
            ("calibration",s["calibration_seed_offset"]),("validation",s["validation_seed_offset"]),
            ("exploration",s.get("exploration_seed_offset",40000))]
            if args.seed-offset in s["seeds"]]
        if len(options)!=1: raise ValueError("seed outside prepared independent splits")
        split,replicate=options[0]
    calibration=(dict(evidence="software_radio_qpsk_tx_iq",tx_power=.05**2,sample_rate_hz=s["sample_rate_hz"])
                 if qpsk_calibration else json.loads(args.calibration.read_text(encoding="utf-8")))
    if calibration.get("evidence")!="software_radio_qpsk_tx_iq" or calibration.get("tx_power",0)<=0:
        raise ValueError("measured QPSK software-radio calibration is required")
    if calibration.get("sample_rate_hz")!=s["sample_rate_hz"] or abs(calibration["tx_power"]/.05**2-1)>0.01:
        raise ValueError("QPSK calibration must match sample rate and experiment TX RMS 0.05")
    out=args.output.resolve(); out.mkdir(parents=True,exist_ok=False)
    names={x["id"]:x["name"] for x in manifest["catalog"]}
    noise_power=calibration["tx_power"]*10**(-40/10)*10**(-args.snr/10)
    for role in ("BS","UE"):
        cfg=hardware_config(role, "announcement")
        cfg["radio"]={"radio_backend":"sim"}; cfg["uplink"]["enabled"]=False
        cfg["downlink"]["arq_enabled"]=False
        # At TX RMS .05 and -40 dB channel gain, |H|^2 is about 2.5e-7.
        # The hardware-template floor 1e-6 shrinks ZF symbols to one quarter,
        # which preserves QPSK signs but destroys APSK/QAM amplitude decisions.
        if role=="UE": cfg["downlink"]["equalizer_mag_floor"]=1e-12
        cfg["rf_sampling"].update(sample_rate=s["sample_rate_hz"],bandwidth=s["sample_rate_hz"])
        cfg["ofdm_frame"].update(fft_size=s["fft_size"],cp_length=s["cp_length"],sensing_symbol_num=100)
        cfg["cpu_cores"].update(affinity_mode="auto",reserved_physical_cores=2)
        pc=cfg["power_control"]
        for field in ("subcarrier_groups","allocations","constellations","power_linear"):
            pc.pop(field,None)
        pc.update(enabled=True,optimizer_enabled=args.dynamic and role=="BS",dynamic_enabled=args.dynamic,
            optimizer_monostatic_only=args.dynamic and role=="BS",optimizer_standalone_monostatic=False,
            dynamic_announcement_only=args.dynamic,
            optimizer_sensing_mode="RF",optimizer_coherent_symbols=100,
            optimizer_minimum_average_rate=args.rate,optimizer_average_power=1,optimizer_peak_power=4,
            optimizer_allowed_constellations=[names[x] for x in s["groups"][args.group]["constellation_ids"]],
            optimizer_power_policy=s["groups"][args.group]["power_policy"],
            constellations=[names[x] for x in plan["ids"]],power_linear=plan["power"],
            average_power=1,peak_power=4,minimum_average_rate=args.rate,coherent_symbols=100,
            sensing_mode="RF",plan_id=9000+ord(args.group)*10+int(args.rate),
            dynamic_announcement_interval_frames=256,optimizer_update_interval_frames=2048)
        pc["experiment_tx_rms"]=.05
        if qpsk_calibration:
            pc.update(constellations=[names[1]]*s["fft_size"],power_linear=[1.0]*s["fft_size"],
                      minimum_average_rate=2)
        sim=yaml.safe_load((ROOT/"config/BS_Sim_Record.yaml").read_text(encoding="utf-8"))["simulation"]
        sim.update(session="rf_"+out.name,enable_comm_rx=True,enable_sensing_rx=True,enable_uplink=False,
            pacing_enabled=True,snr_control_enable=False,sensing_snr_control_enable=False,
            noise_power_dbfs=10*math.log10(noise_power),noise_seed=args.seed,
            cfo_hz=0,sample_rate_offset_ppm=0,timing_offset_samples=0,control_port=10002,
            comm_multipath_taps=[dict(delay_samples=0,gain_db=-40,phase_deg=0)],
            targets=[dict(range_m=t["delay_samples"]*C/(2*s["sample_rate_hz"]),
                          velocity_mps=0,gain_db=-40+t["relative_power_db"],angle_deg=0) for t in s["scenes"][args.scene]],
            bistatic_targets=[dict(range_m=0,velocity_mps=0,gain_db=-4000,angle_deg=0)])
        if "communication_reference_snr_db" in s:
            # Fix the DL noise floor independently; do not renormalize echoes,
            # change path gains or scale the received waveform by chunks.
            sim["comm_noise_power_dbfs"]=10*math.log10(calibration["tx_power"]*1e-4)-s["communication_reference_snr_db"]
        cfg["simulation"]=sim
        cfg["sensing"].update(backend_processing_enabled=False,symbol_stride=s["symbol_stride"],
            symbol_offset=s.get("symbol_offset",0),mti_enabled=False,output_mode="dense")
        if role=="BS":
            cfg["sensing"]["rx_channel_count"]=1
            cfg["sensing"]["rx_channels"]=cfg["sensing"]["rx_channels"][:1]
            cfg["sensing"]["rx_channels"][0].update(alignment=0,enable_system_delay_estimation=False)
        else: cfg["sensing"]["bi_enabled"]=False
        net=cfg["network_output"]
        net.update(udp_input_ip="127.0.0.1",udp_output_ip="127.0.0.1",mono_sensing_output_enabled=False,bi_sensing_output_enabled=False)
        net["udp_input_port"]=50000 if role=="BS" else 50002
        net["udp_output_port"]=50003 if role=="BS" else 50001
        cfg.setdefault("runtime",{})["default_out_ip"]="127.0.0.1"
        cfg.setdefault("logging",{}).setdefault("modules",{})["mod_profiling"]="info"
        cfg["offline_recorder"]=dict(enable=True,output_dir="./recordings",dataset_id="rf_"+role.lower(),
            node_id=role.lower()+"0",profile="isac_full" if role=="BS" else "communication_full",
            queue_capacity_frames=256,start_trigger="first_payload",start_frame=0,max_frames=s.get("recording_max_frames",200),
            frame_stride=1,drop_policy="drop_newest",save_raw_iq=qpsk_calibration and role=="BS",
            save_grid=False,save_bits=False,save_llr=False,save_rd=False,save_channel=role=="BS",
            yaml_snapshots=["BS.yaml","UE.yaml"])
        (out/f"{role}.yaml").write_text(yaml.safe_dump(cfg,sort_keys=False),encoding="utf-8")
    write_json(out/"preparation.json",dict(mode="rf",group=args.group,rate=args.rate,snr_db=args.snr,scene=args.scene,
        seed=args.seed,replicate_seed=replicate,split=split,dynamic=args.dynamic,calibration_sha256=None if qpsk_calibration else sha(args.calibration),
        qpsk_calibration=qpsk_calibration,expected_cpis=s["cpis_per_seed"],
        expected_plan_id=9000+ord(args.group)*10+int(args.rate),source_sha256=manifest["source_sha256"],
        materializer_sha256=sha(__file__),require_payload_sensing_symbols=s.get("require_payload_sensing_symbols",False)))
    print(str(out),flush=True)


def calibrate_tx(args):
    """Read a QPSK-only BS recording, after all actual digital TX multipliers."""
    snapshots=list(args.recording.glob("**/configs/BS.yaml"))
    if not snapshots: raise ValueError("calibration requires recorded BS.yaml")
    for path in snapshots:
        cfg=yaml.safe_load(path.read_text(encoding="utf-8"))
        if cfg["radio"]["radio_backend"]!="sim" or cfg["power_control"].get("experiment_tx_rms")!=.05:
            raise ValueError("expected software radio with experiment_tx_rms=0.05")
    total=0.0; count=0; sources=[]; fs=None
    for meta in args.recording.glob("**/roles/bs_downlink_tx/frames/*/metadata.json"):
        md=json.loads(meta.read_text(encoding="utf-8")); pc=md.get("power_control") or {}
        if not pc.get("constellation_ids") or any(int(x)!=1 for x in pc["constellation_ids"]):
            raise ValueError("calibration contains non-QPSK allocation")
        artifact=md.get("artifacts",{}).get("tx_raw_iq")
        if not artifact: continue
        if not md.get("stream",{}).get("complete",False):
            raise ValueError("incomplete calibration TX stream")
        path=meta.parent/artifact["path"]
        if path.suffix==".npy": iq=np.load(path)
        else: iq=np.fromfile(path,dtype="<c8")
        if not len(iq) or not np.isfinite(iq).all(): raise ValueError("invalid calibration IQ")
        total+=float(np.vdot(iq.reshape(-1),iq.reshape(-1)).real); count+=iq.size
        sources.append(dict(path=str(path),sha256=sha(path)))
        fs=md.get("ofdm",{}).get("sample_rate_hz")
    if not count or total<=0: raise ValueError("no nonzero actual BS TX raw IQ in calibration")
    write_json(args.output,dict(evidence="software_radio_qpsk_tx_iq",tx_power=total/count,
        sample_count=count,sample_rate_hz=fs,sources=sources))
    print(json.dumps(dict(tx_power=total/count,samples=count)),flush=True)


def plan_matches(pc, bs, prep):
    """An ID alone does not prove that the waveform used the requested allocation."""
    ids=pc.get("constellation_ids",[]); powers=np.asarray(pc.get("power_linear",[]),dtype=float)
    n=bs["ofdm_frame"]["fft_size"]; requested=bs["power_control"]
    allowed=set(range(1,8 if prep["group"] in "AB" else 17))
    allowed_names=requested.get("optimizer_allowed_constellations")
    if allowed_names is not None and not set(pc.get("constellation_names",[]))<=set(allowed_names): return False
    bits=pc.get("bits_per_symbol",[])
    if (pc.get("sensing_mode")!="RF" or pc.get("coherent_symbols")!=100 or
        len(ids)!=n or not set(ids)<=allowed or len(powers)!=n or
        not np.isfinite(powers).all() or np.any(powers<=0) or np.any(powers>4+1e-7) or
        not np.isclose(powers.mean(),1,atol=1e-7) or len(bits)!=n or
        np.mean(bits)<requested["minimum_average_rate"]-1e-7): return False
    if prep["group"] in "AC" and not np.allclose(powers,1,rtol=0,atol=1e-7): return False
    if not prep["dynamic"]:
        return (pc.get("constellation_names")==requested["constellations"] and
                np.allclose(powers,requested["power_linear"],rtol=1e-7,atol=1e-7))
    return True


def audit_live(args):
    directory=args.directory
    prep=json.loads((directory/"preparation.json").read_text(encoding="utf-8"))
    result=json.loads((directory/"run_result.json").read_text(encoding="utf-8"))
    matrices=[]; plan_ids=[]; incomplete=0; plan_invalid=False
    symbol_blocks=[]; generations=[]
    bs=yaml.safe_load((directory/"BS.yaml").read_text(encoding="utf-8"))
    for meta in sorted(directory.glob("recordings/**/roles/bs_monostatic_rx*/frames/*/metadata.json")):
        md=json.loads(meta.read_text(encoding="utf-8")); artifact=md.get("artifacts",{}).get("sensing_channel_pre_mti")
        if not artifact: continue
        data=np.load(meta.parent/artifact["path"])
        if data.shape!=(100,bs["ofdm_frame"]["fft_size"]) or not np.isfinite(data).all(): incomplete+=1; continue
        if md.get("sensing",{}).get("mti_enabled",True): incomplete+=1; continue
        symbol_blocks.append(md.get("sensing",{}).get("selected_symbol_indices",[]))
        generations.append(md.get("identity",{}).get("generation"))
        matrices.append(range_profile(np.fft.ifftshift(data,axes=-1)))
        pc=md.get("power_control") or {}
        if not plan_matches(pc,bs,prep): plan_invalid=True
        if "plan_id" in pc: plan_ids.append(pc["plan_id"])
    validity=live_validity(result,result.get("events",{}),result.get("recorder_stats",{}),len(matrices),
        prep["expected_cpis"],plan_ids,None if prep["dynamic"] else prep["expected_plan_id"],prep["dynamic"])
    if incomplete: validity["failures"].append("incomplete_cpi"); validity["valid"]=False
    stride=bs["sensing"]["symbol_stride"]
    if (any(len(indices)!=100 or np.any(np.diff(indices)!=stride) for indices in symbol_blocks)
        or any(a[-1]+stride!=b[0] for a,b in zip(symbol_blocks,symbol_blocks[1:]) if a and b)
        or len(set(generations))!=1 or None in generations):
        validity["failures"].append("noncontiguous_cpi_symbols_or_generation"); validity["valid"]=False
    if prep.get("require_payload_sensing_symbols",False):
        ofdm=bs["ofdm_frame"]; sync=ofdm["sync_pos"]
        reserved=set(ofdm.get("midframe_pilot_symbols",[]))|{sync}
        if ofdm.get("enable_sec_sync_symbol",False): reserved.add(sync-1)
        if ofdm.get("enable_cfo_training_sequence",False): reserved.add(sync+1)
        selected=np.asarray(symbol_blocks).ravel()
        if (not selected.size or any(int(x)%ofdm["num_symbols"] in reserved for x in selected)
            or np.any(selected%stride!=bs["sensing"].get("symbol_offset",0))):
            validity["failures"].append("sensing_symbols_not_on_requested_payload_phase"); validity["valid"]=False
    if plan_invalid: validity["failures"].append("plan_receiver_or_catalog_mismatch"); validity["valid"]=False
    powers=[]; peaks=[]; missing_power=False; incomplete_tx=False
    for meta in directory.glob("recordings/**/roles/bs_downlink_tx/frames/*/metadata.json"):
        md=json.loads(meta.read_text(encoding="utf-8"))
        if not md.get("tx_send_complete",False) or not md.get("stream",{}).get("complete",False): incomplete_tx=True
        if md.get("tx_mean_sample_power") is not None: powers.append(md["tx_mean_sample_power"])
        if md.get("tx_peak_sample_power") is not None: peaks.append(md["tx_peak_sample_power"])
        if md.get("tx_mean_sample_power") is None or md.get("tx_peak_sample_power") is None: missing_power=True
    if missing_power or not powers or not peaks or not np.allclose(powers,.05**2,rtol=.01,atol=0) or not np.isfinite(peaks).all() or max(peaks)>1:
        validity["failures"].append("actual_tx_power_mismatch_or_missing"); validity["valid"]=False
    if incomplete_tx:
        validity["failures"].append("incomplete_tx_stream"); validity["valid"]=False
    for role in ("BS","UE","ChannelSimulator"):
        log=directory/f"{role}.log"
        text=log.read_text(encoding="utf-8",errors="replace") if log.exists() else ""
        if any(t in text.lower() for t in ("underflow","overflow","queue full","reset requested","tx blank frame")):
            validity["failures"].append(role+":runtime_failure"); validity["valid"]=False
    selected=np.asarray(matrices[:prep["expected_cpis"]])
    if selected.size: np.save(directory/"rf_profiles.npy",selected)
    dl=result.get("dl",{})
    report=dict(**prep,**validity,evidence="software BS/ChannelSimulator/UE recording",
        complete_cpis=len(matrices),incomplete_cpis=incomplete,
        packet_error_ratio=dl.get("packet_error_ratio"),byte_exact_goodput_mbps=dl.get("goodput_mbps"),
        exact_correct_packets=dl.get("correct_unique"),sent_packets=dl.get("sent"),
        actual_plan_ids=sorted(set(plan_ids)),physical_hardware_verified=False)
    report["mean_tx_sample_power"]=float(np.mean(powers)) if powers else None
    write_json(directory/"rf_live_audit.json",report)
    print(json.dumps(report),flush=True)
    return 0 if validity["valid"] else 2


def prepare_calibration(args):
    args.group="A"; args.rate=4; args.scene="empty"; args.snr=30; args.seed=30000
    args.dynamic=False; args.qpsk_calibration=True; args.calibration=None
    materialize(args)


def run_live(args):
    import experiment_20260922
    # One software-radio trio at a time; process cleanup is owned by sim_run.
    if sys.platform!="linux": raise RuntimeError("BS/UE software-radio execution requires Linux")
    # A monostatic sensing trial must run even below the UE acquisition limit.
    # No received packets then means PER=1, not an unexecuted sensing trial.
    args.allow_unsynchronized_ue=True
    if not hasattr(args,"drain_seconds"): args.drain_seconds=2.0
    write_json(args.directory/"execution.json",dict(platform=sys.platform,
        binaries={name:dict(path=str(args.build.resolve()/name),sha256=sha(args.build/name))
                  for name in ("BS","UE","ChannelSimulator")},
        cpu_configuration=yaml.safe_load((args.directory/"BS.yaml").read_text(encoding="utf-8"))["cpu_cores"]))
    experiment_20260922.sim_run(args)
    audit_code=audit_live(args)
    # Link errors are valid PER samples; audit still rejects system failures.
    return audit_code


def live_matrix(args):
    """Lazy materialization: no radio starts unless --execute is explicitly set."""
    if args.execute and (sys.platform!="linux" or args.build is None):
        raise ValueError("--execute requires Linux and --build")
    manifest=json.loads((args.prepared/"experiment.json").read_text(encoding="utf-8")); s=manifest["spec"]
    out=args.output.resolve(); out.mkdir(parents=True,exist_ok=False)
    points=[]
    for rate in s["minimum_rates"]:
        for snr in s["reference_snr_db"]:
            for seed in s["seeds"]:
                groups="ABCD"[seed%4:]+"ABCD"[:seed%4]
                for group in groups:
                    for split,offset,scenes in [("calibration",s["calibration_seed_offset"],["empty"]),
                        ("validation",s["validation_seed_offset"],["empty"]),("evaluation",0,list(s["scenes"]))]:
                        for scene in scenes:
                            points.append(dict(group=group,rate=rate,snr=snr,seed=seed+offset,scene=scene,split=split))
    write_json(out/"matrix.json",dict(stage="dynamic" if args.dynamic else "frozen",points=points,executed=args.execute))
    write_json(out/"experiment.json",manifest)
    if not args.execute:
        print(json.dumps(dict(planned_points=len(points),executed=False,output=str(out))),flush=True); return
    failures=[]
    for index,p in enumerate(points):
        directory=out/f"{index:04d}_{p['group']}_r{p['rate']}_{p['split']}_{p['scene']}_snr{p['snr']}_seed{p['seed']}"
        point=argparse.Namespace(**{k:v for k,v in p.items() if k!="split"},prepared=args.prepared,
            output=directory,calibration=args.calibration,dynamic=args.dynamic)
        try:
            materialize(point)
            status=run_live(argparse.Namespace(directory=directory,build=args.build,count=2000,interval=.01))
            if status: failures.append(dict(point=p,reason="live_audit_failed"))
        except Exception as error:
            failures.append(dict(point=p,reason=str(error)))
            write_json(out/f"failure_{index:04d}.json",failures[-1])
        print(json.dumps(dict(completed=index+1,total=len(points),failures=len(failures))),flush=True)
    write_json(out/"failures.json",failures)
    status=summarize_live(argparse.Namespace(directory=out,output=out/"analysis"))
    return 2 if failures or status else 0


def summarize_live(args):
    manifest=json.loads((args.directory/"experiment.json").read_text(encoding="utf-8")); s=manifest["spec"]
    out=args.output; out.mkdir(parents=True,exist_ok=False)
    cells=np.arange(s["range_cells"][0],s["range_cells"][1]+1)
    audits=[]; failures=[]; index={}; rows=[]; detectors=[]
    for path in sorted(args.directory.glob("**/rf_live_audit.json")):
        audit=json.loads(path.read_text(encoding="utf-8")); audits.append(audit)
        if not audit["valid"]: failures.append(audit); continue
        key=(audit["group"],audit["rate"],audit["snr_db"],audit["split"],audit["scene"],audit["replicate_seed"])
        if key in index: raise ValueError("duplicate live point/seed")
        index[key]=(audit,np.load(path.parent/"rf_profiles.npy"))
    calibration_hashes={a["calibration_sha256"] for a in audits}
    if len(calibration_hashes)>1: raise ValueError("runs used different QPSK TX calibrations")
    for group in "ABCD":
        for rate in s["minimum_rates"]:
            for snr in s["reference_snr_db"]:
                def block(split,scene,seed): return index.get((group,rate,snr,split,scene,seed))
                cal=[block("calibration","empty",seed) for seed in s["seeds"]]
                val=[block("validation","empty",seed) for seed in s["seeds"]]
                if any(x is None for x in cal+val): continue
                detector=calibrate_detector(np.concatenate([x[1] for x in cal]),cells,s["false_alarm_probability_per_cell"])
                holdout=validate_detector([x[1] for x in cal],[x[1] for x in val],cells,detector)
                detectors.append(dict(group=group,rate=rate,snr_db=snr,validation=holdout,**detector))
                for seed in s["seeds"]:
                    background=block("evaluation","empty",seed)
                    if background is None: continue
                    noise=background[1]
                    for scene,targets in s["scenes"].items():
                        entry=block("evaluation",scene,seed)
                        if entry is None: continue
                        audit,profiles=entry
                        # Observable estimate: target-bin power minus independent
                        # background power. No simulated/noiseless target is substituted.
                        clean=np.sqrt(np.maximum(np.mean(abs(profiles)**2,axis=0)-np.mean(abs(noise)**2,axis=0),0)).astype(complex)
                        metrics=evaluate_profiles(profiles,clean,noise,targets,detector,cells,
                                                  C/(2*s["sample_rate_hz"]),s["range_gate_bins"])
                        snrs=[t["output_snr_db"] for t in metrics["targets"] if t["output_snr_db"] is not None]
                        rows.append(dict(group=group,rate=rate,snr_db=snr,scene=scene,seed=seed,
                            valid=holdout["pass_"],evidence="software_radio_recording",
                            mean_output_snr_db=float(np.mean(snrs)) if snrs else None,
                            snr_estimator="noise-subtracted target-bin power using independent empty-scene capture",
                            byte_exact_goodput_mbps=audit["byte_exact_goodput_mbps"],
                            packet_error_ratio=audit["packet_error_ratio"],**metrics))
    expected=len(s["groups"])*len(s["minimum_rates"])*len(s["reference_snr_db"])*len(s["seeds"])*len(s["scenes"])
    write_json(out/"measurements.json",rows); write_json(out/"detectors.json",detectors)
    report=dict(evidence="software BS/ChannelSimulator/UE",expected_points=expected,analyzed_points=len(rows),
        complete=len(rows)==expected and all(r["valid"] for r in rows),failed_runs=len(failures),
        failure_counts=dict(Counter(x for f in failures for x in f["failures"])),
        paired_comparisons=paired_comparisons(rows),physical_hardware_verified=False)
    write_json(out/"summary.json",report)
    print(json.dumps({k:v for k,v in report.items() if k!="paired_comparisons"}),flush=True)
    return 0 if report["complete"] else 2


def main():
    parser=argparse.ArgumentParser(description=__doc__); sub=parser.add_subparsers(dest="command",required=True)
    p=sub.add_parser("prepare"); p.add_argument("--planner",type=Path,required=True); p.add_argument("--spec",type=Path)
    p.add_argument("--preset",choices=["standard","transition"],default="standard")
    p.add_argument("--output",type=Path,required=True); p.set_defaults(func=prepare)
    p=sub.add_parser("model"); p.add_argument("--prepared",type=Path,required=True); p.add_argument("--output",type=Path,required=True)
    p.add_argument("--workers",type=int,default=max(1,min(4,(os.cpu_count() or 4)-2))); p.set_defaults(func=model)
    p=sub.add_parser("materialize"); p.add_argument("--prepared",type=Path,required=True); p.add_argument("--calibration",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True); p.add_argument("--group",choices=list("ABCD"),required=True)
    p.add_argument("--rate",type=float,choices=[4,6],required=True); p.add_argument("--snr",type=float,required=True)
    p.add_argument("--scene",choices=["empty","single","strong_weak"],required=True); p.add_argument("--seed",type=int,required=True)
    p.add_argument("--dynamic",action="store_true"); p.set_defaults(func=materialize)
    p=sub.add_parser("calibrate-tx"); p.add_argument("recording",type=Path); p.add_argument("--output",type=Path,required=True); p.set_defaults(func=calibrate_tx)
    p=sub.add_parser("prepare-calibration"); p.add_argument("--prepared",type=Path,required=True); p.add_argument("--output",type=Path,required=True); p.set_defaults(func=prepare_calibration)
    p=sub.add_parser("run-live"); p.add_argument("--directory",type=Path,required=True); p.add_argument("--build",type=Path,required=True)
    p.add_argument("--count",type=int,default=2000); p.add_argument("--interval",type=float,default=.01); p.set_defaults(func=run_live)
    p=sub.add_parser("live-matrix"); p.add_argument("--prepared",type=Path,required=True); p.add_argument("--calibration",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True); p.add_argument("--build",type=Path); p.add_argument("--execute",action="store_true")
    p.add_argument("--dynamic",action="store_true"); p.set_defaults(func=live_matrix)
    p=sub.add_parser("summarize-live"); p.add_argument("directory",type=Path); p.add_argument("--output",type=Path,required=True); p.set_defaults(func=summarize_live)
    p=sub.add_parser("audit-live"); p.add_argument("directory",type=Path); p.set_defaults(func=audit_live)
    args=parser.parse_args()
    if getattr(args,"workers",1)<1: parser.error("workers must be positive")
    return args.func(args) or 0


if __name__=="__main__":
    raise SystemExit(main())

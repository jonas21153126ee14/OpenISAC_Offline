"""Seed-level sensing inference. No constellation/model predictions count as IQ truth."""
from __future__ import annotations

import math
import numpy as np


def mean_ci(values, seed=20260922, repetitions=5000):
    """Bootstrap independent runs, never correlated cells/symbols within a CPI."""
    values = np.asarray(values, dtype=float)
    values = values[np.isfinite(values)]
    if len(values) < 2:
        return dict(n=int(len(values)), mean=float(values[0]) if len(values) else None,
                    ci95=None, significant=False)
    rng = np.random.default_rng(seed)
    draws = values[rng.integers(len(values), size=(repetitions, len(values)))].mean(axis=1)
    lo, hi = np.quantile(draws, [.025, .975])
    # Differences of discrete detection proportions can cancel to an exact zero
    # with a residual near 1e-18. Such a boundary must not imply significance.
    tolerance=1e-12*max(1.0,float(np.max(np.abs(values))))
    if abs(lo)<=tolerance: lo=0.0
    if abs(hi)<=tolerance: hi=0.0
    return dict(n=len(values), mean=float(values.mean()), ci95=[float(lo), float(hi)],
                significant=bool(lo > 0 or hi < 0))


def calibrate_detector(noise_profiles, cells, pfa):
    power = np.abs(np.asarray(noise_profiles)[:, cells]) ** 2
    if not 0 < pfa < 1 or power.size < 10 / pfa:
        raise ValueError("insufficient independent calibration observations for requested Pfa")
    if not np.isfinite(power).all() or power.mean() <= 0:
        raise ValueError("invalid calibration noise")
    # An empirically calibrated cell detector, NOT a claim of CA-CFAR theory.
    return dict(noise_power=float(power.mean()),
                threshold=float(np.quantile(power, 1-pfa, method="higher")),
                calibration_cells=int(power.size), target_pfa=float(pfa))


def validate_detector(calibration_blocks, validation_blocks, cells, detector, repetitions=1000):
    """Resample both independent seed sets, including threshold calibration uncertainty."""
    cal=np.asarray([np.abs(p[:,cells]).ravel()**2 for p in calibration_blocks])
    val=np.sort(np.asarray([np.abs(p[:,cells]).ravel()**2 for p in validation_blocks]),axis=1)
    count=len(cal)
    if count<2 or len(val)!=count: raise ValueError("need matching numbers of independent calibration/validation seeds")
    order=np.argsort(cal.ravel()); sorted_power=cal.ravel()[order]
    seed_labels=np.repeat(np.arange(count),cal.shape[1])[order]
    rng=np.random.default_rng(20260922); draws=[]
    for _ in range(repetitions):
        weights=np.bincount(rng.integers(count,size=count),minlength=count)
        cum=np.cumsum(weights[seed_labels])
        index=np.searchsorted(cum,(1-detector["target_pfa"])*cum[-1],side="right")
        threshold=sorted_power[min(index,len(sorted_power)-1)]
        rates=np.array([1-np.searchsorted(v,threshold,side="right")/len(v) for v in val])
        draws.append(float(rates[rng.integers(count,size=count)].mean()))
    observed=[float(np.mean(v>detector["threshold"])) for v in val]
    lo,hi=np.quantile(draws,[.025,.975])
    return dict(n=count,mean=float(np.mean(observed)),ci95=[float(lo),float(hi)],
                method="independent-seed bootstrap of calibration threshold and holdout Pfa",
                pass_=bool(lo<=detector["target_pfa"]<=hi and lo<=np.mean(observed)<=hi))


def evaluate_profiles(profiles, clean_profile, noise_profiles, targets, detector,
                      cells, range_step_m, gate=2):
    profiles = np.asarray(profiles)
    if profiles.ndim != 2 or profiles.shape != np.asarray(noise_profiles).shape:
        raise ValueError("profile shape mismatch")
    if not np.isfinite(profiles).all():
        raise ValueError("nonfinite sensing data")
    power = np.abs(profiles) ** 2
    target_results = []
    errors = []
    for target in targets:
        delay = int(target["delay_samples"])
        region = np.arange(max(cells[0], delay-gate), min(cells[-1], delay+gate)+1)
        if not len(region):
            raise ValueError("target outside analysis ROI")
        peak_bins = region[np.argmax(power[:, region], axis=1)]
        detected = power[np.arange(len(power)), peak_bins] > detector["threshold"]
        matched_errors = (peak_bins[detected]-delay)*range_step_m
        errors.extend(matched_errors.tolist())
        noise = float(np.mean(np.abs(noise_profiles[:, delay]) ** 2))
        signal = float(abs(clean_profile[delay]) ** 2)
        target_results.append(dict(delay_samples=delay, detected=int(detected.sum()),
            observations=len(profiles), pd=float(detected.mean()), missed=int((~detected).sum()),
            range_rmse_m=float(np.sqrt(np.mean(matched_errors**2))) if detected.any() else None,
            output_snr_db=10*math.log10(signal/noise) if signal > 0 and noise > 0 else None))
    false = power[:, cells] > detector["threshold"] if not targets else None
    return dict(targets=target_results,
        pd=sum(t["detected"] for t in target_results)/(len(profiles)*len(targets)) if targets else None,
        miss_rate=sum(t["missed"] for t in target_results)/(len(profiles)*len(targets)) if targets else None,
        range_rmse_m=float(np.sqrt(np.mean(np.square(errors)))) if errors else None,
        false_alarm_probability_per_cell=float(false.mean()) if false is not None else None,
        false_alarm_cells=int(false.sum()) if false is not None else None,
        tested_cells=int(false.size) if false is not None else None)


def paired_comparisons(rows):
    valid = [r for r in rows if r.get("valid", False)]
    result = []
    strata = sorted({(r["rate"], r["snr_db"], r["scene"]) for r in valid})
    for rate, snr, scene in strata:
        subset = {g: {r["seed"]: r for r in valid if
                      (r["rate"], r["snr_db"], r["scene"], r["group"]) == (rate,snr,scene,g)}
                  for g in "ABCD"}
        for lhs,rhs in [("B","A"),("C","A"),("D","A"),("D","B"),("D","C")]:
            for metric in ["pd", "miss_rate", "range_rmse_m", "mean_output_snr_db"]:
                paired=[]
                for seed in sorted(subset[lhs].keys() & subset[rhs].keys()):
                    a,b=subset[lhs][seed].get(metric),subset[rhs][seed].get(metric)
                    if a is not None and b is not None:
                        paired.append(a-b)
                if paired:
                    result.append(dict(rate=rate,snr_db=snr,scene=scene,
                        contrast=lhs+"-"+rhs,metric=metric,**mean_ci(paired)))
    return result


def live_validity(result, event_counts, stats, cpis, expected_cpis, actual_plan_ids,
                  expected_plan_id=None, dynamic=False):
    """Transport/recording failures invalidate sensing; decoder errors remain PER observations."""
    failures=[]
    if result.get("error"): failures.append("run_error")
    if result.get("dl",{}).get("sent",0)<=0 or result.get("dl",{}).get("packet_error_ratio") is None:
        failures.append("missing_byte_exact_traffic_truth")
    if not result.get("exit_codes") or any(v != 0 for v in result["exit_codes"].values()):
        failures.append("process_exit")
    if not result.get("recording_loss_free", False): failures.append("recording_loss")
    bad_tokens=("reset", "overflow", "underflow", "queue_drop", "queue_full", "sampling_gap", "stale_generation", "blank_frame", "partial_send")
    for role, events in event_counts.items():
        for event,count in events.items():
            if count and any(t in event.lower() for t in bad_tokens):
                failures.append(role+":"+event)
    if cpis < expected_cpis: failures.append("insufficient_complete_cpis")
    if not actual_plan_ids: failures.append("missing_active_plan_metadata")
    if expected_plan_id is not None and set(actual_plan_ids) != {expected_plan_id}:
        failures.append("unexpected_active_plan")
    if dynamic and not result.get("control_pass", False): failures.append("activation_failed")
    for role, values in stats.items():
        for key in ("frames_dropped_queue_full", "events_dropped_queue_full", "writer_failures", "frames_not_submitted"):
            if values.get(key, 0): failures.append(role+":"+key)
    return dict(valid=not failures, failures=sorted(set(failures)))

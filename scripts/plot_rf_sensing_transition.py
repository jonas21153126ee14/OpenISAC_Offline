#!/usr/bin/env python3
"""Render recorded RF transition probes and seed-level comparisons."""
import argparse
import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def main():
    p=argparse.ArgumentParser(); p.add_argument("directory",type=Path); args=p.parse_args()
    root=args.directory
    scouts=json.loads((root/"scout.json").read_text())
    analysis=root/"analysis"
    summary=json.loads((analysis/"group_summary.json").read_text()) if (analysis/"group_summary.json").exists() else []
    fig,axes=plt.subplots(1,2,figsize=(11,4.6),layout="constrained")
    colors={4:"#2876b8",6:"#c65a1e"}
    for rate in sorted({r["rate"] for r in scouts}):
        entries=sorted([r for r in scouts if r["rate"]==rate],key=lambda r:r["snr_db"])
        axes[0].plot([r["snr_db"] for r in entries],[r["targets"][1]["pd"] for r in entries],
            "o-",color=colors[rate],label=f"Rmin {rate:g}")
    axes[0].axhspan(.1,.9,color="gray",alpha=.09,label="Transition search band")
    axes[0].set(title="A baseline: exploratory transition (1 seed / point)",xlabel="Sensing QPSK reference SNR (dB)",ylabel="Weak-target detection probability",ylim=(-.03,1.03))
    axes[0].legend(fontsize=8)
    for rate in sorted({r["rate"] for r in summary}):
        entries=sorted([r for r in summary if r["rate"]==rate and r["delay_samples"]==20],key=lambda r:r["group"])
        offset=-.09 if rate==4 else .09
        for i,row in enumerate(entries):
            value=row["metrics"]["pd"]; ci=value["ci95"]
            axes[1].errorbar(i+offset,value["mean"],yerr=np.array([[value["mean"]-ci[0]],[ci[1]-value["mean"]]]),
                fmt="o" if row["false_alarm_validation_pass"] else "x",color=colors[rate],capsize=4,
                label=f"Rmin {rate:g}, SNR {row['snr_db']:g} dB" if i==0 else None)
    axes[1].set(title="Independent comparison: weak target",xticks=range(4),xticklabels=list("ABCD"),
        xlabel="Constellation / power group",ylabel="Detection probability (seed bootstrap 95% CI)",ylim=(-.03,1.03))
    if summary: axes[1].legend(fontsize=8)
    else: axes[1].text(.5,.5,"Formal comparison pending",ha="center",transform=axes[1].transAxes)
    for ax in axes: ax.grid(alpha=.2)
    fig.suptitle("VMware RF measurements | 100-symbol CPI | weak target -20 dB | DL reference SNR 30 dB",fontsize=11)
    fig.savefig(root/"rf_transition.png",dpi=180)
    plt.close(fig)


if __name__=="__main__": main()

"""Plot actual VMware receiver samples produced by dc_null_sim.py."""
import argparse
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("clean",type=Path)
    parser.add_argument("dc",type=Path)
    parser.add_argument("--output",type=Path,required=True)
    args=parser.parse_args()
    groups=[]
    for folder,label,color in ((args.clean,"No injected DC","#2674b6"),
                               (args.dc,"Injected receiver DC","#e16a2d")):
        data=np.load(folder/"received_bins.npz",allow_pickle=False)
        payload=np.load(folder/"classified_payload.npz",allow_pickle=False)
        report=json.loads((folder/"result.json").read_text())
        groups.append((data,report,label,color,payload))
    plt.rcParams.update({"font.family":"DejaVu Sans","font.size":11,
                         "axes.spines.top":False,"axes.spines.right":False})
    fig,axes=plt.subplots(1,2,figsize=(13.2,7.8))
    fig.patch.set_facecolor("#f7f9fc")
    for ax in axes:
        ax.set_facecolor("white"); ax.grid(alpha=.2)
        ax.axhline(0,color="#7e8795",lw=.6); ax.axvline(0,color="#7e8795",lw=.6)
        ax.set_aspect("equal",adjustable="box")
        ax.set_xlabel("In-phase (I)"); ax.set_ylabel("Quadrature (Q)")
    for data,report,label,color,payload in groups:
        zero=data["rx_bin0"]; edge=payload["bin512"]
        axes[0].scatter(zero.real,zero.imag,s=10,c=color,alpha=.45,label=f"{label} (n={len(zero):,})")
        axes[1].scatter(edge.real,edge.imag,s=5,c=color,alpha=.35,label=label)
        mean=zero.mean()
        clean=label.startswith("No")
        axes[0].annotate(f"mean = {mean.real:+.3g} {mean.imag:+.3g}j",(mean.real,mean.imag),
            xytext=(-8,15) if clean else (8,-20),ha="right" if clean else "left",
            textcoords="offset points",color=color,fontsize=9)
    ref=np.array([complex(i,q)/np.sqrt(10) for i in (-3,-1,1,3) for q in (-3,-1,1,3)])
    axes[1].scatter(ref.real,ref.imag,s=64,marker="+",color="#25354a",linewidths=1.2,label="Ideal 16-QAM")
    axes[0].scatter([0],[0],s=90,facecolors="none",edgecolors="#25354a",linewidths=1.2,label="TX bin 0 = 0")
    axes[0].set_title("Bin 0 | DC is left empty\nReceived FFT, before equalization",fontweight="bold",pad=14)
    fft_size=groups[0][1]["fft_size"]
    signed_bin=512 if 512 < (fft_size+1)//2 else 512-fft_size
    freq_mhz=signed_bin*groups[0][1]["subcarrier_spacing"]/1e6
    axes[1].set_title(f"Bin X = 512 | {freq_mhz:+.2f} MHz\nClassified 16-QAM payload, after equalization",fontweight="bold",pad=14)
    axes[1].set_xlim(-1.2,1.2); axes[1].set_ylim(-1.2,1.2)
    # Include both measured DC clusters and the true origin, without recentering.
    z=np.concatenate([g[0]["rx_bin0"] for g in groups])
    span=max(np.ptp(z.real),np.ptp(z.imag),.05)*1.4
    xmid=(min(z.real.min(),0)+max(z.real.max(),0))/2
    ymid=(min(z.imag.min(),0)+max(z.imag.max(),0))/2
    axes[0].set_xlim(xmid-span/2,xmid+span/2)
    axes[0].set_ylim(ymid-span/2,ymid+span/2)
    for ax in axes: ax.legend(loc="upper center",bbox_to_anchor=(.5,-.17),fontsize=9,framealpha=.92)
    fig.suptitle("DC-null OFDM | Actual VMware simulation samples",fontsize=18,fontweight="bold",y=.98,color="#23354d")
    clean,dc=groups[0][1],groups[1][1]
    fig.text(.5,.913,f"FFT {fft_size}  |  {clean['sample_rate']/1e6:g} MS/s  |  {clean['subcarrier_spacing']/1e3:g} kHz spacing  |  "
             f"{clean['active_subcarriers']} active carriers ({clean['pilot_subcarriers']} pilots + {clean['payload_subcarriers']} data)",ha="center",fontsize=11)
    footer=(f"Byte-exact UDP: clean {clean['correct']}/{clean['sent']}; injected DC {dc['correct']}/{dc['sent']}   |   "
            "No DC subtraction or graphical recentering\n"
            "An empty TX carrier does not remove receiver DC. This is software simulation, not an N310 measurement.")
    fig.text(.5,.025,footer,ha="center",fontsize=10,color="#425466",linespacing=1.6)
    fig.subplots_adjust(left=.07,right=.98,top=.80,bottom=.28,wspace=.23)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    fig.savefig(args.output,dpi=180,facecolor=fig.get_facecolor())
    fig.savefig(args.output.with_suffix(".svg"),facecolor=fig.get_facecolor())
    print(args.output)

if __name__=="__main__": main()

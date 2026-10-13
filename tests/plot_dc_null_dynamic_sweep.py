"""Render measured dynamic-sweep artifacts; never manufacture constellation IQ."""
import argparse
from collections import Counter
import json
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt


def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('root',type=Path)
    args=p.parse_args();root=args.root
    results=json.loads((root/'sweep.json').read_text())
    results.sort(key=lambda r:(r['sample_rate'],r['range_fft_size']))
    # The simulator can buffer/backpressure through missed modulation deadlines.
    # Include the existing timing logs in the final verdict, not only UDP health.
    for r in results:
        r.setdefault('runtime_checks_status',r['status'])
        r['modulation_deadline_misses']=sum(m for m,total in r['deadline_reports'])
        r['profiled_frames']=sum(total for m,total in r['deadline_reports'])
        r['timing_pass']=bool(r['deadline_reports']) and r['modulation_deadline_misses']==0
        if not r['timing_pass']:r['status']='PARTIAL'
        case=root/r['case']
        original=case/'result_before_timing_review.json'
        if not original.exists():original.write_bytes((case/'result.json').read_bytes())
        (case/'result.json').write_text(json.dumps({k:v for k,v in r.items() if k!='case'},indent=2))
    (root/'sweep.json').write_text(json.dumps(results,indent=2))
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,
                        'axes.spines.top':False,'axes.spines.right':False})
    rows=[]
    for r in results:
        warn=sum(v for e in r['events'].values() for v in e.values())
        rows.append([f"{r['sample_rate']/1e6:g}",str(r['range_fft_size']),f"{r['subcarrier_spacing_hz']/1000:g}",
            f"{r['recordings'].get('range_bin_spacing_m',float('nan')):.3f}",f"{r['correct']}/{r['sent']}",
            str(len(r['shared_activated_plans'])),str(len(r['recordings'].get('rd_records',[]))),
            f"{warn} / {r['modulation_deadline_misses']}",r['status']])
    fig,ax=plt.subplots(figsize=(15,6.8));fig.patch.set_facecolor('#f7f9fc');ax.axis('off')
    headers=['Rate\nMS/s','Range\nFFT','SCS\nkHz','Range grid\nm/bin','Exact UDP','Shared\nBS/UE plans','Valid RD\nbatches','Log flags /\ndeadline misses','Overall']
    table=ax.table(cellText=rows,colLabels=headers,cellLoc='center',loc='center',colWidths=[.10,.09,.11,.13,.13,.12,.1,.11,.11])
    table.auto_set_font_size(False);table.set_fontsize(11);table.scale(1,2.05)
    for (i,j),cell in table.get_celld().items():
        cell.set_edgecolor('white')
        cell.set_facecolor('#23354d' if i==0 else ('#eef3f9' if i%2 else '#ffffff'))
        if i==0:cell.set_text_props(color='white',weight='bold')
        elif j==8:cell.set_text_props(color='#18784c' if rows[i-1][8]=='PASS' else '#b56812',weight='bold')
    fig.suptitle('FFT 1024 | DC-null + dynamic allocation | VMware matrix',fontsize=17,weight='bold',y=.98)
    fig.text(.5,.91,'Only bin 0 is empty | 1023 active carriers | BS monostatic sensing + DL announcements | No uplink',ha='center')
    fig.text(.5,.035,'All attempts retained. Startup faults and modulation deadline misses remain PARTIAL. Software simulation does not certify hardware throughput.\nRange FFT refines the grid; it does not add occupied RF bandwidth. Simulated target delay is quantized to integer samples.',ha='center',fontsize=10)
    fig.subplots_adjust(top=.85,bottom=.12,left=.025,right=.975)
    fig.savefig(root/'matrix_summary.png',dpi=170,facecolor=fig.get_facecolor());plt.close(fig)

    rates=sorted({r['sample_rate'] for r in results});ffts=sorted({r['range_fft_size'] for r in results})
    fig,axes=plt.subplots(len(rates),len(ffts),figsize=(14,11),squeeze=False,sharex=True,sharey=True)
    fig.patch.set_facecolor('#f7f9fc')
    for r in results:
        ax=axes[rates.index(r['sample_rate']),ffts.index(r['range_fft_size'])]
        samples=np.load(root/r['case']/'sensing_samples.npz',allow_pickle=False)
        profiles=samples['range_profiles'];x=samples['range_axis_m']
        if profiles.size:
            power=profiles.mean(axis=0);db=10*np.log10(np.maximum(power/power.max(),1e-12))
            ax.plot(x,db,'o-',ms=2.5,lw=1.2,color='#2674b6')
            ax.axvline(r['recordings']['simulated_target_range_m'],color='#e16a2d',ls='--',lw=1)
        else:ax.text(.5,.5,'No validated RD samples',transform=ax.transAxes,ha='center')
        ax.set_title(f"{r['sample_rate']/1e6:g} MS/s | Range FFT {r['range_fft_size']}\nGrid {r['recordings'].get('range_bin_spacing_m',0):.3f} m | {len(profiles)} recorded CPIs",fontsize=10)
        ax.grid(alpha=.2);ax.set_xlim(20,60);ax.set_ylim(-60,3)
    for ax in axes[-1]:ax.set_xlabel('Range (m)')
    for ax in axes[:,0]:ax.set_ylabel('Peak-normalized power (dB)')
    fig.suptitle('Actual runtime range profiles under dynamic allocation',fontsize=17,weight='bold',y=.985)
    fig.text(.5,.035,'Blue: recorded runtime RD, max over Doppler then mean over CPIs | Orange: actual integer-delay simulated range\nConfigured target: 40 m. Curves normalized individually; heights are not an SNR or performance-gain comparison.',ha='center',fontsize=10)
    fig.tight_layout(rect=[0,.085,1,.96]);fig.savefig(root/'range_profiles.png',dpi=170);plt.close(fig)

    fig,axes=plt.subplots(len(rates),len(ffts),figsize=(14,12),squeeze=False,sharex=True,sharey=True)
    fig.patch.set_facecolor('#f7f9fc')
    palette=plt.get_cmap('tab10')
    for r in results:
        ax=axes[rates.index(r['sample_rate']),ffts.index(r['range_fft_size'])]
        samples=np.load(root/r['case']/'constellation_samples.npz',allow_pickle=False)['bin512']
        for idx,cid in enumerate(sorted(set(samples['type']))):
            values=samples[samples['type']==cid];iq=(values['i']+1j*values['q'])/np.sqrt(values['power'])
            name=r['constellation_types'].get(str(cid),str(cid))
            ax.scatter(iq.real,iq.imag,s=6,alpha=.6,color=palette((int(cid)-1)%10),label=f'{name}: {len(values)}')
        ax.set_title(f"{r['sample_rate']/1e6:g} MS/s | Range FFT {r['range_fft_size']}\n{len(r['shared_activated_plans'])} shared plans | {len(samples)} measured samples",fontsize=10)
        ax.set_aspect('equal');ax.grid(alpha=.2);ax.set_xlim(-1.6,1.6);ax.set_ylim(-1.6,1.6)
        if len(samples):ax.legend(loc='upper right',fontsize=7,framealpha=.75)
    for ax in axes[-1]:ax.set_xlabel('I / sqrt(allocated power)')
    for ax in axes[:,0]:ax.set_ylabel('Q / sqrt(allocated power)')
    fig.suptitle('Bin 512 | Actual dynamically allocated payload constellations',fontsize=17,weight='bold',y=.985)
    fig.text(.5,.025,'Receiver samples grouped by decoded constellation type. No fixed constellation forced; no DC subtraction or graphical recentering.\nDC bin 0 stays empty at TX. Software simulation only, not N310 measurements.',ha='center',fontsize=10)
    fig.tight_layout(rect=[0,.065,1,.96]);fig.savefig(root/'dynamic_constellations.png',dpi=170);plt.close(fig)
    print(json.dumps(dict(cases=len(results),statuses=dict(Counter(r['status'] for r in results)),
        packets=sum(r['correct'] for r in results),sent=sum(r['sent'] for r in results))),flush=True)


if __name__=='__main__':main()

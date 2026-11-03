"""Paired Monte Carlo for 1104 constellations: native labels, BER/SER, MF RD, PAPR.

Uncoded symbol decisions with perfect CSI are deliberately separated from the
actual coded BS/UE runtime checks. No optimizer or BER-matched selection is used.
"""
import argparse,hashlib,json,math,subprocess,sys,time
from pathlib import Path
import numpy as np
import yaml
from scipy.spatial import cKDTree
from scipy.special import ndtr

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from scripts.constellation_reference import CONSTELLATION_POINTS
from scripts.pilot_frame_identity import active_carriers

NAMES=['16QAM','D-16APSK','E-16APSK','F-16APSK','D-16APSK-offset',
       '64QAM','A-64APSK','B-64APSK','C-64APSK','B-64APSK-offset','C-64APSK-offset']
CPP=r'''
#include "power_control/Constellation.hpp"
#include <iostream>
#include <iomanip>
int main() {
    using namespace openisac::power_control;
    std::cout << std::setprecision(17) << "[";bool first=true;
    for(auto& c:constellation_catalog()) {
        if(!first)std::cout << ",";first=false;
        std::cout << "{\"name\":\"" << c.name << "\",\"id\":" << unsigned(c.id)
            << ",\"bits\":" << unsigned(c.bits_per_symbol) << ",\"mu4\":" << c.fourth_moment
            << ",\"points\":[";
        bool pfirst=true;
        for(auto& p:c.points) {
            if(nearest_bit_label(c,p.symbol)!=p.bit_label)return 2;
            if(!pfirst)std::cout << ",";pfirst=false;
            std::cout << "[" << p.symbol.real() << "," << p.symbol.imag() << "," << p.bit_label << "]";
        }
        std::cout << "]}";
    }
    std::cout << "]\n";
}'''

def dump(path,value):path.write_text(json.dumps(value,indent=2)+'\n')
def db(x):return float(10*np.log10(max(float(x),1e-300)))

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--seeds',type=int,default=16);p.add_argument('--symbols-per-seed',type=int,default=131072)
    p.add_argument('--snrs',nargs='+',type=float,default=list(range(8,31,2)));p.add_argument('--cpis',type=int,default=128)
    args=p.parse_args();out=args.output.resolve();out.mkdir(parents=True,exist_ok=False);started=time.monotonic()
    (out/'export_catalog.cpp').write_text(CPP)
    subprocess.run(['c++','-O2','-std=c++17','-I'+str(ROOT/'include'),str(out/'export_catalog.cpp'),
        str(ROOT/'src/power_control/Constellation.cpp'),'-o',str(out/'export_catalog')],check=True)
    catalog=json.loads(subprocess.check_output([str(out/'export_catalog')],text=True));dump(out/'catalog.json',catalog)
    catalog={c['name']:c for c in catalog};points={};trees={}
    configs={name:{r:yaml.safe_load((ROOT/f'config/1104/02_Constellation_Comparison/{name}/{r}.yaml').read_text()) for r in ('BS','UE')} for name in NAMES}
    reference=configs[NAMES[0]]['BS'];ofdm=reference['ofdm_frame'];n=ofdm['fft_size'];m=ofdm['sensing_symbol_num']
    active=active_carriers(n,ofdm['dc_null_active_subcarriers']);comb=np.asarray(ofdm['pilot_positions'])
    data=np.array([k for k in active if k not in comb]);null=np.setdiff1d(np.arange(n),active)
    for name in NAMES:
        rows=np.asarray(catalog[name]['points']);assert np.array_equal(rows[:,2],np.arange(len(rows)))
        points[name]=rows[:,0]+1j*rows[:,1];np.testing.assert_allclose(points[name],CONSTELLATION_POINTS[name],atol=2e-14,rtol=2e-14)
        assert abs(np.mean(abs(points[name])**2)-1)<1e-12
        trees[name]=cKDTree(rows[:,:2])
        for role,cfg in configs[name].items():
            assert cfg['power_control']['default_constellation']==name
            assert cfg['power_control']['default_power_linear']==1
            assert cfg['power_control']['experiment_tx_rms']==.05
            assert not cfg['power_control']['optimizer_enabled'] and not cfg['power_control']['dynamic_enabled']
            assert cfg['power_control']['minimum_average_rate']==catalog[name]['bits']
            assert cfg['sensing']['receiver']=='MF'
            assert {k:v for k,v in cfg['ofdm_frame'].items() if k!='frame_queue_size'}==ofdm
    pop=np.array([i.bit_count() for i in range(64)],dtype=np.uint8)
    # Independent calibration of complex-noise variance and bit counting.
    rng=np.random.default_rng(110499);labels=rng.integers(0,4,500000)
    qpsk=CONSTELLATION_POINTS['QPSK'];noise=(rng.normal(size=labels.size)+1j*rng.normal(size=labels.size))/np.sqrt(2)
    y=qpsk[labels]+noise*10**(-8/20);dec=cKDTree(np.c_[qpsk.real,qpsk.imag]).query(np.c_[y.real,y.imag])[1]
    observed=float(pop[labels^dec].sum()/(2*len(labels)));expected=float(ndtr(-np.sqrt(10**.8)))
    assert abs(observed-expected)<6*np.sqrt(expected*(1-expected)/(2*len(labels)))
    # Each candidate sees the same labels/noise/channel samples within an order.
    # H is normalized to unit mean power across the actual data carriers.
    h=1+10**(-8/20)*np.exp(1j*np.deg2rad(35)-2j*np.pi*data*5/n)
    h/=np.sqrt(np.mean(abs(h)**2));dump(out/'channel.json',dict(data_carriers=data.tolist(),h_real=h.real.tolist(),h_imag=h.imag.tolist()))
    rows=[];seed_rows=[]
    for bits in (4,6):
        names=[name for name in NAMES if catalog[name]['bits']==bits]
        for snr in args.snrs:
            accum={(profile,name):[0,0] for profile in ('AWGN','two_tap') for name in names}
            for seed in range(args.seeds):
                rng=np.random.default_rng(np.random.SeedSequence([11042026,bits,seed]))
                labels=rng.integers(0,1<<bits,args.symbols_per_seed,dtype=np.uint8)
                z=(rng.normal(size=labels.size)+1j*rng.normal(size=labels.size))/np.sqrt(2)*10**(-snr/20)
                gains=h[np.arange(labels.size)%len(data)]
                for profile in ('AWGN','two_tap'):
                    noise=z if profile=='AWGN' else z/gains
                    for name in names:
                        y=points[name][labels]+noise
                        dec=trees[name].query(np.c_[y.real,y.imag],workers=1)[1].astype(np.uint8)
                        se=int(np.count_nonzero(dec!=labels));be=int(pop[np.bitwise_xor(labels,dec)].sum())
                        accum[profile,name][0]+=be;accum[profile,name][1]+=se
                        seed_rows.append(dict(name=name,profile=profile,esn0_db=snr,seed=seed,bit_errors=be,symbol_errors=se))
            count=args.seeds*args.symbols_per_seed
            for (profile,name),(be,se) in accum.items():
                rows.append(dict(name=name,bits_per_symbol=bits,profile=profile,esn0_db=snr,
                    symbols=count,bits=count*bits,bit_errors=be,symbol_errors=se,ber=be/(count*bits),ser=se/count,
                    zero_error_95_upper_conservative=(-math.expm1(math.log(.05)/count)) if be==0 else None))
            print(f'BER {bits}-bit Es/N0={snr:g} dB done ({time.monotonic()-started:.1f}s)',flush=True)
            dump(out/'communication.json',rows)
    dump(out/'communication_seeds.json',seed_rows)
    wf=np.fft.ifftshift(np.hamming(n));wt=np.hamming(m);range_bins=np.array([59,60,61,62,63]);doppler_bins=np.r_[0:3,m-2:m]
    target=np.exp(-2j*np.pi*61*np.arange(n)/n)
    mean=np.zeros(n);mean[active]=1
    td=abs(np.fft.fft(wt))**2;r=abs(np.fft.ifft(wf*mean))**2
    coherent_main=r[np.r_[0:3,n-2:n]].sum()*td[doppler_bins].sum();coherent_total=r.sum()*td.sum()
    results=[];range_profiles={};papr_all={};sense_n0=.01
    for name in NAMES:
        bits=catalog[name]['bits'];mu4=catalog[name]['mu4']
        variance=np.zeros(n);variance[data]=mu4-1+sense_n0;variance[comb]=sense_n0
        v=float(np.sum(wt**2)*np.sum(wf**2*variance)/n**2)
        predicted=db((coherent_total-coherent_main+(m*n-25)*v)/(coherent_main+25*v))
        main_energy=[];side_energy=[];papr=[];range_sum=np.zeros(n);power_sum=0.;symbol_count=0
        for cpi in range(args.cpis):
            rng=np.random.default_rng(np.random.SeedSequence([11044001,bits,cpi]))
            labels=rng.integers(0,1<<bits,(m,len(data)))
            x=np.zeros((m,n),complex);x[:,data]=points[name][labels]
            # Actual root-29 comb pilots are constant in each observed data symbol.
            zc=np.exp(-1j*np.pi*ofdm['zc_root']*np.arange(n)**2/n)
            x[:,comb]=zc[comb]
            noise=(rng.normal(size=x.shape)+1j*rng.normal(size=x.shape))/np.sqrt(2)
            y=x*target+np.sqrt(sense_n0)*noise
            mf=y*np.conj(x)
            rd=np.fft.fft(np.fft.ifft(mf*wf,axis=1)*wt[:,None],axis=0)
            q=abs(rd)**2;main=float(q[np.ix_(doppler_bins,range_bins)].sum())
            main_energy.append(main);side_energy.append(float(q.sum())-main);range_sum+=q.sum(axis=0)
            if cpi==0:np.save(out/(name+'_rd.npy'),rd.astype(np.complex64))
            # PAPR of data OFDM symbols (not frame/sync/header peak statistics).
            up=np.zeros((m,4*n),complex);up[:,:n//2]=x[:,:n//2];up[:,-n//2:]=x[:,-n//2:]
            wave=np.fft.ifft(up,axis=1);energy=abs(wave)**2
            papr.extend((10*np.log10(energy.max(axis=1)/energy.mean(axis=1))).tolist())
            power_sum+=float(np.sum(abs(x[:,data])**2));symbol_count+=m*len(data)
        main_energy=np.asarray(main_energy);side_energy=np.asarray(side_energy)
        actual=db(side_energy.sum()/main_energy.sum());assert abs(actual-predicted)<.15,(name,actual,predicted)
        rng=np.random.default_rng(110477);indices=rng.integers(0,args.cpis,(2000,args.cpis))
        bootstrap=10*np.log10(side_energy[indices].sum(axis=1)/main_energy[indices].sum(axis=1))
        row=dict(name=name,bits_per_symbol=bits,mu4=mu4,symbol_peak_to_average_db=db(max(abs(points[name])**2)),
            mf_islr_db=actual,mf_islr_95_bootstrap=np.percentile(bootstrap,[2.5,97.5]).tolist(),
            mf_islr_expected_db=predicted,cpis=args.cpis,sensing_reference_esn0_db=20,
            observed_payload_symbol_power=power_sum/symbol_count,papr_data_symbols=len(papr),
            papr_data_symbol_db_median=float(np.median(papr)),papr_data_symbol_db_p99=float(np.percentile(papr,99)))
        results.append(row);range_profiles[name]=range_sum/args.cpis;papr_all[name]=np.asarray(papr)
        print(json.dumps(row),flush=True);dump(out/'sensing_papr.json',results)
    np.savez_compressed(out/'range_profiles.npz',**range_profiles);np.savez_compressed(out/'papr_samples.npz',**papr_all)
    files=['src/power_control/Constellation.cpp','include/power_control/Constellation.hpp','src/power_control/Phase1Modem.cpp',
           'offline/RD.py','tests/constellation_1104_performance.py','tests/constellation_1104_runtime.py']
    dump(out/'validation.json',dict(pass_=True,cpp_catalog_matches_python=True,native_symbol_roundtrips=True,
        qpsk_awgn_validation=dict(observed_ber=observed,expected_ber=expected),
        mean_energy_normalized=True,paired_labels_noise_seeds=True,all_22_configs_consistent=True,
        symbols_per_constellation_snr_profile=args.seeds*args.symbols_per_seed,seeds=args.seeds,
        fixed_sensing_noise_independent_of_communication_esn0=True,mainlobe_mask='fixed 5x5 at true target, circular Doppler',
        mf_expectation_max_error_db=max(abs(r['mf_islr_db']-r['mf_islr_expected_db']) for r in results),
        active_subcarriers=len(active),data_subcarriers=len(data),null_bins=len(null),occupied_bandwidth_hz=len(active)*reference['rf_sampling']['sample_rate']/n,
        elapsed_s=time.monotonic()-started,source_sha256={f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in files},
        limitations=['uncoded hard-decision BER/SER; perfect synchronization/CSI; no LDPC, PA or RF impairment model',
            'MF sidelobe comparison has equal power and rate within each order; it is not matched BER',
            'PAPR is oversampled data-symbol PAPR, not a full-frame or calibrated RF-power measurement',
            'APSK uses current production ring-order labels; QAM uses current Gray labels; no relabeling']))
    print('PERFORMANCE COMPLETE',flush=True)


if __name__=='__main__':main()

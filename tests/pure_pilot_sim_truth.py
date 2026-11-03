"""Compare pilot recordings to the injected software channel (not RF truth)."""
from pathlib import Path
import json
import sys
import numpy as np
import yaml

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from offline import DatasetLoader
from scripts.pilot_frame_identity import active_carriers


def main():
    run=Path(sys.argv[1]); cfg=yaml.safe_load((run/'bs/BS.yaml').read_text())
    config=cfg['simulation']; n=cfg['ofdm_frame']['fft_size']; k=np.arange(n)
    model=sum(10**(t['gain_db']/20)*np.exp(1j*np.deg2rad(t['phase_deg'])-2j*np.pi*k*t['delay_samples']/n)
              for t in config['comm_multipath_taps'])
    # Evaluate every transmitted bin. Explicit DC/guard nulls are not channel
    # measurements, and must not be fitted or mistaken for a zero physical H.
    active=active_carriers(n,cfg['ofdm_frame'].get('dc_null_active_subcarriers',0))
    ordered=active[np.argsort(np.fft.fftfreq(n)[active])]
    model=model[ordered]; frequencies=(np.fft.fftfreq(n)*n)[ordered]
    centered=frequencies-frequencies.mean(); denominator=np.dot(centered,centered)
    errors=[]; delays=[]; sync_errors=[]
    loader=DatasetLoader(run/'recordings/ue')
    for f in loader.list_frames(role='ue_downlink_rx'):
        h=f.load_npy('channel_est')[:,ordered]
        phase=np.unwrap(np.angle(h/model),axis=1)
        slope=(phase@centered)/denominator
        prediction=model*np.exp(1j*slope[:,None]*frequencies)
        gain=np.sum(prediction.conj()*h,axis=1)/np.sum(abs(prediction)**2,axis=1)
        relative=np.linalg.norm(h-gain[:,None]*prediction,axis=1)/np.linalg.norm(h,axis=1)
        sync_errors.append(float(relative[0]))
        errors.extend(relative[1:].tolist())
        delays.extend((slope[1:]*n/(2*np.pi)).tolist())
    check=json.loads((run/'check.json').read_text()); info=json.loads((run/'run.json').read_text())
    pairs=[json.loads(line) for line in (run/'check.matches.jsonl').read_text().splitlines()]
    deltas=[]
    for pair in pairs[::max(1,len(pairs)//20)]:
        a=json.loads((Path(pair['bs_tx'])/'metadata.json').read_text())['identity']['host_time_ns']
        b=json.loads((Path(pair['ue_channel'])/'metadata.json').read_text())['identity']['host_time_ns']
        deltas.append((b-a)/1e9)
    expected_offset=info['args']['ue_clock_offset']-info['args']['bs_clock_offset']
    expected_bin=round(2*config['targets'][0]['range_m']*cfg['rf_sampling']['sample_rate']/299792458)
    peak_ok=all(key==str((0,expected_bin)) for key in check['rd_peak_bins'])
    median,p99=np.percentile(errors,[50,99])
    sync_median,sync_p99=np.percentile(sync_errors,[50,99])
    # BS FFT and TX IFFT are unnormalised. After the recorded TX-reference
    # correction, sensing H retains N/(4*sqrt(N)) digital gain. Remove that
    # documented base gain, not an empirically fitted channel gain.
    if len(config['targets']) != 1 or config['targets'][0]['velocity_mps'] != 0:
        raise ValueError('This accuracy fixture expects one static monostatic target')
    sensing_model=10**(config['targets'][0]['gain_db']/20)*np.exp(
        -2j*np.pi*np.fft.fftshift(np.fft.fftfreq(n)*n)*expected_bin/n)
    sensing_active=np.fft.fftshift(np.isin(np.arange(n),active))
    sensing_model=sensing_model[sensing_active]
    sensing_row_errors=[]; sensing_cpi_errors=[]
    for f in DatasetLoader(run/'recordings/bs').list_frames(role='bs_monostatic_rx_ch0'):
        if f.metadata['record_kind']!='sensing_batch':continue
        h=f.load_npy('sensing_channel_pre_mti')[:,sensing_active]/(np.sqrt(n)/4)
        sensing_row_errors.extend((np.linalg.norm(h-sensing_model,axis=1)/np.linalg.norm(sensing_model)).tolist())
        sensing_cpi_errors.append(float(np.linalg.norm(h.mean(axis=0)-sensing_model)/np.linalg.norm(sensing_model)))
    sensing_row_median,sensing_row_p99=np.percentile(sensing_row_errors,[50,99])
    sensing_cpi_median,sensing_cpi_p99=np.percentile(sensing_cpi_errors,[50,99])
    sensing_accuracy_ok=bool(sensing_row_p99<.1 and sensing_cpi_median<.03 and sensing_cpi_p99<.1)
    observed_skew=float(np.median(deltas)) if deltas else None
    result=dict(scope='known software-channel shape; a common complex gain and FFT-window delay are fitted per anchor',
        anchors_checked=len(errors),complex_channel_relative_error_median=float(median),
        complex_channel_relative_error_max=float(max(errors)),
        anchors_exceeding_10pct=int(np.count_nonzero(np.asarray(errors)>=.1)),
        active_subcarriers_checked=len(active),null_bins_not_measured=n-len(active),
        accuracy_thresholds=dict(median_lt=.03,p99_lt=.1,all_anchors_max_lt=.1),
        sync_lmmse_error_percentiles=[float(sync_median),float(sync_p99)],
        sync_lmmse_error_max=float(max(sync_errors)),
        complex_channel_relative_error_p99=float(p99),fitted_timing_samples_percentiles=np.percentile(delays,[0,50,100]).tolist(),
        expected_sensing_peak=[0,expected_bin],sensing_peak_ok=peak_ok,
        sensing_complex_channel=dict(normalization='divide saved H by sqrt(FFT size)/4; no fitted gain or delay',
            rows_checked=len(sensing_row_errors),cpis_checked=len(sensing_cpi_errors),
            row_relative_error_median=float(sensing_row_median),row_relative_error_p99=float(sensing_row_p99),
            coherent_cpi_relative_error_median=float(sensing_cpi_median),coherent_cpi_relative_error_p99=float(sensing_cpi_p99),
            pass_=sensing_accuracy_ok),
        injected_pc_clock_difference_seconds=expected_offset,observed_pc_clock_difference_seconds=observed_skew,
        pass_=bool(check['pass_'] and median<.03 and p99<.1 and max(errors)<.1
                   and sync_median<.03 and sync_p99<.1 and max(sync_errors)<.1
                   and sensing_accuracy_ok and peak_ok and observed_skew is not None
                   and abs(observed_skew-expected_offset)<2))
    (run/'truth.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result))
    return 0 if result['pass_'] else 1


if __name__=='__main__':raise SystemExit(main())

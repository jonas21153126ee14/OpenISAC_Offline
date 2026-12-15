#!/usr/bin/env python3
"""Check pure-pilot capture and pair frames by over-air identity, never PC clocks."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from offline import DatasetLoader
from offline_analysis_common import discover_dataset_roots
from check_recording import inspect_recording
from pilot_frame_identity import active_carriers, decode, key


def inspect(selected, min_matches=20, min_fraction=.95):
    health = inspect_recording(selected)
    loaders = [DatasetLoader(p) for p in discover_dataset_roots(selected)]
    frames = [f for loader in loaders for f in loader.list_frames()]
    tx = [f for f in frames if f.metadata['role']=='bs_downlink_tx']
    rx = [f for f in frames if f.metadata['role']=='ue_downlink_rx']
    paired = [f for f in frames if f.metadata['record_kind']=='paired_radio_frame'
              and f.metadata['role']=='bs_monostatic_rx_ch0']
    batches = [f for f in frames if f.metadata['record_kind']=='sensing_batch'
               and f.metadata['role']=='bs_monostatic_rx_ch0']
    raw = [f for f in frames if f.metadata['role']=='ue_raw_stream_rx']
    errors=[]
    if not all((tx,rx,paired,batches,raw)):
        return dict(pass_=False, errors=['Missing TX/UE channel/paired echo/CPI/raw stream'],health=health), []
    snapshots=[]
    for loader in loaders:
        for p in loader.root.rglob('BS.yaml'):
            snapshots.append(yaml.safe_load(p.read_text()))
    if not snapshots:
        raise ValueError('BS.yaml snapshot missing')
    cfg=snapshots[0]; ofdm=cfg['ofdm_frame']; n=ofdm['fft_size']; symbols=ofdm['num_symbols']; cp=ofdm['cp_length']
    comb=ofdm['pilot_positions']; anchors_expected=[ofdm['sync_pos'],*ofdm['midframe_pilot_symbols']]
    active_count=ofdm.get('dc_null_active_subcarriers',0)
    guard=ofdm.get('dc_guard_bins_per_side',0)
    active=active_carriers(n,active_count,guard); null=np.setdiff1d(np.arange(n),active)
    reference=tx[0].load_npy('tx_symbol_grid',required=True)
    identities={}; invalid=Counter(); duplicates=Counter(); id_by_air={}; ls_errors=[]
    pure=True
    for role,rows,artifact in [('tx',tx,'tx_symbol_grid'),('ue',rx,'rx_symbol_grid'),('paired',paired,'tx_symbol_grid')]:
        table={}
        for f in rows:
            grid=f.load_npy(artifact,required=True)
            if grid.shape!=(n,symbols) or not np.isfinite(grid).all():
                errors.append('Invalid grid: '+str(f.path));continue
            if role=='tx':
                resource=f.load_npy('tx_resource_type',required=True)
                pure &= bool(set(np.unique(resource[active])).issubset({2,3,4,5,6,7})
                    and np.all(resource[null]==0) and np.max(np.abs(grid[null]),initial=0)<1e-7)
            if role=='ue':
                h=f.load_npy('channel_est',required=True)
                anchors=f.load_npy('channel_anchor_symbols',required=True)
                if list(anchors)!=anchors_expected or h.shape!=(len(anchors),n) or not np.isfinite(h).all():
                    errors.append('Invalid channel anchors: '+str(f.path));continue
                expected=(grid[:,anchors[1:]]*np.conj(reference[:,anchors[1:]])).T
                ls_errors.append(float(np.linalg.norm(h[1:]-expected)/max(np.linalg.norm(expected),1e-30)))
            marker=decode(grid,comb,active_count=active_count,dc_guard_bins_per_side=guard); identity=key(marker)
            if identity is None:
                invalid[role]+=1;continue
            if identity in table:
                duplicates[role]+=1
                table[identity]=None  # Ambiguous identifiers must never pair.
            else:table[identity]=f
            if role=='paired':id_by_air[f.identity['air_frame_seq']]=identity
        identities[role]={k:v for k,v in table.items() if v is not None}
    if not pure:errors.append('TX includes payload or unclassified/random filler RE')
    if not ls_errors or max(ls_errors)>1e-5:errors.append('UE pilot LS replay mismatch')
    # Only compare timestamps WITHIN the UE's own radio clock, never to BS/PC time.
    intervals=[]
    for f in raw:
        for chunk in f.metadata.get('stream',{}).get('chunks',[]):
            if chunk.get('has_time_spec') and chunk.get('transferred_sample_count',0)>0:
                start=chunk['radio_time_ns']
                end=start+chunk['transferred_sample_count']/f.metadata['ofdm']['sample_rate_hz']*1e9
                intervals.append((start,end))
    merged=[]
    for start,end in sorted(intervals):
        if merged and start<=merged[-1][1]+2:merged[-1]=(merged[-1][0],max(end,merged[-1][1]))
        else:merged.append((start,end))
    raw_covered_ue=0
    for f in rx:
        start=f.identity.get('radio_time_ns')
        if start is None:continue
        end=start+symbols*(n+cp)/f.metadata['ofdm']['sample_rate_hz']*1e9
        if any(a-2<=start and end<=b+2 for a,b in merged):raw_covered_ue+=1
    if raw_covered_ue<len(rx):errors.append('UE raw stream does not cover every saved communication frame')
    pair_by_air={f.identity['air_frame_seq']:f for f in paired}
    tx_by_air={f.identity['air_frame_seq']:f for f in tx}
    matched_keys=set(identities['tx']) & set(identities['ue']) & set(identities['paired'])
    matches=[]
    for identity in sorted(matched_keys):
        t,u,p=(identities[r][identity] for r in ('tx','ue','paired'))
        if t.identity['air_frame_seq']!=p.identity['air_frame_seq']:
            errors.append('BS TX/echo air frame disagrees with decoded marker');continue
        matches.append(dict(session=identity[0],pilot_frame=identity[1],bs_air_frame=t.identity['air_frame_seq'],
            bs_tx=str(t.path),bs_echo=str(p.path),ue_channel=str(u.path)))
    replay_errors=[]; covered=0; common_cpis=0; peaks=Counter(); finite_batches=True
    for f in batches:
        selected=f.metadata['sensing']['selected_symbol_indices']
        h=f.load_npy('sensing_channel_pre_mti',required=True)
        post=f.load_npy('sensing_channel_post_mti',required=True)
        rd=f.load_npy('rd_complex',required=True)
        finite_batches &= bool(h.shape==(len(selected),n) and np.isfinite(h).all()
            and np.isfinite(post).all() and np.isfinite(rd).all() and np.linalg.norm(h)>0)
        finite_batches &= bool(all(s % 20==3 for s in selected))
        peaks[str(tuple(int(v) for v in np.unravel_index(np.argmax(abs(rd)**2),rd.shape)))]+=1
        radio_frames={s//symbols for s in selected}
        if all(id_by_air.get(a) in matched_keys for a in radio_frames):common_cpis+=1
        if not radio_frames.issubset(pair_by_air) or not radio_frames.issubset(tx_by_air):continue
        covered+=1; cache={}; replay=[]
        for absolute_symbol in selected:
            air,symbol=divmod(absolute_symbol,symbols)
            if air not in cache:
                p=pair_by_air[air]
                iq=p.load_iq('rx_raw_iq',required=True).reshape(symbols,n+cp)[:,cp:]
                grid=p.load_npy('tx_symbol_grid',required=True).T
                scale=p.metadata['sensing']['tx_reference_scale']
                cache[air]=(np.fft.fft(iq,axis=1),grid,scale)
            y,x,scale=cache[air]
            channel=np.zeros(n,dtype=np.complex128)
            np.divide(y[symbol],x[symbol]*scale,out=channel,where=np.abs(x[symbol])>1e-6)
            replay.append(channel)
        expected=np.fft.fftshift(np.asarray(replay),axes=1)
        replay_errors.append(float(np.linalg.norm(h-expected)/max(np.linalg.norm(h),1e-30)))
    if not finite_batches:errors.append('Invalid sensing channels/RD/pilot indices')
    if not replay_errors or max(replay_errors)>1e-4:errors.append('BS RF channel replay mismatch or no complete raw-covered CPI')
    fraction=len(matches)/len(rx)
    alignment_ok=(len(matches)>=min_matches and fraction>=min_fraction and common_cpis>0
                  and not duplicates and bool(ofdm.get('pilot_frame_id_enabled')))
    independent_ok=health['health_ok'] and not errors
    result=dict(pass_=bool(independent_ok and alignment_ok),
        independent_channels_ok=bool(independent_ok),joint_alignment_ok=bool(alignment_ok),
        alignment_method='CRC-32 + 64-bit session + 64-bit generated-frame marker from pilot symbols 3/4; no host/radio timestamps',
        counts=dict(tx=len(tx),ue=len(rx),paired_echo=len(paired),sensing_cpi=len(batches),ue_raw=len(raw)),
        invalid_markers=dict(invalid),duplicate_markers=dict(duplicates),matched_frames=len(matches),
        matched_ue_fraction=fraction,common_complete_cpis=common_cpis,raw_covered_cpis=covered,
        raw_covered_ue_frames=raw_covered_ue,
        communication_ls_relative_error_max=max(ls_errors,default=None),
        sensing_rf_relative_error_max=max(replay_errors,default=None),rd_peak_bins=dict(peaks),
        pure_pilot_resource_map=bool(pure),errors=errors,health=health,
        active_subcarrier_count=len(active),null_subcarrier_count=len(null),
        limitations=['Unmarked idle fallback frames are excluded.',
                     'Insufficient overlap or failed markers makes joint alignment fail, even if both datasets exist.',
                     'This validates recording and pairing, not RF calibration or hard real-time performance.'])
    return result,matches


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('recording',type=Path);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--min-matched-frames',type=int,default=20)
    p.add_argument('--min-match-fraction',type=float,default=.95)
    args=p.parse_args()
    result,matches=inspect(args.recording,args.min_matched_frames,args.min_match_fraction)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    args.output.write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
    args.output.with_suffix('.matches.jsonl').write_text(''.join(json.dumps(m)+'\n' for m in matches))
    print(json.dumps({k:v for k,v in result.items() if k not in ('health','limitations')},ensure_ascii=False))
    return 0 if result['pass_'] else 1


if __name__=='__main__':raise SystemExit(main())

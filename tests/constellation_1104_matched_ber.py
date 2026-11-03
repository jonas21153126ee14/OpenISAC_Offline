"""Calibrate native constellation BER, lock SNRs, and test on disjoint seeds.

This is an equal-BER / different-required-SNR study, not an equal-SNR advantage.
Es=1 is retained; noise variance changes. With fixed noise, the SNR difference
would instead require different power. Coupled sensing assumes equal reference
SNRs at the two receivers, as in the preceding 1104 curves.
"""
import argparse
import hashlib
import html
import json
import math
import shutil
import time
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
from scipy.spatial import cKDTree

from plot_constellation_1104 import NAMES, COLORS

ROOT = Path(__file__).resolve().parents[1]
TARGETS = [1e-2, 1e-3, 1e-4]
PROFILES = ['AWGN', 'two_tap']
SEEDS = 128
EXPECTED_BIT_ERRORS = 20000
POP = np.array([i.bit_count() for i in range(64)], dtype=np.uint8)


def dump(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_inputs(parent):
    model = parent / 'model'
    catalog = {r['name']: r for r in json.loads((model/'catalog.json').read_text())}
    points, trees = {}, {}
    for name in NAMES:
        values = np.array(catalog[name]['points'])
        assert np.array_equal(values[:, 2], np.arange(len(values)))
        points[name] = values[:, 0] + 1j*values[:, 1]
        assert abs(np.mean(abs(points[name])**2)-1) < 1e-12
        trees[name] = cKDTree(values[:, :2])
    channel = json.loads((model/'channel.json').read_text())
    h = np.array(channel['h_real']) + 1j*np.array(channel['h_imag'])
    assert abs(np.mean(abs(h)**2)-1) < 1e-12
    previous = json.loads((model/'validation.json').read_text())
    for path, expected in previous['source_sha256'].items():
        assert sha(ROOT/path) == expected, path
    for change in json.loads((parent/'config_changes.json').read_text()):
        path = ROOT/'config/1104/02_Constellation_Comparison'/change['path'].replace('\\', '/')
        assert sha(path) == change['after_sha256']
    return catalog, points, trees, h


def per_seed(bits, target):
    return int(math.ceil(EXPECTED_BIT_ERRORS/(SEEDS*bits*target*1024))*1024)


def samples(stage, bits, target_index, seed, count, profile, h):
    # Within an order, all candidates share labels/noise/carrier assignments.
    rng = np.random.default_rng(np.random.SeedSequence([11045100+stage, bits, target_index, seed]))
    labels = rng.integers(0, 1 << bits, count, dtype=np.uint8)
    z = (rng.normal(size=count)+1j*rng.normal(size=count))/np.sqrt(2)
    if profile == 'two_tap':
        z /= h[(np.arange(count)+seed*count) % len(h)]
    return labels, z


def decisions(tree, points, labels, z, snr):
    y = points[labels]+z*10**(-snr/20)
    return tree.query(np.c_[y.real, y.imag], workers=1)[1].astype(np.uint8)


def verify_locked(parent, out):
    manifest = json.loads((out/'manifest.json').read_text())
    assert manifest['source_sha256'] == sha(Path(__file__))
    for path, expected in manifest['input_sha256'].items():
        assert sha(parent/path) == expected, path
    receipt = json.loads((out/'lock_receipt.json').read_text())
    assert receipt['settings_sha256'] == sha(out/'locked_settings.json')
    assert receipt['calibration_sha256'] == sha(out/'calibration_per_seed.json')
    return manifest


def calibrate(parent, out):
    out.mkdir(exist_ok=False)
    started = time.monotonic()
    catalog, points, trees, h = load_inputs(parent)
    inputs = ['model/catalog.json', 'model/channel.json', 'model/communication.json',
              'model/communication_high_snr.json', 'model/sensing_sweep_energy_coefficients.npz',
              'model/sensing_papr.json', 'model/validation.json', 'config_changes.json']
    dump(out/'manifest.json', dict(targets=TARGETS, profiles=PROFILES, names=NAMES,
         calibration_seeds=SEEDS, heldout_seeds=SEEDS, expected_bit_errors_per_candidate=EXPECTED_BIT_ERRORS,
         calibration_seed_base=11045100, heldout_seed_base=11045101,
         criterion='paired-seed bootstrap 90% CI of BER_APSK/BER_QAM wholly within [0.9,1.1]',
         equivalence_bounds=[.9, 1.1], bootstrap_replicates=10000,
         intervals_are_pointwise=True, min_symbol_errors_per_candidate=1000,
         frozen_settings_no_heldout_tuning=True, symbol_energy=1,
         communication_sensing_reference_snr_offset_db=0,
         noise_variance_is_adjusted=True, equal_power_fixed_noise_advantage_claim=False,
         source_sha256=sha(Path(__file__)), input_sha256={p:sha(parent/p) for p in inputs}))
    coarse = json.loads((parent/'model/communication.json').read_text())
    coarse += json.loads((parent/'model/communication_high_snr.json').read_text())
    locked, seed_rows, traces = [], [], []
    for target_index, target in enumerate(TARGETS):
        for profile in PROFILES:
            for name in NAMES:
                bits = catalog[name]['bits']
                count = per_seed(bits, target)
                observations = sorted([r for r in coarse if r['name']==name and r['profile']==profile],
                                      key=lambda r:r['esn0_db'])
                high_index = next(i for i,r in enumerate(observations) if r['ber'] <= target)
                assert high_index > 0
                lo = observations[high_index-1]['esn0_db']-1.
                hi = observations[high_index]['esn0_db']+1.
                kept_labels, kept_noise, kept_seeds = [], [], []
                # A Voronoi cell is convex: correct at the largest noise scale
                # implies correct along the entire segment back to the TX point.
                # Thus retaining errors at lo is exact for every SNR >= lo.
                for seed in range(SEEDS):
                    labels, z = samples(0, bits, target_index, seed, count, profile, h)
                    dec = decisions(trees[name], points[name], labels, z, lo)
                    keep = dec != labels
                    kept_labels.append(labels[keep]); kept_noise.append(z[keep])
                    kept_seeds.append(np.full(np.count_nonzero(keep), seed, dtype=np.uint8))
                    if seed == 0:
                        check_snr = (lo+hi)/2
                        check = decisions(trees[name], points[name], labels, z, check_snr)
                        assert not np.any((check != labels) & ~keep)
                labels, z, seed_ids = map(np.concatenate, (kept_labels, kept_noise, kept_seeds))
                total_bits = SEEDS*count*bits
                history = []

                def evaluate(snr):
                    dec = decisions(trees[name], points[name], labels, z, snr)
                    errors = POP[dec ^ labels]
                    counts = np.bincount(seed_ids, weights=errors, minlength=SEEDS).astype(np.int64)
                    symbol_counts = np.bincount(seed_ids, weights=dec!=labels, minlength=SEEDS).astype(np.int64)
                    ber = float(counts.sum()/total_bits)
                    history.append(dict(esn0_db=snr, ber=ber))
                    return ber, counts, symbol_counts

                low_value = evaluate(lo)
                high_value = evaluate(hi)
                assert low_value[0] > target > high_value[0], (name, profile, target, history)
                best = None
                for iteration in range(24):
                    middle = (lo+hi)/2
                    value = evaluate(middle)
                    if best is None or abs(value[0]-target) < abs(best[1][0]-target):
                        best = middle, value
                    if value[0] > target:
                        lo = middle
                    else:
                        hi = middle
                    if abs(value[0]/target-1) < .0005 or hi-lo < 1e-6:
                        break
                snr, (ber, counts, symbol_counts) = best
                assert abs(ber/target-1) < .002
                item = dict(name=name, profile=profile, target_ber=target, target_index=target_index,
                            bits_per_symbol=bits, symbols_per_seed=count, seeds=SEEDS,
                            required_esn0_db=snr, calibration_ber=ber,
                            calibration_bit_errors=int(counts.sum()), calibration_bits=total_bits)
                locked.append(item)
                seed_rows.append(dict(name=name, profile=profile, target_ber=target,
                                      bit_errors=counts.tolist(), symbol_errors=symbol_counts.tolist(),
                                      bits_per_seed=count*bits))
                traces.append(dict(name=name, profile=profile, target_ber=target, search=history,
                                   retained_samples=len(labels), original_samples=SEEDS*count))
                dump(out/'calibration_progress.json', locked)
                print(f'CAL {profile} BER={target:g} {name}: {snr:.5f} dB, {ber:.7g} ({time.monotonic()-started:.0f}s)', flush=True)
    dump(out/'locked_settings.json', locked)
    dump(out/'calibration_per_seed.json', seed_rows)
    dump(out/'calibration_search.json', traces)
    dump(out/'lock_receipt.json', dict(settings_sha256=sha(out/'locked_settings.json'),
         calibration_sha256=sha(out/'calibration_per_seed.json'),
         calibration_elapsed_s=time.monotonic()-started, locked_before_heldout=True))
    shutil.copy2(Path(__file__), out/Path(__file__).name)
    print('CALIBRATION LOCKED', flush=True)


def validate(parent, out):
    verify_locked(parent, out)
    started = time.monotonic()
    catalog, points, trees, h = load_inputs(parent)
    locked = json.loads((out/'locked_settings.json').read_text())
    rows = []
    for item in locked:
        name, profile = item['name'], item['profile']
        counts, symbol_counts = [], []
        for seed in range(SEEDS):
            labels, z = samples(1, item['bits_per_symbol'], item['target_index'], seed,
                                item['symbols_per_seed'], profile, h)
            dec = decisions(trees[name], points[name], labels, z, item['required_esn0_db'])
            counts.append(int(POP[dec ^ labels].sum()))
            symbol_counts.append(int(np.count_nonzero(dec != labels)))
        total_bits = SEEDS*item['symbols_per_seed']*item['bits_per_symbol']
        rows.append(dict(**item, heldout_bit_errors=counts, heldout_symbol_errors=symbol_counts,
                         heldout_total_bits=total_bits, heldout_ber=sum(counts)/total_bits))
        dump(out/'heldout_per_seed.json', rows)
        print(f"VAL {profile} BER={item['target_ber']:g} {name}: {sum(counts)/total_bits:.7g} ({time.monotonic()-started:.0f}s)", flush=True)
    dump(out/'heldout_receipt.json', dict(settings_sha256=sha(out/'locked_settings.json'),
         heldout_sha256=sha(out/'heldout_per_seed.json'), elapsed_s=time.monotonic()-started,
         total_decoded_symbols=sum(SEEDS*r['symbols_per_seed'] for r in rows)))


def analyze(parent, out):
    manifest = verify_locked(parent, out)
    receipt = json.loads((out/'heldout_receipt.json').read_text())
    assert receipt['settings_sha256'] == sha(out/'locked_settings.json')
    assert receipt['heldout_sha256'] == sha(out/'heldout_per_seed.json')
    heldout = json.loads((out/'heldout_per_seed.json').read_text())
    assert len(heldout) == len(TARGETS)*len(PROFILES)*len(NAMES)
    lookup = {(r['name'], r['profile'], r['target_ber']):r for r in heldout}
    coefficients = np.load(parent/'model/sensing_sweep_energy_coefficients.npz')
    original = {r['name']:r for r in json.loads((parent/'model/sensing_papr.json').read_text())}
    ber_idx = np.random.default_rng(11045301).integers(0,SEEDS,(10000,SEEDS))
    cpi_count = coefficients[NAMES[0]].shape[0]
    cpi_idx = np.random.default_rng(11045302).integers(0,cpi_count,(10000,cpi_count))

    def sensing(name, snr):
        n0 = 10**(-snr/10)
        energy = coefficients[name] @ np.array([1., n0, np.sqrt(n0)])
        value = float(10*np.log10(energy[:, 1].sum()/energy[:, 0].sum()))
        summed = energy[cpi_idx].sum(axis=1)
        boot = 10*np.log10(summed[:, 1]/summed[:, 0])
        return value, boot

    for name in NAMES:
        assert abs(sensing(name, 20)[0]-original[name]['mf_islr_db']) < 1e-10
    results = []
    for target in TARGETS:
        for profile in PROFILES:
            for name in NAMES:
                if name.endswith('QAM'):
                    continue
                current = lookup[name, profile, target]
                base = '16QAM' if current['bits_per_symbol']==4 else '64QAM'
                reference = lookup[base, profile, target]
                candidate_errors = np.array(current['heldout_bit_errors'])
                base_errors = np.array(reference['heldout_bit_errors'])
                assert current['heldout_total_bits'] == reference['heldout_total_bits']
                ratio_boot = candidate_errors[ber_idx].sum(axis=1)/base_errors[ber_idx].sum(axis=1)
                ci = np.percentile(ratio_boot, [5,95])
                ratio = current['heldout_ber']/reference['heldout_ber']
                enough_errors = min(sum(current['heldout_symbol_errors']),sum(reference['heldout_symbol_errors'])) >= 1000
                equivalent = bool(enough_errors and ci[0]>=.9 and ci[1]<=1.1)
                q_snr, a_snr = reference['required_esn0_db'], current['required_esn0_db']
                q, qb = sensing(base, q_snr)
                a, ab = sensing(name, a_snr)
                control, control_b = sensing(name, q_snr)
                gain_ci = np.percentile(qb-ab, [2.5,97.5])
                shape_ci = np.percentile(qb-control_b,[2.5,97.5])
                status = ('improved' if gain_ci[0]>0 else 'worse' if gain_ci[1]<0 else 'unresolved') if equivalent else 'ber_unconfirmed'
                results.append(dict(name=name, baseline=base, profile=profile, target_ber=target,
                     heldout_ber=current['heldout_ber'], baseline_heldout_ber=reference['heldout_ber'],
                     ber_ratio=ratio, ber_ratio_90_ci=ci.tolist(), ber_equivalent=equivalent,
                     heldout_bit_errors=int(candidate_errors.sum()), baseline_heldout_bit_errors=int(base_errors.sum()),
                     heldout_bits=current['heldout_total_bits'], sufficient_error_counts=enough_errors,
                     required_esn0_db=a_snr, baseline_required_esn0_db=q_snr, extra_esn0_db=a_snr-q_snr,
                     mf_islr_db=a, baseline_mf_islr_db=q, islr_gain_db=q-a,
                     islr_gain_95_ci=gain_ci.tolist(), gain_status=status,
                     same_sensing_snr_gain_db=q-control, same_sensing_snr_gain_95_ci=shape_ci.tolist(),
                     extra_sensing_snr_contribution_db=control-a))
    dump(out/'matched_results.json', results)
    validation = dict(pass_=True, pair_count=len(results), confirmed_ber_pairs=sum(r['ber_equivalent'] for r in results),
        ber_unconfirmed_pairs=sum(not r['ber_equivalent'] for r in results),
        improved_pairs=sum(r['gain_status']=='improved' for r in results),
        worse_pairs=sum(r['gain_status']=='worse' for r in results),
        gain_unresolved_pairs=sum(r['gain_status']=='unresolved' for r in results),
        heldout_total_decoded_symbols=receipt['total_decoded_symbols'],
        heldout_total_bits=sum(r['heldout_total_bits'] for r in heldout),
        max_calibration_relative_target_error=max(abs(r['calibration_ber']/r['target_ber']-1) for r in heldout),
        calibration_and_heldout_disjoint=True, no_heldout_retuning=True,
        original_20db_sensing_reproduced=True, intervals_conditional_on_locked_snr=True,
        equal_snr_equal_noise_comparison=False, source_sha256=sha(Path(__file__)))
    dump(out/'validation.json',validation)
    make_report(parent,out,results,validation)
    dump(out/'artifact_sha256.json',{str(p.relative_to(out)):sha(p) for p in out.rglob('*')
                                   if p.is_file() and p.name!='artifact_sha256.json'})
    print(json.dumps(validation),flush=True)


def make_report(parent,out,results,validation):
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.spines.top':False,
                         'axes.spines.right':False,'axes.titleweight':'bold','savefig.facecolor':'white'})
    fig,axes=plt.subplots(2,2,figsize=(13,9),layout='constrained')
    for row,names in enumerate((NAMES[1:5],NAMES[6:])):
        for col,profile in enumerate(PROFILES):
            ax=axes[row,col]
            for name in names:
                values=sorted([r for r in results if r['name']==name and r['profile']==profile],key=lambda r:r['target_ber'])
                x=np.array([r['target_ber'] for r in values]); y=np.array([r['islr_gain_db'] for r in values])
                bounds=np.array([r['islr_gain_95_ci'] for r in values]);valid=np.array([r['ber_equivalent'] for r in values])
                ax.semilogx(x,np.where(valid,y,np.nan),color=COLORS[name],marker='o',label=name,lw=1.8,
                            ls='--' if name.endswith('offset') else '-')
                ax.errorbar(x[valid],y[valid],yerr=np.array([y-bounds[:,0],bounds[:,1]-y])[:,valid],
                            fmt='none',ecolor=COLORS[name],capsize=4)
                if np.any(~valid):ax.scatter(x[~valid],y[~valid],marker='x',color=COLORS[name],s=60)
            ax.axhline(0,color='#64748b',lw=1,ls=':')
            ax.set(title=f"{16 if row==0 else 64}-point vs QAM | {profile}",xlabel='Target uncoded BER',
                   ylabel='MF ISLR improvement vs QAM (dB)',xlim=(7e-5,.014),ylim=(-2.8,6.8))
            ax.grid(alpha=.2);ax.legend(fontsize=8,loc='center left',ncol=2)
    fig.suptitle('Matched-BER comparison | positive ISLR gain is better',fontsize=16)
    fig.supxlabel('128 calibration + 128 disjoint held-out seeds; BER ratio 90% CI must be within [0.9, 1.1].\n'
                  'Different required Es/N0; sensing follows communication reference Es/N0. Whiskers: 95% sensing CI.\n'
                  'This is not an equal-SNR / fixed-noise power advantage; extra SNR costs are reported separately.',fontsize=10)
    for ext in ('png','pdf','svg'):fig.savefig(out/f'matched_ber_gain.{ext}',dpi=175)
    plt.close(fig)
    selected=[r for r in results if r['target_ber']==1e-4]
    table=''
    for r in selected:
        table+='<tr>'+''.join(f'<td>{v}</td>' for v in [html.escape(r['name']),r['profile'],
            f"{r['baseline_heldout_ber']:.5g}",f"{r['heldout_ber']:.5g}",
            f"[{r['ber_ratio_90_ci'][0]:.3f}, {r['ber_ratio_90_ci'][1]:.3f}]",
            '通過' if r['ber_equivalent'] else '未確認',f"{r['extra_esn0_db']:+.3f}",
            f"{r['islr_gain_db']:+.3f}",f"[{r['islr_gain_95_ci'][0]:+.3f}, {r['islr_gain_95_ci'][1]:+.3f}]",
            f"{r['same_sensing_snr_gain_db']:+.3f}",f"{r['extra_sensing_snr_contribution_db']:+.3f}"] )+'</tr>'
    body=f'''<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><title>1104 相同 BER 星座比較</title>
<style>body{{font:16px/1.7 system-ui,"Microsoft JhengHei",sans-serif;max-width:1450px;margin:30px auto;padding:0 24px;color:#172033}}img{{width:100%}}.note{{background:#eff6ff;padding:15px;border-left:4px solid #2563eb}}table{{border-collapse:collapse;width:100%;font-size:13px}}td,th{{padding:7px;text-align:right;border-bottom:1px solid #dbe3ec}}th{{background:#eef2f6}}td:first-child{{text-align:left}}a{{color:#1565c0}}</style>
<h1>1104：相同 BER 下，新型 APSK 相對同階 QAM 的 MF ISLR</h1>
<div class="note"><b>比較條件：</b>目標未編碼 BER＝10⁻²、10⁻³、10⁻⁴；每個星座各自校準 Es/N0，再用獨立資料驗證 BER 等價。
沿用前圖「感測參考 Es/N0＝通訊參考 Es/N0」假設；單位平均符號能量固定，調整模型雜訊。
因此這是<b>相同 BER、不同所需 SNR</b>的比較；若固定實際雜訊，增加 Es/N0 就需要額外功率，不能宣稱等功率同鏈路也有此增益。</div>
<p>{validation['confirmed_ber_pairs']}/{validation['pair_count']} 組通過 BER 等價；感測增益的 95% 區間：{validation['improved_pairs']} 組正值、{validation['worse_pairs']} 組負值、{validation['gain_unresolved_pairs']} 組跨零；另有 {validation['ber_unconfirmed_pairs']} 組 BER 未確認。</p>
<img src="matched_ber_gain.png" alt="相同 BER 下 ISLR 改善量">
<h2>BER＝10⁻⁴：實際獨立驗證結果</h2>
<p>正的 ISLR 改善量代表 APSK 旁瓣／主瓣能量比較低；負值代表變差。總改善＝「共同感測 SNR 控制組差異」＋「APSK 額外感測 SNR 的貢獻」。
共同 SNR 控制組使用 QAM 達標所需 SNR，單獨比較波形；此控制組的通訊 BER 沒有重新配平。</p>
<div style="overflow-x:auto"><table><thead><tr><th>星座</th><th>通訊通道</th><th>QAM BER</th><th>APSK BER</th><th>BER 比值 90% CI</th><th>等價</th><th>額外 Es/N0 dB</th><th>總 ISLR 改善 dB</th><th>95% CI</th><th>共同感測 SNR 差異 dB</th><th>額外 SNR 貢獻 dB</th></tr></thead><tbody>{table}</tbody></table></div>
<h2>驗證方式與限制</h2><p>每組使用 128 個校準 seeds 與 128 個不重疊的驗證 seeds；同階共享資料、雜訊與子載波。
各 BER 等級預先設定約 20,000 個期望錯誤 bits 的樣本量，鎖定所有 66 個 SNR 設定後才執行驗證；不依驗證結果調參。
判定是配對 seed bootstrap 的 BER_APSK／BER_QAM 90% 區間完全落於 [0.9,1.1]，不是兩者都低於門檻。
區間為逐項判定，沒有多重比較校正。共 {validation['heldout_total_bits']:,} 個驗證 bits。
通訊使用正式星座座標與原始 bit labels、完美 CSI／同步、最近點判決；未含 LDPC、RF 非線性或 N310 實測。</p>
<p>感測沿用已驗證的 128 個配對 CPI、100 symbols、FFT 1024、Hamming windows 與固定 5×5 主瓣區域。
在校準後的精確 SNR 評估已保存的信號／雜訊／交叉能量項，沒有在 ISLR 曲線插值。ISLR 包含雜訊與波形旁瓣。
感測信賴區間以配對 CPI bootstrap 計算，條件為已鎖定的 SNR，不包含再次校準的 SNR 不確定性。
通訊與回波實際 SNR 不必相同；本結果以兩端參考 SNR 相等為明示模型假設。</p>
<p><a href="matched_results.json">全部數值與信賴區間</a> · <a href="locked_settings.json">已鎖定 SNR</a> ·
<a href="heldout_per_seed.json">獨立驗證逐 seed counts</a> · <a href="validation.json">驗證摘要</a> ·
<a href="matched_ber_gain.pdf">圖表 PDF</a> · <a href="../report.html">原始 1104 報告</a></p></html>'''
    (out/'report.html').write_text(body,encoding='utf-8')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',choices=['calibrate','validate','analyze'])
    parser.add_argument('parent',type=Path)
    args=parser.parse_args()
    out=args.parent/'matched_ber'
    {'calibrate':calibrate,'validate':validate,'analyze':analyze}[args.phase](args.parent,out)


if __name__=='__main__':main()

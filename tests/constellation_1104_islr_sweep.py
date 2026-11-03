"""Extend the saved 1104 comparison with a paired sensing-noise sweep.

BER is reused without interpolation. Coupled BER/ISLR plots explicitly assume
equal communication and sensing reference Es/N0; the original independent-noise
experiment is also plotted. Neither plot is a matched-BER experiment.
"""
import argparse
import hashlib
import json
import shutil
import time
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import yaml

from plot_constellation_1104 import NAMES, COLORS

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def dump(path, value):
    path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')


def simulate(out, cpis):
    started = time.monotonic()
    model = out / 'model'
    catalog = {r['name']: r for r in json.loads((model / 'catalog.json').read_text())}
    prior = {r['name']: r for r in json.loads((model / 'sensing_papr.json').read_text())}
    validation = json.loads((model / 'validation.json').read_text())
    assert validation['pass_']
    for relative, expected in validation['source_sha256'].items():
        assert sha(ROOT / relative) == expected, relative
    configs = sorted((ROOT / 'config/1104/02_Constellation_Comparison').rglob('*.yaml'))
    assert len(configs) == 22
    for path in configs:
        relative = path.relative_to(ROOT / 'config/1104/02_Constellation_Comparison')
        assert sha(path) == sha(out / 'configs' / relative), relative
    cfg = yaml.safe_load(configs[0].read_text())
    ofdm = cfg['ofdm_frame']
    n, m = ofdm['fft_size'], ofdm['sensing_symbol_num']
    # Match production active-carrier order used by the previous simulation.
    import sys
    sys.path.insert(0, str(ROOT))
    from scripts.pilot_frame_identity import active_carriers
    active = active_carriers(n, ofdm['dc_null_active_subcarriers'])
    comb = np.asarray(ofdm['pilot_positions'])
    data = np.array([k for k in active if k not in comb])
    wf = np.fft.ifftshift(np.hamming(n))
    wt = np.hamming(m)
    target = np.exp(-2j * np.pi * 61 * np.arange(n) / n)
    zc = np.exp(-1j * np.pi * ofdm['zc_root'] * np.arange(n)**2 / n)
    mask = np.zeros((m, n), dtype=bool)
    mask[np.ix_(np.r_[0:3, m-2:m], np.arange(59, 64))] = True
    assert mask.sum() == 25
    snrs = np.arange(0, 41, 2)
    n0s = 10.**(-snrs / 10.)
    # Independent fourth-moment expectation for total/main energies.
    mean = np.zeros(n)
    mean[active] = 1
    r = abs(np.fft.ifft(wf * mean))**2
    t = abs(np.fft.fft(wt))**2
    coherent_main = r[np.r_[0:3, n-2:n]].sum() * t[np.r_[0:3, m-2:m]].sum()
    coherent_total = r.sum() * t.sum()

    def rd(v):
        return np.fft.fft(np.fft.ifft(v * wf, axis=1) * wt[:, None], axis=0)

    indices = np.random.default_rng(110477).integers(0, cpis, (2000, cpis))
    rows, coefficients, ceilings = [], {}, []
    max_direct_error, max_overlap_error, max_expected_error = 0., 0., 0.
    for name in NAMES:
        cat = catalog[name]
        points = np.asarray(cat['points'])
        assert np.array_equal(points[:, 2], np.arange(len(points)))
        points = points[:, 0] + 1j * points[:, 1]
        assert abs(np.mean(abs(points)**2) - 1) < 1e-12
        terms = np.empty((cpis, 2, 3))  # CPI, [main, side], [signal, noise, cross]
        for cpi in range(cpis):
            rng = np.random.default_rng(np.random.SeedSequence([11044001, cat['bits'], cpi]))
            labels = rng.integers(0, 1 << cat['bits'], (m, len(data)))
            x = np.zeros((m, n), complex)
            x[:, data] = points[labels]
            x[:, comb] = zc[comb]
            z = (rng.normal(size=x.shape) + 1j * rng.normal(size=x.shape)) / np.sqrt(2)
            signal = rd(target * x * np.conj(x))
            noise = rd(z * np.conj(x))
            for region, select in enumerate((mask, ~mask)):
                s, q = signal[select], noise[select]
                terms[cpi, region] = [np.vdot(s, s).real, np.vdot(q, q).real,
                                     2 * np.vdot(q, s).real]
            # Verify the quadratic shortcut against explicit received-signal FFTs.
            if cpi == 0:
                for n0 in (1., .01, .0001):
                    explicit = abs(rd((target * x + np.sqrt(n0) * z) * np.conj(x)))**2
                    direct = np.array([explicit[mask].sum(), explicit[~mask].sum()])
                    fast = terms[cpi] @ np.array([1., n0, np.sqrt(n0)])
                    error = float(np.max(abs(fast - direct) / direct))
                    max_direct_error = max(max_direct_error, error)
                    assert error < 1e-12
        coefficients[name] = terms
        floor_db = float(10 * np.log10(terms[:, 1, 0].sum() / terms[:, 0, 0].sum()))
        ceilings.append(dict(name=name,zero_noise_mf_islr_db=floor_db))
        for snr, n0 in zip(snrs, n0s):
            energy = terms @ np.array([1., n0, np.sqrt(n0)])
            assert np.all(energy > 0)
            main, side = energy[:, 0], energy[:, 1]
            measured = float(10 * np.log10(side.sum() / main.sum()))
            bootstrap = 10 * np.log10(side[indices].sum(axis=1) / main[indices].sum(axis=1))
            variance = np.zeros(n)
            variance[data] = cat['mu4'] - 1 + n0
            variance[comb] = n0
            v = np.sum(wt**2) * np.sum(wf**2 * variance) / n**2
            expected = float(10 * np.log10((coherent_total - coherent_main + (m*n-25)*v)
                                          / (coherent_main + 25*v)))
            max_expected_error = max(max_expected_error, abs(measured - expected))
            assert abs(measured - expected) < .03, (name, snr, measured, expected)
            if snr == 20 and cpis == prior[name]['cpis']:
                error = abs(measured - prior[name]['mf_islr_db'])
                max_overlap_error = max(max_overlap_error, error)
                assert error < 1e-10, (name, error)
            rows.append(dict(name=name, bits_per_symbol=cat['bits'], sensing_esn0_db=int(snr),
                             cpis=cpis, mf_islr_db=measured, mf_expected_islr_db=expected,
                             mf_islr_95_bootstrap=np.percentile(bootstrap, [2.5, 97.5]).tolist(),
                             main_energy_sum=float(main.sum()), side_energy_sum=float(side.sum())))
        print(f'{name}: sensing sweep complete; no-noise ISLR {floor_db:.3f} dB', flush=True)
    dump(model / 'sensing_sweep.json', rows)
    dump(model / 'sensing_zero_noise.json', ceilings)
    np.savez_compressed(model / 'sensing_sweep_energy_coefficients.npz', **coefficients)
    source_files = ['tests/constellation_1104_islr_sweep.py', 'tests/plot_constellation_1104.py',
                    'scripts/pilot_frame_identity.py', 'src/power_control/Constellation.cpp', 'offline/RD.py']
    inputs = ['catalog.json', 'communication.json', 'communication_high_snr.json',
              'sensing_papr.json', 'validation.json']
    result = dict(pass_=True, cpis_per_constellation=cpis, snrs_db=snrs.tolist(),
                  independent_cpis_total=cpis*len(NAMES), coupled_snr_is_an_explicit_model_assumption=True,
                  noise_reused_across_snrs=True, same_order_paired_labels_noise=True,
                  direct_fft_max_relative_energy_error=max_direct_error,
                  old_20db_max_islr_difference_db=max_overlap_error if cpis == 128 else None,
                  analytic_max_islr_difference_db=max_expected_error,
                  elapsed_s=time.monotonic()-started,
                  source_sha256={f: sha(ROOT / f) for f in source_files},
                  input_sha256={f: sha(model / f) for f in inputs},
                  config_sha256={str(p.relative_to(ROOT)): sha(p) for p in configs})
    dump(model / 'sensing_sweep_validation.json', result)
    print(json.dumps(result), flush=True)


def plot(out):
    model, figdir = out / 'model', out / 'figures'
    rows = json.loads((model / 'sensing_sweep.json').read_text())
    lookup = {(r['name'], r['sensing_esn0_db']): r for r in rows}
    comm = json.loads((model / 'communication.json').read_text())
    comm += json.loads((model / 'communication_high_snr.json').read_text())
    assert len({(r['name'], r['profile'], r['esn0_db']) for r in comm}) == len(comm)
    pairs = []
    for r in comm:
        point = lookup[r['name'], r['esn0_db']]
        pairs.append(dict(**r, coupled_mf_islr_db=point['mf_islr_db'],
                          fixed_sensing_20db_mf_islr_db=lookup[r['name'], 20]['mf_islr_db']))
    dump(model / 'ber_islr_pairs.json', pairs)
    groups = [NAMES[:5], NAMES[5:]]
    plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 10,
                         'axes.spines.top': False, 'axes.spines.right': False,
                         'axes.titleweight': 'bold', 'savefig.facecolor': 'white'})

    def save(fig, stem):
        for ext in ('png', 'svg', 'pdf'):
            fig.savefig(figdir / f'{stem}.{ext}', dpi=175)
        plt.close(fig)

    fig, axes = plt.subplots(1, 2, figsize=(13, 5.3), layout='constrained')
    for ax, names in zip(axes, groups):
        for name in names:
            values = [lookup[name, snr] for snr in range(0, 41, 2)]
            snr = [r['sensing_esn0_db'] for r in values]
            y = [r['mf_islr_db'] for r in values]
            bounds = np.array([r['mf_islr_95_bootstrap'] for r in values])
            ax.plot(snr, y, color=COLORS[name], label=name, lw=1.8,
                    ls='--' if name.endswith('offset') else '-',
                    marker='s' if name.endswith('offset') else 'o', ms=3, markevery=2)
            ax.fill_between(snr, bounds[:, 0], bounds[:, 1], color=COLORS[name], alpha=.15)
        ax.set(xlabel='Sensing reference Es/N0 (dB)', ylabel='MF ISLR (dB; lower is better)',
               title=f'{16 if len(names)==5 else 64}-point | equal average power',
               xlim=(0,40), ylim=(-11.5,3))
        ax.grid(alpha=.2)
        ax.legend(fontsize=8, loc='upper right', ncol=2)
    fig.suptitle('Sensing Es/N0 vs ISLR | noise power is swept at the sensing receiver', fontsize=15)
    fig.supxlabel('128 paired CPIs per constellation; 95% CPI-bootstrap bands. MF = Y conj(X).\n'
                  'Fixed target and 5 x 5 mainlobe mask; ISLR includes noise and waveform sidelobes.', fontsize=10)
    save(fig, 'sensing_esn0_vs_islr')

    for coupled, stem in ((True, 'ber_vs_islr_coupled'), (False, 'ber_vs_islr_fixed_sensing')):
        fig, axes = plt.subplots(2, 2, figsize=(13, 9), layout='constrained')
        field = 'coupled_mf_islr_db' if coupled else 'fixed_sensing_20db_mf_islr_db'
        for row, names in enumerate(groups):
            for col, profile in enumerate(('AWGN', 'two_tap')):
                ax = axes[row, col]
                for name in names:
                    values = sorted([r for r in pairs if r['name']==name and r['profile']==profile],
                                    key=lambda r:r['esn0_db'])
                    nonzero = [r for r in values if r['ber'] > 0]
                    ax.semilogx([r['ber'] for r in nonzero], [r[field] for r in nonzero],
                                color=COLORS[name], label=name, lw=1.8, ms=3,
                                ls='--' if name.endswith('offset') else '-', marker='o')
                    zero = [r for r in values if r['ber']==0]
                    if zero:
                        ax.scatter([r['zero_error_95_upper_conservative'] for r in zero],
                                   [r[field] for r in zero], color=COLORS[name], marker='<', s=25, alpha=.7)
                    at20 = next(r for r in values if r['esn0_db']==20)
                    ax.scatter(at20['ber'], at20[field], color=COLORS[name], marker='*',
                               s=90, zorder=5, edgecolors='white', linewidths=.5)
                ax.set(xlabel='Uncoded BER (lower is better)', ylabel='MF ISLR (dB; lower is better)',
                       xlim=(5e-8, .6), title=f'{16 if row==0 else 64}-point | {profile.replace("two_tap", "two-tap communication")}',
                       ylim=(-11.2, .1))
                ax.grid(which='major', alpha=.2)
                ax.legend(fontsize=8, loc='center left', bbox_to_anchor=(.015, .42), ncol=2)
        fig.suptitle('BER vs ISLR | ' + ('assumed equal communication and sensing Es/N0'
                                        if coupled else 'sensing Es/N0 fixed at 20 dB'), fontsize=15)
        fig.supxlabel(('Joint reference-SNR sweep; equal SNR at the two receivers is a modeling assumption.\n'
                       if coupled else 'Only communication Es/N0 is swept; sensing ISLR stays constant.\n') +
                      'Stars: 20 dB. Left triangles: zero observed BER, conservative 95% upper bounds (unconnected).\n'
                      'Same power and rate within each order; perfect CSI, no coding. Not a matched-BER validation.', fontsize=10)
        save(fig, stem)

    stats = json.loads((model / 'sensing_sweep_validation.json').read_text())
    fragment = f'''<section id="islr-curves"><h2>新增：Es/N0–ISLR 與 BER–ISLR 曲線</h2>
<div class="note">原比較只掃描<b>通訊</b> Es/N0，感測 Es/N0 固定 20 dB，故各星座的 ISLR 不隨通訊 Es/N0 改變。
下圖另掃描<b>感測</b> Es/N0；BER–ISLR 的聯動曲線則明確假設兩端參考 Es/N0 相等。實際通訊鏈路與目標回波不必有相同 SNR。</div>
<h3>感測 Es/N0 vs ISLR</h3><img src="figures/sensing_esn0_vs_islr.png" alt="感測 Es/N0 與 MF ISLR">
<p>0–40 dB、間隔 2 dB；11 星座各 128 個獨立 CPI，跨 SNR 重用相同資料與標準雜訊；同階星座共享 seeds。
維持單位平均符號能量、單位目標增益、相同 FFT／Hamming／5×5 主瓣區域，只改接收雜訊。
ISLR 包含區域外雜訊，因此低 SNR 較高；高 SNR 趨近波形與視窗旁瓣底限。陰影為 CPI bootstrap 95% 區間。</p>
<h3>BER vs ISLR：兩端參考 Es/N0 聯動</h3><img src="figures/ber_vs_islr_coupled.png" alt="等參考 SNR 假設下 BER 與 MF ISLR">
<p>每個點配對相同數值的通訊／感測參考 Es/N0；16 階 8–30 dB、64 階 8–40 dB。BER 沿用已完成的未編碼 AWGN／兩徑 Monte Carlo counts，沒有重新插值、改 labels 或重新最佳化功率。
星形為 20 dB；左三角是零觀測錯誤的保守 95% BER 上界，未當成實測 BER 或連入曲線。此圖<b>不是 matched-BER 等價性驗證</b>。</p>
<h3>BER vs ISLR：沿用原固定感測雜訊</h3><img src="figures/ber_vs_islr_fixed_sensing.png" alt="固定感測 Es/N0 下的水平 BER ISLR 曲線">
<p>感測 Es/N0 固定 20 dB，僅改通訊雜訊，所以曲線水平；同理，以通訊 Es/N0 為橫軸的 ISLR 曲線也水平。</p>
<p>驗證通過：20 dB 與原結果最大差 {stats['old_20db_max_islr_difference_db']:.2g} dB；
全掃描與四階矩期望式最大差 {stats['analytic_max_islr_difference_db']:.4f} dB；
能量計算與直接 FFT 最大相對誤差 {stats['direct_fft_max_relative_energy_error']:.2g}。
新增結果屬模型模擬，未新增 N310 實測。</p>
<p><a href="figures/sensing_esn0_vs_islr.pdf">Es/N0–ISLR PDF</a> · <a href="figures/ber_vs_islr_coupled.pdf">BER–ISLR PDF</a> ·
<a href="model/sensing_sweep.json">ISLR 數值與信賴區間</a> · <a href="model/ber_islr_pairs.json">BER–ISLR 配對數據</a> ·
<a href="model/sensing_sweep_validation.json">驗證與雜湊</a></p></section>'''
    (out / 'islr_section.html').write_text(fragment, encoding='utf-8')
    report = out / 'report.html'
    body = report.read_text(encoding='utf-8')
    if '<section id="islr-curves">' in body:
        start = body.index('<section id="islr-curves">')
        end = body.index('</section>', start) + len('</section>')
        body = body[:start] + fragment + body[end:]
    else:
        body = body.replace('<h2>數值比較</h2>', fragment + '\n<h2>數值比較</h2>', 1)
    report.write_text(body, encoding='utf-8')
    shutil.copy2(Path(__file__), out / 'source_snapshot' / Path(__file__).name)
    print('ISLR figures and report complete', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--plot-only', action='store_true')
    args = parser.parse_args()
    if not args.plot_only:
        simulate(args.output, 128)
    plot(args.output)


if __name__ == '__main__':
    main()

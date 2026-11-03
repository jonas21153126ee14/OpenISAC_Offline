"""Render saved scientific results; no synthetic received-IQ replacements."""
import argparse,html,json,shutil
from pathlib import Path
import numpy as np
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

NAMES=['16QAM','D-16APSK','E-16APSK','F-16APSK','D-16APSK-offset',
       '64QAM','A-64APSK','B-64APSK','C-64APSK','B-64APSK-offset','C-64APSK-offset']
COLORS=dict(zip(NAMES,['#111827','#0072B2','#009E73','#E69F00','#CC79A7',
    '#111827','#D55E00','#0072B2','#009E73','#56B4E9','#CC79A7']))

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('output',type=Path);args=p.parse_args()
    out=args.output;model=out/'model';figdir=out/'figures';figdir.mkdir(exist_ok=True)
    rows=json.loads((model/'communication.json').read_text())+json.loads((model/'communication_high_snr.json').read_text())
    sensing={r['name']:r for r in json.loads((model/'sensing_papr.json').read_text())}
    runtime={r['name']:r for r in json.loads((out/'runtime_summary.json').read_text())}
    catalog={r['name']:r for r in json.loads((model/'catalog.json').read_text())}
    validation=json.loads((model/'validation.json').read_text());assert validation['pass_'] and all(r['pass_'] for r in runtime.values())
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'axes.spines.top':False,'axes.spines.right':False,
        'axes.titleweight':'bold','savefig.facecolor':'white','figure.facecolor':'white'})
    groups=[NAMES[:5],NAMES[5:]]
    def curves(ax,names,profile,metric):
        for name in names:
            points=sorted([r for r in rows if r['name']==name and r['profile']==profile],key=lambda r:r['esn0_db'])
            x=np.asarray([r['esn0_db'] for r in points]);y=np.asarray([r[metric] for r in points]);positive=y>0
            style='--' if name.endswith('offset') else '-'
            ax.semilogy(x,np.where(positive,y,np.nan),style+'o',color=COLORS[name],label=name,ms=3,lw=1.7)
            if np.any(~positive):
                bounds=[r['zero_error_95_upper_conservative'] for r in points if r[metric]==0]
                ax.scatter(x[~positive],bounds,color=COLORS[name],marker='v',s=16,alpha=.65)
        ax.set(xlabel='Data Es/N0 (dB)',ylabel='Uncoded '+metric.upper(),ylim=(1e-7,1),xlim=(8,30 if len(names)==5 else 40))
        ax.grid(which='major',alpha=.22);ax.grid(which='minor',alpha=.08)
        ax.axhline(1e-4,color='#64748b',ls=':',lw=1);ax.legend(fontsize=8,loc='lower left',framealpha=.92)
    fig,axes=plt.subplots(2,3,figsize=(17,9.2),gridspec_kw={'width_ratios':[1,1,1.12]},layout='constrained')
    for row,names in enumerate(groups):
        for col,profile in enumerate(('AWGN','two_tap')):
            curves(axes[row,col],names,profile,'ber')
            axes[row,col].set_title(f"{16 if row==0 else 64}-point | {'AWGN' if col==0 else 'Two-tap channel'}")
        ax=axes[row,2];values=[sensing[n]['mf_islr_db'] for n in names];y=np.arange(len(names))
        ax.barh(y,values,color=[COLORS[n] for n in names],alpha=.85,height=.6)
        for i,value in enumerate(values):ax.text(value-.13,i,f'{value:.2f}',ha='right',va='center',fontsize=9)
        ax.set(yticks=y,yticklabels=names,xlim=(-12.2,.5),xlabel='MF ISLR (dB; lower is better)')
        ax.invert_yaxis();ax.grid(axis='x',alpha=.18);ax.set_title('Sensing | equal power, fixed 20 dB')
    fig.suptitle('1104 constellation comparison | same-order, equal average power',fontsize=17)
    fig.supxlabel('BER: perfect CSI/synchronization, production bit labels. Triangles: zero observed errors, conservative 95% upper bounds.\nMF sensing uses a fixed 5 x 5 mainlobe mask; this comparison is not matched BER.',fontsize=10)
    for ext in ('png','svg','pdf'):fig.savefig(figdir/f'performance_summary.{ext}',dpi=170)
    plt.close(fig)
    fig,axes=plt.subplots(2,2,figsize=(12,8),layout='constrained')
    for row,names in enumerate(groups):
        for col,profile in enumerate(('AWGN','two_tap')):
            curves(axes[row,col],names,profile,'ser');axes[row,col].set_title(f'{16 if row==0 else 64}-point | {profile}')
    fig.suptitle('Symbol error rate | geometry without bit-label penalty',fontsize=15)
    fig.savefig(figdir/'ser.png',dpi=170);plt.close(fig)
    samples=np.load(model/'papr_samples.npz');fig,axes=plt.subplots(1,2,figsize=(12,4.5),layout='constrained')
    for ax,names in zip(axes,groups):
        for name in names:
            values=np.sort(samples[name]);ccdf=(len(values)-np.arange(len(values)))/len(values)
            ax.semilogy(values,ccdf,color=COLORS[name],label=name,ls='--' if name.endswith('offset') else '-')
        ax.set(xlim=(7.5,13),ylim=(1e-4,1),xlabel='PAPR (dB)',ylabel='Pr(PAPR > threshold)');ax.grid(alpha=.2);ax.legend(fontsize=8)
    fig.suptitle('OFDM data-symbol PAPR | 4x oversampling | 12,800 symbols per constellation',fontsize=13)
    fig.savefig(figdir/'papr_ccdf.png',dpi=170);plt.close(fig)
    fig,axes=plt.subplots(3,4,figsize=(13,9.6),layout='constrained')
    for ax,name in zip(axes.flat,NAMES):
        iq=np.load(out/'runtime'/name/'received_constellation.npy')[:4096]
        points=np.asarray(catalog[name]['points']);ref=points[:,0]+1j*points[:,1]
        ax.scatter(iq.real,iq.imag,s=2,alpha=.22,color=COLORS[name],rasterized=True)
        ax.scatter(ref.real,ref.imag,s=23,facecolors='none',edgecolors='#111827',linewidths=.8)
        ax.set(xlim=(-1.8,1.8),ylim=(-1.8,1.8),aspect='equal',title=name,xlabel='I',ylabel='Q');ax.grid(alpha=.12)
    axes.flat[-1].axis('off');axes.flat[-1].text(.05,.8,'Actual software BS/UE samples\n\nCFO: +5 kHz\nSRO: +20 ppm\nUE starts 2 s before BS\nBlack rings: native references\nNo synthetic received points',va='top',fontsize=11)
    fig.suptitle('Received constellations | actual classified post-equalizer payload IQ',fontsize=15)
    fig.savefig(figdir/'received_constellations.png',dpi=170);plt.close(fig)
    # Representative output rows include direct program recordings separately.
    summary=[]
    for name in NAMES:
        at20=next(r for r in rows if r['name']==name and r['profile']=='AWGN' and r['esn0_db']==20)
        baseline='16QAM' if catalog[name]['bits']==4 else '64QAM'
        summary.append(dict(name=name,baseline=baseline,awgn_20db_ber=at20['ber'],awgn_20db_ser=at20['ser'],
            bit_errors=at20['bit_errors'],bits=at20['bits'],mf_model_islr_db=sensing[name]['mf_islr_db'],
            mf_model_gain_vs_qam_db=sensing[baseline]['mf_islr_db']-sensing[name]['mf_islr_db'],
            mf_runtime_islr_db=runtime[name]['high_snr_recorded_mf_islr_db'],
            runtime_packets=f"{runtime[name]['correct']}/{runtime[name]['sent']}",
            data_symbol_papr_p99_db=sensing[name]['papr_data_symbol_db_p99']))
    (out/'comparison_summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    table=''.join('<tr>'+''.join(f'<td>{v}</td>' for v in [html.escape(r['name']),f"{r['awgn_20db_ber']:.3g}",
        f"{r['awgn_20db_ser']:.3g}",f"{r['mf_model_islr_db']:.2f}",f"{r['mf_runtime_islr_db']:.2f}",
        f"{r['data_symbol_papr_p99_db']:.2f}",r['runtime_packets']])+'</tr>' for r in summary)
    packets=sum(r['sent'] for r in runtime.values());cpis=sum(r['recorded_cpis'] for r in runtime.values())
    body=f'''<!doctype html><html lang="zh-Hant"><meta charset="utf-8"><title>1104 星座效能比較</title>
<style>body{{font:16px/1.7 system-ui,"Microsoft JhengHei",sans-serif;max-width:1400px;margin:32px auto;padding:0 24px;color:#172033;background:#fff}}h1,h2{{line-height:1.3}}.note{{background:#eff6ff;padding:14px 20px;border-left:4px solid #2563eb}}table{{border-collapse:collapse;width:100%;font-size:14px}}th,td{{padding:9px;border-bottom:1px solid #dbe3ec;text-align:right}}td:first-child,th:first-child{{text-align:left}}th{{background:#eef2f6}}img{{width:100%;height:auto}}a{{color:#1565c0}}code{{background:#f1f5f9;padding:2px 4px}}</style>
<h1>1104：11 種星座的模擬效能對比</h1><p>2026-11-02｜16 階只對照 16QAM；64 階只對照 64QAM。等平均功率、同階相同資料率；未做 matched-BER 最佳化。</p>
<div class="note"><b>主要結果：</b>D-16APSK／D-offset 的 MF ISLR 比 16QAM 低約 5.15 dB；A-64APSK 比 64QAM 低約 5.07 dB，但這些感測優勢伴隨較高 BER。QAM 在目前 bit 標籤下的 BER 較低。OFDM 資料 symbol 的 PAPR P99 約 10.93–11.01 dB，差異很小。</div>
<img src="figures/performance_summary.png" alt="BER 與 MF ISLR 比較">
<h2>數值比較</h2><p>BER／SER：AWGN、Es/N0=20 dB，未編碼、完美 CSI。MF 模型：固定感測參考 Es/N0=20 dB；正式程式欄來自高 SNR 軟體錄製，雜訊設定不同，兩欄不得直接解讀成演算法增益。ISLR 越負越好。</p>
<table><thead><tr><th>星座</th><th>BER</th><th>SER</th><th>MF 模型 ISLR dB</th><th>正式程式 MF ISLR dB</th><th>資料 PAPR P99 dB</th><th>正確 UDP</th></tr></thead><tbody>{table}</tbody></table>
<p>B-64APSK 在此點的 SER 略低於 64QAM，但 BER 較高：正式 QAM 使用 Gray 標籤，APSK 使用現行 ring-order 標籤，本次未重排。D-offset 的 BER／SER 改善，而 MF ISLR 幾乎不變；星座旋轉不改變其四階振幅矩。</p>
<h2>正式 BS／UE 軟體流程</h2><p>11 組皆通過：{packets}/{packets} 個測試 UDP payload 完全相同，零 corrupt／duplicate，錄製健康檢查皆通過。UE 先啟動 2 秒，注入 CFO +5 kHz、SRO +20 ppm。{cpis} 個 MF CPI 的 RD 峰值均在 (0,61)，與已知靜止 300 m 目標一致；保存通道重算 RD 的最大相對誤差低於 3.3e-7。</p>
<img src="figures/received_constellations.png" alt="正式 BS UE 收到的星座樣本">
<p>這是高 SNR、有限長度的功能驗證，不能視為所有 SNR 下 LDPC／封包錯誤率為零。錄製限制為每 stream 96 records，保留 grids／bits／channel／RD；此 smoke test 未保存 raw IQ。完整 Dataset 位於 VM，路徑記在 runtime_summary.json。</p>
<h2>模型與比較條件</h2><p>使用正式 C++ 星座座標、原 bit labels 與最近點判決；與 Python 座標逐點核對。每星座／SNR／通道為 16 個亂數種子、2,097,152 symbols，即 16 階 8,388,608 bits、64 階 12,582,912 bits。同階共享 labels、複數雜訊與通道。曲線涵蓋 AWGN 與相同兩徑通道（delay 0/5、次徑 −8 dB／35°，有效資料子載波平均通道功率正規化為 1）。16 階 8–30 dB，64 階 8–40 dB，間隔 2 dB。</p>
<p>未編碼 BER／SER 曲線假設完美同步、已知通道與 ML 最近點判決，未含 LDPC、同步失敗或 RF 非線性。零錯誤格點以三角標示保守 95% 上界，不畫成已知的零 BER。QPSK 雜訊尺度驗證：觀測 BER 0.005977，理論 0.006004。</p>
<p>MF 為 Y·conj(X)，每星座 128 個獨立 CPI、每 CPI 100 個已選資料 symbols，使用正式對稱 Hamming windows、FFT 1024、Doppler FFT 100、固定 5×5 主瓣區域，ISLR 為區域外／內能量比，包含雜訊與波形旁瓣。所有星座共享目標／雜訊條件，通訊 SNR sweep 不改變感測雜訊。蒙地卡羅 ISLR 與獨立四階矩期望式最大差異 {validation['mf_expectation_max_error_db']:.4f} dB。未做 Pd／Pfa 宣稱。</p>
<img src="figures/ser.png" alt="SER 比較"><img src="figures/papr_ccdf.png" alt="OFDM 資料符號 PAPR CCDF">
<h2>設定與適用範圍</h2><p>22 份 BS／UE YAML 已一致改為 896 有效子載波（DC／邊緣 null）、相同 16 comb pilots、唯一主同步。UE desired_peak_pos=64、clock_tracking_update_frames=1。FFT 1024、CP 128、30.72 MS/s、有效頻寬約 26.88 MHz、TX RMS 0.05、MF、固定星座、等功率維持一致。原 YAML 保留在 configs_before，現行快照在 configs。</p>
<p>本次是軟體模擬。尚未進行 N310、PA／RF 非線性、長時間磁碟吞吐或硬即時驗證；所列 PAPR 為 4× oversampling 的 OFDM 資料 symbol，不是全 frame 峰值或 dBm。</p>
<p><a href="figures/performance_summary.pdf">下載比較圖 PDF</a> · <a href="comparison_summary.json">數值摘要</a> · <a href="model/communication.json">原始 BER／SER counts</a> · <a href="model/communication_high_snr.json">高 SNR counts</a> · <a href="runtime_summary.json">正式程式驗證</a> · <a href="model/validation.json">模型驗證與來源雜湊</a></p></html>'''
    if (out/'islr_section.html').exists():
        body=body.replace('<h2>數值比較</h2>',(out/'islr_section.html').read_text(encoding='utf-8')+'\n<h2>數值比較</h2>',1)
    (out/'report.html').write_text(body,encoding='utf-8')
    print(json.dumps(dict(report=str(out/'report.html'),packets=packets,cpis=cpis,summary=summary)))


if __name__=='__main__':main()

# 1104 星座比較驗證

2026-11-02。11 種星座完成軟體模擬；尚未進行 N310 實測。

- 實際 BS／UE／ChannelSimulator：1688/1688 UDP payload 正確、錄製健康檢查全過；UE 先啟動 2 秒、CFO +5 kHz、SRO +20 ppm。522 個 MF CPI 均找到正確目標 bin，RD 重算最大相對誤差 <3.3e-7。
- BER／SER 曲線：正式 C++ 星座座標與原始 bit labels，AWGN／兩徑通道，完美同步／CSI、未編碼最近點判決。每個星座／SNR／通道 16 seeds × 131072 symbols；16 階 8–30 dB、64 階 8–40 dB，間隔 2 dB。
- MF 比較：同階、等平均功率、固定感測 Es/N0 20 dB、128 CPI，每 CPI 100 selected symbols；正式 Hamming windows、固定 5×5 主瓣區域。此為等功率比較，**不是 matched BER**。
- D-16APSK／D-offset 的 MF ISLR 較 16QAM 低約 5.15 dB；A-64APSK 較 64QAM 低約 5.07 dB，但 BER 較高。其餘新星座沒有一致的感測優勢。OFDM 資料 symbol PAPR P99 約 10.93–11.01 dB。
- 22 份配置使用相同 896 有效子載波／26.88 MHz、主同步、導頻、CP 中央視窗與時鐘追蹤設定。原始 YAML 備份在結果目錄 `configs_before`。第 3 組未變動。

[完整圖表與數據報告](<D:/SDR/Experiment Result/Constellation_1104_20261102/report.html>)。原始 counts、seed 結果、接收星座樣本、來源快照及 runtime logs 均保留在同一目錄；完整錄製 Dataset 留在 VM，位置見 `runtime_summary.json`。

重跑工具：`tests/constellation_1104_runtime.py`、`tests/constellation_1104_performance.py`、`tests/plot_constellation_1104.py`。高 SNR 擴充腳本保存在結果目錄 `source_snapshot/extend_constellation_1104_snr.py`。

新增曲線：`tests/constellation_1104_islr_sweep.py` 掃描感測 Es/N0 0–40 dB（2 dB 間隔、每星座 128 CPI）。20 dB 重現原 ISLR（差 <1e-10 dB），全掃描與四階矩期望式差 <0.009 dB。BER–ISLR 分成「兩端參考 Es/N0 相等並聯動」與「感測固定 20 dB、僅改通訊雜訊」兩種明示條件；後者為水平線。兩者均非 matched-BER 驗證，結果及信賴區間保存在 `model/sensing_sweep.json`、`model/ber_islr_pairs.json`。

後續相同 BER 實驗：`tests/constellation_1104_matched_ber.py` 使用 128 校準＋128 獨立驗證 seeds，鎖定 SNR 後測試 BER 10⁻²／10⁻³／10⁻⁴。54/54 組的配對 BER 比值 90% 區間完全位於 [0.9,1.1]；驗證共 4,908,384,256 bits。`tests/check_constellation_1104_matched_ber.py` 的 12 組獨立 QAM 決策區域積分檢查通過。這是不同所需 Es/N0 的 BER 等價比較，感測與通訊參考 SNR 聯動，並非固定雜訊下的等功率優勢；報告另拆出共同感測 SNR 差異及額外 SNR 貢獻。[相同 BER 報告](<D:/SDR/Experiment Result/Constellation_1104_20261102/matched_ber/report.html>)。

功能測試的全數封包成功不代表各 SNR 下 LDPC BER 為零；未編碼曲線不含同步失敗、PA／RF 非線性。PAPR 為資料 OFDM symbol 的 4 倍 oversampling 結果，非全 frame 峰值。沒有 Pd／Pfa、硬即時或持續磁碟吞吐宣稱。

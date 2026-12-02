# 1104 純 Pilot 通道精度修正與驗證

2026-11-02。**最終三個正向案例的錄製完整性、共同 frame 配對、通訊及感測精度皆通過；無共同窗口案例正確拒絕。限軟體模擬。**

## 原因與修正

1. **滿頻帶與重取樣的邊緣失真。**原設定使用全部 1024 bins；正式 32-tap sinc 重取樣器的獨立單音測試，在 bin 511 的相對 RMS 誤差為 64.40%，bin 448 為 1.33%。先前全頻帶的 BS-first／+5 kHz／+20 ppm 測試，通訊誤差中位數 10.70%、P99 17.61%。
2. **啟動期 FFT 視窗安全裕度不足。**僅加保護頻帶時，−35 ppm 案例有一個 anchor 誤差 10.11%；紀錄顯示前 14 frames 尚未套用 SRO 補償，FFT 視窗一度越過有效 CP 界線。

目前 BS／UE 均設 `dc_null_active_subcarriers: 896`，有效 signed bins 為 `[-448,-1] ∪ [1,448]`，16 個 comb pilots 移入頻帶。UE 改為 `desired_peak_pos: 64`、`clock_tracking_update_frames: 1`，增加雙向漂移裕度並加快補償。Session／frame ID／CRC 解碼器依相同有效頻帶選取 880 個非 comb carriers。

取樣率仍為 30.72 MS/s；有效頻寬約 **26.88 MHz**，128 個 DC／guard bins **未量測**。發射、接收與驗證皆使用宣告的 896 個有效子載波。後續通道模型重用須採相同有效頻帶；1104 第 2／3 組維持原設定。

## 最終結果

全部使用 FFT 1024、CP 128、100 symbols/frame、零使用者 payload、數位 TX RMS 0.05；注入相同兩徑通訊模型、靜止 300 m 單站目標及 −65 dBFS 雜訊。各案例 BS／UE 錯開 **5 秒**啟動。

| 案例 | UE−BS 電腦時差 | CFO／SRO | UE frames／共同 frames | 完整共同 CPI | 通訊誤差中位數／P99／最大 |
| --- | --- | --- | ---: | ---: | --- |
| UE 先啟動 | +1 小時 | 0 Hz／0 ppm | 906／883 | 44 | 0.956%／0.996%／1.063% |
| BS 先啟動 | +26 小時 | +5000 Hz／+20 ppm | 545／535 | 26 | 0.990%／1.054%／1.470% |
| UE 先啟動、反向偏差 | −25 小時 | −7000 Hz／−35 ppm | 1049／1026 | 51 | 0.988%／1.050%／2.040% |
| 故意無共同窗口：BS 錄製限 128 frames | +26 小時 | 0 Hz／0 ppm | 6／0 | 0 | 正確拒絕聯合錄製；兩端各自檔案完整 |

正向案例的 2500 個 UE frames、10000 個 mid-frame LS anchors、2500 個 sync LMMSE anchors 均檢查。原有中位數 <3%、P99 <10% 門檻保留，另加每個 anchor 最大誤差 <10%；最終沒有超標 anchor。表中通訊誤差為**擬合共同複數增益與 FFT-window delay 後的通道形狀誤差**，不代表已校準絕對 RF 增益、相位或傳播時延。

感測複數通道單次 symbol 的相對誤差中位數約 **4.17%**、P99 約 **4.34%**；每 CPI 100 個 symbols 相干平均後，中位數約 **0.417–0.418%**、P99 不超過 **0.437%**。驗證直接使用注入目標，不擬合增益／時延；先移除保存值的既有數位 FFT 尺度 `sqrt(1024)/4 = 8`。RD 峰值皆為 Doppler 0、range bin 61。

最終三組皆零 recorder queue drop、零 writer failure、零未提交錄製；所有 UE 通道均有同裝置補償前 raw IQ 覆蓋。UE LS 重算及 BS RF 重算也通過。共同配對率 97.46–98.17%，啟動／停止邊界以外的資料不納入共同窗口；此比率不是 BER 或封包成功率。

## 不同啟動與時鐘如何判定

使用訊號內的 `(64-bit session, 64-bit frame ID)` 與 CRC-32，核對 BS TX、BS 回波配對的 TX reference、UE RX grid；同時檢查 BS `air_frame_seq`、完整共同 CPI、檔案健康、raw 覆蓋與通道重算。跨電腦配對不使用電腦時間、檔案序號或跨裝置 radio epoch。電腦時差只注入子程序，未修改作業系統時間。

正常錄製到 Ctrl-C；先停止 BS，再讓 UE 完成尾端接收並停止，等待兩端 writer 完成。使用 `scripts/check_pilot_recording.py` 驗收每次量測；沒有共同窗口或有寫入丟失即不得當成通過。

## 重跑與證據

- 本機：`D:\SDR\Experiment Result\PurePilot_1104_Accuracy_20261102`，包含 `summary.json`、各案例設定、檢查結果、配對清單、log、來源與執行檔雜湊。
- 完整原始 Dataset 留在 VM `/home/jasmine/workarea/pure_pilot_1104_accuracy_20261102/`；確切案例路徑見 `summary.json`，未將全部多 GB IQ 複製到本機。
- 重跑：`python3 tests/pure_pilot_accuracy_suite.py --build <build目錄> --output <新的結果目錄>`。支援 `--case` 單獨重跑；每次開始前完成前一案例的磁碟回寫。
- 7 項 Pilot 身分測試、1 項正式重取樣器頻帶測試、7 項時鐘／OFDM／感測／錄製 C++ 回歸測試皆通過。26 份 1104 YAML 無重複鍵；第 2／3 組 24 份檔案與先前版本完全相同。

中途另有一次 VM 的 UE recorder queue 滿，造成 drop／未提交；該次已拒絕，完整檢查與 log 留在 `diagnostics/queue_overflow_rejected`。隔離負載後重跑同設定通過；這不構成持續寫入吞吐或硬即時保證。`diagnostics/pre_cp_margin_outlier` 保留啟動期超標紀錄，先前未通過的全頻帶結果仍在 `PurePilot_1104_20261102`。

**尚未進行 N310、RF 校準或實機磁碟吞吐驗證。**實際通道、雜訊及硬體損傷可能不同，軟體模擬結果不保證任意環境皆達上述精度。

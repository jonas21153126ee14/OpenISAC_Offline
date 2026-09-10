# 雙 N310 internal clock 同步與模擬

本修正適用於兩台 USRP 各用 `clock_source=internal`、`time_source=internal` 的 BS/UE。
不要求共同 10 MHz、PPS、GPSDO 或主機時鐘一致。
Ettus 說明 internal reference 不會同步多台裝置；下列模型參數是可重現的實驗條件，並非兩台實機已量測的振盪器規格。
[官方時鐘說明](https://files.ettus.com/manual/page_usrp_n3xx.html)

## 接收端修正

- `independent_clock_tracking: true` 啟用 RX 連續相位 NCO 與 32-tap、1024-phase sinc fractional resampler。
- CFO training 可信時先限制 ZC alias，再合併兩個 ZC 的 matched-correlation 能量。
- 從相鄰 comb pilots 的相位截距估 CFO、相位斜率估 SRO，兩者分別 EMA；每 8 個有效 frame 更新。接收端不讀取 channel 的 CFO/SRO truth。
- 每幀保存其實際套用的 CFO/SRO；collector 從該幀補償量加回 residual，避免佇列中舊 frame 造成重複補償。
- 關閉 CFO-based `predictive_delay`。ADC rate correction 持續累積 fractional source position，不把 CFO 當成 SRO。
- RX timestamp 保留接收器原始 clock domain；stream discontinuity 清空 FIR history，不跨缺口插值。
- timing 超過 CP 時先在預期 ZC 附近 ±2 CP 搜尋。通過原有 100 倍 peak/average confidence 才局部重對齊，否則仍保留 hard-reset fallback。
- 上行用獨立、連續相位的 TX NCO 作 reciprocal CFO 預補償；只有已成功送出的樣本推進 NCO phase。
- RX fractional correction 的累計原始取樣位置變化也回饋上行時序。

三組雙 N310 BS/UE 模板均同步啟用雙 ZC、CFO training、中段 pilots `[20,40,60,80]`。
UE alias 範圍改為 ±100 kHz；Power Control 原本的開關與模式保留。
未啟用新開關的既有配置維持舊追蹤路徑。

## 雙 internal clock 模型

BS 與 UE 各有 offset、線性 drift、不同 seeded phases 的平滑低頻 wander。
每個 channel chunk 更新兩個 oscillator 值，carrier phase 與 fractional sample position 都跨 chunk 連續。

令兩端偏差為 `b(t)`、`u(t)` ppm：

```text
r(t) = (1 + u(t)·1e-6) / (1 + b(t)·1e-6)
SRO = (r(t) - 1)·1e6 ppm
DL CFO (BS nominal sample-time domain) = fc·(1 - r(t)) + extra_cfo_hz
```

因此 UE clock 比 BS 快時，SRO 為正、DL CFO 為負；不能直接把有符號 CFO/fc 當作 ADC 偏差。
`cfo_hz`、`sample_rate_offset_ppm` 仍可額外加入互不相關的 LO/Doppler 與 ADC 偏差，供解耦測試。
channel 對 DL、UL 使用互逆取樣率。UE 的 epoch 與 `time_now()` 也獨立，不能借用 BS 的時間做同步。
UE 在其 ADC time domain 估到的 CFO 約為上述 CFO 除以 `r(t)`；因此兩端 log 的數字不必完全相同。

`ue_rx_start_offset_samples` 表示 UE 在 waveform 中任意位置開始取樣；
`timing_offset_samples` 則是傳播／通道延遲。兩者分開，避免把主機啟動時間差誤當成巨大往返傳播延遲。
初始 carrier phase、UE epoch、接收啟動偏移由固定 seed 決定。
驗證腳本另採模板設定的 `ertm_dl_rf_delay_samples=67` 作為單程通道延遲，配合既有上行 timing 設定；這是模型設定值，並非本次實機量測。

重要參數：

| YAML / simulation | 用途 |
|---|---|
| `independent_clocks` | 啟用兩端 oscillator 與 UE 本地 epoch |
| `bs_clock_offset_ppm`, `ue_clock_offset_ppm` | 各自初始頻率誤差 |
| `bs_clock_drift_ppm_per_s`, `ue_clock_drift_ppm_per_s` | 各自線性 drift |
| `bs_clock_wander_ppm`, `ue_clock_wander_ppm` | 各自低頻 wander 幅度 |
| `clock_wander_period_s`, `clock_seed` | wander 時間尺度與可重現 seed |
| `ue_time_offset_s` | UE 與 BS 的 epoch 差 |
| `ue_rx_start_offset_samples` | UE 初始取樣位置 |
| `initial_phase_rad` | 初始 RF phase |

## 驗證入口

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build -j3
ctest --test-dir build --output-on-failure
python3 scripts/run_internal_clock_sync.py --build build --output results/internal_thermal \
  --profile thermal --duration 120 --seed 17 --duplex --record
```

`--duration` 與 `--warmup` 以實際模擬 air time 計算；`elapsed_wall_s` 另外記錄。
`--duplex` 同時檢查兩向 UDP；`--record` 保存有界、降採幀率的 IQ/grid/metadata；
`--mode legacy` 在同一 channel model 下關閉新追蹤，作舊控制路徑的對照。

每次執行產生 BS/UE YAML、三端 log、`truth.json`、`estimates.json`、`result.json`。
成功要求每個方向所有送出 packet 的序號及完整內容一致、零 duplicate／corrupt、一次 acquisition、零 reset／超 CP／queue full，且足夠 air time。
任何條件未達標都回傳非零 exit code。
驗證流量為每個方向每秒 wall time 10 個 128-byte UDP packet；本測試驗證同步與封包完整性，沒有量測最大吞吐量。

## 記錄格式

啟用新追蹤後，UE frame 的 IQ stage 為 `post_clock_tracking_pre_fft`；pre-sync 擷取為 `pre_sync_clock_corrected_rx`。
UE 下行 metadata 的 `clock_tracking` 記錄該幀 `cfo_removed_hz`、`sro_ppm`、`source_advance_samples` 與 timestamp domain。
這些 IQ 已經過數位時鐘補償，不能當成尚未補償的 ADC 原樣本。

## 驗證邊界

此模型涵蓋獨立頻率、取樣率、epoch、初始取樣位置與慢變 drift；沒有把可設定參數宣稱為實機校準值。
它不等同於 N310 的 PLL／RFIC／FPGA、phase-noise PSD、網路溢位或主機即時吞吐測量。
實機導線＋衰減器長測仍需另外執行。

## 2026-09-10 實際驗證結果

VMware、30.72 MS/s、FFT 1024、CP 128、100 symbols/frame、30 dB 目標 SNR、單徑通道。
各次隨機初始 carrier phase、UE clock epoch、RX 啟動位置均固定 seed，可重現模型；封包數會隨 VM wall-time 速度改變。

| 情境 | 驗證 air time | 完整 UDP 收到／送出 | reset | 結果 |
|---|---:|---|---:|---|
| 雙振盪器 drift + wander，雙向，seed 17 | 120 s | DL 2265/2265、UL 2265/2265 | 0 | PASS |
| 負向 SRO 約 −2.083 ppm，seed 29 | 20 s | DL 300/300 | 0 | PASS |
| CFO +5000 Hz、SRO 0，seed 43 | 20 s | DL 296/296 | 0 | PASS |
| SRO 約 +40 ppm、CFO 約 −96 kHz，seed 17 | 20 s | DL 294/294 | 0 | PASS |
| 同一壓力模型，舊追蹤路徑，seed 17 | 20 s | DL 194/302 | 46 | FAIL（對照） |

四個新追蹤情境皆一次 acquisition、零 `err_beyond_cp`、零 queue full、零 corrupt／duplicate。
120 s 情境另有 5 s air-time warmup；驗證區間 wall time 為 227.49 s，不能據此宣稱 VM 可即時處理 30.72 MS/s。
舊追蹤仍可通過先前的較小誤差測試；壓力對照只證明上述條件下新追蹤改善穩定性。

CTest 6/6 通過；額外以 UE 的 `-O3 -ffast-math -march=native` 編譯 ClockTrackingUnit 亦通過。
ClockAcquisitionUnit 另外驗證超過 CP 的 ±180-sample 局部搜尋、±95 kHz alias 與 noise-only 拒絕；120 s 連線並未觸發局部重捕獲。

120 s run 保存四個角色各 32 frames，共 128 筆 IQ/grid/metadata（約 226 MiB），屬前段有界擷取，並非全程 IQ。
BS/UE 各 64 frames 全部寫入，writer failure／queue drop 均為零；UE metadata 包含實際 CFO/SRO 補償量。
上行有訊號的擷取幀以 ZC 相關得到峰值位置落於 CP 範圍；初始未開啟 UL 的擷取幀不列入此判定。

工作區與 VM 建置來源共 67 檔 SHA-256 一致；另保存三個執行檔 SHA-256。
來源以 `27bb31a69b094c44037b1a602e8a66540918e47e` 為基底，加上目前未提交修改。
所有結果、設定、log、IQ、CTest 與 hash manifest 位於：

```text
D:\SDR\OpenISAC_Different_Ver\analysis_0910\internal_clock_sync\
```

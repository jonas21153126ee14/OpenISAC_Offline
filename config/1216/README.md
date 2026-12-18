# 1216 實機測試

BS、UE 均使用支援 dc_guard_bins_per_side 的版本，成對載入同目錄 YAML。

UE 啟用 `downlink.timed_tdd_rx`。首次同步或失鎖重搜時連續 RX，鎖定後依 N310 時間戳只在 DL 開啟定長 RX。Guard 和 UL 停止串流。UE 的整幀 IQ 錄製在未取樣區段填零，`active_window_sample_count` 記錄有效 DL 樣本數。

## 00 使用 120 kHz SCS
122.88 MS/s，FFT 1024，固定 CP 73 samples，14 symbols 每 slot，112 symbols 約 0.99987 ms。此為 NR 時序近似。100 MHz 通道採 792 個子載波（66 RB 等量），DC8 再扣除 16 個。保留自訂導頻與 TDD 結構。每段 DL 取 120 筆感測資料。舊版 VMware 測試結果不適用。

## 校正初值（samples）
1216 預設使用 TMYTEK 設備，感測路徑經 UD Box IF。以下為推薦初值，待實機校準。

|路徑或設備|設定欄位|初值|
|---|---|---:|
|N310 → UD Box IF → N310|BS sensing.rx_channels[0].alignment|204|
|N310 → N310 直連|BS sensing.rx_channels[0].alignment|85|
|TMYTEK BS|uplink.bs_dl_ul_timing_diff|310|
|TMYTEK UE|uplink.ue_timing_advance|63|

## 通訊 CSI 有效期
BS 從送出下行探測幀起算，時間和幀數任一超限即過期。00、01、02_1 使用 2 秒及 512 幀，02_2 使用 4 秒及 64 幀。

## 00_Guard_Time
固定 DC0、DL 與 UL 有效區各 1680 symbols。雙向 Guard 由 15 至 2 ms，每次減 1 ms，取符合切換時限且最接近目標的 14-symbol 整數倍。全組 BS、UE 均使用 sensing.symbol_stride=14、symbol_offset=3，避開 CFO 訓練符號 2。固定負載，各跑 3 次。同步穩定、無切換逾時或 late TX、CSI 回報及 plan 生效均正常才算通過。取三次都通過的最短組，全失敗則暫停量測。

BS 預留 1 ms TX lead，UE 暖機 1 ms。為符合程式檢查，短組同步縮短 BBox timeout，2–4 ms 組也縮短 settle。2 ms 組沒有額外 settle，僅測極限。結果代表整組設定，逾時時需區分橋接延遲與 Guard 不足。

|目錄|實際 ms|雙向 Guard symbols|symbol_count|num_symbols|timeout ms|BS / UE settle ms|
|---|---:|---:|---:|---:|---:|---:|
|G15ms|14.9980|1680|3360|6720|10|2 / 3|
|G14ms|13.9982|1568|3248|6496|9|2 / 3|
|G13ms|12.9983|1456|3136|6272|8|2 / 3|
|G12ms|11.9984|1344|3024|6048|7|2 / 3|
|G11ms|10.9986|1232|2912|5824|6|2 / 3|
|G10ms|9.9987|1120|2800|5600|5|2 / 3|
|G09ms|8.9988|1008|2688|5376|4|2 / 3|
|G08ms|7.9990|896|2576|5152|3|2 / 3|
|G07ms|6.9991|784|2464|4928|2|2 / 3|
|G06ms|5.9992|672|2352|4704|1|2 / 3|
|G05ms|5.1243|574|2254|4508|1|2 / 3|
|G04ms|4.1245|462|2142|4284|1|2 / 2|
|G03ms|3.1246|350|2030|4060|1|1 / 1|
|G02ms|2.1247|238|1918|3836|1|0 / 0|

## 01_DC_Null
01 與 02 的 BS、UE 採用 1209 波形設定，125 MS/s、FFT 1250、CP 128、SCS 100 kHz。DL 有效區 1360 symbols、UL 有效區 1365 symbols，雙向 Guard 各 635 symbols（7.00024 ms），每幀 3995 symbols（17 的整數倍，感測取樣跨幀維持相同相位以避開 CFO 訓練符號）。BBox 指令逾時 2 ms，BS／UE 切換後等待 2／3 ms。BS、UE 的 TX、RX（含 BS 感測 RX）設定增益皆為 50 dB。

固定中心頻率，以 `DC0_10ms` 對照 `DC8`（空 −8 至 +8）。兩組雙向 Guard 各 907 symbols（9.998768 ms），每幀 4539 symbols，UE 均關閉 `independent_clock_tracking`。比較中心附近有效子載波 CSI、封包成功率與 plan 生效狀態。DC8 功能正常且通訊未劣化才採用，否則使用通過測試的 DC0。

Guard 對照使用 `DC0_7ms` 至 `DC0_15ms`，名目間隔 1 ms。DL 固定 1360 symbols、UL 固定 1365 symbols，雙向 Guard 取最接近目標且讓整幀為 17 的倍數的值。UE 均關閉 `independent_clock_tracking`，BBox 指令逾時均為 2 ms。

|設定|單向 Guard symbols|單向 Guard（ms）|
|---|---:|---:|
|`DC0_7ms`|635|7.000240|
|`DC0_8ms`|720|7.937280|
|`DC0_9ms`|822|9.061728|
|`DC0_10ms`|907|9.998768|
|`DC0_11ms`|992|10.935808|
|`DC0_12ms`|1094|12.060256|
|`DC0_13ms`|1179|12.997296|
|`DC0_14ms`|1264|13.934336|
|`DC0_15ms`|1366|15.058784|

## 正式量測
兩端 dc_guard_bins_per_side 同步設成 01 選定值（預填 8）。先確認各模式運作，再收正式資料。

- 02_1_One_Shot 確認首次 plan 生效後維持固定。
- 02_2_Realtime 確認多次 CSI 回報與 plan 更新成功。

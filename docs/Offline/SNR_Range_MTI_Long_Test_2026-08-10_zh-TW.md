# SNR／目標距離／MTI 九組長錄製測試報告（2026-08-10）

## 1. 測試目的

本測試驗證下列項目可同時成立：

- 每組保存 340 個通訊 frame，DL 與 UL 的 `matched_frames` 都至少 300；
- 40、20、18 dB 三種雙向通訊 SNR 與 50、150、300 m 三種移動目標距離；
- BS-first、UE-first，以及 1、5、10 秒程序啟動差；
- 通訊 BER／SER／EVM 隨雜訊提高而合理退化；
- BS monostatic 與 UE bistatic 都輸出 MTI ON／OFF RD 結果；
- 單站與雙站通道都有 120 m、0 m/s 靜止反射體，可量測 MTI 靜止帶抑制；
- Recorder 沒有 queue drop、writer failure 或未提交 frame。

最終原始資料與分析結果保存在：

```text
~/workarea/OpenISAC_Offline/build-release/data/snr_range_mti_sweep_20260810
```

目錄內的 `snr_range_mti_summary.md`、`.csv` 與 `.json` 是由
`scripts/summarize_snr_range_mti_sweep.py` 產生的可追溯統整結果。

## 2. 最終測試設定

| 項目 | 設定 |
| --- | --- |
| 通訊錄製上限 | 每個通訊 role 340 frames |
| matched 驗收 | DL ≥ 300 且 UL ≥ 300 |
| Payload 送流 | 20 秒，避免錄製尾端成為無 payload 空 frame |
| Queue | 404 frames（錄製上限 + 64） |
| 移動目標 | 50／150／300 m，速度 5 m/s |
| 靜止目標 | 120 m，0 m/s；monostatic 與 bistatic 各一個 |
| RD 分析視窗 | Range 0–500 m；velocity −40–40 m/s |
| SNR | 40／20／18 dB |
| AWGN | −70／−50／−48 dBFS；依 −30 dB communication direct tap 計算 |
| MTI 輸出 | 同一份 pre/post-MTI channel 的 ON／OFF PNG、MP4、JSON、CSV |

`target_snr_db` 精確控制 DL 與 sensing；UL 不做會破壞 TDD zero padding 的逐 chunk 正規化，因此
測試腳本另外使用 `noise_power_dbfs = -30 - SNR`，讓 UL direct tap 對 AWGN 也得到近似相同 SNR。

## 3. 九組結果

`BER` 為 coded BER；`MTI dB` 為 MTI OFF 相對 ON 的零速度帶中位功率差。`Pd on/off` 依序為
MTI ON 移動目標與 MTI OFF 全部目標的 detection probability。

| Scenario | SNR | Target m | Start | DL matched | UL matched | DL BER | UL BER | DL EVM dB | UL EVM dB | BS MTI dB | UE MTI dB | BS Pd on/off | UE Pd on/off | Drops | Health C/S |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| snr18_range050 | 18 | 50 | bs-first / 1s | 339 | 336 | 0.000000 | 0.046645 | -15.92 | -5.86 | 44.81 | 35.71 | 1.00/1.00 | 0.54/0.71 | 0 | yes/yes |
| snr18_range150 | 18 | 150 | ue-first / 5s | 339 | 337 | 0.000000 | 0.046999 | -15.93 | -5.85 | 44.56 | 35.42 | 1.00/1.00 | 1.00/1.00 | 0 | yes/yes |
| snr18_range300 | 18 | 300 | bs-first / 10s | 339 | 334 | 0.000000 | 0.048021 | -15.92 | -5.81 | 44.73 | 35.33 | 1.00/1.00 | 0.94/1.00 | 0 | yes/yes |
| snr20_range050 | 20 | 50 | ue-first / 1s | 338 | 339 | 0.000000 | 0.017329 | -17.87 | -7.42 | 45.59 | 35.60 | 1.00/1.00 | 0.57/0.71 | 0 | yes/yes |
| snr20_range150 | 20 | 150 | bs-first / 5s | 339 | 339 | 0.000000 | 0.017140 | -17.88 | -7.43 | 45.64 | 36.15 | 1.00/1.00 | 1.00/1.00 | 0 | yes/yes |
| snr20_range300 | 20 | 300 | ue-first / 10s | 339 | 339 | 0.000000 | 0.017042 | -17.88 | -7.44 | 45.42 | 35.84 | 1.00/1.00 | 1.00/1.00 | 0 | yes/yes |
| snr40_range050 | 40 | 50 | bs-first / 1s | 339 | 339 | 0.000000 | 0.000000 | -37.73 | -26.29 | 47.71 | 36.36 | 1.00/1.00 | 0.56/0.70 | 0 | yes/yes |
| snr40_range150 | 40 | 150 | ue-first / 5s | 339 | 339 | 0.000000 | 0.000000 | -37.73 | -26.32 | 47.70 | 34.96 | 1.00/1.00 | 1.00/1.00 | 0 | yes/yes |
| snr40_range300 | 40 | 300 | bs-first / 10s | 339 | 339 | 0.000000 | 0.000000 | -37.72 | -26.29 | 47.71 | 36.87 | 1.00/1.00 | 1.00/1.00 | 0 | yes/yes |

驗收摘要：九組全部通過；最低 DL matched 為 338，最低 UL matched 為 334，總 drop/failure 為 0。

## 4. 結果解讀

- 40 dB 時雙向 coded BER 都為 0；20 dB 時 UL coded BER 約 1.7%；18 dB 時約 4.7–4.8%。
  EVM 同時由約 −26.3 dB 退化到約 −5.8 dB，證明提高雜訊確實反映在通訊指標上。
- 18 dB 三組 UL SER 約 9.2%，仍低於正常 profile 的 10% 上限，且 matched 為 334–337。
- MTI 對 BS 靜止帶的中位抑制約 44.6–47.7 dB，對 UE 約 35.0–36.9 dB；BS 的平均 CFAR
  detections 通常由 MTI OFF 的 3 個降為 MTI ON 的 2 個，對應移除 120 m 靜止反射體。
- 50 m bistatic 目標接近短距離 CFAR／LOS reference 邊界，因此 UE Pd 低於 150／300 m，但所有
  scenario 的 sensing health 仍通過；這是測距幾何與解析度的可觀察效果，不是 recorder drop。

## 5. 封存的非合格／舊基準資料

下列資料沒有刪除，均保留在 `build-release/data/archive/`：

- `snr_range_sweep_20260809`：先前短 frame 基準；
- `snr_range_mti_sweep_20260810_failed_payload4s`：送流只有 4 秒，DL matched 191；
- `snr_range_mti_sweep_20260810_partial_dl_only_snr`：SNR 只精確控制 DL/sensing 的部分 sweep；
- `snr10_range050_failed_ul_matched0`：10 dB 失效壓力點，DL matched 339、UL matched 0。

10 dB 資料證明驗收機制會拒絕無法解碼 packet header 的 UL，而不會使用 frame 時間或資料夾順序
偽造 matched。它適合研究接收失效點，但不列入「每組 matched ≥ 300」的九組合格結果。

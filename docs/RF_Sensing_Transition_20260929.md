# VMware RF 感測下降區間與四組比較

本次先用實際 BS／ChannelSimulator／UE 找出弱目標偵測率的轉折，再做獨立種子的四組比較。
**已完成 240 次正式錄製、24,000 個完整 CPI；所有 runtime audit 與 8 組獨立誤警率驗證通過。**
本次清楚量到新增星座的效益，6 bits 特別明顯；功率配置的效益較小且依條件而異。

## 正式比較結果

下表為弱目標（delay=20、低於強目標 20 dB）的 10 個種子平均；每種子 100 CPI。
RMSE 僅計已偵測目標，必須連同漏檢率閱讀。

| 最低調變率／感測 SNR | 組別 | Pd | 漏檢率 | 條件測距 RMSE (m) | RF 輸出 SNR (dB) |
|---|---|---:|---:|---:|---:|
| 4 bits／−20 dB | A | 44.4% | 55.6% | 0.505 | 7.872 |
| 4 bits／−20 dB | B | 48.2% | 51.8% | 0.618 | 7.750 |
| 4 bits／−20 dB | C | 55.2% | 44.8% | 0.550 | 8.241 |
| 4 bits／−20 dB | D | 53.5% | 46.5% | 0.269 | 8.304 |
| 6 bits／−17.5 dB | A | 49.6% | 50.4% | 0.345 | 8.256 |
| 6 bits／−17.5 dB | B | 56.0% | 44.0% | 0.514 | 8.398 |
| 6 bits／−17.5 dB | C | 85.7% | 14.3% | 0.000 | 10.441 |
| 6 bits／−17.5 dB | D | 88.1% | 11.9% | 0.425 | 10.437 |

配對差異及逐比較 95% 信賴區間如下；Pd 差異單位為百分點。

| 條件 | 比較 | Pd 差異 [95% CI] | RF 輸出 SNR 差異 dB [95% CI] |
|---|---|---:|---:|
| 4 bits／−20 dB | B−A | +3.8 [0.0, 7.7] | −0.122 [−0.571, 0.286] |
| 4 bits／−20 dB | C−A | +10.8 [6.6, 15.8] | +0.369 [−0.082, 0.831] |
| 4 bits／−20 dB | D−A | +9.1 [5.8, 12.6] | +0.433 [0.011, 0.846] |
| 6 bits／−17.5 dB | B−A | +6.4 [1.0, 11.4] | +0.142 [−0.362, 0.607] |
| 6 bits／−17.5 dB | C−A | +36.1 [33.1, 39.7] | +2.185 [1.712, 2.549] |
| 6 bits／−17.5 dB | D−A | +38.5 [35.5, 42.3] | +2.182 [1.689, 2.759] |

- 新增星座：C−A 的 Pd 在兩個轉折點均改善；6 bits 的 RF 輸出 SNR 也明確改善。
  C／D 開放全部 16 種，本次凍結解實際選到：4 bits 為 QPSK／A-64APSK 各 512 個 subcarriers，
  6 bits 為 1024 個 A-64APSK。因此本次新增星座效益對應實際被選中的 A-64APSK。
- 功率配置：B−A 在 6 bits 的 Pd 改善，但兩個條件的 RF 輸出 SNR CI 均包含零；
  4 bits 的 Pd CI 下界為零，不能判為顯著改善。
- D−C 的 Pd 差異為 4 bits −1.7 [−5.5, 2.4]、6 bits +2.4 [−0.6, 6.0] 百分點，均未達顯著。
  6 bits 的 D−C 條件 RMSE 差異為 +0.425 [0.154, 0.726] m；兩組漏檢率亦不同，D 並非全面優於 C。
- 強目標在全部條件 Pd=100%、RMSE=0，已飽和。整數 sample 真值的零 RMSE 不代表物理解析度改變。

## 驗證與資料

- 每 cell 目標 Pfa=0.001；獨立驗證的實際值介於 0.000890～0.001189，8 組 CI 皆涵蓋目標。
- 正式批次共 360,000／360,000 byte-exact 封包正確，PER=0，沒有重複或非預期輸出。
  goodput 為 0.187～0.198 Mbps，受本次每 10 ms 注入 256 bytes 的流量限制，容量上限未測。
- 實際平均數位 TX 功率均約 0.0025；所有正式批次使用同一 QPSK 校準與同一組 binary hashes。
  BS／UE affinity 在所有正式批次一致，保留 CPU 0／1。
- 15 項 Python 測試、原生 SensingExperimentUnit 與 BS／UE／ChannelSimulator 建置通過。
- 已修正 bootstrap CI 的浮點零邊界：原 4 bits B−A 的下界約 5.6e−18，應視為零。
  此修正只重新分析原資料；原始量測快照保持不變，分析版本另存 `analysis/analysis_version.json`。

本機證據：`build_codex/sensing_experiment/transition_20260929/`。
`analysis/` 含逐種子量測、檢測門檻、配對 CI 與獨立的最佳化器預測；`verification.json`
記錄整體核對；`export_sha256.json` 記錄匯出檔案雜湊。`runs/` 保留 RF profiles、logs、
設定、audit 與封包真值；完整錄製陣列仍在下述 Linux 原始目錄。
`prepared/source/` 為量測時的來源快照，`analysis_source/` 為修正後的分析程式。

## 探索曲線

資料符號探索已完成，每點一個獨立探索種子、100 CPI；以下仍是定位區間的初測：

| 感測輸入參考 SNR (dB) | A，4 bits 弱目標 Pd | A，6 bits 弱目標 Pd |
|---:|---:|---:|
| 0 | 100% | 100% |
| -10 | 100% | 100% |
| -15 | 97% | 88% |
| -17.5 | 90% | 62% |
| -20 | 41% | 16% |
| -22.5 | 23% | 6% |
| -25 | 3% | 6% |

正式比較預先固定為 4 bits／−20 dB、6 bits／−17.5 dB；使用全新校準、驗證及評估種子。
本機摘要：`build_codex/sensing_experiment/transition_20260929/`；
Linux 原始資料：`/home/jasmine/workarea/rf_transition_20260929/study_payload/`。

## 固定條件

- BS 單基地感測＋UE 下行，UL、ARQ、MTI 關閉；共同 CSI、凍結配置。
- 30.72 MS/s、FFT 1024、CP 128；每 CPI 100 個符號、symbol stride 20、symbol offset 3。
  取樣每 frame 的 3／23／43／63／83 資料符號；頻域既有 comb pilots 仍保留。
- 實際 TX RMS 0.05，配置平均／峰值功率限制 1／4；BS／UE 均採 auto affinity、reserved_physical_cores=2。
- 靜止雙目標延遲 8／20 samples，弱目標功率低 20 dB。
- A／B 可選原有七種星座，C／D 可選全部 16 種；A／C 均勻功率，B／D 最佳化。
- 感測輸入 SNR 以共同 QPSK 實際 TX IQ 功率校準。各組共用相同通道與感測雜訊功率。
- DL 參考 SNR 獨立固定 30 dB，以免 UE 失去同步干擾感測掃描；仍量測 byte-exact PER／goodput。
  `comm_noise_power_dbfs` 只改 DL 雜訊，不調整 TX、通道增益或逐區塊正規化接收波形。
  省略此設定時，程式保留既有的共用雜訊功率行為。

## 探測與統計

前期 offset 0 探索取到 symbol 0（第二同步符號）與 20／40／60／80（固定全頻導頻）。
4／6 bits 的 RF 雜訊功率幾乎相同，不能用來評估新增星座。`study_v4` 保留作診斷，
其中的轉折只屬固定參考符號結果。改用 offset 3 後須重新探測並另開正式比較。
`symbol_offset` 預設為 0，保留既有設定行為；本實驗 audit 強制檢查取樣不落在同步、
CFO training 或整列 pilot symbols。

1. A 組以探索種子 40000 的雙目標錄製、40001 的獨立無目標錄製找轉折；每點 100 CPI。
   這部分僅定位區間，不作正式改善結論。
2. 對各最低平均調變率 4／6，從弱目標 Pd 落在 0.1～0.9 的探測點，選最接近 0.5 的 SNR；
   同分取較低 SNR。A–D 使用同一個選定 SNR。選擇規則不使用任何 B–D 結果。
3. 每組／rate 使用 10 個校準種子、10 個驗證種子、10 個雙目標評估種子，每種子 100 CPI。
   種子分別為 10000～10009、20000～20009、0～9；共 240 次正式錄製。
4. 無目標校準每 cell Pfa=0.001，另用獨立驗證資料確認；檢測使用真值位置 ±2 bins 的門檻峰值。
   強／弱目標分開報告 Pd、漏檢率、條件測距 RMSE、RF 輸出 SNR。
5. RF 輸出 SNR 由目標 bin 量測功率扣除獨立驗證無目標錄製的平均功率估計；沒有代入無雜訊模型。
   無法得到正訊號功率時標示缺值。最佳化器的解析預測另存，不當作量測結果。
6. B−A、C−A、D−A、D−B、D−C 使用同一 seed 的差值，再以獨立 seed bootstrap 給出逐比較 95% CI。
   此 CI 以已固定的檢測門檻為條件；誤警率另包含校準及驗證種子的抽樣不確定性。

完整 CPI、符號索引／generation 連續、實際功率／配置、程序退出、錄製統計及事件均須通過。
初始化 epoch 對齊發生在第一個有效 CPI 前；測量期間的缺符號、reset、blank frame、queue loss
會判失敗。正常停止時取消尚未完成的傳送另記 `tx_cancelled_at_shutdown`；運作中的
`tx_partial_send` 仍判失敗。保留所有失敗試跑，不混入有效比較。

## 範圍

本次為凍結配置的強弱雙目標轉折比較。完整 0～30 dB／三場景矩陣、動態公告、N310、MF
尚未因此完成。goodput 來自每 10 ms 注入 256 bytes 的實際接收真值，不代表鏈路容量。

設定：`config/Sensing_Performance_RF/transition.yaml`。
執行／分析：`scripts/rf_sensing_transition.py`；圖表：`scripts/plot_rf_sensing_transition.py`。
Linux 原始目錄：`/home/jasmine/workarea/rf_transition_20260929/`。

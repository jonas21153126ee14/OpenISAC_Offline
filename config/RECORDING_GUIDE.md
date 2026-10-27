# 錄製規則與推薦設定

適用：BS 單站感測＋UE 下行通訊的離線通道重建、功率與星座比較。此文件是設定建議，不會自動修改 YAML 或啟動設備。

## 1. 先區分 frame 與 CPI

- `max_frames` 分別限制通訊 frame、回波 `paired_radio_frame`、感測 `sensing_batch` 等計數；不是所有資料共用的 CPI 上限。
- 本組設定每 frame 有 100 個 OFDM symbols；感測每隔 20 個 symbols 取一個，累積 100 個，因此 **1 CPI 跨 20 frames**。
- `qpsk_empty_cal01` 曾保存 400 個 CPI 結果，但 TX／回波原始資料各只錄 400 frames。加上邊界錯開，完整原始覆蓋僅 CPI 3～20，共 18 個；錄製丟棄與寫入失敗均為 0。
- 達到 `max_frames` 不代表 RF 或其他紀錄類型已停止。不要等待感測結果數也達到相同上限。

## 2. 推薦數量與餘量

以下時間只適用於 **30.72 MS/s、FFT 1024、CP 128、100 symbols/frame、symbol_stride=20、100 symbols/CPI**。

| 用途 | 目標完整配對 CPI | 目標有效時間 | 加 50% 餘量的規劃範圍 | 所需原始 frames | 建議兩端 max_frames |
|---|---:|---:|---:|---:|---:|
| 短測／初步比較 | 32 | 2.4 秒 | 48 CPI／3.6 秒 | 960 | 1024 |
| 靜態正式一輪 | 64 | 4.8 秒 | 96 CPI／7.2 秒 | 1920 | 2048 |
| 動態探索一輪 | 128 | 9.6 秒 | 192 CPI／14.4 秒 | 3840 | 4096 |

這些是實務起點，不是統計最低樣本數或成功率保證。50% 餘量用於啟停邊界、起錄差與不完整區塊；不能修復中途遺失的樣本。

動態需涵蓋完整移動過程，同一路徑建議獨立錄製 3 次；動作超過目標有效時間就延長。不同次錄製分開分析，不拼接成連續 CPI。

更換取樣率、FFT、CP、symbol_stride 或感測符號數時重新換算：

```text
T_symbol = (FFT + CP) / sample_rate
T_frame  = num_symbols × T_symbol
T_CPI    ≈ sensing_symbol_num × symbol_stride × T_symbol
本組：T_frame = 3.75 ms；T_CPI ≈ 75 ms
```

時間是名義值；實際覆蓋以 `selected_symbol_indices`、frame 身分及時間戳確認。

## 3. BS／UE 共用錄製設定

將下列欄位合併進既有 `offline_recorder`，不要刪掉原本的 `output_dir`、`dataset_id`、`node_id` 等欄位。每次用新的 run 名稱與資料夾。

```yaml
offline_recorder:
  enable: true
  profile: isac_full
  start_trigger: first_payload
  start_frame: 0
  max_frames: 2048          # 靜態 64 CPI；短測 1024；動態 128 CPI 用 4096
  frame_stride: 1
  queue_capacity_frames: 512
  drop_policy: stop_recording
  save_raw_iq: true
  save_grid: true
  save_bits: true
  save_channel: true
  save_llr: true
  save_rd: true
  yaml_snapshots: [BS.yaml, UE.yaml, capture_manifest.json]
```

兩端使用一致的 BS／UE YAML 快照與 `capture_manifest.json`；保留原有其他來源快照項目。manifest 記錄場景、版本與實際設備條件。

維持既有 RF／OFDM 基準，不照抄其他場景的 gain、alignment 或 clock 設定。比較錄製間固定平均 TX RMS、增益、頻率、天線位置及波形；UE 關閉 AGC。BS 保留完整 RD 範圍與感測前／後 MTI 通道；初始比較維持 MTI 關閉。

### UE 補償前原始收流

- 目前同 frame 的等效通道／功率／星座分析，可使用既有對齊後 frame IQ；不需要為此強制增加補償前連續收流。但它不能完整重播同步、CFO／SRO 或遺失樣本。
- 若需要上述同步診斷，或要通過現行 `--require-analysis-ready` 完整輸入檢查，UE 必須設 `capture_rx_stream_raw_iq: true`。
- `rx_stream_max_batches` 是另一個預算，從實際收流開始計算，必須包含啟動等待、正式錄製與尾端。不要只按 4.8／9.6 秒配置，也不要把 batch 當成 CPI。
- 省空間模式未保存補償前收流時，不能宣稱通過目前完整 readiness 檢查；應分別報告錄製健康、通訊配對及共同 CPI 覆蓋。

## 4. 啟停與驗收規則

1. 先短錄確認同步、有效 payload、磁碟容量與持續寫入能力，再開始正式 run。
2. 啟動 UE、接著 BS，完成同步後送入資料。確認 UE 有效解碼且兩端開始錄製，才計算正式錄製範圍；程序啟動時間或 `Sync found` 不等於共同有效資料開始。
3. 按表中含餘量的規劃範圍正常停止並等待寫入完成；`max_frames` 是上限，不是自動停止計時器。若任一原始資料流提前達上限，就不能靠繼續累積感測結果補足原始覆蓋。
4. 錄後須同時確認：
   - Dataset 完整；`frames_dropped_queue_full`、`frames_not_submitted`、`writer_failures`、`events_dropped_queue_full` 均為 0。
   - 以 `packet_sequence`、可驗證的 payload 與時序配對 TX／UE，不按資料夾順序或 `min(TX,RX)` 配對。不得把 payload 不同的封包從 BER／PER 分母直接刪除。
   - 每個採用 CPI 的所有選中符號都有對應 TX／回波原始資料；聯合比較還需同時間點的 UE 配對資料。
   - **共同完整 CPI 數達到目標**。不能以感測 batch 總數、零丟棄或通過健康檢查代替此條件。

`check_recording.py --require-analysis-ready` 的 `raw_covered_cpis` 目前檢查 TX／回波覆蓋，且只要求至少一個；仍須另核對目標數量及同時間 UE 覆蓋。錄製有遺失或 reset 時，保留原因與時間範圍，不跨缺口拼接 CPI。

## 5. 控制資料量與分析範圍

- 優先錄較少但完整的區段；不為湊 400 CPI 一次錄巨大資料。不要用增大 `frame_stride` 或刪除 IQ 來省空間而破壞重建覆蓋。
- 轉移用無損壓縮並核對 SHA-256；未確認可完整還原前保留原始資料。壓縮 Dataset 使用支援的 loader，或先還原再交給直接讀 NumPy／binary 的程式。
- 原始 IQ 重建一次，後續算法共用通道／雜訊快取，分批分析。
- 通訊可逐 frame 分析；距離–都卜勒感測需保留時序與相干處理區間。動態資料須另外驗證模型，不能沿用靜態驗證結論。

依據：`src/offline/RecorderManager.cpp`、`scripts/recording_contract.py`、`scripts/preflight_recording.py`、`scripts/check_recording.py`，以及 `config/1014/QPSK_empty_cal01/BS.yaml`／`UE.yaml`。本指南未修改既有 YAML，未執行硬體錄製。

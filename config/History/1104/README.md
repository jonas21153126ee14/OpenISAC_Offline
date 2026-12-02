# 1104 實驗設定

三個主資料夾；每個實際執行組都有成對的 `BS.yaml`、`UE.yaml`。

| 資料夾 | 用途 | 配置 |
| --- | --- | --- |
| `01_Pilot_Channel` | 純 Pilot 取得通訊與單站感測通道 | 零 payload、已知 ZC／BPSK 導頻、RF 感測；關閉 Uplink／最佳化 |
| `02_Constellation_Comparison` | 9 種新型 APSK 對照同階 QAM，共 11 組 | 固定星座、等功率、MF 感測；關閉 Uplink／最佳化 |
| `03_DL_CSI` | UE 回報 DL CSI，BS 動態選星座與功率 | 沿用 `../UplinkTest/downlink_feedback`，僅更換錄製路徑與 ID |

## 1. Pilot 通道錄製

- `resource_preview.data_resource_blocks` 將 symbol 0 與 symbols 3–99 的可用 RE 設為 `sensing_pilot`，沒有 payload RE，也沒有隨機 QPSK 資料。只保留唯一主同步 symbol 1，避免重複同步的單一 symbol 歧義；CFO 訓練 symbol 2、16 個 comb pilots 與 BPSK mid-frame pilots `[20,40,60,80]` 保留。
- `dc_null_active_subcarriers: 896` 空出 DC 與頻帶邊緣，避免獨立取樣時鐘重取樣造成的邊緣失真；16 個 comb pilots 已移入有效頻帶。取樣率仍為 30.72 MS/s，有效頻寬約 26.88 MHz。只在這 896 個子載波取得通道，128 個 null bins 不能當成實測為零的通道；第 2 組現已使用相同有效頻帶，第 3 組維持原設定。
- UE `desired_peak_pos: 64` 將 FFT 視窗放在 CP 中央附近，`clock_tracking_update_frames: 1` 每個有效估測更新時鐘補償，降低正反向取樣偏差在啟動期造成的視窗越界。
- 其餘 RE 使用 ZC root 31；comb pilots 使用 sync root 29。Symbol 4 的 880 個非 comb RE 加上五重複 BPSK 識別標記（64-bit session、64-bit frame ID、CRC-32），以 symbol 3 為參考解碼，不承載使用者 payload。BS 使用 RF（`Y/X`），`symbol_stride: 20`、`symbol_offset: 3`，仍只取原本的導頻 symbols `3,23,43,63,83`，通訊 channel anchors 也不變。
- UE 從同步與 mid-frame pilots 保存通訊 channel anchors、grid、IQ，另保存時鐘補償前 raw stream；BS 保存 TX／回波配對、感測通道與 RD。沒有資料 bits／LLR，兩項保存均關閉。
- `start_trigger: immediate`，不需要 UDP sender，也不要求同時啟動。建議先 UE 再 BS；UE 正常通道錄製需先取得同步。`isac_full`、`frame_stride: 1`、`max_frames: 0` 表示正常錄製持續到 Ctrl-C；佇列滿時停止錄製。UE 補償前 raw stream 上限加長為 80000 batches，該獨立上限仍須檢查是否涵蓋共同量測窗口。
- 保留數位 TX RMS `0.05`；純 Pilot 資料寫入 `./data/1104/pure_pilot_channel/`，使用新的 `1104_pure_pilot_channel_*_run01` dataset ID。
- 複製本組兩份 YAML 與 `capture_manifest.json`；manifest 的場景、距離及實測功率留待填寫。
- **必須重新編譯目前版本的 BS／UE** 才支援 `pilot_frame_id_enabled`，舊執行檔可能忽略新鍵。其他 1104 組別未啟用此功能。
- 量測完成後先停止 BS，待 UE 處理完最後訊號後再停止 UE，兩端皆等待 writer 完成。將兩端 Dataset 放在同一資料夾，執行 `python3 scripts/check_pilot_recording.py <資料夾> --output <報告.json>`。檢查器以訊號中的 session／frame ID 配對，驗證 CRC、通道重算及完整 CPI；不使用 PC 時間或跨裝置 `radio_time_ns`。沒有共同窗口、缺檔或識別失敗會判定失敗，不會硬配第 0 筆資料。無標記的 emergency fallback frame 會排除。

## 2. 新型星座比較

| 預設基準 | 新型星座子資料夾 | bits/data RE |
| --- | --- | --- |
| `16QAM` | `D-16APSK`、`E-16APSK`、`F-16APSK`、`D-16APSK-offset` | 4 |
| `64QAM` | `A-64APSK`、`B-64APSK`、`C-64APSK`、`B-64APSK-offset`、`C-64APSK-offset` | 6 |

各組 `default_power_linear: 1.0`、`experiment_tx_rms: 0.05`，固定完整 TX frame 的數位 RMS；同階比較共用 frame、頻率、增益、導頻與 MF 接收器。`ber_threshold` 僅為固定 plan metadata，沒有執行 BER 約束最佳化；等功率不代表 matched BER。實測比較需維持相同接線及場景條件。

22 份 BS／UE YAML 已統一採用 896 有效子載波、更新後的 16 comb pilots、唯一主同步；UE 使用 `desired_peak_pos: 64`、`clock_tracking_update_frames: 1`。11 種星座均通過實際 BS／UE／ChannelSimulator 測試（UE 先啟動、CFO 5 kHz、SRO 20 ppm），並完成未編碼 BER／SER、MF ISLR、OFDM 資料 symbol PAPR 比較。結果與模型／實際程式的區別見 [第 2 組驗證](02_Constellation_Comparison/VALIDATION.md)。

## 3. DL CSI

UE 經 TDD Uplink 回傳 DL 通道功率與雜訊估計；BS 使用 monostatic sensing CSI 與 DL feedback 求解，透過公告／ACK 套用配置。保留原設定 `experiment_tx_rms: 0.0`、MF、CSI 間隔 128 frames、BER 模型門檻 `1e-4`。事件與接線說明見 [UplinkTest](../UplinkTest/README.md)。

## 共用參數與使用

- N310／UHD、30.72 MS/s、3.5 GHz、FFT 1024、CP 128、100 symbols/frame；沿用 `internal/internal`、TX gain 0、RX gain 40。
- 第 1／2 組：BS TX ch0、感測 RX ch0/RX2，沿用 alignment 67。第 3 組：BS TX／UL RX ch0、感測 RX **ch1/RX2**，alignment **0 為待校正初值**。UE DL RX／UL TX 為 ch0。
- `192.168.20.2` 沿用原範本，兩端同址適用於各自獨立網段；依實際設備與校正修改。
- 兩端選同一組，在各自執行目錄放置 `BS.yaml`、`UE.yaml`；程式固定從目前目錄載入同名設定。Pilot 組另帶 manifest。
- 第 1 組啟動即錄製；第 2／3 組仍由 `first_payload` 觸發，須送入下行 payload。資料寫入 `./data/1104/<組別>/`。重錄請換執行目錄或更新兩端 dataset ID；達錄製上限不會停止 RF。

Pilot 組已完成 VMware 軟體錄製／配對及已知通道精度驗證，結果與適用頻帶見 [驗證報告](01_Pilot_Channel/VALIDATION.md)；尚未執行 N310 實測。

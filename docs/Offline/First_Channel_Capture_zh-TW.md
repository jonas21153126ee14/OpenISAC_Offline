# N310 通道錄製手冊

範圍：兩台 N310，BS 發射＋單基地感測，UE 只收下行。基準為固定 QPSK。
本專案只補錄製與資料完整性檢查；通道建模、A/B/C 比較由獨立分析軟體實作。

## 環境與接線

| 項目 | 錄製前確認 |
|---|---|
| 主機 | BS、UE 各一台 Linux PC，使用相同來源版本的 Release build；安裝與 Python 環境見[主要指南](../../Start_Guide_zh-TW.md)。VMware 必須另外通過實際串流測試。 |
| UHD 與網路 | Host UHD／N310 image 相容；每台使用專用 10GbE、正確 IP 與一致 MTU。兩台皆完成 probe、串流及 NIC 丟包檢查，見[硬體操作](../Implenment_Guide.md)。 |
| 儲存與 CPU | 錄到本機 SSD／NVMe，避免網路磁碟；兩端各自預檢容量，短錄確認寫速、queue 與 RAM 足夠，無 swap。CPU 使用適合本機的 auto affinity。 |
| BS 接線 | RF0 `TX/RX` 接 TX 天線，RF0 `RX2` 接回波 RX 天線；兩者均為 UHD channel 0。固定支架、極化、天線高度及收發隔離。 |
| UE 接線 | 使用 channel 0 的實際 RX antenna。現行 UE 會記錄 `rf.rx_antenna`，但沒有 YAML 選擇欄位；先用短錄及獨立 RF 測試確認端口，不能直接假定是 RX2。UE 不發射。 |
| RF 功率 | 同軸回環必須有衰減器；依實測 TX 功率、衰減與線損核對 RX 輸入低於設備限制並留餘量。從低功率開始，確認無飽和／削波；`tx_gain` 不是 dBm。換線前停止 TX。 |
| 暖機與場地 | 暖機至狀態穩定，記錄暖機時間、室溫；固定門窗、桌椅與金屬物位置，排除非實驗人員走動，保存場景照片及天線／目標座標。OTA 使用實驗場地允許的頻段與功率。 |

初次沿用目前基準：兩端 30.72 MS/s、FFT 1024、CP 128、100 symbols/frame，`master_clock_rate=122.88e6`；核對中心頻率、頻寬、pilot 與同步欄位一致。這也是目前 N310 preflight 的限制，勿直接套用離線模擬的其他取樣率。

時鐘統一設定於 `clock_time`：短錄可用兩端 `internal/internal`，保留 UE CFO/SRO 追蹤，並標記 `unsynchronized_internal_clocks`。跨設備時間／相位量測須共用 10 MHz＋PPS、設為 `external/external` 並驗證鎖定、時間對齊及 RF 相位校準；共用參考本身不保證 RF 相位一致。[Ettus N3xx 手冊](https://files.ettus.com/manual/page_usrp_n3xx.html)

BS 的 `alignment` 必須來自本次接線的延遲校準；不可把範本的 67 當成通用值。衰減直連校準完成後關閉 `enable_system_delay_estimation`，再錄正式回波。

## 場景與紀錄

每種場景使用新的 run ID，保持頻率、天線、TX 振幅／gain、固定 RX gain 及 UDP 負載一致：

| 場景 | 用途與標註 |
|---|---|
| 空場 | 移除指定目標，保留原場地雜波；分開保存校準用與驗證用錄製，供雜訊／固定 Pfa 評估。 |
| 靜止目標 | 固定目標材質、尺寸、距離及方位；先錄一個可確認的目標，再更換位置。 |
| 移動目標 | 標記路線、方向、起止時間與速度真值來源；同條路線重複錄製，與靜止資料分開。 |

在啟動前填妥 `capture_manifest.json` 的 `scene`、`target_distance_m`、`actual_rf_power_dbm`，並補上設備序號、實際端口、天線位置、衰減、時鐘與暖機紀錄。未知量填 `null`，不要以 gain 或 RD 峰代替實測值。另保存執行檔 SHA-256、build／UHD 版本及場景照片；產生器的 source snapshot 不等於執行檔版本證明。

## 產生與檢查設定

先編譯本次更新的 BS、UE。以下在專案根目錄執行，每次使用新的 run ID／資料夾：

```bash
python3 scripts/prepare_channel_capture.py \
  --output build/channel_capture_001 --run-id channel_capture_001 \
  --frames 512 --raw-batches 4096
python3 scripts/preflight_recording.py \
  build/channel_capture_001/BS.yaml build/channel_capture_001/UE.yaml \
  --launch-dir build/channel_capture_001 --require-analysis-ready
```

已有現場可用設定時，加上 `--bs-base <BS.yaml> --ue-base <UE.yaml>`。
產生器保留 RF、取樣率與同步參數；改為 QPSK、無上行、固定 UE gain、無 MTI，並開啟完整資料錄製。
確認設備位址、天線、RX/TX gain、alignment 適用於現場；產生器不負責 RF 校準。
現場修改完成後同步兩端完整資料夾，使兩邊保存相同的 BS／UE YAML 與 manifest，再各跑一次 preflight。
此流程要求 BS `backend_processing_enabled: true`、完整 runtime RD、所有必要 `save_*`、`frame_stride: 1` 及 `drop_policy: stop_recording`；不要只檢查 `profile: isac_full`。UE AGC、uplink、Power Control 及 MTI 保持關閉。

預設每個一般 role 最多 512 筆，UE 原始收流最多 4096 批。preflight 包含原始收流的容量估算；
以本次輸出的容量為準；兩台電腦都要在各自磁碟執行預檢。目前預檢以兩端合計估算，分機使用時較保守。
容量足夠不代表實際寫入速度足夠：先短錄並通過錄後檢查，再增加長度。

**512 筆不是 512 秒，也不是 60 秒。** 此 OFDM 設定每個無間隙 radio frame 為 3.75 ms；512 個連續 frame 約 1.92 秒。感測 CPI 與 UE raw batch 各自計數，實際共同窗口看時間戳。延長錄製須同時評估 `max_frames`、`rx_stream_max_batches`、啟動等待及磁碟寫速，不能只延長 UDP sender。

## 啟動與停止

將產生的完整資料夾放到兩台電腦，從該資料夾執行各自的 BS／UE，保留 stdout/stderr 日誌。
所有校準與暖機先在試錄完成，正式 run 使用新資料夾。以下是各自終端的 Bash 指令；先啟動 UE，接著立即啟動 BS，確認同步後開始送 payload，避免等待耗盡 UE raw 預算。硬體模式不啟動 ChannelSimulator。

```bash
# UE PC，從專案根目錄進入
cd build/channel_capture_001
set -o pipefail
../UE 2>&1 | tee ue.log
```

```bash
# BS PC，另一個終端，從專案根目錄進入
cd build/channel_capture_001
set -o pipefail
../BS 2>&1 | tee bs.log
```

```bash
# BS PC，第三個終端，從專案根目錄執行
python3 scripts/udp_sender.py --host 127.0.0.1 --port 50000 \
  --duration 10 --interval 0.001 --payload-bytes 256 \
  2>&1 | tee build/channel_capture_001/sender.log
```

上例是低負載短錄；若 YAML 改過輸入埠，同步修改 `--port`。10 秒僅為 sender 時間，不代表 Dataset 的共同窗口。記錄期間固定增益與設定，不手動補 DC／重新置中或旋轉原始 IQ。

`first_payload` 從首次 payload 活動啟動主要 role；最初解碼前的失敗不適合計入該窗口 PER。
補償前收流獨立從收到第一批樣本開始，避免成功解碼造成原始資料選擇偏差。
發現 underflow／overflow、時間戳斷裂、`err_beyond_cp`、重置、TX blank frame 或 queue／writer loss，保存日誌並結束該次錄製，修正後另開 run；看到 `NORMAL` 不代表驗收通過。
先停止 sender，再對 UE、BS 各按一次 Ctrl-C，等待正常退出與 writer flush；不要強制殺程序。Recorder 達到上限或 `stop_recording` 不代表 RF 已停止。

## Dataset 必備內容

| 來源 | 必要資料 |
|---|---|
| BS TX | 實際 TX IQ、IFFT 前 grid、resource mask、payload、資訊 bits、coded bits、packet_sequence、送出狀態 |
| UE RX | 補償後 IQ、等化前後 grid、通道估計與 anchor、LLR、解碼 payload 與 packet_sequence |
| UE 原始收流 | `ue_raw_stream_rx` 的補償前 IQ，以及每次 recv 的樣本數、硬體時間戳與錯誤 |
| BS 回波 | 配對 RX IQ／TX grid、air_frame_seq、完整 CPI 的 pre/post-MTI channel 與 runtime RD |
| 共同 | BS/UE YAML、來源程式壓縮檔、LDPC 矩陣、星座／封包定義、雜湊清單、events 與 recorder statistics |

`ue_downlink_rx/rx_raw_iq` 在獨立時鐘追蹤開啟時已完成 CFO/SRO 補償；
`ue_raw_stream_rx/rx_raw_iq` 才是軟體補償前的 radio backend 樣本，stage 為 `radio_rx_pre_clock_tracking`。
它仍是 UHD 輸出的複數基頻資料，不是 RF 波形或 ADC 內部原始位元。
原始收流未按 OFDM frame 切齊，不能直接套用既有 Replay.py；以 UE 本機 radio_time 與 chunk offset 對齊。
短 recv 本身不表示遺失；錯誤、時間戳斷點與缺樣需共同檢查。
4096 批預算用盡後收流停止，主要 role 不受影響；錄後檢查會拒絕缺少原始覆蓋的 UE frames。

## 錄後驗收

將 BS／UE Dataset 複製到同一 run 父資料夾，不覆寫原始檔案：

```bash
python3 scripts/check_recording.py build/channel_capture_001/recordings \
  --require-analysis-ready --output build/channel_capture_001/recording_check.json
```

必須同時 `health_ok=true` 與 `analysis_inputs.ready=true`。會檢查實際 artifacts、
寫檔／queue loss、設定一致、封包真值、補償前 IQ 覆蓋，以及至少一個可完整配對的原始 CPI。
兩端 Dataset 應為 `complete`，drop／writer failure／event loss 為零，硬體與同步日誌也須合格。通訊以 `packet_sequence` 配對並報告共同窗口與未配對數，不能以資料夾順序或 `min(TX,RX)` 代替。
各 role 的獨立預算可能產生邊界診斷資料；只在共同窗口分析，
`raw_covered_cpis` 才能用於從 TX/RX 原始資料重建，`cpis_outside_raw_window` 不計入該比較。
完整性通過不等於誤碼率／感測性能通過，也不代表 N310 已完成實測驗收。

保留完整 run 資料夾、兩端日誌與場景紀錄，複製後核對 SHA-256，再交給獨立分析專案。固定 Pfa 與測距誤差需要獨立空場和外部距離真值；以本次量測通道預測新功率配置，仍屬量測式模擬，不能當成新配置的 N310 實測。

# OpenISAC Offline 從零開始：安裝、同步錄製、分析與 Replay

本文件說明一條完整且可重複的流程：

```text
Ubuntu 環境與編譯
    -> ChannelSimulator、BS、UE
    -> 通訊與感測同一次錄製
    -> Dataset 完整性檢查
    -> 一鍵通訊分析／一鍵感測分析
    -> IQ／Grid Replay
    -> 將相同流程移到實體 USRP
```

以下命令預設從 repository root 開始：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline
export OPENISAC_ROOT="$PWD"
export OPENISAC_BUILD="$OPENISAC_ROOT/build-release"
```

## 1. 系統會記錄什麼

一次 `isac_full` Run 可同時記錄：

| 資料流 | Dataset role | 可做的分析 |
|---|---|---|
| BS 下行 TX | `bs_downlink_tx` | TX payload、bits、coded bits、QPSK、resource map、IQ |
| UE 下行 RX | `ue_downlink_rx` | RX IQ、pre／post-EQ grid、channel、LLR、Replay、星座圖 |
| UE 上行 TX | `ue_uplink_tx` | 上行 ground truth 與 TDD／FDD TX IQ |
| BS 上行 RX | `bs_uplink_rx` | 上行 RX grid、channel、LLR、Replay |
| BS 單基地感測 | `bs_monostatic_rx_ch<N>` | paired frame、pre-MTI channel、離線 RD／CFAR |
| UE 雙基地感測 | `ue_bistatic` | paired grid、pre-MTI channel、離線 RD／CFAR |

`communication_full` 與 `sensing_full` 仍可用於只錄一類資料；要在同一時段同時保存通訊與感測，使用 `isac_full`。

## 2. Ubuntu 從零安裝

建議 Ubuntu 24.04。先安裝系統套件：

```bash
sudo apt update
sudo apt install -y \
  build-essential ca-certificates cmake git pkg-config \
  python3 python3-venv python3-pip jq \
  libboost-dev libfftw3-dev libuhd-dev uhd-host \
  libyaml-cpp-dev nlohmann-json3-dev \
  libzmq3-dev cppzmq-dev libomp-dev

sudo uhd_images_downloader
```

取得程式：

```bash
git clone https://github.com/jonas21153126ee14/OpenISAC_Offline.git
cd OpenISAC_Offline
git submodule update --init --recursive
```

建立 Python 環境：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

每次開新 terminal，都要重新執行：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline
source .venv/bin/activate
```

### 2.1 安裝 AFF3CT

```bash
git clone --branch v4.1.2 --depth 1 \
  https://github.com/aff3ct/aff3ct.git /tmp/aff3ct
git -C /tmp/aff3ct submodule update --init --recursive

cmake -S /tmp/aff3ct -B /tmp/aff3ct/build \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=g++ \
  -DCMAKE_CXX_FLAGS="-funroll-loops -faligned-new" \
  -DCMAKE_INSTALL_PREFIX=/opt/aff3ct \
  -DAFF3CT_COMPILE_EXE=OFF \
  -DAFF3CT_COMPILE_SHARED_LIB=ON \
  -DSPU_STACKTRACE=OFF \
  -DSPU_STACKTRACE_SEGFAULT=OFF

cmake --build /tmp/aff3ct/build --parallel
sudo cmake --install /tmp/aff3ct/build
sudo ldconfig
```

## 3. CMake、編譯與基本測試

```bash
cd "$OPENISAC_ROOT"

cmake -S . -B build-release \
  -DCMAKE_BUILD_TYPE=Release \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DAFF3CT_ROOT=/opt/aff3ct

cmake --build build-release --parallel
ctest --test-dir build-release --output-on-failure
```

成功條件：

- configure、build 的 exit code 都是 `0`；
- `build-release/BS`、`build-release/UE`、`build-release/ChannelSimulator` 存在；
- CTest 顯示 `100% tests passed`。

## 4. 設定一次同步記錄通訊與感測

要同時記錄上下行通訊與感測，先使用 Duplex 模擬設定：

```bash
cp config/BS_Sim_Duplex.yaml build-release/BS.yaml
cp config/UE_Sim_Duplex.yaml build-release/UE.yaml
```

BS 與 UE 的 `simulation.session` 必須相同。確認 TDD／FDD、sample rate、FFT、CP 與
center frequency 在兩端一致。只做單向下行時才改用 `BS_Sim.yaml`／`UE_Sim.yaml`。

### 4.1 Recorder 設定

在 `build-release/BS.yaml` 新增下列頂層 `offline_recorder`；若檔案已有同名區塊，
就取代原區塊，不可保留兩份：

```yaml
offline_recorder:
  enable: true
  output_dir: ./data/run001
  dataset_id: run001_bs
  node_id: bs0
  profile: isac_full
  queue_capacity_frames: 128
  start_trigger: first_payload
  start_frame: 0
  max_frames: 100
  frame_stride: 10
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

在 `build-release/UE.yaml` 同樣新增／取代頂層區塊。使用相同的輸出父資料夾，
但 Dataset ID 與 node ID 不同：

```yaml
offline_recorder:
  enable: true
  output_dir: ./data/run001
  dataset_id: run001_ue
  node_id: ue0
  profile: isac_full
  queue_capacity_frames: 128
  start_trigger: first_payload
  start_frame: 0
  max_frames: 100
  frame_stride: 10
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

這組設定解決兩個常見問題：

- `isac_full` 同時啟用 communication 與 sensing hooks；
- `first_payload` 在真實通訊 payload 出現前保持 recorder armed=false，因此 ChannelSimulator、BS、UE 就算相差數十秒啟動，也不會先耗光 `max_frames`。

`start_trigger: first_payload` 必須搭配 `start_frame: 0`。不再需要把啟動秒數換算成 frame。

Recorder 收到下列任一事件就會自動 armed：

- BS 第一次取得下行 TX payload；
- UE 第一次取得上行 TX payload；
- UE 第一次成功解出下行 payload；
- BS 第一次成功解出上行 payload。

armed 後，通訊 frame、sensing paired frame、sensing batch 各自使用獨立的 `max_frames` 配額，不會互相吃掉名額。`events.jsonl` 會保存 `recording_armed` 事件。

### 4.2 參數建議

| 參數 | 起始建議 | 說明 |
|---|---:|---|
| `queue_capacity_frames` | 128 | SSD 較慢或 `isac_full` 多通道時可提高到 256；仍要檢查 drop |
| `start_trigger` | `first_payload` | 手動實驗最適合，不依啟動時間差猜測 |
| `start_frame` | 0 | `first_payload` 模式固定為 0 |
| `max_frames` | 100 | 每一類 capture stream 的上限；先做短 Run 驗證容量 |
| `frame_stride` | 10 | 每 10 個 eligible frame 取 1 個；瞬態研究改成 1 |

`isac_full` 的資料量很大。第一次先用 `max_frames: 20`；確認 `bytes_written`、寫入延遲與磁碟空間後再放大。不要在正式實驗直接使用 `max_frames: 0`。

## 5. 手動啟動 ChannelSimulator、BS、UE

所有程式都從 `build-release` 執行。下列啟動時間可以有很大差距；真正的錄製由第一個 payload 觸發。

### Terminal 1：ChannelSimulator

```bash
cd "$OPENISAC_BUILD"
export OPENISAC_ASSET_DIR="$OPENISAC_ROOT"
./ChannelSimulator BS.yaml
```

### Terminal 2：BS

ChannelSimulator 就緒後再開；晚 10 秒或 1 分鐘都可以。

```bash
cd "$OPENISAC_BUILD"
export OPENISAC_ASSET_DIR="$OPENISAC_ROOT"
./BS
```

### Terminal 3：UE

```bash
cd "$OPENISAC_BUILD"
export OPENISAC_ASSET_DIR="$OPENISAC_ROOT"
./UE
```

先等 UE 進入穩定 NORMAL／sync 狀態，再送 payload。這一步仍重要：自動 trigger 可以避免錄到暖機 idle frame，但不能代替 UE 的 radio synchronization。

### Terminal 4：下行 BS → UE

BS 的 UDP input 預設為 port `50000`：

```bash
cd "$OPENISAC_ROOT"
source .venv/bin/activate
python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 \
  --port 50000 \
  --duration 20 \
  --interval 0.020 \
  --payload-bytes 256
```

### Terminal 5：上行 UE → BS

確認 UE YAML 的 `network_input.udp_input_port`；Duplex 範例通常是 `50002`：

```bash
cd "$OPENISAC_ROOT"
source .venv/bin/activate
python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 \
  --port 50002 \
  --duration 20 \
  --interval 0.005 \
  --payload-bytes 256
```

若只做下行，UE 會在成功解出第一個下行 payload 後自動 armed；若只做上行，兩端也會由上行 TX／RX payload armed。要評估雙向通訊，兩個 sender 都要開。

### 5.1 正常停止

Sender 結束後依序：

1. 在 UE terminal 按一次 `Ctrl+C`；
2. 等 UE 完成 recorder 收尾；
3. 在 BS terminal 按一次 `Ctrl+C`；
4. 等 BS 完成 recorder 收尾；
5. 最後停止 ChannelSimulator。

只有 `stop()` 完成後才會產生 `recorder_stats.json`，並把 `dataset.json.status` 從 `recording` 改為 `complete` 或 `complete_with_drops`。不要直接關閉 terminal 或強制 kill。

## 6. 確認 Dataset 有效

```bash
cd "$OPENISAC_BUILD"

jq '.status, .profile, .start_trigger' data/run001/run001_bs/dataset.json
jq '.status, .profile, .start_trigger' data/run001/run001_ue/dataset.json

jq . data/run001/run001_bs/recorder_stats.json
jq . data/run001/run001_ue/recorder_stats.json

jq -r '.role' data/run001/run001_bs/index.jsonl | sort -u
jq -r '.role' data/run001/run001_ue/index.jsonl | sort -u

grep 'recording_armed' data/run001/run001_bs/events.jsonl
grep 'recording_armed' data/run001/run001_ue/events.jsonl
```

理想結果：

- status 是 `complete`；
- profile 是 `isac_full`；
- start trigger 是 `first_payload`；
- `frames_dropped_queue_full`、`writer_failures`、`events_dropped_queue_full` 都是 0；
- BS 至少有 `bs_downlink_tx`、`bs_uplink_rx` 與 `bs_monostatic_rx_ch<N>`；
- UE 至少有 `ue_downlink_rx`、`ue_uplink_tx` 與 `ue_bistatic`；
- sensing role 內有 `record_kind: sensing_batch` 與 `sensing_channel_pre_mti`。

`frames_rejected_filter` 很大通常是正常的：它包含 trigger 前、stride 略過與達到上限後的 frame。真正失敗要看 queue drop、writer failure、未提交 selection 與 Dataset status。

## 7. 一鍵輸出所有通訊效能分析

只需提供「包含 BS／UE Dataset 的實驗父資料夾」：

```bash
cd "$OPENISAC_ROOT"
source .venv/bin/activate

python3 -B scripts/analyze_communication_recording.py \
  "$OPENISAC_BUILD/data/run001"
```

若不帶路徑，程式會開啟資料夾選擇視窗：

```bash
python3 -B scripts/analyze_communication_recording.py
```

預設輸出到：

```text
data/run001/analysis/communication/
├── communication_report.json
├── communication_frame_metrics.csv
├── communication_receiver_metrics.csv
├── communication_replay.json
├── constellation_ue_downlink_rx.png
└── constellation_bs_uplink_rx.png
```

程式自動完成：

- Dataset validation、status、role／frame 數、artifact coverage；
- recorder queue drop、writer failure、gap 彙整；
- RX decoded payload goodput 與 LLR 有限值檢查；
- 每個可用 RX frame 的 IQ → Grid Replay 一致性檢查；
- 下行與上行星座圖；
- 可正確配對時的 information BER、coded BER、BLER、PER、SER、RMS EVM 與 EVM dB。

Ground-truth BER／BLER／PER／SER／EVM 只使用共同的 `air_frame_seq`。simulation
backend，或兩端明確使用共同 external／GPSDO time source 時，程式也會檢查
`radio_time_ns` 的固定偏移與 jitter，但這只用於時間軸診斷，不足以證明 packet／bit
identity。缺少可靠 identity 時，ground-truth 指標會是 `null`，同時另行輸出明確標示
的 decision-directed QPSK EVM／近似 SNR；程式不會單純用資料夾順序猜測。

大量資料不想畫圖時：

```bash
python3 -B scripts/analyze_communication_recording.py \
  "$OPENISAC_BUILD/data/run001" \
  --no-plots
```

## 8. 一鍵輸出所有感測效能分析

```bash
cd "$OPENISAC_ROOT"
source .venv/bin/activate

python3 -B scripts/analyze_sensing_recording.py \
  "$OPENISAC_BUILD/data/run001"
```

不帶路徑時同樣會開啟資料夾選擇視窗：

```bash
python3 -B scripts/analyze_sensing_recording.py
```

預設輸出到：

```text
data/run001/analysis/sensing/
├── sensing_report.json
├── sensing_frame_metrics.csv
├── sensing_targets.csv
└── rd_<dataset>_<role>_<frame>.png
```

程式會對所有 `sensing_channel_pre_mti` batch：

- 使用錄製時的 sample rate、carrier、FFT、CP、symbol stride、MTI 與 window 設定重算 RD；
- 輸出 range resolution、maximum range、velocity resolution／範圍；
- 輸出最強峰的 range、velocity、magnitude 與 peak-to-median；
- 執行 OS-CFAR 並列出所有 reported detections；
- 若 Dataset 有 runtime `rd_complex`，比較 runtime 與 offline RD 的 correlation／NMSE；
- 輸出可重現的 RD PNG。

預設最多畫 20 張圖，但 CSV／JSON 仍處理全部 batch。可調整：

```bash
python3 -B scripts/analyze_sensing_recording.py \
  "$OPENISAC_BUILD/data/run001" \
  --max-plots 100 \
  --cfar-alpha-db 16.99 \
  --cfar-min-power-db -80
```

`P_d`、`P_fa` 與 range／velocity RMSE 需要逐 frame target ground truth 或標註過的空場 mask。若 Dataset 沒有這些真值，程式會明確標為不可計算，不會把 CFAR hit 數冒充 detection probability。

## 9. Replay

通訊分析程式已自動對所有具備 RX IQ 與 RX grid 的 frame 做 Replay 比對。若要手動重放單一 role：

```bash
cd "$OPENISAC_ROOT"
source .venv/bin/activate

python3 -B scripts/replay_dataset.py \
  "$OPENISAC_BUILD/data/run001/run001_ue" \
  --node-id ue0 \
  --role ue_downlink_rx \
  --mode iq \
  --compare-recorded-grid
```

Grid 路徑：

```bash
python3 -B scripts/replay_dataset.py \
  "$OPENISAC_BUILD/data/run001/run001_ue" \
  --node-id ue0 \
  --role ue_downlink_rx \
  --mode grid
```

Replay 成功至少要滿足：

- Dataset status 是 `complete` 或 `complete_with_drops`；
- frame 依 role-local index 有序；
- IQ Replay 與錄製的 pre-EQ grid 在容差內 `allclose`；
- 所有輸出有限且 shape 正確。

感測的 Replay 是從 `sensing_channel_pre_mti` 重新執行 MTI、window、range IFFT 與 Doppler FFT；這已整合在感測分析程式中。

## 10. 實體 USRP

同一套 recorder、兩支分析程式與 Replay 不依賴模擬 backend，可以直接用於 USRP Dataset。差異只在 radio YAML 與硬體同步。

### 10.1 硬體前置檢查

```bash
uhd_find_devices
uhd_usrp_probe
```

RF 安全：

- 第一次同軸測試必須使用足夠衰減器；
- 不要把 TX port 無衰減直接接 RX port；
- 從低 TX gain 開始；
- OTA 測試先確認頻段、法規、天線與功率限制。

### 10.2 Clock 與時間

跨裝置 TX/RX 要做 ground-truth frame 配對，必須共享或可證明對齊的 reference／time source，例如 10 MHz + PPS 或支援的外部同步架構。僅僅把兩份 YAML 都寫成 `internal`，不代表兩台 USRP 的時間軸相同。

請確認：

- BS／UE 的 sample rate、FFT、CP、center frequency 一致；
- TDD／FDD 與 uplink window 一致；
- `clock_source`、`time_source` 與實際接線一致；
- 多通道 sensing 的 channel mapping、gain、alignment 正確；
- 先完成 system delay／phase calibration，再量 target range／velocity。

### 10.3 實體錄製步驟

1. 從 `config/BS_X310.yaml`／`UE_X310.yaml` 或 B210 範本建立硬體 YAML。
2. 保留硬體設定，只把 recorder 改成第 4.1 節的 `isac_full + first_payload`。
3. 先啟動 BS，再啟動 UE並等待同步。
4. 同步後才開始下行／上行 traffic；第一個 payload 會自動開始錄製。
5. 正常停止 UE、BS，確認兩端 status 與 recorder stats。
6. 對實驗父資料夾執行兩支分析程式。

實體環境中，`first_payload` 同樣消除手算 `start_frame` 的需求；但它不會修正 RF level、CFO、clock、PPS、天線延遲或校正問題。

## 11. 常見問題

### Dataset 一直是 `recording`

程式尚未正常執行 recorder stop。回到 UE／BS terminal 按一次 `Ctrl+C` 並等待收尾；被 kill 的 Run 不應當成成功資料。

### 沒有 `recorder_stats.json`

原因相同：final stats 只在正常停止時寫入。

### 有通訊 role，沒有 sensing batch

確認 profile 是 `isac_full`、BS `enable_sensing_rx`／`rx_channel_count`、UE `bi_enabled` 與 sensing pipeline 已啟用。感測分析需要 `sensing_channel_pre_mti`。

### 有 sensing pair，沒有 `sensing_channel_pre_mti`

paired frame 代表 TX/RX pairing 存在；pre-MTI batch 只有在累積到設定的 sensing symbol 數後才提交。延長 traffic／Run，並檢查 sensing queue 與 batch 設定。

### `frames_rejected_filter` 非常大

在 `first_payload` 模式下，trigger 前所有 considered frame 都會計入 rejected；stride 與上限也會增加此值。只要 committed frames 足夠且 drop／writer failure 是 0，通常不是錯誤。

### BER／EVM 是 `null`

代表 TX 與 RX 沒有共同的可靠 frame identity，或必要 artifact 不完整。先看 `communication_report.json` 的 `unavailable_reasons`。不要自行用第 N 個 TX frame 對第 N 個 RX frame。

### 同時錄製造成 drop

先減少 `max_frames`、提高 `frame_stride`、把 output 放到 SSD，再視記憶體提高 queue。`isac_full` 多通道資料量可能很大；不能只把 queue 無限制調高。

## 12. 本流程的成功定義

一次完整 Run 應同時滿足：

1. BS、UE、ChannelSimulator 或 USRP radio 正常運作；
2. UE 完成同步，雙向 payload 依實驗需求成功傳輸；
3. BS／UE Dataset 正常停止，status 不再是 `recording`；
4. 所有必要 communication 與 sensing roles 都有 committed frames；
5. recorder queue drop 與 writer failure 為 0；
6. 通訊分析與感測分析 exit code 為 0，JSON／CSV／PNG 可重現；
7. 無 ground truth 的指標被標示為 unavailable，而不是用未驗證假設補值；
8. 實體 USRP Run 另有 RF safety、clock synchronization 與 calibration 紀錄。

相關格式與設計文件：

- [Dataset 格式](Dataset_Format.md)
- [離線分析框架規格](Offline_Analysis_Framework_Specification.md)
- [Phase 1 通訊錄製](Phase1_Communication_Capture_ch.md)
- [Phase 2 感測錄製](Phase2_Sensing_Capture_zh-TW.md)
- [Phase 3 上行錄製](Phase3_Uplink_Capture_zh-TW.md)
- [Phase 4 Replay](Phase4_Replay_zh-TW.md)

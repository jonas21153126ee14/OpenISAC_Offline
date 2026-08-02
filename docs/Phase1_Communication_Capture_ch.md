# Phase 1：下行通訊錄製與離線指標

> 完成提交：`7af5d07`（Phase1 Complete）
>
> 前一階段：[Phase0_Dataset_IO_ch.md](Phase0_Dataset_IO_ch.md)
>
> 後續階段：[Phase2_Sensing_Capture_zh-TW.md](Phase2_Sensing_Capture_zh-TW.md)

Phase 1 將 Phase 0 的資料集 writer 接入 OpenISAC 執行期，錄製 BS 下行 TX
ground truth，以及 UE 下行 RX 各個 DSP 階段的資料。Radio／DSP thread 只負責
有界且不阻塞的提交，所有檔案寫入由 recorder writer thread 執行。

## 1. 實作範圍

Phase 1 包含：

- BS TX payload、information bits、coded bits、QPSK index、resource map、
  TX grid 與完整 TX IQ。
- UE aligned RX IQ、equalization 前後的 grid、channel anchors 與 LLR。
- Frame identity、OFDM／RF metadata、provenance 與 YAML snapshot SHA-256。
- Session manifest、node manifest、atomic frame transaction、index、events 與統計。
- `start_frame`、`max_frames`、`frame_stride`、profile 與丟棄策略。
- Python BER、BLER、PER、SER 與 EVM。
- Recorder 單元測試、跨語言互通與 ChannelSimulator 整合測試。

Phase 1 不包含感知配對錄製、距離－都卜勒、上行或 replay。

## 2. 執行期結構

```mermaid
flowchart LR
    subgraph BS["BS 程序"]
        ENC["Payload／LDPC／QPSK ground truth"] --> MOD["TX grid 與 TX IQ"]
        MOD --> TX["完整 timed TX"]
        TX --> BSR["bs_downlink_tx record"]
    end

    subgraph UE["UE 程序"]
        RX["Aligned RX IQ"] --> FFT["FFT／pre-EQ grid"]
        FFT --> CH["Channel anchors"]
        CH --> EQ["Post-EQ grid／LLR"]
        EQ --> ORD["Ordered collector"]
        ORD --> UER["ue_downlink_rx record"]
    end

    BSR --> Q["有界錄製佇列"]
    UER --> Q
    Q --> WR["Recorder writer thread"]
    WR --> DS["資料集 v1 transaction"]
```

BS 與 UE 是不同程序，各自擁有一個 `RecorderManager` 和一個 dataset root。
兩邊的 `local_capture_index` 是 node-local 序號，不可直接假設：

```text
bs.local_capture_index == ue.local_capture_index
```

### 2.1 主要檔案

| 路徑 | 責任 |
|---|---|
| `include/offline/RecorderConfig.hpp` | Recorder 設定、profile、丟棄策略與驗證 |
| `include/offline/RecorderTypes.hpp` | Identity、metadata、artifact、event 與 stats 型別 |
| `include/offline/CaptureQueue.hpp` | 固定容量、non-blocking SPSC queue |
| `include/offline/RecorderManager.hpp` | Recorder lifecycle、reserve、submit 與 event API |
| `src/offline/RecorderManager.cpp` | Writer thread、manifest、transaction、index 與統計 |
| `include/Common.hpp` | BS／UE YAML 的 `offline_recorder` 解析 |
| `src/BS.cpp` | BS TX ground truth、grid、IQ 與完整 TX 掛接點 |
| `src/UE.cpp` | UE raw IQ、pre／post-EQ、channel、LLR 與 ordered submission |
| `offline/BER.py` | BER、BLER、PER 與 provenance guard |
| `offline/SER.py` | SER 與 EVM |
| `offline/tests/validate_phase1_capture.py` | 實際 BS／UE capture 驗證器 |
| `offline/tests/run_phase1_sim_capture.bash` | 建立設定、啟動程序、正常收尾並呼叫驗證器的一鍵整合測試 |
| `offline/tests/send_udp_payloads.py` | 可重現的 UDP payload 產生器 |

### 2.2 BS TX 資料

BS 會在 encode path 保存 payload、information bits、coded bits、QPSK indices
與 packet offset mapping；modulation path 保存 TX ground-truth grid、resource
map 和 TX IQ；最後只有完整 timed send 成功的 frame 才會以
`tx_send_complete: true` 提交。

`communication_full` 的意義是「完整保存已存在的通訊資料」，不會自動產生
payload。若沒有程式向 BS 的 UDP input 傳送資料，frame 只會有：

```text
tx_raw_iq
tx_symbol_grid
tx_resource_type
```

此時會缺少：

```text
tx_payload
tx_bits
tx_coded_bits
tx_qpsk_indices
```

嚴格 validator 會正確地判定這種無 payload frame 不合格。

### 2.3 UE DL RX 資料

UE 會保存：

- Aligned raw RX IQ。
- FFT 後、equalization 前的 `rx_symbol_grid`。
- Channel estimate 與 anchor symbol indices。
- Equalization 後的 `rx_equalized_grid`。
- `llr.npy` 或 `llr_i16.npy`。

`rx_symbol_grid` 的 provenance 必須是 `post_fft_pre_equalizer`，channel stage
必須是 `pre_equalizer`。

### 2.4 Atomic frame transaction

Writer thread 會先寫入暫存目錄：

```text
frame000000123.partial.writerNNNNNNNNN
```

所有 artifacts、設定快照與 `metadata.json` 完成後，才 rename 成：

```text
frame000000123
```

最後才 append `index.jsonl`。因此 loader 不會把半寫入 frame 當成有效資料。

## 3. 測試環境

以下命令以 VMware repository root 為例：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline
source .venv/bin/activate
```

若虛擬環境位於其他位置，請改用實際路徑。Python validator 需要 NumPy。

## 4. Core regression

```bash
cmake -S . -B build-phase1-core \
  -DOPENISAC_OFFLINE_CORE_ONLY=ON \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Debug

cmake --build build-phase1-core --parallel

python3 -B -m unittest \
  offline.tests.test_dataset_contract \
  offline.tests.test_dataset_loader \
  offline.tests.test_metrics

ctest --test-dir build-phase1-core \
  --output-on-failure \
  -R '^(OfflineWriterCppUnit|OfflineWriterPythonInterop|OfflineRecorderCppUnit|OfflineRecorderPythonInterop)$'
```

Phase 1 完成提交 `7af5d07` 的完整 CTest 預期是 `5/5`。目前 `main` 已加入
Phase 2，不使用測試名稱篩選時，CTest 數量會更多。

## 5. 完整 Ubuntu build

```bash
cmake -S . -B build-phase1 \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Debug

cmake --build build-phase1 --parallel --target \
  BS UE ChannelSimulator \
  OfflineWriterTests OfflineWriterFixture \
  OfflineRecorderTests OfflineRecorderFixture

ctest --test-dir build-phase1 \
  --output-on-failure \
  -R '^(OfflineWriterCppUnit|OfflineWriterPythonInterop|OfflineRecorderCppUnit|OfflineRecorderPythonInterop)$'
```

Release 前應以 `-DCMAKE_BUILD_TYPE=Release` 建立另一個 build directory，重做
相同的 build 與 CTest。

## 6. ChannelSimulator 整合測試

### 6.0 建議：一鍵驗收

從 repository root 執行；第一個參數可指向任何位置的既有 Linux build
directory，第二個參數必須是尚不存在的新輸出目錄：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline

bash offline/tests/run_phase1_sim_capture.bash \
  ./build-phase1 \
  /tmp/openisac-phase1-acceptance \
  6
```

腳本會從 repository 的 `config/` 產生本次 `BS.yaml`／`UE.yaml`，設定 500
個 frame 的暖機期與 10 個擷取 frame，依序啟動 ChannelSimulator、UE、BS，
確認 UDP port 已綁定後才啟動 sender，最後以正常訊號停止程序並執行
`validate_phase1_capture.py --expected-frames 10`。它也會設定
`OPENISAC_ASSET_DIR`，因此 build directory 不必位於 repository 之下。
腳本會先等待 BS 確實綁定 UDP port，再以 1 ms 間隔送出 payload；目前一個
OFDM frame 約 2.304 ms，若沿用手動範例的 10 ms 間隔，連續擷取的 frame
中自然會出現沒有 payload 的 idle frame，不能拿來做嚴格的 artifacts 驗收。

成功條件是腳本 exit code 為 `0`，且最後輸出同時包含：

```json
{"bs": {"frames": 10, "payload_bytes": 10240}, "ue": {"frames": 10, "llrs": 123456}}
```

`payload_bytes` 與 `llrs` 的實際值可不同。輸出目錄不可重用；這是刻意的
保護，避免把新結果與舊 session 混在一起。以下 6.1～6.3 保留給需要觀察
各程序 log 或逐步除錯時使用。

### 6.1 準備設定

從 repository root 複製設定：

```bash
cp config/BS_Sim.yaml build-phase1/BS.yaml
cp config/UE_Sim.yaml build-phase1/UE.yaml
```

純 Phase 1 測試在 `build-phase1/BS.yaml` 使用：

```yaml
simulation:
  session: oisac_sim
  enable_comm_rx: true
  enable_sensing_rx: false
  enable_uplink: false
```

BS 與 UE 的 `simulation.session` 必須相同。

BS recorder：

```yaml
offline_recorder:
  enable: true
  output_dir: ./tmp/openisac-phase1
  dataset_id: phase1_bs_001
  node_id: bs0
  profile: communication_full
  queue_capacity_frames: 64
  start_frame: 500
  max_frames: 10
  frame_stride: 1
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

UE recorder：

```yaml
offline_recorder:
  enable: true
  output_dir: ./tmp/openisac-phase1
  dataset_id: phase1_ue_001
  node_id: ue0
  profile: communication_full
  queue_capacity_frames: 64
  start_frame: 500
  max_frames: 10
  frame_stride: 1
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

因三個程序都從 `build-phase1` 啟動，相對路徑：

```text
./tmp/openisac-phase1
```

實際會解析成：

```text
/home/jasmine/workarea/OpenISAC_Offline/build-phase1/tmp/openisac-phase1
```

每次重跑應更換 dataset ID，例如改成 `phase1_bs_002`、`phase1_ue_002`；
recorder 會拒絕覆寫既有 session。

`start_frame: 500` 讓 UDP、encode、modulation 與 UE synchronization 有暖機時間。
Release build 在 ChannelSimulator 中可能每秒處理數百個 frame；原先的 100 個
frame 暖機期可能在第一個 payload 完成編碼前就用完 recorder 額度，因此不可
把前幾個無 payload frame 選入整合驗收。

### 6.2 啟動程序

Terminal 1：先啟動 ChannelSimulator。

```bash
cd /home/jasmine/workarea/OpenISAC_Offline/build-phase1
./ChannelSimulator
```

Terminal 2：啟動 UE，讓接收端先等待訊號。

```bash
cd /home/jasmine/workarea/OpenISAC_Offline/build-phase1
./UE
```

Terminal 3：在啟動 BS 前，持續向 UDP port `50000` 提供 payload。

```bash
python3 - <<'PY'
import socket
import time

sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
payload = bytes(i % 256 for i in range(1024))

print("持續送往 127.0.0.1:50000；按 Ctrl+C 停止")
try:
    while True:
        sock.sendto(payload, ("127.0.0.1", 50000))
        time.sleep(0.001)
except KeyboardInterrupt:
    pass
finally:
    sock.close()
PY
```

Terminal 4：最後啟動 BS。

```bash
cd /home/jasmine/workarea/OpenISAC_Offline/build-phase1
./BS
```

等待 BS 與 UE 都錄滿 10 個 frame。正常停止順序：

1. `Ctrl+C` 停止 BS。
2. `Ctrl+C` 停止 UE。
3. 停止 UDP sender。
4. 最後停止 ChannelSimulator。

不要使用 `kill -9`，否則 recorder 無法排空佇列、寫入
`recorder_stats.json`，也無法把 `dataset.json` 改成最終狀態。

### 6.3 驗證資料

回到 repository root：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline

python3 -B offline/tests/validate_phase1_capture.py \
  ./build-phase1/tmp/openisac-phase1/phase1_bs_001 \
  ./build-phase1/tmp/openisac-phase1/phase1_ue_001 \
  --expected-frames 10
```

成功時會輸出類似：

```json
{
  "bs": {"frames": 10, "payload_bytes": 10240},
  "ue": {"frames": 10, "llrs": 123456}
}
```

實際 `payload_bytes` 與 `llrs` 數量依 waveform 設定而定，但兩邊的 `frames`
必須都是 10，且程式 exit code 必須是 `0`。

## 7. 輸出結構

```text
build-phase1/tmp/openisac-phase1/
├─ phase1_bs_001/
│  ├─ dataset.json
│  ├─ index.jsonl
│  ├─ events.jsonl
│  ├─ recorder_stats.json
│  └─ nodes/bs0/roles/bs_downlink_tx/frames/
└─ phase1_ue_001/
   ├─ dataset.json
   ├─ index.jsonl
   ├─ events.jsonl
   ├─ recorder_stats.json
   └─ nodes/ue0/roles/ue_downlink_rx/frames/
```

`communication_full` 的必要 artifacts：

| Role | 必要 artifacts |
|---|---|
| `bs_downlink_tx` | `tx_raw_iq`、`tx_symbol_grid`、`tx_resource_type`、`tx_payload`、`tx_bits`、`tx_coded_bits`、`tx_qpsk_indices` |
| `ue_downlink_rx` | `rx_raw_iq`、`rx_symbol_grid`、`rx_equalized_grid`、`channel_est`、`channel_anchor_symbols`、`llr` 或 `llr_i16` |

## 8. 成功定義

Phase 1 必須同時符合：

1. Debug 與 Release 都能編譯 BS、UE、ChannelSimulator 及 Offline 測試 targets。
2. Python unit tests 與 Phase 0／1 CTest 全部通過。
3. Validator exit code 為 `0`。
4. BS 只有 `bs0/bs_downlink_tx`，UE 只有 `ue0/ue_downlink_rx`。
5. BS `air_frame_seq` 嚴格遞增，所有 TX record 都是完整 send。
6. 兩個 `dataset.json` 都是 `status: complete`。
7. 兩個 `recorder_stats.json` 都符合：

   ```text
   frames_selected == frames_accepted == frames_committed == 10
   frames_not_submitted == 0
   frames_dropped_queue_full == 0
   writer_failures == 0
   events_dropped_queue_full == 0
   ```

8. 沒有殘留 `.partial.*` frame directory。

`frames_rejected_filter` 因暖機、stride 或達到 `max_frames` 而大於零是正常的。

## 9. 常見訊息與問題

| 訊息／現象 | 判讀 |
|---|---|
| `missing BS artifacts ['tx_bits', ...]` | BS 沒收到 UDP payload，或 sender 間隔大於 2.304 ms 而選到正常的 idle frame；嚴格驗收使用一鍵腳本的 1 ms 間隔 |
| `UDP recv intermediate buffer full` | Traffic generator 比 VM encoder 快；這不是 recorder queue drop。降低速率可消除警告，但若間隔超過一個 OFDM frame，便不能要求每個連續 capture 都含 payload |
| `TX Underflow` 只出現在 `Ctrl+C` 後 | 通常是停止時中斷正在傳送的 frame；已提交資料不受影響 |
| 正常運行期間持續 `TX Underflow` | 檢查 VM CPU、模擬器 backpressure 與程序啟動順序 |
| `session already exists` | 更換 dataset ID |
| `dataset.json` 停在 `recording` | 程序未正常結束；不要使用 `kill -9` |
| `complete_with_drops` | 查看 `recorder_stats.json` 與 `events.jsonl` |
| 找不到輸出 | 相對路徑以程序的 working directory 為基準，不是 repository root |

`plot_sensing_fast.py` 不讀取 Phase 1 dataset，它顯示的是 BS 經 ZMQ 送出的即時
感知資料。純 Phase 1 測試設定 `enable_sensing_rx: false` 時無法使用它是正常的，
而且它不是 Phase 1 驗收項目。

# Phase 1：下行通訊錄製與離線指標

> 完成提交：`7af5d07`（Phase1 Complete）
> 前一階段：[Phase0_Dataset_IO_ch.md](Phase0_Dataset_IO_ch.md)
> Dataset 規格：[Dataset_Format.md](Dataset_Format.md)

Phase 1 將 Phase 0 的 Dataset writer 接入 OpenISAC runtime，錄製 BS 下行 TX
ground truth 與 UE 下行 RX 的各 DSP stage。Radio／DSP thread 只做 bounded、
non-blocking submission，所有 filesystem I/O 都由 recorder writer thread 執行。

## 1. 範圍

Phase 1 包含：

- BS TX payload、information bits、coded bits、QPSK index、resource map、TX grid
  與完整 TX IQ。
- UE aligned RX IQ、pre-EQ grid、channel anchors、post-EQ grid 與 LLR。
- frame identity、OFDM／RF metadata、provenance 與 YAML snapshot SHA-256。
- session manifest、node manifest、atomic frame transaction、index、events 與統計。
- `start_frame`、`max_frames`、`frame_stride`、capture profile 與 drop policy。
- Python BER、BLER、PER、SER 與 EVM。
- recorder lifecycle、queue、C++／Python interop 及實際 simulator capture 驗證。

Phase 1 不包含 sensing paired capture、Range-Doppler、uplink 或 replay。相關 sensing
profile 名稱可以存在於設定型別中，但 sensing runtime hook 是 Phase 2 才完成。

## 2. Runtime 結構

```mermaid
flowchart LR
    subgraph BS["BS process"]
        ENC["Payload / LDPC / QPSK ground truth"] --> MOD["TX grid + TX IQ"]
        MOD --> TX["Timed TX completion"]
        TX --> BSR["CaptureRecord: bs_downlink_tx"]
    end

    subgraph UE["UE process"]
        RX["Aligned RX IQ"] --> FFT["FFT / pre-EQ grid"]
        FFT --> CH["Channel anchors"]
        CH --> EQ["Post-EQ grid / LLR"]
        EQ --> ORD["Ordered collector"]
        ORD --> UER["CaptureRecord: ue_downlink_rx"]
    end

    BSR --> Q["Bounded capture queue"]
    UER --> Q
    Q --> WR["Recorder writer thread"]
    WR --> DS["Dataset v1 transaction"]
```

BS 與 UE 是不同 process，各自擁有一個 `RecorderManager` 及一個 dataset root。
兩邊的 `local_capture_index` 是 node-local 序號，不能假設：

```text
bs.local_capture_index == ue.local_capture_index
```

跨節點 frame matching 應使用 air-frame identity、radio timestamp 或另外建立的
matching report。

### 2.1 主要檔案

| 路徑 | 責任 |
|---|---|
| `include/offline/RecorderConfig.hpp` | YAML recorder 設定、profile、drop policy 與驗證 |
| `include/offline/RecorderTypes.hpp` | frame identity、metadata、artifact、event 與 stats 型別 |
| `include/offline/CaptureQueue.hpp` | 固定容量、non-blocking SPSC queue |
| `include/offline/RecorderManager.hpp` | recorder lifecycle、frame reserve／submit 與 event API |
| `src/offline/RecorderManager.cpp` | writer thread、session manifest、frame transaction、index 與統計 |
| `include/Common.hpp` | BS／UE YAML 的 `offline_recorder` 解析 |
| `src/BS.cpp` | BS TX ground-truth、grid、IQ 與 TX completion hook |
| `src/UE.cpp` | UE raw IQ、pre／post-EQ、channel、LLR 與 ordered submission hook |
| `config/BS_Sim.yaml` | simulator BS recorder 範例，預設關閉 |
| `config/UE_Sim.yaml` | simulator UE recorder 範例，預設關閉 |
| `offline/BER.py` | BER、BLER、PER 與 provenance guard |
| `offline/SER.py` | SER 與 EVM |
| `tests/offline_recorder_tests.cpp` | config、queue、lifecycle、atomic commit 與 collision 測試 |
| `tests/offline_recorder_fixture.cpp` | C++ recorder dataset fixture |
| `offline/tests/verify_cpp_recorder_interop.py` | C++ recorder 到 NumPy／DatasetLoader 的互通測試 |
| `offline/tests/validate_phase1_capture.py` | 實際 BS／UE simulator capture 驗證器 |
| `offline/tests/test_metrics.py` | BER／BLER／PER／SER／EVM 單元測試 |

### 2.2 BS TX hook

BS 的錄製流程分成三個部分：

1. Encode path 保存原始 payload、information bits、coded bits、QPSK indices 與
   packet offset mapping。
2. Modulation path 保存 transmitter ground-truth grid、resource type map 與完整
   time-domain TX IQ。
3. TX path 只有在完整 timed send 成功後才提交 record，並寫入
   `tx_send_complete: true`、`air_frame_seq` 與 frame start identity。

因此 Phase 1 的 SER／BER reference 必須來自 transmitter ground truth，不能用 UE
hard decision 當作 ground truth。

### 2.3 UE DL RX hook

UE 在 aligned frame 建立 capture context，demod worker 依處理順序加入：

- aligned raw RX IQ。
- FFT 後、equalization 前的 `rx_symbol_grid`。
- channel estimate 與對應的 anchor symbol indices。
- equalization 後的 `rx_equalized_grid`。
- floating-point `llr.npy` 或 fixed-point `llr_i16.npy`。

最後由 ordered collector 在 generation 檢查後提交，使 recorder 的順序和 UE
接受的 demod result 順序一致。`rx_symbol_grid` 的 provenance 必須是
`post_fft_pre_equalizer`，channel stage 必須是 `pre_equalizer`。

### 2.4 Recorder thread 與 transaction

`reserve(source_frame_index)` 先套用 start／stride／max filter，再做較昂貴的
capture copy。`submit()` 不等待磁碟；queue 滿時依設定 drop newest 或停止接受
新 record，並留下 stats／event。

Writer thread 對每個 frame 執行：

```text
frame000000123.partial.writerNNNNNNNNN
  └─ 寫 artifacts、config snapshot 與 metadata.json
       └─ rename 為 frame000000123
            └─ append index.jsonl
```

只有 rename 完成的 frame 才會加入 index。Loader 會忽略 `.partial.*`，避免分析
到半寫入資料。

## 3. Dataset 結構

若 BS 與 UE 的 `output_dir` 都是 `/tmp/openisac-phase1`，dataset ID 分別為
`phase1_bs_001` 和 `phase1_ue_001`，會得到：

```text
/tmp/openisac-phase1/
├─ phase1_bs_001/
│  ├─ dataset.json
│  ├─ index.jsonl
│  ├─ events.jsonl
│  ├─ recorder_stats.json
│  ├─ configs/
│  │  ├─ BS.yaml
│  │  └─ UE.yaml
│  └─ nodes/bs0/
│     ├─ node.json
│     └─ roles/bs_downlink_tx/frames/frame000000000/
└─ phase1_ue_001/
   ├─ dataset.json
   ├─ index.jsonl
   ├─ events.jsonl
   ├─ recorder_stats.json
   ├─ configs/
   │  ├─ BS.yaml
   │  └─ UE.yaml
   └─ nodes/ue0/
      ├─ node.json
      └─ roles/ue_downlink_rx/frames/frame000000000/
```

### 3.1 `communication_full` artifacts

| Role | 預期 artifact |
|---|---|
| `bs_downlink_tx` | `tx_raw_iq.bin`、`tx_symbol_grid.npy`、`tx_resource_type.npy`、`tx_payload.bin`、`tx_bits.bin`、`tx_coded_bits.bin`、`tx_qpsk_indices.npy` |
| `ue_downlink_rx` | `rx_raw_iq.bin`、`rx_symbol_grid.npy`、`rx_equalized_grid.npy`、`channel_est.npy`、`channel_anchor_symbols.npy`、`llr.npy` 或 `llr_i16.npy` |

每個 frame 另有 `metadata.json` 與 `config/BS.yaml`、`config/UE.yaml`。Grid 寫入
Dataset 後的 shape 一律是 `(subcarrier, ofdm_symbol)`。

## 4. Recorder 設定

先複製 simulator 設定到 build directory，再分別修改 BS.yaml 與 UE.yaml。建議
測試使用新的 dataset ID，因為 recorder 會拒絕覆寫既有 session。

BS：

```yaml
offline_recorder:
  enable: true
  output_dir: /tmp/openisac-phase1
  dataset_id: phase1_bs_001
  node_id: bs0
  profile: communication_full
  queue_capacity_frames: 64
  start_frame: 0
  max_frames: 3
  frame_stride: 1
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

UE：

```yaml
offline_recorder:
  enable: true
  output_dir: /tmp/openisac-phase1
  dataset_id: phase1_ue_001
  node_id: ue0
  profile: communication_full
  queue_capacity_frames: 64
  start_frame: 0
  max_frames: 3
  frame_stride: 1
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

測試只驗證 Phase 1 通訊時，可在 BS.yaml 的 `simulation:` 設定：

```yaml
simulation:
  enable_comm_rx: true
  enable_sensing_rx: false
  enable_uplink: false
```

BS.yaml 與 UE.yaml 的 `simulation.session` 必須相同。

## 5. 測試層級

Phase 1 應依序通過 core regression、完整 Ubuntu build 及 simulator capture。

### 5.1 Core regression

Core-only 測試不需要 UHD、AFF3CT、FFTW、ZeroMQ 或 yaml-cpp：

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

這四個 CTest 分別驗證 Phase 0 writer、writer 跨語言互通、recorder config／queue／
lifecycle，以及完整 recorder dataset 跨語言互通。

若測試完成提交 `7af5d07` 本身，可直接執行該版本的全部 CTest：

```bash
ctest --test-dir build-phase1-core --output-on-failure
```

預期為 `100% tests passed, 0 tests failed out of 5`。目前 `main` 已加入 Phase 2，
全部 CTest 的數量會更多；使用上面的 `-R` 可只看 Phase 0／1 的 C++ 與互通測試。

### 5.2 完整 Ubuntu build

這一步確認 Phase 1 hooks 能和真正的 OpenISAC BS／UE pipeline 一起編譯。Ubuntu
環境必須已安裝 OpenISAC 的 UHD、AFF3CT、FFTW、Boost、OpenMP、yaml-cpp 與
ZeroMQ 依賴。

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

Release 前應另建一個 Release build directory，重做相同 build 與 CTest，避免
最佳化後才出現的錯誤：

```bash
cmake -S . -B build-phase1-release \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Release

cmake --build build-phase1-release --parallel --target \
  BS UE ChannelSimulator \
  OfflineWriterTests OfflineWriterFixture \
  OfflineRecorderTests OfflineRecorderFixture

ctest --test-dir build-phase1-release \
  --output-on-failure \
  -R '^(OfflineWriterCppUnit|OfflineWriterPythonInterop|OfflineRecorderCppUnit|OfflineRecorderPythonInterop)$'
```

### 5.3 ChannelSimulator 整合測試

在 Ubuntu repository root 準備設定：

```bash
cp config/BS_Sim.yaml build-phase1/BS.yaml
cp config/UE_Sim.yaml build-phase1/UE.yaml
```

依第 4 節修改 `build-phase1/BS.yaml` 與 `build-phase1/UE.yaml`。三個 terminal
都切到同一個 build directory，依序啟動：

Terminal 1：

```bash
cd build-phase1
./ChannelSimulator
```

Terminal 2：

```bash
cd build-phase1
./BS
```

Terminal 3：

```bash
cd build-phase1
./UE
```

必須先啟動 `ChannelSimulator`，再啟動 BS 和 UE。等 BS、UE 都至少錄滿設定的
三個 frame 後，使用正常的 `Ctrl+C` 依序停止 UE、BS，最後停止
`ChannelSimulator`。不要用 `kill -9`，否則 recorder 沒有機會 flush queue、
寫出 `recorder_stats.json` 及將 `dataset.json` 改成 final status。

回到 repository root 執行：

```bash
python3 -B offline/tests/validate_phase1_capture.py \
  /tmp/openisac-phase1/phase1_bs_001 \
  /tmp/openisac-phase1/phase1_ue_001 \
  --expected-frames 3
```

成功時會輸出一個 JSON summary，其中 BS 與 UE 的 `frames` 都是 `3`，且程式
exit code 為 `0`。

## 6. 成功定義

Phase 1 只有在以下條件全部成立時才算成功：

1. Debug 與 Release 都能完成 `BS`、`UE`、`ChannelSimulator` 及 Offline 測試
   targets 的編譯。
2. Python unit tests 顯示 `OK`，Phase 0／1 的四個 CTest 全部 `Passed`。
3. BS dataset 只有 node `bs0`／role `bs_downlink_tx`，UE dataset 只有 node
   `ue0`／role `ue_downlink_rx`。
4. validator exit code 為 `0`，兩邊 frame 數符合 `--expected-frames`，所有必要
   artifact、dtype、shape、axis、provenance 與 config SHA-256 均通過驗證。
5. BS 的 `air_frame_seq` 嚴格遞增，TX record 都有 `tx_send_complete: true`。
6. 兩個 `dataset.json` 的 final status 都是 `complete`。
7. 兩個 `recorder_stats.json` 都符合：

   ```text
   frames_selected == frames_accepted == frames_committed == expected_frames
   frames_not_submitted == 0
   frames_dropped_queue_full == 0
   writer_failures == 0
   events_dropped_queue_full == 0
   ```

8. dataset tree 中沒有殘留 `.partial.*` frame directory。

`frames_rejected_filter` 因 `start_frame`、`frame_stride` 或已達 `max_frames` 而大於
零是正常的，不代表 recorder drop。BER／SER 非零也不代表 recorder 失敗；那是
通道與解調結果，Phase 1 recorder 的成功條件是 reference、artifact 與 provenance
正確且資料沒有非預期遺失。

## 7. 常見失敗

| 現象 | 檢查方向 |
|---|---|
| `session already exists; refusing to overwrite` | 使用新的 `dataset_id`，不要直接重用舊 session root |
| 三程序啟動後卡住 | 確認先啟動 `ChannelSimulator`，`simulation.session` 一致，且所有 enabled RX 都有 consumer |
| YAML snapshot 找不到 | 三程序應從含有 `BS.yaml`、`UE.yaml` 的 build directory 啟動 |
| `dataset.json` 停在 `recording` | 程序未正常 shutdown；用 `Ctrl+C`，不要用 `kill -9` |
| `complete_with_drops` | 查看 `recorder_stats.json` 與 `events.jsonl`；測試可先提高 queue capacity、降低 frame 數並確認磁碟速度 |
| validator frame 數不足 | 確認 `max_frames`、`start_frame`、`frame_stride`，並在 shutdown 前等兩邊錄滿 |
| UE 缺少 LLR 或 channel | 確認使用 `communication_full`，以及 UE demod frame 有通過 ordered collector |
| config hash mismatch | 錄製開始後不要修改 build directory 內被 snapshot 的 YAML |

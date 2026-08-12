# OpenISAC Offline Analysis Framework Specification

> 文件狀態：Proposed specification  
> 適用版本：OpenISAC 1.2  
> Dataset contract：見 [Dataset_Format.md](Dataset_Format.md)  
> Hook contract：見 [OpenISAC_Hook_Design.md](OpenISAC_Hook_Design.md)

## 1. 目標

本規格定義一套符合 OpenISAC 既有即時架構的 Offline Experiment Framework，用於：

- 建立可重現的 OFDM communication／sensing dataset。
- 在相同 RX observation 上重做同步、FFT、channel estimation、equalization、demapping 與 decoding。
- 驗證新的 M-PSK／PSK mapping。
- 驗證 Turbo iterative receiver、soft demapper 與 iterative equalization。
- 計算 information BER、coded BER、SER、PER／BLER。
- 重做 channel、range-Doppler、MTI、window、CFAR 與 micro-Doppler 分析。
- 在沒有 USRP 的情況下 replay 已錄製的 frame。
- 保存足以支持論文重現的 config、版本、seed、frame identity 與 drop statistics。

## 2. 非目標

第一版不要求：

- 取代 OpenISAC 現有的 UHD 或 simulation backend。
- 把 recorder 變成無限期、無容量上限的 production logger。
- 在 recorder thread 執行通信或 radar 演算法。
- 以 CSV／文字檔保存大型 IQ、grid 或 channel arrays。
- 保證不同、未同步主機只靠本機 frame number 自動對齊。
- 在第一個 pull request 同時完成新 PSK modem 與完整 Turbo decoder。
- 將 UE hard-decision reconstructed TX grid 宣稱為 transmitter ground truth。

## 3. 設計原則

### 3.1 不阻塞即時路徑

DSP、RX ingest 與 TX send thread 不得直接：

- 建立 frame directory。
- 開啟或關閉大量檔案。
- 寫入 SSD。
- 執行壓縮。
- 計算 SHA-256。
- 等待 recorder queue 有空位。

Producer 只能把已準備好的 record envelope 推入 bounded queue。queue full 時依設定丟棄並增加 counter。

### 3.2 Frame 是最小 transaction

每個 frame directory 必須只有兩種可觀察狀態：

- 尚未出現。
- 已完整提交。

Writer 先寫入 temporary directory，完成所有資料與 `metadata.json` 後，再以同一 filesystem 內的 atomic rename 提交。Loader 預設忽略 `.partial`。

### 3.3 Ground truth provenance 必須明確

所有 TX reference 必須標記來源：

- `transmitter_ground_truth`
- `known_reference`
- `receiver_hard_decision`
- `receiver_soft_estimate`
- `synthetic_replay`

BER／SER API 預設只接受 `transmitter_ground_truth` 或明確由呼叫者 override。

### 3.4 Dataset schema 先於 analyzer

Recorder、Loader、Replay、BER/SER、RD 與 Turbo receiver 必須共用同一個 versioned schema。不得讓每個 Python script 自行猜測：

- dtype
- axis order
- endianness
- grid stage
- frame identity
- bit ordering

## 4. 系統組成

```mermaid
flowchart TB
    subgraph Runtime["OpenISAC runtime"]
        H1["BS TX hooks"]
        H2["UE RX hooks"]
        H3["Sensing paired hooks"]
        H4["UL TX/RX hooks"]
    end

    H1 --> Q1["SPSC capture queue"]
    H2 --> Q2["SPSC capture queue"]
    H3 --> Q3["SPSC capture queue"]
    H4 --> Q4["SPSC capture queue"]

    Q1 --> RM["RecorderManager"]
    Q2 --> RM
    Q3 --> RM
    Q4 --> RM

    RM --> WR["Recorder writer thread"]
    WR --> DS["Versioned frame transactions"]

    DS --> LOADER["DatasetLoader"]
    LOADER --> REPLAY["ReplayEngine"]
    LOADER --> METRICS["BER / SER / BLER"]
    LOADER --> RADAR["Channel / RD / CFAR"]
    LOADER --> TURBO["Turbo iterative receiver"]
    LOADER --> PLOT["Visualization"]
```

### 4.1 C++ runtime components

建議元件：

```text
include/offline/
├── RecorderTypes.hpp
├── RecorderConfig.hpp
├── RecorderManager.hpp
├── BinaryWriter.hpp
├── NpyWriter.hpp
└── CaptureQueue.hpp

src/offline/
├── RecorderManager.cpp
├── BinaryWriter.cpp
├── NpyWriter.cpp
└── MetadataWriter.cpp
```

責任分工：

| 元件 | 責任 |
|---|---|
| `RecorderTypes` | frame identity、array view、provenance、record envelope |
| `CaptureQueue` | fixed-capacity、non-blocking producer hand-off |
| `RecorderManager` | enable/disable、queue drain、drop counters、session lifecycle |
| `BinaryWriter` | IQ、bits、payload 的 little-endian 輸出 |
| `NpyWriter` | NumPy v1/v2 compatible arrays 與明確 shape |
| `MetadataWriter` | JSON、session manifest、index、transaction commit |

### 4.2 Python components

建議元件：

```text
offline/
├── __init__.py
├── DatasetLoader.py
├── ReplayEngine.py
├── BER.py
├── SER.py
├── RD.py
├── TurboReceiver.py
├── Visualization.py
├── schema.py
└── tests/
```

Python package 必須可從 repository root 執行，並避免要求 MATLAB。

## 5. Capture profiles

同一套 recorder 應支援 profile，而不是讓所有 run 一律保存最大資料量。

| Profile | 必要資料 | 典型用途 |
|---|---|---|
| `metadata_only` | metadata、events、config snapshot | 長時間 timing／drop 稽核 |
| `communication_minimal` | TX bits、RX pre-EQ grid、channel、LLR | BER/SER、receiver 比較 |
| `communication_full` | TX/RX raw IQ、TX/RX grids、channel、bits、LLR | 同步到 decoder 全鏈重放 |
| `sensing_paired` | paired TX grid、RX IQ/grid、channel pre-MTI、timing | Radar channel／RD 重算 |
| `sensing_full` | sensing paired + channel pre-MTI；runtime RD hook 存在時另存 RD | RD／CFAR／MD 重算與比較 |
| `isac_full` | `communication_full` 加上 sensing paired／pre-MTI batch | 同一時段的通訊與感測聯合分析 |
| `tx_only` | TX payload/bits/grid/IQ | 波形驗證與 transmitter replay |
| `rx_only` | RX IQ/grid/channel/LLR | receiver 演算法研究 |

## 6. Functional requirements

### FR-001：YAML 控制

BS 與 UE 必須支援新的頂層 section，例如：

```yaml
offline_recorder:
  enable: false
  output_dir: capture
  dataset_id: openisac_exp_001
  node_id: bs0
  profile: isac_full
  queue_capacity_frames: 128
  start_trigger: first_payload
  start_frame: 0
  max_frames: 1000
  frame_stride: 1
  drop_policy: drop_newest
  save_raw_iq: true
  save_grid: true
  save_bits: true
  save_channel: true
  save_llr: true
  save_rd: false
  yaml_snapshots:
    - BS.yaml
    - UE.yaml
```

要求：

- 預設 `enable: false`。
- `queue_capacity_frames >= 1`。
- `frame_stride >= 1`。
- `start_trigger` 只接受 `immediate` 或 `first_payload`。
- `first_payload` 會在通訊 payload 出現前同時 gate communication 與 sensing
  selection，且必須搭配 `start_frame: 0`；armed transition 必須寫入
  `events.jsonl`。
- combined profile 的 downlink communication、uplink communication、sensing
  pair 與 sensing batch 必須各自套用 `max_frames`，不可互相耗盡配額。
- `max_frames: 0` 表示無 recorder-side frame 數上限，但仍受儲存空間與 queue 限制。
- 未識別的 profile 或 drop policy 必須在啟動時報錯，不得靜默回退。
- 設定在 hot path 中必須是 typed config，不得反覆查 YAML node。

### FR-002：Session lifecycle

Recorder start 時必須：

1. 驗證 output path。
2. 建立 session manifest。
3. 讀取並固定 config snapshot。
4. 記錄 dataset version、recorder version、git commit、build information。
5. 啟動 writer thread。

Recorder stop 時必須：

1. 停止接受新 frame。
2. drain 已接受的 queue entries。
3. 完成或明確標記失敗中的 transaction。
4. 寫入 final statistics。
5. join writer thread。

`stop()` 與 destructor 必須 idempotent。

### FR-003：Frame identity

每個 record 必須至少保存：

- `dataset_id`
- `node_id`
- `role`
- `link_direction`
- `local_capture_index`
- 可用時的 `air_frame_seq`
- 可用時的 `frame_start_symbol_index`
- 可用時的 `radio_time_ns`
- 可用時的 `sample_index`
- `generation`
- `host_time_ns`

不得只使用 host wall-clock timestamp 當 frame name。

### FR-004：Raw IQ

TX/RX raw IQ 必須：

- 使用 IEEE-754 float32。
- 以 I、Q 交錯。
- little-endian。
- 保存 sample count。
- metadata 記錄 scaling stage。
- metadata 記錄是否包含 CP、guard 與完整 duplex period。

### FR-005：Frequency-domain grids

`tx_symbol_grid.npy` 與 `rx_symbol_grid.npy` 必須：

- 使用 `complex64`。
- canonical shape 為 `(subcarrier, ofdm_symbol)`。
- 明確記錄 FFT indexing 是否為 native FFT order 或 fftshift order。
- `rx_symbol_grid.npy` 固定代表 CP removal + FFT 後、equalization 前的 grid。
- equalized grid 使用不同檔名。

### FR-006：Bits、symbols 與 payload

最小 ground truth 應區分：

- 原始 application payload bytes。
- 送入 channel encoder 的 information bits。
- 經 framing／scrambling／LDPC／interleaving 後映射至 payload RE 的 coded bits。
- QPSK symbol indices。
- 完整 TX grid。

不得把 QPSK symbol index vector 命名成 `tx_bits.bin`。

### FR-007：Channel

Channel artifact 必須記錄：

- estimator 名稱。
- reference symbol／anchor indices。
- FFT order。
- channel stage。
- calibration 是否已套用。
- shape 與 axes。

若保存多個 channel anchors，需保存 `channel_anchor_symbols.npy`。

### FR-008：Config snapshot

每個完整 frame 必須透過相對路徑與 SHA-256 找到當次 BS/UE YAML snapshot。新格式為：

- Dataset 根目錄 `configs/` 各保存一次 immutable copy；
- frame `metadata.json` 引用該 session-level copy。

為確保搬移後仍可用，不接受絕對路徑或 symlink 到 repository 外部。Loader 為相容舊 Dataset，
仍接受 frame directory 內的實體 copy 或 hard link。

每個 snapshot 必須在 metadata 保存 SHA-256。

### FR-009：Index 與 gaps

Session 必須有 append-only `index.jsonl`，至少包含：

- frame path
- frame identity
- completion status
- available artifacts
- byte size
- commit time

Recorder queue drops、TX blank frame、RX overflow、generation reset、partial TX、pairing miss 都必須寫入 `events.jsonl` 或等價 event stream。

### FR-010：Python loader

Loader 必須：

- 驗證 dataset major version。
- 忽略 `.partial`。
- 驗證 dtype、shape 與 file size。
- 可列出 roles、nodes、frames 與 gaps。
- lazy-load 大型 arrays。
- 支援 memory mapping。
- 回傳 structured frame object，而不是無命名 tuple。
- 對 missing optional artifact 回傳明確 `None`。
- 對 missing required artifact 丟出具體 exception。

### FR-011：Replay

第一版 Replay Engine 必須支援：

- 逐 frame 讀取 RX IQ。
- 依指定 chunk size 產生 sample chunks。
- 保留 frame boundary、radio timestamp 與 gap events。
- 直接提供 frequency-domain grid replay，以便跳過同步／FFT。

後續版可新增 `ReplayRadioBackend`，但不應阻塞第一版 dataset 與 receiver replay。

### FR-012：Communication metrics

必須至少提供：

- uncoded／information BER
- coded BER
- SER
- packet error rate
- BLER
- EVM

所有 metric 必須回傳 numerator、denominator 與 rate，不能只回傳比例。

若 TX/RX 長度不同，預設報錯；只有呼叫者明確指定 alignment／truncate policy 才可繼續。

### FR-013：Radar processing

RD module 必須能從 paired TX/RX grid：

1. 進行安全的 element-wise de-modulation。
2. 避免除以接近零的 TX RE。
3. 依 resource mask 選擇有效 RE。
4. 套用可選 calibration。
5. 套用可選 MTI 與 windows。
6. 執行 range IFFT 與 Doppler FFT。
7. 產生 range／velocity axes。

預設行為需對應 OpenISAC 的 FFT indexing、sample rate、carrier frequency 與 symbol interval。

### FR-014：Turbo receiver extension point

Turbo receiver 第一版 API 應定義：

```text
channel observation
  -> equalizer / detector
  -> soft demapper
  -> deinterleaver / decoder
  -> extrinsic information
  -> mapper prior
  -> next iteration
```

API 必須允許：

- QPSK 與可擴充 M-PSK constellation。
- ZF、MMSE 或自訂 soft equalizer。
- iteration callback 與 per-iteration metrics。
- 使用 Dataset 中的 coded-bit ground truth 做研究評估。

第一版可以提供 reference implementation，但不得硬編碼為只支援一個 frame shape。

## 7. Non-functional requirements

### NFR-001：Realtime safety

- Producer enqueue 必須 bounded 且 non-blocking。
- TX send thread 不得配置大型 buffer。
- RX ingest thread 不得複製完整 grid。
- 所有 filesystem I/O 在 non-realtime thread。
- Recorder 啟用時的 copy cost 必須有 benchmark。

### NFR-002：Memory bound

最大 recorder memory 應可由下式估算並在啟動時記錄：

```text
queue_capacity_frames × bytes_per_capture_record
```

若 profile 在目前 OFDM 設定下會超過合理上限，應警告使用者。

### NFR-003：Disk safety

- 啟動時檢查 output path 是否可寫。
- 可選 minimum free space。
- disk full 不得導致 DSP thread exception。
- writer error 必須增加 counter、停止接受新 frame，並留下 session error。
- 不覆寫既有完整 frame。

### NFR-004：Portability

- Dataset path 使用相對 path。
- JSON 使用 UTF-8。
- binary arrays 固定 little-endian。
- 不依賴 `sizeof(std::complex<float>)` 的未驗證假設直接定義外部格式。
- Loader 必須在 Linux、Windows 與 macOS 可讀。

### NFR-005：Schema evolution

Dataset version 採 semantic-style major/minor：

- major：不相容變更。
- minor：新增 optional 欄位或 artifact。

Loader 必須拒絕未知 major，允許較新的 minor 並警告未知欄位。

### NFR-006：Observability

Recorder statistics 至少包含：

- frames considered
- frames accepted
- frames committed
- frames dropped by queue
- frames rejected by filter
- writer failures
- bytes written
- max queue depth
- average／maximum write latency

## 8. Backpressure 與 drop policy

第一版支援：

| Policy | 行為 | 建議 |
|---|---|---|
| `drop_newest` | queue full 時丟目前 frame | 即時 OTA 預設 |
| `stop_recording` | queue full 後停止接受新 frame，但不停止 radio | 需要連續 Dataset 時 |

不建議第一版使用：

- `block_producer`
- `drop_oldest`

`block_producer` 破壞即時性；`drop_oldest` 需要 producer 修改 consumer-owned slot，增加 lock-free correctness 風險。

## 9. Frame transaction

```mermaid
stateDiagram-v2
    [*] --> Accepted
    Accepted --> WritingPartial
    WritingPartial --> Validating
    Validating --> Committed: atomic rename
    WritingPartial --> Failed
    Validating --> Failed
    Committed --> Indexed
    Failed --> EventLogged
```

建議流程：

1. 建立唯一的 `frameNNNNNNNNN.partial.<writer-seq>`。
2. 寫入 arrays。
3. flush／close。
4. 寫入指向 session-level config snapshots 的相對路徑與 SHA-256。
5. 寫入 `metadata.json`，狀態為 `complete`。
6. 驗證檔案 size 與必要檔案。
7. rename 成最終 frame directory。
8. append `index.jsonl`。

若最終目錄已存在，視為 collision 並失敗；不得覆寫。

## 10. Multi-node 對齊

BS 與 UE 可能位於不同主機，且使用不同 local clock。合併規則優先順序：

1. 共同 simulation sample timeline。
2. 共同 external／GPSDO radio time。
3. BS air frame sequence 與協定內顯式傳送的 frame identity。
4. 已校正的 radio timestamp mapping。
5. 最後才使用人工 offset。

`local_capture_index` 永遠不能單獨作為跨 node join key。

合併工具必須輸出：

- matched pairs
- unmatched TX frames
- unmatched RX frames
- selected offset／mapping
- timestamp residual statistics

## 11. 建議實作階段

### Phase 0：Schema 與測試資料

- 固定 Dataset v1。
- 實作 C++ NPY／binary writer unit tests。
- 實作 Python loader 與 synthetic dataset tests。
- 不接 realtime hooks。

### Phase 1：BS TX 與 UE DL RX

- BS TX ground truth、TX grid、TX IQ。
- UE RX IQ、pre-EQ grid、channel、equalized grid、LLR。
- YAML snapshots、metadata、index、events。
- BER/SER/EVM。

### Phase 2：Sensing paired capture

- 在 `SensingChannel` 已配對 frame boundary 錄製。
- 保存 channel pre-MTI。
- Python RD 與 OpenISAC runtime RD 對照測試。

### Phase 3：Uplink

- `UplinkTxEngine` 保存 UL ground truth/grid/IQ。
- `UplinkRxEngine` 保存 UL RX/grid/channel/LLR。
- TDD／FDD 分別測試。

### Phase 4：Replay

- frame IQ replay。
- grid replay。
- receiver DSP adapter。
- simulation regression。

### Phase 5：新 PSK 與 Turbo receiver

- constellation abstraction。
- M-PSK soft demapper。
- iterative equalizer／decoder interface。
- iteration-by-iteration BER／SER／EVM。

## 12. 驗收條件

### 12.1 Recorder

- Recorder disabled 時，BS／UE 行為與輸出不變。
- Queue full 不會阻塞 TX/RX thread。
- 每個 committed frame 通過 Dataset validator。
- kill -9 後只留下 `.partial`，Loader 不會誤讀。
- 同一 `dataset_id` 不會覆寫舊 frame。
- shutdown 後 committed count 與 index count 一致。

### 12.2 數值

- NPY 由 NumPy 載入後 shape、dtype、axis 正確。
- IQ binary round-trip 與原始 C++ sample 在 float32 精度內一致。
- TX grid IFFT/CP 重建與 `tx_raw_iq` 符合 OpenISAC scaling。
- UE pre-EQ grid 與重新對 `rx_raw_iq` 做 CP removal/FFT 的結果一致。
- Python channel／RD 與 C++ reference 在定義的 tolerance 內一致。
- BER/SER 測試使用已知 synthetic errors，numerator 與 denominator 正確。

### 12.3 Realtime

- simulation 模式長時間 capture 無 deadlock。
- OTA 或等價 load test 無 recorder 造成的 producer blocking。
- drop counter 可觀察且 gap 可由 Loader 列出。
- benchmark 報告 recorder disabled／enabled 的 CPU、queue depth 與 overflow 差異。

## 13. 風險

| 風險 | 緩解 |
|---|---|
| IQ 資料量過大 | profile、stride、max frames、NVMe、事後壓縮 |
| 多 worker 輸出順序不同 | 在既有 ordered collector 提交 |
| TX modulation index 與 air frame index 不同 | 在 TX thread 綁定 `air_frame_seq`，保留 skipped events |
| UE reconstructed TX 被誤當 ground truth | provenance 欄位與 metric guard |
| random padding 不可重現 | 新增明確 seed 並保存 |
| writer 跟不上 | bounded queue、drop policy、統計與告警 |
| YAML copy 過多 | Dataset `configs/` 只保存一次；frame metadata 使用可攜式相對路徑 |
| channel／grid stage 混淆 | 固定檔名語意與 metadata stage |
| BS/UE 跨主機無共同時間 | 顯式 alignment report，不自動猜測 |

## 14. 完成定義

Offline Framework 只有在下列條件同時成立時才算完成：

- 可以由 OpenISAC runtime 產生 Dataset v1。
- Dataset validator 通過。
- Python loader 可在另一台機器讀取。
- 同一 RX IQ 可重跑至少一條 communication receiver 與一條 RD pipeline。
- BER/SER 使用 transmitter ground truth。
- 所有 drop、gap、generation reset 與 config 版本都可追溯。
- Recorder disabled 不改變既有 realtime code path 的功能。

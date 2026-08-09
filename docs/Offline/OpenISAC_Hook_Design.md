# OpenISAC Offline Recorder Hook Design

> 文件狀態：Implementation design  
> 適用版本：OpenISAC 1.2  
> 目標：指出符合現有 frame identity、threading 與資料語意的 capture hook

## 1. Hook 設計準則

一個有效 hook 必須同時滿足：

1. 資料 stage 明確，例如 pre-EQ 與 post-EQ 不混用。
2. 能取得或繼承正確 frame identity。
3. 不破壞現有 SPSC producer／consumer contract。
4. 不在 hard realtime thread 寫檔。
5. 大型 buffer 的 lifetime 在 writer 完成前有效。
6. generation reset、underflow、blank frame 與 pairing miss 可被觀察。

## 2. 不應使用的 hook

| 位置 | 問題 |
|---|---|
| 任意 debug ZMQ sender 後 | debug stream 可能 stride、LatestOnly、裁切或降更新率 |
| UE constellation debug | 只包含選定 symbol，不是完整 grid |
| LDPC decode 後才保存 RX data | 已失去 raw IQ、pre-EQ grid 與 soft information |
| BS modulation loop 直接命名 air frame | modulation 產生順序可能因 TX restart／skip 與實際 air sequence 不同 |
| TX send thread 同步寫 SSD | 可能造成 underflow |
| RX ingest thread轉置並寫 NPY | 可能造成 overflow |
| UE hard-decision TX reconstruction 當 ground truth | 會使 SER／Turbo 評估循環引用 receiver 自己的判決 |
| 單站 TX/RX 各自獨立按本機 counter 寫檔 | 忽略 OpenISAC 已有 `PairedFrameQueue` |

## 3. Capture envelope

Hook 不應認識檔案路徑。它只產生 `CaptureEnvelope`。

概念結構：

```cpp
struct FrameIdentity {
    std::uint64_t local_capture_index;
    std::optional<std::uint64_t> air_frame_seq;
    std::optional<std::uint64_t> frame_start_symbol_index;
    std::optional<std::int64_t> radio_time_ns;
    std::optional<std::int64_t> first_sample_index;
    std::uint64_t generation;
    std::int64_t host_time_ns;
};

struct ComplexArrayView {
    const std::complex<float>* data;
    std::vector<std::size_t> internal_shape;
    ArrayStage stage;
    std::shared_ptr<const void> owner;
};

struct CaptureEnvelope {
    FrameIdentity identity;
    CaptureRole role;
    CaptureProvenance provenance;
    OptionalArrayViews arrays;
    OptionalBitViews bits;
    OptionalFrameMetrics metrics;
};
```

這只是介面概念，不要求照字面實作。必要行為是：

- `owner` 或 recorder staging slot 保證 pointer lifetime。
- producer 不開檔。
- writer 知道 internal shape 與 Dataset canonical shape。
- optional data 未提供時不建立空的假 artifact。

## 4. Queue topology

OpenISAC 現有 queue 大多是 SPSC。Recorder 也應使用一個 producer 對一個 SPSC queue：

```mermaid
flowchart LR
    BSMOD["BS modulation producer"] --> Q1["BS TX capture SPSC"]
    UECOL["UE ordered demod collector"] --> Q2["UE DL RX capture SPSC"]
    SENSE0["Sensing CH0 compute"] --> Q3["Sensing CH0 capture SPSC"]
    SENSE1["Sensing CH1 compute"] --> Q4["Sensing CH1 capture SPSC"]
    ULRX["UL RX signal thread"] --> Q5["UL RX capture SPSC"]

    Q1 --> W["Recorder writer"]
    Q2 --> W
    Q3 --> W
    Q4 --> W
    Q5 --> W
```

不要讓所有 realtime producers 對一個 mutex-protected global queue 競爭。若 writer 需要等待資料，可使用 condition variable 或短時間 polling，但 producer path 保持 lock-free。

## 5. BS 下行 TX hooks

### 5.1 Ground-truth association

現有 `_data_packet_buffer` 保存 `AlignedIntVector`，內容是已編碼的 QPSK indices。進入 `_modulation_proc()` 後，多個完整 packet 可能聚合到同一個 frame。

若要保存完整 ground truth，建議把 queue item 擴充為概念上的：

```text
EncodedPacket
├── payload bytes
├── information bits
├── coded bits
├── QPSK indices
└── packet metadata
```

`_modulation_proc()` 將被取出的 packet provenance 聚合成 `TxFrameGroundTruth`，並與 `QueuedTxFrame` 一起傳到 `_tx_proc()`。

不建議建立平行的 ground-truth queue，因為兩個 queue 在 drop、restart 或錯誤路徑可能失去同步。

### 5.2 Hook BS-TX-1：編碼結果

| 欄位 | 設計 |
|---|---|
| 位置 | `BSEngine::_encode_and_enqueue_payload()` |
| 現有資料 | raw payload、mini header、LDPC encoded bits、QPSK indices |
| 輸出 | `EncodedPacket` provenance |
| Frame identity | 尚未決定，不在此寫 frame |
| Thread | LDPC encode producer |

用途：

- 保存 information／coded bit 定義。
- 保存 packet 到 frame 的 mapping。

此 hook 只建立 ownership object；不提交 frame transaction。

### 5.3 Hook BS-TX-2：完整 TX grid 與 IQ

| 欄位 | 設計 |
|---|---|
| 位置 | `BSEngine::_modulation_proc()`，所有 symbol 完成 IFFT／CP 後、推入 `_circular_buffer` 前 |
| 現有資料 | `current_symbols_ref`、`current_frame`、`data_pool`、packet provenance |
| 輸出 | TX grid view、TX IQ view、ground truth |
| Frame identity | generated-frame context，尚未是 air identity |
| Thread | modulation thread |

這裡的 `current_symbols_ref` 是完整 frequency-domain grid，包含 sync、pilot、data、sensing pilot 與 TDD blanking。

Hook 必須把 capture context 放入 `QueuedTxFrame`。不得在此將 generated index 寫成 `air_frame_seq`。

### 5.4 Hook BS-TX-3：實際 air frame commit

| 欄位 | 設計 |
|---|---|
| 位置 | `BSEngine::_tx_proc()`，`air_frame_seq`、`frame_start_symbol` 與 `md.time_spec` 已知後 |
| 現有資料 | `frame_to_send`、`air_frame_seq`、`frame_start_symbol`、timed TX metadata、send result |
| 輸出 | 補齊 identity 並 enqueue recorder |
| Thread | hard realtime TX |

限制：

- 此處只應更新小型 metadata 與 non-blocking queue push。
- 不得複製／轉置完整 grid。
- 不得建立 directory。
- 若 send 少於完整 frame，記 `tx_partial_send`，且 frame metadata 不得宣稱完整 OTA transmission。
- 若 `_blank_frame` 被送出，寫 `tx_blank_frame` event。
- restart 跳過 frame slots 時，寫 `tx_frame_skip`。

### 5.5 Lifetime

`QueuedTxFrame::symbols` 已是 `shared_ptr<const SymbolVector>`，可直接延長到 writer 完成。

`QueuedTxFrame::samples` 目前是 pool-owned movable `AlignedVector`，TX 後會回到 `_frame_pool`。可採以下任一方案：

1. Recorder 啟用時由 modulation thread 複製到 recorder staging slot。
2. 將 sample owner 改為可共享 lifetime 的 pooled handle。
3. writer 只保存 grid，另由低優先 capture-copy thread 複製 IQ。

不建議在 `_tx_proc()` 複製完整 IQ。

## 6. UE 下行 RX hooks

### 6.1 Hook UE-RX-1：完整 aligned raw IQ

| 欄位 | 設計 |
|---|---|
| 位置 | `handle_normal_rx()`／`handle_alignment()` 收滿 frame 後 |
| 現有資料 | `RxFrame::frame_data`、`usrp_time_ns`、`Alignment`、`generation` |
| 輸出 | frame identity seed 與 raw IQ ownership |
| Thread | RX ingest |

RX thread 不應在此複製 IQ 到 recorder。`RxFrame` 已一路 move 到 demod result，應讓它繼續沿現有 pipeline 移動。

建議為 capture 加入獨立 `local_capture_index`，但不要用它取代 `usrp_time_ns` 與 generation。

### 6.2 Hook UE-RX-2：pre-EQ grid

| 欄位 | 設計 |
|---|---|
| 位置 | `UEEngine::_run_cpu_demod_task()` 的 symbol FFT loop 完成後、channel equalization 前 |
| 現有資料 | `ctx.sync_symbol_freq`、`ctx.symbols`、mid-frame pilot FFT results、可選 `sense_frame.rx_symbols` |
| 輸出 | 完整 `rx_symbol_grid` |
| Thread | 多個 CPU demod workers |

注意：

- `ctx.symbols` 只包含 data-symbol subset，不一定包含全部 `M` symbols。
- `sense_frame.rx_symbols` 在 bistatic sensing enabled 時包含完整 frame FFT grid。
- Recorder profile 即使關閉 sensing，仍可能需要完整 pre-EQ grid。

建議在 `CpuDemodResult` slot 加入 recorder-owned flat buffer，shape 在 C++ 內可保持 `(M, N)`，由 writer 轉成 Dataset `(N, M)`。

不可在 equalization 後才複製並命名為 `rx_symbol_grid.npy`。

### 6.3 Hook UE-RX-3：channel estimate

| 欄位 | 設計 |
|---|---|
| 位置 | `estimate_from_sync_lmmse()` 與 mid-frame anchor estimates 完成後 |
| 現有資料 | `result.h_est`、`ctx.channel_anchor_h`、anchor symbols、SNR |
| 輸出 | `channel_est.npy`、anchor indices、estimator metadata |
| Thread | demod worker |

最小 profile 保存 `result.h_est`。研究 time-varying channel 或 Turbo equalizer 時，應保存所有 channel anchors。

### 6.4 Hook UE-RX-4：post-EQ grid 與 LLR

| 欄位 | 設計 |
|---|---|
| 位置 | `_run_cpu_demod_task()` equalization loop與 LLR generation 完成後 |
| 現有資料 | equalized `ctx.symbols`、`result.llr`／`llr_i16`、noise estimate、alpha、beta |
| 輸出 | optional equalized grid、LLR、receiver state |
| Thread | demod worker |

Equalized full grid 中無法合理定義的 sync／guard cells應保留 resource map，不要用未初始化值填滿。

### 6.5 Hook UE-RX-5：ordered submission

| 欄位 | 設計 |
|---|---|
| 位置 | `UEEngine::_collect_cpu_demod_result()`，generation 驗證通過後 |
| 現有資料 | `CpuDemodResult`、原始 `RxFrame`、channel、capture buffers、control-stage metrics |
| 輸出 | 完整 UE RX `CaptureEnvelope` |
| Thread | 單一 ordered collector |

這是 UE receiver 最重要的 recorder submission point：

- 多 worker 結果回到既有順序。
- stale generation 已被淘汰。
- raw IQ、pre-EQ、channel、post-EQ 與 LLR 能在同一 transaction。
- submission 完成後才可把 buffers 還給各 object pool。

若 queue full，collector 記 drop counter 後照常釋放 pools；不得等待。

## 7. UE 雙站 sensing hooks

### 7.1 Reconstructed TX provenance

`_run_cpu_demod_task()` 以：

- 已知 ZC
- 已知 CFO training
- 已知 mid-frame pilots
- equalized data hard decisions

組成 `SensingFrame::tx_symbols`。

其 data RE provenance 必須是：

```text
ue_hard_decision_reconstruction
```

Sync／pilot RE 可額外標為：

```text
known_reference
```

### 7.2 Hook UE-BI-1：paired frequency grids

| 欄位 | 設計 |
|---|---|
| 位置 | `SensingChannel::process_bistatic_frame()` 接收到完整 `SensingFrame` 時 |
| 現有資料 | paired RX/TX symbols、CFO、SFO、delay offset、alignment、generation |
| 輸出 | bistatic paired grid record |
| Thread | UE sensing path |

這個 hook 適合重做 UE 目前使用的 bistatic processing，但不適合計算 transmitter-ground-truth SER。

### 7.3 Hook UE-BI-2：channel／RD stages

使用第 9 節共用的 Sensing hooks。

## 8. BS 單站 sensing hooks

### 8.1 Hook SENSE-1：已配對 TX/RX frame

| 欄位 | 設計 |
|---|---|
| 位置 | `SensingChannel::_sensing_loop()` 中 `PairedFrameQueue::pop_pair()` 成功後 |
| 現有資料 | `rx_frame_data`、`tx_frame.symbols`、`frame_seq`、`frame_start_symbol_index`、generation、logical channel |
| 輸出 | paired raw RX IQ + transmitter-ground-truth TX grid |
| Thread | 每個 sensing channel 的 compute thread |

這是單站 Offline Dataset 的首選 hook，因為：

- 配對已由現有 OpenISAC 邏輯完成。
- TX grid 是 BS ground truth。
- RX frame 已依 sensing alignment 對齊。
- 同一 record 同時具有 `frame_seq` 與 `frame_start_symbol_index`。

每個 logical RX channel 使用自己的 role，例如：

```text
bs_monostatic_rx_ch0
bs_monostatic_rx_ch1
```

### 8.2 Symbol stride

`_sensing_loop()` 可能依 `active_stride` 累積跨 frame symbols，直到 `sensing_symbol_num`。

Dataset 必須區分：

- 原始 paired radio frame。
- 經 stride selection 的 sensing batch。

兩者不能都叫 `frame000...` 而沒有 batch identity。建議：

- raw paired record 使用 `frame_seq`。
- sensing batch 使用 `first_symbol_index` 加 selected symbol indices。

## 9. 共用 Sensing channel／RD hooks

### 9.1 Hook SENSE-2：pre-MTI channel

| 欄位 | 設計 |
|---|---|
| 位置 | `_sensing_process_finalize()` 中 `channel_estimate_with_shift()` 後、`apply_mti()` 前 |
| 資料 | `channel_buf` |
| Artifact | `sensing_channel_pre_mti.npy` |

若 system-response calibration 已套用，metadata 必須記錄 calibration file identity 與 hash。

若研究需要比較 calibration，應在 calibration 前另設 optional stage；不得把 calibrated data 標為 raw channel。

### 9.2 Hook SENSE-3：post-MTI channel

| 欄位 | 設計 |
|---|---|
| 位置 | `apply_mti()` 後、windows／FFT 前 |
| Artifact | `sensing_channel_post_mti.npy` |

### 9.3 Hook SENSE-4：complex RD

| 欄位 | 設計 |
|---|---|
| 位置 | range IFFT 與 Doppler FFT 完成後、magnitude／CFAR 前 |
| Artifact | `rd_complex.npy` |

必須保存：

- actual output rows／cols
- zoom／crop 狀態
- range／Doppler windows
- amplitude normalization
- FFT shift convention

### 9.4 Hook SENSE-5：detections

CFAR 與 target cluster 屬於 derived output。可保存 JSON／NPY，但不能取代 complex RD。

## 10. UE 上行 TX hooks

### 10.1 Hook UL-TX-1：encoded packet

位置在 `UplinkTxEngine` 的 payload encode path，原則與 BS-TX-1 相同。Ground truth 與 QPSK indices 必須跟著 `_packet_buffer` item，不使用平行 queue。

### 10.2 Hook UL-TX-2：grid／IQ building

| 欄位 | 設計 |
|---|---|
| 位置 | `UplinkTxEngine::_build_period_buffer()` |
| 現有資料 | `_data_pool`、`_mod_pool`、`_symbol_templates`、`_fft_in`、`period_buffer` |
| 輸出 | UL TX ground truth、grid、full period IQ |

現有函式在每個 symbol IFFT 前可取得 `_fft_in`，但沒有保留完整 grid。Recorder-enabled profile 應寫入 staging `SymbolVector` 或 flat grid。

Metadata 必須區分：

- full period buffer。
- 真正 UL window offset 與 sample count。
- TDD guard。
- FDD full-frame UL。
- `idle_waveform` 是 `zero` 或 `random_qpsk`。

### 10.3 Hook UL-TX-3：timed TX identity

`_tx_proc()` 已維護 period sequence、timed TX、alignment shift 與 restart epoch。提交 recorder 時需保存：

- period sequence
- scheduled radio time
- timing advance
- RX alignment shift
- restart epoch
- waveform enabled state

與 BS 相同，TX hard realtime path 只做 small metadata update 與 queue push。

## 11. BS 上行 RX hooks

### 11.1 Hook UL-RX-1：完整 RX period

`UplinkRxEngine` RX ingest 已產生：

- samples
- `frame_index`
- generation

不在 RX ingest 寫檔，讓 samples 移到 `_signal_proc()`。

### 11.2 Hook UL-RX-2：pre-EQ grid／channel

| 欄位 | 設計 |
|---|---|
| 位置 | `UplinkRxEngine::_process_frame()` |
| Pre-EQ 時機 | `_fft_symbol()` 完成所有 data symbols 後、equalization loop 前 |
| Channel 時機 | `_estimate_sync_channel_ls_wiener()` 後 |
| 現有 identity | `frame_index`、generation |

因 `_data_symbols` 會被原地 equalize，pre-EQ snapshot 必須先取得。

### 11.3 Hook UL-RX-3：post-EQ／LLR

位置在 `_data_symbols` equalization 與 LLR queue 建立後。可將 capture context跟著 `UplinkLlrFrame` 移到 decode stage，或在 `_process_frame()` 完整提交。

若要保存 decode output，需以相同 `frame_index` 將 packet decode results關聯，不得假設一 frame 恰好一 packet。

## 12. Config hooks

### 12.1 Parser

`include/Common.hpp` 的 `Config` 應新增 typed `OfflineRecorderConfig`。兩個 loader 都要讀取 `offline_recorder`：

- `load_bs_config_from_yaml()`
- `load_ue_config_from_yaml()`

Normalization 應在：

- BS `normalize_bs_sensing_channels()` 或獨立 recorder normalize。
- UE `finalize_ue_network_defaults()` 或獨立 recorder normalize。

更乾淨的方案是共用：

```text
load_offline_recorder_config()
normalize_offline_recorder_config()
```

避免 BS／UE parser 演進不一致。

### 12.2 Snapshot timing

YAML 必須在 process 啟動、parser 成功後立即讀入 immutable recorder snapshot。Writer 不應每 frame 重新讀取 `BS.yaml`／`UE.yaml`，否則 run 中檔案被編輯會造成同一 Dataset 混用 config。

## 13. Lifecycle hooks

### 13.1 BS

建議順序：

```text
load config
construct BSEngine
start RecorderManager
start OpenISAC producers
...
stop OpenISAC producers
join producer threads
drain and stop RecorderManager
```

### 13.2 UE

順序相同。Recorder 必須晚於所有 producer 停止，否則最後幾個 accepted records 可能遺失。

### 13.3 Sensing channels

每個 sensing channel recorder queue 的 lifetime 需長於該 channel sensing thread。`SensingChannel::join()` 後才可銷毀 queue。

## 14. Memory 與 throughput

以常見設定：

```text
fft_size = 1024
cp_length = 128
num_symbols = 100
sample_rate = 50 MHz
```

估算：

- 一個 raw IQ frame：`115200 × 8 bytes ≈ 0.92 MB`。
- 一個 complex grid：`1024 × 100 × 8 bytes ≈ 0.82 MB`。
- frame rate：約 `50e6 / 115200 ≈ 434 frames/s`。

單一 UE full RX profile 若保存 raw IQ、pre-EQ grid、post-EQ grid 與 channel，未計 metadata 就可能超過 1 GB/s。

因此 hook implementation 必須具備：

- frame stride
- max frames
- capture profile
- queue capacity
- disk throughput warning
- recorder drop statistics

不可把「queue 不阻塞」誤解成「SSD 一定寫得完」。

## 15. Hook acceptance matrix

| ID | Artifact | Identity complete | Ground truth | Ordered submit | Realtime-safe |
|---|---|---:|---:|---:|---:|
| BS-TX-1 | payload/bits/QPSK | 否 | 是 | 不適用 | 是 |
| BS-TX-2 | TX grid/IQ staging | 尚未 | 是 | modulation order | 是 |
| BS-TX-3 | air TX record | 是 | 是 | air order | 必須 |
| UE-RX-1 | raw RX ownership | 部分 | 不適用 | RX order | 必須 |
| UE-RX-2 | pre-EQ grid | 繼承 | 不適用 | worker-local | 必須 |
| UE-RX-3 | channel | 繼承 | estimate | worker-local | 必須 |
| UE-RX-4 | post-EQ/LLR | 繼承 | estimate | worker-local | 必須 |
| UE-RX-5 | complete RX record | 是 | 不適用 | 是 | 必須 |
| SENSE-1 | paired TX/RX | 是 | TX 是 | pair order | 必須 |
| SENSE-2 | pre-MTI channel | 是 | estimate | batch order | 必須 |
| SENSE-3 | post-MTI channel | 是 | estimate | batch order | 必須 |
| SENSE-4 | complex RD | 是 | derived | batch order | 必須 |
| UL-TX-2 | UL grid/IQ | 繼承 | 是 | mod order | 必須 |
| UL-RX-2 | UL grid/channel | 是 | estimate | frame order | 必須 |

## 16. 最低風險的實作順序

1. 先完成 Dataset writer／loader 與 synthetic tests。
2. 接 BS-TX-1／2／3，確認 air frame identity。
3. 接 UE-RX-1 到 UE-RX-5，確認 pre-EQ stage。
4. 接 SENSE-1 與 SENSE-2，先重算 channel。
5. 接 SENSE-3／4，對照 C++ RD。
6. 接 UL TX／RX。
7. 最後才做 replay backend、M-PSK 與 Turbo receiver。

每一階段都必須保留 `offline_recorder.enable: false` 的零功能差異 baseline。


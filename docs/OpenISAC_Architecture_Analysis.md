# OpenISAC 1.2 架構分析

> 文件狀態：Implementation-oriented analysis  
> 分析基準：目前工作區中的 OpenISAC 1.2 原始碼與 `docs/` 內建文件  
> 目的：作為 Offline Experiment Framework 的架構依據，而不是取代既有 OpenISAC 文件

## 1. 摘要

OpenISAC 1.2 是以 C++17 主機端即時處理為核心的 OFDM 通感一體化平台。系統由 BS、UE 與可選的 ChannelSimulator 組成，並同時處理四條主要資料流：

1. BS 到 UE 的下行通信。
2. UE 到 BS 的上行通信。
3. BS 多接收通道的單站感知。
4. UE 使用下行信號進行的雙站感知。

現有系統的關鍵設計不是單一線性流程，而是多條並行流水線配合固定容量的 FIFO、物件池、frame index、radio timestamp 與 generation。Offline System 若要符合 OpenISAC，必須延續這些資料所有權與同步語意，不能只在任意位置加入同步 `ofstream`。

目前專案已具備下列 Offline Framework 所需的資料來源：

- BS 調變階段的頻域 TX resource grid。
- BS 實際送入 radio backend 的時域 TX IQ。
- UE 與感知接收路徑的完整 RX frame IQ。
- FFT 後、均衡前的 RX resource grid。
- 同步符號導出的 channel estimate。
- UE 均衡後的 symbols、LLR 與解碼結果。
- 單站感知已配對的 TX/RX frame 與共同 `frame_seq`。
- BS 的 `air_frame_seq` 與 `frame_start_symbol_index`。

目前缺少的是統一、非阻塞、frame-transactional 的資料錄製層，以及可由 Python 直接載入、重播與分析的穩定 Dataset Contract。

## 2. 分析依據

本文件交叉檢查下列原始碼與內建文件。

| 類別 | 主要檔案 | 與 Offline System 的關係 |
|---|---|---|
| BS 執行流程 | `src/BS.cpp` | 下行 payload、LDPC/QPSK、TX grid、IFFT/CP、TX IQ、air frame index |
| UE 執行流程 | `src/UE.cpp` | RX IQ、同步、FFT、channel estimate、均衡、LLR、雙站感知 |
| 單站／雙站感知 | `include/SensingChannel.hpp`, `src/SensingChannel.cpp` | TX/RX frame pairing、channel grid、RD processing |
| 上行發射 | `include/UplinkTxEngine.hpp` | UE payload、QPSK resource mapping、UL IQ、timed TX |
| 上行接收 | `include/UplinkRxEngine.hpp` | BS UL RX IQ、frame index、FFT、channel estimate、LLR |
| 共用資料結構 | `include/Common.hpp` | `Config`、`AlignedVector`、`SymbolVector`、`RxFrame`、`SensingFrame`、SPSC ring |
| OFDM／通訊核心 | `include/OFDMCore.hpp` | QPSK、LDPC framing、resource grid、channel estimation、sensing processor |
| Radio abstraction | `include/RadioBackend.hpp`, `src/UhdBackend.cpp`, `src/SimBackend.cpp` | UHD 與 simulation 的共用 I/O 介面 |
| 建置 | `CMakeLists.txt` | C++17、FFTW3f、yaml-cpp、AFF3CT、UHD、ZeroMQ |
| 系統文件 | `docs/*/docs/architecture/` | BS、UE、frontend transport 與整體並行流水線 |
| 信號處理文件 | `docs/*/docs/signal-processing/` | OFDM grid、同步、通信與感知數學定義 |
| YAML 參考 | `docs/*/docs/reference/bs-yaml/`, `ue-yaml/` | 現有設定來源與 BS/UE 參數一致性要求 |

## 3. 頂層系統

```mermaid
flowchart LR
    APP_BS["BS-side application"] -->|"UDP payload"| BS["BS executable"]
    BS -->|"DL RF / simulated stream"| CH["Radio channel or ChannelSimulator"]
    CH -->|"DL RX"| UE["UE executable"]
    UE -->|"decoded UDP payload"| APP_UE["UE-side application"]

    APP_UE -->|"UL UDP payload"| UE
    UE -->|"UL RF / simulated stream"| CH
    CH -->|"UL RX"| BS
    BS -->|"decoded UDP payload"| APP_BS

    BS -->|"monostatic sensing ZMQ"| PY["Python viewers / analysis"]
    UE -->|"bistatic sensing ZMQ"| PY
    BS -->|"debug channel / spectrum / constellation"| PY
    UE -->|"debug channel / spectrum / constellation"| PY
```

### 3.1 執行單元

`BS` 與 `UE` 是兩個獨立 executable。兩者都從啟動時的目前工作目錄讀取固定名稱的 YAML：

- BS 讀取 `BS.yaml`。
- UE 讀取 `UE.yaml`。

命令列不再用來覆寫主要設定。因此 Dataset 若要可重現，必須保存「當次實際讀取的 YAML 內容」，不能只保存路徑。

`ChannelSimulator` 是第三個 executable，透過共享記憶體 ring 提供與 radio backend 相容的 simulated streams。這使 Offline Framework 可以先在 simulation 模式驗證，再進入 USRP OTA。

### 3.2 Radio abstraction

BS、UE 與 sensing code 不是直接把所有邏輯綁死在 UHD API，而是透過 `radio::IDevice`、`ITxStream` 與 `IRxStream`。目前有 UHD 與 simulation backend。

這項設計對 Replay Engine 很重要：較低風險的第一階段 replay 應從 receiver DSP 入口提供 frame，而不是立刻模擬完整 UHD 裝置；完整 Fake Radio Backend 可作為後續階段。

### 3.3 USRP N310 適用性

Repository 目前提供 X310／B210 YAML 範例，但 README 明確說明可延伸至其他 UHD-supported USRP。原始碼中沒有 N310 專用的 Offline hook 或獨立 DSP path；N310 會走共用 UHD backend。

因此 Offline Framework 應：

- 保持 radio model 無關，不在 Recorder 內硬編碼 X310、B210 或 N310。
- 由 YAML snapshot 保存 N310 的 `device_args`、channel、clock/time source、gain、antenna、rate 與 bandwidth。
- 先以 ChannelSimulator 驗證 Dataset correctness，再以 N310 驗證實際 throughput、overflow 與 timed TX identity。
- 不把既有 X310 效能數據直接當成 N310 Recorder 的效能保證。

## 4. 共用 OFDM 與 frame 模型

OpenISAC 文件將一個 frequency-domain resource grid 定義為：

\[
\mathbf{B}_{\gamma}^{x}\in\mathbb{C}^{N\times M}
\]

其中：

- \(N\) 是 `fft_size`，對應 subcarrier。
- \(M\) 是 `num_symbols`，對應一個 frame 內的 OFDM symbol。
- \(N_\mathrm{CP}\) 是 `cp_length`。
- 一個 frame 的 complex sample 數為 `num_symbols * (fft_size + cp_length)`。

程式內部的 `SymbolVector` 儲存順序是：

```text
SymbolVector[symbol_index][subcarrier_index]
```

數學文件的表示則是：

```text
grid[subcarrier_index][symbol_index]
```

因此 Dataset 格式必須明確定義軸順序；不能只寫「二維 complex array」。本專案的 Offline Dataset 規格採數學文件的 `(subcarrier, ofdm_symbol)` 作為檔案軸順序，C++ writer 在背景執行緒完成轉置。

### 4.1 Resource 類型

現有 resource grid 可能包含：

- 主 ZC 同步 symbol。
- 可選的第二 ZC 同步 symbol。
- 可選的 CFO training field。
- Comb pilots。
- Mid-frame full-band pilots。
- LDPC-coded QPSK payload RE。
- Sensing-pilot RE。
- 未使用或因 TDD guard/uplink window 而歸零的 RE。

Offline 分析不能假設「除了 sync 以外都是 payload」。Dataset 必須保存 resource map 或足以重建 resource map 的 YAML、pilot positions、data resource blocks 與 symbol role。

### 4.2 TDD 與 FDD

`DuplexFrameLayout` 由 BS 與 UE 使用相同設定建立：

- TDD：一個 frame 內分為 downlink、guard、uplink symbol 集合。
- FDD：上下行使用不同載波，兩條 link 各自保持完整 frame。

Offline metadata 必須同時保存：

- `duplex_mode`
- `ul_symbol_start`
- `ul_symbol_count`
- `ul_guard_symbols`
- link direction
- center frequency

否則無法判斷 grid 中的零值是 guard、另一個 link 的時槽，還是真正的空資源。

## 5. BS 架構

### 5.1 下行通信與發射

```mermaid
flowchart LR
    UDP["UDP payload"] --> RAWQ["raw UDP SPSC queue"]
    RAWQ --> ENC["framing + scrambling + LDPC + interleaving"]
    ENC --> PKTQ["encoded QPSK-index queue"]
    PKTQ --> MOD["resource mapping"]
    MOD --> GRID["TX SymbolVector"]
    GRID --> IFFT["IFFT + CP"]
    IFFT --> TXQ["QueuedTxFrame ring"]
    TXQ --> TX["timed TX thread"]
    TX --> RADIO["UHD / Sim TX stream"]
    TX --> SENSEPAIR["enqueue TX symbols to sensing channels"]
```

主要實作位於 `BSEngine`：

- `_udp_recv_proc()` 接收 payload。
- `_ldpc_encode_proc()` 與 `_encode_and_enqueue_payload()` 建立 framing、LDPC 與 QPSK index stream。
- `_modulation_proc()` 將同步、pilot、payload 與 sensing resources 映射到 `_fft_in`。
- 每個 symbol 的 `_fft_in` 會複製到 `current_symbols_ref`，這是完整的 TX frequency-domain grid。
- IFFT 與 CP 產生 `current_frame`，即完整 TX baseband IQ frame。
- `QueuedTxFrame` 將 IQ 與 `shared_ptr<const SymbolVector>` 送到 `_tx_proc()`。
- `_tx_proc()` 使用 timed metadata 發送，並維護 `air_frame_seq` 與 `frame_start_symbol_index`。

### 5.2 BS frame identity

BS 的 `_next_tx_frame_seq` 是實際 air schedule 的權威 frame 序號。若發生 underflow 或 time error，系統可能跳過 frame slots 並重新安排 burst。

因此：

- modulation 產生順序不能直接當成 air frame identity。
- Recorder 應讓 `QueuedTxFrame` 攜帶 capture context。
- 真正提交 TX frame metadata 的時機應在 `_tx_proc()` 已知 `air_frame_seq` 與 timed TX timestamp 之後。
- blank frame、partial send、underflow 與 skipped slots 都必須在 index 中留下事件或 gap；不能默默重新編號。

### 5.3 BS 單站感知

成功送出的 TX `SymbolVector` 會透過 `SensingChannel::enqueue_tx_symbols()` 送給每個 sensing channel。Sensing RX 依 radio timestamp 計算 `frame_seq`，再由 `PairedFrameQueue` 以 `frame_seq` 與 generation 配對 TX/RX。

這是單站 Radar Dataset 最可靠的 capture boundary：

```text
paired TX grid + aligned RX IQ + frame_seq + frame_start_symbol_index
```

它比在 BS modulation thread 與 sensing RX thread 分別寫檔後再猜測配對更安全。

### 5.4 BS 上行接收

`UplinkRxEngine` 包含三段主要流水線：

1. RX ingest 取得一個 period/frame 並產生 `frame_index`。
2. `_signal_proc()` 呼叫 `_process_frame()` 執行 FFT、channel estimation、pilot tracking、ZF/MMSE equalization 與 LLR。
3. `_decode_proc()` 執行 LDPC decode 與 payload handling。

`_process_frame()` 已明確區分：

- raw time-domain frame
- sync frequency symbol
- pre-equalization data symbols
- channel estimate `_h_est`
- equalized `_data_symbols`
- float 或 int16 LLR

這些是上行 Offline Receiver 的自然 hook。

## 6. UE 架構

### 6.1 下行接收

```mermaid
flowchart LR
    RADIO["UHD / Sim RX stream"] --> RX["rx_proc"]
    RX --> SYNC["sync search / alignment"]
    SYNC --> FRAMEQ["RxFrame queue"]
    FRAMEQ --> DEMOD["CPU demod workers"]
    DEMOD --> FFT["CP removal + FFT"]
    FFT --> CE["channel estimation + CFO/SFO"]
    CE --> EQ["ZF/MMSE equalization"]
    EQ --> LLR["soft demap"]
    LLR --> LDPC["LDPC workers"]
    LDPC --> UDP["decoded UDP payload"]
    EQ --> BI["bistatic sensing reference reconstruction"]
```

關鍵資料結構是 `RxFrame`：

- `frame_data`：一個完整、已對齊的 time-domain frame。
- `Alignment`：當次 alignment feedback。
- `usrp_time_ns`：frame 起始 sample 的 radio timestamp。
- `host_enqueue_time_ns`：主機 enqueue timestamp。
- `generation`：hard resync 後用來淘汰 stale frames。

`handle_normal_rx()` 與 `handle_alignment()` 只在收滿完整 frame 後才推入 `frame_queue_`。

### 6.2 UE demod worker

`_run_cpu_demod_task()` 執行：

1. 對每個 OFDM symbol 移除 CP。
2. FFT 並乘上 `1/sqrt(N)`。
3. 保留 sync symbol、data symbols 與 mid-frame pilot symbols。
4. 由 sync symbol 產生 LMMSE channel estimate。
5. 由 comb pilots 估計 residual CFO/SFO。
6. 執行 ZF 或 MMSE equalization。
7. 產生 sensing reference、delay spectrum、LLR 與 debug constellation。

Offline recorder 若要保存「FFT 後、均衡前」的 `rx_symbol_grid`，必須在第 2 步完成後、equalization 原地修改 symbols 之前取得 snapshot。若只在 collector 端讀取 `ctx.symbols`，得到的會是 equalized symbols，語意已不同。

為維持多 worker 的輸出順序，建議 worker 將 capture view/context 放入 `CpuDemodResult`，再由 `_collect_cpu_demod_result()` 按既有 collector 順序提交 Recorder。

### 6.3 UE 雙站感知

UE 的 `SensingFrame` 包含：

- FFT 後 RX symbols。
- 由已知 sync/pilot 與 equalized data hard decision 重建的 TX symbols。
- CFO、SFO、delay offset、alignment 與 generation。

必須注意：UE 重建的 data TX grid 是 receiver estimate，不是 BS transmitter ground truth。Dataset metadata 必須標為例如：

```text
tx_grid_source = "ue_hard_decision_reconstruction"
```

若研究要計算真正 SER 或驗證 Turbo receiver，應使用 BS Recorder 的 TX ground truth，並透過共同 experiment identity 與時間／frame mapping 合併，而不能把 UE hard decision 當答案。

### 6.4 UE 上行發射

`UplinkTxEngine` 是獨立流水線：

- UDP ingest。
- framing、scrambling、LDPC、interleaving。
- `_build_period_buffer()` 將 QPSK payload 放入 uplink resource grid。
- IFFT/CP 寫入完整 downlink-period-sized buffer 的 UL window。
- `_mod_proc()` 與 `_tx_proc()` 透過固定深度 queue 解耦。

目前 `_build_period_buffer()` 沒有保留每個 frame 的完整 frequency-domain grid，因此若要完整記錄 UL TX grid，需在 mapping 時新增 recorder-owned staging buffer；不能從 time-domain IQ 無損地推回所有 resource role metadata。

## 7. 感知處理架構

### 7.1 單站 pairing

`SensingChannel` 每個 logical RX channel 都有獨立：

- RX stream
- RX frame pool
- paired queue
- RX thread
- sensing compute thread
- alignment 與 generation

RX timestamp 會相對 stream start time 換算成 `frame_seq`。TX side 則直接使用 BS `air_frame_seq`。`PairedFrameQueue` 以這些欄位配對。

這個 pairing 必須被 Offline Dataset 原樣保存：

- `logical_channel_id`
- `frame_seq`
- `frame_start_symbol_index`
- `pairing_generation`
- `alignment_samples`
- RX radio timestamp 或可重建 sample index

### 7.2 Channel 與 RD

在 `_sensing_process()`／`_sensing_process_freq()`：

1. RX time-domain symbols 先做 FFT，或直接接收 frequency-domain symbols。
2. `channel_estimate_with_shift()` 使用 TX symbols 去除通信調變，形成 time-frequency channel。
3. 可套用 system-response calibration。
4. 可套用 MTI。
5. 可套用 range/doppler windows。
6. 執行 range IFFT 與 Doppler FFT。
7. 可輸出 backend RD、CFAR 與 micro-Doppler metadata。

因此 Radar Offline Dataset 至少要區分：

- `channel_pre_mti`
- `channel_post_mti`
- `rd_complex`
- `rd_magnitude_db`
- window 與 FFT size
- calibration 是否已套用

只保存最後的畫面資料不足以重做不同 MTI、window、CFAR 或 RD 演算法。

## 8. 執行緒、queue 與資料所有權

OpenISAC 的即時路徑廣泛使用：

- `SPSCRingBuffer<T>`：固定 slot、lock-free single-producer/single-consumer。
- `ObjectPool<T>`：重用大型 vector，降低配置與 fragmentation。
- `shared_ptr<const SymbolVector>`：讓 BS TX 與 sensing 共用 TX grid lifetime。
- generation：hard restart 後淘汰舊 frame。
- bounded queues：滿載時丟 frame 或 backoff，而不是無限成長。

Offline Recorder 應遵循相同原則：

- Producer 不執行 filesystem I/O。
- Producer 不等待 writer。
- 大型資料優先 move、shared ownership 或從 recorder pool 取得。
- 每個 producer 使用自己的 SPSC queue，避免在 DSP thread 上搶 global mutex。
- queue full 時記錄 drop counter 與 gap event。
- stop 時先停止 producers，再 drain recorder queues，最後關閉 writer。

## 9. 設定與可重現性

現有可重現相關欄位包含：

- `fft_size`
- `cp_length`
- `num_symbols`
- `zc_root`
- `pilot_positions`
- `midframe_pilot_symbols`
- `midframe_pilot_seed`
- `sample_rate`
- `bandwidth`
- center frequencies
- duplex parameters
- equalizer mode
- LDPC fixed-point mode
- sensing FFT sizes、stride、mask blocks
- measurement PRBS seed
- simulation targets、noise、CFO、SFO 與 timing offset

但 BS 預先產生的 random QPSK padding 使用 `std::random_device` 初始化 `_gen`。若這些 symbols 要成為可重現 ground truth，Offline Framework 必須新增可設定 seed，並在 metadata 中保存實際 seed。只保存現有 YAML 仍不足以重建該部分波形。

## 10. 現有輸出與缺口

### 10.1 現有輸出

OpenISAC 已能輸出：

- sensing channel 或 RD stream
- channel estimate debug stream
- delay spectrum
- constellation
- measurement CSV
- eRTM debug data
- runtime logs

這些輸出主要供即時觀察、效能量測或特定演算法，不是完整的可重現 frame dataset。

### 10.2 Offline Framework 缺口

| 缺口 | 影響 |
|---|---|
| 無統一 frame transaction | 同一 frame 的 bits/grid/IQ/channel 可能不一致 |
| 無固定 Dataset version | loader 無法可靠演進 |
| 無 TX ground truth 與 RX 結果合併規則 | BER/SER 容易使用錯誤 reference |
| 無完整 YAML snapshot 與 hash | YAML 修改後無法重現 |
| 無 recorder backpressure 統計 | 可能誤以為 Dataset 無缺 frame |
| 無 pre-equalization grid contract | 無法公平比較新 equalizer／Turbo receiver |
| 無 replay boundary | 測試仍依賴 USRP 或 simulation process |
| random padding seed 不固定 | 無法逐 sample 重建某些 TX frames |

## 11. 架構結論

最符合 OpenISAC 1.2 的 Offline System 不是單一 Recorder，而是以下四層：

1. **Capture hooks**：放在既有 frame boundary，保留正確資料語意與 identity。
2. **Asynchronous Recorder**：bounded、non-blocking、frame-transactional。
3. **Versioned Dataset Contract**：定義 axes、dtype、endianness、stage 與 ground-truth provenance。
4. **Offline Python Framework**：loader、replay、BER/SER、channel/RD、Turbo receiver 與 visualization。

後續實作應以本文件、[Offline Framework 規格](Offline_Analysis_Framework_Specification.md)、[Dataset 格式](Dataset_Format.md) 與 [Hook 設計](OpenISAC_Hook_Design.md) 四份文件共同作為 acceptance criteria。

# Phase 4：IQ／Grid Replay 與 Receiver DSP Adapter

## 1. 目標

Phase 4 讓已完成的 OpenISAC Offline Dataset v1 可以在不啟動 USRP 的情況下，
重複送入接收端 DSP：

1. `IQ replay`：讀取 `rx_raw_iq.bin`，依 frame metadata 取出 active duplex
   window，重新執行 CP removal 與 normalized FFT。
2. `grid replay`：直接讀取 `rx_symbol_grid.npy`，從 post-FFT／pre-equalizer
   邊界開始重播。
3. 兩種模式送入相同的 `ReceiverDSPAdapter`。
4. 對真實 ChannelSimulator capture 比較 IQ 與 grid replay 的數值結果。

Phase 4 不修改來源 Dataset，也不改變 BS／UE 的 realtime 預設路徑。新 PSK、
Turbo receiver 與 iterative decoding 屬於 Phase 5。

## 2. 支援範圍

目前支援兩個 communication receiver role：

| Role | Link | IQ artifact | Grid artifact |
|---|---|---|---|
| `ue_downlink_rx` | downlink | `rx_raw_iq` | `rx_symbol_grid` |
| `bs_uplink_rx` | uplink | `rx_raw_iq` | `rx_symbol_grid` |

TX role 不可送入 receiver replay。程式會明確拒絕 `bs_downlink_tx`、
`ue_uplink_tx` 與 sensing role，不會根據 artifact 名稱猜測 DSP 語意。

## 3. 執行結構

```text
DatasetLoader
    │
    ├─ IQ mode
    │    rx_raw_iq
    │      → active duplex window
    │      → reshape OFDM symbols
    │      → remove CP
    │      → FFT / sqrt(fft_size)
    │
    └─ Grid mode
         rx_symbol_grid
              │
              ▼
        ReplayedFrame
              │
              ▼
      ReceiverDSPAdapter
              │
              ├─ channel interpolation
              ├─ LS equalization
              └─ diagnostic QPSK LLR
```

IQ 與 grid mode 產生的 `ReplayedFrame` 都保留：

- 原始 `OfflineFrame` 與完整 identity。
- `local_capture_index`。
- `active_window_offset_samples`。
- `active_window_sample_count`。
- `[subcarrier, ofdm_symbol]` grid axis order。

## 4. 主要檔案

| 路徑 | 責任 |
|---|---|
| `offline/Replay.py` | ReplaySource、IQ/grid replay、DSP adapter contract 與報告 |
| `scripts/replay_dataset.py` | 一般使用者 replay CLI |
| `offline/tests/test_replay.py` | synthetic contract、錯誤條件與 adapter tests |
| `offline/tests/validate_phase4_replay.py` | 真實 Dataset 的嚴格 IQ/grid/DSP 驗收器 |
| `offline/tests/run_phase4_sim_replay.bash` | ChannelSimulator capture 加 replay 一鍵 regression |
| `CMakeLists.txt` | `OfflineReplayCheck` target 與 `OfflineReplayPythonUnit` CTest |

## 5. Replay contract

### 5.1 Dataset 狀態

一般 replay 接受：

- `complete`
- `complete_with_drops`

嚴格 Phase 4 validator 只接受 `complete`。`recording` 與 `failed` 一律拒絕。

### 5.2 IQ mode

對每個 frame，必須滿足：

```text
active_window_sample_count
  == num_symbols × (fft_size + cp_length)
```

active window 不得超過 `rx_raw_iq`。TDD uplink 會使用
`duplex_period.active_window_offset_samples` 取出 period 中的 UL window；FDD 與
downlink 通常從 offset 0 開始。

OpenISAC RX grid 的 normalization 是：

```text
rx_symbol_grid = FFT(remove_cp(rx_raw_iq)) / sqrt(fft_size)
```

IQ 不可包含 NaN 或 infinity。

### 5.3 Grid mode

`rx_symbol_grid` 必須：

- dtype 為 complex floating point。
- shape 為 `[fft_size, num_symbols]`。
- 不包含 NaN 或 infinity。
- metadata provenance 為 post-FFT／pre-equalizer receiver grid。

Grid mode 不會重做 CP removal／FFT，但仍保留來源 duplex window metadata。

### 5.4 Receiver DSP adapter

`ReceiverDSPAdapter.process()` 同時接收 IQ mode 或 grid mode 產生的
`ReplayedFrame`，並回傳：

- `equalized_grid`
- `llr`
- `channel_grid`

內建 `ReferenceQpskReceiverDSPAdapter` 使用已錄製的 `channel_est`：

- 一維 channel 會套用至全部 symbols。
- 多 anchor channel 依 `channel_anchor_symbols` 對 real／imaginary 分量插值。
- 深衰減或零 channel bin 使用明確的 epsilon guard。
- LLR shape 固定為 `[2, fft_size, num_symbols]`。

這個 adapter 是可攜式 regression reference，不取代 OpenISAC realtime LDPC
decoder。Phase 5 receiver 只要實作相同 adapter contract，即可重用 Phase 4
ReplaySource 與 regression。

## 6. Python 測試

在 repository root：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline

python3 -B -m unittest discover \
  -s offline/tests \
  -p 'test_*.py'
```

也可只執行 Phase 4：

```bash
python3 -B -m unittest offline.tests.test_replay
```

## 7. Core-only CMake

Core-only build 不需要 UHD、AFF3CT、FFTW 或 ZeroMQ：

```bash
cmake -S . -B build-phase4-core \
  -DOPENISAC_OFFLINE_CORE_ONLY=ON \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Debug

cmake --build build-phase4-core --parallel

cmake --build build-phase4-core \
  --target OfflineReplayCheck

ctest --test-dir build-phase4-core \
  --output-on-failure
```

CMake configure 成功時會產生 `OfflineReplayCheck` build target；CTest 清單中
必須包含 `OfflineReplayPythonUnit`。

## 8. 完整 Debug／Release CMake

Debug：

```bash
cmake -S . -B build-phase4-debug \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Debug

cmake --build build-phase4-debug --parallel
ctest --test-dir build-phase4-debug --output-on-failure
```

Release 必須使用不同 build directory：

```bash
cmake -S . -B build-phase4-release \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Release

cmake --build build-phase4-release --parallel
ctest --test-dir build-phase4-release --output-on-failure
```

不得在同一 build directory 直接切換 Debug／Release 後，把舊 object 視為乾淨
驗收結果。

## 9. Replay 既有 Dataset

### 9.1 IQ replay

```bash
python3 -B scripts/replay_dataset.py \
  /tmp/openisac-phase1/openisac_ue_sim \
  --node-id ue0 \
  --role ue_downlink_rx \
  --mode iq \
  --adapter reference_qpsk \
  --compare-recorded-grid
```

如果 `--compare-recorded-grid` 不符合 tolerance，CLI exit code 為 `1`。

### 9.2 Grid replay

```bash
python3 -B scripts/replay_dataset.py \
  /tmp/openisac-phase1/openisac_ue_sim \
  --node-id ue0 \
  --role ue_downlink_rx \
  --mode grid \
  --adapter reference_qpsk
```

可用 `--start` 與 `--count` 選擇 ordered frame slice；`start` 是 role-local
排序後的位置，不是跨 node join key。

## 10. 嚴格驗證既有 Dataset

Downlink：

```bash
python3 -B offline/tests/validate_phase4_replay.py \
  /tmp/openisac-phase1/openisac_ue_sim \
  --node-id ue0 \
  --role ue_downlink_rx \
  --expected-frames 10
```

TDD／FDD uplink 可將 Dataset 換成 BS 的 Phase 3 output：

```bash
python3 -B offline/tests/validate_phase4_replay.py \
  /tmp/openisac-phase3-tdd/phase3_bs_tdd \
  --node-id bs0 \
  --role bs_uplink_rx \
  --expected-frames 12
```

Validator 會同時執行：

1. Dataset contract 與 `status: complete`。
2. role-local capture index continuity。
3. IQ replay 與 grid replay identity／order 一致。
4. CP removal／FFT grid 數值比對。
5. 兩種模式送入同一 DSP adapter 後的 equalized grid 與 LLR 比對。
6. finite-value 檢查。

## 11. 一鍵 ChannelSimulator regression

輸出目錄必須尚不存在：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline

bash offline/tests/run_phase4_sim_replay.bash \
  ./build-phase4-release \
  /tmp/openisac-phase4-regression \
  8
```

腳本先使用 Phase 1 runner 產生 10 個真實 downlink communication frames，再
立刻執行 Phase 4 嚴格 validator。成功時會先看到 Phase 1 capture 摘要，再看到
Phase 4 replay 摘要，最後 exit code 為 `0`。

## 12. 數值 tolerance

Phase 4 將兩種誤差分開：

| 邊界 | 預設 tolerance | 原因 |
|---|---|---|
| IQ CP removal／FFT 對 recorded grid | `rtol=3e-5`, `atol=3e-5` | complex64 與 NumPy FFT rounding |
| equalizer／LLR adapter | `rtol=3e-4`, `atol=1e-3` | 深衰減 channel bin 的反除會放大輸入 rounding |

DSP tolerance 不會放寬 IQ/grid 的主要驗收。Validator 永遠輸出三個實際最大
誤差，方便判斷誤差是否集中在 FFT 邊界或 channel equalization。

## 13. 成功定義

Phase 4 必須同時符合：

1. 全部 Python tests 通過。
2. core-only CMake configure、build、`OfflineReplayCheck` 與 CTest 通過。
3. 完整 Debug／Release CMake configure、build 與 CTest 通過。
4. IQ replay 與 recorded pre-EQ grid 在 FFT tolerance 內一致。
5. IQ／grid mode 保留完全相同的 frame order 與 identity。
6. 相同 DSP adapter 的 equalized grid／LLR 在 DSP tolerance 內一致。
7. Downlink、TDD uplink、FDD uplink 真實 Dataset 都通過。
8. 一鍵 ChannelSimulator capture 加 replay regression exit code 為 `0`。
9. 來源 Dataset 沒有被修改。

## 14. 常見問題

| 訊息／現象 | 判讀 |
|---|---|
| `role ... is not a communication receiver role` | 選到了 TX 或 sensing role；改用 `ue_downlink_rx` 或 `bs_uplink_rx` |
| `dataset status ... is not replayable` | Dataset 尚在 recording 或已 failed；先讓 recorder 正常結束 |
| `IQ active window ... incompatible` | OFDM metadata、duplex active window 與 IQ sample count 不一致 |
| `replay grid shape ... does not match` | grid shape 與 frame OFDM metadata 不一致 |
| IQ/grid 最大誤差大於 `3e-5` | 檢查 CP、FFT normalization、active window offset 與 artifact stage |
| IQ/grid 通過但 DSP 誤差較大 | 檢查 channel 深衰減、channel anchors 與 adapter epsilon；不可直接放寬 FFT tolerance |
| 找不到 `OfflineReplayCheck` | CMake configure 時未設定 `OPENISAC_BUILD_OFFLINE_TESTS=ON` |

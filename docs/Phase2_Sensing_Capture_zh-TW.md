# Phase 2：感知配對錄製與離線距離－都卜勒

> 完成提交：`cb57b89`（Phase2 Complete）
>
> 前一階段：[Phase1_Communication_Capture_ch.md](Phase1_Communication_Capture_ch.md)
>
> 完整格式規格：[Dataset_Format.md](Dataset_Format.md)

Phase 2 將資料集 v1 接入 OpenISAC 原有的單站與雙站感知流程，保存已配對的
TX／RX frame，以及移動目標指示（MTI）前的感知通道矩陣。Python 離線處理可從
這些資料重建距離－都卜勒矩陣，並與 C++ 執行期結果比較。

## 1. 實作範圍

Phase 2 包含：

- BS 多通道單站感知的已配對 RX IQ 與 TX ground-truth grid。
- UE 雙站感知的已配對 RX／TX grid。
- 經 TX de-modulation 與可選校準後、MTI 前的感知通道。
- 感知 symbol、subcarrier、FFT、window、MTI、模式與校準 metadata。
- Python 通道估計、OpenISAC 八階 MTI、Hamming window 與距離－都卜勒轉換。
- C++ recorder／Python loader 互通測試。
- C++ runtime RD／Python RD 數值對照測試。
- ChannelSimulator、BS、UE 的端到端感知錄製腳本。

Phase 2 不包含上行通訊錄製或 replay。

## 2. 執行期結構

```mermaid
flowchart LR
    SIM["ChannelSimulator"] --> BSRX["BS 單站 RX × N"]
    BSTX["BS TX ground truth"] --> PAIR["PairedFrameQueue"]
    BSRX --> PAIR
    PAIR --> PR["paired_radio_frame"]
    PAIR --> CE["通道估計／系統響應校準"]
    CE --> PRE["sensing_batch：pre-MTI"]
    PRE --> MTI["OpenISAC MTI"]
    MTI --> RD["執行期距離－都卜勒"]

    SIM --> UERX["UE 雙站 RX"]
    UERX --> BIP["UE 配對 RX／TX grid"]
    BIP --> PR

    PR --> REC["RecorderManager"]
    PRE --> REC
    REC --> DS["資料集 v1"]
    DS --> PY["offline/RD.py"]
```

### 2.1 記錄類型

| `record_kind` | 掛接位置 | 主要 artifacts |
|---|---|---|
| `paired_radio_frame` | 單站 `PairedFrameQueue::pop_pair()` 之後，或 UE 雙站 paired frame 入口 | 單站保存 `rx_raw_iq` 與 TX ground-truth grid；雙站保存 RX／TX grid |
| `sensing_batch` | TX de-modulation 與可選系統響應校準之後、MTI 之前 | `sensing_channel_pre_mti.npy` |

角色名稱：

```text
bs_monostatic_rx_ch0
bs_monostatic_rx_ch1
...
ue_bistatic
```

每個感知角色都有自己的連續 `local_capture_index`，並保存：

- `air_frame_seq`。
- `frame_start_symbol_index`。
- Pairing generation。
- 選用的絕對 symbol indices。
- 選用的 shifted signed subcarrier indices。
- Symbol stride。
- Range／Doppler FFT 大小。
- Window 與 MTI 設定。
- 單站或雙站模式。
- Carrier frequency。
- 校準檔名與 SHA-256。

### 2.2 Pre-MTI 矩陣

`sensing_channel_pre_mti.npy`：

```text
dtype: <c8
shape: (K, N)
axes: (slow_time, subcarrier_or_zero_pad)
```

- `K` 是選用的 slow-time symbols 數量。
- `N` 是 `range_fft_size`，包含 active subcarriers 後的 zero-padding。
- Subcarrier 輸入採 FFT-shifted 順序，與
  `SensingProcessor::channel_estimate_with_shift()` 一致。

## 3. Recorder 設定

Phase 2 的端到端腳本會自動複製 `config/BS_Sim.yaml`、`config/UE_Sim.yaml`，
並把兩邊 recorder 改成：

```yaml
offline_recorder:
  enable: true
  output_dir: <本次測試的新目錄>
  dataset_id: openisac_bs_sim  # UE 為 openisac_ue_sim
  node_id: bs0                 # UE 為 ue0
  profile: sensing_paired
  queue_capacity_frames: 64
  start_frame: 0
  max_frames: 24
  frame_stride: 1
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

使用 sensing profile 時，Phase 1 的 communication-only BS／UE 掛接點會停用，
避免在同一 dataset 混入通訊 frame。

配對 frame 與 sensing batch 各自擁有一份 `max_frames` 額度；同一 node 中的多個
感知角色共享各自類型的額度。這可避免配對 frame 先耗盡額度，導致第一個
pre-MTI batch 永遠無法寫出。

BS simulator 必須保持：

```yaml
simulation:
  enable_sensing_rx: true
```

UE 雙站感知必須保持：

```yaml
sensing:
  bi_enabled: true
```

## 4. Python 離線距離－都卜勒

`offline/RD.py` 實作：

- `rx * conj(tx) / |tx|²` 通道估計。
- Near-zero TX 與 non-finite 遮罩。
- OpenISAC 八階 MTI 串聯濾波器。
- 與 C++ 相同的 symmetric Hamming window。
- FFTW 相容的未正規化 range IFFT。
- Doppler FFT 與可選 `fftshift`。
- 單站／雙站距離軸與速度軸。
- OpenISAC backend amplitude normalization。

若要處理連續批次並與 C++ runtime MTI 比較，必須重複使用同一個
`OpenISACMTIFilter`，因為 C++ IIR filter 會保留跨批次狀態。

範例：

```python
from offline import RadarProcessingConfig, range_doppler_from_channel

result = range_doppler_from_channel(
    sensing_channel_pre_mti,
    RadarProcessingConfig(
        sample_rate_hz=50e6,
        carrier_frequency_hz=2.4e9,
        fft_size=1024,
        cp_length=128,
        symbol_stride=20,
        range_fft_size=1024,
        doppler_fft_size=100,
        monostatic=True,
    ),
)
```

## 5. 測試環境

所有命令都從 repository root 執行：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline
source .venv/bin/activate
```

Python 至少需要 NumPy。完整 build 另需 OpenISAC 的 UHD、AFF3CT、FFTW、
Boost、OpenMP、yaml-cpp 與 ZeroMQ。

## 6. Phase 2 單元與互通測試

### 6.1 Python RD 單元測試

```bash
python3 -B -m unittest offline.tests.test_rd
```

目前包含 5 項：

| 測試 | 目的 |
|---|---|
| Near-zero TX mask | 防止除以零產生 NaN／Inf |
| Runtime FFT peak 與 axes | 確認 range／velocity 軸和 FFT bin |
| Constant clutter suppression | 驗證 MTI 能抑制靜止雜波 |
| Stateful MTI | 驗證分批處理和連續 C++ IIR 狀態一致 |
| Backend normalization | 驗證 coherent gain normalization |

### 6.2 Core-only CTest

```bash
cmake -S . -B build-phase2-core \
  -DOPENISAC_OFFLINE_CORE_ONLY=ON \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Debug

cmake --build build-phase2-core --parallel
ctest --test-dir build-phase2-core --output-on-failure
```

目前 core-only 預期 `6/6` 通過，其中 Phase 2 新增：

```text
OfflineSensingRecorderPythonInterop
```

它會由 C++ fixture 產生單站 paired frame 與 sensing batch，再用 Python 驗證：

- Role 與 `record_kind`。
- RX IQ 與 TX grid。
- Pre-MTI shape 與複數值。
- Selected symbols／subcarriers。
- 校準檔案 SHA-256 provenance。

### 6.3 完整 OpenISAC 與 runtime RD 對照

```bash
cmake -S . -B build-phase2 \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Debug

cmake --build build-phase2 --parallel
ctest --test-dir build-phase2 --output-on-failure
```

完整 build 預期 `7/7` 通過。新增的：

```text
OfflineSensingRdRuntimeInterop
```

會用真正的 C++ `SensingProcessor`／FFTW 產生 pre-MTI channel 與 runtime RD，
再與 Python `offline/RD.py` 逐元素比較。

Release 驗收另建一個目錄：

```bash
cmake -S . -B build-phase2-release \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Release

cmake --build build-phase2-release --parallel
ctest --test-dir build-phase2-release --output-on-failure
```

## 7. ChannelSimulator 端到端測試

確認 `build-phase2` 已包含 `ChannelSimulator`、`BS` 與 `UE` 後，執行：

```bash
mkdir -p build-phase2/tmp

bash offline/tests/run_phase2_sim_capture.bash \
  build-phase2 \
  ./build-phase2/tmp/openisac-phase2-run001 \
  4
```

參數依序是：

```text
BUILD_DIR NEW_OUTPUT_DIR [RUN_SECONDS]
```

重要行為：

- Output directory 必須不存在，腳本會拒絕重用舊目錄。
- 腳本自動複製並修改 BS.yaml、UE.yaml。
- 啟動順序是 ChannelSimulator、UE、BS。
- 預設執行 4 秒；較慢的 VM 可改成 8 或 10 秒。
- 腳本先以 `SIGINT` 同時停止 BS／UE，等待 recorder 排空，再停止
  ChannelSimulator。
- 若 log 出現 `[ERROR]`，腳本會失敗。
- 最後自動執行 `validate_phase2_capture.py`。

輸出位置：

```text
build-phase2/tmp/openisac-phase2-run001/
├─ openisac_bs_sim/
│  └─ nodes/bs0/roles/bs_monostatic_rx_ch<N>/frames/
└─ openisac_ue_sim/
   └─ nodes/ue0/roles/ue_bistatic/frames/
```

若腳本已完成、想再次手動驗證：

```bash
python3 -B offline/tests/validate_phase2_capture.py \
  ./build-phase2/tmp/openisac-phase2-run001/openisac_bs_sim \
  ./build-phase2/tmp/openisac-phase2-run001/openisac_ue_sim
```

Validator 會確認：

- BS 與 UE 都至少有一筆 `paired_radio_frame`。
- BS 與 UE 都至少有一筆 `sensing_batch`。
- 所有 sensing roles 都符合資料集標準。
- 單站 paired frame 有 RX IQ 與 TX ground-truth grid。
- 雙站 paired frame 有 RX／TX grid。
- Pre-MTI shape 與 metadata 一致。
- 套用校準時具有 SHA-256。
- 離線 RD 所有實部、虛部都是 finite。
- `DatasetLoader.validate()` 沒有 error。

成功輸出會包含：

```json
[
  {
    "dataset": ".../openisac_bs_sim",
    "roles": ["bs_monostatic_rx_ch0"],
    "paired_records": 1,
    "sensing_batches": 1,
    "rd_shape": [100, 1024],
    "validation_errors": 0
  }
]
```

實際 role 數量與記錄筆數依執行時間和通道數而定，不要求和範例完全相同。

## 8. 成功定義

Phase 2 必須同時符合：

1. Python RD 單元測試通過。
2. Core-only CTest `6/6` 通過。
3. Debug 與 Release 完整 CTest 都是 `7/7`。
4. 端到端腳本 exit code 為 `0`，三份 `phase2_*.log` 沒有 `[ERROR]`。
5. BS／UE 都具有 paired frame 與 sensing batch。
6. `rd_shape` 合理，且 `validation_errors` 為 `0`。
7. 兩個 `dataset.json` 的最終狀態都是 `complete`。
8. 兩個 `recorder_stats.json` 都符合：

   ```text
   frames_not_submitted == 0
   frames_dropped_queue_full == 0
   writer_failures == 0
   events_dropped_queue_full == 0
   ```

9. 沒有殘留 `.partial.*` frame directory。

若狀態是 `complete_with_drops`，已提交的 frame 仍可分析，但不符合嚴格的 Phase 2
release acceptance；應先檢查 queue capacity、磁碟速度與 VM CPU 負載。

## 9. 即時感知繪圖

`plot_sensing_fast.py` 顯示 BS 經 ZMQ port `8888` 傳送的即時 RD，不會讀取 Phase 2
離線 dataset。它不是 Phase 2 recorder 的必要驗收項目。

使用條件：

- `ChannelSimulator`、BS 正在運行。
- `enable_sensing_rx: true`。
- 另外開啟一個 GUI terminal。
- Python 環境已安裝 `requirements.txt` 中的 Matplotlib、PyZMQ、PyQt6 等套件。

目前 `scripts/sensing_viewer/__init__.py` 已提供 lazy `main()` 入口。從 repository
root 另開 GUI terminal 後，可直接執行：

```bash
python3 scripts/plot_sensing_fast.py
```

匯入入口也有 `offline.tests.test_package_exports` 回歸測試，避免再次出現
`cannot import name 'main' from 'sensing_viewer'`。

Viewer 無法啟動不代表 offline sensing capture 失敗；正式判定應以 CTest、
`run_phase2_sim_capture.bash` 與 validator 為準。

## 10. 常見問題

| 現象 | 檢查方向 |
|---|---|
| Script 拒絕 output directory | 每次使用新的 run 名稱 |
| 沒有 `paired_radio_frame` | 確認 simulator sensing RX、BS sensing channels 與 UE bistatic 已啟用 |
| 沒有 `sensing_batch` | 增加 `RUN_SECONDS`，確認 symbol stride／Doppler batch 能累積完成 |
| Dataset 停在 `recording` | BS／UE 未正常排空；使用腳本的 shutdown 流程 |
| `complete_with_drops` | 檢查 recorder stats、events、queue capacity、磁碟與 VM CPU |
| RD 出現 NaN／Inf | 檢查 TX near-zero mask、pre-MTI artifact 與 metadata |
| 校準驗證失敗 | 確認 calibration filename 與 SHA-256 同時存在 |

下一階段的上行擷取、TDD／FDD 測試與成功定義請見
[`Phase3_Uplink_Capture_zh-TW.md`](Phase3_Uplink_Capture_zh-TW.md)。

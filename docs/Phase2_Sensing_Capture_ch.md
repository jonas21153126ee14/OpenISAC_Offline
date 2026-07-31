# 第二階段：感知配對擷取 (Phase 2 Sensing Paired Capture)

第二階段將「資料集 v1 (Dataset v1)」連接至現有的 OpenISAC 感知配對與通道估計管線。記錄功能預設維持停用。

## 執行階段掛鉤 (Runtime hooks)

有兩種記錄類型刻意使用相同的感知角色，但保留了不同的識別身分：

| `record_kind` | 掛鉤位置 | 主要產物 |
|---|---|---|
| `paired_radio_frame` | 緊接在單站 (monostatic) 的 `pop_pair()` 之後，或是進入配對的 UE 雙站 (bistatic) 訊框時 | 對齊的 `rx_raw_iq.bin` 加上單站的 TX 真實值網格 (ground-truth grid)；或是雙站的配對 RX/TX 網格 |
| `sensing_batch` | 在 TX 發射端解調與可選的系統響應校準之後，但在 MTI (移動目標指示) 之前 | `sensing_channel_pre_mti.npy` |

單站角色會被記錄為 `bs_monostatic_rx_ch<N>`。UE 雙站感知則使用 `ue_bistatic`。每個感知通道皆會維護自己連續的 `local_capture_index`；而 `air_frame_seq`、`frame_start_symbol_index`、世代 (generation)、選定的絕對符號索引，以及符號步長 (symbol stride)，則保持為明確的中介資料 (metadata)。

MTI 處理前的矩陣形狀為 `(K, N)`：

- `K` 是選定的慢時間 (slow-time) 符號數量。
- `N` 是 `range_fft_size` (距離 FFT 大小)，包含作用中副載波後方的補零。
- 副載波輸入經過 FFT 移位 (FFT-shifted)，以符合 `SensingProcessor::channel_estimate_with_shift()` 的處理邏輯。

若有套用系統響應校準，中介資料將會包含其檔名與 SHA-256 摘要碼。

## 參數設定 (Configuration)

在 BS（基地台）與 UE（用戶端設備）的 YAML 設定檔中，請使用現有的 `offline_recorder` 區塊：

```yaml
offline_recorder:
  enable: true
  output_dir: capture
  dataset_id: sensing_experiment_001
  node_id: bs0
  profile: sensing_paired
  queue_capacity_frames: 64
  start_frame: 0
  max_frames: 24
  frame_stride: 1
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

對於感知設定檔 (sensing profiles)，純通訊的 BS/UE 掛鉤會被停用。配對的無線電訊框與感知批次各自擁有獨立的 `max_frames` 額度，藉此避免過長的符號步長累積在第一個 MTI 前通道可用之前，就把批次額度耗盡。該額度由節點層級資料集內的所有角色共用。

記錄器永遠不會阻塞無線電訊號產生器 (radio producers)。因此，執行同步感知通道的 BS 最後可能會以 `complete_with_drops`（帶有遺失的完成）狀態結束；已提交的記錄依然有效，且可透過事件紀錄與索引來查看資料遺失的缺口。

## 離線距離-都卜勒處理 (Offline Range-Doppler)

`offline/RD.py` 實作了以下功能：

- 具備趨近於零 TX 遮罩的安全元素級 TX 解調；
- OpenISAC 八階 MTI 串聯濾波器；
- 對稱的漢明窗 (Hamming windows)；
- 相容於 FFTW 的未正規化距離 IFFT 與都卜勒 FFT；
- 原生或移位的都卜勒排序；
- 單站或雙站的距離/速度軸；
- 可選的 OpenISAC 後端振幅正規化。

當要與執行階段的 MTI 輸出進行比對時，請在按時間順序處理的批次之間重複使用 `OpenISACMTIFilter`，因為 C++ 濾波器會在批次之間保留其 IIR（無限脈衝響應）狀態。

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

## 驗收測試 (Acceptance tests)

無相依性的資料集測試：

```bash
cmake -S . -B build-core \
  -DOPENISAC_OFFLINE_CORE_ONLY=ON \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build-core -j
ctest --test-dir build-core --output-on-failure
```

完整的 OpenISAC 執行環境與 Python RD 互通性測試：

```bash
cmake -S . -B build \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Debug
cmake --build build -j
ctest --test-dir build --output-on-failure
```

有界限的端到端模擬器擷取測試：

```bash
bash offline/tests/run_phase2_sim_capture.bash \
  build \
  /tmp/openisac-phase2-capture \
  4
```

模擬器腳本會在 `ChannelSimulator` 執行前將 BS 與 UE 停止，以便讓記錄器的佇列完全排空，並順利完成 `dataset.json` 的定稿。

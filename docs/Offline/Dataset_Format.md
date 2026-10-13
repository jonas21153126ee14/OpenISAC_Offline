# OpenISAC Offline Dataset Format

> Schema：`openisac-offline-dataset`  
> Recorder version：`1.1`；無損壓縮儲存 version：`2.0`
> Byte order：little-endian  
> JSON encoding：UTF-8

## 1. Scope

本文件定義 OpenISAC Offline Dataset 的目錄、檔名、dtype、shape、axis、metadata 與驗證規則。

核心原則：

- 一個 committed frame directory 是可獨立驗證的 transaction。
- 大型數值資料使用 binary 或 NPY，不使用 CSV／TXT。
- 檔名代表固定 processing stage。
- TX reference 必須保存 provenance。
- 本機 capture index 與跨 node identity 分開。

### 無損壓縮儲存（Dataset v2.0）

錄製結束後使用 `scripts/compact_recording.py`。C++ Recorder 仍輸出 v1.1，
壓縮不進入即時收發執行緒。新 Loader 同時讀取 v1.1 與 v2.0；舊 Loader
會依 major version 拒絕 v2.0。Frame metadata 維持 v1.1，完全保留原位元組。

```bash
python3 scripts/compact_recording.py compact /data/run/bs /data/compact/bs
python3 scripts/check_recording.py /data/compact/bs --output /data/compact_check.json
python3 scripts/compact_recording.py verify /data/compact/bs
python3 scripts/compact_recording.py restore /data/compact/bs /data/restored/bs
```

- 每次處理一個 Dataset；BS/UE 各自轉換，放在共同目錄後仍可執行兩端配對檢查。
- `storage.json` 保存所有原始檔案的長度與 SHA-256，以及原始 `dataset.json`
  的 base64 位元組。v2 header 保存 `storage.json` 的 SHA-256。
- artifact 以最大 4 MiB 原始資料分塊；`tx_bits`、`tx_coded_bits`、
  `rx_hard_bits` 使用 little-bit-order packbits，記錄原長度並檢查尾端零 padding。
  其餘資料不改 dtype、浮點位元、NPY header、axis 或 processing stage。
- 每塊使用 Zstd（含 checksum），若壓縮變大則保存未壓縮內容。以儲存內容
  SHA-256 定址 `objects/`，共用前再次逐位元組比對；不同 frame 仍保留獨立身份。
- 每塊檢查儲存長度/雜湊、還原長度/雜湊；每檔再驗證完整還原長度/雜湊，
  防止缺塊、調序、截斷與同長度損毀。設定、事件、index、stats、metadata 原檔也驗證。
- `DatasetLoader` 開啟壓縮資料時執行全量完整性檢查；讀取時僅將要求的 artifact
  解壓到 RAM，不建立整份未壓縮磁碟快取。壓縮 artifact 的 `mmap_mode` 不生效。
- 保留 `status`、recording counters、index 的歷史 `bytes`（錄製時大小）。
  實際壓縮容量另列 `storage_integrity.stored_bytes`；不放寬 `health_ok`、
  packet_sequence、raw coverage、CPI 或 `--require-analysis-ready` 的門檻。
- 目的地必須不存在且位於來源以外。暫存目錄完整驗證及原檔逐 byte 比對後才
  rename 發布；失敗不發布、不刪來源。還原也逐檔讀回驗證後才發布。
- 轉換前保守預留完整原始容量另加至少 64 MiB 或 10% 的空間；不使用樂觀
  壓縮率降低錄製前的容量預算。轉換完成仍保留來源，來源清理由使用者另行決定。

直接開啟 `.bin/.npy` 的外部工具請先 `restore`，或改用 `DatasetLoader`。
- OpenISAC C++ 內部的 `[symbol][subcarrier]` 在檔案中轉為規格統一的 `[subcarrier][symbol]`。

## 2. Canonical directory tree

```text
<dataset_id>/
└── <dataset_id>
    ├── dataset.json
    ├── index.jsonl
    ├── events.jsonl
    ├── recorder_stats.json
    ├── configs/
    │   ├── BS.yaml
    │   └── UE.yaml
    └── nodes/
        ├── bs0/
        │   ├── node.json
        │   └── roles/
        │       ├── bs_downlink_tx/
        │       │   └── frames/
        │       │       └── frame000000123/
        │       ├── bs_monostatic_rx_ch0/
        │       │   └── frames/
        │       └── bs_uplink_rx/
        │           └── frames/
        └── ue0/
            ├── node.json
            └── roles/
                ├── ue_downlink_rx/
                │   └── frames/
                ├── ue_sync_search_rx/
                │   └── frames/
                ├── ue_bistatic/
                │   └── frames/
                └── ue_uplink_tx/
                    └── frames/
```

### 2.1 Naming rules

- `dataset_id`：使用者提供、在一次實驗中固定。
- `node_id`：例如 `bs0`、`ue0`、`n310_bs`。
- `role`：使用規格定義的穩定字串。
- frame directory：`frame` 加 9 位十進位 `local_capture_index`。
- `local_capture_index` 的命名範圍是 `(node_id, role)`；不同 role 可各自從 0 開始。
- frame directory 不使用 timestamp 命名。
- 暫存 transaction 以 `.partial` 開頭或結尾，Loader 必須忽略。

### 2.2 Standard roles

| Role | 意義 |
|---|---|
| `bs_downlink_tx` | BS 下行 transmitter ground truth |
| `ue_downlink_rx` | UE 下行 communication receiver |
| `ue_sync_search_rx` | UE 進入 `NORMAL` 前的 RX stream raw IQ 與同步診斷 |
| `bs_monostatic_rx_ch<N>` | BS 單站 sensing logical RX channel |
| `ue_bistatic` | UE 雙站 sensing |
| `ue_uplink_tx` | UE 上行 transmitter ground truth |
| `bs_uplink_rx` | BS 上行 communication receiver |
| `replay` | 由 Dataset Replay 產生的衍生結果 |

## 3. Dataset manifest

`dataset.json` 是 session-level manifest。

### 3.1 Required fields

```json
{
  "schema": "openisac-offline-dataset",
  "version": "1.1",
  "dataset_id": "openisac_exp_001",
  "created_utc": "2026-07-29T12:34:56.123456Z",
  "status": "recording",
  "endianness": "little",
  "complex_layout": "interleaved_iq",
  "grid_axis_order": ["subcarrier", "ofdm_symbol"],
  "git_commit": "unknown",
  "git_dirty": null,
  "build_type": "Release",
  "compiler": "GNU 13.2.0",
  "recorder_version": "1.1.0",
  "nodes": ["bs0", "ue0"]
}
```

### 3.2 Status

允許值：

- `recording`
- `complete`
- `complete_with_drops`
- `failed`

`status` 只描述 session；每個 frame 仍需自己的 transaction status。

## 4. Node manifest

`node.json` 描述單一 process host／radio node。

```json
{
  "node_id": "bs0",
  "application": "BS",
  "hostname": "lab-bs",
  "radio_backend": "uhd",
  "device_args_redacted": "type=n3xx,...",
  "clock_source": "external",
  "time_source": "external",
  "sample_rate_hz": 50000000.0,
  "config_snapshots": {
    "BS.yaml": {
      "path": "../../configs/BS.yaml",
      "sha256": "<hex>"
    },
    "UE.yaml": {
      "path": "../../configs/UE.yaml",
      "sha256": "<hex>"
    }
  }
}
```

若 `device_args` 含網路、序號或實驗室敏感資訊，可在公開 Dataset 使用 redacted copy；原始、私有 manifest 仍應保存完整設定。

## 5. Frame directory

完整 communication RX frame 範例：

```text
frame000000123/
├── metadata.json
├── rx_raw_iq.bin
├── rx_symbol_grid.npy
├── rx_equalized_grid.npy
├── channel_est.npy
├── channel_anchor_symbols.npy
├── llr.npy
└── decoded_payload.bin
```

完整 transmitter frame 範例：

```text
frame000000123/
├── metadata.json
├── tx_payload.bin
├── tx_bits.bin
├── tx_coded_bits.bin
├── tx_qpsk_indices.npy
├── tx_symbol_grid.npy
├── tx_resource_type.npy
└── tx_raw_iq.bin
```

單站 sensing paired frame 範例：

```text
frame000000123/
├── metadata.json
├── tx_symbol_grid.npy
├── rx_raw_iq.bin
├── rx_symbol_grid.npy
├── sensing_channel_pre_mti.npy
├── sensing_channel_post_mti.npy
├── rd_complex.npy
├── range_axis_m.npy
└── velocity_axis_mps.npy
```

## 6. Artifact catalog

### 6.1 Raw IQ

| File | Dtype | Shape | Required by |
|---|---|---|---|
| `tx_raw_iq.bin` | little-endian float32 I/Q interleaved | `2 * sample_count` scalar floats | full TX profile |
| `rx_raw_iq.bin` | little-endian float32 I/Q interleaved | `2 * sample_count` scalar floats | full RX／sensing profile |

解碼方式：

```python
raw = np.fromfile(path, dtype="<f4")
assert raw.size % 2 == 0
iq = raw[0::2] + 1j * raw[1::2]
iq = iq.astype(np.complex64, copy=False)
```

Metadata 必須包含：

- `sample_count`
- `contains_cp`
- `contains_full_frame`
- `contains_full_duplex_period`
- `digital_scale`
- `sample_rate_hz`
- `first_sample_index`
- `radio_time_ns`

上行 role（`ue_uplink_tx`、`bs_uplink_rx`）另外必須提供
`duplex_period`：

```json
{
  "active_window_offset_samples": 103680,
  "active_window_sample_count": 10368,
  "timing_advance_samples": -10,
  "rx_alignment_shift_samples": 0,
  "waveform_enabled": true,
  "idle_waveform": "random_qpsk"
}
```

TDD raw IQ 保存完整 duplex period，active window 指出真正的 uplink samples；FDD
的 offset 為 `0`，count 等於完整 period sample count。BS RX 不適用的 TX-only
欄位使用 `null`。

### 6.2 Grids

| File | Dtype | Canonical shape | Stage |
|---|---|---|---|
| `tx_symbol_grid.npy` | `<c8` | `(N, M)` | resource mapping 後、IFFT 前 |
| `rx_symbol_grid.npy` | `<c8` | `(N, M)` | CP removal + FFT 後、equalization 前 |
| `rx_equalized_grid.npy` | `<c8` | `(N, M)` | channel equalization／phase correction 後 |

其中：

- axis 0：subcarrier，長度 `N = fft_size`。
- axis 1：OFDM symbol，長度 `M = num_symbols`。
- FFT index 預設是 native FFT order：`[0, 1, ..., N/2-1, -N/2, ..., -1]`。
- 若資料已 `fftshift`，metadata 必須明確標記 `fft_index_order: "fftshift"`。

OpenISAC C++ `SymbolVector` 是 `(M, N)` 的 nested vectors。轉成 Dataset 時必須在 recorder writer thread 轉置，不得只修改 metadata 假裝已轉置。

### 6.3 Bits、payload 與 symbol indices

| File | Dtype／encoding | 定義 |
|---|---|---|
| `tx_payload.bin` | raw bytes | application 或 internal measurement payload |
| `tx_bits.bin` | uint8，每 byte 為 0 或 1 | 送入 channel encoder 的 information-bit reference |
| `tx_coded_bits.bin` | uint8，每 byte 為 0 或 1 | 實際映射到 payload RE 的 coded-bit stream |
| `tx_qpsk_indices.npy` | `<u1` | QPSK index 0–3，順序與 payload RE mapping 一致 |
| `decoded_payload.bin` | raw bytes | receiver decode output |
| `rx_hard_bits.bin` | uint8，每 byte 為 0 或 1 | demapper hard decision，可選 |

Bit order 固定：

- 一個 byte 轉 bits 時使用 MSB-first，除非 artifact metadata 明確覆寫。
- QPSK index 到 bit pair 的 mapping 必須由 `constellation.json` 或 metadata 中的 mapping table 定義。
- `tx_bits.bin` 不包含為了檔案對齊而填入的 padding bytes。

### 6.4 Resource map

`tx_resource_type.npy`：

- dtype：`uint8`
- shape：`(N, M)`

建議 enum：

| Value | Resource |
|---:|---|
| 0 | unused／zero |
| 1 | payload |
| 2 | comb pilot |
| 3 | main ZC sync |
| 4 | second ZC sync |
| 5 | CFO training |
| 6 | mid-frame full-band pilot |
| 7 | sensing pilot |
| 8 | TDD guard |
| 9 | opposite-link window |
| 255 | unknown／future |

即使可由 YAML 重建，full research profile 仍建議保存 resource map，避免 loader 重複實作 C++ priority rules。

### 6.5 Channel

`channel_est.npy`：

- dtype：`<c8`
- shape 可為：
  - `(N,)`：單一 sync-derived channel estimate。
  - `(A, N)`：`A` 個 channel anchors。

若 shape 為 `(A, N)`，必須有：

```text
channel_anchor_symbols.npy
```

其 dtype 為 `<i4`，shape 為 `(A,)`，值是 frame 內 OFDM symbol index。

Communication channel metadata：

```json
{
  "estimator": "sync_lmmse",
  "stage": "pre_equalizer",
  "fft_index_order": "native",
  "calibration_applied": false
}
```

### 6.6 LLR

| File | Dtype | 說明 |
|---|---|---|
| `llr.npy` | `<f4` | floating-point LLR |
| `llr_i16.npy` | `<i2` | fixed-point LLR |

Metadata 必須包含：

- `llr_convention`：例如 `positive_means_bit_0`。
- `bit_order`。
- `scale`。
- `noise_variance`。
- `resource_order`。
- `fixed_point_scale`，若使用 int16。

### 6.7 Sensing channel 與 RD

| File | Dtype | Shape | Stage |
|---|---|---|---|
| `sensing_channel_pre_mti.npy` | `<c8` | `(K, N)` | TX de-modulation／channel estimate 後 |
| `sensing_channel_post_mti.npy` | `<c8` | `(K, N)` | MTI 後、range/Doppler transform 前 |
| `rd_complex.npy` | `<c8` | `(D, R)` | Doppler FFT × range IFFT 後 |
| `rd_magnitude_db.npy` | `<f4` | `(D, R)` | display／CFAR magnitude |
| `range_axis_m.npy` | `<f8` | `(R,)` | range axis |
| `velocity_axis_mps.npy` | `<f8` | `(D,)` | radial velocity axis |

`K` 是實際使用的 slow-time symbols，可能與 frame 的 `M` 不同。Metadata 必須保存：

- selected symbol indices
- symbol stride
- selected subcarrier indices／mask
- range FFT size
- Doppler FFT size
- windows
- MTI mode
- calibration
- monostatic／bistatic mode
- carrier frequency

修正後 monostatic 錄影另含以下向後相容的 `sensing` 欄位：

- `tx_reference_scale`：paired radio frame 的邏輯 TX grid 相對基準波形之整體 digital amplitude 倍率。原始 grid 未套用此倍率；channel estimate 的 reference 必須套用。舊資料省略時為 1。
- `tx_backoff_compensated`：sensing batch 已扣除該 digital backoff 時為 `true`；不能再對 pre/post-MTI channel 重複補償。這不代表實體 RF gain 已校準。
- `mti_initialization`：`first_sample_constant` 表示 runtime MTI 以第一個慢時間樣本為固定 DC reference，跨 batch 保留；`zero` 或省略代表舊零初值。存在 `sensing_channel_post_mti` 時優先使用該實錄資料；只有 pre-MTI 的中途錄影仍缺少錄製前的 filter state，不能宣稱完全重現 runtime。

## 7. Frame metadata

`metadata.json` 是每個 frame 的權威描述。

### 7.1 Complete example

```json
{
  "schema": "openisac-offline-frame",
  "version": "1.1",
  "status": "complete",
  "dataset_id": "openisac_exp_001",
  "node_id": "ue0",
  "role": "ue_downlink_rx",
  "link_direction": "downlink",
  "local_capture_index": 123,
  "identity": {
    "air_frame_seq": null,
    "frame_start_symbol_index": null,
    "radio_time_ns": 8123456789000,
    "first_sample_index": 406172839450,
    "generation": 4,
    "host_time_ns": 1785328496123456789
  },
  "ofdm": {
    "fft_size": 1024,
    "cp_length": 128,
    "num_symbols": 100,
    "sync_pos": 1,
    "sample_rate_hz": 50000000.0,
    "bandwidth_hz": 50000000.0,
    "fft_index_order": "native"
  },
  "rf": {
    "center_frequency_hz": 2400000000.0,
    "rx_gain_db": 10.0,
    "clock_source": "external",
    "time_source": "external"
  },
  "waveform": {
    "modulation": "QPSK",
    "constellation_normalization": "unit_average_power",
    "channel_code": "LDPC",
    "ldpc_k": 504,
    "ldpc_n": 1008,
    "duplex_mode": "tdd"
  },
  "receiver": {
    "alignment_samples": 0,
    "channel_estimator": "sync_lmmse",
    "equalizer": "mmse",
    "channel_tracking": "pilot_phase",
    "cfo_rad_per_symbol": 0.0012,
    "sfo_phase_slope": -0.00003,
    "noise_variance": 0.012
  },
  "provenance": {
    "tx_grid_source": null,
    "rx_grid_stage": "post_fft_pre_equalizer",
    "channel_stage": "pre_equalizer"
  },
  "seeds": {
    "midframe_pilot_seed": 1296453708,
    "measurement_prbs_seed": 90,
    "random_padding_seed": null
  },
  "configs": {
    "BS.yaml": {
      "path": "../../../../../../configs/BS.yaml",
      "sha256": "<hex>"
    },
    "UE.yaml": {
      "path": "../../../../../../configs/UE.yaml",
      "sha256": "<hex>"
    }
  },
  "artifacts": {
    "rx_raw_iq": {
      "path": "rx_raw_iq.bin",
      "dtype": "<f4-iq-interleaved",
      "sample_count": 115200
    },
    "rx_symbol_grid": {
      "path": "rx_symbol_grid.npy",
      "dtype": "<c8",
      "shape": [1024, 100],
      "axes": ["subcarrier", "ofdm_symbol"]
    },
    "channel_est": {
      "path": "channel_est.npy",
      "dtype": "<c8",
      "shape": [1024],
      "axes": ["subcarrier"]
    }
  },
  "build": {
    "git_commit": "unknown",
    "build_type": "Release",
    "build_timestamp_utc": "2026-07-29T10:00:00Z",
    "recorder_version": "1.1.0"
  }
}
```

### 7.2 Pre-sync stream metadata（v1.1）

`ue_sync_search_rx` 使用 `record_kind: sync_search_batch`。`stream` 保存 batch 完整性、每次
`recv()` 的樣本數、錯誤與時間；`sync_search` 保存 ZC peak/average/位置/門檻、secondary-sync、
CFO-training、CFO 與 alignment 判斷。若 stream read 只有 metadata 而無樣本，frame 可不含
`rx_raw_iq`，但 `transferred_sample_count` 必須為 0。

### 7.3 Null semantics

無法取得的值使用 JSON `null`，不得：

- 寫成 `0` 假裝是真實 frame index。
- 寫成空字串。
- 完全省略 required identity key。

## 8. Provenance rules

`tx_grid_source` 允許值：

| Value | 可當 SER ground truth |
|---|---|
| `transmitter_ground_truth` | 是 |
| `known_reference` | 僅限 sync／pilot／sensing pilot |
| `ue_hard_decision_reconstruction` | 否 |
| `receiver_soft_estimate` | 否 |
| `synthetic_replay` | 視 replay manifest |

Phase 4 replay 不得改寫來源 frame。IQ 與 grid replay 必須保留來源
`node_id`、role、`local_capture_index`、identity 與 duplex active window，並在
衍生報告中明確標示 replay mode。若未來將 DSP 結果物化成 Dataset frame，該
frame 使用 `role: replay`、`link_direction: derived`，且 provenance 必須指回
來源 Dataset、node、role 與 local capture index；不得冒充 transmitter ground
truth 或原始 receiver artifact。

`rx_grid_stage` 允許值：

- `post_fft_pre_equalizer`
- `post_equalizer`
- `post_phase_tracking`
- `unknown`

檔名已定義固定 stage 時，metadata 必須與檔名一致。

## 9. Config snapshots

每次 Dataset 的 `configs/BS.yaml` 與 `configs/UE.yaml`：

- 必須是啟動時讀取內容的 snapshot。
- 不得在 capture 過程隨 repository 檔案改變。
- 必須有 SHA-256。
- Dataset 內只保存一份；每個 frame 的 `metadata.json.configs` 使用相對路徑引用。
- 相對路徑不得離開 Dataset 根目錄的 `configs/`。
- Loader 仍相容舊版 frame-local `config/` copy／hard link，但新 Recorder 不再產生。

若某 node 無法取得另一端 YAML：

- metadata 中仍保留該 key。
- `path` 設為 `null`。
- `sha256` 設為 `null`。
- session status 標示 reproducibility warning。

不得複製任意「看起來相近」的 template 代替真正 config。

## 10. Index

`index.jsonl` 每行一個 committed frame：

```json
{"node_id":"ue0","role":"ue_downlink_rx","local_capture_index":123,"path":"nodes/ue0/roles/ue_downlink_rx/frames/frame000000123","radio_time_ns":8123456789000,"air_frame_seq":null,"generation":4,"bytes":2501120,"artifacts":["rx_raw_iq","rx_symbol_grid","channel_est"],"committed_utc":"2026-07-29T12:35:01.001Z"}
```

規則：

- 只在 frame directory atomic commit 成功後 append。
- 一行必須是完整 JSON object。
- duplicate `(node_id, role, local_capture_index)` 是 validation error。
- index 順序不代表跨 role 的時間順序。

## 11. Events

`events.jsonl` 用來保存非 frame transaction：

```jsonl
{"event":"recorder_queue_drop","node_id":"ue0","role":"ue_downlink_rx","local_capture_index":124,"host_time_ns":1785328496123999999,"queue_depth":8}
{"event":"tx_blank_frame","node_id":"bs0","role":"bs_downlink_tx","air_frame_seq":9001,"radio_time_ns":9000000000}
{"event":"generation_reset","node_id":"ue0","old_generation":4,"new_generation":5,"reason":"hard_resync"}
{"event":"rx_overflow","node_id":"ue0","radio_time_ns":8123456790000,"count":1}
{"event":"pairing_miss","node_id":"bs0","role":"bs_monostatic_rx_ch0","frame_seq":9002,"side":"rx"}
```

Standard event names：

- `recorder_queue_drop`
- `writer_error`
- `disk_low`
- `tx_blank_frame`
- `tx_partial_send`
- `tx_frame_skip`
- `rx_overflow`
- `rx_partial_frame`
- `pairing_miss`
- `generation_reset`
- `stream_restart`
- `recording_started`
- `recording_stopped`

## 12. Frame matching

### 12.1 Same process／paired sensing

優先使用：

```text
(frame_seq, pairing_generation, logical_channel_id)
```

### 12.2 BS TX to UE RX

依可用能力排序：

1. Protocol-carried air frame identity。
2. Shared radio clock timestamp。
3. Calibrated linear mapping：

   ```text
   ue_radio_time = a * bs_radio_time + b
   ```

4. Manual integer frame offset。

Matching report 必須保存 `a`、`b`、residual、unmatched frames 與使用方法。

### 12.3 Forbidden assumption

下列 join 不可靠：

```text
bs.local_capture_index == ue.local_capture_index
```

除非 matching report 已證明兩者同源且無 drop。

## 13. Derived datasets

Offline analyzer 產生的結果不得修改原始 frame directory。使用：

```text
derived/
└── <analysis_id>/
    ├── analysis.json
    ├── frame_index.jsonl
    └── ...
```

`analysis.json` 必須包含：

- input dataset ID／version
- input frame identities
- analyzer git commit
- parameters
- timestamp
- output artifacts

## 14. Validation rules

Validator 至少檢查：

### 14.1 Structural

- `dataset.json` 存在。
- schema major version 可支援。
- index path 存在且位於 dataset root 內。
- frame directory name 與 metadata index 一致。
- 不讀取 `.partial`。

### 14.2 Binary

- IQ file size 等於 `sample_count * 2 * 4`。
- uint8 bit files只包含 0 或 1。
- NPY dtype 與 metadata 一致。
- grid shape 等於 `(fft_size, num_symbols)`。
- channel subcarrier axis 等於 `fft_size`。

### 14.3 Semantic

- transmitter role 的 `tx_grid_source` 是 ground truth。
- `rx_symbol_grid.npy` stage 是 pre-equalizer。
- TDD resource map 與 duplex metadata 不矛盾。
- config file hash 正確。
- `status: complete` 的 required artifacts 全部存在。

### 14.4 Cross-artifact

- `tx_qpsk_indices` 長度等於 payload RE 中有實際 coded data 的數量。
- `tx_coded_bits` 長度與 modulation bits per symbol 一致。
- LLR 長度與 payload RE × bits per symbol 一致。
- RD axes 長度與 RD shape 一致。

## 15. Compatibility policy

### Version 1.x

允許：

- 新增 optional metadata。
- 新增 optional artifacts。
- 新增 role。
- 新增 event name。

不允許：

- 改變現有檔名的 stage 語意。
- 改變 grid axis order。
- 改變 bit byte encoding。
- 改變 IQ I/Q order。

上述變更需要 Dataset 2.0。

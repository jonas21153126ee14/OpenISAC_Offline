# Phase 3：上行通訊擷取（繁體中文）

## 1. 目標

Phase 3 將 Dataset v1 擷取延伸到 UE → BS 的上行鏈路，完成下列兩個 runtime
hook：

- `UplinkTxEngine`：保存 UE 上行 transmitter ground truth、QPSK resource grid 與
  完整 duplex-period TX IQ。
- `UplinkRxEngine`：保存 BS 上行完整 RX period、pre-EQ grid、channel estimate、
  post-EQ grid 與 LLR。
- TDD 與 FDD 必須分別以 `ChannelSimulator + BS + UE + UDP traffic` 驗收。

Phase 3 不包含 Replay；Replay 是 Phase 4。

## 2. 前置成果與本階段稽核修正

Phase 3 以 Phase 0～2 的 Dataset、writer、communication capture 與 sensing capture
為基礎。本次重新稽核同時補上四個舊測試沒有涵蓋的問題：

1. `offline.__all__` 原先被 RD exports 覆寫，現在改為保留 Phase 0／1 exports 並附加
   RD exports。
2. `scripts/sensing_viewer` 原先缺少 package 入口，現在提供 lazy `main()`。
3. Phase 2 runner 原先假設 build directory 一定位於 repository 內，現在會由腳本
   自身位置解析 repository root。
4. `tx_only`／`rx_only` 原先只表示 artifact default，hook 並未真正隔離方向；現在
   `captures_tx()`／`captures_rx()` 會正確關閉相反方向 hook。
5. 下行與上行若共用同一個 `local_capture_index` counter，Loader 會在各 role 看到
   假 gap；現在兩個 communication role 使用各自的 local index sequence。

此外，程式可用 `OPENISAC_ASSET_DIR` 指定 LDPC matrix 所在目錄，因此 build 放在
`/tmp` 時仍能執行 BS／UE。Phase 3 runner 會自動設定此變數。

## 3. Runtime 結構

```text
UE UplinkTxEngine
├─ UDP receive / LDPC encode
├─ QueuedUplinkPacket
│  ├─ encoded QPSK indices
│  └─ payload / information bits / coded bits provenance
├─ _build_period_buffer()
│  ├─ compact UL frequency grid
│  ├─ IFFT + CP
│  └─ full duplex-period IQ
└─ TX completion
   ├─ air_frame_seq / radio time
   ├─ timing advance / RX alignment shift
   └─ RecorderManager::submit()

BS UplinkRxEngine
├─ RX ingest: full duplex-period samples + frame identity
├─ _process_frame()
│  ├─ active UL window extraction
│  ├─ CP removal + FFT → pre-EQ grid
│  ├─ sync LS/Wiener channel estimate
│  ├─ equalization → post-EQ grid
│  └─ payload-resource LLR
└─ RecorderManager::submit()
```

Ground truth 跟著 `_packet_buffer` item 移動，不使用容易失去對齊的平行 queue。
Recorder 只會在完整 TX send 且 uplink waveform gate 已開啟時提交 UL TX frame。

## 4. Dataset 結構

同一節點仍使用單一 Dataset；下行與上行以 role 分開：

```text
phase3_ue_tdd/
└─ nodes/ue0/roles/
   ├─ ue_downlink_rx/frames/
   └─ ue_uplink_tx/frames/
      └─ frame000000NNN/
         ├─ metadata.json
         ├─ tx_raw_iq.bin
         ├─ tx_symbol_grid.npy
         ├─ tx_resource_type.npy
         ├─ tx_qpsk_indices.npy
         ├─ tx_payload.bin          # 有 UDP packet 時
         ├─ tx_bits.bin             # 有 UDP packet 時
         └─ tx_coded_bits.bin       # 有 UDP packet 時

phase3_bs_tdd/
└─ nodes/bs0/roles/
   ├─ bs_downlink_tx/frames/
   └─ bs_uplink_rx/frames/
      └─ frame000000NNN/
         ├─ metadata.json
         ├─ rx_raw_iq.bin
         ├─ rx_symbol_grid.npy
         ├─ rx_equalized_grid.npy
         ├─ channel_est.npy
         ├─ channel_anchor_symbols.npy
         └─ llr.npy 或 llr_i16.npy
```

`max_frames` 對 downlink communication、uplink communication 與 sensing batch 使用
獨立額度。這可避免常駐的下行 hook 在 UE 完成同步前就吃完所有 frame 額度。
`local_capture_index` 以 `(node_id, role)` 為命名範圍；因此 downlink 與 uplink role
都會各自從 `frame000000000` 開始，Loader 不會把另一個 role 的 frame 誤判成 gap。

## 5. 上行 metadata

上行 frame 的穩定 role 與方向為：

| 節點 | role | `link_direction` |
|---|---|---|
| UE | `ue_uplink_tx` | `uplink` |
| BS | `bs_uplink_rx` | `uplink` |

`metadata.json` 另有 `duplex_period`：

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

- TDD：raw IQ 是完整 100-symbol duplex period；active window 是其中的 uplink
  symbols，window 外必須為零。
- FDD：active offset 為 `0`，active count 等於完整 raw IQ sample count。
- BS RX 不適用的 TX-only 欄位會是 `null`。
- DatasetLoader 會驗證 role 與 `link_direction` 的唯一合法對應，並要求上行 role
  具有合法 `duplex_period`。

## 6. 測試環境

測試必須在 Ubuntu repository root 執行，例如：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline
```

必要條件：

- Ubuntu 依賴與專案原有 build toolchain 已安裝。
- `numpy` 可由 `/usr/bin/python3` 匯入。
- repository root 具有 `LDPC_504_1008.alist` 與
  `LDPC_504_1008_G_fromH.alist`。
- 測試期間 port `50002` 與模擬器使用的 shared-memory session 沒有被其他程序占用。

## 7. Python 與核心格式測試

```bash
python3 -B -m unittest discover \
  -s offline/tests \
  -p 'test_*.py'
```

目前預期 `61` 項 Python tests 全部通過。Phase 3 相關新增覆蓋：

- package exports 與 sensing viewer 入口。
- role → link direction mapping。
- UE／BS uplink roles writer → NumPy → DatasetLoader interop。
- downlink／uplink 各自的 `max_frames` 額度。
- `tx_only`／`rx_only` hook gating。

Core-only：

```bash
cmake -S . -B build-phase3-core \
  -DOPENISAC_OFFLINE_CORE_ONLY=ON \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Debug
cmake --build build-phase3-core --parallel
ctest --test-dir build-phase3-core --output-on-failure
```

預期 `6/6`。

## 8. 完整 Debug／Release 測試

Debug：

```bash
cmake -S . -B build-phase3-debug \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Debug
cmake --build build-phase3-debug --parallel
ctest --test-dir build-phase3-debug --output-on-failure
```

Release：

```bash
cmake -S . -B build-phase3-release \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Release
cmake --build build-phase3-release --parallel
ctest --test-dir build-phase3-release --output-on-failure
```

兩者都預期 `7/7`。

## 9. TDD 端到端測試

Output directory 必須尚不存在：

```bash
bash offline/tests/run_phase3_sim_capture.bash \
  build-phase3-debug \
  ./build-phase3-debug/tmp/phase3-tdd-run001 \
  tdd \
  8
```

參數為：

```text
BUILD_DIR NEW_OUTPUT_DIR tdd|fdd [RUN_SECONDS]
```

腳本會：

1. 由 `config/BS_Sim_Duplex.yaml`、`config/UE_Sim_Duplex.yaml` 產生 runtime
   YAML。
2. 關閉非本測試必要的 sensing output。
3. 將 acceptance channel 設為 CFO 0、關閉 predictive delay，避免 CFO 與 SRO
   模型不一致造成非決定性的 UE lock。
4. 啟動 ChannelSimulator、BS、UE。
5. 向 UE port `50002` 持續傳送 deterministic UDP payload。
6. 以 SIGINT 停止 BS／UE並排空 recorder，再停止 simulator。
7. 自動執行 `validate_phase3_capture.py --duplex-mode tdd`。

TDD 成功輸出應同時出現 `ue_uplink_tx.frames > 0`、
`bs_uplink_rx.frames > 0`，且 `payload_frames > 0`。

## 10. FDD 端到端測試

使用新的 output directory：

```bash
bash offline/tests/run_phase3_sim_capture.bash \
  build-phase3-release \
  ./build-phase3-release/tmp/phase3-fdd-run001 \
  fdd \
  8
```

腳本會同時修改 BS／UE 的 `duplex_mode`，validator 會要求 FDD active window
覆蓋整個 period。

## 11. 手動重新驗證既有 Dataset

```bash
python3 -B offline/tests/validate_phase3_capture.py \
  ./build-phase3-debug/tmp/phase3-tdd-run001/phase3_bs_tdd \
  ./build-phase3-debug/tmp/phase3-tdd-run001/phase3_ue_tdd \
  --duplex-mode tdd
```

Validator 不只檢查檔案存在，還會：

- 執行 `DatasetLoader.validate()`。
- 檢查 committed/index 數量、`.partial`、writer failures 與 queue drops。
- 由 `tx_symbol_grid` 重做 IFFT、OpenISAC scaling 與 CP，對照 TX IQ active
  window。
- 由 BS RX IQ active window重做 CP removal 與 FFT，對照 pre-EQ grid。
- 檢查 TX packet 到 payload／information bits／coded bits／QPSK 的完整 mapping。
- 檢查 channel shape、anchor、LLR finite 與 TDD／FDD window invariant。

## 12. Phase 3 成功定義

下列條件必須全部成立：

1. Python tests 全部通過。
2. Core-only CTest `6/6`。
3. Debug 與 Release 完整 CTest 都是 `7/7`。
4. TDD runner exit code 為 `0`，UE TX 與 BS RX 均有上行 frame。
5. FDD runner exit code 為 `0`，UE TX 與 BS RX 均有上行 frame。
6. 至少一個 UE UL TX frame 有真正 UDP payload ground truth。
7. TX IFFT/CP 重建與 RX CP-removal/FFT 重建都在 validator tolerance 內。
8. `writer_failures == 0`、`frames_dropped_queue_full == 0`。
9. 沒有殘留 `.partial.*`，Dataset 不停在 `recording`。
10. Recorder disabled 時原有 radio 行為與輸出不變。

## 13. 常見問題

| 現象 | 檢查方向 |
|---|---|
| `Failed to open alist` | 使用 runner，或設定 `OPENISAC_ASSET_DIR` 為 repository root |
| UE Dataset 無 `ue_uplink_tx` | UE 尚未取得 downlink lock；確認啟動順序為 simulator → BS → UE |
| 只有 idle frame | 先啟動 UDP sender，或提高 `start_frame` 延後 capture |
| TDD window 驗證失敗 | 檢查 `symbol_start`、`symbol_count`、`guard_symbols` 與完整 period IQ |
| FDD window 驗證失敗 | FDD 應為 offset `0` 且 active count 等於 raw IQ sample count |
| `complete_with_drops` | 檢查 recorder stats、events、queue capacity、磁碟與 VM CPU |
| Output directory 已存在 | 每次使用新的 run ID；runner 為避免覆寫會拒絕重用 |

Phase 3 完成後，下一階段是 [Phase 4 Replay](Phase4_Replay_zh-TW.md)：IQ replay、grid replay、receiver DSP
adapter 與 simulation regression。

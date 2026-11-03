# 通訊 CSI 切換：實作與 VMware 驗證（2026-10-28）

已保留先前星座／功率／感測修正，新增 YAML 選擇 `uplink_reciprocity`／`downlink_feedback`；Uplink 關閉時不施加通訊 BER 約束。兩種來源共用求解器，缺失／過期／識別不符時保留原配置，不混用來源。詳細設定見 [README](README.md#通訊-csi-來源重新啟動生效)。

## 編譯與驗證

- VMware Ubuntu、GCC 13.3、Release：BS／UE／ChannelSimulator 完整編譯成功。
- CTest：25 項通過，1 項 `LdpcWorkerStartupInt16` 因建置條件略過；不是 26 項均執行。
- Python：CSI metadata 正反案例、YAML 編輯器與既有功率檢查共 8 項通過。
- 過期故障（BS 時效 1 ms）：UE 有回傳，BS 拒絕，不產生或啟用新配置；原始 payload 仍可解碼。
- 來源不一致故障：BS 選下行回傳、UE 選互易性；BS 保留配置、記錄缺失，未偷用上行 CSI。
- 單元驗證涵蓋 wire 長度、分組保守值、來源隔離、功率／雜訊尺度、RX gain 抵消、未知配置／改變 TX gain／過期拒收、ACK 過期與首次 TX 前回復。
- 下列正式結果的 Dataset 驗證與錄製健康均通過；沒有錄製佇列丟失、未提交幀、writer failure 或 event loss。

## 30.72 MS/s 設定：背景求解與配置延遲

FFT 1024／CP 128／100 symbols、TDD UL 9 symbols、MF、完整星座候選集合、最低率 2 bits/RE、31×41 搜尋格、200 ms 求解預算。CSI 間隔 128 幀、時效 512 幀且 2000 ms。通訊是獨立單位 tap＋AWGN（-70 dBFS），CFO/SRO=0；感測仍保留兩個目標。使用傳統 ZC acquisition，關閉獨立時鐘追蹤，限定此測試基準。

| 模式 | 求解中位／最大 ms | CSI 可用至完整 TX 中位／最大 ms | BS 生效配置數 | 結果 |
|---|---:|---:|---:|---|
| sensing_only | 13.81 / 15.72 | 不適用 | 3 | PASS |
| uplink_reciprocity | 19.33 / 23.21 | 759.8 / 794.6 (2 次) | 2 | PASS |
| downlink_feedback | 17.48 / 19.60 | 559.0 / 1314.3 (3 次) | 3 | PASS |

下行延遲從 **BS 收到 UE 回傳**起算；互易性從 **BS 上行 CSI 快照可用**起算，並非 UE 下行回傳延遲。終點是新 plan 的首次完整送幀事件，含排隊／公告／ACK，不等於單純求解。各配置也以 UE activation event 核對；樣本少，最大值不能當成最壞情況上界。

虛擬無線電有 backpressure，設定取樣率不代表 wall-clock 能持續跑滿該速率。依兩次完整 TX 生效事件估算，本次有效推進速率為 sensing_only 19.16 MS/s, uplink_reciprocity 15.87 MS/s, downlink_feedback 15.95 MS/s。因此本次證明控制邏輯與量測延遲，不宣告 N310 或 VMware 已達連續 30.72 MS/s 硬即時。

## 2 MS/s 三模式完整基準

CSI 更新 8 幀、時效 128 幀／6000 ms、每組 16 子載波，40 秒測試。此基準的通訊場景會沿用感測目標，延遲仍在 CP 內；不是純平坦通道。解碼數包含啟動／切換期間，不用它計算 BER 或吞吐率。

| 模式 | 求解中位 ms | 完全符合傳送內容的 UDP 數 | BS／UE 共同生效配置數 | Dataset |
|---|---:|---:|---:|---|
| sensing_only | 13.71 | 473 | 4 | PASS |
| uplink_reciprocity | 25.08 | 419 | 6 | PASS |
| downlink_feedback | 23.82 | 416 | 4 | PASS |

2 MS/s 下兩個通訊模式 CSI 可用至 TX 中位均約 3.12 秒；不能將這個低速測試數字直接套用正式速率。

## 單獨星座選擇基準

同一 1024 子載波、100 symbols、payload mapping／Hamming window、最低率 4 bits/RE、31×41 搜尋格；兩通訊來源用相同有效 SNR。各 31 次，去除第 1 次暖機，無並行收發負載。這些數字只計求解，不含 UE 量測、回傳、waveform 準備、ACK 或 TX。

| 模式 | 感測目標 | 中位 ms | P95 ms |
|---|---|---:|---:|
| sensing_only | MF | 11.667 | 12.424 |
| sensing_only | RF | 17.903 | 18.661 |
| uplink_reciprocity | MF | 10.947 | 12.610 |
| uplink_reciprocity | RF | 12.380 | 13.833 |
| downlink_feedback | MF | 11.345 | 13.425 |
| downlink_feedback | RF | 12.513 | 13.519 |

## 即時性與證據界限

- 即時估測額外最多取 8 個 symbols 的導頻；FFT1024／group16 回傳 344 bytes，probe 40 bytes，均未含 LDPC／OFDM 開銷。未編碼回傳合併為最新一筆；求解及編碼在背景，TX 不等待求解。
- probe 與 feedback 帶 token、量測幀、plan ID、waveform ID、RX gain、FFT 雜訊尺度；BS 對照實際發射功率／backoff。首次真正送出新配置前再查時效與 TX gain。控制／idle 幀也持續使用當前配置。
- 下行回傳目前要求 `experiment_tx_rms=0`；不支援逐幀 RMS 重標定的候選尺度界限，啟動時明確拒絕。互易性模式保留原 RMS 功能。
- 初始 30.72 MS/s 測試 `production01` 沿用 1500 m 感測目標作通訊路徑；單程延遲約 154 samples，超過 CP128。下行 CSI 回報較大殘差，BER 無可行解時正確保留配置；該次不是平坦通道成功測試，失敗記錄保留。
- `production02` 的下行控制流程與 3 次切換成功，但錄製窗口早於 CSI 暖機完成，缺 candidate metadata，故原 runner 判 FAIL；`production03` 調整錄製窗口後補驗，未放寬驗證器。
- 所有 BER 都是模型約束；模擬只核對控制流程與 payload 內容，沒有提供獨立 uncoded BER／SER sweep。沒有連接 N310，沒有實機 BER、RF 校準、硬體延遲或感測效能驗證。

## 重現與證據

```bash
cmake -S SOURCE -B BUILD -DCMAKE_BUILD_TYPE=Release -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build BUILD --parallel 4
ctest --test-dir BUILD --output-on-failure
BUILD/CsiSelectionBenchmark
python3 tests/csi_sources_sim.py --build BUILD --output NEW_DIR --seconds 40
python3 tests/csi_sources_sim.py --build BUILD --output NEW_DIR_30M --production-timing --seconds 45
python3 tests/csi_sources_sim.py --build BUILD --output NEW_DIR_EXPIRED --mode downlink_feedback --fault expired --seconds 18
python3 tests/csi_sources_sim.py --build BUILD --output NEW_DIR_MISMATCH --mode downlink_feedback --fault source_mismatch --seconds 18
```

主機證據：[validation_final.json](../../../_codex_tmp/csi_sources_20261028/validation_final.json)、[測試紀錄](../../../_codex_tmp/csi_sources_20261028/vmware_ctest.log)、[求解原始數據](../../../_codex_tmp/csi_sources_20261028/vmware_benchmark.jsonl)、[來源 SHA256](../../../_codex_tmp/csi_sources_20261028/source_sha256.json)、[編譯產物 SHA256](../../../_codex_tmp/csi_sources_20261028/binary_sha256.json)。完整錄製仍保留於 VMware `/home/jasmine/workarea/csi_sources_20261028/`，各結果 JSON 記錄精確路徑；本機摘要沒有複製大型 IQ/grid 陣列。

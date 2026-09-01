# UE 同步前 Raw IQ 完整錄製

## 啟用

請修改實際執行目錄的最新 `UE.yaml`，不要改範本：

```yaml
offline_recorder:
  enable: true
  output_dir: ./data/sync_debug
  dataset_id: sync_debug_ue_001
  node_id: ue0
  profile: isac_full
  queue_capacity_frames: 1024
  start_trigger: first_payload
  capture_pre_sync_raw_iq: true
  pre_sync_start_batch: 0
  pre_sync_max_batches: 32
  pre_sync_batch_stride: 1
  pre_sync_stop_after_normal: false
  save_raw_iq: true
  yaml_snapshots: [BS.yaml, UE.yaml]
```

`start_trigger` 只控制原有 communication/sensing role；`ue_sync_search_rx` 一律從同步搜尋期依
`pre_sync_*` 獨立選取。最新實際設定的 `enable_sec_sync_symbol: true`、
`enable_cfo_training_sequence: true` 保持不變；兩者的執行期 metric 與 training period 都會寫入 metadata。

## 設定選擇

- 首次失敗：`start=0, max=32, stride=1, stop_after_normal=false`。
- 長時間重同步：提高 `stride`，不要無限制提高 `max`。
- 每個 batch 容量為 `sync_samples × 8 bytes`；61.44 Msps 的連續 fc32 等效約 491.52 MB/s。
- batch 先存在 UE RAM；必須用 Ctrl-C/SIGINT 正常停止，強制終止或斷電無法 flush。

三份 N310 UE Recording/Fixed/Dynamic 設定已預設啟用上述 32-batch 診斷。

同一次診斷的最新 `BS.yaml` 建議使用：

```yaml
offline_recorder:
  enable: true
  output_dir: ./data/sync_debug
  dataset_id: sync_debug_bs_001
  node_id: bs0
  profile: isac_full
  start_trigger: immediate
  max_frames: 32
  save_raw_iq: true
```

BS 的 `immediate` 只需短錄 32 frames，用來證明送入 UHD 前的 baseband ZC；UE 的預同步擷取則
不受其 `first_payload` 設定影響。兩端 `dataset_id` 必須不同，`output_dir` 可指向同一實驗父目錄。

## 執行與分析

BS 的原有 `bs_downlink_tx` 同時保存實際送出的 raw IQ 與每次 `send()` metadata；UE 保存每次
`recv()` 的要求/實收樣本、UHD error、radio/host time、partial read，以及 ZC、secondary sync、
CFO training、CFO、alignment 結果；真正完成 alignment 時另寫 `ue_receiver_normal` event。

```bash
# 從 repository root 先驗證最新實際設定與 RAM/磁碟需求
python3 -B scripts/preflight_recording.py build/BS.yaml build/UE.yaml \
  --mode pair --launch-dir build

# 再到各自主機的實際執行目錄啟動，並用 Ctrl-C 正常停止
cd build
./BS
./UE

# 將兩台主機產生的 sync_debug_bs_001、sync_debug_ue_001 Dataset
# 複製到分析主機的同一 <run_parent> 後，從 repository root 執行：
python3 -B scripts/check_recording.py <run_parent>
python3 -B scripts/analyze_sync_recording.py <run_parent> \
  --output <run_parent>/analysis/sync
```

主要輸出：

- `nodes/ue0/roles/ue_sync_search_rx/frames/*/rx_raw_iq.bin`
- 每個 frame 的 `metadata.json`：`stream` 與 `sync_search`
- `analysis/sync/sync_analysis.json`：獨立 ZC、secondary-sync、CFO-training、CP-CFO replay 與 runtime 差異

分析器也會讀取同一父目錄內的 `bs_downlink_tx/tx_raw_iq.bin`。BS baseband ZC 正常但 UE IQ 無 ZC，
表示問題已縮小到 BS RF 輸出之後至 UE ADC 的路徑；仍需 known-good A/B 才能指定哪一項硬體。

BS/UE 可在不同時間開始且不共用時鐘；單端 ZC/CFO/失真分析仍有效。跨兩端不可直接比較
`radio_time_ns`，必須以波形相關或共同 packet identity 對齊。若 IQ 內 ZC 已不足門檻，只能先判定
「錄到的波形不可偵測」；仍需 known-good USRP/線材/衰減器 A/B 才能把硬體與 BS 波形分開。

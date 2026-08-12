# VMware 單站感測模擬測試

此測試只啟動一個 BS 站點，不啟動 UE。`ChannelSimulator` 僅建立一條單站感測
RX 路徑，BS 同時產生 OFDM 照射訊號並記錄 `bs_monostatic_rx_ch0` 感測資料。

## 前置條件

- VMware 客體為 Linux，且專案已完成 Release build。
- build 目錄內存在可執行的 `BS` 與 `ChannelSimulator`。
- Python 虛擬環境已安裝 `requirements.txt` 內的相依套件。

## 執行

從 repository root 執行：

```bash
bash offline/tests/run_vmware_monostatic_sim_capture.bash \
  build-release \
  build-release/data/vmware_monostatic_run001 \
  6
```

每次測試使用獨立的 `<NEW_OUTPUT_DIR>/runtime/BS.yaml`；不會覆寫 build 目錄原有設定。
執行紀錄位於：

- `<NEW_OUTPUT_DIR>/runtime/vmware_monostatic_sim.log`
- `<NEW_OUTPUT_DIR>/runtime/vmware_monostatic_bs.log`

腳本會透過 `prepare_vmware_monostatic_config.py`，從
`config/BS_Sim_Record.yaml` 產生 runtime `BS.yaml`，並套用下列單站設定：

- `simulation.enable_comm_rx: false`
- `simulation.enable_uplink: false`
- `uplink.enabled: false`
- `sensing.rx_channel_count: 1`
- `offline_recorder.profile: sensing_full`
- `offline_recorder.start_trigger: immediate`
- `offline_recorder.yaml_snapshots: [BS.yaml]`

## 驗收條件

腳本會自動驗證：

- Dataset 狀態為 `complete`，且 recorder 無寫入錯誤。
- 至少存在一個 `paired_radio_frame` 與一個 `sensing_batch`。
- 感測角色只有 BS 的 `bs_monostatic_rx_ch0`。
- 離線 RD 可由 `sensing_channel_pre_mti.npy` 重算且數值有限。
- `analyze_sensing_recording.py` 可在沒有 UE Dataset 的情況完成分析。
- BS processed batch 大於零、UE processed batch 等於零，且沒有
  `missing_side_sensing` 異常。

輸出報告位於：

```text
build-release/data/vmware_monostatic_run001/analysis/sensing/sensing_report.json
```

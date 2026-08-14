# Power Control 手動模擬測試

本文件不使用 `.bash` 啟動腳本；使用者自行編輯 `build/BS.yaml`、`build/UE.yaml`，並在不同 Terminal 啟動 ChannelSimulator、UE、BS。

## 1. 準備

在 repository root 執行：

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build --parallel
cp config/BS_Sim_Record.yaml build/BS.yaml
cp config/UE_Sim_Record.yaml build/UE.yaml
```

每次測試使用新的 `RUN_ID`，不可覆寫舊 Dataset：

```bash
RUN_ID=manual_pc_mixed7_r01
mkdir -p "build/run/${RUN_ID}" "build/data/${RUN_ID}"
```

修改兩份 YAML 的 `offline_recorder`：

- BS：`output_dir: ./data/<RUN_ID>`、`dataset_id: <RUN_ID>_bs`。
- UE：`output_dir: ./data/<RUN_ID>`、`dataset_id: <RUN_ID>_ue`。
- 兩邊 `yaml_snapshots: [BS.yaml, UE.yaml]` 保持不變。

BS、UE、ChannelSimulator 都從 `build/` 啟動；BS 與 UE 不接受 YAML 路徑參數，只讀取目前目錄的 `BS.yaml`、`UE.yaml`。

## 2. Power Control 三種模式

| 模式 | BS `enabled` | BS `optimizer_enabled` | BS `dynamic_enabled` | UE `enabled` | UE `dynamic_enabled` | 實際效果 |
| --- | --- | --- | --- | --- | --- | --- |
| 關閉 | false | false | false | false | false | legacy QPSK |
| Phase1 靜態 | true | false | false | true | false | 啟動時立即套用相同固定 plan |
| Phase3 候選 | false | true | false | false | false | 只產生候選，TX 仍為 legacy/static |
| Phase4 動態 | false | true | true | false | true | BS 產生、下發、ACK 後啟用 plan |

Power Control 目前只改變 downlink payload RE；同步、pilot、控制區與 uplink payload 仍是既有 QPSK。

## 3. 保證測到不同星座：Phase1 Mixed7

先把 `build/BS.yaml` 與 `build/UE.yaml` 原有的 `power_control:` 區塊都替換為：

```yaml
power_control:
  enabled: true
  optimizer_enabled: false
  dynamic_enabled: false
  plan_id: 1002
  activation_frame: 0
  default_constellation: QPSK
  default_power_linear: 1.0
  minimum_average_rate: 0.0
  ber_threshold: 1.0e-4
  coherent_symbols: 16
  allocations:
    - {first_subcarrier: 0,   last_subcarrier: 145,  constellation: QPSK,   power_linear: 0.50}
    - {first_subcarrier: 146, last_subcarrier: 291,  constellation: 16QAM,  power_linear: 0.75}
    - {first_subcarrier: 292, last_subcarrier: 437,  constellation: 64QAM,  power_linear: 1.00}
    - {first_subcarrier: 438, last_subcarrier: 583,  constellation: 256QAM, power_linear: 1.25}
    - {first_subcarrier: 584, last_subcarrier: 729,  constellation: 8APSK,  power_linear: 1.50}
    - {first_subcarrier: 730, last_subcarrier: 875,  constellation: 16APSK, power_linear: 2.00}
    - {first_subcarrier: 876, last_subcarrier: 1023, constellation: 32APSK, power_linear: 3.00}
```

此模式不依賴 CSI 或 optimizer，因此只要 BS/UE plan 完全一致，錄製 metadata 必須同時出現七種星座。完整 fragment 位於 `docs/Power_Control/config/Power_Control_Phase1_Mixed7.yaml`。

若只測 256QAM，把兩邊改成：

```yaml
power_control:
  enabled: true
  optimizer_enabled: false
  dynamic_enabled: false
  plan_id: 1001
  activation_frame: 0
  default_constellation: 256QAM
  default_power_linear: 1.0
  minimum_average_rate: 0.0
  ber_threshold: 1.0e-4
  coherent_symbols: 16
```

## 4. Phase4 動態 Power Control

BS 的 `power_control:`：

```yaml
power_control:
  enabled: false
  optimizer_enabled: true
  optimizer_sensing_mode: MF
  optimizer_average_power: 6.0
  optimizer_peak_power: 10.0
  optimizer_minimum_average_rate: 6.0
  optimizer_ber_threshold: 0.0001
  optimizer_communication_noise: 0.0094
  optimizer_coherent_symbols: 16
  optimizer_bilevel_max_iterations: 100
  optimizer_dual_search_rate_samples: 31
  optimizer_dual_search_power_samples: 41
  csi_ewma_alpha: 0.5
  csi_min_observations: 2
  optimizer_update_interval_frames: 4
  csi_normalize_mean_gain: true
  csi_target_mean_gain: 1.0
  csi_channel_gain_floor: 0.001
  optimizer_activation_lead_frames: 8
  optimizer_plan_id_base: 3000
  dynamic_enabled: true
  dynamic_announcement_interval_frames: 4
  dynamic_maximum_announcement_retries: 0
```

UE 的 `power_control:`：

```yaml
power_control:
  enabled: false
  optimizer_enabled: false
  dynamic_enabled: true
  dynamic_announcement_interval_frames: 4
  dynamic_maximum_announcement_retries: 0
```

兩邊 `uplink.enabled` 必須是 `true`；否則 BS 沒有 reciprocal CSI，UE 也無法送 plan ACK。

## 5. 手動調整通道

修改 `build/BS.yaml` 的 `simulation:`；`target_snr_db` 與下列 tap gain 是 20 dB 測試點。BS/UE 的 `simulation.session` 必須相同且每個 Run 唯一。

### 5.1 Flat AWGN 對照

```yaml
simulation:
  session: pc_flat20_r01
  noise_power_dbfs: -70.0
  snr_control_enable: true
  target_snr_db: 20.0
  cfo_hz: 0.0
  sample_rate_offset_ppm: 0.0
  timing_offset_samples: 0
  comm_multipath_taps:
    - {delay_samples: 0, gain_db: -37.50, phase_deg: 0.0}
```

此設定用來確認平坦通道可能合理地選成單一星座。

### 5.2 Mild TDL

```yaml
  comm_multipath_taps:
    - {delay_samples: 0, gain_db: -39.42, phase_deg: 0.0}
    - {delay_samples: 3, gain_db: -43.42, phase_deg: 35.0}
    - {delay_samples: 9, gain_db: -47.42, phase_deg: -70.0}
```

### 5.3 Deep-notch TDL

```yaml
  comm_multipath_taps:
    - {delay_samples: 0, gain_db: -39.83, phase_deg: 0.0}
    - {delay_samples: 5, gain_db: -41.33, phase_deg: 180.0}
```

Deep-notch 會產生頻率選擇性 CSI，但不保證 optimizer 一定選多種星座。`minimum_average_rate: 6.0` 時全 64QAM 是合法結果。可分開建立新 Run 測試：

| 測試 | 通道 | `optimizer_minimum_average_rate` | 用途 |
| --- | --- | ---: | --- |
| D1 | flat | 6.0 | 單一星座對照 |
| D2 | deep-notch | 5.5 | 提高 32APSK／64QAM 或鄰近階數混合的機會 |
| D3 | deep-notch | 6.5 | 提高 64QAM／256QAM 混合的機會 |
| D4 | deep-notch | 6.0 | 與目前全 64QAM 基準比較 |

動態 optimizer 沒有「必須使用至少兩種星座」的限制，因此 D2/D3 仍可能得到單一星座。若驗收項目是確認 modem 確實支援多星座，使用 Mixed7；若驗收論文 Case2 optimizer，使用第 9 節。

## 6. 手動啟動

三個 Terminal 都先進入 `build/`。建議依序啟動 ChannelSimulator、UE、BS。

Terminal 1：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control/build
./ChannelSimulator BS.yaml 2>&1 | tee run/<RUN_ID>/channelsimulator.log
```

Terminal 2：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control/build
./UE 2>&1 | tee run/<RUN_ID>/ue.log
```

Terminal 3：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control/build
./BS 2>&1 | tee run/<RUN_ID>/bs.log
```

先確認 ChannelSimulator 出現 `Shared memory ready`，UE 出現 `receiver state NORMAL`。

另外兩個 Terminal 同時送 DL/UL payload：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
python3 -B offline/tests/send_udp_payloads.py \
  --port 50000 --duration 30 --interval 0.005 --payload-bytes 256 \
  > build/run/<RUN_ID>/downlink_sender.log 2>&1
```

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
python3 -B offline/tests/send_udp_payloads.py \
  --port 50002 --duration 30 --interval 0.005 --payload-bytes 256 \
  > build/run/<RUN_ID>/uplink_sender.log 2>&1
```

送流結束後依序對 UE、BS、ChannelSimulator 按一次 `Ctrl+C`，等待 recorder flush 完成。

## 7. 確認 Power Control 是否啟用

動態模式先檢查 log：

```bash
grep -E 'Power_Control_Phase4|staged plan_id|UE ACK|activated' \
  build/run/<RUN_ID>/bs.log build/run/<RUN_ID>/ue.log
```

再檢查 Dataset 與星座計數：

```bash
python3 -B scripts/check_recording.py build/data/<RUN_ID>
python3 -B offline/tests/validate_power_control_isac_point.py \
  build/data/<RUN_ID> \
  --output build/data/<RUN_ID>/analysis/point_validation.json \
  --mode communication
python3 -m json.tool build/data/<RUN_ID>/analysis/point_validation.json
```

重點欄位：

- `dynamic_plan_frames > 0`：有 frame 實際攜帶 Power Control plan。
- `dynamic_constellation_counts_by_role`：BS downlink TX 與 UE downlink RX 使用的星座種類與次數。
- `candidate_summaries[].constellation_counts`：Phase3/4 optimizer 候選配置。
- `packet_sequence_overlap.downlink > 0`：BS/UE 有可驗證的共同封包。

若只看到 `candidate_summaries`，但 `dynamic_plan_frames: 0`，表示只有 Phase3 候選，尚未完成 Phase4 ACK／activation。

## 8. 通訊與能量安全分析

```bash
python3 -B scripts/analyze_communication_recording.py \
  build/data/<RUN_ID> \
  --output build/data/<RUN_ID>/analysis/communication \
  --no-open-plots

python3 -B scripts/analyze_power_control_safety.py \
  build/data/<RUN_ID> \
  --output build/data/<RUN_ID>/analysis/power_control
```

`power_control_safety.json` 必須是 `compliant: true`。這只驗證數位 IQ、plan 平均／峰值功率與 PAPR，不等於 N310 RF connector power 認證。

## 9. 論文 Case2／Fig. 4 的確定性驗證

此測試直接使用論文 digitized channel，必須產生多種星座；它驗證 optimizer，不啟動 ChannelSimulator：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control/build
./PowerControlCase2Report data/manual_case2
cd ..
python3 -B scripts/plot_power_control_case2_fig4.py \
  build/data/manual_case2 \
  --output build/data/manual_case2/fig4
python3 -m json.tool \
  build/data/manual_case2/fig4/fig4_case2_reference_summary.json
```

輸出 `fig4_case2_reference_mf_rf.png`、MF/RF 星座計數、逐 subcarrier 星座與 `power_linear`。若此處是多星座、但 live Phase4 是全 64QAM，代表 live CSI/限制條件的最優解不同，不代表星座功能失效。

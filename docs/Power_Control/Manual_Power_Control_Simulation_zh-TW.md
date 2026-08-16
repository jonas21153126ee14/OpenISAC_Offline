# Power Control 手動模擬操作手冊

本文件只使用手動編輯 YAML 與分別啟動 ChannelSimulator、BS、UE，不使用自動啟動腳本。

## 1. `power_control.enabled` 的正確意義

`power_control.enabled` 是整套 Power Control 的總開關：

- `enabled: false`：完全停用 Power Control，只使用原始 QPSK modem。
- `enabled: true`：啟用 Power Control，再由 `optimizer_enabled` 與 `dynamic_enabled` 決定固定或動態模式。
- `enabled: false` 時若任一子開關為 `true`，程式會拒絕該設定，避免只啟用半套功能。

| 模式 | BS `enabled` | BS `optimizer_enabled` | BS `dynamic_enabled` | UE `enabled` | UE `optimizer_enabled` | UE `dynamic_enabled` |
| --- | --- | --- | --- | --- | --- | --- |
| 關閉 | false | false | false | false | false | false |
| 固定星座圖與固定功率 | true | false | false | true | false | false |
| 動態星座圖與動態功率 | true | true | true | true | false | true |

固定模式由 BS、UE 啟動時讀取完全相同的 `plan_id`、星座與功率配置。動態模式由 BS 根據 uplink reciprocal CSI 產生 plan，經 downlink announcement、UE acknowledgement 後，雙方在指定 frame 套用。

目前 Power Control 改變的是 downlink payload resource elements；同步、pilot、控制區與 uplink payload 仍使用原本的 QPSK。`power_linear` 是數位基頻的相對線性功率，不是 N310 的 dBm 或 `tx_gain`。

## 2. 建置與建立獨立 Run

在 repository root 執行：

```bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build --parallel
cp config/BS_Sim_Record.yaml build/BS.yaml
cp config/UE_Sim_Record.yaml build/UE.yaml
```

每次測試使用新的名稱，不可覆寫舊 Dataset：

```bash
RUN_ID=manual_pc_dynamic_deep20_r01
mkdir -p "build/run/${RUN_ID}" "build/data/${RUN_ID}"
```

在 `build/BS.yaml` 與 `build/UE.yaml` 修改：

- `simulation.session`：兩邊必須相同，且每個 Run 使用新名稱。
- `offline_recorder.output_dir: ./data/<RUN_ID>`。
- BS `dataset_id: <RUN_ID>_bs`、UE `dataset_id: <RUN_ID>_ue`。
- `yaml_snapshots: [BS.yaml, UE.yaml]` 保持不變。
- 動態測試建議先使用 `profile: communication_full`、`frame_stride: 1`；若 handshake 很久造成空間壓力，可把兩端 `frame_stride` 同時改成 `16`。
- `max_frames: 0` 代表無 frame 上限，必須手動停止且先確認磁碟空間；若設有限值，必須確保錄製不會在動態 plan 啟用前結束。

BS、UE 都不接受 YAML 路徑參數，只會讀取啟動目錄中的 `BS.yaml`、`UE.yaml`，因此三個程式都必須從 `build/` 啟動。

## 3. 固定星座圖與固定功率

將 BS 與 UE 的 `power_control:` 都完整替換為相同內容：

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

這個配置不依賴通道或 optimizer，可用來確認七種星座的 mapper、demapper、metadata 與彩色星座圖都正常。BS 與 UE 只要有一個欄位不同，就可能發生 plan tag mismatch 或無法解調。

只測 256QAM 時，兩端使用：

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

## 4. 動態星座圖與動態功率

### 4.1 BS 設定

```yaml
power_control:
  enabled: true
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

### 4.2 UE 設定

```yaml
power_control:
  enabled: true
  optimizer_enabled: false
  dynamic_enabled: true
  dynamic_announcement_interval_frames: 4
  dynamic_maximum_announcement_retries: 0
```

BS 與 UE 的 `uplink.enabled` 都必須為 `true`，BS 的 `simulation.enable_uplink` 也必須為 `true`。uplink 有兩個用途：提供 BS reciprocal CSI，以及讓 UE 回傳 plan acknowledgement。

### 4.3 Optimizer 參數意義

| 參數 | 意義與調整效果 |
| --- | --- |
| `optimizer_average_power` | 所有 subcarrier 的平均線性功率上限；提高後可分配更多能量，但不代表 RF 輸出 dBm。 |
| `optimizer_peak_power` | 單一 subcarrier 的線性功率上限；限制深衰落處被分配過高能量。 |
| `optimizer_minimum_average_rate` | 最低平均 bits/RE 約束；提高通常迫使較高階星座，降低則允許較保守星座。 |
| `optimizer_ber_threshold` | optimizer 使用的 BER 約束，不是分析後實測 BER。 |
| `optimizer_communication_noise` | 論文 optimizer 模型中的雜訊值；它不是 ChannelSimulator 的 `noise_power_dbfs` 或 `target_snr_db`。 |
| `optimizer_coherent_symbols` | optimizer 假設的 coherent integration symbols。 |
| `csi_ewma_alpha` | 新 CSI 的權重；越大反應越快但 plan 較易抖動，越小越平滑。 |
| `csi_min_observations` | 產生第一個候選 plan 前至少累積的 CSI 次數。 |
| `optimizer_update_interval_frames` | 兩次 optimizer 更新的最小 frame 間隔。 |
| `csi_normalize_mean_gain` | 將 CSI 平均增益正規化，主要保留頻率選擇性形狀。 |
| `csi_target_mean_gain` | 正規化後的目標平均 channel gain。 |
| `csi_channel_gain_floor` | 避免極深 notch 造成除零或無限功率需求。 |
| `optimizer_activation_lead_frames` | plan 成功協商後預留多少 frame 再啟用。 |
| `dynamic_announcement_interval_frames` | 未收到 acknowledgement 時，隔多少 frame 再公告。 |
| `dynamic_maximum_announcement_retries` | 最大重送次數；`0` 代表不限制。 |

## 5. 通道設定與每個參數的意義

通道由 `build/BS.yaml` 的 `simulation:` 控制。每次只改一組變因，否則無法判斷星座改變是來自頻率選擇性、SNR 或同步失真。

| 參數 | 實際作用 |
| --- | --- |
| `session` | Shared-memory 空口名稱。BS、UE 必須相同；每次測試換新名稱可避免接到舊程序。 |
| `noise_power_dbfs` | 每個接收通道的 AWGN 功率。數值越接近 0，雜訊越大；小於等於 -200 會關閉 AWGN。 |
| `snr_control_enable` | 啟用時，ChannelSimulator 會縮放 DL／sensing clean signal，使其相對 AWGN 達到目標 SNR。 |
| `target_snr_db` | DL 與 sensing 的目標 SNR；降低通常增加 DL BER。它不會以相同方式正規化 TDD uplink，因此不保證會改變 BS optimizer 的 plan。 |
| `comm_multipath_taps` | DL 與 reciprocal UL 共用的 communication tapped-delay-line；決定 subcarrier channel gain 的形狀。 |
| `delay_samples` | 路徑延遲。多個不同延遲會產生頻率選擇性；延遲差越大，頻域起伏通常越密。 |
| `gain_db` | 該路徑的幅度增益。相對 gain 決定多徑能否形成深 notch；UL SNR 也受絕對 tap gain 影響。 |
| `phase_deg` | 路徑初始相位。接近反相的兩條相近強度路徑容易在部分 subcarrier 互相抵消。 |
| `cfo_hz` | BS 與 UE 的 carrier-frequency offset；它測的是同步追蹤能力，不是頻率選擇性。 |
| `sample_rate_offset_ppm` | UE 相對 BS 的 sampling-frequency offset；會讓 timing／phase 隨時間漂移。 |
| `timing_offset_samples` | 加到所有路徑的固定整數 sample delay；主要測同步與 range offset。 |

重要限制：`target_snr_db` 直接控制 DL／sensing，但 UL 仍主要由 reciprocal tap gain 與 `noise_power_dbfs` 決定。因此測 optimizer 時，不能只降低 `target_snr_db` 就認定 BS 取得的 uplink CSI SNR 也同步降低。要獨立測 UL，可固定 taps 與 DL SNR，再把 `noise_power_dbfs` 從 `-70` 提高到 `-50` 或 `-45` dBFS。

### 5.1 Flat AWGN 基準

```yaml
simulation:
  session: pc_flat20_r01
  enable_comm_rx: true
  enable_sensing_rx: true
  enable_uplink: true
  noise_power_dbfs: -70.0
  snr_control_enable: true
  target_snr_db: 20.0
  cfo_hz: 0.0
  sample_rate_offset_ppm: 0.0
  timing_offset_samples: 0
  comm_multipath_taps:
    - {delay_samples: 0, gain_db: -37.50, phase_deg: 0.0}
```

單一路徑的 channel gain 幾乎不隨 subcarrier 改變，所以 optimizer 選擇單一星座是合理結果。這是檢查動態機制與 handshake 的第一個基準。

### 5.2 Mild frequency-selective TDL

保留上一節其他欄位，只替換 taps：

```yaml
  comm_multipath_taps:
    - {delay_samples: 0, gain_db: -39.42, phase_deg: 0.0}
    - {delay_samples: 3, gain_db: -43.42, phase_deg: 35.0}
    - {delay_samples: 9, gain_db: -47.42, phase_deg: -70.0}
```

這組通道產生較溫和的 subcarrier gain 起伏，適合確認 plan 是否會隨 CSI 更新，但不一定會選出多種星座。

### 5.3 Deep-notch TDL

```yaml
  comm_multipath_taps:
    - {delay_samples: 0, gain_db: -39.83, phase_deg: 0.0}
    - {delay_samples: 5, gain_db: -41.33, phase_deg: 180.0}
```

兩條接近等強度且反相的路徑會在部分 subcarrier 形成 notch。這可增加不同 subcarrier 使用不同星座／功率的機會，但 optimizer 沒有「至少選兩種星座」的限制，所以單一星座仍可能是合法最佳解。

### 5.4 建議的控制變因測試

| Run | 通道 | DL SNR | `optimizer_minimum_average_rate` | 目的 |
| --- | --- | ---: | ---: | --- |
| A | flat | 20 dB | 6.0 | 確認 handshake；單一星座可接受。 |
| B | mild TDL | 20 dB | 6.0 | 觀察較小的 CSI 與 power 起伏。 |
| C | deep-notch | 20 dB | 5.5 | 允許較保守星座，增加混合配置機會。 |
| D | deep-notch | 20 dB | 6.5 | 提高 rate 約束，增加高階星座需求。 |
| E | deep-notch | 10 dB | 6.0 | 檢查低 DL SNR 下 BER 與解調穩定度。 |

若目標是保證看到 QPSK、16QAM、64QAM、256QAM 與 APSK，請先用第 3 節固定配置驗證 modem。動態 optimizer 的目標是求可行最佳解，不是製造星座多樣性。

## 6. 手動啟動完整流程

### 6.1 啟動前檢查

確認三個舊程序都已停止、BS／UE `session` 相同、Dataset 路徑是新的，然後執行：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
python3 -B scripts/preflight_recording.py \
  build/BS.yaml build/UE.yaml --mode pair --launch-dir build
```

動態模式還要確認：

- BS／UE `power_control.enabled: true`。
- BS `optimizer_enabled: true`、`dynamic_enabled: true`。
- UE `optimizer_enabled: false`、`dynamic_enabled: true`。
- BS／UE `uplink.enabled: true`，BS `simulation.enable_uplink: true`。

### 6.2 分別啟動三個程式

Terminal 1：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control/build
./ChannelSimulator BS.yaml 2>&1 | tee run/<RUN_ID>/channelsimulator.log
```

看到 shared-memory channel ready 後，啟動 Terminal 2：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control/build
./BS 2>&1 | tee run/<RUN_ID>/bs.log
```

再啟動 Terminal 3：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control/build
./UE 2>&1 | tee run/<RUN_ID>/ue.log
```

先確認沒有 YAML、shared memory 或 receiver 初始化錯誤，UE 最後進入正常接收狀態。

### 6.3 固定模式送流

固定配置不需等待 CSI。另開兩個 Terminal，同時送 DL 與 UL payload：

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

### 6.4 動態模式先 warm-up 再正式送流

先只送 uplink 60 秒，讓 BS 累積 CSI、產生 plan，且讓 UE 回傳 acknowledgement：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
python3 -B offline/tests/send_udp_payloads.py \
  --port 50002 --duration 60 --interval 0.005 --payload-bytes 256 \
  > build/run/<RUN_ID>/uplink_warmup.log 2>&1
```

另一個 Terminal 監看協商狀態：

```bash
grep -E 'candidate|staged plan_id|UE ACK|activated' \
  build/run/<RUN_ID>/bs.log build/run/<RUN_ID>/ue.log
```

必須先看到 candidate、staged、ACK accepted，最後看到 BS 與 UE activated。若 60 秒內未完成，不要急著送正式資料；先查看第 8 節問題排查。協商完成後，再同時送 30 秒 DL 與 UL payload，命令與第 6.3 節相同。

若 recorder 在 activated 前已達 `max_frames`，後續 Dataset 只會有 candidate 而沒有實際動態 plan。此時應建立新 Run，增加 `max_frames`、使用 `max_frames: 0` 手動停止，或將兩端 `frame_stride` 同時提高。

### 6.5 正常停止

等待 sender 結束後：

1. UE Terminal 按一次 `Ctrl+C`，等待 recorder flush 並回到 shell。
2. BS Terminal 按一次 `Ctrl+C`，同樣等待 Dataset 完成。
3. ChannelSimulator Terminal 按一次 `Ctrl+C`。

不要關閉 Terminal 或使用 `kill -9`，否則 Dataset 可能停在 `recording`。

## 7. 驗證星座、功率與四條方向

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
python3 -B scripts/check_recording.py build/data/<RUN_ID>
python3 -B offline/tests/validate_power_control_isac_point.py \
  build/data/<RUN_ID> \
  --output build/data/<RUN_ID>/analysis/point_validation.json \
  --mode communication
python3 -m json.tool \
  build/data/<RUN_ID>/analysis/point_validation.json
```

應確認：

- `valid: true`，且 downlink／uplink packet-sequence ground truth 都存在。
- `dynamic_plan_frames > 0`：動態模式已有 frame 真正套用 plan。
- `dynamic_constellation_counts_by_role`：列出各方向實際使用的星座。
- `candidate_summaries[].constellation_counts`：列出 BS optimizer 候選配置。
- `packet_sequence_overlap.downlink`、`packet_sequence_overlap.uplink` 都大於 0。
- 四個 communication roles 都存在：`bs_downlink_tx`、`ue_downlink_rx`、`ue_uplink_tx`、`bs_uplink_rx`。

若只有 `candidate_summaries` 而 `dynamic_plan_frames: 0`，表示 plan 尚未完成 acknowledgement／activation，或 recorder 太早結束。若 `bs_uplink_rx` 只顯示 QPSK，這是正常的：目前 uplink payload 未套用 Power Control，動態星座選擇只作用於 downlink payload。

## 8. 常見問題

### 8.1 `enabled=false` 搭配子開關為 true

新版會回報 invalid power-control config。修正方式是：完全關閉時三個開關都 false；固定或動態模式的 master `enabled` 都必須 true。

### 8.2 一直沒有 candidate

檢查 BS／UE uplink 與 simulator uplink 是否都啟用、port 50002 是否持續有 payload、BS 是否收到 uplink frame。再確認 `csi_min_observations` 與 `optimizer_update_interval_frames` 沒有設得過大。

### 8.3 有 candidate，但沒有 ACK 或 activated

檢查 UE 是否正常解碼 downlink announcement、uplink 是否能回到 BS、兩端 `dynamic_enabled` 是否 true，以及公告重試是否持續。低 SNR 或嚴重 CFO/SFO 會讓控制訊息無法解碼；先回到 flat、20 dB、CFO/SFO 皆零的基準。

### 8.4 動態模式仍全選 64QAM

這不一定是錯誤。平坦 CSI、平均 rate 約束與 power 限制可能使全 64QAM 成為合法最佳解。依序比較 flat、mild、deep-notch，並只調整 `optimizer_minimum_average_rate`。不要加入「必須選兩種星座」的條件，否則已改變論文最佳化問題。

### 8.5 降低 `target_snr_db`，optimizer plan 幾乎不變

原因可能是 BS optimizer 使用 uplink CSI，而 `target_snr_db` 主要正規化 DL／sensing。要改變 BS 看到的 uplink 品質，需調整 reciprocal tap gain 或提高 `noise_power_dbfs`，並確認不是 CSI normalization 把整體增益差消除。

## 9. 通訊、圖形與能量分析

```bash
python3 -B scripts/analyze_communication_recording.py \
  build/data/<RUN_ID> \
  --output build/data/<RUN_ID>/analysis/communication \
  --no-open-plots

python3 -B scripts/analyze_power_control_safety.py \
  build/data/<RUN_ID> \
  --output build/data/<RUN_ID>/analysis/power_control
```

通訊分析應輸出 BS downlink TX、UE downlink RX、UE uplink TX、BS uplink RX 四條方向；Power Control downlink 星座圖會依 QPSK、QAM、APSK 類型使用不同顏色並附圖例。`power_control_safety.json` 必須為 `compliant: true` 且 `errors: []`。

安全報告只驗證數位 IQ、plan 平均／峰值功率、normalized RMS、peak 與 PAPR，不代表 N310 RF connector 的實際輸出功率已通過量測。

## 10. 論文 Case2／Fig. 4 確定性驗證

若要排除 live CSI 與 handshake 變因，可直接使用論文 digitized channel 驗證 optimizer：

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

輸出應包含逐 subcarrier 的 channel gain、星座名稱、`power_linear`、MF/RF 星座計數與 Fig. 4 圖。若這裡是多星座，但 live 動態模式是全 64QAM，代表兩者的 CSI 或限制條件不同，不代表 mapper／demapper 失效。

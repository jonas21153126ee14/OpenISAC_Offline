# Power Control 手動模擬操作手冊

本文件說明如何手動編輯 YAML，並分別啟動 `ChannelSimulator`、`BS`、`UE`。不使用自動啟動 `.bash`。

本手冊將固定配置、動態協商及正式資料傳送分開。動態模式的正確順序是：先建立 uplink CSI 並完成 plan acknowledgement，再送出第一筆正式 downlink payload 觸發 BS／UE activation。

## 1. 模式與功能範圍

`power_control.enabled` 是整套 Power Control modem 的總開關：

| 模式 | BS `enabled` | BS `optimizer_enabled` | BS `dynamic_enabled` | UE `enabled` | UE `optimizer_enabled` | UE `dynamic_enabled` |
| --- | --- | --- | --- | --- | --- | --- |
| 原始 QPSK | false | false | false | false | false | false |
| 固定星座與功率 | true | false | false | true | false | false |
| 動態星座與功率 | true | true | true | true | false | true |

動態模式只有 BS 執行 optimizer。BS 從 uplink reciprocal CSI 產生 plan，透過 downlink 傳送 announcement；UE 接收後透過 uplink 回傳 acknowledgement。雙方完成協商後，第一筆一般 downlink payload 才會實際套用 plan。

目前 Power Control 只改變 downlink payload resource elements。同步、pilot、控制訊息及 uplink payload 仍使用 QPSK。`power_linear` 是數位基頻相對線性功率，不是 RF dBm、N310 `tx_gain` 或天線端輸出功率。

## 2. 建置與建立 Run

在 repository root 執行：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build --parallel
cp config/BS_Sim_Record.yaml build/BS.yaml
cp config/UE_Sim_Record.yaml build/UE.yaml
```

每次測試使用新的 `RUN_ID`：

```bash
RUN_ID=manual_pc_dynamic_deep20_r01
mkdir -p "build/data/${RUN_ID}"
```

修改 `build/BS.yaml` 與 `build/UE.yaml`：

- `simulation.session`：兩端必須相同，每個 Run 使用新名稱。
- `offline_recorder.output_dir: ./data/record_001`。
- BS `dataset_id: record_001_bs`。
- UE `dataset_id: record_001_ue`。
- `yaml_snapshots: [BS.yaml, UE.yaml]` 保持不變。
- 通訊握手除錯建議使用 `profile: communication_full`。
- 最終四方向 ISAC 實驗才使用 `profile: isac_full`。
- 正式比較不同 SNR 時，兩端的 profile、`frame_stride`、`frame_queue_size` 及 recorder queue 必須一致。
- 動態測試建議 `max_frames: 0`，協商完成並取得足夠 payload 後再手動停止。

BS、UE 不接受 YAML 路徑參數，只讀取啟動目錄中的 `BS.yaml`、`UE.yaml`，因此三個執行檔都必須從 `build/` 啟動。

## 3. 必須開啟的動態日誌

原始模板的 `logging.default_level` 是 `warn`，所以 candidate、staged 與 accepted 等 `info` 訊息預設不會顯示。這不代表狀態機沒有執行。

BS 使用：

```yaml
logging:
  default_level: warn
  timestamps: true
  force_error: true
  modules:
    channelsim: info
    sensing: info
```

UE 使用：

```yaml
logging:
  default_level: warn
  timestamps: true
  force_error: true
  modules:
    sync: info
    config: info
    demod: info
```

終端日誌可以看到：

- BS：`[Power_Control_Phase3] ... status=candidate_not_applied`。
- BS：`[Power_Control_Phase4] staged plan_id=...`。
- UE：`[Power_Control_Phase4] staged plan_id=... and queued ACK`。
- BS：`[Power_Control_Phase4] UE ACK accepted ...`。

`power_control_plan_announced`、`power_control_plan_activated_bs` 與 `power_control_plan_activated_ue` 目前只寫入 Dataset 的 `events.jsonl`，不會出現在一般 terminal log。不要只用 `bs.log`／`ue.log` 搜尋 `activated`。

## 4. 固定星座與固定功率

固定模式不需要 CSI、announcement 或 ACK。BS 與 UE 的 `power_control:` 必須完全相同。

七種星座固定配置：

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

固定模式適合先驗證 mapper、demapper、metadata、彩色星座圖與能量安全。它不代表 optimizer 已完成閉迴路。

## 5. 動態星座與動態功率

### 5.1 BS Power Control

以下 cadence 較適合手動模擬。`4` frames 的 optimizer／announcement 間隔適合短測試，但在 VMware 上容易增加 optimizer、編碼與日誌負載。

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
  csi_min_observations: 8
  optimizer_update_interval_frames: 128
  csi_normalize_mean_gain: true
  csi_target_mean_gain: 1.0
  csi_channel_gain_floor: 0.001
  optimizer_activation_lead_frames: 64
  optimizer_plan_id_base: 3000
  dynamic_enabled: true
  dynamic_announcement_interval_frames: 16
  dynamic_maximum_announcement_retries: 0
```

### 5.2 UE Power Control

```yaml
power_control:
  enabled: true
  optimizer_enabled: false
  dynamic_enabled: true
  dynamic_announcement_interval_frames: 16
  dynamic_maximum_announcement_retries: 0
```

### 5.3 Uplink 必要條件

BS 與 UE：

```yaml
uplink:
  enabled: true
```

BS simulator：

```yaml
simulation:
  enable_uplink: true
```

UE 模擬模板建議保留：

```yaml
uplink:
  idle_waveform: random_qpsk
```

`random_qpsk` idle waveform 可持續提供 uplink channel estimate；外部 uplink UDP sender 的作用是確保正式 uplink payload ground truth、啟動 `first_payload` recorder，並讓實驗流程更容易觀察。

### 5.4 重要參數

| 參數 | 意義 |
| --- | --- |
| `optimizer_average_power` | 全部 subcarrier 的平均線性功率限制。 |
| `optimizer_peak_power` | 單一 subcarrier 的線性功率限制。 |
| `optimizer_minimum_average_rate` | 最低平均 bits/RE；提高會迫使較高階星座。 |
| `optimizer_ber_threshold` | optimizer 模型的 BER 限制，不是量測 BER。 |
| `optimizer_communication_noise` | optimizer 內部模型雜訊，不等於 ChannelSimulator SNR。 |
| `csi_min_observations` | 產生第一個 CSI snapshot 前的 observation 數。 |
| `optimizer_update_interval_frames` | 兩次 optimizer 執行的最小 observation 間隔。 |
| `csi_normalize_mean_gain` | 正規化 CSI 平均增益，保留頻率選擇性形狀。 |
| `optimizer_activation_lead_frames` | candidate 設定的預定 activation frame 提前量。 |
| `dynamic_announcement_interval_frames` | 尚未收到 ACK 時的公告重送間隔。 |
| `dynamic_maximum_announcement_retries` | `0` 代表持續重送直到 ACK。 |

## 6. 通道與 Deep-notch TDL 20 dB

`simulation:` 的主要通道參數：

| 參數 | 意義 |
| --- | --- |
| `noise_power_dbfs` | AWGN 功率；越接近 0 代表雜訊越大。 |
| `snr_control_enable` | 讓 ChannelSimulator 依目標 SNR 縮放 DL／sensing clean signal。 |
| `target_snr_db` | DL／sensing 目標 SNR，不直接等同 optimizer 的 uplink CSI SNR。 |
| `comm_multipath_taps` | DL 與 reciprocal UL 共用的 communication TDL。 |
| `delay_samples` | 多徑相對延遲，影響頻域起伏寬度。 |
| `gain_db` | 路徑相對與絕對增益，影響 notch 深度及 uplink 品質。 |
| `phase_deg` | 路徑相位；近反相且近等強度的路徑容易形成 notch。 |
| `cfo_hz` | 載波頻率偏移，用於測同步而不是製造頻率選擇性。 |
| `sample_rate_offset_ppm` | 取樣頻率偏移，會造成長時間 timing／phase 漂移。 |
| `timing_offset_samples` | 固定整數 sample delay。 |

第一次驗證 handshake 應先用 flat 20 dB：

```yaml
simulation:
  session: pc_dynamic_flat20_r01
  enable_comm_rx: true
  enable_sensing_rx: false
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

Flat handshake 完整通過後，再改成 Deep-notch：

BS `simulation:` 使用：

```yaml
simulation:
  session: pc_dynamic_deep20_r01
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
    - {delay_samples: 0, gain_db: -39.83, phase_deg: 0.0}
    - {delay_samples: 5, gain_db: -41.33, phase_deg: 180.0}
```

先用 `profile: communication_full` 驗證 handshake。確認沒有 `RX frame queue full`、`err_beyond_cp` 或 recorder drops 後，再改成兩端一致的 `profile: isac_full` 進行完整 ISAC 實驗。

`target_snr_db` 主要控制 downlink／sensing。BS optimizer 使用 reciprocal uplink CSI，因此不能只根據 `target_snr_db` 推論 optimizer 實際看到的 uplink SNR。Deep-notch 的相對 tap delay、gain 與 phase 才是 subcarrier gain 形狀的主要來源。

Deep-notch 只提高產生混合星座／不同功率的機會，不保證 optimizer 一定選出多種星座。若必須確認七種 modem，使用第 4 節固定配置。

## 7. 手動啟動與正確 warm-up

### 7.1 Preflight

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
python3 -B scripts/preflight_recording.py \
  build/BS.yaml build/UE.yaml --mode pair --launch-dir build
```

動態模式必須確認：

- BS／UE `power_control.enabled: true`。
- BS `optimizer_enabled: true`、`dynamic_enabled: true`。
- UE `optimizer_enabled: false`、`dynamic_enabled: true`。
- BS／UE `uplink.enabled: true`。
- BS `simulation.enable_uplink: true`。
- BS／UE `simulation.session` 相同。

### 7.2 啟動三個程式

Terminal 1：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control/build
./ChannelSimulator BS.yaml 2>&1 | tee -i data/record_001/channelsimulator.log
```

看到 shared-memory ready 後啟動 Terminal 2：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control/build
./BS 2>&1 | tee -i data/record_001/bs.log
```

Terminal 3：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control/build
./UE 2>&1 | tee -i data/record_001/ue.log
```

等待 UE 顯示：

```text
[UE] receiver state NORMAL
```

### 7.3 動態模式的 bootstrap／warm-up

舊流程要求「只送 uplink，並在正式 downlink 前看到 BS／UE activated」，這不符合目前實作。正確狀態如下：

| 階段 | 觸發條件 | 可觀察結果 |
| --- | --- | --- |
| CSI bootstrap | UE 已同步，uplink waveform 可被 BS 接收 | BS 累積 reciprocal CSI。 |
| Candidate | CSI observation 達門檻 | BS candidate generated。 |
| Stage／announce | Phase 4 controller 接受 candidate | BS staged；Dataset 記錄 announced。 |
| UE ACK | UE 解碼 announcement | UE staged and queued ACK。 |
| ACK accepted | BS 解碼 uplink ACK | BS ACK accepted。 |
| BS activation | ACK accepted 後編碼第一筆一般 DL payload | Dataset 記錄 activated_bs。 |
| UE activation | UE 解碼帶有 plan tag 的 DL payload | Dataset 記錄 activated_ue。 |

因此 warm-up 的結束條件是 `UE ACK accepted`，不是 `activated`。

Terminal 4 先送 uplink，讓 recorder 進入 `first_payload` 並留下 uplink ground truth：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
python3 -B offline/tests/send_udp_payloads.py \
  --port 50002 --duration 60 --interval 0.005 --payload-bytes 256 \
  > build/data/record_001/uplink_warmup.log 2>&1
```

監看 terminal log：

```bash
grep -E 'Power_Control_Phase3|staged plan_id|UE ACK' \
  build/data/record_001/bs.log build/data/record_001/ue.log
```

應依序看到 candidate、BS staged、UE staged and queued ACK、BS ACK accepted。60 秒只是 sender 上限；一旦看到 ACK accepted 即可開始正式 downlink，不需要固定等待 60 秒。

### 7.4 ACK 後送正式 DL／UL

Downlink sender：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
python3 -B offline/tests/send_udp_payloads.py \
  --port 50000 --duration 30 --interval 0.005 --payload-bytes 256 \
  > build/data/record_001/downlink_sender.log 2>&1
```

若 warm-up uplink 已結束，再啟動正式 uplink sender：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
python3 -B offline/tests/send_udp_payloads.py \
  --port 50002 --duration 30 --interval 0.005 --payload-bytes 256 \
  > build/data/record_001/uplink_sender.log 2>&1
```

第一筆 ACK 後的 downlink payload 會觸發 BS activation。UE 成功解碼帶 plan tag 的 payload 後才 activation。若完全不送 port `50000`，`activated_bs`／`activated_ue` 不會出現。

### 7.5 固定模式

固定模式不需要 warm-up。UE 進入 NORMAL 後直接同時執行上一節的 DL／UL sender。

### 7.6 正常停止

Sender 結束後：

1. UE 按一次 `Ctrl+C`，等待 recorder flush 完成。
2. BS 按一次 `Ctrl+C`，等待 recorder flush 完成。
3. ChannelSimulator 按一次 `Ctrl+C`。

不要使用 `kill -9` 或直接關閉 terminal。

## 8. 驗證協商事件

先找出 Dataset 根目錄：

```bash
find build/data/record_001 -name dataset.json -o -name events.jsonl
```

檢查所有 Power Control 事件：

```bash
find build/data/record_001 -name events.jsonl -exec \
  grep -H -E 'power_control_(candidate|plan_)' {} +
```

成功的動態閉迴路應包含：

BS Dataset：

```text
power_control_candidate_generated
power_control_plan_staged
power_control_plan_announced
power_control_plan_acknowledged
power_control_plan_activated_bs
```

UE Dataset：

```text
power_control_plan_staged_ue
power_control_plan_activated_ue
```

`candidate_not_applied` 是 Phase 3 metadata 的預期狀態，表示該 candidate 本身不能跳過 Phase 4 直接改變波形；它不是 optimizer 失敗。

## 9. Dataset 與四方向驗證

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
python3 -B scripts/check_recording.py build/data/record_001
python3 -B offline/tests/validate_power_control_isac_point.py \
  build/data/record_001 \
  --output build/data/record_001/analysis/point_validation.json \
  --mode communication
python3 -m json.tool \
  build/data/record_001/analysis/point_validation.json
```

確認：

- `valid: true`。
- Downlink／uplink packet-sequence ground truth 存在。
- `dynamic_plan_frames > 0`。
- `dynamic_constellation_counts_by_role` 有 BS DL TX 與 UE DL RX。
- `candidate_summaries[].constellation_counts` 有 optimizer 候選配置。
- `packet_sequence_overlap.downlink` 與 `packet_sequence_overlap.uplink` 大於 0。
- 四個 communication roles 存在：`bs_downlink_tx`、`ue_downlink_rx`、`ue_uplink_tx`、`bs_uplink_rx`。

`bs_uplink_rx` 仍只會是 QPSK，因為目前動態 Power Control 只套用在 downlink payload。

## 10. 常見問題

### 10.1 看不到 candidate、staged、ACK accepted

依序檢查：

1. BS 是否加入 `logging.modules.sensing: info`。
2. UE 是否加入 `logging.modules.demod: info`。
3. grep 路徑是否為 `build/data/record_001/*.log`，不是舊的 `build/run/record_001`。
4. UE 是否已進入 NORMAL。
5. BS／UE／simulator uplink 是否全部啟用。
6. 是否存在 `RX frame queue full`、同步 reset 或 optimizer failed。
7. Dataset `events.jsonl` 是否已有事件；某些狀態只存在 events，不會印到 terminal。

### 10.2 有 candidate，沒有 BS staged

Phase 4 controller 同一時間只允許一個 pending plan。可能已有較早的 plan 正在等待 ACK；搜尋完整 `events.jsonl`，不要只看最後一個 candidate。若是新測試，使用新的 `simulation.session` 與 `RUN_ID` 重新啟動三個程序。

### 10.3 有 BS staged，UE 沒有 staged

Announcement 已建立，但 UE 沒有成功解碼 downlink control payload。先使用 flat 20 dB、CFO/SFO/timing 全零，並確認 UE 沒有 `RX frame queue full` 或 `unknown plan tag`。

### 10.4 UE staged，但 BS 沒有 ACK accepted

UE 已收到 plan，但 uplink ACK 沒有回到 BS。檢查 uplink TDD window、BS uplink receiver、simulator uplink 與 UE uplink TX。若出現 `failed to enqueue plan ACK`，先處理 UE uplink queue 壅塞。

### 10.5 ACK accepted，但沒有 activated

必須在 ACK accepted 後送 port `50000` 的一般 downlink payload。Activation 只記錄在 Dataset `events.jsonl`；不要只 grep terminal log。

### 10.6 Dynamic plan 全部是同一星座

這可以是合法最佳解。Flat channel 常選單一星座；Deep-notch 只增加混合配置機會。調整 `optimizer_minimum_average_rate` 會改變可行星座範圍，但不應增加「至少使用兩種星座」等論文外限制。

### 10.7 `target_snr_db` 改變，但 plan 幾乎不變

`target_snr_db` 主要正規化 downlink／sensing，而 optimizer 使用 BS uplink CSI。另需注意 `csi_normalize_mean_gain: true` 會消除整體平均增益差異，主要保留頻率選擇性形狀。

### 10.8 Recorder complete，但結果仍異常

`health_ok` 只驗證 recorder。UE 內部 `RX frame queue full`、錯誤 timing alignment 或同步 reset 仍會污染 EVM／SER。正式資料不得包含這些錯誤。

## 11. 通訊、圖形與能量分析

```bash
python3 -B scripts/analyze_communication_recording.py \
  build/data/record_001 \
  --output build/data/record_001/analysis/communication \
  --no-open-plots

python3 -B scripts/analyze_power_control_safety.py \
  build/data/record_001 \
  --output build/data/record_001/analysis/power_control
```

通訊分析應包含 BS downlink TX、UE downlink RX、UE uplink TX、BS uplink RX。Downlink 星座圖依 QPSK、QAM、APSK 類型使用不同顏色並附圖例。

`power_control_safety.json` 必須為 `compliant: true` 且 `errors: []`。此報告驗證的是數位 IQ、plan 平均／峰值功率、normalized RMS、peak 與 PAPR，不等於 N310 RF connector 的實際輸出功率量測。

## 12. 論文 Case2／Fig. 4 確定性驗證

若要排除 live CSI、VMware scheduling 與 Phase 4 handshake 變因，可直接執行論文 digitized channel：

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

若 Case2 產生多星座，但 live Deep-notch 是單一星座，代表 live CSI 或 optimizer 限制條件不同，不代表 mapper／demapper 或 Phase 4 必然失效。

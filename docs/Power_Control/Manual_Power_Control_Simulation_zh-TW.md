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

## 2. 建置、建立獨立 Run 與目錄規則

### 2.1 建置

在 repository root 執行：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline_Power_Control
cmake -S . -B build \
  -DCMAKE_BUILD_TYPE=Release \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build --parallel
```

若建置失敗，不要沿用舊執行檔繼續測試。先確認：

```bash
test -x build/BS
test -x build/UE
test -x build/ChannelSimulator
```

### 2.2 每次測試使用全新 Run

下列 flat-AWGN 20 dB baseline 已在 14-vCPU VMware VM 驗證通過。每次重跑只改 `RUN_ID`；不要重用已存在的 Dataset，否則舊 frame、event 與新 log 會混在一起。

```bash
cd /home/jasmine/workarea/OpenISAC_Offline_Power_Control

ROOT="$PWD"
RUN_ID=manual_pc_dynamic_flat20_r01
LAUNCH_DIR="$ROOT/build/launch_${RUN_ID}"
RECORDING="$ROOT/build/data/${RUN_ID}/communication"
RESULT_DIR="$ROOT/build/results/${RUN_ID}/communication"

test ! -e "$LAUNCH_DIR"
test ! -e "$RECORDING"
test ! -e "$RESULT_DIR"
mkdir -p "$LAUNCH_DIR/logs" "$RESULT_DIR"
```

若任何 `test ! -e` 失敗，表示名稱已用過；請改新的 `RUN_ID`，不要刪除或覆寫舊結果。

### 2.3 產生 YAML，但仍手動啟動程式

設定產生器只建立 YAML 與 `run.json`，不會啟動 simulator、BS、UE 或 UDP sender，因此後續仍是完整手動模擬：

```bash
python3 -B scripts/configure_power_control_isac_sim.py \
  --bs-template config/BS_Sim_Record.yaml \
  --ue-template config/UE_Sim_Record.yaml \
  --bs-output "$LAUNCH_DIR/BS.yaml" \
  --ue-output "$LAUNCH_DIR/UE.yaml" \
  --recording "$RECORDING" \
  --channel-profile graded_multitap_tdl \
  --snr-db 22 \
  --bs-frame-stride 1 \
  --ue-frame-stride 1 \
  --bs-max-frames 1000 \
  --ue-max-frames 1000 \
  --capture-mode isac \
  --minimum-average-rate 4.5

cp build/BS build/UE build/ChannelSimulator "$LAUNCH_DIR/"
test ! -f build/fftw_wisdom.dat || cp build/fftw_wisdom.dat "$LAUNCH_DIR/"
```

BS、UE 不接受 YAML 路徑參數，只讀取目前工作目錄的 `BS.yaml`、`UE.yaml`。使用獨立 `LAUNCH_DIR` 可以保存該 Run 的 YAML、執行 log 與 PID，不會覆寫 `build/BS.yaml`、`build/UE.yaml` 或其他使用者工作。

### 2.4 手動核對 bounded `isac_full` 參數

開啟兩份設定：

```bash
nano "$LAUNCH_DIR/BS.yaml"
nano "$LAUNCH_DIR/UE.yaml"
```

設定產生器的短測試 cadence 較激進；正式 VMware 模擬請使用下列 bounded `isac_full` 設定。

BS：

```yaml
simulation:
  session: oisac_pc_manual_flat20_r01  # 每個 Run 唯一

power_control:
  csi_min_observations: 8
  optimizer_update_interval_frames: 128
  optimizer_activation_lead_frames: 64
  dynamic_announcement_interval_frames: 16

cpu_cores:
  main_cpu_core: 7

offline_recorder:
  profile: isac_full
  queue_capacity_frames: 1024
  start_trigger: first_payload
  start_frame: 0
  max_frames: 1000
  frame_stride: 1
```

UE：

```yaml
simulation:
  session: oisac_pc_manual_flat20_r01  # 必須與 BS 完全相同

downlink:
  frame_queue_size: 128

power_control:
  dynamic_announcement_interval_frames: 16

uplink:
  idle_waveform: random_qpsk

sync_tracking:
  sync_queue_size: 64

cpu_cores:
  demod_worker_cpu_cores: [8]
  ldpc_worker_cpu_cores: [9]
  main_cpu_core: 7

offline_recorder:
  profile: isac_full
  queue_capacity_frames: 1024
  start_trigger: first_payload
  start_frame: 0
  max_frames: 1000
  frame_stride: 1
```

同時確認：

- `offline_recorder.output_dir` 是本 Run 的絕對 `$RECORDING`；BS／UE 必須相同。
- BS、UE `dataset_id` 必須不同，通常分別以 `_bs`、`_ue` 結尾。
- `yaml_snapshots: [BS.yaml, UE.yaml]` 保持不變。
- `simulation.session` 兩端相同，但不可與仍在執行的舊 Run 相同。
- `frame_stride` 必須是 `1`，否則 preflight 會拒絕，且無法可靠保留共同 `packet_sequence`。
- 不建議 `max_frames: 0`。無界限錄製容易耗盡 VM 磁碟；`isac_full` 大小依 sensing batch 數而異，啟動前必須確認空間。
- CPU core 編號必須存在。14-vCPU VM 只能使用 `0-13`；不要使用 core `14`、`15`。

若 VM 的 vCPU 數或既有 CPU 配置不同，先執行 `nproc` 與 `lscpu -e`，再選擇未超出範圍且不重疊的 demod／LDPC worker core。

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

16 種星座固定配置請直接使用：

- `config/BS_N310_Monostatic_2USRP_SISO_Fixed_Constellation_Power_Control.yaml`
- `config/UE_N310_Monostatic_2USRP_SISO_Fixed_Constellation_Power_Control.yaml`
- 文件片段：`docs/Power_Control/config/Power_Control_Phase1_Mixed16.yaml`

兩端各把 1024 個 subcarrier 均分成 16 段，每種星座 64 個 subcarrier，並使用相同 plan：

```yaml
power_control:
  enabled: true
  optimizer_enabled: false
  dynamic_enabled: false
  plan_id: 2100
  activation_frame: 0
  default_constellation: QPSK
  default_power_linear: 1.0
  minimum_average_rate: 0.0
  ber_threshold: 1.0e-4
  coherent_symbols: 16
  allocations:
    - {first_subcarrier: 0,   last_subcarrier: 63,   constellation: QPSK,            power_linear: 1.00}
    - {first_subcarrier: 64,  last_subcarrier: 127,  constellation: 16QAM,           power_linear: 1.00}
    - {first_subcarrier: 128, last_subcarrier: 191,  constellation: 64QAM,           power_linear: 1.00}
    - {first_subcarrier: 192, last_subcarrier: 255,  constellation: 256QAM,          power_linear: 1.00}
    - {first_subcarrier: 256, last_subcarrier: 319,  constellation: 8APSK,           power_linear: 1.00}
    - {first_subcarrier: 320, last_subcarrier: 383,  constellation: 16APSK,          power_linear: 1.00}
    - {first_subcarrier: 384, last_subcarrier: 447,  constellation: 32APSK,          power_linear: 1.00}
    - {first_subcarrier: 448, last_subcarrier: 511,  constellation: A-64APSK,        power_linear: 1.00}
    - {first_subcarrier: 512, last_subcarrier: 575,  constellation: B-64APSK,        power_linear: 1.00}
    - {first_subcarrier: 576, last_subcarrier: 639,  constellation: C-64APSK,        power_linear: 1.00}
    - {first_subcarrier: 640, last_subcarrier: 703,  constellation: D-16APSK,        power_linear: 1.00}
    - {first_subcarrier: 704, last_subcarrier: 767,  constellation: E-16APSK,        power_linear: 1.00}
    - {first_subcarrier: 768, last_subcarrier: 831,  constellation: F-16APSK,        power_linear: 1.00}
    - {first_subcarrier: 832, last_subcarrier: 895,  constellation: B-64APSK-offset, power_linear: 1.00}
    - {first_subcarrier: 896, last_subcarrier: 959,  constellation: C-64APSK-offset, power_linear: 1.00}
    - {first_subcarrier: 960, last_subcarrier: 1023, constellation: D-16APSK-offset, power_linear: 1.00}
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
  optimizer_sensing_csi_source: monostatic
  optimizer_average_power: 6.0
  optimizer_peak_power: 10.0
  optimizer_minimum_average_rate: 4.5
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
  optimizer_monostatic_channel: 0
  optimizer_joint_csi_max_age_frames: 256
  optimizer_activation_lead_frames: 64
  optimizer_plan_id_base: 3000
  dynamic_enabled: true
  dynamic_announcement_interval_frames: 16
  dynamic_maximum_announcement_retries: 0
```

`monostatic` 以校正後、MTI 前的 BS 感知 CSI 最佳化感知目標；uplink CSI 仍只負責 BER 與最低資料率限制。兩份 CSI 會以 native subcarrier 順序寫入 BS TX frame artifacts。

此模式要求 BS `sensing.rx_channel_count > 0`，且 `optimizer_monostatic_channel` 必須指向存在的 sensing channel。Power Control 模式只能在 YAML 啟動時選擇，修改後需重啟 BS；ZMQ `control_port` 不會即時切換 optimizer。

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

### 5.4 單 N310、無 UE

直接使用 `config/BS_N310_Monostatic_1USRP.yaml`。此模式設定：

```yaml
power_control:
  enabled: true
  optimizer_enabled: true
  optimizer_sensing_csi_source: monostatic
  optimizer_standalone_monostatic: true
  optimizer_minimum_average_rate: 6.0
  dynamic_enabled: true
uplink:
  enabled: false
```

BS 由 Monostatic CSI 產生 sensing-only plan，在本機 staging／activation，不送 announcement、不等待 UE ACK。
此模式不能宣稱通訊 BER／最低資料率保證。啟動 BS 後持續送 UDP `50000`，plan 才會套用到 payload RE。

### 5.5 重要參數

| 參數 | 意義 |
| --- | --- |
| `optimizer_average_power` | 全部 subcarrier 的平均線性功率限制。 |
| `optimizer_peak_power` | 單一 subcarrier 的線性功率限制。 |
| `optimizer_minimum_average_rate` | 最低平均 bits/RE；standalone 預設 `6.0` 以保留星座＋功率聯合選擇，設 `0` 會退化為全 QPSK。 |
| `optimizer_ber_threshold` | optimizer 模型的 BER 限制，不是量測 BER。 |
| `optimizer_communication_noise` | optimizer 內部模型雜訊，不等於 ChannelSimulator SNR。 |
| `optimizer_sensing_csi_source` | `analytic` 使用解析式目標；`monostatic` 使用 BS 感知 CSI。 |
| `optimizer_standalone_monostatic` | 無 UE 時使用 BS 本機 staging／activation。 |
| `optimizer_monostatic_channel` | Joint 模式使用的 BS sensing channel index。 |
| `optimizer_joint_csi_max_age_frames` | communication／monostatic CSI 允許的最大 frame 差。 |
| `csi_min_observations` | 產生第一個 CSI snapshot 前的 observation 數。 |
| `optimizer_update_interval_frames` | 兩次 optimizer 執行的最小 observation 間隔。 |
| `csi_normalize_mean_gain` | 正規化 CSI 平均增益，保留頻率選擇性形狀。 |
| `optimizer_activation_lead_frames` | candidate 設定的預定 activation frame 提前量。 |
| `dynamic_announcement_interval_frames` | 尚未收到 ACK 時的公告重送間隔。 |
| `dynamic_maximum_announcement_retries` | `0` 代表持續重送直到 ACK。 |

### 5.6 自動執行單機、無 UE 模擬

```bash
cd /home/jasmine/workarea/OpenISAC_Offline_Power_Control
OUT="$PWD/vmware_results/standalone_monostatic_r01"
bash scripts/run_standalone_monostatic_case.bash \
  "$PWD" graded_multitap_tdl 22 "$OUT" 4
```

腳本只啟動 `ChannelSimulator` 與 `BS`；預設不送 UDP，並要求本地計畫自行出現 `power_control_plan_staged_local` 與 `power_control_plan_activated_bs`。如需同時測試通訊 payload，可在命令最後加上 `udp`。

#### Idle 完整星座驗證

BS 的 idle payload RE 使用所選星座的完整字母表：每個子載波將全部 label
各用一次，再重新洗牌；序列跨 frame 延續，計畫改變才重新初始化。
符號乘上 `sqrt(power_linear[k])`，完整週期的平均能量及四階矩符合星座模型。
這是均衡的測試序列，並非獨立同分布的通訊資料；單一 frame 或部分週期不保證精確平均功率。
sync、comb pilot、midframe pilot、保留的 sensing RE 不消耗此序列。

感測及 recorder 保留實際 TX grid。實際送出計畫改變時，捨棄舊計畫未完成的 CPI，
從新 frame 開始感測批次，記錄 `sensing_power_control_plan_boundary` 及捨棄符號數。
缺幀導致採樣中斷時同樣重啟部分 CPI，記錄 `sensing_sampling_gap`；保留 MTI 歷史。
已完成的 CPI 不受影響。計畫必須維持足夠時間，才有完整星座週期與可完成的 CPI。

以下為 VMware 的有界驗證設定，最低平均階數仍為 6；10 MS/s 用於降低虛擬機錄製負載，
不更動 N310 設定檔，也不代表已驗證 N310 的最高即時取樣率。

```bash
OUT="$PWD/vmware_results/idle_full_notch"
bash scripts/run_standalone_monostatic_case.bash \
  "$PWD" flat_awgn 40 "$OUT" 16 idle \
  --record-start-frame 0 --max-frames 1000 --activation-lead-frames 32 \
  --sensing-symbol-stride 20 --optimizer-update-interval 8 \
  --optimizer-iterations 100 --optimizer-rate-samples 31 --optimizer-power-samples 41 \
  --average-power 1 --peak-power 4 --sample-rate 10000000 \
  --sensing-scene two_path_notch --sensing-backend
python3 -B scripts/check_recording.py "$OUT/recordings" --output "$OUT/recording_check.json"
python3 -B scripts/validate_idle_constellation_recording.py \
  "$OUT/recordings/standalone_flat_awgn_snr40_bs" --output "$OUT/analysis"
python3 -B scripts/analyze_sensing_recording.py "$OUT/recordings" \
  --mode monostatic --no-videos --plot-every-frames 25 --output "$OUT/sensing_analysis"
```

`--sensing-scene two_path_notch` 使用兩個等強靜態反射及一個移動目標建立單站 CSI 凹口。
`flat_awgn` 只指定 communication taps；無 UE 模式的單站 CSI 由 `simulation.targets` 決定。
改用 `--sensing-scene template` 可比較原本的 30 m / 5 m/s、75 m / -3 m/s、120 m 靜態場景。
驗證器檢查每個有 idle payload RE 的子載波、所有實際錄下的計畫及 TX/感測參考；
有限錄製窗口的 label 次數差允許最多 2。stride 抽樣覆蓋另列，不保證單一 CPI 涵蓋 256 點。

現有離線 CFAR 僅在 training/guard window 完整的區域搜尋：1024 range bins 時，
`train_range=8`、`guard_range=2`，前 10 bins 不會偵測。在 10 MS/s 下約為前 150 m；
因此 template 場景的 RD 可以有正常目標峰值，但預設 CFAR 仍漏報近距離目標。
應依所需距離重新設計 CFAR 邊界／單側訓練窗口，或使用足夠頻寬縮小此盲區；
不能以降低偵測門檻代替缺失的搜尋區域。

### 5.7 自動執行 analytic／monostatic A/B

```bash
cd /home/jasmine/workarea/OpenISAC_Offline_Power_Control
OUT="$PWD/vmware_results/joint_csi_ab_r01"

bash scripts/run_joint_csi_ab_case.bash "$PWD" analytic \
  graded_multitap_tdl 22 "$OUT" 20
bash scripts/run_joint_csi_ab_case.bash "$PWD" monostatic \
  graded_multitap_tdl 22 "$OUT" 20

python3 -B scripts/compare_joint_csi_plans.py \
  "$OUT/recordings_analytic/graded_multitap_tdl_snr22_analytic_bs" \
  "$OUT/recordings_monostatic/graded_multitap_tdl_snr22_monostatic_bs" \
  --output "$OUT/joint_csi_plan_comparison.json"
```

比較報告同時檢查平均功率、峰值功率、最低資料率及 monostatic CSI 加權感知能量；它不等同實測 BER／PER。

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

正式模擬的 BS／UE 必須同時使用 `profile: isac_full`，並驗證 communication 與 sensing roles。
只有在定位 handshake／主機負載問題時，才可另開不列入正式結果的 `communication_full` 診斷 Run；修正後必須重新以 `isac_full` 錄製與驗收。

`target_snr_db` 主要控制 downlink／sensing。BS optimizer 使用 reciprocal uplink CSI，因此不能只根據 `target_snr_db` 推論 optimizer 實際看到的 uplink SNR。Deep-notch 的相對 tap delay、gain 與 phase 才是 subcarrier gain 形狀的主要來源。

Deep-notch 只提高產生混合星座／不同功率的機會，不保證 optimizer 一定選出多種星座。若必須確認 16 種 modem，使用第 4 節固定配置。

### 6.1 VMware r10 已驗證的混合星座設定

```text
RUN_ID: codex_isac_full_graded5_snr22_rmin4p5_r10
profile: isac_full
channel_profile: graded_multitap_tdl
target_snr_db: 22
optimizer_average_power: 6.0
optimizer_peak_power: 10.0
optimizer_minimum_average_rate: 4.5
optimizer_ber_threshold: 1e-4
max_frames: 1000（每個 communication role）
```

通訊 taps 為 `(delay, gain dB, phase deg)`：`(0,-38.862,0)`、`(2,-40.862,165)`、
`(6,-43.862,70)`、`(13,-46.862,-110)`、`(23,-50.862,25)`。

`plan_id=3003` 實際在 1024 個 subcarrier 使用 7 種星座：`32APSK=581`、
`D-16APSK=135`、`QPSK=104`、`D-16APSK-offset=75`、`16APSK=68`、
`A-64APSK=51`、`256QAM=10`。這是 optimizer 的正常最優選擇；不要求用滿全部 16 種。

驗證結果：`valid=true`；DL `714/715=99.86%`，UL `687/702=97.86%`，分母皆為
`effective_payload_tx_frames`。BS monostatic 與 UE bistatic 皆有資料，recorder drop／writer failure 為 0；
另有一次 BS TX underflow，必須如實保留，不能宣稱完全無 underflow。

本機結果：`vmware_results/codex_isac_full_graded5_snr22_rmin4p5_r10/`；subcarrier-to-constellation 圖使用
`scripts/plot_power_control_recording_allocation.py` 產生，結果在 `allocation/fig4_allocation_graded_multitap_tdl.png`。

## 7. 完整手動啟動流程

### 7.1 啟動前 Preflight

在任一程式啟動前執行：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline_Power_Control

ROOT="$PWD"
RUN_ID=manual_pc_dynamic_flat20_r01
LAUNCH_DIR="$ROOT/build/launch_${RUN_ID}"

python3 -B scripts/preflight_recording.py \
  "$LAUNCH_DIR/BS.yaml" \
  "$LAUNCH_DIR/UE.yaml" \
  --mode pair \
  --launch-dir "$LAUNCH_DIR"
```

Preflight 必須結束為成功，並確認：

- BS／UE `power_control.enabled: true`。
- BS `optimizer_enabled: true`、`dynamic_enabled: true`。
- UE `optimizer_enabled: false`、`dynamic_enabled: true`。
- BS／UE `uplink.enabled: true`，BS `simulation.enable_uplink: true`。
- BS／UE `simulation.session` 完全相同。
- BS／UE recorder output、profile 與 `frame_stride: 1` 正確。
- 磁碟估算後仍有足夠保留空間。

再確認沒有舊程序占用相同 shared-memory session 或 UDP port：

```bash
pgrep -a ChannelSimulator || true
pgrep -a BS || true
pgrep -a UE || true
ss -lunp | grep -E ':(50000|50002)\b' || true
```

若看到舊 Run，先確認 PID、`/proc/<PID>/exe` 與 `/proc/<PID>/cwd`，再正常停止；不要直接 `pkill -9`。

### 7.2 每個 Terminal 都要設定的變數

每個新 Terminal 的 shell 變數彼此不共享，因此 Terminal 1、2、3、4 都先執行：

```bash
ROOT=/home/jasmine/workarea/OpenISAC_Offline_Power_Control
RUN_ID=manual_pc_dynamic_flat20_r01
LAUNCH_DIR="$ROOT/build/launch_${RUN_ID}"
RECORDING="$ROOT/build/data/${RUN_ID}/communication"
RESULT_DIR="$ROOT/build/results/${RUN_ID}/communication"
export OPENISAC_ASSET_DIR="$ROOT"
```

`OPENISAC_ASSET_DIR` 不可省略。從巢狀 `LAUNCH_DIR` 啟動時，BS／UE 需要它定位 repository 內的 `LDPC_504_1008.alist` 等資產。

### 7.3 Terminal 1：先啟動 ChannelSimulator

```bash
cd "$LAUNCH_DIR"
./ChannelSimulator BS.yaml 2>&1 | tee -i logs/simulator.log
```

看到 shared-memory ready 訊息後才能繼續。若要在另一個 Terminal 核對，使用大小寫不敏感搜尋：

```bash
grep -qi 'shared memory' "$LAUNCH_DIR/logs/simulator.log"
```

不要使用大小寫敏感的 `grep -q 'shared memory'`；實際訊息可能是 `Shared memory`。

### 7.4 Terminal 2：第二個啟動 UE，先預熱 cold-start

```bash
cd "$LAUNCH_DIR"
./UE 2>&1 | tee -i logs/ue.log
```

UE 此時尚未收到 BS 波形，因此不可能進入 `NORMAL`。先讓 FFTW、demod 與 LDPC worker 完成 cold-start；r08 使用約 3 秒預熱：

```bash
sleep 3
grep -E 'demod worker|LDPC decode worker' "$LAUNCH_DIR/logs/ue.log" || true
```

不要在此步驟等待 `receiver state NORMAL`，否則會永久等待尚未啟動的 BS。

### 7.5 Terminal 3：UE 預熱後啟動 BS，再等待 NORMAL

```bash
cd "$LAUNCH_DIR"
./BS 2>&1 | tee -i logs/bs.log
```

BS 開始送出波形後，才從另一個 Terminal 等待 UE 明確進入：

```text
[UE] receiver state NORMAL; downlink and uplink payload traffic may start.
```

輪詢命令：

```bash
until grep -q 'receiver state NORMAL' "$LAUNCH_DIR/logs/ue.log"; do
  sleep 0.2
done
```

正確且已驗證的啟動順序只有：

```text
ChannelSimulator → UE 預熱約 3 秒 → BS → 等待 UE NORMAL → UDP 流量
```

不要採用 `ChannelSimulator → BS → UE`，也不要在 BS 啟動前等待 UE `NORMAL`。

### 7.6 動態模式的狀態順序

| 階段 | 觸發條件 | 應觀察結果 |
| --- | --- | --- |
| CSI bootstrap | UE 已同步，BS 收到 reciprocal uplink | BS 累積 CSI observation。 |
| Candidate | observation 達 `csi_min_observations` | BS candidate generated。 |
| Stage／announce | Phase 4 接受 candidate | BS staged；Dataset 記錄 announced。 |
| UE ACK | UE 解碼 announcement | UE staged and queued ACK。 |
| ACK accepted | BS 解碼 uplink ACK | BS log 顯示 `UE ACK accepted`。 |
| BS activation | ACK 後編碼第一筆一般 DL payload | Dataset 記錄 `activated_bs`。 |
| UE activation | UE 解碼帶 plan tag 的一般 DL payload | Dataset 記錄 `activated_ue`。 |

ACK 只代表雙方同意 plan，**不等於 activation**。Warm-up 結束條件是 `UE ACK accepted`；接著必須送一般 downlink payload。

### 7.7 Terminal 4：先送 uplink bootstrap

在 BS 已啟動且 UE 為 `NORMAL` 後執行：

```bash
cd "$ROOT"
python3 -B scripts/udp_sender.py \
  --port 50002 \
  --duration 6 \
  --interval 0.01 \
  --payload-bytes 256 \
  >"$LAUNCH_DIR/logs/uplink_sender.log" 2>&1 &
UL_SENDER_PID=$!
```

Port `50002` 是 UE → BS uplink。`random_qpsk` idle waveform 可維持 CSI，但正式 UL UDP payload 可留下 packet-sequence ground truth，並使 ACK 流程更容易穩定完成。

輪詢 BS log，最多等 30 秒：

```bash
ACK_SEEN=0
for _ in $(seq 1 600); do
  if grep -q 'UE ACK accepted' "$LAUNCH_DIR/logs/bs.log"; then
    ACK_SEEN=1
    break
  fi
  sleep 0.05
done
test "$ACK_SEEN" -eq 1
```

若 `test` 失敗，不要假裝成功或先送大量 DL；依第 10 節檢查同步、uplink、queue 與 event。

### 7.8 ACK accepted 後立即送 downlink activation payload

```bash
cd "$ROOT"
python3 -B scripts/udp_sender.py \
  --port 50000 \
  --duration 4 \
  --interval 0.005 \
  --payload-bytes 256 \
  >"$LAUNCH_DIR/logs/downlink_sender.log" 2>&1 &
DL_SENDER_PID=$!

wait "$DL_SENDER_PID"
wait "$UL_SENDER_PID"
```

Port `50000` 是 BS → UE downlink。第一筆 ACK 後的一般 DL payload 觸發 BS activation；UE 成功解碼帶 plan tag 的 DL payload 後才觸發 UE activation。若完全不送 port `50000`，即使已有 ACK，也不會形成完整動態測試。

### 7.9 等待錄製視窗完成

1000 frames/role 時，每個 BS／UE Dataset 最終各有 `2000` 筆 index。可在 Terminal 4 監看：

```bash
BS_INDEX="$RECORDING/flat_awgn_snr20_bs/index.jsonl"
UE_INDEX="$RECORDING/flat_awgn_snr20_ue/index.jsonl"

RECORDING_COMPLETE=0
for _ in $(seq 1 120); do
  BS_COUNT=$(test -f "$BS_INDEX" && wc -l < "$BS_INDEX" || echo 0)
  UE_COUNT=$(test -f "$UE_INDEX" && wc -l < "$UE_INDEX" || echo 0)
  echo "BS=$BS_COUNT UE=$UE_COUNT"
  if [ "$BS_COUNT" -ge 2000 ] && [ "$UE_COUNT" -ge 2000 ]; then
    RECORDING_COMPLETE=1
    break
  fi
  sleep 1
done

if [ "$RECORDING_COMPLETE" -ne 1 ]; then
  echo "120 秒內未錄滿；請正常停止 UE、BS、Simulator，再依第 10 節除錯。" >&2
fi
```

上述 Dataset 名稱由 `flat_awgn` 與 `20 dB` 產生；若改了 profile 或 SNR，先用 `find "$RECORDING" -name index.jsonl` 取得實際路徑。

### 7.10 固定模式的差異

固定模式仍採 `ChannelSimulator → UE 預熱 → BS → UE NORMAL`。它不需要 CSI candidate、announcement 或 ACK；UE 進入 NORMAL 後可直接同時送 port `50000` 與 `50002` 的一般 payload，再依相同方式等待錄製完成與驗證 Dataset。

### 7.11 正常停止順序

Sender 結束且錄製視窗完成後：

1. Terminal 2 的 UE 按一次 `Ctrl+C`，等待 recorder flush、程式返回 shell。
2. Terminal 3 的 BS 按一次 `Ctrl+C`，等待 recorder flush、程式返回 shell。
3. Terminal 1 的 ChannelSimulator 按一次 `Ctrl+C`。

正確停止順序：

```text
UE → BS → ChannelSimulator
```

不要直接關閉 Terminal，也不要先使用 `kill -9`。若必須從其他 Terminal 停止，先確認精確 PID：

```bash
readlink -f "/proc/$PID/exe"
readlink -f "/proc/$PID/cwd"
kill -INT "$PID"
```

不要只比對 `/proc/<PID>/comm`；Linux 可能把 `ChannelSimulator` 截斷成 `ChannelSimulato`。

## 8. 驗證協商與 activation events

先找出兩端 Dataset：

```bash
find "$RECORDING" -name dataset.json -o -name events.jsonl
```

列出所有 Power Control event：

```bash
find "$RECORDING" -name events.jsonl -exec \
  grep -H -E 'power_control_(candidate|plan_)' {} +
```

成功的動態閉迴路至少應包含：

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

可用 Python 統計各 event 次數：

```bash
python3 - "$RECORDING" <<'PY'
import collections
import json
import pathlib
import sys

for path in sorted(pathlib.Path(sys.argv[1]).glob("**/events.jsonl")):
    counts = collections.Counter()
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            event = json.loads(line).get("event")
            if event and event.startswith("power_control_"):
                counts[event] += 1
    print(path)
    for event, count in sorted(counts.items()):
        print(f"  {event}: {count}")
PY
```

`candidate_not_applied` 是 Phase 3 metadata 的預期狀態，表示 candidate 不能跳過 Phase 4 直接改變波形；它不是 optimizer 失敗。少量 `power_control_plan_ack_rejected` 只有在後續確實有 acknowledged、雙端 activation，且完整驗證通過時才可視為已恢復。

## 9. Dataset、四方向與執行期驗證

### 9.1 執行驗證工具

```bash
cd "$ROOT"
mkdir -p "$RECORDING/analysis" "$RESULT_DIR"

python3 -B scripts/check_recording.py \
  "$RECORDING" \
  --output "$RECORDING/analysis/recording_check.json"

python3 -B scripts/analyze_communication_recording.py \
  "$RECORDING" \
  --output "$RESULT_DIR/communication" \
  --no-plots

python3 -m json.tool "$RECORDING/analysis/recording_check.json"
python3 -m json.tool "$RESULT_DIR/communication/communication_report.json"
```

### 9.2 掃描 runtime log

```bash
grep -ERn \
  'ERROR|RX frame queue full|err_beyond_cp|writer failure|dropping packet|invalid plan announcement' \
  "$LAUNCH_DIR/logs" || true
```

`grep` 沒有輸出才是乾淨結果。不要因分析報告沒有 Dataset error 就忽略 queue overflow、同步 reset 或 CP error。

### 9.3 完整 PASS 條件

下列條件必須同時成立：

- `recording_check.json`：`health_ok: true`、`errors: []`。
- `communication_report.json` 沒有 Dataset validation error，且 matched coverage 大於 0。
- 四個 role 都存在：`bs_downlink_tx`、`bs_uplink_rx`、`ue_downlink_rx`、`ue_uplink_tx`。
- 四個 role 在本 baseline 都各有 `1000` frames。
- `dynamic_plan_frames > 0`，而且 `bs_downlink_tx`、`ue_downlink_rx` 都有 dynamic-plan frame。
- `dynamic_constellation_counts_by_role` 同時列出 BS DL TX 與 UE DL RX 實際使用的動態星座計數。
- BS `power_control_plan_activated_bs > 0`。
- UE `power_control_plan_activated_ue > 0`。
- `packet_sequence_overlap.downlink > 0`、`packet_sequence_overlap.uplink > 0`。
- recorder 的 `frames_dropped_queue_full`、`writer_failures`、`events_dropped_queue_full`、`frames_not_submitted` 全為 `0`。
- runtime log 的錯誤關鍵字計數全為 `0`。

只符合其中一部分不能宣告成功。例如「ACK accepted 但沒有 activation」、「validator valid 但 dynamic frames 為 0」，或「Dataset complete 但 UE 有 queue overflow」都仍是失敗。

Flat-AWGN 20 dB 可能合法地得到所有 `1024` 個子載波皆為 `64QAM`、`power_linear` 約 `6.0`。單一星座不代表動態流程失敗；它只是平坦通道的最佳解。`bs_uplink_rx` 仍是 QPSK，因為目前動態 Power Control 只套用 downlink payload。

## 10. 常見問題

### 10.1 看不到 candidate、staged、ACK accepted

依序檢查：

1. BS 是否加入 `logging.modules.sensing: info`。
2. UE 是否加入 `logging.modules.demod: info`。
3. grep 路徑是否為 `$LAUNCH_DIR/logs/bs.log`、`ue.log`；執行 log 不在 Dataset 目錄。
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

### 10.9 啟動後找不到 `LDPC_504_1008.alist`

從獨立 launch directory 啟動時，相對 asset 路徑不再指向 repository root。確認每個 Terminal 都有：

```bash
export OPENISAC_ASSET_DIR=/home/jasmine/workarea/OpenISAC_Offline_Power_Control
```

### 10.10 出現 `RX frame queue full` 或 `err_beyond_cp`

先停止正式 Run。除錯時可另用 flat-AWGN、`communication_full`、CFO/SFO/timing 全零定位問題；14-vCPU 的穩定起點是 UE `frame_queue_size: 128`、`sync_queue_size: 64`、demod core `[8]`、LDPC core `[9]`。修正後必須使用新 `RUN_ID` 回到 `isac_full` 重跑，診斷 Run 不列入正式結果。

### 10.11 有 activation，但 `dynamic_plan_frames = 0`

Activation 發生得太晚，recorder 已用完 frame budget。確認啟動順序為 Simulator → UE 預熱 → BS → UE NORMAL，ACK 後立即送 DL，並使用 `max_frames: 1000`。不要把 `max_frames` 縮成 400，也不建議改成無限錄製。

### 10.12 Uplink／downlink overlap 為 0

BS 與 UE 沒錄到相同 packet sequence。常見原因是 sender 在 UE `NORMAL` 前開始、UE 未預熱就先啟動 BS，或錄製視窗過短。不得用 `frame_stride > 1` 補救；必須保持 stride 1，修正啟動時序與 frame budget。

### 10.13 尚未送 UDP，recorder 就開始

`first_payload` 不保證只由外部 UDP 觸發。Power-control announcement 等已解碼控制活動也可能 arm recorder，因此不能靠把 `idle_waveform` 改成 zero 延後錄製。保持 `random_qpsk`，用正確啟動順序、1000-frame 視窗與 ACK 後立即 DL 控制有效資料區間。

### 10.14 Dataset 太大或磁碟不足

先停止新 Run，不要刪除仍在寫入的 Dataset。使用 `df -h "$ROOT/build/data"` 檢查空間；降低負載時優先縮短 sensing 範圍或分開實驗，不要把 communication `frame_stride` 改成大於 1。每次執行 preflight，並保留至少其估算值加安全餘量。

更完整的實際失敗紀錄與 r01-r08 修正過程，參考 [VMware 動態模擬問題、修正與 r08 結果](VMware_Dynamic_Power_Control_Troubleshooting_zh-TW.md)。

## 11. 通訊、圖形與能量分析

```bash
cd "$ROOT"

python3 -B scripts/analyze_communication_recording.py \
  "$RECORDING" \
  --output "$RESULT_DIR/communication" \
  --no-plots

python3 -B scripts/analyze_power_control_safety.py \
  "$RECORDING" \
  --output "$RESULT_DIR/power_control"
```

通訊分析應包含 BS downlink TX、UE downlink RX、UE uplink TX、BS uplink RX。Downlink 星座圖依 QPSK、QAM、APSK 類型使用不同顏色並附圖例。

`power_control_safety.json` 必須為 `compliant: true` 且 `errors: []`。此報告驗證的是數位 IQ、plan 平均／峰值功率、normalized RMS、peak 與 PAPR，不等於 N310 RF connector 的實際輸出功率量測。

# USRP N310 實體測試快速診斷手冊

本文件只處理兩種實體拓樸：

1. 單台 N310、只有 BS：Monostatic CSI 驅動 BS 本機 Power Control。
2. 兩台 N310、BS＋UE：先排除 downlink 同步問題，再啟用 Joint Power Control。

目標是用最少 A/B Run，把問題快速縮小到 config、host/transport、BS baseband、RF chain、UE ADC，或 UE 同步／tracking 軟體。

## 1. 先分清楚兩種成功條件

| 模式 | 必須存在 | 不應要求 |
|---|---|---|
| 單 N310／BS-only | Monostatic CSI、`power_control_plan_staged_local`、`power_control_plan_activated_bs` | UE `NORMAL`、uplink、announcement、UE ACK、`activated_ue` |
| 雙 N310／BS＋UE baseline | `Sync found` 後穩定進入 `receiver state NORMAL`、可解碼一般 payload | Power Control activation |
| 雙 N310／Joint Power Control | UL CSI、plan announcement/ACK、一般 DL payload、BS/UE 兩端 activation | 只有 ACK 就宣稱已 activation |

同步未穩定前不要測雙站 Dynamic Power Control。先使用 Recording baseline，避免 optimizer、plan protocol 與同步錯誤混在一起。

## 2. 每次 Run 的共同準備

### 2.1 RF 安全

- 接線、換 port、換衰減器前先停止 TX。
- 不得把任何 `TX/RX` 無衰減直接接到接收端。
- 從 `tx_gain: 0` 與固定低 RX gain 開始；衰減量依量測功率與設備限制決定，不以文件範例代替。
- 雙站只診斷 downlink 時，先只接 `BS TX/RX → attenuator → UE 實際選到的 RX port`。
- 要測 uplink／Joint Power Control，再接 `UE TX/RX → attenuator → BS RX2`。

### 2.2 保存真正執行的設定

BS 固定讀取目前工作目錄的 `BS.yaml`，UE 固定讀取 `UE.yaml`。不要用範本內容推測實際 Run。

```bash
export RUN_ID=YYYYMMDD_HHMM_n310_r01
mkdir -p "build/run/$RUN_ID"
cp build/BS.yaml "build/run/$RUN_ID/BS.active.yaml"
test ! -f build/UE.yaml || cp build/UE.yaml "build/run/$RUN_ID/UE.active.yaml"
git rev-parse HEAD | tee "build/run/$RUN_ID/git_commit.txt"
sha256sum build/BS.yaml build/UE.yaml 2>/dev/null | tee "build/run/$RUN_ID/yaml_sha256.txt"
```

雙 PC 時，兩台主機都保存 BS、UE YAML 與 hash。共同 OFDM 欄位必須一致：

```bash
rg -n 'sample_rate|center_freq|fft_size|cp_length|sync_pos|num_symbols|zc_root|pilot_positions|enable_sec_sync_symbol|enable_cfo_training_sequence|cfo_training_period_samples|clock_source|time_source' \
  build/BS.yaml build/UE.yaml
```

若本次實際 BS/UE 設定已使用：

```yaml
enable_sec_sync_symbol: true
enable_cfo_training_sequence: true
```

兩端都保持 `true`，不要為了配合範本改回 `false`。診斷重點是兩端完全一致；兩個都切成 `false` 仍無法進入 `NORMAL`，不能據此判定是這兩個功能造成問題。

### 2.3 保存 UHD、網路與時鐘證據

```bash
export N310_IP=192.168.20.2
export CLOCK_SOURCE=internal
export TIME_SOURCE=internal
uhd_config_info --version | tee "build/run/$RUN_ID/uhd_version.txt"
uhd_find_devices --args "type=n3xx,addr=$N310_IP" | tee "build/run/$RUN_ID/uhd_find_devices.txt"
uhd_usrp_probe --args "type=n3xx,addr=$N310_IP,master_clock_rate=122.88e6,clock_source=$CLOCK_SOURCE,time_source=$TIME_SOURCE" \
  | tee "build/run/$RUN_ID/uhd_usrp_probe.txt"
```

另確認 N310 NIC 為 10 GbE、MTU 9000、jumbo ping 與 `benchmark_rate` 通過。這只證明 transport，不能代替 OpenISAC 同步測試。

### 2.4 開啟可判讀的 log

同步診斷時，在實際 `UE.yaml` 使用：

```yaml
logging:
  default_level: warn
  timestamps: true
  force_error: true
  modules:
    sync: info
```

這會保留 `Sync found`、CFO、alignment、reset 與 `NORMAL` 證據，不必把所有模組切到 debug。

## 3. 路徑 A：單 N310、單 BS Power Control

### 3.1 拓樸與設定契約

使用 `config/BS_N310_Monostatic_1USRP.yaml` 建立實際 `build/BS.yaml`。主要契約是：

```yaml
radio:
  radio_backend: uhd
power_control:
  enabled: true
  optimizer_enabled: true
  optimizer_sensing_csi_source: monostatic
  optimizer_standalone_monostatic: true
  optimizer_minimum_average_rate: 0.0
  dynamic_enabled: true
uplink:
  enabled: false
sensing:
  rx_channel_count: 1
  rx_channels:
    - usrp_channel: 0
      rx_antenna: RX2
offline_recorder:
  enable: true
  profile: sensing_full
  start_trigger: immediate
```

接線為同一台 N310 的 RF0 `TX/RX → attenuator → RF0 RX2`。TX 與 RX 都是 UHD channel 0；`RX2` 是 antenna port，不是 channel 1。

### 3.2 Preflight

```bash
cp config/BS_N310_Monostatic_1USRP.yaml build/BS.yaml
python3 -B scripts/preflight_recording.py build/BS.yaml \
  --mode monostatic --launch-dir build
```

只有看到「錄製前檢查成功」才啟動。為每次 Run 修改唯一的 `output_dir` 與 `dataset_id`，避免撞到舊 Dataset。

### 3.3 啟動與送流量

Terminal 1：

```bash
cd build
mkdir -p "run/$RUN_ID"
stdbuf -oL -eL ./BS 2>&1 | tee -i "run/$RUN_ID/bs.log"
```

Terminal 2：

```bash
python3 -B scripts/udp_sender.py \
  --host 127.0.0.1 --port 50000 \
  --duration 30 --interval 0.02 --payload-bytes 256 \
  2>&1 | tee -i "build/run/$RUN_ID/downlink_sender.log"
```

正常停止時對 BS 按一次 `Ctrl+C`，等待 process 自行退出與 Dataset flush；不要直接 `kill -9`。

### 3.4 驗收

```bash
python3 -B scripts/check_recording.py <run_parent> \
  --output <run_parent>/analysis/recording_check.json
python3 -B scripts/analyze_sensing_recording.py <run_parent> \
  --output <run_parent>/analysis/sensing --no-open-plots
python3 -B scripts/analyze_power_control_safety.py <run_parent> \
  --output <run_parent>/analysis/power_control_safety
rg -n 'power_control_plan_staged_local|power_control_plan_activated_bs|writer failure' \
  <run_parent> -g events.jsonl
```

合格條件：

- Dataset `status` 為 `complete`，無 recorder drop／writer failure。
- 有 monostatic sensing frame 與 `power_control_monostatic_csi`。
- CSI observation 達到 `csi_min_observations`。
- `power_control_plan_staged_local > 0`。
- `power_control_plan_activated_bs > 0`。
- Power Control safety analysis 合格。

沒有 UE 的單站模式不應等待 `receiver state NORMAL`、`UE ACK accepted` 或 `power_control_plan_activated_ue`。

### 3.5 單站快速判斷

| 現象 | 先查 |
|---|---|
| 沒有 sensing frame | RX2 選擇、接線、衰減、RX gain、UHD RX error |
| 有 frame、沒有 monostatic CSI | TX/RX pairing、alignment、ZC／pilot 參數、sensing queue |
| 有 CSI、沒有 staged plan | `csi_min_observations`、optimizer log、Power Control config |
| 有 staged、沒有 activated | `activation_frame` 是否到達、BS 是否仍持續產生 frame |
| Dataset 很少或 `recording` | `max_frames/start_frame`、是否正常 Ctrl+C、writer error、輸出路徑 |

## 4. 路徑 B：雙 N310 的同步問題

### 4.1 先使用最小 baseline

先將最新的雙 PC 診斷基準複製為實際執行檔：

```bash
cp config/BS_N310_Monostatic_2USRP_SISO_Recording.yaml build/BS.yaml
cp config/UE_N310_Monostatic_2USRP_SISO_Recording.yaml build/UE.yaml
```

兩台 PC 都保存這兩份檔案；BS 啟動 `BS`，UE 啟動 `UE`。此 pair 保持：

```yaml
power_control:
  enabled: false
  optimizer_enabled: false
  dynamic_enabled: false
```

如果此時 UE 仍無法穩定 `NORMAL`，問題不是 Dynamic Power Control。

內部獨立時鐘不代表一定不能通訊；軟體 CFO/SFO tracking 正常時可以工作。但直接 RF 導線只改善 propagation，不會消除兩台 N310 的 oscillator offset。共同 10 MHz/PPS 是重要 A/B 測試，不應在沒有證據時直接宣稱是唯一原因。

### 4.2 UE RX port 是第一優先檢查項

目前 UE downlink YAML 沒有獨立 `downlink.rx_antenna`，runtime 也沒有顯式設定 UE downlink antenna。導線接在 `RX2` 時，必須由 UHD probe、啟動 metadata 或實測確認實際選到的 port；不能只看面板接線。

若 BS baseband ZC 正常、UE IQ 幾乎沒有信號，先確認 UE 是否實際收在另一個 antenna port，再換線、換衰減器或懷疑同步演算法。

### 4.3 啟用 BS reference 與 UE 預同步 raw IQ

同步專用 Run 建議短錄：

BS `offline_recorder`：

```yaml
enable: true
profile: isac_full
start_trigger: immediate
start_frame: 0
max_frames: 32
save_raw_iq: true
yaml_snapshots: [BS.yaml, UE.yaml]
```

UE `offline_recorder`：

```yaml
enable: true
profile: isac_full
start_trigger: first_payload
capture_pre_sync_raw_iq: true
pre_sync_start_batch: 0
pre_sync_max_batches: 32
pre_sync_batch_stride: 1
pre_sync_stop_after_normal: false
save_raw_iq: true
yaml_snapshots: [BS.yaml, UE.yaml]
```

UE 的 `ue_sync_search_rx` 不受 `first_payload` 限制；它會在進入 `NORMAL` 前保存 `recv()` raw IQ。BS `immediate` 用來保存送入 UHD 前的 baseband ZC reference。

兩台 PC 可在不同時間啟動，也不必先同步 host time。單端 ZC/CFO/失真分析仍有效；跨端不能直接比較 `radio_time_ns`，只能用波形相關或共同 packet identity 對齊。

### 4.4 Preflight 與啟動順序

兩台 PC 都保存相同的 `BS.yaml`、`UE.yaml`：

```bash
python3 -B scripts/preflight_recording.py build/BS.yaml build/UE.yaml \
  --mode pair --launch-dir build
```

啟動順序：

1. UE 先啟動，完成 FFTW／LDPC／worker 初始化。
2. BS 再啟動，開始送出同步波形。
3. BS 啟動前不能等待 UE `NORMAL`，因為 UE 尚無波形可同步。
4. BS 啟動後才開始等待 `receiver state NORMAL`。

UE PC：

```bash
cd build
mkdir -p "run/$RUN_ID"
stdbuf -oL -eL ./UE 2>&1 | tee -i "run/$RUN_ID/ue.log"
```

BS PC：

```bash
cd build
mkdir -p "run/$RUN_ID"
stdbuf -oL -eL ./BS 2>&1 | tee -i "run/$RUN_ID/bs.log"
```

### 4.5 先看 log，不要只看 `Sync found`

```bash
rg -n 'Sync found|CFO estimate|receiver state NORMAL|err_beyond_cp|RESET No valid delay found|UE sync queue full|RX frame queue full|Mini-header CRC/version check failed|OVERFLOW|UNDERFLOW|SEQ|LATE|writer failure' \
  build/run/$RUN_ID/ue.log build/run/$RUN_ID/bs.log
```

判讀順序：

1. 沒有 `Sync found`：ZC 根本未過門檻，先查 config、RF port、gain/clipping、線材與 raw IQ。
2. 有 `Sync found`、沒有 `NORMAL`：acquisition 成功，但 alignment/tracking 失敗。
3. 進入 `NORMAL` 後反覆 reset：檢查 `delay_err`、`err_beyond_cp`、CFO/SFO 與 queue backlog。
4. `NORMAL` 穩定但 CRC 大量失敗：再查 channel estimate、pilot、gain、residual CFO 與 timing。

`err_beyond_cp` 表示 delay error 已超過目前 128-sample CP。它不是「直接把 CP 或 queue 加大」的指令。

### 4.6 Offline sync 分析

正常 Ctrl+C 停止 UE、BS 並等待 flush。把 BS、UE Dataset 複製到同一 `<run_parent>`：

```bash
python3 -B scripts/check_recording.py <run_parent> \
  --output <run_parent>/analysis/recording_check.json
python3 -B scripts/analyze_sync_recording.py <run_parent> \
  --output <run_parent>/analysis/sync
```

主要看 `sync_analysis.json`：

- `summary.verdict`：第一層結論。
- `classification_counts`：各 UE raw-IQ batch 的分類。
- `bs_tx_classification_counts`：BS baseband reference 是否含可偵測 ZC。
- `ue_receiver_normal_observed`：是否真正完成 alignment。
- `offline_zc_replay.peak_to_average`：先前口語所稱的 offline ratio。
- `runtime_sync_search.zc_threshold_ratio`：該 batch 的執行期線性門檻。

`peak_to_average` 必須和該 batch 的 threshold 比較，不能只看數字越大越好。預設 ratio 100 等於約 20 dB。

| `summary.verdict` | 結論／下一步 |
|---|---|
| `dataset_integrity_error` | 先修 recorder／不完整 Dataset，不能下 RF 結論 |
| `software_detector_mismatch_observed` | 相同 IQ offline 可過、runtime 未過；優先查 runtime detector、window、metadata 與執行時負載 |
| `sync_detected_but_alignment_did_not_reach_normal` | ZC acquisition 成功；集中查 delay tracking、predictive delay、queue 與 reset |
| `bs_baseband_ok_problem_is_after_bs_baseband_generation` | BS 送入 UHD 前正常；範圍縮到 BS RF、線材／衰減器、UE port／gain／ADC 或兩端 tuning |
| `bs_baseband_waveform_or_parameter_problem` | 先查 BS frame generation 與 BS/UE OFDM／ZC 參數 |
| `zc_is_present_in_recorded_iq` | UE ADC 已收到可偵測 ZC；若仍無 `NORMAL`，查軟體 alignment/tracking |
| `recorded_waveform_does_not_meet_zc_threshold` | 查 RX port、RF level、clipping、CFO、參數一致性與硬體 A/B |
| `capture_inconclusive` | 增加有界 batch 或補齊 BS reference，不能猜硬體／軟體 |

### 4.7 最快 A/B 順序

每次只改一項並使用新 `RUN_ID`：

1. 固定 `tx_gain: 0`、固定 RX gain，確認沒有 clipping。
2. 確認 UE 實際 RX antenna 與導線 port 一致。
3. 比對兩端 sample rate、MCR、center frequency、FFT、CP、ZC、pilot 與兩個 sync flag。
4. 比較 BS baseband reference 與 UE pre-sync raw IQ。
5. 換 known-good 導線／衰減器。
6. 交換兩台 N310 的 BS/UE 角色；問題若跟著硬體移動，再查該硬體 RF chain。
7. `internal/internal` 與共同 10 MHz/PPS 做 A/B；外部模式必須先證明 reference/PPS lock。
8. 只有 ZC 可見但 alignment 失敗時，才做 `predictive_delay: true/false` A/B。
9. 只有 runtime/offline detector mismatch 時，才進入同步程式碼調查。

若出現 `UE sync queue full` 或 `RX frame queue full`，先查 CPU affinity、worker load、sample rate、NIC/UHD error 與 recorder 壓力；不要先增加 queue 掩蓋 backlog。

## 5. Baseline 同步成功後才測 Joint Power Control

切換到雙 N310 Dynamic config 後，BS 應為 optimizer，UE 只接收 plan：

```yaml
# BS
power_control:
  enabled: true
  optimizer_enabled: true
  optimizer_sensing_csi_source: monostatic
  optimizer_standalone_monostatic: false
  dynamic_enabled: true
uplink:
  enabled: true

# UE
power_control:
  enabled: true
  optimizer_enabled: false
  dynamic_enabled: true
uplink:
  enabled: true
```

正確事件順序：

```text
UL/monostatic CSI
→ candidate
→ announcement
→ UE ACK
→ BS: UE ACK accepted
→ 一般 port-50000 downlink payload
→ power_control_plan_activated_bs
→ power_control_plan_activated_ue
```

ACK 不是 activation。看到 `UE ACK accepted` 後，再送一般 DL payload：

```bash
python3 -B scripts/udp_sender.py \
  --host 127.0.0.1 --port 50000 \
  --duration 30 --interval 0.02 --payload-bytes 256
```

如需驗證 uplink payload，再由 UE PC 送 port 50002。最後必須同時確認 BS/UE `events.jsonl` 的 activation、packet-sequence matching、recorder 零掉幀與 Power Control safety；不能只看 constellation 圖或 ACK。

## 6. 提供分析時的最小完整資料

每次問題 Run 至少保留：

```text
git_commit.txt
BS.active.yaml
UE.active.yaml
yaml_sha256.txt
uhd_version.txt
uhd_find_devices.txt
uhd_usrp_probe.txt
bs.log
ue.log
完整 BS Dataset
完整 UE Dataset
recording_check.json
sync_analysis.json
```

不要只提供截圖、單一 `Sync found` 行、RD 圖或零散 frame。若 Dataset 被強制終止而仍為 `status: recording`，先標記為不完整，不把它當成正常 Run。

## 7. 十分鐘決策鏈

```text
Preflight 不過
  → 修實際 build/BS.yaml、build/UE.yaml

UHD/transport 不過
  → 修 NIC、MTU、IP、MCR、streaming

BS baseband 沒有 ZC
  → 修 BS waveform/config

BS baseband 有 ZC、UE IQ 沒有
  → 查 BS RF → 線材/衰減器 → UE antenna/gain/ADC

UE IQ 有 ZC、runtime 未偵測
  → 查 runtime detector/window/load

Sync found、沒有 NORMAL
  → 查 alignment、delay tracking、predictive delay、queue

NORMAL 穩定
  → 再測 payload，再測 Joint Power Control
```

低層 PC/NIC、外部時鐘與 RF 安全細節另見 [N310 實體操作指南](../Implenment_Guide.md)；raw IQ schema 另見 [UE 同步前 Raw IQ 錄製](../Offline/UE_PreSync_Raw_IQ_Recording_zh-TW.md)。

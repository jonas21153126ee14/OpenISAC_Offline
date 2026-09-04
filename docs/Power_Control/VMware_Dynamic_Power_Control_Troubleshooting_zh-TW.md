# VMware 動態星座與動態功率模擬：問題、修正與 r08／r10 結果

本文件記錄在 VMware Ubuntu 的
`/home/jasmine/workarea/OpenISAC_Offline_Power_Control` 進行動態星座與動態功率模擬時，實際遇到的問題、判定根因與修正方式。
`r08` 保留為 flat-AWGN／`communication_full` 歷史基準；最新的頻率選擇性 `isac_full` 驗證為 `r10`。

## 1. 最終結論

最終成功 Run 為：

```text
RUN_ID: codex_dynamic_flat20_20260820_1625_r08
Dataset: /home/jasmine/workarea/OpenISAC_Offline_Power_Control/build/data/codex_dynamic_flat20_20260820_1625_r08/communication
Validation: /home/jasmine/workarea/OpenISAC_Offline_Power_Control/build/results/codex_dynamic_flat20_20260820_1625_r08/communication/point_validation.json
```

結果判定為 **PASS**：

- `check_recording.py`：`health_ok: true`、`errors: []`。
- `validate_power_control_isac_point.py`：`valid: true`、`errors: []`。
- BS 與 UE 都有實際 activation：`power_control_plan_activated_bs = 5`、`power_control_plan_activated_ue = 5`。
- 共錄到 `702` 個已套用動態 plan 的 frame。
- Downlink packet-sequence overlap 為 `102`，uplink overlap 為 `582`。
- 四種角色各 `1000` frames，recorder 掉幀與 writer failure 全為 `0`。
- log 中 `ERROR`、`RX frame queue full`、`err_beyond_cp`、`writer failure`、`dropping packet`、`invalid plan announcement` 都是 `0`。

## 2. 最終通道與模擬設定

### 2.1 通道

最終先採用可控的平坦 AWGN 基線，而不是 Deep-notch：

| 設定 | r08 值 |
| --- | --- |
| Channel profile | `flat_awgn` |
| Target SNR | `20 dB` |
| Noise power | `-70 dBFS` |
| Tap | delay `0` samples、gain `-37.5 dB`、phase `0°` |
| CFO／SFO／timing offset | `0` |
| Capture profile | `communication_full` |

平坦通道使所有 `1024` 個子載波得到相同 CSI；optimizer 因而選出全頻帶 `64QAM`、`power_linear ≈ 6.0`。這證明動態協商與套用流程正確，但不代表已證明頻率選擇性通道下會產生混合星座或不等功率配置。

### 2.2 Power Control 與錄製參數

```text
csi_min_observations: 8
optimizer_update_interval_frames: 128
optimizer_activation_lead_frames: 64
dynamic_announcement_interval_frames: 16
average_power_limit: 6.0
peak_power_limit: 10.0
minimum_average_rate: 6.0
frame_stride: 1
max_frames: 1000（每個 role）
```

UE 負載調校：

```text
frame_queue_size: 128
sync_queue_size: 64
demod_worker_cpu_cores: [8]
ldpc_worker_cpu_cores: [9]
main_cpu_core: 7
idle_waveform: random_qpsk
```

VMware VM 可用 vCPU 為 `0-13`，因此沒有使用不存在的 core `14` 或 `15`。

## 3. 使用的核心指令

以下是 r08 的核心操作順序。YAML 的完整快照保存在 r08 dataset 的 `configs/` 內；若要完全重現，應以該快照為準。

### 3.1 從 Windows 連入 VMware

VMware GUI 自動控制未獲允許後，改以 VM 的 SSH 介面執行：

```powershell
ssh -o BatchMode=yes jasmine@192.168.165.128
```

### 3.2 建置

```bash
cd /home/jasmine/workarea/OpenISAC_Offline_Power_Control
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build --parallel
```

### 3.3 產生 flat-AWGN／20 dB 設定

```bash
ROOT=/home/jasmine/workarea/OpenISAC_Offline_Power_Control
RUN_ID=codex_dynamic_flat20_20260820_1625_r08
LAUNCH_DIR="$ROOT/build/launch_$RUN_ID"
RECORDING="$ROOT/build/data/$RUN_ID/communication"
RESULT_DIR="$ROOT/build/results/$RUN_ID/communication"

mkdir -p "$LAUNCH_DIR/logs" "$RESULT_DIR"

python3 -B scripts/configure_power_control_isac_sim.py \
  --bs-template config/BS_Sim_Record.yaml \
  --ue-template config/UE_Sim_Record.yaml \
  --bs-output "$LAUNCH_DIR/BS.yaml" \
  --ue-output "$LAUNCH_DIR/UE.yaml" \
  --recording "$RECORDING" \
  --channel-profile flat_awgn \
  --snr-db 20 \
  --bs-frame-stride 1 \
  --ue-frame-stride 1 \
  --bs-max-frames 1000 \
  --ue-max-frames 1000 \
  --capture-mode communication
```

產生後，確認 YAML 符合第 2.2 節的 queue、CPU、optimizer 與 `random_qpsk` 設定，再將執行檔放入獨立 launch directory：

```bash
cp build/BS build/UE build/ChannelSimulator build/fftw_wisdom.dat "$LAUNCH_DIR/"
export OPENISAC_ASSET_DIR="$ROOT"
```

`OPENISAC_ASSET_DIR` 不可省略，否則從巢狀 launch directory 啟動時可能找不到 `LDPC_504_1008.alist`。

### 3.4 正確啟動順序

最終穩定順序為 **Simulator → UE 預熱約 3 秒 → BS → 等待 UE NORMAL**：

```bash
cd "$LAUNCH_DIR"

./ChannelSimulator BS.yaml >logs/sim.log 2>&1 &
SIM_PID=$!

sleep 2
./UE >logs/ue.log 2>&1 &
UE_PID=$!

sleep 3

./BS >logs/bs.log 2>&1 &
BS_PID=$!

# BS 送出波形後，UE 才可能進入 NORMAL。
until grep -qi 'receiver state NORMAL' logs/ue.log; do sleep 0.2; done
```

UE 先啟動可先完成 FFTW、demod 與 LDPC worker cold-start，避免 BS recorder 已耗掉大部分錄製視窗後 UE 才能穩定解調。不能在 BS 啟動前等待 UE `NORMAL`，因為此時尚無 BS 波形可供同步。

### 3.5 先建立 uplink CSI，再觸發 downlink activation

先送 uplink 一般 payload 到 BS 的 UDP port `50002`：

```bash
python3 -B "$ROOT/scripts/udp_sender.py" \
  --port 50002 --duration 6 --interval 0.01 --payload-bytes 256 \
  >logs/uplink_sender.log 2>&1 &
UL_SENDER_PID=$!
```

輪詢 BS log，直到出現 UE acknowledgement 已被接受；r08 約在第 3 次、約 `0.15 s` 時觀察到：

```bash
until grep -q 'UE ACK accepted' logs/bs.log; do sleep 0.05; done
```

ACK 之後必須立即送一般 downlink payload 到 port `50000`，才會真正 activation：

```bash
python3 -B "$ROOT/scripts/udp_sender.py" \
  --port 50000 --duration 4 --interval 0.005 --payload-bytes 256 \
  >logs/downlink_sender.log 2>&1 &
DL_SENDER_PID=$!
```

### 3.6 安全停止

停止前以 PID、執行檔與 cwd 驗證目標，然後依 **UE → BS → Simulator** 送 `SIGINT`，讓 recorder 完整 flush：

```bash
readlink -f "/proc/$UE_PID/exe"
readlink -f "/proc/$UE_PID/cwd"
kill -INT "$UE_PID"
wait "$UE_PID"

readlink -f "/proc/$BS_PID/exe"
readlink -f "/proc/$BS_PID/cwd"
kill -INT "$BS_PID"
wait "$BS_PID"

readlink -f "/proc/$SIM_PID/exe"
readlink -f "/proc/$SIM_PID/cwd"
kill -INT "$SIM_PID"
wait "$SIM_PID"
```

### 3.7 驗證

```bash
mkdir -p "$RECORDING/analysis" "$RESULT_DIR"

python3 -B scripts/check_recording.py \
  "$RECORDING" \
  --output "$RECORDING/analysis/recording_check.json"

python3 -B scripts/analyze_communication_recording.py \
  "$RECORDING" \
  --output "$RESULT_DIR/communication" \
  --no-open-plots

python3 -B scripts/analyze_power_control_safety.py \
  "$RECORDING" \
  --output "$RESULT_DIR/power_control_safety"

grep -ERn \
  'ERROR|RX frame queue full|err_beyond_cp|writer failure|dropping packet|invalid plan announcement' \
  "$LAUNCH_DIR/logs" || true
```

只看到 `valid: true` 還不夠；也要檢查 activation events、dynamic plan frames、封包序列 overlap、recorder 零掉幀與 runtime log。

## 4. 遇到的問題與成功解法

### 4.1 VMware GUI 無法由自動工具操作

**現象：** VMware 應用程式回報未批准自動控制。

**解法：** 透過 VMware NAT IP `192.168.165.128` 使用 SSH，在 VM 內直接執行指令與讀取結果。

### 4.2 SSH 在受限執行環境中驗證失敗

**現象：** 無法建立 `C:\WINDOWS\.ssh`，接著出現 `Permission denied`。

**根因：** 受限環境沒有使用 Windows 使用者既有的 SSH profile／credential。

**解法：** 經允許後在受限環境外執行既有 `ssh -o BatchMode=yes jasmine@192.168.165.128`，沒有修改 VM 或 Windows 的 SSH 設定。

### 4.3 VM repository 已有大量未提交修改

**風險：** 直接覆寫 `build/BS.yaml`、`build/UE.yaml` 或清理 repository，可能破壞使用者工作。

**解法：** 每個嘗試都使用新的 `build/launch_<RUN_ID>`、`build/data/<RUN_ID>`、`build/results/<RUN_ID>`，不 reset、不 checkout、不刪除既有資料。

### 4.4 r01：runner 參數順序錯誤

**現象：** configure 工具把 result path 當成 channel profile，立即拒絕執行。

**根因：** 現行 `run_joint_csi_ab_case.bash` 的介面是：

```text
ROOT SOURCE PROFILE SNR_DB OUTPUT_ROOT RUN_SECONDS
```

**錯誤概念：** 把 `RESULT_DIR` 放在 `CHANNEL_PROFILE` 前。

**正確形式：**

```bash
bash scripts/run_joint_csi_ab_case.bash \
  "$PWD" analytic flat_awgn 20 "$PWD/vmware_results/run01" 12
```

### 4.5 r02：UDP sender 太早啟動，缺少 downlink ground truth

**現象：** 四個 role 與部分 dynamic frames 存在，但 validator 回報缺少 downlink packet-sequence ground truth。

**根因：** runner 在 UE 尚未穩定進入 `NORMAL` 前就啟動 sender；BS 先錄滿自己的視窗，UE 沒有錄到同一批 DL sequence，因此沒有有效 overlap。

**解法：** 不再用固定 sleep 同時啟動所有流量。改成 Simulator → UE 預熱 → BS，等待 `NORMAL` 後才先送 UL，再等 ACK，最後送 DL。

### 4.6 r03：巢狀 launch directory 找不到 LDPC asset

**現象：** BS／UE 啟動失敗，log 顯示找不到 `../LDPC_504_1008.alist`。

**根因：** 相對路徑以 `build/launch_<RUN_ID>` 為 cwd 後不再成立。

**解法：** 啟動前設定：

```bash
export OPENISAC_ASSET_DIR=/home/jasmine/workarea/OpenISAC_Offline_Power_Control
```

### 4.7 r03：startup log 大小寫檢查誤判

**現象：** 腳本等待 `shared memory`，但 log 實際為 `Shared memory`，即使 simulator 正常也判定失敗。

**解法：** 使用 `grep -qi`，不要使用大小寫敏感的 `grep -q`。

### 4.8 r03：UE 有 staged／ACK，但 BS 沒有接受

**現象：** UE 曾 stage 數百次 plan，但 BS 的 accepted ACK 仍為 `0`。

**根因：** idle waveform 可維持物理鏈路，但 formal uplink packet activity 不足以完成 BS 所需的 reciprocal CSI／ACK 流程。

**解法：** 明確送一般 UL payload 到 port `50002`。送出後 BS 很快出現 `UE ACK accepted`。

### 4.9 ACK 不等於 activation

**現象：** 只看到 candidate、announcement、staged 與 ACK，誤以為動態 plan 已使用。

**根因：** ACK 只表示雙方已協議 plan；第一個 ACK 後的一般 DL payload 才會觸發實際 activation。

**解法：** ACK accepted 後立即送 port `50000` 的一般 DL payload，並在 `events.jsonl` 同時確認：

```text
power_control_plan_activated_bs
power_control_plan_activated_ue
```

不能只依賴一般執行 log，也不能把 `staged` 當作 `activated`。

### 4.10 r03：activation 成功，但 dynamic frames 與 DL overlap 仍失敗

**現象：** BS／UE 各有一次 activation，但 `dynamic_plan_frames = 0` 且 DL overlap 為 `0`。

**根因：** `max_frames = 400` 且啟動順序不佳，recorder 在 activation 前就耗完視窗。

**解法：** 延長為每個 role `1000` frames，並把 UE 預熱移到 BS 啟動之前。

### 4.11 r04：`frame_stride = 4` 被 preflight 拒絕

**現象：** configure／validator 明確拒絕 stride 4。

**根因：** 四方向 communication capture 要可靠比較共同 `packet_sequence`，此測試契約要求 `frame_stride = 1`。

**解法：** BS、UE 都改回 `frame_stride: 1`；不要用 stride 降低資料量。

### 4.12 r04：validator 通過，但 dynamic frames 為 0 且 runtime 不乾淨

**現象：** 封包 overlap 通過，但 `dynamic_plan_frames = 0`，另有 `RX frame queue full = 9`、`err_beyond_cp = 1`。

**解法：** 將 validator 視為必要但非充分條件；後續 Run 同時要求 dynamic frames > 0、雙端 activation > 0、runtime error counters 全為 0。

### 4.13 r05：把 `idle_waveform` 改成 zero 仍無法延後 recorder

**現象：** 尚未送正式 UDP，UE recorder 已開始。

**根因：** UE 解碼 power-control announcement 時也會呼叫 payload-activity notification；控制封包本身即可觸發 `first_payload` 錄製條件。

**解法：** 不再用 zero waveform 嘗試控制錄製起點；恢復 `random_qpsk`，改用正確啟動順序、足夠錄製視窗與 ACK 後立即送 DL。r05 在正式流量前安全停止，沒有把它當成有效結果。

### 4.14 BS 先啟動造成 UE cold-start 落後

**現象：** BS recorder 很早開始，而 UE 還在 FFTW、sync、demod、LDPC 初始化；稍後 UE 才進入 `NORMAL`。

**解法：** Simulator → UE 預熱約 3 秒 → BS → 等待 UE `NORMAL` → UDP 流量。這是 r06 至 r08 能錄到大量 dynamic frames 的關鍵。

### 4.15 r06：動態流程成功，但 UE queue overflow 與 CP error

**現象：** validator 通過、dynamic frames `925`、BS／UE activation 各 `9`，但仍有 `RX frame queue full = 9` 與 `err_beyond_cp = 1`，UE 多次回到同步狀態。

**根因：** VM 中 UE 的預設 queue 與 demod／LDPC CPU 配置不足以吸收錄製與解調尖峰。

**解法：** `frame_queue_size 32 → 128`、`sync_queue_size 32 → 64`，並將 demod 與 LDPC worker 固定在有效且獨立的 vCPU `8`、`9`。

### 4.16 r07：runtime 零錯誤，但 DL overlap 為 0

**現象：** queue/sync 錯誤全為 `0`、dynamic frames `329`、activation 各 `5`，但 downlink overlap 為 `0`。

**根因：** 為降低負載把錄製視窗縮成 `400` frames，導致 BS 與 UE 的共同 DL sequence 區間再次消失。

**解法：** 保留 queue／CPU 調校，把每個 role 恢復為 `1000` frames；形成最終 r08。

### 4.17 啟動期偶發 invalid plan announcement

**現象：** r03／r07 各曾出現一次 invalid plan announcement。

**可能原因：** 啟動轉態中的 plan 不完整，或 constellation ID、power 值、平均／峰值限制不合法。

**解法：** 不接受只靠後續 retry 掩蓋的結果；檢查 plan constellation、finite power 與 power limit，並以穩定啟動順序重跑。r08 此計數為 `0`。

### 4.18 `comm` 名稱截斷使停止保護誤判

**現象：** `/proc/<pid>/comm` 把 `ChannelSimulator` 截斷成 `ChannelSimulato`，安全停止 helper 因名稱不完全相同而拒絕停止。

**解法：** 不再用截斷的 `comm` 作唯一依據；同時驗證 `/proc/<pid>/exe` 與 `/proc/<pid>/cwd`，確認後送 `SIGINT`。r08 不需要 `kill -9`。

### 4.19 最終仍有一筆 ACK rejected

**現象：** r08 的 BS events 有 `power_control_plan_ack_rejected = 1`。

**判定：** protocol 後續重送已恢復，仍有 `acknowledged = 12`，且 BS／UE 各 activation `5`；validator、overlap、recorder health 與 log scan 全部通過，因此這筆可恢復拒絕不構成失敗。

### 4.20 Recorder writer latency 曾出現尖峰

**現象：** BS 最大 writer latency `863.30 ms`，UE 最大 `457.21 ms`；UE 最大 recorder queue depth 達 `64`。

**判定方式：** latency 尖峰本身不直接判 fail；必須同時看 `frames_dropped_queue_full`、`writer_failures`、`events_dropped_queue_full`、`frames_not_submitted`。r08 這四項全部為 `0`，因此資料集完整。

## 5. 先前重負載／Deep-notch 嘗試的教訓

在 flat-AWGN 基線之前，曾嘗試 `deep_notch_tdl` 與較重的 `isac_full`：

- Deep-notch 使用延遲 `0/5` samples、gain `-39.83/-41.33 dB`、phase `0/180°`，曾造成 `err_beyond_cp` 與 delay/sync reset。
- 無界限 `isac_full`、四個 sensing channel、`frame_stride = 1` 曾讓 VM load 約達 `23.47`。
- 高速 warm-up UDP 曾造成 `UDP recv intermediate buffer full`。
- 曾誤用超出 14-vCPU VM 範圍的 CPU core `15`。

成功策略是先以 bounded `communication_full + flat_awgn + 20 dB` 證明完整 handshake、activation、四方向 ground truth 與零掉幀，再逐步增加 mild TDL、Deep-notch 與 sensing 負載。idle UL 使用 `random_qpsk`，正式 UDP 則維持有限 duration 與合理 interval。

## 6. r08 最終證據

### 6.1 Frame 與 dynamic plan

| Role | Frames | Dynamic-plan frames |
| --- | ---: | ---: |
| `bs_downlink_tx` | 1000 | 89 |
| `bs_uplink_rx` | 1000 | 0 |
| `ue_downlink_rx` | 1000 | 613 |
| `ue_uplink_tx` | 1000 | 0 |
| 合計 | 4000 | 702 |

Power Control 目前只套用 downlink payload，所以 dynamic frames 只出現在 BS DL TX 與 UE DL RX，這是預期行為。

### 6.2 星座與功率

```text
bs_downlink_tx: 64QAM × 91,136 subcarrier entries
ue_downlink_rx: 64QAM × 627,712 subcarrier entries
每個 active plan: 1024 subcarriers 全為 64QAM
power_linear: 約 6.0
average_power_limit: 6.0
peak_power_limit: 10.0
```

### 6.3 Event counts

BS：

```text
power_control_candidate_generated: 33
power_control_plan_announced: 67
power_control_plan_staged: 6
power_control_plan_acknowledged: 12
power_control_plan_ack_rejected: 1
power_control_plan_activated_bs: 5
```

UE：

```text
power_control_plan_staged_ue: 13
power_control_plan_activated_ue: 5
```

### 6.4 Packet-sequence ground truth

```text
Downlink overlap: 102
Uplink overlap: 582
```

### 6.5 Recorder health

| Dataset | Committed frames | Dropped | Writer failures | Event drops | Max queue depth |
| --- | ---: | ---: | ---: | ---: | ---: |
| BS | 2000 | 0 | 0 | 0 | 31 |
| UE | 2000 | 0 | 0 | 0 | 64 |

完整 recording 約 `6.4 GiB`。測試結束時 VM 磁碟尚有約 `78 GiB` 可用空間。

## 7. 正確性的判定邊界

r08 可確認：

- dynamic candidate → announcement → UE staged → ACK → BS/UE activation 流程完整。
- activation 後的普通 DL payload 確實使用 `64QAM` 與動態 plan metadata。
- BS/UE 四方向 dataset 可用共同 packet sequence 對齊。
- recorder 沒有掉幀或 writer failure，執行期沒有 queue overflow／CP error。

r08 尚不能確認：

- Deep-notch 或其他頻率選擇性通道下的混合星座／不等功率配置。
- N310 RF `tx_gain`、dBm、天線端功率或實際硬體安全性。
- 重負載 `isac_full` 下 sensing 與 communication 同時長時間穩定。

因此本次結果是「**平坦 AWGN 20 dB、bounded communication_full 的動態星座／動態數位功率控制正確**」，不是所有通道與硬體條件的全面證明。

## 8. r10 頻率選擇性 `isac_full` 驗證

`r08 尚不能確認` 是歷史邊界；下列項目已由 r10 補足，但仍不代表 N310 RF 實機驗證。

```text
RUN_ID: codex_isac_full_graded5_snr22_rmin4p5_r10
Remote Dataset: /home/jasmine/workarea/OpenISAC_Offline_Power_Control_constellation16_r10/build_r10/data/codex_isac_full_graded5_snr22_rmin4p5_r10
Local result: vmware_results/codex_isac_full_graded5_snr22_rmin4p5_r10
Capture profile: isac_full
Channel profile: graded_multitap_tdl
Target SNR: 22 dB
Average/peak power: 6.0/10.0
Minimum average rate: 4.5
BER threshold: 1e-4
```

通訊 taps `(delay samples, gain dB, phase deg)`：`(0,-38.862,0)`、`(2,-40.862,165)`、
`(6,-43.862,70)`、`(13,-46.862,-110)`、`(23,-50.862,25)`。

結果為 **PASS**：

- `point_validation.json`: `valid=true`。
- DL coverage `714/715=99.86%`；UL coverage `687/702=97.86%`。分母為有效 payload TX frames，僅接受 wire flags `0x00`、`0x04`。
- `plan_id=3003` 使用 7 種星座：`32APSK=581`、`D-16APSK=135`、`QPSK=104`、
  `D-16APSK-offset=75`、`16APSK=68`、`A-64APSK=51`、`256QAM=10`。
- BS DL TX、UE DL RX、UE UL TX、BS UL RX 各錄製 1000 frames；BS monostatic 1107、UE bistatic 1106。
- recorder drop、writer failure、queue-full 與 `err_beyond_cp` 均為 0；BS 有一次 `TX Underflow: 83456 samples`，因此只接受「少量 underflow」而非零 underflow。

subcarrier-to-constellation 圖由 `scripts/plot_power_control_recording_allocation.py` 產生：
`allocation/fig4_allocation_graded_multitap_tdl.png`。

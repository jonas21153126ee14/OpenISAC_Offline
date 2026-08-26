# USRP N310 Monostatic 實作與動態 Power Control 完整手冊

更新日期：2026-08-20  
適用設備：兩台 USRP N310、兩台 PC、每台 N310 兩根天線  
適用專案：`/home/jasmine/workarea/OpenISAC_Offline_Power_Control`  
文件狀態：實作程序與驗收規格；沒有附帶 Dataset 的項目不得宣稱已通過實機驗證。

配套文件：

- [N310 Monostatic 排錯手冊](N310_Monostatic_Troubleshooting_Manual_zh-TW.md)
- [兩台 N310／兩台 PC／四天線實驗清單](USRP_N310_2PC_4Antenna_Experiment_Checklist_zh-TW.md)
- [完整 YAML 設定說明](Config_Setting.md)

## 1. N310 RF 架構與本實驗接法

### 1.1 RF0～RF3、TX/RX 與 RX2 的正確關係

USRP N310 是四通道收發器，具有四條 TX chain 與四條 RX chain，可作為 4T4R／4×4 MIMO
硬體平台。每個 RF group 都有兩個 SMA：

| RF group | UHD subdevice | `TX/RX` | `RX2` |
| --- | --- | --- | --- |
| RF0 | `A:0` | 該 channel 的 TX，亦可作 RX antenna | 該 channel 的專用 RX antenna |
| RF1 | `A:1` | 同上 | 同上 |
| RF2 | `B:0` | 同上 | 同上 |
| RF3 | `B:1` | 同上 | 同上 |

每組的 `TX/RX` 與 `RX2` 是同一個 logical RF channel 的兩個實體 antenna port，不是兩條
獨立 RX channel。因此：

- 一台 N310 最多是四條 TX、四條 RX。
- 4×4 MIMO 應使用 RF0～RF3 四個 logical channels。
- 同一 channel 做全雙工時，可由 `TX/RX` 發射、`RX2` 接收。
- N310 硬體支援 4×4 MIMO，不代表目前 OpenISAC 已實作四串流 precoding、channel matrix、
  equalizer 與四路 recorder；這些仍需另行驗證或開發。

官方依據：

- [Ettus N300/N310 Knowledge Base](https://kb.ettus.com/N300/N310)
- [UHD N3xx device manual](https://files.ettus.com/manual/page_usrp_n3xx.html)

### 1.2 本手冊使用的四天線配置

本實驗只使用每台 N310 的 logical channel 0，RF1～RF3 暫不使用：

| 天線 | 裝置／連接器 | UHD channel／antenna | 用途 |
| --- | --- | --- | --- |
| A1 | BS RF0 `TX/RX` | TX ch0 | DL TX、Monostatic illumination |
| A2 | BS RF0 `RX2` | RX ch0、`RX2` | Monostatic echo RX、TDD UL RX |
| A3 | UE RF0 `RX2` | RX ch0、`RX2` | DL RX；需要時亦可作 bistatic RX |
| A4 | UE RF0 `TX/RX` | TX ch0 | TDD UL TX、CSI、Power Control ACK |

這個接法能讓每台 N310 用兩根天線在同一 channel 完成同頻 TX/RX。BS A1/A2 必須有足夠隔離，
避免 A1 的直接洩漏使 A2 接收前端飽和。

### 1.3 目前 repository 的已知阻擋項目

正式實驗前逐項處理，不能只跳過 preflight：

1. `config/BS_N310_Monostatic_2USRP_SISO_Recording.yaml` 使用 sensing `usrp_channel: 0`、
   `rx_antenna: RX2`，符合上述接法。
2. `scripts/preflight_recording.py` 的 Monostatic 檢查已改為 channel 0 並要求 `RX2`。
3. N310 YAML 與 preflight 統一採 `122.88 MHz MCR / 4 = 30.72 MS/s`；actual rate 仍必須一致。
4. sensing 支援 `rx_antenna`，但 UE DL RX 與 BS UL RX 目前沒有各自可重現的 antenna-selection
   YAML 欄位。正式四天線 Run 必須確認兩者實際使用 `RX2`；若無法明確控制，先補上設定功能。
5. BS Monostatic 與 BS UL RX 都使用 ch0 RX。若程式建立兩個互相衝突的 UHD RX stream，應改為
   單一 ch0 RX streamer，再把同一份 IQ fan-out 給 sensing 與 uplink pipeline。
6. BS、UE 是兩台 PC 上的獨立程序。即使共用 PPS，兩個程序仍需協調同一 PPS edge 與相同
   UHD time epoch；各自在不同時間呼叫 `set_time_now(0)` 不等於跨機時間同步。

## 2. 10 MHz 與 PPS 策略

### 2.1 能宣稱的測試等級

| 接法 | 頻率同步 | 時間同步 | 可宣稱結果 |
| --- | --- | --- | --- |
| 兩台都 `internal/internal` | 否 | 否 | 單機 Monostatic；短時間雙機診斷 |
| 只有 PPS | 否 | 僅時間邊界 | 不接受為正式雙機動態結果 |
| 共用 10 MHz | 是 | 否 | 改善 CFO/SFO 的通訊 bring-up |
| 共用 10 MHz + PPS + 同 epoch | 是 | 是 | 正式 TDD、動態控制與跨機時間分析 |

10 MHz 提供共同頻率；PPS 提供時間邊界。PPS-only 不會消除 CFO、SFO、星座旋轉或取樣漂移。
官方同步說明見 [UHD Device Synchronization](https://files.ettus.com/manual/page_sync.html)。

### 2.2 沒有外部 10 MHz／PPS 時的建議

單台 BS Monostatic 可以使用：

```yaml
clock_time:
  clock_source: internal
  time_source: internal
```

因為 BS TX/RX 在同一台 N310，兩者共用內部 reference。雙 N310 internal/internal 只能作短時間
診斷，可能出現 CFO、SFO、TDD window 漂移、matched coverage 降低、CSI aging、假 Doppler 與
無法重現的跨機 phase。


## 3. Phase 0：初始準備與無 RF 檢查

### 3.1 每次實驗使用的變數

以下範例假設：

```text
BS N310：192.168.20.2
UE N310：192.168.30.2
sample rate：30.72 MS/s
master clock：122.88 MHz
center frequency：2.4 GHz
```

若現場 IP 或頻率不同，必須同時修改 YAML、命令與 Run 紀錄。

### 3.2 兩台 PC 建置相同版本

兩台 PC 都執行：

```bash
cd /~/workarea/OpenISAC_Offline_Power_Control

uhd_config_info --version

cmake -S . -B build \
  -DCMAKE_BUILD_TYPE=Release \
  -DAFF3CT_ROOT=/opt/aff3ct
cmake --build build --parallel
```

Git commit、UHD major/minor、N310 filesystem/FPGA/MPM 與 YAML 必須保存。兩端不可使用不同
binary 或不同 OFDM／TDD／Power Control 設定。

### 3.3 網路與裝置辨識

將 `<N310_NIC>` 換成實際 10GbE NIC：

```bash
sudo ip link set dev <N310_NIC> mtu 9000
ip -s link show dev <N310_NIC>
```

BS PC：

```bash
ping -c 5 192.168.20.2
uhd_find_devices --args "type=n3xx,addr=192.168.20.2"
uhd_usrp_probe \
  --args "type=n3xx,addr=192.168.20.2,master_clock_rate=122.88e6" \
  | tee bs_usrp_probe.txt
```

UE PC：

```bash
ping -c 5 192.168.30.2
uhd_find_devices --args "type=n3xx,addr=192.168.30.2"
uhd_usrp_probe \
  --args "type=n3xx,addr=192.168.30.2,master_clock_rate=122.88e6" \
  | tee ue_usrp_probe.txt
```

probe 必須確認：

- RF0～RF3／四個 RX、四個 TX channels。
- RX antenna options 包含本實驗需要的 `RX2`。
- TX/RX gain range、actual master clock、FPGA/MPM 版本。
- 使用 external reference 時 `ref_locked=true`。

### 3.4 RF 安全

Ettus 規格列出的 N310 maximum recommended RX input 約為 -15 dBm；實驗還應保留安全 margin。

- 首次 OTA 將 TX gain 設為 probe 所示最低值，RX gain 使用低值且關閉 AGC。
- 不可把 TX 無衰減直接接 RX。
- conducted test 必須先計算最壞輸入，使用額定 attenuator／limiter；再以 power meter 驗證。
- `power_linear` 是數位基頻相對功率，不是 dBm，也不是 N310 `tx_gain`。
- 每次只增加一個 gain，並另建 Run；不能覆寫原始 Dataset。

### 3.5 Streaming 基準

使用安全 RF load／接線後執行：

```bash
benchmark_rate \
  --args "type=n3xx,addr=<N310_IP>,master_clock_rate=122.88e6" \
  --duration 30 \
  --tx_rate 30.72e6 --tx_channels "0" \
  --rx_rate 30.72e6 --rx_channels "0"
```

持續 overflow、underflow、late command 或 sequence error 任一存在，都必須先排除，不能用提高
gain 或縮短正式 Run 掩蓋。

## 4. Phase 1：初始基準

### 4.1 M0：單台 BS Monostatic

設備：只開 BS PC／BS N310；UE 完全關閉。接線：A1 接 RF0 `TX/RX`、A2 接 RF0 `RX2`。

BS 關鍵設定：

```yaml
rf_sampling:
  sample_rate: 30720000
  bandwidth: 30720000

clock_time:
  clock_source: internal
  time_source: internal

power_control:
  enabled: false
  optimizer_enabled: false
  dynamic_enabled: false

downlink:
  tx_channel: 0
  tx_gain: -30

uplink:
  enabled: false

sensing:
  rx_channel_count: 1
  rx_channels:
    - usrp_channel: 0
      rx_antenna: RX2
      rx_gain: 10
      alignment: 0

offline_recorder:
  enable: true
  profile: sensing_full
  start_trigger: immediate
  frame_stride: 1
  max_frames: 2000
```

`-30`／`10` 只是低功率起點，仍以 probe range 與 RF 儀器為準。`alignment` 必須以現場已知距離
校正；不可直接把舊值 `67` 當成所有接線的真值。

建立獨立 Run：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline_Power_Control

RUN_ID=20260820_mono_m0_leakage_r01
LAUNCH_DIR="$PWD/runs/$RUN_ID"

mkdir -p "$LAUNCH_DIR/logs"
cp build/BS "$LAUNCH_DIR/"
cp config/BS_N310_Monostatic_2USRP_SISO_Recording.yaml "$LAUNCH_DIR/BS.yaml"
```

將本節的單機欄位修正後執行 preflight；檢查器會驗證 channel 0/RX2、30.72 MS/s 與單份快照。

```bash
python3 -B scripts/preflight_recording.py \
  "$LAUNCH_DIR/BS.yaml" \
  --mode monostatic \
  --launch-dir "$LAUNCH_DIR"
```

BS 固定讀取工作目錄的 `BS.yaml`：

```bash
cd "$LAUNCH_DIR"
stdbuf -oL -eL ./BS 2>&1 | tee logs/bs.log
```

依序建立三種 Dataset：

| Run | 場景 | 目的 |
| --- | --- | --- |
| M0 | 固定空場／no target | direct leakage、noise、false alarm baseline |
| M1 | 已知距離靜止反射體 | system delay 與 range zero calibration |
| M2 | 已知軌跡移動目標 | Doppler 正負、速度與重複性 |

每種至少重複三次。正常停止：按一次 `Ctrl+C`，等待 recorder flush，不使用 `kill -9`。

分析：

```bash
python3 -B scripts/check_recording.py "$LAUNCH_DIR/data"

python3 -B scripts/analyze_sensing_recording.py \
  "$LAUNCH_DIR/data" \
  --mode monostatic \
  --output "$LAUNCH_DIR/analysis/sensing"
```

M0～M2 通過條件：

- Dataset `status=complete`。
- recorder drop/failure 全部為 0。
- role 包含 `bs_monostatic_rx_ch0`，`processed_batches > 0`。
- M0 leakage／noise 可重現，RX 無 clipping。
- M1 校正後距離誤差在預先定義的容許範圍。
- M2 Doppler 方向與目標方向一致，三次結果可重現。

30.72 MHz 瞬時頻寬的基本 Monostatic range resolution 約為 `c/(2B) = 4.88 m`；沒有額外
估測與校正證據時，不宣稱公尺以下絕對距離精度。

### 4.2 C0：雙機 DL-only

目的：先排除 uplink、Power Control 與 shared RX streamer。

BS：

```yaml
power_control:
  enabled: false
uplink:
  enabled: false
sensing:
  rx_channel_count: 0
```

UE：

```yaml
power_control:
  enabled: false
uplink:
  enabled: false
sensing:
  bi_enabled: false
```

先啟動 BS，再啟動 UE；等 UE 顯示 `receiver state NORMAL` 才送 DL：

```bash
python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50000 \
  --duration 30 --interval 0.005 --payload-bytes 256
```

internal/internal 的 C0 只算 non-coherent diagnostic。正式 C0 必須使用共同 frequency/time
reference 與已驗證的 epoch。

### 4.3 C1：開啟 TDD uplink，仍關閉 sensing

BS、UE 必須使用同一組：

```yaml
uplink:
  enabled: true
  duplex_mode: tdd
  symbol_start: 90
  symbol_count: 10
  guard_symbols: 1
```

BS ch0 RX、UE ch0 TX：

```yaml
# BS
uplink:
  rx_channel: 0
  rx_gain: 10

# UE
uplink:
  tx_channel: 0
  tx_gain: -30
  idle_waveform: random_qpsk
```

UE 送 UL：

```bash
python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50002 \
  --duration 30 --interval 0.005 --payload-bytes 256
```

DL、UL sender 的 30 秒區間必須重疊。停止順序：sender → UE `Ctrl+C`／flush → BS
`Ctrl+C`／flush。

### 4.4 C2：Monostatic sensing + UL RX 共用 BS ch0 RX

重新開啟 BS sensing：

```yaml
sensing:
  rx_channel_count: 1
  rx_channels:
    - usrp_channel: 0
      rx_antenna: RX2
      rx_gain: 10
```

BS `uplink.rx_gain` 與 sensing `rx_gain` 作用於同一個 ch0 RX hardware，必須使用一致值。若只有
一條 pipeline 有資料、建立 streamer 失敗或持續 sequence error，停止在 C2，實作單 RX streamer
fan-out 後再測。

## 5. Phase 2：固定星座階梯

依序測試全部 16 種已支援星座：

```text
QPSK → 16QAM → 64QAM → 256QAM → 8APSK → 16APSK → 32APSK →
A-64APSK → B-64APSK → C-64APSK → D-16APSK → E-16APSK → F-16APSK →
B-64APSK-offset → C-64APSK-offset → D-16APSK-offset
```

每個星座至少三次 Run，保持 RF gain、幾何、payload、時間與同步方式不變。BS、UE 必須使用完全
相同的 static plan。例如固定 64QAM：

```yaml
power_control:
  enabled: true
  optimizer_enabled: false
  dynamic_enabled: false
  plan_id: 1106
  activation_frame: 0
  default_constellation: 64QAM
  default_power_linear: 1.0
  minimum_average_rate: 0.0
  ber_threshold: 1.0e-4
  coherent_symbols: 16
  allocations:
    - first_subcarrier: 0
      last_subcarrier: 1023
      constellation: 64QAM
      power_linear: 1.0
```

只改 `default_constellation`、卻保留舊 `allocations`，不算固定星座。每個 Run 都要用唯一
`plan_id`，並以 frame metadata 的 `constellation_names` 證明實際波形。

注意分析 role：

- `bs_downlink_tx`、`ue_downlink_rx` 應顯示本 Run 的固定星座。
- `ue_uplink_tx`、`bs_uplink_rx` 的 idle/control waveform 仍可能是 QPSK，這是預期行為。
- `decision_directed_qpsk_*` 是分析器的 legacy diagnostic，不是實際 modulation ground truth。

## 6. Phase 3：最終動態測試

### 6.1 先做 dynamic communication-only

BS：

```yaml
power_control:
  enabled: true
  optimizer_enabled: true
  optimizer_sensing_mode: MF
  optimizer_average_power: 1.0
  optimizer_peak_power: 4.0
  optimizer_minimum_average_rate: 2.0
  optimizer_ber_threshold: 0.0001
  optimizer_communication_noise: 0.000001
  optimizer_coherent_symbols: 16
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

`2.0` 只作 N310 protocol smoke。通過後依 `2.0 → 4.0 → 4.5` 逐級測試；VMware r10 的混合星座
是在 average/peak power `6.0/10.0`、Rmin `4.5` 下驗證，不能直接等同此低功率硬體起點。
不要把 `8.0` 當成混合星座預設值：它等於候選集合的最高頻譜效率，容易把解推向全頻
`256QAM`，且在實際通道下可能無可行解。

UE 使用相同 dynamic timing 欄位，但保持：

```yaml
power_control:
  enabled: true
  optimizer_enabled: false
  dynamic_enabled: true
```

先把 BS sensing 與 UE bistatic 關閉，證明 dynamic communication 成功，再加入 sensing load。

### 6.2 啟動順序

1. 啟動並驗證共用 10 MHz、PPS、`ref_locked` 與 common epoch。
2. 啟動 BS。
3. 啟動 UE，等待 `receiver state NORMAL`。
4. 啟動 UE UL sender，提供 CSI、ACK 與 matched UL payload。
5. 等 10 秒後啟動 BS DL sender。
6. UL 持續 70 秒；DL 持續 60 秒。
7. ACK 後仍持續送普通 DL payload，讓 staged plan 真正 activation。
8. sender → UE／flush → BS／flush。

UE UL：

```bash
python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50002 \
  --duration 70 --interval 0.005 --payload-bytes 256
```

10 秒後 BS DL：

```bash
python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50000 \
  --duration 60 --interval 0.005 --payload-bytes 256
```

### 6.3 最終 dynamic + Monostatic

dynamic communication-only 通過後，重新啟用 BS ch0/RX2 sensing，recorder 使用 `isac_full`。
最終 Run 至少重複三次；若開啟 sensing 後通訊 coverage 或 recorder 完整性下降，回到 C2 排除
shared RX、CPU、NIC 與 SSD 問題。

## 7. 錄製、合併與分析

將同一 Run 的 BS、UE Dataset 複製到同一父資料夾；不能合併不同 YAML hash 或不同 Run ID。

```bash
python3 -B scripts/check_recording.py "<MERGED_RUN_DIR>"

python3 -B scripts/analyze_communication_recording.py \
  "<MERGED_RUN_DIR>" \
  --output "<MERGED_RUN_DIR>/analysis/communication" \
  --minimum-match-ratio 0.80 \
  --maximum-ber 0.10 \
  --maximum-ser 0.10 \
  --no-open-plots

python3 -B scripts/analyze_sensing_recording.py \
  "<MERGED_RUN_DIR>" \
  --mode monostatic \
  --output "<MERGED_RUN_DIR>/analysis/sensing"
```

正式報告不能加 `--allow-anomalies`。

目前 analyzer 與 validator 的 matched-frame coverage 定義為：

```text
matched_frames / effective_payload_tx_frames >= 0.80
```

`effective_payload_tx_frames` 只計入可解碼的普通使用者 payload wire flags `0x00`、`0x04`；
control-only frame 與其他 flags 不得進入分母。

檢查：

```bash
python3 - <<'PY'
import json
from pathlib import Path

r = json.loads(Path("analysis/communication/communication_report.json").read_text())
failed = False
for direction, m in r["links"].items():
    matched = int(m["matched_frames"])
    payload_tx = int(m["effective_payload_tx_frames"])
    ratio = matched / payload_tx if payload_tx else 0.0
    print(direction, f"matched={matched}", f"payload_tx={payload_tx}", f"ratio={ratio:.2%}")
    failed |= ratio < 0.80
raise SystemExit(1 if failed else 0)
PY
```

## 8. 最終驗收標準

### 8.1 Dataset 與 runtime

- BS、UE Dataset 都是 `complete`。
- `frames_dropped_queue_full=0`、`writer_failures=0`、`events_dropped_queue_full=0`。
- 無持續 UHD overflow、underflow、late command、sequence error。
- requested sample rate 等於 actual sample rate。
- 每個 Run 保存 YAML、Git commit、UHD/MPM/FPGA、probe、接線與 RF gain。

### 8.2 通訊

- DL、UL `rx_frames > 0`。
- `matched_frames/effective_payload_tx_frames >= 80%`；有效 payload flags 僅為 `0x00`、`0x04`。
- `ground_truth_valid=true`，matching 由共同 `packet_sequence` anchor 建立。
- 固定星座由 DL TX/RX metadata 與 constellation plot 證明，不用 UL QPSK 診斷代替。
- BER/SER/EVM 符合實驗前定義的門檻。

### 8.3 動態 Power Control

BS events 至少有：

```text
power_control_plan_staged
power_control_plan_announced
power_control_plan_acknowledged
power_control_plan_activated_bs
```

UE events 至少有：

```text
power_control_plan_staged_ue
power_control_plan_activated_ue
```

兩端 activated `plan_id`、activation frame 與 plan tag 必須一致。只有 candidate、announcement 或
ACK，不能宣稱 activation 成功。若要宣稱動態星座切換，activation 後必須實際出現至少兩種
constellation；optimizer 最後只選 QPSK 只能證明協定 activation，不等於星座切換。

### 8.4 Monostatic

- ch0 `TX/RX` 發射、ch0 `RX2` 接收的實體接線已記錄。
- `bs_monostatic_rx_ch0`、`processed_batches > 0`。
- no-target、static-target、moving-target 三組基準皆至少三次。
- range zero／system delay 已校正。
- 開啟 dynamic 後仍可重現 target peak，且通訊 `matched/effective_payload_tx_frames` 保持 80% 以上。

## 9. 未通過時的處理原則

任何一項失敗：

1. 停在目前 Phase，不進下一階段。
2. 不以增加 TX/RX gain、縮短 Run 或 `--allow-anomalies` 隱藏問題。
3. 保留失敗 Dataset、BS/UE logs、probe、sender log 與 YAML。
4. 依 [N310 Monostatic 排錯手冊](N310_Monostatic_Troubleshooting_Manual_zh-TW.md) 的固定順序定位。
5. 每次只修改一個主要變因，建立新 Run ID，重新驗證前一個已通過階段。

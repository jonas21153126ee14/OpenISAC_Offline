# OpenISAC 兩台 USRP N310／兩台 PC／四天線實驗待辦清單

更新日期：2026-08-13  
狀態：**待執行的實體實驗計畫，不代表下列項目已通過。** 先完成無 Power Control 基線，
保存原始資料與量測紀錄後，才進入 Power Control 實驗。

## 1. 實驗目的與順序

本實驗使用兩台 N310 與兩台 PC，同時驗證：

1. BS -> UE downlink 通訊；
2. UE -> BS uplink 通訊；
3. BS monostatic sensing；
4. UE bistatic sensing；
5. 關閉 Power Control 時的穩定基線；
6. Phase3 CSI/optimizer candidate；
7. Phase4 動態逐子載波星座與功率配置。

固定順序為：

```text
硬體/RF 安全 -> 時脈與網路 -> 無發射檢查 -> DL-only smoke
-> 無 Power Control 四方向 TDD -> 固定七種星座階梯 -> 靜態/移動目標量測
-> Phase3 candidate-only -> 保守 Phase4 -> 正式 Power Control 對照
```

任何階段失敗時停止在該階段，不要以提高 TX/RX gain 掩蓋同步、接線或設定錯誤。

## 2. 系統配置與四根天線

### 2.1 目標邏輯配置

| 天線 | N310／通道 | 用途 | 方向 |
| --- | --- | --- | --- |
| A1 | BS ch0 `TX/RX` | BS DL TX | BS -> UE/Target |
| A2 | BS ch0 `RX2` | BS monostatic echo RX；TDD 時同時為 BS UL RX | Target/UE -> BS |
| A3 | UE ch0 `RX2` | UE DL RX，同時提供 bistatic sensing | BS/Target -> UE |
| A4 | UE ch0 `TX/RX` | UE UL TX | UE -> BS |

建議 A1/A3 使用相同極化；A2 與 A1 保持足夠隔離並避免接收前端飽和；A4 與 A3 保持間距。
這裡的 ch0 是同一個邏輯 RF channel，`TX/RX` 與 `RX2` 是該 channel 的不同實體端口，
不是兩個 USRP channel。
記錄每根天線型號、增益、極化、線材損耗、高度、座標與朝向。BS、UE、target 三者的位置不能只
寫「約幾公尺」，必須保存座標或至少 BS-target、target-UE、BS-UE 三段距離。

### 2.2 四天線配置的阻擋檢查

目前程式只有 `sensing.rx_channels[].rx_antenna` 可在 YAML 明確設定 RX antenna；一般 UE DL RX
與 BS UL RX 沒有 `downlink.rx_antenna`／`uplink.rx_antenna` 欄位。正確四天線配置是同一 ch0 以
`TX/RX` 發射、`RX2` 接收，因此開始前必須完成：

- [ ] 用 `uhd_usrp_probe` 確認 ch0 同時提供 `TX/RX` 與 `RX2`；
- [ ] BS 將 `sensing.rx_channels[0].usrp_channel` 設為 `0`、`rx_antenna` 設為 `RX2`；
- [ ] 確認 BS UL RX 與 monostatic sensing 都從 A2（ch0 `RX2`）收到資料；
- [ ] 確認 UE DL RX/bistatic 從 A3（ch0 `RX2`）收到資料；不可猜測 UHD 預設埠；
- [ ] 若 UE 無法明確選定 `RX2`，先補上並驗證 UE DL `rx_antenna` 設定，再進行正式實驗；
- [ ] BS sensing 與 UL RX 共用同一 ch0 RX gain；兩處設定必須一致，正式 Run 關閉 AGC；
- [ ] UE DL/bistatic 正式 Run 關閉 AGC，固定並記錄實際 RX gain；
- [ ] 在低功率下實測 BS ch0 的 monostatic 與 UL RX 可同時持續輸出，無 UHD stream 錯誤或遺失。

原始 OpenISAC 以同一 channel 進行 TX 與 sensing RX，不代表新增 UL 後的兩個 RX 使用者已經
在 N310 實機通過。若同時運作失敗，應讓 sensing 與 UL 共享一條 ch0 RX 資料流，
不是改回不同實體 channel。

未解決以上項目時，只能做 downlink／sensing smoke test，不能宣稱四方向四天線測試完成。

### 2.3 時脈、網路與程序

- 每台 PC 只執行一個 OpenISAC 程序：BS PC 執行 `BS`，UE PC 執行 `UE`；各自獨占本機 N310。
- 兩台 N310 必須接到同一個 10 MHz reference 與同一個 PPS distribution output。
- 不可把兩個 reference output 直接互接；使用合格的分配器與規格內的終端方式。
- 每台 PC 與本機 N310 使用獨立 10GbE link。兩台 N310 都可在各自獨立 subnet 使用
  `192.168.20.2`，但 PC 間另需控制／資料傳輸網路。
- 不啟動 `ChannelSimulator`；`radio.radio_backend` 必須是 `uhd`。

## 3. RF 安全與開始前量測

官方 N310 規格在 300 MHz-6 GHz 的 TX gain range 為 -30 至 20 dB；1-4 GHz 最大輸出功率約
+18 dBm，RX maximum recommended input 為 -15 dBm。參考
[Ettus N300/N310 規格](https://kb.ettus.com/index.php?action=pdfbook&format=single&title=N300%2FN310)。

`tx_gain` 是硬體 gain 設定，不等於 dBm。實際 connector power 還受到數位 waveform、backoff、
頻率與校正影響，必須用 power meter／spectrum analyzer 量測。

硬體安全清單：

- [ ] 確認測試頻率、頻寬與發射功率符合所在地法規；無法確認時使用屏蔽箱或 conducted setup；
- [ ] 絕不以同軸線將 TX 直接接入 RX；conducted test 必須使用額定 attenuator、DC block／
  limiter（依設備需求）並先計算最壞輸入功率；
- [ ] RX connector 的最壞輸入保持低於 -15 dBm，首次 conducted test 建議另留至少 10 dB margin；
- [ ] 首次 OTA 將 BS 與 UE `tx_gain` 設為 `-30` dB，RX gain 設低，再逐次增加；
- [ ] `config/BS_N310_Bistatic.yaml` 目前寫有 `tx_gain: 30`，**不可原樣作為 2.4 GHz 首次發射值**；
- [ ] 每增加一次 TX gain 前，檢查 spectrum、RX saturation、ADC clipping、EVM 與 sensing leakage；
- [ ] N310 散熱通風正常，記錄開機後暖機時間與溫度；
- [ ] 保存 RF power、occupied bandwidth、out-of-band emission、noise floor 與天線端估計 EIRP。

## 4. 每次 Run 都要保存的實驗資料

每次只改一個主要變因，使用唯一 Run ID，例如：

```text
20260813_n310_2pc_4ant_nopc_tdd_static_r01
20260813_n310_2pc_4ant_pc_mf_rmin4_r01
```

### 4.1 設定與環境

- [ ] Git commit、branch、是否有未提交修改；
- [ ] BS/UE 主機 OS、kernel、CPU、GPU、NIC、MTU；
- [ ] host UHD version、N310 MPM/filesystem/FPGA version、serial number；
- [ ] `BS.yaml`、`UE.yaml`、config SHA-256；
- [ ] requested/actual master clock、sample rate、bandwidth、center frequency；
- [ ] clock/time source、`ref_locked`／LO lock 狀態與 PPS 狀態；
- [ ] TX/RX channel、實際 antenna selection、TX/RX gain；
- [ ] 四天線與 target 幾何、環境照片／接線圖、是否有人員或反射物移動；
- [ ] 每個 Run 的開始／結束時間、暖機時間與操作者。

### 4.2 RF 與 runtime

- [ ] BS/UE connector output power 或可追溯的功率估計；
- [ ] 頻譜中心、occupied bandwidth、PAPR、out-of-band emission；
- [ ] RX noise floor、RSSI/接收功率、AGC/實際 RX gain、ADC clipping；
- [ ] CFO、sample/time offset、delay peak、sync reset 次數；
- [ ] UHD underflow、overflow、late command、sequence error；
- [ ] CPU/GPU 使用率、NIC drop、磁碟寫入、Recorder queue/drop/failure；
- [ ] BS TX 到 BS sensing RX 的 self-interference／leakage 與隔離度。

### 4.3 通訊與感測

- [ ] DL/UL matched frames、matched packets、matched coverage；
- [ ] coded BER、information/payload BER、BLER、PER、SER、EVM、有效 throughput；
- [ ] BS monostatic／UE bistatic processed batches 與 RD 圖；
- [ ] no-target false alarms；
- [ ] 已知靜態 target 的 range bias、range RMSE、peak stability；
- [ ] 已知移動 target 的 velocity bias/RMSE、detection probability、track continuity；
- [ ] MTI ON/OFF 差異、static suppression、CFAR threshold 與 target list；
- [ ] bistatic 結果所用的幾何／LOS reference 與 range 定義。

## 5. 共同軟體與硬體準備

### 5.1 兩台 PC 使用相同版本

兩台 PC 都執行：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
git status --short
git rev-parse HEAD
uhd_config_info --version
cmake -S . -B build-release \
  -DCMAKE_BUILD_TYPE=Release \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DAFF3CT_ROOT=/opt/aff3ct
cmake --build build-release --parallel
ctest --test-dir build-release --output-on-failure
```

兩台 PC 的 commit、UHD major/minor、設定檔與 test 結果必須保存。不要在一台使用舊 binary、
另一台使用新 YAML。

### 5.2 無 RF 發射檢查

每台 PC 分別執行：

```bash
ping -c 5 192.168.20.2
uhd_find_devices --args "type=n3xx,addr=192.168.20.2"
MCR_HZ=122.88e6
uhd_usrp_probe --args "type=n3xx,addr=192.168.20.2,master_clock_rate=${MCR_HZ}"
```

將 `MCR_HZ` 設為本 Run 選定的 `122.88e6` 或 `153.6e6`。

記錄 probe 完整輸出，確認 serial number、channel 數、RX antenna 選項、gain range、reference
sensor 與版本。若 host/device UHD 不相容，先更新成相符版本再測，不能忽略 warning。

N310 的 sample rate 必須是 master clock rate 的整數 decimation。現行模板的
`51.2 MS/s + 122.88 MHz` 比值為 2.4，是不合法組合，不可依賴 UHD coercion 後繼續實驗。
首次實機建議：

- 優先使用 `122.88 MHz + 61.44 MS/s`（偶數 decimation 2）；或
- 若必須保留 51.2 MS/s，使用 `153.6 MHz + 51.2 MS/s`（奇數 decimation 3），並額外量測 CIC
  roll-off、頻寬與 EVM。

兩端必須同步修改 sample rate、bandwidth、MCR、時間／距離校正與資料率估算。YAML
requested rate 必須等於 UHD actual rate，不只是 BS/UE actual rate 彼此相等。

**現行 `scripts/preflight_recording.py` 與 N310 config tests 仍錯誤強制 `122.88 MHz + 51.2 MS/s`。**
在其修正前，preflight 通過不能代表 rate 合法；而改成合法 rate 後的舊 preflight 失敗也不是
實機失敗。正式發射前必須先修正此檢查器與對應測試。

### 5.3 建立 Run 設定

BS PC：

```bash
cp config/BS_N310_Bistatic.yaml build-release/BS.yaml
cp config/UE_N310_Bistatic.yaml build-release/UE.yaml
```

UE PC 也複製相同兩份檔案。兩端都需保存 BS/UE YAML，Recorder 才能建立完整 config snapshot。
每個 Run 至少修改：

- BS `offline_recorder.output_dir: ./data/<RUN_ID>_bs`，UE 使用 `./data/<RUN_ID>_ue`，並分別設定唯一 `dataset_id`；
- `downlink.tx_gain`（BS 起始 -30 dB）；
- BS `downlink.tx_channel: 0`、`uplink.rx_channel: 0`、sensing `usrp_channel: 0`、`rx_antenna: RX2`；
- UE `downlink.rx_channel: 0`、`uplink.tx_gain: -30`、`uplink.tx_channel: 0`；
- BS sensing/UL 使用同一固定 RX gain；UE 關閉 RX AGC 後使用固定 RX gain；
- 已確認合法且 requested=actual 的 sample rate/MCR、CPU cores 與 RX gain；
- BS/UE 完全相同的 OFDM、TDD、center frequency 與 Power Control mode。

`max_frames: 100` 在目前幀結構下只約 0.2 秒通訊資料，不可用於 30 秒 BER、Pd、RMSE 或 tracking
統計。Smoke test 可保留 100；正式 Run 必須依 actual frame rate 計算 `max_frames`，並先估算
`isac_full` 儲存量與 SSD 寫入能力。`max_frames: 0` 為無上限，只能在已設定外部停止條件時使用。

兩台 PC 都先跑：

```bash
python3 -B scripts/preflight_recording.py \
  build-release/BS.yaml build-release/UE.yaml \
  --mode pair --launch-dir build-release
```

## 6. 無 Power Control 實驗

### 6.1 B0：DL-only 低功率 smoke test

先保持模板的 uplink 關閉，Power Control 兩端全部關閉：

```yaml
# BS
power_control:
  enabled: false
  optimizer_enabled: false
  dynamic_enabled: false
uplink:
  enabled: false

# UE
power_control:
  enabled: false
  dynamic_enabled: false
uplink:
  enabled: false
```

測試目標：UE 能進入 `receiver state NORMAL`、DL payload 可解碼、BS monostatic 與 UE bistatic
都產生資料。此 smoke test 沒有 UL roles，因此不能用「四方向 complete」作為合格條件。

### 6.2 B1：無 Power Control 四方向 TDD 基線

確認四天線 RX antenna 阻擋項目已解決後，維持 Power Control 全關，改為：

```yaml
# BS
power_control:
  enabled: false
  optimizer_enabled: false
  dynamic_enabled: false
uplink:
  enabled: true
  duplex_mode: tdd
  symbol_start: 90
  symbol_count: 10
  guard_symbols: 1
  rx_channel: 0
  rx_gain: 10
sensing:
  rx_channel_count: 1
  rx_channels:
    - usrp_channel: 0
      rx_antenna: RX2
      rx_gain: 10

# UE
power_control:
  enabled: false
  dynamic_enabled: false
rf_sampling:
  rx_agc_enable: false
  rx_gain: 10
downlink:
  rx_channel: 0
uplink:
  enabled: true
  duplex_mode: tdd
  symbol_start: 90
  symbol_count: 10
  guard_symbols: 1
  tx_channel: 0
  tx_gain: -30
```

`10 dB` 只是 BS 共用 RX 與 UE RX 的低增益起點，不是通用合格值。先以低 gain 取得同步，
再依 RF 量測每次增加最多 3 dB。BS `uplink.rx_gain` 與 sensing `rx_gain` 必須一起改；
每次 gain 改變都建立新 Run，不能覆寫舊資料。

### 6.3 啟動與送資料

BS PC：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control/build-release
RUN_ID=20260813_n310_2pc_4ant_nopc_tdd_static_r01
mkdir -p "data/${RUN_ID}/runtime_logs"
stdbuf -oL -eL ./BS > "data/${RUN_ID}/runtime_logs/bs.log" 2>&1
```

UE PC（BS 已開始發射後）：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control/build-release
RUN_ID=20260813_n310_2pc_4ant_nopc_tdd_static_r01
mkdir -p "data/${RUN_ID}/runtime_logs"
stdbuf -oL -eL ./UE > "data/${RUN_ID}/runtime_logs/ue.log" 2>&1
```

確認 UE 進入 `receiver state NORMAL`，且 BS monostatic 與 UL RX 同時運作時沒有持續
overflow/underflow/sequence/stream error，再送 payload。

BS PC 送 DL：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50000 \
  --duration 30 --interval 0.001 --payload-bytes 256
```

UE PC 送 UL：

```bash
cd ~/workarea/OpenISAC_Offline_Power_Control
python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50002 \
  --duration 30 --interval 0.001 --payload-bytes 256
```

正式四方向 Run 要在兩個 terminal 內讓 DL 與 UL sender 的 30 秒區間重疊，並記錄兩者開始／
結束時間。若只順序執行，只能當作分方向診斷，不能宣稱完成同時四方向量測。

正常停止順序：停止 sender -> UE `Ctrl+C` -> 等待 Dataset flush -> BS `Ctrl+C` -> 等待 Dataset
flush。除非程序無回應且已保存故障資訊，不使用 `kill -9`。

### 6.4 B1-C：固定星座實機階梯

進入 dynamic optimizer 前，分別建立全頻固定 QPSK、8APSK、16QAM、16APSK、32APSK、64QAM 與
256QAM Run。每個 Run 的 BS/UE 必須使用相同 Phase1 static plan，保持同一 RF gain、幾何、
payload 與時間長度，量測：

```yaml
power_control:
  enabled: true
  optimizer_enabled: false
  dynamic_enabled: false
  plan_id: 1001
  activation_frame: 0
  default_constellation: QPSK
  default_power_linear: 1.0
  minimum_average_rate: 0.0
  ber_threshold: 1.0e-4
  coherent_symbols: 16
```

BS/UE 使用完全相同的 section，每次只替換 `default_constellation` 與唯一 `plan_id`。

- [ ] DL BER/BLER/PER/SER/EVM、matched coverage 與 throughput；
- [ ] constellation 圖、connector power、PAPR、occupied bandwidth 與 out-of-band emission；
- [ ] BS monostatic 與 UE bistatic 結果是否因星座高階化而顯著改變；
- [ ] 256QAM 失敗時保存失敗 Run，不以超過 RF 安全限制的增益強迫通過。

這些是 modulation/RF-chain 基線，不是 Phase3/4 optimizer 結果。

### 6.5 B2-B5：基線場景矩陣

每個場景至少重複 3 次：

| Run | 場景 | 必測內容 |
| --- | --- | --- |
| B2 | 無 target／無人移動 | noise floor、clutter map、false alarms、self-interference |
| B3 | 已知距離靜態 target | mono/bi range bias、RMSE、峰值穩定度、MTI ON/OFF |
| B4 | 已知徑向速度 target | velocity bias/RMSE、Pd、track continuity |
| B5 | 低／中／高三個安全 link level | DL/UL BER/EVM/coverage、sensing trend、飽和邊界 |

Power Control 對照實驗必須重用相同天線、target 幾何、gain、payload、時間長度與 Recorder profile。

## 7. 合併資料、分析與無 Power Control 驗收

將 UE Dataset 完整複製到 BS PC 的同一實驗父目錄；保留 Dataset 名稱與 config snapshots：

```text
<RUN_ID>/
├── <RUN_ID>_bs/
├── <RUN_ID>_ue/
├── runtime_logs/
└── analysis/
```

在 repository root 執行：

```bash
RUN_ID=20260813_n310_2pc_4ant_nopc_tdd_static_r01
python3 -B scripts/check_recording.py "build-release/data/${RUN_ID}"
python3 -B scripts/analyze_communication_recording.py \
  "build-release/data/${RUN_ID}" --no-open-plots
python3 -B scripts/analyze_sensing_recording.py \
  "build-release/data/${RUN_ID}" --mode auto \
  --output "build-release/data/${RUN_ID}/analysis/sensing"
```

四方向基線的最低通過條件：

- [ ] `recording_check.json`：`health_ok: true`；
- [ ] BS/UE Dataset：`status=complete`，config snapshots 齊全；
- [ ] `frames_dropped_queue_full`、`writer_failures`、`events_dropped_queue_full`、
  `frames_not_submitted` 全為 0；
- [ ] roles 同時包含 `bs_downlink_tx`、`ue_downlink_rx`、`ue_uplink_tx`、`bs_uplink_rx`、
  `bs_monostatic_rx_ch0` 與 `ue_bistatic`；其中 role 名稱的 `ch0` 是第一條 sensing logical channel，
  本實驗同時對應實體 `usrp_channel: 0`；
- [ ] DL/UL `matching_key=packet_sequence`、`ground_truth_valid=true`、matched packets > 0；
- [ ] 正常 link level 的 matched-frame coverage >= 80%，coded BER、information BER、SER 可計算；
- [ ] bring-up 階段 BER/SER 不高於 10%；正式效能門檻另依應用需求設定；
- [ ] BS/UE sensing `processed_batches > 0`，RD 圖軸與 target 幾何合理；
- [ ] RF 輸入／輸出、頻譜與法規門檻合格，沒有 RX saturation；
- [ ] 無持續 UHD underflow/overflow、reference unlock 或 sync reset loop；
- [ ] BS ch0 的 monostatic 與 UL RX 同時運作，共用 RX gain 的記錄值與實際值一致；
- [ ] 正式 30 秒 Run 的 frame 數與時間跨度達標，不是 `max_frames: 100` 的短 smoke capture；
- [ ] 三次重複 Run 的結果差異已記錄，不能只保留最好的一次。

感測沒有通用固定 Pd/RMSE 門檻；B2-B4 必須先形成實測 baseline，再決定應用門檻。`health_ok`
只代表資料結構正常，不代表感測效能一定合格。

## 8. 常見問題與解法

| 問題／現象 | 優先檢查 | 解法 |
| --- | --- | --- |
| 找不到 N310 | NIC subnet、SFP、link、IP | 確認 PC NIC 與 `192.168.20.2` 同網段；先 `ping`、`uhd_find_devices`，再啟動 OpenISAC |
| UHD/MPM version mismatch | host UHD、device filesystem/FPGA | 讓 host 與 N310 image 相容；更新後重開機並保存版本 |
| `device busy`／MPM claimed | 同一 N310 有其他 UHD session | 每台 PC 只保留 BS 或 UE 一個程序；停止 stale process，必要時重啟 MPM/N310 |
| external reference 不 lock | 10 MHz source、線材、終端、source level | 用儀器確認 reference；兩台都 lock 才開始。改 internal 只能診斷，不能當雙站同步結果 |
| PPS／時間不一致 | PPS 分配、time source、啟動順序 | 確認兩端 `time_source=external` 與 PPS sensor；重新初始化兩台 session |
| 51.2 MS/s 被 coercion／拒絕 | MCR 與 integer decimation | 兩端一起改成相容組合；記錄 actual rate，不能只改一端 |
| 接了天線但完全收不到 | ch0 RX antenna 不是目標 `RX2` | 先查 `get_rx_antenna`／probe；BS sensing 明確設 `RX2`，UE 補上可驗證的 DL rx_antenna 設定，禁止猜埠 |
| UE 卡在 sync search | center/rate/ZC、時脈、gain、A1/A3 接線 | 先確認頻譜確有信號，再逐步調 gain；不要先改演算法門檻 |
| UE 反覆 NORMAL/reset | CFO、delay peak、clock unlock、RX clipping | 看 CFO/delay/sync log；降低 gain、修 reference、校正 `desired_peak_pos`／alignment |
| RX 飽和或 EVM 變差 | ADC clipping、AGC、近距離 leakage | 降 TX/RX gain、增加距離／隔離／attenuation；固定 gain 後重跑 baseline |
| BS monostatic 看不到 target | A1-A2 隔離、alignment、range window、MTI | 先量 leakage 與 no-target RD，再放強靜態 target；校正 alignment，不以提高 gain 直接處理 |
| UE bistatic range 不合理 | BS-target-UE 幾何、LOS reference、delay calibration | 保存三點座標，確認 bistatic range 定義；重做 LOS/RF-chain delay calibration |
| UL 完全沒有資料 | `uplink.enabled`、TDD window、UE ch0 `TX/RX`、BS ch0 `RX2` | BS/UE 同時啟用且 TDD 參數相同；確認 A4 發射與 A2 接收，並確認共用 RX gain |
| BS sensing 開啟後 UL 中斷／反之 | 同一 ch0 的兩個 RX 使用者或 streamer 錯誤 | 低功率保留完整 UHD log；若證實無法同時取樣，改為單一 ch0 RX 資料流分派給 sensing/UL，不改用 ch1 |
| TDD 自干擾／切換不穩 | `symbol_start/count/guard`、TX/RX timing | 先增加 guard、校正 `ue_timing_advance` 與 `bs_dl_ul_timing_diff`，每次只改一項 |
| 持續 U/O/LATE/SEQ error | 10GbE、MTU、CPU pinning、logging、buffer | 確認 10GbE 與 NIC drops；修正不可用 core，降低 log/Recorder 負載，必要時增 buffer 或改 sc8 |
| CUDA/LDPC 啟動失敗 | GPU driver、CUDA、backend | 確認 `nvidia-smi`；無可用 GPU 時將 UE `cuda_ldpc_decoder_backend: cpu` 並重新 preflight/build |
| Recorder drops | SSD、queue、`isac_full` 資料量 | 使用本機 SSD、增 queue、降低 max frames／frame rate；有 drop 的 Run 不列入正式結果 |
| Dataset status `recording` | 強制終止或 flush 未完成 | 用 `Ctrl+C` 正常停止並等待；保留故障 Run，不手動把 status 改成 complete |
| matched packets = 0 | 合併錯 Run、header 未解碼、payload 未送 | 核對 Run ID/config hash與 sender log；只能用共同 `packet_sequence`，不可用 frame index 硬配 |
| BER 很低但 coverage 很低 | 只配到少數成功 packets | BER 必須與 matched coverage、PER/BLER 一起判讀；先修同步／link，不可只報 BER |
| 假警報很多 | clutter、CFAR、MTI、leakage | 先用 B2 no-target 建立 false-alarm baseline，再調 CFAR/MTI；調參後另建 Run |
| 兩次結果差異很大 | 環境、AGC、gain、時脈、target 軌跡 | 固定 AGC/gain、記錄幾何與暖機時間，至少重複 3 次並呈現全部結果 |

## 9. 有 Power Control 的實驗步驟

Power Control 實驗只能在 B1、B1-C 與 B2-B5 基線通過後開始。所有對照保持相同 RF gain、天線幾何、target、
payload 與 Run 時間。`power_linear` 是相對數位功率，不取代 RF power meter 與 `tx_gain` 安全限制。

Phase3/4 目前是以 BS 接收的 UL CSI 生成並套用於 **BS -> UE downlink** 的逐子載波星座／功率方案。
UE -> BS uplink 保持為 CSI、ACK 與通訊健康驗證路徑，不得宣稱為同一 plan 所控制的 UL Power Control。

### 9.1 P0：Phase3 candidate-only，不套用 plan

BS 開啟 uplink 與 optimizer，但先關閉 dynamic；UE 保持 Power Control 關閉、uplink 開啟：

```yaml
# BS power_control
power_control:
  enabled: false
  optimizer_enabled: true
  optimizer_sensing_mode: MF
  optimizer_average_power: 1.0
  optimizer_peak_power: 4.0
  optimizer_minimum_average_rate: 2.0
  optimizer_ber_threshold: 0.0001
  optimizer_communication_noise: 0.000001
  optimizer_coherent_symbols: 16
  optimizer_bilevel_max_iterations: 100
  optimizer_dual_search_rate_samples: 31
  optimizer_dual_search_power_samples: 41
  csi_ewma_alpha: 0.25
  csi_min_observations: 8
  optimizer_update_interval_frames: 128
  csi_normalize_mean_gain: true
  csi_target_mean_gain: 1.0
  csi_channel_gain_floor: 0.000001
  optimizer_activation_lead_frames: 64
  optimizer_plan_id_base: 3000
  dynamic_enabled: false

# UE power_control
power_control:
  enabled: false
  dynamic_enabled: false
```

`optimizer_communication_noise=1e-6` 只適合初次 protocol smoke，不是實體 noise calibration。
P0 必測：candidate 產生延遲、CSI raw/normalized mean/min/max、floor 命中比例、星座數量、平均／
峰值功率、MF/RF metric、optimizer CPU 負載。TX frame 不應出現已套用的 dynamic plan。

### 9.2 校正 optimizer 輸入

正式 Phase4 前：

- [ ] 從 BS uplink channel estimate 取得 per-subcarrier `|H[k]|^2`；
- [ ] 量測 BS-TX/UE-RX 與 UE-TX/BS-RX 的 RF-chain 頻率響應，建立 TDD reciprocity calibration；
- [ ] 以已知雙向導頻驗證校正後 UL CSI 能預測 DL per-subcarrier gain，不只假設同頻即完全互易；
- [ ] 由無信號／pilot residual 建立與 Phase2 定義一致的 normalized communication noise；
- [ ] 檢查 `csi_channel_gain_floor` 沒有把多數 deep fade 壓成同一數值；
- [ ] 檢查 EWMA 與 `update_interval_frames` 相對於通道變化速度；
- [ ] 記錄 optimizer latency，更新週期必須大於可接受計算／announcement 時間；
- [ ] 不直接把論文 Case2 的 `0.0094` 當作 N310 實體 noise power。

### 9.3 P1：保守 Phase4 protocol smoke

保持 P0 的低 rate/低 RF gain，在 BS 改為：

```yaml
  dynamic_enabled: true
  dynamic_announcement_interval_frames: 16
  dynamic_maximum_announcement_retries: 0
```

UE 改為：

```yaml
power_control:
  enabled: false
  dynamic_enabled: true
  dynamic_announcement_interval_frames: 16
  dynamic_maximum_announcement_retries: 0
```

BS/UE `uplink.enabled` 必須同時為 `true`。P1 只驗證 staged -> announced -> ACK -> 同步 activation；
`minimum_average_rate=2` 可能仍選到全 QPSK，這是合法的 protocol smoke 結果。

### 9.4 P2：逐步提高通訊需求

P1 通過後，以新 Run 逐步測：

1. `minimum_average_rate=2`：最低風險同步啟用；
2. `minimum_average_rate=4`：觀察 16QAM/APSK 或 mixed plan；
3. `minimum_average_rate=6`：64QAM 已可獨立滿足約束；只能觀察 optimizer 是否因 CSI/目標函數額外選到
   256QAM，不能把「必須出現 256QAM」當成通過條件；
4. MF 與 RF 分開測試，不可在同一 Run 中途切換後混合統計；
5. 快速 100/31/41 grid 只作即時 smoke；正式論文對照另測 5000/201/301，並記錄計算延遲。

每一點都與相同場景的 no-PC Run 配對。若提高 rate 後 optimizer 無 feasible plan、ACK 失敗、
BER 劣化或 RX 飽和，回退上一個已通過設定，不再提高 TX gain。

### 9.5 Power Control 分析與通過條件

```bash
RUN_ID=20260813_n310_2pc_4ant_pc_mf_rmin4_r01
python3 -B scripts/check_recording.py "build-release/data/${RUN_ID}"
python3 -B scripts/analyze_communication_recording.py \
  "build-release/data/${RUN_ID}" --no-open-plots
python3 -B scripts/analyze_sensing_recording.py \
  "build-release/data/${RUN_ID}" --mode auto \
  --output "build-release/data/${RUN_ID}/analysis/sensing"
python3 -B scripts/analyze_power_control_safety.py \
  "build-release/data/${RUN_ID}" \
  --output "build-release/data/${RUN_ID}/analysis/power_control"
```

額外通過條件：

- [ ] BS events 有 `power_control_plan_staged`、`power_control_plan_announced`、
  `power_control_plan_acknowledged`、`power_control_plan_activated_bs`；
- [ ] UE events 有 `power_control_plan_staged_ue`、`power_control_plan_activated_ue`；
- [ ] BS/UE 存在共同 activated `plan_id`，activation 後 plan tag 一致；
- [ ] dynamic frame metadata 的 `constellation_names[]`、`power_linear[]` 長度等於 1024；
- [ ] 實測平均 rate >= `minimum_average_rate`，平均／峰值 power 不超過 plan constraint；
- [ ] `power_control_safety.json`：`compliant=true`、`errors=[]`；
- [ ] 保存每個 native subcarrier 的 channel gain、星座名稱與 `power_linear`；
- [ ] DL BER/EVM/coverage、UL BER/EVM/coverage、BS mono、UE bistatic 均與 no-PC paired Run 比較；
- [ ] RF connector power、頻譜與 RX input 仍合格；數位 safety pass 不能取代 RF 量測；
- [ ] 若全選 64QAM／QPSK，先檢查 rate constraint、CSI floor/normalization 與 optimizer noise，
  不能只因沒有 mixed constellation 判定失敗；
- [ ] 若測到 256QAM，必須同時提供 BER/EVM/coverage，不能只展示星座選擇圖。

`offline/tests/validate_power_control_phase4_capture.py` 目前要求 activated plan 全為 256QAM；只有
在該 Run 明確以 full-256QAM 為預期時才使用。一般 mixed／保守硬體 Run 應以上述 event、共同
plan ID、metadata constraint 與通訊結果驗收。

## 10. 最終交付清單

實驗完成時應交付：

- [ ] 接線圖、四天線與 target 幾何照片；
- [ ] 每個 Run 的設定表、BS/UE YAML、Git/UHD/N310 版本；
- [ ] 原始 Dataset、runtime logs、sender logs、RF 儀器截圖／CSV；
- [ ] recording、communication、sensing、Power Control safety 報告；
- [ ] no-PC 與 PC 的 paired comparison CSV／圖；
- [ ] 每個 subcarrier 的 constellation／power allocation；
- [ ] 所有失敗 Run 與失敗原因，不只保留成功結果；
- [ ] 未達門檻項目、後續調整與是否需要程式修改。

執行指令與 Offline 分析通則另見
[OpenISAC Offline Start Guide](Getting_Started_Record_Analyze_Replay_zh-TW.md)；Power Control 契約另見
[Power Control Phase0-4](Power_Control/README.md)。

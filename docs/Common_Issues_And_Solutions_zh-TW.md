# 常見問題與解法

本文件只適用目前的 OpenISAC Offline Power Control。修改同步門檻前，先保存 BS／UE 完整 log、
實際 YAML、`uhd_usrp_probe` 結果與 Dataset；有 overflow、Recorder drop 或未正常結束的 Run 不可當正式結果。

## 1. 感測視窗沒有資料

### 1.1 為何不能使用 `plot_bi_sensing_fast.py`／`plot_sensing_fast.py`？

這兩個程式是舊的 local/raw 快速處理器。目前範本開啟 `sensing.backend_processing_enabled: true`，
sender 會傳 backend RD 與 metadata sidecar；fast viewer 偵測後會明確丟棄該 stream，所以可能一直等待或沒有圖。

請改用與目前資料格式相容的 viewer：

```bash
# BS Monostatic：資料 8888、控制 9999
python3 -B scripts/plot_backend_sensing.py \
  --host <BS_IP> --port 8888 --control-port 9999

# UE Bi-Static：資料 8889、控制 10001
python3 -B scripts/plot_backend_bi_sensing.py \
  --host <UE_IP> --port 8889 --control-port 10001
```

同機模擬可用 `127.0.0.1`。跨機實作必須填 sender 所在 PC 的 IP，並確認防火牆、路由，以及
`mono_sensing_output_enabled`／`bi_sensing_output_enabled` 已開啟。viewer 只顯示即時 stream；分析錄製結果要用
`analyze_sensing_recording.py`。

### 1.2 UE GUI 顯示 `Requesting from backend`

依序檢查：UE 是否仍在執行、是否已進入 NORMAL、`bi_sensing_output_enabled: true`、IP/8889/10001 是否可達，
以及是否誤開 fast viewer。若 viewer 曾保存舊 IP，請明確傳入 `--host`。只收到控制回覆但沒有 RD 時，檢查 UE log
是否持續 sync reset；未形成有效 sensing batch 時，backend 沒有可顯示的資料。

## 2. UHD 與同步問題

### 2.1 `sync search metadata error OVERFLOW: overflow`

意義是 N310 的 RX samples 到達速度高於 host 取用速度；該批資料已不連續，程式會要求 stream restart，不能忽略。

- 確認 N310 為 10 GbE、MTU 9000，NIC 沒有 drop，且沒有其他 UHD 程式占用裝置。
- 確認 YAML 的 CPU core 在本機存在；降低 debug log、GUI、Recorder 與其他高負載程序。
- 使用本機 SSD；先縮短錄製或降低並行工作量。`num_recv_frames=2048` 已是目前範本基線。
- 仍 overflow 才評估較低 sample rate 或 `sc8`，且 BS/UE 必須一起修改並重新驗證。

`sync_queue_size` 只處理 CPU queue 壅塞，不能修復 UHD 已遺失的 samples。

### 2.2 `UE sync queue full; dropping newly received sync batch`

RX 執行緒快於 sync correlation 執行緒。先修正 CPU affinity、主機負載與 UHD overflow；確認沒有把多個重工作業綁到
同一 core。只有在處理速度已足夠、短暫 burst 仍塞滿時才增加 `sync_tracking.sync_queue_size`。

### 2.3 `RESET No valid delay found; reasons=bad_peak,large_err`

`bad_peak` 表示 delay correlation 的 `peak/average < 20`（線性值，約 13 dB）；`large_err` 表示
`abs(delay_err) > delay_adjust_step + 5`。兩者持續超過 `reset_hold_s` 才 hard reset。

先檢查 RF 信號、RX clipping、兩端 OFDM/ZC 設定、天線與衰減，再檢查共同時脈。模擬時先用 flat AWGN、20 dB、
zero CFO/SFO/timing 建立穩定 baseline；不要直接用深衰落 TDL 判斷同步程式失效。

### 2.4 已顯示 `Sync found`，隨後仍 RESET

`Sync found` 只代表一次 acquisition 的 ZC 峰通過門檻，不代表後續 delay tracking 已穩定。若之後 peak 變差、CFO/SFO
持續漂移、alignment 未回饋或 `delay_err` 超限，仍會 RESET。請同時查看 `peak_ratio`、`delay_err`、`beyond_cp`、
`sync_in_progress` 與 overflow，而不是只看 `Sync found`。

### 2.5 `[delay_track] bad_peak`

常見原因是 SNR 太低、多徑峰取代 LOS、收發泄漏、RX 飽和或兩端 clock 漂移。先固定 gain 並排除 clipping，用同軸加足夠
衰減器或短距離 LOS 建立基線；再回到目標場景。不要先降低 peak 門檻，否則可能追蹤錯誤路徑。

### 2.6 `delay_err` 在 -59、10、43、84、101 等值間跳動

這代表追蹤器在不同相關峰間切換，或 sample clock offset 令峰持續漂移。`abs(delay_err) >= cp_length` 時，小幅 alignment
已無法恢復，只能 reset。兩台 N310 的 Bi-Static 實驗必須共用實體 10 MHz 與 PPS，並設為
`clock_source: external`、`time_source: external`；同時確認 RF 沒有 clipping、多徑不掩蓋 LOS。模擬則先清零 CFO/SFO/timing。

### 2.7 CFO estimate 約 -14.3 kHz 到 +15.0 kHz

目前 30.72 MS/s、FFT 1024 的 subcarrier spacing 是 30 kHz；CP phase CFO 的未解模糊區間約為 ±15 kHz，邊界跳號
可能是 modulo alias，不應只看該數字。請一起查看 `alias index`、`refined CFO` 與 CFO training 訊息。

實體雙站先確認共同 10 MHz/PPS 已 lock、兩端 center frequency/sample rate/MCR 相同。若仍跨 alias，兩端一致開啟
`enable_sec_sync_symbol` 與 `enable_cfo_training_sequence` 後重新錄製；模擬 baseline 的 CFO 應先設 0。

## 3. 解碼問題

### 3.1 `Mini-header CRC/version check failed; dropping remainder of frame`

控制 header 的 hard decision 不可信，或 BS/UE framing/power-control 模式不同。核對兩端相同 commit、OFDM、LDPC、
`power_control.enabled/dynamic_enabled` 與 activation plan；再處理 CFO、delay、SNR、clipping。這個訊息之後的 packet 不會寫入
`rx_packets`，因此 matched coverage 與 PER 都會惡化。

## 4. 模擬與 Offline 分析

- ChannelSimulator 必須先顯示 Ready，再啟動 BS、UE；先證明 flat AWGN baseline，再加入 CFO/SFO、TDL 或深衰落。
- ACK 不等於動態 plan 已啟用；ACK 後還要有普通 DL payload，且事件同時出現
  `power_control_plan_activated_bs`、`power_control_plan_activated_ue`。
- `analyze_sensing_recording.py` 預設每 5 個 sensing frame 輸出 PNG、無張數上限，且只建立 1x MP4。
  `--no-sync-correction` 可關閉 Bi-Static 的逐 batch LOS 同步漂移校正。
- 通訊指標只使用 packet-sequence ground truth；已解碼 packet 可作時間 anchor，讓未解碼 frame 納入 loss/BER/SER。
  SER 依每個子載波實際 QPSK/QAM/APSK 與 power 判決，PER 會把 TX 有而 RX 沒有的 packet 計為遺失。

最後執行：

```bash
python3 -B scripts/check_recording.py <experiment_dir>
python3 -B scripts/analyze_communication_recording.py <experiment_dir> --no-open-plots
python3 -B scripts/analyze_sensing_recording.py <experiment_dir>
```

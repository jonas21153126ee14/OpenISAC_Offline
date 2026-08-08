# OpenISAC 常見問題與解決方法

本文件對應 [Start Guide](Getting_Started_Record_Analyze_Replay_zh-TW.md) 的最新錄製與分析流程。

## 1. ChannelSimulator 沒有 Ready 畫面

Start Guide 將 stdout/stderr 寫入 log，所以 Terminal 1 保持空白是正常的。檢查：

```bash
grep 'Shared memory ready' \
  build-release/data/sim_record_run001/runtime_logs/channelsimulator.log
```

Terminal 2 的等待迴圈也會等到這行才啟動 BS。若 log 不存在，先確認 Terminal 1 位於
`build-release`，且 `BS.yaml` 存在。

## 2. Dataset 一直是 `recording` 或沒有 `recorder_stats.json`

這代表 UE/BS 沒有完成 recorder stop。常見原因是直接關閉 Terminal、強制 kill，或舊流程把
核心程式接到會提前關閉的輸出 pipeline，導致 exit 141/SIGPIPE。

解法：

1. 新 Run 依序在 UE、BS、ChannelSimulator Terminal 按一次 `Ctrl+C`。
2. 等 UE/BS 回到 shell 後再檢查 Dataset。
3. 不要把被強制中止的 Dataset 當成成功資料。

## 3. BS 顯示 `seq mismatch`、paired queue full

最新版會在 RX 對齊前阻止連續 TX 塞滿 pairing queue，發現不同 epoch 時會重新建立 generation，
並丟棄舊 TX/RX。已實測 BS 早開 12 秒與 UE 早開 8 秒。

若仍出現連續錯誤：

1. 確認 BS、UE、ChannelSimulator 使用同一份新 build 與同一 session。
2. 確認沒有上一個程序仍占用相同 session。
3. 保留三份 log，以新的 output directory 重做；不要續用已污染 Dataset。
4. 執行 scenario matrix；若可重現，附上 `generation`、frame sequence 與三份 log。

## 4. 通訊分析出現 `matched=0`

新錄製會把 TX packet ground truth 與 RX decoded packet sequence 一起保存，分析依序使用
`packet_sequence`、固定 offset radio time、air frame sequence 配對，不依資料夾順序。

操作上要確認：

- 等 UE 出現 `receiver state NORMAL` 才送流量；
- DL 與 UL sender 同時啟動；
- 兩端使用相同 Run 的 BS/UE Dataset；
- Dataset status 是 `complete`，且四個 communication roles 都存在；
- sender port 是 DL 50000、UL 50002；
- 不要改名後混入舊 Run 的 Dataset 或 log。

舊 Dataset 若沒有 RX packet identity，無法憑空補出 packet-level ground truth。可做 IQ/Grid Replay 與
decision-directed EVM，但不能把第 N 個 TX/RX 資料夾硬配成 BER/PER。

## 5. 為什麼 IQ／all-RE 星座圖不只有四點

`*_all_re.png` 包含 payload、Zadoff-Chu sync、pilot、sensing pilot、guard、unused/zero RE，
因此會看到原點、弧線或額外群集。這不表示調變不是 QPSK。

請看：

- `*_payload_only.png`：只畫 payload RE，應有四個 QPSK 主群；
- payload SER/EVM/BER：使用 payload mask 計算；
- all-RE 圖：只用來觀察整體 grid 結構。

## 6. 圖片沒有自動開啟

有桌面的 Ubuntu 會在每張 PNG 產生後嘗試開啟。純 SSH 沒有 graphical display 時，只會立即
輸出圖檔路徑，這不是分析失敗。可在 VMware 桌面直接執行，或使用 `--no-open-plots` 明確
關閉開圖行為。

## 7. 感測 detections 太多

最新版使用 OS-CFAR、18 dB relative peak floor、每批最多 8 點與 4×4 主瓣 NMS。三場景
回歸中 BS 每批 2 點，UE 每批約 2–3 點，不再把數千個旁瓣 cell 當成目標。

判讀時同時看：

- `sensing_targets.csv`：逐批 detection；
- `sensing_tracks.csv`：跨批合併結果；
- `truth_metrics`：模擬 Pd、false detections、RMSE；
- RD 圖與 YAML target 數量。

只有場景確實需要不同門檻時才調整 `--cfar-alpha-db`、`--cfar-relative-peak-db`、
`--cfar-max-targets`；調低門檻通常會增加假警報。

## 8. UE bistatic 距離多了約 119.9 m，或看起來是 2 倍

`desired_peak_pos: 20` 會把 coherent LOS 對齊到第 20 bin。50 MHz 下每個 one-way bin 約
5.996 m，所以未校正座標會多出約 119.917 m。最新版每批從 pre-MTI channel 估測實際 LOS
bin，再以 excess path range 顯示；LOS 漂移時不必手動改 offset。

物理因子：

- monostatic：BS → Target → BS，round-trip delay/Doppler；
- bistatic：BS → Target → UE，使用 one-way equivalent path 定義。

不要再手動乘 2 或除 2。查看 frame report 的 `range_reference_bin`、
`nominal_range_reference_bin` 與 `range_reference_confidence`。

## 9. runtime/offline RD correlation 不到 0.999

新 Dataset 同時保存：

- `sensing_channel_pre_mti.npy`：可重新研究 MTI；
- `sensing_channel_post_mti.npy`：保留錄製當時的 stateful MTI 輸出；
- `rd_complex.npy`：執行期 RD。

分析使用 post-MTI artifact 重做 window/FFT，因此三場景測試 correlation 均接近 1、NMSE 接近 0。
舊 Dataset 缺少 post-MTI state 時，從錄影中途以零狀態重建 MTI 不可能逐值相同；分析會 warning，
但仍能重算 RD。若新 Dataset correlation 低於門檻，程式會以錯誤結束，請保留該 frame。

## 10. `frames_rejected_filter` 很大

`first_payload` armed 前的 idle frame、frame stride 未選中的 frame、超過配額的 frame，都可能
增加 rejected/considered 統計。只要 committed frame 足夠、Dataset complete，且 drop、writer
failure、not-submitted 都是 0，單獨的 rejected 數值通常不是錯誤。

## 11. Recorder queue drop 或磁碟不足

先執行：

```bash
python3 -B scripts/preflight_recording.py \
  build-release/BS.yaml build-release/UE.yaml \
  --launch-dir build-release
```

它會估算 paired sensing、pre/post-MTI、runtime RD 與通訊 artifacts。若實際仍 drop：

1. 把 output 放到 SSD；
2. 減少 `max_frames`；
3. 增加 `frame_stride`；
4. 確認沒有其他高 I/O 工作；
5. 有足夠 RAM 時才適度提高 `queue_capacity_frames`。

不要以無限 queue 掩蓋持續寫入速度不足。

## 12. CFO/SRO predictive-delay 警告

模擬器獨立建模 CFO 與 sample-rate offset。若 `cfo_hz=5000`、
`sample_rate_offset_ppm=0`，卻開啟 `predictive_delay`，程式會警告它可能把 CFO 誤當 timing drift。

專用模擬設定已使用 `predictive_delay: false`。只有在 CFO/SRO 來自同一真實 oscillator 且比例
一致時，才應依硬體模型開啟 predictive delay。

## 13. 如何確認四份報告都正確

直接分析一次實驗父資料夾：

```bash
python3 -B scripts/analyze_communication_recording.py \
  build-release/data/sim_record_run001
python3 -B scripts/analyze_sensing_recording.py \
  build-release/data/sim_record_run001
```

必須看到：

```text
Sensing
├── Monostatic: BS → Target → BS
└── Bistatic: BS → Target → UE
Communication
├── DL: BS → UE
└── UL: UE → BS
```

並確認 `health_ok: true`、DL/UL `matched > 0`、sensing `failed_batches == 0`，以及四份端點
JSON 都存在。多 Run 使用 `scripts/verify_analysis_scenarios.py`。

## 14. 實體 USRP 有資料，但 Pd/RMSE 是 unavailable

這是正確行為。模擬 YAML 有 target ground truth；實體環境若未提供標註過的 target range、
velocity 與空場資料，就不能計算真正 Pd、Pfa、RMSE。Recorder、RD Replay、CFAR、EVM、BER
仍可執行，但效能真值必須由實驗設計另外提供。


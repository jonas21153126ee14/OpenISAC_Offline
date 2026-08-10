# OpenISAC 常見問題與解決方法

本文件對應 [Start Guide](../Getting_Started_Record_Analyze_Replay_zh-TW.md) 的最新錄製與分析流程。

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

新錄製會把 TX packet ground truth 與 RX decoded packet sequence 一起保存。Ground-truth
分析只使用共同 `packet_sequence` 配對，不依資料夾順序。固定 offset radio time 與 air frame
sequence 只供診斷，不會用來產生 BER/SER。

操作上要確認：

- 等 UE 出現 `receiver state NORMAL` 才送流量；
- DL 與 UL sender 同時啟動；
- 兩端使用相同 Run 的 BS/UE Dataset；
- Dataset status 是 `complete`，且四個 communication roles 都存在；
- BS 與 UE 的 `frame_stride` 都是 1；
- sender port 是 DL 50000、UL 50002；
- 不要改名後混入舊 Run 的 Dataset 或 log。

舊 Dataset 若沒有 RX packet identity，無法憑空補出 packet-level ground truth。可做 IQ/Grid Replay 與
decision-directed EVM，但不能把第 N 個 TX/RX 資料夾硬配成 BER/PER。

### 4.1 `matched > 0` 是否一定代表配對正確

新版分析器的 `matched_frames` 只計算具有共同 `packet_sequence` 的 frame，因此還要同時看到：

```text
matching_key=packet_sequence
ground_truth_valid=true
matched_packets > 0
```

`time_aligned_frames` 或 `diagnostic_time_aligned_frames` 即使等於全部 frame，也只代表兩條時間序列
具有穩定 offset，不能證明是同一批封包。舊版若顯示
`matching_key=radio_time_ns_constant_offset`，其 BER/SER 必須視為無效並用新版重新分析；新版會將
這種資料顯示為 `matched=0`、BER/SER=`null` 並回傳錯誤。

### 4.2 配對正確但 BER／SER 超過 10%

分析器會將 coded BER、payload BER 或 payload SER 超過 0.10 視為錯誤，不會只因為
`matched > 0` 就顯示成功。依序確認：

1. `matching_key=packet_sequence` 且 `ground_truth_valid=true`；
2. `communication_frame_metrics.csv` 每列都有 `matched_packet_sequences`；
3. BS/UE 使用同一個實驗的 YAML、sample rate、FFT、CP、resource map 與 duplex 設定；
4. ChannelSimulator 的 SNR、CFO、SRO 與 predictive-delay 設定合理；
5. runtime log 沒有 sync reset、sequence mismatch、TX underflow 或 queue drop；
6. 查看 `*_payload_only.png`：四個 QPSK 群若明顯旋轉或擴散，才是實際同步／等化問題。

正常模擬設定下仍超過 10% 時，保留整個實驗父資料夾與 `runtime_logs`，不要刪除或混入其他 Run，
再進行問題分析。不可用 `--allow-anomalies` 把這類結果當作通過。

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
3. 若需要 paired DL/UL BER/SER，保持 `frame_stride: 1`；改用較小的 profile 或分段 Run；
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

並確認 `health_ok: true`、DL/UL 都是 `matching_key: packet_sequence`、
`ground_truth_valid: true`、`matched_packets > 0`、coded/payload BER 與 SER 都不超過 10%、
sensing `failed_batches == 0`，以及四份端點 JSON 都存在。多 Run 使用
`scripts/verify_analysis_scenarios.py`；該程式會自動套用上述通訊門檻。

## 14. 實體 USRP 有資料，但 Pd/RMSE 是 unavailable

這是正確行為。模擬 YAML 有 target ground truth；實體環境若未提供標註過的 target range、
velocity 與空場資料，就不能計算真正 Pd、Pfa、RMSE。Recorder、RD Replay、CFAR、EVM、BER
仍可執行，但效能真值必須由實驗設計另外提供。

## 15. 長時間記錄容量太大或 preflight 判斷失敗

`isac_full` 會保存 IQ、Grid、Channel、感測 pre/post-MTI 與 runtime RD；frame 數放大 100 倍時，
容量也近似放大 100 倍。先執行 preflight，且輸出必須放在有足夠空間的 SSD。

若目標是驗證 Recorder 與 BER/SER 的長時間穩定性，可使用
`offline/tests/run_communication_stress_scenario.bash`。它使用 `communication_minimal`，並關閉
Grid/Channel，仍保留 packet identity、bits、payload 與 LLR。preflight 現在會依 profile 與
`save_*` 覆寫值估算，不再一律假設完整 ISAC artifacts。

不要把通訊專用壓力測試宣稱成完整 sensing 壓力測試；若要 10,000-frame 同步通訊與感測，必須擴充
儲存容量後再使用 `isac_full`。

## 16. 長時間測試 BER/SER 有值，但 EVM 是 `null`

通訊壓力設定使用 `save_grid: false`，因此沒有 recorded post-equalizer grid，無法計算 EVM 或畫
星座圖。SER 會從 LLR hard decision 與 TX coded-bit QPSK pair 計算，報告顯示
`ser_source: coded_bit_pairs_from_llr`。這是有效的 QPSK symbol error rate，但不是 EVM。

若需要 EVM、payload-only 星座圖或 IQ/Grid Replay，改用 Start Guide 第 5 節的完整模擬記錄 YAML；
不要只為了讓欄位非空而偽造 Grid 或 EVM。

## 17. 降低 `target_snr_db` 時只有 DL BER 上升

這是模擬器的方向性設定：`target_snr_db` 直接正規化 DL 通訊與感測；零填充 TDD UL 不做相同的
每區塊 SNR 正規化。UL 的品質由 reciprocal communication tap gain 與 `noise_power_dbfs` 決定。

- DL sweep：固定 AWGN，降低 `target_snr_db`；
- UL sweep：固定 DL SNR，將 `noise_power_dbfs` 從 -70 往 -45 dBFS 提高；
- dBFS 越接近 0，加入的雜訊越強。

使用 `scripts/verify_communication_noise_sweep.py` 檢查趨勢，不應期待同一個 SNR 旋鈕讓 DL 與 UL
以相同幅度惡化。

九組長錄製回歸可使用 `offline/tests/run_snr_range_mti_sweep.bash`。它保留 DL/sensing 的
`target_snr_db`，並依預設 −30 dB communication direct tap 設成
`noise_power_dbfs = -30 - SNR`，目前通過回歸的 40/20/18 dB 分別使用 −70/−50/−48 dBFS；這讓
UL 也得到近似相同的 SNR 條件。每組 340 frames，腳本會強制 DL、UL 的 matched frames 都至少為
300。10 dB 可作為額外的失效壓力點，但若 UL header 無法解碼而造成 matched 不足，就不能列入這
九組合格表。

## 18. 高雜訊時 payload BER 很低，但 matched coverage 大幅下降

packet ground truth 只接受相同 `packet_sequence`。嚴重雜訊會使部分 RX header/sequence 無法正確
解碼，這些封包不能與任意 TX 封包硬配，因此不會進入 payload BER 分母。payload BER 是「成功辨識
的共同封包」之條件式 BER，可能有 survivor bias。

判讀高雜訊測試時必須一起看：

1. `coded_ber` 與 `ser`；
2. `matched_frames / min(tx_frames, rx_frames)`；
3. `matched_packets`；
4. `health_ok` 與門檻錯誤。

coverage 低於 80% 時，即使 payload BER 小於 10%，仍不能判為健康鏈路。高雜訊 sweep 可用
`allow-anomalies` 保存預期的失敗點，但這只允許流程完成，不會把錯誤隱藏或改判成功。

## 19. 10,000-frame 分析占用大量記憶體

舊版 radio-time 診斷曾對每個可能 shift 建立完整 offset 陣列，frame 數大時形成近似 O(N²) 記憶體
需求。現在只評估最大重疊候選並重用單一 offset 向量，packet-sequence ground truth 不受影響。

若新版仍異常，保留分析器的 `/usr/bin/time -v` 輸出與完整 Dataset。參考 10,000-frame 實測最大
常駐記憶體約 686 MiB；若明顯高出數倍，先確認執行的是最新程式碼，而不是舊 build 或舊 checkout。

## 20. 感測分析為什麼沒有自動打開 RD 圖

這是目前的預期行為。感測 Run 可能產生數十張 PNG，自動逐張開啟會阻塞操作。分析器會為同一份
量測保存 `mti_on` 與 `mti_off` PNG，並用 ffmpeg 為每個 Dataset/role/MTI mode 產生 `0p1x` 與
`0p01x` MP4。若影片缺失，先執行：

```bash
ffmpeg -version
```

找不到 ffmpeg 時，重新安裝套件後再分析；原 Dataset 與 PNG 不受影響。`--no-videos` 可刻意停用
影片，`--no-plots` 則同時停用 PNG 與影片。

## 21. MTI ON/OFF 圖看起來一樣，如何確認靜止物體真的被抑制

先確認使用最新版 `config/BS_Sim_Record.yaml`；其 monostatic 與 bistatic 場景都包含 120 m、0 m/s
的靜止反射體。分析後比較檔名相同 frame 的 `*_mti_off_*.png` 與 `*_mti_on_*.png`，並查看：

```bash
jq '.mti_summary' build-release/data/<run>/analysis/sensing/sensing_report.json
```

`median_static_suppression_db` 是同一批 pre/post-MTI RD 在零速度帶的功率差；正值表示 MTI ON 已
抑制靜止分量。MTI OFF CFAR 會保留零 Doppler 候選，正常時靜止反射體可被紅圈標示；MTI ON
會排除 DC bin。若值接近 0，依序確認 `sensing_channel_pre_mti.npy` 與
`sensing_channel_post_mti.npy` 都存在、YAML 的 `mti_enabled: true`、靜止目標速度確實為 0，且
比較的是相同 Dataset/role/frame。新版預設圖與 CFAR 只看 0–500 m、±40 m/s；目標放在範圍外也
不會出現在圖與 detection 統計中。

## 22. USRP preflight 顯示 snapshot 不存在

Recorder 的 `yaml_snapshots: [BS.yaml, UE.yaml]` 是資料可重現性的一部分。即使 BS、UE 分別跑在兩台
主機，每台的 `build-release` 都要同時放兩份 YAML，再從該資料夾啟動對應程式。不要刪掉另一端
YAML，也不要把 snapshot 指到日後可能被覆寫的暫存檔。

## 23. 為什麼文件使用 `~/workarea`，不是 `/~/workarea`

shell 只會在路徑開頭把 `~` 展開成家目錄。`~/workarea/OpenISAC_Offline` 是有效的可攜寫法；
`/~/workarea/OpenISAC_Offline` 則表示根目錄 `/` 下名為 `~` 的實體資料夾，通常不存在。

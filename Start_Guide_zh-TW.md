# Start Guide：從零安裝、錄製、分析、功率控制與 Replay

本文件是 OpenISAC Power_Control Offline 的主要操作入口。
模擬與實體 USRP 都使用同一套 Dataset、分析器與 Replay；
差別只有 radio backend、硬體同步與啟動方式。
## 1. Ubuntu 從零安裝

建議 Ubuntu 24.04

```bash
sudo apt update
sudo apt install -y \
  build-essential ca-certificates cmake git pkg-config \
  python3 python3-venv python3-pip jq ffmpeg \
  libboost-dev libfftw3-dev libuhd-dev uhd-host \
  libyaml-cpp-dev nlohmann-json3-dev \
  libzmq3-dev cppzmq-dev libomp-dev

sudo uhd_images_downloader
```
### 1.1 安裝 AFF3CT Release

```bash
git clone --branch v4.1.2 --depth 1 \
  https://github.com/aff3ct/aff3ct.git /tmp/aff3ct
git -C /tmp/aff3ct submodule update --init --recursive

cmake -S /tmp/aff3ct -B /tmp/aff3ct/build-release \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX=/opt/aff3ct \
  -DAFF3CT_COMPILE_EXE=OFF \
  -DAFF3CT_COMPILE_SHARED_LIB=ON \
  -DSPU_STACKTRACE=OFF \
  -DSPU_STACKTRACE_SEGFAULT=OFF
cmake --build /tmp/aff3ct/build-release --parallel
sudo cmake --install /tmp/aff3ct/build-release
sudo ldconfig
```
### 1.2 取得專案：

```bash
mkdir -p ~/workarea
cd ~/workarea
git clone https://github.com/jonas21153126ee14/OpenISAC_Offline.git
cd OpenISAC_Offline
git submodule update --init --recursive
```

Python 環境只在這裡建立並啟用一次；本文件後續不重複提示：

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt
```



### 1.3. 建立 Release build

Terminal：`~/workarea/OpenISAC_Offline`

```bash
cmake -S . -B build \
  -DCMAKE_BUILD_TYPE=Release \
  -DAFF3CT_ROOT=/opt/aff3ct
cmake --build build --parallel
```
## 2 進行錄製

詳情看[模擬實驗](docs/Simulation_Guide.md) or [實作實驗](docs/Implenment_Guide.md)

先依場景選擇完整範本，再複製成執行目錄中的 `BS.yaml`／`UE.yaml`：

- 模擬：`config/BS_Sim_Record.yaml`、`config/UE_Sim_Record.yaml`。
- 兩台 N310 純錄製：`config/BS_N310_Monostatic_2USRP_SISO_Recording.yaml`、`config/UE_N310_Monostatic_2USRP_SISO_Recording.yaml`。
- 兩台 N310 固定七星座：`config/BS_N310_Monostatic_2USRP_SISO_Fixed_Constellation_Power_Control.yaml`、`config/UE_N310_Monostatic_2USRP_SISO_Fixed_Constellation_Power_Control.yaml`。
- 兩台 N310 動態 Power Control：`config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml`、`config/UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml`。
- 所有欄位請查閱[完整 YAML 設定指南](docs/Config_Setting.md)。
- 異常訊息請查閱[常見問題與解法](docs/Common_Issues_And_Solutions_zh-TW.md)。

## 3. 只選擇資料夾檢查錄製結果

Terminal：`~/workarea/OpenISAC_Offline`

```bash
python3 -B scripts/check_recording.py
```

選擇 `sim_record_run001` 實驗父資料夾，不必逐一輸入 BS/UE Dataset 路徑。程式會立即檢查：

- 每個 Dataset 都是 `complete` 且有 committed frames；
- `dataset.json`、`index.jsonl`、`events.jsonl`、兩份 YAML 快照可驗證；
- `frames_committed` 等於 index frame 數；
- queue drop、writer failure、event drop、not-submitted 全為 0；
- profile 應有的 DL、UL、monostatic、bistatic roles 都存在。

成功時顯示 `health_ok=True`，並保存：

```text
sim_record_run001/analysis/recording_check.json
```

沒有圖形桌面時仍可明確提供路徑：

```bash
python3 -B scripts/check_recording.py \
  build/data/sim_record_run001
```

## 4. 通訊效能分析與 matched

Terminal：`~/workarea/OpenISAC_Offline`

```bash
python3 -B scripts/analyze_communication_recording.py
```

選擇實驗父資料夾。分析器即時輸出 DL/UL matched、BER、SER、EVM 與異常；星座圖產生後會立即
開啟。每張 all-RE 與 payload-only 星座圖左上角也會標示該方向的 coded BER、payload BER、EVM
與 matched frames，不必在圖片與 JSON 之間來回比對。SSH/headless 可加 `--no-open-plots`，檔案
仍會保存。

主要輸出：

```text
analysis/communication/
├── communication_report.json
├── bs_communication_report.json
├── ue_communication_report.json
├── communication_frame_metrics.csv
├── communication_receiver_metrics.csv
├── constellation_ue_downlink_rx_all_re.png
├── constellation_ue_downlink_rx_payload_only.png
├── constellation_bs_uplink_rx_all_re.png
└── constellation_bs_uplink_rx_payload_only.png
```

### 4.1 matched 如何運作

每個 TX packet 在進入 LDPC/QPSK 前都有協定層 16-bit `packet_sequence`。Recorder 在 TX frame 的
`tx_packets` 保存 sequence、payload offset/size、coded-bit offset 與 QPSK offset。RX 只有在真正
解碼出 packet header 後，才把相同 sequence 與 decoded payload 範圍寫入 `rx_packets`。

分析器的步驟是：

1. 取 TX frame 與 RX frame 的共同 `packet_sequence`；
2. 共同 packet 越多的 frame pair 分數越高；
3. 做一對一 maximum-overlap assignment，同一 TX 或 RX frame 不可重複使用；
4. 以已驗證 pair 的 radio-time offset 延伸配對未解碼 frame，將遺失 packet 納入 PER；
5. SER 依錄製的逐子載波 QPSK/QAM/APSK 與 power 做最近鄰判決；
6. 未經 packet anchor 的 `radio_time_ns`、`air_frame_seq` 與資料夾順序都不建立 ground truth。

這樣正確的原因是 sequence 來自實際傳輸 packet header，而不是兩個獨立程序的 local frame 編號。
兩條週期相同但內容不同的 frame stream 可能有漂亮的時間 offset，卻不能證明資料相同；共同 decoded
sequence 才能證明 TX/RX 描述同一個封包。frame 一對一限制也避免一個成功 RX 被重複計分。

合格條件：

- `matching_key` 是 `packet_sequence` 或 `packet_sequence+anchored_radio_time`；
- `ground_truth_valid: true`；
- `matched_packets > 0`；
- `matched_frames / min(tx_frames, rx_frames) >= 80%`；
- coded BER、payload BER、SER 都可計算且不超過 10%。

高雜訊時，只有可由已解碼 packet anchor 驗證時間 offset 的 RX 才會延伸配對；未解碼 packet 會計入 PER loss，
payload BER 仍只代表可比較 payload，必須和 `information_ber_coverage`、coded BER、SER、matched coverage 一起看。`*_all_re.png` 包含 sync、pilot、guard 與 zero RE，
不會只有四群；QPSK payload 請看 `*_payload_only.png`。

### 4.2 Power Control／APSK 分析應看到什麼

先執行一般錄製與通訊分析，再做 Power Control 安全檢查：

```bash
python3 -B scripts/check_recording.py \
  build/data/sim_record_run001
python3 -B scripts/analyze_communication_recording.py \
  build/data/sim_record_run001 --no-open-plots
python3 -B scripts/analyze_power_control_safety.py \
  build/data/sim_record_run001 \
  --output build/data/sim_record_run001/analysis/power_control
```

正確結果必須同時符合：

- `recording_check.json`：`health_ok: true`，Dataset complete，沒有 queue drop、writer failure 或
  event drop；
- 啟用 plan 的 BS TX／UE RX frame metadata：存在 `power_control`，且 `plan_id`、
  `activation_frame`、`constellation_names[]`、`bits_per_symbol[]`、`power_linear[]` 長度皆等於
  `fft_size`；
- Phase3-only：BS metadata 存在 `power_control_candidate`，事件有
  `power_control_candidate_generated`，但 TX frame 不應套用 candidate；
- Phase4：事件順序應可看到 `power_control_plan_staged`、`power_control_plan_announced`、
  `power_control_plan_acknowledged`、`power_control_plan_activated_bs` 與
  `power_control_plan_activated_ue`，啟用後 BS/UE `plan_id` 與 plan tag 必須一致；
- `communication_report.json`：DL/UL 使用 `packet_sequence` 配對，`ground_truth_valid: true`、
  `matched_packets > 0`，並提供 coded/information BER、BLER、PER、SER 與 EVM；
- `power_control_safety.json`：`compliant: true`、`errors: []`，每個 plan 的平均／峰值功率不超過
  命令列限制，normalized RMS、peak 與 PAPR 也合格。這只是數位輸出檢查，不代表 N310 RF
  connector power 已安全；
- APSK-only 的 `*_payload_only.png` 應呈現相對應的 2-ring 或 3-ring 點群；mixed plan 會把不同
  子載波與功率的星座疊在同一張圖上，因此不應期待單一乾淨星座。all-RE 圖還包含 sync、pilot、
  guard 與 zero RE，不能用來判定 APSK 幾何；
- 第二篇論文 A-F 尚未實作，因此現有報告中正確的名稱只會是 QPSK、16/64/256QAM、
  8/16/32APSK；若出現 A-F 或其他新 ID，現行 Dataset schema 應視為不相容，而不是成功。

若執行完整 SNR/channel sweep，`scripts/summarize_power_control_isac_sweep.py` 另外輸出
`fig4_allocation_<profile>.csv/png`、`four_direction_snr_sweep.csv/json`、
`four_direction_performance_vs_snr.png` 與 `four_direction_health.json`。每列 allocation CSV 應有
native subcarrier、正規化 channel gain、星座名稱與 `power_linear`；全選 64QAM 仍可能是合法
最佳化結果，不能只因沒有 mixed constellation 就判定失敗。圖中的紅色 channel-gain 曲線是
事後由 BS uplink capture 重算，並非產生該 plan 時的完整 Phase3 EWMA/floor snapshot。

## 5. 感測效能分析、RD 圖與 1x 影片

Terminal：`~/workarea/OpenISAC_Offline`

```bash
python3 -B scripts/analyze_sensing_recording.py
```

選擇實驗父資料夾。感測分析不會自動開啟圖片。每個 Dataset/role 預設每 5 個 sensing frame
產生一組 PNG，不設總張數上限，接著使用 ffmpeg 建立時間軸經抽樣補償的 1x MP4。
Bi-Static 預設以每個 batch 的相干 LOS 峰修正同步漂移；需要比較未校正結果時加
`--no-sync-correction`，取圖間隔可用 `--plot-every-frames N` 修改。

輸出：

```text
analysis/sensing/
├── sensing_report.json
├── bs_sensing_report.json
├── ue_sensing_report.json
├── sensing_frame_metrics.csv
├── sensing_mti_comparison.csv
├── sensing_targets.csv
├── sensing_tracks.csv
├── rd_<dataset>_<role>_mti_on_<frame>.png
├── rd_<dataset>_<role>_mti_off_<frame>.png
├── rd_video_<dataset>_<role>_mti_on_1x.mp4
├── rd_video_<dataset>_<role>_mti_off_1x.mp4
```

RD 圖固定為 X 軸 Doppler/radial velocity、Y 軸 Range。分析器重算 range IFFT/Doppler FFT、比較
runtime RD、執行 OS-CFAR/NMS，模擬時並計算 Pd、false detections 與 range/velocity RMSE。預設的
顯示與 CFAR 評估範圍是 `0–500 m`、`-40–40 m/s`；範圍外的峰值不會污染 peak 或 detection 統計。

同一個 `sensing_channel_pre_mti` 會產生 MTI OFF 結果，再使用錄製的 post-MTI state（或舊資料的
stateful 重建）產生 MTI ON 結果。兩組 PNG、影片與 `sensing_mti_comparison.csv` 因此來自相同的
原始量測，可直接觀察零速度靜止物體被抑制的效果。`config/BS_Sim_Record.yaml` 預設在單站及雙站
場景各放入 120 m、0 m/s 的靜止反射體，供這項比較使用；`mti_static_suppression_db` 為 MTI OFF
與 ON 的零速度帶功率差，正值越大代表靜止雜波抑制越明顯。MTI OFF 的 CFAR 允許零 Doppler
候選，MTI ON 則排除 DC bin，因此 OFF 圖可標出靜止反射體，而 ON 圖聚焦移動目標。

## 6. Replay 的目的與效果

Replay 的目的不是再次發射 RF，而是把 Dataset 保存的接收端中間資料重新送入參考 DSP，使同一段
錄製可以反覆驗證演算法、比較版本與重現當時的圖形。

### 6.1 IQ Replay

```bash
python3 -B scripts/replay_dataset.py \
  build/data/sim_record_run001/sim_record_run001_ue \
  --node-id ue0 --role ue_downlink_rx \
  --mode iq --compare-recorded-grid
```

IQ mode 從 `rx_raw_iq.bin` 開始，依 metadata 取出 active window，重做 CP removal、FFT 與 receiver
adapter，再和錄製時 Grid 比較。`recorded_grid_allclose: true` 表示 Offline DSP 對同一輸入重建出
相同 Grid，可用於確認演算法變更沒有破壞基準行為。

### 6.2 Grid Replay

```bash
python3 -B scripts/replay_dataset.py \
  build/data/sim_record_run001/sim_record_run001_ue \
  --node-id ue0 --role ue_downlink_rx --mode grid
```

Grid mode 從 post-FFT/pre-equalizer Grid 開始，適合只研究 channel estimation、equalization、LLR 或
decoder。因為輸入本身就是 recorded grid，沒有第二份前級 Grid 可比較，所以
`recorded_grid_comparisons: 0` 與 `recorded_grid_allclose: null` 是正常的。

感測分析本身就是 batch Replay：由保存的 pre/post-MTI channel 同時重做 MTI OFF/ON RD；其中
post-MTI Replay 成功時 `runtime_offline_correlation >= 0.999` 且 NMSE 接近 0。Replay 不能補回
沒有保存的 artifact，也不能取代新的 RF 實驗；它重現的是「相同輸入下的 DSP 結果」。

## 7. 完整成功定義與診斷資料

一次正式 Run 必須符合：

1. Dataset 完整性檢查 `health_ok: true`；
2. 情境必要 role 都有資料：單站為 BS monostatic；雙站為 BS monostatic＋UE bistatic；模擬為設定啟用的路徑；
3. 只有啟用通訊的情境才要求 `packet_sequence` ground truth 與至少 80% matched coverage；
4. 正常通道下 coded BER、payload BER、SER 不超過 10%；
5. 通訊與感測報告 `health_ok: true`；
6. IQ Replay `recorded_grid_allclose: true`；
7. 新 sensing Dataset 的 runtime/offline RD correlation 至少 0.999；
8. 模擬 ground truth 的 Pd、false detections、range/velocity RMSE 合理；
9. 實體 Run 的硬體、clock、RF calibration 與場景標註已另外保存。

請保留完整資料父資料夾與對應的 `build/run/<run_id>/` 日誌：

```text
sim_record_run001/
├── sim_record_run001_bs/
├── sim_record_run001_ue/
└── analysis/
    ├── recording_check.json
    ├── communication/
    └── sensing/
```

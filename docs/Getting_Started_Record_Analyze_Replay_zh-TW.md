# OpenISAC Offline Start Guide：從零安裝、錄製、分析與 Replay

本文件是 OpenISAC Offline 的主要操作入口。模擬與實體 USRP 都使用同一套 Dataset、分析器與
Replay；差別只有 radio backend、硬體同步與啟動方式。

```text
Communication
├── DL: BS → UE
└── UL: UE → BS
Sensing
├── Monostatic: BS → Target → BS
└── Bistatic: BS → Target → UE
```

以下假設專案位於：

```text
~/workarea/OpenISAC_Offline
```

Linux 的家目錄縮寫必須寫成 `~/...`；`/~/...` 是根目錄下名為 `~` 的資料夾，不會展開成家目錄。
文件只標示 Terminal 應開啟的資料夾，不依賴特定電腦名稱。若目前在 `build-release`，回專案
根目錄使用：

```bash
cd ..
```

## 1. 系統會保存什麼

`profile: isac_full` 會在同一次 Run 保存四條量測路徑：

| 路徑 | Dataset role | 主要資料 |
| --- | --- | --- |
| DL | `bs_downlink_tx`、`ue_downlink_rx` | payload、bits、QPSK、IQ、Grid、channel、LLR、packet identity |
| UL | `ue_uplink_tx`、`bs_uplink_rx` | 同上，另含 TDD/FDD active window 與 timing metadata |
| Monostatic | `bs_monostatic_rx_ch<N>` | paired IQ/Grid、pre/post-MTI channel、runtime RD |
| Bistatic | `ue_bistatic` | paired Grid、pre/post-MTI channel、runtime RD、LOS range reference |

分析後會得到：

- BS 通訊報告與 UE 通訊報告；
- BS monostatic 感測報告與 UE bistatic 感測報告；
- 跨端整合報告、CSV、星座圖、RD 圖與 RD 慢放影片。

Offline 系統如何掛接 OpenISAC runtime，請看
[Offline 系統運作與 OpenISAC 整合](Offline/Offline_System_Architecture_zh-TW.md)。

## 2. `config/` 中保留的設定

`config/` 僅保留六份可直接作為入口的 YAML：

| 設定檔 | 用途 | ChannelSimulator |
| --- | --- | --- |
| `BS_Sim_Record.yaml` | 模擬 BS、DL/UL、monostatic 與 Recorder | 需要 |
| `UE_Sim_Record.yaml` | 模擬 UE、DL/UL、bistatic 與 Recorder | 需要 |
| `BS_X310.yaml` | 實體 X310 BS，TDD UL 與 Recorder 已啟用 | 不需要 |
| `UE_X310.yaml` | 實體 X310 UE，TDD UL 與 Recorder 已啟用 | 不需要 |
| `BS_B210.yaml` | 實體 B210 BS，TDD UL 與 Recorder 已啟用 | 不需要 |
| `UE_B210.yaml` | 實體 B210 UE，TDD UL 與 Recorder 已啟用 | 不需要 |

Duplex、ResourceMap、eRTM 與混合硬體不再各放一份近似複本。需要進階模式時，以以上對應硬體
範本為起點修改欄位，並把實驗使用的 `BS.yaml`、`UE.yaml` 交給 Recorder 保存快照。

## 3. Ubuntu 從零安裝

建議 Ubuntu 24.04。Terminal 位置不限：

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

取得專案：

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

### 3.1 安裝 AFF3CT Release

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

## 4. 只建立 Release build

Terminal：`~/workarea/OpenISAC_Offline`

```bash
cmake -S . -B build-release \
  -DCMAKE_BUILD_TYPE=Release \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DAFF3CT_ROOT=/opt/aff3ct
cmake --build build-release --parallel
ctest --test-dir build-release --output-on-failure
```

成功時應存在 `build-release/BS`、`build-release/UE`、`build-release/ChannelSimulator`，且 CTest
顯示 `100% tests passed`。本文件不建立 Debug、core-only 或 `build-phase*` 目錄。

## 5. 模擬錄製

### 5.1 準備設定

Terminal：`~/workarea/OpenISAC_Offline`

```bash
cp config/BS_Sim_Record.yaml build-release/BS.yaml
cp config/UE_Sim_Record.yaml build-release/UE.yaml
mkdir -p build-release/data/sim_record_run001/runtime_logs
```

開始新 Run 時，兩份 `build-release/*.yaml` 要一起修改：

- `offline_recorder.output_dir` 使用新的共同父資料夾；
- BS/UE `dataset_id` 使用不同的新名稱；
- `simulation.session` 必須相同；
- sample rate、FFT、CP、frame symbols、TDD window、center frequency 必須一致；
- `frame_stride: 1`；
- `start_trigger: first_payload` 與 `start_frame: 0`。

預設 Recorder：

| 參數 | 值 | 說明 |
| --- | ---: | --- |
| `profile` | `isac_full` | 同時記錄四條通訊／感測路徑 |
| `queue_capacity_frames` | 256 | 吸收寫入高峰，不阻塞 radio thread |
| `start_trigger` | `first_payload` | 第一個本機 DL/UL payload activity 自動開始 |
| `start_frame` | 0 | 不需估算程序啟動時間差 |
| `max_frames` | 100 | 每個 role/stream 的個別上限 |
| `frame_stride` | 1 | 保存每個 eligible frame，保留共同 packet sequence |

錄製前檢查：

```bash
python3 -B scripts/preflight_recording.py \
  build-release/BS.yaml build-release/UE.yaml \
  --launch-dir build-release
```

只有看到「錄製前檢查成功」才繼續。它會驗證 backend、session、UL/TDD、Recorder、YAML 快照、
輸出路徑、Dataset ID、OFDM/sensing 尺寸與磁碟容量。

完整的九組 SNR／距離／MTI 長錄製驗證與封存說明，請見
[`Offline/SNR_Range_MTI_Long_Test_2026-08-10_zh-TW.md`](Offline/SNR_Range_MTI_Long_Test_2026-08-10_zh-TW.md)。

### 5.2 五個 Terminal

#### Terminal 1：ChannelSimulator

位置：`~/workarea/OpenISAC_Offline/build-release`

```bash
stdbuf -oL -eL ./ChannelSimulator BS.yaml \
  > data/sim_record_run001/runtime_logs/channelsimulator.log 2>&1
```

畫面沒有持續輸出是正常的，因為輸出寫入 log。Ready 的唯一判準是：

```text
[ChannelSim] Shared memory ready. Waiting for transmit samples...
```

#### Terminal 2：BS

位置：`~/workarea/OpenISAC_Offline/build-release`

```bash
until grep -q 'Shared memory ready' \
  data/sim_record_run001/runtime_logs/channelsimulator.log; do
  sleep 1
done

stdbuf -oL -eL ./BS \
  > data/sim_record_run001/runtime_logs/bs.log 2>&1
```

#### Terminal 3：UE

位置：`~/workarea/OpenISAC_Offline/build-release`

```bash
stdbuf -oL -eL ./UE \
  > data/sim_record_run001/runtime_logs/ue.log 2>&1
```

#### Terminal 4：等待 UE Ready，送 DL/UL payload

位置：`~/workarea/OpenISAC_Offline`

```bash
until grep -q 'receiver state NORMAL' \
  build-release/data/sim_record_run001/runtime_logs/ue.log; do
  sleep 1
done

python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50000 \
  --duration 30 --interval 0.001 --payload-bytes 256 \
  > build-release/data/sim_record_run001/runtime_logs/downlink_sender.log 2>&1 &
dl_pid=$!

python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50002 \
  --duration 30 --interval 0.001 --payload-bytes 256 \
  > build-release/data/sim_record_run001/runtime_logs/uplink_sender.log 2>&1 &
ul_pid=$!

wait "$dl_pid"
wait "$ul_pid"
```

`50000` 是 BS 的 DL 應用輸入；`50002` 是 UE 的 UL 應用輸入。`duration` 是送流秒數，不是
frame 數；`interval 0.001` 是每 1 ms 嘗試送一個 datagram；`payload-bytes 256` 是應用 payload。

#### Terminal 5：即時 log

位置：`~/workarea/OpenISAC_Offline`

```bash
tail -F \
  build-release/data/sim_record_run001/runtime_logs/channelsimulator.log \
  build-release/data/sim_record_run001/runtime_logs/bs.log \
  build-release/data/sim_record_run001/runtime_logs/ue.log
```

量測期間不得持續出現 `seq mismatch`、queue full、writer failure 或 TX underflow。

### 5.3 正常停止

1. sender 結束後，Terminal 3 的 UE 按一次 `Ctrl+C` 並等待回到 shell；
2. Terminal 2 的 BS 按一次 `Ctrl+C` 並等待 Dataset 封存；
3. Terminal 1 的 ChannelSimulator 按一次 `Ctrl+C`；
4. Terminal 5 按 `Ctrl+C`。

不要直接關閉 Terminal 或強制 kill BS/UE，否則 Dataset 可能停在 `recording`。

## 6. 只選擇資料夾檢查錄製結果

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
  build-release/data/sim_record_run001
```

## 7. 通訊效能分析與 matched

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

### 7.1 matched 如何運作

每個 TX packet 在進入 LDPC/QPSK 前都有協定層 16-bit `packet_sequence`。Recorder 在 TX frame 的
`tx_packets` 保存 sequence、payload offset/size、coded-bit offset 與 QPSK offset。RX 只有在真正
解碼出 packet header 後，才把相同 sequence 與 decoded payload 範圍寫入 `rx_packets`。

分析器的步驟是：

1. 取 TX frame 與 RX frame 的共同 `packet_sequence`；
2. 共同 packet 越多的 frame pair 分數越高；
3. 做一對一 maximum-overlap assignment，同一 TX 或 RX frame 不可重複使用；
4. 只在這些 frame/packet pairs 上比較 coded bits、payload bits、QPSK symbols 與 EVM；
5. `radio_time_ns` 與 `air_frame_seq` 只顯示診斷，不會建立 ground truth；資料夾順序也不會使用。

這樣正確的原因是 sequence 來自實際傳輸 packet header，而不是兩個獨立程序的 local frame 編號。
兩條週期相同但內容不同的 frame stream 可能有漂亮的時間 offset，卻不能證明資料相同；共同 decoded
sequence 才能證明 TX/RX 描述同一個封包。frame 一對一限制也避免一個成功 RX 被重複計分。

合格條件：

- `matching_key: packet_sequence`；
- `ground_truth_valid: true`；
- `matched_packets > 0`；
- `matched_frames / min(tx_frames, rx_frames) >= 80%`；
- coded BER、payload BER、SER 都可計算且不超過 10%。

高雜訊時 header 無法解碼的 RX 不會被硬配。payload BER 因而只代表成功辨識的共同 packet，必須
和 coded BER、SER、matched coverage 一起看。`*_all_re.png` 包含 sync、pilot、guard 與 zero RE，
不會只有四群；QPSK payload 請看 `*_payload_only.png`。

## 8. 感測效能分析、RD 圖與慢放影片

Terminal：`~/workarea/OpenISAC_Offline`

```bash
python3 -B scripts/analyze_sensing_recording.py
```

選擇實驗父資料夾。感測分析不會自動開啟任何圖片，避免數十張 RD 圖打斷操作。每個 Dataset/role
預設最多產生 20 張 PNG，接著使用 ffmpeg 建立兩種 MP4：

- `*_0p1x.mp4`：原始 10 fps 時序的 0.1 倍速，每張約顯示 1 秒；
- `*_0p01x.mp4`：0.01 倍速，每張約顯示 10 秒。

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
├── rd_video_<dataset>_<role>_mti_on_0p1x.mp4
├── rd_video_<dataset>_<role>_mti_on_0p01x.mp4
├── rd_video_<dataset>_<role>_mti_off_0p1x.mp4
└── rd_video_<dataset>_<role>_mti_off_0p01x.mp4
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

需要改變視窗時可加 `--maximum-range-m` 與 `--maximum-absolute-velocity-mps`，但比較不同 Run 時應
保持相同視窗，否則 CFAR 候選區域與統計基準不同。

可用 `--max-plots 50` 調整每個 role 的影片 frame 數；`--no-videos` 只保留 PNG；`--no-plots`
則不產生 PNG 和影片。影片生成失敗會顯示 ffmpeg 錯誤並保留所有分析報告與 PNG。

## 9. Replay 的目的與效果

Replay 的目的不是再次發射 RF，而是把 Dataset 保存的接收端中間資料重新送入參考 DSP，使同一段
錄製可以反覆驗證演算法、比較版本與重現當時的圖形。

### 9.1 IQ Replay

```bash
python3 -B scripts/replay_dataset.py \
  build-release/data/sim_record_run001/sim_record_run001_ue \
  --node-id ue0 --role ue_downlink_rx \
  --mode iq --compare-recorded-grid
```

IQ mode 從 `rx_raw_iq.bin` 開始，依 metadata 取出 active window，重做 CP removal、FFT 與 receiver
adapter，再和錄製時 Grid 比較。`recorded_grid_allclose: true` 表示 Offline DSP 對同一輸入重建出
相同 Grid，可用於確認演算法變更沒有破壞基準行為。

### 9.2 Grid Replay

```bash
python3 -B scripts/replay_dataset.py \
  build-release/data/sim_record_run001/sim_record_run001_ue \
  --node-id ue0 --role ue_downlink_rx --mode grid
```

Grid mode 從 post-FFT/pre-equalizer Grid 開始，適合只研究 channel estimation、equalization、LLR 或
decoder。因為輸入本身就是 recorded grid，沒有第二份前級 Grid 可比較，所以
`recorded_grid_comparisons: 0` 與 `recorded_grid_allclose: null` 是正常的。

感測分析本身就是 batch Replay：由保存的 pre/post-MTI channel 同時重做 MTI OFF/ON RD；其中
post-MTI Replay 成功時 `runtime_offline_correlation >= 0.999` 且 NMSE 接近 0。Replay 不能補回
沒有保存的 artifact，也不能取代新的 RF 實驗；它重現的是「相同輸入下的 DSP 結果」。

## 10. 實體 USRP 錄製

實體模式使用 `radio_backend: uhd`，不啟動 ChannelSimulator。X310 與 B210 範本已包含 TDD UL、
`isac_full` Recorder、`first_payload` trigger 與 `frame_stride: 1`。

### 10.1 硬體與 RF 安全

```bash
uhd_find_devices
uhd_usrp_probe
```

- 同軸測試必須使用足夠衰減器，TX 不可直接接 RX；
- 從低 TX/RX gain 開始；
- OTA 先確認頻段、法規、天線與功率限制；
- 修改每台 USRP 的 `device_args`、channel mapping、antenna port 與 gain；
- 多裝置 coherent sensing 使用實際接好的 10 MHz/PPS、GPSDO 或其他共同參考；
- `clock_source: external` 只有在外部 reference 確實接上時才能使用。

### 10.2 準備 X310 設定

Terminal：`~/workarea/OpenISAC_Offline`

```bash
cp config/BS_X310.yaml build-release/BS.yaml
cp config/UE_X310.yaml build-release/UE.yaml
mkdir -p build-release/data/usrp_record_run001/runtime_logs
```

B210 改複製 `BS_B210.yaml`、`UE_B210.yaml`。請修改：

- `usrp_device.device_args`；
- clock/time source 與實際接線；
- TX/RX channel、antenna、gain；
- `offline_recorder.output_dir` 與兩個不同的 Dataset ID；
- BS/UE OFDM、frequency、uplink window 必須一致。

即使 BS、UE 在兩台主機，每台的啟動資料夾都必須同時放有 `BS.yaml` 與 `UE.yaml`，因為 Recorder
會保存兩份不可變設定快照。兩台主機各自執行 preflight：

```bash
python3 -B scripts/preflight_recording.py \
  build-release/BS.yaml build-release/UE.yaml \
  --launch-dir build-release
```

USRP preflight 不再要求 `simulation.session`，並會檢查 UHD backend、device args、clock/time、UL
一致性、Recorder 與快照路徑。它不能代替 `uhd_usrp_probe` 或實際 RF/時脈檢查。

### 10.3 啟動與送流

- BS 主機：在 `build-release` 執行 `stdbuf -oL -eL ./BS > data/usrp_record_run001/runtime_logs/bs.log 2>&1`；
- UE 主機：在 `build-release` 執行 `stdbuf -oL -eL ./UE > data/usrp_record_run001/runtime_logs/ue.log 2>&1`；
- 等 UE 出現 `receiver state NORMAL`；
- 在 BS 主機送 port 50000 的 DL payload；
- 在 UE 主機送 port 50002 的 UL payload；
- 正常停止 UE，再停止 BS。

若兩端在不同主機，把 BS/UE Dataset 複製到同一個實驗父資料夾後，再執行第 6～9 節。不要改動
Dataset 內部檔名或 metadata。packet-sequence matched 不要求兩台主機同時啟動，但 coherent
bistatic range/phase 仍需要正確時脈、RF delay 與場景校正。

實體 Run 沒有模擬 target ground truth 時，Pd/Pfa/RMSE 必須顯示 unavailable；需另做已知距離、速度
或空場實驗，不能把 CFAR hit 數當成 Pd。

### 10.4 已檢查的 USRP 風險

| 檢查 | 現在的處理 |
| --- | --- |
| 物理 YAML 缺少 UL master switch | X310/B210 BS、UE 都明確 `uplink.enabled: true` |
| 物理 YAML 無 Recorder | 六份入口設定均有對應 Recorder 或模擬 Recorder |
| preflight 強制讀取 simulation session | 只在 `radio_backend: sim` 檢查 session；UHD 改查硬體欄位 |
| BS/UE TDD window 不一致 | preflight 直接拒絕 |
| `first_payload` 搭配非零 `start_frame` | preflight 直接拒絕 |
| 缺少另一端 YAML snapshot | preflight 直接拒絕 |
| 未接外部 reference 卻填 external | 文件與 preflight 警告；實際狀態仍以 UHD probe/log 為準 |

沒有 USRP 硬體時只能完成設定解析、CMake、fixture 與模擬回歸；OTA RF、增益、天線、10 MHz/PPS
與實際 oscillator 行為必須在硬體上驗證。

## 11. 長時間與高雜訊測試

100 倍通訊 Recorder 壓力測試：

```bash
bash offline/tests/run_communication_stress_scenario.bash \
  ./build-release ./build-release/data/long_comm_10000_run001 \
  long_comm_10000_run001 bs-first 3 40 0 10000 60 strict
```

此腳本使用 storage-efficient `communication_minimal`，保存 packet identity、bits、payload 與 LLR，
可計算 BER/SER，但不保存 Grid/Channel，所以 EVM、星座圖與 sensing 不適用。完整 `isac_full`
10,000-frame 測試必須先依 preflight 準備足夠 SSD。

DL 以 `target_snr_db` 控制；UL 則固定 DL SNR，透過最後一個參數 `noise_power_dbfs` 控制。多點結果用：

```bash
python3 -B scripts/verify_communication_noise_sweep.py \
  --direction downlink --axis snr_db \
  --point 40 <40dB-report.json> \
  --point 10 <10dB-report.json> \
  --point 5 <5dB-report.json> \
  --output build-release/data/noise_sweep_downlink
```

`trend_ok=true` 才表示通道品質下降時 coded BER/SER 上升，matched coverage 沒有不合理反向增加。

## 12. 完整成功定義與診斷資料

一次正式 Run 必須符合：

1. Dataset 完整性檢查 `health_ok: true`；
2. 四條路徑都有資料，recorder loss/failure 全為 0；
3. DL/UL 都是 `packet_sequence` ground truth，matched coverage 至少 80%；
4. 正常通道下 coded BER、payload BER、SER 不超過 10%；
5. 通訊與感測報告 `health_ok: true`；
6. IQ Replay `recorded_grid_allclose: true`；
7. 新 sensing Dataset 的 runtime/offline RD correlation 至少 0.999；
8. 模擬 ground truth 的 Pd、false detections、range/velocity RMSE 合理；
9. 實體 Run 的硬體、clock、RF calibration 與場景標註已另外保存。

請保留完整父資料夾：

```text
sim_record_run001/
├── runtime_logs/
├── sim_record_run001_bs/
├── sim_record_run001_ue/
└── analysis/
    ├── recording_check.json
    ├── communication/
    └── sensing/
```

常見問題請看 [OpenISAC Offline 常見問題與解決方法](Offline/Common_Issues_And_Solutions_zh-TW.md)。

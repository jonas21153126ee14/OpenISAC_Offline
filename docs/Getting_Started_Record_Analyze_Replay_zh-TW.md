# OpenISAC Offline Start Guide：從零安裝、同步錄製、分析與 Replay

本文件以 Ubuntu 上的 OpenISAC 為準，完整流程如下：

```text
環境與編譯
  → 準備 BS/UE 設定與錄製容量檢查
  → ChannelSimulator、BS、UE
  → 同時送出 DL/UL payload
  → 同一次 Run 記錄通訊與感測
  → 完整性檢查
  → 四類效能分析與 Replay
```

本系統要呈現的四條物理路徑是：

```text
Sensing
├── Monostatic: BS → Target → BS
└── Bistatic: BS → Target → UE
Communication
├── DL: BS → UE
└── UL: UE → BS
```

以下假設專案位於：

```text
/home/jasmine/workarea/OpenISAC_Offline
```

每節會標明 Terminal 應開在哪個資料夾。若目前位於 `build-release`，回專案根目錄使用：

```bash
cd ..
```

## 1. 一次 Run 會保存什麼

使用 `profile: isac_full` 時，通訊與感測會在同一個錄製時段保存：

| 分析路徑 | Dataset role | 主要 artifact |
| --- | --- | --- |
| DL：BS → UE | `bs_downlink_tx`、`ue_downlink_rx` | payload、bits、QPSK、resource map、TX/RX IQ、grid、channel、LLR、decoded packet identity |
| UL：UE → BS | `ue_uplink_tx`、`bs_uplink_rx` | 同上，另含 TDD/FDD active window 與 timing metadata |
| Monostatic：BS → Target → BS | `bs_monostatic_rx_ch<N>` | paired IQ/grid、pre-MTI channel、post-MTI channel、runtime RD |
| Bistatic：BS → Target → UE | `ue_bistatic` | paired grid、pre-MTI channel、post-MTI channel、runtime RD、LOS range reference |

分析完成後會產生四份端點報告：

- `bs_communication_report.json`
- `ue_communication_report.json`
- `bs_sensing_report.json`
- `ue_sensing_report.json`

另有跨端整合的 `communication_report.json` 與 `sensing_report.json`。

## 2. Ubuntu 從零安裝

建議 Ubuntu 24.04。Terminal 位置不限：

```bash
sudo apt update
sudo apt install -y \
  build-essential ca-certificates cmake git pkg-config \
  python3 python3-venv python3-pip jq \
  libboost-dev libfftw3-dev libuhd-dev uhd-host \
  libyaml-cpp-dev nlohmann-json3-dev \
  libzmq3-dev cppzmq-dev libomp-dev

sudo uhd_images_downloader
```

取得專案：

```bash
git clone https://github.com/jonas21153126ee14/OpenISAC_Offline.git
cd OpenISAC_Offline
git submodule update --init --recursive
```

建立 Python 環境：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

之後每個需要 Python 套件的新 Terminal，先開在專案根目錄，再執行：

```bash
source .venv/bin/activate
```

### 2.1 安裝 AFF3CT

```bash
git clone --branch v4.1.2 --depth 1 \
  https://github.com/aff3ct/aff3ct.git /tmp/aff3ct
git -C /tmp/aff3ct submodule update --init --recursive

cmake -S /tmp/aff3ct -B /tmp/aff3ct/build \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX=/opt/aff3ct \
  -DAFF3CT_COMPILE_EXE=OFF \
  -DAFF3CT_COMPILE_SHARED_LIB=ON \
  -DSPU_STACKTRACE=OFF \
  -DSPU_STACKTRACE_SEGFAULT=OFF

cmake --build /tmp/aff3ct/build --parallel
sudo cmake --install /tmp/aff3ct/build
sudo ldconfig
```

## 3. CMake、編譯與基本測試

Terminal 位置：專案根目錄。

```bash
cmake -S . -B build-release \
  -DCMAKE_BUILD_TYPE=Release \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DAFF3CT_ROOT=/opt/aff3ct

cmake --build build-release --parallel
ctest --test-dir build-release --output-on-failure
```

成功定義：

- configure 與 build 的 exit code 都是 0；
- `build-release/BS`、`build-release/UE`、`build-release/ChannelSimulator` 存在；
- CTest 顯示 `100% tests passed`。

## 4. 準備模擬與同步錄製設定

Terminal 位置：專案根目錄。

```bash
cp config/BS_Sim_Record.yaml build-release/BS.yaml
cp config/UE_Sim_Record.yaml build-release/UE.yaml
mkdir -p build-release/data/sim_record_run001/runtime_logs
```

兩份 YAML 必須一起使用，並保持下列欄位一致：

- `simulation.session`
- sample rate、FFT、CP、frame symbols
- TDD/FDD 與 uplink window
- center frequency、pilot 與 sensing FFT 設定
- `offline_recorder.output_dir`

BS、UE 的 `dataset_id` 必須不同。開始下一次實驗時，請同時改成新的實驗父資料夾與新的
`_bs`、`_ue` Dataset ID；recorder 不會覆寫既有 Dataset。

### 4.1 Recorder 參數

預設設定：

| 參數 | 預設值 | 意義 |
| --- | ---: | --- |
| `profile` | `isac_full` | 同時記錄 DL、UL、monostatic、bistatic |
| `queue_capacity_frames` | 256 | 吸收同時寫入高峰，不阻塞 radio thread |
| `start_trigger` | `first_payload` | 任一方向首次本機 TX/RX payload activity 時自動 armed |
| `start_frame` | 0 | `first_payload` 模式固定使用 0，不需換算啟動時間 |
| `max_frames` | 100 | 各 communication/sensing stream 的獨立上限 |
| `frame_stride` | 10 | armed 後每 10 個 eligible frame 保存 1 個 |
| `drop_policy` | `drop_newest` | queue 滿時保護即時處理，但該 Run 會被標成有 drop |

短時間除錯建議 `max_frames: 20`、`frame_stride: 1`；正式長時間量測可提高
`max_frames` 或 `frame_stride`。`max_frames: 0` 沒有上限，除非已確定磁碟容量與停止機制，
否則不要使用。

方向特定的 first-payload trigger 已獨立處理 DL 與 UL；idle frame 不會在另一方向 payload
出現前耗光該方向的配額。感測 pairing 也會在不同程序啟動時間下重新建立共同 epoch，
不需要手算 `start_frame`。

### 4.2 錄製前容量與設定檢查

Terminal 位置：專案根目錄。

```bash
source .venv/bin/activate
python3 -B scripts/preflight_recording.py \
  build-release/BS.yaml \
  build-release/UE.yaml \
  --launch-dir build-release
```

這會檢查：

- BS/UE OFDM 與 sensing 尺寸是否一致；
- simulation session、output parent、Dataset ID 是否有效；
- Dataset 路徑是否已存在；
- pre/post-MTI、runtime RD、paired sensing、DL/UL artifacts 的保守容量；
- 扣除保留空間後的磁碟是否足夠。

只有看到「錄製前檢查成功」才繼續。

## 5. 手動啟動 ChannelSimulator、BS、UE 與雙向流量

先開好五個 Terminal。ChannelSimulator、BS、UE 的 stdout/stderr 直接寫到 log，核心程式
不接 shell pipeline，避免停止時因輸出端先關閉而收到 `SIGPIPE`。Terminal 5 負責即時看 log。

### Terminal 1：ChannelSimulator

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline/build-release
```

```bash
stdbuf -oL -eL ./ChannelSimulator BS.yaml \
  > data/sim_record_run001/runtime_logs/channelsimulator.log 2>&1
```

此 Terminal 會保持執行但畫面沒有持續輸出，因為內容正在寫入 log，這是正常現象。
Ready 的明確判準是 log 出現：

```text
[ChannelSim] Shared memory ready. Waiting for transmit samples...
```

### Terminal 2：BS

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline/build-release
```

下面的等待迴圈會在 ChannelSimulator Ready 後自動啟動 BS，不必猜等待秒數：

```bash
until grep -q 'Shared memory ready' \
  data/sim_record_run001/runtime_logs/channelsimulator.log; do
  sleep 1
done

stdbuf -oL -eL ./BS \
  > data/sim_record_run001/runtime_logs/bs.log 2>&1
```

### Terminal 3：UE

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline/build-release
```

Terminal 2 開始執行 BS 後即可執行：

```bash
stdbuf -oL -eL ./UE \
  > data/sim_record_run001/runtime_logs/ue.log 2>&1
```

系統已針對 BS 早開、UE 早開與數秒至十多秒的程序啟動差做 pairing epoch 重建；仍應先
確認三個程序都存活，再送 payload。

### Terminal 4：等待 UE Ready，再同時送 DL 與 UL payload

位置：專案根目錄。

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

數值意義：

| 參數 | 意義 |
| --- | --- |
| `port 50000` | BS 的下行應用層輸入，形成 DL：BS → UE |
| `port 50002` | UE 的上行應用層輸入，形成 UL：UE → BS |
| `duration 30` | 持續送資料 30 秒；不是錄製 frame 數 |
| `interval 0.001` | 每 1 ms 嘗試送一個 UDP datagram |
| `payload-bytes 256` | 每個應用層 datagram 256 bytes |

若增加速率，先觀察 UDP queue、underflow 與 recorder drop；不要只縮短 interval。

### Terminal 5：即時監看三個核心 log

位置：專案根目錄。

```bash
tail -F \
  build-release/data/sim_record_run001/runtime_logs/channelsimulator.log \
  build-release/data/sim_record_run001/runtime_logs/bs.log \
  build-release/data/sim_record_run001/runtime_logs/ue.log
```

至少確認：

- ChannelSimulator 出現 `Shared memory ready`；
- UE 出現 `receiver state NORMAL`；
- 沒有連續的 `seq mismatch`、queue full、writer failure；
- 短暫 underflow 可能出現在啟停邊界，但量測期間若持續出現就不是成功 Run。

### 5.1 正常停止

Terminal 4 的兩個 sender 結束後：

1. Terminal 3 按一次 `Ctrl+C`，等待 UE 回到 shell；
2. Terminal 2 按一次 `Ctrl+C`，等待 BS 寫完 Dataset；
3. Terminal 1 按一次 `Ctrl+C`，停止 ChannelSimulator；
4. Terminal 5 按 `Ctrl+C`，停止 `tail`。

不要直接關閉 Terminal，也不要對 UE/BS 使用強制 kill；正常收尾才會把 Dataset status 改為
`complete` 並寫入 `recorder_stats.json`。

## 6. 檢查 Dataset 是否成功

Terminal 位置：專案根目錄。

```bash
jq '.status' \
  build-release/data/sim_record_run001/sim_record_run001_bs/dataset.json
jq '.status' \
  build-release/data/sim_record_run001/sim_record_run001_ue/dataset.json

jq . \
  build-release/data/sim_record_run001/sim_record_run001_bs/recorder_stats.json
jq . \
  build-release/data/sim_record_run001/sim_record_run001_ue/recorder_stats.json
```

兩端都必須滿足：

- `status` 是 `complete`；
- `frames_committed > 0`；
- `frames_dropped_queue_full == 0`；
- `writer_failures == 0`；
- `events_dropped_queue_full == 0`；
- `frames_not_submitted == 0`。

確認 role：

```bash
jq -r '.role' \
  build-release/data/sim_record_run001/sim_record_run001_bs/index.jsonl | sort -u
jq -r '.role' \
  build-release/data/sim_record_run001/sim_record_run001_ue/index.jsonl | sort -u
```

預期至少有：

```text
bs_downlink_tx
bs_uplink_rx
bs_monostatic_rx_ch0
ue_downlink_rx
ue_uplink_tx
ue_bistatic
```

## 7. 通訊效能分析

Terminal 位置：專案根目錄。

```bash
source .venv/bin/activate
python3 -B scripts/analyze_communication_recording.py \
  build-release/data/sim_record_run001
```

不提供路徑時，在有桌面環境的 Ubuntu 會開啟資料夾選擇視窗：

```bash
python3 -B scripts/analyze_communication_recording.py
```

分析期間會立即輸出進度、DL/UL 配對、BER、SER、EVM 與錯誤；每張星座圖產生後會立即
嘗試用桌面圖片檢視器開啟。SSH/headless 環境使用 `--no-open-plots`，圖仍會保存。

預設輸出：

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

配對優先順序是：

1. decoded `packet_sequence`；
2. 已驗證固定 offset 的 `radio_time_ns`；
3. 共同 `air_frame_seq`。

程式不會以資料夾第 N 個 TX 對第 N 個 RX。正常新 Run 的 DL、UL 都應 `matched > 0`，
預設配對比例至少 80%；`matched=0`、不完整 Dataset、drop、非有限指標或 artifact 不合理會
立即顯示錯誤並以非 0 exit code 結束。

`*_all_re.png` 包含 sync、pilot、guard、unused/zero RE，所以不會只有四群；判讀 QPSK payload
請看 `*_payload_only.png`。四群應對稱且集中，EVM dB 越負越好。

## 8. 感測效能分析

Terminal 位置：專案根目錄。

```bash
source .venv/bin/activate
python3 -B scripts/analyze_sensing_recording.py \
  build-release/data/sim_record_run001
```

預設輸出：

```text
analysis/sensing/
├── sensing_report.json
├── bs_sensing_report.json
├── ue_sensing_report.json
├── sensing_frame_metrics.csv
├── sensing_targets.csv
├── sensing_tracks.csv
└── rd_<dataset>_<role>_<frame>.png
```

分析器會：

- 由 `sensing_channel_post_mti` 精確重算 window、range IFFT、Doppler FFT；
- 保留 `sensing_channel_pre_mti`，供不同 MTI/演算法重新處理；
- 與錄製時 `rd_complex` 比較 complex correlation 與 scale-aligned NMSE；
- 對 bistatic 每批由 pre-MTI coherent LOS 自動估測實際 reference bin，不固定假設 bin 20；
- 使用 one-way equivalent bistatic range/velocity，monostatic 使用 round-trip factor；
- 執行 OS-CFAR、相對峰值門檻與 4×4 主瓣 NMS；
- 在模擬資料上計算 Pd、false detections、range/velocity RMSE；
- MTI 啟用時，把速度落在 DC bin 的靜態目標列為 `mti_suppressed_truth_targets`，不冒充漏檢；
- 發現 runtime/offline 不一致、缺 batch、過多假警報或低 Pd 時立即報錯。

RD 圖座標固定為：

- X 軸：Doppler／radial velocity；
- Y 軸：Range。

模擬新 Run 的 `runtime_offline_correlation` 應接近 1；上一輪三場景實測均大於
0.999999999999。舊 Dataset 若沒有 post-MTI artifact，仍可從 pre-MTI 重算，但無法宣稱與錄影
開始前已存在的 MTI state 精確一致，報告會標示 warning。

預設最多產生 20 張 RD 圖。自動化或 SSH 可用：

```bash
python3 -B scripts/analyze_sensing_recording.py \
  build-release/data/sim_record_run001 \
  --no-open-plots --max-plots 20
```

## 9. Replay 怎樣算正確

### 9.1 通訊 IQ Replay

Terminal 位置：專案根目錄。

```bash
python3 -B scripts/replay_dataset.py \
  build-release/data/sim_record_run001/sim_record_run001_ue \
  --node-id ue0 \
  --role ue_downlink_rx \
  --mode iq \
  --compare-recorded-grid
```

成功條件：

- `dataset_status: complete`；
- `frames > 0`；
- `recorded_grid_comparisons == frames`；
- `recorded_grid_allclose: true`；
- `max_abs_error`、`max_rms_error` 在容差內；
- 程式 exit code 是 0。

Grid mode：

```bash
python3 -B scripts/replay_dataset.py \
  build-release/data/sim_record_run001/sim_record_run001_ue \
  --node-id ue0 \
  --role ue_downlink_rx \
  --mode grid
```

Grid mode 從已錄製 grid 開始，沒有第二份 grid 可比，因此
`recorded_grid_comparisons: 0`、`recorded_grid_allclose: null` 是正常的。

### 9.2 感測 Replay

感測分析程式本身就是全批次 Replay。精確成功條件是：

- `failed_batches == 0`；
- `runtime_rd_available == true`；
- `exact_replay_input == true`；
- `runtime_offline_correlation >= 0.999`；
- `runtime_offline_nmse` 接近 0；
- 模擬 ground truth 的 range/velocity 與 detections 在解析度允許範圍內。

## 10. 多啟動場景防回歸

專案提供自動矩陣，會實際啟動 ChannelSimulator、BS、UE、DL/UL sender，測試 BS 早開、UE
早開、不同 SNR/CFO/目標距離，再檢查四份報告：

```bash
bash offline/tests/run_record_analysis_matrix.bash \
  ./build-release \
  /tmp/openisac-record-analysis-matrix
```

輸出目錄必須不存在。成功時最後會顯示：

```text
matrix_passed=/tmp/openisac-record-analysis-matrix
```

若只要對既有多個 Run 重做分析：

```bash
python3 -B scripts/verify_analysis_scenarios.py \
  build-release/data/sim_record_run001 \
  build-release/data/sim_record_run002 \
  build-release/data/sim_record_run003
```

## 11. 實體 USRP

Recorder、DatasetLoader、兩支分析程式與 Replay 都可沿用；差別在 radio YAML 與硬體同步。
實體模式不啟動 ChannelSimulator。

### 11.1 前置檢查

```bash
uhd_find_devices
uhd_usrp_probe
```

RF 安全：

- 同軸測試必須使用足夠衰減器；
- TX 不可無衰減直接接 RX；
- 從低 TX gain 開始；
- OTA 先確認頻段、法規、天線與功率限制。

### 11.2 Clock、時間與校正

跨裝置配對與 bistatic 量測需要可信的共同時間基準。依硬體使用 10 MHz + PPS、GPSDO 或
其他支援的同步架構；兩台裝置都設定 `internal` 不代表時間已對齊。

必須確認：

- BS/UE sample rate、FFT、CP、center frequency 一致；
- TDD/FDD 與 uplink window 一致；
- clock/time source 與實際接線一致；
- 多通道 mapping、gain、delay、phase calibration 完成；
- monostatic 用 round-trip range；bistatic 報告的是相對 coherent LOS 的 excess path range。

### 11.3 實體錄製順序

1. 由 `config/BS_X310.yaml`、`UE_X310.yaml` 或相應硬體範本建立 BS/UE YAML。
2. 保留硬體欄位，把 recorder 設成 `isac_full + first_payload + start_frame: 0`。
3. 執行第 4.2 節 preflight。
4. 啟動 BS、UE並等待 UE `receiver state NORMAL`。
5. 同時送 DL/UL payload，第一個 payload 自動開始錄製。
6. 正常停止 UE、BS並檢查 status/stats。
7. 對共同實驗父資料夾執行通訊與感測分析。

沒有模擬 target ground truth 的 USRP Run，Pd/RMSE 會明確標為 unavailable；必須另做標註場景
或空場/目標真值實驗，不能以 CFAR hit 數冒充 Pd。

## 12. 保留資料供診斷

請保留完整實驗父資料夾，至少包含：

```text
sim_record_run001/
├── runtime_logs/
├── sim_record_run001_bs/
├── sim_record_run001_ue/
└── analysis/
    ├── communication/
    └── sensing/
```

若要請人遠端分析，提供絕對路徑、問題發生時間、方向、預期結果及實際結果。只貼最後三行
無法判斷 sync reset、underflow、matched、CFAR 與 recorder 狀態。

## 13. 整體成功定義

一次 Run 必須同時滿足：

1. 模擬時 ChannelSimulator Ready；實體時 USRP 與 clock/time source 正常。
2. UE 到達 `receiver state NORMAL` 後才開始 DL/UL payload。
3. BS/UE Dataset status 都是 `complete`。
4. DL、UL、monostatic、bistatic 都有 committed frame/batch。
5. recorder drop、writer failure、not-submitted 都是 0。
6. 通訊 DL/UL 都 `matched > 0` 且配對比例達門檻。
7. 通訊與感測分析都是 `health_ok: true` 且 exit code 0。
8. IQ Replay `recorded_grid_allclose: true`。
9. 新感測 Dataset 的 runtime/offline RD correlation 至少 0.999。
10. 模擬 ground truth 的可偵測移動目標 Pd、false detections、RMSE 合理。
11. 四份端點報告與所有設定快照、runtime logs 都已保存。

常見現象與處理方式請看 [OpenISAC 常見問題與解決方法](Common_Issues_And_Solutions_zh-TW.md)。

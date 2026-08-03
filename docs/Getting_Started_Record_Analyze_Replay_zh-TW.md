# OpenISAC Offline 從零開始：安裝、錄製、分析與 Replay

本文件是一條可直接照做的端到端路徑，涵蓋目前 repository 的 Dataset recorder、
通訊／感測分析與 Replay：

```text
安裝與 CMake
    -> ChannelSimulator 基線驗證
    -> 實體 USRP 設定與校正
    -> 通訊 Run / 感測 Run
    -> Dataset 驗證
    -> 通訊與感測效能分析
    -> IQ / Grid Replay 與感測重處理
```

所有 Linux 命令都從 Ubuntu 的 repository root 執行；範例路徑是：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline
export OPENISAC_ROOT="$PWD"
```

請依自己的實際路徑修改。OpenISAC 的 BS／UE 是 Ubuntu 程式；Windows 可用來
編輯、保存與檢視文件，但完整 radio build、ChannelSimulator 與 USRP 執行應在
Ubuntu 上完成。

## 1. 先理解系統的四種資料流

| 資料流 | 程式／role | 主要用途 |
|---|---|---|
| 下行通訊 | `BS -> UE`；`bs_downlink_tx`、`ue_downlink_rx` | payload、BER／BLER、SER、EVM、Replay |
| 上行通訊 | `UE -> BS`；`ue_uplink_tx`、`bs_uplink_rx` | TDD／FDD 上行與 Replay |
| 單站感測 | BS TX 與 BS sensing RX；`bs_monostatic_rx_ch<N>` | 距離－都卜勒、靜態雜波、目標偵測 |
| 雙站感測 | BS TX 與 UE RX；`ue_bistatic` | 雙站距離－都卜勒與目標偵測 |

Recorder 一次只能選一個 capture profile。正式量測建議拆成兩次：

1. **通訊 Run**：BS、UE 都使用 `communication_full`。
2. **感測 Run**：BS、UE 都使用 `sensing_paired` 或 `sensing_full`。

兩次 Run 可以使用相同的 RF、OFDM、天線與場景設定，但 `dataset_id` 必須不同。
`communication_full` 不會同時保存完整 sensing batch；`sensing_paired`／
`sensing_full` 也不會同時保存完整通訊 bits／LLR。不要把單一 Run 誤認為已經
取得兩類完整 ground truth。

## 2. Ubuntu 從零安裝

### 2.1 安裝系統套件

以下以 Ubuntu 24.04 為基準：

```bash
sudo apt update
sudo apt install -y \
  build-essential ca-certificates cmake git pkg-config \
  python3 python3-venv python3-pip jq \
  libboost-dev libfftw3-dev libuhd-dev uhd-host \
  libyaml-cpp-dev nlohmann-json3-dev \
  libzmq3-dev cppzmq-dev

sudo uhd_images_downloader
```

GCC 的 OpenMP runtime 會隨工具鏈提供。如果 CMake 顯示找不到 OpenMP，補裝：

```bash
sudo apt install -y libomp-dev
```

### 2.2 取得 repository

若尚未下載：

```bash
git clone https://github.com/jonas21153126ee14/OpenISAC_Offline.git
cd OpenISAC_Offline
git submodule update --init --recursive
```

若已經有 repository，先確認正在使用預期的 commit：

```bash
git status --short
git log -1 --oneline
```

### 2.3 建立 Python 虛擬環境

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

之後每次開新 terminal，都先回 repository root 並執行：

```bash
source .venv/bin/activate
```

### 2.4 安裝 AFF3CT

目前 repository 的 Docker build 固定使用 AFF3CT `v4.1.2`。建議本機使用相同版本：

```bash
git clone --branch v4.1.2 --depth 1 \
  https://github.com/aff3ct/aff3ct.git /tmp/aff3ct
git -C /tmp/aff3ct submodule update --init --recursive

cmake -S /tmp/aff3ct -B /tmp/aff3ct/build \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CXX_COMPILER=g++ \
  -DCMAKE_CXX_FLAGS="-funroll-loops -faligned-new" \
  -DCMAKE_INSTALL_PREFIX=/opt/aff3ct \
  -DAFF3CT_COMPILE_EXE=OFF \
  -DAFF3CT_COMPILE_SHARED_LIB=ON \
  -DSPU_STACKTRACE=OFF \
  -DSPU_STACKTRACE_SEGFAULT=OFF

cmake --build /tmp/aff3ct/build --parallel
sudo cmake --install /tmp/aff3ct/build
sudo ldconfig
```

### 2.5 CMake、編譯與測試

使用獨立的 Release build directory：

```bash
cmake -S . -B build-release \
  -DCMAKE_BUILD_TYPE=Release \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DAFF3CT_ROOT=/opt/aff3ct

cmake --build build-release --parallel
ctest --test-dir build-release --output-on-failure
```

成功定義：

- CMake configure、build 的 exit code 都是 `0`。
- `build-release/BS`、`build-release/UE`、`build-release/ChannelSimulator` 存在。
- CTest 最後是 `100% tests passed`；測試總數可能隨後續 Phase 增加，不應只比對
  一個固定數字。

也可以直接跑全部 Python contract：

```bash
python3 -B -m unittest discover \
  -s offline/tests \
  -p 'test_*.py'
```

## 3. 手動啟動 ChannelSimulator、BS 與 UE

這一節不使用任何 Phase 測試腳本，而是說明日常實驗如何人工啟動、送入 payload、
等待同步、正常停止並取得可分析的 Dataset。人工啟動沒有固定的 8 秒倒數，因此
較慢的 VMware 不會在 UE 尚未完成初始化與同步時就被提前停止。

### 3.1 選擇設定檔

只做下行通訊或一般感測時：

```bash
cp config/BS_Sim.yaml build-release/BS.yaml
cp config/UE_Sim.yaml build-release/UE.yaml
```

需要同時使用下行與 TDD／FDD 上行時：

```bash
cp config/BS_Sim_Duplex.yaml build-release/BS.yaml
cp config/UE_Sim_Duplex.yaml build-release/UE.yaml
```

目前的 `BS_Sim_Duplex.yaml`／`UE_Sim_Duplex.yaml` 適合手動記錄雙向通訊。兩份
YAML 必須符合：

```yaml
radio:
  radio_backend: sim

simulation:
  session: oisac_manual_tdd_001  # BS、UE 必須完全相同
  pacing_enabled: true
```

第一次建立乾淨 baseline 時，建議把 BS 的 CFO 設為 0，並關閉 UE predictive
delay：

```yaml
# BS.yaml
simulation:
  cfo_hz: 0.0
```

```yaml
# UE.yaml
sync_tracking:
  predictive_delay: false
```

只量通訊時可關閉 sensing，減少 VMware CPU 負載。BS 設
`simulation.enable_sensing_rx: false`、`sensing.rx_channel_count: 0`；UE 設
`sensing.bi_enabled: false`，並關閉兩端 sensing ZMQ output。需要感測 Dataset 時
再重新啟用，不要同時為了看 viewer 而讓不必要的 pipeline 佔用 CPU。

為了知道 UE 何時完成同步與開始上行，在 UE YAML 開啟兩個 info module：

```yaml
logging:
  default_level: warn
  timestamps: true
  force_error: true
  modules: {sync: info, ul_tx: info}
```

### 3.2 設定 recorder

`BS_Sim.yaml`／`UE_Sim.yaml` 已有 `offline_recorder`，直接修改既有區塊，不要再
新增第二個同名 YAML key。Duplex 範本目前沒有 recorder，才需要在檔尾加入。

BS 通訊 recorder：

```yaml
offline_recorder:
  enable: true
  output_dir: ./data
  dataset_id: openisac_bs_sim
  node_id: bs0
  profile: communication_full
  queue_capacity_frames: 128
  start_frame: 1000
  max_frames: 100
  frame_stride: 10
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

UE 通訊 recorder：

```yaml
offline_recorder:
  enable: true
  output_dir: ./data
  dataset_id: openisac_ue_sim
  node_id: ue0
  profile: communication_full
  queue_capacity_frames: 128
  start_frame: 1000
  max_frames: 100
  frame_stride: 10
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

`./data` 必須存在且目前使用者可寫入：

```bash
sudo mkdir -p ./data
sudo chown "$USER":"$USER" ./data
```

每次實驗都換新的 `output_dir` 或 `dataset_id`，例如將 `_001` 改成 `_002`。
Recorder 不會覆寫已存在的 session。

若要錄感測資料，把兩端 profile 改為 `sensing_paired` 或 `sensing_full`，並重新
啟用 BS sensing RX／UE bistatic sensing。感測與完整通訊資料應分成不同 Run，
不可期待單一 profile 同時取得兩類完整 artifacts。

### 3.3 四個或五個 terminal 的啟動順序

**Terminal 1：先啟動通道模擬器**

```bash
./ChannelSimulator BS.yaml
```

看到 shared-memory session 建立完成後保持執行。

**Terminal 2：啟動 BS**

```bash
./BS
```

確認 BS 沒有 `[ERROR]`，並確認 UDP `50000` 已經綁定：

```bash
ss -H -lun | grep ':50000 '
```

**Terminal 3：立刻持續送下行 payload 到 BS**

```bash
python3 -B "../offline/tests/send_udp_payloads.py" \
  --host 127.0.0.1 \
  --port 50000 \
  --duration 120 \
  --interval 0.005 \
  --payload-bytes 256
```

BS 的 source frame counter 會在 UE 初始化期間繼續前進，因此不能等 UE 同步後才
送下行 payload；否則 BS 可能已經用 idle frames 耗完 `max_frames`。下行
`communication_full` 要有這個 sender，BS frame 才會包含 `tx_payload`、
`tx_bits`、`tx_coded_bits` 與 `tx_qpsk_indices`。

先用 256-byte payload 與 5 ms 間隔。這是針對一般 VMware CPU 的保守起點；
不要一開始就使用 1024 bytes／1 ms。後者會大幅增加每秒 LDPC block 數，可能讓
BS 的 encoder 來不及消化而出現：

```text
UDP recv intermediate buffer full, dropping packet
```

若仍看到此警告，先把 `--interval` 增加成 `0.010`，而不是增加 recorder queue；
這個警告屬於通訊 payload pipeline，與 `offline_recorder.queue_capacity_frames`
是兩個不同的 queue。

**Terminal 4：啟動 UE**

```bash
./UE
```

不要立刻開始計時或停止程序。先等待 UE log 出現：

```text
Sync found at pos: ...
```

使用 duplex uplink 時，還要等：

```text
[UL-TX] enabled uplink waveform transmission
```

這代表 UE 已完成下行 alignment 並進入 NORMAL 狀態。Uplink recorder 只有在
waveform enabled 後才會開始考慮 `ue_uplink_tx` frame；在此之前即使向 port
`50002` 傳了很多 UDP packet，仍可能只有 buffer-full warning 而沒有 committed
frame。

**Terminal 5：需要上行時，送 payload 到 UE port 50002**

先確認 port 已綁定：

```bash
ss -H -lun | grep ':50002 '
```

再執行：

```bash
python3 -B "../offline/tests/send_udp_payloads.py" \
  --host 127.0.0.1 \
  --port 50002 \
  --duration 120 \
  --interval 0.005 \
  --payload-bytes 256
```

上行 TDD window 比完整下行 frame 小，先用 256-byte payload 與 5 ms 間隔，
避免 sender 在 UE 尚未消化前把 intermediate buffer 塞滿。若只量下行，不需要
Terminal 5；若只要求有效 uplink ground truth，Terminal 3 可省略，但 BS 必須
持續送出下行 waveform 讓 UE 保持同步。

### 3.4 正常停止與確認資料真的有效

不要依照固定秒數停止。先等 recorder 收到足夠資料；可在另一個 terminal 觀察：

```bash
watch -n 1 'wc -l \
  ./data/openisac_bs_sim/index.jsonl \
  ./data/openisac_ue_sim/index.jsonl'
```

核心程式請直接在前景執行。不要用 `./BS 2>&1 | tee manual_bs.log` 這類
pipeline：按 `Ctrl+C` 時 `tee` 也會收到 SIGINT；若 BS／UE 的清理執行緒之後仍
寫入 log，broken pipe 可能使程序在 recorder 封存前中止。若需要保留 log，使用
直接重新導向，並從另一個 terminal 觀看：

```bash
# 執行程式的 terminal（程式仍是前景程序）
./BS >manual_bs.log 2>&1

# 另一個 terminal
cd ~/workarea/OpenISAC_Offline/build-release
tail -F manual_bs.log
```

UE 與 ChannelSimulator 也使用相同方式。停止時要在「執行程式」的 terminal 按
`Ctrl+C`；`tail -F` terminal 只負責觀看 log。

到達預期筆數後：

1. 停止 UDP sender。
2. 在 UE terminal 按一次 `Ctrl+C`，不要關閉 terminal，等待 shell prompt 回來。
3. 確認 UE 的 `dataset.json` 是 `complete`，且已有 `recorder_stats.json`。
4. 在 BS terminal 按一次 `Ctrl+C`，等待 shell prompt 回來，再確認相同兩項。
5. 最後才對 ChannelSimulator 使用 `Ctrl+C`。
6. 不要使用 `kill -9`，也不要在收尾期間直接關閉 terminal／VM。

確認 lifecycle、role 與 artifacts：

```bash
jq '.status' \
  ./data/openisac_bs_sim/dataset.json
jq '.status' \
  ./data/openisac_ue_sim/dataset.json

jq . \
  ./data/openisac_bs_sim/recorder_stats.json
jq . \
  ./data/openisac_ue_sim/recorder_stats.json

jq -r '.role' \
  ./data/openisac_bs_sim/index.jsonl | sort -u
jq -r '.role' \
  ./data/openisac_ue_sim/index.jsonl | sort -u
```

最後兩個 `jq` 只用來快速觀看 role；權威資料仍是每行 JSON 的完整 `role` 與
`artifacts`。也可以直接使用第 8.2 節的 `DatasetLoader` 列出 roles。

有效通訊資料至少要看到相應的 TX／RX role，而且 payload frame 必須包含：

```text
TX: tx_payload, tx_bits, tx_coded_bits, tx_qpsk_indices,
    tx_symbol_grid, tx_resource_type, tx_raw_iq
RX: rx_raw_iq, rx_symbol_grid, rx_equalized_grid,
    channel_est, channel_anchor_symbols, llr 或 llr_i16
```

`dataset.json.status == "complete"` 只表示程序正常收尾；即使 0 frame 也可能是
`complete`。必須同時確認 `frames_committed > 0`、role 正確、必要 artifacts
存在，以及所有 drop／failure counter 為 0。通訊 payload pipeline 的丟包不在
`recorder_stats.json` 內，因此也要確認 BS／UE log 沒有持續出現
`UDP recv intermediate buffer full` 或 socket overflow。

若程序已不存在，但 `dataset.json.status` 仍是 `recording`，該 session 沒有完成
lifecycle 封存。即使 `index.jsonl` 中已有 `status: complete` 的個別 frame，也只能
視為可供除錯或搶救的 committed frame，不能把整個 session 當成正式成功資料集。
不要手動把 manifest 改成 `complete`，因為缺少 `recording_stopped` 與
`recorder_stats.json`，也無法證明 recorder queue 已完全排空。請保留舊目錄供追查，
改用新的 `dataset_id` 重新量測。

### 3.5 如何選 recorder 的四個數值

先用 YAML 算一個完整 OFDM frame 的時間：

```text
frame_time_s = num_symbols * (fft_size + cp_length) / sample_rate
```

目前常見設定 `100 × (1024 + 128) / 50e6`：

```text
frame_time = 2.304 ms
frame_rate = 434.03 frames/s
```

四個 recorder 參數的意義：

| 參數 | 真正用途 | 不應如何使用 |
|---|---|---|
| `queue_capacity_frames` | 吸收 writer 暫時變慢的 burst | 不能補救長期磁碟吞吐量不足 |
| `start_frame` | role 開始產生 frame 後的暖機 frame 數 | 不是從 shell 啟動那一刻起算的秒數 |
| `max_frames` | 每個 capture source／role 最多選取的筆數；`0` 是無限 | 正式實驗不要輕易用 `0` |
| `frame_stride` | 每 N 個 eligible frame 選一個 | 太大會失去短暫事件與時間連續性 |

在 50 Msps、上述 OFDM 設定下：

| `frame_stride` | 約略記錄率 | 每筆間隔 |
|---:|---:|---:|
| 1 | 434 筆／秒 | 2.304 ms |
| 10 | 43.4 筆／秒 | 23.04 ms |
| 50 | 8.68 筆／秒 | 115.2 ms |
| 100 | 4.34 筆／秒 | 230.4 ms |

`start_frame` 可依暖機秒數計算：

```text
start_frame = ceil(warmup_seconds / frame_time_s)
```

50 Msps 範例：

| 暖機需求 | `start_frame` |
|---:|---:|
| 約 1.15 秒 | 500 |
| 約 2.30 秒 | 1000 |
| 約 4.61 秒 | 2000 |

對 UE uplink 而言，frame 計數要等下行 alignment 完成、uplink waveform enabled
後才會開始；因此 `start_frame` 不能取代「等待 UE 同步」這個人工步驟。

指定量測時間時：

```text
max_frames = ceil(measurement_seconds / (frame_time_s * frame_stride))
```

例如記錄約 60 秒、`frame_stride: 100`：

```text
max_frames = ceil(60 / (0.002304 * 100)) = 261
```

實用起始設定：

| 情境 | queue | start | max | stride | 說明 |
|---|---:|---:|---:|---:|---|
| 第一次人工 VMware capture | 64 | 1000 | 50 | 10 | 約 1.15 秒資料，容易確認 artifacts |
| VMware 短期通訊量測 | 128 | 1500 | 500 | 10 | 約 11.5 秒資料，先確認磁碟空間 |
| 60 秒趨勢觀察 | 128 | 2000 | 300 | 100 | 約 69 秒、約 4.34 筆／秒 |
| 連續短暫事件／Replay | 256 | 2000 | 500 | 1 | 約 1.15 秒連續資料，只建議快速 NVMe |

`communication_full` 的 RX frame 常包含 raw IQ、pre／post-EQ grid、channel 與
LLR，一筆可能是數 MB。`queue_capacity_frames: 256` 可能使用數百 MB 甚至超過
1 GB RAM，因此 queue 不是越大越好。

先做 50～100 筆 pilot Run，再由實際 stats 決定：

```text
average_frame_bytes = bytes_written / frames_committed
selected_interval_ms = frame_time_ms * frame_stride
queue_memory ≈ average_frame_bytes * queue_capacity_frames
```

判讀原則：

- `frames_dropped_queue_full == 0`、`writer_failures == 0`。
- `max_queue_depth` 最好長期低於 capacity 的 25～50%。
- `average_write_latency_ms` 應明顯小於 `selected_interval_ms`。
- 若 writer 長期比 selected interval 慢，先提高 `frame_stride` 或減少 artifacts；
  只提高 queue 最後仍會塞滿。
- 通訊短封包／Replay 重視連續 frame，可用 stride 1，但限制 `max_frames`。
- 長時間通訊趨勢可用 stride 10～100。
- 感測微都卜勒或快速目標不能隨意用大 stride；先由目標時間尺度決定 cadence，
  再估算磁碟需求。

## 4. 實體 USRP 的硬體與安全

### 4.1 支援的基本拓撲

Repository 提供 X310 與 B210 範本；其他 UHD 支援的 USRP 可由最接近的範本修改。

| 拓撲 | 優點 | 注意事項 |
|---|---|---|
| 一台 Ubuntu 主機、兩台 USRP | 最容易跑自動 BER／BLER／EVM sweep | 兩台 device args、CPU cores 必須不同 |
| BS、UE 各一台 Ubuntu 主機與一台 USRP | 最接近分散式 OTA 實驗 | 需複製兩份 Dataset 到同一分析主機；跨 node matching 更重要 |
| 一台雙通道 USRP 做 BS 單站感測 | TX ch0、sensing RX ch1 | 需要隔離、耦合器或分離天線，避免 RX 飽和 |

### 4.2 RF 安全

- 第一次測試優先使用屏蔽箱或同軸線，TX 到 RX 之間加入 **30～60 dB 衰減**，
  並從最低 TX／RX gain 開始。
- 不要把 TX port 無衰減直接接到 RX port，否則可能損壞前端。
- OTA 實驗必須使用所在地允許的頻段、功率與場地。
- 改 gain 前先確認 RX 沒有 clipping、overflow 或長時間飽和。

### 4.3 UHD 探測

X310：

```bash
uhd_find_devices
uhd_usrp_probe --args "addr=192.168.40.2"
ping -c 3 192.168.40.2
```

B210：

```bash
uhd_find_devices
uhd_usrp_probe --args "type=b200"
```

成功定義是 UHD 能列出正確 serial／product、probe 完成且沒有 firmware／FPGA
image mismatch。X310 的 `addr=` 必須是該主機實際能到達的 radio IP；不要直接
照抄範本的 `192.168.40.2`。兩台 X310 在同一主機時必須使用不同 IP。

### 4.4 Clock 與跨裝置同步

X310／B210 範本可能預設 `external` clock。只有真的把 10 MHz reference 接到
radio，並確認硬體 reference lock 時，才能保留 `external`。

建議的正式量測配置：

- BS、UE 共用 10 MHz reference，降低 CFO 與長時間漂移。
- 需要跨裝置 radio timestamp 時，再共用 PPS 並選擇正確 time source。
- BS、UE 的 sample rate、center frequency、FFT、CP、pilot、ZC root 與
  mid-frame pilot seed 必須一致。

若目前沒有外部 reference，先改為 internal，讓基本鏈路能啟動：

```yaml
# BS YAML
clock_time:
  clock_source: internal
  time_source: internal
```

```yaml
# UE_X310.yaml / UE_B210.yaml 的 usrp_device 區塊
usrp_device:
  device_args: "填入實際裝置參數"
  clock_source: internal
```

沒有 shared reference 仍可用 UE 的 `software_sync: true` 做基本 OTA，但 CFO／SRO
與跨 node timestamp matching 的不確定性會較高。此時不可直接用 BS、UE 的
`radio_time_ns` 當作同一時間軸，也不可假設兩邊 `local_capture_index` 相等。

## 5. 建立實體 USRP 設定

### 5.1 選擇範本

```bash
# X310
cp config/BS_X310.yaml build-release/BS.yaml
cp config/UE_X310.yaml build-release/UE.yaml

# 或 B210
cp config/BS_B210.yaml build-release/BS.yaml
cp config/UE_B210.yaml build-release/UE.yaml
```

使用 duplex 上行時，改用 `*_Duplex.yaml`。每個 BS／UE 執行檔只讀取其**目前
工作目錄**中的 `BS.yaml`／`UE.yaml`；因此必須從 `build-release` 啟動，或在
另一個 run directory 同時放入執行檔與兩份 YAML。

若 BS、UE 位於兩台主機，兩台主機的執行目錄都應保存最終的 `BS.yaml` 和
`UE.yaml`，讓 `yaml_snapshots: [BS.yaml, UE.yaml]` 能把完整實驗設定寫進 Dataset。

### 5.2 必查 YAML 欄位

| 欄位 | 檢查方式 |
|---|---|
| `usrp_device.device_args` | radio IP／serial、master clock 與 frame buffer 正確 |
| `rf_sampling.sample_rate`／`bandwidth` | BS、UE 相同，且主機／連線吞吐量可承受 |
| `downlink.center_freq` 或 `rf_sampling.center_freq` | 兩端一致且頻段合法 |
| TX／RX channel 與 antenna | 對應實際接線，不可把 sensing RX 指到不存在的 channel |
| `clock_source`／`time_source` | 與實際 10 MHz／PPS 接線一致 |
| OFDM／pilot／ZC 參數 | BS、UE 完全一致 |
| CPU core list | `lscpu -e` 中存在且不互相衝突；先除錯可設 `-1` 取消綁核 |
| network ports | 同一主機上的 BS、UE、viewer 不衝突 |

在大頻寬前先以 50 Msps 或更低、低 gain、少量 frame 驗證。正常運行期間持續的
`O`／overflow、`U`／underflow 或 `TX Underflow` 不是合格結果；只在 `Ctrl+C`
收尾瞬間出現一次 underflow 通常不影響已提交 frame。

## 6. 實體 USRP：通訊 Run

### 6.1 加入 recorder

在 BS 的 `BS.yaml` 最後加入：

```yaml
offline_recorder:
  enable: true
  output_dir: /data/openisac/comm_20260802_001
  dataset_id: comm_bs_20260802_001
  node_id: bs0
  profile: communication_full
  queue_capacity_frames: 128
  start_frame: 1500
  max_frames: 500
  frame_stride: 10
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

在 UE 的 `UE.yaml` 最後加入：

```yaml
offline_recorder:
  enable: true
  output_dir: /data/openisac/comm_20260802_001
  dataset_id: comm_ue_20260802_001
  node_id: ue0
  profile: communication_full
  queue_capacity_frames: 128
  start_frame: 1500
  max_frames: 500
  frame_stride: 10
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

注意：

- `output_dir` 是父目錄，真正 Dataset root 是
  `output_dir/dataset_id`。
- 每次重跑都要換新的 `dataset_id`；recorder 會拒絕覆寫舊 session。
- 這組數值在 50 Msps、100 個 OFDM symbols 時，約有 3.46 秒暖機，之後記錄
  約 11.52 秒、每 23.04 ms 一筆。它是短期實機量測起點，不是所有硬體的固定值；
  應依第 3.5 節公式及 pilot Run stats 調整。
- `communication_full` 只會保存已存在的 payload。BS 若沒有收到 UDP payload，
  只會有 TX IQ／grid，而沒有 `tx_bits`、`tx_coded_bits`、`tx_payload` 與
  `tx_qpsk_indices`，嚴格 validator 會失敗。

### 6.2 啟動順序

每台主機先設定 LDPC asset 路徑：

```bash
export OPENISAC_ASSET_DIR=/home/jasmine/workarea/OpenISAC_Offline
cd /home/jasmine/workarea/OpenISAC_Offline/build-release
```

1. UE 主機先啟動：

   ```bash
   ./UE
   ```

2. BS 主機啟動：

   ```bash
   ./BS
   ```

3. 等 BS 綁定 UDP port `50000`、UE 已顯示穩定 sync 後，在 traffic generator
   持續送 payload。若 sender
   和 BS 在同一台主機：

   ```bash
   python3 -B "$OPENISAC_ASSET_DIR/offline/tests/send_udp_payloads.py" \
     --host 127.0.0.1 \
     --port 50000 \
     --duration 120 \
     --interval 0.001 \
     --payload-bytes 1024
   ```

   sender 在別台主機時，把 `--host` 改成 BS 主機 IP，並確認防火牆允許 UDP。

4. 使用第 3.4 節的 `watch ... wc -l` 觀察 index；收滿預定資料後停止 sender，
   對 BS、UE 使用 `Ctrl+C`，讓 recorder 排空 queue 並完成 manifest。不要使用
   `kill -9`。

### 6.3 確認通訊 Dataset

把 BS、UE Dataset 複製到同一分析主機後，依第 8.1 節檢查 manifest／stats，
再用第 8.2 節 `DatasetLoader` 列出 roles、frame 數與 artifacts。至少應符合：

- `status: complete` 且 `frames_committed > 0`。
- 下行至少有 `bs_downlink_tx`、`ue_downlink_rx`；使用 duplex 時另有
  `ue_uplink_tx`、`bs_uplink_rx`。
- TX payload frame 具有 ground-truth bits／QPSK artifacts。
- RX frame 具有 raw IQ、pre／post-EQ grid、channel 與 LLR。
- queue drop、writer failure、unsubmitted frame 都是 0。

## 7. 實體 USRP：感測 Run

### 7.1 先確認 sensing path

單站 BS 至少需要：

```yaml
sensing:
  rx_channel_count: 1
  rx_channels:
    - usrp_channel: 1
      rx_gain: 低增益起步
      alignment: 依實機校正
      rx_antenna: RX2
      enable_system_delay_estimation: false
```

雙站 UE 至少需要：

```yaml
sensing:
  bi_enabled: true
```

範本中的 `alignment` 是示例，不是所有線材、daughterboard、sample rate 都通用。
正式測距前應用固定線路或已知距離的強反射體校正 system delay／range offset，
並將校正方法、線材、衰減器與場景 ground truth 一起保存。

### 7.2 感測 recorder

建立新的 BS／UE YAML，將兩端 recorder 改成：

```yaml
offline_recorder:
  enable: true
  output_dir: /data/openisac/sensing_20260802_001
  dataset_id: sensing_bs_20260802_001   # UE 改成 sensing_ue_20260802_001
  node_id: bs0                          # UE 改成 ue0
  profile: sensing_full
  queue_capacity_frames: 128
  start_frame: 1000
  max_frames: 100
  frame_stride: 1
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

這組設定保留約 2.30 秒暖機與約 0.23 秒連續 eligible records，適合先檢查快速
感測事件與 RD 重處理。若要記錄較長時間，不要只增加 `max_frames`；先依目標動態
決定可接受 cadence，再用第 3.5 節公式選擇 stride 與 max。

`sensing_paired` 保存 TX／RX pairing 與 pre-MTI channel，足以重新計算 RD；
`sensing_full` 另外要求保存可用的 runtime RD artifacts，較適合比較「runtime
結果」與「離線重算結果」，但磁碟用量更高。

啟動順序是 UE、BS。感測不依賴 application UDP payload；BS 的已知 TX grid
仍可作 channel estimate。收滿後對 BS、UE 使用 `Ctrl+C` 正常停止。

### 7.3 確認感測 Dataset

使用第 8.2 節 `DatasetLoader` 列出 frame。每個 Dataset 至少要有一筆
`record_kind: paired_radio_frame` 與一筆 `record_kind: sensing_batch`；batch 必須
包含 `sensing_channel_pre_mti`，而 paired record 必須包含相應的 TX／RX IQ 或
grid。接著直接用第 10.1 節重算 RD，確認 shape 合理且沒有 NaN／Inf。

`scripts/plot_sensing_fast.py` 與 `scripts/plot_bi_sensing_fast.py` 是讀 ZMQ 的
**即時 viewer**，不會讀離線 Dataset。BS／UE 正在前景執行時，要在另一個
terminal 啟動 viewer；sensing disabled 或程序已停止時沒有畫面是正常的。

## 8. Dataset 完整性與基本讀取

### 8.1 每次 Run 都要檢查

```bash
jq '.status, .dataset_id, .nodes' /path/to/dataset/dataset.json
jq . /path/to/dataset/recorder_stats.json
find /path/to/dataset -name '*.partial.*' -print
```

嚴格成功定義：

```text
dataset.json.status == "complete"
frames_selected == frames_accepted == frames_committed
frames_not_submitted == 0
frames_dropped_queue_full == 0
writer_failures == 0
events_dropped_queue_full == 0
沒有 .partial.* 目錄
```

`complete_with_drops` 的已提交 frame 仍可分析，但不符合正式 acceptance；先檢查
磁碟速度、CPU、queue capacity、frame_stride 與 `events.jsonl`。

### 8.2 使用 DatasetLoader

```bash
python3 - /path/to/dataset <<'PY'
from pathlib import Path
import sys
from offline import DatasetLoader

root = Path(sys.argv[1])
loader = DatasetLoader(root)
report = loader.validate()

print("status:", loader.manifest["status"])
print("nodes:", loader.list_nodes())
print("roles:", loader.list_roles())
print("frames:", len(loader.list_frames()))
print("gaps:", loader.list_gaps())
print("warnings:", [x.message for x in report.warnings])

for frame in loader.list_frames()[:3]:
    print(frame.identity, sorted(frame.metadata["artifacts"]))
PY
```

常用 API：

- `list_frames(node_id=..., role=...)`：依 role-local capture index 排序。
- `frame.load_iq("rx_raw_iq", required=True)`：lazy-load little-endian complex64 IQ。
- `frame.load_npy("rx_symbol_grid", required=True)`：讀取 NPY artifact。
- `frame.load_bytes("tx_bits", required=True)`：讀取 bits／payload。
- `frame.metadata`：權威的 OFDM、RF、identity、provenance、receiver 與 sensing 設定。

不可用下式跨 BS／UE join：

```text
bs.local_capture_index == ue.local_capture_index
```

優先使用空口攜帶的 frame identity；其次是已共用／校正的 radio clock timestamp，
再其次是保存過 residual 的線性 clock mapping 或人工 frame offset。Matching 方法、
offset、殘差與 unmatched frame 都應寫入衍生分析報告。

## 9. 通訊效能分析

### 9.1 應報告的指標

| 指標 | 定義與用途 |
|---|---|
| BER | bit errors／compared bits；必須說明是 coded 或 decoded information bits |
| BLER | 至少一個 bit 錯誤的 block／總 block |
| PER | 錯誤或遺失 packet／預期 packet |
| SER | QPSK symbol decision errors／compared symbols |
| RMS EVM／EVM dB | equalized symbol 對 TX ground truth 的誤差向量 |
| estimated SNR | 接收端估計值；必須與 estimator／EVM 分開標示 |
| goodput | 成功 decoded application bits／量測時間，不含重送與 framing overhead |

只報一個 rate 而不報 numerator／denominator 會誤導。每個 gain／SNR 點也要保存
packet 數、frame 數、測試時間與信賴區間所需的原始 count。

### 9.2 實體 USRP 建議：internal PRBS sweep

Repository 的 `scripts/bench_ber_bler_evm.py` 會產生可重現 PRBS、掃 TX gain，
並輸出 BER、BLER、EVM、estimated SNR 與 packet counts。它假設同一台 Linux
主機能存取兩台 USRP，並用 systemd／CPU isolation 啟動程序，因此必須以 root
執行。

先複製並修改兩份實機 template：

```bash
mkdir -p measurement/config
cp scripts/bench_ber_bler_evm_bs_template.yaml \
  measurement/config/BS_measurement.yaml
cp scripts/bench_ber_bler_evm_ue_template.yaml \
  measurement/config/UE_measurement.yaml
```

務必修改：兩台 `device_args`、clock、center frequency、sample rate、RX gain、
CPU core 與合法的 control ports。第一次同軸測試使用足夠衰減並從低 TX gain 開始：

```bash
sudo -E "$PWD/.venv/bin/python" scripts/bench_ber_bler_evm.py \
  --build-dir ./build-release \
  --mod-config measurement/config/BS_measurement.yaml \
  --demod-config measurement/config/UE_measurement.yaml \
  --tx-gains 0,5,10 \
  --rx-gain 0 \
  --payload-bytes 1024 \
  --packets-per-point 256 \
  --output-dir measurement/ber_bler_evm
```

輸出目錄包含：

```text
sweep_summary.csv
sweep_summary.png
bs_measurement_summary.csv
ue_measurement_summary.csv
BS.log
UE.log
```

關鍵欄位是 `bit_errors`、`compared_bits`、`ber_decoded`、`bler`、
`evm_rms_mean`、`evm_db_mean`、`estimated_snr_db_mean`、`packets_successful` 與
`packets_failed`。先用高品質同軸 baseline 確認 error-free 或接近 error-free，
再改 OTA 距離、遮擋、gain 或頻率；不要先從複雜場景猜演算法問題。

兩主機拓撲無法直接使用這個單機 orchestrator；可手動在兩端啟用相同
`measurement` internal PRBS 設定並收集 CSV，或把兩台 radio 暫時接到同一量測
主機完成 baseline。一般 UDP payload capture 不能取代已知 PRBS 的 BER ground truth。

### 9.3 從已配對 Dataset 算 SER／EVM

以下只適用於**已經證明是同一空口 frame**的 BS TX 與 UE RX。先用 matching
report 找出 `TX_INDEX`、`RX_INDEX`，再執行：

```bash
python3 - \
  /path/to/comm_bs_dataset \
  /path/to/comm_ue_dataset \
  TX_INDEX RX_INDEX <<'PY'
import sys
import numpy as np
from offline import DatasetLoader, error_vector_magnitude, symbol_error_rate

bs = DatasetLoader(sys.argv[1])
ue = DatasetLoader(sys.argv[2])
tx = bs.get_frame("bs0", "bs_downlink_tx", int(sys.argv[3]))
rx = ue.get_frame("ue0", "ue_downlink_rx", int(sys.argv[4]))

tx_grid = np.asarray(tx.load_npy("tx_symbol_grid", mmap_mode=None, required=True))
resource = np.asarray(tx.load_npy("tx_resource_type", mmap_mode=None, required=True))
rx_eq = np.asarray(rx.load_npy("rx_equalized_grid", mmap_mode=None, required=True))

if tx_grid.shape != rx_eq.shape or resource.shape != tx_grid.shape:
    raise SystemExit("grid/resource shape 不一致；先檢查 frame matching 與 OFDM 設定")

payload = resource == 1
reference = tx_grid[payload]
received = rx_eq[payload]

def hard_qpsk(z):
    return (((z.real < 0).astype(np.uint8) << 1) |
            (z.imag < 0).astype(np.uint8))

ser = symbol_error_rate(hard_qpsk(reference), hard_qpsk(received))
evm = error_vector_magnitude(reference, received)

print({
    "ser_errors": ser.numerator,
    "ser_symbols": ser.denominator,
    "ser": ser.rate,
    "evm_rms": evm.rate,
    "evm_db": evm.evm_db,
})
PY
```

目前的 UE communication capture 會保存 LLR，但不保證每個實機 Dataset 都有
`rx_hard_bits` 或 decoded information-bit artifact。因此：

- 有 `rx_hard_bits` 且和 `tx_coded_bits` 的 mapping 已驗證時，可算 coded BER。
- 有 decoded information bits／payload 且 packet identity 已驗證時，才可和
  `tx_bits`／`tx_payload` 算 information BER／PER。
- 不可拿 RX hard decision 當自己的 reference，也不可把 coded-bit decision 和
  information bits 直接相比。

底層 API 是 `information_ber()`、`coded_ber()`、`block_error_rate()`、
`packet_error_rate()`、`symbol_error_rate()` 與 `error_vector_magnitude()`；預設
provenance guard 要求 reference 是 `transmitter_ground_truth`。

## 10. 感測效能分析

### 10.1 從 pre-MTI channel 重算 Range－Doppler

下列程式直接使用每個 sensing batch 保存的 metadata，不把參數寫死：

```bash
python3 - /path/to/sensing_dataset <<'PY'
from pathlib import Path
import sys
import numpy as np
from offline import DatasetLoader, RadarProcessingConfig, range_doppler_from_channel

root = Path(sys.argv[1])
loader = DatasetLoader(root)
batch = next(
    frame for frame in loader.list_frames()
    if frame.metadata.get("record_kind") == "sensing_batch"
)

sensing = batch.metadata["sensing"]
ofdm = batch.metadata["ofdm"]
rf = batch.metadata["rf"]
channel = batch.load_npy(
    "sensing_channel_pre_mti", mmap_mode=None, required=True
)

result = range_doppler_from_channel(
    channel,
    RadarProcessingConfig(
        sample_rate_hz=float(ofdm["sample_rate_hz"]),
        carrier_frequency_hz=float(rf["center_frequency_hz"]),
        fft_size=int(ofdm["fft_size"]),
        cp_length=int(ofdm["cp_length"]),
        symbol_stride=int(sensing["symbol_stride"]),
        range_fft_size=int(sensing["range_fft_size"]),
        doppler_fft_size=int(sensing["doppler_fft_size"]),
        monostatic=sensing["mode"] == "monostatic",
        enable_mti=bool(sensing["mti_enabled"]),
        doppler_fftshift=True,
    ),
)

rd_db = 20.0 * np.log10(np.abs(result.rd_complex) + 1e-12)
doppler_bin, range_bin = np.unravel_index(np.argmax(rd_db), rd_db.shape)

print({
    "role": batch.metadata["role"],
    "rd_shape": result.rd_complex.shape,
    "peak_range_m": float(result.range_axis_m[range_bin]),
    "peak_velocity_mps": float(result.velocity_axis_mps[doppler_bin]),
    "peak_db": float(rd_db[doppler_bin, range_bin]),
    "range_bin_spacing_m": float(abs(result.range_axis_m[1] - result.range_axis_m[0])),
    "velocity_bin_spacing_mps": float(abs(result.velocity_axis_mps[1] - result.velocity_axis_mps[0])),
})

derived = root / "derived" / "rd_reprocess_v1"
derived.mkdir(parents=True, exist_ok=True)
np.savez_compressed(
    derived / "range_doppler.npz",
    rd_complex=result.rd_complex,
    range_axis_m=result.range_axis_m,
    velocity_axis_mps=result.velocity_axis_mps,
)
PY
```

若要逐批重現 C++ runtime 的 IIR MTI 狀態，必須依時間順序處理所有 batch，並在
批次間重複使用同一個 `OpenISACMTIFilter`；每批都重新建立 filter 只適合獨立
分析，不等於連續 runtime 狀態。

### 10.2 OS-CFAR 偵測

Repository 的 `scripts/sensing_targets.py` 提供 OS-CFAR。下面承接上一節產生的
`result` 與 `rd_db`：

```python
from scripts.sensing_targets import OsCfarParams, run_os_cfar_2d

params = OsCfarParams(
    train_doppler=20,
    train_range=20,
    guard_doppler=4,
    guard_range=4,
    alpha_db=17.0,
    min_range_bin=3,
    dc_exclusion_bins=1,
    min_power_db=-80.0,
    max_points=64,
)

points, raw_hits, shown_hits, method, stats = run_os_cfar_2d(
    rd_db,
    params,
    dc_center_row=rd_db.shape[0] // 2,
)

detections = [
    {
        "range_m": float(result.range_axis_m[r]),
        "velocity_mps": float(result.velocity_axis_mps[d]),
        "strength_db": float(rd_db[d, r]),
    }
    for d, r in points
]
print(method, raw_hits, detections, stats)
```

CFAR 參數不能只在有目標資料上調到「看起來正確」。至少要保存三組資料：

1. 無目標／空場景，用來量 false alarm 與靜態 clutter。
2. 已知距離的靜止反射體，用來校正 system delay 與 range bias。
3. 已知距離、速度或可重複運動的目標，用來量 detection 與 velocity error。

### 10.3 必須報告的感測指標

| 指標 | 建議計算方式 |
|---|---|
| Range／velocity bin spacing | 直接由 `range_axis_m`、`velocity_axis_mps` 相鄰差值取得 |
| Range bias／RMSE | `estimate - ground_truth` 的平均與 RMSE |
| Velocity bias／RMSE | 對有速度 ground truth 的 target 計算 |
| Peak-to-background ratio | 目標 peak dB 減去排除 guard cells 後的背景中位數 dB |
| Detection probability `P_d` | gate 內成功 matched 的 target opportunities／全部 opportunities |
| False alarms | empty-scene 每 frame 的 unmatched detections，並另報每 resolution cell 比率 |
| Detection latency／track continuity | 首次偵測時間與連續 frame matched 比率 |
| Micro-Doppler | 固定 range gate 隨時間的 Doppler power；報 cadence、window 與缺 frame |

Ground truth 必須包含量測方法與不確定度。例如靜止距離用雷射測距，速度用可控
滑軌或同步影片；只用 RD peak 自己當 ground truth 不能得到有效的 range／velocity
accuracy。單站距離軸使用來回傳播因子，雙站軸使用雙站 path 定義，兩者不可混用。

### 10.4 實體感測校正順序

1. 先做同軸 loopback，確認 TX／RX pairing、RD shape 與 finite values。
2. 啟用 system delay estimation 或用已知固定路徑求出 range offset。
3. 保存 cable／attenuator／antenna／clock／gain／sample rate 與 calibration SHA-256。
4. 空場景錄一組 Dataset，建立 clutter 與 false-alarm baseline。
5. 放入已知距離靜止目標，驗證距離誤差在預先定義的容許範圍內。
6. 最後才加入移動目標、多徑與 OTA 場景。

未校正時「peak 在哪一個 bin」可以用來做 regression，但不能直接宣稱是絕對距離
精度。RX clipping、非線性、共同 LO leakage 與天線耦合也會產生很強的近距離峰。

## 11. Replay

### 11.1 Replay 的正確定義

目前 Replay 是**離線 receiver DSP replay**：

- IQ mode：從 `rx_raw_iq.bin` 重新做 active-window selection、CP removal 與
  normalized FFT。
- Grid mode：從 `rx_symbol_grid.npy` 的 post-FFT／pre-equalizer stage 開始。
- 兩種 mode 都可送入相同 `ReceiverDSPAdapter` 做 regression。

它不會把 Dataset IQ 重新送進 USRP，也不會重新發射 RF。實體 USRP 錄下的
Dataset 只要通過同一 Dataset contract，就能在 USRP 拔除後離線 Replay。
內建 `reference_qpsk` 是穩定的 regression adapter，不是 production OpenISAC
完整 LDPC decoder；它適合比較兩個 replay 入口與驗證 adapter contract，不能
單獨取代第 9 節的端到端 BER／BLER measurement。

### 11.2 UE 下行 IQ Replay

```bash
python3 -B scripts/replay_dataset.py \
  /path/to/comm_ue_dataset \
  --node-id ue0 \
  --role ue_downlink_rx \
  --mode iq \
  --adapter reference_qpsk \
  --compare-recorded-grid
```

成功定義是 exit code `0` 且 `recorded_grid_allclose: true`。

### 11.3 UE 下行 Grid Replay

```bash
python3 -B scripts/replay_dataset.py \
  /path/to/comm_ue_dataset \
  --node-id ue0 \
  --role ue_downlink_rx \
  --mode grid \
  --adapter reference_qpsk \
  --start 0 \
  --count 10
```

### 11.4 BS 上行 Replay

```bash
python3 -B scripts/replay_dataset.py \
  /path/to/phase3_bs_dataset \
  --node-id bs0 \
  --role bs_uplink_rx \
  --mode iq \
  --adapter reference_qpsk \
  --compare-recorded-grid
```

### 11.5 Replay 成功條件

對同一組 frame 分別執行 IQ mode 與 grid mode。IQ command 加入
`--compare-recorded-grid` 後，exit code 必須是 `0` 且
`recorded_grid_allclose: true`；兩種 mode 的 frame count 與 identity 必須一致。
若 IQ／grid 不一致，優先檢查 OFDM metadata、TDD active window、CP、FFT
normalization 與 raw IQ sample count。

### 11.6 感測的「Replay」

Replay CLI 只接受 `ue_downlink_rx` 或 `bs_uplink_rx`，不接受 sensing role。
感測資料的對應流程是第 10 節：從 `sensing_channel_pre_mti` 或 paired TX／RX grid
重新估計 channel，再以不同 MTI、window、FFT、CFAR 參數重算 RD。原始 frame
directory 保持唯讀，所有結果寫到 `derived/<analysis_id>/`。

## 12. 實驗成功的分層定義

### 12.1 軟體層

- 完整 CMake build 成功，CTest 與 Python tests 全數通過。
- 手動 ChannelSimulator／BS／UE 能正常啟動、同步與以 `Ctrl+C` 收尾。
- Replay IQ／grid comparison 在既有容許值內。

### 12.2 Radio 層

- UHD probe 正常，clock source 與實際接線一致。
- UE 能穩定找到 sync，正常運行期間沒有持續 overflow／underflow。
- 同軸高品質 baseline 能持續 decoded payload，不靠偶發 lock。

### 12.3 Dataset 層

- manifest 是 `complete`、必要 role／artifacts 存在、所有 drop／failure counter 是 0。
- YAML snapshots 與 SHA-256 存在，Dataset root 未被後續 Run 覆寫。
- BS／UE matching 方法有報告，不使用未證明的 local index equality。

### 12.4 效能層

- 通訊：每個條件都保存 BER／BLER／PER／SER／EVM 的 counts、gain、SNR、frame、
  packet 與量測時間；同軸 baseline 先達到預期，再評估 OTA。
- 感測：先定義 range／velocity gate、`P_d`、false-alarm、RMSE 與測試場景；校正後
  靜止已知目標至少應落在事先定義的容許 bin／公尺範圍內。
- 「成功門檻」由實驗需求在看結果前預先定義。不能把 simulator 的零錯誤門檻
  原封不動套到所有 OTA 距離與遮擋條件。

## 13. 常見問題

| 現象 | 檢查方式 |
|---|---|
| `No module named numpy` | 啟用 `.venv`，執行 `python -m pip install -r requirements.txt` |
| `AFF3CT ... not found` | CMake 加 `-DAFF3CT_ROOT=/opt/aff3ct`，確認 `sudo ldconfig` |
| 找不到 `BS.yaml`／`UE.yaml` | 從同時含執行檔與 YAML 的 working directory 啟動 |
| `Failed to open alist` | 設定 `OPENISAC_ASSET_DIR` 為 repository root |
| UHD 等不到 external reference | 沒有 10 MHz 時把 clock 改成 `internal`；有接線時檢查 reference lock |
| `missing BS artifacts ['tx_bits', ...]` | 沒有連續 UDP／PRBS payload，或 recorder 選到 idle frame |
| `UDP recv intermediate buffer full` | sender 比 encoder 快；這不是 recorder drop，仍須另外檢查 stats |
| 持續 `TX Underflow`／RX overflow | 降 sample rate、檢查 CPU 綁核／網路／USB、降低非必要 viewer 負載 |
| Dataset 停在 `recording` | 程序未正常停止；使用 `Ctrl+C` 並等待 queue flush |
| `complete_with_drops` | 檢查 `recorder_stats.json`、`events.jsonl`、磁碟與 queue capacity |
| 找不到 Dataset | `output_dir` 以 BS／UE 的 working directory 解析；dataset root 還會加 `dataset_id` |
| viewer 沒畫面 | viewer 讀 live ZMQ，不讀 Dataset；另開 terminal 且保持 sensing backend 運行 |
| BS／UE frame 對不上 | 不要 join local index；檢查 shared time、air identity、offset 與 unmatched frames |
| 感測距離固定偏移 | 校正 system delay／alignment，檢查 cable、sample rate 與單站／雙站距離定義 |
| Replay IQ／grid 不一致 | 檢查 raw IQ active window、CP、FFT size／normalization 與 metadata |

## 14. 進一步文件

- [Dataset v1 格式](Dataset_Format.md)
- [Dataset I/O 實作細節](Phase0_Dataset_IO_ch.md)
- [下行通訊錄製細節](Phase1_Communication_Capture_ch.md)
- [感測錄製與 RD 細節](Phase2_Sensing_Capture_zh-TW.md)
- [上行 TDD／FDD 錄製細節](Phase3_Uplink_Capture_zh-TW.md)
- [Replay 實作細節](Phase4_Replay_zh-TW.md)
- [ChannelSimulator](CHANNEL_SIMULATOR.md)

建議每次實驗把「Git commit、兩份 YAML、硬體 serial、接線圖、clock、gain、頻率、
場景 ground truth、Dataset validator 輸出與分析參數」視為同一份不可分割的結果。

# OpenISAC Offline 從零開始：安裝、同步錄製、分析與 Replay

本文件說明一條完整且可重複的流程：

```text
Ubuntu 環境與編譯
    -> ChannelSimulator、BS、UE
    -> 通訊與感測同一次錄製
    -> Dataset 完整性檢查
    -> 一鍵通訊分析／一鍵感測分析
    -> IQ／Grid Replay
    -> 將相同流程移到實體 USRP
```

以下命令預設專案根目錄是：

```text
/home/jasmine/workarea/OpenISAC_Offline
```

本文件不使用 `export` 保存路徑。每一段都會先標明 terminal 應開在哪個資料夾；位於
`build-release` 時若要回專案根目錄，使用 `cd ..`。

## 1. 系統會記錄什麼

一次 `isac_full` Run 可同時記錄：

| 資料流 | Dataset role | 可做的分析 |
|---|---|---|
| BS 下行 TX | `bs_downlink_tx` | TX payload、bits、coded bits、QPSK、resource map、IQ |
| UE 下行 RX | `ue_downlink_rx` | RX IQ、pre／post-EQ grid、channel、LLR、Replay、星座圖 |
| UE 上行 TX | `ue_uplink_tx` | 上行 ground truth 與 TDD／FDD TX IQ |
| BS 上行 RX | `bs_uplink_rx` | 上行 RX grid、channel、LLR、Replay |
| BS 單基地感測 | `bs_monostatic_rx_ch<N>` | paired frame、pre-MTI channel、離線 RD／CFAR |
| UE 雙基地感測 | `ue_bistatic` | paired grid、pre-MTI channel、離線 RD／CFAR |

`communication_full` 與 `sensing_full` 仍可用於只錄一類資料；要在同一時段同時保存通訊與感測，使用 `isac_full`。

## 2. Ubuntu 從零安裝

建議 Ubuntu 24.04。先安裝系統套件：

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

取得程式：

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

每次開新 terminal，先把 terminal 開在：

```text
/home/jasmine/workarea/OpenISAC_Offline
```

需要 Python 環境時再執行：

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

## 3. CMake、編譯與基本測試

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline
```

```bash
cmake -S . -B build-release \
  -DCMAKE_BUILD_TYPE=Release \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DAFF3CT_ROOT=/opt/aff3ct

cmake --build build-release --parallel
ctest --test-dir build-release --output-on-failure
```

成功條件：

- configure、build 的 exit code 都是 `0`；
- `build-release/BS`、`build-release/UE`、`build-release/ChannelSimulator` 存在；
- CTest 顯示 `100% tests passed`。

## 4. 設定一次同步記錄通訊與感測

要同時模擬並記錄上下行通訊與感測，直接使用已整合 recorder 的專用設定：

```bash
cp config/BS_Sim_Record.yaml build-release/BS.yaml
cp config/UE_Sim_Record.yaml build-release/UE.yaml
```

這兩份檔案已配對設定相同的 `simulation.session`、TDD frame、sample rate、FFT、CP、
center frequency、pilot、上下行時槽與 sensing geometry，不需要再手動加入
`offline_recorder`。請勿只複製其中一份後搭配其他 YAML。

### 4.1 Recorder 設定

專用設定的預設實驗父資料夾是 `./data/sim_record_run001`，其中 BS 與 UE 的
Dataset ID 分別是 `sim_record_run001_bs`、`sim_record_run001_ue`。核心設定如下：

| 設定 | 預設值 | 用途 |
| --- | --- | --- |
| `profile` | `isac_full` | 同時記錄上下行 communication 與 monostatic／bistatic sensing artifacts。 |
| `queue_capacity_frames` | `256` | 提供同時上下行與多 sensing channel 寫入高峰的緩衝；radio thread 不等待磁碟。 |
| `start_trigger` | `first_payload` | 第一個本機 TX／RX payload activity 才開始選取 frame。 |
| `start_frame` | `0` | 搭配 `first_payload`，不需要換算三個程式的啟動時間差。 |
| `max_frames` | `100` | 通訊方向、sensing pair 與 sensing batch 使用各自獨立的 100-frame 配額。 |
| `frame_stride` | `10` | armed 後每 10 個 eligible frame 保留 1 個，降低磁碟量。 |
| `drop_policy` | `drop_newest` | queue 滿時丟掉最新錄製項目，不阻塞即時處理。 |

預設名稱可直接完成第一次實驗。開始第二次實驗前，請在兩份來源 YAML 同時把
`output_dir` 改成新的共同父資料夾，並分別把 `dataset_id` 改成新的 `_bs`／`_ue`
名稱，再重新複製為 `build-release/BS.yaml`／`UE.yaml`。不要覆寫已完成的 Dataset；
分析與 Replay 都依賴當次錄下的 manifest、index 與 YAML snapshot。

這組模擬設定保留 `cfo_hz: 5000`、使用 `sample_rate_offset_ppm: 0`，並將 UE 的
`predictive_delay` 設為 `false`。因此仍可測試 CFO estimation／compensation，但不會把
獨立 CFO 錯誤換算成不存在的 sample-rate timing drift，也不會出現上一節提到的
CFO／SRO consistency warning。

這組設定解決兩個常見問題：

- `isac_full` 同時啟用 communication 與 sensing hooks；
- `first_payload` 在真實通訊 payload 出現前保持 recorder armed=false，因此不會先耗光 recorder 的 `max_frames`。

`first_payload` 只控制 recorder，不能停止 BS sensing TX/RX pairing pipeline。ChannelSimulator
Ready 後可以稍晚啟動 BS，但 BS 與 UE 不可相隔數十秒或數分鐘；實測過大的 BS→UE
間隔會讓 `paired_frame_queue_size` 塞滿並產生大量 `seq mismatch`。建議先開好所有 terminal，
BS 啟動後在 1～3 秒內啟動 UE。

`start_trigger: first_payload` 必須搭配 `start_frame: 0`。不再需要把啟動秒數換算成 frame。

Recorder 收到下列任一事件就會自動 armed：

- BS 第一次取得下行 TX payload；
- UE 第一次取得上行 TX payload；
- UE 第一次成功解出下行 payload；
- BS 第一次成功解出上行 payload。

armed 後，通訊 frame、sensing paired frame、sensing batch 各自使用獨立的 `max_frames` 配額，不會互相吃掉名額。`events.jsonl` 會保存 `recording_armed` 事件。

### 4.2 參數建議

| 參數 | 起始建議 | 說明 |
|---|---:|---|
| `queue_capacity_frames` | 256 | 已針對同時上下行與四個 BS sensing channel 的寫入高峰保留 headroom；仍要檢查 drop |
| `start_trigger` | `first_payload` | 手動實驗最適合，不依啟動時間差猜測 |
| `start_frame` | 0 | `first_payload` 模式固定為 0 |
| `max_frames` | 100 | 每一類 capture stream 的上限；先做短 Run 驗證容量 |
| `frame_stride` | 10 | 每 10 個 eligible frame 取 1 個；瞬態研究改成 1 |

`isac_full` 的資料量很大。本設定的 `max_frames: 100` 在實測中讓 BS、UE 合計寫入約
1.25 GB；還要保留分析圖、暫存與安全收尾空間，因此執行前建議至少有 5 GB 可用空間，
並在每次實驗後檢查 `bytes_written`、寫入延遲與剩餘空間。若只做第一次功能確認，可把
兩份 YAML 都改成 `max_frames: 20`。不要在正式實驗直接使用 `max_frames: 0`。

## 5. 手動啟動 ChannelSimulator、BS、UE

本節以 `sim_record_run001` 為例。所有 terminal 都先開好再開始，避免啟動程式後才花數分鐘
準備下一個 terminal。核心程式的 stdout／stderr 直接寫入檔案，不接 `tee`；這可避免按
`Ctrl+C` 時輸出端先關閉，讓 BS 或 ChannelSimulator 因 `SIGPIPE` 以 141 離開。

### 5.1 準備 Terminal：專案根目錄

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline
```

先確認 YAML 已經是本次 Run，並保留至少 5 GB 可用空間：

```bash
grep -A12 '^offline_recorder:' build-release/BS.yaml
grep -A12 '^offline_recorder:' build-release/UE.yaml
df -h build-release
```

兩份 YAML 的 `output_dir` 都應是 `./data/sim_record_run001`，Dataset ID 分別是
`sim_record_run001_bs` 與 `sim_record_run001_ue`。若同名資料夾已存在，先備份並移走，
或改用新的 Run ID；不可把新資料附加到舊 Dataset。

建立本次 log 目錄，然後才複製實際會執行的 YAML：

```bash
mkdir -p build-release/data/sim_record_run001/runtime_logs

{
  date --iso-8601=seconds
  git rev-parse HEAD
  uname -a
  python3 --version
  cmake --version | head -n 1
  df -h build-release
} > build-release/data/sim_record_run001/runtime_logs/environment.txt 2>&1

cp build-release/BS.yaml \
  build-release/data/sim_record_run001/runtime_logs/BS.runtime.yaml

cp build-release/UE.yaml \
  build-release/data/sim_record_run001/runtime_logs/UE.runtime.yaml
```

### Terminal 1：ChannelSimulator

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline/build-release
```

啟動：

```bash
OPENISAC_ASSET_DIR=.. stdbuf -oL -eL \
  ./ChannelSimulator BS.yaml \
  >> data/sim_record_run001/runtime_logs/channelsimulator.log 2>&1

status=$?
printf 'ChannelSimulator exit_status=%s\n' "$status" \
  >> data/sim_record_run001/runtime_logs/channelsimulator.log
```

這個 terminal 因輸出導向檔案而可能保持空白，屬正常現象。ChannelSimulator Ready 的判準是
log 出現：

```text
[INFO ] [channelsim] [ChannelSim] Shared memory ready. Waiting for transmit samples...
```

Terminal 2 會自動等待這一行，不需要靠猜測等待秒數。

### Terminal 2：BS

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline/build-release
```

啟動：

```bash
until grep -q 'Shared memory ready' \
  data/sim_record_run001/runtime_logs/channelsimulator.log; do
  sleep 1
done

OPENISAC_ASSET_DIR=.. stdbuf -oL -eL \
  ./BS \
  >> data/sim_record_run001/runtime_logs/bs.log 2>&1

status=$?
printf 'BS exit_status=%s\n' "$status" \
  >> data/sim_record_run001/runtime_logs/bs.log
```

看到 Terminal 2 已開始執行 BS 後，立即啟動 Terminal 3。不要讓 BS 單獨運作數十秒或
數分鐘；`first_payload` 尚未 armed 也不代表 sensing pairing queue 不會運作。

### Terminal 3：UE

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline/build-release
```

建議在 BS 後 1～3 秒內啟動：

```bash
OPENISAC_ASSET_DIR=.. stdbuf -oL -eL \
  ./UE \
  >> data/sim_record_run001/runtime_logs/ue.log 2>&1

status=$?
printf 'UE exit_status=%s\n' "$status" \
  >> data/sim_record_run001/runtime_logs/ue.log
```

BS 與 UE 都啟動後先等約 5～10 秒，讓 UE 完成 NORMAL／sync，再送 payload。若需要回到
專案根目錄執行 Python，可從 `build-release` 使用：

```bash
cd ..
```

### Terminal 4：同時啟動下行與上行 traffic

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline
```

兩個 sender 必須在 recorder 配額被耗盡前同時運作。最安全的做法是在同一個 terminal
背景啟動兩者，而不是先做完下行才做上行：

```bash
source .venv/bin/activate

python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 \
  --port 50000 \
  --duration 20 \
  --interval 0.020 \
  --payload-bytes 256 \
  > build-release/data/sim_record_run001/runtime_logs/downlink_sender.log 2>&1 &
dl_pid=$!

python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 \
  --port 50002 \
  --duration 20 \
  --interval 0.005 \
  --payload-bytes 256 \
  > build-release/data/sim_record_run001/runtime_logs/uplink_sender.log 2>&1 &
ul_pid=$!

wait "$dl_pid"
dl_status=$?
wait "$ul_pid"
ul_status=$?

printf 'downlink_sender exit_status=%s\n' "$dl_status" \
  >> build-release/data/sim_record_run001/runtime_logs/downlink_sender.log
printf 'uplink_sender exit_status=%s\n' "$ul_status" \
  >> build-release/data/sim_record_run001/runtime_logs/uplink_sender.log
```

BS 的下行 UDP input 是 `50000`；UE 的上行 UDP input 是 `50002`。若只做單向實驗，可以
只啟動對應 sender；要比較同一時段的上下行，必須像上例同時啟動。

### Terminal 5：即時監看

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline
```

```bash
tail -F \
  build-release/data/sim_record_run001/runtime_logs/channelsimulator.log \
  build-release/data/sim_record_run001/runtime_logs/bs.log \
  build-release/data/sim_record_run001/runtime_logs/ue.log
```

監看 terminal 只讀 log。按 `Ctrl+C` 只會停止 `tail`，不會停止 CH、BS 或 UE。

### 5.2 Terminal 4 的數值怎麼理解

Terminal 4 執行兩個 UDP 測試資料產生器。這些數值只控制「送進通訊鏈路的應用層流量」，
不會改變中心頻率、取樣率、TX gain、OFDM frame 或 recorder 的 `max_frames`。

| 參數 | 意義 | 本例設定與注意事項 |
| --- | --- | --- |
| `--host` | UDP 封包的目的主機 | `127.0.0.1` 是目前 Ubuntu VM 自己。若 sender 在另一台電腦，改成執行 BS／UE 那台 Ubuntu 的可連線 IP，並確認 YAML bind IP 與防火牆允許該流量。 |
| `--port` | 目的 UDP port | Downlink sender 的 `50000` 必須等於 BS YAML 的 `network_output.udp_input_port`；Uplink sender 的 `50002` 必須等於 UE YAML 的同名欄位，未設定時預設為 `50002`。`50001`／`50003` 是解碼資料的輸出 port，不是 sender 的輸入 port。 |
| `--duration` | 持續送封包的牆鐘時間，單位為秒 | `20` 代表約送 20 秒。它不是錄製 frame 數，也不保證 BS／UE 一定解碼 20 秒的資料。 |
| `--interval` | 相鄰兩個 UDP datagram 的送出間隔，單位為秒 | `0.020` 約為每秒 50 包；`0.005` 約為每秒 200 包。數值越小，輸入負載越高，也越可能造成應用佇列、radio pipeline 或解碼端過載。Python 排程會讓實際間隔有些誤差。 |
| `--payload-bytes` | 每個 UDP datagram 的應用資料長度，單位為 byte | `256` 代表每包 256 bytes。前 8 bytes 是小端序流水號，其餘是可重現的測試 pattern，所以請使用至少 8 bytes；一般功能測試建議先用 64～1024 bytes。實體網路為避免 IP fragmentation，通常不要超過路徑 MTU 所容許的 UDP payload。 |

送入系統的理論應用層負載可用下式估算；它不包含 UDP/IP header、LDPC、QPSK、pilot、guard symbol 或重傳開銷：

```text
封包率（packets/s） ≈ 1 / interval
輸入 payload bit rate（bit/s） ≈ payload_bytes × 8 / interval
預計送出包數 ≈ duration / interval
```

因此本頁指令代表：

| Sender | 方向 | 封包率 | payload 輸入速率 | 20 秒預計包數 |
| --- | --- | ---: | ---: | ---: |
| Downlink | BS → UE | 約 50 packets/s | 約 102.4 kbit/s | 約 1,000 |
| Uplink | UE → BS | 約 200 packets/s | 約 409.6 kbit/s | 約 4,000 |

Uplink 範例只是送入四倍高的測試負載，不代表上行 RF 容量是下行的四倍。若要公平比較
上下行，兩個 sender 應使用相同的 `duration`、`interval` 與 `payload-bytes`；例如兩邊
都設 `20`、`0.010`、`256`，每個方向的輸入負載都約為 204.8 kbit/s。

第一次測試建議先採低負載，兩邊都使用 `--duration 20 --interval 0.020 --payload-bytes 256`。確認同步、Dataset、queue drop 與解碼正常後，再把 `interval` 逐步減為 `0.010`、`0.005` 做較高負載測試。不要一開始就把間隔設得極小；這會把「鏈路功能是否正確」和「系統過載」混在一起。

兩個 sender 不必在同一毫秒啟動，但應在同一個 command block 中相繼背景啟動。若先等
Downlink 結束才啟動 Uplink，`max_frames` 很可能已被 idle uplink frame 用完，最後雖然
看到 100 個 `ue_uplink_tx`／`bs_uplink_rx` frame，卻沒有錄到上行 payload。

sender 結束後，對應 log 會包含：

```text
sent_datagrams=1000
```

這只代表作業系統接受了約 1,000 個 UDP datagram，不能證明它們全部經 RF 傳輸並成功
解碼。真正的接收品質應以 recorder statistics、TX payload artifact、receiver diagnostics、
Replay、queue drop、underflow 與 decode log 綜合判斷；目前 RX frame 未完整關聯
`decoded_payload` 時，不能只用 `decoded_goodput_bps=0` 判定沒有流量。

若要在 UE YAML 明確固定 Uplink sender 的入口，可在既有 `network_output` 區塊加入：

```yaml
network_output:
  udp_input_ip: 0.0.0.0
  udp_input_port: 50002
```

`0.0.0.0` 表示 UE 接受送到本機任一 IPv4 網路介面的封包；sender 的 `--host` 仍應填
實際目的 IP，不能填 `0.0.0.0`。

### 5.3 正常停止

Sender 結束後依序：

1. 在 UE terminal 按一次 `Ctrl+C`；
2. 等 UE 完成 recorder 收尾；
3. 在 BS terminal 按一次 `Ctrl+C`；
4. 等 BS 完成 recorder 收尾；
5. 最後停止 ChannelSimulator。

只有 `stop()` 完成後才會產生 `recorder_stats.json`，並把 `dataset.json.status` 從 `recording` 改為 `complete` 或 `complete_with_drops`。不要直接關閉 terminal 或強制 kill。

核心程式沒有接 `tee` pipeline，正常 signal handler 應完成收尾並回到 shell。不要使用
`Ctrl+Z`、關閉 terminal、`kill -9` 或在 BS 完成前關閉 VMware。停止三個程式後，在
專案根目錄確認 log 都不是空檔：

```bash
cd ..
ls -lh build-release/data/sim_record_run001/runtime_logs
```

## 6. 確認 Dataset 有效

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline/build-release
```

```bash
jq '.status, .profile, .start_trigger' data/sim_record_run001/sim_record_run001_bs/dataset.json
jq '.status, .profile, .start_trigger' data/sim_record_run001/sim_record_run001_ue/dataset.json

jq . data/sim_record_run001/sim_record_run001_bs/recorder_stats.json
jq . data/sim_record_run001/sim_record_run001_ue/recorder_stats.json

jq -r '.role' data/sim_record_run001/sim_record_run001_bs/index.jsonl | sort -u
jq -r '.role' data/sim_record_run001/sim_record_run001_ue/index.jsonl | sort -u

grep 'recording_armed' data/sim_record_run001/sim_record_run001_bs/events.jsonl
grep 'recording_armed' data/sim_record_run001/sim_record_run001_ue/events.jsonl

jq -r '[.role, .record_kind] | @tsv' \
  data/sim_record_run001/sim_record_run001_bs/index.jsonl |
  sort | uniq -c

jq -r '[.role, .record_kind] | @tsv' \
  data/sim_record_run001/sim_record_run001_ue/index.jsonl |
  sort | uniq -c

grep -E 'seq mismatch|paired TX queue full|paired RX queue full' \
  data/sim_record_run001/runtime_logs/bs.log

tail -n 2 data/sim_record_run001/runtime_logs/channelsimulator.log
tail -n 2 data/sim_record_run001/runtime_logs/bs.log
tail -n 2 data/sim_record_run001/runtime_logs/ue.log
```

理想結果：

- status 是 `complete`；
- profile 是 `isac_full`；
- start trigger 是 `first_payload`；
- `frames_dropped_queue_full`、`writer_failures`、`events_dropped_queue_full` 都是 0；
- BS 至少有 `bs_downlink_tx`、`bs_uplink_rx` 與 `bs_monostatic_rx_ch<N>`；
- UE 至少有 `ue_downlink_rx`、`ue_uplink_tx` 與 `ue_bistatic`；
- sensing role 內有 `record_kind: sensing_batch` 與 `sensing_channel_pre_mti`。
- CH／BS／UE 的 `exit_status` 是 0；
- BS log 沒有持續出現 sensing `seq mismatch` 或 pairing queue full。

`frames_rejected_filter` 很大通常是正常的：它包含 trigger 前、stride 略過與達到上限後的 frame。真正失敗要看 queue drop、writer failure、未提交 selection 與 Dataset status。

停止瞬間單獨出現一次 `TX Underflow`／`tx_partial_send`，但 Dataset 是 `complete`、程式
exit 0 且 selected frame 早已提交，通常是 shutdown 邊界事件；實驗過程持續 underflow
或在 selected range 內出現 partial send 才應視為失敗。

## 7. 一鍵輸出所有通訊效能分析

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline
```

只需提供「包含 BS／UE Dataset 的實驗父資料夾」：

```bash
source .venv/bin/activate

python3 -B scripts/analyze_communication_recording.py \
  build-release/data/sim_record_run001 2>&1 | \
  tee build-release/data/sim_record_run001/runtime_logs/communication_analysis_console.log
```

若不帶路徑，程式會開啟資料夾選擇視窗：

```bash
python3 -B scripts/analyze_communication_recording.py
```

預設輸出到：

```text
build-release/data/sim_record_run001/analysis/communication/
├── communication_report.json
├── communication_frame_metrics.csv
├── communication_receiver_metrics.csv
├── communication_replay.json
├── constellation_ue_downlink_rx.png
└── constellation_bs_uplink_rx.png
```

程式自動完成：

- Dataset validation、status、role／frame 數、artifact coverage；
- recorder queue drop、writer failure、gap 彙整；
- RX decoded payload goodput 與 LLR 有限值檢查；
- 每個可用 RX frame 的 IQ → Grid Replay 一致性檢查；
- 下行與上行星座圖；
- 可正確配對時的 information BER、coded BER、BLER、PER、SER、RMS EVM 與 EVM dB。

Ground-truth BER／BLER／PER／SER／EVM 只使用共同的 `air_frame_seq`。simulation
backend，或兩端明確使用共同 external／GPSDO time source 時，程式也會檢查
`radio_time_ns` 的固定偏移與 jitter，但這只用於時間軸診斷，不足以證明 packet／bit
identity。缺少可靠 identity 時，ground-truth 指標會是 `null`，同時另行輸出明確標示
的 decision-directed QPSK EVM／近似 SNR；程式不會單純用資料夾順序猜測。

例如：

```text
downlink: TX=100 RX=100 matched=0 BER=None SER=None EVM(dB)=None
uplink: TX=100 RX=100 matched=0 BER=None SER=None EVM(dB)=None
```

這表示上下行 TX／RX role 都各自成功記錄 100 frames，但沒有任何 TX/RX frame 能以
共同 `air_frame_seq` 證明是同一個 air frame；不是「100 個 frame 全部解碼失敗」。分析器
因此刻意不猜測配對，ground-truth BER／SER／EVM 顯示 `None`。診斷這類問題時，需保留
兩端 Dataset、`runtime_logs`、`communication_report.json`、frame metrics 與 replay report。

### 7.1 `matched=0`：已確認原因、目前解讀與待解決項目

目前操作正確的模擬 Run 仍可能固定得到 `matched=0`，原因不是 recorder 或同步失敗：

- Downlink：BS TX 有 `air_frame_seq`，UE RX 的該欄位目前是 `null`；
- Uplink：UE TX 與 BS RX 都有序號，但使用不同的 local counter epoch，序號不相交；
- 分析器可另外找到固定 `radio_time_ns` offset 與低 jitter 的 time-aligned frames，但
  刻意不把時間相近直接當成 packet／bit identity。

查看時間對齊與無真值診斷：

```bash
jq '{links, receiver_diagnostics}' \
  build-release/data/sim_record_run001/analysis/communication/communication_report.json
```

`matched=0` 時可使用：

- `time_aligned_frames`、offset 與 jitter 判斷時間軸是否穩定；
- `receiver_diagnostics` 的 decision-directed QPSK EVM／近似 SNR；
- IQ Replay 的 `recorded_grid_allclose`；
- 星座圖的 payload 主群集。

不可使用：

- 依 `local_capture_index` 或資料夾第 N 筆強行配對；
- 把 `BER=None` 解讀成 BER=0 或 100%；
- 只因 timestamp 固定偏移就宣稱 packet-level PER 已驗證。

待解決的正式方案是讓 BS／UE 共享 radio-time epoch，以相同公式產生 global
`air_frame_seq`；TDD uplink 還要扣除 uplink symbol window offset。Packet BER／PER 則要
把 RX 解出的 `LdpcMiniHeader.seq`、decoded payload 與所屬 CaptureRecord 關聯。只靠操作
或 YAML 不能完成這件事。

只針對 simulation 的短期分析方案，可以在 `air_frame_seq` 無法配對、但 timestamp
alignment 通過嚴格 cadence／offset／jitter 檢查時，將 time-aligned pairs 標記為
`radio_time_ns_constant_offset` matches；這需要修改分析器，而且不可直接推廣到未共享
10 MHz／PPS 的實體 USRP。本文件目前只記錄方案，不修改程式。

### 7.2 為何星座圖不只有四群

目前 PNG 的標題是 `recorded post-equalizer grid`，畫圖程式抽樣整個 RX equalized grid，
不是只畫 payload RE。圖中四個位於約 `±0.707 ± j0.707` 的最大密集群才是 QPSK payload；
其他點來自：

- Zadoff-Chu sync；
- comb pilot、mid-frame pilot、CFO training 與 sensing pilot；
- TDD guard／opposite-link window；
- unused／zero RE，因此原點會有點；
- BS uplink sync grid 保存階段與 payload equalization 階段不同，可能形成單位圓附近弧線。

Decision-directed EVM 已使用 `tx_resource_type == payload` mask，因此不會把這些非 payload
RE 算入。若未來要讓 PNG 只剩四個 payload 群集，畫圖也必須套用相同 resource mask；
目前尚無對應的 command-line 選項。

開啟星座圖：

```bash
xdg-open \
  build-release/data/sim_record_run001/analysis/communication/constellation_ue_downlink_rx.png

xdg-open \
  build-release/data/sim_record_run001/analysis/communication/constellation_bs_uplink_rx.png
```

正確的 payload 主群集應為四群、彼此對稱且集中；EVM dB 越負越好。其餘 pilot／sync
點不是額外調變階數，也不能解讀成 QPSK 解調失敗。

大量資料不想畫圖時：

```bash
python3 -B scripts/analyze_communication_recording.py \
  build-release/data/sim_record_run001 \
  --no-plots
```

## 8. 一鍵輸出所有感測效能分析

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline
```

```bash
source .venv/bin/activate

python3 -B scripts/analyze_sensing_recording.py \
  build-release/data/sim_record_run001 2>&1 | \
  tee build-release/data/sim_record_run001/runtime_logs/sensing_analysis_console.log
```

不帶路徑時同樣會開啟資料夾選擇視窗：

```bash
python3 -B scripts/analyze_sensing_recording.py
```

預設輸出到：

```text
build-release/data/sim_record_run001/analysis/sensing/
├── sensing_report.json
├── sensing_frame_metrics.csv
├── sensing_targets.csv
└── rd_<dataset>_<role>_<frame>.png
```

程式會對所有 `sensing_channel_pre_mti` batch：

- 使用錄製時的 sample rate、carrier、FFT、CP、symbol stride、MTI 與 window 設定重算 RD；
- 輸出 range resolution、maximum range、velocity resolution／範圍；
- 輸出最強峰的 range、velocity、magnitude 與 peak-to-median；
- 執行 OS-CFAR 並列出所有 reported detections；
- 若 Dataset 有 runtime `rd_complex`，比較 runtime 與 offline RD 的 correlation／NMSE；
- 輸出可重現的 RD PNG。

預設最多畫 20 張圖，但 CSV／JSON 仍處理全部 batch。可調整：

```bash
python3 -B scripts/analyze_sensing_recording.py \
  build-release/data/sim_record_run001 \
  --max-plots 100 \
  --cfar-alpha-db 16.99 \
  --cfar-min-power-db -80
```

`P_d`、`P_fa` 與 range／velocity RMSE 需要逐 frame target ground truth 或標註過的空場 mask。若 Dataset 沒有這些真值，程式會明確標為不可計算，不會把 CFAR hit 數冒充 detection probability。

例如：

```text
batches=200 failed=0 detections=4576 plots=20
```

代表 200 個 sensing batches 全部成功重算、沒有失敗，並輸出最多 20 張 RD 圖。
`detections=4576` 是所有 batch 的 CFAR cell hit 總數，不代表環境中有 4,576 個實體
目標；同一目標可跨 batch／鄰近 cell 重複出現，sidelobe、clutter 與 threshold 也會增加
hit 數。要判斷門檻是否合適，必須一起查看 `sensing_targets.csv`、frame metrics、RD 圖、
模擬 target 設定與完整 Dataset。

正確的 200-batch Run 應由 100 個 BS monostatic batches（四個 channel 各 25）與 100 個
UE bistatic batches 組成。`failed=0` 代表現存 batch 都能完成計算，不代表 CFAR 每一點
都是實體目標。已知模擬主目標是 30 m／5 m/s 時，實測穩態主峰為：

| Role | 報表主峰 | 解讀 |
| --- | --- | --- |
| BS monostatic | 約 29.98 m／5.42 m/s | 符合 FFT bin 解析度 |
| UE bistatic | 約 59.96 m／10.84 m/s | 目前 simulator 與離線 bistatic propagation convention 相差 2 倍；與 YAML 比較時暫時除以 2 |

UE 最初數個 batch 可能有 MTI cold-start transient，不應只用第一張圖判斷穩態。上述
bistatic 2 倍差異是待解決的物理座標 convention 問題；本文件目前只記錄解讀方式。

目前 Dataset 沒有保存 runtime `rd_complex` 時，`runtime_rd_available` 會是 false，無法像
通訊 IQ Replay 一樣逐值 `allclose`。這時感測分析的正確性要由 Dataset validation、
`processed_batches`／`failed_batches`、跨 frame 主峰穩定性與已知模擬 target 共同判斷。

預設 20 張圖通常先被 BS roles 使用。若要單獨產生 UE 圖，不必把全部 200 張都畫出：

```bash
python3 -B scripts/analyze_sensing_recording.py \
  build-release/data/sim_record_run001/sim_record_run001_ue \
  --output build-release/data/sim_record_run001/analysis/sensing_ue \
  --max-plots 20
```

## 9. Replay

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline
```

通訊分析程式已自動對所有具備 RX IQ 與 RX grid 的 frame 做 Replay 比對。若要手動重放單一 role：

```bash
source .venv/bin/activate

python3 -B scripts/replay_dataset.py \
  build-release/data/sim_record_run001/sim_record_run001_ue \
  --node-id ue0 \
  --role ue_downlink_rx \
  --mode iq \
  --compare-recorded-grid
```

Grid 路徑：

```bash
python3 -B scripts/replay_dataset.py \
  build-release/data/sim_record_run001/sim_record_run001_ue \
  --node-id ue0 \
  --role ue_downlink_rx \
  --mode grid
```

Replay 成功至少要滿足：

- 正式成功資料的 Dataset status 是 `complete`；`complete_with_drops` 可診斷或局部 Replay，
  但不能冒充無遺失的完整 Run；
- frame 依 role-local index 有序；
- IQ Replay 與錄製的 pre-EQ grid 在容差內 `allclose`；
- 所有輸出有限且 shape 正確。

IQ mode 的關鍵欄位是：

- `recorded_grid_comparisons` 等於預期 frame 數；
- `recorded_grid_allclose: true`；
- `max_abs_error`、`max_rms_error` 遠小於 `rtol`／`atol`；
- 指令後執行 `echo $?` 得到 0。

`mode=grid` 直接從已錄製 grid 開始做後續處理，沒有重新產生第二份 grid 可比較，所以
`recorded_grid_comparisons: 0`、`recorded_grid_allclose: null`、兩種 error 為 `null` 是
正常結果。Grid mode 的成功判準是 frame／grid／LLR 數量正確、無 exception 且 exit code
為 0；IQ mode 搭配 `--compare-recorded-grid` 才是較強的 DSP 重現性測試。

通訊 IQ Replay 證明「錄製 IQ → 離線 DSP → grid」可重現，不等於已證明 TX/RX bit
identity，也不會讓 `matched=0` 自動變成 matched。感測 Replay 則從
`sensing_channel_pre_mti` 重新執行 MTI、window、range IFFT 與 Doppler FFT；若 Dataset
沒有 runtime `rd_complex`，只能以 target／峰值與跨 frame 穩定性驗證，不能逐值 allclose。

## 10. 保留診斷資料供後續問題分析

如果希望我直接連入 VMware 讀取並分析，不需要先壓縮 1 GB 以上的完整 Dataset。
請保留整個實驗父資料夾，並告訴我它的絕對路徑，例如：

```text
/home/jasmine/workarea/OpenISAC_Offline/build-release/data/sim_record_run001
```

同時說明問題發生的大約時間、方向（下行／上行／monostatic／bistatic）、預期結果與
實際結果。請勿只貼分析程式最後三行；`matched=0`、underflow、同步重置與大量 CFAR
hits 都需要把 terminal log、manifest、events、frame metrics 和錄製 artifacts 放在一起判讀。

一次完整且可診斷的 Run 應保留下列內容：

```text
sim_record_run001/
├── runtime_logs/
│   ├── environment.txt
│   ├── BS.runtime.yaml
│   ├── UE.runtime.yaml
│   ├── channelsimulator.log
│   ├── bs.log
│   ├── ue.log
│   ├── downlink_sender.log
│   ├── uplink_sender.log
│   ├── communication_analysis_console.log
│   └── sensing_analysis_console.log
├── sim_record_run001_bs/
├── sim_record_run001_ue/
└── analysis/
    ├── communication/
    └── sensing/
```

先產生一份 warnings 摘要，原始 log 仍要保留：

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline
```

```bash
grep -EHin \
  'WARN|ERROR|drop|underflow|overflow|reset|failed|timeout' \
  build-release/data/sim_record_run001/runtime_logs/*.log \
  > build-release/data/sim_record_run001/runtime_logs/warnings_summary.txt || true
```

若要把輕量診斷資料傳出 VMware，可在兩個分析程式完成後建立壓縮檔：

位置：

```text
/home/jasmine/workarea/OpenISAC_Offline/build-release/data/sim_record_run001
```

```bash
tar -czf ../sim_record_run001_diagnostics.tar.gz \
  runtime_logs \
  analysis \
  sim_record_run001_bs/dataset.json \
  sim_record_run001_bs/recorder_stats.json \
  sim_record_run001_bs/events.jsonl \
  sim_record_run001_bs/index.jsonl \
  sim_record_run001_bs/configs \
  sim_record_run001_ue/dataset.json \
  sim_record_run001_ue/recorder_stats.json \
  sim_record_run001_ue/events.jsonl \
  sim_record_run001_ue/index.jsonl \
  sim_record_run001_ue/configs

sha256sum ../sim_record_run001_diagnostics.tar.gz
```

這個診斷包適合檢查設定、狀態、gap、時間軸、分析結果與 terminal 錯誤，但不含每個
frame 的大型 IQ／grid artifacts。若要讓我重新計算 RD、星座圖或深入檢查單一 frame，
必須保留 VMware 中的完整實驗父資料夾，或另外提供完整 Dataset。

## 11. 實體 USRP

同一套 recorder、兩支分析程式與 Replay 不依賴模擬 backend，可以直接用於 USRP Dataset。差異只在 radio YAML 與硬體同步。

### 11.1 硬體前置檢查

```bash
uhd_find_devices
uhd_usrp_probe
```

RF 安全：

- 第一次同軸測試必須使用足夠衰減器；
- 不要把 TX port 無衰減直接接 RX port；
- 從低 TX gain 開始；
- OTA 測試先確認頻段、法規、天線與功率限制。

### 11.2 Clock 與時間

跨裝置 TX/RX 要做 ground-truth frame 配對，必須共享或可證明對齊的 reference／time source，例如 10 MHz + PPS 或支援的外部同步架構。僅僅把兩份 YAML 都寫成 `internal`，不代表兩台 USRP 的時間軸相同。

請確認：

- BS／UE 的 sample rate、FFT、CP、center frequency 一致；
- TDD／FDD 與 uplink window 一致；
- `clock_source`、`time_source` 與實際接線一致；
- 多通道 sensing 的 channel mapping、gain、alignment 正確；
- 先完成 system delay／phase calibration，再量 target range／velocity。

### 11.3 實體錄製步驟

1. 從 `config/BS_X310.yaml`／`UE_X310.yaml` 或 B210 範本建立硬體 YAML。
2. 保留硬體設定，只把 recorder 改成第 4.1 節的 `isac_full + first_payload`。
3. 先啟動 BS，再啟動 UE並等待同步。
4. 同步後才開始下行／上行 traffic；第一個 payload 會自動開始錄製。
5. 正常停止 UE、BS，確認兩端 status 與 recorder stats。
6. 對實驗父資料夾執行兩支分析程式。

實體環境中，`first_payload` 同樣消除手算 `start_frame` 的需求；但它不會修正 RF level、CFO、clock、PPS、天線延遲或校正問題。

## 12. 常見問題

### 12.1 已遇問題、目前解法與待解決項目

| 問題／現象 | 已確認原因 | 不改程式的操作解法 | 仍待程式處理 |
| --- | --- | --- | --- |
| BS status 留在 `recording`、缺少 `recorder_stats.json`、exit 141 | 核心程式接 `tee`，停止時輸出 pipe 先關閉造成 `SIGPIPE` | 依第 5 節直接把 stdout／stderr 寫入 log，正常 `Ctrl+C` 收尾 | 無；先確認新流程可持續正常 exit 0 |
| BS sensing 大量 `seq mismatch`／paired queue full | BS 比 UE 早太久，TX queue 在 RX 對齊前塞滿；`first_payload` 只 gate recorder | ChannelSimulator Ready 後啟動 BS，1～3 秒內啟動 UE；若已大量 mismatch，換新 Run 重來 | pairing queue 自動丟棄 stale TX／generation resync，支援任意啟動差 |
| 有 100 個 uplink frames，但沒有 uplink payload 時段 | Downlink 先跑完，Uplink 啟動前 recorder 配額已被 idle uplink frame 用完 | 在同一個 Terminal 同時背景啟動兩個 sender | 可考慮以 direction-specific payload trigger／capture budget 強化 |
| `matched=0`、ground-truth BER／SER／EVM 是 `None` | UE DL RX 缺 `air_frame_seq`；UE UL TX 與 BS UL RX 使用不同 counter epoch | 看 time alignment、decision-directed EVM/SNR 與 IQ Replay；不可按資料夾順序硬配 | shared radio-time epoch／global air-frame identity；packet sequence 與 RX CaptureRecord 關聯 |
| 星座圖不只有四群 | PNG 畫整個 post-EQ grid，包含 sync、pilot、guard、zero，不是 payload-only | 看四個最大密集群；效能以已套 payload mask 的 decision-directed EVM 為準 | payload-only constellation 選項 |
| Sensing `detections` 有數千 | 數值是所有 frame 的 CFAR cell hits 總和，含旁瓣與重複 cell，不是物體數 | 看主峰、穩定性、RD 圖、target 設定與 threshold | 有逐 frame ground truth 後再計算 Pd／Pfa／RMSE |
| UE bistatic 峰值約為 YAML 距離／速度的 2 倍 | Simulator 與 offline bistatic propagation convention 不一致 | 與目前 YAML 比較時暫時將 UE bistatic range／velocity 除以 2 | 統一 simulator、metadata 與離線 RD 的物理定義 |
| Sensing 無法逐值 Replay 比對 | Dataset 未保存 runtime `rd_complex` | 用 validation、batch 成功率、已知 target 與跨 frame 峰值驗證 | 視資料量選擇性保存 runtime RD artifact |
| 磁碟接近滿載 | `isac_full` 100-frame Run 約 1.25 GB，另有分析輸出 | 每次 Run 前先 `df -h build-release`，建議至少留 5 GB；備份後移走舊 Run | 可增加容量估算與預檢工具 |

目前「操作流程成功」與「所有 ground-truth 指標可計算」是兩件不同的事。Dataset
`complete`、drop=0、Replay allclose 與穩定 EVM／RD 代表 recorder 和離線重現成功；
`matched=0`、packet PER unavailable 或 runtime RD unavailable 則是 identity／artifact
尚未完整串接，不能靠重跑同一套操作消除。

### Dataset 一直是 `recording`

程式尚未正常執行 recorder stop。回到 UE／BS terminal 按一次 `Ctrl+C` 並等待收尾；
被 kill 的 Run 不應當成成功資料。若 log 是透過舊版 `./BS | tee` 啟動且 exit 141，
改用第 5 節的直接 log redirection 後以新 Run 重做。

### 沒有 `recorder_stats.json`

原因相同：final stats 只在正常停止時寫入。

### 有通訊 role，沒有 sensing batch

確認 profile 是 `isac_full`、BS `enable_sensing_rx`／`rx_channel_count`、UE `bi_enabled` 與 sensing pipeline 已啟用。感測分析需要 `sensing_channel_pre_mti`。

### 有 sensing pair，沒有 `sensing_channel_pre_mti`

paired frame 代表 TX/RX pairing 存在；pre-MTI batch 只有在累積到設定的 sensing symbol 數後才提交。延長 traffic／Run，並檢查 sensing queue 與 batch 設定。

### `frames_rejected_filter` 非常大

在 `first_payload` 模式下，trigger 前所有 considered frame 都會計入 rejected；stride 與上限也會增加此值。只要 committed frames 足夠且 drop／writer failure 是 0，通常不是錯誤。

### BER／EVM 是 `null`

代表 TX 與 RX 沒有共同的可靠 frame identity，或必要 artifact 不完整。先看
`communication_report.json` 的 `unavailable_reasons`、`timestamp_alignment` 與
`receiver_diagnostics`。不要自行用第 N 個 TX frame 對第 N 個 RX frame。Ground-truth
EVM 為 `null` 時，decision-directed EVM 仍可能有效，但兩者不能混稱。

### 同時錄製造成 drop

先減少 `max_frames`、提高 `frame_stride`、把 output 放到 SSD，再視記憶體提高 queue。`isac_full` 多通道資料量可能很大；不能只把 queue 無限制調高。

## 13. 本流程的成功定義

一次完整 Run 應同時滿足：

1. BS、UE、ChannelSimulator 或 USRP radio 正常運作；
2. UE 完成同步，雙向 payload 依實驗需求成功傳輸；
3. BS／UE Dataset 正常停止，status 不再是 `recording`；
4. 所有必要 communication 與 sensing roles 都有 committed frames；
5. recorder queue drop 與 writer failure 為 0；
6. 通訊分析與感測分析 exit code 為 0，JSON／CSV／PNG 可重現；
7. 無 ground truth 的指標被標示為 unavailable，而不是用未驗證假設補值；
8. `runtime_logs` 保存 ChannelSimulator、BS、UE、兩個 sender、環境資訊與分析 console；
9. 實體 USRP Run 另有 RF safety、clock synchronization 與 calibration 紀錄。

相關格式與設計文件：

- [Dataset 格式](Dataset_Format.md)
- [離線分析框架規格](Offline_Analysis_Framework_Specification.md)
- [Phase 1 通訊錄製](Phase1_Communication_Capture_ch.md)
- [Phase 2 感測錄製](Phase2_Sensing_Capture_zh-TW.md)
- [Phase 3 上行錄製](Phase3_Uplink_Capture_zh-TW.md)
- [Phase 4 Replay](Phase4_Replay_zh-TW.md)

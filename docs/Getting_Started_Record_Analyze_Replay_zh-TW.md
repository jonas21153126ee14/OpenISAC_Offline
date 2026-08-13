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

`config/` 僅保留五份可直接作為入口的 YAML，對應三種正式情境：

| 設定檔 | 用途 | ChannelSimulator |
| --- | --- | --- |
| `BS_Sim_Record.yaml` | 模擬 BS、DL/UL、monostatic 與 Recorder | 需要 |
| `UE_Sim_Record.yaml` | 模擬 UE、DL/UL、bistatic 與 Recorder | 需要 |
| `BS_N310_Monostatic.yaml` | 單台 N310／單台 PC，BS monostatic sensing | 不需要 |
| `BS_N310_Bistatic.yaml` | 雙站的 BS PC／N310 | 不需要 |
| `UE_N310_Bistatic.yaml` | 雙站的 UE PC／N310 | 不需要 |

N310 基線採用 0812 實測可工作的 `51.2 MS/s`、`master_clock_rate=122.88e6`、SFP1
`192.168.20.2`。單站使用 TX channel 0 與 sensing RX channel 1；雙站兩台 N310 必須實際共用
10 MHz 與 PPS。CPU core、gain、alignment 仍須依 PC 與 RF 接線校正。

### 2.1 `offline_recorder.profile` 可選值

`profile` 只能使用下列 8 個小寫值；拼字或大小寫錯誤會使程式在啟動時回報
`unknown offline recorder profile` 並停止。表中的資料種類是未設定 `save_*` 覆寫值時的預設：

| `profile` | 會啟用的錄製 hook | 預設保存的可用資料 | 適用情境 |
| --- | --- | --- | --- |
| `metadata_only` | 通訊 TX、RX | metadata；不保存 IQ/Grid/bits/channel/LLR/RD | 只檢查時序、frame identity、事件與 Recorder 負載 |
| `communication_minimal` | 通訊 TX、RX | Grid、bits、channel、LLR；不保存 raw IQ 或 RD | 節省空間的 BER/BLER/EVM、封包與通道分析 |
| `communication_full` | 通訊 TX、RX | raw IQ、Grid、bits、channel、LLR；不保存 RD | 完整 DL/UL 通訊分析與 IQ Replay |
| `sensing_paired` | monostatic、bistatic sensing | paired raw IQ/Grid、channel；不保存 runtime RD | 保存可重算 RD 的配對感測輸入，降低 RD 檔案空間 |
| `sensing_full` | monostatic、bistatic sensing | paired raw IQ/Grid、channel、runtime RD | 完整感測分析；N310 單站模板必須使用此值 |
| `isac_full` | 通訊 TX/RX 與 sensing | raw IQ、Grid、bits、channel、LLR、runtime RD | 同時分析通訊與感測；N310 雙站及模擬模板使用此值 |
| `tx_only` | 只限通訊 TX | raw IQ、Grid、bits；不保存 RX、channel、LLR、RD 或 sensing | 發射端除錯；不能用於 monostatic/bistatic 感測分析 |
| `rx_only` | 只限通訊 RX | raw IQ、Grid、bits、channel、LLR；不保存 TX、RD 或 sensing | 接收端與解調除錯；不能用於感測分析 |

每個 frame 的 metadata 都會照常保存；表中的「預設保存」只表示該 hook 實際產生對應資料時，
Recorder 是否要求寫出該 artifact。可在 `offline_recorder` 下用 `save_raw_iq`、`save_grid`、
`save_bits`、`save_channel`、`save_llr`、`save_rd` 個別覆寫 profile 的 artifact 預設值。例如：

```yaml
offline_recorder:
  profile: communication_full
  save_raw_iq: false
  save_llr: false
```

`save_*` 不會改變 profile 啟用的 hook：`tx_only` 即使設定 `save_rd: true`，仍然沒有 sensing RX
資料，無法事後重建 RD。需要單站感測時使用 `sensing_full`；需要同一 Run 的通訊與感測時使用
`isac_full`。設定完成後應先執行 `scripts/preflight_recording.py`，由容量估算反映實際 profile 與
`save_*` 組合。

### 2.2 Power Control 與 APSK 架構

Power Control 只作用於通訊 payload RE；同步、header、comb pilot、sensing pilot 與 guard RE
仍使用原本的固定格式。完整閉迴路如下：

```text
UE uplink pilot -> BS per-subcarrier CSI -> EWMA/floor/normalization
                -> Phase2 MF/RF optimizer
                -> constellation[k] + power_linear[k]
                -> Phase4 announcement/ACK/activation
                -> BS mapper / UE plan-aware max-log demapper
                -> Offline metadata, events, BER/EVM and safety analysis
```

目前星座目錄包含 QPSK、16QAM、64QAM、256QAM、8APSK、16APSK 與 32APSK。每個星座皆
零均值、單位平均符號能量，實際子載波符號為
`sqrt(power_linear[k]) * constellation[k][label]`。固定 APSK 幾何為：

| 星座 | bits/symbol | ring 點數 | 正規化前半徑比例 |
| --- | ---: | --- | --- |
| 8APSK | 3 | `[4, 4]` | `[1, 2.85]` |
| 16APSK | 4 | `[4, 12]` | `[1, 1.90]` |
| 32APSK | 5 | `[8, 8, 16]` | `[1, 1.50, 2.00]` |

第二篇論文提出的「新型 APSK」則是可調的 `2^m`-APSK family：以 ring 數 `K_m`、各 ring
點數 `N_k`、半徑 `r_k` 與相位 `phi_k` 控制通訊與感測取捨。較大的 minimum Euclidean
distance 有利於通訊；較小的符號能量變異 `Var(|X|^2)` 有利於感測，單 ring PSK 是其
constant-modulus 感測端點。論文 Fig. 2 的 A-C 是 64APSK、Fig. 3 的 D-F 是 16APSK 參數點。

**目前能力邊界：第二篇論文的 parametric family 與 A-F 星座尚未加入程式。** 現行的
8/16/32APSK 是第一篇論文 Case 2 release 的固定候選，不能稱為 A-F 新型 APSK；目前也沒有
`novel_apsk_enabled` 開關。後續實作 A-F 時必須同步擴充 C++ constellation ID/catalog、wire
plan、Python schema、BS/UE mapper/demapper、BER threshold 與測試，否則舊版 UE 與
DatasetLoader 會拒絕未知 ID。

#### 2.2.1 開啟與關閉模式

| 模式 | BS `power_control` | UE `power_control` | uplink | 行為 |
| --- | --- | --- | --- | --- |
| 完全關閉／legacy | `enabled: false`, `optimizer_enabled: false`, `dynamic_enabled: false` | `enabled: false`, `dynamic_enabled: false` | 可關 | 不使用逐子載波 plan |
| 靜態 plan | `enabled: true`, optimizer/dynamic 關閉 | `enabled: true`, dynamic 關閉 | 非必要 | BS/UE 必須放入完全相同的 plan |
| Phase3 候選觀察 | `enabled: false`, `optimizer_enabled: true`, `dynamic_enabled: false` | optimizer/dynamic 關閉 | BS/UE 都開 | 產生並記錄 candidate，但不套用 |
| Phase4 動態閉迴路 | `enabled: false`, `optimizer_enabled: true`, `dynamic_enabled: true` | `enabled: false`, `dynamic_enabled: true` | BS/UE 都開 | BS 發布、UE ACK，雙方於相同 frame 啟用 plan |

靜態 APSK 測試是在 **BS.yaml 與 UE.yaml 同時**放入相同 section，例如：

```yaml
power_control:
  enabled: true
  optimizer_enabled: false   # UE 必須維持 false
  dynamic_enabled: false
  plan_id: 1101
  activation_frame: 0
  default_constellation: 16APSK
  default_power_linear: 1.0
  minimum_average_rate: 0.0
  ber_threshold: 1.0e-4
  coherent_symbols: 16
  allocations:
    - {first_subcarrier: 0, last_subcarrier: 1023, constellation: 16APSK, power_linear: 1.0}
```

混合七星座可使用
[`Power_Control_Phase1_Mixed7.yaml`](Power_Control/config/Power_Control_Phase1_Mixed7.yaml)，
全 256QAM 可使用
[`Power_Control_Phase1_256QAM.yaml`](Power_Control/config/Power_Control_Phase1_256QAM.yaml)。
動態 BS 參數參考
[`Power_Control_Phase4_BS_Dynamic.yaml`](Power_Control/config/Power_Control_Phase4_BS_Dynamic.yaml)；
UE 只能設定 `optimizer_enabled: false`。Phase3/4 需要 reciprocal uplink CSI，因此 BS 與 UE
的 `uplink.enabled` 都必須是 `true`。

APSK 沒有獨立布林開關：靜態模式以 plan 中是否出現 `8APSK`、`16APSK`、`32APSK` 決定；
動態 optimizer 目前固定搜尋全部七種星座，尚不能只用 YAML 排除 APSK。要完全關閉 Power
Control，必須同時關閉 BS 的 `enabled/optimizer_enabled/dynamic_enabled` 與 UE 的
`enabled/dynamic_enabled`，不能只改其中一端。

更完整的 Phase0-4 契約與測試請看 [Power Control 索引](Power_Control/README.md)。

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

### 7.2 Power Control／APSK 分析應看到什麼

先執行一般錄製與通訊分析，再做 Power Control 安全檢查：

```bash
python3 -B scripts/check_recording.py \
  build-release/data/sim_record_run001
python3 -B scripts/analyze_communication_recording.py \
  build-release/data/sim_record_run001 --no-open-plots
python3 -B scripts/analyze_power_control_safety.py \
  build-release/data/sim_record_run001 \
  --output build-release/data/sim_record_run001/analysis/power_control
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

## 10. 實體 N310 測試

實體模式使用 `radio_backend: uhd`，不啟動 ChannelSimulator。先閱讀以下共同安全要求，再依目的只
執行 10.2 單站或 10.3 雙站；兩套流程不可混用設定檔。

最新的兩台 N310／兩台 PC／四天線、無 Power Control 到動態 Power Control 待實驗流程，請使用
[USRP N310 2PC 4Antenna 實驗待辦清單](USRP_N310_2PC_4Antenna_Experiment_Checklist_zh-TW.md)。

### 10.1 共同硬體、網路與 RF 檢查

1. TX 接天線或經足夠衰減器接入量測路徑；禁止把 TX 無衰減直接接 RX。
2. OTA 必須使用允許的頻段、功率與天線；第一次測試先用 `tx_gain: -30`，經 RF 儀器確認後再逐步增加。
3. N310 SFP1 預設為 `192.168.20.2/24`。直連 PC 的網卡可設 `192.168.20.1/24`，並將雙方 MTU
   設成 9000；若你已更改 N310 位址，必須同步修改 YAML。
4. 檢查連線與 UHD：

```bash
ping -c 3 192.168.20.2
uhd_find_devices --args "type=n3xx,addr=192.168.20.2"
uhd_usrp_probe --args "type=n3xx,addr=192.168.20.2"
```

Probe 必須辨識為 N310，並顯示 4 個 RX／TX channel。若 streaming 出現 sequence error／overflow，
先檢查 PC 與 N310 的 MTU、10 GbE link、CPU affinity 與儲存速度，不要先提高 gain。

### 10.2 單站：一台 N310＋一台 PC

用途是 `BS → Target → BS` monostatic sensing。N310 RF channel 0 負責 TX，channel 1 負責 sensing
RX；一台裝置共用內部時脈，所以基線是 `clock_source: internal`、`time_source: internal`。此模式
不啟動 UE、不送 uplink，也不需要 UDP payload。

硬體接線：

- RF0 TX/RX 端接 TX 天線；
- RF1 TX/RX 端接 RX 天線；若做同軸回環，兩端之間必須有足夠衰減與隔離；
- TX/RX 天線保持已知位置與極化，記錄天線間距、目標距離與場景；
- 先關閉其他會占用 N310 的 UHD 程式。

Terminal：repository root。

```bash
cp config/BS_N310_Monostatic.yaml build-release/BS.yaml
mkdir -p build-release/data/n310_monostatic_run001/runtime_logs
python3 -B scripts/preflight_recording.py \
  build-release/BS.yaml \
  --mode monostatic \
  --launch-dir build-release
```

Preflight 必須通過，並確認 `profile: sensing_full`、`start_trigger: immediate`、一個 sensing RX、
`yaml_snapshots: [BS.yaml]`。若 PC 沒有 CPU 8/9，先把 YAML 中對應 core 改成 `-1` 或有效 core。

Terminal：`~/workarea/OpenISAC_Offline/build-release`。

```bash
stdbuf -oL -eL ./BS \
  > data/n310_monostatic_run001/runtime_logs/bs.log 2>&1
```

另開 Terminal 監看：

```bash
tail -F build-release/data/n310_monostatic_run001/runtime_logs/bs.log
```

確認 log 沒有 `UHD overflow`、`RX timeout`、`pairing miss` 或 `[ERROR]`。收集足夠 frames 後在 BS
Terminal 按一次 `Ctrl+C`，等待 recorder flush 完成，不要直接關閉 Terminal 或 kill -9。

回 repository root 驗證與只分析單站 role：

```bash
python3 -B scripts/check_recording.py \
  build-release/data/n310_monostatic_run001
python3 -B scripts/analyze_sensing_recording.py \
  build-release/data/n310_monostatic_run001 \
  --mode monostatic \
  --output build-release/data/n310_monostatic_run001/analysis/sensing
```

成功條件：Dataset `complete`、roles 含 `bs_monostatic_rx_ch0`、processed batches 大於 0、recorder
drops/failures 為 0。若只有 `bs_downlink_tx` 或 profile 是 `tx_only`，該錄製沒有回波，必須修正
設定後重錄，分析器無法從 TX IQ 猜出感測 RX。

### 10.3 雙站：兩台 N310＋兩台 PC

用途是 PC-A/N310-A 作 BS TX，PC-B/N310-B 作 UE RX，同時得到 BS monostatic 與 UE bistatic。
兩台 N310 必須由同一個 clock distributor 實際提供 10 MHz 與 PPS：10 MHz 接兩台 REF IN、PPS
接兩台 PPS/TRIG IN。只有共同 10 MHz 而沒有共同 PPS，能同頻但不能完成兩裝置時間同步。

兩台 PC 各自直連本機 N310 時，兩台 N310 都可使用 `192.168.20.2`，因為它們位於不同實體
網段；不要讓同一台 PC 同時看到兩個相同 IP。兩台 PC 都需安裝相同 Git commit、UHD 與 build。

兩台 PC 的 repository root 都執行：

```bash
cp config/BS_N310_Bistatic.yaml build-release/BS.yaml
cp config/UE_N310_Bistatic.yaml build-release/UE.yaml
mkdir -p build-release/data/n310_bistatic_run001/runtime_logs
python3 -B scripts/preflight_recording.py \
  build-release/BS.yaml build-release/UE.yaml \
  --mode pair \
  --launch-dir build-release
```

兩份 YAML 的 OFDM、51.2 MS/s、2.4 GHz、122.88 MHz MCR 必須一致；clock/time 都必須是
`external/external`。用 `uhd_usrp_probe` 在兩台 PC 確認 reference/PPS 已鎖定後才可啟動。

PC-A（BS）在 `build-release`：

```bash
stdbuf -oL -eL ./BS \
  > data/n310_bistatic_run001/runtime_logs/bs.log 2>&1
```

PC-B（UE）接著在 `build-release`：

```bash
stdbuf -oL -eL ./UE \
  > data/n310_bistatic_run001/runtime_logs/ue.log 2>&1
```

PC-B 監看 `ue.log`，等到 `receiver state NORMAL`。因雙站 baseline 的 Recorder 使用
`first_payload`，PC-A 在 repository root 送下行 payload 啟動正式錄製：

```bash
python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50000 \
  --duration 30 --interval 0.001 --payload-bytes 256 \
  > build-release/data/n310_bistatic_run001/runtime_logs/downlink_sender.log 2>&1
```

本 baseline 已關閉 uplink，不需向 port 50002 送資料。傳送完成後先在 PC-B 正常停止 UE，等待
Dataset complete；再在 PC-A 正常停止 BS。檢查兩份 log 無 `[ERROR]`、overflow、reference unlock。

把 PC-B 的 `n310_bistatic_run001_ue` 整個 Dataset 複製到 PC-A 相同實驗父目錄，保留目錄內部
結構；每個 Dataset 的 `configs/` 已自包含，搬移後仍可驗證。PC-A 最終應為：

```text
build-release/data/n310_bistatic_run001/
├── n310_bistatic_run001_bs/
├── n310_bistatic_run001_ue/
├── runtime_logs/
└── analysis/
```

PC-A 執行：

```bash
python3 -B scripts/check_recording.py \
  build-release/data/n310_bistatic_run001
python3 -B scripts/analyze_sensing_recording.py \
  build-release/data/n310_bistatic_run001 \
  --mode auto \
  --output build-release/data/n310_bistatic_run001/analysis/sensing
```

雙站成功條件是 BS 有 `bs_monostatic_rx_ch0`、UE 有 `ue_bistatic`、兩端 processed batches 大於 0，
且 recorder drops/failures 為 0。實體 Run 沒有 simulation truth，Pd/Pfa/RMSE 應保持 unavailable；
已知目標距離、速度、天線座標、RF cable delay 與 calibration 要另存為實驗紀錄。

### 10.4 Config snapshot 空間

Recorder 啟動時讀取 runtime YAML，並在每個 Dataset 的 `configs/` 各保存一次 immutable copy。
每個 frame 的 metadata 只保存相對路徑與 SHA-256，不再建立逐 frame hard link／實體 copy。Loader
仍可讀舊 Dataset 的 frame-local `config/`，但新錄製不會再浪費這部分空間。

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
2. 情境必要 role 都有資料：單站為 BS monostatic；雙站為 BS monostatic＋UE bistatic；模擬為設定啟用的路徑；
3. 只有啟用通訊的情境才要求 `packet_sequence` ground truth 與至少 80% matched coverage；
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

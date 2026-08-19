## 1. 實體 N310 測試

實體模式使用 `radio_backend: uhd`，不啟動 ChannelSimulator。先閱讀以下共同安全要求，再依目的只執行 1.2 單站或 1.3 雙站；兩套流程不可混用設定檔。

最新的兩台 N310／兩台 PC／四天線、無 Power Control 到動態 Power Control 待實驗流程，請使用[USRP N310 2PC 4Antenna 實驗待辦清單](USRP_N310_2PC_4Antenna_Experiment_Checklist_zh-TW.md)。

### 1.1 共同硬體、網路與 RF 檢查

1. TX 接天線或經足夠衰減器接入量測路徑；禁止把 TX 無衰減直接接 RX。
2. OTA 必須使用允許的頻段、功率與天線；第一次測試先用 `tx_gain: -30`，經 RF 儀器確認後再逐步增加。
3. N310 SFP1 預設為 `192.168.20.2/24`。直連 PC 的網卡可設 `192.168.20.1/24`，並將雙方 MTU設成 9000；若你已更改 N310 位址，必須同步修改 YAML。
4. 檢查連線與 UHD：

```bash
ping -c 3 192.168.20.2
uhd_find_devices --args "type=n3xx,addr=192.168.20.2"
uhd_usrp_probe --args "type=n3xx,addr=192.168.20.2"
```

Probe 必須辨識為 N310，並顯示RX／TX 以及 RX2 (每台USRP)。若 streaming 出現 sequence error／overflow，先檢查 PC 與 N310 的 MTU、10 GbE link、CPU affinity 與儲存速度，不要先提高 gain。

### 1.2 單站：一台 N310＋一台 PC

用途是 `BS → Target → BS` monostatic sensing。N310 RF channel 0 負責 TX，channel 1 負責 sensing RX；一台裝置共用內部時脈，所以基線是 `clock_source: internal`、`time_source: internal`。此模式
不啟動 UE、不送 uplink，也不需要 UDP payload。

硬體接線：

- RF0 TX/RX 端接 TX 天線；
- RF1 TX/RX 端接 RX 天線；若做同軸回環，兩端之間必須有足夠衰減與隔離；
- TX/RX 天線保持已知位置與極化，記錄天線間距、目標距離與場景；
- 先關閉其他會占用 N310 的 UHD 程式。

Terminal：repository root。

```bash
cp config/BS_N310_Monostatic.yaml build/BS.yaml
mkdir -p build/data/n310_monostatic_run001 build/run/n310_monostatic_run001
python3 -B scripts/preflight_recording.py \
  build/BS.yaml \
  --mode monostatic \
  --launch-dir build
```

Preflight 必須通過，並確認 `profile: sensing_full`、`start_trigger: immediate`、一個 sensing RX、`yaml_snapshots: [BS.yaml]`。

Terminal：`~/workarea/OpenISAC_Offline/build`。

```bash
stdbuf -oL -eL ./BS \
  > run/n310_monostatic_run001/bs.log 2>&1
```

另開 Terminal 監看：

```bash
tail -F build/run/n310_monostatic_run001/bs.log
```

確認 log 沒有 `UHD overflow`、`RX timeout`、`pairing miss` 或 `[ERROR]`。收集足夠 frames 後在 BS
Terminal 按一次 `Ctrl+C`，等待 recorder flush 完成，不要直接關閉 Terminal 或 kill -9。

回 repository root 驗證與只分析單站 role：

```bash
python3 -B scripts/check_recording.py \
  build/data/n310_monostatic_run001
python3 -B scripts/analyze_sensing_recording.py \
  build/data/n310_monostatic_run001 \
  --mode monostatic \
  --output build/data/n310_monostatic_run001/analysis/sensing
```

成功條件：Dataset `complete`、roles 含 `bs_monostatic_rx_ch0`、processed batches 大於 0、recorder
drops/failures 為 0。若只有 `bs_downlink_tx` 或 profile 是 `tx_only`，該錄製沒有回波，必須修正
設定後重錄，分析器無法從 TX IQ 猜出感測 RX。

### 1.3 雙站：兩台 N310＋兩台 PC

用途是 PC-A/N310-A 作 BS TX，PC-B/N310-B 作 UE RX，同時得到 BS monostatic 與 UE bistatic。
兩台 N310 必須由同一個 clock distributor 實際提供 10 MHz 與 PPS：10 MHz 接兩台 REF IN、PPS
接兩台 PPS/TRIG IN。只有共同 10 MHz 而沒有共同 PPS，能同頻但不能完成兩裝置時間同步。

兩台 PC 各自直連本機 N310 時，兩台 N310 都可使用 `192.168.20.2`，因為它們位於不同實體
網段；不要讓同一台 PC 同時看到兩個相同 IP。兩台 PC 都需安裝相同 Git commit、UHD 與 build。

兩台 PC 的 repository root 都執行：

```bash
cp config/BS_N310_Bistatic.yaml build/BS.yaml
cp config/UE_N310_Bistatic.yaml build/UE.yaml
mkdir -p build/data/n310_bistatic_run001 build/run/n310_bistatic_run001
python3 -B scripts/preflight_recording.py \
  build/BS.yaml build/UE.yaml \
  --mode pair \
  --launch-dir build
```

兩份 YAML 的 OFDM、51.2 MS/s、2.4 GHz、122.88 MHz MCR 必須一致；clock/time 都必須是
`external/external`。用 `uhd_usrp_probe` 在兩台 PC 確認 reference/PPS 已鎖定後才可啟動。

PC-A（BS）在 `build`：

```bash
stdbuf -oL -eL ./BS \
  > run/n310_bistatic_run001/bs.log 2>&1
```

PC-B（UE）接著在 `build`：

```bash
stdbuf -oL -eL ./UE \
  > run/n310_bistatic_run001/ue.log 2>&1
```

PC-B 監看 `ue.log`，等到 `receiver state NORMAL`。因雙站 baseline 的 Recorder 使用
`first_payload`，PC-A 在 repository root 送下行 payload 啟動正式錄製：

```bash
python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50000 \
  --duration 30 --interval 0.001 --payload-bytes 256 \
  > build/run/n310_bistatic_run001/downlink_sender.log 2>&1
```

本 baseline 已關閉 uplink，不需向 port 50002 送資料。傳送完成後先在 PC-B 正常停止 UE，等待
Dataset complete；再在 PC-A 正常停止 BS。檢查兩份 log 無 `[ERROR]`、overflow、reference unlock。

把 PC-B 的 `n310_bistatic_run001_ue` 整個 Dataset 複製到 PC-A 相同實驗父目錄，保留目錄內部
結構；每個 Dataset 的 `configs/` 已自包含，搬移後仍可驗證。PC-A 最終應為：

```text
build/data/n310_bistatic_run001/
├── n310_bistatic_run001_bs/
├── n310_bistatic_run001_ue/
└── analysis/
```

PC-A 執行：

```bash
python3 -B scripts/check_recording.py \
  build/data/n310_bistatic_run001
python3 -B scripts/analyze_sensing_recording.py \
  build/data/n310_bistatic_run001 \
  --mode auto \
  --output build/data/n310_bistatic_run001/analysis/sensing
```

雙站成功條件是 BS 有 `bs_monostatic_rx_ch0`、UE 有 `ue_bistatic`、兩端 processed batches 大於 0，
且 recorder drops/failures 為 0。實體 Run 沒有 simulation truth，Pd/Pfa/RMSE 應保持 unavailable；
已知目標距離、速度、天線座標、RF cable delay 與 calibration 要另存為實驗紀錄。

### 1.4 Config snapshot 空間

Recorder 啟動時讀取 runtime YAML，並在每個 Dataset 的 `configs/` 各保存一次 immutable copy。
每個 frame 的 metadata 只保存相對路徑與 SHA-256，不再建立逐 frame hard link／實體 copy。Loader
仍可讀舊 Dataset 的 frame-local `config/`，但新錄製不會再浪費這部分空間。
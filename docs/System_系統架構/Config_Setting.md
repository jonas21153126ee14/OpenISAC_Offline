# OpenISAC YAML 設定說明

更新日期：2026-10-27。

本文件依 Config 範本的 **18 個章節**排列，區分 **BS 與 UE**，逐項列出現值、用途及可修改內容。
主要現值來自 `config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml` 與 `config/UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml`；其他正式範本及進階選項另列於對應章節，不混作目前現值。

目前雙 N310 配置是 **BS 發送下行、執行單站感測與功率最佳化；UE 接收通訊及功率配置公告；上行、ACK、UE 雙站感測關閉**。
本文核對的是本機 YAML 與程式碼，不代表已驗證遠端執行檔或硬體實際狀態。涉及兩端協議的欄位須連動修改。

### 設定檔與讀取方式

| 範本 | 用途 |
| --- | --- |
| [BS 雙 N310 動態範本](../config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml) | 本文件 BS 現值來源；下行公告及單站感測。 |
| [UE 雙 N310 動態範本](../config/UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml) | 本文件 UE 現值來源；只接收。 |
| [BS 單 N310 範本](../config/BS_N310_Monostatic_1USRP.yaml) | 無 UE，BS 單機單站感測與本機配置切換。 |
| [BS 模擬範本](../config/BS_Sim_Record.yaml) | ChannelSimulator 模擬及錄製。 |
| [UE 模擬範本](../config/UE_Sim_Record.yaml) | ChannelSimulator 模擬及錄製。 |

BS 讀取執行目錄的 `BS.yaml`，UE 讀取 `UE.yaml`；ChannelSimulator 預設讀取 `BS.yaml`，也可由第一個命令列參數指定。
YAML 頂層必須是 section map，例如 `radio:`、`rf_sampling:`、`clock_time:`、`ofdm_frame:`、`power_control:`、`sync_tracking:`、`network_output:`、`logging:`、`offline_recorder:`。未知或拼錯的鍵可能被忽略。
Power Control 操作另見 [操作文件](Power_Control/Manual_Power_Control_Simulation_zh-TW.md)。

### 章節索引

- [01 Radio Backend：訊號收發後端](#config-01)
- [02 Channel Simulator：通道模擬器](#config-02)
- [03 RF / Sampling：取樣率、頻寬及接收增益](#config-03)
- [04 USRP Device：設備連線與主時脈](#config-04)
- [05 Clock / Time Sources：頻率與時間參考](#config-05)
- [06 OFDM Frame：訊框、同步與導頻](#config-06)
- [07 Power Control：星座／功率配置與動態公告](#config-07)
- [08 CUDA：GPU 管線參數](#config-08)
- [09 Downlink：BS → UE 通訊](#config-09)
- [10 Uplink：UE → BS 通訊](#config-10)
- [11 Sync / Tracking：同步與時脈追蹤](#config-11)
- [12 Sensing：感測接收與 Range–Doppler](#config-12)
- [13 Measurement：內建量測模式](#config-13)
- [14 Network Output：資料輸入、結果輸出與控制埠](#config-14)
- [15 CPU Cores：CPU 配置與執行緒綁定](#config-15)
- [16 Logging：日誌等級與模組篩選](#config-16)
- [17 Runtime / Debug：執行期間預設輸出](#config-17)
- [18 Offline Recorder：離線資料錄製](#config-18)

<a id="config-01"></a>

## 01 Radio Backend：訊號收發後端

BS、UE 相同。

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `radio_backend` | `uhd` | 透過 UHD 使用實體 USRP。 | `uhd`＝實體設備；`sim`＝共享記憶體通道模擬器。 |

改成 `sim` 時，BS、UE 都要配合，並提供下一章的模擬設定、執行 ChannelSimulator。

<a id="config-02"></a>

## 02 Channel Simulator：通道模擬器

**BS、UE 本章皆只有註解，沒有設定欄位。**

目前使用 `uhd`，因此沒有模擬通道、模擬雜訊、模擬目標等參數生效。若切換成 `sim`，可從 `BS_Sim_Record.yaml`、`UE_Sim_Record.yaml` 的 `simulation:` 章節取得完整配置。

### 其他正式範本的 simulation 欄位

以下欄位位於 `simulation:`，供模擬範本使用；不是目前雙 N310 UHD 範本的現值。只有 `radio_backend: sim` 時生效。

| 鍵 | 說明 |
| --- | --- |
| `session` | 共享記憶體命名空間；BS、UE、ChannelSimulator 必須完全相同。 |
| `enable_comm_rx` | 產生 BS→UE 通訊接收流。 |
| `enable_sensing_rx` | 產生感測接收流。 |
| `enable_uplink` | 建立 UE→BS uplink 路徑；必須與 `uplink.enabled` 配合。 |
| `pacing_enabled` | 依真實 sample time 節流；關閉後盡可能快速執行。 |
| `noise_power_dbfs` | 每個 RX 通道的 AWGN 功率，單位 dBFS。 |
| `snr_control_enable` | 先縮放 clean signal，再加入 AWGN，使其接近指定 SNR。 |
| `target_snr_db` | `snr_control_enable` 開啟時的目標 SNR。 |
| `control_port` | ChannelSimulator runtime control 的 ZMQ ROUTER port。 |
| `cfo_hz` | 注入的初始 BS→UE CFO；uplink 會依 reciprocal 關係處理。 |
| `sample_rate_offset_ppm` | UE sample clock 相對 BS 的 SFO，單位 ppm。 |
| `timing_offset_samples` | 額外注入的整數 sample delay。 |
| `array_spacing_m` | ULA 實體陣元距離，公尺；大於 0 時優先使用。 |
| `array_spacing_lambda` | 舊式波長倍數間距；只在 `array_spacing_m <= 0` 時使用。 |
| `ring_capacity_samples` | 每條共享記憶體 ring 可容納的 complex samples。 |
| `steering_override_file` | 可選 steering matrix 檔案；空字串代表由 target angle 計算。 |
| `comm_multipath_taps` | 通訊 TDL taps；空陣列代表單一路徑 unit tap。 |
| `targets` | 單站感測 targets。 |
| `bistatic_targets` | 雙站感測 targets；空陣列時沿用 `targets`。 |

`comm_multipath_taps[]` 欄位：`delay_samples`、`gain_db`、`phase_deg`。
`targets[]`／`bistatic_targets[]` 欄位：`range_m`、`velocity_mps`、`gain_db`、`angle_deg`。

<a id="config-03"></a>

## 03 RF / Sampling：取樣率、頻寬及接收增益

**BS、UE 共用欄位**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---:|---|---|
| `sample_rate` | `30720000` | 複數 I/Q 取樣率，30.72 MS/s。 | 主時脈支援的取樣率，例如目前 122.88 MHz 主時脈下的 `15360000`、`30720000`、`61440000`。 |
| `bandwidth` | `30720000` | 要求硬體設定的類比濾波頻寬，30.72 MHz。 | N310 公開範圍為 `20000000`～`100000000` Hz，實際依 UHD／設備回報。 |

BS、UE 的 `sample_rate` 必須一致。`bandwidth` 調整濾波器，**不會直接改變取樣率**。[Ettus 取樣率與設備範圍](https://kb.ettus.com/N300/N310_Getting_Started_Guides)

**UE 額外欄位**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---:|---|---|
| `rx_agc_enable` | `false` | 是否由程式自動調整硬體接收增益。 | `false`＝固定；`true`＝自動調整。 |
| `rx_agc_low_threshold_db` | `14.0` | 平滑後延遲頻譜峰值偏低時，增加增益。 | 數值，必須小於上門檻。 |
| `rx_agc_high_threshold_db` | `16.0` | 峰值偏高時，降低增益。 | 數值，必須大於下門檻。 |
| `rx_agc_max_step_db` | `1.0` | 一次最多調整 1 dB。 | 正數，例如 `0.5`、`1`、`2`。 |
| `rx_agc_update_frames` | `4` | AGC 更新檢查間隔。 | 正整數，例如 `1`、`4`、`8`。 |
| `rx_gain` | `40` | 固定接收增益；啟用 AGC 時為起始增益。 | 設備允許的增益；N310 預設 UHD 範圍通常為 `0`～`75` dB，以設備回報為準。 |

目前 UE 使用**固定 40 dB**。14／16 dB 是內部延遲頻譜指標，不是接收功率 dBm。[N310 增益範圍](https://kb.ettus.com/N300/N310_Getting_Started_Guides)

<a id="config-04"></a>

## 04 USRP Device：設備連線與主時脈

BS、UE 都設定：

```yaml
device_args: "type=n3xx, addr=192.168.20.2, master_clock_rate=122.88e6, num_recv_frames=2048, num_send_frames=2048"
```

`usrp_device.device_args` 是一個字串，裡面包含以下子設定：

| 子設定 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `type` | `n3xx` | 尋找 N3xx 系列設備。 | 使用 N310 時維持 `n3xx`；換硬體才改設備類型。 |
| `addr` | `192.168.20.2` | 該主機連接的 USRP IP。 | 實際設備 IP。 |
| `master_clock_rate` | `122.88e6` | USRP 主時脈，122.88 MHz。 | N310 支援 `122.88e6`、`125e6`、`153.6e6`；須重新配合取樣率。 |
| `num_recv_frames` | `2048` | UHD 接收傳輸緩衝區數量。 | 正整數，實際支援及效果依傳輸實作。 |
| `num_send_frames` | `2048` | UHD 發送傳輸緩衝區數量。 | 正整數，實際支援及效果依傳輸實作。 |

BS、UE 分別接在**不同 PC 的隔離網路**，因此兩台設備可以都用 `192.168.20.2`。這裡的 `frames` 是 UHD 傳輸緩衝單位，與 OFDM frame 不同。[主時脈規格](https://files.ettus.com/manual/page_usrp_n3xx.html)、[UHD 緩衝參數](https://files.ettus.com/manual/page_transport.html)

<a id="config-05"></a>

## 05 Clock / Time Sources：頻率與時間參考

BS、UE 的 YAML 相同：

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `clock_source` | `internal` | 頻率參考來自設備內部。 | `internal`、`external`、`gpsdo`。 |
| `time_source` | `internal` | PPS／時間參考來源。 | `internal`、`external`、`gpsdo`；White Rabbit 特殊配置另有 `sfp0`。 |

一般組合：

| 組合：clock／time | 意義 |
|---|---|
| `internal / internal` | 各設備使用本地參考。 |
| `external / internal` | 使用外部頻率參考，時間仍為本地。 |
| `external / external` | 使用外部頻率參考及 PPS。 |
| `gpsdo / gpsdo` | 使用設備 GPSDO。 |

外部參考必須配合實際接線及設備支援。[Ettus 同步來源說明](https://files.ettus.com/manual/page_usrp_n3xx.html#n3xx_sync)

正式格式使用 `clock_time.clock_source` 與 `clock_time.time_source`。UE 仍相容舊格式 `usrp_device.clock_source`、`usrp_device.time_source`，但只在 `clock_time` 缺少相應欄位時才回退讀取舊值。

**BS／UE 的實際程式差異：**

- **BS：**會套用 `clock_source` 與 `time_source`。
- **UE：**會讀取兩個欄位，但目前建立設備時將 `time_source` 傳成空字串；**只修改 UE YAML 的 `time_source`，不能代表已套用外部 PPS**。[UE 程式位置](../src/UE.cpp)

<a id="config-06"></a>

## 06 OFDM Frame：訊框、同步與導頻

**BS、UE 共用欄位**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---:|---|---|
| `fft_size` | `1024` | 每個 OFDM symbol 的 FFT 點數／頻域格點數。 | 合適的正整數，常用 `512`、`1024`、`2048`；須連動導頻位置、資源配置及感測 FFT。 |
| `cp_length` | `128` | 每個 symbol 的循環字首長度，單位 samples。 | 一般選小於 FFT 的非負整數，例如 `64`、`128`、`256`。 |
| `sync_pos` | `1` | 主要同步 symbol 的索引，從 0 起算。 | frame 內的有效索引；目前還須保留前、後各一個同步／訓練位置。 |
| `enable_sec_sync_symbol` | `true` | 在 `sync_pos-1` 放第二個同步 symbol。 | `true`／`false`；開啟時須有前一個 symbol。 |
| `enable_cfo_training_sequence` | `true` | 在 `sync_pos+1` 放 CFO 訓練 symbol。 | `true`／`false`；開啟時該位置須在 frame 內。 |
| `cfo_training_period_samples` | `16` | CFO 訓練波形的重複週期。 | 必須大於 0、小於 FFT，且整除 FFT；例如 `8`、`16`、`32`。 |
| `num_symbols` | `100` | 每個通訊 frame 有 100 個 OFDM symbols。 | 正整數；同步、導頻及上下行區域均須落在範圍內。 |
| `sensing_symbol_num` | `100` | 每批感測處理累積的 symbols 數。 | 正整數，例如 `64`、`100`、`128`；可跨多個通訊 frame 累積。 |
| `zc_root` | `29` | Zadoff–Chu 同步序列的 root。 | 適合序列長度且與長度互質的整數；兩端一致。 |
| `pilot_positions` | 下列 16 個索引 | 梳狀導頻所在的子載波位置。 | 有效子載波索引陣列；兩端一致。 |
| `midframe_pilot_symbols` | `[20,40,60,80]` | frame 中額外插入的 BPSK 導頻 symbols。 | 有效 symbol 索引陣列；`[]` 表示不插入，避免與同步／上行區域重疊。 |
| `midframe_pilot_seed` | `1296453708` | 產生固定 BPSK 導頻的亂數種子。 | 32 位元無號整數；BS、UE 必須相同。 |
| `pilot_frame_id_enabled` | `false`（1104 Pilot 組為 `true`） | 在 symbol 4 加入 session／frame ID／CRC 的 BPSK 導頻標記，以 symbol 3 參考解碼，供跨電腦離線配對。 | 只允許零 payload、關閉 power control／Uplink、symbols 3／4 全部為 sensing pilots，且至少 880 個非 comb 子載波；兩端一致並須重編。目前由 `scripts/check_pilot_recording.py` 從錄製 grid 解碼。 |

目前 `pilot_positions`：

```yaml
[571, 631, 692, 752, 812, 872, 933, 993,
 29, 89, 150, 210, 270, 330, 391, 451]
```

目前 symbol `0、1` 用於同步，`2` 用於 CFO 訓練。依目前取樣率、FFT、CP，**子載波間距為 30 kHz，每個通訊 frame 為 3.75 ms**。

**UE 額外欄位**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---:|---|---|
| `frame_queue_size` | `128` | 等待解調的 RX frame 佇列容量。 | 正整數，例如 `32`、`64`、`128`；增加容量也增加記憶體及可能的排隊延遲。 |

### 其他範本與進階資源配置

| 鍵 | 說明 |
| --- | --- |
| `data_resource_blocks` | 指定 payload／sensing-pilot 的矩形資源區。 |
| `mask_blocks` | 指定 sensing mask 的矩形資源區。 |

每個 block 必須有 `symbol_start`、`symbol_count`、`subcarrier_start`、`subcarrier_count`。
`data_resource_blocks[]` 可另有 `kind: payload` 或 `sensing_pilot`；`mask_blocks` 不使用 `kind`。

`resource_preview:` 是獨立的頂層 section。索引從 0 起算，資源範圍須落在 frame 與 FFT 內，並與同步、導頻及 duplex 配置相容。

| 額外欄位 | 適用 | 說明與可改內容 |
| --- | --- | --- |
| `ofdm_frame.dc_null_active_subcarriers` | BS／UE | `0` 保留完整頻域；`fft_size-1` 僅空出 DC；其他非零值須為小於 FFT 的偶數，使用對稱正負頻帶。兩端須一致，導頻須位於有效頻帶。 |

1104 純 Pilot 使用 `896`（FFT 1024），以 DC／邊緣保護頻帶降低獨立時鐘重取樣的失真；有效頻寬約 26.88 MHz。通道只在有效子載波判定，null bins 不代表量測到零通道。Pilot frame ID 解碼器亦依此 mask 選擇 880 個非 comb 子載波。


<a id="config-07"></a>

## 07 Power Control：星座／功率配置與動態公告

目前流程為：**BS 使用單站感測 CSI 產生配置，再透過下行公告；UE 接收並套用，不回 ACK。**

**兩端模式與公告設定**

| 欄位 | BS／UE 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `enabled` | `true / true` | Power Control 總開關。 | `true`／`false`；關閉時也須關閉 optimizer、dynamic。 |
| `optimizer_enabled` | `true / false` | BS 執行最佳化，UE 不執行。 | BS 可開關；UE 應維持 `false`。 |
| `dynamic_enabled` | `true / true` | 執行期間接收／切換動態配置。 | `true`／`false`；改成固定模式需另提供固定 plan。 |
| `dynamic_announcement_only` | `true / true` | 不等待 UE ACK 的單向公告模式。 | `true`＝單向公告；`false`＝需配合上行及 ACK 模式。 |
| `dynamic_announcement_interval_frames` | `16 / 16` | BS 公告間隔。 | 正整數，例如 `8`、`16`、`32`。 |
| `dynamic_maximum_announcement_retries` | `0 / 0` | 公告次數上限；0 為不限。 | **目前單向模式必須為 `0`**；ACK 模式可設定正整數上限。 |
| `dynamic_minimum_announcements` | `3 / 3` | BS 切換前至少送出的公告次數。 | 單向模式須為正整數。 |
| `dynamic_announcement_guard_frames` | `64 / 64` | 達到最低公告次數後，額外等待的 frame 數。 | 單向模式須為正整數。 |

公告發送間隔、最低次數及等待時間主要由 BS 控制；UE 不會因此主動發送公告。

**BS 的最佳化模型**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---:|---|---|
| `optimizer_sensing_mode` | `auto` | 最佳化目標跟隨實際感測接收器。 | `auto`、`RF`、`MF`。 |
| `optimizer_sensing_csi_source` | `monostatic` | 使用 BS 單站感測 CSI。 | `monostatic`＝實測感測 CSI；`analytic`＝解析模型，須配合其他模式設定。 |
| `optimizer_monostatic_only` | `true` | 動態 BS 依 `uplink.enabled` 自動決定；Uplink 開啟必須使用通訊 CSI。 | 關閉上行時為單站感測；standalone 另行保留。 |
| `optimizer_standalone_monostatic` | `false` | 目前有 UE 接收公告，不是 BS 單機運作。 | `true`＝無 UE、本機切換；需改成 standalone 的配套設定。 |
| `optimizer_average_power` | `1.0` | 平均相對線性功率限制。 | 正數；不是瓦特或 dBm。 |
| `optimizer_peak_power` | `4.0` | 每個子載波的相對功率上限。 | 不小於平均功率，例如平均為 1 時可設 `2`、`4`。 |
| `optimizer_minimum_average_rate` | `4.0` | 波形設計的最低平均星座位元數。 | 非負數，不能超過候選星座上限，且須有可行解。 |
| `optimizer_ber_threshold` | `0.0001` | 最佳化模型的 BER 門檻。 | `0 < 值 < 0.5`，例如 `1e-3`、`1e-4`。 |
| `optimizer_communication_noise` | `0.0094`（預設） | 上行互易性模型的線性雜訊功率。 | 下行回傳改用 UE 實測雜訊；關閉 Uplink 不施加 BER 約束。 |
| `optimizer_sensing_noise` | `0.0094` | 感測模型中的獨立線性雜訊功率。 | 正數，須依接收訊號尺度校準。 |
| `optimizer_coherent_symbols` | `100` | Dense 模式自動跟隨 `ofdm.sensing_symbol_num`。 | 同時採用 Hamming 窗的等效相干係數；compact mask 保留此設定。 |
| `optimizer_max_solve_ms` | `200` | 背景求解時間預算，超時保留既有方案。 | 非負數；0 不限制；不含 waveform 準備與公告時間。 |
| `optimizer_bilevel_max_iterations` | `100` | 雙層最佳化最大迭代次數。 | 正整數；增加通常提高計算量。 |
| `optimizer_dual_search_rate_samples` | `31` | rate 搜尋的取樣點數。 | 整數，至少 `2`。 |
| `optimizer_dual_search_power_samples` | `41` | power 搜尋的取樣點數。 | 整數，至少 `2`。 |

**關閉 Uplink 時完全跳過通訊 BER 約束，沒有極低假設雜訊。**開啟後由 `optimizer_communication_csi_source` 選擇互易性或下行回傳；模型 BER 不是實測 BER，最低率也不是實際吞吐量。[CSI 尺度、限制與事件](Power_Control/README.md#通訊-csi-來源重新啟動生效)

**BS 的 CSI 與更新管理**

兩端來源須一致，修改 YAML 後重啟；關閉 Uplink 時下列通訊來源不參與求解。

| 欄位 | 預設 | 用途 |
|---|---|---|
| `optimizer_communication_csi_source` | `uplink_reciprocity` | 或 `downlink_feedback`；不自動混用。 |
| `csi_feedback_interval_frames` | `128` | 下行探測間隔與 UE 回傳頻率限制。 |
| `communication_csi_max_age_frames` | `512` | 通訊 CSI 最大空中幀年齡。 |
| `communication_csi_max_age_ms` | `2000` | 通訊 CSI 最大時間，含求解與等待生效。 |
| `csi_feedback_group_size` | `16` | 每組最小通道功率；FFT1024 回傳 344 bytes。 |

下行回傳須 `experiment_tx_rms=0`，不套用下列通訊 CSI 正規化／EWMA；感測 CSI 仍使用原設定。配置／增益不符或逾期時保留已生效方案，詳細尺度與測試方式見 [Power Control](Power_Control/README.md)。

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---:|---|---|
| `csi_ewma_alpha` | `0.25` | CSI 平滑時，新觀測的權重。 | `(0,1]`；較大反應快，較小平滑強。 |
| `csi_min_observations` | `8` | 至少累積多少筆 CSI 才產生第一份快照。 | 正整數。 |
| `optimizer_update_interval_frames` | `128` | 更新間隔；目前 accumulator 依收到的 CSI 觀測數計數。 | 正整數；不能直接保證每 128 個空中 frame 都完成最佳化。 |
| `csi_normalize_mean_gain` | `true` | 將 CSI 平均功率增益正規化。 | `true`／`false`。 |
| `csi_target_mean_gain` | `1.0` | 正規化後的目標平均增益。 | 正數；僅在正規化開啟時有作用。 |
| `csi_channel_gain_floor` | `0.000001` | 避免通道功率增益過小的數值下限。 | 正數。 |
| `optimizer_monostatic_channel` | `0` | 選取第幾條設定的感測通道作為 CSI 來源。 | 有效感測通道索引；目前只有 `0`。 |
| `optimizer_joint_csi_max_age_frames` | `128`（預設） | Joint 模式中兩種 CSI 允許的 frame 年齡差。 | 正整數；開啟 Uplink 且使用 monostatic CSI 時執行配對檢查。 |
| `optimizer_activation_lead_frames` | `64` | 候選配置預定生效時間的提前量。 | 非負整數；實際切換還受公告次數及 guard 限制。 |
| `optimizer_plan_id_base` | `3000` | 動態配置 ID 起點。 | 正整數。 |

### 固定配置及其他模式

以下為其他範本或固定配置使用的欄位，並非目前動態範本的現值。固定 plan 使用 `enabled: true`、`optimizer_enabled: false`、`dynamic_enabled: false`，BS／UE 的固定 plan 須一致。

| 鍵 | 說明 |
| --- | --- |
| `plan_id` | 固定 plan ID。 |
| `activation_frame` | 固定 plan 必須為 0。 |
| `minimum_average_rate` | 固定 plan 契約中的最低平均 rate。 |
| `ber_threshold` | 固定 plan 契約中的 BER 門檻。 |
| `coherent_symbols` | 固定 plan 使用的 coherent symbol 數。 |
| `default_constellation` | 未覆寫 subcarrier 的星座。 |
| `default_power_linear` | 未覆寫 subcarrier 的正數相對線性功率。 |
| `constellations` | 長度必須等於 `fft_size` 的完整星座名稱陣列。 |
| `power_linear` | 長度必須等於 `fft_size` 的完整正數功率陣列。 |
| `allocations` | 分段覆寫陣列；每段指定星座、功率及 subcarrier 範圍。 |

支援星座：`QPSK`、`16QAM`、`64QAM`、`256QAM`、`8APSK`、`16APSK`、`32APSK`、
`A-64APSK`、`B-64APSK`、`C-64APSK`、`D-16APSK`、`E-16APSK`、`F-16APSK`、
`B-64APSK-offset`、`C-64APSK-offset`、`D-16APSK-offset`。
每個 `allocations[]` 必須有 `constellation`、`power_linear`，以及 `subcarriers: [...]` 或
`first_subcarrier`＋`last_subcarrier`。

### 其他 optimizer 參數

| 欄位 | 說明與可改內容 |
| --- | --- |
| `optimizer_clutter_power_other` | 最佳化模型的其他 clutter 功率；有限正數。 |
| `optimizer_bilevel_step_power`／`optimizer_bilevel_step_rate` | 雙層搜尋的 power／rate 步長；有限正數。 |
| `optimizer_dual_search_mf_rate_max`／`optimizer_dual_search_rf_rate_max` | MF／RF 搜尋的 rate 上限；有限正數。 |
| `optimizer_allowed_constellations` | 限制候選星座；非空、無重複且名稱有效的陣列。 |
| `optimizer_power_policy` | `optimized` 執行功率最佳化；`uniform` 使用等功率限制。 |
| `experiment_tx_rms` | 實驗 TX RMS 設定，範圍 `[0,1]`；具體實驗還須符合數位峰值與功率檢查。 |

兩端 `uplink.enabled` 必須一致：開啟採通訊 CSI 與 ACK；關閉則跳過 BER 約束並自動使用單向公告（payload ARQ 仍須關閉）。BS 自動決定 `optimizer_monostatic_only`，兩端自動決定 `dynamic_announcement_only`。單機 standalone 僅允許關閉上行，在 BS 本地切換、不依賴 UE。APSK 採 AWGN 位元聯集上界查表；這是模型限制，不能當成實測 UE BER 保證。


<a id="config-08"></a>

## 08 CUDA：GPU 管線參數

**先釐清目前實作：這個 checkout 的 BS／UE 使用 CPU 處理路徑；以下 CUDA 欄位有解析與數值檢查，但目前沒有接到 CUDA 執行管線。**因此 `cuda_ldpc_decoder_backend: gpu` 不代表目前真的使用 GPU。[UE CPU 初始化](../src/UE.cpp)、[建置設定](../CMakeLists.txt)

以下是欄位定義及解析器接受範圍：

| 角色 | 欄位 | 目前值 | 定義／可改內容 |
|---|---|---:|---|
| BS | `cuda_mod_pipeline_slots` | `3` | CUDA 調變管線槽數；正整數。 |
| UE | `cuda_demod_pipeline_slots` | `3` | CUDA 解調管線槽數；正整數。 |
| UE | `cuda_ldpc_decoder_backend` | `gpu` | CUDA 解調路徑所選 LDPC 後端；`gpu`／`cpu`。 |
| UE | `cuda_ldpc_worker_buffers` | `3` | 非同步 LDPC 工作緩衝數；至少 `2`。 |
| UE | `cuda_ldpc_cross_frame_flush_frames` | `2` | 批次解碼前最多累積的 frames；正整數。 |
| UE | `cuda_ldpc_cross_frame_flush_us` | `1000` | 批次最長等待時間，微秒；非負數。 |

### CPU LDPC 的獨立設定

以下位於 `ldpc:`，與上面的 CUDA 保留欄位分開。

| 鍵 | 說明 |
| --- | --- |
| `fixed_point` | 使用 int16 fixed-point layered-NMS decoder；false 為 float32。 |
| `fixed_point_scale` | demapper LLR 轉 int16 前的 2 的次方倍率。 |

<a id="config-09"></a>

## 09 Downlink：BS → UE 通訊

本章的 `center_freq` 是 RF 中心頻率；與第 03 章的取樣率不同。

**BS：發射端**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `center_freq` | `3500000000` | 下行中心頻率，3.5 GHz。 | N310 支援頻段內的 Hz 值，UE 必須相同。 |
| `tx_gain` | `0` | 發射鏈增益設定。 | UHD 支援的增益值；N310 預設範圍通常為 `0`～`65` dB，並非輸出功率 dBm。 |
| `tx_channel` | `0` | 使用的 USRP TX 通道。 | 有效通道索引；N310 通常為 `0`～`3`。 |
| `tx_device_args` | `""` | TX 專用設備設定。 | 空字串＝沿用第 04 章；也可填另一組合法 UHD args。 |
| `tx_clock_source` | `""` | TX 專用頻率參考。 | 空字串＝沿用全域；或設備支援的 clock source。 |
| `tx_time_source` | `""` | TX 專用時間參考。 | 空字串＝沿用全域；或設備支援的 time source。 |
| `wire_format_tx` | `sc16` | 主機與 USRP 間的 I/Q 傳輸格式。 | 目前 N310 標準路徑使用 `sc16`。 |
| `arq_enabled` | `false` | 下行封包是否啟用確認及重傳。 | `true`／`false`；目前單向公告模式須維持關閉。 |
| `arq_window_packets` | `256` | 同時等待確認的封包窗口。 | `1`～`32767`。 |
| `arq_retransmit_timeout_ms` | `100` | 等待 ACK 超時多久後重傳。 | 非負整數毫秒；`0` 使用預設值。 |
| `arq_max_retries` | `5` | 最大重傳次數。 | 非負整數；`0` 不限制次數。 |

N310 規格頻段為 10 MHz～6 GHz；增益與通道仍以設備回報為準。[N310 規格](https://files.ettus.com/manual/page_usrp_n3xx.html)、[UHD 增益範圍](https://kb.ettus.com/N300/N310_Getting_Started_Guides)

**UE：接收端**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `center_freq` | `3500000000` | 下行接收中心頻率。 | 與 BS 下行頻率一致。 |
| `rx_wire_format` | `sc16` | 接收 I/Q 的線上格式。 | 目前 N310 標準路徑使用 `sc16`。 |
| `rx_channel` | `0` | 接收使用的 USRP 通道。 | 有效 RX 通道索引，N310 通常為 `0`～`3`。 |
| `equalizer_mode` | `mmse` | 通訊等化方法。 | `mmse`＝納入雜訊因素；`zf`＝直接反轉通道。 |
| `channel_tracking_mode` | `pilot_phase` | 利用每個 symbol 的導頻追蹤相位。 | `pilot_phase`／`disabled`。 |
| `equalizer_mag_floor` | `1e-6` | 通道反轉時的通道功率下限。 | 正數；避免通道接近零時過度放大。 |
| `channel_tracking_min_pilot_snr` | `0.0001` | 導頻追蹤所接受的最小殘差權重。 | 正數；程式使用線性指標，不是直接填 dB。 |
| `arq_enabled` | `false` | 下行接收端 ARQ。 | 與 BS 配合；目前維持關閉。 |
| `arq_ordered_delivery` | `false` | 是否等待缺失封包後按序交付。 | `true`／`false`。 |
| `arq_window_packets` | `256` | 接收／重排序窗口。 | `1`～`32767`。 |
| `arq_feedback_interval_ms` | `10` | ACK 回報的最小間隔。 | 非負整數毫秒。 |

**格式註解修正：**YAML 雖寫 `sc16/sc8`，但 Ettus 的標準支援表中，N3xx 使用 `sc16`；`sc8` 列於 B2xx、N2xx，不能直接套到目前 N310。[官方 OTW 格式表](https://files.ettus.com/manual/page_configuration.html)

### BS 額外的 downlink_pipeline 設定

以下為獨立頂層 `downlink_pipeline:` 的可選參數，容量使用正整數。

| 鍵 | 說明 |
| --- | --- |
| `tx_circular_buffer_size` | BS frame circular buffer 容量。 |
| `data_packet_buffer_size` | encoded packet buffer 容量。 |

<a id="config-10"></a>

## 10 Uplink：UE → BS 通訊

**目前兩端 `enabled: false`，本章的收發、eRTM 及 ARQ 參數都未啟動對應功能。**

**共用配置**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `enabled` | `false` | 上行總開關。 | `true`／`false`；啟用須調整目前 Power Control 單向模式。 |
| `duplex_mode` | `tdd` | 上下行雙工方式。 | `tdd`＝分時；`fdd`＝分頻，另需配置上行中心頻率。 |
| `symbol_start` | `0` | TDD 上行窗口起始 symbol。 | frame 內有效索引。 |
| `symbol_count` | `0` | TDD 上行窗口長度。 | 非負整數；`0`＝不保留上行窗口。 |
| `guard_symbols` | `0` | 上行窗口起始處的切換保護 symbols。 | 非負整數，不能占滿需要傳資料的上行窗口。 |
| `ertm_to_enable` | `false` | 啟用 eRTM 時間偏移估計及相關訊息。 | `true`／`false`；需要配套的雙向鏈路。 |
| `ertm_report_interval_frames` | `32` | BS eRTM 報告週期。 | 正整數 frames。 |

**BS：上行接收端**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `bs_dl_ul_timing_diff` | `50` | 上行接收窗口相對 BS 下行基準的 sample 偏移。 | 整數 samples，依收發時序校正。 |
| `rx_channel` | `0` | 接收上行的 USRP 通道。 | 有效通道索引。 |
| `rx_wire_format` | `sc16` | 上行接收 I/Q 格式。 | 目前 N310 使用 `sc16`。 |
| `rx_device_args` | `""` | 上行 RX 的設備覆寫。 | 空字串＝沿用 TX／共用設備；或合法 UHD args。 |
| `rx_clock_source` | `""` | 上行 RX 頻率參考覆寫。 | 空字串＝繼承；或支援的來源。 |
| `rx_time_source` | `""` | 上行 RX 時間參考覆寫。 | 空字串＝繼承；或支援的來源。 |
| `rx_agc_enable` | `false` | 上行接收增益自動調整。 | `true`／`false`。 |
| `rx_agc_low_threshold_db` | `14.0` | 增加增益的低門檻。 | 小於 high threshold 的數值。 |
| `rx_agc_high_threshold_db` | `16.0` | 降低增益的高門檻。 | 大於 low threshold 的數值。 |
| `rx_agc_max_step_db` | `1.0` | 每次最大增益調整。 | 正數 dB。 |
| `rx_agc_update_frames` | `4` | AGC 更新檢查間隔。 | 正整數。 |
| `arq_enabled` | `false` | 上行接收端 ARQ。 | `true`／`false`，須與 UE 配合。 |
| `arq_ordered_delivery` | `false` | 上行封包按序交付。 | `true`／`false`。 |
| `arq_window_packets` | `256` | 上行接收／排序窗口。 | `1`～`32767`。 |
| `arq_feedback_interval_ms` | `10` | ACK 最小回報間隔。 | 非負整數毫秒。 |

**UE：上行發射端**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `idle_waveform` | `random_qpsk` | 上行沒有 payload 時的填充波形。 | `random_qpsk`＝隨機 QPSK；`zero`＝零值。 |
| `ue_timing_advance` | `50` | UE 上行 TX 相對接收 frame 基準的提前量。 | 整數 samples，與 BS 接收時序配合。 |
| `ertm_timing_metric` | `delay_magnitude` | eRTM 延遲估計方式。 | `delay_magnitude`／`maximum_likelihood`。 |
| `ertm_delay_oversample_factor` | `10` | eRTM 延遲頻譜過取樣倍率。 | `1`～`128` 的整數。 |
| `ertm_dl_rf_delay_samples` | `67.0` | 已校正的下行 RF 鏈延遲。 | 實數 samples，依校正結果填寫。 |
| `ertm_ul_rf_delay_samples` | `67.0` | 已校正的上行 RF 鏈延遲。 | 實數 samples，依校正結果填寫。 |
| `ertm_debug_output_enabled` | `false` | 輸出 eRTM 除錯頻譜。 | `true`／`false`。 |
| `tx_gain` | `0` | UE 上行發射增益。 | 設備支援的 dB 設定。 |
| `tx_channel` | `0` | UE 上行 TX 通道。 | 有效 TX 通道索引。 |
| `wire_format_tx` | `sc16` | 上行 TX I/Q 傳輸格式。 | 目前 N310 使用 `sc16`。 |
| `arq_enabled` | `false` | 上行發送端 ARQ。 | 與 BS 上行接收設定配合。 |
| `arq_window_packets` | `256` | 等待確認的上行封包窗口。 | `1`～`32767`。 |
| `arq_retransmit_timeout_ms` | `100` | 上行重傳 timeout。 | 非負整數毫秒；`0` 使用預設值。 |
| `arq_max_retries` | `5` | 上行最大重傳次數。 | 非負整數；`0` 不限制。 |

### 其他上行接收與除錯設定

| 欄位 | 適用 | 說明與可改內容 |
| --- | --- | --- |
| `center_freq` | BS／UE | FDD 上行中心頻率，填設備支援的 Hz 值；TDD 忽略此覆寫。 |
| `rx_gain` | BS | 上行固定 RX 增益，填硬體支援的 dB 值。 |
| `equalizer_mode`／`channel_tracking_mode` | BS | 上行等化器 `zf`／`mmse`，追蹤 `disabled`／`pilot_phase`。 |
| `equalizer_mag_floor`／`channel_tracking_min_pilot_snr` | BS | 上行通道反轉及導頻追蹤下限，均為有限正數。 |
| `debug_self_channel` | UE | 本機 TX 洩漏通道估計開關，`true`／`false`。 |
| `debug_self_scan_spectrum` | UE | 本機 ZC 掃描頻譜開關，須先啟用 `debug_self_channel`。 |
| `debug_self_scan_slice_samples` | UE | 保留的相關 samples 數；`0` 使用一個 OFDM symbol 長度，或正整數。 |


<a id="config-11"></a>

## 11 Sync / Tracking：同步與時脈追蹤

**BS 不讀取本章；以下全部是 UE 設定。**

目前是：**軟體同步＋獨立時脈 CFO／SRO 補償；外接 OCXO 控制關閉。**

**主要同步設定**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `independent_clock_tracking` | `true` | 使用數位頻率補償及分數取樣率修正，追蹤兩台獨立時脈。 | `true`／`false`；開啟時要求 software sync 開、hardware sync 關。 |
| `clock_tracking_update_frames` | `8` | CFO／SRO 追蹤更新週期。 | 目前驗證範圍 `1`～`64`。 |
| `clock_cfo_ema_alpha` | `0.25` | CFO 平滑的新觀測權重。 | `(0,1]`。 |
| `clock_sro_ema_alpha` | `0.10` | 取樣率偏差平滑的新觀測權重。 | `(0,1]`。 |
| `clock_max_sro_ppm` | `200.0` | 容許的最大取樣率偏差幅度。 | `0 < 值 ≤ 1000` ppm。 |
| `sync_queue_size` | `64` | 同步搜尋資料佇列容量。 | 正整數。 |
| `sync_cfo_alias_search_range_hz` | `100000` | CFO alias 搜尋的最大絕對頻偏。 | 非負有限數，單位 Hz。 |
| `reset_hold_s` | `0.5` | 延遲持續異常多久後強制重新同步。 | 正數秒。 |
| `software_sync` | `true` | 啟用軟體同步追蹤。 | `true`／`false`；目前獨立時脈追蹤要求為 `true`。 |
| `predictive_delay` | `false` | 依 CFO 推算延遲補償的舊路徑。 | `true`／`false`；**目前 independent tracking 開啟時會強制設為 `false`**。 |
| `desired_peak_pos` | `20` | 對齊後期望的延遲峰值 sample 位置。 | 合理的整數 sample 位置，須配合 CP 及通道延遲。 |

**外接 OCXO 控制**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `hardware_sync` | `false` | 啟用外接序列埠 OCXO 控制器。 | `true`／`false`；不是第 05 章的 external clock 開關。 |
| `hardware_sync_tty` | `/dev/ttyUSB0` | OCXO 控制器的序列埠路徑。 | 實際可用裝置路徑。 |
| `ocxo_pi_kp_fast` | `30.0` | 快速階段 PI 比例增益。 | 非負數。 |
| `ocxo_pi_ki_fast` | `1.0` | 快速階段 PI 積分增益。 | 非負數。 |
| `ocxo_pi_kp_slow` | `30.0` | 慢速階段比例增益。 | 非負數。 |
| `ocxo_pi_ki_slow` | `0.05` | 慢速階段積分增益。 | 非負數。 |
| `ocxo_pi_switch_abs_error_ppm` | `0.0002` | 進入慢速階段的誤差門檻。 | 非負 ppm 值。 |
| `ocxo_pi_switch_hold_s` | `60.0` | 誤差須連續低於門檻多久。 | 非負秒數。 |
| `ocxo_pi_max_step_fast_ppm` | `0.01` | 快速階段單次最大調整量。 | 非負 ppm 值。 |
| `ocxo_pi_max_step_slow_ppm` | `0.01` | 慢速階段單次最大調整量。 | 非負 ppm 值。 |

**AKF：外接時脈控制使用的自適應 Kalman filter**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---:|---|---|
| `akf_enable` | `true` | 對硬體時脈誤差估計使用 AKF。 | `true`／`false`。 |
| `akf_bootstrap_frames` | `64` | 初始化濾波器的觀測數。 | 整數，程式至少保留 `8`。 |
| `akf_innovation_window` | `64` | 預測殘差的歷史窗口長度。 | 整數，至少 `8`。 |
| `akf_max_lag` | `4` | 殘差自相關的最大 lag。 | `2`～`innovation_window-1`。 |
| `akf_adapt_interval` | `64` | 自適應更新 Q／R 的間隔。 | 正整數。 |
| `akf_gate_sigma` | `3.0` | 排除異常觀測的標準差倍數。 | 至少 `1`。 |
| `akf_tikhonov_lambda` | `0.001` | 參數估計的正則化強度。 | 非負數。 |
| `akf_update_smooth` | `0.2` | 新估計 Q／R 的平滑權重。 | `[0,1]`。 |
| `akf_q_wf_min`／`akf_q_wf_max` | `1e-10`／`1e2` | 白頻率雜訊係數上下限。 | 非負數，min 不大於 max。 |
| `akf_q_rw_min`／`akf_q_rw_max` | `1e-12`／`1e1` | 隨機漫步頻率雜訊係數上下限。 | 非負數，min 不大於 max。 |
| `akf_r_min`／`akf_r_max` | `1e-8`／`1e3` | 觀測雜訊變異數上下限。 | 正數，min 不大於 max；程式將 min 限制為至少 `1e-12`。 |

**目前 `hardware_sync=false`，因此 OCXO PI 與上述 AKF 更新路徑未啟用，即使 `akf_enable=true` 也不代表正在運作。**

舊相容鍵 `ocxo_pi_max_step_ppm` 會同時覆寫 fast／slow 的最大調整步長；新設定應分別使用兩個階段欄位。


<a id="config-12"></a>

## 12 Sensing：感測接收與 Range–Doppler

**BS／UE 的共同欄位**

| 欄位 | BS／UE 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `receiver` | `RF / RF` | 實際感測前端運算。 | `RF`＝`Y/X`；`MF`＝`Y×conj(X)`。 |
| `range_fft_size` | `1024 / 1024` | 距離向轉換點數。 | 正整數；目前 dense 模式至少容納 FFT 的 1024 個格點。 |
| `doppler_fft_size` | `100 / 100` | Doppler 向轉換點數。 | 正整數；至少容納感測累積 symbols，過小會被調大。 |
| `output_mode` | `dense / dense` | 感測資料布局。 | `dense`＝完整布局；`compact_mask`＝只保留指定 mask，需另設 mask。 |
| `backend_processing_enabled` | `true / false` | 是否執行即時 RD 後端。 | `true`／`false`。 |
| `symbol_stride` | `20 / 20` | 每隔多少 OFDM symbols 選一次感測資料。 | 正整數，須避開不適合的同步／訓練位置。 |
| `symbol_offset` | `3 / 3` | 感測抽樣的起始相位。 | `0`～`symbol_stride-1`；非零僅支援 dense 模式。 |

目前 BS 每個 frame 選取 **`3、23、43、63、83`**，每次累積 100 個感測 symbols，因此通常跨 **20 個通訊 frames**。

`RF/MF` 是感測接收器；第 09 章的 `ZF/MMSE` 是通訊等化器，兩者分開設定。

**BS：感測接收設備**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `rx_wire_format` | `sc16` | 感測 RX 預設傳輸格式。 | 目前 N310 使用 `sc16`。 |
| `rx_device_args` | `""` | 感測 RX 預設設備覆寫。 | 空字串＝沿用全域設備；或合法 UHD args。 |
| `rx_clock_source` | `""` | 感測 RX 預設頻率參考。 | 空字串＝繼承；或支援來源。 |
| `rx_time_source` | `""` | 感測 RX 預設時間參考。 | 空字串＝繼承；或支援來源。 |
| `rx_channel_count` | `1` | 感測接收通道數。 | 非負整數，須配合通道清單與硬體；`0` 關閉感測 RX。 |
| `paired_frame_queue_size` | `64` | 等待 TX／RX frame 配對的佇列容量。 | 正整數；增加會占用更多記憶體。 |

**BS：`rx_channels` 目前唯一一條通道**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `usrp_channel` | `0` | 實際 UHD RX 通道。 | 設備有效通道索引。 |
| `device_args` | `""` | 此通道設備覆寫。 | 空字串＝繼承；或合法設備 args。 |
| `clock_source` | `""` | 此通道頻率來源覆寫。 | 空字串＝繼承；或設備支援來源。 |
| `time_source` | `""` | 此通道時間來源覆寫。 | 空字串＝繼承；或設備支援來源。 |
| `wire_format` | `""` | 此通道傳輸格式覆寫。 | 空字串＝繼承 `sc16`；N310 使用 `sc16`。 |
| `rx_gain` | `40` | 此感測通道固定接收增益。 | 設備允許的 dB 值。 |
| `alignment` | `67` | RX／TX 配對的 sample 對齊補償。 | 有號整數 samples，依實際延遲校正。 |
| `rx_antenna` | `RX2` | RF0 的 RX2 天線接頭。 | 依設備回報，例如 `RX2`、`TX/RX`。 |
| `enable_system_delay_estimation` | `false` | 是否改成只估計系統延遲。 | `true`＝只做延遲估計、停用該通道正常感測；`false`＝正常感測。 |
| `rx_cpu_core` | `4` | 手動模式下，RX 執行緒的 CPU ID。 | 有效邏輯 CPU ID；`-1` 不指定單核心。 |
| `processing_cpu_core` | `5` | 手動模式下，感測處理執行緒 CPU ID。 | 有效邏輯 CPU ID；`-1` 不指定單核心。 |

`usrp_channel: 0` 搭配 `rx_antenna: RX2` 是**通道 0 的 RX2 接頭**，不是第 2 個 UHD 通道。

**UE 額外欄位**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `bi_enabled` | `false` | 是否啟用 UE 雙站感測。 | `true`／`false`。 |
| `sensing_delay_correction_mode` | `los_tracking` | 雙站感測的延遲校正來源。 | `los_tracking`＝直達路徑追蹤；`ertm_absolute`＝eRTM 校正，要求啟用 eRTM。 |

目前 UE 雙站感測關閉，因此這些感測參數不影響正常通訊接收。

### 其他感測輸出選項

| 欄位 | 適用 | 說明與可改內容 |
| --- | --- | --- |
| `view_range_bins`／`view_doppler_bins` | BS／UE | 後端輸出的距離／Doppler 顯示 bins；`0` 使用全部，正整數須配合 FFT 尺寸。 |
| `on_wire_format` | BS／UE | 感測網路輸出格式 `cf32`／`cf16`；這是感測結果傳輸，與 USRP 的 `sc16` OTW 格式不同。 |
| `rx_channels[].enable_sensing_output` | BS | 此感測通道的輸出開關，`true`／`false`。 |

`compact_mask` 需要 `resource_preview.mask_blocks`；`symbol_offset` 必須為 `0`。即時 RD 是否能執行還取決於 mask 是否符合後端支援的規則布局。


<a id="config-13"></a>

## 13 Measurement：內建量測模式

**BS、UE 本章都未填任何欄位，預設 `measurement_enable=false`。**這與第 18 章錄製開關是分開的。

如果要填寫此章，程式支援以下欄位；表中是**程式預設值，不是目前 YAML 明寫值**：

| 欄位 | 預設值 | 代表意義／可改內容 |
|---|---|---|
| `measurement_enable` | `false` | 內建量測開關；`true`／`false`。 |
| `measurement_mode` | `""` | 目前支援 `internal_prbs`；啟用時留空也會轉成此模式。 |
| `measurement_run_id` | `""` | 量測批次識別文字。 |
| `measurement_output_dir` | `""` | 量測結果輸出路徑。 |
| `measurement_payload_bytes` | `1024` | 每個量測封包大小；至少容納 32-byte 量測標頭。 |
| `measurement_prbs_seed` | `90`，即 `0x5A` | PRBS 種子；32 位元無號整數，兩端配合。 |
| `measurement_packets_per_point` | `1` | 每個測點的封包數；正整數。 |
| `measurement_max_packets_per_frame` | `1` | 每 frame 的量測封包上限；`0` 不限制，或正整數。 |

<a id="config-14"></a>

## 14 Network Output：資料輸入、結果輸出與控制埠

地址與埠的通則：

- **監聽 IP：**`0.0.0.0` 代表所有本機介面；可改 `127.0.0.1` 或指定本機 IP。
- **目的 IP：**填實際接收資料的主機。
- **Port：**使用可用的 `1`～`65535`，同一地址及協定下避免衝突。

**BS**

| 欄位 | 目前值 | 代表意義／可改內容 |
|---|---|---|
| `udp_input_ip`／`udp_input_port` | `0.0.0.0 / 50000` | 接收要經下行發送的 UDP payload；可改監聽 IP／port。 |
| `mono_sensing_ip`／`mono_sensing_port` | `0.0.0.0 / 8888` | 單站感測 ZMQ 輸出端點；可改監聽 IP／port。 |
| `mono_sensing_output_enabled` | `true` | 發布即時單站感測結果；`true`／`false`。 |
| `uplink_channel_ip`／`uplink_channel_port` | `0.0.0.0 / 12358` | 上行通道估計輸出；目前上行關閉。 |
| `uplink_pdf_ip`／`uplink_pdf_port` | `0.0.0.0 / 12359` | 上行延遲頻譜輸出；目前上行關閉。 |
| `uplink_constellation_ip`／`uplink_constellation_port` | `0.0.0.0 / 12356` | 上行星座圖輸出；目前上行關閉。 |
| `control_port` | `9999` | BS 執行期間控制命令的 ZMQ port；可改可用 port。 |

**UE：通訊 payload 輸出**

| 欄位 | 目前值 | 代表意義／可改內容 |
|---|---|---|
| `udp_output_ip` | `""` | 解碼後 UDP 目的地；空字串沿用 `runtime.default_out_ip`，也可填目的 IP。 |
| `udp_output_port` | `50001` | 解碼後 UDP 目的 port；可改可用 port。 |
| `udp_egress_pacer_enabled` | `false` | 是否透過佇列平滑發送 UDP；`true`／`false`。 |
| `udp_egress_pacer_target_mbps` | `0` | pacer 目標速率；`0` 自動估算，正數指定 Mbps。 |
| `udp_egress_pacer_queue_packets` | `10240` | pacer 可排隊的 datagrams 數；正整數。 |
| `udp_egress_pacer_max_delay_ms` | `0` | 佇列封包最長年齡；`0` 不因等待時間丟包，正數設定毫秒上限。 |

目前 pacer 關閉，因此後三項未控制 UDP 發送節奏。

**UE：視覺化與除錯端點**

下表各組 IP／port 都可改為適合主機配置的值：

| 欄位 | 目前值 | 用途 |
|---|---|---|
| `bi_sensing_output_enabled` | `false` | 雙站感測發布開關，可改 `true`／`false`。 |
| `bi_sensing_ip`／`bi_sensing_port` | `0.0.0.0 / 8889` | 雙站感測結果端點。 |
| `control_port` | `10001` | UE 執行期間控制命令。 |
| `self_channel_ip`／`self_channel_port` | `0.0.0.0 / 12350` | 本機發射洩漏通道估計。 |
| `self_pdf_ip`／`self_pdf_port` | `0.0.0.0 / 12351` | 本機洩漏延遲頻譜。 |
| `self_scan_ip`／`self_scan_port` | `0.0.0.0 / 12352` | 本機 ZC 掃描頻譜。 |
| `ertm_debug_ip`／`ertm_debug_port` | `0.0.0.0 / 12362` | eRTM 除錯資料。 |
| `channel_ip`／`channel_port` | `0.0.0.0 / 12348` | 下行通道估計。 |
| `pdf_ip`／`pdf_port` | `0.0.0.0 / 12349` | 下行延遲頻譜。 |
| `constellation_ip`／`constellation_port` | `0.0.0.0 / 12346` | 下行通訊星座圖。 |

**設有 port 不代表該功能已啟用。**例如目前 self、eRTM、雙站感測沒有相應運作；下行通訊星座圖則獨立於感測開關。

### 其他方向的 UDP 端點

BS 也可設定 `udp_output_ip`／`udp_output_port`，供解碼後的上行 payload 輸出；UE 也可設定 `udp_input_ip`／`udp_input_port`，供上行 payload 輸入。BS 的解碼 UDP 輸出同樣支援上述 `udp_egress_pacer_*` 欄位。這些用途皆需相應上行鏈路啟用。


<a id="config-15"></a>

## 15 CPU Cores：CPU 配置與執行緒綁定

**BS、UE 共用設定**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `affinity_mode` | `auto` | 自動依 CPU 拓樸分配可用核心。 | `auto`／`manual`。 |
| `reserved_physical_cores` | `2` | auto 模式保留兩個實體核心供其他工作使用，包含 SMT siblings。 | 非負整數，須留下足夠應用程式核心。 |
| `downlink_cpu_cores` | `[1,2,3]` | manual 模式的下行執行緒 CPU ID 清單。 | 有效邏輯 CPU ID 陣列；個別 `-1` 表示不指定。 |
| `uplink_cpu_cores` | `[]` | manual 模式的上行執行緒 CPU 配置。 | 空陣列不逐一指定；或填對應執行緒的 CPU ID。 |
| `main_cpu_core` | BS：`6`；UE：`5` | manual 模式的主執行緒 CPU ID。 | 有效 CPU ID；`-1` 不指定單核心。 |

**UE 額外欄位**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `demod_worker_cpu_cores` | `[]` | CPU OFDM 解調 workers 配置。 | manual 下空陣列＝一個不綁定 worker；或有效 CPU ID 清單。 |
| `ldpc_worker_cpu_cores` | `[]` | CPU LDPC 解碼 workers 配置。 | manual 下空陣列＝一個不綁定 worker；或有效 CPU ID 清單。 |
| `sensing_cpu_cores` | `[4]` | UE 雙站感測執行緒配置。 | 有效 CPU ID 清單；目前雙站感測關閉。 |

UE 的 `downlink_cpu_cores` 對應：**RX 收流、frame 處理、bit 處理**。

**目前為 `auto`，不會按照 `[1,2,3]`、`main_cpu_core: 5/6` 等清單逐一綁定。**第 12 章的感測 CPU ID 也受此策略控制。[CPU 綁定實作](../include/CpuAffinity.hpp)

<a id="config-16"></a>

## 16 Logging：日誌等級與模組篩選

BS、UE 相同。

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `default_level` | `warn` | 預設輸出警告及錯誤。 | `off`、`error`、`warn`、`info`、`debug`。 |
| `timestamps` | `true` | 每行附上本機時間。 | `true`／`false`。 |
| `force_error` | `true` | 即使模組被關閉，仍輸出不可恢復錯誤。 | `true`／`false`。 |
| `modules` | `{}` | 個別模組的日誌等級覆寫。 | `模組名稱: 等級` 的對照表，例如 `{demod.ldpc: debug}`。 |

`modules: {}` 表示目前沒有個別覆寫，依全域 `warn`。

<a id="config-17"></a>

## 17 Runtime / Debug：執行期間預設輸出

**BS：本章沒有明寫設定。**

**UE：**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `default_out_ip` | `127.0.0.1` | 未另外指定的 UDP／VOFA 輸出目的 IP。 | 本機或其他接收主機 IP。 |
| `vofa_debug_ip` | `""` | VOFA 除錯資料目的 IP。 | 空字串＝沿用 `default_out_ip`；或指定 IP。 |
| `vofa_debug_port` | `12347` | VOFA 除錯資料目的 port。 | 可用的 `1`～`65535`。 |

因此目前解碼後 payload 發往 **`127.0.0.1:50001`**，VOFA 除錯目的地為 **`127.0.0.1:12347`**。

<a id="config-18"></a>

## 18 Offline Recorder：離線資料錄製

**BS、UE 共用欄位**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `enable` | `true` | 啟用 Dataset 錄製。 | `true`／`false`。 |
| `output_dir` | `./data/n310_monostatic_2usrp_siso_dynamic_power_control` | Dataset 輸出父目錄，相對於執行目錄。 | 可寫入的相對或絕對路徑。 |
| `dataset_id` | BS 結尾 `_bs`；UE 結尾 `_ue`，完整值如下 | Dataset 識別名稱。 | 非空英數、底線 `_`、連字號 `-`；兩端應區別。 |
| `node_id` | BS：`bs0`；UE：`ue0` | 節點識別名稱。 | 非空英數、底線、連字號。 |
| `profile` | `isac_full` | 選擇要保存的資料類型。 | 下表八種 profile。 |
| `queue_capacity_frames` | `1024` | 非同步寫入佇列容量。 | 正整數；越大越占記憶體。 |
| `start_trigger` | `first_payload` | 第一個 payload 觸發一般資料錄製。 | `first_payload`／`immediate`。 |
| `start_frame` | `0` | 錄製起始 frame 索引門檻。 | `immediate` 可設非負整數；**`first_payload` 時必須為 `0`**。 |
| `max_frames` | `1000` | 各錄製 role／stream 的最大紀錄數。 | `0` 不限；正整數限制數量。 |
| `frame_stride` | `1` | 每幾個符合條件的 frame 保存一次。 | 正整數；`1`＝每個都保存。 |
| `drop_policy` | `drop_newest` | 寫入佇列滿時的行為。 | `drop_newest`＝丟棄新紀錄；`stop_recording`＝停止錄製。 |
| `yaml_snapshots` | `[BS.yaml,UE.yaml]` | 要一起保存的設定檔。 | YAML 路徑陣列，指向此次實際使用的設定。 |

完整 Dataset ID：

```text
BS：n310_monostatic_2usrp_siso_dynamic_power_control_bs
UE：n310_monostatic_2usrp_siso_dynamic_power_control_ue
```

**`profile` 可選值**

| 值 | 主要保存範圍 |
|---|---|
| `metadata_only` | 身分、時間及 metadata，省略主要訊號陣列。 |
| `communication_minimal` | 通訊 grid、bits／payload、channel、LLR，預設不保存 raw IQ。 |
| `communication_full` | 通訊資料加上 raw IQ。 |
| `sensing_paired` | 感測 TX／RX 配對、grid、channel 等，預設不保存 RD。 |
| `sensing_full` | 感測配對資料加上 RD。 |
| `isac_full` | 通訊及感測兩類錄製。 |
| `tx_only` | 通訊 TX 端資料。 |
| `rx_only` | 通訊 RX 端資料。 |

Profile 決定保存哪些**有產生的資料**；不會自行啟用原本關閉的感測或其他處理鏈。

**UE 額外錄製欄位**

| 欄位 | 目前值 | 代表意義 | 可改內容 |
|---|---|---|---|
| `capture_pre_sync_raw_iq` | `true` | 保存進入正常同步狀態前的搜尋 IQ。 | `true`／`false`；獨立於 `first_payload`。 |
| `pre_sync_start_batch` | `0` | 預同步錄製前略過的 batch 數。 | 非負整數。 |
| `pre_sync_max_batches` | `32` | 預同步資料最多保存的 batch 數。 | 啟用預同步錄製時須為正整數。 |
| `pre_sync_batch_stride` | `1` | 每幾個搜尋 batch 保存一次。 | 正整數。 |
| `pre_sync_stop_after_normal` | `false` | 首次正常同步後，是否永久停止預同步擷取。 | `true`＝首次 NORMAL 後停止；`false`＝預算內可保存後續重同步搜尋。 |
| `save_raw_iq` | `true` | 明確要求保存此錄製路徑的 raw IQ。 | `true`／`false`；省略則依 profile。 |

預同步 batch 先暫存 RAM，正常結束時才寫入。

另外，**目前 YAML 沒有啟用 `capture_rx_stream_raw_iq`，其預設是 `false`**。所以 `isac_full`、`save_raw_iq: true` 加上預同步錄製，仍不能解讀為「持續保存整段 NCO／重取樣之前的原始 RX 串流」。[錄製設定與預設值](../include/offline/RecorderConfig.hpp)

### 其他錄製覆寫欄位

| 欄位 | 預設與可改內容 | 用途 |
| --- | --- | --- |
| `capture_rx_stream_raw_iq` | 預設 `false`；`true`／`false`。 | UE 在 radio backend 後、NCO／重取樣前持續有界擷取，獨立於 first_payload。 |
| `rx_stream_max_batches` | 預設 `2048`；啟用上述收流時須至少 `1`。 | 原始 RX 串流的 batch 預算。 |
| `save_grid` | 省略依 profile；或 `true`／`false`。 | 覆寫頻域 grid 保存決策。 |
| `save_bits` | 省略依 profile；或 `true`／`false`。 | 覆寫 bits／payload 保存決策。 |
| `save_channel` | 省略依 profile；或 `true`／`false`。 | 覆寫通道估計保存決策。 |
| `save_llr` | 省略依 profile；或 `true`／`false`。 | 覆寫 LLR 保存決策。 |
| `save_rd` | 省略依 profile；或 `true`／`false`。 | 覆寫 Range–Doppler 保存決策；仍須有對應資料產生。 |

正常結束程序後，還需依 Dataset 狀態、recorder statistics 與實際產生的 artifacts 判斷錄製是否完整；設定 `isac_full` 或 `max_frames` 本身不保證所有資料成功保存。


### 跨章節必須保持一致的設定

- BS／UE：radio backend、sample rate、FFT、CP、frame symbols、下行頻率、同步與導頻設定。
- 使用模擬時：BS／UE／ChannelSimulator 的 simulation session 與波形設定。
- 啟用上行時：duplex、TDD window 或 FDD carrier、收發時序、ARQ 與 Power Control 模式。
- 使用 external／GPSDO 時：來源組合、實際接線、裝置支援及程式是否真正套用；UE time_source 的現有限制見第 05 章。
- 錄製時：不同節點及 run 的 Dataset ID，實際使用的 YAML 快照，以及錄製完成狀態。

### 程式依據

[Common.hpp](../include/Common.hpp)、[BS.cpp](../src/BS.cpp)、[UE.cpp](../src/UE.cpp)、[CpuAffinity.hpp](../include/CpuAffinity.hpp)、[Phase3BsController.cpp](../src/power_control/Phase3BsController.cpp)、[Phase4PlanProtocol.cpp](../src/power_control/Phase4PlanProtocol.cpp)、[RecorderConfig.hpp](../include/offline/RecorderConfig.hpp)。

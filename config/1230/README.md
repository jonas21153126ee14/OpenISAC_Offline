# 1230 One Shot 設定

| 設備 | BS 連續接收 | BS 分時接收 |
|---|---|---|
| TMYTEK 28 GHz | [主設定](TMYTEK_28GHz/One_Shot_15ms/) | [Timed](TMYTEK_28GHz/One_Shot_15ms_BS_Timed/) |
| 全向天線 2.8 GHz | [主設定](Omni_2p8GHz/One_Shot_15ms/) | [Timed](Omni_2p8GHz/One_Shot_15ms_BS_Timed/) |

每組配對使用同一目錄的 BS.yaml 與 UE.yaml。UE 均使用分時接收。每組 dataset_id 各自獨立。

兩種設備各提供 10 組主設定，目錄為 `One_Shot_15ms_R<數值>`。BS 的 `optimizer_minimum_average_rate` 可選 2.0、2.1、3.0、3.1、4.0、4.1、5.0、5.1、6.0、6.1。原主設定與 Timed 維持 2.1。

- 28 GHz 維持 N310 3.5 GHz IF，經 UD Box 轉至 28 GHz，使用 BS BBox One 與 UE BBox Lite。
- 2.8 GHz 由 N310 直接收發，關閉兩端 BBox。BS、UE 各用一支 RF0 TX/RX 天線分時收發，BS 另用 RF1 RX2 感測，共三支全向天線。兩端啟用 `uplink.shared_tx_rx_bursts`，BS 僅發射 DL，UE 僅發射 UL，每段結束即送出 EOB。此選項預設關閉，請搭配新版 BS 和 UE 使用。BS alignment 85、DUTI 63、UE TA 63 samples 為待實機校準初值。其餘增益、幀結構、演算法與錄製選項沿用下表。

## TMYTEK 設定
| 組別 | BS | UE | BS 接收方式 |
|---|---|---|---|
| 主設定 | [BS.yaml](TMYTEK_28GHz/One_Shot_15ms/BS.yaml) | [UE.yaml](TMYTEK_28GHz/One_Shot_15ms/UE.yaml) | 連續接收 |
| 分時對照 | [BS.yaml](TMYTEK_28GHz/One_Shot_15ms_BS_Timed/BS.yaml) | [UE.yaml](TMYTEK_28GHz/One_Shot_15ms_BS_Timed/UE.yaml) | 啟用實驗性分時接收，條件不符會回到連續接收 |

兩組均為 One Shot。對照組只改 BS 的 `sensing.bs_timed_tdd_rx` 和兩端的 `dataset_id`，UE 均採分時接收。對照組的資料集名稱為 `1230_tmytek_28ghz_one_shot_15ms_bs_timed_bs_run01` 和 `1230_tmytek_28ghz_one_shot_15ms_bs_timed_ue_run01`。BS 分時接收尚未以 N310 實測。

## 無線與時序

| 項目 | BS | UE |
|---|---|---|
| N310 位址 | 192.168.20.2 | 192.168.10.2 |
| 通訊通道 | RF0 TX/RX，TX 50、RX 50 dB | RF0 TX/RX，TX 50、RX 50 dB |
| 感測 | RF1 RX2，50 dB，alignment 204 samples | 關閉雙基地感測 |
| 時序初值 | DUTI 310 samples | TA 63 samples |
| 切換 | BBox One，19029，逾時 4 ms、穩定 2 ms | BBox Lite，19028，逾時 4 ms、穩定 3 ms、預熱 1 ms |
| 控制埠 | 9999 | 10001 |
| UDP 輸入／輸出 | 50000／50003 | 50002／50001 |

兩端均使用 UHD、內部時鐘、3.5 GHz、125 MS/s、100 MHz 頻寬、SC16。FFT 1250、CP 128，啟用 1000 個子載波，DC 留空，兩側額外保護各 0 bin。保留 1223 的有效 Pilot 位置，移除重複的 800。時序參數為實驗初值。

| 每幀區段 | Symbol 數 | 時間 ms |
|---|---:|---:|
| DL | 1360 | 14.992640 |
| DL → UL 保護 | 1366 | 15.058784 |
| UL 有效區 | 1365 | 15.047760 |
| UL → DL 保護 | 1366 | 15.058784 |
| 合計 | 5457 | 60.157968 |

## 功率控制與感測

- BS 求解，UE 每 16 幀回傳逐子載波 DL CSI，至少 4 次觀測，EWMA 0.25。感測 CSI 採解析模型。One Shot 逾時 120 秒，上傳逾時 30 秒。
- 平均／峰值功率 1.0／2.0，最低平均速率 2.1，BER 上限 0.001，BS TX RMS 0.10。允許的 16 種星座見下方完整設定。
- MF，Range × Doppler 為 1250 × 80，取樣間隔 17 symbols、偏移 3。MTI、即時感測輸出與內建量測關閉。使用 One Shot 面板的 UDP 流程。

## 錄製與相容性

沿用 1223 的 Channel 錄製範圍。BS、UE 各自從第一筆正式下行資料開始錄製。面板預設發送 15 秒，BS 停錄並透過無線鏈路通知 UE 停錄，兩端回報後才顯示完成。幀數依實際收發和停錄延遲而定。沒有 Raw IQ、Grid、Bits、LLR 或 RD，無法補做依賴這些輸入的分析。BS 佇列滿時停止錄製，UE 佇列滿時捨棄最新幀。

錄製佇列從 8 增至 16 幀，降低寫入短暫停頓的影響。BS 在 MTI 關閉時用硬連結保存相同的前後資料，請唯讀使用。不支援硬連結時保留兩份。BBox 逾時由 2 調至 4 ms，兩側 guard 均有餘量。維持原控制標頭解碼時機。

## 主設定完整 YAML

### BS

```yaml
# 1230 One_Shot_15ms / BS
radio:
  radio_backend: uhd
rf_sampling:
  sample_rate: 125000000
  bandwidth: 100000000
usrp_device:
  device_args: type=n3xx, addr=192.168.20.2, master_clock_rate=125e6, num_recv_frames=2048,
    num_send_frames=2048
clock_time:
  clock_source: internal
  time_source: internal
ofdm_frame:
  fft_size: 1250
  cp_length: 128
  sync_pos: 1
  enable_sec_sync_symbol: false
  enable_cfo_training_sequence: true
  cfo_training_period_samples: 25
  num_symbols: 5457
  sensing_symbol_num: 80
  zc_root: 29
  pilot_positions:
  - 875
  - 925
  - 975
  - 1025
  - 1075
  - 1125
  - 1175
  - 1225
  - 25
  - 75
  - 125
  - 175
  - 225
  - 275
  - 325
  - 375
  midframe_pilot_symbols: [20, 40, 60, 80, 160, 240, 320, 400, 480, 560, 640, 720, 800, 960, 1041, 1120, 1200, 1280, 1344]
  midframe_pilot_seed: 1296453708
  dc_null_active_subcarriers: 1000
  dc_guard_bins_per_side: 0
power_control:
  mode: one_shot
  optimizer_communication_csi_source: downlink_feedback
  csi_feedback_interval_frames: 16
  communication_csi_max_age_frames: 512
  communication_csi_max_age_ms: 2000.0
  csi_feedback_group_size: 1
  enabled: true
  optimizer_enabled: true
  optimizer_sensing_mode: MF
  optimizer_sensing_csi_source: analytic
  optimizer_monostatic_only: false
  optimizer_standalone_monostatic: false
  optimizer_average_power: 1.0
  optimizer_peak_power: 2.0
  optimizer_minimum_average_rate: 2.1
  optimizer_ber_threshold: 0.001
  optimizer_coherent_symbols: 80
  optimizer_sensing_noise: 0.0094
  optimizer_max_solve_ms: 200.0
  optimizer_bilevel_max_iterations: 100
  optimizer_dual_search_rate_samples: 31
  optimizer_dual_search_power_samples: 41
  csi_ewma_alpha: 0.25
  csi_min_observations: 4
  optimizer_update_interval_frames: 128
  csi_normalize_mean_gain: true
  csi_target_mean_gain: 1.0
  csi_channel_gain_floor: 1.0e-06
  optimizer_monostatic_channel: 0
  optimizer_activation_lead_frames: 64
  optimizer_plan_id_base: 3000
  dynamic_enabled: true
  dynamic_announcement_only: false
  dynamic_announcement_interval_frames: 16
  dynamic_maximum_announcement_retries: 0
  dynamic_minimum_announcements: 3
  dynamic_announcement_guard_frames: 64
  experiment_tx_rms: 0.10
  optimizer_communication_noise: 0.0094
  optimizer_joint_csi_max_age_frames: 128
  optimizer_allowed_constellations:
  - QPSK
  - 16QAM
  - 64QAM
  - 256QAM
  - 8APSK
  - 16APSK
  - 32APSK
  - A-64APSK
  - B-64APSK
  - C-64APSK
  - D-16APSK
  - E-16APSK
  - F-16APSK
  - B-64APSK-offset
  - C-64APSK-offset
  - D-16APSK-offset
  optimizer_power_policy: optimized
  one_shot_timeout_seconds: 120.0
  one_shot_upload_timeout_seconds: 30.0
downlink:
  center_freq: 3500000000
  tx_gain: 50
  tx_channel: 0
  wire_format_tx: sc16
  arq_enabled: false
  tx_antenna: TX/RX
uplink:
  bbox_one:
    enabled: true
    bridge_port: 19029
    switch_timeout_ms: 4
    settle_ms: 2
  enabled: true
  duplex_mode: tdd
  symbol_start: 1360
  symbol_count: 2731
  guard_symbols: 1366
  dl_guard_symbols: 1366
  idle_waveform: random_qpsk
  ertm_to_enable: false
  arq_enabled: false
  bs_dl_ul_timing_diff: 310
  rx_channel: 0
  rx_center_freq: 3500000000
  rx_antenna: TX/RX
  rx_gain: 50
  rx_wire_format: sc16
  rx_device_args: ''
  rx_clock_source: ''
  rx_time_source: ''
  rx_agc_enable: false
  equalizer_mode: mmse
  channel_tracking_mode: pilot_phase
  equalizer_mag_floor: 1.0e-06
  channel_tracking_min_pilot_snr: 0.0001
sensing:
  receiver: MF
  rx_wire_format: sc16
  rx_channel_count: 1
  rx_channels:
  - usrp_channel: 1  # RF1–RF3 use independent gain. RF0 shares the uplink RX gain.
    center_freq: 3500000000
    rx_gain: 50
    alignment: 204
    rx_antenna: RX2
    enable_system_delay_estimation: false
    enable_sensing_output: false
  range_fft_size: 1250
  doppler_fft_size: 80
  output_mode: dense
  backend_processing_enabled: false
  continuous_tx_during_tdd: false
  leading_dl_only_tdd: true
  shared_tdd_rx: false
  bs_timed_tdd_rx: false
  symbol_stride: 17
  symbol_offset: 3
  paired_frame_queue_size: 4
  mti_enabled: false
  view_range_bins: 1250
  view_doppler_bins: 80
network_output:
  udp_input_ip: 127.0.0.1
  udp_input_port: 50000
  mono_sensing_ip: 127.0.0.1
  mono_sensing_port: 8888
  mono_sensing_output_enabled: false
  control_port: 9999
  udp_output_ip: 127.0.0.1
  udp_output_port: 50003
cpu_cores:
  affinity_mode: auto
  reserved_physical_cores: 2
logging:
  default_level: warn
  timestamps: true
  force_error: true
  modules:
    config: info
    radio: info
    sensing: info
    demod: info
    mod_profiling: warn
    demod_profiling: warn
    demod_eq_profiling: warn
    mod_ldpc_profiling: warn
    sensing_profiling: warn
    udp_egress_profiling: warn
    cuda.demod_profiling: warn
    cuda.demod_eq_profiling: warn
    cuda.mod_profiling: warn
    cuda.mod_ldpc_profiling: warn
    cuda.sensing_profiling: warn
    ul_rx: info
    ul_tx: info
offline_recorder:
  enable: true
  output_dir: ./data/bs
  dataset_id: 1230_tmytek_28ghz_one_shot_15ms_bs_run01
  node_id: bs0
  profile: isac_full
  queue_capacity_frames: 16
  start_trigger: first_payload
  start_frame: 0
  max_frames: 0
  frame_stride: 1
  drop_policy: stop_recording
  yaml_snapshots:
  - BS.yaml
  save_raw_iq: false
  save_grid: false
  save_bits: false
  save_channel: true
  link_identical_mti: true  # Treat the two channel files as read-only.
  save_llr: false
  save_rd: false
measurement:
  measurement_enable: false
```

### UE

```yaml
# 1230 One_Shot_15ms / UE
radio:
  radio_backend: uhd
rf_sampling:
  sample_rate: 125000000
  bandwidth: 100000000
  rx_agc_enable: false
  rx_gain: 50
usrp_device:
  device_args: type=n3xx, addr=192.168.10.2, master_clock_rate=125e6, num_recv_frames=2048,
    num_send_frames=2048
clock_time:
  clock_source: internal
  time_source: internal
ofdm_frame:
  fft_size: 1250
  cp_length: 128
  sync_pos: 1
  enable_sec_sync_symbol: false
  enable_cfo_training_sequence: true
  cfo_training_period_samples: 25
  num_symbols: 5457
  sensing_symbol_num: 80
  frame_queue_size: 2
  zc_root: 29
  pilot_positions:
  - 875
  - 925
  - 975
  - 1025
  - 1075
  - 1125
  - 1175
  - 1225
  - 25
  - 75
  - 125
  - 175
  - 225
  - 275
  - 325
  - 375
  midframe_pilot_symbols: [20, 40, 60, 80, 160, 240, 320, 400, 480, 560, 640, 720, 800, 960, 1041, 1120, 1200, 1280, 1344]
  midframe_pilot_seed: 1296453708
  dc_null_active_subcarriers: 1000
  dc_guard_bins_per_side: 0
power_control:
  mode: one_shot
  optimizer_communication_csi_source: downlink_feedback
  csi_feedback_interval_frames: 16
  communication_csi_max_age_frames: 512
  communication_csi_max_age_ms: 2000.0
  csi_feedback_group_size: 1
  enabled: true
  optimizer_enabled: false
  dynamic_enabled: true
  dynamic_announcement_only: false
  dynamic_announcement_interval_frames: 16
  dynamic_maximum_announcement_retries: 0
  dynamic_minimum_announcements: 3
  dynamic_announcement_guard_frames: 64
  experiment_tx_rms: 0.0
downlink:
  timed_tdd_rx: true
  defer_control_decode: false
  center_freq: 3500000000
  rx_wire_format: sc16
  rx_channel: 0
  rx_antenna: TX/RX
  equalizer_mode: mmse
  channel_tracking_mode: pilot_phase
  equalizer_mag_floor: 1e-06
  channel_tracking_min_pilot_snr: 0.0001
  arq_enabled: false
uplink:
  enabled: true
  duplex_mode: tdd
  symbol_start: 1360
  symbol_count: 2731
  guard_symbols: 1366
  dl_guard_symbols: 1366
  bbox_lite:
    enabled: true
    bridge_host: 127.0.0.1
    bridge_port: 19028
    switch_timeout_ms: 4
    settle_ms: 3
    tx_warmup_ms: 1
  idle_waveform: random_qpsk
  ertm_to_enable: false
  arq_enabled: false
  ue_timing_advance: 63
  tx_channel: 0
  tx_gain: 50
  wire_format_tx: sc16
  tx_antenna: TX/RX
sync_tracking:
  zc_overlap_save: true
  independent_clock_tracking: false
  clock_tracking_update_frames: 8
  clock_cfo_ema_alpha: 0.25
  clock_sro_ema_alpha: 0.1
  clock_max_sro_ppm: 200.0
  sync_queue_size: 8
  sync_cfo_alias_search_range_hz: 100000.0
  reset_hold_s: 0.5
  software_sync: true
  predictive_delay: false
  hardware_sync: false
  desired_peak_pos: 20
sensing:
  symbol_stride: 17
  symbol_offset: 3
  receiver: MF
  bi_enabled: false
  backend_processing_enabled: false
  range_fft_size: 1250
  doppler_fft_size: 80
network_output:
  udp_output_ip: 127.0.0.1
  udp_output_port: 50001
  udp_egress_pacer_enabled: false
  bi_sensing_output_enabled: false
  control_port: 10001
  channel_ip: 0.0.0.0
  channel_port: 12348
  pdf_ip: 0.0.0.0
  pdf_port: 12349
  constellation_ip: 0.0.0.0
  constellation_port: 12346
  udp_input_ip: 0.0.0.0
  udp_input_port: 50002
cpu_cores:
  affinity_mode: auto
  reserved_physical_cores: 2
logging:
  default_level: warn
  timestamps: true
  force_error: true
  modules:
    config: info
    radio: info
    sensing: info
    demod: info
    mod_profiling: warn
    demod_profiling: warn
    demod_eq_profiling: warn
    mod_ldpc_profiling: warn
    sensing_profiling: warn
    udp_egress_profiling: warn
    cuda.demod_profiling: warn
    cuda.demod_eq_profiling: warn
    cuda.mod_profiling: warn
    cuda.mod_ldpc_profiling: warn
    cuda.sensing_profiling: warn
    ul_rx: info
    ul_tx: info
runtime:
  default_out_ip: 127.0.0.1
  vofa_debug_ip: ''
  vofa_debug_port: 12347
offline_recorder:
  enable: true
  output_dir: ./data/ue
  dataset_id: 1230_tmytek_28ghz_one_shot_15ms_ue_run01
  node_id: ue0
  profile: isac_full
  queue_capacity_frames: 16
  start_trigger: first_payload
  start_frame: 0
  max_frames: 0
  frame_stride: 1
  drop_policy: drop_newest
  capture_pre_sync_raw_iq: false
  pre_sync_start_batch: 0
  pre_sync_max_batches: 32
  pre_sync_batch_stride: 1
  pre_sync_stop_after_normal: false
  save_raw_iq: false
  yaml_snapshots:
  - UE.yaml
  save_grid: false
  save_bits: false
  save_channel: true
  save_llr: false
  save_rd: false
measurement:
  measurement_enable: false
```

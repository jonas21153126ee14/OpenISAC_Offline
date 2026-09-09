# OpenISAC YAML 完整設定指南

本文件以目前的 `include/Common.hpp`、`include/offline/RecorderConfig.hpp` 與九份正式 YAML 範本為準，
列出 BS、UE、ChannelSimulator、Offline Recorder 與 Power Control 會讀取的設定。

## 1. 設定檔與使用規則

| 範本 | 用途 |
| --- | --- |
| `config/BS_Sim_Record.yaml` | BS 模擬、Offline 錄製與 Power Control 基線 |
| `config/UE_Sim_Record.yaml` | UE 模擬、Offline 錄製與 Power Control 基線 |
| `config/BS_N310_Monostatic_1USRP.yaml` | 單台 N310、無 UE：Monostatic CSI 驅動 BS 本機動態 Power Control |
| `config/BS_N310_Monostatic_2USRP_SISO_Recording.yaml` | 雙 PC／雙 N310 的 BS 同步診斷基準；Power Control 關閉、secondary sync/CFO training 開啟 |
| `config/UE_N310_Monostatic_2USRP_SISO_Recording.yaml` | 雙 PC／雙 N310 的 UE 同步診斷基準；同步 log 與 pre-sync raw IQ 開啟 |
| `config/BS_N310_Monostatic_2USRP_SISO_Fixed_Constellation_Power_Control.yaml` | 兩台 N310 的 BS 固定 16 星座 Power Control |
| `config/UE_N310_Monostatic_2USRP_SISO_Fixed_Constellation_Power_Control.yaml` | 兩台 N310 的 UE 固定 16 星座 Power Control |
| `config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml` | 兩台 N310 的 BS 動態 Power Control |
| `config/UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml` | 兩台 N310 的 UE 動態 Power Control |

BS 固定讀取執行目錄中的 `BS.yaml`，UE 固定讀取 `UE.yaml`；ChannelSimulator 預設讀取 `BS.yaml`，
也可由第一個命令列參數指定。`docs/Power_Control/config/` 只包含可複製的 Power Control 區段，
不是完整可啟動設定。

YAML 最上層必須全部是 section map，例如 `radio:`、`ofdm_frame:`。目前解析器只讀取本文件列出的鍵；
拼錯的 section 或鍵可能被忽略並回到程式預設值，因此修改後必須執行：

```bash
python3 -B scripts/preflight_recording.py build/BS.yaml build/UE.yaml --mode pair --launch-dir build
```

下列表格的「BS／UE」代表該角色會讀取此鍵；「共用」表示 BS、UE 與 simulator 需要一致。

## 2. `radio` 與 `simulation`

### 2.1 `radio`

| 鍵 | 適用 | 說明 |
| --- | --- | --- |
| `radio_backend` | 共用 | `uhd` 使用 USRP；`sim` 使用共享記憶體 ChannelSimulator。BS、UE 必須一致。 |

### 2.2 `simulation`

只有 `radio_backend: sim` 時生效。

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

## 3. RF、USRP 與時脈

### 3.1 `rf_sampling`

| 鍵 | 適用 | 說明 |
| --- | --- | --- |
| `sample_rate` | 共用 | baseband sample rate，Hz；兩端及 simulator 必須一致。 |
| `bandwidth` | 共用 | USRP analog bandwidth，Hz。 |
| `rx_gain` | UE | UE downlink RX gain，dB。 |
| `rx_agc_enable` | UE | 啟用 UE downlink hardware gain 調整。 |
| `rx_agc_low_threshold_db` | UE | delay-spectrum peak 低於此值時增加 gain。 |
| `rx_agc_high_threshold_db` | UE | peak 高於此值時降低 gain，必須高於 low threshold。 |
| `rx_agc_max_step_db` | UE | 每次 AGC 更新的最大 gain 變動。 |
| `rx_agc_update_frames` | UE | AGC 更新 frame 週期。 |

BS uplink RX 的 AGC 使用相同五個 `rx_agc_*` 鍵，但放在 `uplink` section。

### 3.2 `usrp_device` 與 `clock_time`

| 鍵 | 適用 | 說明 |
| --- | --- | --- |
| `usrp_device.device_args` | BS／UE | UHD device args，例如 N310 IP、master clock rate 與 frame buffer 數。 |
| `usrp_device.clock_source` | UE | UE 的 `internal`、`external` 或 `gpsdo` reference source。 |
| `usrp_device.time_source` | UE | UE 的 PPS/time source。 |
| `clock_time.clock_source` | BS | BS 全域 clock source。 |
| `clock_time.time_source` | BS | BS 全域 PPS/time source；空字串時跟隨 clock source。 |

兩台 N310 需要共同 10 MHz／PPS 時，兩端必須選擇實際已接線的相同 external source。單一 N310
可用 internal。`device_args`、channel index 或不同 IP 不能讓兩個獨立程序可靠共用同一台 N310。

## 4. `ofdm_frame`、`cuda` 與 `ldpc`

### 4.1 `ofdm_frame`

| 鍵 | 說明 |
| --- | --- |
| `fft_size` | FFT bins／subcarrier 數。 |
| `cp_length` | cyclic prefix samples。 |
| `num_symbols` | 每個 frame 的 OFDM symbol 數。 |
| `sensing_symbol_num` | 提供感測處理的 symbol 數。 |
| `frame_queue_size` | UE demod RX frame queue 容量；BS 不讀取此鍵。 |
| `sync_pos` | frame 中同步 symbol 的 0-based index。 |
| `enable_sec_sync_symbol` | 在 `sync_pos-1` 保留第二同步 symbol。 |
| `enable_cfo_training_sequence` | 在 `sync_pos+1` 放置重複 CFO training symbol。 |
| `cfo_training_period_samples` | CFO training 的重複週期。 |
| `zc_root` | Zadoff-Chu root。 |
| `pilot_positions` | comb pilots 的 subcarrier index 陣列。 |
| `midframe_pilot_symbols` | 額外 mid-frame pilot symbol index 陣列。 |
| `midframe_pilot_seed` | mid-frame BPSK pilot 的固定 seed。 |

BS、UE 的 FFT、CP、symbol 數、sync 與 pilot 必須一致。TDD uplink window、resource blocks、pilot 與
Power Control allocations 都不得超出這個 frame/grid。

### 4.2 `cuda`

| 鍵 | 適用 | 說明 |
| --- | --- | --- |
| `cuda_mod_pipeline_slots` | BS | CUDA modulation pipeline slot 數。 |
| `cuda_demod_pipeline_slots` | UE | CUDA demodulation pipeline slot 數。 |
| `cuda_ldpc_decoder_backend` | UE | `gpu` 或 `cpu`。 |
| `cuda_ldpc_worker_buffers` | UE | async LDPC batch buffer 數。 |
| `cuda_ldpc_cross_frame_flush_frames` | UE | 累積多少 frame 後強制送出 LDPC batch。 |
| `cuda_ldpc_cross_frame_flush_us` | UE | batch 最長等待時間，微秒。 |

這個 section 沒有 `enabled` 鍵；可用 backend 取決於實際建置選項與執行環境。

### 4.3 `ldpc`

| 鍵 | 說明 |
| --- | --- |
| `fixed_point` | 使用 int16 fixed-point layered-NMS decoder；false 為 float32。 |
| `fixed_point_scale` | demapper LLR 轉 int16 前的 2 的次方倍率。 |

## 5. `downlink` 與 `downlink_pipeline`

### 5.1 `downlink`

| 鍵 | 適用 | 說明 |
| --- | --- | --- |
| `center_freq` | 共用 | downlink carrier，Hz。 |
| `tx_gain` | BS | BS TX gain，dB。 |
| `tx_channel` | BS | UHD TX channel index。 |
| `tx_device_args` | BS | TX device override；空字串使用 `usrp_device.device_args`。 |
| `tx_clock_source` | BS | TX clock override。 |
| `tx_time_source` | BS | TX time override。 |
| `wire_format_tx` | BS | UHD TX wire format，通常 `sc16`。 |
| `rx_channel` | UE | UE downlink UHD RX channel index。 |
| `rx_wire_format` | UE | UE downlink RX wire format。 |
| `equalizer_mode` | UE | `zf` 或 `mmse`。 |
| `channel_tracking_mode` | UE | `disabled` 或 `pilot_phase`；常見 off/false/0/no 也會正規化為 disabled。 |
| `equalizer_mag_floor` | UE | channel inversion 使用的最小 `|H|²`。 |
| `channel_tracking_min_pilot_snr` | UE | pilot residual weight 太低時停止更新的門檻。 |
| `arq_enabled` | BS／UE | downlink ARQ 總開關，兩端須一致。 |
| `arq_window_packets` | BS／UE | ARQ window，範圍 1–32767。 |
| `arq_retransmit_timeout_ms` | BS | BS 重送 timeout；0 使用預設值。 |
| `arq_max_retries` | BS | 最大重送次數；0 表示不以次數限制。 |
| `arq_ordered_delivery` | UE | UE 是否等序交付 decoded packets。 |
| `arq_feedback_interval_ms` | UE | ACK feedback 最小間隔。 |

### 5.2 `downlink_pipeline`（BS）

| 鍵 | 說明 |
| --- | --- |
| `tx_circular_buffer_size` | BS frame circular buffer 容量。 |
| `data_packet_buffer_size` | encoded packet buffer 容量。 |

## 6. `uplink`

### 6.1 共用 duplex 與控制

| 鍵 | 說明 |
| --- | --- |
| `enabled` | UE→BS uplink 總開關。 |
| `duplex_mode` | `tdd` 或 `fdd`。 |
| `symbol_start` | TDD uplink window 第一個 symbol。 |
| `symbol_count` | TDD uplink window 長度；0 等同沒有 uplink window。 |
| `guard_symbols` | uplink window 開頭的 DL→UL guard symbols。 |
| `center_freq` | FDD uplink carrier；TDD 會忽略。 |
| `bs_dl_ul_timing_diff` | BS uplink RX window 相對 TX frame anchor 的 sample offset。 |
| `ue_timing_advance` | UE uplink TX 相對 RX frame anchor 的 sample advance。 |
| `idle_waveform` | 沒有 UDP payload 時使用 `zero` 或 `random_qpsk`。 |
| `debug_self_channel` | 估計 local TX leakage channel。 |
| `debug_self_scan_spectrum` | 輸出 peak-centered self-ZC spectrum；需先開啟 `debug_self_channel`。 |
| `debug_self_scan_slice_samples` | self scan 保留的 correlation samples；0 為一個 OFDM symbol。 |
| `ertm_to_enable` | 啟用 eRTM timing-offset 計算與 payload。 |
| `ertm_timing_metric` | `delay_magnitude` 或 `maximum_likelihood`。 |
| `ertm_delay_oversample_factor` | UE delay-spectrum IFFT oversampling，解析器限制 1–128。 |
| `ertm_debug_output_enabled` | 輸出 UE eRTM debug spectrum。 |
| `ertm_dl_rf_delay_samples` | 校正後的 downlink RF-chain delay。 |
| `ertm_ul_rf_delay_samples` | 校正後的 uplink RF-chain delay。 |
| `ertm_report_interval_frames` | BS eRTM payload/report 週期。 |

### 6.2 BS uplink RX

| 鍵 | 說明 |
| --- | --- |
| `rx_gain`、`rx_channel`、`rx_wire_format` | BS uplink RX gain、channel index 與 wire format。 |
| `rx_device_args`、`rx_clock_source`、`rx_time_source` | BS uplink RX 的可選 device／clock／time override。 |
| `rx_agc_enable`、`rx_agc_low_threshold_db`、`rx_agc_high_threshold_db` | BS uplink AGC 開關與上下門檻。 |
| `rx_agc_max_step_db`、`rx_agc_update_frames` | BS uplink AGC 單次最大步進與更新週期。 |
| `equalizer_mode`、`channel_tracking_mode` | BS uplink demod equalizer 與 pilot tracking。 |
| `equalizer_mag_floor`、`channel_tracking_min_pilot_snr` | inversion floor 與 tracking 門檻。 |
| `arq_enabled`、`arq_ordered_delivery` | BS 作為 uplink receiver 的 ARQ／等序交付。 |
| `arq_window_packets`、`arq_feedback_interval_ms` | uplink receiver window 與 ACK 間隔。 |

### 6.3 UE uplink TX

| 鍵 | 說明 |
| --- | --- |
| `tx_gain`、`tx_channel`、`wire_format_tx` | UE uplink TX gain、channel index 與 wire format。 |
| `arq_enabled`、`arq_window_packets` | UE 作為 uplink sender 的 ARQ 與 window。 |
| `arq_retransmit_timeout_ms`、`arq_max_retries` | uplink 重送 timeout 與最大重送次數。 |

## 7. `sensing` 與 `resource_preview`

### 7.1 `sensing`

| 鍵 | 適用 | 說明 |
| --- | --- | --- |
| `bi_enabled` | UE | 啟用 UE bistatic sensing。 |
| `range_fft_size` | BS／UE | range FFT size。 |
| `doppler_fft_size` | BS／UE | Doppler FFT size。 |
| `view_range_bins` | BS／UE | backend view 的 range bins；0 為全部。 |
| `view_doppler_bins` | BS／UE | backend view 的 Doppler bins；0 為全部。 |
| `output_mode` | BS／UE | `dense` 或 `compact_mask`。 |
| `on_wire_format` | BS／UE | sensing output 使用 `cf32` 或 `cf16`。 |
| `backend_processing_enabled` | BS／UE | 保留 runtime backend RD 處理／比較。 |
| `symbol_stride` | BS／UE | 感測處理的 symbol stride。 |
| `sensing_delay_correction_mode` | UE | `los_tracking` 或 `ertm_absolute`；後者要求 `ertm_to_enable: true`。 |
| `paired_frame_queue_size` | BS | paired TX/RX queue 容量。 |
| `rx_device_args`、`rx_clock_source`、`rx_time_source` | BS | 所有 sensing RX 的預設 override。 |
| `rx_wire_format` | BS | sensing RX 預設 wire format。 |
| `rx_channel_count` | BS | sensing RX channel 數；0 關閉。 |
| `rx_channels` | BS | 每通道設定陣列。 |

`rx_channels[]` 的所有欄位：

| 欄位 | 說明 |
| --- | --- |
| `usrp_channel` | UHD RX channel index。 |
| `device_args`、`clock_source`、`time_source`、`wire_format` | 此通道的 override；空字串沿用 sensing/global 值。 |
| `rx_gain` | 此通道 RX gain。 |
| `alignment` | 此通道 sample alignment offset。 |
| `rx_antenna` | UHD 回報的 antenna 名稱，例如 N310 常見的 `TX/RX` 或 `RX2`。 |
| `enable_system_delay_estimation` | 此通道只做 system delay estimation。 |
| `enable_sensing_output` | 是否輸出此通道 sensing 結果。 |
| `rx_cpu_core`、`processing_cpu_core` | RX／processing thread affinity；`-1` 或空值代表不綁定。 |

### 7.2 `resource_preview`

| 鍵 | 說明 |
| --- | --- |
| `data_resource_blocks` | 指定 payload／sensing-pilot 的矩形資源區。 |
| `mask_blocks` | 指定 sensing mask 的矩形資源區。 |

每個 block 必須有 `symbol_start`、`symbol_count`、`subcarrier_start`、`subcarrier_count`。
`data_resource_blocks[]` 可另有 `kind: payload` 或 `sensing_pilot`；`mask_blocks` 不使用 `kind`。

## 8. `network_output` 與 `runtime`

### 8.1 共用輸出控制

| 鍵 | 說明 |
| --- | --- |
| `control_port` | BS／UE runtime control ZMQ port。 |
| `udp_input_ip`、`udp_input_port` | BS：downlink payload input；UE：uplink payload input。 |
| `udp_output_ip`、`udp_output_port` | UE：decoded downlink output；BS：decoded uplink output。 |
| `udp_egress_pacer_enabled` | decoded UDP output 是否進入 queue/pacer。 |
| `udp_egress_pacer_target_mbps` | 固定 payload Mbps；`<=0` 自動估算。 |
| `udp_egress_pacer_queue_packets` | pacer queue 最大 datagram 數。 |
| `udp_egress_pacer_max_delay_ms` | 丟棄過舊 datagram 的門檻；`<=0` 關閉 age drop。 |
| `ertm_debug_ip`、`ertm_debug_port` | eRTM debug ZMQ endpoint。 |

### 8.2 BS `network_output`

| 鍵 | 說明 |
| --- | --- |
| `mono_sensing_output_enabled`、`mono_sensing_ip`、`mono_sensing_port` | monostatic sensing 開關與 endpoint。 |
| `uplink_channel_ip`、`uplink_channel_port` | uplink channel estimate endpoint。 |
| `uplink_pdf_ip`、`uplink_pdf_port` | uplink delay-spectrum endpoint。 |
| `uplink_constellation_ip`、`uplink_constellation_port` | uplink constellation endpoint。 |

### 8.3 UE `network_output`

| 鍵 | 說明 |
| --- | --- |
| `bi_sensing_output_enabled`、`bi_sensing_ip`、`bi_sensing_port` | bistatic sensing 開關與 endpoint。 |
| `channel_ip`、`channel_port` | downlink channel estimate endpoint。 |
| `pdf_ip`、`pdf_port` | downlink delay-spectrum endpoint。 |
| `constellation_ip`、`constellation_port` | downlink constellation endpoint。 |
| `self_channel_ip`、`self_channel_port` | local leakage channel endpoint。 |
| `self_pdf_ip`、`self_pdf_port` | local leakage delay-spectrum endpoint。 |
| `self_scan_ip`、`self_scan_port` | self scan spectrum endpoint。 |

### 8.4 UE `runtime`

| 鍵 | 說明 |
| --- | --- |
| `default_out_ip` | 未個別指定時的預設輸出 IP。 |
| `vofa_debug_ip`、`vofa_debug_port` | VOFA debug endpoint。 |

## 9. `sync_tracking`（UE）

| 鍵 | 說明 |
| --- | --- |
| `sync_queue_size` | sync-search queue 容量。 |
| `sync_cfo_alias_search_range_hz` | sync alias search 可涵蓋的最大絕對 CFO。 |
| `reset_hold_s` | invalid delay 持續多久後 hard reset。 |
| `desired_peak_pos` | delay peak 的目標 sample position。 |
| `predictive_delay` | 使用 CFO／tracking 預測 delay。 |
| `software_sync` | 啟用 software timing/frequency sync。 |
| `hardware_sync` | 啟用外接 OCXO 控制。 |
| `hardware_sync_tty` | OCXO serial TTY，例如 `/dev/ttyUSB0`。 |
| `ocxo_pi_kp_fast`、`ocxo_pi_ki_fast` | fast-stage PI gains。 |
| `ocxo_pi_kp_slow`、`ocxo_pi_ki_slow` | slow-stage PI gains。 |
| `ocxo_pi_switch_abs_error_ppm` | fast→slow 的絕對誤差門檻。 |
| `ocxo_pi_switch_hold_s` | 必須連續符合門檻的秒數。 |
| `ocxo_pi_max_step_fast_ppm`、`ocxo_pi_max_step_slow_ppm` | 兩階段單次最大 OCXO 調整。 |
| `ocxo_pi_max_step_ppm` | 舊相容鍵；同時覆寫 fast/slow max step。 |
| `akf_enable` | 啟用 adaptive Kalman filter。 |
| `akf_bootstrap_frames` | 啟動前累積 frame 數。 |
| `akf_innovation_window` | innovation history 長度。 |
| `akf_max_lag` | innovation autocorrelation 最大 lag。 |
| `akf_adapt_interval` | Q/R adaptation frame 週期。 |
| `akf_gate_sigma` | innovation outlier gate。 |
| `akf_tikhonov_lambda` | LS adaptation regularization。 |
| `akf_update_smooth` | adapted Q/R smoothing factor。 |
| `akf_q_wf_min`、`akf_q_wf_max` | white-frequency-noise coefficient 邊界。 |
| `akf_q_rw_min`、`akf_q_rw_max` | random-walk-frequency-noise coefficient 邊界。 |
| `akf_r_min`、`akf_r_max` | observation noise variance 邊界。 |

## 10. `measurement`

| 鍵 | 說明 |
| --- | --- |
| `measurement_enable` | 啟用 measurement payload／統計模式。 |
| `measurement_mode` | measurement 模式名稱。 |
| `measurement_run_id` | 此次量測 ID。 |
| `measurement_output_dir` | 量測結果目錄。 |
| `measurement_payload_bytes` | 每個 measurement packet payload bytes。 |
| `measurement_prbs_seed` | PRBS seed。 |
| `measurement_packets_per_point` | 每個測點 packet 數。 |
| `measurement_max_packets_per_frame` | 每 frame 最大 measurement packets；0 不限制。 |

## 11. CPU 與日誌

### 11.1 `cpu_cores`

| 鍵 | 適用 | 說明 |
| --- | --- | --- |
| `downlink_cpu_cores` | BS／UE | BS TX pipeline；UE 最多三個主 RX/process/bit-processing cores。 |
| `demod_worker_cpu_cores` | UE | CPU OFDM demod workers。 |
| `ldpc_worker_cpu_cores` | UE | CPU LDPC decode workers。 |
| `sensing_cpu_cores` | UE | bistatic sensing workers。 |
| `uplink_cpu_cores` | BS／UE | uplink RX/TX workers。 |
| `main_cpu_core` | BS／UE | main thread；`-1` 不綁定。 |

CPU index 必須存在於執行主機；不要直接複製另一台 PC 的 core mapping。

### 11.2 `logging`

| 鍵 | 說明 |
| --- | --- |
| `default_level` | `off`、`error`、`warn`、`info`、`debug`。 |
| `timestamps` | 加上本機時間戳。 |
| `force_error` | 無論 module level 都輸出不可恢復錯誤。 |
| `modules` | `module.path: level` map；未列出的 module 繼承父層或 default。 |

## 12. `power_control`

### 12.1 模式開關與固定 plan

| 鍵 | 說明 |
| --- | --- |
| `enabled` | Power Control 總開關。 |
| `optimizer_enabled` | BS CSI optimizer；UE 必須為 false。 |
| `dynamic_enabled` | announcement／ACK 動態 plan。 |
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

### 12.2 BS optimizer

| 鍵 | 說明 |
| --- | --- |
| `optimizer_sensing_mode` | `MF` 或 `RF`。 |
| `optimizer_sensing_csi_source` | `analytic` 使用解析式目標；`monostatic` 使用 BS 感知 CSI。一般模式的通訊限制仍來自 uplink CSI。 |
| `optimizer_standalone_monostatic` | 無 UE 模式；只用 Monostatic CSI，BS 本機 staging／activation，不執行 announcement／ACK。 |
| `optimizer_average_power`、`optimizer_peak_power` | optimizer 平均與單 subcarrier 峰值功率限制。 |
| `optimizer_minimum_average_rate` | optimizer 最低平均 bits/RE；standalone 時為感測波形星座下限，建議 `6.0`。設 `0` 會退化為全 QPSK。 |
| `optimizer_ber_threshold` | optimizer 使用的 BER 約束。 |
| `optimizer_communication_noise` | optimizer 通訊 noise model；不是 simulator SNR 開關。 |
| `optimizer_coherent_symbols` | sensing objective coherent symbols。 |
| `optimizer_clutter_power_other` | 非目標 clutter power。 |
| `optimizer_bilevel_max_iterations` | bilevel solver 最大迭代數。 |
| `optimizer_bilevel_step_power`、`optimizer_bilevel_step_rate` | bilevel power/rate search 步進。 |
| `optimizer_dual_search_rate_samples` | dual rate search sample 數。 |
| `optimizer_dual_search_power_samples` | dual power search sample 數。 |
| `optimizer_dual_search_mf_rate_max` | MF rate search 上限。 |
| `optimizer_dual_search_rf_rate_max` | RF rate search 上限。 |
| `csi_ewma_alpha` | reciprocal CSI EWMA 權重，範圍 `(0,1]`。 |
| `csi_min_observations` | 產生 CSI snapshot 前的最少 observation 數。 |
| `optimizer_update_interval_frames` | 兩次 optimizer 更新的最小 frame 間隔。 |
| `csi_normalize_mean_gain` | 是否正規化 CSI mean gain。 |
| `csi_target_mean_gain` | 正規化後目標 mean gain。 |
| `csi_channel_gain_floor` | channel gain 的正數下限。 |
| `optimizer_monostatic_channel` | Joint 模式使用的 BS sensing channel index。 |
| `optimizer_joint_csi_max_age_frames` | communication／monostatic CSI 允許的最大 frame 差。 |
| `optimizer_activation_lead_frames` | candidate 預定 activation 的提前量。 |
| `optimizer_plan_id_base` | 動態 plan ID 起點。 |

BS 開啟 optimizer 必須同時設定 `power_control.enabled: true` 與 `uplink.enabled: true`。

### 12.3 動態 plan

| 鍵 | 說明 |
| --- | --- |
| `dynamic_announcement_interval_frames` | 未收到 ACK 時的 announcement frame 間隔。 |
| `dynamic_maximum_announcement_retries` | 最大重送次數；0 表示持續重送直到 ACK。 |

BS 動態模式要求 optimizer 與 uplink；UE 動態模式要求 uplink，且 `optimizer_enabled` 必須為 false。

## 13. `offline_recorder`

| 鍵 | 說明 |
| --- | --- |
| `enable` | 啟用 Dataset 錄製。 |
| `output_dir` | Dataset parent／輸出目錄。 |
| `dataset_id` | Dataset 唯一 ID；BS、UE 不可相同。 |
| `node_id` | 節點 ID，例如 `bs0`、`ue0`。 |
| `profile` | capture profile，見下表。 |
| `queue_capacity_frames` | writer queue frame 容量，必須大於 0。 |
| `start_trigger` | `immediate` 或 `first_payload`。 |
| `start_frame` | trigger 後略過的起始 frame index。 |
| `max_frames` | 每個 role/stream 的最大 frame 數；0 不限制。 |
| `frame_stride` | 每隔多少 eligible frame 保存一次，必須大於 0。 |
| `drop_policy` | `drop_newest` 或 `stop_recording`。 |
| `capture_pre_sync_raw_iq` | UE 專用：在進入 `NORMAL` 前保存 RX stream raw IQ；不受 `start_trigger` 限制。 |
| `pre_sync_start_batch` | 略過前 N 個同步搜尋 batch。 |
| `pre_sync_max_batches` | 最多保存的同步搜尋 batch；啟用時必須大於 0。 |
| `pre_sync_batch_stride` | 每隔多少同步搜尋 batch 保存一次，必須大於 0。 |
| `pre_sync_stop_after_normal` | 第一次進入 `NORMAL` 後停止新增預同步擷取；false 可保留後續重同步。 |
| `save_raw_iq` | 覆寫 profile 的 raw IQ 保存決策。 |
| `save_grid` | 覆寫 grid 保存決策。 |
| `save_bits` | 覆寫 bits/payload 保存決策。 |
| `save_channel` | 覆寫 channel estimate 保存決策。 |
| `save_llr` | 覆寫 LLR 保存決策。 |
| `save_rd` | 覆寫 range-Doppler 保存決策。 |
| `yaml_snapshots` | 要複製進 Dataset 的 YAML 路徑陣列。 |

| Profile | 主要用途 |
| --- | --- |
| `metadata_only` | 只保存 identity／metadata。 |
| `communication_minimal` | 通訊 bits、payload、LLR、channel 等低容量資料。 |
| `communication_full` | 加入 IQ／grid，支援完整通訊分析與 Replay。 |
| `sensing_paired` | paired TX/RX 與 channel。 |
| `sensing_full` | 加入完整 sensing／RD artifacts。 |
| `isac_full` | 通訊與感測完整錄製。 |
| `tx_only` | 只需 TX ground truth 的流程。 |
| `rx_only` | 只需 RX observation 的流程。 |

`drop_newest` 會保留舊資料並記錄 dropped frame；`stop_recording` 遇到 queue 壓力即停止錄製。
正式實驗應正常停止程序，讓 writer drain queue 並把 Dataset status 寫成 `complete`。
預同步 raw IQ 先有界暫存在 UE RAM，正常停止時才寫入；強制終止或斷電會遺失尚未 flush 的 batch。

## 14. 必須保持一致的設定

- BS／UE／ChannelSimulator：`radio_backend`、simulation `session`、sample rate、FFT、CP、frame symbols。
- BS／UE：downlink center frequency、sync、pilot、TDD window、Power Control plan contract。
- 動態 Power Control：BS/UE uplink 都必須啟用；BS optimizer 開啟、UE optimizer 關閉。
- 兩台 N310：clock/time source 必須符合實際 10 MHz／PPS 接線。
- 每個 Run：使用新的 Dataset ID／輸出目錄，並保存實際啟動的 `BS.yaml`、`UE.yaml`。
- CPU affinity、USRP IP、channel、antenna 與 gain 必須依當次主機和接線重新確認。

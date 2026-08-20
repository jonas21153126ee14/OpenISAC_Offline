# OpenISAC Offline Power‑Control – Configuration Guide

> **What this file contains**
> * A **section‑by‑section walk‑through** of every YAML key.
> * A short description of the setting, its data type, valid values, and default.
> * How the setting is used in the code (e.g., `BSEngine`, `UE`, `RecorderManager`).
> * Practical tips on how to tune it for a real N310 deployment, a simulation run, or a hybrid test.

> **When to edit**
> * The file is normally edited in a *branch* or a *personal fork*.
> * After changing a setting, run `scripts/run_*` or `python3 scripts/preflight_recording.py` to validate the new config.
> * Commit the modified `.yaml` to your workspace – it is *persistent* across sessions.

---

## 1. Common Sections

| Section | Purpose | Typical values |
|---------|---------|----------------|
| **radio** | Which radio HAL to use (UHD or simulator) | `radio_backend: uhd` or `sim` |
| **rf_sampling** | Baseband sample rate & bandwidth | `sample_rate: 30720000` (Hz) |
| **usrp_device** | Device args that identify the USRP | `"type=n3xx, addr=192.168.20.2, master_clock_rate=122.88e6 …"` |
| **clock_time** | Global clock & PPS source | `clock_source: internal` or `external` |
| **ofdm_frame** | OFDM waveform parameters | `fft_size: 1024`, `cp_length: 128`, etc. |
| **power_control** | Optional power‑control switch & tuning | `enabled: false` |
| **cuda** | CUDA pipeline sizes (optional) | `cuda_mod_pipeline_slots: 3` |
| **downlink / uplink** | Transmit/receive RF chain | `center_freq`, `tx_gain`, `rx_gain`, `tx_channel`, `rx_channel` |
| **sensing** | Sensing‑specific settings (channel count, FFT sizes) | `rx_channel_count: 1` |
| **network_output** | TCP/UDP/ZMQ endpoints | `udp_input_port: 50000` |
| **cpu_cores** | Which cores each thread should run on | `[1,2,3]` |
| **runtime / debug** | Logging & debugging options | `logging.default_level: warn` |
| **offline_recorder** | Where to store the dataset & snapshot behaviour | `enable: true`, `output_dir: ./data/...` |

> **NOTE**
> Some keys appear in multiple YAMLs (e.g., `downlink` in `BS_N310_Monostatic.yaml` and `UE_N310_Bistatic.yaml`).
> The values are *per‑role* (BS vs UE) and must be tuned separately.

---

## 2. `radio` (Hardware Abstraction)

| Key | Type | Meaning | Typical Value |
|-----|------|---------|---------------|
| `radio_backend` | string | Choose between real hardware (`uhd`) or the simulator (`sim`). | `uhd` for N310, `sim` for local testing |
| `radio_backend` (sim only) | `sim` | – | – |

> **How to switch**
> Replace `uhd` with `sim` to run everything in the channel‑simulator.
> Remember that the simulator **does not** model the exact hardware timing (e.g., PPS), so for timing‑sensitive experiments you must use `uhd`.

---

## 3. `rf_sampling`

| Key | Type | Meaning | Typical Value |
|-----|------|---------|---------------|
| `sample_rate` | integer | Baseband sampling rate in Hz. Must match the USRP hardware. | `30720000` (30.72 MHz) |
| `bandwidth` | integer | Analog bandwidth in Hz; normally equal to `sample_rate`. | `30720000` |

> **Tip**
> If you change `sample_rate`, adjust the OFDM parameters (`fft_size`, `num_symbols`, etc.) to keep a constant symbol duration (≈ `fft_size + cp_length` samples per OFDM symbol).

---

## 4. `usrp_device`

| Key | Type | Meaning | Example |
|-----|------|---------|---------|
| `device_args` | string | `multi_usrp::make()` arguments that identify the device. | `"type=n3xx, addr=192.168.20.2, master_clock_rate=122.88e6, num_recv_frames=2048, num_send_frames=2048"` |
| `clock_source` | string | Optional clock source for this device (e.g., `external`, `internal`, `gpsdo`). | `"external"` |
| `time_source` | string | Optional PPS / time source. | `"external"` |

> **Choosing the address**
> - Use the USRP’s Ethernet IP (`addr=`).
> - Ensure that the IP is reachable from the machine running the code.
> - If you have two N310s on the same network, give each a unique IP (e.g., `192.168.20.2`, `192.168.20.3`).

---

## 5. `clock_time`

| Key | Type | Meaning | Typical Value |
|-----|------|---------|---------------|
| `clock_source` | string | Global reference clock (`internal`, `external`, `gpsdo`). | `internal` |
| `time_source` | string | PPS reference (must match `clock_source`). | `internal` |

> **When to change**
> If you want to sync two USRP units over a common 10 MHz/ PPS, set both `clock_source` and `time_source` to the same external source (e.g., a GPSDO). 
> If you run a single USRP, `internal` is usually fine.

---

## 6. `ofdm_frame`

| Key | Type | Meaning | Typical Value |
|-----|------|---------|---------------|
| `fft_size` | integer | Number of subcarriers per OFDM symbol. | `1024` |
| `cp_length` | integer | Length of cyclic prefix in samples. | `128` |
| `sync_pos` | integer | Index of the sync symbol in the frame. | `1` |
| `enable_sec_sync_symbol` | bool | Use a duplicate sync symbol before the main sync. | `false` |
| `enable_cfo_training_sequence` | bool | Use a repeated CFO training field after sync. | `false` |
| `cfo_training_period_samples` | integer | Repetition period of the CFO training field. | `16` |
| `num_symbols` | integer | Number of OFDM symbols per frame. | `100` |
| `sensing_symbol_num` | integer | Number of symbols used for sensing (usually same as `num_symbols`). | `100` |
| `zc_root` | integer | Zadoff‑Chu root for sync / pilot symbols. | `29` |
| `pilot_positions` | list[int] | Indices of comb‑pilot subcarriers. | `[571, 631, …, 451]` |
| `midframe_pilot_symbols` | list[int] | Indices of mid‑frame pilot symbols. | `[]` |
| `midframe_pilot_seed` | integer | Seed for generating mid‑frame pilots. | `1296453708` |

> **Tuning**
> - **Symbol rate**: `symbol_duration = (fft_size + cp_length) / sample_rate`.
> - **Data rate**: `data_rate = bits_per_symbol * (num_data_subcarriers / fft_size) * (1 / symbol_duration)`.
> - **Preamble length**: Adjust `num_symbols` if you need longer sync.

---

## 7. `power_control`

| Key | Type | Meaning | Typical Value |
|-----|------|---------|---------------|
| `enabled` | bool | Enable the power‑control subsystem. | `false` |
| `optimizer_enabled` | bool | Generate CSI‑based power‑control plans at the BS. | `false` |
| `dynamic_enabled` | bool | Apply received power‑control plans on the UE. | `false` |

> **When to enable**
> - Use `optimizer_enabled: true` only if you have a *uplink* path and an active UE to acknowledge the plan.
> - If you run a pure sensing experiment, leave all three flags `false`.

`power_control` 相關設定位於 YAML 的 `power_control` 區塊。 你可以根據實驗需求切換下列三個開關：
1. `enabled` – 是否啟用整個功率控制子系統。
2. `optimizer_enabled` – BS 端是否產生 CSI‑based power‑control 計畫。
3. `dynamic_enabled` – UE 端是否接收並應用來自 BS 的功率控制計畫。

以 `BS_N310_Monostatic.yaml` 為例，將所有開關設為 `true`：
```yaml
power_control:
  enabled: true
  optimizer_enabled: true
  dynamic_enabled: true
```
這表示 BS 端會啟用功率控制，並且 UE 端也會參與。 若想只開啟 BS 端，將 `dynamic_enabled: false`。


---

## 8. `cuda`

| Key | Type | Meaning | Typical Value |
|-----|------|---------|---------------|
| `cuda_mod_pipeline_slots` | int | Number of CUDA modulation pipeline slots. | `3` |
| `cuda_demod_pipeline_slots` | int | (UE only) CUDA demod slots. | `3` |
| `cuda_ldpc_decoder_backend` | string | Backend for LDPC decoder (`gpu` or `cpu`). | `gpu` |
| `cuda_ldpc_worker_buffers` | int | Number of CUDA LDPC async buffers. | `3` |
| `cuda_ldpc_cross_frame_flush_frames` | int | Max frames accumulated before CUDA LDPC flush. | `2` |
| `cuda_ldpc_cross_frame_flush_us` | int | Max micro‑seconds before flush. | `1000` |

> **Enabling CUDA**
> Requires a CUDA‑capable GPU and the OpenCLAW CUDA plugin. 
> Set `cuda.enabled: true` in the YAML and install the plugin.
> The defaults work for most setups; adjust only if you see GPU stalls.

---

## 9. `downlink`

- **TX 端 (發射)** – 在 N310 上，每個 RF 端口（RF0~RF3）都提供 **TX/RX 組合** 以及一個 **僅接收** 的 RX2 端口。 這裡的 `tx_channel` 指定要用於傳送的 **RF 端口編號**（0~3）。 例如：
  ```yaml
  downlink:
    tx_channel: 0  # 使用 RF0 端口進行發射
  ```
  若你想使用 RF1，則將 `tx_channel: 1`。  對於 TX，RX2 端口不會被使用。

- **RX 端 (接收)** – 接收端口由 `sensing.rx_channels[*].usrp_channel` 指定，對應 N310 的 RF 端口編號（0~3）。  每個 RF 端口同時還擁有一個 RX2 端口，適合用於多天線或多通道接收。  例如：
  ```yaml
  sensing:
    rx_channels:
      - usrp_channel: 0  # RF0
        rx_antenna: RX2  # RX2 端口的天線
      - usrp_channel: 1  # RF1
        rx_antenna: RX2
  ```
  這樣就能同時利用 RF0 與 RF1 兩個端口的 RX2 天線接收信號。

- **TX / RX 天線選擇** – 只需將 `rx_antenna` 設為 `RX1`（若存在）或 `RX2`。  N310 只有 `RX2` 端口可用；若配置檔中仍然使用 `RX1`，請將其改為 `RX2` 或刪除。

| Key | Type | Meaning | Typical Value |
|-----|------|---------|---------------|
| `center_freq` | int | TX carrier frequency (Hz). | `2400000000` (2.4 GHz) |
| `tx_gain` | int | TX RF gain (dB). | `30` |
| `tx_channel` | int | RF channel used for TX (`0` → RF‑0, `1` → RF‑1). | `0` |
| `tx_device_args` | string | Override `device_args` for TX only. | `""` |
| `tx_clock_source` | string | Override clock source for TX. | `""` |
| `tx_time_source` | string | Override time source for TX. | `""` |
| `wire_format_tx` | string | Wire format (`sc16`, `sc8`). | `sc16` |
| `arq_enabled` | bool | Enable ARQ on the BS transmitter. | `false` |
| `arq_window_packets` | int | ARQ window size. | `256` |
| `arq_retransmit_timeout_ms` | int | Retransmit timeout (ms). | `100` |
| `arq_max_retries` | int | Max retries (0 = unlimited). | `5` |

> **Selecting the TX channel**
> - For a **monostatic** run you typically use `tx_channel: 0` (RF‑0).
> - If you want to test **dual‑TX** (e.g., for MIMO), set `tx_channel: 1` and adjust the matching `rx_channel` in the sensing section.

---

## 10. `uplink`

> **Only present in the UE YAML** – the UE is the receiver of the downlink and the transmitter of the uplink.

| Key | Type | Meaning | Typical Value |
|-----|------|---------|---------------|
| `enabled` | bool | Enable UE uplink transmission. | `false` |
| `duplex_mode` | string | TDD (`tdd`) or FDD (`fdd`). | `tdd` |
| `symbol_start` | int | First uplink OFDM symbol in the downlink frame. | `90` |
| `symbol_count` | int | Length of uplink window (symbols). | `10` |
| `guard_symbols` | int | Guard symbols before uplink. | `1` |
| `bs_dl_ul_timing_diff` | int | Timing difference between BS DL and UE UL (samples). | `50` |
| `ertm_to_enable` | bool | eRTM TO estimation enabled. | `false` |
| `ertm_report_interval_frames` | int | eRTM reporting cadence. | `32` |
| `rx_channel` | int | RF channel for UE UL receive. | `0` |
| `rx_wire_format` | string | Wire format. | `sc16` |
| `rx_device_args` | string | Override for RX. | `""` |
| `rx_clock_source` | string | Override for RX. | `""` |
| `rx_time_source` | string | Override for RX. | `""` |
| `rx_agc_enable` | bool | Enable hardware AGC. | `true` |
| `rx_agc_low_threshold_db` | float | AGC lower threshold (dB). | `14.0` |
| `rx_agc_high_threshold_db` | float | AGC upper threshold (dB). | `16.0` |
| `rx_agc_max_step_db` | float | Max AGC step (dB). | `1.0` |
| `rx_agc_update_frames` | int | AGC update frequency (frames). | `4` |
| `arq_enabled` | bool | Enable uplink ARQ. | `false` |
| `arq_ordered_delivery` | bool | In‑order delivery. | `false` |
| `arq_window_packets` | int | ARQ window size. | `256` |
| `arq_feedback_interval_ms` | int | Feedback interval. | `10` |
| `ue_timing_advance` | int | UE timing advance (samples). | `50` |

> **TDD vs FDD**
> - In **TDD** you share the same carrier for downlink and uplink, so the `symbol_start`/`symbol_count` define the UL window.
> - In **FDD** you would have separate RF channels for DL and UL (`tx_channel` vs `rx_channel`).
>   The YAML for FDD is not fully exercised in the repo; you would set `duplex_mode: fdd` and adjust the channel indices.

---

## 11. `sensing`

| Key | Type | Meaning | Typical Value |
|-----|------|---------|---------------|
| `rx_wire_format` | string | Wire format for sensing RX. | `sc16` |
| `rx_device_args` | string | Override device args for sensing. | `""` |
| `rx_clock_source` | string | Override clock source. | `""` |
| `rx_time_source` | string | Override time source. | `""` |
| `rx_channel_count` | int | Number of sensing RX channels. | `1` |
| `rx_channels` | list[object] | Per‑channel config. | See below |
| `range_fft_size` | int | FFT size for range dimension. | `1024` |
| `doppler_fft_size` | int | FFT size for Doppler dimension. | `100` |
| `output_mode` | string | `dense` or `compact_mask`. | `dense` |
| `backend_processing_enabled` | bool | Keep runtime RD for offline comparison. | `true` |
| `symbol_stride` | int | Symbol stride for sensing. | `20` |
| `paired_frame_queue_size` | int | Size of the pairing queue. | `64` |

> **`rx_channels` entry fields**
>
> | Field | Type | Meaning | Example |
> |-------|------|---------|---------|
> | `usrp_channel` | int | RF channel. | `0` |
> | `device_args` | string | Override for this channel. | `""` |
> | `clock_source` | string | Override. | `""` |
> | `time_source` | string | Override. | `""` |
> | `wire_format` | string | Override. | `""` |
> | `rx_gain` | int | Gain in dB. | `30` |
> | `alignment` | int | Sample‑offset alignment. | `67` |
> | `rx_antenna` | string | Antenna name (e.g., `RX1`, `RX2`). | `RX2` |
> | `enable_system_delay_estimation` | bool | Run only delay estimation. | `false` |
> | `rx_cpu_core` | int | CPU core for this channel’s RX thread. | `4` |
> | `processing_cpu_core` | int | CPU core for sensing processing. | `5` |
>
> **Choosing antennas**
> - The antenna name must match what the USRP reports (`uhd_usrp_probe -s`).
> - Common names: `RX1`, `RX2`, `TX1`, `TX2`.
> - If you want **multi‑antenna** (e.g., 2 × 2 MIMO sensing), add two entries to `rx_channels`, each with a different `usrp_channel` and `rx_antenna`.

---

## 12. `network_output`

| Key | Type | Meaning | Typical Value |
|-----|------|---------|---------------|
| `udp_input_ip` | string | IP to bind for downlink UDP payload. | `0.0.0.0` |
| `udp_input_port` | int | UDP port for downlink payload. | `50000` |
| `mono_sensing_ip` | string | Monostatic sensing ZMQ bind IP. | `0.0.0.0` |
| `mono_sensing_port` | int | Monostatic sensing ZMQ bind port. | `8888` |
| `uplink_channel_ip` | string | Uplink channel‑estimate ZMQ bind IP. | `0.0.0.0` |
| `uplink_channel_port` | int | Uplink channel‑estimate ZMQ bind port. | `12358` |
| `uplink_pdf_ip` | string | Uplink delay‑spectrum ZMQ bind IP. | `0.0.0.0` |
| `uplink_pdf_port` | int | Uplink delay‑spectrum ZMQ bind port. | `12359` |
| `uplink_constellation_ip` | string | Uplink constellation ZMQ bind IP. | `0.0.0.0` |
| `uplink_constellation_port` | int | Uplink constellation ZMQ bind port. | `12356` |
| `control_port` | int | ZMQ port for runtime control commands. | `9999` |

---

## 13. `cpu_cores`

| Key | Type | Meaning | Typical Value |
|-----|------|---------|---------------|
| `downlink_cpu_cores` | list[int] | Cores for BS downlink threads. | `[1,2,3]` |
| `uplink_cpu_cores` | list[int] | Cores for UE uplink threads. | `[]` |
| `main_cpu_core` | int | Core for the main thread. | `6` |

---

## 14. `runtime / debug`

| Key | Type | Meaning | Typical Value |
|-----|------|---------|---------------|
| `logging.default_level` | string | Global default logging level (`off|error|warn|info|debug`). | `warn` |
| `logging.timestamps` | bool | Prefix each line with local timestamps. | `false` |
| `logging.force_error` | bool | Always emit `Error` regardless of level. | `true` |
| `logging.modules` | dict | Override per‑module log level. | `{}` |

---

## 15. `offline_recorder`

| Key | Type | Meaning | Typical Value |
|-----|------|---------|---------------|
| `enable` | bool | Enable recording of all runtime data. | `true` |
| `output_dir` | string | Directory to store data files. | `./data/n310_monostatic_run001` |
| `dataset_id` | string | Identifier for the dataset. | `n310_monostatic_run001_bs` |
| `node_id` | string | Identifier for the node (BS or UE). | `bs0` |
| `profile` | string | Recorder profile that determines which files are captured. | `sensing_full` |
| `queue_capacity_frames` | int | Queue size in frames. | `256` |
| `start_trigger` | string | When to start recording (`immediate`, `first_payload`, etc.). | `immediate` |
| `start_frame` | int | Frame number to start. | `0` |
| `max_frames` | int | Max frames to record. | `100` |
| `frame_stride` | int | Step between recorded frames. | `1` |
| `drop_policy` | string | When the queue is full (`drop_newest` or `drop_oldest`). | `drop_newest` |
| `yaml_snapshots` | list[string] | YAML files to snapshot for reproducibility. | `[BS.yaml]` |

---

## 16. Tips & Best Practices

1. **Keep `sample_rate` in sync** – The USRP must be driven at the same rate as all other components. If you change it, adjust the OFDM parameters to keep a constant symbol duration.
2. **Validate RF channel mapping** – Use `uhd_usrp_probe -s` to list the antenna names on each RF channel. Ensure that `rx_antenna` matches the output of this command.
3. **Clock/Time source** – For *two‑node* deployments you must set **both** `clock_source` and `time_source` to the same external reference (e.g., GPSDO). Using different sources will break synchronization.
4. **Power‑control** – Leave all power‑control flags `false` unless you have a fully‑functional uplink path and plan to experiment with power‑control algorithms.
5. **CUDA** – Enable only if you have an NVIDIA GPU and have installed the OpenCLAW CUDA plugin. Without it, setting CUDA keys will be silently ignored.
6. **CPU core binding** – The `cpu_cores` section is optional. If omitted, the OS will schedule threads arbitrarily. For real‑time experiments, bind the critical threads to dedicated cores as shown.
7. **Recording** – When `enable: true`, every `RecorderEvent` is written to `events.jsonl`. Use `offline_recorder.yaml_snapshot` to capture a *snapshot* of the configuration at the time of the run – this makes the dataset fully reproducible.
8. **Debugging** – Increase `logging.default_level` to `debug` for verbose output, or set a per‑module level in `logging.modules` (e.g., `logging.modules: {bse: debug, ue: debug}`).

---

## 17. Example: Switching to the Simulator

```yaml
radio:
  radio_backend: sim
# Keep the rest of the config identical – the simulator will emulate the USRP.
```

You can then run the whole pipeline on a laptop without any hardware.

---

## 18. Example: Enabling Dual‑RX MIMO

```yaml
sensing:
  rx_channel_count: 2
  rx_channels:
    - usrp_channel: 0
      rx_antenna: RX1
      rx_gain: 30
    - usrp_channel: 1
      rx_antenna: RX2
      rx_gain: 30
```

Now the recorder will capture two independent RX streams, each on its own RF channel.

---

## 19. Conclusion

This guide covers every key that appears in the OpenISAC configuration YAMLs.  By following the rules above you can reliably **build, tune, and debug** the system for a variety of test scenarios – from pure offline simulation to a full‑scale dual‑USRP experiment.

Happy testing!

---

> **Contact** – If you run into any ambiguity or need a deeper dive into a specific parameter, check the corresponding section of the OpenISAC source code (`src/`, `include/`) or raise a ticket in the project’s issue tracker.

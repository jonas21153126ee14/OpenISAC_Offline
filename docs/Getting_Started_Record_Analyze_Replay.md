# OpenISAC Offline Start Guide: Install, Record, Analyze, and Replay

This is the main operating guide for OpenISAC Offline. Simulation and physical USRPs use the same Dataset,
analysis, and Replay layers; only the radio backend, hardware synchronization, and launch procedure differ.

```text
Communication
├── DL: BS → UE
└── UL: UE → BS
Sensing
├── Monostatic: BS → Target → BS
└── Bistatic: BS → Target → UE
```

This guide assumes the repository is located at:

```text
~/workarea/OpenISAC_Offline
```

Use `~/...`, not `/~/...`: a leading tilde expands to the current user's home directory, while `/~/...`
means a literal directory named `~` under `/`. Each procedure states the Terminal working directory and does
not depend on a particular host name. From `build-release`, return to the repository root with `cd ..`.

## 1. What one recording contains

With `profile: isac_full`, one Run captures all four measurement paths:

| Path | Dataset roles | Main artifacts |
| --- | --- | --- |
| DL | `bs_downlink_tx`, `ue_downlink_rx` | payload, bits, QPSK, IQ, Grid, channel, LLR, packet identity |
| UL | `ue_uplink_tx`, `bs_uplink_rx` | the same plus TDD/FDD active-window metadata |
| Monostatic | `bs_monostatic_rx_ch<N>` | paired IQ/Grid, pre/post-MTI channel, runtime RD |
| Bistatic | `ue_bistatic` | paired Grid, pre/post-MTI channel, runtime RD, LOS reference |

The analysis produces separate BS and UE communication reports, separate BS monostatic and UE bistatic
sensing reports, aggregate JSON/CSV files, constellation plots, RD plots, and slow-motion RD videos.

For the internal design, see [How Offline integrates with OpenISAC](Offline/Offline_System_Architecture_zh-TW.md).

## 2. Retained configuration templates

Only five entry-point YAML files remain in `config/`, covering three supported scenarios:

| Template | Purpose | ChannelSimulator |
| --- | --- | --- |
| `BS_Sim_Record.yaml` | Simulated BS, DL/UL, monostatic sensing, Recorder | Required |
| `UE_Sim_Record.yaml` | Simulated UE, DL/UL, bistatic sensing, Recorder | Required |
| `BS_N310_Monostatic.yaml` | One N310/one PC, BS monostatic sensing | Not used |
| `BS_N310_Bistatic.yaml` | Two-station BS PC/N310 | Not used |
| `UE_N310_Bistatic.yaml` | Two-station UE PC/N310 | Not used |

The N310 baseline uses the verified 51.2 MS/s rate, 122.88 MHz master clock, and SFP1 address 192.168.20.2.
The one-station template uses TX channel 0 and sensing RX channel 1. Both N310s in the two-station scenario
must be physically connected to a shared 10 MHz and PPS source.

### 2.1 Valid `offline_recorder.profile` values

`profile` accepts exactly the following eight lowercase values. A spelling or case error stops startup with
`unknown offline recorder profile`. The artifact list below shows the defaults before any `save_*` override:

| `profile` | Enabled recording hooks | Default available artifacts | Intended use |
| --- | --- | --- | --- |
| `metadata_only` | Communication TX and RX | Metadata only; no IQ/Grid/bits/channel/LLR/RD | Timing, frame identity, event, and Recorder-load checks |
| `communication_minimal` | Communication TX and RX | Grid, bits, channel, LLR; no raw IQ or RD | Space-efficient BER/BLER/EVM, packet, and channel analysis |
| `communication_full` | Communication TX and RX | Raw IQ, Grid, bits, channel, LLR; no RD | Complete DL/UL analysis and IQ Replay |
| `sensing_paired` | Monostatic and bistatic sensing | Paired raw IQ/Grid and channel; no runtime RD | Preserve inputs for offline RD recomputation while saving RD storage |
| `sensing_full` | Monostatic and bistatic sensing | Paired raw IQ/Grid, channel, runtime RD | Complete sensing analysis; required by the one-N310 template |
| `isac_full` | Communication TX/RX and sensing | Raw IQ, Grid, bits, channel, LLR, runtime RD | Combined communication and sensing; used by two-N310 and simulation templates |
| `tx_only` | Communication TX only | Raw IQ, Grid, bits; no RX/channel/LLR/RD/sensing | Transmitter debugging; not usable for sensing analysis |
| `rx_only` | Communication RX only | Raw IQ, Grid, bits, channel, LLR; no TX/RD/sensing | Receiver/demodulator debugging; not usable for sensing analysis |

Frame metadata is still written. “Default artifacts” means the Recorder requests an artifact only when the
selected runtime hook actually produces it. `save_raw_iq`, `save_grid`, `save_bits`, `save_channel`,
`save_llr`, and `save_rd` under `offline_recorder` can override the artifact defaults, for example:

```yaml
offline_recorder:
  profile: communication_full
  save_raw_iq: false
  save_llr: false
```

The `save_*` keys do not enable hooks excluded by the profile. In particular, `tx_only` plus `save_rd: true`
still has no sensing RX data and cannot reconstruct an RD result. Use `sensing_full` for one-station sensing,
or `isac_full` when one Run must contain both communication and sensing. Run
`scripts/preflight_recording.py` after editing so its capacity estimate reflects the selected profile and
overrides.

### 2.2 Power Control and APSK architecture

Power Control applies only to communication payload REs. Synchronization, headers, comb pilots, sensing
pilots, and guard REs retain their fixed formats. The closed loop is:

```text
UE uplink pilot -> BS per-subcarrier CSI -> EWMA/floor/normalization
                -> Phase2 MF/RF optimizer
                -> constellation[k] + power_linear[k]
                -> Phase4 announcement/ACK/activation
                -> BS mapper / UE plan-aware max-log demapper
                -> Offline metadata, events, BER/EVM, and safety analysis
```

The current catalog contains QPSK, 16QAM, 64QAM, 256QAM, 8APSK, 16APSK, and 32APSK. Every
constellation is zero-mean and normalized to unit average symbol energy. The fixed APSK layouts are:

| Constellation | bits/symbol | Points per ring | Radii before normalization |
| --- | ---: | --- | --- |
| 8APSK | 3 | `[4, 4]` | `[1, 2.85]` |
| 16APSK | 4 | `[4, 12]` | `[1, 1.90]` |
| 32APSK | 5 | `[8, 8, 16]` | `[1, 1.50, 2.00]` |

The separate novel-APSK paper proposes a tunable `2^m`-APSK family. The ring count `K_m`, points per
ring `N_k`, radii `r_k`, and phase offsets `phi_k` control the communication-sensing tradeoff. A larger
minimum Euclidean distance favors communication, while a lower symbol-energy variance `Var(|X|^2)`
favors sensing; single-ring PSK is the constant-modulus sensing endpoint. Points A-C in its Fig. 2 are
64APSK examples and D-F in Fig. 3 are 16APSK examples.

**Current boundary: the paper's parametric family and A-F constellations are not implemented.** The
current 8/16/32APSK entries are fixed candidates from the first paper's Case 2 reproduction and must not
be described as A-F novel APSK. There is no `novel_apsk_enabled` setting. Adding A-F later requires
coordinated updates to the C++ constellation ID/catalog, wire plan, Python schema, BS/UE mapper and
demapper, BER thresholds, and tests.

#### 2.2.1 Enable/disable matrix

| Mode | BS `power_control` | UE `power_control` | Uplink | Behavior |
| --- | --- | --- | --- | --- |
| Disabled/legacy | `enabled: false`, optimizer/dynamic false | `enabled: false`, dynamic false | Optional | No per-subcarrier plan |
| Static plan | `enabled: true`, optimizer/dynamic false | `enabled: true`, dynamic false | Not required | BS and UE must contain the identical plan |
| Phase3 candidate only | `enabled: false`, `optimizer_enabled: true`, dynamic false | optimizer/dynamic false | Enabled on both | Generate and record a candidate without applying it |
| Phase4 dynamic loop | `enabled: false`, optimizer/dynamic true | `enabled: false`, `dynamic_enabled: true` | Enabled on both | Announce, ACK, and activate one plan on the same frame |

For a static APSK test, place the same section in both BS.yaml and UE.yaml:

```yaml
power_control:
  enabled: true
  optimizer_enabled: false   # must remain false on UE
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

Use [`Power_Control_Phase1_Mixed7.yaml`](Power_Control/config/Power_Control_Phase1_Mixed7.yaml) for
all seven current constellations, or
[`Power_Control_Phase1_256QAM.yaml`](Power_Control/config/Power_Control_Phase1_256QAM.yaml) for full-band
256QAM. The dynamic BS fields are shown in
[`Power_Control_Phase4_BS_Dynamic.yaml`](Power_Control/config/Power_Control_Phase4_BS_Dynamic.yaml).
Phase3/4 require reciprocal uplink CSI, so `uplink.enabled` must be true on BS and UE. APSK has no
independent Boolean switch: a static plan selects it by name, while the dynamic optimizer currently
searches the fixed seven-entry catalog and cannot exclude APSK through YAML alone.

See the [Power Control index](Power_Control/README.md) for the Phase0-4 contracts and tests.

## 3. Install from zero on Ubuntu

Ubuntu 24.04 is recommended. The Terminal may start in any directory:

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

Clone and prepare Python once; later sections do not repeat activation instructions:

```bash
mkdir -p ~/workarea
cd ~/workarea
git clone https://github.com/jonas21153126ee14/OpenISAC_Offline.git
cd OpenISAC_Offline
git submodule update --init --recursive

python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install -r requirements.txt
```

### 3.1 Install AFF3CT Release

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

## 4. Build Release only

Terminal: `~/workarea/OpenISAC_Offline`

```bash
cmake -S . -B build-release \
  -DCMAKE_BUILD_TYPE=Release \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DAFF3CT_ROOT=/opt/aff3ct
cmake --build build-release --parallel
ctest --test-dir build-release --output-on-failure
```

`build-release/BS`, `UE`, and `ChannelSimulator` must exist and CTest must print `100% tests passed`. This guide
does not create Debug, core-only, or `build-phase*` directories.

## 5. Record simulated data

### 5.1 Prepare the runtime configuration

Terminal: `~/workarea/OpenISAC_Offline`

```bash
cp config/BS_Sim_Record.yaml build-release/BS.yaml
cp config/UE_Sim_Record.yaml build-release/UE.yaml
mkdir -p build-release/data/sim_record_run001/runtime_logs
```

For every new Run, update both runtime YAML files together:

- use one new `offline_recorder.output_dir` parent;
- use distinct new BS and UE Dataset IDs;
- keep `simulation.session`, OFDM dimensions, frequency, and TDD window consistent;
- keep `frame_stride: 1`, `start_trigger: first_payload`, and `start_frame: 0`.

Run the profile-aware capacity and consistency check:

```bash
python3 -B scripts/preflight_recording.py \
  build-release/BS.yaml build-release/UE.yaml \
  --launch-dir build-release
```

Continue only after it prints that the preflight succeeded.

### 5.2 Use five Terminals

#### Terminal 1: ChannelSimulator

Working directory: `~/workarea/OpenISAC_Offline/build-release`

```bash
stdbuf -oL -eL ./ChannelSimulator BS.yaml \
  > data/sim_record_run001/runtime_logs/channelsimulator.log 2>&1
```

The screen stays quiet because output goes to the log. Readiness means the log contains:

```text
[ChannelSim] Shared memory ready. Waiting for transmit samples...
```

#### Terminal 2: BS

Working directory: `~/workarea/OpenISAC_Offline/build-release`

```bash
until grep -q 'Shared memory ready' \
  data/sim_record_run001/runtime_logs/channelsimulator.log; do
  sleep 1
done
stdbuf -oL -eL ./BS > data/sim_record_run001/runtime_logs/bs.log 2>&1
```

#### Terminal 3: UE

Working directory: `~/workarea/OpenISAC_Offline/build-release`

```bash
stdbuf -oL -eL ./UE > data/sim_record_run001/runtime_logs/ue.log 2>&1
```

#### Terminal 4: wait for UE and send DL plus UL payloads

Working directory: `~/workarea/OpenISAC_Offline`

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

Port 50000 feeds BS downlink payloads; port 50002 feeds UE uplink payloads. `duration` is wall-clock sender
time, not a frame count. `interval 0.001` attempts one datagram per millisecond.

#### Terminal 5: follow runtime logs

Working directory: `~/workarea/OpenISAC_Offline`

```bash
tail -F \
  build-release/data/sim_record_run001/runtime_logs/channelsimulator.log \
  build-release/data/sim_record_run001/runtime_logs/bs.log \
  build-release/data/sim_record_run001/runtime_logs/ue.log
```

### 5.3 Stop cleanly

After the senders finish, stop UE cleanly, then BS, then ChannelSimulator, each with one `Ctrl+C`. Do not close
the Terminals or force-kill BS/UE; a clean stop drains the writer queue and marks each Dataset `complete`.

## 6. Check a recording by selecting its folder

Terminal: `~/workarea/OpenISAC_Offline`

```bash
python3 -B scripts/check_recording.py
```

Select the `sim_record_run001` experiment parent. The checker validates both Dataset manifests, indexes,
events, YAML snapshots, committed counts, profiles and roles, plus zero queue drops, writer failures, event
drops, and not-submitted records. Success is `health_ok=True`; the result is saved as
`analysis/recording_check.json`.

On a headless host, provide the same directory explicitly:

```bash
python3 -B scripts/check_recording.py build-release/data/sim_record_run001
```

## 7. Communication analysis and matched semantics

Terminal: `~/workarea/OpenISAC_Offline`

```bash
python3 -B scripts/analyze_communication_recording.py
```

Select the experiment parent. Progress, DL/UL matching, BER, SER, EVM, and errors are printed immediately.
Constellation plots open as soon as they are written. Every all-RE and payload-only plot also annotates coded
BER, payload BER, EVM, and matched frames. Use `--no-open-plots` in SSH/headless sessions.

### How matched works

Before LDPC/QPSK, each TX packet receives a 16-bit protocol `packet_sequence`. The TX capture stores that
sequence together with payload, coded-bit, and QPSK offsets. RX stores the sequence only after it actually
decodes the packet header. The analyzer:

1. finds common TX/RX packet sequences;
2. scores frame pairs by the number of common packets;
3. performs a one-to-one maximum-overlap assignment;
4. computes coded BER, payload BER, SER, and EVM only for those verified pairs.

`radio_time_ns`, `air_frame_seq`, local indexes, and directory order never create ground truth. Two independent
periodic frame streams can have a stable time offset while containing different packets; a common decoded
protocol sequence proves that the two captures describe the same transmitted packet. One-to-one assignment
also prevents a successful RX frame from being counted more than once.

A valid link requires `matching_key: packet_sequence`, `ground_truth_valid: true`, matched packets, at least
80% matched-frame coverage, and coded BER, payload BER, and SER no greater than 10% in the normal test profile.
At high noise, undecodable packet headers are not force-matched, so payload BER must be read together with coded
BER, SER, and matched coverage.

The `*_all_re.png` constellation includes synchronization, pilots, guards, and zero REs. Use
`*_payload_only.png` to inspect the four QPSK payload clusters.

### 7.1 Expected Power Control/APSK analysis

Run the general validation and communication analysis before the Power Control safety audit:

```bash
python3 -B scripts/check_recording.py build-release/data/sim_record_run001
python3 -B scripts/analyze_communication_recording.py \
  build-release/data/sim_record_run001 --no-open-plots
python3 -B scripts/analyze_power_control_safety.py \
  build-release/data/sim_record_run001 \
  --output build-release/data/sim_record_run001/analysis/power_control
```

A valid result has all of the following:

- `recording_check.json` reports `health_ok: true`, complete Datasets, and no queue, writer, or event drops.
- Frames using a plan contain `power_control` metadata. The `constellation_names[]`, `bits_per_symbol[]`,
  and `power_linear[]` arrays have exactly `fft_size` entries.
- Phase3-only runs contain `power_control_candidate` and a `power_control_candidate_generated` event, but
  do not apply that candidate to transmitted frames.
- Phase4 runs show staged, announced, acknowledged, and BS/UE activated events. The active BS and UE plan
  IDs/tags agree after activation.
- `communication_report.json` uses `packet_sequence` ground truth and provides matched coverage, coded and
  information BER, BLER, PER, SER, and EVM for the available links.
- `power_control_safety.json` reports `compliant: true` and an empty error list. Plan average/peak power and
  normalized RMS/peak/PAPR remain within the command-line limits. This is a digital-output audit, not N310
  connector-power certification.
- An APSK-only payload plot shows its two- or three-ring geometry. A mixed per-subcarrier plan overlays
  several constellations and power levels, so one clean cluster set is not expected. Do not use all-RE plots
  to judge APSK geometry.
- The current valid names are QPSK, 16/64/256QAM, and 8/16/32APSK. Novel A-F IDs are not currently valid.

For a full SNR/channel sweep, `scripts/summarize_power_control_isac_sweep.py` also writes
`fig4_allocation_<profile>.csv/png`, four-direction CSV/JSON, performance plots, and
`four_direction_health.json`. Every allocation CSV row contains the native subcarrier, normalized channel
gain, selected constellation, and `power_linear`. An all-64QAM allocation can be a valid optimizer result.
The red channel-gain curve in the generated Fig. 4-style plot is reconstructed later from BS uplink captures;
it is not the complete Phase3 EWMA/floor snapshot that produced the plan.

## 8. Sensing analysis and slow-motion RD videos

Terminal: `~/workarea/OpenISAC_Offline`

```bash
python3 -B scripts/analyze_sensing_recording.py
```

Select the experiment parent. Sensing analysis never opens individual images. For each Dataset/role it writes
up to 20 RD PNGs for both MTI ON and MTI OFF, and combines each sequence with ffmpeg into:

- `*_0p1x.mp4`: 0.1x speed, about one second per RD frame;
- `*_0p01x.mp4`: 0.01x speed, about ten seconds per RD frame.

The RD plot uses Doppler/radial velocity on X and Range on Y. The default display and CFAR evaluation window is
0–500 m and -40–40 m/s. The analyzer reconstructs MTI OFF from the recorded pre-MTI channel and MTI ON from
the recorded post-MTI state (or a stateful reconstruction for legacy data), compares runtime and Offline
matrices, runs OS-CFAR/NMS, and evaluates simulation truth. The default simulation configuration includes a
120 m, 0 m/s static reflector on both monostatic and bistatic paths so the paired plots and
`sensing_mti_comparison.csv` show the static-band suppression directly. MTI OFF CFAR admits zero-Doppler
candidates so it can mark the static reflector, while MTI ON excludes the DC bin. Use `--maximum-range-m` and
`--maximum-absolute-velocity-mps` to change the window, `--max-plots 50` to increase frames per mode/role,
`--no-videos` to keep PNG only, or `--no-plots` to skip both PNG and video.

## 9. Replay purpose and effect

Replay does not transmit RF again. It feeds recorded receiver inputs through a reference DSP path so the same
measurement can reproduce plots, compare algorithm versions, and detect regressions without a live radio.

IQ Replay starts at raw IQ and repeats active-window extraction, CP removal, FFT, and the receiver adapter:

```bash
python3 -B scripts/replay_dataset.py \
  build-release/data/sim_record_run001/sim_record_run001_ue \
  --node-id ue0 --role ue_downlink_rx \
  --mode iq --compare-recorded-grid
```

`recorded_grid_allclose: true` means the replayed Grid agrees with the Grid produced during the original Run.

Grid Replay starts after FFT and is useful for channel estimation, equalization, LLR, and decoder research:

```bash
python3 -B scripts/replay_dataset.py \
  build-release/data/sim_record_run001/sim_record_run001_ue \
  --node-id ue0 --role ue_downlink_rx --mode grid
```

Because the input is already the recorded Grid, `recorded_grid_comparisons: 0` and
`recorded_grid_allclose: null` are expected. Sensing analysis is also a batch Replay and produces paired MTI
OFF/ON RD products from the same capture; a new Dataset's post-MTI replay should have runtime/Offline RD
correlation of at least 0.999. Replay cannot recover artifacts that were never recorded and does not replace a
new RF experiment.

## 10. Physical N310 tests

Physical mode uses `radio_backend: uhd`; do not start ChannelSimulator. Never connect TX directly to RX without
adequate attenuation. Start with low gains and comply with local RF regulations. N310 SFP1 defaults to
`192.168.20.2/24`; use MTU 9000 on the N310 and its host interface, then verify:

```bash
ping -c 3 192.168.20.2
uhd_find_devices --args "type=n3xx,addr=192.168.20.2"
uhd_usrp_probe --args "type=n3xx,addr=192.168.20.2"
```

### One N310/one PC monostatic test

Connect RF channel 0 to the TX antenna and channel 1 to the sensing RX antenna. This single-device baseline
uses internal clock/time, disables the UE/uplink, records `sensing_full`, and starts immediately:

```bash
cp config/BS_N310_Monostatic.yaml build-release/BS.yaml
mkdir -p build-release/data/n310_monostatic_run001/runtime_logs
python3 -B scripts/preflight_recording.py \
  build-release/BS.yaml --mode monostatic --launch-dir build-release
cd build-release
stdbuf -oL -eL ./BS > data/n310_monostatic_run001/runtime_logs/bs.log 2>&1
```

Stop BS once with Ctrl+C and wait for the Recorder to flush. From the repository root:

```bash
python3 -B scripts/check_recording.py build-release/data/n310_monostatic_run001
python3 -B scripts/analyze_sensing_recording.py \
  build-release/data/n310_monostatic_run001 --mode monostatic \
  --output build-release/data/n310_monostatic_run001/analysis/sensing
```

The Dataset must be complete and contain `bs_monostatic_rx_ch0`. A `tx_only` Dataset containing only
`bs_downlink_tx` has no echo samples and cannot be repaired by Offline analysis.

### Two N310s/two PCs bistatic test

Feed the same physical 10 MHz and PPS to both N310s. Both runtime configs use `external/external`; a shared
frequency reference without shared PPS is not sufficient for time synchronization. Install the same build on
both PCs and put both runtime YAMLs in each launch directory:

```bash
cp config/BS_N310_Bistatic.yaml build-release/BS.yaml
cp config/UE_N310_Bistatic.yaml build-release/UE.yaml
mkdir -p build-release/data/n310_bistatic_run001/runtime_logs
python3 -B scripts/preflight_recording.py \
  build-release/BS.yaml build-release/UE.yaml \
  --mode pair --launch-dir build-release
```

Start `./BS` on PC-A, then `./UE` on PC-B. After UE reaches `receiver state NORMAL`, send downlink payloads to
port 50000 on PC-A. Uplink is disabled in this baseline. Stop UE cleanly first, then BS. Copy the complete UE
Dataset next to the BS Dataset and run `check_recording.py`, followed by `analyze_sensing_recording.py --mode
auto`. Success requires BS `bs_monostatic_rx_ch0`, UE `ue_bistatic`, processed batches on both sides, and zero
Recorder drops/failures.

Physical runs have no simulator truth, so Pd/Pfa/RMSE remain unavailable unless the experiment separately
records labeled target distance/velocity, antenna geometry, RF cable delay, and calibration.

### Config snapshot storage

Each Dataset now stores immutable YAML snapshots once in its root `configs/` directory. Frame metadata refers
to those files with a portable relative path and SHA-256. The loader remains compatible with legacy frame-local
copies/hard links, but new recordings no longer duplicate YAML files in every frame.

## 11. Long-duration and noise tests

The 10,000-frame communication stress test is 100 times the normal 100-frame setting:

```bash
bash offline/tests/run_communication_stress_scenario.bash \
  ./build-release ./build-release/data/long_comm_10000_run001 \
  long_comm_10000_run001 bs-first 3 40 0 10000 60 strict
```

It uses storage-efficient `communication_minimal`, retaining packet identity, bits, payload, and LLR for BER/SER,
but not Grid/channel, EVM, constellation plots, or sensing. Use preflight and adequate SSD capacity before
scaling a full `isac_full` Run.

For a noise sweep, aggregate reports with `verify_communication_noise_sweep.py`. `trend_ok=true` requires coded
BER and SER to rise as channel quality worsens while matched coverage does not increase implausibly.

## 12. Final acceptance criteria

A formal Run is successful only when:

1. `check_recording.py` reports `health_ok: true`;
2. required scenario roles exist with zero loss/failure: BS monostatic for one station, BS monostatic plus UE bistatic for two stations, and configured paths for simulation;
3. only communication-enabled scenarios require packet-sequence ground truth and at least 80% matched coverage;
4. normal-channel coded BER, payload BER, and SER are no greater than 10%;
5. communication and sensing reports are healthy;
6. IQ Replay reports `recorded_grid_allclose: true`;
7. new sensing data has runtime/Offline RD correlation of at least 0.999;
8. simulation truth metrics are reasonable, or physical truth is explicitly marked unavailable;
9. runtime logs, YAML snapshots, hardware/clock setup, and calibration records are retained.

Keep the complete experiment parent, including `runtime_logs/`, both Datasets, and `analysis/`. For diagnosis,
see [OpenISAC Offline common issues](Offline/Common_Issues_And_Solutions_zh-TW.md).

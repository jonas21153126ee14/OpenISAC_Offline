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

Only six entry-point YAML files remain in `config/`:

| Template | Purpose | ChannelSimulator |
| --- | --- | --- |
| `BS_Sim_Record.yaml` | Simulated BS, DL/UL, monostatic sensing, Recorder | Required |
| `UE_Sim_Record.yaml` | Simulated UE, DL/UL, bistatic sensing, Recorder | Required |
| `BS_X310.yaml` / `UE_X310.yaml` | Physical X310 TDD ISAC recording | Not used |
| `BS_B210.yaml` / `UE_B210.yaml` | Physical B210 TDD ISAC recording | Not used |

The physical templates explicitly enable the TDD uplink and Offline Recorder. Advanced resource maps, eRTM,
or FDD experiments should be derived from the matching retained hardware template and saved as the runtime
`BS.yaml` and `UE.yaml` snapshots, instead of adding another nearly identical template to `config/`.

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

## 10. Physical USRP recording

Physical mode uses `radio_backend: uhd` and does not start ChannelSimulator.

### Hardware and RF checks

```bash
uhd_find_devices
uhd_usrp_probe
```

Use adequate attenuation for cabled tests, never connect TX directly to RX without attenuation, start with low
gains, and verify OTA frequency/power regulations. Edit device args, channel/antenna mapping, and gain for the
actual hardware. Coherent multi-device sensing requires a physically connected 10 MHz/PPS, GPSDO, or equivalent
reference; selecting `external` in YAML does not create a reference signal.

### Prepare X310 runtime YAML

Terminal: `~/workarea/OpenISAC_Offline`

```bash
cp config/BS_X310.yaml build-release/BS.yaml
cp config/UE_X310.yaml build-release/UE.yaml
mkdir -p build-release/data/usrp_record_run001/runtime_logs
```

For B210, copy the B210 pair instead. Update device args, clock/time sources, RF mapping/gains, one shared output
parent, and distinct BS/UE Dataset IDs. Keep OFDM, frequency, and TDD windows identical.

Even when BS and UE run on separate hosts, place both `BS.yaml` and `UE.yaml` in each launch directory so the
Recorder can preserve both immutable snapshots. Run on each host:

```bash
python3 -B scripts/preflight_recording.py \
  build-release/BS.yaml build-release/UE.yaml \
  --launch-dir build-release
```

The UHD preflight does not require `simulation.session`; it checks backend, device args, clock/time values,
uplink/TDD consistency, Recorder settings, snapshots, output, and capacity. It cannot replace UHD probe or
physical RF/clock verification.

Start BS and UE from their `build-release` directories. Wait for UE `receiver state NORMAL`, send DL payloads
to port 50000 on the BS host and UL payloads to port 50002 on the UE host, then stop UE and BS cleanly. If the
endpoints are on separate hosts, copy both Datasets under one experiment parent without changing internal
filenames or metadata before running Sections 6–9.

Packet-sequence matching tolerates different process start times. Coherent bistatic range/phase still requires
correct clock, RF delay, and calibration. Without externally labeled target truth, physical Pd/Pfa/RMSE must
remain unavailable rather than being inferred from CFAR hit counts.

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
2. all required DL, UL, monostatic, and bistatic roles exist with zero recorder loss/failure;
3. both links use packet-sequence ground truth and have at least 80% matched coverage;
4. normal-channel coded BER, payload BER, and SER are no greater than 10%;
5. communication and sensing reports are healthy;
6. IQ Replay reports `recorded_grid_allclose: true`;
7. new sensing data has runtime/Offline RD correlation of at least 0.999;
8. simulation truth metrics are reasonable, or physical truth is explicitly marked unavailable;
9. runtime logs, YAML snapshots, hardware/clock setup, and calibration records are retained.

Keep the complete experiment parent, including `runtime_logs/`, both Datasets, and `analysis/`. For diagnosis,
see [OpenISAC Offline common issues](Offline/Common_Issues_And_Solutions_zh-TW.md).

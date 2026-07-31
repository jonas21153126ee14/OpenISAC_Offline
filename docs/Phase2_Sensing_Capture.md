# Phase 2 Sensing Paired Capture

Phase 2 connects Dataset v1 to the existing OpenISAC sensing pairing and
channel-estimation pipeline. Recording remains disabled by default.

## Runtime hooks

Two record kinds intentionally use the same sensing role but retain different
identities:

| `record_kind` | Hook | Primary artifacts |
|---|---|---|
| `paired_radio_frame` | Immediately after monostatic `pop_pair()`, or on entry to the paired UE bistatic frame | aligned `rx_raw_iq.bin` plus TX ground-truth grid for monostatic; paired RX/TX grids for bistatic |
| `sensing_batch` | After TX de-modulation and optional system-response calibration, before MTI | `sensing_channel_pre_mti.npy` |

Monostatic roles are written as `bs_monostatic_rx_ch<N>`. UE bistatic sensing
uses `ue_bistatic`. Each sensing channel maintains its own contiguous
`local_capture_index`; `air_frame_seq`, `frame_start_symbol_index`, generation,
selected absolute symbol indices, and symbol stride remain explicit metadata.

The pre-MTI matrix has shape `(K, N)`:

- `K` is the number of selected slow-time symbols.
- `N` is `range_fft_size`, including zero-padding after active subcarriers.
- Subcarrier input is FFT-shifted, matching
  `SensingProcessor::channel_estimate_with_shift()`.

If system-response calibration is applied, metadata includes its filename and
SHA-256 digest.

## Configuration

Use the existing `offline_recorder` section in both BS and UE YAML:

```yaml
offline_recorder:
  enable: true
  output_dir: capture
  dataset_id: sensing_experiment_001
  node_id: bs0
  profile: sensing_paired
  queue_capacity_frames: 64
  start_frame: 0
  max_frames: 24
  frame_stride: 1
  drop_policy: drop_newest
  yaml_snapshots: [BS.yaml, UE.yaml]
```

For sensing profiles, communication-only BS/UE hooks are disabled. Paired
radio frames and sensing batches each receive their own `max_frames` budget so
a long symbol-stride accumulation cannot consume the batch budget before the
first pre-MTI channel is available. The budget is shared by all roles in a
node-level Dataset.

The recorder never blocks radio producers. A BS with simultaneous sensing
channels may therefore finish as `complete_with_drops`; committed records
remain valid and gaps are visible through events and indices.

## Offline Range-Doppler

`offline/RD.py` implements:

- safe element-wise TX de-modulation with a near-zero TX mask;
- the OpenISAC eight-stage MTI cascade;
- symmetric Hamming windows;
- FFTW-compatible unnormalised range IFFT and Doppler FFT;
- native or shifted Doppler ordering;
- monostatic or bistatic range/velocity axes;
- optional OpenISAC backend amplitude normalization.

Reuse `OpenISACMTIFilter` across chronological batches when comparing against
runtime MTI output, because the C++ filter preserves its IIR state between
batches.

Example:

```python
from offline import RadarProcessingConfig, range_doppler_from_channel

result = range_doppler_from_channel(
    sensing_channel_pre_mti,
    RadarProcessingConfig(
        sample_rate_hz=50e6,
        carrier_frequency_hz=2.4e9,
        fft_size=1024,
        cp_length=128,
        symbol_stride=20,
        range_fft_size=1024,
        doppler_fft_size=100,
        monostatic=True,
    ),
)
```

## Acceptance tests

Dependency-free Dataset tests:

```bash
cmake -S . -B build-core \
  -DOPENISAC_OFFLINE_CORE_ONLY=ON \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build-core -j
ctest --test-dir build-core --output-on-failure
```

Full OpenISAC runtime and Python RD interoperability:

```bash
cmake -S . -B build \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DCMAKE_BUILD_TYPE=Debug
cmake --build build -j
ctest --test-dir build --output-on-failure
```

Bounded end-to-end simulator capture:

```bash
bash offline/tests/run_phase2_sim_capture.bash \
  build \
  /tmp/openisac-phase2-capture \
  4
```

The simulator script stops BS and UE before ChannelSimulator so recorder
queues drain and `dataset.json` is finalized.

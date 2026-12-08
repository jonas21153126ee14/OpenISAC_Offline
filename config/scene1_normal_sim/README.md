# Scene 1 NORMAL VMware simulation

The cycle is DL (including main ZC, payload, sensing, and late ZC), Guard 1, UL feedback, and Guard 2. The main ZC at symbol 1 remains the timing reference. The late ZC at symbol 339 is slot 0, symbol 3 of the last DL subframe. UE channel feedback uses this anchor and the existing pilot-based noise estimate. The BS senses only during the DL burst. Echo estimates do not feed the communications optimizer.

The test uses 122.88 MS/s, FFT 1024, 120 kHz SCS, and 14 symbols per slot. The fixed 73-sample CP gives a subframe close to 1 ms. The YAML contains 448 DL symbols, 1680 guard symbols, 224 UL symbols, and 1680 guard symbols. The simulated RF scene uses one UE, one stationary 8 m target, and an emulated BBox Lite bridge. RF gain, panel switching latency, and isolation are not hardware measurements.

From the project root in VMware, after building `BS`, `UE`, and `ChannelSimulator`:

```bash
python3 tests/scene1_normal_sim.py --build build --output run_strict --mode strict
python3 tests/scene1_normal_sim.py --build build --output run_delayed --mode delayed
```

Strict mode allows a new allocation only on the next DL frame after its measurement frame. A late result leaves the current allocation active. The included profile defaults to delayed mode, which retains plan announcements and UE ACK and enforces the configured CSI age limits. The runner records CSI arrival and the actual TX frame of each newly transmitted allocation in `summary.json`.

The UE RX path still processes complete frame buffers. The uplink encoder also queues transmit periods. These paths may delay the feedback beyond the UL burst of the measurement frame. A strict-mode deadline miss before the optimizer runs is a feedback/scheduling result rather than an optimizer timing measurement.

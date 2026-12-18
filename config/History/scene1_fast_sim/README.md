# Scene 1 NORMAL simulation

| Segment | Slots | OFDM symbols |
| --- | ---: | ---: |
| DL data and sensing | 32 | 448 |
| DL to UL guard | 40 | 560 |
| UL data and DL CSI feedback | 16 | 224 |
| UL to DL guard | 40 | 560 |

The frame uses 120 kHz subcarrier spacing and 14 symbols per slot. With the fixed 73-sample CP at 122.88 MS/s, each guard lasts 4.99935 ms. The late ZC is at zero-based symbol 339, in the final DL subframe.

The first DL payload resource elements carry a fixed-QPSK, CRC-protected header with an 8-bit Profile ID. BS and UE share two uniform-power profiles, QPSK and 16QAM. The BS selects a profile from DL CSI. The UE can decode the ID as soon as the header symbol and initial ZC are available, and retries with the full DL channel estimate if needed. The UL period queue holds one prepared period. In NORMAL, the UE can submit completed DL samples for demodulation while draining the rest of the period.

```sh
python3 tests/scene1_normal_sim.py --build build --output scene1_fast_run --mode fast --seconds 25
```

The runner uses a local mock BBox Lite. The simulator records the BS TX frame counter at report receipt and the frame carrying the selected profile. Each frame represents 16 nominal 1 ms subframes. Mock switch timing does not validate N310 or RF switch timing.

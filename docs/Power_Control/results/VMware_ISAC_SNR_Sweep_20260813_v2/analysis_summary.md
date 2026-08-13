# Power Control VMware full-ISAC validation

## Scope and health

- Channel profiles: `flat_awgn`, `mild_tdl`, `deep_notch_tdl`.
- Target SNR: 15, 20, 25, and 30 dB; 12 paired points total.
- Operational points: BS monostatic 12/12, UE bistatic 12/12, UE downlink 12/12, BS uplink 12/12.
- Dataset validation and normalized-digital-output compliance: 12/12.
- Final tests: VMware CTest 15/15; local safety/sweep Python tests 4/4.

`four_direction_health.json` reports structural health (`normal=true`). It does not mean every sensing metric meets an application-specific target.

## Four-direction results

| Channel | SNR (dB) | BS mono Pd | BS range RMSE (m) | UE bi Pd | UE range RMSE (m) | UE DL coded BER | BS UL coded BER |
|---|---:|---:|---:|---:|---:|---:|---:|
| flat AWGN | 15 | 1.000 | 0.0395 | 0.521 | 3.565 | 1.410e-2 | 7.881e-3 |
| flat AWGN | 20 | 1.000 | 0.0395 | 0.443 | 3.003 | 8.831e-6 | 0 |
| flat AWGN | 25 | 1.000 | 0.0395 | 0.599 | 4.261 | 0 | 0 |
| flat AWGN | 30 | 1.000 | 0.0395 | 0.600 | 4.565 | 0 | 0 |
| mild TDL | 15 | 1.000 | 0.0395 | 0.601 | 3.696 | 1.803e-2 | 1.063e-2 |
| mild TDL | 20 | 1.000 | 0.0395 | 0.571 | 3.645 | 6.295e-3 | 5.546e-3 |
| mild TDL | 25 | 1.000 | 0.0395 | 0.447 | 3.789 | 1.827e-3 | 1.417e-3 |
| mild TDL | 30 | 1.000 | 0.0395 | 0.421 | 5.303 | 2.496e-5 | 2.096e-5 |
| deep-notch TDL | 15 | 1.000 | 0.0395 | 0.327 | 14.068 | 2.051e-2 | 1.061e-2 |
| deep-notch TDL | 20 | 1.000 | 0.0395 | 0.571 | 3.822 | 1.111e-2 | 7.846e-3 |
| deep-notch TDL | 25 | 1.000 | 0.0395 | 0.292 | 4.787 | 3.737e-3 | 2.904e-3 |
| deep-notch TDL | 30 | 1.000 | 0.0395 | 0.522 | 3.385 | 8.697e-6 | 0 |

Communication BER improves with SNR in all profiles. BS monostatic is stable. UE bistatic remains operational but is not monotonic and is weakest at deep-notch/15 dB; further CFAR/slow-time tuning is needed if a fixed Pd target is required.

## Digital-output safety audit

| Quantity | Observed range | Limit | Result |
|---|---:|---:|---|
| BS DL normalized RMS | 0.2063--0.2193 | 0.35 | pass |
| BS DL normalized peak | 0.8207--0.9543 | 1.00 | pass |
| BS DL PAPR | 11.46--13.30 dB | 20 dB | pass |
| UE UL active normalized RMS | 0.25027--0.25032 | 0.35 | pass |
| UE UL active normalized peak | 0.8609--0.9120 | 1.00 | pass |
| UE UL active PAPR | 10.73--11.23 dB | 20 dB | pass |
| Allocation average power | 6.0 | 6.0 | pass |
| Allocation peak power | 6.0 live; 9.9844 Case2 | 10.0 | pass |

These are normalized digital checks only. They do not certify N310 connector power. Hardware use still requires rated attenuation/isolation and RF-power measurement; never directly cable TX to RX without protection.

## Subcarrier allocation

The active Phase4 plans selected by the three VMware profiles use 64QAM and `P_n=6` on all 1024 subcarriers; the per-subcarrier CSV files preserve the measured sorted channel gains and decisions. The optimizer therefore did not select a mixed constellation for these specific live CSI realizations.

The paper Case2 reproduction runs the actual C++ Phase2 optimizer on the paper's 64 sorted gains:

- MF: 256QAM 20, 64QAM 27, 32APSK 2, 16APSK 10, 16QAM 1, QPSK 4; peak power 9.92459.
- RF: 256QAM 25, 32APSK 22, 64QAM 6, 16APSK 8, QPSK 3; peak power 9.98439.

See `paper_case2/fig4_case2_reference_mf_rf.png`, `case2_mf.csv`, and `case2_rf.csv` for every subcarrier's constellation and allocated power.

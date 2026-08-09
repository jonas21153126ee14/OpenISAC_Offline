# Phase 4：IQ／Grid Replay 與 Receiver DSP Adapter

Phase 4 讓 Dataset 在不啟動 ChannelSimulator 或 USRP 的情況下重跑接收端 DSP。

## Replay 模式

- IQ mode：從 `rx_raw_iq.bin` 重做 active-window extraction、CP removal 與 FFT；
- Grid mode：從 `rx_symbol_grid.npy` 進入 channel estimation/equalization/LLR；
- 兩種模式都透過相同 `ReceiverDSPAdapter`，輸出可重現的 Grid/LLR diagnostics。

## 測試

Terminal：專案根目錄；只使用 `build-release`。

```bash
bash offline/tests/run_phase4_sim_replay.bash \
  ./build-release /tmp/openisac-phase4-run001 8
ctest --test-dir build-release --output-on-failure
```

成功條件：Dataset complete、Replay frames 大於 0、IQ mode 的 `recorded_grid_allclose: true`，且
release CTest 全數通過。Grid mode 沒有第二份前級 Grid 可比，因此 comparisons=0/null 是正常的。

Replay 的用途、效果與正式命令請以根目錄的繁中或英文 Start Guide 為準。

前一階段：[Phase 3](Phase3_Uplink_Capture_zh-TW.md)。

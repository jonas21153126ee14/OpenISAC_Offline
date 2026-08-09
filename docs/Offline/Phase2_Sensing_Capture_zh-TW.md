# Phase 2：感測配對錄製與 Range-Doppler Replay

Phase 2 保存 BS monostatic 與 UE bistatic 的 paired frame、pre/post-MTI channel 和 runtime RD，讓
Offline 分析可重做 range IFFT、Doppler FFT、CFAR、tracking 與 runtime/offline 一致性比較。

## 資料路徑

```text
Monostatic: BS TX → Target → BS sensing RX
Bistatic:   BS TX → Target → UE sensing RX
```

BS role 為 `bs_monostatic_rx_ch<N>`；UE role 為 `ue_bistatic`。感測 batch 與 paired radio frame
共用 generation/identity，避免跨重同步 epoch 誤配。

## 測試

Terminal：專案根目錄；只使用 `build-release`。

```bash
bash offline/tests/run_phase2_sim_capture.bash \
  ./build-release /tmp/openisac-phase2-run001 4
```

成功條件：BS/UE 都有 paired frame 與 sensing batch；pre-MTI shape 符合 metadata；release C++ RD
與 Python RD 在容差內；Dataset complete 且 recorder loss 為 0。

正式感測分析使用 `scripts/analyze_sensing_recording.py`，不自動開圖，並輸出 0.1x/0.01x RD MP4。

前一階段：[Phase 1](Phase1_Communication_Capture_ch.md)。下一階段：[Phase 3](Phase3_Uplink_Capture_zh-TW.md)。

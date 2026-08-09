# Phase 3：上行通訊錄製

Phase 3 加入 UE uplink TX 與 BS uplink RX：

- `ue_uplink_tx` 保存 payload/coded bits、QPSK、Grid 與完整 duplex-period TX IQ；
- `bs_uplink_rx` 保存 RX IQ、active window、pre/post-EQ Grid、channel、LLR 與 decoded packets；
- TDD 與 FDD 都在 metadata 保存 active-window offset/count。

## 測試

Terminal：專案根目錄；只使用 `build-release`。

```bash
bash offline/tests/run_phase3_sim_capture.bash \
  ./build-release /tmp/openisac-phase3-tdd-run001 tdd 8

bash offline/tests/run_phase3_sim_capture.bash \
  ./build-release /tmp/openisac-phase3-fdd-run001 fdd 8
```

腳本由統一的 `BS_Sim_Record.yaml`、`UE_Sim_Record.yaml` 產生暫時設定。成功條件是兩種 duplex mode
都有 UL TX/RX committed frames、active window 合法、IQ/Grid 重建一致且 recorder loss 為 0。

前一階段：[Phase 2](Phase2_Sensing_Capture_zh-TW.md)。下一階段：[Phase 4](Phase4_Replay_zh-TW.md)。

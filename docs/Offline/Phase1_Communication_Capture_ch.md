# Phase 1：下行通訊錄製與離線指標

Phase 1 把 Recorder 接到 BS downlink TX 與 UE downlink RX。TX 保存 payload、information/coded bits、
QPSK 與 resource grid；RX 保存 IQ、pre/post-EQ grid、channel、LLR、decoded payload 與 packet identity。

## 資料路徑

```text
BS packet → LDPC/QPSK → bs_downlink_tx Dataset
                         ↓ ChannelSimulator/USRP
UE IQ → FFT/EQ/LLR/LDPC → ue_downlink_rx Dataset
```

## 測試

Terminal：專案根目錄；只使用 `build-release`。

```bash
bash offline/tests/run_phase1_sim_capture.bash \
  ./build-release /tmp/openisac-phase1-run001 6
```

腳本使用 `BS_Sim_Record.yaml`、`UE_Sim_Record.yaml` 產生暫時 runtime YAML，再檢查兩端完整性與
必要 artifacts。成功時 exit code 為 0、兩個 Dataset 都是 `complete`、recorder loss 為 0。

正式 BER/SER 應依 Start Guide 使用完整父資料夾分析，並要求共同 `packet_sequence`；不能用 frame
目錄順序猜配對。

前一階段：[Phase 0](Phase0_Dataset_IO_ch.md)。下一階段：[Phase 2](Phase2_Sensing_Capture_zh-TW.md)。

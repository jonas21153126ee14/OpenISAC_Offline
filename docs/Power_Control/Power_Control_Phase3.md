# Power_Control_Phase3：BS CSI 與候選配置產生

## 目標

Phase3 將 BS 上行通道估計的 `|H[k]|^2` 經 EWMA 聚合與平均增益正規化後，送入
Phase2 MF/RF 最佳化器，產生逐 subcarrier 星座圖與功率候選配置。

候選配置的狀態固定為 `candidate_not_applied`。本階段不改變 BS 實際 TX waveform，
也不向 UE 下發配置；動態啟用與同步屬於 Phase4。

## 實作區塊

- 基本系統：新增 Phase3 設定、CSI 聚合器、背景最佳化 worker 與候選 plan ID/activation frame。
- BS 感測端：共用上行 reciprocal CSI callback，計算 MF/RF metric 並產生 AllocationPlan。
- UE 通訊端：維持既有 Phase1/static 或 legacy QPSK；UE 明確拒絕 `optimizer_enabled: true`。
- Offline recorder：在 BS TX frame 寫入 `power_control_candidate`，並在 `events.jsonl` 記錄產生或失敗事件。

設定範例：`docs/Power_Control/config/Power_Control_Phase3_BS_Optimizer.yaml`。正式 BS 設定預設皆維持關閉。

## 測試

```bash
cmake -S . -B /tmp/openisac-power-control-tests \
  -DOPENISAC_OFFLINE_CORE_ONLY=ON \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DOPENISAC_BUILD_POWER_CONTROL_PHASE_TESTS=ON
cmake --build /tmp/openisac-power-control-tests -j
ctest --test-dir /tmp/openisac-power-control-tests --output-on-failure
```

`Power_Control_Phase3_BsPipeline` 模擬 CSI warm-up、EWMA、更新週期、MF/RF 候選配置、
plan ID、activation lead 與錯誤輸入。完整 VMware build 另驗證 BS runtime、YAML 與 recorder 串接。

TDD runtime 模擬：

```bash
bash offline/tests/run_power_control_phase3_sim_capture.bash \
  ./build /tmp/openisac-power-control-phase3 8
```

此測試同時確認 BS 產生候選 metadata/event，而實際 TX 仍為 QPSK、UE 不接收候選 plan。

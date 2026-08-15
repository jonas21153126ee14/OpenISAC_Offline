# Power_Control_Phase4：BS／UE 動態配置同步

Phase4 將 Phase3 產生的 candidate plan 真正套用到 BS 下行與 UE 解調。BS 先用 legacy QPSK 下發完整 plan；UE 驗證後透過上行控制封包回 ACK。BS 只有在收到相符 ACK 且到達 `activation_frame` 後才切換。UE 由下行 mini-header 的 `plan_tag` 在第一個動態封包同步切換。

## 實作範圍

- 基本系統：新增 `PCP4` plan announcement／ACK wire format、重送週期、plan tag 與狀態機。
- BS：串接 Phase3 candidate、下發 plan、驗證 ACK，並依 plan 做 per-subcarrier 功率與 QPSK 至 256QAM 調變。
- UE：接收及驗證 plan、優先送出 ACK，依 plan tag 選擇 max-log demapper，並記錄實際套用 plan。
- Offline：BS／UE events 與 frame metadata 可驗證 staged、announced、acknowledged、activated 及共同 plan ID。

BS 可參考 `docs/Power_Control/config/Power_Control_Phase4_BS_Dynamic.yaml`；UE 設定 `dynamic_enabled: true`、相同 announcement 參數並保留 `optimizer_enabled: false`。雙方都必須啟用 uplink。

## 測試

```bash
cmake -S . -B /tmp/openisac-power-control-tests \
  -DOPENISAC_OFFLINE_CORE_ONLY=ON \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON \
  -DOPENISAC_BUILD_POWER_CONTROL_PHASE_TESTS=ON
cmake --build /tmp/openisac-power-control-tests -j
ctest --test-dir /tmp/openisac-power-control-tests --output-on-failure
bash offline/tests/run_power_control_phase4_sim_capture.bash \
  build /tmp/openisac-power-control-phase4 10
```

Live 測試強制 optimizer 選擇全 256QAM，並要求 BS／UE 都記錄到同一個已啟用 plan、UE 成功解出動態 payload。

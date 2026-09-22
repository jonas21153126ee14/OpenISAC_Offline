# BS 單向公告方案，UE 只接收

**BS 只用自己的 monostatic CSI 選擇星座與功率。UE 通訊 CSI 不回傳、不參與最佳化；不需要無線 Uplink、有線控制連線或 UE ACK。**

UE 仍在本機估計下行通道以進行等化、解調與通訊量測。通道估測與「BS 告訴 UE 使用哪個星座／功率方案」是兩件事。

## 部署

- BS 範本：`config/BS_N310_Monostatic_2USRP_SISO_Announcement_Only.yaml`
- UE 範本：`config/UE_N310_Monostatic_2USRP_SISO_Announcement_Only.yaml`

重新編譯後，在 BS／UE 的執行目錄分別使用對應範本作為 `BS.yaml`／`UE.yaml`。保留各自已驗證的 N310 位址、RF 設定與 BS sensing alignment。不需要新增 PC LAN 端點。

共同設定：`uplink.enabled: false`、`power_control.dynamic_enabled: true`、`power_control.dynamic_announcement_only: true`。BS 另外設定 `optimizer_enabled: true`、`optimizer_monostatic_only: true`、`optimizer_sensing_csi_source: monostatic`；UE 的 `optimizer_enabled: false`、`sensing.bi_enabled: false`。兩側 payload ARQ 關閉。

## 通知與切換

BS 以既有下行控制封包傳送方案 ID、星座 ID、逐子載波功率及方案標記。控制封包使用固定 QPSK，不依賴待啟用的新方案。

新方案至少在 **3 個不同、完整發送的幀**中公告後，再等待 `dynamic_announcement_guard_frames`；同時不得早於方案原本的 `activation_frame`。只排入佇列、未完整送出的公告不算。範本 guard 為 256 幀，在 30.72 MS/s、1024+128 samples／symbol、100 symbols／frame 下約 0.96 秒，另加公告及處理佇列時間。

生效中的方案持續重送，讓較晚啟動或漏收公告的 UE 恢復。UE 依收到的方案標記選擇解調方式，未知方案不套用其他方案。因為沒有 ACK，BS 無法確認 UE 已收到公告；重複公告與 guard 降低切換損失，但不保證零丟包。

`optimizer_minimum_average_rate` 保留為波形的星座速率約束；不使用 UE 通道條件保證 BER。UE 通訊表現是此波形下的實測結果。`plot_const.py` 仍依有效 payload 與已知方案分類。

Recorder 將此模式標為 `bs_monostatic_csi_downlink_announcement`，不產生通訊 CSI 候選資料。既有 Uplink＋ACK 模式、完全沒有 UE 的 standalone 模式維持原行為。

## 驗證命令

```bash
# configure 時需 -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build --target BS UE ChannelSimulator AnnouncementOnlyUnit PowerControlRuntimeUnit -j2
ctest --test-dir build -R 'AnnouncementOnlyUnit|PowerControlRuntimeUnit' --output-on-failure
python3 tests/constellation_sim_smoke.py --build build --output /tmp/announce-new-run --announce-only --seconds 30
```

模擬強制關閉 Uplink，要求看到至少兩個方案、正確 payload 與零 ACK。單元測試涵蓋公告的實際發送計數、guard、未知方案、晚啟動／漏收後恢復。實體 N310 仍需現場驗證。

2026-09-16 VMware 驗證：BS／UE／ChannelSimulator 編譯成功，C++ 測試 5/5、viewer 測試 10/10 通過。30 秒模擬收到 710 個完整匹配 payload、418 筆星座串流，觀察到方案 3000～3005、星座 ID 1／4／8，ACK 為 0，所有程序正常退出。證據位於 `build_codex/announcement_only_01/`（本機輸出，不加入 Git）。

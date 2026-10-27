# OpenISAC Power Control 系統

Power Control 依子載波選擇星座與數位功率，與 N310 的 RF gain 分開。`power_linear` 不是 dBm；數位配置通過不代表天線端功率或硬體效能已驗證。

## 模式與控制流程

| 模式 | CSI／控制來源 | UL／ACK | 啟用方式 |
|---|---|---|---|
| 傳統 QPSK | 無 optimizer | 依通訊測試決定 | 兩端 `enabled=false` |
| 凍結配置 | 事先求解或指定向量 | 不需要 | 兩端 enabled true，optimizer／dynamic false |
| Joint 動態 | BS monostatic CSI＋UE uplink CSI | 需要 | BS optimizer／dynamic true；UE optimizer false、dynamic true |
| 單向公告 | 只有 BS monostatic CSI | 不需要 | dynamic 與 announcement_only true；BS monostatic_only true |
| 單機感測 | 只有 BS monostatic CSI，無 UE | 不需要 | BS standalone_monostatic true，本機 staging／activation |

Joint 流程：通訊 CSI 提供 BER／最低率限制，感測 CSI 提供感測權重；BS 產生 candidate，公告給 UE，收到 ACK 後安排共同 activation。一般 DL payload 驅動通訊；Dataset 保存候選與實際生效的配置。

單向公告流程：BS 不使用 UE 通道條件保證 BER。UE 仍自行估計下行通道做等化。新方案須在不同完整幀重複公告，達到 `dynamic_minimum_announcements` 後等待 guard 及 activation；沒有 ACK，因此不能保證 UE 已收到。未知方案不得用另一個方案解調。

單機模式不需要 UE、UL 或公告；idle sensing waveform 也可套用本機啟用的 plan。保留的單機範本具有最低調變率約束，避免純感測解不受率要求限制。

## 配置與星座

固定配置可以用 `default_constellation`／`default_power_linear`、完整 `constellations`／`power_linear`，或 `allocations` 區段。兩端必須使用相同 plan ID、星座與功率向量。設定變更後重新啟動；control port 不是通用的即時 optimizer 切換介面。

支援 16 種星座：QPSK、16/64/256QAM、8/16/32APSK、A/B/C-64APSK、D/E/F-16APSK，以及 B-64APSK-offset、C-64APSK-offset、D-16APSK-offset。候選集合不等於本次實際選中的星座。

| 參數 | 作用 |
|---|---|
| `optimizer_average_power`／`optimizer_peak_power` | 數位平均／單載波功率限制 |
| `optimizer_minimum_average_rate` | 平均 bits/RE 下限，不是實際 goodput |
| `optimizer_sensing_mode` | auto（預設跟隨實際接收器）、RF 或 MF；只控制最佳化目標 |
| `optimizer_sensing_csi_source` | analytic 或 monostatic |
| `optimizer_monostatic_only` | 單向公告使用 monostatic CSI |
| `optimizer_standalone_monostatic` | 無 UE 的 BS 本機動態感測 |
| `optimizer_allowed_constellations`／`optimizer_power_policy` | 候選星座與 uniform／optimized 功率政策 |

## 實際感測接收器

在實際啟動用的 `BS.yaml`／`UE.yaml` 設定：

```yaml
sensing:
  receiver: RF  # RF：Y/X；MF：Y*conj(X)
power_control:
  optimizer_sensing_mode: auto  # 最佳化目標跟隨本機 sensing.receiver
```

首次更新需重新編譯 BS／UE；之後改 Config 並重新啟動即可。BS 控制單站感測，UE 控制雙站感測；兩端可分別選擇。預設 RF，大小寫皆可，無效值會拒絕載入。此設定套用於 dense、規則與非規則 compact_mask，以及實機／模擬接收路徑。

`X` 使用含實際功率與 TX backoff 的參考符號。MF 保留符號能量權重；供最佳化與系統響應校準使用的 CSI 仍還原為 `Y/X`。啟動的 sensing info 日誌與錄製 metadata 的 `sensing.receiver` 會記錄實際選項；既有 channel／RD artifact 名稱不變，但 MF artifact 是濾波輸出，不是直接的通道估計。

既有明確指定的 `optimizer_sensing_mode: MF/RF` 仍保留；與實際接收器不一致且 optimizer 啟用時會警告，不會暗中切換接收器。現有預先求解的凍結 plan 不會因 `auto` 重新求解。

## 操作入口

- [模擬、硬體與通訊真值](Manual_Power_Control_Simulation_zh-TW.md)
- [QPSK／D2 凍結比較](../RF_Sensing_Experiment_zh-TW.md)
- [完整設定](../Config_Setting.md)、[N310 排錯](../Implenment_Guide.md)
- [Offline 系統](../Offline/Offline_System_Architecture_zh-TW.md)

`config/` 只保留完整模擬、單機與雙機動態範本。基準／單向公告的差異由 `scripts/experiment_config.py` 產生，避免獨立 YAML 漂移。Q／D2 由 `scripts/prepare_rf_sensing_run.py` 載入可追溯的凍結解。

量測必須核對實際生效配置、完整 frame／CPI、byte-exact 封包與獨立背景資料；同步成功、星座圖正常或 optimizer 有輸出都不足以證明效能改善。

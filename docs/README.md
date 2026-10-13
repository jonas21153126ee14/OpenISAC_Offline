# 文件索引

從 [主要操作指南](../Start_Guide_zh-TW.md) 開始。建置產生的資料目錄是 `build/data/`；每次量測使用新的子資料夾，保存 YAML、日誌、錄製與分析結果。

| 工作 | 文件 |
|---|---|
| 查詢完整 YAML 欄位 | [設定指南](Config_Setting.md) |
| 執行模擬與錄製 | [模擬操作](Simulation_Guide.md) |
| N310 接線、初始化與排錯 | [硬體操作](Implenment_Guide.md) |
| 固定 QPSK 通道錄製、環境設置與資料驗收 | [通道錄製手冊](Offline/First_Channel_Capture_zh-TW.md) |
| QPSK 與 D2 公平比較 | [RF 感測比較](RF_Sensing_Experiment_zh-TW.md) |
| 功率與 APSK 的測試組合、預期變化及結論判讀 | [效能分析測試組合報告](Performance_Comparison_Design_zh-TW.md) |
| CPU 分配與保留系統核心 | [CPU affinity](CPU_Affinity_zh-TW.md) |
| 獨立時鐘與同步檢查 | [時鐘同步](Internal_Clock_Synchronization_zh-TW.md) |
| 即時星座圖／感測圖 | [星座圖](plot_const_power_control_zh-TW.md)、[感測圖](plot_backend_sensing_zh-TW.md) |
| Dataset、Recorder、分析與 Replay | [Offline 系統](Offline/Offline_System_Architecture_zh-TW.md) |
| 固定配置、單向公告與 Joint 最佳化 | [Power Control](Power_Control/README.md) |

`config/` 只維護五份完整範本。實驗差異由準備工具產生到新的量測目錄，避免維護多份幾乎相同的 YAML。Q／D2 的凍結配置資料位於 `scripts/experiments/rf_sensing/`，產生器是 `scripts/prepare_rf_sensing_run.py`。

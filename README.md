# OpenISAC Offline Power Control

本版本整合 OpenISAC 即時通訊、感測、Offline Dataset／分析／Replay，以及逐子載波星座與功率控制。

- [文件索引](docs/README.md)
- [主要操作指南](Start_Guide_zh-TW.md)
- [完整 YAML 設定說明](docs/Config_Setting.md)
- [Offline 系統介紹](docs/Offline/Offline_System_Architecture_zh-TW.md)
- [Power Control 系統介紹](docs/Power_Control/README.md)
- [QPSK／D2 感測比較](docs/RF_Sensing_Experiment_zh-TW.md)
- [模擬操作](docs/Simulation_Guide.md)
- [N310 實體操作](docs/Implenment_Guide.md)

實際執行時，BS 固定讀取 `BS.yaml`，UE 固定讀取 `UE.yaml`；請從 `config/` 的對應範本複製，
不要直接混用 BS、UE、Simulation 與 N310 設定。

建置與量測資料統一放在 `build/data/`；`config/` 僅保留兩份模擬、單台 N310、兩份雙機動態範本。

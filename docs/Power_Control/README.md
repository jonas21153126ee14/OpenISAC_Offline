# OpenISAC Power Control 系統

Power Control 在既有 OpenISAC OFDM 通訊鏈路中，依子載波選擇星座與相對數位功率。它不會直接控制
N310 的 RF `tx_gain`，`power_linear` 也不是 dBm；RF 輸出仍需由儀器量測並遵守接線、衰減與法規限制。

## 1. 系統位置

```text
UE uplink waveform
        │
        ▼
BS reciprocal CSI ──► optimizer ──► candidate plan
                                          │
                                          ▼
BS announcement ──► UE stage／ACK ──► BS accept
        │                                  │
        └────────下一個有效 DL payload──────┘
                           │
                           ▼
              BS mapper／UE demapper 同步套用 plan
```

支援 16 種星座：`QPSK`、`16QAM`、`64QAM`、`256QAM`、`8APSK`、`16APSK`、`32APSK`、
`A-64APSK`、`B-64APSK`、`C-64APSK`、`D-16APSK`、`E-16APSK`、`F-16APSK`、
`B-64APSK-offset`、`C-64APSK-offset`、`D-16APSK-offset`。

## 2. 三種模式

| 模式 | BS 設定 | UE 設定 | 行為 |
| --- | --- | --- | --- |
| 關閉 | `enabled: false` | `enabled: false` | 使用原本 QPSK 路徑 |
| 固定 plan | enabled true、optimizer/dynamic 皆 false | 相同固定 plan | 啟動時建立逐子載波配置 |
| 動態 plan | enabled/optimizer/dynamic 皆 true | enabled/dynamic true、optimizer false | BS 由 uplink CSI 產生 plan，完成 announcement／ACK 後啟用 |

固定模式可使用 `default_constellation`／`default_power_linear`、完整 `constellations`／`power_linear`
陣列，或 `allocations` 區段。動態模式的 BS 與 UE 都必須啟用 `uplink.enabled`；optimizer 僅能在 BS 開啟。

## 3. 資料與控制流程

- BS 由 reciprocal uplink CSI 建立候選，不以 simulator 的 `target_snr_db` 直接代替 CSI。
- optimizer 負責 CSI 平滑、正規化、更新週期、最佳化與候選 plan ID。
- dynamic protocol 負責 announcement、重送、UE staging、ACK 與 activation。
- plan 只套用 payload resource elements；同步、pilot、控制訊息與目前 uplink payload 仍使用既有配置。
- Offline Dataset 會保存 candidate、announced、acknowledged、BS/UE activated 等事件與逐 frame metadata。

## 4. 驗證邊界

- 固定 plan 可驗證 mapper、demapper、星座、相對功率及 Dataset metadata。
- 動態 plan 必須確認 BS candidate、UE staged、BS ACK accepted，以及 BS/UE activation 都實際出現。
- `power_control_safety.json` 驗證數位 IQ、平均／峰值功率與 PAPR，不等同 RF connector 實測功率。
- Simulation 可驗證軟體契約；不能證明兩台 N310 的時脈同步、相位一致性或 RF 安全。

## 5. 相關文件與設定

- [Power Control 手動模擬操作](Manual_Power_Control_Simulation_zh-TW.md)
- [VMware 動態模擬問題、修正與 r08 結果](VMware_Dynamic_Power_Control_Troubleshooting_zh-TW.md)
- [完整 YAML 設定說明](../Config_Setting.md)
- [Offline 系統介紹](../Offline/Offline_System_Architecture_zh-TW.md)
- [兩台 N310／兩台 PC 實驗清單](../USRP_N310_2PC_4Antenna_Experiment_Checklist_zh-TW.md)
- `config/BS_Sim_Record.yaml`、`config/UE_Sim_Record.yaml`：模擬基線。
- `docs/Power_Control/config/`：固定與動態 Power Control 區段範例，不是可直接啟動的完整 YAML。

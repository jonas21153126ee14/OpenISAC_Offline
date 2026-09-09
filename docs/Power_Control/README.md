# OpenISAC Power Control 系統

Power Control 在既有 OpenISAC OFDM 通訊鏈路中，依子載波選擇星座與相對數位功率。它不會直接控制
N310 的 RF `tx_gain`，`power_linear` 也不是 dBm；RF 輸出仍需由儀器量測並遵守接線、衰減與法規限制。

## 1. 系統位置

```text
UE uplink ─► communication CSI ─► BER／最低資料率限制 ─┐
                                                        ├─► BS joint optimizer
BS sensing RX ─► monostatic CSI ─► 感知目標權重 ────────┘         │
                                                                  ▼
                                                          candidate plan
                                                                  │
BS announcement ─► UE stage／ACK ─► BS accept ─► 一般 DL payload ─┤
                                                                  ▼
                                                BS／UE 同步套用 plan
```

`optimizer_sensing_csi_source: analytic` 保留原本解析式感知目標；`monostatic` 則使用 BS 校正後、
MTI 前的逐子載波感知通道功率。兩者都以 uplink communication CSI 約束 BER 與最低資料率。
例外是 `optimizer_standalone_monostatic: true`：無 UE／uplink，BER 限制停用，但保留
`optimizer_minimum_average_rate` 作為感測波形的平均星座 bits/RE 下限；BS 依 Monostatic CSI 聯合選擇
星座與功率，並在本機啟用 plan。

支援 16 種星座：`QPSK`、`16QAM`、`64QAM`、`256QAM`、`8APSK`、`16APSK`、`32APSK`、
`A-64APSK`、`B-64APSK`、`C-64APSK`、`D-16APSK`、`E-16APSK`、`F-16APSK`、
`B-64APSK-offset`、`C-64APSK-offset`、`D-16APSK-offset`。

## 2. 三種模式

| 模式 | BS 設定 | UE 設定 | 行為 |
| --- | --- | --- | --- |
| 關閉 | `enabled: false` | `enabled: false` | 使用原本 QPSK 路徑 |
| 固定 plan | enabled true、optimizer/dynamic 皆 false | 相同固定 plan | 啟動時建立逐子載波配置 |
| 動態 plan | enabled/optimizer/dynamic 皆 true | enabled/dynamic true、optimizer false | BS 結合通訊／感知 CSI，完成 announcement／ACK 後啟用 |
| 單機動態 sensing | enabled/optimizer/dynamic 皆 true，standalone true | 無 UE | BS 本機 staging／activation，不傳 announcement、不等 ACK |

固定模式可使用 `default_constellation`／`default_power_linear`、完整 `constellations`／`power_linear`
陣列，或 `allocations` 區段。動態模式的 BS 與 UE 都必須啟用 `uplink.enabled`；optimizer 僅能在 BS 開啟。

## 3. 資料與控制流程

- BS 以 reciprocal uplink CSI 建立通訊限制；選擇 `monostatic` 時，再以 BS sensing CSI 設定感知權重。
- optimizer 負責 CSI 平滑、正規化、更新週期、最佳化與候選 plan ID。
- dynamic protocol 負責 announcement、重送、UE staging、ACK 與 activation。
- plan 只套用 payload resource elements；同步、pilot、控制訊息與目前 uplink payload 仍使用既有配置。
- Joint 模式只配對 frame 差不超過 `optimizer_joint_csi_max_age_frames` 的兩份 CSI。
- Offline Dataset 會保存兩份 CSI、candidate、announced、acknowledged、BS/UE activated 與逐 frame metadata。

## 4. 如何操控

Power Control 目前由啟動時 YAML 控制；`control_port` 不能即時切換 optimizer 模式。

| 目的 | BS | UE |
| --- | --- | --- |
| 關閉 | `enabled/optimizer_enabled/dynamic_enabled: false` | 三者皆 false |
| 固定配置 | `enabled: true`，optimizer/dynamic false，填入固定 plan | 使用完全相同 plan |
| 動態 Joint CSI | `enabled/optimizer_enabled/dynamic_enabled: true`，source 設為 `monostatic` | enabled/dynamic true、optimizer false |
| 單 N310 動態感知 | 同上，另設 `optimizer_standalone_monostatic: true`、最低 rate `6` | 不啟動 UE |

動態模式另需：BS／UE `uplink.enabled: true`、BS 至少一個 sensing RX channel，以及一般 DL UDP `50000`
觸發 activation。模擬啟動順序為 `ChannelSimulator → UE 預熱 → BS → UE NORMAL → UDP`。

單 N310 standalone 模式例外：`uplink.enabled: false`，只啟動 BS；idle sensing waveform 也會套用本地
啟用的星座與功率 plan，不需要 UDP `50000`。

主要調整項目：

- `optimizer_average_power`／`optimizer_peak_power`：數位平均／單載波峰值限制。
- `optimizer_minimum_average_rate`：Joint 模式為通訊最低平均 bits/RE；standalone 模式為感測波形的
  平均星座 bits/RE 下限。設成 `0` 會使純感測最佳解退化為全 QPSK。
- `optimizer_sensing_mode`: `MF` 或 `RF`。
- `optimizer_sensing_csi_source`: `analytic` 或 `monostatic`。
- `optimizer_standalone_monostatic`: 無 UE 時設為 `true`。
- `optimizer_monostatic_channel`：使用的 BS sensing channel。
- `optimizer_joint_csi_max_age_frames`：兩份 CSI 可接受的最大 frame 差。

完整 N310 設定使用 `config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml` 與對應 UE
設定；模擬與 UDP 命令見 [手動操作手冊](Manual_Power_Control_Simulation_zh-TW.md)。修改 YAML 後必須重新啟動程序。
單機設定直接使用 `config/BS_N310_Monostatic_1USRP.yaml`。

## 5. 驗證邊界

- 固定 plan 可驗證 mapper、demapper、星座、相對功率及 Dataset metadata。
- 動態 plan 必須確認 BS candidate、UE staged、BS ACK accepted，以及 BS/UE activation 都實際出現。
- `power_control_safety.json` 驗證數位 IQ、平均／峰值功率與 PAPR，不等同 RF connector 實測功率。
- Simulation 可驗證軟體契約；不能證明兩台 N310 的時脈同步、相位一致性或 RF 安全。

2026-08-29 VMware 驗證：

- 單機無 UE：`360` records、零 queue drop／writer failure，Monostatic CSI plan 本地啟用；功率 `5.477..6.580`、平均 `6.0`。
- BS＋UE：兩端各 `480` records、零丟失，plan `3000`、`3002` 均完成 ACK 與雙端 activation。
- Packet-sequence 分析：DL coverage `0.9881`、coded BER `0.01882`；UL coverage `0.9157`、coded BER `0.002509`。

單機感知的 MTI-off truth detection 為 `360/360`；目前 100-symbol frame 的 Doppler resolution 不足以可靠分離 ±3/5 m/s 低速目標，MTI-on CFAR 結果不可當成 Power Control 失敗。

## 6. 相關文件與設定

- [USRP N310 實體測試快速診斷手冊](N310_Fast_Diagnosis_Playbook_zh-TW.md)
- [Power Control 手動模擬操作](Manual_Power_Control_Simulation_zh-TW.md)
- [VMware 動態模擬問題、修正與 r08 結果](VMware_Dynamic_Power_Control_Troubleshooting_zh-TW.md)
- [完整 YAML 設定說明](../Config_Setting.md)
- [Offline 系統介紹](../Offline/Offline_System_Architecture_zh-TW.md)
- [N310 實體操作與驗收清單](../Implenment_Guide.md)
- `config/BS_Sim_Record.yaml`、`config/UE_Sim_Record.yaml`：模擬基線。
- `scripts/run_standalone_monostatic_case.bash`：單機無 UE 動態模擬。
- `scripts/run_joint_csi_ab_case.bash`：BS＋UE Joint CSI 動態模擬。
- `docs/Power_Control/config/`：固定與動態 Power Control 區段範例，不是可直接啟動的完整 YAML。

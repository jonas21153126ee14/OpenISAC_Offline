# OpenISAC Power Control 實作階段

本目錄記錄第一篇論文之「逐子載波星座選擇與功率配置」整合。所有階段統一命名為
`Power_Control_PhaseN`。

- [Power Control 手動模擬測試](Manual_Power_Control_Simulation_zh-TW.md)：手動啟動 ChannelSimulator／UE／BS、功能開關、通道與多星座驗證。
- `Power_Control_Phase0`：建立星座目錄、配置資料契約、離線資料格式與測試基線。
- `Power_Control_Phase1`：已完成靜態 YAML plan、BS 逐子載波 mapper、UE plan-aware
  max-log demapper、256QAM/混合七星座 AWGN 模擬與 legacy QPSK regression。
- `Power_Control_Phase2`：已完成論文頻率選擇性通道的 MF/RF 雙層星座選擇與功率
  最佳化、Case 2 frozen-reference 回歸與 1024-subcarrier 模擬。
- [Power_Control_Phase3](Power_Control_Phase3.md)：整合 BS 感測端的 MF/RF 指標、CSI 與配置產生流程。
- [Power_Control_Phase4](Power_Control_Phase4.md)：整合 UE 通訊接收端、plan/ACK 同步及端到端 BS/UE 動態 256QAM 模擬。

目前這個節點已完成到 `Power_Control_Phase4`：Phase3 可由 BS reciprocal uplink CSI 產生候選，
Phase4 可透過 announcement/ACK 在 BS 與 UE 同步啟用動態 plan。`power_control.enabled` 是整套
Power Control 的總開關；固定與動態模式都必須設為 true，再由 `optimizer_enabled` 與
`dynamic_enabled` 選擇模式。正式範本預設三者全關閉；Phase3/4 需要 BS/UE uplink。
VMware full-ISAC 驗證結果位於 `results/VMware_ISAC_SNR_Sweep_20260813_v2/`。

目前 APSK 支援為固定的 8APSK、16APSK 與 32APSK Case2 候選。第二篇 APSK 設計論文的
parametric family 與 A-F 星座尚未實作，不能以現有 APSK 名稱代稱；詳細能力邊界與開關方式請看
[Offline Start Guide](../Getting_Started_Record_Analyze_Replay_zh-TW.md#22-power-control-與-apsk-架構)。

實體兩台 N310／兩台 PC／四天線的 no-PC baseline、Phase3 與 Phase4 待實驗項目請看
[N310 2PC 4Antenna 實驗清單](../USRP_N310_2PC_4Antenna_Experiment_Checklist_zh-TW.md)。

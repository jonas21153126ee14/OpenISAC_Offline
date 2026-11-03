# OpenISAC Power Control 系統

Power Control 依子載波選擇星座與數位功率，與 N310 的 RF gain 分開。`power_linear` 不是 dBm；數位配置通過不代表天線端功率或硬體效能已驗證。

## 模式與控制流程

| 模式 | CSI／控制來源 | UL／ACK | 啟用方式 |
|---|---|---|---|
| 傳統 QPSK | 無 optimizer | 依通訊測試決定 | 兩端 `enabled=false` |
| 凍結配置 | 事先求解或指定向量 | 不需要 | 兩端 enabled true，optimizer／dynamic false |
| Joint 動態 | BS monostatic CSI＋選定通訊 CSI | 需要 | BS optimizer／dynamic true；UE optimizer false、dynamic true |
| 單向公告 | 只有 BS monostatic CSI | 不需要 | dynamic 與 announcement_only true；BS monostatic_only true |
| 單機感測 | 只有 BS monostatic CSI，無 UE | 不需要 | BS standalone_monostatic true，本機 staging／activation |

Joint 流程：依 YAML 選擇上行互易性估計或 UE 下行 CSI 回傳，兩者共用求解器建立模型 BER 功率下限；最低率是平均 bits/RE 約束。BS 產生 candidate，公告給 UE，收到 ACK 後安排共同 activation。Dataset 保存候選與實際生效的配置；模型 BER 不等於 UE 實測 BER。

動態模式以兩端 `uplink.enabled` 為準：開啟時使用通訊 CSI／BER 約束與 ACK；關閉時使用單站感測模式，完全跳過 BER 門檻與功率下限，不再假設極低通訊雜訊。BS 自動設定 `optimizer_monostatic_only` 與公告模式，模擬的 `simulation.enable_uplink` 亦跟隨。`optimizer_standalone_monostatic=true` 僅允許關閉 Uplink。沒有有效通訊 CSI 時不會以感測 CSI 代替；維持現有方案。

單向公告流程：BS 不使用 UE 通道條件保證 BER。UE 仍自行估計下行通道做等化。新方案須在不同完整幀重複公告，達到 `dynamic_minimum_announcements` 後等待 guard 及 activation；沒有 ACK，因此不能保證 UE 已收到。未知方案不得用另一個方案解調。

單機模式不需要 UE、UL 或公告；idle sensing waveform 也可套用本機啟用的 plan。保留的單機範本具有最低調變率約束，避免純感測解不受率要求限制。

## 通訊 CSI 來源（重新啟動生效）

兩端 `uplink.enabled: true`，並在 BS／UE 的 `power_control` 設定相同來源及 group size：

```yaml
power_control:
  optimizer_communication_csi_source: downlink_feedback  # 或 uplink_reciprocity（預設）
  csi_feedback_interval_frames: 128
  communication_csi_max_age_frames: 512
  communication_csi_max_age_ms: 2000.0
  csi_feedback_group_size: 16
```

- `uplink_reciprocity`：BS 上行估測、EWMA／更新週期維持既有流程。`optimizer_communication_noise`（預設 0.0094）及 `csi_normalize_mean_gain` 仍屬互易性模型的尺度設定，不能視為 UE 實測下行雜訊；需 RF 互易性校準。
- `downlink_feedback`：BS 發送帶 token、plan ID、waveform ID 的探測控制封包；UE 回傳同一接收幀的分組通道功率、等化前 FFT 域導頻殘差雜訊、接收增益、量測幀／generation／RX 時間。此來源不套用通訊 EWMA、平均增益正規化或 YAML 通訊雜訊，避免破壞量測 SNR 尺度。
- `uplink.enabled: false`：忽略通訊來源，不發 probe／回傳、不施加 BER 約束；保留感測目標及最低調變率約束。

BS 保存 probe 實際發射幀、plan、RF gain 及數位 backoff；以同 UE RX 增益下的 `H²/noise` 抵消接收增益，並依 `(候選最小數位尺度／probe實際尺度)²` 轉換。候選尺度下界涵蓋允許星座的最大峰值與峰值功率，可能較保守。`experiment_tx_rms>0` 的逐幀 RMS 重標定目前不支援下行回傳，啟動會明確拒絕；互易性模式保留原功能。

同一次只使用選定來源。未知／重複 token、配置或波形不符、TX gain 改變、缺失／過期／無效量測會保留原配置並記錄原因；求解後、等 ACK 期間及新配置首次實際 TX 前均檢查時效。已生效配置在 CSI 過期時繼續使用，不自動改用另一來源。無有效 CSI 時維持既有配置（啟動時為既有初始波形）。

FFT 1024、每 16 個子載波取最小值時，report 為 **344 bytes**、probe 為 **40 bytes**（不含 LDPC、mini-header 與 OFDM）。最多 256 組；UE 未編碼回傳只保留最新一份。估測額外採最多 8 個 OFDM symbols 的導頻；編碼與最佳化在背景處理，TX 只排隊／檢查時效，不等待求解。更新週期與 age limit 必須涵蓋實際解碼、ACK、發射佇列延遲。

量測事件：`communication_csi_feedback_received_bs`、含 `solve_ms` 的 candidate event、`power_control_plan_tx_active`。以同一 BS 時鐘計算收到回傳至完整 TX 的延遲；不可跨 UE／BS 主機時鐘直接相減。`tests/csi_sources_sim.py` 在獨立資料夾驗證三種模式；回傳 CSI／模型 BER、軟體通道解碼結果、實機 BER 是三種不同證據。

## 配置與星座

固定配置可以用 `default_constellation`／`default_power_linear`、完整 `constellations`／`power_linear`，或 `allocations` 區段。兩端必須使用相同 plan ID、星座與功率向量。設定變更後重新啟動；control port 不是通用的即時 optimizer 切換介面。

支援 16 種星座：QPSK、16/64/256QAM、8/16/32APSK、A/B/C-64APSK、D/E/F-16APSK，以及 B-64APSK-offset、C-64APSK-offset、D-16APSK-offset。候選集合不等於本次實際選中的星座。

| 參數 | 作用 |
|---|---|
| `optimizer_average_power`／`optimizer_peak_power` | 數位平均／單載波功率限制 |
| `optimizer_minimum_average_rate` | 平均 bits/RE 下限，不是實際 goodput |
| `optimizer_sensing_mode` | auto（預設跟隨實際接收器）、RF 或 MF；只控制最佳化目標 |
| `optimizer_sensing_csi_source` | analytic 或 monostatic |
| `optimizer_monostatic_only` | 動態 BS 依 uplink.enabled 自動決定 |
| `optimizer_standalone_monostatic` | 無 UE 的 BS 本機動態感測 |
| `optimizer_allowed_constellations`／`optimizer_power_policy` | 候選星座與 uniform／optimized 功率政策 |
| `optimizer_sensing_noise` | 獨立感測雜訊功率，預設 0.0094；須依模型尺度校準 |
| `optimizer_max_solve_ms` | 背景求解時間預算，預設 200 ms；0 不限制，超時保留現有方案 |

APSK BER 門檻使用實際位元標籤的 AWGN 全符號對聯集上界離線表；即時僅查表，QAM 保留原近似。`scripts/generate_apsk_ber_table.py` 可重建此表。此系統仍是 BER／最低率約束求解，未實作 APSK 論文的互資訊 Pareto 最佳化。功率配置使用修正的上下限比例分配，未加入即時二分搜尋。

Dense 感測設定自動使用 `ofdm.sensing_symbol_num` 與實際 Hamming 窗的等效相干係數；只對 payload 子載波求解，完整 FFT plan 的其他項目保留協定占位值。目標採 `receiver_window_payload_proxy`，不再以回波振幅倒數當作論文感測目標；單站 CSI 仍作為更新與有效性來源。這是視窗與 payload 的近似目標，未涵蓋完整 RD 干擾、導頻與符號相依性，不能宣稱等同論文理想條件或硬體 SINR。Compact mask 目前保留原相干設定與單位頻率權重。

RF 理想指標修正為雜訊功率乘上 `sum(nu/P)`，MF 納入 clutter 係數。候選紀錄新增 `communication_ber_enforced`、`objective_model`、`allocated_subcarrier_count`、`coherent_variance_factor`、`sensing_noise`、`metric_tx_reference_scale`；理想指標依預備 idle 波形的 TX reference scale 修正，資料波形的實際效能仍須由錄製訊號驗證。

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

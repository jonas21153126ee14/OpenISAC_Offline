# OpenISAC Offline 系統運作與 OpenISAC 整合

本文件是 Offline 系統的主要介紹。建議依序閱讀：

1. 本文件：理解 Offline 與即時 BS／UE／Sensing 的整合位置。
2. [Dataset 格式](Dataset_Format.md)：理解輸出目錄、manifest、frame 與 artifact 契約。
3. [分析框架規格](Offline_Analysis_Framework_Specification.md)：理解分析器、指標與責任分界。
4. [Recorder Hook 設計](OpenISAC_Hook_Design.md)：需要修改 C++ capture hook 時再閱讀。
5. [YAML 設定指南](../Config_Setting.md)：設定 `offline_recorder` 與其他 runtime 參數。

## 1. 定位

OpenISAC Offline 不是另一套獨立 PHY，也不是從網路封包推測 RF 指標。它直接依附在 OpenISAC
BS、UE、Uplink 與 Sensing runtime 的已知 DSP 邊界，把「當時真正送出或接收的資料」連同 frame
identity、設定快照與校正資訊寫成可重現 Dataset。

即時路徑仍由原本 OpenISAC 執行；Offline hook 的原則是：

- radio/DSP thread 只建立 capture record 並提交到有界 queue；
- writer thread 負責檔案 I/O、checksum、metadata 與 atomic commit；
- queue 滿時依 drop policy 記錄錯誤，不允許默默阻塞即時 radio thread；
- Dataset 封存後，Python 分析與 Replay 不需要 USRP 或 ChannelSimulator。

例外是 `ue_sync_search_rx`：為避免同步搜尋時的磁碟 I/O 干擾，選定 batch 先有界保留在 RAM，
正常停止 UE 後再交給 writer；其上限由 `pre_sync_max_batches` 控制。

## 2. 依附位置

```text
OpenISAC runtime
├── BS downlink TX hook ──────────────► bs_downlink_tx
├── UE pre-sync RX stream hook ───────► ue_sync_search_rx
├── UE downlink RX hook ──────────────► ue_downlink_rx
├── UE UplinkTxEngine hook ───────────► ue_uplink_tx
├── BS UplinkRxEngine hook ───────────► bs_uplink_rx
├── BS SensingChannel paired/batch ───► bs_monostatic_rx_ch<N>
└── UE bistatic paired/batch hook ────► ue_bistatic
                    │
                    ▼
              RecorderManager
        reserve → submit → writer queue
                    │
                    ▼
        Dataset transaction／atomic commit
                    │
                    ▼
       DatasetLoader → Analyze / Replay
```

BS、UE 與 ChannelSimulator/USRP 不會把資料交給另一套不相干的模型；Recorder 保存的 TX ground
truth、RX observation 與 DSP 中間值就是線上 pipeline 當下使用的資料。

## 3. Recorder 生命週期

1. 程式解析 `offline_recorder`，驗證 profile、queue、trigger、Dataset ID 與 snapshots。
2. `RecorderManager.start()` 建立 Dataset transaction 與 writer thread。
3. runtime hook 呼叫 `reserve()` 取得 role-local capture index。
4. hook 依 profile 保存必要 artifact；radio thread 只做有界提交。
5. writer 在 `.partial.<writer>` 目錄寫完 metadata/artifacts/checksum，再 atomic rename 成正式 frame。
6. 正常停止時 drain queue、寫入 `recorder_stats.json`，最後把 Dataset status 改成 `complete`。

若強制終止，已 commit frame 仍可辨識，但 Dataset 可能保持 `recording`；正式量測不可把它當成完整
Run。

## 4. Profile 與容量

| Profile | 目的 |
| --- | --- |
| `metadata_only` | 只保存 identity/metadata |
| `communication_minimal` | packet、bits、payload、LLR 等低容量通訊指標 |
| `communication_full` | 加入 IQ/Grid/channel 的完整通訊 Replay |
| `sensing_paired` / `sensing_full` | paired sensing 與 RD 研究 |
| `isac_full` | 同一次 Run 的 DL、UL、monostatic、bistatic |

`preflight_recording.py` 依 profile 與 `save_*` 覆寫值估算磁碟。長時間 writer 壓力測試可用
`communication_minimal`；若要 EVM、星座圖、IQ Replay 或感測 Replay，必須保留對應 Grid/IQ/channel。

## 5. Identity 與 packet matched

每個 record 有 node、role、generation、local capture index、air/radio time 等 identity。這些欄位用來
排序、找 gap 與診斷重同步，但跨 BS/UE 的通訊 ground truth 只接受共同 decoded
`packet_sequence`。

TX hook 保存 packet sequence 與 payload/coded/QPSK offset；RX hook 只有在真的解出協定 header 後
才保存相同 sequence。分析器以共同 sequence 對 frame pair 評分，再做一對一 assignment。這比
資料夾順序、local frame index 或固定 timestamp offset可靠，因為兩個獨立程序即使週期相同，也
可能錄到不同資料。

高雜訊造成 header 解碼失敗時，該 packet 不會被硬配；因此 matched coverage 本身就是鏈路可用性
指標，必須和 BER/SER 一起報告。

## 6. 感測配對與 Replay

感測 hook 保存 paired TX/RX，以及 batch 的 pre-MTI、post-MTI channel 與 runtime RD。generation
用來隔離 sync reset 前後的資料，避免跨 epoch pairing。

Offline 分析優先從 post-MTI channel 精確重做 window、range IFFT 與 Doppler FFT，再和 runtime
`rd_complex` 比較 correlation/NMSE。pre-MTI channel 保留給不同 MTI/CFAR 演算法研究。模擬設定
快照提供 target truth；實體 USRP 若沒有外部標註，Pd/Pfa/RMSE 必須保持 unavailable。

## 7. Backend 獨立性

`radio_backend: sim` 與 `radio_backend: uhd` 共用 BS/UE DSP 與 Recorder hooks：

- simulation 由 ChannelSimulator 的共享記憶體 ring 提供 IQ；
- UHD 由 USRP stream 提供 IQ；
- Dataset schema、分析器與 Replay 不因 backend 改變。

因此模擬可以驗證軟體資料契約與演算法回歸，但無法取代實體 RF gain、天線、時脈、PPS、線纜
delay、phase coherence 與法規安全測試。

## 8. 輸出與責任分界

```text
build/
├── run/<run>/                    啟動、同步、underflow、queue 診斷
└── data/<run>/                   Experiment parent
    ├── <run>_bs/                 BS Dataset
    ├── <run>_ue/                 UE Dataset
    └── analysis/
    ├── recording_check.json      完整性與零丟失
    ├── communication/            matched、BER/SER/EVM、星座圖
    └── sensing/                  RD、CFAR、truth metrics、1x 影片
```

Recorder 保證可追溯資料；分析器負責指標與異常門檻；Replay 負責在相同輸入上重跑 DSP。三者不能
互相取代：Dataset 不完整時不能靠分析補救，沒有 ground truth 時不能靠時間猜配對，沒有硬體場景
標註時也不能宣稱實體 Pd/RMSE。

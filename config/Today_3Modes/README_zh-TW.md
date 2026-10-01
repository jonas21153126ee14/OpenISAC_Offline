# 三種測試：直接使用的 YAML

**此包包含 Uplink，已不適用本輪。最新需求為 BS 單基地感測＋UE 下行通訊，請使用 [Today_Monostatic_DL](../Today_Monostatic_DL/README_zh-TW.md)。**

選擇一個模式資料夾，將 BS.yaml 複製到 BS 電腦的 build，UE.yaml 複製到 UE 電腦的 build，再開各自的 BS／UE 程式。無須產生設定或執行準備指令。

| 資料夾 | 模式 | UL | 動態 Power Control |
|---|---|---|---|
| baseline | 固定 QPSK＋雙向通訊 | 開 | 關 |
| announcement | BS Monostatic 最佳化＋單向公告 | 關 | 開，不回 ACK |
| joint | 雙向通訊＋聯合動態控制 | 開 | 開，需要 ACK |

保留你提供的 2.4 GHz、30.72 MS/s、device_args、TX/RX gain、BS sensing alignment=85、CPU 與新同步追蹤設定。UE 雙基地感測關閉，BS 單基地感測保留。

錄影依你提供的設定維持關閉，可反覆啟動。現有通訊工具仍負責送出使用者資料；啟動 BS／UE 不等於自動完成 BER/PER 量測。這份包只切換測試模式，未修復先前回報的同步異常，尚未在實機驗證。

# 本輪：BS Monostatic sensing＋UE 下行通訊

選同一組，BS.yaml 放 BS 電腦的 build，UE.yaml 放 UE 電腦的 build，直接開啟各自程式。

| 資料夾 | 測試內容 |
|---|---|
| baseline | 固定 QPSK；Power Control 關閉 |
| announcement | BS 依自身 monostatic CSI 動態最佳化；UE 接收下行公告與資料 |

兩組均關閉 Uplink／UL 時槽／ACK／ARQ／eRTM；UE 僅接收下行，不發射。BS 單基地感測處理與即時輸出開啟，UE 雙基地感測關閉。聯合動態模式依賴 UL CSI／ACK，不列入這輪。

保留你提供的 2.4 GHz、30.72 MS/s、device_args、gain、BS sensing alignment=85、CPU 與同步設定。錄影維持關閉。通訊效能依既有工具送出的下行資料量測；公告式最佳化不使用 UE 通訊 CSI。

四份 YAML 與無 UL 模式條件已檢查，尚未實機驗證，先前同步異常仍待修正。先前 Today_3Modes 包含雙向通訊設定，已不適用本輪。

# BS 即時 RD viewer

`scripts/plot_backend_sensing.py` 使用 `scripts/backend_sensing_viewer.py`。
主視窗與目標視窗依目前螢幕可用範圍開啟；右側控制項可捲動，兩側寬度可拖曳調整。

已核對 `config/Today_Monostatic_DL/announcement/BS.yaml`：

- `sensing.backend_processing_enabled: true`
- `network_output.mono_sensing_output_enabled: true`
- 資料埠 8888；控制／參數埠 9999。
- `uplink.enabled: false`；monostatic RD 不依賴 UE CSI 回報。

viewer 接收 BS 計算的複數 RD，做 Doppler fftshift 與 `20 log10(|RD|)` 顯示，
以同一來源幀配對 metadata；不會把 channel IQ 當成 RD。
圖中整數 bin 是像素中心，與 CFAR 標記對齊。

RD／MD 色階預設固定為 -80～0 dB，不隨每幀最大能量改變。
右側 `RD dB (fixed)`／`MD dB (fixed)` 可設定上下限，再按 `Apply fixed colors`。
`Fit colors once` 只依目前畫面調整一次，後續仍固定，避免自動色階造成背景閃爍。

Status 顯示 LIVE、來源幀與最後更新時間；超過兩秒沒有新 RD 則顯示 STALE / retained，
保留最後畫面。收到參數但沒有 RD 時，狀態提示應檢查的輸出設定；完整文字可由滑鼠提示讀取。

`tests/test_backend_sensing_viewer.py` 使用真正的 ZMQ PUB/SUB 與 ROUTER/DEALER，
以已知峰值測試單通道及 aggregate multipart、RD 數值、峰值座標、CFAR 對齊、
持續更新、過期標示及小螢幕尺寸。這是軟體傳輸／顯示驗證，不是實體 N310 感測驗收。
另驗證峰值相差 60 dB 時色階保持不變，以及手動與單次色階調整。

# BS 即時 RD viewer

`scripts/plot_backend_sensing.py` 使用 `scripts/backend_sensing_viewer.py`。
主視窗與目標視窗依目前螢幕可用範圍開啟；右側控制項可捲動，兩側寬度可拖曳調整。

使用已產生的 BS runtime YAML，若需要即時 RD，明確設定：

- `sensing.backend_processing_enabled: true`
- `network_output.mono_sensing_output_enabled: true`
- 資料埠 8888；控制／參數埠 9999。
- `uplink.enabled: false`；monostatic RD 不依賴 UE CSI 回報。

viewer 接收 BS 計算的複數 RD，做 Doppler fftshift 與 `20 log10(|RD|)` 顯示，
以同一來源幀配對 metadata；不會把 channel IQ 當成 RD。
圖中整數 bin 是像素中心，與 CFAR 標記對齊。

## 近距離 CFAR 與雜波判讀

後端 OS-CFAR 現在檢查包含 bin 0 的距離邊界，不再因預設 `Train R=20`、
`Guard R=10` 而直接跳過前 30 bins。邊界只採用實際存在的訓練 cells，
依實際數量計算 OS 百分位；不補零、不把遠端距離循環接到近端。
此修正位於 BS 的 `include/OFDMCore.hpp`，必須重新編譯並重啟 BS，
只更新 `plot_backend_sensing.py` 不會改變偵測結果。
Viewer 的控制收送也改由同一執行緒處理，避免接收輪詢持鎖造成參數請求或 CFAR 設定卡住。

- `Min R=0` 才包含最近的 bin；直接洩漏也可能被標記。
- `Min P(dB)` 是額外的絕對功率下限，預設 0 dB 會排除所有負 dB 的峰值。
  不能只調 Alpha；應用空場資料一起設定門檻與功率下限。
- 測靜止角反射器時關閉 MTI，且 `DC Excl=0`；否則目標本身可能被消除。
- 圓點是候選回波，不能自動辨識角反射器、牆面、人體或多徑。
  先固定天線與增益錄空場，再放入已量好位置的目標，最後移到另一位置比較。
  新增且隨目標變化的回波是判讀依據；人體與目標多徑仍可能一起變化。
  靜止目標和靜態雜波重疊於同一解析單元時，單張 RD 無法可靠分離。
- 邊界訓練數量改變，固定 Alpha 不保證相同 Pfa。正式 Q/D 比較仍須用
  各組獨立空場校準與驗證相同誤警率，不能以「調到出現圓點」當標準。

`SensingCfarUnit` 驗證近距離／遠端邊界、實際訓練百分位、距離與速度排除，
以及無訓練資料時不產生偵測。這是合成資料測試，尚非 N310 實測。

RD／MD 色階預設固定為 -80～0 dB，不隨每幀最大能量改變。
右側 `RD dB (fixed)`／`MD dB (fixed)` 可設定上下限，再按 `Apply fixed colors`。
`Fit colors once` 只依目前畫面調整一次，後續仍固定，避免自動色階造成背景閃爍。
MD 在第一次收到有效頻譜時自動設定一次色階，之後固定。改變 range bin／MTI／stride 而重新累積頻譜後，可再次自動設定；若之前已按 `Apply fixed colors` 或 `Fit colors once`，則持續尊重手動設定。這只改顏色，不改原始 dB。超過色階上限的像素多於 10% 時顯示飽和比例，提示使用 `Fit colors once`，不會逐幀正規化掩蓋能量差異。

## MTI 與 micro-Doppler

MTI 會抑制接近零 Doppler 的慢速目標；目前是固定係數的高通濾波器，
不是只刪除 RD 的零速度一格。以 100 點 Doppler FFT 為例，穩態理論響應在
0.4 bin 約 -20 dB、1 bin 約 -1.2 dB；實際瞬態、多徑與人體回波不等於單一純音。
Q/D 定點比較先關 MTI，保留完整目標回波；色階調整不能恢復已被濾掉的訊號。
MTI 開關或 stride 改變後，程式會清除 MTI 與 MD 歷史，重新等待資料累積。

MD 只分析 `MD Range Bin` 指定的距離格，不會跟著滑鼠叉號自動追蹤。
應選擇目標回波所在 bin，再按 `Set`；上下兩個 MD bin 輸入欄位現在會同步。
bin 0 可能包含直接洩漏，不能預設代表目標。

新版後端補正 range IFFT 與 STFT 的視窗增益，並移除已套用的每 CPI Doppler
視窗包絡，避免全紅飽和及不真實的週期性頻譜成分。MD 值為相對於輸入通道
振幅的 dB，不是 dBm；不採每幀最大值正規化。橫軸為慢時間樣本位置，
縱軸為 cycles/sample，尚非秒或 m/s。
舊版資料若全紅，可先用 `Fit colors once` 判斷是否只是色階截斷，但這不會
修復舊版頻譜的縮放與 CPI 包絡問題。須重新編譯 BS 並更新 viewer。

`MicroDopplerUnit` 用已知正／負 Doppler 純音驗證頻率、-20 dB 振幅、
跨 CPI 與 ring buffer、FFT 補零、距離裁切及歷史清除；不代表已驗證 N310 人體微動特徵。

Status 顯示 LIVE、來源幀與最後更新時間；超過兩秒沒有新 RD 則顯示 STALE / retained，
保留最後畫面。收到參數但沒有 RD 時，狀態提示應檢查的輸出設定；完整文字可由滑鼠提示讀取。

`tests/test_backend_sensing_viewer.py` 使用真正的 ZMQ PUB/SUB 與 ROUTER/DEALER，
以已知峰值測試單通道及 aggregate multipart、RD 數值、峰值座標、CFAR 對齊、
持續更新、過期標示及小螢幕尺寸。這是軟體傳輸／顯示驗證，不是實體 N310 感測驗收。
另驗證峰值相差 60 dB 時色階保持不變，以及手動與單次色階調整。

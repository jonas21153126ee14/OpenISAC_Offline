# Linux RF 單點驗證（2026-09-29）

**SSH、完整建置、QPSK TX 功率校準及 A 組單點已通過。**
完整四組矩陣、獨立誤警率校準／驗證、配對信賴區間、動態公告、N310 與 MF 仍待執行。

後續轉折掃描確認：原 stride=20、offset=0 的感測只取固定同步／全頻導頻，無法證明
資料星座的效益。本頁通訊與錄製驗證仍有效；感測四組比較須依
[資料符號轉折實驗](RF_Sensing_Transition_20260929.md) 重新取樣。

| 執行 | 結果 | 完整 CPI | byte-exact 封包 | PER | goodput |
|---|---|---:|---:|---:|---:|
| `qpsk_04`：QPSK、無目標、30 dB | PASS | 200，取前 100 | 2000/2000 | 0 | 0.197259 Mbps |
| `pilot_A30_fixed`：A、Rmin=4、單目標 delay=8、30 dB、seed=0 | PASS | 200，取前 100 | 2000/2000 | 0 | 0.197531 Mbps |

兩次均沒有 TX 空白幀、sampling gap、generation reset、錄製 queue drop、writer failure
或未提交 frame；程序均正常結束。goodput 來自本次 256-byte、約每 10 ms 一包的注入流量，
不是鏈路容量上限。以上為 BS／ChannelSimulator／UE 軟體模擬，不是 N310 實測。

共同 QPSK 校準使用 23,040,000 個實際 TX IQ samples，平均數位功率為
`0.002499999777475993`，符合 RMS=0.05。尚未量測天線端功率。

## 本次修正

- UE 初始化 MTI 的設定變數由錯誤的 `_cfg` 改為 `cfg_`，通過完整 Linux 編譯。
- 凍結配置明確清除由公告模板繼承的 monostatic optimizer／announcement 旗標，
  避免 C++ 設定驗證拒絕啟動。
- RF 錄製保留感測 CSI、實際 TX 功率 metadata 與外部 byte-exact payload 真值；
  QPSK 校準另保留 BS raw IQ。省略一般掃描不需要的 grid、bits、LLR、RD dump。
- 修正 BS `first_payload` 錄製觸發對 bit dump 的不當依賴；即使停用位元檔，仍保留
  最小封包識別資訊供觸發使用。
- 實驗 UE 的 `equalizer_mag_floor` 設為 `1e-12`。模板原值 `1e-6` 高於此實驗
  約 `2.5e-7` 的通道功率，使 ZF 輸出星座振幅縮至約 0.249 倍。
  兩個依封包序號配對的診斷 frame 確認此縮放；修正前 A 組 30 dB 為 0/2000
  正確封包，修正後為 2000/2000。QPSK 的符號正負可保留，因此單獨 QPSK 通過
  不能代表多環 APSK 的振幅處理正確。

Linux `SensingExperimentUnit`、12 項 Python 測試、BS／UE／ChannelSimulator 建置通過。
未通過及診斷用執行不納入正式比較。A 組 20 dB 舊設定曾在 100 個 CPI 全部取得 bin 8
峰值，但通訊失敗；這項觀察不能替代獨立門檻校準或正式 Pd／RMSE 比較。

## 證據位置

本機保存於 `build_codex/sensing_experiment/linux_20260929/`：

- `qpsk_04/`：完整 QPSK 校準錄製、YAML、logs、events、recorder stats、封包真值與 audit。
- `pilot_A30_fixed/`：完整修正後 A 組試跑資料。
- `diagnostic_A30/`：8-frame 診斷資料及既有離線通訊分析器報告；不屬正式矩陣。
- `qpsk_tx.json`：QPSK 實測功率與來源檔 SHA-256；來源路徑仍標示原始 Linux 位置。
- `prepared/`：共同 CSI、八組凍結計畫、程式快照與 SHA-256。
- `python_tests.log`、`configure.log`、`build.log`、`build_recorder_fix.log`：建置與測試紀錄。

Linux 原始目錄為 `/home/jasmine/workarea/rf_sensing_20260929`。
SSH 使用本機既有信任設定並關閉此次連線不需要的 port forwarding；未略過主機金鑰驗證。

參閱 [RF 比較操作文件](RF_Sensing_Experiment_zh-TW.md)。

# RF 實驗實作驗證（2026-09-22）

後續已完成 Linux 單點校準與 A 組試跑，見 [2026-09-29 更新](RF_Sensing_Validation_20260929.md)。下列保留當時狀態。

整體狀態：**部分完成**。實驗程式、設定產生器、統計與 RF 參考模型已完成；
完整 Linux 軟體鏈路、N310 與 MF 尚未驗證。

| 檢查 | 結果 |
|---|---|
| Python 統計／配置／失敗排除 | PASS：12 項測試 |
| SensingExperimentUnit | PASS：均勻解對照窮舉、允許清單、不可行解、TX RMS／削波 |
| ConstellationModemUnit | PASS：16 種星座、調變解調、最佳化與 wire protocol 回歸 |
| PowerControlRuntimeUnit | PASS |
| AnnouncementOnlyUnit | PASS：monostatic-only、無 ACK 與延遲加入恢復 |
| RecorderManager.cpp | PASS：原生 C++17 編譯 |
| QPSK 校準 YAML preflight | PASS：配置與容量檢查，未執行 radio |
| RF IQ 參考模型 | PASS：1680 個比較點，8 組獨立誤警率驗證通過 |
| 完整 BS／ChannelSimulator／UE | 未執行：沒有可用 Linux 環境／已信任 SSH 連線 |
| 實際 byte-exact goodput／PER | 未量測；模型輸出 null |
| N310／MF | 後續階段，未執行 |
| git diff --check | PASS |

模型結果位置：`build_codex/sensing_experiment/model_verified/`。
配置及模型來源快照：`build_codex/sensing_experiment/prepared_verified/`。
完整鏈路清單：`build_codex/sensing_experiment/live_matrix_index/matrix.json`，
2800 個執行點，`executed=false`；QPSK 實際功率校準仍待取得。

模型每點包含 10 個獨立種子、每種子 100 CPI。共計 168000 次 CPI 評估，
其中相同種子的雜訊在 SNR／場景間重用，不是 168000 個互相獨立的實驗。
獨立無目標 holdout Pfa 約為 0.000850–0.001165，目標為 0.001。

所有目標 Pd=1、RMSE=0，屬偵測飽和與整數 bin 的量化結果，
無法證明測距／偵測效能改善。輸出 SNR 的配對差異與 95% CI
保留在 `summary.json`，最佳化器預測另存在各 plan JSON。
這些皆為模型證據，不代表硬體增益或實際通訊效能。

執行方法見 [RF 感測四組比較](RF_Sensing_Experiment_zh-TW.md)。

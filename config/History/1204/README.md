# 1204：100 MHz OFDM TDD 實驗配置

四組均由 `config/1202` 的同名 BS/UE 模板複製；BS 與 UE 必須使用同一組。這些是 UHD 設定，並非已通過實機驗證的配置。

## 波形與同步

- 125 MS/s、1250 FFT、128 CP、1000 個有效載波。子載波間隔 100 kHz，OFDM 有效占用與類比頻寬均為 100 MHz，N310 master clock 為 125 MHz。
- 每幀 5440 符號，約 59.971 ms。DL／保護／UL／保護各 1360 符號，每個保護區約 14.993 ms。`symbol_count: 2720` 包含前置保護及 UL 資料。導頻維持相同的帶內頻率，range FFT 和視窗寬度配合 1250 FFT 調整。
- 保留主 ZC 並關閉第二同步符號，CFO 訓練序列週期為 25 samples。先前 153.6 MS/s／1536 FFT 的 VMware 模擬在關閉第二同步符號後，單／雙目標各連續 30 秒、2004/2004 包，BER/PER 為 0。本版 125 MS/s／1250 FFT 尚待模擬及實機驗證。
- UHD 增益設定（dB）為 BS TX 40、上行 RX 40、感測 RX 40，UE TX 40、RX 40。
- `1202` 仍開啟第二同步符號；相同 UE 同步程式可能受影響，但 125 MS/s 實機尚未驗證。

`1202` 另有兩項實際限制：800 × 125/1024 = 97.656 MHz，未達 100 MHz 有效占用；PRBS 僅 200 包，無法證明 30 秒穩定性。其錄製快照只寫 `BS.yaml`／`UE.yaml`，從專案根目錄啟動會找不到檔案。`1204` 已改用明確路徑。

## 四組用途

| 目錄 | 用途 |
| --- | --- |
| `01_Equipment_Verify` | QPSK、動態控制及 DL CSI；候選星座僅 QPSK，並不測試星座切換。PRBS 2004 包。 |
| `02_No_Target` | 固定 16QAM，無目標背景；不啟用 PRBS。 |
| `03_Known_Target` | 與 02 相同波形，已知目標；不同距離須使用不同資料集名稱和輸出目錄。 |
| `04_Fixed_16QAM_Power` | 固定 16QAM、有目標；PRBS 2004 包。 |

高率資料很大，因此每組只錄前 4 幀（約 0.24 秒），02–04 仍保留 IQ/grid 供離線分析；UE 預同步 IQ 錄製關閉。01、04 的 PRBS 2004 包在每幀最多 4 包時至少橫跨 501 幀，約 30.05 秒；**30 秒指通訊量測，不是 30 秒 IQ/RD 錄製**。即時 RD 後端及 `save_rd` 仍為關閉。

## 執行注意

- 由專案根目錄啟動 BS/UE，使 `offline_recorder.yaml_snapshots` 的 `config/1204/...` 路徑有效；輸出位於 `./data/1204/...`。BS/UE 的 `192.168.20.2` 是各自隔離 N310 網段的預設位址，須依實際網路核對。
- 01、04：確認 UE 最新一次 timed RX 啟動後已穩定同步，再用 `python3 config/1204/start_measurement.py --role UE --epoch 1`，接著在 BS PC 使用 `--role BS --epoch 1`。BS 完成後在 UE PC 送 `--role UE --epoch 2` 輸出前一 epoch 摘要。腳本只送出命令，不檢查同步或確認接收。
- 02、03：PRBS 關閉；錄製器立即啟動。須確認錄製資料確實落在有效同步與目標場景時段。各組均應檢查 overflow/underflow、丟幀及實際運行時間。
- BS 使用 RF0 TX、RF0 RX 及 RF2 RX，UE 使用 RF0 收發與 BBox Lite；接線、5 GHz 上行 IF 和外部 28 GHz 轉換沿用 1202。BS `alignment: 0` 尚未校正，距離峰不可直接視為絕對距離。BBox Lite 切換逾時 10 ms、settle 3 ms、TX warmup 1 ms，14 ms 預算距 14.993 ms 保護區僅約 0.993 ms 裕量，需實測。
- Ettus 的 N310 吞吐量表列出 2 TX＋2 RX 可達 125 MS/s。這組 BS 的 1 TX＋2 RX 實際串流和 RF 表現仍待實測。參見 [Ettus N300/N310 吞吐量表](https://kb.ettus.com/N300/N310#Data_Throughput_Rates)。
## 01｜一次性功率控制與正式量測

`BS.yaml` 和 `UE.yaml` 的 `power_control.mode` 預設為 `realtime`，沿用原流程。兩端都改成 `one_shot` 後，BS 等待面板指令，內建 PRBS 讓位給一般下行 UDP。兩端錄製器須啟用 `first_payload` 並設定正數 `max_frames`，每輪使用新的 `dataset_id`。

01 預設使用解析感測模型與均勻功率。若要收集實測感測 CSI 並求解各子載波功率，在 BS 將 `optimizer_sensing_csi_source` 設成 `monostatic`，將 `optimizer_power_policy` 設成 `optimized`。CSI 目標筆數沿用 `csi_min_observations`。BS 的 `one_shot_timeout_seconds` 和 `one_shot_upload_timeout_seconds` 分別預設 120 秒與 30 秒。

1. 在 UE PC 啟動 UE，在 BS PC 啟動 BS，等 UE 同步。面板在 BS PC 執行，只連本機 BS。UE ACK、解碼確認與錄製進度透過 RF 上行回 BS，兩台 PC 不需要 IP 互通。1204/01 預設從 BS PC 本機送 UDP 到 50000。面板需 Python 的 Tkinter、PyYAML 和 pyzmq。

   ```bash
   python3 scripts/one_shot_panel.py \
     --bs-config config/1204/01_Equipment_Verify/BS.yaml
   ```

   如需在面板顯示 UE 輸出路徑，可用 `--ue-config` 指向你手上的 UE YAML 副本。UE 量測資料仍寫在 UE PC。

2. 按 **開始收集 CSI**，等面板顯示計畫 ID。正式量測前可重按，CSI 歸零並開始新一輪，舊輪的候選計畫或尚未生效的上傳會被捨棄。已生效的配置會維持到新計畫生效。
3. 按 **上傳控制計畫**，等 UE 回傳 ACK，並成功解碼 BS 用新計畫送出的驗證封包。
4. 按 **開始正式量測**。面板預設送 30 秒 UDP，首筆下行使用者資料觸發錄製。兩端指定幀寫入後會顯示完成。停止 BS／UE，讓錄製器收尾。換場景時以新 Dataset ID 開下一輪。

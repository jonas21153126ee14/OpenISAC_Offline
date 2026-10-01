# RF 感測四組比較

**目前 VMware 轉折比較請使用 [2026-09-29 資料符號實驗](RF_Sensing_Transition_20260929.md)
及 `transition.yaml`：C／D 可選全部 16 種，感測使用 `symbol_offset: 3`。**
實測確認原 `symbol_stride: 20`、offset 0 只取固定同步／整列導頻，不能用於評估
資料星座效益。下列 `experiment.yaml` 與 13 種矩陣保留為原方案記錄；原本軟體鏈路的
導頻取樣結果僅能作診斷。參考模型也不等同於含導頻、控制符號的實際 BS／UE 量測。

實驗入口為 `scripts/rf_sensing_experiment.py`，矩陣定義為
`config/Sensing_Performance_RF/experiment.yaml`。本階段使用 dense RF（Y/X）、
BS 單基地感測與 UE 下行；UL、ARQ、MTI 關閉。MF 與 N310 實測屬後續階段。

| 組別 | 可選星座 ID | 功率 |
|---|---|---|
| A | 1–7 | 均勻 |
| B | 1–7 | 最佳化 |
| C | 1–13，包含論文 A–F APSK | 均勻 |
| D | 1–13，包含論文 A–F APSK | 最佳化 |

Offset ID 14–16 排除。A/C 仍最佳化星座選擇，以固定功率的精確離散動態規劃求解；
B/D 使用既有 RF 最佳化器，並保留可行均勻解作為候選下限。
不宣稱 B/D 已找到全域最佳解。

固定 30.72 MS/s、1024 點 FFT、128 samples CP、100-symbol CPI、symbol stride 20；
平均／峰值配置功率 1／4。最低平均調變率為 4、6 bits/subcarrier。
CPU 配置沿用模板並固定 auto、保留 2 個實體核心；完整鏈路逐點執行，
不在同一主機同時啟動多組 BS/UE。模型工作程序數由 `--workers` 固定。

場景為無目標、delay=8 的靜止目標、delay=8/20 且功率相差 20 dB 的雙目標。
參考輸入 SNR 為 0–30 dB、每 5 dB；各點 10 個種子，每種子分析 100 個完整 CPI。
完整鏈路共有 1680 評估執行，另加 560 無目標校準與 560 無目標驗證，共 2800 次。

## 1. 建置與 RF 參考模型

以下命令在專案根目錄執行；輸出目錄必須尚不存在。
Python 需要 numpy、PyYAML、matplotlib。

```bash
cmake -S . -B build_rf_core -DOPENISAC_OFFLINE_CORE_ONLY=ON -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build_rf_core --target SensingExperimentPlan SensingExperimentUnit
ctest --test-dir build_rf_core -R SensingExperimentUnit --output-on-failure
python -m unittest discover -s tests -p test_rf_sensing_experiment.py
python scripts/rf_sensing_experiment.py prepare --planner build_rf_core/SensingExperimentPlan --output results/rf/prepared
python scripts/rf_sensing_experiment.py model --prepared results/rf/prepared --output results/rf/model --workers 4
```

Windows 的 planner 路徑使用實際產生的 `.exe`。`prepare` 從正式 C++ 星座幾何及
最佳化器產生八個凍結配置，保存共同 CSI、輸入、程式快照與 SHA-256。
共同 CSI 是理想雙 tap 模型；通訊 BER 約束在此模型中刻意設為非限制條件，
不能據此宣稱真實通訊可行。

`model` 是 OFDM IQ 參考模型，對每 CPI 有效符號能量正規化為 1，以共同單位功率
QPSK 基準設定雜訊。各組共用通道、雜訊功率與隨機雜訊；不同種子獨立。
同一雜訊 realization 會縮放重用於各 SNR／場景，不能將這些點當成獨立樣本。
模型不含 CP、同步、排程、LDPC、錄製或硬體效應；goodput/PER 為 null。

輸出：`experiment.json`、`measurements.json/csv`、`detectors.json`、
`summary.json`、`rf_comparison.png`。最佳化器預測保留在 plan JSON；IQ 量測在
measurements。全數 Pd=1 或 RMSE=0 時標示飽和，不能宣稱測距／偵測已改善。

## 2. Linux 完整軟體鏈路

需要從目前來源建置完成的 BS、UE、ChannelSimulator。實際發射 IQ 的 RMS 固定為
0.05（平均數位功率 0.0025）；計算包含 CP／控制符號，並同步補償感測 TX 參考。
此值是數位功率，尚非天線端瓦特。若會削波則拒絕執行。

產生器將 UE `equalizer_mag_floor` 固定為 `1e-12`，避免原硬體模板的 `1e-6`
高於此實驗通道功率、壓縮 APSK／QAM 星座。一般掃描僅保留必要的感測 CSI、
功率 metadata 與外部封包真值；QPSK 校準另保存 BS raw IQ。Linux 單點驗證見
[2026-09-29 報告](RF_Sensing_Validation_20260929.md)。

先產生並執行共同 QPSK 校準：

```bash
python scripts/rf_sensing_experiment.py prepare-calibration --prepared results/rf/prepared --output results/rf/qpsk
python scripts/rf_sensing_experiment.py run-live --directory results/rf/qpsk --build build
python scripts/rf_sensing_experiment.py calibrate-tx results/rf/qpsk/recordings --output results/rf/qpsk_tx.json
```

`calibrate-tx` 僅讀取完整 QPSK TX raw IQ，記錄實際功率、樣本數與檔案雜湊。
後續設定採這一份校準，使用 −40 dB 共同通道基準求得固定雜訊功率；
關閉逐區塊 SNR 自動縮放，不隨 A–D 改變雜訊。

先建立可檢視的執行清單，不啟動 radio：

```bash
python scripts/rf_sensing_experiment.py live-matrix --prepared results/rf/prepared --calibration results/rf/qpsk_tx.json --output results/rf/index
```

再執行凍結配置矩陣；各種子的 A–D 起始順序輪替：

```bash
python scripts/rf_sensing_experiment.py live-matrix --prepared results/rf/prepared --calibration results/rf/qpsk_tx.json --output results/rf/frozen --build build --execute
```

每次執行使用獨立目錄，保存 YAML、binary SHA-256、logs、events、recorder stats、
byte-exact sequence/CRC 流量真值、pre-MTI CSI、`rf_profiles.npy` 與 `rf_live_audit.json`。
原始錄製檔案量大，完整矩陣前應先以單點確認儲存與 CPU 負載：

```bash
python scripts/rf_sensing_experiment.py materialize --prepared results/rf/prepared --calibration results/rf/qpsk_tx.json --output results/rf/pilot --group A --rate 4 --snr 20 --scene single --seed 0
python scripts/rf_sensing_experiment.py run-live --directory results/rf/pilot --build build
```

凍結矩陣完成後，使用新的輸出目錄並加 `--dynamic` 測試公告模式。
動態階段使用執行當下 CSI；與共用 CSI 的凍結比較分開報告。
BS／UE 必須記錄配置生效事件，並維持 no-ACK 下行拓樸。

中斷後可分析已有資料；缺失的點會令報告 `complete=false`：

```bash
python scripts/rf_sensing_experiment.py summarize-live results/rf/frozen --output results/rf/reanalysis
```

## 3. 指標與有效性

- 無目標校準種子為 10000–10009，驗證為 20000–20009，評估為 0–9。
  在 CP 內的 range cells 1–127，以獨立校準資料的功率分位數設定 per-cell Pfa=0.001。
  驗證以種子為單位，同時 bootstrap 校準門檻與獨立驗證資料；95% CI 必須涵蓋目標 Pfa。
  這是經驗門檻偵測器，不等同 CA-CFAR；per-cell Pfa 也不是每張圖的誤警率。
- 對靜止場景作 100-symbol 零 Doppler 相干平均、Hamming range window 與 IFFT。
  在每個已知目標附近 ±2 bins 配對峰值，報告各目標 Pd、漏檢數與條件式 RMSE。
  RMSE 排除漏檢，因此必須與漏檢率同讀；整數延遲與 bin 量化可能產生 RMSE=0。
- 模型輸出 SNR 以已知乾淨 target-bin 功率／雜訊功率計算。完整鏈路以獨立無目標錄製
  估算背景，從 target-bin 觀測功率扣除背景；非正估計不輸出有限 SNR。
  兩種估計方式明確標示，不混為硬體真值。
- B−A、C−A、D−A、D−B、D−C 使用共同有效種子的配對差異與 95% bootstrap CI；
  不把 CPI／subcarrier 當成獨立實驗。每份差異列出有效種子數；CI 為逐比較區間，
  未作多重比較校正。SNR／Pd 增加為改善，RMSE／漏檢率減少為改善。
- 通訊 goodput/PER 直接取實際送出與收到的 byte-exact payload。最低調變率只是配置約束。
  低 SNR 解碼失敗是 PER 觀測；掉幀、重置、程序失敗、錄製遺失、CPI 不完整、
  實際功率不符、星座／功率向量未生效或動態公告失敗則整次實驗無效。
  無效資料與未通過誤警率驗證的條件不納入有效配對。

## 4. 相容預設與後續

新增選項均可省略，既有設定行為保留：

```yaml
power_control:
  optimizer_allowed_constellations: [QPSK, 16QAM, 64QAM, 256QAM, 8APSK, 16APSK, 32APSK]
  optimizer_power_policy: uniform # optimized 為預設
  experiment_tx_rms: 0.05         # 預設 0：保留既有 backoff
  sensing_mode: RF               # 凍結 allocation 的模式 metadata
simulation:
  noise_seed: 0                   # 省略保留原種子 0xC0FFEE
sensing:
  mti_enabled: false              # 預設 true
```

省略允許清單表示既有完整 catalog；明確空清單、未知名稱、重複 ID 會被拒絕。
星座名稱以 `SensingExperimentPlan --catalog` 的正式輸出為準；矩陣產生器直接使用它。

RF 軟體鏈路完成後才能選 N310 代表條件交錯重測。硬體平均發射功率與目標實際距離
需另行量測。之後加入 MF 接收器及對應最佳化，沿用矩陣並增加旁瓣指標。

# RF 感測效能比較

本實驗比較 BS 單基地感測與 UE 下行通訊，UL／ACK／ARQ 關閉。先凍結配置、關閉 MTI；每次量測保存完整 CPI、實際配置、功率與 byte-exact 封包真值。

## 比較條件

| 項目 | Q 傳統基準 | D2 最佳化 |
|---|---|---|
| 最低平均調變率 | 2 bits/subcarrier | 2 bits/subcarrier |
| 可選資料星座 | QPSK | 全部 16 種 |
| 凍結解 | 全部 QPSK | 由共同校準後的 RF／BER 模型求解 |
| 功率係數 | 全部 1 | 資料子載波最佳化、pilot 固定 1；平均 1 |

本輪 VMware 使用 `compare_qd_vmware.py` 重新求解，不載入舊 D2 向量。共同 BER 模型限制為 1e-4；以實錄 TX IQ 的 unitary FFT 校準資料符號能量，再換算共同下行雜訊尺度。目標函數為 `sum_data(w² ν/p) + sum_pilot(w²)`，其中 `w` 是實際離線 RF 接收端的 Hamming 視窗；這是接收視窗延伸，不能直接稱作論文無視窗 RF 公式。固定 pilot 不參與配置，D 必須不劣於可行的 Q 預測值。最佳化器預測與量測結果分開報告。

下方硬體產生器與 `scripts/experiments/rf_sensing/D_r2.json` 仍保留原有的合成 sensing-CSI 加權、通訊限制近似關閉之設定（功率 0.906811～1.108325），僅供既有流程初測，**不是本輪公平比較配置**。N310 正式比較須先校準當地通訊 CSI／雜訊後另求解，不能直接把 VMware 校準或舊向量當作實測條件。

共同條件：61.44 MS/s、FFT 1024、CP 128、100 個感測符號／CPI、stride 20、offset 3、數位 TX RMS 0.05、平均／峰值功率限制 1／4，以及相同 CPU 配置、RF gain、目標位置與通訊負載。auto affinity 保留兩個實體核心。

61.44 MHz 的名義距離解析度約 2.44 m；零補點只縮小格點間距。5 m 走廊須先確認角反射器回波可與洩漏辨別。沒有功率儀時只能聲明相同數位平均功率與 RF gain，不能聲明天線端功率已校準。

## 產生兩組設定

在專案根目錄執行。先把實際設備位址、時鐘與 UE port 填入兩份基礎設定；若已有現場可用 YAML，優先使用它們。

```bash
cp config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml build/BS.base.yaml
cp config/UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml build/UE.base.yaml
```

下列 gain 與 alignment 85 僅為初測起點，尚未現場校準；兩組共用同一組值。重跑須換新的 block 名稱。

```bash
export RF_BLOCK=QD2_check01
for RF_GROUP in Q D; do
  python3 -B scripts/prepare_rf_sensing_run.py \
    --bs-base build/BS.base.yaml --ue-base build/UE.base.yaml \
    --output "build/data/${RF_BLOCK}_${RF_GROUP}" \
    --run-id "${RF_BLOCK}_${RF_GROUP}" --group "$RF_GROUP" --rate 2 \
    --stage bringup --sample-rate 61440000 --cpis 8 --diagnostic-iq \
    --tx-gain 0 --bs-rx-gain 10 --ue-rx-gain 10 --alignment 85
done
```

工具建立 `BS.yaml`、`UE.yaml`、`run_sheet.json`，並拒絕覆蓋既有目錄。兩組都載入明確配置，`power_control.enabled=true`；錄製時 optimizer、dynamic 與 announcement 關閉。兩個 minimum-rate 欄位均為 2，不能載入舊 D6 向量再改標籤。

把同一組的完整 run 目錄複製到另一台主機。BS／UE 須使用相同組別、plan ID 與向量。兩端均從該 run 目錄啟動程式，並設定 `OPENISAC_ASSET_DIR` 指向專案根目錄。UDP 收集與送出順序見 [操作手冊](Power_Control/Manual_Power_Control_Simulation_zh-TW.md#硬體啟動與通訊真值)。

## 正式量測

1. 先以 Q 探索共同 TX gain，找出偵測率開始下降的區間；選擇規則不使用 D 的評估結果。
2. 固定目標位置、天線、gain、alignment、ROI、偵測與配對規則；椅子固定，空場只取走角反射器。
3. 每組獨立空場校準、空場驗證、有目標評估各 10 段，每段 100 CPI，共 60 次／6000 CPI。奇數區塊 Q→D，偶數 D→Q。
4. 正式 run 用新 ID；`--cpis 100`，移除 `--diagnostic-iq`。目標評估用 `--stage evaluation --distance-m 實測距離`；空場用 `calibration`／`validation`，不填目標距離。
5. 有效配對不足時標為初測。掉幀、reset、queue loss、配置未生效列為失敗，補錄整個配對並保留原因。

100 CPI 在同一段內可能相關；硬體分段不是獨立隨機種子。按時間區塊計算 D−Q 的差異與 95% CI。RMSE 必須同時附漏檢率；未偵測的目標不能當成零誤差。

## 指標與驗收

- 每 cell 目標 Pfa=0.001，使用獨立空場定門檻與驗證；1000 CPI 只有約一次期望誤警，可能不足以精確驗證這個機率。
- 走廊空場包含相干洩漏與雜波，目標窗／空場功率比不可直接當純 SNR。只有經驗證的訊號／噪聲分離才報 RF 輸出 SNR。
- 量測 Pd、漏檢、條件測距 RMSE、byte-exact PER 與 goodput。調變率不是實際吞吐；輕負載都能交付也不代表容量相同。
- 核對實際 TX RMS、取樣率、pre-MTI channel、完整 CPI、generation、配置向量、BS／UE 日誌及 recorder statistics。
- 使用 `scripts/check_recording.py` 檢查 Dataset。數位功率檢查使用 `scripts/analyze_power_control_safety.py` 的 `--downlink-only`；預設模式仍要求雙向 TX。現有 CFAR 與圖形僅作診斷，沒有自動完成本實驗的固定 Pfa 硬體驗證。

初測以 `--diagnostic-iq` 保存 TX IQ，才能執行以下檢查；正式精簡錄製未保存 TX IQ 時無法事後量測 RMS／PAPR。從專案根目錄執行，將路徑換成實際 run：

```bash
python3 scripts/analyze_power_control_safety.py build/data/QD2_check01_Q/recordings \
  --output build/data/QD2_check01_Q/analysis/power \
  --downlink-only --maximum-plan-average-power 1 --maximum-plan-peak-power 4
```

對 D 組執行同一檢查；另核對報告的實測 TX RMS 接近共同設定 0.05。`compliant=true` 只代表通過所設定的上限，不代表 Q／D 的 RMS 已相等。

Q／D2 預設不保存通訊 grid／bits／LLR，`--diagnostic-iq` 也只增加原始 IQ。通訊驗收使用送收封包 JSON 的 byte-exact PER／goodput；不要直接套用要求 grid／bits 的通用 BER／SER 分析器或 `experiment_20260922.py analyze`，否則會報 `matched_zero`、`required_metric_unavailable`。感測可單獨執行 `scripts/analyze_sensing_recording.py`。若關閉即時感測後端，離線分析的 `runtime_rd_missing` 表示沒有即時 RD 可供對照，不影響由完整 channel 重算離線 RD。

本地配置與工具驗證不等於 N310 驗收；RF／同步排錯見 [硬體操作](Implenment_Guide.md)。

## VMware 實作故障演練

在沒有其他 BS／UE／ChannelSimulator 執行的 Ubuntu 中，使用新目錄：

```bash
python3 scripts/rehearse_hardware_faults.py --build build \
  --output build/data/hardware_faults_001
```

工具只啟動模擬 backend，涵蓋低 SNR、獨立時鐘漂移、CP 內外多路徑、感測 alignment 錯誤、強洩漏、BS 單核心壓力及錯誤配置。固定配置須核對兩端的實際星座／功率向量，plan ID 相同仍不足以保證一致；preflight 也會攔下不可用的錄製路徑。

`summary.json` 分開記錄封包、CPI、配置向量、range peak 與錯誤日誌。`transport_and_capture_ok` 不代表測距正確；`rehearsal_checks_pass` 只表示基準、預期攔阻及測試執行完整。這是單種子的故障演練，注入參數不是 N310 規格，不能作為 Q／D 改善或固定誤警率偵測效能的結論。模擬不包含真實 PA／ADC 飽和、USRP Ethernet／UHD 串流與 RF 校準誤差。

## VMware Q／D2 配對比較

使用 [compare_qd_vmware.py](../scripts/compare_qd_vmware.py) 先找弱目標轉折，再執行正式比較；與其他模擬工作分開執行：

```bash
python3 scripts/compare_qd_vmware.py scout --build build --output build/data/qd_comparison_001
python3 scripts/compare_qd_vmware.py compare --build build --output build/data/qd_comparison_001
```

預設共同最低 2 bits/subcarrier、61.44 MS/s、每 CPI 100 symbols、每點 10 個種子各 100 CPI；Q／D 交錯，UL／MTI／動態更新關閉。探測、無目標校準、無目標驗證、目標比較使用互不重疊的種子。每對使用相同封包內容、通道、雜訊功率與種子，並核對實際 TX 功率、配置向量、連續 CPI 與錯誤事件。

感測參考 SNR 由實錄 QPSK TX 平均功率及 −40 dB 路徑定義，掃描預設 −30／−25／−20 dB；下行參考 SNR 獨立固定為 **15 dB**，兩組一致。舊 10 dB 不滿足 QPSK 的 BER 1e-4 模型限制，因此不能用作此共同可行基準。非空的零增益 bistatic 路徑避免模擬器自動沿用感測目標作為下行多徑。這些是模擬條件，不是走廊距離或 N310 規格。

`fair_plans.json` 保存全部配置、BER 最低功率與模型預測；`plan_validation.json` 保存 Q／D 的實際 TX IQ 檢查。對實錄 digital_scale 換算出的 unitary FFT 單位配置能量保留 5% 下界裕度，重新錄製兩組驗證。資料 RE 必須符合配置功率；pilot 與封包 marker／mini-header 保持固定單位功率，驗證器分別辨識，並報告控制 RE 比例及實際反能量成本。最佳化模型包含固定 pilot，但未最佳化偶發控制標頭及逐 frame 正規化；因此理論 SNR 增益仍是模型預測，不是完整波形量測值。

正式種子預設 501～510，與前次試驗分離；目前原始 IQ 振幅驗證器只支援最終選為 QPSK 的配置，若最佳化選到其他星座會明確停止，不會靜默換回 QPSK。BER 限制是理想 CSI／AWGN 模型，實際通訊仍另報 byte-exact PER／goodput。

`report.json` 保存每個種子的量測、D−Q 配對 95% CI、失敗紀錄及獨立誤警驗證。Pfa=0.001 為每個 range cell；Pd 使用真值周圍 ±2 bins 的門檻判定，RMSE 只計算偵測成功者，必須連同漏檢率閱讀。`fixed_pfa_comparison_eligible` 為 false 時不能宣稱固定 Pfa 的改善，也不能依驗證資料重調門檻。goodput 是固定送入負載下的結果，不是通道容量。若 D 仍選用全 QPSK，只能將差異歸於功率配置，不能證明星座擴充有效。

## 保留的四組模擬工具

若研究要拆解星座與功率的個別貢獻，原四組模擬工具仍可使用。預設規格改由程式產生，不再依賴額外 config YAML：

```bash
python3 scripts/rf_sensing_experiment.py prepare \
  --planner build/SensingExperimentPlan --preset transition \
  --output build/data/rf_prepared_001
```

`--preset standard` 為原始掃描；`transition` 為資料符號的轉折掃描。自訂規格仍可用 `--spec /path/to/spec.yaml`。這些 4／6 bits 四組資料不能當成上述 Q／D2 的量測結果。

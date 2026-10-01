# N310 QPSK 與 D2 軟體設定

版本 1.2，2026-10-01。兩組最低調變率都為 2 bits/subcarrier；D2 已重新求解，不能使用舊 D6 向量。BS 單基地感測＋UE 下行，UL 關閉。以下啟動指令在已安裝 UHD、完成專案建置的 Linux 主機執行。

## 本次兩組設定

| 項目 | Q 傳統基準 | D2 最佳化 |
|---|---|---|
| `--group` | `Q` | `D` |
| `--rate` | `2` | `2` |
| 可選資料星座 | 只用 QPSK | 全部 16 種 |
| 本次實際選中星座 | 全部 QPSK | 全部 QPSK |
| 實際平均調變率 | 2 | 2 |
| 功率係數 | 全部 1 | 0.906811～1.108325，平均 1 |
| 凍結資料 | 產生器建立 | `plans/D_r2.json` |

D2 使用既有共同合成 CSI 重新求解，並非走廊實測 CSI。此次差異是功率配置；不能把結果解讀為新型星座增益。實際感測改善與 goodput／PER 尚未量測。

兩組共同設定如下，`prepare_run.py` 會產生完整 YAML，無須手填 1024 個功率值。

| YAML 設定 | 共同值 |
|---|---|
| `radio.radio_backend` | `uhd` |
| `rf_sampling.sample_rate`、`bandwidth` | `61440000` |
| N310 `master_clock_rate` | `122.88e6` |
| `ofdm_frame.fft_size`、`cp_length` | `1024`、`128` |
| `ofdm_frame.sensing_symbol_num` | `100` |
| `sensing.symbol_stride`、`symbol_offset` | `20`、`3` |
| `sensing.mti_enabled` | `false` |
| `power_control.minimum_average_rate` | `2` |
| `power_control.optimizer_minimum_average_rate` | `2` |
| `power_control.average_power`、`peak_power` | `1`、`4` |
| `power_control.experiment_tx_rms` | `0.05` |
| `power_control.enabled` | `true` |
| `power_control.optimizer_enabled` | `false` |
| `power_control.dynamic_enabled`、`dynamic_announcement_only` | `false` |
| `uplink.enabled`、兩端 ARQ | `false` |
| `cpu_cores.affinity_mode`、`reserved_physical_cores` | `auto`、`2` |

`enabled=true` 表示載入指定星座與功率向量，不表示正在即時最佳化。D2 的最佳化發生在產生凍結配置時；錄製過程兩端都不能自行換配置。兩組的 CPU／GPU 後端、編碼、中心頻率與同步設定沿用同一對基礎 YAML。

## 準備兩端基礎設定

每台主機設定自己的路徑；`RF_BUILD` 填目前已驗證的執行檔目錄。附件解壓到其他位置時調整 `RF_BUNDLE`。

```bash
export RF_REPO=/absolute/path/OpenISAC_Offline_Power_Control
export RF_BUILD=/absolute/path/qualified_build
export RF_BUNDLE="$RF_REPO/docs/experiments/n310_rf_20261002"
export RF_DAY="$HOME/n310_rf_qd2_20261002"
mkdir -p "$RF_DAY/base"
python3 -c 'import yaml'
```

把目前可用的 BS／UE 硬體設定分別存成 `$RF_DAY/base/BS.yaml` 與 `UE.yaml`。兩端設備位址、clock/time、UE RX port 與運算後端必須是現場正確值；準備器會保留它們。兩份 YAML 都放到同一台準備主機，完成產生後再複製給另一台。

`settings/Q/`、`settings/D/` 另附以專案 announcement 範本產生的 8 CPI 初測 YAML，可供逐項核對；它們不是已校準的正式設定。內含範例裝置 IP、BS TX gain 0、BS／UE RX gain 10、alignment 85；需核對實際設備與校準結果。範本保留原有 CUDA 後端，不代表所有主機都能直接使用。

## 一次產生兩組初測設定

以下 gain 與 alignment 僅為初測起點。有現場已驗證值時，兩組共同替換。輸出目錄必須不存在；補測請換新的 `RF_BLOCK`。

```bash
export RF_BLOCK=QD2_check01
export RF_TX_GAIN=0
export RF_BS_RX_GAIN=10
export RF_UE_RX_GAIN=10
export RF_ALIGNMENT=85

for RF_GROUP in Q D; do
  RF_RUN_ID="${RF_BLOCK}_${RF_GROUP}"
  python3 -B "$RF_BUNDLE/tools/prepare_run.py" \
    --bs-base "$RF_DAY/base/BS.yaml" \
    --ue-base "$RF_DAY/base/UE.yaml" \
    --output "$RF_DAY/$RF_RUN_ID" --run-id "$RF_RUN_ID" \
    --group "$RF_GROUP" --rate 2 --stage bringup \
    --sample-rate 61440000 --cpis 8 --diagnostic-iq \
    --tx-gain "$RF_TX_GAIN" --bs-rx-gain "$RF_BS_RX_GAIN" \
    --ue-rx-gain "$RF_UE_RX_GAIN" --alignment "$RF_ALIGNMENT"
done
```

每組都會得到 `BS.yaml`、`UE.yaml` 與 `run_sheet.json`。把整個 run 目錄複製到另一台主機；兩台都使用同一組的同一對 YAML。Q 的 BS 不能搭配 D 的 UE。準備器只接受最低率 2，會拒絕舊 `--rate 4/6`。

## 啟動一組量測

先測 Q，再測 D。每個終端都要先設定上述路徑及下列共同變數；測 D 時將 run ID 改成 `QD2_check01_D`。每組停止後才啟動下一組。

```bash
export RF_RUN_ID=QD2_check01_Q
export RF_RUN="$RF_DAY/$RF_RUN_ID"
export OPENISAC_ASSET_DIR="$RF_REPO"
export OPENISAC_CPU_AFFINITY=auto
export OMP_NUM_THREADS=1
```

依序使用四個終端：

1. UE 主機先開 UDP 真值收集器：

```bash
python3 -B "$RF_REPO/scripts/experiment_20260922.py" receive \
  --host 127.0.0.1 --port 50001 --seconds 300 \
  --output "$RF_RUN/received.json"
```

2. UE 主機啟動 UE：

```bash
cd "$RF_RUN"
set -o pipefail
"$RF_BUILD/UE" 2>&1 | tee ue.log
```

3. BS 主機啟動 BS：

```bash
cd "$RF_RUN"
set -o pipefail
"$RF_BUILD/BS" 2>&1 | tee bs.log
```

4. 同步及串流穩定後，BS 主機送出共同負載：

```bash
python3 -B "$RF_REPO/scripts/experiment_20260922.py" send \
  --host 127.0.0.1 --port 50000 \
  --run "$RF_RUN_ID" --count 1500 --interval 0.01 \
  --output "$RF_RUN/sent.json"
```

錄製由第一個 payload 觸發。達到 8 CPI 只會讓錄製滿額，不保證 BS／UE 程式自動結束；確認 recorder 完成後正常停止。收集器正常結束後才比較 JSON。不要將 `Sync found` 或收到任意 UDP 當成驗收通過。

## 檢查與正式量測

先核對 `run_sheet.json` 中共同最低率 2、實際率 2、D2 plan hash；再核對啟動紀錄／metadata 的實際配置、TX RMS、actual sample rate、完整 CPI，以及 underflow、overflow、reset、blank frame、queue drop。檢查同一組 BS／UE 的 plan ID 一致。

把同一 run 的 `received.json` 放到分析主機的 run 目錄：

```bash
python3 -B "$RF_REPO/scripts/experiment_20260922.py" compare \
  --sent "$RF_RUN/sent.json" --received "$RF_RUN/received.json" \
  --output "$RF_RUN/payload_truth.json"
```

正式有目標量測使用新 run ID，例如 `QD2_E01_Q`／`QD2_E01_D`；產生器改為 `--stage evaluation --cpis 100 --distance-m 實測距離`，移除 `--diagnostic-iq`，並帶入共同校準後的 gain 與 alignment。空場用 `--stage calibration` 或 `validation`，不填目標距離。完整空場／配對規則見主手冊第 13～20 節。

本次本地驗證包含原生 D2 重新求解、兩端 YAML 靜態檢查與工具測試；N310 尚未啟動，感測與通訊改善尚未驗證。

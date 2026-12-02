# Monostatic RF／MF 測試

兩組皆為 **Monostatic、`uplink.enabled: false`**，使用感測 CSI 選擇星座圖與功率，不施加通訊 BER 約束。UE 僅接收下行與配置公告，不回傳 ACK；保留目前非 standalone 的 BS／UE 架構。

| 組別 | BS／UE 設定 | 感測接收器／求解目標 |
| --- | --- | --- |
| RF | [BS.yaml](RF/BS.yaml)、[UE.yaml](RF/UE.yaml) | Reciprocal Filter |
| MF | [BS.yaml](MF/BS.yaml)、[UE.yaml](MF/UE.yaml) | Matched Filter |

BS `power_control.optimizer_sensing_mode: auto` 會跟隨 `sensing.receiver`，同步切換接收器及求解目標。這與通訊等化器 MMSE 無關；UE 的 bistatic sensing 保持關閉。

## 使用方式

兩端選擇相同組別，將該組兩個 YAML 複製到各自的新執行目錄。程式固定從工作目錄讀取 `BS.yaml`／`UE.yaml`，沒有 YAML 路徑命令列參數。

```bash
PROJECT=/mnt/hgfs/SDR/OpenISAC_Different_Ver/OpenISAC_Offline_Power_Control
BIN=/home/jasmine/workarea/csi_sources_20261028/build
MODE=RF  # 或 MF
RUN="$HOME/openisac_runs/monostatic_${MODE}_001"
mkdir -p "$RUN"
cp "$PROJECT/config/RFMFTest/$MODE/BS.yaml" "$RUN/BS.yaml"
cp "$PROJECT/config/RFMFTest/$MODE/UE.yaml" "$RUN/UE.yaml"
cd "$RUN"
export OPENISAC_ASSET_DIR="$PROJECT"
```

依實際環境修改路徑與 N310 IP。先在 UE PC 執行 `"$BIN/UE"`，再在 BS PC 執行 `"$BIN/BS"`。BS PC 另開終端送測試資料：

```bash
PROJECT=/mnt/hgfs/SDR/OpenISAC_Different_Ver/OpenISAC_Offline_Power_Control
python3 "$PROJECT/scripts/udp_sender.py" --host 127.0.0.1 --port 50000 --duration 30 --interval 0.08
```

## 保留的共同條件

- 30.72 MS/s、3.5 GHz、FFT 1024、CP 128、100 symbols/frame；BS TX channel 0、感測 RX channel 0／RX2。
- 原感測 `alignment: 67`、TX gain 0、RX gain 40，以及 `internal/internal` 時鐘；這些沿用值仍須符合實際接線與校正。
- 平均功率 1、峰值功率 4、最低平均速率 4、求解時間預算 200 ms；Uplink 關閉時 YAML 的 BER threshold 與通訊 CSI source 欄位不啟用通訊約束。
- BS `optimizer_monostatic_only: true`、`optimizer_standalone_monostatic: false`；兩端 `dynamic_announcement_only: true`。
- RF／MF 兩組除了 `sensing.receiver`、錄製目錄與 dataset ID 外，設定一致。實驗比較也須維持相同通道、雜訊、功率、增益及觀測條件。

錄製結果分別位於 `data/monostatic_rf/`、`data/monostatic_mf/`，預設 `first_payload` 開始、最多 1000 frames。每次使用新的執行目錄或 dataset ID。以 BS `power_control_plan_tx_active` 與 UE `power_control_plan_activated_ue` 核對配置；此模式不應等待 UE ACK，也不能用模型感測指標直接宣稱實測 BER 或偵測改善。

需要上行回饋時，使用 [UplinkTest 手冊](../UplinkTest/README.md) 與完整配對設定；那組將 BS 感測 RX 改到 channel 1，不能只修改 `enabled` 而沿用本組接線。

驗證紀錄（2026-10-28）：兩組共四份 YAML 已在 VMware 通過正式 C++ 設定載入與初始化設定檢查，RF／MF 與求解模式一致、通訊 BER 約束關閉。此次未啟動 USRP。

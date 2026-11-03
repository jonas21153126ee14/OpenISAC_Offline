# 開啟 Uplink 測試

這裡提供兩組 N310 實機設定；每組包含同名的 `BS.yaml`、`UE.yaml`，兩端必須使用同一組。基本參數沿用目前硬體範本：30.72 MS/s、3.5 GHz、FFT 1024、CP 128、100 symbols/frame。

## 1. 選擇通訊 CSI

| 設定目錄 | BS 用於求解的 CSI |
| --- | --- |
| [uplink_reciprocity](uplink_reciprocity/BS.yaml) | Monostatic CSI + BS 估計的上行 CSI，依互易性推估下行 |
| [downlink_feedback](downlink_feedback/BS.yaml) | Monostatic CSI + UE 經 Uplink 回傳的下行通道功率與雜訊估計 |

兩組皆開啟 Uplink、使用 MF 感測、由 BS 背景求解星座圖與功率，UE 接收配置並回覆 ACK。切換來源時，替換兩端整組 YAML 並重新啟動；CSI 缺失、過期或識別不符時維持原配置，不改用另一來源。

`uplink_reciprocity` 的下行推估仍依賴通道互易性與收發鏈校正；通訊雜訊 `0.0094`、通道正規化屬目前模型設定。求解器的 BER 門檻是模型約束，不能當作實測 BER。

## 2. 接線與必要設定

| 節點／用途 | UHD channel | 備註 |
| --- | --- | --- |
| BS 下行 TX | 0 | 與上行接收使用同一通道索引 |
| BS 上行 RX | 0 | 使用裝置預設 RX antenna，啟動前確認實際端口 |
| BS 單站感測 RX | **1** | 明確指定 **RX2**；不可與上行 RX 共用 channel 0 |
| UE 下行 RX／上行 TX | 0／0 | 下行 RX 使用裝置預設 RX antenna |

- BS 的感測 RX 改為 channel 1，以避免兩個 RX streamer 爭用同一通道。請把感測接收接到對應 RX2；`sensing.rx_channels[0].alignment: 0` 是待校正初值，不能沿用原 channel 0 的 67 samples 校正值。
- `optimizer_monostatic_channel: 0` 指「第 0 個感測輸入」，其實體 UHD channel 在本組為 **1**。
- 程式沒有 `uplink.rx_antenna` 設定；不要以為感測的 `rx_antenna: RX2` 同時控制上行接收端口。
- `usrp_device.device_args` 的 `192.168.20.2` 是範本位址；兩端同址僅適用於兩台 PC 的獨立網段。依實際設備修改位址。
- `internal/internal` 時鐘與 UE 軟體追蹤沿用原範本。若實驗使用共用 10 MHz／PPS，請依實際接線修改兩端時鐘設定。
- BS `bs_dl_ul_timing_diff: 63`、UE `ue_timing_advance: 63` 是程式預設起點，需實機確認；TX gain 0、RX gain 40 也不是功率校正結果。

## 3. 啟動

`BS` 固定讀取**目前工作目錄的 `BS.yaml`**；`UE` 固定讀取 **`UE.yaml`**，不是以命令列傳入 YAML 路徑。下列以既有 VMware 路徑示範；兩台實驗 PC 請改成各自專案與執行檔位置。

先在兩端各自準備相同模式的執行目錄（每次使用新的 run 名稱）：

```bash
PROJECT=/mnt/hgfs/SDR/OpenISAC_Different_Ver/OpenISAC_Offline_Power_Control
BIN=/home/jasmine/workarea/csi_sources_20261028/build
MODE=downlink_feedback  # 或 uplink_reciprocity
RUN="$HOME/openisac_runs/${MODE}_001"
mkdir -p "$RUN"
cp "$PROJECT/config/UplinkTest/$MODE/BS.yaml" "$RUN/BS.yaml"
cp "$PROJECT/config/UplinkTest/$MODE/UE.yaml" "$RUN/UE.yaml"
cd "$RUN"
export OPENISAC_ASSET_DIR="$PROJECT"
```

確認執行目錄內的設備位址、通道與校正值後，先在 UE PC 執行：

```bash
"$BIN/UE"
```

再在 BS PC 的對應執行目錄執行：

```bash
"$BIN/BS"
```

BS PC 另開終端送下行測試資料，以觀察配置套用及觸發 `first_payload` 錄製：

```bash
PROJECT=/mnt/hgfs/SDR/OpenISAC_Different_Ver/OpenISAC_Offline_Power_Control
python3 "$PROJECT/scripts/udp_sender.py" --host 127.0.0.1 --port 50000 --duration 30 --interval 0.08
```

UE 同步後會自動發送上行閒置波形、控制 ACK，以及所選模式需要的 CSI 回報；不必另送上行 UDP 才能建立控制回饋。若要測試上行使用者資料，輸入端為 UE UDP 50002，BS 解碼輸出為 `127.0.0.1:50003`。這些是 UHD 設定，啟動時不需要 ChannelSimulator。

## 4. 確認是否生效

錄製資料位於執行目錄下的 `data/uplink_<來源>/<dataset_id>/`，查看兩端 `events.jsonl`：

| 檢查階段 | 事件 |
| --- | --- |
| 上行互易 CSI 到達 BS | `communication_csi_received_bs` |
| 下行回報入列／到達 BS | UE `communication_csi_feedback_enqueued_ue`、BS `communication_csi_feedback_received_bs` |
| 配置確認 | `power_control_plan_acknowledged` |
| 實際套用 | BS `power_control_plan_tx_active`、UE `power_control_plan_activated_ue`，核對相同 plan ID |
| 配置保留原因 | `communication_csi_held` 的原因欄位 |

只有 `Sync found` 或收到 CSI，不代表新配置已生效。資料集預設最多錄製 1000 frames；重複實驗請使用新執行目錄，或修改兩端 `offline_recorder.dataset_id`，避免撞到既有資料集。

## 5. 已設好的控制參數

| 項目 | 設定 |
| --- | --- |
| 上行時槽 | TDD，0-based symbols 90–99；90 為 guard，91–99 為 UL |
| CSI 來源 | 兩端 `power_control.optimizer_communication_csi_source` 相同 |
| CSI 回報間隔／分組 | 128 frames／16 subcarriers，FFT 1024 時回報內容 344 bytes（不含外層封包與編碼） |
| 通訊 CSI 年齡上限 | 512 frames，另受 2000 ms 時間限制 |
| 感測／通訊 CSI 配對差距 | 最多 128 frames |
| 求解 | BS 背景執行，更新間隔 128 frames，設定時間預算 200 ms |
| 發射尺度 | `experiment_tx_rms: 0.0`，符合目前 downlink_feedback 的要求 |

以上是控制設定，不是實測耗時或硬體即時性保證。若要關閉 Uplink，使用 [RFMFTest](../RFMFTest/README.md) 的成對設定；該組感測 RX 回到 channel 0，接線也須對應調整。

驗證紀錄（2026-10-28）：兩組共四份 YAML 已在 VMware 通過正式 C++ 設定載入與初始化設定檢查，兩端波形識別一致、通訊 BER 約束開啟。此次未啟動 USRP，接線與時序仍須實機驗證。

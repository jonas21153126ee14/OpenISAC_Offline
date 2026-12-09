# 1209 功率控制驗證與實測

| 配置 | 模式 | 用途 |
| --- | --- | --- |
| `01_One_Shot_Verify` | `one_shot` | 驗證 CSI、UE ACK、計畫套用與錄製。 |
| `02_One_Shot_Measure` | `one_shot` | 通過 01 後做正式實測。 |
| `03_Realtime_Verify` | `realtime` | 驗證 BS 自動求解、公告與功率計畫切換。 |
| `04_Realtime_Measure` | `realtime` | 通過 03 後做正式實測，錄製從各資料流第 128 幀起。 |

四組均為雙 PC／N310 配置，採 125 MS/s、1250 FFT、1000 個有效子載波、MF 感測與 QPSK。功率求解只使用 UE 回報的下行 CSI，感測目標採解析模型。各資料流預設錄 4 幀。實測組加存原始 IQ 與 OFDM grid，所有配置均開啟 OpenISAC WARN／ERROR。

## Realtime 更新頻率

| 項目 | 1209 設定 |
| --- | --- |
| 下行 CSI 探詢間隔 | 16 幀。有待生效計畫時暫停探詢。 |
| 計畫最早生效 | CSI 來源幀 +8 幀，且已收到 UE ACK。 |
| 公告重送間隔 | 8 幀。 |
| CSI 有效期 | 64 幀，另受 4 秒上限約束。 |

每筆有效下行 CSI 都可觸發一次求解。`optimizer_update_interval_frames` 控制累積式 CSI 的輸出間隔，下行回報走獨立路徑。實際更新幀距由 BS 日誌或 `events.jsonl` 的相鄰 `power_control_plan_tx_active` 事件之 `air_frame_seq` 相減取得。UE 的 `power_control_plan_activated_ue` 可核對同一 plan ID。

## 雙機 SOP

在兩台 PC 各自執行以下設定，選同一組 `profile`。各自核對 N310 的 `device_args`。BS 與 UE 經 RF 收發，兩台 PC 無需 IP 互通。

Scene 1 使用 3.5 GHz IF。BS 的 CH0 TX/RX 接 BBox One 發射端。BBox One 接收端的 IF 分接至 CH0 RX2（上行）和 CH1 RX2（感測），感測使用下行時段。UE 的 CH0 TX/RX 接 BBox Lite，以 LAN 控制 TDD 收發切換。

```bash
repo="$(pwd)"  # 從 OpenISAC 專案根目錄執行
bin="$repo/build"
export OPENISAC_ASSET_DIR="$repo"
profile=01_One_Shot_Verify
role=BS  # UE PC 改成 UE
run="$repo/runs/1209_${profile}_run01"
mkdir -p "$run"
cp "$repo/config/1209/$profile/$role.yaml" "$run/"
cd "$run"
```

UE PC 先設定 `BBOX_SERIAL`，以另一個終端執行 `python3 "$repo/scripts/bbox_lite_bridge.py" --serial "$BBOX_SERIAL"`。啟動 `"$bin/UE"` 和 BS PC 的 `"$bin/BS"`，等 UE 同步。

### One-shot

```bash
python3 "$repo/scripts/one_shot_panel.py" --bs-config BS.yaml
```

在 BS PC 按 **開始收集 CSI**，等下行 CSI 達 4 筆後按 **上傳控制計畫**。UE 回覆並確認套用後，按 **開始正式量測** 送 UDP，首筆下行使用者資料會觸發錄製。

### Realtime

```bash
python3 "$repo/scripts/udp_sender.py" --port 50000 --duration 30 --interval 0.05
```

在 BS PC 持續送下行 UDP。03 從首筆資料開始錄製，並以日誌驗收至少兩筆不同的 plan ID 在 BS 傳出且被 UE 套用。04 自第 128 幀開始錄製，核對該批資料的 `air_frame_seq` 和 plan ID，再用於分析已套用功率控制的結果。

兩種模式完成後停止 BS／UE，檢查 `data/bs`、`data/ue` 的錄製統計，以及實機日誌的 RX overflow／TX underflow。按新執行目錄或 Dataset ID 區分重跑。絕對距離量測須先校正 BS 感測延遲。

## 驗證狀態

[One-shot VMware 配置](../1209_Sim) 單獨保留，已以 125 MS/s 配置驗證下行 CSI、UE ACK 和三路各 4 幀錄製。

Realtime 以 03 的波形及幀數參數在 VMware 驗證，CSI 的主機時間上限放寬至 45 秒以配合模擬速度。BS 於第 66、121、177 幀送出新計畫，UE 均已套用，相鄰間隔為 55、56 幀。四組 N310 實機待驗證。

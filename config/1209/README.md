# 1209 功率控制驗證與實測

| 配置 | 模式 | 用途 |
| --- | --- | --- |
| `01_One_Shot_Verify` | `one_shot` | 驗證 CSI、UE ACK、計畫套用與錄製。 |
| `02_One_Shot_Measure` | `one_shot` | 通過 01 後做正式實測。 |
| `03_Realtime_Verify` | `realtime` | 驗證 BS 自動求解、公告與功率計畫切換。 |
| `04_Realtime_Measure` | `realtime` | 通過 03 後做正式實測，錄製從各資料流第 128 幀起。 |

四組均為雙 PC／N310 配置，採 125 MS/s、1250 FFT、1000 個有效子載波、MF 感測與 QPSK。功率求解只使用 UE 回報的下行 CSI，感測目標採解析模型。各資料流預設錄 4 幀。實測組加存原始 IQ 與 OFDM grid，所有配置均開啟 OpenISAC WARN／ERROR。

## Scene 1 alignment 校正

使用 `00_Alignment_Calibration/BS.yaml`。RF0 TX/RX 在 3.5 GHz IF 發送，RF0 RX2 接收校正訊號。Scene 1 的正常通訊由 RF0 TX/RX 做 TDD，RF0 RX2 專收感測回波。校正只啟動 BS，關閉上行、功率控制及錄製。

從專案根目錄啟動。

```bash
repo="$(pwd)"
export OPENISAC_ASSET_DIR="$repo"
cd "$repo/config/1209/00_Alignment_Calibration"
"$repo/build/BS"
```

查看 BS 日誌的 `[SYSDLY CH 0]`，記下穩定的 `alignment_suggest`（samples）。量到的延遲包含校正訊號實際經過的路徑。01–04 的感測延遲設定在各自 BS.yaml 的 `sensing.rx_channels[0].alignment`。

## Realtime 更新頻率

| 項目 | 1209 設定 |
| --- | --- |
| 下行 CSI 探詢間隔 | 16 幀。有待生效計畫時暫停探詢。 |
| 計畫最早生效 | CSI 來源幀 +8 幀，且已收到 UE ACK。 |
| 公告重送間隔 | 8 幀。 |
| CSI 有效期 | 64 幀，另受 4 秒上限約束。 |

每筆有效下行 CSI 都可觸發一次求解。`optimizer_update_interval_frames` 控制累積式 CSI 的輸出間隔，下行回報走獨立路徑。實際更新幀距由 BS 日誌或 `events.jsonl` 的相鄰 `power_control_plan_tx_active` 事件之 `air_frame_seq` 相減取得。UE 的 `power_control_plan_activated_ue` 可核對同一 plan ID。

## Scene 1 接線與配置核對

| N310 埠 | DL 時段 | UL 時段 |
| --- | --- | --- |
| BS RF0 TX/RX | 發送下行 | 接收上行 |
| BS RF0 RX2 | 接收感測回波 | — |
| UE RF0 TX/RX | 接收下行 | 發送上行 |

通訊與感測的 IF 均為 3.5 GHz。UE 用 LAN 控制 BBox Lite 的 TDD 收發切換。

01–04 的 BS 使用 `sensing.shared_tdd_rx: true`。DL 以 RF0 TX/RX 發送，RF0 RX2 接收回波。BS 在 DL 結束時送出 TX burst 結束標記，在保護區內切換 RF0 接收埠，UL 由 RF0 TX/RX 收樣。下個 DL 前切回 RX2。感測每 17 個 OFDM symbols 取樣一次，80 筆落在同一個 DL 時段。UE 保持 RF0 TX/RX 及 BBox Lite TDD。

## 雙機 SOP

兩台 PC 各自從專案根目錄執行，選相同的 `profile`，並在各自的執行目錄核對 N310 的 `usrp_device.device_args`。BS 與 UE 經 RF 通訊。UE PC 還需能經 LAN 連上 BBox Lite，且執行橋接程式的 Python 環境須有 TLKCore。

### 1. UE PC 終端 1，啟動 BBox Lite 橋接

UE 橋接請用已安裝 `requirements.txt` 的 CPython 3.12（64 位元 x86）。TLKCore 2.5.1 提供 CPython 3.8–3.12 的套件，繪圖用的 Python 3.13 環境可繼續獨立使用。 [TLKCore 下載與版本](https://pypi.org/project/tlkcore/2.5.1/#files)

```bash
repo="$(pwd)"
read -r -p "BBox Lite serial: " BBOX_SERIAL
python3 "$repo/scripts/bbox_lite_bridge.py" --serial "$BBOX_SERIAL"
```

看到 `BBox Lite mode=RX` 後保持橋接程式執行。UE 會連到同一台 PC 的 `127.0.0.1:19028`。BS PC 無需啟動這支 UE 橋接程式。

### 2. UE PC 終端 2，啟動 UE

```bash
repo="$(pwd)"
export OPENISAC_ASSET_DIR="$repo"
profile=01_One_Shot_Verify
run="$repo/runs/1209_${profile}_run01"
mkdir -p "$run"
cp "$repo/config/1209/$profile/UE.yaml" "$run/"
cd "$run"
# 核對 UE.yaml 的 N310 位址後再啟動。
"$repo/build/UE"
```

### 3. BS PC 終端 1，啟動 BS

```bash
repo="$(pwd)"
export OPENISAC_ASSET_DIR="$repo"
profile=01_One_Shot_Verify
run="$repo/runs/1209_${profile}_run01"
mkdir -p "$run"
cp "$repo/config/1209/$profile/BS.yaml" "$run/"
cd "$run"
# 核對 BS.yaml 的 N310 位址後再啟動。
"$repo/build/BS"
```

等待 UE 顯示下行同步，再到 BS PC 終端 2 開始 One-shot 或 Realtime。終端 2 從專案根目錄執行，`profile` 和 `run` 須與 BS 終端 1 相同。

### One-shot

```bash
repo="$(pwd)"
profile=01_One_Shot_Verify
run="$repo/runs/1209_${profile}_run01"
cd "$run"
python3 "$repo/scripts/one_shot_panel.py" --bs-config BS.yaml
```

在 BS PC 按 **開始收集 CSI**，等下行 CSI 達 4 筆後按 **上傳控制計畫**。UE 回覆並確認套用後，按 **開始正式量測** 送 UDP，首筆下行使用者資料會觸發錄製。

### Realtime

```bash
repo="$(pwd)"
profile=03_Realtime_Verify
run="$repo/runs/1209_${profile}_run01"
cd "$run"
python3 "$repo/scripts/udp_sender.py" --port 50000 --duration 30 --interval 0.05
```

在 BS PC 持續送下行 UDP。03 從首筆資料開始錄製，並以日誌驗收至少兩筆不同的 plan ID 在 BS 傳出且被 UE 套用。04 自第 128 幀開始錄製，核對該批資料的 `air_frame_seq` 和 plan ID，再用於分析已套用功率控制的結果。

量測完成後依序停止資料發送、UE、UE 橋接及 BS。檢查 `data/bs`、`data/ue` 的錄製統計，以及實機日誌的 RX overflow／TX underflow。按新執行目錄或 Dataset ID 區分重跑。絕對距離量測須先校正 BS 感測延遲。

## 驗證狀態

Scene 1 的 VMware 驗證採 125 MS/s、模擬 BBox Lite 和 3 m 回波。模擬的 UL 時序偏移設為 0，CSI 主機時間上限設為 45 秒，One-shot 上傳等待延長至 120 秒。N310 的 RF0 實體切換與四組實機測試仍待驗證。[One-shot 模擬配置](../1209_Sim)

01 One-shot 的 DL、UL 各收到 63/63 包。BS 收到 4 筆 CSI，UE 驗證計畫 3004，BS 錄到 4 批感測資料。

03 Realtime 的 DL、UL 各收到 331/331 包。BS 收到 6 筆 CSI，UE 套用 BS 發送的兩個計畫，BS 錄到 4 批感測資料。兩次模擬在啟動重新對時時各記錄一次 RX 間斷。02 和 04 完成 YAML 配對核對。

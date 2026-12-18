# 1209 Scene 1 實機操作

01、02 和 1209_Sim 的 BS、UE 都要重新編譯，並在執行目錄的 YAML 設定相同的 `ofdm_frame.dc_guard_bins_per_side`。預設範例為 8，中心 −8 至 +8 留空，外緣維持 ±500，共 984 個有效子載波（16 個固定導頻、968 個資料位置）。此配置可設 0 至 24，設 0 或省略時只空出中心 bin 0 與原有外側保護帶。25 以上會蓋到 ±25 導頻。

## 接線與時槽

| N310 埠 | 外部路徑 | DL | UL |
| --- | --- | --- | --- |
| BS RF0 TX/RX | 通訊變頻鏈與 BBox One | 發送下行 | 接收上行與 UE 回報的 CSI |
| BS RF0 RX2 | 獨立感測接收路徑 | 接收 BS 的感測回波 | — |
| UE RF0 TX/RX | 通訊變頻鏈與 BBox Lite | 接收下行 | 發送上行與 CSI 回報 |

01–04 每端各用一台 N310。N310 IF 為 3.5 GHz，下面的 BBox 指令設定 28 GHz RF。各站的 BBox 經 LAN 連到自己的 PC。BS 使用單一 RF0 RX 串流，依時槽切換 RX2 與 TX/RX。BS 發射限於 DL，感測每 17 個 OFDM symbols 取樣一次，每個 DL 時段取得 80 筆。

幀長約 59.971 ms，依序為 DL、DL→UL 保護區、UL、UL→DL 保護區，各 1360 個 symbols、約 14.993 ms。取樣率 125 MS/s，頻寬 100 MHz，FFT 1250，CP 128 samples。

| 橋接 | 本機端點 | 指令逾時 | 切換後等待 |
| --- | --- | --- | --- |
| BS BBox One | `127.0.0.1:19029` | 10 ms | 2 ms。另預留 1 ms 供定時 TX 提交 |
| UE BBox Lite | `127.0.0.1:19028` | 10 ms | 3 ms。UL 前另有 1 ms TX 暖機 |

BS 在 DL 前確認 BBox One 的 TX 指令成功才發射，DL 結束後切回 RX。兩端的設定預算都在保護區內，實際 RF 切換延遲須上機量測。

## 選擇配置

| 目錄 | 使用方式 | 錄製 |
| --- | --- | --- |
| `00_Alignment_Calibration` | BS 單機校正 RF0 TX/RX → RF0 RX2 | 關閉 |
| `01_One_Shot_Verify` | 驗證 CSI 收集、計畫上傳及 UE 確認 | 第一筆下行使用者資料觸發 |
| `02_One_Shot_Measure` | One-shot 正式量測 | 同 01，加存原始 IQ 與 OFDM grid |
| `03_Realtime_Verify` | 驗證自動求解與計畫更新 | 第一筆下行使用者資料觸發 |
| `04_Realtime_Measure` | Realtime 正式量測 | 各資料流從來源幀索引 128 開始，加存原始 IQ 與 OFDM grid |

01–04 每個錄製資料流上限為 4 筆。BS 以 UE 回報的下行 CSI 做通訊功率求解，感測目標使用解析模型，候選星座為 QPSK。BS 的 MF 感測回波仍可供離線錄製與分析。

## 00｜BS 單機 alignment 校正

只開 BS。若校正訊號經過 BBox One 通訊發射路徑，先用 TMYTEK 工具將它固定在 TX。校正配置會關閉上行、功率控制、橋接與錄製。

在 BS PC 從專案根目錄執行。先核對校正 `BS.yaml` 的 N310 位址。

```bash
export OPENISAC_ASSET_DIR="$PWD"
cd config/1209/00_Alignment_Calibration
"$OPENISAC_ASSET_DIR/build/BS"
```

在 `[SYSDLY CH 0]` 日誌記下穩定的 `alignment_suggest`（samples）。量值包含校正訊號經過的實際路徑。將實測值填到要運行的 01–04 BS 設定 `sensing.rx_channels[0].alignment`，目前 YAML 預設為 0 samples。

## 01–04｜雙機啟動

兩台 PC 從同一版原始碼各自編譯 `build/BS`、`build/UE`，並用 Python 3.12 `.venv` 執行 `.venv/bin/python -m pip install -r requirements.txt`。One-shot 面板另需 BS PC 的圖形桌面與 Tkinter。[建置說明](../../Start_Guide_zh-TW.md)

以下各終端一律從各自的專案根目錄開始。兩台選同一個 `profile`，換一輪量測時換新的 `run_id`。啟動使用 UE 兩個終端、BS 兩個終端，量測再開 BS 第三個終端。

### 1. BS PC 終端 1｜BBox One 橋接

```bash
read -r -p "BS BBox One serial: " BBOX_SERIAL
.venv/bin/python scripts/bbox_lite_bridge.py \
  --device-model one --serial "$BBOX_SERIAL" --frequency-ghz 28 --listen-port 19029
```

### 2. UE PC 終端 1｜BBox Lite 橋接

```bash
read -r -p "UE BBox Lite serial: " BBOX_SERIAL
.venv/bin/python scripts/bbox_lite_bridge.py \
  --serial "$BBOX_SERIAL" --frequency-ghz 28 --listen-port 19028
```

保持兩支橋接執行。各站需看到對應 BBox 的 `mode=RX`，並確認本機 TCP 埠已進入 `LISTEN`。可在各站終端 2 用 `ss -ltn 'sport = :19029'`（BS）或 `ss -ltn 'sport = :19028'`（UE）核對。

### 3. UE PC 終端 2｜UE

```bash
repo="$PWD"
export OPENISAC_ASSET_DIR="$repo"
profile=01_One_Shot_Verify
run_id=run01
run="$repo/runs/1209_${profile}_${run_id}"
mkdir -p "$run"
cp -n "$repo/config/1209/$profile/UE.yaml" "$run/UE.yaml"
cd "$run"
```

核對執行目錄內 `UE.yaml` 的 `usrp_device.device_args` 後啟動。

```bash
"$repo/build/UE"
```

### 4. BS PC 終端 2｜BS

```bash
repo="$PWD"
export OPENISAC_ASSET_DIR="$repo"
profile=01_One_Shot_Verify
run_id=run01
run="$repo/runs/1209_${profile}_${run_id}"
mkdir -p "$run"
cp -n "$repo/config/1209/$profile/BS.yaml" "$run/BS.yaml"
cd "$run"
```

核對執行目錄內 `BS.yaml` 的 N310 位址與感測 `alignment` 後啟動。

```bash
"$repo/build/BS"
```

BS 應顯示 `BBox One TDD bridge ready`，UE 應顯示 `downlink synchronized`。若任一端回報初始 RX 確認失敗，先核對該站的橋接程式、序號、埠及 BBox LAN。

## BS PC 終端 3｜開始量測

### One-shot（01／02）

```bash
repo="$PWD"
profile=01_One_Shot_Verify
run_id=run01
cd "$repo/runs/1209_${profile}_${run_id}"
"$repo/.venv/bin/python" "$repo/scripts/one_shot_panel.py" --bs-config BS.yaml
```

按 **開始收集 CSI**，收齊 4 筆且面板顯示可上傳後按 **上傳控制計畫**。待 UE ACK 且確認解碼後按 **開始正式量測**。面板會從 BS 本機送下行 UDP。

### Realtime（03／04）

```bash
repo="$PWD"
profile=03_Realtime_Verify
run_id=run01
cd "$repo/runs/1209_${profile}_${run_id}"
"$repo/.venv/bin/python" "$repo/scripts/udp_sender.py" --port 50000 --duration 30 --interval 0.05
```

CSI 探詢間隔為 16 幀，CSI 有效期為 64 幀且上限 4 秒。公告重送間隔為 8 幀，計畫生效需 UE ACK，設定的最小提前量為 8 幀。03 可用 BS 的 `power_control_plan_tx_active` 與 UE 的 `power_control_plan_activated_ue` 比對至少兩個 plan ID。分析 04 的資料時以錄製索引的 `air_frame_seq` 與 BS 實際送出的 plan ID 判定覆蓋範圍。

停止時先停資料發送，再停 BS、UE，最後關各自橋接。BS 結果在本次執行目錄的 `data/bs`，UE 在 `data/ue`。檢查 `recorder_stats.json`、`index.jsonl`、`events.jsonl` 及 RX overflow、TX underflow、BBox 切換逾時。

## 驗證記錄

本次靜態核對涵蓋 00 及 01–04 的 RF 角色、雙端橋接、時槽與錄製設定。加入 BS BBox One 橋接前，125 MS/s VMware 的 01、03 測試各自達到 DL、UL 每向 63/63、331/331 包，均錄到 4 批 BS 感測。加入橋接後另以 03 重跑，故意拒絕首次 TX 切換，BS 抑制發射後恢復，DL、UL 各 148/148 包，UE 套用 1 個計畫，BS 錄到 4 批感測。

VMware 使用 mock BBox、3 m 模擬回波、0 sample UL 時序偏移及放寬的主機逾時。N310 與兩端 BBox 的實體 TDD 切換及實機錄製待驗證。

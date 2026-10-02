# Power Control 操作手冊

從專案根目錄操作，先依 [主要指南](../../Start_Guide_zh-TW.md) 完成建置。所有量測目錄放在 `build/data/`，每次使用新名稱；準備工具拒絕覆蓋。

## 模式選擇

`scripts/experiment_20260922.py prepare` 由保留的雙機動態範本產生完整設定：

| `--mode` | 行為 |
|---|---|
| `baseline` | Power Control 關閉；純 QPSK。只測下行時加 `--downlink-only` |
| `announcement` | BS monostatic CSI 與單向公告；UL／ACK 關閉 |
| `joint` | BS 感測＋UL 通訊 CSI 聯合最佳化，使用方案 ACK |

`--backend sim` 才能使用 `sim-run`；`uhd` 只產生設定，不會啟動硬體。可用 `--bs-base`／`--ue-base` 保留現場設備設定；準備器會套用選定模式與錄製配置。

## 模擬

```bash
python3 scripts/experiment_20260922.py prepare \
  --mode announcement --backend sim --frames 100 \
  --rate 30720000 --snr 40 \
  --output build/data/announcement_001

python3 scripts/experiment_20260922.py sim-run \
  --directory build/data/announcement_001 --build build \
  --count 1500 --interval 0.01
```

`sim-run` 啟動 ChannelSimulator／UE／BS、等待同步、送出帶序號與 CRC 的封包，保存錄製、日誌與通訊真值。傳回 PASS 仍須核對 recorder 與感測有效性；腳本拒絕實體 backend。

## 硬體啟動與通訊真值

硬體先核對 N310 IP、clock/time、RF port、gain、alignment 與 UHD 相容性，詳見 [硬體指南](../Implenment_Guide.md)。範例準備：

```bash
python3 scripts/experiment_20260922.py prepare \
  --mode announcement --backend uhd --frames 100 \
  --bs-base build/BS.base.yaml --ue-base build/UE.base.yaml \
  --output build/data/announcement_hw_001
```

Q／D2 比較改用 [RF 專用準備器](../RF_Sensing_Experiment_zh-TW.md)，不要把即時公告混進凍結比較。

兩台主機保存同一對 BS／UE YAML，各自只啟動自己的角色。每個終端先設定自己的路徑：

```bash
export RF_REPO=/absolute/path/OpenISAC_Offline
export RF_RUN_ID=announcement_hw_001
export RF_RUN="$RF_REPO/build/data/$RF_RUN_ID"
export OPENISAC_ASSET_DIR="$RF_REPO"
export OPENISAC_CPU_AFFINITY=auto
export OMP_NUM_THREADS=1
source "$RF_REPO/.venv/bin/activate"
```

依序開啟四個終端。

UE 收包終端：

```bash
python3 "$RF_REPO/scripts/experiment_20260922.py" receive \
  --host 127.0.0.1 --port 50001 --seconds 300 \
  --output "$RF_RUN/received.json"
```

UE 程序終端：

```bash
cd "$RF_RUN"
set -o pipefail
"$RF_REPO/build/UE" 2>&1 | tee ue.log
```

BS 程序終端：

```bash
cd "$RF_RUN"
set -o pipefail
"$RF_REPO/build/BS" 2>&1 | tee bs.log
```

同步與串流穩定後，BS 送包終端：

```bash
python3 "$RF_REPO/scripts/experiment_20260922.py" send \
  --host 127.0.0.1 --port 50000 --run "$RF_RUN_ID" \
  --count 1500 --interval 0.01 --output "$RF_RUN/sent.json"
```

送包結束後排空接收；確認錄製完成，再用 Ctrl+C 正常停止 BS／UE 與收集器。收集器會保存 JSON。錄製達上限不代表程序自動結束。Joint 還需要相對應的 UL 流量／CSI，不能當作 no-UL 比較。

## 檢查與分析

把同一 run 的 UE `received.json` 複製到 BS／分析主機；兩端錄製均保留。

```bash
python3 scripts/experiment_20260922.py compare \
  --sent "$RF_RUN/sent.json" --received "$RF_RUN/received.json" \
  --output "$RF_RUN/payload_truth.json"
python3 scripts/check_recording.py "$RF_RUN/recordings"
```

- 核對 `correct_unique`、`missing_or_wrong`、`duplicate_correct`、PER 與 goodput。收到任意 UDP 不等於 byte-exact 正確交付。
- 核對完整 Dataset、零 queue drop／writer failure、frame／CPI 完整、測量期間沒有 reset 或 blank frame。
- Power Control 須確認候選、公告及實際生效狀態；plan ID 相同仍需核對星座／功率向量。
- 出現固定高功率洩漏、同步失敗或空場假警時先做故障定位，不以調圖色階當改善。

分析器入口見 [Offline 系統](../Offline/Offline_System_Architecture_zh-TW.md)；CPU 分配見 [CPU affinity](../CPU_Affinity_zh-TW.md)。

Q／D2 的精簡錄製以 byte-exact 封包比較作為通訊驗收，不包含通用 BER／SER 分析所需的 grid／bits；診斷範圍見 [RF 感測比較](../RF_Sensing_Experiment_zh-TW.md#指標與驗收)。

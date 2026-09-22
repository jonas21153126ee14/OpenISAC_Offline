# 2026-09-21～22 VMware 實跑報告

> 此為修正前七組實測的保留紀錄。後續程式修正、三模式重測及感測正負對照見 [修正報告](Experiment_20260922_fix_zh-TW.md)；請用新版手冊指定的 `experiment_fix_20260922`，不要誤用本頁的舊執行檔。

**三種模式都已實跑，共七組正式錄製；結果不是全數通過。** 30.72 MS/s 聯合動態這一輪通過雙向封包及三項離線檢查；公告式降低公告頻率後恢復 sensing batches，但仍有錄製遺失及 MTI 假警，不能列為完整通過。

操作步驟見 [實驗手冊](Experiment_20260922_zh-TW.md)。本報告只陳述 VMware 軟體 BS／ChannelSimulator／UE 的測量，不代替兩台實體 N310 驗收。

## 1. 環境、原始碼與證據

- VMware：`jasmine@192.168.165.128`，Ubuntu、14 vCPU。
- 獨立來源／build：`/home/jasmine/workarea/experiment_20260921`、其下 `build/`。
- 來源為 Windows 目前 working tree，包括未 commit 修改；基底 commit `9f366e1be255d72dbdbe95fb2052d643b4c0b4d8`。
- 初始來源 tar SHA-256：`e1bb8391f3c10b0920b1aa2c3a9ff0748cae06193ee092bb58eb412be9efef1f`。
- 本次沒有修改 C++ 無線／DSP 核心。修正的是操作腳本、preflight、離線 schema 及依拓撲判定的分析檢查。
- C++ Release 建置成功；既有 CTest **8/8**、新增流程回歸 **9/9** 通過；27 個手冊 Bash 區塊 `bash -n` 通過，修改的 Python 可編譯。
- 真實公告錄製可通過 schema；故意寫入未知 status、未知 source、刪除 monostatic CSI artifact 的三個負向案例均被拒絕。

本機 [完整摘要 JSON](../../analysis_0922/experiment_vmware/summary.json)、[來源與 binary SHA-256](../../analysis_0922/experiment_vmware/source_and_binary_sha256.json)、[證據壓縮包](../../analysis_0922/experiment_vmware/evidence.tar.gz)。解壓資料在 `D:\SDR\OpenISAC_Different_Ver\analysis_0922\experiment_vmware`。

本機證據包含 YAML、log、sent/received 封包、events、index、stats、分析 JSON/CSV/PNG；**完整 raw IQ/grid/LLR 仍在 VMware 的 `runs/<run>/recordings/`**。本機包不是可獨立 replay 的完整 Dataset。來源快照未帶 `.git`，所以 dataset.json 的 `git_commit=unknown`；版本依上述來源快照及 SHA-256 回查。

## 2. 本次共同條件

- 每個啟用方向送 600 個 256-byte UDP，間隔 0.05 秒，約 30 秒，另保留 drain 時間。
- 真值判定包含全部 bytes、run ID、sequence、CRC；缺包／錯包都算失敗，重複包不能抵缺包。
- FFT=1024、CP=128、100 symbols/frame、2.4 GHz、secondary sync 與 CFO training 開、sensing stride=20。
- `radio_backend=sim`，AWGN=-70 dBFS，DL／monostatic target SNR=40 dB，CFO=0 Hz、SRO=0 ppm、timing offset=0。
- UL 使用單 tap gain=-17.5 dB；不能把 DL 的 simulator SNR control 當成 UL 實測 SNR。
- CPU affinity 解除、alignment=0、TADV/DUTI=-10、UE bistatic 關、即時 sensing backend 關。
- 2 MS/s：每角色 max_frames=160，兩個靜止目標 300／1500 m。
- 30.72 MS/s：每角色 max_frames=320，目標 19.53125／97.65625 m；回波延遲維持約 4／20 samples。
- 模擬 optimizer warm-up=2、update interval=32、activation lead=32、搜尋網格 11×11；公告 guard=20。這些不是實體範本的相同時序參數。
- 初始動態模擬 announcement interval=2；最後 B2 對照改成 **64**，其餘上述條件相同。手冊腳本的公告模式已採 64；硬體 guard 仍保留範本的 256。

所有正式 BS／UE／ChannelSimulator 程序 exit code=0；這只代表正常退出，不代表封包或資料全部正確。

## 3. 七組結果

每個數字為「完整正確的 unique UDP／實際送出數」。檢查欄依序為 `check_recording`、communication analyzer、sensing analyzer 的 **exit code**；0=通過該工具，2=有異常。整體判定同時考慮 exact payload，不能只看 analyzer。

| Run（`runs/` 下） | MS/s | DL | UL | 三項檢查 exit | 判定 |
|---|---:|---:|---:|---|---|
| `baseline_03` | 2 | 600/600 | 600/600 | 0 / 0 / 0 | 流程 PASS |
| `announcement_01` | 2 | 599/600 | 關閉 | 0 / 2 / 2 | FAIL：錯包、BER 涵蓋率、MTI 假警 |
| `joint_01` | 2 | 600/600 | 599/600 | 0 / 2 / 2 | FAIL：UL 錯包、DL BER 涵蓋率、MTI 假警 |
| `baseline_3072_01` | 30.72 | 599/600 | 600/600 | 0 / 0 / 0 | FAIL：DL 錯包，即使離線檢查通過 |
| `announcement_3072_01` | 30.72 | 600/600 | 關閉 | 2 / 2 / 2 | FAIL：無 sensing batch、掉 1 筆 event |
| `joint_3072_01` | 30.72 | 600/600 | 600/600 | 0 / 0 / 0 | 流程 PASS，仍有下述感測限制 |
| `announcement_3072_guard64`（B2） | 30.72 | 600/600 | 關閉 | 2 / 2 / 2 | sensing 恢復；仍 FAIL：掉 1 幀、MTI 假警 |

B2 的資料夾名字沿用測試命名；**真正改的是 announcement interval=64，guard 仍為 20**，以 YAML 為準。

三個錯包分別最接近該方向的 sequence 0，差異為 11 bits／3 bits／1 bit；這只是逐 byte 最近鄰比對結果，不是已證明的錯誤根因。沒有排除第一包，也沒有重送後改成 600/600。

## 4. Recorder、方案事件與 sensing 證據

| Run | committed BS / UE | BS / UE activated 次數 | BS ACK 事件 | 完成 sensing batches | Recorder 損失 |
|---|---:|---:|---:|---:|---|
| baseline 2M | 511 / 320 | 0 / 0 | 0 | 31 | 0 |
| announcement 2M | 345 / 160 | 1 / 1 | 0 | 25 | 0 |
| joint 2M | 510 / 320 | 4 / 4 | 12 | 30 | 0 |
| baseline 30.72M | 1202 / 640 | 0 / 0 | 0 | 242 | 0 |
| announcement 30.72M、interval 2 | 640 / 320 | 1 / 1 | 0 | 0 | BS event drop=1 |
| joint 30.72M | 1015 / 640 | 1 / 1 | 28 | 55 | 0 |
| announcement 30.72M、interval 64 | 928 / 320 | 8 / 6 | 0 | 289 | BS frame drop=1、not-submitted=1 |

ACK 次數是事件數，包含重複 ACK，不等於不同方案數。

- joint 2M：兩側實際啟用 plan 3001、3002、3003、3004。
- joint 30.72M：兩側實際啟用 plan 3001；只驗證到一次共同啟用，不能說已證明長時間持續重算。
- B2：兩側都觀察到 plan 3000～3005；BS 另外有 3006、3007，出現在最後普通 payload 停止之後的 drain 階段。UE 沒有對應 payload activation 事件，不能因此直接斷言漏公告，也不能宣稱這兩個方案已在 UE payload 上驗證。
- B2 BS `max_queue_depth=2`，仍記一筆 drop；不能只依 `queue_full` counter 名稱便斷言 CPU 撐不住，該筆遺失的原因尚未定位。

## 5. 找到及處理的問題

### 已修正、已有驗證

1. **本次最初測試腳本的 stride=2 與 CFO training symbol 2 衝突**，程式拒絕啟動。改回 stride=20，並把這項檢查加入 preflight；初次失敗保留在 `baseline_01`。
2. **本次最初腳本等待了錯誤的 NORMAL 字串**。目前 source 真正輸出為 `receiver state NORMAL`；修正後完成收發。失敗證據在 `baseline_02`。
3. **錄製檢查器把關閉的 UL／UE bistatic 仍當成必要角色**。現在依保存的 YAML 明確關閉狀態判定；啟用但缺資料的負向案例仍失敗。
4. **離線 schema 未納入公告模式的 candidate status/source**。加入 `monostatic_announcement_pending`、`bs_monostatic_csi_downlink_announcement`，仍要求 monostatic CSI artifact；沒有關掉資料驗證。
5. **communication analyzer 對關閉 UL 報 missing_link_role**。現在明確關閉且沒有 UL TX/RX 的情況保持指標 unavailable，不再誤判缺失；真的啟用卻缺資料仍失敗。

前兩項是本次輔助腳本的初版問題，不是把既有 OpenISAC 同步錯誤歸因於它們。

### 已確認改善，但未完整解決

**公告過密會中斷 sensing 積分。** 初始 30.72M case 的 `sensing_power_control_plan_boundary=5160`，只有配對 raw frames、沒有完成 batch。source 在 plan／無 plan 邊界會丟棄尚未完成的 sensing symbols；stride=20 的 100-symbol batch 需要約 20 frames。

將公告 interval 2→64 後，相同速率下 `processed_batches: 0→289`，DL coded BER coverage `13.84%→100%`、DL 仍 600/600。這支持過密公告是該組 batch 缺失的重要原因。但仍有單幀遺失、51 筆 MTI 假警，**所以只是一項有實測改善的配置，不是整個模式已修好**。硬體範本原本 interval=16 尚未做同條件獨立對照；手冊採 64 作為已驗證較可行的實驗起點。

### 仍待現場／後續處理

- 初始公告 2M 的 DL coded BER coverage=14.66%；joint 2M=22.45%。未調低 80% 驗收門檻，也未把部分涵蓋率的 BER 當成全鏈路 BER。
- 2M announcement／joint 的 MTI-on false detections 分別 147／44；B2 為 51。目標本身皆靜止，不能把這些假警當成動目標。
- 有 batch 的七組案例，MTI-off 都只匹配 **兩個模擬真值中的一個**，Pd=0.5；流程 PASS 不等於完整目標偵測 PASS。2M 已匹配目標 range RMSE 約 1.038 m；30.72M 約 0.0676 m，這些是軟體模擬值。
- 由於刻意關閉即時 sensing backend，各組 runtime RD comparison 都 unavailable；沒有以此宣稱 runtime/offline 一致。
- 尚未實跑：實體 N310、兩 PC 的 UDP 管理／合併流程、獨立 clock 的 CFO/SRO sweep、場地背景／移動目標、高低品質掃描及極限吞吐量。手冊已列出其命令或操作項目，不能把它們當成已完成。

## 6. 可採信的聯合動態 30.72M 通訊數字

來自 `joint_3072_01/analysis_final/communication/communication_report.json`：

| 指標 | DL | UL |
|---|---:|---:|
| 約 30 秒全程 exact UDP | 600/600 | 600/600 |
| 離線 matched frames | 55 | 54 |
| 有效 payload frame 配對率 | 98.21% | 96.43% |
| coded BER／coverage | 0 / 100% | 0 / 100% |
| 已配對 payload BER | 0 | 0 |
| SER | 4.56×10⁻⁵ | 0 |
| EVM | -34.73 dB | -48.99 dB |

離線 window 只有每角色 320 frames；它和 600 個 UDP 的全程觀察不是同一分母。輸入負載約 0.041 Mbit/s／方向，不能當成系統最大吞吐量。

已檢視輸出的 [UE payload 星座圖](../../analysis_0922/experiment_vmware/runs/joint_3072_01/analysis_final/communication/constellation_ue_downlink_rx_payload_only.png) 與 [monostatic MTI-off RD](../../analysis_0922/experiment_vmware/runs/joint_3072_01/analysis_final/sensing/rd_joint_bs_bs_monostatic_rx_ch0_mti_off_000000010.png)。圖中的多種星座／功率不取代上述 exact UDP 判定。

## 7. 實際命令及重現

初始 build：

```bash
cd /home/jasmine/workarea/experiment_20260921
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
  -DAFF3CT_ROOT=/usr/local -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build -j4
ctest --test-dir build --output-on-failure
python3 -m unittest discover -s tests -p test_experiment_recording_checks.py
```

每組的執行模式：

```bash
python3 scripts/experiment_20260922.py prepare \
  --mode joint --backend sim --rate 30720000 --frames 320 \
  --output runs/joint_new_run
python3 scripts/experiment_20260922.py sim-run \
  --directory runs/joint_new_run --build build --count 600 --interval 0.05
python3 scripts/experiment_20260922.py analyze \
  --directory runs/joint_new_run --analysis-name analysis_final
```

A／B 分別改 `--mode baseline`／`--mode announcement`；2M 改 `--rate 2000000 --frames 160`。每次輸出路徑必須新建。最後公告模式腳本預設 interval=64；要重現**初始 interval=2 失敗配置**，應採該 run 保存的 BS.yaml／UE.yaml，不能把最終腳本的不同設定視為原條件。

每組完整原始 Dataset：

```text
/home/jasmine/workarea/experiment_20260921/runs/<上表 run>/recordings/
```

最終分析在各 run 的 `analysis_final/`；初次、schema 修正後的中間分析也保留，以便區分檢查器修正與量測結果。修正 schema 沒有更改原始 IQ 或補造封包。

## 8. 2026-09-22 實體執行判斷

依手冊先完成固定 QPSK／RF 路徑檢查，再做聯合動態與公告式。聯合動態有一次 30.72M 軟體流程 PASS，可作為流程參考；公告式需特別檢查 interval、sensing batch 數與 Recorder 狀態，保留 FAIL 結果。兩台 N310 的載波、獨立時脈、RF alignment、UHD streaming 及實際目標性能全部仍待現場驗證。

# 2026-09-22：公告式錄影遺失／MTI 假警修正

公告式 30.72 MS/s 的修正後測試 `announcement_3072_fixed02`：600/600 下行封包逐 byte 正確、錄影及事件零遺失、283 個感測 batch、MTI-on 假警 0；完整性／通訊／感測分析 exit code 均為 0。原始失敗資料保持不變。

這是 VMware 軟體鏈路驗證。實體 N310 的 RF、時脈、收發隔離及實際目標性能仍須依 [實驗手冊](Experiment_20260922_zh-TW.md) 現場驗收。

## 修正內容與原因

| 問題 | 實際原因 | 修正 |
|---|---|---|
| `complete_with_drops` | 原始 B2 的 `recorder_queue_drop` 明確記錄 `capture record producer contention`；最大 queue depth 僅 2，並非容量 256 已滿 | Recorder 的資料與事件佇列改成預配置、多生產者／單消費者佇列；各 producer 保留自己的 slot，移除共享 producer spin lock。真的滿載仍回報 drop |
| 換 Power Control 後靜態回波變動 | BS 波形有每 frame 整體 digital backoff；感測 TX reference 原本未帶入該倍率 | BS 將實際相對倍率傳給 SensingChannel；dense 與 regular compact channel estimation 使用同倍率 TX reference，保留原始 TX grid；倍率記入 paired-frame metadata |
| VMware 額外假警 | `snr_control_enable` 原本同時逐 chunk 正規化 DL 與 monostatic 回波，使感測等效通道增益隨波形變動 | 新增 `simulation.sensing_snr_control_enable`；實驗腳本設為 `false`，保留 DL SNR 控制、原始感測 tap gain 與 AWGN。省略此欄位時保留舊模型的 `true` 行為 |
| 啟動期 MTI 假警 | IIR 濾波器從零狀態開始，將原本存在的靜態回波視為突然出現的訊號，產生暫態 | 每次初始化／reset 只取第一個慢時間樣本作固定 DC reference；之後跨 batch 持續保留，不對每批重新扣平均。記錄 `mti_initialization=first_sample_constant`，舊錄影仍用舊零初值規則 |
| `low_coded_ber_coverage` | 同一 frame 混合公告與使用者封包時，BER 分子排除控制封包，分母卻包含控制封包 coded bits | LLR BER 分子、分母均使用使用者封包。缺失的使用者 LLR 仍計入應有 bit 數；不完整／無效 packet map 保留保守的總 bit 數。80% 涵蓋率門檻未更動 |

原始 [七組驗證報告](Experiment_20260922_VMware_results_zh-TW.md) 保留先前的 FAIL。初次修正 `announcement_3072_fixed01` 也保留：零遺失、600/600，但仍有 13 筆 MTI 啟動假警及錯誤計算的 71.18% coded BER coverage；不可把它當成最終 PASS。

## 重測紀錄

每一輪 600 個、256 bytes UDP payload，間隔 0.05 秒；比對包含 run ID、序號、CRC 及所有 payload bytes，未排除第一包。以下最終版本各輪，BS／UE 的 frame drop、未提交、event drop、writer failure **全部為 0**。

| Run | MS/s | DL 正確 | UL 正確 | 三項分析碼 | 感測 batches | MTI-on 假警 | 整輪結果 |
|---|---:|---:|---:|---|---:|---:|---|
| `baseline_2m_fixed` | 2 | 600/600 | 600/600 | 0 / 0 / 0 | 31 | 0 | PASS |
| `announcement_2m_fixed` | 2 | 599/600 | 關閉 | 0 / 0 / 0 | 30 | 0 | FAIL：1 個 DL 錯包 |
| `joint_2m_fixed` | 2 | 600/600 | 600/600 | 0 / 0 / 0 | 29 | 0 | PASS |
| `baseline_3072_fixed` | 30.72 | 600/600 | 599/600 | 0 / 0 / 0 | 252 | 0 | FAIL：1 個 UL 錯包 |
| `announcement_3072_fixed02` | 30.72 | 600/600 | 關閉 | 0 / 0 / 0 | 283 | 0 | PASS |
| `joint_3072_fixed` | 30.72 | 600/600 | 600/600 | 0 / 0 / 0 | 56 | 0 | PASS |
| `announcement_3072_moving` | 30.72 | 599/600 | 關閉 | 0 / 0 / 0 | 292 | 0 | 感測正對照 PASS；整輪 FAIL：1 個 DL 錯包 |
| `announcement_3072_legacy_snr` | 30.72 | 600/600 | 關閉 | 0 / 0 / 2 | 291 | 38 | 負對照如預期出現假警 |

移動目標正對照：8 m/s 目標檢出 **292/292，Pd=100%**，range RMSE=0.06756 m，velocity RMSE=0.32757 m/s。這支持新 MTI 初值仍保留運動訊號。將 `sensing_snr_control_enable` 改回 `true`，其他修正保持相同，靜態假警重現 38 筆；CFAR 門檻沒有改動。

公告式 `fixed02` 的 BS／UE committed records 為 **923／320**；BS activation=8、UE activation=6、ACK=0。兩側共同驗證 plan 3000～3005；BS 另有 3006／3007 的事件，沒有對應 UE payload activation 證據，不能列為端到端已驗證方案。其錄影 matched packets=40、matched frame coverage=40/41=97.56%；使用者 coded bits=201,600/201,600（100%），coded errors=1、coded BER=4.9603×10⁻⁶，錄影內 payload BER=0。全程 600 包正確由另存的 UDP truth 證實。

聯合動態 2M：BS／UE activation=4／4（共同 plan 3001～3004）、ACK 事件 13；30.72M：activation=1／1（共同 plan 3001）、ACK 事件 27。ACK 次數包含重複回覆，不是不同方案數；30.72M 這輪只證明一次切換。

整輪 PASS 同時要求全程 UDP byte-exact、control activation、零錄影遺失及三項 analyzer 通過。`analyzer=0` 只描述有限錄影範圍，**不能覆蓋整段 600 包的外部 truth 結果**。已確認 2M 公告錯包是 seq=0 的末端 3 bytes，移動對照錯包為 seq=246；沒有刪除這些錯包或把 599/600 當成 PASS。

C++ CTest **10/10**；Python 回歸 **14/14**。新增測試包括：producer 被暫停時其他 producer 仍能入列、8 producer 共 200,000 筆 exact-once／順序驗證、容量滿載與重用、靜態 MTI 啟動／reset、跨 batch 一致性、移動頻率響應、混合公告／使用者 BER 分母、缺失使用者 LLR 負對照、舊錄影 MTI 初值相容性。

另外以相同 UDP 內容重跑 `packet_diagnostics/announcement_2m_fixed` 及 `packet_diagnostics/announcement_3072_moving`，改成 immediate、全程 communication_minimal bit／LLR 錄製；兩輪均 600/600，但未重現先前錯包，不能視為錯包已修好。這兩輪在停止時各有 `tx_partial_send=1`、BS `frames_not_submitted=9`，資料狀態非完整 PASS；queue-full drop、event drop、writer failure 仍均為 0。保留診斷資料，不以它替換上表失敗結果。

三項分析碼依序為完整性／通訊／感測。`runtime_rd_missing` 是關閉即時後端 RD 輸出所造成的 warning；離線使用實際錄製的 post-MTI channel 重算，沒有聲稱 runtime/offline RD 一致性已驗證。

## 執行檔與資料位置

- 原始失敗版本：`/home/jasmine/workarea/experiment_20260921`。
- 修正版本：`/home/jasmine/workarea/experiment_fix_20260922`。
- 修正測試原始錄影：`/home/jasmine/workarea/experiment_fix_20260922/runs/<run>/recordings`。
- 每輪設定及封包：同一 `<run>` 下的 `BS.yaml`、`UE.yaml`、`preparation.json`、`dl_sent.json`、`dl_received.json`；雙向模式另有 `ul_*`。
- 每輪結果：`run_result.json`、`analysis_final/analysis_result.json`、communication 與 sensing 子目錄的 JSON／CSV／PNG。
- 執行檔與來源雜湊：`source_and_binary_sha256.json`；相對上一輪來源差異：`patch_since_previous_experiment.diff`。
- Windows 摘要與證據：`D:\SDR\OpenISAC_Different_Ver\analysis_0922\experiment_fix_vmware`。完整 raw IQ／grid／LLR 留在 VMware；本機證據包保存設定、log、metadata、封包 truth、分析報告／圖表及來源雜湊。

## 明天使用修正版本

將目前整份來源同步至兩台實驗 PC，兩端都重新編譯。下列為 Ubuntu Bash：

```bash
# 改成該 PC 的修正後來源目錄；VMware 已有此目錄。
export ROOT=/home/jasmine/workarea/experiment_fix_20260922
cd "$ROOT"
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release \
  -DAFF3CT_ROOT=/usr/local -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build -j4
ctest --test-dir build --output-on-failure
python3 -m unittest discover -s tests -p test_announcement_fix.py
python3 -m unittest discover -s tests -p test_experiment_recording_checks.py
```

接著照主手冊建立各模式的 `--backend uhd` 設定、檢查硬體、啟動與分析；RF／clock／gain／alignment 使用已驗證的實機設定。本次修正不需要更換 UHD 或 MPM。

公告模式仍使用手冊設定的 `dynamic_announcement_interval_frames: 64`。長度 100、stride 20 的 CPI 約跨 20 frames；不要回到原始 interval=2 的不斷截斷設定。本次並未把跨不同 plan 的半個 CPI 拼接成一個 batch。

## 重現修正後 VMware 公告測試

```bash
cd "$ROOT"
export RUN="$ROOT/runs/announcement_verify_$(date +%Y%m%d_%H%M%S)"
python3 scripts/experiment_20260922.py prepare \
  --mode announcement --backend sim --output "$RUN" \
  --frames 320 --rate 30720000 --snr 40 --cfo 0 --sro 0
python3 scripts/experiment_20260922.py sim-run \
  --directory "$RUN" --build "$ROOT/build" --count 600 --interval 0.05 \
  > "$RUN/driver.log" 2>&1
printf 'runtime_exit=%s\n' "$?"
python3 scripts/experiment_20260922.py analyze \
  --directory "$RUN" --analysis-name analysis_final --maximum-range 2000 \
  > "$RUN/analysis_driver.log" 2>&1
printf 'analysis_exit=%s\n' "$?"
cat "$RUN/run_result.json"
cat "$RUN/analysis_final/analysis_result.json"
```

固定 QPSK／聯合動態只替換 `--mode baseline`／`--mode joint`；每次使用新輸出目錄。2 MS/s 對照使用 `--rate 2000000 --frames 160`。DL SNR 命令只控制 DL；不要將 40 dB 標成 UL 或感測實測 SNR。

## 感測正負對照

用上述 prepare 命令建立**另一個新目錄**，在 sim-run 前設定以下其中一種條件。兩種不要混在同一輪。

移動目標正對照：第二個目標速度設 8 m/s，其他條件相同。這是模擬器的 Doppler 相位模型，不是實體物體移動量測。

```bash
python3 - "$RUN" <<'PY'
from pathlib import Path
import sys, yaml
for role in ('BS', 'UE'):
    p = Path(sys.argv[1]) / (role + '.yaml')
    cfg = yaml.safe_load(p.read_text())
    cfg['simulation']['targets'][1]['velocity_mps'] = 8.0
    p.write_text(yaml.safe_dump(cfg, sort_keys=False))
PY
```

舊式回波正規化負對照：兩個目標保持靜止，刻意恢復造成增益變動的模型。這組預期應暴露假警，不能列為可用實驗設定。

```bash
python3 - "$RUN" <<'PY'
from pathlib import Path
import sys, yaml
for role in ('BS', 'UE'):
    p = Path(sys.argv[1]) / (role + '.yaml')
    cfg = yaml.safe_load(p.read_text())
    cfg['simulation']['sensing_snr_control_enable'] = True
    p.write_text(yaml.safe_dump(cfg, sort_keys=False))
PY
```

修改後以實際 `BS.yaml`／`UE.yaml` 為準；這兩個手動片段不會更新 prepare 當下的 `preparation.json`，需一併保存差異。隨後執行同樣的 sim-run 與 analyze。

## 驗證範圍

MTI-off 的既有近距離目標檢出問題未包含在此次修正：本次兩個靜態目標配置中，預設 CFAR 仍只報出較遠的一個，Pd=50%。MTI-on 靜態假警為 0 不代表兩個靜態目標均已檢出，也不代表硬體感測性能通過。現場請分別量測 MTI-off 靜態檢出、MTI-on 移動檢出與無目標假警。

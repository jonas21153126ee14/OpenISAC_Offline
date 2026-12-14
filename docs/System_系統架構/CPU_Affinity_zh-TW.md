# BS／UE CPU 自動分配

Linux 直接執行 `./BS`、`./UE` 預設使用自動模式。BS、UE 各自在自己的電腦，從啟動時允許的 CPU 中保留 **2 個實體核心及其所有允許的 SMT／超執行緒**，供系統與其他程式使用。

```yaml
cpu_cores:
  affinity_mode: auto
  reserved_physical_cores: 2
```

依各實體核心群組中最小的「允許邏輯 CPU 編號」排序，保留前 N 組。auto 忽略既有 `main_cpu_core`、各 `*_cpu_cores` 及感測通道的 `rx_cpu_core`／`processing_cpu_core` 固定編號。

BS 在扣除系統保留後還有至少 3 個實體核心時，將其中 1 組留給 `bs_modulation`，符號生成執行緒綁在該組第一個邏輯 CPU；該組其他 SMT sibling 也不分給背景工作。logger、UHD、感測、最佳化及其他 BS 執行緒使用剩餘的 `background` 集合，避免與符號生成競爭。同時仍完整保留原設定的系統核心。少於 3 個可用實體核心時採共用集合；UE 的 worker 配置及 manual 模式維持原規則。

UE 解調與 LDPC 每池 worker 數為 `clamp(可用實體核心數 / 4, 1, 4)`，整數除法，核心數先扣除保留數。BS 保留原有處理管線。這不表示每個核心都必須滿載。

LDPC 解碼器在設定 SIMD 批次大小後會重新初始化所有解碼狀態，避免新增 worker 各自的首個封包使用未初始化的狀態。浮點與 int16 建構路徑均套用。

外部 `taskset`／cpuset 的限制仍會遵守。CPU 拓樸不完整或保留後沒有剩餘核心時，程序會在建立背景執行緒前報錯退出；可降低 `reserved_physical_cores`（允許 0）或調整啟動的 CPU 集合。程式只限制自身 CPU 使用，不修改系統服務、IRQ 或全機 isolation 設定。

## 手動與 isolate 相容

`affinity_mode: manual` 使用原有 YAML 核心編號與 worker 列表長度，忽略保留數；空列表的 worker 數維持 1。`-1`、未指定的執行緒會明確恢復啟動時的 CPU 集合，不再繼承父執行緒的單核限制。超出啟動 CPU 集合的手動編號會告警並退回啟動集合。

`OPENISAC_CPU_AFFINITY=auto|manual` 優先於 YAML。`isolate_cpus.py run`、網頁隔離啟動與隔離 benchmark 明確傳入 `manual`，保留既有隔離核心配置。

## 驗證

啟動日誌 `[CPU affinity]` 列出 `allowed`、`reserved`、`application`、`actual`、`modulation`、`background`、UE worker 數，以及綁核執行緒的 TID。`application` 是允許的總集合，`actual` 是啟動主執行緒使用的集合。硬體驗收須在相同取樣率／負載下比較正確 UDP 吞吐、queue drop、underflow／overflow 及系統操作反應；軟體模擬不代表實體 N310 效能。

```bash
cmake -S . -B build -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build --target BS UE ChannelSimulator CpuAffinityUnit LdpcWorkerStartupUnit -j3
ctest --test-dir build -R 'CpuAffinity|LdpcWorkerStartup' --output-on-failure
python3 -m unittest discover -s tests -p test_cpu_affinity_launchers.py -v
python3 tests/cpu_affinity_startup.py --build build --output /tmp/new-cpu-startup
python3 tests/cpu_affinity_sim.py --build build --output /tmp/new-cpu-auto --recovery
python3 tests/cpu_affinity_sim.py --build build --output /tmp/new-cpu-manual --mode manual
python3 tests/cpu_affinity_sim.py --build build --output /tmp/new-cpu-fixed --fixed
```

模擬測試僅啟動 software radio，使用 2 MS/s、固定增益 AWGN（noise power -100 dBFS）；恢復測試使用模擬器目標 SNR 50 → -30 → 50 dB，確認 reset 後恢復。`--target-snr 50` 可另測模擬器逐區塊 SNR 縮放。`result.json` 保存命令、設定、每執行緒 affinity 取樣、逐位元組正確封包數、重複／順序錯誤、日誌事件統計及分項 pass/fail；輸出目錄必須不存在。

冷啟動單元測試以非零 allocator 初值檢查未初始化狀態；若安裝的 AFF3CT 只有 SSE2 且缺少 int16 SIMD 運算，該項測試明確標為 Skipped，不視為 int16 驗證通過。

## 高取樣率的期限檢查

2 MS/s 通訊回歸不能替代 61.44 MS/s、BS 即時 RD、D 高階星座的運算期限測試。`ChannelSimulator` 的共享記憶體會反向限制傳送速度，且 pacing 會額外等待；設定 61.44 MS/s 不代表每秒實際完成同等空中資料量。

```bash
python3 tests/bs_realtime_sim.py --build build --output build/data/new-d-auto --group D-dynamic --seconds 30 --record-events
python3 tests/bs_realtime_sim.py --build build --output build/data/new-q-auto --group Q --seconds 30
```

此測試以 5 個啟動核心、auto 保留 2 核，啟用 100-symbol CPI、stride 20、RD backend、Rmin=6 的 monostatic CSI 最佳化與下行公告，UL 保持關閉。可用 `--bs-cpus`、`--mode manual`、`--sample-rate 30720000` 做對照；實際 YAML 與原始日誌保存在各 run 目錄。

`logging.modules.mod_profiling: info` 同時印出平均、p99、最大運算時間與 `Deadline misses`。115200 samples 在 61.44 MS/s 的期限是 1.875 ms；30.72 MS/s 是 3.75 ms；100 MS/s 是 1.152 ms。時間涵蓋幀生成與 TX capture 準備，不含等候佇列空位、背景寫檔或硬體送出，因此不能取代硬體 underflow／掉幀檢查。結束時 `Modulation summary` 包含不足 434 幀的最後一批。`TX active plan_id` 表示配置已隨完整 TX frame 送出，僅有 `staged` 不足以判斷 D 已生效。`--record-events` 額外保存 BS／UE 實際啟用事件；測試會將任何啟動掉幀保留在全程判定中，標示 PARTIAL，不會混入乾淨通過。

### 調變延遲與備援幀

最佳化背景執行緒在公告新 plan 前準備縮放星座快取與純 idle 備援波形。一般調變直接接收已準備的快取；舊 ARQ plan 未命中時仍同步重建以維持配置正確。洗牌保留原 SplitMix64／Fisher–Yates 的逐點序列，在支援 128-bit 整數的編譯器以乘法與一次修正取代可變除法。

TX 佇列耗盡時，使用**最後完整送出幀所攜帶的**純 idle 備援，保留 sync、pilot、DC-null、當前 plan 與精確感測參考。備援不含 UDP payload 或配置公告，不會重送舊封包或提前啟用候選 plan；仍依實際 air-frame sequence 與時間戳送出。每個成功備援幀記錄 `tx_idle_fallback`，結束時 `TX continuity summary` 記錄總數。備援本身不建立一般 TX payload capture；其發生區間必須由事件識別，不得把重複的 idle 波形當成全新的獨立符號樣本。

備援只能吸收 producer 的短暫延遲。持續算力不足仍會延後通訊、降低 goodput；TX 執行緒、NIC 或 UHD 自身停頓仍可能 underflow。超時與備援事件不會被隱藏，不能據此宣稱 N310 即時驗收通過。

`IdleTxFallbackUnit` 核對備援 IQ／感測參考、CP、DC、導頻、功率、plan 壽命與原 PRNG。`tests/modulation_resilience.py` 驗證三種取樣率及逐封包內容；`--stall-us 50000` 在第 2048、4096、6144 個生成幀各延遲 50 ms，需以 `-DOPENISAC_ENABLE_TIMING_FAULT_INJECTION=ON` 編譯。此測試選項預設關閉，注入只在 simulator backend 生效；正常測試要求零超時、零備援，注入測試另外判定封包、動態配置、感測與最後一次故障後持續收發，保留注入造成的超時計數。`udp_packets.json` 保存送收 SHA-256、長度與接收時間，結果另列封包延遲；此預設工作負載為每秒 10 個 1040-byte UDP 封包，不是滿載 LDPC 吞吐驗收。

感測重新對齊時，RX 幀使用實際開啟串流的 generation，不能在接收結束才套用新 generation；配對執行緒等待 TX 返回後也會重新檢查 RX generation。尚未確認共同起點的 RX 幀會先排空，避免啟動舊幀被當成新串流資料而誤報序號不匹配。

2026-10-11 VMware 驗證（各組執行 65 秒，非 65 秒全速無線時間）：正式 build 已關閉故障注入。30.72／61.44／100 MS/s 的生成超時為 0/10970、1/16489、6/21028，正常組未動用備援，1543/1543 UDP 封包正確且感測連續。各取樣率另注入三次 50 ms 延遲，分別啟用 3／15／26 個備援幀，1542/1542 封包正確，最後故障後仍有成功封包，無感測取樣缺口或序號不匹配。三項單元測試及 10 組歷史波形 hash 全部通過；230 個來源檔案的本機／VMware SHA-256 一致。整體判定為「零超時目標部分通過，收發與感測連續性通過」，未驗證 N310 或滿載 LDPC。證據：`D:\SDR\Experiment Result\Modulation_Resilience_20261011\verification.json`；初次測試的 PARTIAL 結果一併保留。

D 的閒置符號改為依子載波批次產生，再放回原 payload RE；每個子載波的隨機序列、星座、功率、pilot、sync 不變。配置標記及數位 backoff 只在 plan 改變時重算。UDP 時間戳隨 encoded packet 一起入列，公告與重送不再誤取另一封包的時間戳；關閉 profiling 並不是此問題的修復方式。

Monostatic 公告幀的公告內容仍使用原有 QPSK，但剩餘 idle RE 與感測 metadata 維持當前 D plan，避免每次公告都變成 `plan → none → plan`，反覆清除尚未完成的 CPI。`--record-events` 會比對感測 plan 邊界數與實際配置啟用次數；可再加 `--record-sensing` 保存有限數量的完整 100×1024 RD CPI，檢查配置、100 個符號連續性、有限數值、40 m 靜止模擬目標峰值及 recorder 掉幀。此選項會啟用 channel capture（RD 記錄所需）並關閉 range view 裁切；未錄到有效 D CPI 必須判為 PARTIAL。

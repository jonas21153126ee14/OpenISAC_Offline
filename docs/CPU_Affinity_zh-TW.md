# BS／UE CPU 自動分配

Linux 直接執行 `./BS`、`./UE` 預設使用自動模式。BS、UE 各自在自己的電腦，從啟動時允許的 CPU 中保留 **2 個實體核心及其所有允許的 SMT／超執行緒**，供系統與其他程式使用。

```yaml
cpu_cores:
  affinity_mode: auto
  reserved_physical_cores: 2
```

依各實體核心群組中最小的「允許邏輯 CPU 編號」排序，保留前 N 組。其餘 CPU 交由 Linux 排程；auto 忽略既有 `main_cpu_core`、各 `*_cpu_cores` 及感測通道的 `rx_cpu_core`／`processing_cpu_core` 固定編號。主程式、logger、UHD 建立的執行緒與後續 worker 都從此應用程式 CPU 集合啟動。

UE 解調與 LDPC 每池 worker 數為 `clamp(可用實體核心數 / 4, 1, 4)`，整數除法，核心數先扣除保留數。BS 保留原有處理管線。這不表示每個核心都必須滿載。

LDPC 解碼器在設定 SIMD 批次大小後會重新初始化所有解碼狀態，避免新增 worker 各自的首個封包使用未初始化的狀態。浮點與 int16 建構路徑均套用。

外部 `taskset`／cpuset 的限制仍會遵守。CPU 拓樸不完整或保留後沒有剩餘核心時，程序會在建立背景執行緒前報錯退出；可降低 `reserved_physical_cores`（允許 0）或調整啟動的 CPU 集合。程式只限制自身 CPU 使用，不修改系統服務、IRQ 或全機 isolation 設定。

## 手動與 isolate 相容

`affinity_mode: manual` 使用原有 YAML 核心編號與 worker 列表長度，忽略保留數；空列表的 worker 數維持 1。`-1`、未指定的執行緒會明確恢復啟動時的 CPU 集合，不再繼承父執行緒的單核限制。超出啟動 CPU 集合的手動編號會告警並退回啟動集合。

`OPENISAC_CPU_AFFINITY=auto|manual` 優先於 YAML。`isolate_cpus.py run`、網頁隔離啟動與隔離 benchmark 明確傳入 `manual`，保留既有隔離核心配置。

## 驗證

啟動日誌 `[CPU affinity]` 列出 `allowed`、`reserved`、`application`、`actual`、UE worker 數，以及綁核執行緒的 TID。硬體驗收須在相同取樣率／負載下比較正確 UDP 吞吐、queue drop、underflow／overflow 及系統操作反應；軟體模擬不代表實體 N310 效能。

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

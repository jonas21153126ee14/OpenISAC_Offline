# UHD 頻率重置整合測試

測試直接編譯專案 `src/UhdBackend.cpp`，連結系統真正的 `libuhd`，透過
`radio::make_device()` → `uhd::usrp::multi_usrp::make()` → 測試裝置執行。
不使用 OpenISAC `SimBackend`，也不複製 `RfStateRestorer` 的實作。

## 執行

需要 Linux、C++17 編譯器、CMake、Python 3 與 UHD development headers/library。
在專案根目錄執行（不需要 USRP）：

```bash
python3 tests/uhd_rf/run_regression.py --output "$PWD/build-rf-regression"
```

只執行正式版本的測試：

```bash
cmake -S tests/uhd_rf -B build-rf-test -DCMAKE_BUILD_TYPE=Debug
cmake --build build-rf-test -j2
UHD_LOG_CONSOLE_LEVEL=error ctest --test-dir build-rf-test --output-on-failure
```

使用主專案 CMake 時，可加入 `-DOPENISAC_BUILD_UHD_RF_TESTS=ON` 將
`UhdRfIntegration` 納入 CTest；此選項預設關閉，不影響正常 BS/UE 建置。

## 模型與判定

- 裝置的實際 RF/gain 狀態與 UHD property-tree 快取分離。故障控制先證明
  設定 2.4 GHz 後，RX bandwidth 重置令 RF 變成 2.5 GHz，UHD 仍讀回 2.4 GHz。
- 兩個 RFIC，各有兩個通道；每個 RFIC 的 TX/RX 在 bandwidth 重置時一起
  丟失頻率與 gain。RFIC reset 保留 FPGA DSP 與 UHD 快取。
- 為涵蓋可能的 master-clock 重初始化，rate setter **每次**重置兩個 RFIC。
  這是保守故障注入，不代表 N310 每次改取樣率都必然重置。
- 調頻模擬 1 Hz coercion，gain 模擬 0.5 dB coercion；調頻會清除該通道 gain，
  用以檢查「先恢復 frequency，再恢復 gain」。這些是測試參數，不是 N310 規格。
- 驗收使用獨立裝置狀態，檢查 RF、DSP、gain，絕不只看 UHD readback 或成功日誌。
- 15 個案例涵蓋 BS TX 後啟動 sensing RX、UE RX 後啟動 uplink TX、四種重置入口、
  舊初始化順序、四通道、追蹤 `POLICY_NONE`、coercion、裝置共用/隔離、未設定通道、
  恢復例外、固定 seed 的 200 次重配置、100 次追蹤與 100 次重置併行。
- mutation runner 在輸出目錄產生 6 個故障版本：全部停用恢復、分別刪除四個
  rate/bandwidth 恢復入口、保存未解析的調頻要求。每個版本必須編譯成功、跑完
  全部案例、且指定案例確實 FAIL；編譯失敗或程式崩潰不算成功攔截。
- `report.json` 保存版本、來源 SHA-256、各案例結果；正式原始碼不會被修改。

## 官方原版完整 BS/UE 啟動測試

`OriginalAppRfModule.cpp` 將同一個 `RfFaultDevice.hpp` 模型建置成 UHD 模組。
透過單次執行的 `UHD_MODULE_PATH` 載入，不修改／替換 BS、UE 或 libuhd。
`run_original_app.py` 強制檢查官方 V1.2 revision
`d3cdb0d1fa57d4b70b27aa4a95dcbc7491d0dcb6` 與乾淨的 Git 工作樹。

```bash
git clone --depth 1 --branch V1.2 https://github.com/zhouzhiwen2000/OpenISAC.git /tmp/OpenISAC_V1_2
cmake -S /tmp/OpenISAC_V1_2 -B /tmp/OpenISAC_V1_2/build -DCMAKE_BUILD_TYPE=Release
cmake --build /tmp/OpenISAC_V1_2/build --target BS UE -j2
cmake -S tests/uhd_rf -B build-rf-test
cmake --build build-rf-test --target OpenIsacRfAudit -j2
python3 tests/uhd_rf/run_original_app.py \
  --original /tmp/OpenISAC_V1_2 --binaries /tmp/OpenISAC_V1_2/build \
  --module "$PWD/build-rf-test/libOpenIsacRfAudit.so" \
  --output "$PWD/build-original-rf-audit" --seconds 8
```

原版 BS/UE 建置仍需要其正常的 AFF3CT、FFTW、yaml-cpp、ZeroMQ 等依賴。
Python 需要 PyYAML。外部 build 目錄缺少原版相對路徑 LDPC 資源時，runner
只會建立指向官方 `.alist` 的連結，並檢查內容雜湊。

只驗證正常初始化時，在上述 runner 命令加入 `--reset-mode none`。
此模式關閉 rate／bandwidth 重置，以及模型額外注入的調頻清除 gain 行為；
不修改原版 BS／UE 的初始化順序。`--reset-mode both` 是原有故障對照套件的預設。
需重新建置 `OpenIsacRfAudit`，以保存結束前直接讀取的 UHD property-tree RF/DSP。
正常模式要求已設定 channel 的 YAML 頻率、模型 RF 狀態與最終 UHD property 回讀相符、
DSP 偏移為零、所有注入開關關閉、reset 次數為零，且完整進入收發 loop 並正常退出。
這是無故障模型中的設定一致性驗證，不能推論實體 N310 是否會觸發 RFIC 重置。

測試目前系統時，將 `--original` 換成 `--current <工作區>`，並提供
`--build-source <該二進位的建置來源目錄> --reset-mode none`。
runner 會核對 CMakeCache 與全部 `src/`、`include/`、CMakeLists.txt 的 SHA-256，
使用目前雙 N310 Recording 模板，保留同步機制設定，另加入 BS 同時啟用 sensing／uplink 的第五種情境。
測試副本僅改成虛擬裝置、loopback 網路、不綁定 CPU、關閉錄製及各情境的功能開關。
此處仍只驗證 RF 設定，不能驗證實機共用 RX channel、同步成功或 UDP 解碼。
可用 `--frequency-hz 3500000000` 或 `--frequency-hz 5000000000` 指定測試載頻，
仍須使用 `--reset-mode none`；未指定時維持 2.4 GHz，正式部署 YAML 不會被改寫。

四種案例為 BS sensing、BS duplex、UE 僅接收下行、UE duplex，每種各跑
「不重置」與「bandwidth 重置」。設定由官方 X310 duplex 模板衍生，改用
測試裝置、30.72 MS/s、30.72 MHz 頻寬、2.4 GHz、內部時鐘、loopback 網路
及不綁定 CPU；原版沒有 N310 模板。原始 `.cpp/.hpp` 和官方模板保持不變。

驗收必須進入實際 RX loop，BS 還需呼叫 TX send，且 SIGINT 後正常退出。
RX 提供零 IQ、BS 注入本機測試 UDP，僅用來運行真正啟動與串流程式路徑，
不驗證 BS/UE 通訊、同步成功、BER 或類比 RF。每次硬體設定與串流操作的
RF/DSP/gain、快取與樣本計數均保存在 `rf_audit.jsonl`。
`frequency_correct` 是原版是否維持正確頻率；`accepted` 只是實驗是否符合
預期結果。原版頻率 FAIL 被成功重現，絕不解讀成原版頻率 PASS。

## 覆蓋範圍

這是 **實際 OpenISAC UHD backend + 實際 libuhd + RFIC 故障模型**。
虛擬裝置使用 UHD 的 property-tree 裝置介面，因此不執行 N310 的 RFNoC/MPM
專用路徑、FPGA、PLL、ADC/DAC、網路傳輸或真正射頻；streamer 只驗證建立流程，
不產生 IQ。初始化呼叫序列對應 BS/UE/sensing 原始碼，未啟動完整 BS/UE engine。
它證明已建模故障下的後端恢復行為，無法取代最後的實機載頻量測。

故障模型依據 UHD v4.9.0.0，revision
`006d7f7646fb66f2ae635cb44ef6442a6ad4fba7`：

- [MPM 重初始化會丟失 frequency/gain](https://github.com/EttusResearch/uhd/blob/v4.9.0.0/mpm/python/usrp_mpm/dboard_manager/magnesium.py#L346-L360)
- [AD937x 預設 2.5 GHz 與 RF 初始化](https://github.com/EttusResearch/uhd/blob/v4.9.0.0/mpm/lib/mykonos/ad937x_device.cpp#L294-L300)
- [UHD bandwidth setter](https://github.com/EttusResearch/uhd/blob/v4.9.0.0/host/lib/usrp/dboard/magnesium/magnesium_radio_control.cpp#L369-L445)

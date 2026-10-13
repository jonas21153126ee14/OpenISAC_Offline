# UE 即時多星座監看

viewer 需一起更新 `scripts/plot_const.py`、`scripts/constellation_stream.py`、
`scripts/constellation_reference.py`。2026-09-22 的縮放、參考點與子載波表格修改
僅影響 Python；若 UE 已能送出分類子圖，不需要重新編譯 BS／UE。
首次從舊版單段 IQ 升級時，才需更新並重新編譯 UE：

```bash
# 在專案根目錄；既有 build 已完成 CMake 設定
cmake --build build --target UE -j2
python3 scripts/plot_const.py --host 127.0.0.1 --port 12346
```

沿用專案的 NumPy、PyQt6、pyqtgraph、pyzmq 依賴。連線位址可在視窗修改；
`--interval-ms` 預設 50。BS 與 UE 的既有無線、同步及 Power Control 配置照常使用。

## 畫面

- 每種確認收到的 payload 星座各一圖，包含全部 16 種 QAM／APSK 變體。
- 預設為原始等化 IQ；勾選 Normalize 後，逐點除以當時配置功率的平方根。
- 彩色小點是實收 IQ；白色「＋」是與 C++ 調變器一致的理想位置，可關閉。
  全部 16 種都有參考點。原始 IQ 若混有不同配置功率，白點以配置功率中位數為代表，
  標籤註明參考功率；勾選 Normalize 後，各點與白點使用共同功率尺度。
- 實收點預設 5 px、理想點 3 px，白色「＋」置於實收點上方；Received size／Ideal size
  可調整大小。256QAM 實收點使用橘色。
- 滾輪縮放與拖曳範圍不會被刷新、換方案或切換 Normalize 重設。Expand 開啟可拉大、
  最大化的獨立視窗，也可只看一個實際收到的 FFT bin。
- 標籤顯示實際取樣的 FFT bin（超過 8 個時以滑鼠提示列出），以及 `RMS(IQ/√P)`。
  獨立視窗另顯示所選 bin 的樣本數與 RMS；這是接收幅度診斷，不是解碼成功率，
  也不會把收到的 IQ 強行放大以吻合理想位置。
- Fit views／Fit 99.5% 重新調整座標，涵蓋 99.5% 樣本與理想點；不會刪除離群值。
  獨立視窗的 Fit all 可將所有樣本納入。切換正規化後需要重新取景時按 Fit views。
- Pause display 凍結目前畫面，接收仍繼續；Resume display 回到最新資料。
- 每類使用固定 4,096 格的循環緩衝區，未滿時加入新點；滿後只覆蓋最舊點。
  換方案不清空，也不重建圖框。兩秒未更新標記 Frozen，圖仍保留。
- 所有模式都保留跨方案樣本；標籤顯示方案數與最新方案，提示列出參與方案。
  每點保有自身配置功率，Normalize 逐點正規化；原始 IQ 可能同時包含不同功率。
- Clear history 清除子圖；只有之後的新資料可重新建立，重播的舊快照不會復活。
- 同端點重連保留圖；換端點或 UE 重啟清除工作階段。關閉 viewer 不儲存歷史。
- 未分類總覽顯示抽樣的最後一個 OFDM symbol；舊 UE 只能顯示總覽。

256QAM 的「256」是理想位置數，不是收到 256 個樣本就能填滿全部位置。
樣本可能重複，或配置到的子載波較少。循環緩衝區跨方案保留觀察樣本，
但不補造未收到的點，也不代表解碼成功。A-64APSK 在本專案是內圈 16、外圈 48 個位置。

## 子載波對照

Subcarriers / overview 分頁顯示最近確認 payload 的星座配置與線性相對功率（非 dBm）。
下方表格列出每個 FFT bin 的星座名稱與功率，可依星座或 FFT bin 篩選；
配置圖滑鼠停留會顯示數值，點擊會選取該 bin。

FFT bin 是 UE 傳回的 0 起算索引，未做 fftshift；bin 0 是 DC。
Signed k 將上半部索引換成負頻率，例如 N=1024 時，bin 1023 對應 k=-1。
表格只列 UE 宣告的 data_indices；未列出的 pilot 等位置不猜測分類。
目前配置表與保留的歷史子圖可能屬於不同方案，應對照各自的方案 ID。

分類依有效 mini-header、封包選定的 plan 與 payload RE 邊界，不要求 LDPC 解碼成功。
控制、pilot、同步、idle 與未知 plan 不會冒充已分類 payload。沒有 payload 時，
看見總覽更新而子圖凍結是預期行為。frame 是 UE 本次執行的本機接收序號。

## 顯示串流 v1

同一個 ZMQ multipart 訊息包含三段：

1. 舊格式 FFT `complex64`，保留現有 viewer 讀取首段的相容性。
2. UTF-8 JSON：`format=openisac.constellation`、`version=1`、session、frame、time_ns、
   fft_size、catalog、data_indices、pilot_indices、allocation、groups。
3. 小端序 sample records：`uint32 subcarrier, float32 power, float32 I, float32 Q`，每筆 16 bytes。

groups 的 offset/count 以 sample 筆數計算；每組帶有 id、plan_id、plan_tag、frame、time_ns。
`plan_id=null` 表示一般 QPSK payload。allocation 的陣列對齊 data_indices，代表最後一包確認的配置；
保留子圖各有自己的 plan／來源時間，可能與目前 allocation 不同。

UE 每幀每類最多抽取 256 點，保留每類最新批次，以約 50 ms 的非阻塞串流發布。
所有已見種類都隨快照重送；viewer 依來源 frame 去重，不會把重送當作新接收。
這是抽樣監看，不是完整 IQ 錄製。

## 驗證

```bash
python3 -m unittest discover -s tests -p test_constellation_stream.py -v
# CMake 設定需包含 -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build build --target ConstellationDebugUnit
ctest --test-dir build -R ConstellationDebugUnit --output-on-failure
# 軟體模擬，output 必須是不存在的新目錄；需已建置 BS/UE/ChannelSimulator
python3 tests/constellation_sim_smoke.py --build build --output /tmp/constellation-fixed-test
python3 tests/constellation_sim_smoke.py --build build --output /tmp/constellation-qpsk-test --legacy
```

模擬測試覆蓋真實 BS→ChannelSimulator→UE 路徑、分類串流與解碼後 UDP payload；
不代表實體 N310 已完成驗收。

### 單向公告模式的 Qt 畫面測試

先在 viewer 主機啟動以下測試，再於 90 秒內在模擬主機啟動第二條命令。
同機測試可用 `127.0.0.1`；跨主機時改為模擬主機 IP。兩個 output 目錄都必須尚不存在。

```bash
# 終端 1：真正的 ConstellationWindow，以 Qt offscreen 渲染並儲存截圖
python3 tests/plot_const_live_check.py --host 127.0.0.1 --port 22346 --output /tmp/plot-const-viewer
# 終端 2：純軟體 BS/UE，關閉 Uplink；第 12 秒停止 payload 7 秒
python3 tests/constellation_sim_smoke.py --build build --output /tmp/plot-const-simulation --seconds 40 --announce-only --pause-payload-at 12 --pause-payload-seconds 7
```

viewer 測試逐筆核對配置、原始／正規化散點與方案切換後的循環覆蓋，並檢查凍結、恢復、
斷線保留、同端點重連及清除。`result.json` 記錄結果；PNG 保留原始、正規化、凍結與斷線畫面。
此測試不修改 viewer 的已存連線設定，也不啟動實體射頻。

### SNR 降低與恢復

```bash
# Linux 軟體模擬；output 須為新目錄，約三分鐘完成
python3 tests/constellation_snr_sweep.py --build build --output /tmp/constellation-snr
# 在具備 PyQt6、pyqtgraph、NumPy、pyzmq、Matplotlib 的主機重播正式 viewer
python3 tests/render_constellation_snr_sweep.py /tmp/constellation-snr
```

先於 40 dB 同步，依序測試 40、30、25、20、15、10、0、-10、40 dB。
每點等待 3 秒，注入 12 秒的已知 UDP（每秒 10 包），再等待 2 秒收完。
成功率是完整內容比對正確且未重複的 UDP／注入 UDP；錯誤輸出及未收到均不算成功。
`returned_body_ber` 僅統計有返回且長度正確的 payload body，排除未收到的封包，並非全鏈路 BER。

沿用 ChannelSimulator 的 target SNR 控制，同時影響下行與 monostatic 接收；BS 仍只用
monostatic CSI，沒有 UE CSI 回報或 ACK。結果是該配置的軟體量測，不是所有星座共用的 SNR 門檻。
低 SNR 若仍可確認標頭與方案，子圖會顯示較分散的 IQ，即使 payload 內容錯誤；
無法確認時保留舊圖並標記 Frozen。重播截圖使用原始 multipart 資料，不補造缺失的接收點。

### UE RX gain 與星座中心顯示

`plot_const.py` 上方新增 **UE RX gain**：Host 指向 UE，Control port 預設 **10001**（與 constellation 資料埠 12346 不同）。輸入 dB 後按 `Set RX gain`，後端限制至硬體範圍，再顯示硬體 readback；單純連線不會改增益。手動設定會暫停 UE AGC 與搜尋增益掃描，`Restore configured AGC` 恢復 YAML 所指定模式。模擬器不支援硬體 gain，畫面明示 unsupported；舊 UE 未提供控制回覆時會提示重新編譯。

detail 的 `mean(IQ/√P)` 顯示實際樣本中心，不會將接收點強制平移回中心。

### Idle 星座快取方法與計時

BS 固定使用已優化的重建縮放快取：plan 更新時，每個子載波只計算一次 √P，
以 double 乘法建立 float 星座快取，生成符號時直接查表。已移除共用表實作與
`power_control.idle_symbol_method` 切換設定，無須新增 YAML 選項。
動態功率／星座分配仍正常更新快取。此實作處理 BS 的 idle／sensing 資料符號；
實際 payload 編碼或接收器不變，DC、導頻及同步位置不消耗 idle 序列。

`IdleSymbolBenchmark` 使用實際 `IdleConstellationSequence`，分開量測 configure 與
fill_symbols，並直接量測每 1、16、256、1536 幀更新 plan 的總耗時。`tests/idle_cache_ab.py`
以固定 VMware CPU 重複計時，可用 `--baseline` 對照封存的原版快取執行檔並檢查輸出 hash；
選擇 `--simulate` 再執行一次固定快取法的 100 MS/s、Range FFT=4096、動態 BS／UE／ChannelSimulator
測試，保存封包、兩端 plan 啟用、RD、DC 留空及 modulation deadline 檢查。
benchmark 的 1007×93=93651 個 idle RE 使用目前 DC-only frame 配置；從 live stream
匯入的 12 個動態 plan 只包含 data bins，未輸出的 DC 與 16 個 pilot 填 QPSK/P=1。
配置時間包含 label shuffle。原版對照可使用修改前的 header 與 library，
以 `OPENISAC_IDLE_LEGACY` 編譯同一個 benchmark；新版快取法已移除逐點重算 √P。
這些是 VMware 的軟體計時，不能代表 N310 的持續即時串流能力。

2026-10-10 固定方法前的六輪 A/B 測試，動態配置的 configure／完整 idle frame 時間中位數分別為：
原版快取 0.992／0.334 ms、新快取 0.540／0.337 ms、共用表 0.487／0.711 ms。
此處「中位數」是六輪各自平均耗時的中位數。直接量測每 1536 幀更新一次時，
新快取／共用表每幀總耗時為 0.339／0.727 ms；每 1、16、256 幀更新的實測也以新快取較快。
依此結果固定使用已優化的縮放快取；以上共用表數字保留作歷史對照。

### 中心留空的 1024 FFT 模擬設定（目前選用）

`config/DC_Null_1024_Sim/BS.yaml` 與 `UE.yaml` 使用 30.72 MS/s、1024 FFT、128 CP，間距維持 30 kHz。`ofdm_frame.dc_null_active_subcarriers: 1023` 只將 bin 0 留空，其他 bin 與 16 個導頻維持原位置；有效頻率為 k=−512…−1、1…511，共 1023 個位置（16 個導頻、1007 個資料位置）。bin 512 是唯一的 Nyquist bin，圖中以 −15.36 MHz 標示，不與 +512 分別放置資料。CFO 訓練週期恢復為 16 samples。

`dc_null_active_subcarriers` 等於 `fft_size-1` 時使用上述「只排除 DC」模式；其他非零值須為小於 FFT 的偶數，使用正負對稱頻帶。省略或設為 0 時保留舊完整頻率配置。BS／UE 必須使用一致的設定。

只排除 DC 時，沒有額外空白頻帶可估計雜訊，因此 SNR 診斷改由 CP 支撐範圍外的通道脈衝樣本估計，去除缺失 DC 參考造成的共同常數項；此計算只用於 SNR，不修改接收 IQ 或有效子載波通道估計，也沒有加性 DC 補償。

`tests/dc_null_sim.py` 預設測試此 1024 FFT 配置。既有 `config/DC_Null_2048_Sim` 保留作為另一配置，測試時用 `--layout symmetric` 選取。

#### 動態分配的取樣率／Range FFT 矩陣

`config/DC_Null_1024_Dynamic_Sweep/` 提供 30.72、61.44、100 MS/s 與 Range FFT 1024、2048、4096 的九組 BS／UE 設定。FFT 固定 1024、CP 固定 128 samples、DC-only 設為 1023；子載波間距分別為 30、60、97.65625 kHz。BS 依 monostatic CSI 執行 RF 模式的功率／星座最佳化，再經下行公告由 UE 套用；不使用 uplink、UE CSI 或 ACK。minimum average constellation rate 為 6，不是實測 goodput 保證。

`tests/dc_null_dynamic_sweep.py` 用實際 BS／UE／ChannelSimulator 測試逐封包 byte-exact UDP、兩端共同啟用至少兩個 plan、已分類資料星座、TX bin 0 為零及 runtime RD；不以 YAML 的 enabled 旗標代替動態啟用證據。測試沿用 `bs_realtime_sim.py` 的 CPU 分隔方式，BS 保留兩個系統核心；其他程式跑在另一組 CPU。`--resume` 只保留已完成的結果，不自動重測或移除失敗。錄製步距設為 1，避免與每批 CPI 的起始 frame 相位不相容而漏掉所有 sensing batches。

測試固定注入 UE RX DC −0.04+0.02j、AWGN −65 dBFS、TX RMS 0.05；BS sensing 使用靜止 40 m 目標，MTI 關閉以保留零都卜勒目標。模擬器將距離延遲四捨五入成整數 samples，RD 峰值須對照實際量化後距離。Range FFT 只改變輸出格點，不增加 occupied bandwidth。模擬具有背壓，不能用 PASS 宣稱實體 N310 達到指定即時取樣率。

`tests/plot_dc_null_dynamic_sweep.py` 產出完整矩陣表、實際 RD 的距離剖面與動態 bin 512 星座，並將已記錄的 modulation deadline misses 納入最終判定；原判定另存 `result_before_timing_review.json`。所有啟動／運行錯誤保留於 `result.json`；有序號不匹配、空白幀或調變逾時等記錄時，整組仍標為 PARTIAL，即使封包、動態切換與 RD 個別檢查通過。

### 中心留空的 2048 FFT 模擬設定（保留選項）

`config/DC_Null_2048_Sim/BS.yaml` 與 `UE.yaml` 使用 61.44 MS/s、2048 FFT、256 CP，子載波間距維持 30 kHz。`ofdm_frame.dc_null_active_subcarriers: 1024` 選用 k=−512…−1、1…512；1024 個有效位置包含 16 個導頻及 1008 個資料位置。舊正頻率索引 0…511 搬至 1…512，舊負頻率索引 512…1023 搬至 1536…2047；導頻同步搬移。bin 0 與 513…1535 留空，同步、CFO 訓練與中途導頻也套用相同頻帶遮罩。此設定省略或為 0 時保持原本完整頻率配置。

接收器對有空白頻帶的已知參考使用有效子載波 LS 通道估計，避免除以零及完整頻帶平滑造成的邊緣偏差；沒有加性 DC 估計或扣除。空白 bin 0 沒有有效通道參考，其診斷圖使用等化前 FFT，不能用等化後的零值宣稱接收 DC 已消失。

`tests/dc_null_sim.py` 在 VMware/Linux 執行固定 16QAM、逐封包 byte-exact UDP、TX 空白頻帶及 recorder 檢查；`tests/plot_dc_null_results.py` 畫出錄製的 bin 0 原始 FFT 與 UE 分類為 16QAM payload 的 bin 512 樣本。圖中沒有重新置中；封包控制符號不混入資料星座。此測試範圍不包含動態最佳化或實體 N310。

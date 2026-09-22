# UE 即時多星座監看

更新 UE 與 `scripts/plot_const.py`、`scripts/constellation_stream.py`。
在既有 Linux 建置環境重新編譯 UE，再依原本方式啟動 UE：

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
- 子載波配置圖顯示最近確認 payload 的方案及線性相對功率，並非 dBm。
- 每類保留最近 4,096 點；同類換方案時重建點集。兩秒未更新標記 Frozen，圖仍保留。
- Clear history 清除子圖；只有之後的新資料可重新建立，重播的舊快照不會復活。
- 同端點重連保留圖；換端點或 UE 重啟清除工作階段。關閉 viewer 不儲存歷史。
- 未分類總覽顯示抽樣的最後一個 OFDM symbol；舊 UE 只能顯示總覽。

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

viewer 測試逐筆核對配置、原始／正規化散點與方案切換後的點集，並檢查凍結、恢復、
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

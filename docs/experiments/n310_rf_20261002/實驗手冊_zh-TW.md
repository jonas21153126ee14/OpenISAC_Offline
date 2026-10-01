# N310 RF 感測效能比較實驗手冊

實驗日期：2026-10-02｜編製日期：2026-10-01｜版本：1.2（QPSK 對 D2，共同最低 2 bits）

兩台 N310・BS 單基地感測＋UE 下行・約 5 m 走廊・角反射器・5 至 7 小時

**本手冊的目標：先確認 61.44 MS/s 能穩定錄製，再在相同硬體條件下，比較傳統純 QPSK 與星座／功率最佳化 D 的整體感測及通訊效能。**

執行優先順序：設備與資料有效 → 目標身分確認 → 純 QPSK 與 D 配對比較 → 通訊負載階梯 → 鄰近條件 → 移動探索。

本次建立的是操作文件、設定準備工具與凍結配置副本；沒有啟動 N310，沒有完成 61.44 MS/s 實機驗收，也沒有新的硬體效能結果。任何「PASS」均須註明是設定檢查、錄製完整性、通訊或感測統計哪一層。

## 0. 現場先看這一頁

| 順序 | 要做的事 | 進入下一階段的條件 |
|---|---|---|
| 1 | 固定 BS 天線、UE、椅子及量距基準 | 場景照片、位置、方向、距離都有紀錄 |
| 2 | 確認兩端 build、UHD、61.44 MS/s、CPU 與錄製 | 沒有持續空白幀、重置、掉幀或錄製遺失 |
| 3 | QPSK 短測，角反射器放入／取出 | 回波變化能對應角反射器，而非人體或牆面 |
| 4 | Q 組探索不同共同 TX gain | 找到偵測開始不穩、但系統仍有效的條件 |
| 5 | 凍結位置、增益、配置與分析規則 | 後續兩組只更換指定星座／功率配置 |
| 6 | 空場校準、獨立空場驗證、交錯兩組錄製 | 每次有完整 CPI、配置證據及 byte-exact 封包真值 |
| 7 | 當場抽查、補錄、備份 | 回家前確認資料可讀，而非只剩螢幕截圖 |

**三條停止條件：**角反射器無法與背景辨識；61.44 MS/s 持續產生無效 CPI；沒有足夠獨立空場資料驗證門檻。遇到任何一項，就回到對應診斷，不把失敗錄製加入正式平均。

**明天不需要追求全部做完。**最低成果是有效的 Q／D 配對原始資料與清楚的場地限制；完整成果才是兩組在相同誤警率下的比較與信賴區間。沒有觀察到改善也是可接受結果。

## 1. 只比較傳統設定與最佳化設定

本版依使用者決定，主實驗只保留 Q 與 D。原來 A／B／C／D 的設計用來拆解新增星座與功率配置各自的貢獻；明天的目標是比較兩種完整設定，不再安排 A、B、C。

| 組別 | 星座與功率 | 調變率 | 角色 |
|---|---|---|---|
| Q | 全部資料子載波固定 QPSK，均勻功率 | 2 bits/subcarrier | 傳統基準；正式參與空場、目標與通訊量測 |
| D2 | 開放全部 16 種候選星座，重新最佳化星座與功率 | 最低平均 2 bits/subcarrier；本次解實際為 2 | 最佳化方案；先凍結配置再錄製 |

**唯一主比較是 D−Q。**在相同頻寬、數位平均 TX 功率、RF gain、場景、CPI 與計算資源下，檢查感測可偵測性與實際 byte-exact 通訊表現。

本版 Q 與 D 的最低調變率要求相同，都是 2 bits/subcarrier。2026-10-01 重新求解的 D2 實際也全選 QPSK，平均調變率為 2。這是同一最低調變率要求與資源條件下的比較；實際 byte-exact goodput 與 PER 仍須量測，調變率約束不等於已保證實際吞吐。

本次 D2 選出 1024 個 QPSK，功率係數範圍為 0.906811 至 1.108325，平均為 1；Q 的功率係數全部為 1。因此本次凍結解實際比較的是功率配置。新增星座雖可選，卻未被選中，不能用本系列宣稱新星座有改善；也不能預設 D2 的實測感測必然更好。

Q 與 D 都使用同一個配置載入與 TX RMS 校準路徑。Q 的 `power_control.enabled=true` 只為明確套用全 QPSK、全 1 功率向量與保留一致 metadata；`optimizer_enabled=false`，沒有執行星座或功率最佳化。D 也先關閉即時 optimizer，載入已經求得的最佳化向量。這是固定波形／配置的比較，沒有把公告流程或控制開銷混進來。

準備器只接受 `--rate 2`。配置載入欄位 `minimum_average_rate` 與求解器欄位 `optimizer_minimum_average_rate` 均明確設為 2；後者在凍結錄製時不啟動求解。不能僅把 D6 的最低率標籤改成 2 而沿用舊向量。

## 2. 已有證據與明天不能預設成立的事

2026-09-29 VMware 的舊四組研究在 30.72 MS/s、靜止強弱雙目標下完成。6 bits 轉折點的 A／B／C／D 偵測率為 49.6%／56.0%／85.7%／88.1%；C／D 相對舊 A 的 RF 輸出 SNR 約增加 2.18 dB。

**舊 A 不是純 QPSK，因此 2.18 dB 不是 D 相對 QPSK 的增益。之前資料尚未完成本版 Q 對 D 的正式配對比較。**

明天改為 61.44 MS/s、5 m 走廊與一個角反射器，存在實體洩漏、多徑、硬體非線性與相位漂移，不能預期相同的輸入 SNR、轉折或增益。

附件只啟用重新求解的 `D_r2.json`，並保存 `D_r2.input.txt`、planner／來源雜湊與完整星座 catalog。求解使用與舊實驗相同的共同合成 CSI、1024 子載波、平均／峰值功率 1／4、100 個相干符號；通訊 BER 模型仍為非約束性模型，不是對真實下行 BER 的保證。它不是以走廊實測 CSI 求解，若後續改用實測通道，必須另開系列。Q 由工具產生全 QPSK、全 1 功率，不借用舊 A。

| 層次 | 本手冊交付時狀態 | 現場需要的證據 |
|---|---|---|
| 配置產生與靜態條件 | 提供 Q／D 專用檢查 | 配置、版本、雜湊 |
| N310 61.44 MS/s 串流 | 尚未執行 | actual rate／bandwidth／frequency 與有效錄製 |
| Q 對 D 下行與感測 | 尚未執行 | 配對 CPI、空場與 byte-exact 封包真值 |
| 等數位平均功率 | 目標 RMS 0.05 | 實際 TX metadata／診斷 IQ |
| 等天線端 RF 功率 | 無功率儀，尚未驗證 | 清楚標示限制 |
| 固定誤警率下的改善 | 尚未執行 | 獨立空場驗證、配對區塊與信賴區間 |

## 3. 場地佈置與 RF 接線

BS N310：RF0 TX/RX 接發射天線；同一 RF0 的 RX2 接感測接收天線。這是邏輯 channel 0 的兩個 antenna ports，RX2 不等於 channel 1。

UE N310：接在目前已驗證的下行接收 port，記錄實際 port 與 `downlink.rx_channel`。UE 不發射，不啟用 UL、ACK、ARQ 或 UE bistatic sensing。

```text
固定的 BS TX 天線  ------> 角反射器（走廊遠端）
固定的 BS RX2 天線 <------ 回波

固定的 BS TX 天線  ------> 固定位置的 UE RX 天線
```

發射與感測天線要有機械固定，避免正面彼此照射；調整間距、指向或現有遮擋以降低直達耦合。每次改天線位置都等於改場景，不能與之前的區塊直接混合。

角反射器優先放椅子上，使用不會晃動的固定方式並標記底座位置、朝向與高度。操作者放好後退離主照射區。手持只用於最初「放入／取出」辨認或最後探索，不能當成靜止精密比較。

空場定義是「同一椅子、同一位置、拿掉角反射器」，不是連椅子一起搬走。若要測第二個角反射器位置，椅子也移動了，該位置需要新的空場。

沒有衰減器時不做任何 TX 至 RX 同軸直連；接線前停止 TX。`tx_gain=0` 只是較保守的起點，並非已量測的輸出功率或絕對安全功率保證。兩個近距離天線的耦合仍要透過 ADC／IQ 與波形檢查。

## 4. 61.44 MHz 與 5 m 場地的可行範圍

名義解析度 ΔR ≈ c/(2B)。當有效占用頻寬接近取樣率時：

| 項目 | 30.72 MS/s | 61.44 MS/s |
|---|---:|---:|
| 名義有效頻寬 | 約 30.72 MHz | 約 61.44 MHz |
| 名義距離解析度 | 約 4.88 m | 約 2.44 m |
| FFT／CP | 1024／128 | 1024／128 |
| 子載波間距 | 30 kHz | 60 kHz |
| 含 CP 的 OFDM symbol 時長 | 37.5 µs | 18.75 µs |
| 100-symbol radio frame 時長 | 3.75 ms | 1.875 ms |
| stride 20 的感測採樣間隔 | 0.75 ms | 0.375 ms |
| 100 個所選符號的名義 CPI 尺度 | 約 75 ms | 約 37.5 ms |

表中 CPI 是所選感測符號的時間尺度，不是把 100 個連續 OFDM 符號當成 CPI。實際應由錄製的符號索引與時間戳核對；100 個完整 CPI 在 61.44 MS/s 理想連續情況約需 3.75 秒，啟動、同步、暖機及錄製開銷另外計算。

N310 在 master clock 122.88 MHz 下支援 61.44 MS/s。硬體標示最高瞬時頻寬 100 MHz，但不能只把現有 `bandwidth` 改成 100 MHz 就宣稱產生了 100 MHz 有效 OFDM 波形；也不能直接把現有 1024 個有效子載波用 122.88 MS/s 發送後，假設全部通過 100 MHz 類比通帶。[1]

本日先驗證 61.44 MS/s，不把 100 MHz 當臨場必做升級。Hamming 等窗函數會使主瓣變寬；`range_fft_size=4096` 可將格點插值到約 0.61 m，但實際解析度仍受約 61.44 MHz 頻寬限制。[2]

約 5 m 的目標只距零延遲約兩個原生 range bins。洩漏旁瓣或牆面回波仍可能重疊，增加頻寬不保證把它們完全分開。不可把 VMware 的「真值 ±2 bins」範圍直接搬來：在本場地它可能連零距離洩漏一起收入。

若 61.44 MS/s 不穩定，30.72 MS/s 只作故障對照或另立的低頻寬系列。兩種頻寬的雜訊、符號時長與 CPI 都不同，結果不能直接混成同一個 Q-D 比較。

## 5. 建議時程與縮減規則

| 工作 | 建議時間 | 必須留下的成果 |
|---|---|---|
| 設備、配置與高取樣率短測 | 60 至 75 分鐘 | build／UHD／設定／串流品質 |
| 目標辨識與共同距離校準 | 45 至 60 分鐘 | 場景照片、量距、空場及有目標資料 |
| Q 組 TX gain 探索 | 30 至 45 分鐘 | 轉折或未找到轉折的證據 |
| Q／D 正式比較及空場 | 60 至 90 分鐘 | 完整配對、封包真值、CPI |
| 共同通訊負載階梯 | 30 至 45 分鐘 | offered load／PER／goodput 曲線，或明確的未飽和結果 |
| 抽查、補錄、備份 | 45 至 60 分鐘 | 有效性表、資料清單與備份 |
| 額外時間 | 最多 45 分鐘 | 鄰近 gain 或移動探索擇一 |

本版主方案縮為 60 次、6000 CPI，約 4.5 至 6.25 小時的核心工作，剩餘時間用於補錄或探索。這是時間預算，不是初始化時間保證。

時間不足時保留 Q／D 主條件的完整空場與配對，先取消額外 gain／移動。若只有每組 3 至 5 段，照實報 pilot。低流量測試的 goodput 相同不代表兩種設定容量相同；若負載階梯沒做或未達瓶頸，就不下吞吐改善結論。

## 6. 前一天與開機後的準備

帶齊：兩台 N310 與電源、三支用途明確的天線及纜線、兩台主機或既有穩定部署、角反射器、固定支架／椅子、捲尺、地面標記膠帶、拍照工具及足夠資料儲存空間。量距起點固定在 BS 收發天線的共同參考位置，記錄天線間距。

主機保留至少兩個實體核心供系統使用。兩組採相同 auto affinity、相同 worker／CPU 或 GPU 後端、同一 build。記錄環境變數 `OPENISAC_CPU_AFFINITY`，避免它覆蓋 YAML。若目前 build 含 CUDA，保留並記錄已驗證的後端；不要把本手冊視為 CUDA／GPU 已驗收。

依目前來源重新確認 `symbol_offset`、數位 RMS 正規化、CPU 配置等功能確實編入兩端執行檔。不要只看 YAML 接受某個 key 就認定二進位使用了它。保存 BS／UE 各自 binary hash；兩個不同程式的 hash 本來就不同，應核對同一角色在所有 run 是否保持一致。

以下指令在 Linux 執行。Windows 工作目錄用於編輯與檢閱；真正執行 N310 的是已安裝 UHD 的 Linux 主機。不得執行 `ChannelSimulator` 或 `sim-run`。

```bash
# 每台主機各自填寫自己的絕對路徑；不要照抄別台的 build。
export RF_REPO=/absolute/path/OpenISAC_Offline_Power_Control
export RF_BUILD=/absolute/path/qualified_build
export RF_BUNDLE="$RF_REPO/docs/experiments/n310_rf_20261002"
export RF_DAY="$HOME/n310_rf_20261002"
mkdir -p "$RF_DAY"

uhd_config_info --version
uhd_find_devices
df -h "$RF_DAY"
lscpu
printenv OPENISAC_CPU_AFFINITY
sha256sum "$RF_BUILD/BS"     # BS 主機
# UE 主機改為 sha256sum "$RF_BUILD/UE"
```

N310 網路模式的主機 UHD 與設備軟體版本需相容且依官方要求匹配；保留 probe 輸出，不在正式量測中途更換 UHD、FPGA image 或 build。[1] 若要重建，使用現有專案已驗證的建置方式，完成後從 Q 短測重來。

每台主機只 probe 自己的設備。兩台獨立主機若使用相同私有 IP，必須確認是各自隔離的直連網段，不要把同 IP 的兩台 N310 接在同一共享網段。

```bash
export RF_DEVICE_ARGS='type=n3xx,addr=填入本機N310位址,master_clock_rate=122.88e6'
uhd_usrp_probe --args "$RF_DEVICE_ARGS" \
  > "$RF_DAY/uhd_probe.txt" 2>&1
```

內部時鐘可沿用已穩定的 independent-clock tracking；它不等於兩台 N310 具共同相位／時間基準。BS 單基地 TX／RX 在同一台設備，UE 只負責下行。不要為本次 no-UL 比較加入 GPSDO、UL ACK 或 joint CSI；只有現場原本已配置並驗證的外部時鐘才沿用。

## 7. 設定準備工具與檔案

本資料夾包含：

| 檔案／資料夾 | 用途 |
|---|---|
| `實驗手冊_zh-TW.md` | 可編輯的完整手冊 |
| `tools/prepare_run.py` | 根據兩份基礎 YAML 建立全新 run，不啟動 radio |
| `plans/D_r2.json`、`plans/D_r2.input.txt` | 重新求解的 D2 與原生 planner 輸入；Q 由工具產生 |
| `軟體設定_zh-TW.md`、`settings/Q/`、`settings/D/` | 設定操作說明與兩組 BS／UE 初測範本 |
| `plans/catalog_and_provenance.json` | 16 種星座名稱、來源與 plan hashes |
| `tools/test_prepare_run.py` | 準備工具的契約檢查與拒絕錯誤案例 |
| `verification.json` | 文件與工具本地驗證範圍；不代表硬體驗收 |

使用兩端「目前確實可啟動的」硬體 YAML 作為 `--bs-base`、`--ue-base`。尚無工作配置時，才以 `config/Today_Monostatic_DL/announcement/` 範本起步，先核對設備位址、clock/time、UE port、增益與 CUDA 欄位。範本本身不代表已通過實機測試。

準備器會建立 `BS.yaml`、`UE.yaml`、`run_sheet.json`，保留基礎設定的設備位址、時鐘、同步及運算後端，改為明確的凍結 no-UL 比較。兩台主機都放同一對 YAML，但各自只啟動自己的程式。

準備器會檢查：兩端 OFDM／頻率／取樣一致、UHD backend、61.44 或 30.72 MS/s、MCR 122.88 MHz、1024 個星座與功率值、平均／峰值功率 1／4、符號不落在同步／導頻、UL 關閉、動態公告關閉、錄製開啟與新輸出資料夾。**它不檢查 N310 在線狀態、RF 功率、實際取樣 readback、磁碟寫入速度或環境品質。**

舊 `scripts/preflight_recording.py` 的 N310 分支目前要求 30720000；不要為了讓它通過而假填 30.72 MHz，也不要忽略它的其他真實錯誤。本手冊使用上述專用靜態契約檢查，原檢查器保持不變。

## 8. 產生第一份 QPSK 診斷設定

以下範例假設你已將兩份現場基礎 YAML 放在 `$RF_DAY/base/`。範例 `alignment=85` 只是舊設定的初始探測值，**不是 61.44 MS/s 的已校準延遲**；有現場新值時直接填新值，不自動乘二。

```bash
python3 -B "$RF_BUNDLE/tools/prepare_run.py" \
  --bs-base "$RF_DAY/base/BS.yaml" \
  --ue-base "$RF_DAY/base/UE.yaml" \
  --output "$RF_DAY/Q_check_001" \
  --run-id Q_check_001 --group Q --stage bringup \
  --sample-rate 61440000 --rate 2 \
  --tx-gain 0 --bs-rx-gain 10 --ue-rx-gain 10 \
  --alignment 85 --cpis 8 --diagnostic-iq
```

Q 同時是開機測試與正式傳統基準；`--rate 2` 是兩組共同的最低調變率。D2 已重新求解，實際也選回 QPSK。低 gain 範例用於初測，是否足夠同步、是否有飽和都要由現場確認。

`--diagnostic-iq` 會額外保存 raw IQ，因此只在 8 CPI 等短測使用。正式 100 CPI 錄製預設保留 BS sensing channel、power metadata 及兩端必要 metadata，通訊真值另外保存在 JSON，避免高率 raw IQ 寫入負載掩蓋比較。

生成後把整個新 run 資料夾複製到另一台主機。不要把角色名與設備參數互換；兩端都保留兩份 YAML 是為了快照與稽核，不代表啟動兩個角色。若兩台 Linux 的使用者路徑不同，run 內相對 `./recordings` 仍會寫在各自新 run 目錄。

## 9. 每次 run 的四個終端操作

每次先設定相同 `RF_RUN_ID`，BS／UE 路徑各自指向該主機上的新 run。下列指令順序固定：先接收封包 → 啟動 UE → 啟動 BS → 確認穩定 → 送出正式封包。

```bash
# 每個終端都需要自己的環境變數；新開終端不會自動繼承其他終端的 export。
export RF_RUN_ID=Q_check_001
export RF_RUN="$RF_DAY/$RF_RUN_ID"
export OPENISAC_ASSET_DIR="$RF_REPO"
export OPENISAC_CPU_AFFINITY=auto
export OMP_NUM_THREADS=1
```

終端 U1，UE 主機的封包接收器：

```bash
python3 -B "$RF_REPO/scripts/experiment_20260922.py" receive \
  --host 127.0.0.1 --port 50001 --seconds 300 \
  --output "$RF_RUN/received.json"
```

終端 U2，UE 主機：

```bash
cd "$RF_RUN"
set -o pipefail
"$RF_BUILD/UE" 2>&1 | tee ue.log
```

終端 B1，BS 主機：

```bash
cd "$RF_RUN"
set -o pipefail
"$RF_BUILD/BS" 2>&1 | tee bs.log
```

終端 B2，BS 主機，等啟動、同步與增益讀值確認後：

```bash
python3 -B "$RF_REPO/scripts/experiment_20260922.py" send \
  --host 127.0.0.1 --port 50000 \
  --run "$RF_RUN_ID" --count 1500 --interval 0.01 \
  --output "$RF_RUN/sent.json"
```

傳送期間角反射器、椅子、天線、操作者位置維持固定。1500 個 256-byte 封包約持續 15 秒，理想注入負載約 0.2048 Mbps；Python 排程使實際速率稍低，必須使用實測 elapsed time。這是低負載完整性交付測試，不是 PHY 容量測試。

傳送完成後等待約 3 至 5 秒讓尾端封包流出。接收器可用一次 Ctrl+C 正常結束並寫出 `received.json`，不要使用 kill -9。接著兩端程式各按一次 Ctrl+C，等待錄製器 flush 與正常退出。

`start_trigger=first_payload` 會在第一個一般 payload 後開始錄製。不要在正式 run 先送未記錄的暖機封包，否則有限的錄製額度可能被暖機佔滿。若同步建立耗時，讓 radio idle 穩定後再送測試流量。

如果接收器在發送前已超過 300 秒或檔案已存在，停止該次 run，建立新的 ID 後重來；不要覆蓋輸出。每次 run 都使用新的資料夾與 dataset ID。

## 10. 61.44 MS/s 短測的通過標準

先 Q，接著 D_r2，各至少一份短錄製。即使兩組都選 QPSK，仍須確認 D 的功率向量確實載入、TX RMS 一致與錄製完整。

| 檢查項目 | 通過條件 | 不通過時做法 |
|---|---|---|
| 真正 rate／bandwidth | 兩端 readback 與記錄一致；RF 頻率正確 | 修正配置／UHD，重開新 run |
| CPU／後端 | 保留兩核心，所有組一致 | 修正 affinity、worker 或 GPU 路徑 |
| TX 供料 | 量測窗內無 `TX blank frame injected` | 查 modulation timing／供料與主機負載 |
| UHD／資料流 | 無影響量測的 underflow／overflow／遺失 | 查網路、CPU、驅動與磁碟 |
| 同步 | 穩定，量測窗內無 reset／CP 超限 | 排除時鐘、同步與 equalizer 問題 |
| 錄製 | 無 queue drop、writer failure，CPI 完整 | 減少診斷 IQ、查 SSD 與 CPU |
| 通訊 | 唯一 byte-exact 封包可交付 | 區分穩定解碼失敗與系統重置 |

歷史紀錄顯示 61.44 MS/s 曾出現 modulation 供料不足，但這不是當前多 CPU 版本必然仍有問題。正式判斷以明天 logs、實際樣本序列與錄製統計為準。

第一次 raw IQ 診斷通過後，建立不含 `--diagnostic-iq` 的正式短測，確認精簡錄製能穩定完成 100 CPI。`max_frames=100` 不等於 dataset 裡恰好只有 100 個檔案；計數範圍依角色與 sensing batch 而異，要數真正完整的 sensing CPI。

## 11. 目標辨識與距離校準

角反射器置於實際可達的最遠點，約 4 至 5 m；實際量距寫入 run sheet，不以「走廊約 5 m」當真值。先錄椅子與空場，再放入角反射器，兩者都保留原始資料。

確認目標的方式是：重複放入／取出，在預期延遲附近觀察穩定變化；必要時移動一小段已量過的距離確認延遲趨勢。短距離移動可能不跨原生 bin，不能要求每移動 0.5 m 圖上就跳一格。

系統有兩種不同偏移：一是 TX／RX 配對所需的 `alignment` 樣本數；二是量距坐標中的固定 RF／纜線／系統延遲。不要為了讓圖上峰值等於 5 m，就任意逐組修改 alignment。先確保配對與相干資料正確，再用共同基準估計距離偏移，對兩組一致套用。

記錄：量距起點、收發天線基線、纜線、反射器中心高度、朝向、椅子與反射器位置照片、校準前後峰值及方法。只有一個校準點時，只能校正常數偏差，不能證明整條距離軸或解析度正確。

若角反射器放入與取出的變化不穩定、峰值不跟目標行為變化，或預定目標窗含主洩漏峰：先調整場景並重新錄空場。不能選每組最亮的峰，然後都叫做角反射器。

## 12. 探索下降區間：固定距離，改共同 TX gain

本場地不以多個距離點當主掃描軸。固定角反射器與 UE，只用 Q 找出合適的共同發射增益。所有候選 gain 都必須保持 BS／UE 接收增益、數位 RMS、天線與場景不變。

1. 從已確認不飽和、Q 組有穩定回波與下行的 gain 起始。
2. 每次降低約 3 dB 的 TX gain 設定，取得短錄製與對應空場；實際 RF 功率變化未經儀器校準，橫軸標示「TX gain 設定 dB」。
3. 找到 Q 的偵測開始不穩定區間後，必要時用 1 dB 設定間隔細化。
4. 以 Q 的探索資料選主條件，目標為暫估 Pd 約 30% 至 70%；該探索不能使用正式評估資料。
5. 如候選很多，預先固定選「暫估 Pd 最接近 50%」者；不要根據 D 相對 Q 是否好看來挑選。
6. 主 gain、位置、校準、距離窗、功率容差及統計規則寫入鎖定紀錄，再開始正式錄製。

可以保留較容易與較困難各一個 gain，但主條件做完整重複的優先度最高。gain 改變時背景、洩漏與 UE 下行也會改變，空場門檻不能沿用其他 gain。

如果降低 TX gain 只使回波與牆面反射一起變弱，而目標仍無法區別，這是雜波／洩漏限制，不一定是熱雜訊門檻。若 UE 先失同步，該條件不能作完整 ISAC 有效比較；保留失敗紀錄，先調整 UE 的固定位置後重新建立整個系列。

## 13. 正式錄製矩陣與順序

主系列：Q（純 QPSK／均勻）對 D2（最低平均 2 bits／重新最佳化），單一角反射器位置、共同 TX gain 與凍結配置。

| 資料用途 | 每組取得 | 兩組合計 | 用途限制 |
|---|---|---|---|
| 空場校準 | 10 段 × 100 CPI | 20 次／2000 CPI | 只定門檻，不當作驗證 |
| 獨立空場驗證 | 10 段 × 100 CPI | 20 次／2000 CPI | 檢查真實誤警率及漂移 |
| 有目標評估 | 10 段 × 100 CPI | 20 次／2000 CPI | 算 Pd、漏檢與相對效能 |
| 全部 | 每組 30 次 | 60 次／6000 CPI | 一個主條件，尚未含探索／通訊負載階梯 |

這些是時間上分開的量測區塊，不是硬體「獨立種子」。段內 CPI 有相關性，不能把 1000 CPI 全當成 1000 次獨立實驗。

每個 split 各自做 10 區塊：奇數區塊 Q → D；偶數區塊 D → Q。每組各有五次先做、五次後做。C001、V001、E001 是不同錄製，不是同一資料換名稱。

| 區塊 | 01 | 02 | 03 | 04 | 05 |
|---|---|---|---|---|---|
| 順序 | Q → D | D → Q | Q → D | D → Q | Q → D |

| 區塊 | 06 | 07 | 08 | 09 | 10 |
|---|---|---|---|---|---|
| 順序 | D → Q | Q → D | D → Q | Q → D | D → Q |

區塊內角反射器不移位。路人、椅子碰撞、gain 變動或 reset 造成無效時，保留原資料與原因，補錄整個 Q／D 配對區塊；不只補看起來較差的一組。各組失敗率另行報告。

空場校準與驗證可安排在正式量測前後，椅子位置不變。背景漂移導致驗證失敗，就不能聲稱預定 Pfa 下比較有效；不要事後調門檻讓驗證剛好通過。

若只能完成少量配對，照實標為 pilot。任何版本、gain、距離、天線或接收設定改變都另開 series。

## 14. 產生正式 Q／D run

以下變數必須填入現場已決定的值。`RF_ALIGNMENT` 是配對值，`RF_DISTANCE_M` 是捲尺真值，兩者不是同一概念。

```bash
export RF_TX_GAIN=填入選定增益
export RF_BS_RX_GAIN=填入固定感測接收增益
export RF_UE_RX_GAIN=填入固定UE接收增益
export RF_ALIGNMENT=填入已確認的配對樣本偏移
export RF_DISTANCE_M=填入實際量距
export RF_RUN_ID=QD2_E01_Q

python3 -B "$RF_BUNDLE/tools/prepare_run.py" \
  --bs-base "$RF_DAY/base/BS.yaml" \
  --ue-base "$RF_DAY/base/UE.yaml" \
  --output "$RF_DAY/$RF_RUN_ID" --run-id "$RF_RUN_ID" \
  --group Q --rate 2 --stage evaluation \
  --sample-rate 61440000 --cpis 100 \
  --tx-gain "$RF_TX_GAIN" \
  --bs-rx-gain "$RF_BS_RX_GAIN" --ue-rx-gain "$RF_UE_RX_GAIN" \
  --alignment "$RF_ALIGNMENT" --distance-m "$RF_DISTANCE_M"
```

下一組更換為 `QD2_E01_D` 與 `--group D`；其他條件全部相同。空場校準使用 `QD2_C01_Q`／`QD2_C01_D` 與 `--stage calibration`，空場驗證使用 `QD2_V01_Q`／`QD2_V01_D` 與 `--stage validation`，兩者不填角反射器距離，並在 run sheet 記錄同一椅子位置。

準備器不會自動寫入已校準狀態；你要在 `run_sheet.json` 補上共同校準紀錄、block ID 與現場資訊。不要手動改 YAML 後仍沿用舊 hash。如果必須改設定，建立新 run 或重新計算並記錄變更後雜湊。

## 15. 公平性：哪些固定、哪些允許不同

固定：硬體、RF 路徑、中心頻率、取樣率與通帶、數位 RMS、TX／RX gain、天線與目標姿態、CPU／GPU 後端、100-symbol CPI、選樣位置、range window、偵測規則、通訊注入負載。

允許不同：星座與子載波功率向量、由其造成的 RF 輸出雜訊與訊號／背景差異，以及在同一 Pfa 目標下由各組獨立空場資料定出的門檻。

| 不應做的事 | 會造成的問題 |
|---|---|
| 每組調 gain，讓輸出 SNR 都一樣 | 把要比較的效能差異調掉 |
| 每組挑不同距離或不同角度 | 混入目標散射與路徑差異 |
| 每組都重新找最有利的 ROI／門檻 | 引入選擇偏差 |
| 只保留能解碼或看得到目標的 CPI | 漏掉真正失敗，虛增 Pd／goodput |
| D 在每個正式 run 即時重算 | 混入不同 CSI、控制時機與公告開銷；另開動態系列 |
| 宣稱全部 16 種星座都有發射 | 候選集合不等於實際被選中的集合 |

數位 RMS 0.05 對應平均數位功率約 0.0025，包含實際送出的 OFDM CP／控制符號。正式 run 需由 metadata 或 IQ 核對，例如預先訂各組平均功率相對共同目標誤差不超過 1%。這個數字是研究品質容差，不是硬體輸入功率額定值。

沒有功率儀時，報告用語為「相同數位平均功率及 RF gain 設定；天線端 RF 平均功率未獨立校準」。固定 UE 原始接收功率可監測大幅漂移，但通道、頻率選擇性與硬體失真會影響它，不能把它當絕對功率計。

## 16. 感測指標：走廊背景不能當純雜訊

在 VMware，無目標錄製主要是雜訊，可以由目標 bin 的平均功率扣除無目標平均功率估算訊號。走廊有相干牆面反射、椅子與直達洩漏，放入角反射器還可能改變既有多徑。因此「有目標功率-空場功率」可能含相干交叉項，甚至為負，不能自動解讀為目標真實功率或純 SNR。[3]

正式硬體報告至少分開列：目標窗量測功率、同窗空場背景分布、偵測率與漏檢率。若使用 `10 log10(P_present/P_empty)`，名稱寫成「目標窗功率相對空場比」，不要直接叫作純 SNR 或 SCNR。只有在訊號與噪聲／雜波分離方法已被驗證時，才另外報告 SNR 或 SCNR。

感測處理固定使用錄下的 pre-MTI channel；靜止主系列做相同 RF 處理、相干平均及 range window。若為隔離靜止雜波加入背景相減，必須檢查跨錄製相位穩定性，並另標「背景補償處理」系列；不能只對某一組加入。

先在共同 Q 探測與量距校準中決定角反射器的物理距離窗。正式兩組使用同一物理窗與峰值配對規則，不把真正距離四捨五入到整數 bin 當成真值。若目標窗無法排除洩漏主峰，先承認無法可靠辨識。

測距 RMSE 僅計成功配對的偵測，必須同時附漏檢率、估測器與校準方式。5 m 場地可能無法支持精準測距改善結論；零補點可使曲線平滑，不是新增量距真值。

## 17. 固定誤警率與統計判定

沿用研究目標：每個有效 range cell 的 Pfa=0.001。這不是整張圖、整個目標窗或每秒的誤警率；若在多個 bins 搜尋最大峰，必須另外計算該窗的誤警率。

對各組獨立的空場校準資料，用相同演算法定門檻。走廊各距離格點的背景不均勻，不能把含洩漏的近距離 bins 與安靜遠距離 bins 任意混成同一個白雜訊母體。先固定有效 ROI、局部背景建模方式與偵測統計量，再在獨立空場驗證。

每組 1000 CPI、每個 cell 的期望誤警數在 Pfa=0.001 下只有約 1 次，且 CPI 可能相關，因此誤警率區間很寬。「觀察到零次」不等於證明 Pfa=0，也不能保證低於 0.001。需要時增加獨立空場時間；若沒有足夠證據，只報告初測與區間，不能宣稱固定誤警率驗證通過。

不得事後用有目標資料調門檻。也不得為了提高樣本數，把零補 FFT 的相鄰 bins 或高度相關 CPI 當成獨立樣本。

主結果是同一區塊 D-Q 的 Pd 差異，並與 D-Q 的 PER／goodput 差異一起解讀。每個區塊先算各組指標，再取配對差值，使用區塊層級 bootstrap 或適當的配對方法給出 95% CI。標示實際有效配對數，不能把缺組區塊當完整配對。

Pd 差異用「百分點」表示；輸出功率比用 dB；RMSE 用 m。若 CI 涵蓋零，寫「尚未取得明確改善證據」，不要寫成兩組必然相同。多條件／多指標的 CI 若未校正多重比較，明確標成逐比較區間。

## 18. 通訊：byte-exact PER 與 goodput

把 UE 的 `received.json` 複製到 BS 該次 run，或把兩者集中在同一分析主機。只有兩端使用同一 run ID 的檔案才可比較。

```bash
python3 -B "$RF_REPO/scripts/experiment_20260922.py" compare \
  --sent "$RF_RUN/sent.json" \
  --received "$RF_RUN/received.json" \
  --output "$RF_RUN/payload_truth.json"
```

檢查 `correct_unique`、`missing_or_wrong`、`corrupt_or_unexpected_outputs`、`duplicate_correct`、`packet_error_ratio`、`goodput_mbps`。實驗的成功交付須逐 byte 一致，包含 run ID、sequence 與 CRC，不能用「收到任意 UDP 封包」代替。

PER 定義為 1-唯一正確交付數／送出數；goodput 使用唯一正確 payload bits 除以實際傳送時間。遺失與錯誤都算未正確交付。重複封包不增加 goodput，另列重複數。

現有 compare 的 `pass_` 不代表所有重複輸出均已拒絕；現場仍須確認 `duplicate_correct=0`。PER 大於零若是穩定解碼失敗，是有意義的通訊效能觀測；若是 process crash、reset、收集器沒開或主機丟包，則是系統／量測失敗，不能當成通道效能。

若程式 compare 以非零碼退出，先讀 JSON；PER>0 不等於整次感測必然無效。反過來，PER=0 也不能證明 sensing CPI 完整。

主感測比較仍使用兩組相同的 1500 封包／0.01 秒間隔，保持負載一致。這只能驗證相同輕負載下的交付品質；兩組若 PER 都是 0，goodput 幾乎相同是正常現象，不能因此宣稱 D 提高實際吞吐。

另外建立「通訊負載階梯」系列，在同一場景與同一 gain 下，對 Q／D 交錯施加相同 offered load。可先試間隔 0.01、0.005、0.002、0.001 秒，各維持約 15 秒，對應 count 1500、3000、7500、15000；以 sent.json 的實際時間計算負載，不能只採指令設定值。每階至少三個配對區塊作探索，記錄 PER、goodput、主機 queues 與 reset。

若上述負載兩組都未飽和，只能說「在已測負載下均可交付」，不能宣稱已測出容量。繼續提高負載前先排除 Python 送包器、UDP socket、CPU／GPU 或磁碟成為瓶頸；主機丟包不是無線通道容量。任何新的流量產生方式都要兩組一致，另立 series。

報告分開列：低負載下的感測 Pd／背景與 PER；共同負載階梯下的 PER-goodput 曲線。若 D 感測較差但 goodput 較高，結論是通訊與感測的取捨；若 D 感測較差且實測 goodput 也未改善，本次條件就沒有量到整體改善。本次兩組實際皆為 2 bits，不能由星座候選數量宣稱吞吐提升。

## 19. 錄製完整性與現有分析工具

每次至少保存：兩份 active YAML、run sheet、BS／UE logs、dataset metadata、events、recorder stats、pre-MTI sensing channel、實際配置與 TX power metadata、sent／received／payload truth JSON、binary hashes、場景照片與量距。

在兩台主機各自檢查本機錄製；正式彙整時把兩端 dataset 複製到同一 `recordings/` 下，dataset ID 的 `_bs`／`_ue` 可避免撞名。保留原始檔案，不要只留下圖片。

```bash
python3 -B "$RF_REPO/scripts/check_recording.py" \
  "$RF_RUN/recordings" --output "$RF_RUN/recording_check.json"

python3 -B "$RF_REPO/scripts/analyze_sensing_recording.py" \
  "$RF_RUN/recordings" --mode monostatic \
  --output "$RF_RUN/analysis_sensing" \
  --maximum-range-m 15 --no-videos --no-open-plots
```

15 m 是初始顯示窗，僅在共同延遲校準後適用；若還沒校準，先用較大顯示窗找系統偏移。顯示範圍與正式目標配對窗是兩回事。

**重要：現有 sensing analyzer 的預設 OS-CFAR 與 `cfar-alpha-db` 不是本手冊已驗證的 Pfa=0.001 門檻。**它可用來看 RD、資料品質與初步峰值；不能直接拿預設 detections 宣稱固定誤警率比較已完成。走廊局部背景校準、人工量距匯入及配對統計需依第 16、17 節另作統一分析。

精簡正式錄製沒有完整 grid／bits，因此一般 communication analyzer 的 BER／SER 可能不可算，應保留為缺值；本日下行主指標由外部 byte-exact 真值計算。不要為了讓每一個既有分析器都輸出數字而虛填資料。

診斷 run 有 raw IQ 時可額外跑數位功率檢查：

```bash
python3 -B "$RF_REPO/scripts/analyze_power_control_safety.py" \
  "$RF_RUN/recordings" --output "$RF_RUN/analysis_power" \
  --maximum-plan-average-power 1 \
  --maximum-plan-peak-power 4
```

精簡 run 若沒有 raw IQ，這支工具可能沒有可評估樣本；不能把空結果當作功率通過，改查 TX metadata 中實際 `tx_mean_sample_power`／`tx_peak_sample_power`。數位功率檢查不是天線端 RF 功率校準。

## 20. 每次量測的有效性判定表

| 檢查 | PASS 條件 | 本次填寫 |
|---|---|---|
| 設定／版本 | 正確 group、rate、binary、YAML hashes | ______ |
| 場景 | 固定姿態、量距、無路人／碰撞 | ______ |
| 配置生效 | metadata 中星座／功率向量等於準備值 | ______ |
| 實際 TX 功率 | 平均功率符合預訂容差，無數位削波 | ______ |
| CPI | 至少 100 個完整且連續的 sensing CPI | ______ |
| 所選符號 | 3／23／43／63／83；不含控制／整列導頻 | ______ |
| 世代與配對 | 無跨 reset generation，TX／RX 對應正確 | ______ |
| 錄製器 | queue drops=0、writer failures=0 | ______ |
| 串流／同步 | 量測窗內沒有破壞資料的 underrun／reset | ______ |
| 封包收集 | 發送及接收真值完整，無收集器漏啟動 | ______ |
| 結論 | valid／invalid／partial，原因具體 | ______ |

正常停止時的 `tx_cancelled_at_shutdown` 與量測窗中的 `tx_partial_send` 不同；看事件時間與完整 CPI，不能只用關鍵字數量盲判。任何中斷影響到量測窗，該次不列入有效配對。

每個 group 的無效次數與原因要一併報告。如果某組更容易造成計算過載，這也是系統代價，不能透過刪除失敗 run 讓它看起來完全沒有代價。

## 21. 常見問題與現場處置

| 現象 | 先判斷 | 處置與重測規則 |
|---|---|---|
| `TX blank frame injected` | BS modulation／供料趕不上 | 查 mod_profiling、CPU／GPU 後端、供料隊列；先關重型即時圖與診斷 IQ |
| UHD underflow／overflow | 主機或網路吞吐 | 查介面、串流、CPU及SSD；故障期間錄製不採用 |
| `err_beyond_cp` 或反覆 reset | 配對／同步／時鐘問題 | 對照兩端 actual rate、frame、CFO、queues；不先任意拉大 CP |
| Q 正常，D 通訊差 | 高階調變／equalizer／RF 壓縮 | 查真值、raw IQ、equalizer floor 與同步；不要直接套模擬的 1e-12 floor |
| 兩組全部 Pd=100% | 此條件已飽和 | 在新的探索 run 統一下調 TX gain，選新主條件 |
| 兩組全部偵測不到 | 目標辨識／洩漏／場景或功率 | 先回 Q 有／無反射器，不直接判定所有方法無效 |
| 降 TX gain 沒有改善對比 | 雜波或洩漏主導 | 調場景與天線；新場景重新錄空場 |
| 手持時有峰，放下後沒有 | 人體／運動 Doppler／靜態背景 | 用椅子固定、操作者退開驗證；不能把手持結果當靜止角反射器 |
| 零補點後曲線變好看 | 只是格點更細 | 保持相同分析方式，不宣稱物理解析度提高 |
| `preflight` 要求 30720000 | 舊檢查器是固定基線 | 用本手冊準備器檢查；不假改 metadata |
| `first_payload` 未觸發 | UE／BS 沒有一般 payload | 查流量與同步；不要把空 dataset 當無目標 |
| 磁碟不足 | raw IQ 或重複資料量過大 | 先備份；改新精簡 run；不在未確認備份前刪原始資料 |

關閉即時感測顯示只是降低主機負載；正式錄製仍需感測接收、TX／RX 配對與 channel artifacts。準備器保留凍結 Power Control 的實際星座／功率套用，關閉的是即時 optimizer 與公告，不是把所有組變回 QPSK。

## 22. 有餘裕才做連續移動

移動 run 另用 `--stage motion` 與獨立 ID。規定起點、終點、方向、每趟所需時間與角反射器朝向；同一路徑交錯 Q／D 重複，不把手持和椅上移動混成同一條件。

移動資料需要 Range-Doppler 處理，不能只看零 Doppler 相干平均。推動者本身是另一個反射來源；至少記錄其相對位置與移動方式。沒有對時的位置／速度真值，就只報告軌跡可見性、錄製品質及通訊，暫不宣稱精準速度／動態 RMSE。

MTI 若要開啟，另開處理系列，使用同一批 pre-MTI 資料對兩組一致重算，記錄 filter 初始化、warm-up 與參數。不要把 MTI-on 的移動結果拿來與 MTI-off 靜止結果宣稱星座改善。

## 23. 現場紀錄表

每次 run 的機讀底稿為 `run_sheet.json`；下表適合列印手填。空白表示尚未量測，不能填入模擬值。

| 項目 | 實際填寫 |
|---|---|
| 日期／操作者／開始與結束時間 | __________________________________ |
| Run ID／series／block／執行順序 | __________________________________ |
| Group／最低調變率／split | __________________________________ |
| BS／UE N310 serial 與 IP | __________________________________ |
| BS／UE binary hash 或對應版本紀錄 | __________________________________ |
| 實際 sample rate／bandwidth／center frequency | __________________________________ |
| TX gain／BS RX gain／UE RX gain | __________________________________ |
| clock source／time source／鎖定資訊 | __________________________________ |
| 實際 CPU mask／保留核心／CPU或GPU後端 | __________________________________ |
| 配對 alignment／共同距離偏移／校準紀錄 | __________________________________ |
| 角反射器實際距離／高度／朝向 | __________________________________ |
| 椅子位置／目標有無／場景照片檔名 | __________________________________ |
| 操作者是否退開／有無路人／姿態變化 | __________________________________ |
| 完整 CPI 數／generation／實際 plan ID | __________________________________ |
| TX 平均與峰值數位功率／削波檢查 | __________________________________ |
| 送出／唯一正確／遺失或錯誤／重複封包 | __________________________________ |
| reset／blank frame／drop／writer failure | __________________________________ |
| valid／invalid／partial 與原因 | __________________________________ |
| 原始資料路徑／備份位置／檢查者 | __________________________________ |

## 24. 結果表與可以使用的結論文字

| 主條件：Q 對 D2，距離=____ m，TX gain=____ dB | Q 傳統基準 | D 最佳化 |
|---|---|---|
| 資料星座調變率 | 固定 2 bits/subcarrier | 實際平均 2；約束最低 2 |
| 有效配對區塊數／無效次數 | ____ | ____ |
| 驗證 Pfa 與其區間 | ____ | ____ |
| Pd／漏檢率 | ____ | ____ |
| 已偵測目標的條件 RMSE | ____ | ____ |
| 目標窗功率相對空場比 | ____ | ____ |
| 相同輕負載下 PER／goodput | ____ | ____ |
| 負載階梯範圍／PER-goodput 曲線 | ____ | ____ |

只計算 D-Q 的配對平均差與 95% CI。清楚標出兩組調變率不同，同時評估感測與實際通訊指標。

可用的結論範例：

「在 61.44 MS/s、固定角反射器位置、相同數位平均 TX 功率與 RF gain 設定下，D（最低平均 2 bits，本次解為 QPSK）相對純 QPSK 的 Pd 差為 ____ 百分點，95% CI 為 ____；在相同 offered load ____ Mbps 下，PER 為 ____／____，goodput 為 ____／____ Mbps。有效配對 ____ 組，空場驗證為 ____。天線端 RF 功率未獨立校準。」

若 D 的感測未更好但通訊提高：

「D 在 ____ 感測品質代價下，交付 goodput 增加 ____；這是同一資源下的感測／通訊取捨，沒有證明所有指標都改善。」

若不足以定論：

「已取得 ____ 組有效 Q／D 配對；受 ____ 限制，尚未完成固定誤警率／功率／目標分離驗證，或通訊負載仍不足以測出差異，因此只報初測。」

若主要受雜波限制：

「5 m 走廊中角反射器與背景未可靠分離，降低 TX gain 未形成可解釋的雜訊轉折。已保存有／無反射器資料，後續先改善洩漏與場景，再重測 Q／D。」

## 25. 收工前確認

1. 每一個有效 run 都有 BS 與 UE 的對應資料、sent／received JSON、完整 YAML、run sheet、log 與照片索引。
2. 至少完整讀取一個早期與一個末期 dataset，確認不是只建立空目錄。
3. 確認正式 CPI 取到資料符號、配置正確、數位平均功率一致；抽查不能取代所有正式 run 的後續稽核。
4. 保留無效 run 及失敗原因；不要只備份成功組。
5. 複製到第二個儲存位置後，核對檔案清單與 SHA-256。大型原始檔保留；圖與摘要可再生。
6. 記下下一次最需要補的資料：空場、Q／D 缺失配對、通訊負載、較弱條件、量距或 RF 功率校準，而不是靠回憶重建場景。

```bash
# 在每台主機的當日資料目錄執行；hash清單放在目錄外，避免把自己算進去。
cd "$RF_DAY"
find . -type f -print0 | sort -z | \
  xargs -0 sha256sum > "${RF_DAY}_sha256.txt"
# 備份後在備份目錄內執行 sha256sum -c 對應清單。
```

## 26. 來源與現有程式對照

[1] Ettus Research，N300/N310 規格、取樣率與網路模式版本要求，2026-10-01 查閱：
https://kb.ettus.com/N300/N310

[2] MathWorks，bw2rangeres：單基地解析度、有效頻寬及窗函數展寬，2026-10-01 查閱：
https://www.mathworks.com/help/phased/ref/bw2rangeres.html

[3] MathWorks，Simulate Radar Detections of Surface Targets in Clutter：靜止目標與雜波在相同 range-Doppler cell 重疊的限制，2026-10-01 查閱：
https://www.mathworks.com/help/radar/ug/simulate-radar-detections-of-surface-targets-in-clutter.html

專案來源（相對於 `OpenISAC_Offline_Power_Control`）：

| 路徑 | 查核用途 |
|---|---|
| `docs/RF_Sensing_Transition_20260929.md` | 已完成 VMware 結果與限制 |
| `config/Sensing_Performance_RF/transition.yaml` | 舊 VMware 四組來源與資料符號設定；不是本版執行矩陣 |
| `include/SensingSampling.hpp`、`include/Common.hpp` | symbol offset、MTI、CPU 預設與配置讀取 |
| `include/power_control/TxPowerNormalization.hpp`、`src/BS.cpp` | 實際數位 TX RMS 與 metadata |
| `scripts/rf_sensing_experiment.py` | 凍結配置來源與模擬錄製方式 |
| `scripts/preflight_recording.py` | 舊 N310 基線只接受 30.72 MS/s |
| `scripts/experiment_20260922.py` | send／receive／compare 的 CLI 與 byte-exact 定義 |
| `scripts/check_recording.py` | dataset 結構與錄製品質 |
| `scripts/analyze_sensing_recording.py` | RD 重算與預設 CFAR 的範圍 |
| `scripts/analyze_power_control_safety.py` | raw IQ 數位功率檢查的適用條件 |

本手冊中的 61.44 MS/s 操作、場景選擇、取樣數與容差是實驗設計；只有實際完成並保存驗證證據後，才能將對應欄位改為硬體通過。

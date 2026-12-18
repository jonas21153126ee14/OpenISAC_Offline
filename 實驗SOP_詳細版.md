# OpenISAC 實驗 SOP｜詳細版

主流程使用雙 PC、雙 USRP N310 與三根天線，完成 BS 單站感測與 UE 下行通訊。先驗硬體與基本收發，再驗證 OpenISAC 同步、有效封包、感測與錄製。28 GHz TMYTEK 配置見第 6 節。

## 1. 準備設備與本輪設定

1. 準備兩台 PC、兩台 N310、三根符合本輪 N310 工作頻率的天線，以及電源、串流網路線和 RF 線。有線對照或校正時另準備衰減器。固定天線位置、方向與目標距離，拍下接線和擺位。
2. 記錄兩端的 Git commit、UHD 版本、N310 MPM／FPGA 資訊及實際使用的 YAML。原 SOP 使用 Ubuntu 24.04、UHD 4.9.0.1 和 Python 3.12.3。本輪以各 PC 的回報為準。
3. 建立唯一輪次名稱。寫下空場／有目標、對照／測試組、唯一變因、測量時長、封包率、目標距離、重複數與通過門檻。比較功率或星座時，兩組維持相同頻寬、擺位、負載、RX 增益和感測積分時間，另記錄實際發射功率。
4. 從同一案例目錄複製同組 BS.yaml、UE.yaml 到各 PC 的 build。核對 N310 IP、master clock、sample rate、FFT、CP、有效載波、DC Null、導頻、Guard、RF 路徑、增益與錄製目錄。修改後重啟對應程序，以啟動日誌確認實際載入值。

原始雙機 SISO 從 [BS 範本](config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml) 與 [UE 範本](config/UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml) 複製。兩份目前採 3.5 GHz、30.72 MS/s、DL-only。首輪用固定 QPSK 建立基線，兩端的 `power_control.enabled`、`power_control.optimizer_enabled`、`power_control.dynamic_enabled` 均設為 `false`，維持 `uplink.enabled: false` 與 `downlink.arq_enabled: false`。通過基線後，才用兩端原範本的單站動態控制做對照。[設定欄位](docs/System_系統架構/Config_Setting.md)

### 1.1 設備供電、散熱與接線

| 項目 | 各輪檢查方式 | 可以進入下一步的條件 |
| --- | --- | --- |
| BS／UE PC | 兩台 PC 接市電。若是筆電，核對電源來源與電源模式。關閉量測期間的自動睡眠及關蓋休眠。 | 長時間錄製時 PC 持續運行，電源模式符合本輪設定。 |
| 兩台 N310 | 逐台核對電源供應器、設備銘牌、接頭與 PWR 狀態。確認散熱孔通暢、線材固定。上電後用本輪 IP 執行第 2 節的 probe。 | 兩台都可穩定偵測，序號與 BS／UE 角色相符，無反覆重啟或散熱異常。 |
| 網路與 RF 線 | 標記 SFP+／DAC、各天線與 RF 線。核對兩端的 BS／UE、TX／RX 與接頭。 | 實體接線與 YAML 角色一致。有線 RF 測試已完成第 2.1 節的衰減與接收功率核對。 |

接妥後上電，確認兩台 N310 就緒再啟動收發。結束時先停 RF 發射，確認錄製收尾，再關閉設備。[Ettus N310 硬體與供電資料](https://kb.ettus.com/N300/N310)

### 1.2 兩台 PC 的 N310 10GbE、路由與 MTU

BS、UE PC 各驗一次。下列 `eno2` 與 IP 是範例。先用 `ip route get` 確認封包走哪個介面，再填入 `N310_IF`。記錄兩台 N310 的 SFP 埠、FPGA image、PC IP 與 N310 IP。N310 的 SFP0 用於 10GbE 時，核對 FPGA image 為 XG。

~~~bash
N310_IP=192.168.20.2       # 換成該台 PC 所接的 N310 串流位址
ip -br addr
ip route get "$N310_IP"

N310_IF=eno2              # 換成上一行顯示的 dev
ip -br addr show dev "$N310_IF"
ip link show dev "$N310_IF"
ethtool "$N310_IF"
ping -4 -I "$N310_IF" -c 4 "$N310_IP"
ping -4 -I "$N310_IF" -M do -s 8972 -c 4 "$N310_IP"
~~~

**10GbE 驗收**　路由走指定 NIC，`ethtool` 顯示 `Speed: 10000Mb/s` 與 `Link detected: yes`，`ip link` 顯示 `mtu 9000`，一般及 jumbo ping 均成功。IPv4 ping 的 8972-byte 資料加上 IP／ICMP 標頭共 9000 bytes。一般 ping 通、jumbo ping 失敗時，查 PC、N310 及中間設備的 MTU。若只有 1GbE 或無 link，查 SFP 埠、FPGA image、模組與線材。最後用第 2.5 節的實際取樣率驗證串流。[Ettus N310 10GbE 設定](https://kb.ettus.com/USRP_N300/N310/N320/N321_Getting_Started_Guide)

**MTU 重開機會復原時**　若該 NIC 由 NetworkManager 管理，把設定存入專用的 N310 連線 profile。重新啟用會暫時中斷該介面，先停收發，再於本機終端執行。

~~~bash
nmcli -f NAME,UUID,DEVICE connection show --active
N310_PROFILE=$(nmcli -g GENERAL.CON-UUID device show "$N310_IF")
nmcli -g 802-3-ethernet.mtu connection show uuid "$N310_PROFILE"

sudo nmcli connection modify uuid "$N310_PROFILE" 802-3-ethernet.mtu 9000
sudo nmcli connection up uuid "$N310_PROFILE" ifname "$N310_IF"
ip link show dev "$N310_IF"
ping -4 -I "$N310_IF" -M do -s 8972 -c 4 "$N310_IP"
~~~

下次開機重查 profile、介面 MTU 與 jumbo ping。由 Netplan／networkd 管理時，在該介面的設定來源保存 MTU，再於重開機後驗證。[NetworkManager 連線屬性](https://networkmanager.dev/docs/api/latest/nm-settings-nmcli.html)

### 1.3 PC 電源模式、時脈、記憶體與磁碟

1. 用 `powerprofilesctl get` 查 PC 電源模式（若系統提供），高速壓測可依硬體支援選用 `performance`，並記下原設定。查 CPU governor 的實際值。由 `cpupower` 管理且本輪需要固定 governor 時，可用 `sudo cpupower frequency-set -g performance` 再查各核心。兩端依同一量測條件設定，測完恢復原值。若有過熱降頻，先改善散熱再重測。
2. 核對兩端 N310 的 master clock、clock source、time source 與 YAML。用 internal 時，正式啟動後檢查 DL 同步與殘餘 CFO。用外部 10 MHz／PPS 或 GPSDO 時，核對接頭、訊號來源及 UHD 可讀的鎖定狀態。確認參考鎖定再開測。更換來源後重驗同步與 UL timing。
3. 確認錄製目錄所在磁碟、可用容量與記憶體。先用本輪的 IQ／grid／channel 設定短錄，檢查 writer drop 與系統負載，再跑全長。若啟動出現 `Killed`，查核心 OOM 紀錄及 UE 是否已開始 RX。

~~~bash
command -v powerprofilesctl >/dev/null && powerprofilesctl get
grep -H . /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor 2>/dev/null
free -h
ulimit -l
RECORD_PARENT=/path/to/existing/recording_parent
findmnt -T "$RECORD_PARENT"
df -h "$RECORD_PARENT"
~~~

`RECORD_PARENT` 填已存在的實際錄製父目錄。在啟動 BS／UE 的同一個使用者環境檢查記憶體鎖頁限制。[Ettus 主機效能調校](https://kb.ettus.com/USRP_Host_Performance_Tuning_Tips_and_Tricks)

### 1.4 高速收發異常時的主機基線

在兩台 PC 各自的 N310 NIC 上，串流前和測後各記一次以下資料。比對計數增量後，再決定是否調整 socket、NIC ring 或 CPU。

~~~bash
sysctl net.core.rmem_max net.core.wmem_max \
       net.core.rmem_default net.core.wmem_default
ip -s link show dev "$N310_IF"
ethtool -g "$N310_IF"
ethtool -l "$N310_IF"
sudo ethtool -S "$N310_IF"
nstat -as UdpRcvbufErrors UdpSndbufErrors
taskset -pc $$
grep Cpus_allowed_list /proc/$$/status
~~~

- `rmem_max`／`wmem_max` 是核心的緩衝區上限，單位 bytes。串流中再用 `ss -unmp dst "$N310_IP"` 查實際 socket 緩衝及丟包數。
- 網卡錯誤、丟棄或 socket 掉包增加時，先查對應層級。若 UHD benchmark 正常而 OpenISAC 有 overflow，再查 RX thread、對齊／解調佇列、CPU affinity、錄製寫入和 UHD metadata。
- 需套用 `set_performance.bash` 時，依完整手冊指定唯一的 N310 NIC 並先 dry-run。此腳本涵蓋 MTU、緩衝、governor、NIC ring／queue、IRQ 與排程設定。保存實際生效值及調整前後的測試結果。[專案實驗手冊](docs/Implenment_實驗手冊/Implenment_Guide.md)

## 2. 使用 UHD 工具驗證 N310 基本收發

### 2.1 接線與確認工具

先停止兩端的 OpenISAC 與同一台 N310 上的其他 UHD 工具。天線測試將 BS 發射天線接 **RF0 TX/RX**、UE 接收天線接 **RF0 RX2**，在允許的測試頻率及場地送偏移單音。有線對照可用 **BS N310 RF0 TX/RX → 衰減鏈 → UE N310 RF0 RX2**。有線發射前，按預期最大 TX 輸出與接收埠規格計算並核對衰減。輸入功率無法確認時，先用額定量測設備驗證衰減鏈，再接 RX。[Ettus N310 規格與前面板](https://kb.ettus.com/N300/N310)

在兩台 PC 各執行一次。`UHD_EXAMPLES` 採實際存在且與主機 UHD 相符的路徑。

~~~bash
uhd_config_info --version
find /usr/local/lib/uhd/examples /usr/lib/uhd/examples \
  -maxdepth 1 -type f \
  \( -name tx_waveforms -o -name rx_ascii_art_dft -o -name benchmark_rate \) \
  2>/dev/null

UHD_EXAMPLES=/usr/local/lib/uhd/examples  # 若 find 顯示在 /usr/lib，設成該路徑
"$UHD_EXAMPLES/tx_waveforms" --help
"$UHD_EXAMPLES/rx_ascii_art_dft" --help
~~~

| N310 前面板 | UHD 4.9 的 subdev | 單路測試用法 |
| --- | --- | --- |
| RF0 | A:0 | 預設基線 |
| RF1 | A:1 | 實際接 RF1 時改用 |
| RF2 | B:0 | 實際接 RF2 時改用 |
| RF3 | B:1 | 實際接 RF3 時改用 |

`--subdev` 選實體 RF 路徑。TX 命令中的 `--channels 0` 選已指定單一路徑的第 0 路。`--ant` 選該 RF 群組的接頭。兩端的 IP 填各自 PC 所接的 N310 串流位址，檢查序號以免選錯設備。[Ettus N310 通道對照](https://kb.ettus.com/N300/N310_Getting_Started_Guides)

### 2.2 UE PC 先開終端頻譜

以下 IP 是範例，先依各自網路設定替換。3.5 GHz 為本文件的 N310 直發示例，兩端 N310 使用 125 MHz 主時鐘及其 1/16 的 7.8125 MS/s，讓約 +0.977 MHz 單音落在畫面內。

~~~bash
RX_N310=192.168.20.2
ip route get "$RX_N310"
uhd_usrp_probe --args "type=n3xx,addr=$RX_N310,master_clock_rate=125e6"

"$UHD_EXAMPLES/rx_ascii_art_dft" \
  --args "type=n3xx,addr=$RX_N310,master_clock_rate=125e6" \
  --freq 3.5e9 --rate 7.8125e6 --gain 20 --ref internal \
  --subdev "A:0" --ant "RX2" --num-bins 512 \
  --ref-lvl 0 --dyn-rng 100
~~~

確認日誌的實際 RX rate、調諧頻率和 RF 路徑。TX 還沒開時先看底噪與中心附近本來就有的尖峰。`--ref-lvl` 和 `--dyn-rng` 改的是顯示刻度。輸入 dBm 須由校準過的儀器取得。[UHD 4.9.0.1 RX 範例原始碼](https://github.com/EttusResearch/uhd/blob/v4.9.0.1/host/examples/rx_ascii_art_dft.cpp)

### 2.3 BS PC 發射偏移單音

確認天線或有線衰減鏈及接收端後，從低增益、低波形振幅開始。此範例送出約 10 秒的單音，便於比對 TX 開啟與停止前後。

~~~bash
TX_N310=192.168.10.2
ip route get "$TX_N310"
uhd_usrp_probe --args "type=n3xx,addr=$TX_N310,master_clock_rate=125e6"

"$UHD_EXAMPLES/tx_waveforms" \
  --args "type=n3xx,addr=$TX_N310,master_clock_rate=125e6" \
  --freq 3.5e9 --rate 7.8125e6 --gain 0 --ampl 0.1 --ref internal \
  --subdev "A:0" --ant "TX/RX" --channels 0 \
  --wave-type SINE --wave-freq 976562.5 --nsamps 78125000
~~~

在 UE 應看到中心右側約 **+0.977 MHz** 的尖峰（約 **3.500977 GHz**）。單音到期後，該偏移尖峰應回落。重複一次，核對它會隨 TX 開關出現與消失。記下兩端實際 rate、埠、增益、峰值及底噪，保存頻譜畫面。必要時保持其餘設定不變，將 TX 的 `--wave-freq` 改成 `1953125`，確認尖峰跟到中心右側約 +1.953 MHz。結束後關閉 RX 工具，再依第 3 節完成三天線接線。[UHD 4.9.0.1 TX 範例原始碼](https://github.com/EttusResearch/uhd/blob/v4.9.0.1/host/examples/tx_waveforms.cpp)

### 2.4 收不到時先看哪一層

| 觀察 | 排查 |
| --- | --- |
| `uhd_usrp_probe` 找不到裝置或顯示 claim 問題 | 核對 IP、路由、介面、序號和 UHD 版本。先結束佔用該台 N310 的程序。 |
| 頻譜有底噪，沒有偏移尖峰 | 比對 TX/RX 實際中心頻率、取樣率、`subdev`、`ant` 和接線。確認偏移小於 RX 取樣率的一半。保持同一衰減鏈，以頻譜儀查 RX 入口。 |
| 只有中心尖峰 | 先做 TX 開／關與兩個偏移頻率的對照。保留會跟著偏移移動的峰作為單音證據。 |
| UHD 頻率回報正確，儀器測到別的頻率 | 記錄兩端實際 RF、DSP 調諧與頻譜。以 N310 直發、有線衰減對照及實際調諧日誌定位錯頻。 |
| 終端出現 U 或 O | 查 TX underflow 或 RX overrun 及實際取樣率。先建立低速基線，再跑獨立串流測試。 |
| 單音通過，OpenISAC 仍未同步 | 回到正式 YAML，查取樣率、中心頻率、ZC／導頻、TDD 和 CFO，並確認是否有 RX overflow 或吃不到有效幀。 |

### 2.5 以正式取樣率驗證 PC 與 N310 串流

以下以 125 MS/s 的 UE RX 為例。如本輪是 122.88 MS/s，將 master clock 與 `--rx_rate` 一起改為 `122.88e6`。也可將 TX、RX 分開驗，再依實驗的實際使用情境測同時收發。執行 TX 測試前先準備合適的負載或已核對的衰減鏈。看測試摘要的 overrun、drop、sequence error、timeout 與 TX underflow，保存結果供 OpenISAC 對照。此步驗證 UHD 串流傳輸能力。

~~~bash
set -o pipefail
"$UHD_EXAMPLES/benchmark_rate" \
  --args "type=n3xx,addr=$RX_N310,master_clock_rate=125e6" \
  --rx_subdev "A:0" --rx_channels 0 --rx_rate 125e6 --duration 30 \
  2>&1 | tee ue_n310_rx_125msps.log
~~~

BS 的單路 TX 串流測試。在 BS PC 使用 2.3 已設定的 `TX_N310`，並先確認 RF0 TX/RX 已接妥合適負載。

~~~bash
set -o pipefail
"$UHD_EXAMPLES/benchmark_rate" \
  --args "type=n3xx,addr=$TX_N310,master_clock_rate=125e6" \
  --tx_subdev "A:0" --tx_channels 0 --tx_rate 125e6 --duration 30 \
  2>&1 | tee bs_n310_tx_125msps.log
~~~

[UHD 4.9.0.1 benchmark_rate 原始碼](https://github.com/EttusResearch/uhd/blob/v4.9.0.1/host/examples/benchmark_rate.cpp)

## 3. N310 三天線接線與校正

1. **BS RF0 TX/RX** 接下行發射天線，同一波形照射目標。**BS RF0 RX2** 接第二根天線收自己的回波。**UE RF0 RX2** 接第三根天線收下行，在 UE YAML 的 `downlink` 區塊明確設 `rx_antenna: RX2`，並維持 `rx_channel: 0`。拍下接線與相對位置。
2. 校正 BS 感測 alignment。依《設備校正》建立已核對輸入功率的有線回環，只啟動 BS，於對應的 `sensing.rx_channels[0]` 開啟 `enable_system_delay_estimation`。從 BS log 找 `alignment_suggest`，將建議值填入該通道的 `alignment`。恢復正式設定與接線，再以已知距離的反射體驗證距離零點。
3. 若後續另測 N310 雙向 TDD，選用雙方支援且已核對 RF 端口的成對配置，再校正 UL。先等 UE 下行鎖定，以實際 OTA 或有線場景送 UL 測試封包，查 BS 的 UL ZC 延遲峰與封包解碼。每次只改 BS `uplink.bs_dl_ul_timing_diff` 或 UE `uplink.ue_timing_advance` 其中一項，重啟後重新量測。CFO 由軟體自動估測及補償，量測中記錄其殘差與跳變。

| 校正路徑 | YAML 欄位 | 推薦初值（samples） |
| --- | --- | ---: |
| N310 → N310 直連 | BS `sensing.rx_channels[0].alignment` | 85 |

85 samples 是既有直連校正的參考起點。30.72 MS/s 的雙機範本內填 67 samples，依本輪取樣率與接線量得的 `alignment_suggest` 更新，並記錄實測結果。[設備校正](docs/設備校正.docx)

## 4. 啟動 OpenISAC 並驗證資料路徑

### 4.1 建置與成對配置

首次建置或程式變更時，在兩台 PC 各自的專案根目錄操作。`AFF3CT_ROOT` 要和安裝位置一致。

~~~bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DAFF3CT_ROOT=/opt/aff3ct
cmake --build build --parallel
~~~

將本輪設定分別放至 BS PC 的 `build/BS.yaml`、UE PC 的 `build/UE.yaml`。先設定唯一錄製資料夾，避免重用已存在的 Dataset 路徑。核對 `offline_recorder.output_dir` 是否為本次計畫的輸出位置。[安裝與啟動手冊](Start_Guide_zh-TW.md)

### 4.2 啟動 UE 與 BS

~~~bash
# UE PC，先執行
cd build
./UE > UE.log 2>&1
~~~

~~~bash
# BS PC，再執行
cd build
./BS > BS.log 2>&1
~~~

在第二終端從各自 build 用 `tail -F UE.log` 或 `tail -F BS.log` 監看。UE 先看到下行鎖定，再看能否持續解碼。有 UL 的案例要看 BS 實際解出上行。`BURST_ACK` 代表本機 UHD 發射事件。遠端送達以對端解碼、序號或 CSI token 驗證。

### 4.3 測一小段實際封包

先準備已連到實際 UDP 輸出埠的接收程式或 Dataset 錄製，再發測試包。原始雙機配置的 DL 從 BS 本機 50000 注入，UE 由 50001 輸出。其他案例依載入的 YAML 核對各端注入與輸出埠。

~~~bash
# BS PC 專案根目錄，DL 冒煙測試
python3 -B scripts/udp_sender.py --host 127.0.0.1 --port 50000 \
  --duration 10 --interval 0.05 --payload-bytes 256
~~~

這批測試流量可能觸發 `first_payload` 錄製。正式量測需使用獨立 Dataset。以正式負載前一輪先驗證，再換正式輸出路徑重啟。確認 BS 沒有持續供幀逾時，UE 沒有反覆重搜，接收端能持續得到正確 payload。

## 5. 正式量測、驗收與歸檔

### 固定 QPSK 與單站動態配置

先用固定 QPSK 量空場及已知距離目標。確認 UE 持續收到 DL 測試包，BS 有完整 CPI 且目標峰與距離真值相符。再用原始雙機範本的單站動態設定，保留 BS 回波 CSI 求解與 DL 公告，核對計畫實際發射及 UE 解碼。使用相同發射功率條件、負載、擺位和感測參數對照兩組。兩組均可使用 `first_payload` 觸發錄製。

### 每輪收尾

1. 先停流量，讓錄製寫完，再正常關閉 BS／UE。確認兩端 `dataset.json` 顯示完成，核對 `recorder_stats.json`、`events.jsonl`、有效幀數與錄製時間窗。
2. 從專案根目錄執行下列指令。將資料夾換成實際的 BS／UE Dataset 路徑。通訊分析傳入能找到對應兩端資料的共同目錄。

~~~bash
BS_DATASET=/path/to/bs_dataset
UE_DATASET=/path/to/ue_dataset
RUN_DATASET=/path/to/run_with_both_datasets
python3 -B scripts/check_recording.py "$BS_DATASET"
python3 -B scripts/check_recording.py "$UE_DATASET"
python3 -B scripts/analyze_communication_recording.py "$RUN_DATASET" --no-open-plots
python3 -B scripts/analyze_sensing_recording.py "$BS_DATASET" \
  --mode monostatic --no-open-plots
~~~

3. 通訊按有效封包分母計 PER、goodput 和配對數。報 BER 時標明位元域與配對／真值。感測先確認完整 CPI，再用同一 RD／MTI／CFAR 參數，以獨立空場驗證 Pfa，比較 Pd、漏檢率及測距 RMSE。
4. 記錄首個異常與時間。RX overflow、TX underflow、同步 RESET、截斷錄製或無法配對時，按預填門檻判定有效範圍與是否重測。保留失敗輪，以新 Dataset ID 重測，每輪只改一項。
5. 歸檔實際 YAML、Git commit、設備與韌體、接線照片、校正值、單音／benchmark 結果、日誌、Dataset、分析參數和報告。

| 歸檔欄位 | 本輪填寫 |
| --- | --- |
| 日期、輪次、場景、對照組與唯一變因 | |
| BS／UE 電源模式、CPU governor、時脈來源／鎖定 | |
| 兩台 N310 的供電、SFP 埠、NIC、速率、MTU、jumbo ping | |
| 天線位置與方向、RF 埠、磁碟可用空間 | |
| BS／UE Dataset ID、校正值 | |
| 正式量測時間窗、發送／收到／配對數、有效 CPI | |
| CSI token、plan ID、首次發射幀 | |
| 首個異常、有效資料範圍、是否重測與歸檔位置 | |

## 6. 額外場景：TMYTEK 28 GHz

使用 TMYTEK 時，保留第 1 節的 N310 與 PC 檢查，先用第 2 節完成 N310 直發基線，再加入 UD Box、兩台 BBox One 與一台 BBox Lite。使用 [1216 成對配置](config/1216/README.md) 或已驗證的同場景模板。1216 的 00 Guard 掃描與 01／02 波形不同，依實際 YAML 記錄取樣率、FFT、導頻、有效頻寬與 Guard。DC0／DC8 對照固定擺位、增益及實際 Guard。

### 6.1 供電、IF／RF 接線與校正

1. 按各台銘牌核對電源和接頭，確認散熱、序號及原廠控制介面。檢查 IF、28 GHz RF 線和轉接頭，按方向與設備標記。BS RF0 TX/RX 走 TDD 主路徑，BS RF0 RX2 收回波。兩台 BBox One 分別服務主路徑及感測 RX。UE RF0 TX/RX 接 BBox Lite。逐段核對 IF／RF、波束、增益與實際接收功率。28 GHz 的 RF 需經轉頻回到相應 IF 才能接 N310。
2. 重新量測感測 alignment 與 UL timing。在經 UD Box IF 的回環，BS `sensing.rx_channels[0].alignment` 可從 **204 samples** 起試。TMYTEK BS 的 `uplink.bs_dl_ul_timing_diff` 可從 **310 samples** 起試，UE 的 `uplink.ue_timing_advance` 可從 **63 samples** 起試。依實測覆核並記錄，換線路或取樣率就重新校正。

### 6.2 TMYTEK 控制網路

把控制 LAN 與 N310 串流網段分開檢查。直連設備沒有 DHCP 時，將 PC 控制網口設同網段、不同位址的靜態 IPv4，遮罩依設備設定。保留自動連線及專用路由，控制埠不配置預設閘道。一般控制 LAN 可用 MTU 1500。先前實驗曾在 DHCP 等待約 45 秒後自動斷線，啟用後等超過 45 秒再查一次。

~~~bash
BBOX_IF=enp0s31f6            # 換成實際控制網口
BBOX_IP=填入設備實際IPv4位址
ip -br addr show dev "$BBOX_IF"
nmcli -f GENERAL.STATE,GENERAL.CONNECTION,IP4.ADDRESS device show "$BBOX_IF"
ip route get "$BBOX_IP"
ping -4 -I "$BBOX_IF" -c 4 "$BBOX_IP"
~~~

設備若不回 ICMP，改用原廠控制介面確認可讀序號和模式。依第 6.3 節啟動橋接後核對 BS 本機 19029、UE 本機 19028 與實際 RX 確認。介面自行下線時查 `journalctl -b -u NetworkManager` 中該介面的 DHCP 與連線紀錄。[NetworkManager IPv4 設定](https://networkmanager.dev/docs/api/latest/nm-settings-nmcli.html)

### 6.3 啟動橋接並驗證切換

TMYTEK 先完成頻率、波束及模式等設備端初始化。控制埠以同網段、相異位址的固定 IPv4 連設備，控制 NIC 不作預設路由。各 PC 在專案根目錄的獨立終端啟動橋接，序號替換為該台設備的實際值。

~~~bash
# UE PC
UE_LITE_SERIAL=填入本機的BBoxLite序號
.venv/bin/python scripts/bbox_lite_bridge.py \
  --device-model lite --serial "$UE_LITE_SERIAL" --skip-frequency --listen-port 19028
~~~

~~~bash
# BS PC
BS_ONE_SERIAL=填入本機的BBoxOne序號
.venv/bin/python scripts/bbox_lite_bridge.py \
  --device-model one --serial "$BS_ONE_SERIAL" --skip-frequency --listen-port 19029
~~~

各 PC 在另一個終端用 `ss -ltn` 核對本機監聽埠。出現初始 RX 確認失敗時，先看設備 LAN、橋接監聽、`RX` 命令與 `OK`／`ER` 回覆時間。

橋接就緒後依第 4.2 節啟動 UE 與 BS。先做短測並核對兩端 RX／TX 切換、延遲、Guard 餘裕與實際遠端解碼。1216 若需手動測 UL，於 UE 的專案根目錄執行下列範例，並查 BS 接收／輸出 50003。端口依實際 YAML 調整。

~~~bash
python3 -B scripts/udp_sender.py --host 127.0.0.1 --port 50002 \
  --duration 10 --interval 0.05 --payload-bytes 256
~~~

### 6.4 One-shot 與 Realtime

#### One-shot

由 BS PC 的 **同一個 build** 開面板。面板按「開始收集 CSI」→等求解成功→「上傳控制計畫」→核對 BS／UE 同一 plan ID 生效→「開始正式量測」。面板正式量測會送出其設定的 DL 流量。本輪需固定方案時，另核對沒有切成別的 plan ID。若本輪只驗方案，留 CSI、計畫事件和配置即可。

~~~bash
../.venv/bin/python ../scripts/one_shot_panel.py --bs-config BS.yaml
~~~

求解失敗時先分辨 **CSI 未收齊**與 **收到 CSI 但不可行**。依 token 對照 BS 探測、UE 回報和 BS 求解事件，再看弱載波組、功率上限及 DL 後段導頻覆蓋。中心挖空與幀內補導頻是不同的對照。

#### Realtime

以固定負載觀察連續的 CSI 回報、求解、公告與計畫首次發射。分開記錄「相鄰計畫首次發射間隔」與「該筆 CSI 的來源幀到首次發射延遲」。依需求用 `immediate` 保存暖機至正式量測的轉換，或用 `first_payload` 讓有效封包觸發錄製。對照與測試組維持相同負載、錄製長度和分析口徑。

另將設備序號、供電狀態、每段轉頻與波束、橋接埠、Guard 及切換日誌與本輪 Dataset 一起歸檔。停止發射並正常關閉 BS／UE 後，再關閉橋接與 TMYTEK 設備。

更多已知問題與狀態見 [曾經遇到問題與解法](曾經遇到問題與解法.md)。

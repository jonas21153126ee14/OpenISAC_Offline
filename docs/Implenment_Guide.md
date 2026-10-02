# USRP N310 實體實作、初始化與 PC 最佳化完整指南

本文件適用於目前 `OpenISAC_Offline_Power_Control` checkout，目標是讓操作者能從「設備尚未接線」開始，完成：

1. PC、N310、10GbE 與 RF 硬體初始化；
2. 單台 N310 monostatic 基準；
3. 兩台 N310／兩台 PC 的 BS、UE 基準；
4. CPU isolation、NIC IRQ、CPU governor、socket buffer 與儲存最佳化；
5. 啟動前、執行中、停止後的檢測與驗收。

Power Control 的完整階段測試請參考 [Power Control 文件](Power_Control/README.md)；硬體初始化、啟動與故障定位統一由本文件維護。

---

## 1. 先決定實驗架構

### 1.1 單台 N310＋單台 PC

用途：BS 同時發射並接收目標回波，執行 monostatic sensing。

- N310 RF0 `TX/RX`：BS TX 天線；
- N310 RF0 `RX2`：BS monostatic RX 天線；
- UHD channel：TX 與 RX 都是 channel `0`，`RX2` 是 channel 0 的 RX antenna 選擇，不是另一個 UHD channel；
- `clock_source: internal`、`time_source: internal`；
- 只啟動 `BS`，不啟動 `UE`、ChannelSimulator 或 uplink sender；
- 同一台 N310 內部共用時脈，這個基準不需要外部 10 MHz／PPS。

N310 有 RF0～RF3 四條 RF transceiver chain，因此整機可提供 4 TX／4 RX。每條 RF chain 的 `TX/RX` 與 `RX2` 是端口選擇，不代表一條 chain 有兩個可同時獨立串流的 RX channel。

### 1.2 兩台 N310＋兩台 PC

用途：PC-A/N310-A 為 BS，PC-B/N310-B 為 UE；可同時保留 BS monostatic 與 UE bistatic 資料。

建議兩天線接法：

| 站點 | 端口 | 用途 |
| --- | --- | --- |
| BS N310 RF0 `TX/RX` | BS TX 天線 | Downlink TX |
| BS N310 RF0 `RX2` | BS RX 天線 | Monostatic RX／TDD uplink RX |
| UE N310 RF0 `TX/RX` | UE TX 天線 | TDD uplink TX |
| UE N310 RF0 `RX2` | UE RX 天線 | Downlink RX／bistatic RX |


目前 UE runtime YAML 沒有獨立的 `downlink.rx_antenna` 欄位，程式也沒有顯式呼叫 UE downlink 的 `set_rx_antenna()`。因此首次接線前必須以目前 UHD 版本確認 channel 0 的實際預設 RX antenna；若不能證明是 `RX2`，不可只靠面板位置猜測，應先補上可設定、可記錄的 UE RX antenna 功能後再做正式實驗。

兩台 N310 的同步分兩種：

- **初始通訊 bring-up**：兩台可各用 `internal/internal`。每幀必須重新做 timing、CFO、channel estimation；資料只能視為非相干通訊基準。
- **正式跨設備 bistatic／相位／長時間 Doppler 實驗**：使用外部時鐘／PPS 分配器，以星狀拓撲同時送 10 MHz 與 PPS 到兩台 N310。

N310 後面板沒有兩個可分別輸出 10 MHz 與 PPS 的獨立 Master 輸出，不能假設由一台 N310 同時直接餵另一台完整的 10 MHz＋PPS。

---

## 2. 不可跳過的 RF 與人身安全

### 2.1 絕對規則

1. TX 端未接 50 Ω dummy load、量測儀器或天線前，不啟動任何 TX 程式。
2. 不得把 `TX/RX` 無衰減直接接到任何 `RX2`／`TX/RX` 接收端。
3. N310 面板標示的最大值是損壞上限，不是實驗目標：TX OUTPUT MAX `+20 dBm`、RX INPUT MAX `-15 dBm`；仍應以手上設備的面板與 datasheet 為準。
4. 同軸回環必須先計算最壞情況接收功率：

   ```text
   P_RX,worst = P_TX,worst - 固定衰減 - 線材/分配器損耗
   ```

   `P_RX,worst` 必須低於 RX 最大輸入；考慮儀器誤差與瞬態時，另外保留足夠工程餘量。
5. `tx_gain` 是 UHD RF gain 設定，不是 connector output dBm。不能把 `tx_gain: 30` 解讀成 `30 dBm`，也不能把模板註解當作安全量測證明。
6. 首次 TX 使用 probe 顯示的**最低可接受 gain**、低數位振幅、dummy load／衰減器與功率計。確認實測 connector power 後才逐步增加。
7. OTA 只使用合法頻率、頻寬、功率與天線；實驗室內優先使用屏蔽箱或 conducted setup。
8. N310 與天線接頭需做 ESD 防護；接線、換 attenuator、換天線前停止 TX。

### 2.2 每次上電前檢查表

- [ ] N310 進出風口未阻塞；
- [ ] 使用額定且接線正確的原廠／合規電源；
- [ ] SFP+ 模組、DAC/AOC 或光纖與 NIC 相容；
- [ ] RF TX 已接 dummy load、衰減量測路徑或合法天線；
- [ ] RX 前端不可能超過面板最大輸入；
- [ ] 所有 SMA 都是 50 Ω，接頭沒有鬆動或中心針損壞；
- [ ] 外部 10 MHz 不超過 `REF IN` 面板限制；PPS 不超過 `PPS/TRIG IN` 面板限制；
- [ ] 沒有其他 UHD 程式正在占用同一台 N310。

---

## 3. 實驗前應準備的設備與紀錄

### 3.1 必要設備

- 一台或兩台 USRP N310；
- 每台 N310 一台 Linux PC；
- 每台 PC 一個獨立 10GbE NIC；
- SFP+ DAC、AOC 或相容光纖模組；
- 50 Ω dummy load、固定衰減器、低損耗同軸線；
- 頻譜分析儀或 RF power meter；
- TX/RX 天線與固定支架；
- 正式雙站同步時使用外部 10 MHz＋PPS 分配器與等長線材。

### 3.2 PC 最低可用條件

- 10GbE NIC 直接連接 N310 streaming port；
- 本機 SSD/NVMe，不把 Recorder 寫到網路磁碟；
- CPU logical ID 能涵蓋 YAML 內所有 core；
- 足夠 RAM，執行期間不發生 swap；
- Host UHD 與 N310 filesystem／FPGA image 相容；
- BS、UE PC 使用同一 Git commit、相同 build type 與相容 UHD 版本。

`sc16` 每個 complex sample 為 4 bytes。單一 30.72 MS/s stream 的純 sample payload約為：

```text
30.72e6 × 4 = 122.88 MB/s
```

多 TX/RX stream、host `fc32` 轉換、metadata、Recorder grid/channel/RD 與檔案系統會再增加 CPU、RAM、網路與磁碟負載，不能只用 122.88 MB/s 評估整機。

### 3.3 每個 Run 必須保存

- N310 serial、FPGA、MPM、device UHD 與 host UHD 版本；
- Git commit、dirty status、build type；
- BS/UE runtime YAML；
- 天線、線材、衰減器、幾何與照片；
- `uhd_usrp_probe`、`ethtool`、CPU topology 與 isolation plan；
- 啟動/停止時間、BS/UE log、sender log；
- RF power／頻譜量測；
- Dataset、Recorder health 與分析結果；
- 所有失敗與警告，不只保存成功 Run。

---

## 4. PC 與軟體基準檢查

以下命令在每台 Linux PC 的 repository root 執行：

```bash
cd /home/jasmine/workarea/OpenISAC_Offline_Power_Control
export OPENISAC_ROOT="$PWD"
mkdir -p build/data/hardware_precheck
```

### 4.1 記錄作業系統、核心與 CPU

```bash
uname -a | tee build/data/hardware_precheck/uname.txt
cat /etc/os-release | tee build/data/hardware_precheck/os-release.txt
nproc --all | tee build/data/hardware_precheck/nproc.txt
lscpu -e=CPU,CORE,SOCKET,NODE,ONLINE,MAXMHZ \
  | tee build/data/hardware_precheck/lscpu.txt
free -h | tee build/data/hardware_precheck/free.txt
swapon --show | tee build/data/hardware_precheck/swap.txt
df -hT | tee build/data/hardware_precheck/df.txt
```

合格條件：YAML 內沒有超出 `0..nproc-1` 的 CPU ID；正式 Run 期間 RAM 有餘量且沒有持續 swap in/out。

### 4.2 確認 build 與 runtime dependency

```bash
test -x build/BS
test -x build/UE
python3 -c 'import yaml; print(yaml.__version__)'
uhd_config_info --version
uhd_config_info --build-date
```

若 `isolate_cpus.py` 顯示缺少 PyYAML：

```bash
sudo apt-get install python3-yaml
```

若尚未 build，先依專案 Start Guide 完成 Release build；硬體效能 Run 不使用 Debug build。

### 4.3 清除舊程序的只讀檢查

```bash
pgrep -a -f '(^|/)(BS|UE|ChannelSimulator)( |$)' || true
ss -lunp | grep -E ':(50000|50001|50002|50003)\b' || true
```

若找到程序，先辨識它是否屬於其他使用者或實驗；只有確定是本次舊 Run 才正常停止。不要直接使用 `kill -9`。

---

## 5. 10GbE NIC 初始化

### 5.1 找出專用 NIC

```bash
ip -br link
ip -br address
lspci -nnk | grep -A3 -i ethernet
```

將正確的 N310 專用介面填入變數。**不可選到 SSH／Internet 管理介面。**

```bash
export N310_IF=enp5s0f0
export N310_IP=192.168.20.2
export HOST_IP=192.168.20.1
```

確認 link 與 driver：

```bash
ethtool "$N310_IF"
readlink -f "/sys/class/net/$N310_IF/device/driver"
cat "/sys/class/net/$N310_IF/device/numa_node"
```

合格條件：`Speed: 10000Mb/s`、`Link detected: yes`。若只有 1Gb/s，先處理 NIC/SFP+/線材/FPGA image，不啟動 30.72 MS/s 實驗。

### 5.2 暫時設定 PC IP 與 MTU

標準 N310 SFP1 10GbE factory network 是 N310 `192.168.20.2/24`、PC `192.168.20.1/24`、MTU 9000。以下設定重開機後可能消失：

```bash
sudo ip link set dev "$N310_IF" down
sudo ip address replace "$HOST_IP/24" dev "$N310_IF"
sudo ip link set dev "$N310_IF" mtu 9000
sudo ip link set dev "$N310_IF" up
sudo ip route replace 192.168.20.0/24 dev "$N310_IF" src "$HOST_IP"
```

若 NetworkManager 會覆寫設定，建立或修改專用 connection profile，並確認沒有 gateway、DNS 或 default route。實驗 NIC 不應承載一般網路流量。

新的兩台 N310 範本在 BS/UE 都使用 `192.168.20.2`。這只適用於兩台 N310 各自直連不同 PC 的隔離實體網段；否則必須改為實際且不衝突的 IP。

### 5.3 檢測一般 ping 與 jumbo frame

```bash
ping -I "$N310_IF" -c 5 "$N310_IP"
ping -I "$N310_IF" -M do -s 8972 -c 5 "$N310_IP"
```

合格條件：兩者 0% packet loss；jumbo ping 沒有 `message too long` 或 fragmentation。若一般 ping 成功但 jumbo ping 失敗，PC、N310、switch 中至少一處 MTU 不一致。

### 5.4 保存 NIC 初始 counter

```bash
ip -s link show dev "$N310_IF" \
  | tee build/data/hardware_precheck/ip-link-before.txt
ethtool -S "$N310_IF" \
  | tee build/data/hardware_precheck/ethtool-stats-before.txt
```

正式 Run 後再保存一次並比較。`rx_missed_errors`、CRC、drop、FIFO、timeout 或 sequence 相關 counter 不應持續增加。

---

## 6. N310 第一次上電與 UHD 初始化

### 6.1 接線與上電順序

1. PC、N310 均關閉或停止所有 UHD 程式。
2. TX 接 dummy load／量測路徑；RX 接安全衰減路徑或天線。
3. 將 10GbE PC NIC 接到 N310 SFP1。
4. 若 N310 的 `/etc/uhd/mpm.conf` 預設為 external clock，必須在 N310 上電前先接入有效 reference。
5. 接電源並開機；等到 network link 與管理介面可回應。
6. 第一次 UHD session 可能較久，因為 N310 會初始化 clocks、JESD、AD9371 firmware/calibration 與 RFIC multi-chip synchronization；不要在初始化中途斷電。

### 6.2 裝置搜尋

```bash
uhd_find_devices --args "type=n3xx,addr=$N310_IP" \
  | tee build/data/hardware_precheck/uhd-find.txt
```

合格條件：只找到預期 N310，serial 與設備標籤一致。找不到時先處理 NIC/IP，不要用 broadcast 掃描代替明確 `addr`。

### 6.3 完整 probe

單台 internal baseline：

```bash
uhd_usrp_probe \
  --args "type=n3xx,addr=$N310_IP,master_clock_rate=122.88e6,clock_source=internal,time_source=internal" \
  |& tee build/data/hardware_precheck/uhd-probe-internal.txt
```

應確認：

- product 是 N310；
- serial、FPGA、MPM/UHD 版本已保存；
- RX/TX channel 數為 4；
- RF0～RF3 mapping 符合目前 UHD 版本；
- channel 0 可用 RX antenna 列表包含預期 `RX2`／`TX/RX`；
- requested MCR 為 122.88 MHz；
- gain range、frequency range、bandwidth 與 sensor 可讀；
- 沒有 host/device compatibility warning、JESD failure 或 reference unlock。

### 6.4 檢查 Host／Device UHD 相容性

Host：

```bash
uhd_config_info --version
uhd_config_info --build-date
```

若已設定 N310 管理 IP，可 SSH 到 N310 後執行：

```bash
uhd_config_info --version
cat /etc/os-release
```

只有在 probe 明確顯示 image／filesystem／FPGA 不相容時，才依 Ettus 官方 Getting Started Guide 更新。不要在正式實驗當天盲目更新，也不要讓兩台 N310 使用不同 image。更新前保存目前版本、SD card 備份與回復方法。

### 6.5 固定暖機基準

硬體校正與 oscillator 會受溫度影響。實驗室應定義固定暖機程序，例如上電後至少等待一段固定時間，並在 sensor 溫度趨於穩定後才開始正式 Run。固定時間是實驗規範，不是 N310 的通用保證；每次都需記錄實際暖機時間與環境溫度。

---

## 7. Clock／PPS 設置與驗證

### 7.1 單台 monostatic

使用：

```yaml
clock_time:
  clock_source: internal
  time_source: internal
```

同一台 N310 的 TX/RX 共用內部 reference。外部 10 MHz／PPS 不是單台 monostatic bring-up 的必要條件。

### 7.2 兩台、無外部 10 MHz/PPS

兩台都設定 `internal/internal` 可以做初始封包通訊，但必須接受：

- carrier frequency offset 與 phase 持續漂移；
- sample clock mismatch 造成長時間 timing drift；
- 兩台 device time epoch 不一致；
- 跨設備 phase、absolute timing、相干 Doppler／AoA 不可信；
- matched-frame coverage 可能因同步 reset 降低。

這類 Run 必須標記 `unsynchronized_internal_clocks`，不可當成正式跨設備相干結果。

### 7.3 兩台、外部同步

正確星狀接法：

```text
10 MHz distributor OUT 1  -> BS REF IN
10 MHz distributor OUT 2  -> UE REF IN
PPS distributor OUT 1     -> BS PPS/TRIG IN
PPS distributor OUT 2     -> UE PPS/TRIG IN
```

要求：

- 同一 source 產生同步的 10 MHz 與 PPS；
- 使用等長、同型號、50 Ω 線材；
- source level 不超過 N310 面板限制；
- 先接 reference/PPS，再依設備設定上電；
- BS、UE 都使用 `external/external`；
- 不把 `TRIG OUT` 同時當成獨立 10 MHz 與 PPS 兩路輸出。

Probe：

```bash
uhd_usrp_probe \
  --args "type=n3xx,addr=$N310_IP,master_clock_rate=122.88e6,clock_source=external,time_source=external" \
  |& tee build/data/hardware_precheck/uhd-probe-external.txt
```

若安裝 UHD example，可進一步列出 sensors／檢測 PPS：

```bash
usrp_list_sensors --args "type=n3xx,addr=$N310_IP,clock_source=external,time_source=external"
test_pps_input --args "type=n3xx,addr=$N310_IP,clock_source=external,time_source=external"
```

合格條件：兩台 `REF` lock、PPS sensor/LED 正常且沒有 unlock。只接 10 MHz 可同頻但不能證明兩台時間 epoch 對齊。

---

## 8. CPU topology 規劃

### 8.1 不可直接複製別台 PC 的 CPU 編號

先檢查：

```bash
nproc --all
lscpu -e=CPU,CORE,SOCKET,NODE,ONLINE,MAXMHZ
```

檢查每個候選 CPU 的 SMT sibling：

```bash
for cpu in $(seq 0 $(( $(nproc --all) - 1 ))); do
  printf 'CPU %s siblings=' "$cpu"
  cat "/sys/devices/system/cpu/cpu${cpu}/topology/thread_siblings_list"
done
```

原則：

1. USRP sample ingest/send、main thread 優先使用不同 physical core；
2. 不把兩個高負載 critical thread 放在同一 physical core 的兩個 SMT sibling；
3. NIC IRQ core 不與 critical application core 重疊；
4. CPU、NIC 與 NVMe 儘可能位於同一 NUMA node；
5. 至少留一組 system CPU 給 kernel、SSH、logging、disk IRQ；
6. core 不足時使用 `-1` 取消次要 worker 的 explicit affinity，而不是填入不存在的 ID。

目前模板的典型角色：

| YAML 欄位 | 角色 |
| --- | --- |
| BS `downlink_cpu_cores[0]` | USRP TX sample thread |
| BS `sensing.rx_channels[].rx_cpu_core` | sensing RX ingest |
| BS `main_cpu_core` | BS main thread |
| UE `downlink_cpu_cores[0]` | USRP RX sample thread |
| UE `uplink_cpu_cores[2]` | uplink TX send；只有 uplink vector 足夠長且 enabled 時 |
| UE `main_cpu_core` | UE main thread |

OFDM、LDPC、sensing processing 與 UDP worker 雖然重要，但專案的預設 isolation plan 不會全部隔離，避免 system CPU 被完全耗盡。

### 8.2 檢查 NUMA

```bash
cat "/sys/class/net/$N310_IF/device/numa_node"
numactl --hardware 2>/dev/null || true
lsblk -o NAME,TYPE,SIZE,ROTA,MOUNTPOINTS
```

若 NIC NUMA node 是 `0`，優先從 node 0 選擇 sample I/O cores；但不能因此讓 IRQ 與 application thread 使用同一 CPU。

---

## 9. 專案的 CPU isolation：完整操作

### 9.1 這個工具實際做什麼

`scripts/isolate_cpus.py` 是 **systemd cgroup soft isolation**，不是 kernel boot `isolcpus`：

- 從 `BS.yaml`／`UE.yaml` 解析 critical cores；
- 將 `system.slice`、`user.slice`、`init.scope` 限制在 critical cores 的補集；
- 保存 `/tmp/isolate_cpus_state.json`；
- 使用 `systemd-run` 在 `rt-workload.slice` 啟動 BS/UE；
- process 仍可使用全部 CPU，critical threads再由 YAML affinity 固定；
- 非 critical worker 可留在 system cores，避免只剩少數 reserved core 而互相阻塞。

預設不要使用 `run --app-only`；它會把整個 process 限制在 reserved cores，容易讓 OFDM、LDPC、Recorder、logging 與 UDP worker 爭用。

### 9.2 先建立 runtime YAML

下列雙機範本預設為 Joint 動態模式。若只做 QPSK 同步診斷，兩端先將 `power_control.enabled`、`optimizer_enabled`、`dynamic_enabled` 設為 `false`；no-UL 比較使用 [RF 準備工具](RF_Sensing_Experiment_zh-TW.md)，不要直接啟動 Joint 範本。

BS PC：

```bash
cp config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml build/BS.yaml
```

UE PC：

```bash
cp config/UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml build/UE.yaml
```

先修改實際 IP、clock/time、RF port、gain、Recorder path 與 CPU core；isolation 必須解析**即將執行的 build YAML**，不能解析舊模板。

### 9.3 顯示 plan，不修改系統

BS PC：

```bash
python3 scripts/isolate_cpus.py show-plan --yaml build/BS.yaml --role bs
```

UE PC：

```bash
python3 scripts/isolate_cpus.py show-plan --yaml build/UE.yaml --role ue
```

檢查：

- `Reserved` 全部存在且 online；
- `System` 非空；
- NIC IRQ 預定 core 不在 `Reserved`；
- assignment 與本機角色正確；
- 沒有把 BS、UE 另一台 PC 的 YAML 混入。

### 9.4 套用 isolation

BS PC：

```bash
sudo python3 scripts/isolate_cpus.py --yaml build/BS.yaml --role bs
```

UE PC：

```bash
sudo python3 scripts/isolate_cpus.py --yaml build/UE.yaml --role ue
```

狀態檢查：

```bash
python3 scripts/isolate_cpus.py status
cat /tmp/isolate_cpus_state.json
systemctl show system.slice -p AllowedCPUs
systemctl show user.slice -p AllowedCPUs
systemctl show init.scope -p AllowedCPUs
```

若 status 的 `Reserved` 與 show-plan 不同，停止，不啟動 BS/UE。

### 9.5 透過 isolation wrapper 啟動

在 `build` 內執行：

```bash
cd "$OPENISAC_ROOT/build"
set -o pipefail
sudo python3 ../scripts/isolate_cpus.py run ./BS \
  2>&1 | tee "data/${RUN_ID}/bs.log"
```

UE PC：

```bash
cd "$OPENISAC_ROOT/build"
set -o pipefail
sudo python3 ../scripts/isolate_cpus.py run ./UE \
  2>&1 | tee "data/${RUN_ID}/ue.log"
```

因 wrapper 目前以 root/systemd transient unit 執行，生成資料可能屬於 root。停止並完成 flush 後，再針對**本次明確 Run 目錄**修正擁有者；不要對整個 workspace 遞迴 chown。

### 9.6 確認 runtime affinity

BS/UE 執行中：

```bash
ps -eLo pid,tid,psr,cls,rtprio,pri,ni,comm,args \
  | grep -E '(^| )(BS|UE)( |$)' \
  | tee "data/${RUN_ID}/thread-affinity.txt"
```

必要時取得 PID 後：

```bash
PID=$(pgrep -n -x BS)   # UE PC 改成 UE
taskset -pc "$PID"
grep Cpus_allowed_list "/proc/$PID/status"
```

critical worker 的 `PSR` 應長時間落在 YAML 指定 core；system service 不應持續占用 reserved core。

### 9.7 實驗結束後 reset

先正常停止 BS/UE，再執行：

```bash
sudo python3 scripts/isolate_cpus.py reset
python3 scripts/isolate_cpus.py status
```

若 shell/session affinity 尚未恢復，重新登入；不要在 BS/UE 仍執行時 reset。

---

## 10. CPU governor、socket、NIC ring 與 IRQ 最佳化

### 10.1 安裝基本工具

```bash
sudo apt-get install ethtool iproute2 cpufrequtils python3-yaml
```

### 10.2 先 dry-run

`set_performance.bash` 會修改 sysctl、governor、MTU、NIC ring、queue、IRQ affinity 與 scheduler debug feature。先指定**唯一的 N310 NIC**並 dry-run：

```bash
OPENISAC_TARGET_IFACES="$N310_IF" \
OPENISAC_IRQ_CORE_LIST="<一個未被 application 使用的 CPU>" \
OPENISAC_STOP_IRQBALANCE=1 \
bash scripts/set_performance.bash --dry-run
```

不可省略 `OPENISAC_TARGET_IFACES`，否則腳本會處理所有達到速率門檻的高速 NIC，可能包含管理網路。

### 10.3 IRQ core 選擇

IRQ core 必須：

- 位於 `isolate_cpus.py show-plan` 的 `System` 集合；
- 不與 sample I/O、main、sensing ingest/processing、demod、LDPC core 重疊；
- 優先與 NIC 同 NUMA node；
- 不與另一張高速 NIC 共用，除非已量測證明負載足夠低。

即使 `/sys/devices/system/cpu/isolated` 有值，也建議明確提供 `OPENISAC_IRQ_CORE_LIST`。`set_performance.bash` 在未指定時可能從 kernel isolated CPU 取 IRQ pool，而 kernel isolated CPU 通常正是 application core，會造成 IRQ 與 realtime thread 衝突。

### 10.4 套用專案 tuning

以下範例使用單一 RX/TX combined queue 與一個 IRQ core；實際 core 需依本機 plan 修改：

```bash
sudo env \
  OPENISAC_TARGET_IFACES="$N310_IF" \
  OPENISAC_IRQ_CORE_LIST="<IRQ_CPU>" \
  OPENISAC_STOP_IRQBALANCE=1 \
  OPENISAC_NIC_COMBINED=1 \
  OPENISAC_IRQ_CORES_PER_IFACE=1 \
  OPENISAC_NIC_RING_SIZE=4096 \
  OPENISAC_NIC_MTU=9000 \
  bash scripts/set_performance.bash
```

腳本設定多數不會跨 reboot 保留；每次開機後重新執行並驗證。若 `ethtool -G` 或 `-L` 顯示 NIC 不支援，保存訊息，不把它當成已成功套用。

### 10.5 套用後驗證

```bash
sysctl net.core.rmem_max net.core.wmem_max \
       net.core.rmem_default net.core.wmem_default
ip link show dev "$N310_IF"
ethtool -g "$N310_IF"
ethtool -l "$N310_IF"
systemctl is-active irqbalance || true
grep -i "$N310_IF" /proc/interrupts
```

檢查每個 NIC IRQ affinity：

```bash
for irq in $(grep -i "$N310_IF" /proc/interrupts | cut -d: -f1 | tr -d ' '); do
  printf 'IRQ %s -> ' "$irq"
  cat "/proc/irq/$irq/smp_affinity_list"
done
```

CPU governor：

```bash
for p in /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor; do
  printf '%s=' "$p"
  cat "$p"
done
```

合格條件：可控制的 core 為 `performance`、MTU 9000、socket buffers 已放大、IRQ 固定在指定 system core、irqbalance 不會覆寫 affinity。

### 10.6 Realtime priority 權限

若 UHD 顯示無法提高 thread priority，可依官方建議建立 `usrp` group 並給 `rtprio 99`。修改 limits 後必須重新登入：

```bash
sudo groupadd -f usrp
sudo usermod -aG usrp "$USER"
sudoedit /etc/security/limits.d/99-openisac-usrp.conf
```

檔案內容：

```text
@usrp - rtprio 99
```

重新登入後驗證：

```bash
id
ulimit -r
```

不要為了消除 warning 而讓所有使用者取得 realtime 權限。

### 10.7 不建議預設啟用 DPDK

目前 OpenISAC/N310 baseline 使用一般 UHD network transport。不要直接執行 `scripts/dpdk_control.bash start`：該腳本會自動偵測高速 NIC、配置 hugepages，並把 NIC 從 kernel driver 綁到 `vfio-pci`；選錯 NIC 會讓管理網路或 N310 socket interface 消失。

只有在：

1. 目前 UHD build 明確包含並配置 DPDK transport；
2. 已保存 NIC PCI address、原 kernel driver 與 out-of-band recovery；
3. 一般 socket path 經 benchmark 證明不足；
4. 明確設定 `DPDK_PCI_LIST`，不使用 auto-detect；

才進入獨立 DPDK 實驗。DPDK 結果不可與一般 socket baseline 混在同一 Run。

### 10.8 Kernel `isolcpus` 是進階選項

專案預設 soft isolation 通過前，不修改 GRUB。Hard isolation 需要 reboot，會影響 scheduler、RCU、IRQ 與所有工作負載。若確定需要，至少先保存：

```bash
cat /proc/cmdline
cat /sys/devices/system/cpu/isolated
cat /sys/devices/system/cpu/nohz_full
```

再依本機實測 core plan評估 `isolcpus`、`nohz_full`、`rcu_nocbs`。不得照抄其他 PC 的 CPU list，也不得把 NIC IRQ 放回 hard-isolated application core。任何 hard-isolation 變更都需有 GRUB rollback 項目與 reboot 後 benchmark。

### 10.9 VMware 注意事項

若實體 N310 仍由 VMware guest 控制：

- soft isolation 只能限制 guest vCPU，不能阻止 host scheduler 搶占；
- 10GbE NIC 最好 PCI passthrough／SR-IOV；NAT、虛擬 switch 或共享 host NIC 不適合正式高率 streaming；
- host 必須保留固定 physical cores，避免 guest vCPU overcommit；
- guest vCPU ID 不等於 host physical core ID；
- Recorder 應寫到本機預配置 virtual disk／passthrough NVMe；
- 正式 Run 必須同時保存 guest 與 host 的 CPU、NIC drop、steal time。

檢查 steal time：

```bash
mpstat -P ALL 1
```

持續 `%steal > 0` 表示 host 正在搶占 guest，需先修 host placement；只調 guest CPU affinity 不能解決。

---

## 11. UHD streaming 壓力測試

OpenISAC 前先證明 UHD/NIC/PC 能單獨持續 streaming。

### 11.1 RX-only 測試

先確認 `benchmark_rate --help` 的本機參數名稱，再執行 channel 0、30.72 MS/s、60 秒測試：

```bash
benchmark_rate \
  --args "type=n3xx,addr=$N310_IP,master_clock_rate=122.88e6" \
  --channels "0" \
  --rx_rate 30.72e6 \
  --duration 60 \
  |& tee build/data/hardware_precheck/benchmark-rx-ch0.txt
```

合格條件：60 秒內沒有持續 overflow、drop、sequence error 或 timeout；實際 sample count 接近要求值。

### 11.2 TX 或 full-duplex 測試

只有 TX 已接 dummy load／量測路徑、RF 安全已驗證時才執行：

```bash
benchmark_rate \
  --args "type=n3xx,addr=$N310_IP,master_clock_rate=122.88e6" \
  --channels "0" \
  --tx_rate 30.72e6 \
  --rx_rate 30.72e6 \
  --duration 60 \
  |& tee build/data/hardware_precheck/benchmark-txrx-ch0.txt
```

`benchmark_rate` 通過只證明 transport/host throughput，不證明 OpenISAC OFDM、同步、Recorder 或 RF chain 正確。

### 11.3 測試後 counter

```bash
ip -s link show dev "$N310_IF" \
  | tee build/data/hardware_precheck/ip-link-after-benchmark.txt
ethtool -S "$N310_IF" \
  | tee build/data/hardware_precheck/ethtool-stats-after-benchmark.txt
```

若 UHD 報 `O/D/S/U/L`：

- `O` RX overflow：application/CPU 未及時消耗；
- `D/S` drop/sequence：優先查 NIC、MTU、線材、PCIe 與 counter；
- `U` TX underflow：application 沒及時提供 sample；
- `L` late：timed command 或 host scheduling 過晚。

不要用增加 RF gain 處理 transport error。

---

## 12. 建立並檢查 runtime YAML

### 12.1 單台 monostatic

```bash
cd "$OPENISAC_ROOT"
export RUN_ID=YYYYMMDD_n310_mono_internal_r01
cp config/BS_N310_Monostatic_1USRP.yaml build/BS.yaml
mkdir -p "build/data/$RUN_ID"
```

逐項檢查 `build/BS.yaml`：

- `radio_backend: uhd`；
- `device_args` IP 等於實際 N310；
- `master_clock_rate=122.88e6`；
- `sample_rate: 30720000`、`bandwidth: 30720000`；
- `clock_source: internal`、`time_source: internal`；
- `downlink.tx_channel: 0`；
- 一個 sensing RX：`usrp_channel: 0`、`rx_antenna: RX2`；
- `uplink.enabled: false`；
- `offline_recorder.profile: sensing_full`；
- `start_trigger: immediate`；
- `yaml_snapshots: [BS.yaml]`；
- `output_dir`、`dataset_id` 與 `RUN_ID` 唯一；
- CPU core 符合本機 topology；
- TX/RX gain 已由 RF 安全檢查決定，不盲用模板數值。

執行：

```bash
python3 -B scripts/preflight_recording.py \
  build/BS.yaml \
  --mode monostatic \
  --launch-dir build
```

`preflight_recording.py --mode monostatic` 現在會檢查 `usrp_channel: 0`、`rx_antenna: RX2` 與 `sample_rate: 30720000`。

### 12.2 兩台 N310

此處複製 Joint 動態範本；下行基準測試須先關閉兩端 Power Control 的 enabled／optimizer／dynamic，再依測試目的設定 uplink。Q／D2 使用 [RF 感測比較](RF_Sensing_Experiment_zh-TW.md) 的凍結配置。

兩台 PC 都保存 BS、UE YAML snapshot：

```bash
export RUN_ID=YYYYMMDD_n310_2pc_internal_smoke_r01
cp config/BS_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml build/BS.yaml
cp config/UE_N310_Monostatic_2USRP_SISO_Dynamic_Power_Control.yaml build/UE.yaml
mkdir -p "build/data/$RUN_ID"
```

確認兩端完全一致：

- center frequency、sample rate、bandwidth、MCR；
- OFDM、TDD、pilot、sync 與 modulation；
- external sync Run 的 `external/external`；
- `simulation` 未啟用；
- BS、UE 使用各自本機 N310 IP；
- dataset ID 不同但 parent Run 相同；
- CPU core 依各 PC 分別配置；
- downlink baseline 時 uplink 關閉；進入 TDD 後兩端同時啟用且 window 一致。

```bash
python3 -B scripts/preflight_recording.py \
  build/BS.yaml build/UE.yaml \
  --mode pair \
  --launch-dir build
```

Preflight、UHD probe、network benchmark 三者都通過才可發射。

---

## 13. 單台 N310 monostatic 完整啟動

### 13.1 啟動前最後檢查

```bash
cd "$OPENISAC_ROOT"
python3 scripts/isolate_cpus.py show-plan --yaml build/BS.yaml --role bs
ping -c 3 "$N310_IP"
uhd_find_devices --args "type=n3xx,addr=$N310_IP"
df -h "build/data/$RUN_ID"
```

- [ ] RF 安全已簽核；
- [ ] UHD device 未被占用；
- [ ] Recorder 容量足夠；
- [ ] isolation、governor、IRQ、MTU 已驗證；
- [ ] runtime YAML snapshot 是本次版本。

### 13.2 啟動 BS

```bash
cd "$OPENISAC_ROOT/build"
set -o pipefail
sudo python3 ../scripts/isolate_cpus.py run ./BS \
  2>&1 | tee "data/$RUN_ID/bs.log"
```

另一個 terminal 監看：

```bash
tail -F "$OPENISAC_ROOT/build/data/$RUN_ID/bs.log"
```

必須看到實際 MCR、sample rate、frequency、gain、clock/time、channel 0、`RX2` 與 Recorder path。不得出現持續 `UNDERFLOW`、`OVERFLOW`、`SEQ`、`LATE`、`RX timeout`、`pairing miss` 或 `[ERROR]`。

Monostatic 使用 `start_trigger: immediate`，Recorder 在 BS 啟動後即選取 frame；不需要 UDP payload 才開始。

### 13.3 正常停止

1. 在 BS terminal 按一次 `Ctrl+C`；
2. 等待 writer queue flush、`recording_stopped` 與 process 返回；
3. 不關 terminal、不斷電、不 `kill -9`；
4. 保存 NIC counter 與 log；
5. 確認 Dataset status 是 `complete`。

### 13.4 驗證與分析

```bash
cd "$OPENISAC_ROOT"
python3 -B scripts/check_recording.py "build/data/$RUN_ID"
python3 -B scripts/analyze_sensing_recording.py \
  "build/data/$RUN_ID" \
  --mode monostatic \
  --output "build/data/$RUN_ID/analysis/sensing"
```

最低通過條件：

- Dataset `status=complete`；
- role 包含 `bs_monostatic_rx_ch0`；
- sensing `processed_batches > 0`；
- queue drop、writer failure、event drop、not-submitted 都是 0；
- 沒有持續 UHD transport error；
- no-target、known-target RD 結果符合實際幾何；
- YAML、RF、clock、CPU 與版本紀錄完整。

---

## 14. 兩台 N310／兩台 PC 完整啟動

### 14.1 兩台分別完成 precheck

BS、UE PC 各自完成：

- 10GbE link/MTU/jumbo ping；
- UHD find/probe；
- internal 或 external clock/PPS 檢查；
- RX benchmark；
- CPU show-plan/isolation；
- set_performance 與 IRQ 驗證；
- Recorder preflight。

不得只在 BS PC probe 兩台設備後就宣稱 UE PC 正常。

### 14.2 啟動順序

1. 外部同步 Run：先確認 distributor、兩台 REF/PPS lock；
2. BS PC 啟動 `BS`；
3. 確認 BS 沒有 UHD error 且 RF output 合格；
4. UE PC 啟動 `UE`；
5. 等待 UE log 明確進入 `receiver state NORMAL`；
6. 再送正式 downlink payload；
7. 若啟用 uplink，確認 TDD window 後再送 uplink payload；
8. sender 執行期間監看兩台 UHD、sync、Recorder 與 NIC counter。

BS PC：

```bash
cd "$OPENISAC_ROOT/build"
set -o pipefail
sudo python3 ../scripts/isolate_cpus.py run ./BS \
  2>&1 | tee "data/$RUN_ID/bs.log"
```

UE PC：

```bash
cd "$OPENISAC_ROOT/build"
set -o pipefail
sudo python3 ../scripts/isolate_cpus.py run ./UE \
  2>&1 | tee "data/$RUN_ID/ue.log"
```

BS PC 送 downlink：

```bash
cd "$OPENISAC_ROOT"
python3 -B scripts/udp_sender.py \
  --host 127.0.0.1 --port 50000 \
  --duration 30 --interval 0.001 --payload-bytes 256 \
  |& tee "build/data/$RUN_ID/downlink_sender.log"
```

UE PC 啟用 uplink後才送：

```bash
cd "$OPENISAC_ROOT"
python3 -B scripts/udp_sender.py \
  --host 127.0.0.1 --port 50002 \
  --duration 30 --interval 0.001 --payload-bytes 256 \
  |& tee "build/data/$RUN_ID/uplink_sender.log"
```

`first_payload` 可能被 Power-Control announcement／ACK 等已解碼控制封包觸發，不保證只由外部 UDP 觸發。以 `events.jsonl` 的 `recording_armed_downlink`／`recording_armed_uplink` 判斷實際 arm 時間；`recording_started` 只代表 writer session 已建立。

### 14.3 停止順序

1. 停止 DL/UL sender；
2. UE terminal 按一次 `Ctrl+C`，等待 UE Dataset flush/complete；
3. BS terminal 按一次 `Ctrl+C`，等待 BS Dataset flush/complete；
4. 保存兩台 NIC after counter；
5. 將 UE Dataset 完整複製到 BS PC 同一 Run parent；
6. 不修改 Dataset 內 metadata 或手動把 `recording` 改成 `complete`。

合併後：

```text
build/data/<RUN_ID>/
├── <RUN_ID>_bs/
├── <RUN_ID>_ue/
└── analysis/
```

### 14.4 雙站驗證

```bash
cd "$OPENISAC_ROOT"
python3 -B scripts/check_recording.py "build/data/$RUN_ID"
python3 -B scripts/analyze_communication_recording.py \
  "build/data/$RUN_ID" --no-open-plots
python3 -B scripts/analyze_sensing_recording.py \
  "build/data/$RUN_ID" --mode auto \
  --output "build/data/$RUN_ID/analysis/sensing"
```

正式雙站最低通過條件：

- BS/UE Dataset 都 `complete`；
- Recorder drops/failures 全為 0；
- downlink `matched/effective_payload_tx_frames ≥ 80%`；
- 啟用 uplink時 uplink 也須 `matched/effective_payload_tx_frames ≥ 80%`；有效 payload flags 僅為 `0x00`、`0x04`；
- `ground_truth_valid=true` 且以共同 `packet_sequence` matching；
- BS monostatic、UE bistatic processed batches > 0；
- 沒有持續 sync reset、CFO runaway、U/O/D/S/L；
- 外部同步 Run 的 REF/PPS 全程未 unlock；
- BER/EVM/SER 必須與 coverage 一起報告；
- internal/internal Run 不宣稱跨設備相位相干。

---

## 15. 執行中即時監控

### 15.1 CPU、memory、disk

```bash
mpstat -P ALL 1
pidstat -t -p "$(pgrep -n -x BS)" 1   # UE PC 改 UE
vmstat 1
iostat -xz 1
df -h "build/data/$RUN_ID"
```

停止條件：

- 持續 swap；
- Recorder disk 即將用盡；
- NVMe latency 長時間飆高；
- critical core 100% 並伴隨 U/O/drop；
- VMware `%steal` 持續非零；
- NIC error counter 持續增加。

### 15.2 Log 關鍵字

```bash
grep -Ei 'error|underflow|overflow|sequence|late|timeout|drop|unlock|reset|queue full' \
  "build/data/$RUN_ID/bs.log" || true
```

UE PC 同樣檢查 `ue.log`。單一初始化 warning 可保存後判讀；持續重複 error 不能當成合格 Run。

---

## 16. 問題定位順序

| 現象 | 第一層檢查 | 第二層檢查 | 不應採取的動作 |
| --- | --- | --- | --- |
| 找不到 N310 | link、IP、route、ping | SFP+/FPGA image、firewall | 先改 RF gain |
| Jumbo ping 失敗 | PC/N310 MTU | switch、SFP+ module | 直接跑高率 streaming |
| `device busy` | 其他 UHD process | MPM stale session | 同一 N310 再啟動第二個 BS/UE |
| Probe JESD/calibration fail | clock/reference、版本 | power cycle 與官方 image | 忽略後繼續 TX |
| External ref unlock | source、level、線材 | clock/time args、MPM config | 改 internal後宣稱同步 |
| RX overflow | CPU、IRQ、NIC、Recorder | 降 profile/rate做分層測試 | 提高 RX gain |
| TX underflow | TX thread/core、governor | logging、queue、host steal | 提高 TX gain |
| Sequence/drop | MTU、NIC counter、PCIe | cable/SFP+/ring | 只增加 socket buffer後宣稱修好 |
| UE 無法 NORMAL | RF signal、freq/rate、antenna | CFO、gain、sync logs | 先放寬所有同步門檻 |
| UE 提早錄製 | `recording_armed_*` event | announcement/ACK/control payload | 認為 first_payload 只等外部 UDP |
| Dataset 不 complete | 是否強制停止 | writer/queue/disk log | 手動改 manifest status |
| matched/effective payload TX coverage <80% | sender時序、sync reset、共同 sequence | frame budget、CPU/NIC drop | 改用 RX frames 當分母或只報少數 matched frame 的低 BER |
| Sensing 無回波 | RX2 實際選擇、RF leakage、geometry | alignment、range window、MTI | 從 TX-only資料推測 RX 回波 |

完整逐條排查依本章故障矩陣與前述分層檢查順序進行。

---

## 17. 每次 Run 的 Go／No-Go 清單

### 17.1 Go 前

- [ ] RF 端口、衰減、最大輸入與合法頻率已確認；
- [ ] 10GbE 10,000 Mb/s、MTU 9000、jumbo ping 通過；
- [ ] UHD find/probe 無 compatibility、JESD、reference error；
- [ ] Host/device/FPGA/serial 已保存；
- [ ] `benchmark_rate` 通過；
- [ ] runtime YAML IP、MCR、sample rate、channel、antenna、clock/time 正確；
- [ ] CPU show-plan 正確，system CPU 非空；
- [ ] IRQ core 不與 application core 重疊；
- [ ] governor、socket、ring、IRQ affinity 已驗證；
- [ ] Recorder preflight 與磁碟容量通過；
- [ ] `RUN_ID`、Dataset 目錄不存在且不會覆寫舊資料；
- [ ] 雙站外部同步的 REF/PPS 兩台都 lock。

### 17.2 No-Go 條件

- 任一 RF 安全資訊未知；
- UHD/MPM/FPGA compatibility warning 未解決；
- `benchmark_rate` 有持續 U/O/D/S/L；
- CPU ID 超出範圍、重疊或 system CPU 空集合；
- NIC IRQ 落在 critical application core；
- 外部同步 Run 任一 N310 unlock；
- Recorder 容量不足；
- UE RX antenna 實際選擇未確認；
- monostatic preflight 與 runtime 的 channel／antenna 契約不一致；
- 任何既有 Dataset 可能被覆寫。

### 17.3 Run 後合格

- [ ] 正常 `Ctrl+C`，Dataset `complete`；
- [ ] Recorder drop/failure 為 0；
- [ ] NIC counters 無異常增量；
- [ ] 無持續 U/O/D/S/L、reference unlock、sync reset；
- [ ] communication `matched/effective_payload_tx_frames ≥ 80%`；有效 payload flags 僅為 `0x00`、`0x04`；
- [ ] sensing processed batches > 0；
- [ ] config、log、RF量測、CPU/NIC狀態與分析報告齊全；
- [ ] internal clock、smoke、正式同步 Run 標籤沒有混用。

---

## 18. 官方依據與專案工具

官方資料：

- [Ettus N300/N310/N320/N321 Getting Started Guide](https://kb.ettus.com/N300/N310_Getting_Started_Guides)
- [UHD N3xx Series Manual](https://files.ettus.com/manual/page_usrp_n3xx.html)
- [Ettus USRP Host Performance Tuning Tips and Tricks](https://kb.ettus.com/USRP_Host_Performance_Tuning_Tips_and_Tricks)
- [UHD Transport Notes](https://files.ettus.com/manual/page_transport.html)
- [Ettus N300/N310 Hardware Resources](https://kb.ettus.com/N300/N310)

專案工具：

- `scripts/isolate_cpus.py`：由 runtime YAML 建立 soft isolation plan；
- `scripts/set_performance.bash`：governor、socket、MTU、ring、queue 與 IRQ tuning；
- `scripts/preflight_recording.py`：Recorder config與容量檢查；
- `scripts/check_recording.py`：Dataset health；
- `scripts/analyze_communication_recording.py`：matching、BER/SER/EVM；
- `scripts/analyze_sensing_recording.py`：monostatic／bistatic sensing分析。

所有設定以當次 `uhd_usrp_probe`、runtime YAML、實測 RF power 與生成 Dataset 為準；文件中的範例 IP、CPU ID、gain、alignment 都不能直接取代本機檢測。

# USRP N310 Monostatic 實作逐步排錯手冊

更新日期：2026-08-20  
適用拓撲：兩台 N310／兩台 PC；BS RF0 `TX/RX` 發射、RF0 `RX2` 接收；UE RF0 `RX2`
接收、RF0 `TX/RX` 發射。  
主流程：[N310 Monostatic 實作手冊](N310_Monostatic_Implementation_Manual_zh-TW.md)

本手冊的目標不是列出猜測，而是規定「先做什麼、看哪個證據、失敗後去哪裡找解法」。每次只改
一個變因；沒有保存原始故障證據前，不重啟、不改 gain、不刪 Dataset。

## 1. 故障發生後第一分鐘

依序執行：

1. 記下目前 Phase：M0/M1/M2、C0/C1/C2、固定星座或 dynamic。
2. 記下最後一個成功階段與最後一個操作。
3. 停止新的 UDP sender，不立刻殺 BS/UE。
4. 保存 BS/UE terminal 最後 200 行。
5. 保存 `BS.yaml`、`UE.yaml`、Git commit、probe 與接線照片。
6. 若程式仍可正常回應，依 sender → UE → BS 順序 `Ctrl+C`，等待 recorder flush。
7. 複製失敗 Run，命名加 `_failed_<症狀>`；禁止把 `dataset.json` 手動改成 complete。

```bash
tail -n 200 logs/bs.log > logs/bs_tail_200.txt
tail -n 200 logs/ue.log > logs/ue_tail_200.txt
git rev-parse HEAD > logs/git_commit.txt
sha256sum BS.yaml UE.yaml > logs/config_sha256.txt
```

## 2. 固定排查順序

無論症狀看起來像 RF、軟體或 Power Control，都按下列順序。前一層未通過，不檢查後一層。

```text
01 接線/RF 安全
→ 02 程序與 device ownership
→ 03 Ethernet/IP/MTU
→ 04 UHD/MPM/FPGA
→ 05 RF channel 與 TX/RX/RX2
→ 06 clock/10 MHz/PPS/time epoch
→ 07 sample streaming
→ 08 UE synchronization
→ 09 DL payload
→ 10 UL/TDD
→ 11 Monostatic sensing
→ 12 Recorder/Dataset
→ 13 TX/RX matching
→ 14 固定星座
→ 15 Dynamic plan/ACK/activation
```

## 3. 第 01 層：接線與 RF 安全

### 01-1 確認接線不是接錯 RF group

動作：

1. 關閉 RF 發射。
2. 沿每條線逐端貼標籤並拍照。
3. 確認 BS A1 在 RF0 `TX/RX`、A2 在同一 RF0 group 的 `RX2`。
4. 確認 UE A3 在 RF0 `RX2`、A4 在同一 RF0 group 的 `TX/RX`。
5. 確認沒有把 RF0 `TX/RX` 誤接到 RF1 `RX2`。

找到錯誤時的解法：按上述表重新接線；YAML logical channel 維持 0。不要為了配合錯接線而任意改
`usrp_channel`。

解法位置：

- 實體拓撲：[實作手冊 1.2](N310_Monostatic_Implementation_Manual_zh-TW.md#12-本手冊使用的四天線配置)
- 官方 port 定義：[Ettus N300/N310 KB](https://kb.ettus.com/N300/N310)

### 01-2 檢查 RX 過載或硬體風險

動作：

1. 將 TX gain 降到 probe 顯示的最低值。
2. 固定低 RX gain、關閉 AGC。
3. conducted setup 用 power meter 量 RX 端最壞輸入。
4. OTA 增加 A1/A2 隔離、距離或交叉極化。
5. 搜尋 log 的 clipping／saturation／gain coercion。

```bash
rg -ni "clip|saturat|gain|coerc|overload" logs/bs.log logs/ue.log
```

解法：先降低進入 RX 的實際功率；不可用軟體 CFAR、equalizer 或提高 RX gain 修復硬體過載。

解法位置：

- [實作手冊 3.4 RF 安全](N310_Monostatic_Implementation_Manual_zh-TW.md#34-rf-安全)
- [Ettus N300/N310 規格](https://kb.ettus.com/N300/N310)

## 4. 第 02 層：程序與 N310 ownership

### 02-1 `device busy`、MPM claimed、第二個程序無法開啟

動作：

```bash
pgrep -af "BS|UE|ChannelSimulator|benchmark_rate|uhd_usrp_probe"
```

確認：

- BS PC 只執行一個 `BS`。
- UE PC 只執行一個 `UE`。
- 實機測試不啟動 `ChannelSimulator`。
- 沒有殘留 benchmark/probe 或另一個 GNU Radio/UHD session。

解法：正常停止多餘程序；若 MPM claim 未釋放，先保存 log，再重啟 N310 MPM 或 N310。不要用不同
IP／SFP 參數企圖同時 claim 同一台裝置。

證據位置：`logs/bs.log`、`logs/ue.log`、`journalctl`／N310 MPM log。

解法位置：

- [Config Setting：裝置與 backend](Config_Setting.md)
- `src/UhdBackend.cpp` 的 per-process device registry。

## 5. 第 03 層：Ethernet、IP 與 MTU

### 03-1 ping 不通

依序執行：

```bash
ip -br link
ip -br addr
ip route
ethtool <N310_NIC>
ping -c 5 <N310_IP>
```

判斷：

- NIC 必須是 UP，speed 應為預期的 10GbE。
- PC NIC 與本機 N310 必須在同一 subnet。
- 不可把 BS N310 IP 寫進 UE YAML，或反之。
- 若兩台 N310 都用同一 factory IP，它們必須位於不同的實體 NIC/subnet。

解法：修正 NIC IP、route、SFP+/DAC、交換器 VLAN 或 N310 IP；修正後重新 `ping`，再進
`uhd_find_devices`。

### 03-2 ping 通但 streaming drop

```bash
ip link show dev <N310_NIC>
ip -s link show dev <N310_NIC>
ethtool -S <N310_NIC>
```

確認 host 與 N310 資料介面 MTU 都是 9000，並觀察 RX/TX dropped、missed、CRC。接著執行 30 秒
`benchmark_rate`；benchmark 未通過前不啟動 OpenISAC。

解法：MTU 9000、10GbE、排除壞線材／SFP、調整 NIC ring、CPU affinity；每次只改一項並重跑
benchmark。

解法位置：

- [實作手冊 3.3、3.5](N310_Monostatic_Implementation_Manual_zh-TW.md#33-網路與裝置辨識)
- `uhd::benchmark_rate --help`

## 6. 第 04 層：UHD、MPM、FPGA 與裝置辨識

### 04-1 `uhd_find_devices` 找不到 N310

```bash
uhd_config_info --version
uhd_find_devices --args "type=n3xx,addr=<N310_IP>"
uhd_usrp_probe --args "type=n3xx,addr=<N310_IP>,master_clock_rate=122.88e6"
```

保存完整 probe，不只截最後幾行。若出現 compatibility number、FPGA、MPM 或 filesystem mismatch，
先讓 host UHD 與 N310 image 相容，再重開機與重跑 probe。

解法位置：

- [UHD N3xx manual](https://files.ettus.com/manual/page_usrp_n3xx.html)
- N310 上的 MPM log、host `uhd_usrp_probe` 完整輸出。

### 04-2 channel 數或 antenna option 不正確

從 probe 確認四個 TX/RX channels，並確認 ch0 RX antenna options 有 `TX/RX`、`RX2`。若沒有：

1. 保存 UHD/MPM/FPGA 版本。
2. 不執行 RF 測試。
3. 先解決 image／UHD 相容性或 subdevice mapping。

不能用猜測的 antenna 字串繼續。

## 7. 第 05 層：RF channel 與 antenna selection

### 05-1 Monostatic preflight 要求 channel 1

症狀：YAML 使用 ch0/RX2，但 `preflight_recording.py --mode monostatic` 報錯要求 channel 1。

定位：

```bash
rg -n "usrp_channel.*1|TX channel 0" scripts/preflight_recording.py
rg -n "usrp_channel|rx_antenna" BS.yaml
```

根因：現有 preflight 契約仍採「ch0 TX、ch1 RX」，與 N310 同 ch0 `TX/RX` + `RX2` 實體設計不一致。

解法：將 Monostatic preflight 改為要求：

```text
downlink.tx_channel == 0
sensing.rx_channels[0].usrp_channel == 0
sensing.rx_channels[0].rx_antenna == "RX2"
```

修正後跑相應單元測試，再重新 preflight。不可使用跳過 preflight 作為正式解法。

解法位置：`scripts/preflight_recording.py`、`offline/tests/test_recording_preflight.py`、本手冊主流程。

### 05-2 接在 RX2 但完全收不到

依序檢查：

1. probe 是否列出 `RX2`。
2. BS sensing YAML 是否為 ch0／`RX2`。
3. log 是否記錄 antenna selection error。
4. 用已知低功率 signal source 分別注入 ch0 `TX/RX`、ch0 `RX2`，一次只接一個。
5. 比較兩次 RX power／spectrum，確認實際選擇的 port。

```bash
rg -ni "antenna|RX2|set_rx" logs/bs.log logs/ue.log
```

若 BS sensing 正常但 BS UL 或 UE DL 不確定使用哪個 port，根因是目前一般通訊路徑沒有明確
`rx_antenna` YAML。正式解法是補上設定與啟動後 read-back log；不能只靠接線猜測。

解法位置：

- sensing selection：`src/SensingChannel.cpp`
- UHD wrapper：`src/UhdBackend.cpp`
- config parser：`include/Common.hpp`

## 8. 第 06 層：10 MHz、PPS 與 time epoch

### 06-1 `ref_locked=false`

動作：

1. 不發射 RF。
2. 用示波器／頻率計確認 master REF OUT。
3. 確認 OUT→IN、線材、終端與 input level。
4. 確認 UE 設為 external clock。
5. 重跑 probe 並讀 `ref_locked`。

解法：reference 先存在，再初始化 external-clock slave；若仍不 lock，改用合格 external distributor
或檢查 UHD/MPM clock source 設定。

### 06-2 只有 PPS，星座仍旋轉／matched coverage 下降

根因：PPS 不提供共同 frequency reference，因此 CFO/SFO 仍存在。

解法：同時提供共用 10 MHz。若只能做 internal/internal，把 Run 標記為 non-coherent diagnostic，
不能列為正式動態結果。

### 06-3 兩端都有 PPS，但 device time 不一致

動作：保存兩端 `time_last_pps`、`time_now` 與啟動時間。檢查程式是否在不同時間各自
`set_time_now(0)`。

根因：共同 PPS edge 不會自動讓兩個獨立 process 的數值 epoch 相同。

解法：增加跨 PC barrier，使 BS/UE 都在同一個 upcoming PPS 前排程相同
`set_time_next_pps(epoch)`，並在開始 streaming 前 read-back 驗證。

解法位置：

- `src/SensingChannel.cpp` 的 PPS sync/read-back 邏輯。
- `src/UhdBackend.cpp` 的 `set_time_next_pps()`／`time_last_pps()`。
- [UHD synchronization manual](https://files.ettus.com/manual/page_sync.html)。

## 9. 第 07 層：sample streaming

### 07-1 `U` underflow、`O` overflow、sequence error

先分辨：

- TX underflow：host 沒及時供應 TX samples。
- RX overflow：host 沒及時取走 RX samples，資料已不連續。
- sequence error：封包遺失或 stream discontinuity。

動作：

```bash
rg -ni "underflow|overflow|sequence|timeout|late|restart" logs/bs.log logs/ue.log
ip -s link show dev <N310_NIC>
nvidia-smi
df -h
```

隔離法：

1. 只跑 benchmark。
2. 關 recorder 再測。
3. 開 recorder、關 sensing。
4. 開 sensing、關 UL。
5. 最後才同時開 sensing + UL。

解法依第一次失敗層：NIC/MTU、CPU affinity、GPU、queue、SSD、frame rate。只降低正式 Run 長度
不能證明問題解決。

解法位置：

- [Common Issues](Common_Issues_And_Solutions_zh-TW.md)
- `recorder_stats.json`
- BS/UE logs、`ip -s link`、`benchmark_rate` 結果。

## 10. 第 08 層：UE synchronization

### 08-1 UE 一直無法進入 `NORMAL`

依序做：

1. 暫時關閉 Power Control、UL 與所有 sensing。
2. 確認 BS 已先啟動並在 ch0 `TX/RX` 發射。
3. 確認 UE ch0 RX 實際選到 RF0 `RX2`。
4. 確認 BS/UE center frequency、sample rate、FFT、CP、ZC root、pilot 完全一致。
5. 檢查 RX clipping；低 gain 和過高 gain 都要排除。
6. 檢查 CFO、delay peak、sync reset 原因。

```bash
rg -ni "receiver state|NORMAL|sync|CFO|delay|reset|peak" logs/ue.log
```

解法：回到 C0 DL-only；一次只修 antenna、RF level、共同 10 MHz 或 OFDM mismatch 中的一項。
C0 未通過前不得啟用 UL／dynamic。

證據位置：`logs/ue.log`、UE receiver diagnostics、`BS.yaml`／`UE.yaml` diff。

## 11. 第 09 層：DL payload

### 09-1 UE 已 NORMAL，但 `ue_downlink_rx` 沒 packets

動作：

```bash
ss -lunp | rg "50000|50001"
python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50000 \
  --duration 10 --interval 0.005 --payload-bytes 256
```

確認 sender 在 BS PC、送到 BS 的 `udp_input_port: 50000`；確認 BS log 有接收 payload，UE recorder
有 `ue_downlink_rx`。

解法：修正 sender host/port、firewall、BS bind address 或 recorder trigger。不要在 UE PC 把 DL
payload 送到 50000。

## 12. 第 10 層：UL 與 TDD

### 10-1 UL 完全沒有資料

逐項比對 BS/UE：

```text
uplink.enabled
duplex_mode
symbol_start
symbol_count
guard_symbols
UE tx_channel=0
BS rx_channel=0
center frequency
sample rate
```

UE sender 必須送到 UE PC 的 `50002`：

```bash
python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50002 \
  --duration 10 --interval 0.005 --payload-bytes 256
```

若 UE 有 `ue_uplink_tx` 而 BS 沒 `bs_uplink_rx`，檢查 BS RF0 `RX2` selection、TDD timing 與 RX
gain；若 UE 本身沒有 TX role，先修 UE uplink 設定／sender。

### 10-2 UL 偶爾有、但大量 late／window miss

動作：

1. 暫時加大 `guard_symbols`。
2. 只改 `ue_timing_advance`，建立新 Run。
3. 再只改 `bs_dl_ul_timing_diff`。
4. 比較 UL valid frames、delay peak、late command。

解法：以最小變因 sweep 找到穩定 TDD window；不能同時改三個 timing 參數。

## 13. 第 11 層：Monostatic sensing

### 11-1 只有 `bs_downlink_tx`，沒有 `bs_monostatic_rx_ch0`

檢查：

```text
sensing.rx_channel_count: 1
usrp_channel: 0
rx_antenna: RX2
offline_recorder.profile: sensing_full 或 isac_full
start_trigger: immediate（M0）
```

解法：修正設定後重錄；分析器不能從 TX IQ 猜出未錄到的 RX echo。

### 11-2 有 sensing frame，但 `processed_batches=0`

查：

```bash
rg -ni "pair|batch|sensing|queue|alignment|miss" logs/bs.log
```

根因可能是 TX/RX frame pairing、alignment、queue、RX discontinuity。先回 M0，使用
`alignment: 0` 建立原始基準，再以已知反射體校正；不要直接套舊值 67。

### 11-3 range peak 固定偏移

動作：

1. no-target 量 leakage peak。
2. 放置已知距離 static reflector。
3. 計算 measured delay 與預期 round-trip delay。
4. 記錄 cable、天線間距與 `alignment`。
5. 用新 Run 驗證，不覆寫原始資料。

解法：建立該硬體接線專屬 system-delay calibration。換線、換頻率、換 sample rate 後重新校正。

### 11-4 靜止物體出現非零 Doppler

先確認這是單台 N310 Monostatic 還是跨 N310 sensing：

- 單台：檢查 leakage、window、MTI、phase discontinuity、stream restart。
- 跨台：先檢查共同 10 MHz、PPS、epoch；internal/internal 的假 Doppler 不可用 CFAR 隱藏。

## 14. 第 12 層：Recorder 與 Dataset

### 12-1 Dataset status 是 `recording`

根因通常是 `kill -9`、terminal 被關閉、disk full 或 writer crash。

```bash
df -h
find <RUN_DIR> -name dataset.json -o -name recorder_stats.json
```

解法：保留故障資料；修正停止順序／磁碟後建立新 Run。禁止手動把 status 改成 complete。

### 12-2 recorder drop 或 writer failure

```bash
python3 -B scripts/check_recording.py "<RUN_DIR>"
find <RUN_DIR> -name recorder_stats.json -print -exec sed -n '1,160p' {} \;
```

檢查：

```text
frames_dropped_queue_full
events_dropped_queue_full
frames_not_submitted
writer_failures
```

解法：本機 SSD、增加 queue、降低錄製角色／時間、先做 communication-only，再逐步加入 sensing。
有任何 drop/failure 的 Run 不列入正式結果。

## 15. 第 13 層：TX/RX matching

### 13-1 matched frames 為 0

依序檢查：

1. 合併的 BS/UE 是否同一 Run ID。
2. YAML SHA-256 是否一致於該 Run。
3. DL/UL sender 是否真的送 payload。
4. TX/RX metadata 是否有共同 `packet_sequence`。
5. recorder `frame_stride` 是否為 1。

```bash
python3 -B scripts/analyze_communication_recording.py \
  "<MERGED_RUN_DIR>" \
  --output "<MERGED_RUN_DIR>/analysis/communication" \
  --minimum-match-ratio 0.80 --no-open-plots
```

解法：先恢復共同 packet-sequence anchor；不能用資料夾順序、frame index 或未驗證 timestamp 強配。

### 13-2 matched 有資料，但低於有效 payload TX frames 的 80%

本實驗使用：

```text
matched_frames / effective_payload_tx_frames >= 0.80
```

有效 payload 只接受 wire flags `0x00`、`0x04`；control-only frame 與其他 flags 不計入分母。
直接使用 analyzer／validator 輸出的 `effective_payload_tx_frames` 與 `matched_frame_coverage`，不得改用
`rx_frames` 或 `min(tx_frames, rx_frames)`。

依序檢查 recorder drop、sync reset、TX/RX capture overlap、payload duration、packet header decode、
合併錯 Run。先修最早發生的 drop/reset，再重錄；只報少數 matched frames 的低 BER 不算通過。

證據位置：

- `analysis/communication/communication_report.json`
- `communication_frame_metrics.csv`
- `recorder_stats.json`
- BS/UE logs。

## 16. 第 14 層：固定星座

### 14-1 設定 64QAM，但分析看起來只有 QPSK

依序檢查：

1. 看的 role 是否是 `ue_downlink_rx`；`bs_uplink_rx` 原本可能就是 QPSK。
2. BS、UE 是否都有相同 static plan。
3. `allocations` 是否仍包含 QPSK／其他星座。
4. `first_subcarrier: 0`、`last_subcarrier: 1023` 是否全頻覆蓋。
5. TX/RX frame metadata 的 `constellation_names` 是否為 64QAM。
6. 是否誤把 `decision_directed_qpsk_*` 當 modulation ground truth。

解法：使用單一全頻 64QAM allocation、唯一 plan ID，重錄並只以 DL matched frames／metadata／
constellation plot 判定。

解法位置：

- [實作手冊 Phase 2](N310_Monostatic_Implementation_Manual_zh-TW.md#5-phase-2固定星座階梯)
- `scripts/analyze_communication_recording.py`
- `analysis/communication/communication_frame_metrics.csv`

### 14-2 QPSK 通過、64QAM/256QAM 失敗

不要立刻改 optimizer。先固定星座逐級比較 EVM/SER/BER、RX clipping、CFO/SFO、channel estimate。
一次只改善同步、RF SNR、RX gain 或天線幾何其中一項；重新從上一個已通過星座開始。

## 17. 第 15 層：Dynamic Power Control

### 15-1 完全沒有 optimizer candidate

檢查：

- BS `enabled=true`、`optimizer_enabled=true`、`dynamic_enabled=true`。
- BS 有穩定 `bs_uplink_rx` CSI。
- `csi_min_observations` 已達成。
- CSI 沒有 NaN/Inf、gain floor／normalization 合理。

解法：先回 C1/C2 讓 UL CSI 穩定；沒有 CSI 時調 announcement／activation 不會解決問題。

### 15-2 有 staged／announced，但沒有 ACK

檢查：

1. UE `dynamic_enabled=true`、`optimizer_enabled=false`。
2. UL 已啟用且 ACK 可回傳。
3. TDD window 與 timing 穩定。
4. `events.jsonl` 是否有 `power_control_plan_staged_ue`。

```bash
rg -n "power_control_plan_" <MERGED_RUN_DIR>
```

解法：先修 UE receive/stage 或 UL ACK path；增加 announcement 次數只能處理偶發遺失，不能修正
完全中斷的 UL。

### 15-3 有 ACK，但 BS/UE 沒 activation

根因常見為 ACK 後沒有繼續送普通 DL payload，或 activation frame 太近／已過期。

解法：

1. `optimizer_activation_lead_frames` 使用保守值 64。
2. ACK 後持續送 DL payload至少數秒。
3. 檢查 BS/UE 是否使用相同 `plan_id`、activation frame、plan tag。
4. 檢查 `power_control_plan_ack_rejected` 的 reason。

只有 ACK 不能宣稱 Power Control 已生效。

### 15-4 兩端都有 activation，但只看到 QPSK

先分開兩個問題：

- 協定 activation：兩端相同 plan 已生效，可能通過。
- 動態星座切換：必須在 activation 後 metadata 實際出現至少兩種 constellation。

若 optimizer 合理地只選 QPSK，先檢查 CSI/SNR、rate constraint、BER threshold 與 candidate
constellation counts；不可手動改分析報告說有 64QAM。

證據位置：

- BS/UE `events.jsonl`
- `offline/tests/validate_power_control_isac_point.py` 輸出
- frame metadata 的 `power_control.constellation_names`
- `dynamic_constellation_counts_by_role`。

## 18. 問題與解法索引

| 症狀 | 先看 | 解法章節／位置 |
| --- | --- | --- |
| 完全找不到 N310 | ping、`uhd_find_devices` | 03-1、04-1、UHD N3xx manual |
| `device busy` | `pgrep -af`、MPM log | 02-1、`src/UhdBackend.cpp` |
| channel／RX2 不符 | probe | 04-2、05-2、Ettus KB |
| Monostatic preflight 要 ch1 | preflight source | 05-1、preflight tests |
| `ref_locked=false` | probe、示波器 | 06-1、UHD sync manual |
| PPS 有但仍漂移 | CFO/SFO、time read-back | 06-2、06-3 |
| UE 不進 NORMAL | UE log、YAML diff | 08-1 |
| DL 無 payload | port 50000、BS log | 09-1 |
| UL 無 payload | port 50002、TDD、ch0/RX2 | 10-1 |
| UHD overflow/sequence | logs、NIC counters | 03-2、07-1 |
| 沒 sensing role | YAML profile/role | 11-1 |
| sensing batch=0 | pairing/alignment log | 11-2 |
| range 固定偏移 | known reflector | 11-3 |
| Dataset incomplete/drop | dataset/stats | 12-1、12-2 |
| matched=0／<80% | communication report | 13-1、13-2 |
| 64QAM 看成 QPSK | role、allocation、metadata | 14-1 |
| 無 candidate | UL CSI、BS settings | 15-1 |
| 有 announce 無 ACK | UE events、UL | 15-2 |
| 有 ACK 無 activation | events、DL payload | 15-3 |
| activation 後仍 QPSK | plan metadata | 15-4 |

## 19. 一個問題何時才算解決

必須同時滿足：

1. 已找到可指出的 root cause，不是「重開後暫時正常」。
2. 只修改一個主要變因後，原症狀消失。
3. 回歸前一個已通過 Phase 仍通過。
4. 同一修正至少連續三個 Run 可重現。
5. Dataset complete、recorder 無 drop/failure。
6. 通訊 `matched/effective_payload_tx_frames >= 80%`；sensing `processed_batches > 0`。
7. 保存 before/after YAML、logs、分析報告及修正說明。

若缺少其中任何一項，只能記錄為「暫時恢復」或「尚未定位」，不能寫成問題已解決。

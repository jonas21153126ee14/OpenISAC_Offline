# 2026-09-22：Monostatic sensing＋第二台 N310 通訊實驗

**本輪範圍已更新：只測 BS monostatic sensing 與 UE 下行通訊，Uplink 全部關閉。可直接複製的設定見 [Today_Monostatic_DL](../config/Today_Monostatic_DL/README_zh-TW.md)，包含固定 QPSK 與單向公告動態兩組；以下原先 A／C 的雙向通訊與聯合動態流程留待之後，不適用本輪。**

本文件對應本機 `OpenISAC_Offline_Power_Control` 目前原始碼，包含尚未 commit 的公告式 Power Control 修改。所有終端命令為 **Ubuntu Bash**；Windows 僅用來同步檔案。三種模式都測，先固定 QPSK，再公告式，最後聯合動態。當日 VMware 實測結果另見 [驗證報告](Experiment_20260922_VMware_results_zh-TW.md)。

**更新：錄影 producer 競爭、感測 TX backoff 補償、MTI 啟動暫態及 BER 涵蓋率計算已修正。** 公告式 30.72 MS/s 重測為 600/600、零遺失、283 batches／零 MTI 假警；三模式均已重測，但另有個別通訊錯包，不能稱全矩陣通過。詳見 [修正與重測報告](Experiment_20260922_fix_zh-TW.md)。下列是可執行、可判定失敗的實驗流程，不是實體 N310 已成功的保證。

## 1. 要完成哪些項目

| 順序 | 模式／項目 | 必須保存、判定的內容 |
|---|---|---|
| H0 | 兩台 N310 硬體檢查 | UHD 版本／實際載入 library、裝置序號、時脈來源、RX antenna、30.72 MS/s transport、實際 RF 載波 |
| C0 | 固定 QPSK，先關 UL | BS monostatic 錄製＋UE DL byte-exact 封包驗證 |
| A | 固定 QPSK，開 TDD UL | 同時驗證 DL、UL、BS sensing；Power Control 關閉 |
| B | BS 單向公告動態 | BS monostatic CSI 最佳化，UE 接收公告；UL 關、ACK=0，BS/UE 都有啟用事件 |
| C | 雙向聯合動態 | UL 通訊 CSI＋BS monostatic CSI，公告→ACK→BS/UE 啟用；DL/UL 都驗證 |
| S0/S1/S2 | 每個模式的感測場景 | 無目標背景、已知距離靜止反射物、徑向移動物；每點獨立資料夾，至少 3 次 |
| Q0/Q1/Q2 | 每個模式的通訊條件 | 高品質、中品質、接近失敗；每次只改一個量，例如 UE RX 衰減／位置，記錄實際設定 |
| R | 停止與離線分析 | 完整性、DL/UL PER、coded BER、payload BER、SER、EVM、RD、MTI on/off、方案事件 |

明天先做 A/B/C 的高品質基準各一輪，再做場景／通訊品質掃描。表中全部完成才算完整實驗矩陣；VMware 的單一平坦通道實跑不能代替整個實體矩陣。

固定 QPSK 是原生 QPSK 路徑；不是「所有星座固定配置」測試。C 的動態配置主要控制 BS 下行波形，UL 用來傳資料、估計互易通道及回 ACK，不能把結果描述成兩方向各自獨立最佳化。

## 2. 接線與設定界線

| 端點 | 接線／用途 |
|---|---|
| BS N310 RF0 TX/RX | BS TX 天線，發射下行及照射目標 |
| BS N310 RF0 RX2 | BS RX 天線，接收 monostatic 回波與 TDD UL |
| UE N310 RF0 TX/RX | UE UL TX 天線；B 模式不啟用 UL |
| UE N310 的實際 RX antenna | UE DL RX 天線；先以下節命令確認預設 antenna |
| 每台 PC ↔ 自己的 N310 | 使用已驗證的 10GbE 連線、IP 與 MTU |
| PC ↔ PC 管理 LAN | 只用於同步程式、設定及事後合併資料；封包效能測試經 RF |

`RX2` 是 channel 0 的 antenna 選擇，不是 channel 1。現有 UE 程式沒有可用的 `downlink.rx_antenna` YAML 設定，不要自行增加一個無效欄位。下面會讀出 UHD 預設值，錄製後再核對 metadata 中的 `rx_antenna`。

TX 與 RX 不可無衰減直接相接；增益數字不是輸入功率。Ettus N310 資料表列最大輸入 -15 dBm；實驗應保留餘裕，依實測 TX 功率、衰減與隔離確認接收端功率。[Ettus N310 資料表](https://www.ettus.com/wp-content/uploads/2019/01/USRP_N300_Datasheet_V4_Web.pdf)

保留你已驗證的 IP、gain、frequency、alignment 及 TADV/DUTI。本文件不要求重設網卡。兩台均可先採既有 internal/internal；這不代表兩台相位同步。若使用共用 10 MHz/PPS，必須依實際接線設定 external/external。[N3xx 時脈與連線說明](https://files.ettus.com/manual/page_usrp_n3xx.html)

本次輸出以 **BS monostatic** 為 sensing 目標，UE bistatic 關閉；即時 RD/CFAR 輸出關閉，保留錄製及 Power Control 所需 CSI，事後重算 RD。

## 3. 兩台 PC：準備同一份程式

以下每台 PC 都做。`ROOT` 改成該 PC 上同步好的目前版本；不要另 clone 舊版當作本次程式。

```bash
export ROOT="$HOME/workarea/OpenISAC_Offline_Power_Control"
export BUILD="$ROOT/build_experiment_20260922"
cd "$ROOT"
mkdir -p lab_20260922/base lab_20260922/hardware
git rev-parse HEAD | tee lab_20260922/hardware/git_head.txt
git status --short | tee lab_20260922/hardware/git_status.txt
sha256sum src/BS.cpp src/UE.cpp include/Common.hpp \
  scripts/experiment_20260922.py scripts/check_recording.py \
  > lab_20260922/hardware/source_sha256.txt

# 有既有 Python venv 就使用既有環境；以下建立本次獨立環境。
python3 -m venv --system-site-packages .venv-experiment
source .venv-experiment/bin/activate
python -m pip install PyYAML numpy scipy matplotlib pyzmq

# AFF3CT_ROOT 指向本機既有安裝。VMware 本次為 /usr/local。
cmake -S "$ROOT" -B "$BUILD" \
  -DCMAKE_BUILD_TYPE=Release -DAFF3CT_ROOT=/usr/local \
  -DOPENISAC_BUILD_OFFLINE_TESTS=ON
cmake --build "$BUILD" -j4
ctest --test-dir "$BUILD" --output-on-failure
ldd "$BUILD/BS" | tee lab_20260922/hardware/BS_ldd.txt
ldd "$BUILD/UE" | tee lab_20260922/hardware/UE_ldd.txt
export OPENISAC_ASSET_DIR="$ROOT"
```

若 CMake 缺少既有相依，先依 [Start Guide](../Start_Guide_zh-TW.md) 安裝該缺項；不要在實驗前直接替換目前可工作的 UHD／MPM。VMware 編譯成功不代表另一台 PC 的編譯也已驗證。

### 3.1 保留兩台目前已驗證的 RF 基底

BS PC 執行（`ACTIVE_BS` 指向你之前實際使用的 BS.yaml）：

```bash
export ACTIVE_BS="$ROOT/build/BS.yaml"
cp "$ACTIVE_BS" "$ROOT/lab_20260922/base/BS.yaml"
```

UE PC 執行：

```bash
export ACTIVE_UE="$ROOT/build/UE.yaml"
cp "$ACTIVE_UE" "$ROOT/lab_20260922/base/UE.yaml"
```

把兩份基底放到兩台 PC 的 `lab_20260922/base/`。例如 BS PC 執行，替換 **PC 管理 LAN** 位址及 UE 的實際路徑：

```bash
export UE_SSH='jasmine@192.168.1.102'  # 改成 UE PC 的管理 LAN，不是 N310 IP
export UE_ROOT='/home/jasmine/workarea/OpenISAC_Offline_Power_Control'  # 改成 UE PC 路徑
scp "$UE_SSH:$UE_ROOT/lab_20260922/base/UE.yaml" "$ROOT/lab_20260922/base/UE.yaml"
scp "$ROOT/lab_20260922/base/BS.yaml" "$UE_SSH:$UE_ROOT/lab_20260922/base/BS.yaml"
```

若從未有已驗證設定，才用 `config/BS_N310_Monostatic_2USRP_SISO_Recording.yaml`、`config/UE_N310_Monostatic_2USRP_SISO_Recording.yaml` 做基底，並填入實際 device_args；範本中的 IP、alignment=67、TADV/DUTI=50 是起始值，尚未替你的 RF 路徑校準。

## 4. H0：硬體與實際接收路徑檢查

兩台都先停止自己這次啟動的 BS/UE，再跑 probe，避免同一 N310 被兩個程序 claim。

```bash
cd "$ROOT"
export ROLE=BS    # UE PC 改成 UE
export DEVICE_ARGS="$(python - "$ROOT/lab_20260922/base/$ROLE.yaml" <<'PY'
import sys,yaml
print(yaml.safe_load(open(sys.argv[1]))['usrp_device']['device_args'])
PY
)"
printf '%s\n' "$DEVICE_ARGS" | tee "lab_20260922/hardware/${ROLE}_device_args.txt"
which uhd_config_info uhd_usrp_probe
uhd_config_info --version | tee "lab_20260922/hardware/${ROLE}_uhd_version.txt"
uhd_find_devices --args "$DEVICE_ARGS" |& tee "lab_20260922/hardware/${ROLE}_devices.txt"
uhd_usrp_probe --args "$DEVICE_ARGS" |& tee "lab_20260922/hardware/${ROLE}_probe.txt"
ldd "$(command -v uhd_usrp_probe)" | tee "lab_20260922/hardware/${ROLE}_probe_ldd.txt"
ip -br address | tee "lab_20260922/hardware/${ROLE}_addresses.txt"
ip -s link | tee "lab_20260922/hardware/${ROLE}_nic_before.txt"
lscpu -e | tee "lab_20260922/hardware/${ROLE}_cpus.txt"
df -h "$ROOT" | tee "lab_20260922/hardware/${ROLE}_disk.txt"
```

主程式、probe 與 Python UHD 可能連到不同 library。若版本不一致，先用下面命令取得證據，不要從 `uhd_fft` 的版本直接推論主程式版本：

```bash
LD_DEBUG=libs uhd_usrp_probe --args "$DEVICE_ARGS" \
  > "lab_20260922/hardware/${ROLE}_probe_loader.txt" 2>&1
grep -E 'libuhd|libboost' "lab_20260922/hardware/${ROLE}_probe_loader.txt"
```

若這台 PC 的 Python 已有與主程式相符的 UHD bindings，用以下命令讀出 **預設 RX antenna**、初始化後頻率及 sensor；沒有 bindings 時不要把本步當作已完成：

```bash
python - <<'PY' | tee "lab_20260922/hardware/${ROLE}_radio_state.txt"
import os,uhd,yaml
c=yaml.safe_load(open(os.environ['ROOT']+'/lab_20260922/base/'+os.environ['ROLE']+'.yaml'))
u=uhd.usrp.MultiUSRP(c['usrp_device']['device_args'])
clock=c.get('clock_time',c['usrp_device'])
u.set_clock_source(clock['clock_source'])
u.set_time_source(clock.get('time_source') or clock['clock_source'])
u.set_rx_rate(c['rf_sampling']['sample_rate'],0)
u.set_rx_bandwidth(c['rf_sampling']['bandwidth'],0)
u.set_rx_freq(uhd.types.TuneRequest(c['downlink']['center_freq']),0)
print('available antennas:',u.get_rx_antennas(0))
print('selected antenna:',u.get_rx_antenna(0))
print('rate, bandwidth, frequency:',u.get_rx_rate(0),u.get_rx_bandwidth(0),u.get_rx_freq(0))
print('clock, time:',u.get_clock_source(0),u.get_time_source(0))
for name in u.get_mboard_sensor_names(0):
    if name in ('ref_locked','gps_locked','gps_time'):
        print(name,u.get_mboard_sensor(name,0))
PY
```

UE RX 天線接到上面確認的 antenna。正式錄製再核對 metadata；UHD readback 仍不是獨立載波量測。BS 完成所有 rate/bandwidth 初始化後，使用頻譜儀確認實際中心頻率，並記錄儀器截圖、頻率與功率。

尋找本機 UHD examples，先讀本機 help：

```bash
export BENCH="$(find /usr/local/lib/uhd /usr/lib/uhd -type f -name benchmark_rate 2>/dev/null | head -n1)"
export RXFILE="$(find /usr/local/lib/uhd /usr/lib/uhd -type f -name rx_samples_to_file 2>/dev/null | head -n1)"
test -x "$BENCH" && test -x "$RXFILE"
"$BENCH" --help
"$RXFILE" --help
"$BENCH" --args "$DEVICE_ARGS" --channels 0 --rx_rate 30.72e6 --duration 60 \
  |& tee "lab_20260922/hardware/${ROLE}_benchmark_rx.txt"
# TX 接妥已驗證的負載／天線、衰減後才執行：
"$BENCH" --args "$DEVICE_ARGS" --channels 0 --rx_rate 30.72e6 --tx_rate 30.72e6 --duration 60 \
  |& tee "lab_20260922/hardware/${ROLE}_benchmark_txrx.txt"
```

若 BS 頻譜可見但 UE 不同步，在 **UE 程序停止、BS 繼續發射** 時獨立錄 UE RX。以下 freq/gain/ant 必須對應剛驗證的路徑：

```bash
"$RXFILE" --args "$DEVICE_ARGS" --channels 0 --ant RX2 \
  --rate 30.72e6 --bw 30.72e6 --freq 2.4e9 --gain 10 \
  --type float --nsamps 3072000 --wirefmt sc16 --stats \
  --file "$ROOT/lab_20260922/hardware/UE_independent_rx.fc32" \
  |& tee "$ROOT/lab_20260922/hardware/UE_independent_rx.log"
```

這段命令尚須實體執行。只看到 TX 頻譜、RX LED 或 `Sync found` 均不足以通過通訊驗收。

## 5. 兩台 PC：產生 A/B/C 設定

兩台使用相同 RUNSET 字串，每次重測換新字串。腳本不覆蓋原本 YAML；輸出資料夾已存在就拒絕。

```bash
export RUNSET=20260922_r01
cd "$ROOT"
for MODE in baseline announcement joint; do
  python scripts/experiment_20260922.py prepare \
    --mode "$MODE" --backend uhd --frames 1000 \
    --bs-base "$ROOT/lab_20260922/base/BS.yaml" \
    --ue-base "$ROOT/lab_20260922/base/UE.yaml" \
    --output "$ROOT/lab_20260922/${RUNSET}_${MODE}"
done
```

腳本保留基底 RF／clock／timing／CPU 設定，換入各模式的 `power_control` 區塊、設定 UL 開關及本次 Recorder／UDP 配置。它會固定 `sensing.symbol_stride=20`，避免 CFO training symbol 2 被當成 sensing symbol；不要改為 stride 1 或 2。公告式的 `dynamic_announcement_interval_frames` 設為 64，為長度約 20 frames 的 sensing batch 留出連續資料；本次測試發現過密公告會使 batch 不斷中斷，詳見驗證報告。

共同值應為 30.72 MS/s、FFT 1024、CP 128、100 symbols、ZC root 29、secondary sync/CFO training 開、相同 pilots。每幀約 3.75 ms；1000 幀的單一連續角色窗口約 3.75 秒，**程序仍會繼續執行，max_frames 不會自動停止 BS/UE**。角色與 sensing batch 各自計數，所以 index 行數可大於 1000。分析報告只代表錄下的窗口；30 秒 UDP 真值報告涵蓋的時間更長，兩者不要混用。

| 欄位 | baseline | announcement | joint |
|---|---|---|---|
| power_control.enabled | false | true | true |
| BS optimizer_enabled | false | true | true |
| dynamic_enabled | false | true | true |
| dynamic_announcement_only | false／缺省 | true | false／缺省 |
| BS optimizer_monostatic_only | false／缺省 | true | false／缺省 |
| optimizer_sensing_csi_source | 不適用 | monostatic | monostatic |
| uplink.enabled | true | false | true |
| UE sensing.bi_enabled | false | false | false |
| BS Recorder | isac_full | isac_full | isac_full |
| UE Recorder | communication_full | communication_full | communication_full |

B 不依 UE 通道保證通訊 BER；C 的 `optimizer_communication_noise=1e-6` 是範本起始值，需校準才可用於「BER 約束達標」的論述。最佳化目標值也不是實測 BER。

### 5.1 C0：先做單向 QPSK

兩台額外產生 C0，後面使用同一啟停方法，只啟動 DL sender/receiver：

```bash
python "$ROOT/scripts/experiment_20260922.py" prepare \
  --mode baseline --backend uhd --downlink-only --frames 1000 \
  --bs-base "$ROOT/lab_20260922/base/BS.yaml" \
  --ue-base "$ROOT/lab_20260922/base/UE.yaml" \
  --output "$ROOT/lab_20260922/${RUNSET}_C0"
```

## 6. 每一輪如何啟動、傳封包及停止

本節 A/B/C 都完整做一次。`MODE=baseline` 跑完，換 `announcement`，再換 `joint`。不要同時執行不同模式，否則 UDP/ZMQ port 會衝突。C0 把 RUN 改成上一節 C0 資料夾。

### 6.1 兩台先 preflight

```bash
export MODE=baseline
export RUNNAME="${RUNSET}_${MODE}"
# C0 改為：export RUNNAME="${RUNSET}_C0"；MODE 仍是 baseline。
export RUN="$ROOT/lab_20260922/$RUNNAME"
export UPLINK="$(python - "$RUN/BS.yaml" <<'PY'
import sys,yaml
print('true' if yaml.safe_load(open(sys.argv[1]))['uplink']['enabled'] else 'false')
PY
)"
mkdir -p "$RUN/logs"
python "$ROOT/scripts/preflight_recording.py" "$RUN/BS.yaml" "$RUN/UE.yaml" \
  --launch-dir "$RUN" |& tee "$RUN/logs/preflight.log"
test "${PIPESTATUS[0]}" -eq 0
df -h "$RUN"
ss -lntup | grep -E '50000|50001|50002|50003|9999|10001|12346' || true
```

preflight 必須成功；磁碟估算以兩台合併量計算，不能用不存在的剩餘空間繼續。CPU core ID 必須都存在，若基底綁到不存在的 core，先用編輯器將該值改為 `-1` 再檢查。

### 6.2 UE PC：先開 DL 封包接收器，再開 UE

```bash
cd "$RUN"
export OPENISAC_ASSET_DIR="$ROOT"
python "$ROOT/scripts/experiment_20260922.py" receive \
  --port 50001 --seconds 180 --output "$RUN/dl_received.json" \
  > "$RUN/logs/dl_receive.log" 2>&1 &
DL_RX_PID=$!
UHD_LOG_FILE="$RUN/logs/UE_uhd.log" "$BUILD/UE" > "$RUN/logs/UE.log" 2>&1 &
UE_PID=$!
printf '%s\n' "$UE_PID" > "$RUN/UE.pid"
printf '%s\n' "$DL_RX_PID" > "$RUN/dl_receive.pid"
```

### 6.3 BS PC：開 UL 接收器，再開 BS

B／C0 的 `UPLINK=false`，下面會自動跳過 UL receiver。

```bash
cd "$RUN"
export OPENISAC_ASSET_DIR="$ROOT"
if [ "$UPLINK" = true ]; then
  python "$ROOT/scripts/experiment_20260922.py" receive \
    --port 50003 --seconds 180 --output "$RUN/ul_received.json" \
    > "$RUN/logs/ul_receive.log" 2>&1 &
  UL_RX_PID=$!
  printf '%s\n' "$UL_RX_PID" > "$RUN/ul_receive.pid"
fi

# 所有模式：
UHD_LOG_FILE="$RUN/logs/BS_uhd.log" "$BUILD/BS" > "$RUN/logs/BS.log" 2>&1 &
BS_PID=$!
printf '%s\n' "$BS_PID" > "$RUN/BS.pid"
```

實體實驗 **不啟動 ChannelSimulator**。

### 6.4 UE PC：確認 NORMAL 再傳測試流量

```bash
grep -E 'Sync found|receiver state NORMAL|RESET|err_beyond_cp|queue full|clock_track' "$RUN/logs/UE.log" | tail -40
```

看到 `receiver state NORMAL` 才進行下一步。`NORMAL` 是啟動 gate，後面的 exact payload 才是成功通訊證據。C 不要等動態啟用才送 payload；方案 ACK 後的普通 payload 也是啟用流程的一部分。

BS PC 送 DL（所有模式）：

```bash
python "$ROOT/scripts/experiment_20260922.py" send \
  --port 50000 --run "${RUNNAME}_dl" --count 600 --interval 0.05 \
  --output "$RUN/dl_sent.json" > "$RUN/logs/dl_send.log" 2>&1 &
DL_TX_PID=$!
```

UE PC 送 UL（僅 A/C；與 DL 同時或相隔幾秒均可）：

```bash
if [ "$UPLINK" = true ]; then
  python "$ROOT/scripts/experiment_20260922.py" send \
    --port 50002 --run "${RUNNAME}_ul" --count 600 --interval 0.05 \
    --output "$RUN/ul_sent.json" > "$RUN/logs/ul_send.log" 2>&1 &
  UL_TX_PID=$!
fi
```

每方向送 600 個 256-byte 封包，20 packets/s，約 30 秒。封包含 run ID、sequence、CRC32 與確定性資料；這是穩定性／正確性基準，**不是極限吞吐量測試**。要測 goodput 曲線，另開新 run，將 interval 依序改為 0.02、0.01、0.005，保持 count×interval 的測量時間至少 30 秒，逐級觀察 queue/drop；不能把任一 offered load 的 goodput 當成鏈路容量。

可選：UE 圖形桌面看星座，不作為封包成功證據：

```bash
python "$ROOT/scripts/plot_const.py" --host 127.0.0.1 --port 12346
```

星座停止更新時記為 Frozen；不能把舊點視為本次成功解碼。

### 6.5 BS／UE 各自正常停止

BS PC：

```bash
wait "$DL_TX_PID"
sleep 3
kill -INT "$(cat "$RUN/BS.pid")"
wait "$BS_PID"
printf 'BS_exit=%s\n' "$?" | tee "$RUN/logs/BS_exit.txt"
# A/C：等待有界 UL receiver 到期，自動寫入 ul_received.json。
if [ "$UPLINK" = true ]; then wait "$UL_RX_PID"; fi
```

UE PC：

```bash
# A/C 先等待 UL sender。
if [ "$UPLINK" = true ]; then wait "$UL_TX_PID"; fi
# 等 BS 的 DL sender 完成，再執行下面三行。
sleep 3
kill -INT "$(cat "$RUN/UE.pid")"
wait "$UE_PID"
printf 'UE_exit=%s\n' "$?" | tee "$RUN/logs/UE_exit.txt"
wait "$DL_RX_PID"
```

必須在原本啟動程序的 shell 使用 `wait`；若另開 shell，改用 `ps -p PID` 確認退出。不要 `kill -9`，否則 Recorder 可能無法 finalize。receiver 從啟動計時 180 秒；若 bring-up 超時，先結束這輪並改新 RUNSET，避免 receiver 已到期卻繼續送資料。

## 7. 合併兩台資料並分析

BS PC 收齊自己及 UE 的當次目錄；下面來源沒有跨 run 混用：

```bash
export MERGED="$ROOT/lab_20260922/merged_$RUNNAME"
mkdir "$MERGED"
mkdir "$MERGED/recordings"
cp -a "$RUN/recordings/${MODE}_bs" "$MERGED/recordings/"
cp "$RUN/BS.yaml" "$RUN/UE.yaml" "$RUN/dl_sent.json" "$MERGED/"
cp -a "$RUN/logs" "$MERGED/BS_logs"
scp -r "$UE_SSH:$UE_ROOT/lab_20260922/$RUNNAME/recordings/${MODE}_ue" "$MERGED/recordings/"
scp "$UE_SSH:$UE_ROOT/lab_20260922/$RUNNAME/dl_received.json" "$MERGED/"
scp -r "$UE_SSH:$UE_ROOT/lab_20260922/$RUNNAME/logs" "$MERGED/UE_logs"
if [ "$UPLINK" = true ]; then
  cp "$RUN/ul_received.json" "$MERGED/"
  scp "$UE_SSH:$UE_ROOT/lab_20260922/$RUNNAME/ul_sent.json" "$MERGED/"
fi
```

驗證實際送出的所有封包，缺包也計入錯誤：

```bash
python "$ROOT/scripts/experiment_20260922.py" compare \
  --sent "$MERGED/dl_sent.json" --received "$MERGED/dl_received.json" \
  --output "$MERGED/dl_truth.json"
if [ "$UPLINK" = true ]; then
  python "$ROOT/scripts/experiment_20260922.py" compare \
    --sent "$MERGED/ul_sent.json" --received "$MERGED/ul_received.json" \
    --output "$MERGED/ul_truth.json"
fi
```

高品質基準以 `correct_unique=600`、`missing_or_wrong=0`、`corrupt_or_unexpected_outputs=0`、`pass_=true` 驗收。劣化條件允許測出失敗，但必須記為通訊效能下降，不能改成 PASS。這裡的 PER 包含未交付封包；離線 analyzer 的 BER 只在有效 ground-truth 配對範圍內成立。

依序做完整性、通訊及感測分析，保留每個 exit code：

```bash
mkdir -p "$MERGED/analysis"
python "$ROOT/scripts/check_recording.py" "$MERGED/recordings" \
  --output "$MERGED/analysis/recording_check.json" \
  > "$MERGED/analysis/integrity.log" 2>&1
printf 'integrity_exit=%s\n' "$?"
python "$ROOT/scripts/analyze_communication_recording.py" "$MERGED/recordings" \
  --output "$MERGED/analysis/communication" --no-open-plots \
  > "$MERGED/analysis/communication.log" 2>&1
printf 'communication_exit=%s\n' "$?"
python "$ROOT/scripts/analyze_sensing_recording.py" "$MERGED/recordings" \
  --mode monostatic --output "$MERGED/analysis/sensing" \
  --no-videos --plot-every-frames 20 --maximum-range-m 100 \
  > "$MERGED/analysis/sensing.log" 2>&1
printf 'sensing_exit=%s\n' "$?"
```

不要用 `--allow-anomalies` 將未解問題包成通過。依實際場地調整 `--maximum-range-m`；100 m 只是示例。

列出真實方案事件、完整性及通訊指標：

```bash
python - "$MERGED" <<'PY'
import json,sys
from collections import Counter
from pathlib import Path
p=Path(sys.argv[1])
for f in sorted((p/'recordings').glob('*/events.jsonl')):
    c=Counter(json.loads(x)['event'] for x in f.read_text().splitlines())
    print(f.parent.name,{k:v for k,v in c.items() if 'power_control' in k})
r=json.loads((p/'analysis/recording_check.json').read_text())
print('recording_health_ok',r['health_ok'])
for d in r['datasets']:
    print(d['dataset_id'],d['status'],d['roles'],d['recorder_stats'])
c=json.loads((p/'analysis/communication/communication_report.json').read_text())
for direction,v in c['links'].items():
    print(direction,{k:v.get(k) for k in ('ground_truth_valid','matching_key','matched_frame_coverage','coded_ber','coded_ber_coverage','information_ber','ser','evm_db')})
PY
```

驗收標準：

- Recorder：`complete`，有預期角色，queue drop、writer failure、event drop、frames_not_submitted 全為 0；`frames_rejected_filter` 因 max_frames／啟動條件增加不是 queue drop。
- A：DL/UL 真值通過，沒有動態啟用事件。
- B：BS/UE 都有 `power_control_plan_activated_*`，ACK=0、UL 無資料是預期；同時檢查切換時錯包與未知 plan。
- C：候選、公告、`power_control_plan_acknowledged`、BS/UE activated 都存在，且確認兩側 plan_id 對應；只有 ACK 不算切換成功。
- 感測：`processed_batches>0`、`failed_batches=0`，保存 MTI on/off 圖，對照量測距離、速度及背景。沒有人工真值時 Pd/RMSE 是 unavailable，不能自行宣稱真值正確。
- `runtime_rd=unavailable` 在本次關閉即時 sensing backend 時可以預期；offline RD 重算成功不等於 runtime/offline 一致性已實測。

## 8. 場景、校準與公平比較

每個 A/B/C 模式依序錄背景、靜止目標、移動目標。每次使用新 RUNSET，例如 `20260922_bg_r01`、`20260922_static_r01`、`20260922_move_r01`，重跑第 5～7 節。

在每輪資料夾建立現場記錄：

```bash
cat > "$RUN/scene.txt" <<'EOF'
date_local=2026-09-22
mode=
run_id=
BS_serial=
UE_serial=
BS_TX_gain_dB=
BS_RX_gain_dB=
UE_TX_gain_dB=
UE_RX_gain_dB=
center_freq_Hz=
actual_measured_carrier_Hz=
clock_time_source=
BS_alignment_samples=
UE_TADV_samples=
BS_DUTI_samples=
TX_RX_isolation_or_attenuation_dB=
BS_UE_distance_m=
target_reference_range_m=
target_reference_radial_velocity_mps=
target_motion_method=
background_or_static_or_moving=
notes=
EOF
${EDITOR:-nano} "$RUN/scene.txt"
```

1. 用已知距離反射物確認 range 偏移，設定內的 alignment 不是通用 RF 校準值；校準後另跑新資料，不修改既有錄製的 YAML 快照。
2. 30.72 MHz 若視為完整有效頻寬，理想 range resolution 約 4.88 m；實際以有效子載波／頻寬為準。FFT zero padding 的較密刻度不是更高物理解析度，不能要求相距 1 m 的兩物體必然分開。
3. stride=20 會稀疏取樣 Doppler；步行速度能否分辨取決於實際相干積分時間及 analyzer 報告的解析度。不要將靜止物 MTI 後消失視為失敗。
4. 做通訊品質掃描時，優先只改 UE 接收路徑／衰減，不一起改 BS TX gain；否則 monostatic 照射功率也變，無法分離兩個效果。衰減值也不能直接標為 SNR。
5. 比較 A/B/C 需固定頻率、RF gain、幾何、錄製長度和 offered load，並記錄總發射功率。數位 `power_linear=1` 或 optimizer average power 相同，不保證量測到的 RF 總功率相同。
6. 每個條件至少重複 3 次，保存失敗輪；不要只留下最漂亮的 RD 或星座。

## 9. 症狀與處理

| 症狀 | 下一個檢查 | 不可據以宣稱成功的訊號 |
|---|---|---|
| 程式一啟動就報 CFO training sensing stride | 檢查兩側 `symbol_stride=20`；不要用 1/2 | preflight 只過容量檢查 |
| UE 不進 NORMAL | 獨立 RX、天線選擇、實際載波、取樣率／ZC／pilot 一致 | BS 頻譜有訊號 |
| `err_beyond_cp`／反覆 RESET | CPU/NIC/drop、CFO/SRO、clipping、同步峰、TADV/DUTI；保存 pre-sync 證據 | 單次 Sync found |
| C 無候選／無 ACK | UL byte-exact、UL CSI、BS monostatic CSI 及 CSI age | 只有下行正確 |
| 有 ACK 但未 activated | BS/UE 同一 plan_id、activation_frame、後續普通 DL payload | ACK accepted |
| B 切換後錯包 | 公告完整次數、guard、未知 plan、切換前後 exact truth | 星座持續更新 |
| 通訊成功但 Recorder 不完整 | max_frames、first_payload、正常退出、queue/writer、實際磁碟 | 程式有產生資料夾 |
| sensing 峰在錯誤距離 | RF alignment、背景／直達漏波、配對 frame；依已知距離校準 | 僅有亮點 |
| offline sensing `health_ok=false` | 詳讀 anomalies；分離 MTI 假警、runtime comparison unavailable、真實缺檔 | `processed_batches>0` 單一條件 |

## 10. VMware 重現命令

VMware 只跑 sim backend，沒有聲稱實體 N310 的 RF、10GbE、兩台獨立 PC 或天線已驗證。修正後來源位於 `/home/jasmine/workarea/experiment_fix_20260922`；原始失敗版本 `/home/jasmine/workarea/experiment_20260921` 保留供比較。

```bash
export ROOT=/home/jasmine/workarea/experiment_fix_20260922
export BUILD="$ROOT/build"
cd "$ROOT"
export RUNSET="repeat_$(date +%Y%m%d_%H%M%S)"
for MODE in baseline announcement joint; do
  RUN="$ROOT/runs/${RUNSET}_${MODE}"
  python3 scripts/experiment_20260922.py prepare \
    --mode "$MODE" --backend sim --frames 160 --rate 2000000 \
    --snr 40 --cfo 0 --sro 0 --output "$RUN"
  python3 scripts/experiment_20260922.py sim-run \
    --directory "$RUN" --build "$BUILD" --count 600 --interval 0.05 \
    > "$RUN/driver.log" 2>&1
  printf '%s runtime_exit=%s\n' "$MODE" "$?"
  python3 scripts/experiment_20260922.py analyze \
    --directory "$RUN" --maximum-range 2000 \
    > "$RUN/analysis_driver.log" 2>&1
  printf '%s analysis_exit=%s\n' "$MODE" "$?"
done
```

此迴圈即使某模式 FAIL 仍保留結果並繼續下一模式，不能把最後一條 shell exit code 當成三個模式都通過。實際結果以 `run_result.json`、三項 analyzer exit code、`analysis_result.json` 為準。

模擬相對實體的明確差異：sample rate 降為 2 MS/s、所有 CPU affinity 解除、RF alignment=0、TADV/DUTI=-10、CFO/SRO=0、平坦 AWGN；300 m/1500 m 靜止模擬目標；CSI warm-up、optimizer 迭代網格、公告間隔／guard 與 activation lead 縮短。這是流程驗證，不能由它推定 30.72 MS/s 效能、實體同步或可分辨的真實距離／速度。

本次另外已對三模式各跑 `--rate 30720000 --frames 320`。腳本在此速率將模擬目標距離縮放為 19.53125 m／97.65625 m，維持約 4／20 samples 回波延遲在 CP 內；結果見修正報告。修正後 `simulation.sensing_snr_control_enable: false`，感測保留實際 tap gain 與固定 AWGN；`--snr 40` 控制 DL，不能標為 UL／感測 SNR。30.72 MS/s 的 paced simulation 是否跟得上 wall clock，仍須與真實 UHD/NIC streaming 分開驗證。

獨立時脈模型尚未包含在本次六組名義條件：另用新 RUNSET 將 `--cfo 5000 --sro 1`，保留差異並重新驗收，不沿用 CFO/SRO=0 的 PASS。

## 11. 當天要帶走的檔案

每輪合併目錄的 `recordings/`、兩側 logs／UHD logs、BS.yaml／UE.yaml、scene.txt、sent/received/truth JSON、analysis 全部保存。另保存 H0 的版本／探測／transport 記錄與頻譜儀證據。以錄製資料夾為單位備份，不只存 PNG。

```bash
cp "$RUN/scene.txt" "$MERGED/scene.txt"
tar -czf "${MERGED}.tar.gz" -C "$(dirname "$MERGED")" "$(basename "$MERGED")"
sha256sum "${MERGED}.tar.gz" > "${MERGED}.tar.gz.sha256"
```

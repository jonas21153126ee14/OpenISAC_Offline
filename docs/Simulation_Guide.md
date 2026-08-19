# 1. 模擬錄製

## 1.1 準備設定

Terminal：`~/workarea/OpenISAC_Offline`

```bash
cp config/BS_Sim_Record.yaml build/BS.yaml
cp config/UE_Sim_Record.yaml build/UE.yaml
mkdir -p build/data/sim_record_run001 build/run/sim_record_run001
```

開始新 Run 時，兩份 `build/*.yaml` 要一起修改：

- `offline_recorder.output_dir` 使用新的共同父資料夾；
- BS/UE `dataset_id` 使用不同的新名稱；
- `simulation.session` 必須相同；
- sample rate、FFT、CP、frame symbols、TDD window、center frequency 必須一致；
- `frame_stride: 1`；
- `start_trigger: first_payload` 與 `start_frame: 0`。

預設 Recorder：

| 參數 | 值 | 說明 |
| --- | ---: | --- |
| `profile` | `isac_full` | 同時記錄四條通訊／感測路徑 |
| `queue_capacity_frames` | 256 | 吸收寫入高峰，不阻塞 radio thread |
| `start_trigger` | `first_payload` | 第一個本機 DL/UL payload activity 自動開始 |
| `start_frame` | 0 | 不需估算程序啟動時間差 |
| `max_frames` | 100 | 每個 role/stream 的個別上限 |
| `frame_stride` | 1 | 保存每個 eligible frame，保留共同 packet sequence |

錄製前檢查：

```bash
python3 -B scripts/preflight_recording.py \
  build/BS.yaml build/UE.yaml \
  --launch-dir build
```

只有看到「錄製前檢查成功」才繼續。它會驗證 backend、session、UL/TDD、Recorder、YAML 快照、
輸出路徑、Dataset ID、OFDM/sensing 尺寸與磁碟容量。

完整的九組 SNR／距離／MTI 長錄製驗證與封存說明，請見
[`Offline/SNR_Range_MTI_Long_Test_2026-08-10_zh-TW.md`](Offline/SNR_Range_MTI_Long_Test_2026-08-10_zh-TW.md)。

## 1.2 五個 Terminal

### Terminal 1：ChannelSimulator

位置：`~/workarea/OpenISAC_Offline/build`

```bash
stdbuf -oL -eL ./ChannelSimulator BS.yaml \
  > run/sim_record_run001/channelsimulator.log 2>&1
```

畫面沒有持續輸出是正常的，因為輸出寫入 log。Ready 的唯一判準是：

```text
[ChannelSim] Shared memory ready. Waiting for transmit samples...
```

### Terminal 2：BS

位置：`~/workarea/OpenISAC_Offline/build`

```bash
until grep -q 'Shared memory ready' \
  run/sim_record_run001/channelsimulator.log; do
  sleep 1
done

stdbuf -oL -eL ./BS \
  > run/sim_record_run001/bs.log 2>&1
```

### Terminal 3：UE

位置：`~/workarea/OpenISAC_Offline/build`

```bash
stdbuf -oL -eL ./UE \
  > run/sim_record_run001/ue.log 2>&1
```

### Terminal 4：等待 UE Ready，送 DL/UL payload

位置：`~/workarea/OpenISAC_Offline`

```bash
until grep -q 'receiver state NORMAL' \
  build/run/sim_record_run001/ue.log; do
  sleep 1
done

python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50000 \
  --duration 30 --interval 0.001 --payload-bytes 256 \
  > build/run/sim_record_run001/downlink_sender.log 2>&1 &
dl_pid=$!

python3 -B offline/tests/send_udp_payloads.py \
  --host 127.0.0.1 --port 50002 \
  --duration 30 --interval 0.001 --payload-bytes 256 \
  > build/run/sim_record_run001/uplink_sender.log 2>&1 &
ul_pid=$!

wait "$dl_pid"
wait "$ul_pid"
```

`50000` 是 BS 的 DL 應用輸入；`50002` 是 UE 的 UL 應用輸入。`duration` 是送流秒數，不是
frame 數；`interval 0.001` 是每 1 ms 嘗試送一個 datagram；`payload-bytes 256` 是應用 payload。

### Terminal 5：即時 log

位置：`~/workarea/OpenISAC_Offline`

```bash
tail -F \
  build/run/sim_record_run001/channelsimulator.log \
  build/run/sim_record_run001/bs.log \
  build/run/sim_record_run001/ue.log
```

量測期間不得持續出現 `seq mismatch`、queue full、writer failure 或 TX underflow。

## 1.3 正常停止

1. sender 結束後，Terminal 3 的 UE 按一次 `Ctrl+C` 並等待回到 shell；
2. Terminal 2 的 BS 按一次 `Ctrl+C` 並等待 Dataset 封存；
3. Terminal 1 的 ChannelSimulator 按一次 `Ctrl+C`；
4. Terminal 5 按 `Ctrl+C`。

不要直接關閉 Terminal 或強制 kill BS/UE，否則 Dataset 可能停在 `recording`。
# Power_Control_Phase1：靜態逐子載波星座與功率通訊鏈路

## 目標

`Power_Control_Phase1` 把 Phase 0 的 `AllocationPlan` 接入 OpenISAC downlink payload：

- BS 與 UE 從相同 YAML `power_control` section 載入靜態 plan。
- BS 依每個 payload RE 的實際 subcarrier 選擇星座與線性功率。
- UE 驗證 plan tag，並依同一 plan 產生 hard bits 或 max-log LLR。
- 支援 QPSK、16QAM、64QAM、256QAM、8APSK、16APSK、32APSK。
- optimizer、CSI feedback 與動態 activation/ACK 仍保留給後續 Phase。

Phase 1 只改變 downlink payload RE；marker、mini-header、同步、comb pilot、mid-frame
pilot、sensing pilot 與 uplink 仍維持既有 QPSK 流程。

## 靜態 YAML plan

BS 與 UE 必須使用完全相同的 section：

```yaml
power_control:
  enabled: true
  plan_id: 1001
  activation_frame: 0
  default_constellation: QPSK
  default_power_linear: 1.0
  minimum_average_rate: 0.0
  ber_threshold: 1.0e-4
  coherent_symbols: 16
  allocations:
    - first_subcarrier: 0
      last_subcarrier: 1023
      constellation: 256QAM
      power_linear: 1.0
```

Phase 1 是啟動前載入的靜態 plan，因此要求 `activation_frame: 0`。配置方式支援：

- `default_constellation` 與 `default_power_linear`。
- 長度等於 `fft_size` 的 `constellations` 與 `power_linear` arrays。
- `allocations` 中的 inclusive `first_subcarrier/last_subcarrier` range。
- `allocations` 中明確列出的 `subcarriers`。

可直接參考：

- `docs/Power_Control/config/Power_Control_Phase1_256QAM.yaml`
- `docs/Power_Control/config/Power_Control_Phase1_Mixed7.yaml`

正式 BS/UE 與 N310 範本都保留 `enabled: false`，確保既有 QPSK 行為不被自動改變。

## BS mapper 與 frame 容量

控制區固定使用既有 QPSK。LDPC/interleaver 輸出的 coded bits 在 payload 區按 RE 順序消耗；
每個 RE 消耗該 subcarrier 星座的 `bits_per_symbol`，並以 MSB-first 組成 label：

```text
x[k] = sqrt(power_linear[k]) * constellation[k][label]
```

封包容量不再假設每個 RE 固定承載 2 bits。最後一個 RE 若只用到部分 bits，未使用的低位
補 0，但不送入 UE 的 LDPC bit stream。

## UE demapper 與 LLR

UE equalizer 後的 payload sample 依 plan 與 subcarrier 計算：

```text
LLR_b = (min_{label bit b = 1}|y - sqrt(P[k])s|^2
       - min_{label bit b = 0}|y - sqrt(P[k])s|^2) / noise_variance
```

正 LLR 表示 bit 0，與既有 OpenISAC LDPC decoder 慣例一致。輸出限制在
`[-1e6, 1e6]`，fixed-point 模式再套用 `ldpc.fixed_point_scale` 並飽和為 int16。

既有 QPSK 接收器只使用 I/Q 正負，因此 MMSE equalizer 的幅度收縮不影響判決；高階
QAM/APSK 則需要保留內外圈半徑。Phase 1 啟用時，UE 通訊 payload 使用
gain-preserving ZF channel inverse，並以 equalized comb-pilot residual 估計 max-log
LLR noise variance。同步、pilot phase tracking 與 sensing channel estimator 不變。

## Header 與 plan mismatch

Phase 1 mini-header 使用 version 2 與 `kFlagPowerControl`。原本 8-bit
`payload_blocks` wire field 在 version 2 保存 `plan_tag`；payload block 數由
`payload_len` 重新計算。

`plan_tag` 是 Phase 0 canonical wire payload 的 CRC-8，會涵蓋 plan ID、星座、功率與限制
條件。UE 若收到不同 tag，會在 LDPC decode 前丟棄該 frame，避免以錯誤星座或功率產生
LLR。CRC-8 只適用 Phase 1 靜態 plan 防呆，不取代後續完整 plan negotiation。

## Offline Dataset

BS TX 與 UE RX capture 會附上 Phase 0 `AllocationPlan` metadata，因為那是共用的配置資料
契約；`waveform.modulation` 會是 `per_subcarrier`。Phase 1 runtime contract 由
mini-header version/flag/plan tag 表示。

## 模擬測試

`Power_Control_Phase1_CppUnit` 包含：

- 七種星座與不同線性功率的 bit-exact mapper/hard-demapper loopback。
- 每種星座 3 dB 與 35 dB AWGN BER/SER 比較。
- 256QAM 低 SNR max-log LLR 的 finite/saturation 驗證。
- mixed-RE capacity、最後 RE padding 與 absolute physical-RE offset。
- plan tag deterministic/mismatch 測試。
- legacy QPSK label 與既有 OpenISAC mapper regression。

`ConfigTemplatePairs` 另外解析 1024-subcarrier 256QAM 與 mixed-seven fragments，並確認
正式 BS/UE/N310 entrypoint 預設仍是 legacy QPSK。

`offline/tests/run_phase1_sim_capture.bash` 在 VMware/Ubuntu 以 10 MS/s 測試專用設定
啟動 ChannelSimulator、BS 與 UE，等待 receiver state NORMAL，送入 256-byte UDP
payload，並驗證 full-band 256QAM plan metadata、finite LLR、recorder counters，以及
BS TX/UE RX 共同 packet sequence 的逐 byte payload。正式 50 MS/s YAML 不會被修改。

## 本階段不包含

- 不執行論文中的 constellation/power 最佳化。
- 不依即時 CSI 或 sensing metric 更新 plan。
- 不實作 plan 下發、activation frame、ACK/NACK 或 collision-resistant plan ID。
- 不改變 uplink payload modulation。
- 不進行 N310 OTA、EVM、DAC clipping 或 PA nonlinearity 測試。

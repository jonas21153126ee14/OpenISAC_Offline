# 通訊 PER、BER、SER 的數學判讀

## r10、SNR = 22 dB 圖片結論

圖中 `ue_downlink_rx` 顯示：

| 指標 | 數值 | 判讀 |
|---|---:|---|
| coded BER | 0.8717% | 解碼前 coded-bit hard decision 的錯誤率；coverage 為 89.09% |
| payload BER | 0.3085% | 解碼後有效負載 bit 錯誤率；coverage 為 100% |
| SER | 0.7933% | matched payload RE 的星座符號錯誤率 |
| PER | 14.0221% | 約每 7.13 個 payload packet 就有 1 個內容錯誤 |
| EVM | -13.720 dB | 等化後誤差向量 RMS 的 dB 表示 |

這組數值在數學上可以同時成立，並非分析器公式互相矛盾；但若目標是可靠通訊，`PER = 14.02%` 偏高。它代表 packet 正確率只有約 `1 - PER = 85.98%`。若需求是 99% packet 正確率，門檻就必須是 `PER <= 1%`；若需求是 99.9%，則必須是 `PER <= 0.1%`。

## 分母與公式

對第 `i` 個可比較 payload packet，令 `L_i` 為 bit 數、`E_i` 為錯誤 bit 數，`N_lost` 為 TX 有但 RX 未交付的 packet 數：

```text
payload BER = sum(E_i) / sum(L_i)
PER         = (N_lost + sum(1[E_i > 0])) / N_TX_packet
```

因此 BER 衡量「可比較 bit 中錯多少」，PER 還會把遺失 packet 與內容不同的 packet 都算錯。一個已交付 packet 不論只錯 1 bit 或錯很多 bit，在 PER 都只算一個錯誤 packet。本圖 payload BER coverage 為 100%，所以後續推導採 `N_lost = 0`。

若每個 packet 長度皆為 `L`，且圖片所示 payload BER coverage 為 100%，則：

```text
payload BER
  = PER × (錯誤 packet 內平均錯誤 bit 數 / L)
```

代入圖片數值：

```text
錯誤 packet 內平均錯誤 bit 比例
  = payload BER / PER
  = 0.003085 / 0.140221
  = 0.0220 = 2.20%
```

也就是錯誤不是平均散布到每個 packet，而是集中在約 14.02% 的 packet；這些錯誤 packet 內平均約有 2.20% payload bits 錯誤。因此「BER 只有 0.31%，PER 卻有 14.02%」是合理的聚集型錯誤表現。

## 與獨立 bit-error 模型比較

若錯誤 bit 彼此獨立、每個 packet 固定 `L` bits，理論關係為：

```text
PER_iid = 1 - (1 - BER)^L
```

以 `BER = 0.003085`、`PER = 0.140221` 反推：

```text
L_effective = log(1 - PER) / log(1 - BER) ~= 49 bits
```

實際 payload packet 若明顯長於 49 bits，便表示 iid 假設不成立；錯誤具有 frame、通道、LDPC block 或高階星座造成的時間／頻率群聚。這與動態 Power Control、多星座及 frequency-selective channel 的情境一致，但不能只靠這張圖判定是哪一個機制主導。

## SER、coded BER 與 payload BER 為何不同

```text
SER = 錯誤星座符號數 / 被判決星座符號數
coded BER = 錯誤 coded hard bits / 可比較 coded bits
payload BER = 錯誤 decoded payload bits / 可比較 payload bits
```

- 一個 QPSK/QAM/APSK symbol 攜帶的 bit 數不同，所以多星座情況不能直接用 `SER / bits_per_symbol` 推算 BER。
- coded BER 是 LDPC 解碼前的 bit-domain 指標；payload BER 是解碼後指標。此圖中 `0.31% < 0.87%`，方向上符合 FEC 消除部分錯誤的預期。
- PER 採整包判定，即使 payload BER 已降低，只要殘留一個 bit 錯誤，該 packet 仍計入 PER。
- 星座圖的 200,000 RE 是跨錄製分層取樣，只影響圖片點數；BER、SER、PER 使用 matched recording 的完整可比較資料，不由散點樣本估算。

## Pre-LDPC BER／SER 理論 sweep

下列工具使用錄製中的 BS multipath taps、實際啟用 plan、逐子載波星座／功率，以及與 `Phase2Optimizer` 相同的 Q-function／nearest-neighbor BER 模型：

```bash
python3 -B scripts/theoretical_power_control_ber_ser_sweep.py \
  build/data/<RUN_ID>/isac \
  --snr-start 10 --snr-stop 50 --snr-step 1
```

輸出位於 `analysis/theoretical_communication/`：

- `theoretical_uncoded_ber_ser_sweep.csv`；
- `theoretical_uncoded_ber_ser_sweep.json`；
- `theoretical_uncoded_ber_ser_sweep.png`。

模型假設 perfect synchronization、perfect CSI 與 complex AWGN；重用錄製的 activated plans，因為目前 `target_snr_db` 並不是 optimizer 輸入。它不包含 LDPC、payload BER、BLER 或 PER。

r10 實際 plan 3000–3003、715 個 payload TX frames 的理論結果在 SNR 22 dB 為：

```text
pre-LDPC coded-bit BER = 5.6211944e-05 = 0.005621%
SER                    = 2.5314546e-04 = 0.025315%
```

同一錄製的量測 coded BER 為 0.8717%、SER 為 0.7934%，分別約為理論值的 155.1 倍與 31.3 倍。這個差距是理想理論與完整 receiver（同步、channel estimation、MMSE、demapper 及實際錄製）的 implementation gap，不可用理論曲線取代量測曲線。

### SNR 10–50 dB 理論預測值

以下數值來自同一 r10 理論 sweep，間隔 5 dB。`pre-LDPC BER` 對應圖片中的 measured `coded BER` bit domain，不是 LDPC 解碼後的 payload BER。

| SNR (dB) | 理論 pre-LDPC BER | BER (%) | 理論 SER | SER (%) |
|---:|---:|---:|---:|---:|
| 10 | 1.0039139e-02 | 1.003914 | 4.4904834e-02 | 4.490483 |
| 15 | 1.7150441e-03 | 0.171504 | 7.7206623e-03 | 0.772066 |
| 20 | 1.5872144e-04 | 0.015872 | 7.1478779e-04 | 0.071479 |
| 25 | 9.0610356e-06 | 0.000906 | 4.0805563e-05 | 0.004081 |
| 30 | 5.4561493e-08 | 0.000005456 | 2.4571280e-07 | 0.000024571 |
| 35 | 1.1226041e-13 | 1.1226041e-11 | 5.0555471e-13 | 5.0555471e-11 |
| 40 | 9.2007591e-31 | 9.2007591e-29 | 4.1434795e-30 | 4.1434795e-28 |
| 45 | 8.1997530e-84 | 8.1997530e-82 | 3.6926863e-83 | 3.6926863e-81 |
| 50 | 1.4094196e-250 | 1.4094196e-248 | 6.3471952e-250 | 6.3471952e-248 |

35 dB 以上的理論值低於有限錄製可觀測解析度；實際 1000-frame run 通常只會量到 0 error，不能據此宣稱實際 BER/SER 等於表中的極小值。

## 怎樣才算計算正確

必須同時確認：

1. `ground_truth_valid: true`，且 `matching_key` 以 `packet_sequence` 為基礎；
2. `matched_frame_coverage` 使用有效負載 TX frames 作分母，不能只看圖中的 `Matched frames: 714`；
3. payload BER coverage 足夠。本圖為 100%，表示納入 PER 分母的 matched packets 都有 payload 可比較；是否涵蓋全部 TX payload frames 仍要查看 `matched_frame_coverage`；
4. coded BER 必須連同 coverage 報告。本圖只有 89.09%，所以 0.8717% 只代表已覆蓋的 coded bits；
5. SNR/channel sweep 與多次 seed 中，BER、SER、PER 應隨通道改善呈整體下降趨勢；單一 SNR 點只能描述該次錄製。

## r10 最終判定

- **公式一致性：合理。** payload BER、SER 與 PER 沒有數學衝突，且數值顯示錯誤集中於部分 packet。
- **連線可靠度：不足。** 14.02% PER 對可靠資料傳輸偏高，即使 BER/SER 都低於 1%。
- **模擬用途：可用但屬 degraded link。** 可用來觀察多星座動態配置與比較演算法，但不能把 `PER = 14.02%` 描述成良好通訊效能。
- **分析器 pass 不等於 PER 良好。** 目前預設 anomaly gate 對 BER、SER 使用 10% 門檻，另檢查 coverage 與 ground truth，但未設定 PER 上限；因此沒有 anomaly 不能解讀為 14.02% PER 已達可靠通訊要求。
- **目前仍缺的判斷資料：** 圖片沒有 PER 的 `packet_errors/packets`、matched coverage 分母及逐 frame／plan 錯誤分布；需要精確信賴區間或定位是哪種星座造成錯誤時，再讀 `communication_report.json` 與 `communication_frame_metrics.csv`。

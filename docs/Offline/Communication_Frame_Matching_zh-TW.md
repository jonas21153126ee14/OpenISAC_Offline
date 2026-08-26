# 通訊 Frame Matching

`analyze_communication_recording.py` 以實際封包 ground truth 配對 TX/RX frame，不用兩個程序各自的 local frame 編號猜測。

## 配對流程

1. TX 在 `tx_packets` 記錄協定層 16-bit `packet_sequence`、payload/coded-bit/QPSK offset 與長度。
2. RX 只有真正解出 packet header 後，才在 `rx_packets` 記錄相同 sequence 與 decoded payload 範圍。
3. 分析器依共同 `packet_sequence` 對 frame pair 評分，再做一對一 maximum-overlap assignment。
4. 已驗證 pair 的 radio-time offset 可延伸配對未解碼 frame，使遺失 packet 納入 PER。
5. 未經 packet anchor 的 `radio_time_ns`、`air_frame_seq` 或資料夾順序不構成 ground truth。
6. SER 依逐子載波 QPSK/QAM/APSK 與 power 做最近鄰判決。

## 合格條件

- `matching_key` 為 `packet_sequence` 或 `packet_sequence+anchored_radio_time`；
- `ground_truth_valid: true`；
- `matched_packets > 0`；
- `matched_frames / effective_payload_tx_frames >= 80%`；
- coded BER、payload BER、SER 可計算且不超過設定門檻。

`effective_payload_tx_frames` 只計 wire flags `0x00` 與 `0x04` 的一般有效負載；其他已知 flags 是控制流量，不得加入 matched coverage 分母。

高雜訊時，未解碼 packet 會計入 PER loss；payload BER 只涵蓋可比較 payload，因此需同時查看 `information_ber_coverage`、coded BER、SER 與 matched coverage。`*_all_re.png` 包含 sync、pilot、guard 與 zero RE；payload 星座應看 `*_payload_only.png`。

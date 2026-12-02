# UE BBox Lite LAN TDD 通訊設定

`BS.yaml` 與 `UE.yaml` 必須成對使用。每幀 60 ms：下行 15 ms、下行轉上行保護 15 ms、上行 15 ms、上行轉下行保護 15 ms。上行資料前有 1 ms 的零值 TX 暖機。保護區間由軟體留白；BBox Lite 的實際切換時間仍須量測。BS 的上行接收埠設為 N310 `RX2`，UE 的共用收發埠設為 `TX/RX`。

Scene 2 改用 `BS_scene2.yaml` 搭配同一份 `UE.yaml`：BS RF0 下行 TX 與 RF1 感測 RX 為 3.5 GHz IF，RF2（`RX2`）經 BBox Duo 接收 5 GHz 上行 IF；RF3 未啟用。`uplink.rx_center_freq` 只改 BS 接收調頻，不改 UE 的 3.5 GHz IF。感測通道可用 `sensing.rx_channels[].center_freq` 個別調頻。開始實驗前須確認外部盒子的上下變頻及接線。

UE 電腦需經 LAN 連到 BBox Lite，並先啟動本機 TLKCore 橋接程式：

```bash
python3 scripts/bbox_lite_bridge.py --serial <BBox序號> --device-ip <BBox_IP> --device-type <掃描所得類型>
```

也可只提供 `--serial`，由 TLKCore 掃描裝置。再啟動 BS、UE 程式。橋接程式使用 `initDev`、`setOperatingFreq`、`setRFMode(RFMode.RX/TX)`；UE 透過本機 TCP 19028 傳送切換命令並等待回覆。未收到成功回覆或錯過上行視窗時，UE 跳過該次上傳。`getRFMode` 只回報 TLKCore 的快取，不能作為 RF 已完成切換的證明。

VMware 模擬（已編譯 `ChannelSimulator`、`BS`、`UE` 後）：

```bash
python3 tests/bbox_lite_tdd_sim.py --build ./build --output /tmp/bbox_lite_tdd_sim
python3 tests/bbox_lite_tdd_sim.py --build ./build --bs-config config/UplinkTest/bbox_lite_tdd/BS_scene2.yaml --output /tmp/bbox_scene2_sim
```

此測試預設將虛擬取樣率降至 3.072 MS/s，並使用零時序偏移，以便 VMware 驗證控制與封包；實機設定仍為 30.72 MS/s。2026-12-01 在 VMware 實測：下行 202 包、上行 188 包、mock BBox TX 切換 29 次。此測試不驗證 BBox Lite、UD Box、N310 的實際切換時間或 28 GHz 鏈路。實機使用前，須填入各自 N310 的位址，並校準 `bs_dl_ul_timing_diff` 與 `ue_timing_advance`。

Scene 2 雙 IF 與 RF1 感測 RX 同時啟用，在 VMware 跑 60 秒：下行 360 包、上行 347 包；BS 日誌確認 RF0 TX 3.5 GHz、RF1 sensing RX 3.5 GHz、RF2 UL RX 5 GHz。模擬腳本將感測對齊量設為 0 樣本；實機需另行校準。首次保留 63 樣本預設對齊量的 VM 測試未通過，零對齊後通過。

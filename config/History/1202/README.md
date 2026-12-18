# 1202 Scene 實驗設定

每組目錄的 `BS.yaml`／`UE.yaml` 成對使用；四組皆為 125 MS/s、100 MHz 類比頻寬。FFT 1024 中啟用 800 個子載波，訊號佔用約 97.656 MHz。6512 符號的 TDD 幀約 60.015 ms（DL、保護、UL、保護各約 15.004 ms）。BS 與 UE 的 `192.168.20.2` 只適用於各自隔離的 N310 網段，啟動前應核對實際 IP。

| 測試 | 配置與目的 |
| --- | --- |
| `01_Equipment_Verify` | QPSK、DL CSI 回傳與動態控制；用 PRBS 檢查同步、配對幀、BER/PER、上行與 CSI 事件。 |
| `02_No_Target` | 固定 16QAM／線性功率 1.0；無目標背景 range map，MTI 關閉。 |
| `03_Known_Target` | 與 02 相同波形；同一配置在至少兩個實測距離各跑一次，觀察相對背景的新峰。 |
| `04_Fixed_16QAM_Power` | 固定 16QAM／線性功率 1.0，有目標；PRBS BER/PER 與感測資料同時記錄。 |

## 接線及頻率

- BS RF0 `TX/RX`：下行 TX 通道 0，3.5 GHz IF，接 UD Box → TX BBox One。
- BS RF0 `RX2`：單站感測 RX 通道 0，3.5 GHz IF，接 RX BBox One → UD Box。
- BS RF2 `RX2`：上行 RX 通道 2，5 GHz IF，接 BBox Duo。RF1／RF3 未啟用。
- UE RF0 `TX/RX`：通道 0，3.5 GHz IF；BBox Lite 透過本機 LAN 橋接控制 TDD。

UE PC 先啟動橋接程式 `python3 scripts/bbox_lite_bridge.py --serial <BBox序號> --device-ip <BBox_IP> --device-type <掃描所得類型> --frequency-ghz 28`，再啟動 UE。若使用 TLKCore 掃描，可只提供 `--serial`；橋接程式本機監聽 TCP 19028。

BS 感測 `alignment: 0` 是未校正起點，不能直接把回波峰當成絕對距離。先量測系統延遲與收發增益；第 03 組記下兩個實測距離，兩次執行使用不同的資料集名稱／輸出目錄，避免混在一起。125 MS/s 的距離 bin 間距約 1.20 m；97.656 MHz 佔用頻寬的名義距離解析度約 1.54 m。BBox／UD Box 的 28 GHz 與 5 GHz 設定須在其控制軟體中另行核對。第 02～04 組關閉即時 RD 後端以減輕負載，透過 sensing viewer 顯示 range map，並保存 IQ／grid 供離線分析；不會產生錄製器的 `rd` 檔。

## 量測啟動

第 01、04 組啟用內建 PRBS。BS 與 UE 程式穩定後，先在 UE PC、再在 BS PC 各執行：

```bash
python3 config/1202/start_measurement.py --role UE --epoch 1
python3 config/1202/start_measurement.py --role BS --epoch 1
```

BS 完成 200 包後，在 UE PC 送 `--role UE --epoch 2`，使 UE 輸出第 1 批量測摘要。第 02、03 組立即錄製，不需要送 `MRST`。各組的錄製資料存於 `./data/1202/<測試名稱>/`；第 01 組記錄最多 200 幀，其餘各組最多 100 幀。若錄製開始後尚未同步，應重新執行該組，並檢查 BS／UE 配對幀數及 recorder 丟幀紀錄。

VMware 可使用 `tests/bbox_lite_tdd_sim.py --vm-fast-frame`：只在模擬副本改為 3.072 MS/s、160 符號／約 60 ms 幀，保留感測接收、TDD 時槽與 16QAM 流程。此模式已通過感測加固定 16QAM 雙向通訊（DL 364、UL 363 包）；設備驗證組也收到 12 次 DL CSI 回傳。實際 125 MS/s、100 MHz 串流、BBox 切換和距離精度仍須實機量測。

# 1124 / 28 GHz Pilot Channel Record

使用 [BS.yaml](BS.yaml)、[UE.yaml](UE.yaml) 與 [capture_manifest.json](capture_manifest.json)。BS 發射純已知 Pilot 並記錄單站回波；UE 只記錄下行通道。無 payload、無 UL、無最佳化，開機即錄製，不需 UDP sender。兩端在各自執行目錄放入同名三個檔案；錄完用 `scripts/check_pilot_recording.py` 檢查 CRC 標記與共同 frame。

N310 設 2 GHz IF、125 MS/s、100 MHz 類比頻寬。TMYTEK 控制端另設 28 GHz RF／2 GHz IF、BS 雙通道 UD Box 共用 LO、兩台 BBox One 分別 TX/RX、UE 的 UD Box 與 BBox Lite 為 RX。BS／UE YAML 不會設定 TMYTEK 裝置。`2048 FFT / 1600` 有效載波佔約 97.656 MHz，保留 Pilot frame ID 所需的 880 個載波；與上層 `1124config` 的 `1024 FFT / 800` 有效載波頻帶相同，頻率格點可按每兩個 Pilot bin 對應一個資料 bin。

## 實機須校正／確認

1. **頻率與同步**：確認 UD Box 28 GHz RF、2 GHz IF、LO 注入側、鏡像／雜散與 PLL lock；BS TX/RX 共用 LO。量測 BS/UE 殘餘 CFO、取樣時鐘偏差及跨裝置參考時鐘設定。
2. **電平與線性**：量測 N310→UD Box 的 IF 輸入、UD Box→N310 的 IF 輸出與 TX EIRP；調整 TX/RX gain，確認無 ADC 削波、PA 壓縮或過強直漏。接上 N310 RX 前先確認輸入不超過 [Ettus 建議的 −15 dBm](https://kb.ettus.com/N300/N310)。YAML 的 `rx_gain: 0` 與數位 TX RMS `0.05` 只是起始值。
3. **系統延遲／測距零點**：以已知距離反射體或校準路徑量測 BS TX→UD→BBox→回波 RX 的固定延遲，更新 BS `sensing.rx_channels[0].alignment`；`0` 不是已校正值。另檢查 CP 視窗是否包住回波。
4. **波束與通道幅相**：固定 BBox TX/RX/UE 波束，校正陣列增益、相位、方向與極化；量測空場直漏／雜波，並做頻帶內幅相響應校正。變更波束或接線後重做。
5. **錄製品質與物理座標**：確認 10 GbE 串流與磁碟可持續承載、BS/UE 無 overflow/drop、CRC 身分可配對。guard/DC bins 未量測，不能當作零通道。資料與現有 viewer 的 `center_freq` 是 2 GHz IF；28 GHz 的速度／波長相關座標須另用 manifest 中的實際 RF 頻率重算。

把實測頻率、LO、增益、距離與延遲填入 `capture_manifest.json`。目前只完成設定與靜態檢查，尚未完成 N310／TMYTEK OTA 校正。

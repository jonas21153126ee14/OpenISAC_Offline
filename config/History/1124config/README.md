# 1124 monostatic CSI（無 UL）

配對使用 [BS.yaml](BS.yaml)、[UE.yaml](UE.yaml)。BS 只用自身回波的 monostatic CSI 做動態星座／功率選擇；UE 只接收下行與配置公告。兩端 `uplink.enabled: false`，不啟動 UL、UE ACK 或通訊 CSI 回饋。通訊 PC 的資料仍從 BS UDP `50000` 進入；BS 在本機 `0.0.0.0:8888` 發布感測結果、`0.0.0.0:9999` 接收控制，感測 PC 連到 **BS 的 IP** 與這兩個埠。

## 接線與頻率

BS N310 TX ch0 → **雙通道 UD Box** IF1 → RF1 → BBox One 28（TX）→ OTA；回波 → 另一台 BBox One 28（RX）→ 同一雙通道 UD Box RF2 → IF2 → BS N310 RX ch0/RX2。通信接收：同一 OTA TX → BBox Lite 28（RX）→ UE 端 UD Box → UE N310 RX ch0。這需要兩台 BBox One、一台 BBox Lite、BS 端雙通道 UD Box，以及 UE 端另一個 UD Box。雙通道 UD Box 共用 LO，適合 BS TX／回波 RX；UE 的獨立時鐘由現有軟體同步追蹤。

N310 設 **2 GHz IF、125 MS/s 取樣、100 MHz 類比頻寬**。FFT 1024 中只啟用 800 個子載波，佔用約 **97.656 MHz**。100 MHz 瞬時頻寬不是 N310 原生 100 MS/s 取樣率；N310 的 125 MHz 主時脈可直接產生 125 MS/s。需要 10 GbE 串流，並以實機確認 CPU／儲存是否跟得上。

TMYTEK 控制端另設 **28 GHz RF、2 GHz IF**，並設 BBox 的 TX／RX 模式和波束；此 YAML 不會控制 UD Box 或 BBox。兩個 UD Box 的 LO／參考時鐘須依相干與同步需求配置；BS TX/RX 使用同一雙通道 UD Box，且須確認 PLL lock。UD Box 的 IF 輸出與 N310 RX 電平須量測，預設 N310 RX gain 為 0。BS 感測 `alignment: 0` 是待校正初值，經 UD Box／BBox 後不可沿用舊的 67 samples 量距校正。

`first_payload` 觸發錄製；兩端各自將本目錄的 YAML 複製為執行目錄的 `BS.yaml`／`UE.yaml`。目前僅建立設定，尚未在 N310 與 TMYTEK 硬體上驗證。

28 GHz 純 Pilot 通道錄製另見 [28GHz_Pilot_Channel_Record](28GHz_Pilot_Channel_Record/README.md)。

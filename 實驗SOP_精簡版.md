# OpenISAC 實驗 SOP｜精簡版

主流程使用雙 PC、雙 N310 與三根天線。完整指令見 [詳細版](實驗SOP_詳細版.md)。

- [ ] **準備**　核對電源、N310 連線、電源模式、MTU、錄製空間與成對 YAML。填寫輪次、對照組、變因與通過門檻。
- [ ] **N310 基本收發**　停止 BS／UE。UE 用 `rx_ascii_art_dft` 看底噪，BS 用 `tx_waveforms` 發偏移單音。確認尖峰會跟著 TX 開關及偏移變動。有線測試先核對衰減與接收功率。
- [ ] **三天線接線與校正**　BS RF0 TX/RX 發下行，BS RF0 RX2 收自己的回波，UE RF0 RX2 收下行。依有線回環校正 BS alignment，再用已知距離目標確認零點。
- [ ] **啟動與短測**　在兩台 PC 的 build 先啟動 UE，再啟動 BS。用固定 QPSK 做 DL-only 基線，核對 UE 同步、實際解碼及 BS 感測。首輪 UL 與 ARQ 關閉。
- [ ] **正式量測**　空場與有目標各使用獨立 Dataset。用 `first_payload` 時確認有效封包已觸發錄製。比較單站動態控制時，再核對配置實際發射及 UE 解碼。
- [ ] **收尾與驗收**　停止送包，正常關閉後查 Dataset、封包配對與完整 CPI。依門檻判定重測，保存 YAML、校正值、日誌及原始資料。

## 額外場景：TMYTEK 28 GHz

- [ ] 完成 N310 基線後再接入 UD Box／BBox。核對額外供電、控制 LAN、IF／RF、波束、Guard 與接收功率，重做 alignment 和 UL timing。
- [ ] 先啟動 BS One 橋接 19029、UE Lite 橋接 19028，再啟動 UE 與 BS。驗證切換、UL 解碼、CSI 回報及計畫生效。One-shot 固定同一方案後量測，Realtime 核對多次更新。見詳細版第 6 節。

## 常用指令

各段從專案根目錄開新終端執行。純 N310 跳過橋接。

### 1. Build（兩台 PC 各自執行）

~~~bash
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release -DAFF3CT_ROOT=/opt/aff3ct
cmake --build build --parallel
~~~

建置後將本輪配對設定分別放到 UE PC 的 `build/UE.yaml` 和 BS PC 的 `build/BS.yaml`。1216 One_Shot 使用 `config/1216/02_1_One_Shot/`。

### 2. TMYTEK 橋接（先設定設備頻率，兩端橋接保持執行）

~~~bash
# BS PC｜BBox One
read -rp 'BBox One 序號：' BS_ONE_SERIAL
.venv/bin/python scripts/bbox_lite_bridge.py \
  --device-model one --serial "$BS_ONE_SERIAL" --skip-frequency --listen-port 19029
~~~

~~~bash
# UE PC｜BBox Lite
read -rp 'BBox Lite 序號：' UE_LITE_SERIAL
.venv/bin/python scripts/bbox_lite_bridge.py \
  --device-model lite --serial "$UE_LITE_SERIAL" --skip-frequency --listen-port 19028
~~~

### 3. 先啟動 UE，再啟動 BS

~~~bash
# UE PC
cd build && ./UE > UE.log 2>&1
~~~

~~~bash
# BS PC
cd build && ./BS > BS.log 2>&1
~~~

### 4. One_Shot 控制台（BS PC 另開終端）

~~~bash
cd build && ../.venv/bin/python ../scripts/one_shot_panel.py --bs-config BS.yaml
~~~

開始收集 CSI → 求解成功 → 上傳控制計畫 → 確認兩端相同 plan ID 生效 → 開始正式量測。

## 現場紀錄

| 現場欄位 | 本輪填寫 |
| --- | --- |
| 日期、場景、對照組、唯一變因、通過門檻 | |
| 單音頻率、RX 峰值、BS／UE 校正值 | |
| Dataset ID、方案 ID、有效封包／CPI、首個異常 | |
| 結果、是否重測、歸檔路徑 | |

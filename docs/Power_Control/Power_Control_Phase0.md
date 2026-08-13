# Power_Control_Phase0

## 目標

`Power_Control_Phase0` 先固定後續各模組共用的資料語意，避免 BS、UE、感測與離線分析各自
解讀星座編號或功率單位。本階段不改變現有 OpenISAC 的 runtime QPSK 傳輸行為。

## 基本系統

新增 `OpenISACPowerControl` 靜態函式庫，提供：

- 固定星座 ID：QPSK、16QAM、64QAM、256QAM、8APSK、16APSK、32APSK。
- 所有星座均為零均值、單位平均能量；QAM 使用 Gray label，QPSK label 與既有 OpenISAC
  mapper 相容。
- APSK ring 數量與半徑取自參考 release 的 `make_constellations.m`。
- 每個星座預先計算論文成本函式會用到的四階動差與反能量二階動差。
- `AllocationPlan` 描述每個 native FFT subcarrier 的星座 ID 與線性功率，並包含平均功率、
  峰值功率、最低平均速率、BER 門檻、相干符號數與 MF/RF 模式。
- `PCP0` little-endian wire format v1，讓後續控制通道與錄製資料使用相同契約。

## BS 感測端

本階段先保留 `SensingFilterMode`：

- `MF`：matched filter。
- `RF`：reciprocal filter。

BS 尚不估計論文的感測性能指標，也不執行配置最佳化；但後續產生的配置可以透過同一
`AllocationPlan` 表達並接受長度、功率、速率及 BER 參數驗證。

## UE 通訊接收端

本階段提供完整星座點、bit label 查找及 nearest-point demap primitive，包含 256QAM。
UE runtime 尚未依逐子載波配置選擇 demapper；這會在 `Power_Control_Phase1` 實作。

## Offline Dataset

`CaptureRecord::power_control_plan` 是 optional。存在時：

- 寫檔前必須通過配置驗證，配置長度必須等於 OFDM `fft_size`。
- frame metadata 的 `waveform.modulation` 記為 `per_subcarrier`。
- `power_control` 欄位保存契約版本、限制條件、星座 ID/名稱/bits-per-symbol 與線性功率。
- Python `DatasetLoader` 會拒絕未知星座、陣列長度錯誤、descriptor 不一致、非正功率、
  峰值超限、平均功率不符及最低速率不符的資料。

未附配置的既有 Dataset 仍維持相容並視為原本 QPSK waveform。

## 模擬與測試

### C++ 星座與契約

`Power_Control_Phase0_CppUnit` 驗證：

- 七種候選星座的點數、bits/symbol、零均值與單位平均能量。
- 星座動差與 MATLAB 參考值一致。
- QPSK/16QAM/64QAM/256QAM 的 Gray 鄰點與 mapper/demapper round trip。
- 配置的功率、速率、BER、FFT 長度限制。
- `PCP0` wire format round trip 與損毀資料拒絕。

### Python Dataset

`test_power_control_phase0.py` 建立 synthetic dataset，驗證 256QAM 配置可讀取，並對未知
星座、FFT 長度、平均功率與名稱不一致進行負向測試。

### C++/Python interop

`OfflineRecorderFixture` 寫出含 256QAM/64QAM/32APSK 的配置，再由 Python
`DatasetLoader` 讀回，確認 C++ writer 與 Python schema 契約一致。

## 本階段不包含

- 不修改 BS/UE 的 runtime mapper、demapper 或 LDPC 封包容量。
- 不實作論文的最佳化演算法。
- 不交換 BS/UE 控制訊息。
- 不進行 VMware、UHD 或 N310 測試。

# Power_Control_Phase2：論文星座選擇與功率最佳化

## 目標

`Power_Control_Phase2` 將第一篇論文在頻率選擇性通道上的 Case 2 演算法實作成獨立、
dependency-free 的 C++17 optimizer。輸入每個 native FFT subcarrier 的
`|H_n|^2`，分別求解 matched filter（MF）與 reciprocal filter（RF）的星座及功率配置，
輸出可直接沿用 Phase 0/1 的 `AllocationPlan`。

本階段不修改 BS/UE runtime。即時 CSI 與 BS 配置產生流程屬於 Phase3；plan 下發、啟用與
UE 端到端流程屬於 Phase4。

## 最佳化問題

候選集合固定為 QPSK、16QAM、64QAM、256QAM、8APSK、16APSK、32APSK。每個
subcarrier 選擇一種星座，且配置必須同時滿足：

- 平均速率不低於 `minimum_average_rate`。
- 平均功率精確等於 `average_power`。
- 每個 subcarrier 功率不超過 `peak_power`。
- 每個星座的功率不低於 BER 門檻推導出的 `P_min[n,j]`。

BER lower bound 使用 reference release 的公式：

```text
P_min[n,j] = gamma_min[j] * communication_noise / max(|H_n|^2, 1e-12)
```

QPSK 與 square QAM 使用論文的 Q-function approximation；APSK 使用 frozen release 的
minimum-distance/nearest-neighbor approximation。

## MF 與 RF 目標

MF 以星座四階動差 `mu4` 建立 quadratic-over-linear cost；固定 selection 後，功率權重為：

```text
weight_MF[n] = 1 / ((mu4[n] - 1) / coherent_symbols + N / (N - 1))
```

RF 以 inverse-energy moment `nuInv2` 描述 reciprocal division 的 noise amplification：

```text
weight_RF[n] = sqrt(nuInv2[n])
```

兩者都使用 active-set lower/upper-bound projection，確保輸出的總功率、BER lower bound 與
peak power 是硬性限制，不以近似 residual 取代。

## 雙層求解流程

`Phase2Optimizer.cpp` 包含：

1. 根據 BER、noise 與 channel gain 計算完整 `P_min[n,j]` matrix。
2. 執行論文的 inner one-hot selection 與 closed-form power update。
3. 執行 outer projected-subgradient rate/power dual update。
4. 依 frozen MATLAB release 掃描相同 dual variables，消除 step-size 與離散切換邊界造成的
   非決定性。
5. 將每個 candidate 投影到精確可行集合，僅在 rate、total power、peak power 與 BER 全部
   通過時比較 MF/RF objective。

主要介面位於 `include/power_control/Phase2Optimizer.hpp`：

```cpp
Phase2OptimizationResult optimize_frequency_selective_allocation(
    const std::vector<double>& channel_power_gains,
    SensingFilterMode mode,
    const Phase2OptimizerConfig& config = {});
```

結果包含 `AllocationPlan`、每個 selected constellation 的 BER minimum power、實際 rate、
total/max power、objective、論文 MF/RF sensing metric，以及 dual refinement diagnostics。

## 模擬與測試

`Power_Control_Phase2_CppSimulation` 驗證：

- 使用 digitized Fig. 4 channel 與 frozen Case 2 參數 `N=64`、`M=16`、`Pave=6`、
  `Pmax=10`、`Rmin=6`、`BER=1e-4`、`noise=0.0094`。
- MF 與 RF constellation blocks 完全符合 MATLAB reference。
- MF/RF maximum power 與 sensing metric 符合 frozen reference。
- 每個 subcarrier 的 BER lower bound、總功率、peak power 與平均速率全部通過。
- Phase2 output 可經 Phase0 wire format bit-exact round trip。
- 另以 1024 subcarriers 驗證 OpenISAC FFT size。
- 負 channel gain、無 BER-feasible constellation、超出 catalog 的 rate 皆會拒絕。

## 本階段不包含

- 不從 BS channel estimator 擷取或平滑 CSI。
- 不決定 optimizer 的執行週期或 plan activation frame。
- 不傳送完整 plan、ACK/NACK 或 CSI feedback。
- 不修改 UE demapper 或執行 BS/UE live capture。
- 不進行 N310 OTA 測試。

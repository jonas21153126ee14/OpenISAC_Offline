# N310 頻寬重初始化後頻率回到 2.5 GHz

這是原版 OpenISAC V1.2 已有的初始化缺陷，不是後加 Offline／Power Control 或 idle 星座生成所引入。
官方 V1.2 revision `d3cdb0d1fa57d4b70b27aa4a95dcbc7491d0dcb6` 的 BS TX、BS uplink RX、sensing RX、UE uplink TX，均在調頻及 gain 之後設定 bandwidth。
目前專案最早提交 `7662177` 就含有相同順序。UE downlink RX 原本已有正確順序，但隨後初始化 uplink TX 仍可能重置同一 RFIC。

UHD 4.9 的 Magnesium bandwidth setter 會要求 MPM 重初始化 daughterboard。
MPM 明確指出 frequency／gain 必須重新設定；AD937x `_setup_rf()` 又將 RX、TX 頻率設為預設 2.5 GHz。
因此先前的 `Actual RF Freq=2400 MHz` 只代表重初始化前那次調頻成功。
單靠快取中的頻率 readback 相同，不能排除實體 LO 已重置。

修正版：

1. 所有相關初始化路徑統一為 `set_rate → set_bandwidth → set_freq → set_gain → 建立 streamer`。
2. `UhdDevice` 保存成功設定的 RF／DSP 頻率及實際增益；rate／bandwidth setter 完成後，重套該裝置所有已設定的 TX/RX 狀態，涵蓋後初始化方向造成的共用 RFIC 重置。
3. 保存實際解析後的 RF/DSP，並以 manual policy 重套；追蹤調頻中的 `POLICY_NONE` 不會導致重置後略過 RF LO。
4. 先恢復所有頻率，再恢復 gain；使用配置鎖避免追蹤／AGC 與恢復互相交錯。未設定的 channel 不會被調頻。

可在 UHD log 找到 `Reapplied configured TX/RX tunes and gains after RX bandwidth` 等紀錄。
硬體設定失敗會向外拋出錯誤，不會吞掉例外後宣告成功。

`RfStateRestorerUnit` 模擬「重置到 2.5 GHz，但 readback cache 留在原頻率」的故障，並檢查雙向／多通道、gain、RF/DSP、後續追蹤／AGC 更新及不同裝置狀態隔離。
此測試及 VMware SIM 回歸不能取代實體 N310 射頻量測；修正後需確認完成所有 RX/TX 初始化後，頻譜仍在要求的載頻。

新增的 [UHD 整合回歸](../tests/uhd_rf/README.md) 直接編譯正式 `UhdBackend.cpp`，
連結真正的 libuhd，透過虛擬裝置注入 RFIC reset，檢查獨立 RF/DSP/gain 狀態。
執行 `python3 tests/uhd_rf/run_regression.py --output "$PWD/build-rf-regression"`
可同時驗證正式版本與六個刻意破壞修正的負對照。也可於主 CMake 設定
`-DOPENISAC_BUILD_UHD_RF_TESTS=ON`，將正式版本的整合案例納入 CTest。
此裝置模型不執行 N310 專用 RFNoC/MPM 路徑或真正 IQ/RF 傳輸。

參考原始碼：

- [OpenISAC V1.2 BS 初始化](https://github.com/zhouzhiwen2000/OpenISAC/blob/d3cdb0d1fa57d4b70b27aa4a95dcbc7491d0dcb6/src/BS.cpp#L1400-L1418)
- [UHD Magnesium bandwidth setter](https://github.com/EttusResearch/uhd/blob/v4.9.0.0/host/lib/usrp/dboard/magnesium/magnesium_radio_control.cpp#L369-L445)
- [MPM 重初始化與頻率／gain 恢復責任](https://github.com/EttusResearch/uhd/blob/v4.9.0.0/mpm/python/usrp_mpm/dboard_manager/magnesium.py#L346-L360)
- [AD937x 預設調頻](https://github.com/EttusResearch/uhd/blob/v4.9.0.0/mpm/lib/mykonos/ad937x_device.cpp#L294-L300)

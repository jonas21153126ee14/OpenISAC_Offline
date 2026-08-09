# Phase 0：Offline Dataset 與基礎 I/O

Phase 0 定義 `openisac-offline-dataset` v1，讓 C++ Recorder 可用 transaction/atomic rename 寫入，
Python `DatasetLoader` 可驗證、查詢與載入相同資料。

## 結構

```text
offline/
├── schema.py
├── DatasetLoader.py
└── tests/
include/offline/
└── DatasetWriter.hpp、RecorderConfig.hpp、RecorderTypes.hpp
src/offline/
└── DatasetWriter.cpp、RecorderManager.cpp
```

Dataset 的 manifest、index、event、frame metadata、artifact dtype/shape/axis 與 config snapshot 規則
請看 [Dataset_Format.md](Dataset_Format.md)。

## 測試

Terminal：專案根目錄。

```bash
python3 -B -m unittest \
  offline.tests.test_dataset_contract \
  offline.tests.test_dataset_loader
ctest --test-dir build-release --output-on-failure
```

成功條件：Python 測試與 release CTest 都是 exit code 0，且沒有未提交的 `.partial.*` frame。

下一階段：[Phase 1](Phase1_Communication_Capture_ch.md)。
